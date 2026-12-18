import asyncio
import json
from dataclasses import replace
from datetime import datetime
from datetime import timedelta
from datetime import timezone

import pytest

from fastapi import status

from carelog.api.auth_errors import SecurityRuntimeUnavailableError
from carelog.api.dependencies import get_current_access
from carelog.api.main import app
from carelog.api.security_runtime import RUNTIME_ATTRIBUTE
from carelog.api.security_runtime import SecurityRuntime
from carelog.services.exceptions import InputValidationError
from carelog.security.rate_limit_policy import DEVELOPMENT_PASSWORD_LOGIN_POLICY
from carelog.security.mfa_policy import DEVELOPMENT_MFA_VERIFY_POLICY
from carelog.security.rate_limiter import DistributedRateLimiter
from carelog.security.rate_limiter import RateLimitPseudonymizer
from carelog.security.security_context import _CONTEXT_KEY
from carelog.security.security_context import SecurityContext
from carelog.security.security_context import SecurityContextOutcome
from carelog.security.session_policy import DEVELOPMENT_POLICY
from carelog.security.session_service import REASON_NOT_FOUND
from carelog.security.session_service import REASON_VALID
from carelog.security.session_service import SessionUnavailableError
from carelog.security.tokens import generate_token
from carelog.security.tokens import hash_token
from tests.security.test_rate_limiter_unit import FakeStore

CLIENTS_URL = "/api/v1/clients"
USER_ID = 5
ORGANIZATION_ID = 3
# The raw session token of the context; the context holds only its digest.
SESSION_TOKEN = generate_token()
# The cookie of the same session that make_context describes
SESSION_COOKIE = "__Host-carelog_session=" + SESSION_TOKEN


def unused_connect():
    raise AssertionError("no database access expected")


def read_clock():
    return datetime.now(timezone.utc)


def make_limiter(policy):
    return DistributedRateLimiter(
        store=FakeStore(),
        policy=policy,
        pseudonymizer=RateLimitPseudonymizer(key=b"k" * 32),
    )


def make_runtime():
    return SecurityRuntime(
        directory_connect=unused_connect,
        auth_connect=unused_connect,
        state_connect=unused_connect,
        mfa_connect=unused_connect,
        login_limiter=make_limiter(DEVELOPMENT_PASSWORD_LOGIN_POLICY),
        mfa_limiter=make_limiter(DEVELOPMENT_MFA_VERIFY_POLICY),
        key_provider=object(),
        scope_id=bytes(range(1, 17)),
        session_policy=DEVELOPMENT_POLICY,
        clock=read_clock,
    )


@pytest.mark.parametrize("mode", ("production", "staging", "invalid", None))
def test_legacy_activation_runtime_requires_a_local_mode(monkeypatch, mode):
    if mode is None:
        monkeypatch.delenv("CARELOG_ENV", raising=False)
    else:
        monkeypatch.setenv("CARELOG_ENV", mode)

    runtime = make_runtime()

    with pytest.raises(SecurityRuntimeUnavailableError):
        replace(runtime, activation_connect=unused_connect)


@pytest.mark.parametrize("mode", ("development", "test"))
def test_legacy_activation_runtime_accepts_local_mode(monkeypatch, mode):
    monkeypatch.setenv("CARELOG_ENV", mode)

    runtime = replace(make_runtime(), activation_connect=unused_connect)

    assert runtime.activation_connect is unused_connect


@pytest.mark.parametrize("mode", ("production", "staging", "invalid", None))
def test_activation_verifier_runtime_requires_a_local_mode(monkeypatch, mode):
    if mode is None:
        monkeypatch.delenv("CARELOG_ENV", raising=False)
    else:
        monkeypatch.setenv("CARELOG_ENV", mode)

    with pytest.raises(SecurityRuntimeUnavailableError):
        replace(make_runtime(), activation_verifier_connect=unused_connect)


@pytest.mark.parametrize("mode", ("development", "test"))
def test_activation_verifier_runtime_refuses_the_activation_connector(monkeypatch, mode):
    monkeypatch.setenv("CARELOG_ENV", mode)

    with pytest.raises(SecurityRuntimeUnavailableError):
        replace(
            make_runtime(),
            activation_connect=unused_connect,
            activation_verifier_connect=unused_connect,
        )


def make_context():
    now = datetime.now(timezone.utc)
    digest = hash_token(SESSION_TOKEN, purpose="session")
    return SecurityContext(
        _CONTEXT_KEY, USER_ID, 1, 1, "aal2", now, now + timedelta(hours=1), digest
    )


def restore_runtime(previous):
    # None means that there was no runtime before the test. Starlette's State
    # raises KeyError when a missing attribute is deleted, so the dictionary
    # of the state is used to remove it.
    if previous is None:
        app.state._state.pop(RUNTIME_ATTRIBUTE, None)
    else:
        setattr(app.state, RUNTIME_ATTRIBUTE, previous)


@pytest.fixture
def runtime():
    previous = getattr(app.state, RUNTIME_ATTRIBUTE, None)
    value = make_runtime()
    setattr(app.state, RUNTIME_ATTRIBUTE, value)
    try:
        yield value
    finally:
        restore_runtime(previous)


@pytest.fixture
def no_runtime():
    previous = getattr(app.state, RUNTIME_ATTRIBUTE, None)
    app.state._state.pop(RUNTIME_ATTRIBUTE, None)
    try:
        yield
    finally:
        restore_runtime(previous)


@pytest.fixture
def valid_session(monkeypatch):
    # The session service is replaced: only the dependency is tested here.
    calls = []

    def fake_establish(token, auth_connect, policy, clock, required_assurance):
        calls.append((token, required_assurance))
        return SecurityContextOutcome(REASON_VALID, make_context())

    monkeypatch.setattr("carelog.api.dependencies.establish_security_context", fake_establish)
    return calls


@pytest.fixture
def seen_access(monkeypatch):
    accesses = []

    def list_clients(access):
        accesses.append(access)
        return []

    monkeypatch.setattr("carelog.api.v1.routers.clients.get_clients", list_clients)
    return accesses


def headers_for(organization="3"):
    return {"Cookie": SESSION_COOKIE, "X-Organization-Id": organization}


def test_access_is_built_from_the_session_and_the_header(
    api_client, runtime, valid_session, seen_access
):
    response = api_client.get(CLIENTS_URL, headers=headers_for("3"))

    assert response.status_code == status.HTTP_200_OK
    assert len(seen_access) == 1
    assert seen_access[0].user_id == USER_ID
    assert seen_access[0].organization_id == ORGANIZATION_ID
    assert type(seen_access[0].principal) is SecurityContext
    # The token of the cookie and the policy minimum reach the service
    assert valid_session == [(SESSION_TOKEN, "aal2")]


def test_request_without_a_cookie_is_unauthenticated(api_client, runtime, seen_access):
    response = api_client.get(CLIENTS_URL, headers={"X-Organization-Id": "3"})

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json() == {"detail": "Authentication required"}
    assert response.headers["cache-control"] == "no-store"
    assert seen_access == []


def test_request_without_a_cookie_needs_no_runtime(api_client, seen_access):
    # Without a runtime and without a session the answer is still a plain 401
    response = api_client.get(CLIENTS_URL, headers={"X-Organization-Id": "3"})

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json() == {"detail": "Authentication required"}


def test_token_outside_the_cookie_is_ignored(api_client, runtime, valid_session, seen_access):
    token = "A" * 43
    response = api_client.get(
        CLIENTS_URL,
        params={"session": token, "token": token},
        headers={
            "Authorization": "Bearer " + token,
            "X-Organization-Id": "3",
            "X-Session-Token": token,
        },
    )

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert valid_session == []
    assert seen_access == []


def test_refused_session_is_unauthenticated(api_client, runtime, monkeypatch, seen_access):
    def fake_establish(token, auth_connect, policy, clock, required_assurance):
        return SecurityContextOutcome(REASON_NOT_FOUND, None)

    monkeypatch.setattr("carelog.api.dependencies.establish_security_context", fake_establish)

    response = api_client.get(CLIENTS_URL, headers=headers_for())

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json() == {"detail": "Authentication required"}
    assert seen_access == []


def test_session_service_failure_is_a_503(api_client, runtime, monkeypatch, seen_access):
    def failing_establish(token, auth_connect, policy, clock, required_assurance):
        raise SessionUnavailableError("database")

    monkeypatch.setattr("carelog.api.dependencies.establish_security_context", failing_establish)

    response = api_client.get(CLIENTS_URL, headers=headers_for())

    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert response.json() == {"detail": "Service unavailable"}
    assert seen_access == []


def test_missing_runtime_with_a_cookie_is_a_503(api_client, no_runtime, seen_access):
    # The mode is not set up for a runtime: the loader fails closed

    response = api_client.get(CLIENTS_URL, headers=headers_for())

    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert response.json() == {"detail": "Service unavailable"}
    assert seen_access == []


@pytest.mark.parametrize(
    "organization",
    ["", "0", "-1", "abc", "1.5", " 1 ", "12345678901", "+1"],
)
def test_invalid_organization_header_is_refused(
    api_client, runtime, valid_session, seen_access, organization
):
    response = api_client.get(CLIENTS_URL, headers=headers_for(organization))

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == {"detail": "Invalid input"}
    assert seen_access == []


class FakeHeaders:
    # Only what the dependency uses: the values of a header by name
    def __init__(self, values):
        self.values = values

    def getlist(self, name):
        return list(self.values.get(name, []))


class FakeRequest:
    def __init__(self, headers):
        self.headers = FakeHeaders(headers)


def test_fullwidth_digit_in_the_organization_header_is_refused():
    # The test client cannot send a non-ASCII header value, so the dependency
    # gets a request whose header holds it. str.isdecimal() is True for it and
    # int() would accept it, so only the ASCII check stops it.
    request = FakeRequest({"x-organization-id": ["１"]})
    assert "１".isdecimal()

    with pytest.raises(InputValidationError) as caught:
        get_current_access(request, make_context())

    # The registered handler answers this error with the generic 422
    handler = app.exception_handlers[InputValidationError]
    response = asyncio.run(handler(request, caught.value))
    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert json.loads(response.body) == {"detail": "Invalid input"}


def test_missing_organization_header_is_refused(
    api_client, runtime, valid_session, seen_access
):
    response = api_client.get(CLIENTS_URL, headers={"Cookie": SESSION_COOKIE})

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == {"detail": "Invalid input"}
    assert seen_access == []


def test_identity_headers_and_parameters_have_no_effect(
    api_client, runtime, valid_session, seen_access
):
    response = api_client.get(
        CLIENTS_URL,
        params={"user_id": "99", "actor_user_id": "99"},
        headers={
            "Cookie": SESSION_COOKIE,
            "X-Organization-Id": "3",
            "X-Actor-User-Id": "99",
            "X-User-Role": "admin",
        },
    )

    assert response.status_code == status.HTTP_200_OK
    assert seen_access[0].user_id == USER_ID
