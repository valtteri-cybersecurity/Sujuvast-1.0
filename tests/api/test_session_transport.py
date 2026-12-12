import pytest
from fastapi import Response
from starlette.requests import Request

from carelog.api.auth_errors import CrossSiteRequestError
from carelog.api.auth_errors import SecurityRuntimeUnavailableError
from carelog.api import session_transport as transport
from carelog.security.tokens import generate_token

ORIGIN = "https://app.example.test"
TOKEN = generate_token()


def make_request(method="POST", headers=None, query=b""):
    raw = []
    if headers is not None:
        for name, value in headers:
            raw.append((name.encode("ascii"), value.encode("ascii")))
    scope = {
        "type": "http",
        "method": method,
        "headers": raw,
        "query_string": query,
    }
    return Request(scope)


def cookie_lines(response):
    return response.headers.getlist("set-cookie")


def single_cookie(response):
    lines = cookie_lines(response)
    assert len(lines) == 1
    return lines[0]


# COOKIE ATTRIBUTES


def test_session_cookie_attributes():
    response = Response()
    transport.set_session_cookie(response, TOKEN, 1234)

    line = single_cookie(response)
    assert line.startswith("__Host-carelog_session=" + TOKEN)
    assert "HttpOnly" in line
    assert "Secure" in line
    assert "SameSite=Strict" in line
    assert "Path=/" in line
    assert "Max-Age=1234" in line
    assert "Domain" not in line


def test_session_cookie_is_deleted_with_the_same_attributes():
    response = Response()
    transport.delete_session_cookie(response)

    line = single_cookie(response)
    assert line.startswith('__Host-carelog_session=""') or line.startswith(
        "__Host-carelog_session=;"
    )
    assert "Max-Age=0" in line
    assert "HttpOnly" in line
    assert "Secure" in line
    assert "SameSite=Strict" in line
    assert "Path=/" in line
    assert "Domain" not in line


def test_mfa_cookie_lives_as_long_as_the_challenge():
    response = Response()
    transport.set_mfa_cookie(response, TOKEN)

    line = single_cookie(response)
    assert line.startswith("__Host-carelog_mfa=" + TOKEN)
    assert "Max-Age=300" in line
    assert "HttpOnly" in line
    assert "Secure" in line
    assert "SameSite=Strict" in line
    assert "Domain" not in line


def test_csrf_cookie_can_be_read_by_the_client_and_is_bounded():
    response = Response()
    transport.set_csrf_cookie(response)

    line = single_cookie(response)
    assert line.startswith("__Host-carelog_csrf=")
    assert "HttpOnly" not in line
    assert "Secure" in line
    assert "SameSite=Strict" in line
    assert "Path=/" in line
    assert "Max-Age=" in line
    assert "Domain" not in line


def test_cookie_responses_are_not_cached():
    response = Response()
    transport.set_csrf_cookie(response)

    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"


def test_csrf_tokens_are_new_every_time():
    first = Response()
    second = Response()
    transport.set_csrf_cookie(first)
    transport.set_csrf_cookie(second)

    assert single_cookie(first) != single_cookie(second)


# READING TOKENS


def test_tokens_are_read_from_cookies_only():
    request = make_request(
        headers=[
            ("authorization", "Bearer " + TOKEN),
            ("x-session-token", TOKEN),
        ],
        query=("session=" + TOKEN + "&token=" + TOKEN).encode("ascii"),
    )

    assert transport.read_session_token(request) is None
    assert transport.read_mfa_token(request) is None


def test_tokens_are_read_from_their_cookies():
    cookie = "__Host-carelog_session=" + TOKEN + "; __Host-carelog_mfa=" + generate_token()
    request = make_request(headers=[("cookie", cookie)])

    assert transport.read_session_token(request) == TOKEN
    assert transport.read_mfa_token(request) != TOKEN
    assert transport.read_mfa_token(request) is not None


# CSRF


def csrf_request(cookie_value, header_value, origin=ORIGIN):
    headers = []
    if cookie_value is not None:
        headers.append(("cookie", "__Host-carelog_csrf=" + cookie_value))
    if header_value is not None:
        headers.append(("x-csrf-token", header_value))
    if origin is not None:
        headers.append(("origin", origin))
    return make_request(headers=headers)


def test_matching_csrf_token_is_accepted():
    transport.verify_csrf(csrf_request(TOKEN, TOKEN))


@pytest.mark.parametrize(
    "cookie_value, header_value",
    [
        (None, TOKEN),
        (TOKEN, None),
        (None, None),
        (TOKEN, generate_token()),
        (TOKEN, TOKEN[:-1]),
        ("short", "short"),
        (TOKEN[:-1] + "+", TOKEN[:-1] + "+"),
    ],
    # Fixed ids: the token values are random, and pytest-xdist needs the same
    # test ids in every worker.
    ids=[
        "missing-cookie",
        "missing-header",
        "missing-both",
        "different-token",
        "truncated-header",
        "short-token",
        "invalid-character",
    ],
)
def test_wrong_csrf_token_is_refused(cookie_value, header_value):
    with pytest.raises(CrossSiteRequestError):
        transport.verify_csrf(csrf_request(cookie_value, header_value))


# ORIGIN


def test_allowed_origin_is_accepted():
    transport.verify_origin(csrf_request(TOKEN, TOKEN), (ORIGIN,))


@pytest.mark.parametrize(
    "origin",
    [None, "null", "https://evil.example.test", ORIGIN + "/", "http://app.example.test"],
)
def test_other_origin_is_refused(origin):
    with pytest.raises(CrossSiteRequestError):
        transport.verify_origin(csrf_request(TOKEN, TOKEN, origin), (ORIGIN,))


def test_no_configured_origin_refuses_every_unsafe_request():
    with pytest.raises(CrossSiteRequestError):
        transport.verify_origin(csrf_request(TOKEN, TOKEN), ())


def test_safe_methods_need_no_origin():
    transport.verify_origin(make_request(method="GET"), ())


# CONFIGURATION OF THE ORIGINS


def test_origins_are_parsed():
    origins = transport.parse_allowed_origins(
        "https://app.example.test, http://localhost:8000"
    )

    assert origins == ("https://app.example.test", "http://localhost:8000")


def test_empty_origin_configuration_allows_nothing():
    assert transport.parse_allowed_origins(None) == ()
    assert transport.parse_allowed_origins("") == ()
    assert transport.load_allowed_origins({}) == ()


@pytest.mark.parametrize(
    "text",
    [
        "*",
        "https://*.example.test",
        "app.example.test",
        "https://app.example.test/",
        "https://app.example.test/path",
        "ftp://app.example.test",
        "https://user@app.example.test",
        "https://app.example.test,",
        "https://App.example.test",
        "https://app.example.test:0",
        7,
    ],
)
def test_invalid_origin_configuration_fails_closed(text):
    with pytest.raises(SecurityRuntimeUnavailableError):
        transport.parse_allowed_origins(text)
