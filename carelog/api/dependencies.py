"""Authentication dependencies of the API (SEC-V1-03).

The identity of a request comes only from a server side session that the
session cookie names. Nothing about the identity, a role or an organization is
read from a header, the body or the query. The runtime mode, the .env file and
CARELOG_DEV_* variables play no part here.
"""

from fastapi import Depends, Request

from carelog.api.auth_errors import AuthenticationRequiredError
from carelog.api.security_runtime import SecurityRuntime
from carelog.api.security_runtime import get_security_runtime
from carelog.api.session_transport import read_session_token
from carelog.api.session_transport import verify_csrf
from carelog.api.session_transport import verify_origin
from carelog.security.security_context import SecurityContext
from carelog.security.security_context import establish_security_context
from carelog.services.authorization import OrganizationAccess
from carelog.services.exceptions import InputValidationError

ORGANIZATION_HEADER = "x-organization-id"
MAX_ORGANIZATION_ID_LENGTH = 10


def require_csrf(
    request: Request,
    runtime: SecurityRuntime = Depends(get_security_runtime),
) -> None:
    # For the unsafe methods of the authentication endpoints: the Origin
    # header must be allowed and the CSRF cookie must equal the CSRF header.
    verify_origin(request, runtime.allowed_origins)
    verify_csrf(request)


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
