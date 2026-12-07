# HTTP error handling for the API layer.
#
# The service layer raises its own exception classes without knowing
# anything about HTTP. The handlers below turn them into HTTP responses.
# Responses never contain user data or internal error messages; only
# the exception class name is written to the server log.

import logging
from typing import Literal

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from pydantic import BaseModel

import psycopg

from carelog.api.auth_errors import (
    AuthenticationRequiredError,
    CrossSiteRequestError,
    SecurityRuntimeUnavailableError,
)
from carelog.api.http_security import build_security_headers
from carelog.config.errors import CredentialError, DatabaseConnectionError
# The API reaches the SEC-16 error through the gate, which re-exports it. The
# API never imports the password_authentication module itself.
from carelog.security.authentication_gate import (
    AuthenticationRateLimitedError,
    AuthenticationUnavailableError,
)
from carelog.security.rate_limiter import (
    StoreCommitUnknownError,
    StoreConflictError,
    StoreUnavailableError,
)
from carelog.security.session_service import SessionUnavailableError
from carelog.services.authorization import CommitUnknownError
from carelog.services.exceptions import (
    InactiveUserError,
    InvalidUserRoleError,
    UserNotFoundError,
    AdminRequiredError,
    OrganizationAccessDeniedError,
    InputValidationError,
    ClientNotFoundError,
    ServiceNotFoundError,
    VisitNotFoundError,
)

# Logger named after this module (carelog.api.errors).
logger = logging.getLogger(__name__)


# The actor user ID does not match any user, so the caller is not
# a known user. 401 tells the client that authentication is needed.
# Authentication uses a session cookie, so no WWW-Authenticate header is sent.
async def user_not_found_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.warning("Request rejected: %s", type(exc).__name__)
    return JSONResponse(
        status_code=status.HTTP_401_UNAUTHORIZED,
        content={"detail": "Authentication required"},
    )


# The user is known but may not use the API: the account is inactive
# or the role is not allowed. Both get the same answer, so the client
# cannot learn which one it was.
async def forbidden_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.warning("Request rejected: %s", type(exc).__name__)
    return JSONResponse(
        status_code=status.HTTP_403_FORBIDDEN,
        content={"detail": "Forbidden"},
    )


class InvalidInputResponse(BaseModel):
    detail: Literal["Invalid input"]


# Matches the body of the 401 responses of the API: the unauthenticated
# dependency and the UserNotFoundError handler.
class AuthenticationRequiredResponse(BaseModel):
    detail: Literal["Authentication required"]


# Matches the body of the 403 responses of the API: the forbidden
# handler of InactiveUserError, InvalidUserRoleError and
# AdminRequiredError.
class ForbiddenResponse(BaseModel):
    detail: Literal["Forbidden"]


# Request and service validation errors share the same public response.
async def input_validation_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.warning("Request rejected: %s", type(exc).__name__)
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={"detail": "Invalid input"},
    )


# The request refers to a client that does not exist.
async def client_not_found_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.warning("Request rejected: %s", type(exc).__name__)
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND,
        content={"detail": "Client not found"},
    )


# The request refers to a service that does not exist.
async def service_not_found_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.warning("Request rejected: %s", type(exc).__name__)
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND,
        content={"detail": "Service not found"},
    )


# The request refers to a visit that does not exist or belongs to another
# worker.
async def visit_not_found_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.warning("Request rejected: %s", type(exc).__name__)
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND,
        content={"detail": "Visit not found"},
    )


# Headers of the security error responses: nothing is cached.
NO_STORE_HEADERS = {"Cache-Control": "no-store", "Pragma": "no-cache"}

# The largest Retry-After value that a client is told, in seconds.
MAX_RETRY_AFTER_SECONDS = 3600


# Matches the 429 body of the authentication endpoints.
class TooManyRequestsResponse(BaseModel):
    detail: Literal["Too many requests"]


# Matches the 503 body of the API: the startup gate and the handler of every
# temporary failure of the database, the rate limiter or the security runtime.
class ServiceUnavailableResponse(BaseModel):
    detail: Literal["Service unavailable"]


def service_unavailable_response() -> JSONResponse:
    # One generic answer for every temporary failure. It never says which
    # part failed.
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": "Service unavailable"},
        headers=NO_STORE_HEADERS,
    )


# The request has no valid session. No reason is given.
async def authentication_required_handler(
    request: Request, exc: Exception
) -> JSONResponse:
    logger.warning("Request rejected: %s", type(exc).__name__)
    return JSONResponse(
        status_code=status.HTTP_401_UNAUTHORIZED,
        content={"detail": "Authentication required"},
        headers=NO_STORE_HEADERS,
    )


# The CSRF token or the Origin header of an unsafe request is not valid.
async def cross_site_request_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.warning("Request rejected: %s", type(exc).__name__)
    return JSONResponse(
        status_code=status.HTTP_403_FORBIDDEN,
        content={"detail": "Forbidden"},
        headers=NO_STORE_HEADERS,
    )


# A limit of the rate limiter was reached. The client learns only when to
# retry, never which limit applied.
async def rate_limited_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.warning("Request rejected: %s", type(exc).__name__)

    seconds = getattr(exc, "retry_after_seconds", None)
    if type(seconds) is not int:
        seconds = MAX_RETRY_AFTER_SECONDS
    if seconds < 1:
        seconds = 1
    if seconds > MAX_RETRY_AFTER_SECONDS:
        seconds = MAX_RETRY_AFTER_SECONDS

    headers = dict(NO_STORE_HEADERS)
    headers["Retry-After"] = str(seconds)
    return JSONResponse(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        content={"detail": "Too many requests"},
        headers=headers,
    )


# A temporary failure of the database, the session service, the rate limiter
# or the security runtime. It is never a success and never a refusal of
# credentials, so every cause gets the same answer.
async def service_unavailable_handler(
    request: Request, exc: Exception
) -> JSONResponse:
    logger.error("Request failed: %s", type(exc).__name__)
    return service_unavailable_response()


# Every other error. Only the class name is logged, never the message.
async def unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.error("Request failed: %s", type(exc).__name__)
    response = JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "Internal server error"},
        headers=NO_STORE_HEADERS,
    )
    # The server error middleware sends this answer itself, outside the HTTP
    # security middleware, so the security headers are added here.
    security_headers = build_security_headers(request.scope)
    for name in security_headers:
        response.headers[name] = security_headers[name]
    return response


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AuthenticationRequiredError, authentication_required_handler)
    app.add_exception_handler(CrossSiteRequestError, cross_site_request_handler)
    app.add_exception_handler(AuthenticationRateLimitedError, rate_limited_handler)
    # AuthenticationRefusedError and every session error are subclasses.
    app.add_exception_handler(AuthenticationUnavailableError, service_unavailable_handler)
    app.add_exception_handler(SessionUnavailableError, service_unavailable_handler)
    app.add_exception_handler(StoreUnavailableError, service_unavailable_handler)
    app.add_exception_handler(StoreConflictError, service_unavailable_handler)
    app.add_exception_handler(StoreCommitUnknownError, service_unavailable_handler)
    app.add_exception_handler(SecurityRuntimeUnavailableError, service_unavailable_handler)
    # The commit of a transaction is unknown, or the database connection or its
    # credential failed. The answer never says which.
    app.add_exception_handler(CommitUnknownError, service_unavailable_handler)
    # CredentialError is a subclass of DatabaseConnectionError.
    app.add_exception_handler(DatabaseConnectionError, service_unavailable_handler)
    app.add_exception_handler(CredentialError, service_unavailable_handler)
    app.add_exception_handler(psycopg.OperationalError, service_unavailable_handler)
    app.add_exception_handler(psycopg.InterfaceError, service_unavailable_handler)
    app.add_exception_handler(Exception, unexpected_error_handler)
    app.add_exception_handler(ClientNotFoundError, client_not_found_handler)
    app.add_exception_handler(ServiceNotFoundError, service_not_found_handler)
    app.add_exception_handler(VisitNotFoundError, visit_not_found_handler)
    app.add_exception_handler(InactiveUserError, forbidden_handler)
    app.add_exception_handler(InvalidUserRoleError, forbidden_handler)
    app.add_exception_handler(UserNotFoundError, user_not_found_handler)
    app.add_exception_handler(AdminRequiredError, forbidden_handler)
    app.add_exception_handler(OrganizationAccessDeniedError, forbidden_handler)
    app.add_exception_handler(InputValidationError, input_validation_handler)
    app.add_exception_handler(RequestValidationError, input_validation_handler)
