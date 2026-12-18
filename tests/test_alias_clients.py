"""Tests for the alias client service. No database is used.

The connection and the authorization are replaced. The protector and the store
are the test doubles of tests/alias_support.py, or the real "unavailable" ones
of the runtime.
"""

import ast
import hashlib
import logging
from pathlib import Path

import psycopg
import pytest

from carelog.security.errors import EncryptedDataError
from carelog.security.errors import KeyUnavailableError
from carelog.services import alias_clients
from carelog.services.alias_protection import ProtectedNickname
from carelog.services.alias_protection import UnavailableAliasClientStore
from carelog.services.alias_protection import UnavailableNicknameProtector
from carelog.services.authorization import CommitUnknownError
from carelog.services.exceptions import AdminRequiredError
from carelog.services.exceptions import AliasNicknameTakenError
from carelog.services.exceptions import AliasStorageUnavailableError
from carelog.services.exceptions import CustomerProfileRefusedError
from carelog.services.exceptions import InputValidationError
from carelog.services.exceptions import TransactionRolledBackError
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
        ("restore", alias_clients.restore_alias_client, (1, components)),
    ]


# The runtime build: the profile is not available


@pytest.mark.parametrize("policy", ["production-v1", "development"])
def test_runtime_refuses_every_operation(monkeypatch, database, policy):
    monkeypatch.setenv(POLICY_VARIABLE, policy)

    for name, operation, arguments in all_operations(None):
        with pytest.raises(CustomerProfileRefusedError):
            operation(access(), *arguments)

    assert "commit" not in database["log"]


def test_add_refuses_dsql_before_preparation_or_protection(monkeypatch):
    calls = []

    class Components:
        def __getattribute__(self, name):
            calls.append(name)
            raise AssertionError("components must not be used")

    def injected_engine():
        calls.append("engine")
        return alias_clients.ENGINE_DSQL

    monkeypatch.setattr(alias_clients, "get_database_engine", injected_engine)

    with pytest.raises(AliasStorageUnavailableError):
        alias_clients.add_alias_client(access(), {"nickname": CANARY}, Components())

    assert calls == ["engine"]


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
        ("store", "restore"),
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
    assert plain not in stored.lookup_digest
    # A keyed tag, never a digest that anyone could compute.
    assert stored.lookup_digest != hashlib.sha256(plain).digest()
    assert CANARY not in repr(stored)
    assert "payload" not in repr(stored)
    assert "wrapped_key" not in repr(stored)
    assert "lookup_digest" not in repr(stored)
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
        {"aad_version": 1},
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
        {"lookup_digest": b""},
        {"lookup_digest": b"0" * 33},
        {"lookup_digest": "0" * 32},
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
        {"lookup_digest": hashlib.sha256(CANARY.encode("utf-8")).digest()},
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


# Uniqueness (rule alias-unique-v1, enforced by the store like the UNIQUE
# constraint; the database proof is in tests/test_alias_storage_candidate.py)


@pytest.mark.parametrize(
    "second", ["Hilma", "hilma", "  Hilma ", "HILMA", "\uff28\uff49\uff4c\uff4d\uff41"]
)
def test_the_same_nickname_is_refused_in_one_organization(database, second):
    store = FakeStore()
    components = build_test_components(store=store)
    alias_clients.add_alias_client(access(), {"nickname": "Hilma"}, components)

    with pytest.raises(AliasNicknameTakenError) as caught:
        alias_clients.add_alias_client(access(), {"nickname": second}, components)

    assert str(caught.value) == "Nickname in use"
    assert len(store.rows) == 1
    assert database["log"] == ["commit", "rollback"]


@pytest.mark.parametrize("other", ["Hilma 2", "Hilda", "H\u00e4lma"])
def test_a_different_nickname_is_allowed(database, other):
    components = build_test_components()
    alias_clients.add_alias_client(access(), {"nickname": "Hilma"}, components)

    assert alias_clients.add_alias_client(access(), {"nickname": other}, components)


def test_the_same_nickname_is_allowed_in_another_organization(database):
    store = FakeStore()
    components = build_test_components(store=store)
    alias_clients.add_alias_client(access(), {"nickname": "Hilma"}, components)
    alias_clients.add_alias_client(
        access(OTHER_ORGANIZATION_ID), {"nickname": "Hilma"}, components
    )

    digests = []
    for row in store.rows.values():
        digests.append(row["protected_nickname"].lookup_digest)
    # Per-organization keys: the two digests cannot be compared.
    assert digests[0] != digests[1]


def test_renaming_to_a_taken_nickname_is_refused_and_changes_nothing(database):
    store = FakeStore()
    components = build_test_components(store=store)
    alias_clients.add_alias_client(access(), {"nickname": "Hilma"}, components)
    second = alias_clients.add_alias_client(access(), {"nickname": "Aino"}, components)
    before = dict(store.rows[(ORGANIZATION_ID, second)])

    with pytest.raises(AliasNicknameTakenError):
        alias_clients.update_alias_client(
            access(), second, {"nickname": " hilma"}, components
        )

    assert store.rows[(ORGANIZATION_ID, second)] == before


def test_renaming_to_the_own_nickname_in_another_case_is_allowed(database):
    components = build_test_components()
    client_id = alias_clients.add_alias_client(
        access(), {"nickname": "Hilma"}, components
    )

    assert alias_clients.update_alias_client(
        access(), client_id, {"nickname": "HILMA"}, components
    )
    assert alias_clients.get_alias_client(access(), client_id, components)[
        "nickname"
    ] == "HILMA"


def test_an_archived_client_keeps_its_nickname_and_can_be_restored(database):
    components = build_test_components()
    client_id = alias_clients.add_alias_client(
        access(), {"nickname": "Hilma"}, components
    )
    assert alias_clients.archive_alias_client(access(), client_id, components)

    with pytest.raises(AliasNicknameTakenError):
        alias_clients.add_alias_client(access(), {"nickname": "hilma"}, components)

    assert alias_clients.restore_alias_client(access(), client_id, components)
    listed = alias_clients.get_alias_clients(access(), components)
    assert listed == [{"id": client_id, "nickname": "Hilma", "archived": False}]


def test_restore_is_admin_only_and_scoped_to_the_organization(database):
    components = build_test_components()
    client_id = alias_clients.add_alias_client(
        access(), {"nickname": "Hilma"}, components
    )
    alias_clients.archive_alias_client(access(), client_id, components)

    assert not alias_clients.restore_alias_client(
        access(OTHER_ORGANIZATION_ID), client_id, components
    )
    database["role"] = "worker"
    with pytest.raises(AdminRequiredError):
        alias_clients.restore_alias_client(access(), client_id, components)


def test_an_archived_client_cannot_be_renamed_until_it_is_restored(database):
    store = FakeStore()
    protector = ConnectionWatchingProtector({"open": 0})
    components = build_test_components(protector=protector, store=store)
    client_id = alias_clients.add_alias_client(
        access(), {"nickname": "Hilma"}, components
    )
    assert alias_clients.archive_alias_client(access(), client_id, components)
    protect_calls = len(protector.open_at_protect)
    written = len(store.written)

    # Not found, as a missing client, and no key service call is made.
    assert alias_clients.update_alias_client(
        access(), client_id, {"nickname": "Uusi"}, components
    ) is False
    assert len(protector.open_at_protect) == protect_calls
    assert len(store.written) == written
    read = alias_clients.get_alias_client(access(), client_id, components)
    assert read == {"id": client_id, "nickname": "Hilma", "archived": True}

    # After a restore the same rename works again.
    assert alias_clients.restore_alias_client(access(), client_id, components)
    assert alias_clients.update_alias_client(
        access(), client_id, {"nickname": "Uusi"}, components
    )
    read = alias_clients.get_alias_client(access(), client_id, components)
    assert read == {"id": client_id, "nickname": "Uusi", "archived": False}


class ArchivingStore(FakeStore):
    """Another request archives the client between the read and the write."""

    def select(self, cursor, *, organization_id, client_id, for_update=False):
        row = super().select(
            cursor, organization_id=organization_id, client_id=client_id
        )
        if for_update and row is not None:
            row["archived_at"] = "archived"
        return row


def test_a_client_archived_before_the_write_is_not_renamed(database):
    store = ArchivingStore()
    components = build_test_components(store=store)
    client_id = alias_clients.add_alias_client(
        access(), {"nickname": "Hilma"}, components
    )
    written = len(store.written)
    revision = store.rows[(ORGANIZATION_ID, client_id)]["revision"]

    assert alias_clients.update_alias_client(
        access(), client_id, {"nickname": "Uusi"}, components
    ) is False
    assert len(store.written) == written
    assert store.rows[(ORGANIZATION_ID, client_id)]["revision"] == revision
    read = alias_clients.get_alias_client(access(), client_id, components)
    assert read == {"id": client_id, "nickname": "Hilma", "archived": True}


def test_the_store_does_not_rename_an_archived_client():
    store = FakeStore()
    store.insert(
        None,
        organization_id=ORGANIZATION_ID,
        actor_id=USER_ID,
        client_id=5,
        revision=1,
        protected=build_protected_nickname(),
    )
    assert store.archive(
        None, organization_id=ORGANIZATION_ID, actor_id=USER_ID, client_id=5
    )

    assert not store.update(
        None,
        organization_id=ORGANIZATION_ID,
        actor_id=USER_ID,
        client_id=5,
        revision=2,
        protected=build_protected_nickname(lookup_digest=b"u" * 32),
    )
    assert store.rows[(ORGANIZATION_ID, 5)]["revision"] == 1


def test_lists_are_bounded_pages_by_id(database):
    components = build_test_components()
    ids = []
    for name in ("Yksi", "Kaksi", "Kolme", "Nelja", "Viisi"):
        ids.append(
            alias_clients.add_alias_client(access(), {"nickname": name}, components)
        )

    first = alias_clients.get_alias_clients(access(), components, limit=2)
    rest = alias_clients.get_alias_clients(
        access(), components, after_id=first[-1]["id"], limit=50
    )

    listed = []
    for client in first + rest:
        listed.append(client["id"])
    assert listed == ids
    assert len(first) == 2


@pytest.mark.parametrize(
    ("after_id", "limit"),
    [(-1, 10), (0, 0), (0, 51), (0, True), ("0", 10), (2147483648, 10)],
)
def test_invalid_pages_are_refused_before_the_database(database, after_id, limit):
    with pytest.raises(InputValidationError):
        alias_clients.get_alias_clients(
            access(), build_test_components(), after_id=after_id, limit=limit
        )
    assert database["log"] == []


class OverfullStore(FakeStore):
    def select_active(self, cursor, *, organization_id, after_id, limit):
        rows = []
        for row in self.rows.values():
            rows.append(row)
        return rows


def test_a_store_that_ignores_the_limit_is_refused(database):
    store = OverfullStore()
    components = build_test_components(store=store)
    for name in ("Yksi", "Kaksi"):
        alias_clients.add_alias_client(access(), {"nickname": name}, components)

    with pytest.raises(AliasStorageUnavailableError):
        alias_clients.get_alias_clients(access(), components, limit=1)


def test_the_store_gets_a_digest_of_the_normalized_key_not_of_the_display_form(
    database,
):
    store = FakeStore()
    protector = FakeProtector()
    components = build_test_components(protector=protector, store=store)
    alias_clients.add_alias_client(access(), {"nickname": " Hilma "}, components)

    stored = store.written[0]
    for text in ("Hilma", "hilma", " Hilma "):
        assert hashlib.sha256(text.encode("utf-8")).digest() != stored.lookup_digest
        assert text.encode("utf-8") not in stored.payload


# The key service is never called inside a transaction (review finding 2)


class ConnectionWatchingProtector(FakeProtector):
    """Records how many connections were open whenever it was called."""

    def __init__(self, state):
        super().__init__()
        self.state = state
        self.open_at_protect = []

    def protect(self, **values):
        self.open_at_protect.append(self.state["open"])
        return super().protect(**values)


@pytest.fixture
def watched(monkeypatch, database):
    state = {"open": 0}

    def connect():
        state["open"] = state["open"] + 1
        return FakeConnection(database["log"])

    def close(connection):
        state["open"] = state["open"] - 1

    monkeypatch.setattr(alias_clients, "get_postgres_connection", connect)
    monkeypatch.setattr(FakeConnection, "close", close)
    return state


def test_create_and_rename_protect_with_no_connection_open(watched):
    protector = ConnectionWatchingProtector(watched)
    components = build_test_components(protector=protector)
    client_id = alias_clients.add_alias_client(access(), {"nickname": "Eka"}, components)
    alias_clients.update_alias_client(access(), client_id, {"nickname": "Toka"}, components)

    assert protector.open_at_protect == [0, 0]
    assert watched["open"] == 0


def test_a_worker_is_refused_before_any_key_service_call(database):
    database["role"] = "worker"
    protector = ConnectionWatchingProtector({"open": 0})
    components = build_test_components(protector=protector)

    with pytest.raises(AdminRequiredError):
        alias_clients.add_alias_client(access(), {"nickname": CANARY}, components)
    with pytest.raises(AdminRequiredError):
        alias_clients.update_alias_client(access(), 1, {"nickname": CANARY}, components)

    assert protector.open_at_protect == []


def test_refused_input_never_reaches_the_key_service(database):
    protector = ConnectionWatchingProtector({"open": 0})
    components = build_test_components(protector=protector)

    with pytest.raises(InputValidationError):
        alias_clients.add_alias_client(access(), {"nickname": "Koti"}, components)

    assert protector.open_at_protect == []


class RacingStore(FakeStore):
    """Another change takes the next revision between the read and the write."""

    def select(self, cursor, *, organization_id, client_id, for_update=False):
        row = super().select(
            cursor, organization_id=organization_id, client_id=client_id
        )
        if for_update and row is not None:
            row["revision"] = row["revision"] + 1
        return row


def test_a_change_between_read_and_write_saves_nothing(database):
    store = RacingStore()
    components = build_test_components(store=store)
    client_id = alias_clients.add_alias_client(access(), {"nickname": "Eka"}, components)
    written = len(store.written)

    with pytest.raises(TransactionRolledBackError):
        alias_clients.update_alias_client(
            access(), client_id, {"nickname": "Toka"}, components
        )

    assert len(store.written) == written


class FlakyStore(FakeStore):
    """The first insert ends in a certain rollback that the runner retries."""

    def __init__(self):
        super().__init__()
        self.failures = 1

    def insert(self, cursor, **values):
        if self.failures > 0:
            self.failures = self.failures - 1
            raise psycopg.errors.SerializationFailure()
        super().insert(cursor, **values)


def test_a_retried_write_stores_the_same_envelope_without_new_key_calls(database):
    store = FlakyStore()
    protector = ConnectionWatchingProtector({"open": 0})
    components = build_test_components(protector=protector, store=store)

    alias_clients.add_alias_client(access(), {"nickname": CANARY}, components)

    assert len(protector.open_at_protect) == 1
    assert len(store.written) == 1


# An unknown commit result never lets a repeated request store a duplicate


class CommitFailsOnce(FakeConnection):
    """The commit reaches the store but its result is lost once."""

    failures = [1]

    def commit(self):
        super().commit()
        if CommitFailsOnce.failures[0] > 0:
            CommitFailsOnce.failures[0] = CommitFailsOnce.failures[0] - 1
            raise psycopg.OperationalError("synthetic lost commit")


def test_a_repeat_after_an_unknown_commit_result_is_refused(monkeypatch, database):
    log = database["log"]

    def connect():
        return CommitFailsOnce(log)

    monkeypatch.setattr(alias_clients, "get_postgres_connection", connect)
    store = FakeStore()
    components = build_test_components(store=store)

    with pytest.raises(CommitUnknownError):
        alias_clients.add_alias_client(access(), {"nickname": CANARY}, components)

    # The client repeats the request: the stored nickname refuses it.
    with pytest.raises(AliasNicknameTakenError):
        alias_clients.add_alias_client(access(), {"nickname": CANARY}, components)
    assert len(store.rows) == 1


# Unicode edge cases of the uniqueness rule through the service


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("ﬁona", "fiona"),
        ("René", "René"),
        ("Οδός", "οδόσ"),
        ("Åsa", "Åsa"),
        ("Hilma　Esimerkki", "hilma esimerkki"),
    ],
    ids=["ligature", "combining-acute", "greek-final-sigma", "ring-above", "ideographic-space"],
)
def test_equivalent_unicode_spellings_collide(database, first, second):
    components = build_test_components()
    alias_clients.add_alias_client(access(), {"nickname": first}, components)

    with pytest.raises(AliasNicknameTakenError):
        alias_clients.add_alias_client(access(), {"nickname": second}, components)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("Hilma", "Нilma"),
        ("Sara", "Särä"),
        ("Koira", "Koira 2"),
        ("Ilona", "ılona"),
    ],
    ids=["cyrillic-homoglyph", "umlauts", "suffix", "dotless-i"],
)
def test_distinct_nicknames_do_not_collide(database, first, second):
    components = build_test_components()
    alias_clients.add_alias_client(access(), {"nickname": first}, components)

    assert alias_clients.add_alias_client(access(), {"nickname": second}, components)


@pytest.mark.parametrize(
    "value",
    ["Hil​ma", "Hil‍ma", "Hilma‮", "ㅤ", "Hil\u0000ma", "Hilma "],
    ids=["zero-width-space", "zero-width-joiner", "bidi-override", "hangul-filler", "nul", "line-separator"],
)
def test_invisible_and_control_characters_are_refused(database, value):
    store = FakeStore()
    with pytest.raises(InputValidationError):
        alias_clients.add_alias_client(
            access(), {"nickname": value}, build_test_components(store=store)
        )
    assert store.written == []


@pytest.mark.parametrize("stage", ("statement", "commit", "unknown"))
def test_guarded_read_never_returns_a_losing_snapshot(monkeypatch, database, stage):
    from dataclasses import replace

    components = replace(
        build_test_components(),
        organization_policy=alias_clients.load_database_organization_profile_policy,
    )
    sessions = []
    decisions = []

    class Session(FakeConnection):
        def commit(self):
            if stage == "unknown":
                raise psycopg.OperationalError("lost reply")
            if stage == "commit":
                raise psycopg.errors.SerializationFailure()
            super().commit()

    def connect():
        session = Session(database["log"])
        sessions.append(session)
        return session

    def resolve(cursor, parts, organization_id, operation):
        decisions.append(organization_id)
        if len(decisions) > 1:
            raise CustomerProfileRefusedError("revoked")
        if stage == "statement":
            raise psycopg.errors.SerializationFailure()

    monkeypatch.setattr(alias_clients, "get_postgres_connection", connect)
    monkeypatch.setattr(alias_clients, "_resolve", resolve)
    if stage == "unknown":
        with pytest.raises(CommitUnknownError):
            alias_clients.get_alias_clients(access(), components)
        assert len(sessions) == 1
    else:
        with pytest.raises(CustomerProfileRefusedError):
            alias_clients.get_alias_clients(access(), components)
        assert decisions == [ORGANIZATION_ID, ORGANIZATION_ID]
        assert len(sessions) == 2
        assert sessions[0] is not sessions[1]
