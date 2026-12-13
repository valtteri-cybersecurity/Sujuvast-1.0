"""HTTP contract of the alias clients. No database is used."""

import logging

import pytest

from carelog.services import alias_clients
from carelog.services.alias_protection import UnavailableNicknameProtector
from tests.alias_support import build_test_components
from tests.test_alias_clients import CANARY
from tests.test_alias_clients import POLICY_VARIABLE
from tests.test_alias_clients import USER_ID
from tests.test_alias_clients import database

# The fixture is used by name below.
__all__ = ["database"]

ROUTES = [
    ("GET", "/api/v1/alias-clients", None),
    ("POST", "/api/v1/alias-clients", {"nickname": CANARY}),
    ("GET", "/api/v1/alias-clients/1", None),
    ("PATCH", "/api/v1/alias-clients/1", {"nickname": CANARY}),
    ("POST", "/api/v1/alias-clients/1/archive", None),
    ("POST", "/api/v1/alias-clients/1/restore", None),
]


def use_components(monkeypatch, components):
    def build():
        return components

    monkeypatch.setattr(alias_clients, "build_alias_components", build)


@pytest.mark.parametrize("policy", ["production-v1", "development"])
@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_the_runtime_answers_a_fixed_403(
    monkeypatch, caplog, api_client, as_user, database, policy, method, path, body
):
    monkeypatch.setenv(POLICY_VARIABLE, policy)
    caplog.set_level(logging.DEBUG)

    with as_user(USER_ID):
        response = api_client.request(method, path, json=body)

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}
    assert "commit" not in database["log"]
    assert CANARY not in caplog.text


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_every_route_needs_a_session(api_client, method, path, body):
    response = api_client.request(method, path, json=body)

    assert response.status_code in (401, 403, 503)
    assert CANARY not in response.text


def test_the_alias_contract_holds_only_id_nickname_and_archived(
    monkeypatch, api_client, as_user, database
):
    use_components(monkeypatch, build_test_components())

    with as_user(USER_ID):
        created = api_client.post("/api/v1/alias-clients", json={"nickname": CANARY})
        client_id = created.json()["id"]
        listed = api_client.get("/api/v1/alias-clients")
        read = api_client.get("/api/v1/alias-clients/" + str(client_id))
        changed = api_client.patch(
            "/api/v1/alias-clients/" + str(client_id), json={"nickname": "Uusi"}
        )
        archived = api_client.post(
            "/api/v1/alias-clients/" + str(client_id) + "/archive"
        )
        missing = api_client.get("/api/v1/alias-clients/999")

    expected = {"id": client_id, "nickname": CANARY, "archived": False}
    assert created.status_code == 201
    assert created.json() == {"id": client_id}
    assert listed.json() == [expected]
    assert read.json() == expected
    assert changed.status_code == 204
    assert archived.status_code == 204
    assert missing.status_code == 404
    assert missing.json() == {"detail": "Client not found"}


def test_an_archived_client_is_a_404_on_rename_until_restored(
    monkeypatch, api_client, as_user, database
):
    use_components(monkeypatch, build_test_components())

    with as_user(USER_ID):
        created = api_client.post("/api/v1/alias-clients", json={"nickname": CANARY})
        path = "/api/v1/alias-clients/" + str(created.json()["id"])
        archived = api_client.post(path + "/archive")
        refused = api_client.patch(path, json={"nickname": "Uusi"})
        unchanged = api_client.get(path)
        restored = api_client.post(path + "/restore")
        renamed = api_client.patch(path, json={"nickname": "Uusi"})
        read = api_client.get(path)

    assert archived.status_code == 204
    assert refused.status_code == 404
    assert refused.json() == {"detail": "Client not found"}
    assert unchanged.json()["nickname"] == CANARY
    assert unchanged.json()["archived"] is True
    assert restored.status_code == 204
    assert renamed.status_code == 204
    assert read.json()["nickname"] == "Uusi"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"nickname": 5},
        {"nickname": None},
        {"nickname": CANARY, "first_name": CANARY},
        {"nickname": CANARY, "address": CANARY},
        {"nickname": CANARY, "organization_id": 2},
        {"nickname": CANARY + "@"},
    ],
)
def test_refused_bodies_get_a_fixed_422_without_the_input(
    monkeypatch, caplog, api_client, as_user, database, body
):
    use_components(monkeypatch, build_test_components())
    caplog.set_level(logging.DEBUG)

    with as_user(USER_ID):
        response = api_client.post("/api/v1/alias-clients", json=body)

    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid input"}
    assert CANARY not in caplog.text


def test_missing_protection_answers_a_fixed_503(
    monkeypatch, caplog, api_client, as_user, database
):
    use_components(
        monkeypatch,
        build_test_components(protector=UnavailableNicknameProtector()),
    )
    caplog.set_level(logging.DEBUG)

    with as_user(USER_ID):
        response = api_client.post("/api/v1/alias-clients", json={"nickname": CANARY})

    assert response.status_code == 503
    assert response.json() == {"detail": "Service unavailable"}
    assert CANARY not in caplog.text


def test_a_taken_nickname_is_a_fixed_409_without_the_other_client(
    monkeypatch, caplog, api_client, as_user, database
):
    use_components(monkeypatch, build_test_components())
    caplog.set_level(logging.DEBUG)

    with as_user(USER_ID):
        first = api_client.post("/api/v1/alias-clients", json={"nickname": CANARY})
        second = api_client.post(
            "/api/v1/alias-clients", json={"nickname": "  " + CANARY.upper()}
        )
        other = api_client.post("/api/v1/alias-clients", json={"nickname": "Toinen"})
        renamed = api_client.patch(
            "/api/v1/alias-clients/" + str(other.json()["id"]),
            json={"nickname": CANARY},
        )

    for response in (second, renamed):
        assert response.status_code == 409
        assert response.json() == {"detail": "Nickname in use"}
        assert response.headers["cache-control"] == "no-store"
        assert str(first.json()["id"]) not in response.text
    assert CANARY not in caplog.text
    assert CANARY.upper() not in caplog.text


@pytest.mark.parametrize("query", ["limit=0", "limit=51", "after_id=-1", "limit=x"])
def test_invalid_pages_are_a_fixed_422(
    monkeypatch, api_client, as_user, database, query
):
    use_components(monkeypatch, build_test_components())

    with as_user(USER_ID):
        response = api_client.get("/api/v1/alias-clients?" + query)

    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid input"}
