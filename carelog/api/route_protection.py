"""Default deny route protection (SEC-V1-03).

Every route of the application must be protected, unless it is named in
PUBLIC_ROUTES. A route is protected when its dependency tree holds
get_current_access or get_security_context. The tree of the route is
inspected, so this does not depend on dependency_overrides: a test override
changes which function runs, not which function the route declares.

The application checks this when it starts and refuses to start when a route
is neither protected nor listed. A new route is therefore protected by
default, and a public route needs a reviewed line below.
"""

from fastapi.routing import iter_route_contexts

from carelog.api.dependencies import get_current_access
from carelog.api.dependencies import get_security_context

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
    # Logout reads the session cookie itself and always succeeds, so a client
    # with an expired or revoked session can still clear its cookie.
    ("POST", "/api/v1/auth/logout"),
)

PROTECTION_CALLABLES = (get_current_access, get_security_context)

UNPROTECTED_ROUTES_MESSAGE = "unprotected routes: "


class UnprotectedRoutesError(Exception):
    """A route is neither protected nor listed as public.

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
    """Return the (method, path) pairs that are neither protected nor public."""
    found = []
    # FastAPI includes a router lazily, so app.routes holds a placeholder for
    # it. iter_route_contexts is the walk that FastAPI itself uses for the
    # OpenAPI schema: it gives every route with its full path and with the
    # dependencies of the routers it was included through.
    for route in iter_route_contexts(app.routes):
        dependant = getattr(route, "dependant", None)
        if dependant is not None:
            if _has_protection(dependant):
                continue

        path = route.path
        if path is None:
            path = ""
        for method in _route_methods(route):
            if (method, path) not in PUBLIC_ROUTES:
                found.append((method, path))
    return found


def require_protected_routes(app) -> None:
    """Raise UnprotectedRoutesError unless every route is protected or public."""
    found = find_unprotected_routes(app)
    if len(found) > 0:
        raise UnprotectedRoutesError(tuple(found))


def _has_protection(dependant) -> bool:
    # The dependency tree is walked with a plain loop and a stack, so a deep
    # tree cannot reach the recursion limit.
    pending = [dependant]
    while len(pending) > 0:
        current = pending.pop()
        for protection in PROTECTION_CALLABLES:
            if current.call is protection:
                return True
        for child in current.dependencies:
            pending.append(child)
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
