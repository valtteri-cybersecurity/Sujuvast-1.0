import asyncio

import anyio
import httpx2
import pytest
from fastapi.testclient import TestClient

from carelog.api.csrf_protection import needs_cross_site_check
from carelog.api.http_security import HttpSecurityMiddleware
from carelog.api.http_security import build_security_headers
from carelog.api.main import app
from carelog.api.main import apply_threadpool_limit
from carelog.api.main import build_documentation_options
from carelog.api.main import read_cors_origins
from carelog.api.session_transport import CSRF_COOKIE_NAME
from carelog.api.session_transport import MFA_COOKIE_NAME
from carelog.api.session_transport import SESSION_COOKIE_NAME
from carelog.api.startup_gate import record_startup_check
from carelog.config.errors import ConfigurationError
from carelog.security.tokens import generate_token

PRODUCTION_HOST = "api.carelog.example"
PRODUCTION_URL = "https://api.carelog.example"
APP_ORIGIN = "https://app.carelog.example"


@pytest.fixture
def production(monkeypatch):
    monkeypatch.setenv("CARELOG_ENV", "production")
    monkeypatch.setenv("CARELOG_ALLOWED_HOSTS", PRODUCTION_HOST)
    record_startup_check(app, True)
    yield
    record_startup_check(app, False)


def make_client(base_url="http://testserver"):
    return TestClient(app, base_url=base_url)


# SECURITY HEADERS


def test_security_headers_are_set_on_a_response():
    response = make_client().get("/health")

    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["content-security-policy"] == (
        "default-src 'none'; frame-ancestors 'none'"
    )
    assert "camera=()" in response.headers["permissions-policy"]
    assert response.headers["cross-origin-opener-policy"] == "same-origin"
    assert response.headers["cross-origin-resource-policy"] == "same-origin"


def test_hsts_is_not_set_in_development():
    response = make_client().get("/health")

    assert "strict-transport-security" not in response.headers


def test_hsts_is_set_in_production(production):
    response = make_client(PRODUCTION_URL).get("/health")

    assert response.status_code == 200
    value = response.headers["strict-transport-security"]
    assert "max-age=31536000" in value
    assert "includeSubDomains" in value


def test_api_responses_are_no_store_without_duplicate_headers():
    response = make_client().get("/api/v1/clients")

    assert response.status_code == 401
    assert response.headers.get_list("cache-control") == ["no-store"]
    assert response.headers.get_list("pragma") == ["no-cache"]


def test_unknown_api_path_is_no_store():
    response = make_client().get("/api/v1/does-not-exist")

    assert response.status_code == 404
    assert response.headers["cache-control"] == "no-store"


def test_refusal_carries_security_headers():
    response = make_client().get("/health", headers={"host": "evil.example"})

    assert response.status_code == 400
    assert response.headers["x-content-type-options"] == "nosniff"


# HOST CHECK


def test_local_hosts_are_allowed_in_development():
    client = make_client()

    assert client.get("/health", headers={"host": "localhost"}).status_code == 200
    assert client.get("/health", headers={"host": "localhost:8000"}).status_code == 200
    assert client.get("/health", headers={"host": "127.0.0.1"}).status_code == 200


def test_unknown_host_is_refused():
    response = make_client().get("/health", headers={"host": "evil.example"})

    assert response.status_code == 400
    assert response.json() == {"detail": "Bad request"}


def test_invalid_host_header_is_refused():
    client = make_client()

    for value in ["localhost:abc", "localhost:1:2", "[::1]", "local host", "*"]:
        response = client.get("/health", headers={"host": value})
        assert response.status_code == 400


def test_invalid_host_configuration_refuses_every_request(monkeypatch):
    monkeypatch.setenv("CARELOG_ALLOWED_HOSTS", "*")

    response = make_client().get("/health")

    assert response.status_code == 400
    assert response.json() == {"detail": "Bad request"}


def test_configured_hosts_replace_the_development_defaults(monkeypatch):
    monkeypatch.setenv("CARELOG_ALLOWED_HOSTS", "only.example")
    client = make_client()

    assert client.get("/health").status_code == 400
    assert client.get("/health", headers={"host": "only.example"}).status_code == 200


def test_production_without_allowed_hosts_refuses_every_request(
    production, monkeypatch
):
    monkeypatch.delenv("CARELOG_ALLOWED_HOSTS")

    response = make_client(PRODUCTION_URL).get("/health")

    assert response.status_code == 400
    assert response.json() == {"detail": "Bad request"}


# TLS


def test_production_refuses_a_plain_http_request(production):
    response = make_client("http://" + PRODUCTION_HOST).get("/health")

    assert response.status_code == 400
    assert response.json() == {"detail": "Bad request"}


def test_production_accepts_https(production):
    assert make_client(PRODUCTION_URL).get("/health").status_code == 200


def test_forwarded_proto_is_ignored_without_a_trusted_proxy(production):
    client = make_client("http://" + PRODUCTION_HOST)

    response = client.get("/health", headers={"x-forwarded-proto": "https"})

    assert response.status_code == 400


def test_forwarded_proto_is_honored_for_a_trusted_peer(production, monkeypatch):
    monkeypatch.setenv("CARELOG_TRUSTED_PROXY_CIDRS", "10.0.0.0/24")
    client = TestClient(
        app,
        base_url="http://" + PRODUCTION_HOST,
        client=("10.0.0.5", 50000),
    )

    response = client.get("/health", headers={"x-forwarded-proto": "https"})

    assert response.status_code == 200


def test_forwarded_proto_is_ignored_for_an_untrusted_peer(production, monkeypatch):
    monkeypatch.setenv("CARELOG_TRUSTED_PROXY_CIDRS", "10.0.0.0/24")
    client = TestClient(
        app,
        base_url="http://" + PRODUCTION_HOST,
        client=("192.168.1.9", 50000),
    )

    response = client.get("/health", headers={"x-forwarded-proto": "https"})

    assert response.status_code == 400


def test_trusted_proxy_must_say_https(production, monkeypatch):
    monkeypatch.setenv("CARELOG_TRUSTED_PROXY_CIDRS", "10.0.0.0/24")
    client = TestClient(
        app,
        base_url="http://" + PRODUCTION_HOST,
        client=("10.0.0.5", 50000),
    )

    response = client.get("/health", headers={"x-forwarded-proto": "http"})

    assert response.status_code == 400


def test_invalid_trusted_proxy_configuration_refuses_plain_http(
    production, monkeypatch
):
    monkeypatch.setenv("CARELOG_TRUSTED_PROXY_CIDRS", "not-a-network")
    client = TestClient(
        app,
        base_url="http://" + PRODUCTION_HOST,
        client=("10.0.0.5", 50000),
    )

    response = client.get("/health", headers={"x-forwarded-proto": "https"})

    assert response.status_code == 400


# INTERACTIVE DOCUMENTATION


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_documentation_is_not_served_in_production(production, path):
    response = make_client(PRODUCTION_URL).get(path)

    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_documentation_is_served_in_development(path):
    assert make_client().get(path).status_code == 200


def test_staging_does_not_serve_documentation(monkeypatch):
    monkeypatch.setenv("CARELOG_ENV", "staging")
    monkeypatch.setenv("CARELOG_ALLOWED_HOSTS", PRODUCTION_HOST)
    record_startup_check(app, True)
    try:
        response = make_client(PRODUCTION_URL).get("/openapi.json")
    finally:
        record_startup_check(app, False)

    assert response.status_code == 404


def test_application_is_not_in_debug_mode():
    assert app.debug is False


@pytest.mark.parametrize("path", ["/root/docs", "/root/redoc", "/root/openapi.json"])
def test_documentation_under_a_root_path_is_not_served_in_production(
    production, path
):
    client = TestClient(app, base_url=PRODUCTION_URL, root_path="/root")

    response = client.get(path)

    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


def test_documentation_options_are_off_in_production(monkeypatch):
    monkeypatch.setenv("CARELOG_ENV", "production")

    options = build_documentation_options()

    assert options == {"docs_url": None, "redoc_url": None, "openapi_url": None}


def test_documentation_options_are_off_in_staging(monkeypatch):
    monkeypatch.setenv("CARELOG_ENV", "staging")

    options = build_documentation_options()

    assert options["docs_url"] is None
    assert options["redoc_url"] is None
    assert options["openapi_url"] is None


def test_documentation_options_are_off_when_the_mode_is_unreadable(monkeypatch):
    monkeypatch.delenv("CARELOG_ENV")

    options = build_documentation_options()

    assert options["openapi_url"] is None


@pytest.mark.parametrize("mode", ["development", "test"])
def test_documentation_options_keep_the_defaults_in_development(monkeypatch, mode):
    monkeypatch.setenv("CARELOG_ENV", mode)

    assert build_documentation_options() == {}


def test_api_responses_under_a_root_path_are_no_store():
    client = TestClient(app, base_url="http://testserver", root_path="/root")

    response = client.get("/root/api/v1/does-not-exist")

    assert response.status_code == 404
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"


def test_security_headers_for_the_catch_all_answer_follow_the_mode(monkeypatch):
    monkeypatch.setenv("CARELOG_ENV", "production")
    scope = {"type": "http", "path": "/root/api/v1/clients", "root_path": "/root"}

    headers = build_security_headers(scope)

    assert headers["x-content-type-options"] == "nosniff"
    assert "max-age=31536000" in headers["strict-transport-security"]
    assert headers["cache-control"] == "no-store"


# BODY SIZE


def test_large_content_length_is_refused(monkeypatch):
    monkeypatch.setenv("CARELOG_MAX_BODY_BYTES", "1024")

    response = make_client().post(
        "/api/v1/clients",
        content=b"x" * 2000,
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 413
    assert response.json() == {"detail": "Request too large"}


def test_streamed_body_is_counted_and_refused(monkeypatch):
    monkeypatch.setenv("CARELOG_MAX_BODY_BYTES", "1024")

    def chunks():
        yield b"x" * 600
        yield b"x" * 600
        yield b"x" * 600

    response = make_client().post(
        "/api/v1/clients",
        content=chunks(),
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 413
    assert response.json() == {"detail": "Request too large"}


def test_small_body_is_passed_on(monkeypatch):
    monkeypatch.setenv("CARELOG_MAX_BODY_BYTES", "1024")

    response = make_client().post(
        "/api/v1/clients",
        json={"first_name": "A", "last_name": "A"},
    )

    # Passed the limit and reached the authentication dependency.
    assert response.status_code == 401


def test_invalid_limit_configuration_gives_a_generic_503(monkeypatch):
    monkeypatch.setenv("CARELOG_MAX_BODY_BYTES", "abc")

    async def request():
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.get("/health")

    response = asyncio.run(request())

    assert response.status_code == 503
    assert response.json() == {"detail": "Service unavailable"}


# TIME BUDGET


async def slow_application(scope, receive, send):
    await asyncio.sleep(5)
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"late"})


def test_slow_request_gets_a_generic_503(monkeypatch):
    monkeypatch.setenv("CARELOG_REQUEST_TIMEOUT_SECONDS", "1")
    client = TestClient(HttpSecurityMiddleware(slow_application))

    response = client.get("/anything")

    assert response.status_code == 503
    assert response.json() == {"detail": "Service unavailable"}
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_slow_unsafe_request_says_that_its_outcome_is_unknown(monkeypatch, method):
    # SEC-V1-04D-R4B (H3): an unsafe request may have been committed before
    # the deadline, so it is not answered like a failure that is certain
    monkeypatch.setenv("CARELOG_REQUEST_TIMEOUT_SECONDS", "1")
    client = TestClient(HttpSecurityMiddleware(slow_application))

    response = getattr(client, method)("/anything")

    assert response.status_code == 503
    assert response.json() == {"detail": "Outcome unknown"}
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("method", ["get", "head", "options"])
def test_slow_safe_request_is_still_a_service_unavailable(monkeypatch, method):
    monkeypatch.setenv("CARELOG_REQUEST_TIMEOUT_SECONDS", "1")
    client = TestClient(HttpSecurityMiddleware(slow_application))

    response = getattr(client, method)("/anything")

    assert response.status_code == 503
    if method != "head":
        assert response.json() == {"detail": "Service unavailable"}


# CORS


def test_disallowed_origin_gets_no_cors_headers():
    response = make_client().get("/health", headers={"origin": "https://evil.example"})

    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers
    assert "access-control-allow-credentials" not in response.headers


def test_preflight_of_a_disallowed_origin_is_refused():
    response = make_client().options(
        "/api/v1/clients",
        headers={
            "origin": "https://evil.example",
            "access-control-request-method": "POST",
            "access-control-request-headers": "x-csrf-token",
        },
    )

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_cors_origins_are_exactly_the_configured_ones(monkeypatch):
    monkeypatch.setenv("CARELOG_ALLOWED_ORIGINS", APP_ORIGIN)

    assert read_cors_origins() == [APP_ORIGIN]


def test_cors_origins_are_empty_by_default(monkeypatch):
    monkeypatch.delenv("CARELOG_ALLOWED_ORIGINS", raising=False)

    assert read_cors_origins() == []


def test_cors_rejects_a_wildcard_origin(monkeypatch):
    monkeypatch.setenv("CARELOG_ALLOWED_ORIGINS", "*")

    assert read_cors_origins() == []


# ORIGIN AND CSRF OF COOKIE-AUTHENTICATED REQUESTS


def cookie_header(*pairs):
    parts = []
    for name, value in pairs:
        parts.append(name + "=" + value)
    return "; ".join(parts)


def test_unsafe_request_with_session_cookie_needs_origin_and_csrf():
    response = make_client().post(
        "/api/v1/clients",
        json={},
        headers={"cookie": cookie_header((SESSION_COOKIE_NAME, "abc"))},
    )

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}


def test_unsafe_request_with_mfa_cookie_needs_origin_and_csrf():
    response = make_client().post(
        "/api/v1/clients",
        json={},
        headers={"cookie": cookie_header((MFA_COOKIE_NAME, "abc"))},
    )

    assert response.status_code == 403


def test_authentication_path_needs_origin_and_csrf_without_cookies():
    response = make_client().post(
        "/api/v1/auth/login",
        json={"email": "a@example.test", "password": "x"},
    )

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}


def test_authentication_path_under_a_root_path_needs_origin_and_csrf():
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/root/api/v1/auth/login",
        "root_path": "/root",
        "headers": [],
    }

    assert needs_cross_site_check(scope) is True


def test_authentication_path_under_a_root_path_is_refused_by_the_middleware():
    client = TestClient(app, base_url="http://testserver", root_path="/root")

    response = client.post(
        "/root/api/v1/auth/login",
        json={"email": "a@example.test", "password": "x"},
    )

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}


def test_other_path_under_a_root_path_without_cookies_needs_no_check():
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/root/api/v1/users",
        "root_path": "/root",
        "headers": [],
    }

    assert needs_cross_site_check(scope) is False


def test_unsafe_request_without_cookies_is_a_plain_401():
    response = make_client().post(
        "/api/v1/clients",
        json={"first_name": "A", "last_name": "A"},
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication required"}


def test_session_request_with_a_valid_origin_and_token_is_passed_on(monkeypatch):
    monkeypatch.setenv("CARELOG_ALLOWED_ORIGINS", APP_ORIGIN)
    token = generate_token()

    response = make_client().post(
        "/api/v1/clients",
        json={},
        headers={
            "origin": APP_ORIGIN,
            "x-csrf-token": token,
            "cookie": cookie_header(
                (SESSION_COOKIE_NAME, "abc"), (CSRF_COOKIE_NAME, token)
            ),
        },
    )

    # Not the CSRF refusal. The session itself is checked later.
    assert response.status_code != 403


def test_session_request_with_a_foreign_origin_is_refused(monkeypatch):
    monkeypatch.setenv("CARELOG_ALLOWED_ORIGINS", APP_ORIGIN)
    token = generate_token()

    response = make_client().post(
        "/api/v1/clients",
        json={},
        headers={
            "origin": "https://evil.example",
            "x-csrf-token": token,
            "cookie": cookie_header(
                (SESSION_COOKIE_NAME, "abc"), (CSRF_COOKIE_NAME, token)
            ),
        },
    )

    assert response.status_code == 403


def test_safe_request_with_session_cookie_needs_no_csrf():
    response = make_client().get(
        "/api/v1/clients",
        headers={"cookie": cookie_header((SESSION_COOKIE_NAME, "abc"))},
    )

    assert response.status_code != 403


# THREADPOOL


def read_thread_limit():
    async def read():
        apply_threadpool_limit()
        return anyio.to_thread.current_default_thread_limiter().total_tokens

    return asyncio.run(read())


def test_threadpool_limit_defaults_to_40(monkeypatch):
    monkeypatch.delenv("CARELOG_THREADPOOL_SIZE", raising=False)

    assert read_thread_limit() == 40


def test_threadpool_limit_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("CARELOG_THREADPOOL_SIZE", "12")

    assert read_thread_limit() == 12


@pytest.mark.parametrize("value", ["3", "201", "abc", "", "-5", "1e2"])
def test_threadpool_limit_outside_the_bounds_stops_the_start(monkeypatch, value):
    monkeypatch.setenv("CARELOG_THREADPOOL_SIZE", value)

    with pytest.raises(ConfigurationError):
        apply_threadpool_limit()
