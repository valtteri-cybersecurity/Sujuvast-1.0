"""Authentication dependencies of the API (SEC-V1-03).

The identity of a request comes only from a server side session that the
session cookie names. Nothing about the identity, a role or an organization is
read from a header, the body or the query. The runtime mode, the .env file and
CARELOG_DEV_* variables play no part here.
"""

from typing import Annotated

from fastapi import Depends, Request

from carelog.api.auth_errors import AuthenticationFailedError
from carelog.api.auth_errors import AuthenticationRequiredError
from carelog.api.security_runtime import SecurityRuntime
from carelog.api.security_runtime import get_security_runtime
from carelog.api.session_transport import ACTIVATION_COOKIE_NAME
from carelog.api.session_transport import MFA_COOKIE_NAME
from carelog.api.session_transport import RECOVERY_COOKIE_NAME
from carelog.api.session_transport import read_activation_token
from carelog.api.session_transport import read_mfa_token
from carelog.api.session_transport import read_recovery_token
from carelog.api.session_transport import read_session_token
from carelog.api.session_transport import read_step_up_token
from carelog.api.session_transport import verify_csrf
from carelog.api.session_transport import verify_origin
from carelog.notifications.provider import is_valid_link_token
from carelog.security.security_context import SecurityContext
from carelog.security.security_context import establish_security_context
from carelog.services.authorization import OrganizationAccess
from carelog.services.exceptions import InputValidationError
from carelog.services.exceptions import StepUpRequiredError

ORGANIZATION_HEADER = "x-organization-id"
MAX_ORGANIZATION_ID_LENGTH = 10

# The names of the fields of a request body that carry an emailed token. They
# are read once, from the JSON body, and never from the URL or a header.
INVITATION_TOKEN_FIELD = "invitation_token"
RESET_TOKEN_FIELD = "reset_token"

STEP_UP_REQUIRED_MESSAGE = "Step-up required"


def require_csrf(
    request: Request,
    runtime: SecurityRuntime = Depends(get_security_runtime),
) -> None:
    # For the unsafe methods of the authentication endpoints: the Origin
    # header must be allowed and the CSRF cookie must equal the CSRF header.
    verify_origin(request, runtime.allowed_origins)
    verify_csrf(request)


# TOKEN DEPENDENCIES (SEC-V1-04)
#
# A token route is a route of the account lifecycle that no session protects: a
# person who has no session yet (or has lost the second factor) proves the
# right to the step with a token. The token dependencies below check only that
# the token is present and has the exact shape of a token that this server
# makes (43 characters of the base64url alphabet). That check needs no runtime
# and no database, and a request that fails it is answered with the one
# uniform 401 before any database work. The service then decides: it hashes the
# token, passes the rate limit and reads the record.
#
# Each token dependency has its own function, so route_protection.TOKEN_ROUTES
# can name the exact one that a route must use. A token that arrives in the
# wrong place is not read: an emailed token is read from the JSON body only,
# and a process token from its own cookie only.


async def require_invitation_token(request: Request) -> str:
    # The emailed invitation token, from the JSON body. An asynchronous function
    # on purpose: it only reads the body that the framework already holds, and
    # does no blocking work.
    return await _read_body_token(request, INVITATION_TOKEN_FIELD)


async def require_reset_token(request: Request) -> str:
    # The emailed password reset token, from the JSON body.
    return await _read_body_token(request, RESET_TOKEN_FIELD)


def require_activation_cookie(request: Request) -> str:
    # The activation process token, from its cookie only.
    return _require_cookie_token(read_activation_token(request), ACTIVATION_COOKIE_NAME)


def require_recovery_cookie(request: Request) -> str:
    # The recovery proof token, from its cookie only.
    return _require_cookie_token(read_recovery_token(request), RECOVERY_COOKIE_NAME)


def require_mfa_challenge_cookie(request: Request) -> str:
    # The login challenge token, from its cookie only. It is the proof that the
    # password step was passed.
    return _require_cookie_token(read_mfa_token(request), MFA_COOKIE_NAME)


def require_step_up_token(request: Request) -> str:
    # The step-up proof token, from its cookie only. A missing or malformed
    # proof means that the person has to prove again (403 "Step-up required"),
    # not that the session is lost.
    token = read_step_up_token(request)
    if token is None:
        raise StepUpRequiredError(STEP_UP_REQUIRED_MESSAGE)
    if not is_valid_link_token(token):
        raise StepUpRequiredError(STEP_UP_REQUIRED_MESSAGE)
    return token


def read_optional_step_up_token(request: Request) -> str | None:
    # For a route that needs a proof only for a first request: a replay of an
    # earlier request needs none. The service decides; a value that is not the
    # shape of a token is passed on as it is and refused there.
    return read_step_up_token(request)


def _require_cookie_token(token: str | None, cookie_name: str) -> str:
    # A missing or malformed cookie value is useless: the answer deletes it.
    if token is None:
        raise AuthenticationFailedError((cookie_name,))
    if not is_valid_link_token(token):
        raise AuthenticationFailedError((cookie_name,))
    return token


async def _read_body_token(request: Request, field_name: str) -> str:
    body = None
    failed = False
    try:
        body = await request.json()
    except ValueError:
        # Includes the JSON decoding error and the text decoding error.
        failed = True

    # Raise here, outside of the except block.
    if failed:
        raise InputValidationError("Invalid input")
    if type(body) is not dict:
        raise InputValidationError("Invalid input")

    token = body.get(field_name)
    if not is_valid_link_token(token):
        raise AuthenticationFailedError()
    return token


def get_security_context(request: Request) -> SecurityContext:
    # A synchronous dependency: it runs in the threadpool, so the blocking
    # database call never runs on the event loop.
    #
    # The cookie is read first. A request without a session is a plain 401 and
    # needs no runtime. The runtime is looked up only for a request that has a
    # token, and an unavailable runtime or database is a 503, never a success.
    token = read_session_token(request)
    if token is None:
        raise AuthenticationRequiredError()

    runtime = get_security_runtime(request)
    outcome = establish_security_context(
        token,
        runtime.auth_connect,
        runtime.session_policy,
        runtime.clock,
        required_assurance=runtime.session_policy.minimum_issue_assurance,
    )

    if outcome.context is None:
        # The reason is internal. Every refusal looks the same.
        raise AuthenticationRequiredError()
    return outcome.context


# The validated session as a typed dependency: a route that names it is a
# session route for route_protection (the tree holds get_security_context). The
# alias lets a router annotate the context without importing a security type.
SessionContext = Annotated[SecurityContext, Depends(get_security_context)]


def get_current_access(
    request: Request,
    context: SecurityContext = Depends(get_security_context),
) -> OrganizationAccess:
    # The header only SELECTS an organization. It proves nothing: the service
    # layer checks the active membership of the user inside its own
    # transaction (authorize_read and authorize_write).
    values = request.headers.getlist(ORGANIZATION_HEADER)
    if len(values) != 1:
        raise InputValidationError("Invalid input")

    organization_id = _parse_organization_id(values[0])
    return OrganizationAccess(context, organization_id)


def _parse_organization_id(text: str) -> int:
    if len(text) == 0:
        raise InputValidationError("Invalid input")
    if len(text) > MAX_ORGANIZATION_ID_LENGTH:
        raise InputValidationError("Invalid input")
    if not text.isascii():
        raise InputValidationError("Invalid input")
    if not text.isdecimal():
        raise InputValidationError("Invalid input")

    organization_id = int(text)
    if organization_id < 1:
        raise InputValidationError("Invalid input")
    return organization_id
