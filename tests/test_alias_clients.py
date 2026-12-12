"""Tests for the alias client service. No database is used.

The connection and the authorization are replaced. The protector and the store
are the test doubles of tests/alias_support.py, or the real "unavailable" ones
of the runtime.
"""

import ast
import hashlib
import logging
from pathlib import Path

import pytest

from carelog.security.errors import EncryptedDataError
from carelog.security.errors import KeyUnavailableError
from carelog.services import alias_clients
from carelog.services.alias_protection import ProtectedNickname
from carelog.services.alias_protection import UnavailableAliasClientStore
from carelog.services.alias_protection import UnavailableNicknameProtector
from carelog.services.exceptions import AdminRequiredError
from carelog.services.exceptions import AliasStorageUnavailableError
from carelog.services.exceptions import CustomerProfileRefusedError
from carelog.services.exceptions import InputValidationError
from carelog.services.profile_gate import load_organization_profile_policy
from carelog.services.profile_runtime import build_profile_resolver
from tests.alias_support import FakeProtector
from tests.alias_support import FakeStore
from tests.alias_support import build_protected_nickname
from tests.alias_support import build_test_components
from tests.postgres_helpers import make_access

PROJECT_ROOT = Path(__file__).resolve().parents[1]

ORGANIZATION_ID = 1
OTHER_ORGANIZATION_ID = 2
USER_ID = 7
POLICY_VARIABLE = "CARELOG_CUSTOMER_PROFILE_POLICY"
CANARY = "Aliascanary Ankka"


class FakeCursor:
    def execute(self, sql, parameters=None):
        pass

    def close(self):
        pass


class FakeConnection:
    def __init__(self, log):
        self.log = log

    def cursor(self):
        return FakeCursor()

    def commit(self):
        self.log.append("commit")

    def rollback(self):
        self.log.append("rollback")

    def close(self):
        pass


@pytest.fixture
def database(monkeypatch):
    """Replace the connection and the authorization; return what happened."""
    state = {"log": [], "role": "admin"}

    def connect():
        return FakeConnection(state["log"])

    def authorize(cursor, access):
        return {
            "id": USER_ID,
            "organization_id": access.organization_id,
            "role": state["role"],
        }

    monkeypatch.setattr(alias_clients, "get_postgres_connection", connect)
    monkeypatch.setattr(alias_clients, "authorize_read", authorize)
    monkeypatch.setattr(alias_clients, "authorize_write", authorize)
    return state


def access(organization_id=ORGANIZATION_ID):
    return make_access(USER_ID, organization_id)


def all_operations(components):
    return [
        ("add", alias_clients.add_alias_client, ({"nickname": CANARY}, components)),
        ("get", alias_clients.get_alias_client, (1, components)),
        ("list", alias_clients.get_alias_clients, (components,)),
        ("update", alias_clients.update_alias_client, (1, {"nickname": CANARY}, components)),
        ("archive", alias_clients.archive_alias_client, (1, components)),
    ]


# The runtime build: the profile is not available


@pytest.mark.parametrize("policy", ["production-v1", "development"])
def test_runtime_refuses_every_operation(monkeypatch, database, policy):
    monkeypatch.setenv(POLICY_VARIABLE, policy)

    for name, operation, arguments in all_operations(None):
        with pytest.raises(CustomerProfileRefusedError):
            operation(access(), *arguments)

    assert "commit" not in database["log"]


def test_runtime_resolver_refuses_even_with_a_working_protector_and_store(database):
    store = FakeStore()
    components = build_test_components(
        store=store,
        resolver=build_profile_resolver(),
        grant=load_organization_profile_policy,
    )

    for name, operation, arguments in all_operations(components):
        with pytest.raises(CustomerProfileRefusedError):
            operation(access(), *arguments)

    assert store.written == []
    assert store.rows == {}


def test_an_organization_without_the_grant_is_refused(database):
    store = FakeStore()
    components = build_test_components(
        store=store, grant=load_organization_profile_policy
    )

    for name, operation, arguments in all_operations(components):
        with pytest.raises(CustomerProfileRefusedError):
            operation(access(), *arguments)

    assert store.written == []


def test_the_runtime_parts_cannot_save_anything():
    components = alias_clients.build_alias_components()

    assert type(components.protector) is UnavailableNicknameProtector
    assert type(components.store) is UnavailableAliasClientStore


@pytest.mark.parametrize(
    ("part", "name"),
    [
        ("protector", "protect"),
        ("protector", "reveal"),
        ("store", "reserve_client_id"),
        ("store", "insert"),
        ("store", "select"),
        ("store", "select_active"),
        ("store", "update"),
        ("store", "archive"),
    ],
)
def test_every_unavailable_call_refuses(part, name):
    if part == "protector":
        method = getattr(UnavailableNicknameProtector(), name)
        arguments = ()
    else:
        method = getattr(UnavailableAliasClientStore(), name)
        arguments = (FakeCursor(),)

    with pytest.raises(AliasStorageUnavailableError):
        method(*arguments)


@pytest.mark.parametrize("unavailable", ["protector", "store"])
def test_a_missing_part_saves_nothing(database, unavailable):
    store = FakeStore()
    if unavailable == "protector":
        components = build_test_components(
            protector=UnavailableNicknameProtector(), store=store
        )
    else:
        components = build_test_components(store=UnavailableAliasClientStore())

    with pytest.raises(AliasStorageUnavailableError):
        alias_clients.add_alias_client(access(), {"nickname": CANARY}, components)

    assert store.written == []
    assert "commit" not in database["log"]


# The logic with a protector and a store


def test_create_gives_the_store_only_the_protected_nickname(database):
    store = FakeStore()
    components = build_test_components(store=store)

    client_id = alias_clients.add_alias_client(
        access(), {"nickname": "  " + CANARY + "  "}, components
    )

    assert client_id == 101
    assert len(store.written) == 1
    stored = store.written[0]
    assert type(stored) is ProtectedNickname
    plain = CANARY.encode("utf-8")
    assert plain not in stored.payload
    assert plain not in stored.lookup_tag
    # A keyed tag, never a digest that anyone could compute.
    assert stored.lookup_tag != hashlib.sha256(plain).digest()
    assert CANARY not in repr(stored)
    assert "payload" not in repr(stored)
    assert "wrapped_key" not in repr(stored)
    assert "lookup_tag" not in repr(stored)
    assert database["log"] == ["commit"]


def test_read_list_update_and_archive(database):
    components = build_test_components()
    client_id = alias_clients.add_alias_client(
        access(), {"nickname": CANARY}, components
    )

    expected = {"id": client_id, "nickname": CANARY, "archived": False}
    assert alias_clients.get_alias_client(access(), client_id, components) == expected
    assert alias_clients.get_alias_clients(access(), components) == [expected]

    assert alias_clients.update_alias_client(
        access(), client_id, {"nickname": "Uusi"}, components
    )
    read = alias_clients.get_alias_client(access(), client_id, components)
    assert read["nickname"] == "Uusi"

    assert alias_clients.archive_alias_client(access(), client_id, components)
    assert alias_clients.get_alias_clients(access(), components) == []


def test_missing_clients_are_not_found(database):
    components = build_test_components()

    assert alias_clients.get_alias_client(access(), 5, components) is None
    assert not alias_clients.update_alias_client(
        access(), 5, {"nickname": CANARY}, components
    )
    assert not alias_clients.archive_alias_client(access(), 5, components)


def test_another_organization_sees_and_changes_nothing(database):
    store = FakeStore()
    components = build_test_components(store=store)
    client_id = alias_clients.add_alias_client(
        access(), {"nickname": CANARY}, components
    )
    other = access(OTHER_ORGANIZATION_ID)

    assert alias_clients.get_alias_client(other, client_id, components) is None
    assert alias_clients.get_alias_clients(other, components) == []
    assert not alias_clients.update_alias_client(
        other, client_id, {"nickname": "Toinen"}, components
    )
    assert not alias_clients.archive_alias_client(other, client_id, components)


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"nickname": ""},
        {"nickname": "nimi@esimerkki.fi"},
        {"nickname": "040 123 4567"},
        {"nickname": "Koti"},
        {"nickname": "x" * 61},
        {"nickname": None},
        {"nickname": CANARY, "first_name": CANARY},
        {"nickname": CANARY, "street_address": CANARY},
        {"first_name": CANARY, "last_name": CANARY},
    ],
)
def test_refused_fields_save_nothing(database, fields):
    store = FakeStore()
    components = build_test_components(store=store)

    with pytest.raises(InputValidationError) as caught:
        alias_clients.add_alias_client(access(), fields, components)
    assert CANARY not in str(caught.value)

    with pytest.raises(InputValidationError):
        alias_clients.update_alias_client(access(), 1, fields, components)

    assert store.written == []
    assert "commit" not in database["log"]


@pytest.mark.parametrize("name", ["add", "update", "archive"])
def test_a_worker_cannot_write(database, name):
    database["role"] = "worker"
    store = FakeStore()
    components = build_test_components(store=store)

    for operation_name, operation, arguments in all_operations(components):
        if operation_name == name:
            with pytest.raises(AdminRequiredError):
                operation(access(), *arguments)

    assert store.written == []


class ReturningProtector(FakeProtector):
    def __init__(self, result):
        super().__init__()
        self.result = result

    def protect(self, **values):
        return self.result


@pytest.mark.parametrize("result", [None, CANARY, CANARY.encode("utf-8"), {}])
def test_anything_but_the_protected_form_never_reaches_the_store(database, result):
    store = FakeStore()
    components = build_test_components(
        protector=ReturningProtector(result), store=store
    )

    with pytest.raises(AliasStorageUnavailableError):
        alias_clients.add_alias_client(access(), {"nickname": CANARY}, components)

    assert store.written == []
    assert "commit" not in database["log"]


class FailingProtector(FakeProtector):
    def __init__(self, error):
        super().__init__()
        self.error = error

    def protect(self, **values):
        raise self.error

    def reveal(self, **values):
        raise self.error


@pytest.mark.parametrize(
    "error", [KeyUnavailableError("key"), EncryptedDataError("data")]
)
def test_key_and_data_errors_give_one_fixed_answer(database, error):
    store = FakeStore()
    good = build_test_components(store=store)
    client_id = alias_clients.add_alias_client(access(), {"nickname": CANARY}, good)
    broken = build_test_components(protector=FailingProtector(error), store=store)

    for operation, arguments in (
        (alias_clients.add_alias_client, ({"nickname": CANARY}, broken)),
        (alias_clients.get_alias_client, (client_id, broken)),
        (alias_clients.get_alias_clients, (broken,)),
    ):
        with pytest.raises(AliasStorageUnavailableError) as caught:
            operation(access(), *arguments)
        assert caught.value.__cause__ is None
        assert caught.value.__suppress_context__


@pytest.mark.parametrize(
    "change",
    [
        {"first_name": "Etunimi"},
        {"street_address": "Katu 1"},
        {"protected_nickname": CANARY},
        {"protected_nickname": None},
    ],
)
def test_a_row_outside_the_contract_is_never_shown(database, change):
    store = FakeStore()
    components = build_test_components(store=store)
    client_id = alias_clients.add_alias_client(
        access(), {"nickname": CANARY}, components
    )
    store.rows[(ORGANIZATION_ID, client_id)].update(change)

    with pytest.raises(AliasStorageUnavailableError):
        alias_clients.get_alias_client(access(), client_id, components)


def test_a_ciphertext_of_another_client_is_refused(database):
    store = FakeStore()
    components = build_test_components(store=store)
    first = alias_clients.add_alias_client(access(), {"nickname": "Eka"}, components)
    second = alias_clients.add_alias_client(access(), {"nickname": "Toka"}, components)
    moved = store.rows[(ORGANIZATION_ID, first)]["protected_nickname"]
    store.rows[(ORGANIZATION_ID, second)]["protected_nickname"] = moved

    with pytest.raises(AliasStorageUnavailableError):
        alias_clients.get_alias_client(access(), second, components)


def test_nothing_is_logged(database, caplog):
    caplog.set_level(logging.DEBUG)
    components = build_test_components()
    client_id = alias_clients.add_alias_client(
        access(), {"nickname": CANARY}, components
    )
    alias_clients.get_alias_client(access(), client_id, components)

    assert CANARY not in caplog.text


@pytest.mark.parametrize(
    "change",
    [
        {"aad_version": 0},
        {"aad_version": True},
        {"dek_id": b"d" * 15},
        {"dek_id": "d" * 16},
        {"provider_id": ""},
        {"provider_id": "p" * 65},
        {"kek_id": None},
        {"kek_version": 0},
        {"wrapped_key": b""},
        {"wrapped_key": b"w" * 4097},
        {"payload": CANARY},
        {"payload": bytearray(80)},
        {"payload": b"p" * 34},
        {"payload": CANARY.encode("utf-8")},
        {"lookup_tag": b""},
        {"lookup_tag": b"0" * 33},
        {"lookup_tag": "0" * 32},
    ],
)
def test_protected_nickname_accepts_only_a_stored_envelope(change):
    with pytest.raises((TypeError, ValueError)):
        build_protected_nickname(**change)


@pytest.mark.parametrize(
    "change",
    [
        # The text itself inside a long value
        {"payload": b"header" * 10 + CANARY.encode("utf-8")},
        {"wrapped_key": b"header" + CANARY.encode("utf-8")},
        # An unkeyed digest as the lookup tag
        {"lookup_tag": hashlib.sha256(CANARY.encode("utf-8")).digest()},
        # Too short to hold the text and a seal
        {"payload": b"0" * 40},
    ],
    ids=["clear-text-payload", "clear-text-key", "unkeyed-digest", "too-short"],
)
def test_a_visibly_unprotected_result_never_reaches_the_store(database, change):
    store = FakeStore()
    components = build_test_components(
        protector=ReturningProtector(build_protected_nickname(**change)),
        store=store,
    )

    with pytest.raises(AliasStorageUnavailableError):
        alias_clients.add_alias_client(access(), {"nickname": CANARY}, components)

    assert store.written == []
    assert "commit" not in database["log"]


def test_every_change_takes_a_new_revision_and_old_ciphertext_is_refused(database):
    store = FakeStore()
    components = build_test_components(store=store)
    client_id = alias_clients.add_alias_client(
        access(), {"nickname": "Eka"}, components
    )
    row = store.rows[(ORGANIZATION_ID, client_id)]
    first = row["protected_nickname"]

    alias_clients.update_alias_client(
        access(), client_id, {"nickname": "Toka"}, components
    )
    assert row["revision"] == 2

    # An older value written back does not open under the current revision.
    row["protected_nickname"] = first
    with pytest.raises(AliasStorageUnavailableError):
        alias_clients.get_alias_client(access(), client_id, components)


class ClosingLog(FakeProtector):
    """Records what the connection had done when a value was opened."""

    def __init__(self, log):
        super().__init__()
        self.log = log
        self.seen = []

    def reveal(self, **values):
        self.seen.append(list(self.log))
        return super().reveal(**values)


def test_nicknames_are_opened_after_the_connection_is_closed(monkeypatch, database):
    log = database["log"]

    def close(connection):
        log.append("close")

    monkeypatch.setattr(FakeConnection, "close", close)
    protector = ClosingLog(log)
    components = build_test_components(protector=protector)
    client_id = alias_clients.add_alias_client(
        access(), {"nickname": CANARY}, components
    )
    log.clear()

    alias_clients.get_alias_client(access(), client_id, components)
    alias_clients.get_alias_clients(access(), components)

    assert protector.seen == [["close"], ["close", "close"]]


def test_the_alias_service_uses_no_person_repository():
    tree = ast.parse(
        (PROJECT_ROOT / "carelog" / "services" / "alias_clients.py").read_text(
            encoding="utf-8"
        )
    )
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert not node.module.startswith("carelog.database.repositories")
            assert not node.module.startswith("carelog.profiles.business")
