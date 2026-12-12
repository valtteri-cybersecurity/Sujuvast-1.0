"""HTTP security middleware (SEC-V1-03).

Plain ASGI middleware, so it does not change how exceptions or dependencies
behave. Only "http" scopes are touched: the lifespan scope always passes. The
runtime mode and every setting are read again for every request, and nothing
is kept in module state.

For every HTTP request, in this order:

1. The Host header must be one of the allowed hosts (CARELOG_ALLOWED_HOSTS).
2. In production and staging the request must use TLS. A scheme or the
   X-Forwarded-Proto header of a proxy counts only when the peer address is
   inside CARELOG_TRUSTED_PROXY_CIDRS.
3. In production and staging /docs, /redoc and /openapi.json do not exist.
4. The body is limited by the Content-Length header and again while it is
   streamed, and the whole request has a time budget. The time budget of the
   database work (carelog.config.operation_budget) ends HTTP_RESPONSE_MARGIN_SECONDS
   before it and is ended at once when the request times out. A timed out
   unsafe request (not GET, HEAD or OPTIONS) is answered "Outcome unknown":
   its work may have been committed.
5. Every response carries the security headers, and every response under /api/
   is marked no-store.

A refusal never says why. Nothing of the request, a setting or a cookie is put
into a response or a log.

Path checks use the routed path (the path without the ASGI root_path), because
that is the path that the router matches.

The peer address and the scheme that this module sees must be the real ones of
the connection. uvicorn rewrites them from X-Forwarded-For and
X-Forwarded-Proto before the application runs, unless it is started with
--no-proxy-headers (its default trusts 127.0.0.1 and ::1, and the
FORWARDED_ALLOW_IPS variable widens that). Production and staging must start
uvicorn with --no-proxy-headers and --no-server-header and rely only on
CARELOG_TRUSTED_PROXY_CIDRS. The startup check refuses to start when
FORWARDED_ALLOW_IPS is set.
"""

import asyncio

from fastapi.responses import JSONResponse
from starlette._utils import get_route_path
from starlette.datastructures import Headers
from starlette.datastructures import MutableHeaders

from carelog.api.auth_errors import SecurityRuntimeUnavailableError
from carelog.api.client_source import is_forwarded_https
from carelog.api.client_source import load_trusted_proxy_networks
from carelog.config.errors import ConfigurationError
from carelog.config.http_settings import load_http_limits
from carelog.config.http_settings import normalize_request_host
from carelog.config.http_settings import resolve_allowed_hosts
from carelog.config.operation_budget import OperationBudget
from carelog.config.operation_budget import get_request_budget_seconds
from carelog.config.operation_budget import install_budget
from carelog.config.operation_budget import remove_budget
from carelog.config.runtime_mode import get_runtime_mode
from carelog.config.runtime_mode import is_production_mode

BAD_REQUEST_DETAIL = "Bad request"
NOT_FOUND_DETAIL = "Not Found"
TOO_LARGE_DETAIL = "Request too large"
UNAVAILABLE_DETAIL = "Service unavailable"
OUTCOME_UNKNOWN_DETAIL = "Outcome unknown"

# The methods whose timed out request changed nothing by contract.
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")

DOCUMENTATION_PATHS = (
    "/docs",
    "/docs/oauth2-redirect",
    "/redoc",
    "/openapi.json",
)

API_PREFIX = "/api/"
MAX_CONTENT_LENGTH_DIGITS = 12

# Set on every response. The Content-Security-Policy is set too, except for the
# interactive docs of development and test, which need to load their page.
STATIC_SECURITY_HEADERS = (
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    (
        "Permissions-Policy",
        "accelerometer=(), camera=(), geolocation=(), gyroscope=(), "
        "magnetometer=(), microphone=(), payment=(), usb=()",
    ),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
)
CONTENT_SECURITY_POLICY = "default-src 'none'; frame-ancestors 'none'"
STRICT_TRANSPORT_SECURITY = "max-age=31536000; includeSubDomains"


class RequestBodyTooLargeError(Exception):
    """The streamed request body is larger than the limit."""


class _RequestState:
    """What happened during one request."""

    def __init__(self) -> None:
        self.received_bytes = 0
        self.too_large = False
        self.response_started = False


# MODE AND HEADERS


def _is_production() -> bool:
    # An unreadable mode is handled like production: the strict side.
    mode = None
    try:
        mode = get_runtime_mode()
    except ConfigurationError:
        mode = None
    if mode is None:
        return True
    return is_production_mode(mode)


def add_security_headers(message: dict, path: str, production: bool) -> None:
    """Set the security headers on a response start message."""
    if "headers" not in message:
        message["headers"] = []
    headers = MutableHeaders(scope=message)

    # The server name is not for the client.
    if "server" in headers:
        del headers["server"]

    for name, value in STATIC_SECURITY_HEADERS:
        headers[name] = value

    if production or path not in DOCUMENTATION_PATHS:
        headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
    if production:
        headers["Strict-Transport-Security"] = STRICT_TRANSPORT_SECURITY

    if path.startswith(API_PREFIX):
        # A stricter value that is already set stays.
        existing = headers.get("cache-control")
        if existing is None:
            headers["Cache-Control"] = "no-store"
        elif "no-store" not in existing.lower():
            headers["Cache-Control"] = "no-store"
        headers["Pragma"] = "no-cache"


def routed_path(scope) -> str:
    """Return the path that the router matches: the path minus the root_path."""
    if "path" not in scope:
        return ""
    return get_route_path(scope)


def build_security_headers(scope) -> dict:
    """Return the security headers for the request of a scope, as a dict.

    For a response that is sent outside this middleware, such as the answer of
    the catch-all 500 handler, which the server error middleware sends directly.
    """
    message = {"type": "http.response.start", "headers": []}
    add_security_headers(message, routed_path(scope), _is_production())

    result = {}
    for raw_name, raw_value in message["headers"]:
        result[raw_name.decode("latin-1")] = raw_value.decode("latin-1")
    return result


async def send_refusal(scope, receive, send, status_code: int, detail: str) -> None:
    """Answer the request with a generic JSON body and the security headers."""
    path = routed_path(scope)
    production = _is_production()
    response = JSONResponse(status_code=status_code, content={"detail": detail})

    async def header_send(message) -> None:
        if message["type"] == "http.response.start":
            add_security_headers(message, path, production)
        await send(message)

    await response(scope, receive, header_send)


# CHECKS


def _host_is_allowed(scope, production: bool) -> bool:
    allowed = None
    try:
        allowed = resolve_allowed_hosts(production)
    except ConfigurationError:
        allowed = None
    if allowed is None:
        return False

    values = Headers(scope=scope).getlist("host")
    if len(values) != 1:
        return False
    host = normalize_request_host(values[0])
    if host is None:
        return False
    return host in allowed


def _scheme_is_secure(scope) -> bool:
    if scope.get("scheme") == "https":
        return True

    # The forwarding header counts only for a trusted proxy.
    networks = None
    try:
        networks = load_trusted_proxy_networks()
    except SecurityRuntimeUnavailableError:
        networks = None
    if networks is None:
        return False
    if len(networks) == 0:
        return False

    if not is_forwarded_https(scope, networks):
        return False

    scope["scheme"] = "https"
    return True


def _check_content_length(scope, max_body_bytes: int) -> int | None:
    """Return the refusal status of the Content-Length header, or None."""
    values = Headers(scope=scope).getlist("content-length")
    if len(values) == 0:
        return None
    if len(values) > 1:
        return 400

    text = values[0].strip()
    if text == "":
        return 400
    if len(text) > MAX_CONTENT_LENGTH_DIGITS:
        return 400
    if not text.isascii():
        return 400
    if not text.isdecimal():
        return 400
    if int(text) > max_body_bytes:
        return 413
    return None


class HttpSecurityMiddleware:
    """Host, TLS, size, time and header protection of every HTTP request."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        production = _is_production()
        path = routed_path(scope)

        if not _host_is_allowed(scope, production):
            await send_refusal(scope, receive, send, 400, BAD_REQUEST_DETAIL)
            return

        if production:
            if not _scheme_is_secure(scope):
                await send_refusal(scope, receive, send, 400, BAD_REQUEST_DETAIL)
                return
            if path in DOCUMENTATION_PATHS:
                await send_refusal(scope, receive, send, 404, NOT_FOUND_DETAIL)
                return

        limits = None
        try:
            limits = load_http_limits()
        except ConfigurationError:
            limits = None
        if limits is None:
            await send_refusal(scope, receive, send, 503, UNAVAILABLE_DETAIL)
            return

        refusal = _check_content_length(scope, limits.max_body_bytes)
        if refusal == 413:
            await send_refusal(scope, receive, send, 413, TOO_LARGE_DETAIL)
            return
        if refusal is not None:
            await send_refusal(scope, receive, send, 400, BAD_REQUEST_DETAIL)
            return

        await self._run_limited(
            scope,
            receive,
            send,
            path,
            production,
            limits.max_body_bytes,
            limits.request_timeout_seconds,
        )

    async def _run_limited(
        self,
        scope,
        receive,
        send,
        path: str,
        production: bool,
        max_body_bytes: int,
        timeout_seconds: int,
    ) -> None:
        state = _RequestState()

        async def limited_receive():
            message = await receive()
            if message["type"] == "http.request":
                body = message.get("body", b"")
                state.received_bytes = state.received_bytes + len(body)
                if state.received_bytes > max_body_bytes:
                    state.too_large = True
                    raise RequestBodyTooLargeError()
            return message

        async def guarded_send(message) -> None:
            # After the limit was hit, only the 413 below is answered.
            if state.too_large:
                return
            if message["type"] == "http.response.start":
                state.response_started = True
                add_security_headers(message, path, production)
            await send(message)

        # The time budget of the database work of this request
        # (SEC-V1-04D-R4B). anyio copies the context into the worker threads
        # of the synchronous dependencies and endpoints, so they see the same
        # budget object.
        budget = OperationBudget(get_request_budget_seconds(timeout_seconds))
        budget_token = install_budget(budget)

        timed_out = False
        try:
            try:
                await asyncio.wait_for(
                    self.app(scope, limited_receive, guarded_send),
                    timeout_seconds,
                )
            except TimeoutError:
                timed_out = True
                # A worker thread that still runs sends no new statement and
                # no commit.
                budget.expire()
            except Exception:
                # The application turns the broken body read into its own error.
                # That answer is dropped, so a body that is too large is always
                # a 413. Every other error goes on.
                if not state.too_large:
                    raise
        finally:
            remove_budget(budget_token)

        if timed_out:
            # Nothing can be added to an answer that has started.
            if not state.response_started:
                detail = UNAVAILABLE_DETAIL
                if scope.get("method") not in SAFE_METHODS:
                    # The work may have been committed before the deadline.
                    detail = OUTCOME_UNKNOWN_DETAIL
                await send_refusal(scope, receive, send, 503, detail)
            return

        if state.too_large:
            if not state.response_started:
                await send_refusal(scope, receive, send, 413, TOO_LARGE_DETAIL)
