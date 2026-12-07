"""Tests that fail when a security control is removed (SEC-V1-03).

The HTTP tests of test_auth_http_flow.py, test_api_protection_http.py and
test_auth_failures_http.py show the behavior on a real database. This module
adds fast guards that need no database, in two kinds:

- static guards read the source of the API layer and check the structure that
  the protection depends on (which function creates a session cookie, which
  name may not appear, which endpoint may be asynchronous)
- runtime guards use an offline runtime (every connection fails) to show that a
  request is stopped by the protection BEFORE any database work: a missing CSRF
  token, a foreign Origin, a missing session

Every test names the removal that it detects.
"""

import ast
import inspect
from pathlib import Path

import pytest
from fastapi import Depends
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts

import carelog.api.main as main_module
from carelog.api.dependencies import get_current_access
from carelog.api.dependencies import get_security_context
from carelog.api.dependencies import require_csrf
from carelog.api.auth_errors import AuthenticationRequiredError
from carelog.api.auth_errors import CrossSiteRequestError
from carelog.api.auth_errors import SecurityRuntimeUnavailableError
from carelog.api.main import app
from carelog.api.route_protection import PUBLIC_ROUTES
from carelog.api.route_protection import UnprotectedRoutesError
from carelog.api.route_protection import find_unprotected_routes
from carelog.api.route_protection import require_protected_routes
from carelog.api.session_transport import CSRF_COOKIE_NAME
from carelog.api.session_transport import MFA_COOKIE_NAME
from carelog.api.session_transport import SESSION_COOKIE_NAME
from carelog.config.errors import CredentialError
from carelog.config.errors import DatabaseConnectionError
from carelog.security.authentication_gate import AuthenticationRateLimitedError
from carelog.security.password_authentication import AuthenticationUnavailableError
from carelog.security.rate_limiter import StoreCommitUnknownError
from carelog.security.rate_limiter import StoreConflictError
from carelog.security.rate_limiter import StoreUnavailableError
from carelog.security.session_service import SessionUnavailableError
from carelog.services.authorization import CommitUnknownError
from tests.api.auth_http_support import FOREIGN_ORIGIN
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import build_route_cases
from tests.api.auth_http_support import offline_runtime
from tests.api.auth_http_support import PASSWORD

# Keeps the imported fixture in the namespace of this module
FIXTURES = (offline_runtime,)

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
API_DIRECTORY = REPOSITORY_ROOT / "carelog" / "api"
AUTH_ROUTER = API_DIRECTORY / "v1" / "routers" / "auth.py"
TRANSPORT_MODULE = API_DIRECTORY / "session_transport.py"

# Names that the HTTP layer must never use: they would let an endpoint check a
# password without the rate limiter, or issue a session without the second
# factor. Only the services (and the gate) may use them.
FORBIDDEN_API_NAMES = (
    "authenticate_password",
    "issue_session",
    "build_mfa_evidence",
)

# Headers that could carry an identity. The identity comes from the session only.
IDENTITY_HEADERS = (
    "x-user-id",
    "x-user",
    "x-role",
    "x-user-role",
    "remote-user",
    "x-forwarded-user",
    "x-authenticated-user",
)
DEVELOPMENT_IDENTITY_SETTINGS = (
    "CARELOG_DEV_USER_ID",
    "CARELOG_DEV_USER",
    "CARELOG_DEV_ROLE",
)

# Fields that no request body of the business API may have: they are set by the
# server or by a platform operator, never by a client.
FORBIDDEN_BODY_FIELDS = (
    "organization_id",
    "created_by_user_id",
    "password",
    "password_hash",
    "verifier",
    "is_active",
    "mfa_secret",
    "mfa_enabled",
    "auth_generation",
    "id",
    "created_at",
    "updated_at",
    "session",
    "token",
)

EXPECTED_MIDDLEWARE = (
    "StartupGateMiddleware",
    "HttpSecurityMiddleware",
    "CORSMiddleware",
    "CookieCsrfMiddleware",
)

FAKE_TOKEN = "A" * 43


# HELPERS


def parse_file(path):
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def api_files():
    return sorted(API_DIRECTORY.rglob("*.py"))


def referenced_names(tree):
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names.add(alias.name.split(".")[-1])
    return names


def string_constants(tree):
    values = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant):
            if isinstance(node.value, str):
                values.append(node.value)
    return values


def called_names(node):
    names = []
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            function = child.func
            if isinstance(function, ast.Name):
                names.append(function.id)
            elif isinstance(function, ast.Attribute):
                names.append(function.attr)
    return names


def find_function(tree, name):
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            if node.name == name:
                return node
    return None


def schema_references(node):
    # The models that an OpenAPI schema names, also in an optional body (anyOf)
    references = []
    if "$ref" in node:
        references.append(node["$ref"])
    for item in node.get("anyOf", []):
        if "$ref" in item:
            references.append(item["$ref"])
    return references


def dummy_ids():
    ids = {}
    for kind in ("client", "service", "trip", "visit", "note", "expense", "user"):
        ids[kind] = 1
    return ids


def unsafe_cases():
    cases = []
    for case in build_route_cases(dummy_ids()):
        if case.is_unsafe:
            cases.append(case)
    return cases


# A. ROUTE PROTECTION (default deny)


def test_the_application_has_no_unprotected_route():
    # Detects: a new route without a session dependency that is not reviewed
    assert find_unprotected_routes(app) == []
    require_protected_routes(app)


def test_the_route_guard_is_alive():
    # Detects: a guard that no longer finds an unprotected route
    probe = FastAPI()

    @probe.get("/open")
    def open_route():
        return {}

    @probe.get("/closed")
    def closed_route(access=Depends(get_current_access)):
        return {}

    @probe.get("/session-only")
    def session_route(context=Depends(get_security_context)):
        return {}

    @probe.get("/health")
    def health_route():
        return {}

    assert find_unprotected_routes(probe) == [("GET", "/open")]
    with pytest.raises(UnprotectedRoutesError) as caught:
        require_protected_routes(probe)
    assert caught.value.routes == (("GET", "/open"),)


def test_a_dependency_override_does_not_make_a_route_protected():
    # Detects: protection that depends on dependency_overrides
    probe = FastAPI()

    def open_dependency():
        return None

    @probe.get("/open")
    def open_route(value=Depends(open_dependency)):
        return {}

    probe.dependency_overrides[open_dependency] = get_security_context

    assert find_unprotected_routes(probe) == [("GET", "/open")]


def test_every_public_route_is_a_probe_documentation_or_authentication_route():
    # Detects: a business route added to the public list
    allowed_paths = (
        "/health",
        "/ready",
        "/openapi.json",
        "/docs",
        "/docs/oauth2-redirect",
        "/redoc",
    )
    for method, path in PUBLIC_ROUTES:
        assert method in ("GET", "POST")
        if path in allowed_paths:
            assert method == "GET"
        else:
            assert path.startswith("/api/v1/auth/")
        assert "*" not in path
        assert "{" not in path


def test_the_protection_dependencies_are_synchronous():
    # Detects: a blocking database call on the event loop
    assert not inspect.iscoroutinefunction(get_security_context)
    assert not inspect.iscoroutinefunction(get_current_access)
    assert not inspect.iscoroutinefunction(require_csrf)


def test_every_protected_endpoint_is_synchronous():
    # Detects: an "async def" endpoint, which would run its database work and
    # its Argon2id hashing on the event loop
    checked = 0
    failures = []
    for route in iter_route_contexts(app.routes):
        endpoint = getattr(route, "endpoint", None)
        if endpoint is None:
            continue
        methods = route.methods
        if methods is None:
            continue
        if ("GET", route.path) in PUBLIC_ROUTES:
            continue
        if ("POST", route.path) in PUBLIC_ROUTES:
            continue
        checked += 1
        if inspect.iscoroutinefunction(endpoint):
            failures.append(route.path)

    assert checked >= 45
    assert failures == []


def test_the_authentication_endpoints_are_synchronous():
    # Detects: Argon2id on the event loop
    tree = parse_file(AUTH_ROUTER)
    for name in ("login", "complete_login", "logout", "logout_all", "read_session"):
        assert find_function(tree, name) is not None, name
    for node in ast.walk(tree):
        assert not isinstance(node, ast.AsyncFunctionDef)


# B. STRUCTURE OF THE AUTHENTICATION ENDPOINTS


def test_login_uses_only_the_rate_limited_gate():
    # Detects: a password check that goes around the rate limiter
    tree = parse_file(AUTH_ROUTER)
    login = find_function(tree, "login")
    calls = called_names(login)

    assert "authenticate_with_rate_limit" in calls
    assert "start_mfa_challenge" in calls
    for name in FORBIDDEN_API_NAMES:
        assert name not in calls
    # A password alone never creates a session
    assert "set_session_cookie" not in calls


def test_only_the_mfa_endpoint_creates_a_session_cookie():
    # Detects: a path that sets the session cookie without the second factor
    tree = parse_file(AUTH_ROUTER)
    callers = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            if "set_session_cookie" in called_names(node):
                callers.append(node.name)
    assert callers == ["complete_login"]

    complete = find_function(tree, "complete_login")
    calls = called_names(complete)
    assert "read_mfa_token" in calls
    assert "find_challenge_result" in calls
    assert "complete_mfa_login" in calls

    for path in api_files():
        if path == AUTH_ROUTER or path == TRANSPORT_MODULE:
            continue
        assert "set_session_cookie" not in referenced_names(parse_file(path)), str(path)


def test_logout_all_revokes_the_sessions_of_the_session_user():
    # Detects: a user id that comes from anywhere else than the session
    tree = parse_file(AUTH_ROUTER)
    function = find_function(tree, "logout_all")
    found = 0
    for node in ast.walk(function):
        if not isinstance(node, ast.Call):
            continue
        if not isinstance(node.func, ast.Name):
            continue
        if node.func.id != "revoke_all_sessions":
            continue
        found += 1
        first = node.args[0]
        assert isinstance(first, ast.Attribute)
        assert first.attr == "user_id"
        assert isinstance(first.value, ast.Name)
        assert first.value.id == "context"
    assert found == 1


def test_the_state_changing_authentication_routes_require_csrf():
    # Detects: a removed require_csrf dependency of login, mfa, logout, logout-all
    tree = parse_file(AUTH_ROUTER)
    protected = []
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call):
                continue
            for keyword in decorator.keywords:
                if keyword.arg != "dependencies":
                    continue
                if "require_csrf" in referenced_names(keyword.value):
                    protected.append(node.name)
    assert sorted(protected) == ["complete_login", "login", "logout", "logout_all"]


def test_the_api_layer_does_not_use_the_internals_of_authentication():
    # Detects: a direct use of the password check or of the session issuing
    failures = []
    for path in api_files():
        names = referenced_names(parse_file(path))
        for name in FORBIDDEN_API_NAMES:
            if name in names:
                failures.append(str(path) + ": " + name)
    assert failures == []


def test_the_api_layer_reads_no_identity_header_and_no_development_identity():
    # Detects: a header or a setting that gives an identity again
    failures = []
    for path in api_files():
        for value in string_constants(parse_file(path)):
            if value.lower() in IDENTITY_HEADERS:
                failures.append(str(path) + ": " + value)
            if value in DEVELOPMENT_IDENTITY_SETTINGS:
                failures.append(str(path) + ": " + value)
    assert failures == []


def test_cookie_names_keep_the_host_prefix():
    # Detects: a cookie that lost the __Host- prefix (Secure, Path=/, no Domain)
    for name in (SESSION_COOKIE_NAME, MFA_COOKIE_NAME, CSRF_COOKIE_NAME):
        assert name.startswith("__Host-")


# C. THE APPLICATION WIRING


def test_the_middleware_stack_and_its_order():
    # Detects: a removed or moved middleware (outermost first)
    names = []
    for middleware in app.user_middleware:
        names.append(middleware.cls.__name__)
    assert tuple(names) == EXPECTED_MIDDLEWARE


def test_cors_allows_no_wildcard_and_no_credentials_without_origins():
    # Detects: allow_origins=["*"], a wildcard header or credentials for all
    options = None
    for middleware in app.user_middleware:
        if middleware.cls.__name__ == "CORSMiddleware":
            options = middleware.kwargs
    assert options is not None

    origins = list(options["allow_origins"])
    assert "*" not in origins
    assert "*" not in options["allow_methods"]
    assert "*" not in options["allow_headers"]
    assert tuple(options["allow_methods"]) == tuple(main_module.CORS_METHODS)
    assert "Authorization" not in options["allow_headers"]
    assert "Cookie" not in options["allow_headers"]
    assert options["allow_credentials"] is (len(origins) > 0)


def test_failures_have_a_handler_that_answers_generically():
    # Detects: a failure type that falls through to a different answer
    handlers = app.exception_handlers
    for error_type in (
        AuthenticationRequiredError,
        CrossSiteRequestError,
        AuthenticationRateLimitedError,
        AuthenticationUnavailableError,
        SessionUnavailableError,
        StoreUnavailableError,
        StoreConflictError,
        StoreCommitUnknownError,
        SecurityRuntimeUnavailableError,
        CommitUnknownError,
        DatabaseConnectionError,
        CredentialError,
        Exception,
    ):
        assert error_type in handlers, error_type.__name__


def test_request_bodies_have_no_privileged_field_and_refuse_unknown_fields():
    # Detects: a client that can set the organization, the actor, a password,
    # the active flag or an authentication field, or a model that silently
    # accepts unknown fields
    schema = app.openapi()
    models = schema["components"]["schemas"]
    checked = 0
    failures = []

    for path in schema["paths"]:
        if path.startswith("/api/v1/auth/"):
            continue
        for method in schema["paths"][path]:
            operation = schema["paths"][path][method]
            body = operation.get("requestBody")
            if body is None:
                continue
            for media in body["content"]:
                references = schema_references(body["content"][media]["schema"])
                if len(references) == 0:
                    failures.append(method + " " + path + ": inline body")
                for reference in references:
                    model = models[reference.split("/")[-1]]
                    checked += 1
                    if model.get("additionalProperties") is not False:
                        failures.append(method + " " + path + ": accepts unknown fields")
                    for field in model.get("properties", {}):
                        if field in FORBIDDEN_BODY_FIELDS:
                            failures.append(method + " " + path + ": field " + field)

    assert checked >= 15
    assert failures == []


# D. REQUESTS THAT ARE STOPPED BEFORE ANY DATABASE WORK


def test_the_offline_runtime_proves_the_database_is_not_reached(offline_runtime):
    # The guard of this section: a request that passes every check reaches the
    # database and fails with a 503, so a 403 or 401 means "stopped before"
    browser = Browser()
    browser.fetch_csrf()

    response = browser.login("nobody.sec23@example.com", PASSWORD)

    assert response.status_code == 503
    assert repr(offline_runtime) == "SecurityRuntime(<hidden>)"


AUTH_ROUTES = (
    ("/api/v1/auth/login", {"email": "nobody.sec23@example.com", "password": PASSWORD}, 503),
    ("/api/v1/auth/mfa", {"code": "123456"}, 401),
    ("/api/v1/auth/logout", None, 204),
    ("/api/v1/auth/logout-all", None, 401),
)


@pytest.mark.parametrize("path,body,reached", AUTH_ROUTES)
def test_authentication_posts_need_csrf_and_origin(offline_runtime, path, body, reached):
    # Detects: a removed CSRF or Origin check on an authentication route
    browser = Browser()
    browser.fetch_csrf()

    without_token = browser.post(path, body, csrf=False)
    wrong_token = browser.post(path, body, csrf_header_value="B" * 43)
    without_origin = browser.post(path, body, origin=False)
    foreign_origin = browser.post(path, body, origin=FOREIGN_ORIGIN)
    without_cookie = browser.post(path, body, drop_cookies=(CSRF_COOKIE_NAME,))
    valid = browser.post(path, body)

    for response in (
        without_token,
        wrong_token,
        without_origin,
        foreign_origin,
        without_cookie,
    ):
        assert response.status_code == 403
        assert response.json() == {"detail": "Forbidden"}
        assert len(response.headers.get_list("set-cookie")) == 0
    # The valid request passes the checks and meets the endpoint
    assert valid.status_code == reached


def test_unsafe_business_requests_with_a_session_cookie_need_csrf_and_origin(
    offline_runtime,
):
    # Detects: a removed cookie CSRF middleware for the business routes
    browser = Browser()
    browser.fetch_csrf()
    browser.cookies[SESSION_COOKIE_NAME] = FAKE_TOKEN
    cases = unsafe_cases()
    failures = []

    for case in cases:
        attacks = (
            ("no token", {"csrf": False}),
            ("wrong token", {"csrf_header_value": "B" * 43}),
            ("no origin", {"origin": False}),
            ("foreign origin", {"origin": FOREIGN_ORIGIN}),
        )
        for name, keywords in attacks:
            response = browser.send(
                case.method,
                case.path,
                body=case.body,
                query=case.query,
                org=1,
                **keywords,
            )
            if response.status_code != 403:
                failures.append(case.method + " " + case.template + ": " + name)
        # With everything in order the request reaches the session check, which
        # needs the (offline) database
        valid = browser.send(
            case.method, case.path, body=case.body, query=case.query, org=1
        )
        if valid.status_code != 503:
            failures.append(case.method + " " + case.template + ": valid request")

    assert len(cases) >= 15
    assert failures == []


def test_business_requests_without_a_session_are_refused_before_the_database(
    offline_runtime,
):
    # Detects: a protected route that answers without a session
    browser = Browser()
    failures = []

    for case in build_route_cases(dummy_ids()):
        response = browser.send(
            case.method, case.path, body=case.body, query=case.query, org=1
        )
        if response.status_code != 401:
            failures.append(case.method + " " + case.template)

    assert failures == []


def test_an_mfa_cookie_alone_is_no_session_before_the_database(offline_runtime):
    # Detects: a challenge cookie that is accepted as a session
    browser = Browser()
    browser.cookies[MFA_COOKIE_NAME] = FAKE_TOKEN
    failures = []

    for case in build_route_cases(dummy_ids()):
        response = browser.send(
            case.method, case.path, body=case.body, query=case.query, org=1
        )
        if response.status_code != 401:
            failures.append(case.method + " " + case.template)

    assert failures == []
