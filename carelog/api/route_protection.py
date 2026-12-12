"""Default deny route protection (SEC-V1-03, SEC-V1-04).

Every route of the application must be protected, unless it is named in
PUBLIC_ROUTES or in TOKEN_ROUTES. A route is protected when its dependency tree
holds get_current_access or get_security_context. The tree of the route is
inspected, so this does not depend on dependency_overrides: a test override
changes which function runs, not which function the route declares.

There are three classes of route:

- protected: a session (get_security_context) or an organization access
  (get_current_access) is in the tree of the route.
- public: named in PUBLIC_ROUTES, each with its reason. Keep this minimal.
- token route: named in TOKEN_ROUTES. These are the steps of the account
  lifecycle for a person that has no session yet (an invitation, an activation
  process, a password reset, the restricted recovery). A token route is
  accepted only if its tree holds exactly the token dependency that
  TOKEN_ROUTES names for it AND require_csrf, and it is a POST route under
  /api/v1/auth/ without a path parameter. A token dependency on a route that
  TOKEN_ROUTES does not name, or a second token dependency, is an error too, so
  a token route cannot appear, lose its check or borrow another check without
  a reviewed change here.

The application checks this when it starts and refuses to start when a route
is none of these. A new route is therefore protected by default, and a public
or token route needs a reviewed line below.
"""

from fastapi.routing import iter_route_contexts

from carelog.api.dependencies import get_current_access
from carelog.api.dependencies import get_security_context
from carelog.api.dependencies import require_activation_cookie
from carelog.api.dependencies import require_csrf
from carelog.api.dependencies import require_invitation_token
from carelog.api.dependencies import require_mfa_challenge_cookie
from carelog.api.dependencies import require_recovery_cookie
from carelog.api.dependencies import require_reset_token

# Every public (method, path) pair, each with its reason. Keep this minimal.
PUBLIC_ROUTES = (
    # Liveness and readiness probes of the platform. They return fixed bodies
    # and no data of any user.
    ("GET", "/health"),
    ("GET", "/ready"),
    # The interactive documentation. FastAPI creates these routes itself, and
    # HttpSecurityMiddleware answers 404 for them in production and staging.
    ("GET", "/openapi.json"),
    ("GET", "/docs"),
    ("GET", "/docs/oauth2-redirect"),
    ("GET", "/redoc"),
    # Authentication endpoints that cannot need a session: they issue a CSRF
    # cookie or create the session. Each has its own checks (CSRF token,
    # Origin, rate limit, MFA challenge cookie).
    ("GET", "/api/v1/auth/csrf"),
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/mfa"),
    # Logout reads the session cookie itself, so a client with an expired or
    # revoked session can still clear its cookie. It answers 204 and deletes
    # the cookie only when the revocation is confirmed; a database failure is
    # a 503 that keeps the cookie, so the client can repeat the logout.
    ("POST", "/api/v1/auth/logout"),
    # The request for a password reset (SEC-V1-04). The person has no session
    # and no token yet: the address is the only input. The answer is always the
    # same 202, whether the address has an account or not, and the endpoint
    # has its own checks (CSRF token, Origin, the rate limit
    # "password_reset_request" before any lookup, a fixed response time).
    ("POST", "/api/v1/auth/password-reset/request"),
)

# The token routes of the account lifecycle (SEC-V1-04): the route, and the one
# token dependency that it must have. Each dependency checks the presence and
# the shape of its token before any database work, and the service behind the
# route does the authoritative check.
TOKEN_ROUTES = {
    # What an emailed invitation is for (a read, the token is in the body).
    ("POST", "/api/v1/auth/invitations/inspect"): require_invitation_token,
    ("POST", "/api/v1/auth/invitations/redeem"): require_invitation_token,
    ("POST", "/api/v1/auth/password-reset/complete"): require_reset_token,
    ("POST", "/api/v1/auth/activation/authenticator"): require_activation_cookie,
    ("POST", "/api/v1/auth/activation/complete"): require_activation_cookie,
    ("POST", "/api/v1/auth/mfa/recovery"): require_mfa_challenge_cookie,
    ("POST", "/api/v1/auth/recovery/authenticator"): require_recovery_cookie,
    ("POST", "/api/v1/auth/recovery/complete"): require_recovery_cookie,
}

TOKEN_DEPENDENCIES = (
    require_invitation_token,
    require_reset_token,
    require_activation_cookie,
    require_recovery_cookie,
    require_mfa_challenge_cookie,
)

TOKEN_ROUTE_PREFIX = "/api/v1/auth/"

PROTECTION_CALLABLES = (get_current_access, get_security_context)

UNPROTECTED_ROUTES_MESSAGE = "unprotected routes: "


class UnprotectedRoutesError(Exception):
    """A route is neither protected, public nor a valid token route.

    The message holds method and path of the routes only. Both come from the
    code, never from a request.
    """

    def __init__(self, routes: tuple) -> None:
        parts = []
        for method, path in routes:
            parts.append(method + " " + path)
        super().__init__(UNPROTECTED_ROUTES_MESSAGE + ", ".join(parts))
        self.routes = tuple(routes)


def find_unprotected_routes(app) -> list:
    """Return the (method, path) pairs that are not protected, public or token."""
    found = []
    # FastAPI includes a router lazily, so app.routes holds a placeholder for
    # it. iter_route_contexts is the walk that FastAPI itself uses for the
    # OpenAPI schema: it gives every route with its full path and with the
    # dependencies of the routers it was included through.
    for route in iter_route_contexts(app.routes):
        dependant = getattr(route, "dependant", None)
        calls = []
        if dependant is not None:
            calls = _collect_calls(dependant)
        used_tokens = _find_token_dependencies(calls)

        path = route.path
        if path is None:
            path = ""
        for method in _route_methods(route):
            if len(used_tokens) > 0:
                # A token dependency makes the route a token route, and only
                # a reviewed one is accepted.
                if not _is_valid_token_route(method, path, used_tokens, calls):
                    found.append((method, path))
                continue
            if _has_protection(calls):
                continue
            if (method, path) not in PUBLIC_ROUTES:
                found.append((method, path))
    return found


def require_protected_routes(app) -> None:
    """Raise UnprotectedRoutesError unless every route is protected or listed."""
    found = find_unprotected_routes(app)
    if len(found) > 0:
        raise UnprotectedRoutesError(tuple(found))


def _collect_calls(dependant) -> list:
    # The dependency tree is walked with a plain loop and a stack, so a deep
    # tree cannot reach the recursion limit.
    calls = []
    pending = [dependant]
    while len(pending) > 0:
        current = pending.pop()
        calls.append(current.call)
        for child in current.dependencies:
            pending.append(child)
    return calls


def _has_protection(calls: list) -> bool:
    for call in calls:
        for protection in PROTECTION_CALLABLES:
            if call is protection:
                return True
    return False


def _find_token_dependencies(calls: list) -> list:
    # The token dependencies of the tree, each one once.
    used = []
    for call in calls:
        for token_dependency in TOKEN_DEPENDENCIES:
            if call is token_dependency:
                already = False
                for known in used:
                    if known is token_dependency:
                        already = True
                if not already:
                    used.append(token_dependency)
    return used


def _is_valid_token_route(method: str, path: str, used_tokens: list, calls: list) -> bool:
    expected = TOKEN_ROUTES.get((method, path))
    if expected is None:
        return False
    # Exactly the mapped dependency, and no other token dependency.
    if len(used_tokens) != 1:
        return False
    if used_tokens[0] is not expected:
        return False
    if method != "POST":
        return False
    if not path.startswith(TOKEN_ROUTE_PREFIX):
        return False
    if "{" in path:
        return False

    # The pre-authentication request needs the Origin and CSRF check on the
    # route itself, besides the central middleware.
    for call in calls:
        if call is require_csrf:
            return True
    return False


def _route_methods(route) -> list:
    methods = route.methods
    if methods is None:
        # For example a mounted application: every method is possible.
        return ["*"]

    result = []
    for method in sorted(methods):
        # Starlette adds HEAD to every GET route by itself.
        if method == "HEAD":
            if "GET" in methods:
                continue
        result.append(method)
    if len(result) == 0:
        return ["*"]
    return result
