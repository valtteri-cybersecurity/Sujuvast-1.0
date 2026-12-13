"""HTTP answers of the business profile gate. No database is used."""

import logging

import pytest

from tests.test_profile_gate import CANARY
from tests.test_profile_gate import POLICY_VARIABLE
from tests.test_profile_gate import USER_ID
from tests.test_profile_gate import prepare_service


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/api/v1/clients", None),
        ("GET", "/api/v1/clients/1", None),
        ("POST", "/api/v1/clients", {"first_name": CANARY, "last_name": CANARY}),
        ("PATCH", "/api/v1/clients/1", {"first_name": CANARY}),
    ],
)
def test_refusal_is_a_fixed_403_without_input_in_body_or_log(
    monkeypatch, caplog, api_client, as_user, method, path, body
):
    module, calls = prepare_service(monkeypatch, "clients")
    monkeypatch.setenv(POLICY_VARIABLE, "production-v1")
    caplog.set_level(logging.DEBUG)

    with as_user(USER_ID):
        response = api_client.request(method, path, json=body)

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}
    assert calls == []
    assert CANARY not in caplog.text


def test_missing_policy_is_a_fixed_503(monkeypatch, api_client, as_user):
    module, calls = prepare_service(monkeypatch, "clients")
    monkeypatch.delenv(POLICY_VARIABLE, raising=False)

    with as_user(USER_ID):
        response = api_client.get("/api/v1/clients")

    assert response.status_code == 503
    assert response.json() == {"detail": "Service unavailable"}
    assert calls == []
