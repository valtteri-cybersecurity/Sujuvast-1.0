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
    AuthenticationFailedError,
    AuthenticationRequiredError,
    CrossSiteRequestError,
    SecurityRuntimeUnavailableError,
)
from carelog.api.http_security import build_security_headers
from carelog.api.http_security import SAFE_METHODS
from carelog.api.session_transport import delete_known_cookie
from carelog.api.session_transport import delete_step_up_cookie
from carelog.config.errors import (
    ConfigurationError,
    CredentialError,
    DatabaseConnectionError,
)
from carelog.config.operation_budget import OperationBudgetExceededError
from carelog.notifications.provider import NotificationUnavailableError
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
from carelog.security.session_service import SessionCommitUnknownError
from carelog.security.session_service import SessionUnavailableError
from carelog.services.authorization import CommitUnknownError
from carelog.services.receipt_files import ReceiptFileError
from carelog.services.exceptions import (
    AliasNicknameTakenError,
    ReceiptConflictError,
    ReceiptFileUnavailableError,
    ReceiptNotFoundError,
    ReceiptProtectionUnavailableError,
    ReceiptRateLimitedError,
    AliasStorageUnavailableError,
    CustomerProfileRefusedError,
    InactiveUserError,
    InvalidUserRoleError,
    UserNotFoundError,
    AdminRequiredError,
    OrganizationAccessDeniedError,
    InputValidationError,
    ClientNotFoundError,
    ServiceNotFoundError,
    VisitNotFoundError,
    InvitationLimitError,
    InvitationNotFoundError,
    OrganizationKeyPreparationError,
    PlatformAccessDeniedError,
    ProvisioningConflictError,
    ProvisioningQuotaError,
    StepUpRequiredError,
    TransactionRolledBackError,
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


# Matches the 503 body of the API. "Service unavailable": a temporary failure
# of the database, the rate limiter or the security runtime where the change
# was not saved (or the request changes nothing). It is never a success, and
# the client may repeat the request. "Outcome unknown": the change may have
# been committed (an unknown commit result, a driver error of an unsafe
# request, or the HTTP deadline of an unsafe request), so the client resolves
# the state before it repeats (SEC-V1-04D-R4B, H3).
class ServiceUnavailableResponse(BaseModel):
    detail: Literal["Service unavailable", "Outcome unknown"]


def service_unavailable_response() -> JSONResponse:
    # One generic answer for every temporary failure. It never says which
    # part failed.
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": "Service unavailable"},
        headers=NO_STORE_HEADERS,
    )


def outcome_unknown_response() -> JSONResponse:
    # The commit was sent but its result is not known. The answer never says
    # which part failed, and holds no SQL, SQLSTATE or reason code.
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": "Outcome unknown"},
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


# SEC-V1-04. The response models and the handlers of the account lifecycle.
# Every one of them is no-store, has one fixed body and never says which check
# failed: no reason code, id, address or token is in a body or a header.


# Matches the 403 body of a protected change that needs a fresh proof.
class StepUpRequiredResponse(BaseModel):
    detail: Literal["Step-up required"]


# Matches the 404 body of an invitation that is not in the own organization.
class InvitationNotFoundResponse(BaseModel):
    detail: Literal["Invitation not found"]


# Matches the 409 body: the request conflicts with the state of the data.
class ConflictResponse(BaseModel):
    detail: Literal["Conflict"]


# A token or a proof of an account process was not accepted. The answer is the
# same for a missing, malformed, unknown, expired and used token, and it
# deletes the process cookies that the raiser named.
async def authentication_failed_handler(
    request: Request, exc: Exception
) -> JSONResponse:
    logger.warning("Request rejected: %s", type(exc).__name__)
    response = JSONResponse(
        status_code=status.HTTP_401_UNAUTHORIZED,
        content={"detail": "Authentication failed"},
        headers=NO_STORE_HEADERS,
    )
    names = getattr(exc, "clear_cookies", ())
    for name in names:
        delete_known_cookie(response, name)
    return response


# A protected change needs a step-up proof that is missing, spent, expired or
# bound to something else. The proof cookie of the request is useless after
# this answer, so it is deleted.
async def step_up_required_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.warning("Request rejected: %s", type(exc).__name__)
    response = JSONResponse(
        status_code=status.HTTP_403_FORBIDDEN,
        content={"detail": "Step-up required"},
        headers=NO_STORE_HEADERS,
    )
    delete_step_up_cookie(response)
    return response


# The invitation is not one of the own organization.
async def invitation_not_found_handler(
    request: Request, exc: Exception
) -> JSONResponse:
    logger.warning("Request rejected: %s", type(exc).__name__)
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND,
        content={"detail": "Invitation not found"},
        headers=NO_STORE_HEADERS,
    )


# Matches the 409 body of a nickname that another client of the organization
# already has.
class NicknameInUseResponse(BaseModel):
    detail: Literal["Nickname in use"]


# The nickname is taken in the own organization. The body is fixed: it names
# no client, id, nickname or digest.
async def nickname_in_use_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.warning("Request rejected: %s", type(exc).__name__)
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={"detail": "Nickname in use"},
        headers=NO_STORE_HEADERS,
    )


# The request conflicts with the state of the data: a request key that was
# used for another request, or the cap of open invitations.
async def conflict_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.warning("Request rejected: %s", type(exc).__name__)
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={"detail": "Conflict"},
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


# The result of a commit is not known (SEC-V1-04D-R4B, H3): the change may
# have been saved. The client resolves the state before it repeats.
async def outcome_unknown_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.error("Request failed: %s", type(exc).__name__)
    return outcome_unknown_response()


# A driver error (psycopg.OperationalError or psycopg.InterfaceError) that a
# service did not convert (SEC-V1-04D-R4B, H3). The write services run in
# run_protected_transaction (N1), which converts a certain rollback and an
# unknown commit itself; what still arrives here (for example an
# InterfaceError of a statement, or an error of a path that commits on its
# own) may have come during or after a COMMIT, so the result of an unsafe
# request is not known, whatever the SQLSTATE. A safe request changes nothing.
# Only the class name is logged, never SQL, SQLSTATE or the message.
async def database_error_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.error("Request failed: %s", type(exc).__name__)
    if request.method in SAFE_METHODS:
        return service_unavailable_response()
    return outcome_unknown_response()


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


# Receipt storage (RECEIPT-03). Fixed bodies: never a merchant, a note, an
# amount, a file name or file content.
async def receipt_not_found_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.warning("Request rejected: %s", type(exc).__name__)
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND,
        content={"detail": "Receipt not found"},
        headers=NO_STORE_HEADERS,
    )


async def receipt_file_not_found_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.warning("Request rejected: %s", type(exc).__name__)
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND,
        content={"detail": "Receipt file not found"},
        headers=NO_STORE_HEADERS,
    )


# A refused upload: too large, a type other than JPEG, PNG or PDF, or a
# broken or oversized image. The Finnish message is fixed and holds no
# content of the file.
RECEIPT_FILE_STATUS = {
    "size": status.HTTP_413_CONTENT_TOO_LARGE,
    "type": status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
    "structure": status.HTTP_422_UNPROCESSABLE_CONTENT,
    "dimensions": status.HTTP_422_UNPROCESSABLE_CONTENT,
}


async def receipt_file_refused_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.warning("Request rejected: %s", type(exc).__name__)
    reason = getattr(exc, "reason", None)
    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    if reason in RECEIPT_FILE_STATUS:
        status_code = RECEIPT_FILE_STATUS[reason]
    return JSONResponse(
        status_code=status_code,
        content={"detail": "Invalid file", "message": str(exc)},
        headers=NO_STORE_HEADERS,
    )


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AuthenticationRequiredError, authentication_required_handler)
    app.add_exception_handler(CrossSiteRequestError, cross_site_request_handler)
    app.add_exception_handler(AuthenticationFailedError, authentication_failed_handler)
    app.add_exception_handler(StepUpRequiredError, step_up_required_handler)
    app.add_exception_handler(InvitationNotFoundError, invitation_not_found_handler)
    # InvitationLimitError and ProvisioningConflictError are InputValidationErrors:
    # the handler of the exact class is chosen before the one of the base class.
    app.add_exception_handler(InvitationLimitError, conflict_handler)
    app.add_exception_handler(ProvisioningConflictError, conflict_handler)
    # The provisioning quota of a founder is used up (a window of the database).
    # The answer has no wait time that is exact, so the longest one is sent.
    app.add_exception_handler(ProvisioningQuotaError, rate_limited_handler)
    app.add_exception_handler(AuthenticationRateLimitedError, rate_limited_handler)
    # The organization exists but its key scope was not prepared: the request can
    # be repeated with the same request key.
    app.add_exception_handler(OrganizationKeyPreparationError, service_unavailable_handler)
    # A setting or the policy of the lifecycle is not approved for this mode.
    app.add_exception_handler(ConfigurationError, service_unavailable_handler)
    app.add_exception_handler(NotificationUnavailableError, service_unavailable_handler)
    # AuthenticationRefusedError and every session error are subclasses. This
    # includes the lifecycle errors (LifecycleUnavailableError, a missing recovery
    # key). An unknown commit result of a lifecycle service is
    # SessionCommitUnknownError, handled below.
    app.add_exception_handler(AuthenticationUnavailableError, service_unavailable_handler)
    app.add_exception_handler(SessionUnavailableError, service_unavailable_handler)
    # The subclass of an unknown commit result gets its own answer: the handler
    # of the exact class is chosen before the one of the base class.
    app.add_exception_handler(SessionCommitUnknownError, outcome_unknown_handler)
    # The time budget of the operation was used up before a commit was sent.
    app.add_exception_handler(OperationBudgetExceededError, service_unavailable_handler)
    app.add_exception_handler(StoreUnavailableError, service_unavailable_handler)
    app.add_exception_handler(StoreConflictError, service_unavailable_handler)
    app.add_exception_handler(StoreCommitUnknownError, service_unavailable_handler)
    app.add_exception_handler(SecurityRuntimeUnavailableError, service_unavailable_handler)
    # A protected transaction that was certainly rolled back: nothing was saved.
    app.add_exception_handler(TransactionRolledBackError, service_unavailable_handler)
    # The commit of a transaction is unknown ("Outcome unknown"), or the database
    # connection or its credential failed. The answer never says which part.
    app.add_exception_handler(CommitUnknownError, outcome_unknown_handler)
    # CredentialError is a subclass of DatabaseConnectionError.
    app.add_exception_handler(DatabaseConnectionError, service_unavailable_handler)
    app.add_exception_handler(CredentialError, service_unavailable_handler)
    app.add_exception_handler(psycopg.OperationalError, database_error_handler)
    app.add_exception_handler(psycopg.InterfaceError, database_error_handler)
    app.add_exception_handler(Exception, unexpected_error_handler)
    app.add_exception_handler(ClientNotFoundError, client_not_found_handler)
    app.add_exception_handler(ServiceNotFoundError, service_not_found_handler)
    app.add_exception_handler(VisitNotFoundError, visit_not_found_handler)
    app.add_exception_handler(InactiveUserError, forbidden_handler)
    app.add_exception_handler(InvalidUserRoleError, forbidden_handler)
    app.add_exception_handler(UserNotFoundError, user_not_found_handler)
    app.add_exception_handler(AdminRequiredError, forbidden_handler)
    app.add_exception_handler(OrganizationAccessDeniedError, forbidden_handler)
    # A profile that this deployment or organization may not use, and an alias
    # storage that does not exist yet. Both bodies are the fixed ones.
    app.add_exception_handler(CustomerProfileRefusedError, forbidden_handler)
    app.add_exception_handler(AliasStorageUnavailableError, service_unavailable_handler)
    app.add_exception_handler(AliasNicknameTakenError, nickname_in_use_handler)
    app.add_exception_handler(ReceiptNotFoundError, receipt_not_found_handler)
    app.add_exception_handler(ReceiptFileUnavailableError, receipt_file_not_found_handler)
    app.add_exception_handler(ReceiptConflictError, conflict_handler)
    app.add_exception_handler(ReceiptProtectionUnavailableError, service_unavailable_handler)
    app.add_exception_handler(ReceiptFileError, receipt_file_refused_handler)
    app.add_exception_handler(ReceiptRateLimitedError, rate_limited_handler)
    # PlatformAccessDeniedError is a subclass: the same 403, stated here so that a
    # change of the hierarchy cannot turn it into something else.
    app.add_exception_handler(PlatformAccessDeniedError, forbidden_handler)
    app.add_exception_handler(InputValidationError, input_validation_handler)
    app.add_exception_handler(RequestValidationError, input_validation_handler)
