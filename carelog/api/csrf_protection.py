"""Central Origin and CSRF protection of cookie-authenticated requests.

A browser sends cookies by itself, so an unsafe request (not GET, HEAD or
OPTIONS) that rides on a cookie needs the Origin check and the CSRF token. This
plain ASGI middleware enforces both for every such request, in one place:

- the request carries the session cookie, the MFA cookie or one of the three
  process cookies of the account lifecycle (activation, recovery, step-up), or
- the request targets an authentication path (/api/v1/auth/), login included.

Every pre-authentication endpoint of the account lifecycle (the password reset
request included, which has no cookie at all) is under /api/v1/auth/, so it is
covered by the path rule. The endpoints outside that prefix (the invitations of
an organization and the organization provisioning) need the session cookie,
and the provisioning also carries the step-up cookie, so the cookie rule covers
them.

A request without these cookies that is not an authentication request is not
cookie-authenticated: it has no way to authenticate, so the service answers it
with 401. The checks themselves are the functions of session_transport.

A refusal is the same 403 as the CrossSiteRequestError handler.
"""

import logging

from fastapi import Request
from fastapi.responses import JSONResponse

from carelog.api.auth_errors import CrossSiteRequestError
from carelog.api.auth_errors import SecurityRuntimeUnavailableError
from carelog.api.errors import NO_STORE_HEADERS
from carelog.api.errors import service_unavailable_response
from carelog.api.http_security import routed_path
from carelog.api.security_runtime import resolve_allowed_origins
from carelog.api.session_transport import SAFE_METHODS
from carelog.api.session_transport import read_activation_token
from carelog.api.session_transport import read_mfa_token
from carelog.api.session_transport import read_recovery_token
from carelog.api.session_transport import read_session_token
from carelog.api.session_transport import read_step_up_token
from carelog.api.session_transport import verify_csrf
from carelog.api.session_transport import verify_origin

logger = logging.getLogger(__name__)

AUTH_PATH = "/api/v1/auth"
AUTH_PATH_PREFIX = "/api/v1/auth/"


def needs_cross_site_check(scope) -> bool:
    """Tell whether an HTTP request must pass the Origin and CSRF checks."""
    method = str(scope.get("method", "")).upper()
    if method in SAFE_METHODS:
        return False

    # The routed path (without the root_path) is the one that the router uses.
    path = routed_path(scope)
    if path == AUTH_PATH:
        return True
    if path.startswith(AUTH_PATH_PREFIX):
        return True

    request = Request(scope)
    if read_session_token(request) is not None:
        return True
    if read_mfa_token(request) is not None:
        return True
    if read_activation_token(request) is not None:
        return True
    if read_recovery_token(request) is not None:
        return True
    if read_step_up_token(request) is not None:
        return True
    return False


class CookieCsrfMiddleware:
    """Refuses an unsafe cookie-authenticated request without Origin and CSRF."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        if not needs_cross_site_check(scope):
            await self.app(scope, receive, send)
            return

        response = None
        request = Request(scope)
        try:
            allowed_origins = resolve_allowed_origins(scope["app"])
            verify_origin(request, allowed_origins)
            verify_csrf(request)
        except CrossSiteRequestError as error:
            logger.warning("Request rejected: %s", type(error).__name__)
            response = JSONResponse(
                status_code=403,
                content={"detail": "Forbidden"},
                headers=NO_STORE_HEADERS,
            )
        except SecurityRuntimeUnavailableError as error:
            logger.error("Request failed: %s", type(error).__name__)
            response = service_unavailable_response()

        if response is not None:
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)
