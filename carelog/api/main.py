from contextlib import asynccontextmanager

import anyio.to_thread
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from carelog.api.auth_errors import SecurityRuntimeUnavailableError
from carelog.api.csrf_protection import CookieCsrfMiddleware
from carelog.api.http_security import HttpSecurityMiddleware
from carelog.api.routers.health import router
from carelog.api.route_protection import require_protected_routes
from carelog.api.security_runtime import RUNTIME_ATTRIBUTE
from carelog.api.security_runtime import SecurityRuntime
from carelog.api.session_transport import load_allowed_origins
from carelog.api.v1.router import router as v1_router
from carelog.api.errors import register_exception_handlers
from carelog.api.startup_gate import StartupGateMiddleware
from carelog.api.startup_gate import record_startup_check
from carelog.config.http_settings import load_http_limits
from carelog.config.errors import ConfigurationError
from carelog.config.runtime_mode import get_runtime_mode
from carelog.config.runtime_mode import is_production_mode
from carelog.config.startup import check_production_startup
from carelog.security.local_runtime import build_local_runtime_parts
from carelog.security.local_runtime import is_local_runtime_requested

CORS_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
CORS_HEADERS = ["Content-Type", "X-CSRF-Token", "X-Organization-Id"]


def apply_threadpool_limit() -> None:
    # Synchronous endpoints (Argon2id, database work) run in the threadpool.
    # This bounds how many run at the same time. The bound is validated and
    # a bad value stops the start.
    limits = load_http_limits()
    limiter = anyio.to_thread.current_default_thread_limiter()
    limiter.total_tokens = limits.threadpool_size


@asynccontextmanager
async def lifespan(app: FastAPI):
    # The startup security gate runs here and not at import time. In
    # production it refuses to start unless every check passes. The result is
    # recorded for StartupGateMiddleware, which also guards every request.
    record_startup_check(app, False)
    mode = check_production_startup()

    # Default deny: no route may be neither protected nor listed as public.
    require_protected_routes(app)
    apply_threadpool_limit()

    # Development and test only, on request: the local security runtime
    # (carelog/security/local_runtime.py). It is never built in production
    # or staging, and a failed check stops the start.
    if not is_production_mode(mode):
        install_local_runtime(app)

    # Only a passed production check is recorded, so a flag recorded in
    # development can never let a later production request through.
    if is_production_mode(mode):
        record_startup_check(app, True)
    yield
    record_startup_check(app, False)


def install_local_runtime(app: FastAPI) -> None:
    # Builds the runtime only when CARELOG_LOCAL_RUNTIME asks for it. Every
    # capability account is checked first; any error stops the start.
    if not is_local_runtime_requested():
        return
    parts = build_local_runtime_parts()
    runtime = SecurityRuntime(allowed_origins=load_allowed_origins(), **parts)
    setattr(app.state, RUNTIME_ATTRIBUTE, runtime)


def read_cors_origins() -> list:
    # The exact configured origins. Empty (the default) means that no
    # cross-origin access is allowed. A bad setting also gives an empty list:
    # production refuses to start with it (see carelog/config/startup.py).
    origins = []
    try:
        configured = load_allowed_origins()
    except SecurityRuntimeUnavailableError:
        configured = ()
    for origin in configured:
        origins.append(origin)
    return origins


def build_documentation_options() -> dict:
    # Production and staging have no interactive documentation at all. An
    # unreadable mode is handled like production. The middleware also answers
    # 404 for the documentation paths in every request, as a second layer.
    production = True
    try:
        production = is_production_mode(get_runtime_mode())
    except ConfigurationError:
        production = True

    options = {}
    if production:
        options["docs_url"] = None
        options["redoc_url"] = None
        options["openapi_url"] = None
    return options


# debug stays off: no traceback is ever returned to a client.
app = FastAPI(
    title="CareLog API",
    version="1.0.0",
    lifespan=lifespan,
    debug=False,
    **build_documentation_options(),
)

# Turn service exceptions into HTTP error responses
# (see carelog/api/errors.py).

register_exception_handlers(app)

# The last middleware that is added is the outermost one. A request passes:
# the startup gate, the HTTP security checks (host, TLS, size, time, headers),
# CORS and then the Origin and CSRF check of cookie-authenticated requests.
cors_origins = read_cors_origins()
app.add_middleware(CookieCsrfMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=len(cors_origins) > 0,
    allow_methods=CORS_METHODS,
    allow_headers=CORS_HEADERS,
)
app.add_middleware(HttpSecurityMiddleware)
app.add_middleware(StartupGateMiddleware)

app.include_router(router)
app.include_router(v1_router)
