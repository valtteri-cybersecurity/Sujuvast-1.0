# PROFILE-ALIAS-02: database tests of the unregistered alias storage candidate
# (carelog/database/postgres_migrations/alias_storage_candidate.py) and of the
# PostgreSQL alias store. The profile migration and the candidate are applied
# by hand to a disposable test database, because postgres_migrate.py runs
# neither. Only synthetic data is used. These tests need the PostgreSQL test
# server; they prove the uniqueness and the isolation at the database level,
# which the tests with a fake store cannot.

from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from carelog.database import postgres_migrate
from carelog.database import profile_alias_permissions_candidate
from carelog.database.postgres_migrations import alias_storage_candidate
from carelog.database.postgres_migrations import profile_grants_candidate
from carelog.database.repositories.insert_client import (
    insert_client as repository_insert_client,
)
from carelog.database.repositories.profile_grants import grant_alias_profile
from carelog.database.repositories.update_client import update_client_record
from carelog.services import alias_clients
from carelog.services.alias_store import PostgresAliasClientStore
from carelog.services.exceptions import AliasNicknameTakenError
from tests.alias_support import build_protected_nickname
from tests.alias_support import build_test_components
from tests.postgres_helpers import insert_membership
from tests.postgres_helpers import insert_organization
from tests.postgres_helpers import insert_test_users
from tests.postgres_helpers import make_access
from tests.test_auth_runtime_roles import runtime_roles


class AliasDatabase:
    def __init__(self, cursor, connect, users, other_organization_id, other_admin):
        self.cursor = cursor
        self.connect = connect
        self.users = users
        self.organization_id = users.organization_id
        self.other_organization_id = other_organization_id
        self.other_admin = other_admin

    def access(self, organization_id=None, user_id=None):
        if organization_id is None:
            organization_id = self.organization_id
        if user_id is None:
            if organization_id == self.organization_id:
                user_id = self.users["admin"]
            else:
                user_id = self.other_admin
        return make_access(user_id, organization_id)


@pytest.fixture
def alias_database(migrated_cursor, connect_to_test_postgres, monkeypatch, runtime_roles):
    cursor = migrated_cursor
    alias_storage_candidate.upgrade(cursor)
    alias_storage_candidate.validate(cursor)
    profile_grants_candidate.validate(cursor)

    users = insert_test_users(cursor)
    other_organization_id = insert_organization(cursor, "Other test organization")
    insert_membership(cursor, other_organization_id, users["admin"], "admin")

    _, create_role = runtime_roles
    operator_role, operator_connect = create_role("operator")
    app_role, _ = create_role("auth")
    profile_alias_permissions_candidate.apply(cursor, app_role, operator_role)
    with operator_connect() as connection:
        with connection.cursor() as operator:
            for organization_id in (users.organization_id, other_organization_id):
                assert grant_alias_profile(operator, organization_id, "ALIAS-TEST") is not None

    database = cursor.connection.info.dbname

    def connect():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr(alias_clients, "get_postgres_connection", connect)
    return AliasDatabase(cursor, connect, users, other_organization_id, users["admin"])


def components():
    return build_test_components(
        store=PostgresAliasClientStore(),
        grant=alias_clients.load_database_organization_profile_policy,
    )


def count_alias_rows(cursor):
    cursor.execute("SELECT count(*) FROM clients WHERE profile_type = 'alias'")
    return cursor.fetchone()[0]


# The candidate is offline


def test_the_candidate_is_not_registered():
    upgrades = []
    for version, table, upgrade in postgres_migrate.MIGRATIONS:
        upgrades.append(upgrade)
    assert alias_storage_candidate.upgrade not in upgrades


def test_the_registered_schema_has_no_alias_columns(migrated_cursor):
    migrated_cursor.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'clients' AND column_name = 'alias_lookup_digest'"
    )
    assert migrated_cursor.fetchall() == []


def profile_grant_schema(migrated_cursor):
    profile_grants_candidate.validate(migrated_cursor)
    return migrated_cursor


def test_profile_grant_validator_rejects_missing_column(migrated_cursor):
    cursor = profile_grant_schema(migrated_cursor)
    cursor.execute(
        "ALTER TABLE organization_profile_grants "
        "DROP COLUMN generation CASCADE"
    )

    with pytest.raises(RuntimeError):
        postgres_migrate.validate_schema(cursor, set(range(1, 30)))


def test_profile_grant_validator_rejects_extra_column(migrated_cursor):
    cursor = profile_grant_schema(migrated_cursor)
    cursor.execute(
        "ALTER TABLE organization_profile_grants "
        "ADD COLUMN unexpected_profile_grant_value TEXT"
    )

    with pytest.raises(RuntimeError):
        postgres_migrate.validate_schema(cursor, set(range(1, 30)))


def test_profile_grant_validator_rejects_changed_column_definition(migrated_cursor):
    cursor = profile_grant_schema(migrated_cursor)
    cursor.execute(
        "ALTER TABLE organization_profile_grants "
        "ALTER COLUMN operator_reference TYPE VARCHAR(63)"
    )

    with pytest.raises(RuntimeError):
        postgres_migrate.validate_schema(cursor, set(range(1, 30)))


def test_profile_grant_validator_rejects_same_named_wrong_check(migrated_cursor):
    cursor = profile_grant_schema(migrated_cursor)
    cursor.execute(
        "ALTER TABLE organization_profile_grants "
        "DROP CONSTRAINT chk_organization_profile_generation"
    )
    cursor.execute(
        "ALTER TABLE organization_profile_grants "
        "ADD CONSTRAINT chk_organization_profile_generation "
        "CHECK (generation >= 0)"
    )

    with pytest.raises(RuntimeError):
        postgres_migrate.validate_schema(cursor, set(range(1, 30)))


# Uniqueness through the service and the store


def test_a_client_is_stored_only_in_alias_columns(alias_database):
    shared = components()
    client_id = alias_clients.add_alias_client(
        alias_database.access(), {"nickname": "Hilma"}, shared
    )

    cursor = alias_database.cursor
    cursor.execute(
        "SELECT profile_type, first_name, last_name, phone, email, street_address, "
        "postal_code, city, distance_from_home_km, nickname_revision, "
        "octet_length(alias_lookup_digest), nickname_payload FROM clients WHERE id = %s",
        (client_id,),
    )
    row = cursor.fetchone()
    assert row[:9] == ("alias", None, None, None, None, None, None, None, None)
    assert row[9] == 1
    assert row[10] == 32
    assert b"Hilma" not in bytes(row[11])
    assert alias_clients.get_alias_client(alias_database.access(), client_id, shared) == {
        "id": client_id,
        "nickname": "Hilma",
        "archived": False,
    }


@pytest.mark.parametrize("second", ["Hilma", "hilma", "  Hilma ", "HILMA"])
def test_the_database_refuses_the_same_nickname(alias_database, second):
    shared = components()
    alias_clients.add_alias_client(alias_database.access(), {"nickname": "Hilma"}, shared)

    with pytest.raises(AliasNicknameTakenError):
        alias_clients.add_alias_client(alias_database.access(), {"nickname": second}, shared)

    assert count_alias_rows(alias_database.cursor) == 1


def test_another_organization_may_use_the_same_nickname(alias_database):
    shared = components()
    alias_clients.add_alias_client(alias_database.access(), {"nickname": "Hilma"}, shared)
    other = alias_database.access(alias_database.other_organization_id)

    alias_clients.add_alias_client(other, {"nickname": "Hilma"}, shared)

    assert count_alias_rows(alias_database.cursor) == 2
    assert len(alias_clients.get_alias_clients(other, shared)) == 1


def test_renaming_to_a_taken_nickname_is_refused(alias_database):
    shared = components()
    alias_clients.add_alias_client(alias_database.access(), {"nickname": "Hilma"}, shared)
    second = alias_clients.add_alias_client(
        alias_database.access(), {"nickname": "Aino"}, shared
    )

    with pytest.raises(AliasNicknameTakenError):
        alias_clients.update_alias_client(
            alias_database.access(), second, {"nickname": "hilma"}, shared
        )

    assert alias_clients.get_alias_client(alias_database.access(), second, shared)[
        "nickname"
    ] == "Aino"


def test_an_archived_nickname_stays_reserved_and_restores(alias_database):
    shared = components()
    client_id = alias_clients.add_alias_client(
        alias_database.access(), {"nickname": "Hilma"}, shared
    )
    assert alias_clients.archive_alias_client(alias_database.access(), client_id, shared)

    with pytest.raises(AliasNicknameTakenError):
        alias_clients.add_alias_client(alias_database.access(), {"nickname": "Hilma"}, shared)

    assert alias_clients.restore_alias_client(alias_database.access(), client_id, shared)
    assert len(alias_clients.get_alias_clients(alias_database.access(), shared)) == 1


def test_an_archived_client_is_not_renamed_until_restored(alias_database):
    store = PostgresAliasClientStore()
    cursor = alias_database.cursor
    organization_id = alias_database.organization_id
    admin = alias_database.users["admin"]
    client_id = store.reserve_client_id(cursor)
    protected = build_protected_nickname()
    store.insert(
        cursor,
        organization_id=organization_id,
        actor_id=admin,
        client_id=client_id,
        revision=1,
        protected=protected,
    )
    assert store.archive(
        cursor, organization_id=organization_id, actor_id=admin, client_id=client_id
    )

    # The repository refuses the archived row, as update_client does.
    assert not store.update(
        cursor,
        organization_id=organization_id,
        actor_id=admin,
        client_id=client_id,
        revision=2,
        protected=build_protected_nickname(lookup_digest=b"u" * 32),
    )
    row = store.select(cursor, organization_id=organization_id, client_id=client_id)
    assert row["protected_nickname"] == protected
    assert row["revision"] == 1

    assert store.restore(
        cursor, organization_id=organization_id, actor_id=admin, client_id=client_id
    )
    assert store.update(
        cursor,
        organization_id=organization_id,
        actor_id=admin,
        client_id=client_id,
        revision=2,
        protected=build_protected_nickname(lookup_digest=b"u" * 32),
    )


def test_the_service_does_not_rename_an_archived_client(alias_database):
    shared = components()
    client_id = alias_clients.add_alias_client(
        alias_database.access(), {"nickname": "Hilma"}, shared
    )
    assert alias_clients.archive_alias_client(alias_database.access(), client_id, shared)

    assert alias_clients.update_alias_client(
        alias_database.access(), client_id, {"nickname": "Uusi"}, shared
    ) is False
    read = alias_clients.get_alias_client(alias_database.access(), client_id, shared)
    assert read == {"id": client_id, "nickname": "Hilma", "archived": True}


def test_two_concurrent_creates_store_one_client(alias_database):
    shared = components()

    def create():
        try:
            return alias_clients.add_alias_client(
                alias_database.access(), {"nickname": "Samanaikainen"}, shared
            )
        except AliasNicknameTakenError:
            return "taken"

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(create)
        second = pool.submit(create)
        results = [first.result(timeout=30), second.result(timeout=30)]

    assert results.count("taken") == 1
    assert count_alias_rows(alias_database.cursor) == 1


def test_a_concurrent_create_and_rename_to_the_same_nickname(alias_database):
    shared = components()
    existing = alias_clients.add_alias_client(
        alias_database.access(), {"nickname": "Vanha"}, shared
    )

    def create():
        try:
            alias_clients.add_alias_client(
                alias_database.access(), {"nickname": "Kiista"}, shared
            )
            return "created"
        except AliasNicknameTakenError:
            return "taken"

    def rename():
        try:
            alias_clients.update_alias_client(
                alias_database.access(), existing, {"nickname": "kiista"}, shared
            )
            return "renamed"
        except AliasNicknameTakenError:
            return "taken"

    with ThreadPoolExecutor(max_workers=2) as pool:
        created = pool.submit(create)
        renamed = pool.submit(rename)
        results = sorted([created.result(timeout=30), renamed.result(timeout=30)])

    assert results.count("taken") == 1


# Organization isolation at the database


def test_another_organization_cannot_read_change_or_archive(alias_database):
    shared = components()
    client_id = alias_clients.add_alias_client(
        alias_database.access(), {"nickname": "Hilma"}, shared
    )
    other = alias_database.access(alias_database.other_organization_id)

    assert alias_clients.get_alias_client(other, client_id, shared) is None
    assert alias_clients.get_alias_clients(other, shared) == []
    assert not alias_clients.update_alias_client(other, client_id, {"nickname": "X"}, shared)
    assert not alias_clients.archive_alias_client(other, client_id, shared)
    assert alias_clients.get_alias_client(alias_database.access(), client_id, shared)[
        "nickname"
    ] == "Hilma"


def test_a_ciphertext_moved_to_another_client_does_not_open(alias_database):
    shared = components()
    first = alias_clients.add_alias_client(alias_database.access(), {"nickname": "Eka"}, shared)
    second = alias_clients.add_alias_client(alias_database.access(), {"nickname": "Toka"}, shared)
    alias_database.cursor.execute(
        "UPDATE clients SET nickname_payload = "
        "(SELECT nickname_payload FROM clients WHERE id = %s) WHERE id = %s",
        (first, second),
    )

    with pytest.raises(alias_clients.AliasStorageUnavailableError):
        alias_clients.get_alias_client(alias_database.access(), second, shared)


# The row check: no person column on an alias row, no alias column on a
# person row, and no alias row without its envelope or digest


def assert_refused(error, sqlstate, constraint_name):
    assert error.value.sqlstate == sqlstate
    assert error.value.diag.constraint_name == constraint_name


def insert_raw_alias(cursor, organization_id, created_by_user_id, **changes):
    values = {
        "nickname_revision": 1,
        "nickname_aad_version": 2,
        "nickname_dek_id": b"d" * 16,
        "nickname_provider_id": "test",
        "nickname_kek_id": "test-key",
        "nickname_kek_version": 1,
        "nickname_wrapped_key": b"w" * 64,
        "nickname_payload": b"p" * 80,
        "alias_lookup_digest": b"t" * 32,
    }
    values.update(changes)
    columns = ["organization_id", "profile_type", "created_by_user_id"]
    parameters = [organization_id, "alias", created_by_user_id]
    for name in values:
        columns.append(name)
        parameters.append(values[name])
    placeholders = []
    for name in columns:
        placeholders.append("%s")
    cursor.execute(
        "INSERT INTO clients (" + ", ".join(columns) + ") VALUES ("
        + ", ".join(placeholders) + ")",
        parameters,
    )


@pytest.mark.parametrize(
    "change",
    [
        {"first_name": "Etunimi"},
        {"street_address": "Katu 1"},
        {"distance_from_home_km": 3},
        {"alias_lookup_digest": None},
        {"alias_lookup_digest": b"t" * 31},
        {"nickname_payload": None},
        {"nickname_payload": b"p" * 34},
        {"nickname_aad_version": 1},
        {"nickname_aad_version": None},
        {"nickname_revision": None},
        {"nickname_dek_id": b"d" * 15},
        {"nickname_wrapped_key": None},
    ],
)
def test_the_row_check_refuses_a_broken_alias_row(alias_database, change):
    with pytest.raises(psycopg.errors.CheckViolation) as error:
        insert_raw_alias(
            alias_database.cursor,
            alias_database.organization_id,
            alias_database.users["admin"],
            **change,
        )
    assert_refused(error, "23514", alias_storage_candidate.FIELDS_CHECK)


def test_a_null_digest_can_never_bypass_uniqueness(alias_database):
    cursor = alias_database.cursor
    organization_id = alias_database.organization_id
    admin = alias_database.users["admin"]
    insert_raw_alias(cursor, organization_id, admin)
    with pytest.raises(psycopg.errors.UniqueViolation) as error:
        insert_raw_alias(cursor, organization_id, admin)
    assert_refused(error, "23505", alias_storage_candidate.UNIQUE_INDEX)

    # A NULL digest would escape the unique index, so the row check refuses it.
    with pytest.raises(psycopg.errors.CheckViolation) as error:
        insert_raw_alias(cursor, organization_id, admin, alias_lookup_digest=None)
    assert_refused(error, "23514", alias_storage_candidate.FIELDS_CHECK)


def test_business_rows_keep_working_without_alias_columns(alias_database):
    cursor = alias_database.cursor
    business_id = repository_insert_client(
        cursor,
        alias_database.organization_id,
        alias_database.users["admin"],
        "Etu",
        "Suku",
    )
    second_id = repository_insert_client(
        cursor,
        alias_database.organization_id,
        alias_database.users["admin"],
        "Etu",
        "Suku",
    )

    cursor.execute(
        "SELECT profile_type, alias_lookup_digest FROM clients WHERE id IN (%s, %s)",
        (business_id, second_id),
    )
    assert cursor.fetchall() == [("person", None), ("person", None)]
    with pytest.raises(psycopg.errors.CheckViolation) as error:
        cursor.execute(
            "UPDATE clients SET alias_lookup_digest = %s WHERE id = %s",
            (b"t" * 32, business_id),
        )
    assert_refused(error, "23514", alias_storage_candidate.FIELDS_CHECK)


def test_the_business_update_cannot_write_names_on_an_alias_row(alias_database):
    shared = components()
    client_id = alias_clients.add_alias_client(
        alias_database.access(), {"nickname": "Hilma"}, shared
    )

    with pytest.raises(psycopg.errors.CheckViolation) as error:
        update_client_record(
            alias_database.cursor,
            alias_database.organization_id,
            alias_database.users["admin"],
            client_id,
            {"first_name": "Oikea", "city": "Kaupunki"},
        )
    assert_refused(error, "23514", alias_storage_candidate.FIELDS_CHECK)


def test_a_reserved_id_never_collides_with_a_business_insert(alias_database):
    shared = components()
    alias_id = alias_clients.add_alias_client(
        alias_database.access(), {"nickname": "Hilma"}, shared
    )
    business_id = repository_insert_client(
        alias_database.cursor,
        alias_database.organization_id,
        alias_database.users["admin"],
        "Etu",
        "Suku",
    )
    assert business_id > alias_id


def test_a_stored_protected_nickname_round_trips(alias_database):
    store = PostgresAliasClientStore()
    cursor = alias_database.cursor
    client_id = store.reserve_client_id(cursor)
    protected = build_protected_nickname()
    store.insert(
        cursor,
        organization_id=alias_database.organization_id,
        actor_id=alias_database.users["admin"],
        client_id=client_id,
        revision=1,
        protected=protected,
    )

    row = store.select(
        cursor, organization_id=alias_database.organization_id, client_id=client_id
    )
    assert row["protected_nickname"] == protected
    assert row["revision"] == 1
    assert store.select(
        cursor, organization_id=alias_database.other_organization_id, client_id=client_id
    ) is None
    # A stale revision is refused (optimistic check).
    assert not store.update(
        cursor,
        organization_id=alias_database.organization_id,
        actor_id=alias_database.users["admin"],
        client_id=client_id,
        revision=3,
        protected=build_protected_nickname(lookup_digest=b"u" * 32),
    )


# The validator refuses a weaker schema


def test_the_validator_refuses_a_partial_unique_index(alias_database):
    cursor = alias_database.cursor
    cursor.execute("DROP INDEX " + alias_storage_candidate.UNIQUE_INDEX)
    cursor.execute(
        "CREATE UNIQUE INDEX " + alias_storage_candidate.UNIQUE_INDEX
        + " ON clients (organization_id, alias_lookup_digest_hex) WHERE archived_at IS NULL"
    )
    with pytest.raises(RuntimeError):
        alias_storage_candidate.validate(cursor)


def test_the_validator_refuses_a_check_without_a_not_null(alias_database):
    cursor = alias_database.cursor
    cursor.execute(
        "ALTER TABLE clients DROP CONSTRAINT " + alias_storage_candidate.FIELDS_CHECK
    )
    cursor.execute(
        "ALTER TABLE clients ADD CONSTRAINT " + alias_storage_candidate.FIELDS_CHECK
        + " CHECK (profile_type IN ('person', 'alias'))"
    )
    with pytest.raises(RuntimeError):
        alias_storage_candidate.validate(cursor)


# Adversarial: direct writes around the application, concurrency, failures


def alias_row(cursor, client_id):
    cursor.execute(
        "SELECT alias_lookup_digest, alias_lookup_digest_hex FROM clients WHERE id = %s",
        (client_id,),
    )
    return cursor.fetchone()


def test_the_hex_column_is_generated_and_cannot_be_written(alias_database):
    shared = components()
    client_id = alias_clients.add_alias_client(
        alias_database.access(), {"nickname": "Hilma"}, shared
    )
    digest, digest_hex = alias_row(alias_database.cursor, client_id)
    assert digest_hex == bytes(digest).hex()
    assert len(digest_hex) == 64

    with pytest.raises(psycopg.errors.GeneratedAlways) as error:
        alias_database.cursor.execute(
            "UPDATE clients SET alias_lookup_digest_hex = %s WHERE id = %s",
            ("0" * 64, client_id),
        )
    assert_refused(error, "428C9", None)


def test_copying_a_digest_to_another_row_is_refused(alias_database):
    shared = components()
    first = alias_clients.add_alias_client(alias_database.access(), {"nickname": "Eka"}, shared)
    second = alias_clients.add_alias_client(alias_database.access(), {"nickname": "Toka"}, shared)

    with pytest.raises(psycopg.errors.UniqueViolation) as error:
        alias_database.cursor.execute(
            "UPDATE clients SET alias_lookup_digest = "
            "(SELECT alias_lookup_digest FROM clients WHERE id = %s) WHERE id = %s",
            (first, second),
        )
    assert_refused(error, "23505", alias_storage_candidate.UNIQUE_INDEX)


def test_clearing_a_digest_directly_is_refused(alias_database):
    shared = components()
    client_id = alias_clients.add_alias_client(
        alias_database.access(), {"nickname": "Hilma"}, shared
    )

    with pytest.raises(psycopg.errors.CheckViolation) as error:
        alias_database.cursor.execute(
            "UPDATE clients SET alias_lookup_digest = NULL WHERE id = %s", (client_id,)
        )
    assert_refused(error, "23514", alias_storage_candidate.FIELDS_CHECK)


def test_switching_a_row_to_the_business_profile_is_refused(alias_database):
    shared = components()
    client_id = alias_clients.add_alias_client(
        alias_database.access(), {"nickname": "Hilma"}, shared
    )

    with pytest.raises(psycopg.errors.CheckViolation) as error:
        alias_database.cursor.execute(
            "UPDATE clients SET profile_type = 'person', first_name = 'A', last_name = 'B' "
            "WHERE id = %s",
            (client_id,),
        )
    assert_refused(error, "23514", alias_storage_candidate.FIELDS_CHECK)


def test_two_concurrent_renames_to_the_same_nickname(alias_database):
    shared = components()
    first = alias_clients.add_alias_client(alias_database.access(), {"nickname": "Eka"}, shared)
    second = alias_clients.add_alias_client(alias_database.access(), {"nickname": "Toka"}, shared)

    def rename(client_id, nickname):
        try:
            alias_clients.update_alias_client(
                alias_database.access(), client_id, {"nickname": nickname}, shared
            )
            return "renamed"
        except AliasNicknameTakenError:
            return "taken"

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = pool.submit(rename, first, "Sama")
        two = pool.submit(rename, second, "sama")
        results = [one.result(timeout=30), two.result(timeout=30)]

    assert results.count("taken") == 1
    alias_database.cursor.execute(
        "SELECT count(DISTINCT alias_lookup_digest_hex) FROM clients "
        "WHERE profile_type = 'alias'"
    )
    assert alias_database.cursor.fetchone()[0] == 2


def test_a_failed_transaction_leaves_no_row_and_no_reservation(alias_database, monkeypatch):
    insert = PostgresAliasClientStore.insert

    def fail_after_insert(store, cursor, **values):
        insert(store, cursor, **values)
        raise RuntimeError("synthetic failure after the insert")

    with monkeypatch.context() as patch:
        patch.setattr(PostgresAliasClientStore, "insert", fail_after_insert)
        with pytest.raises(RuntimeError, match="synthetic failure after the insert"):
            alias_clients.add_alias_client(
                alias_database.access(), {"nickname": "Hilma"}, components()
            )

    assert count_alias_rows(alias_database.cursor) == 0
    # The nickname was not reserved by the failed attempt.
    alias_clients.add_alias_client(alias_database.access(), {"nickname": "Hilma"}, components())
    assert count_alias_rows(alias_database.cursor) == 1


def test_the_store_and_the_candidate_name_the_same_unique_index():
    from carelog.services.alias_store import NICKNAME_UNIQUE_INDEX

    assert NICKNAME_UNIQUE_INDEX == alias_storage_candidate.UNIQUE_INDEX


def test_the_validator_refuses_a_plain_hex_column(alias_database):
    cursor = alias_database.cursor
    cursor.execute("DROP INDEX " + alias_storage_candidate.UNIQUE_INDEX)
    cursor.execute("ALTER TABLE clients DROP COLUMN alias_lookup_digest_hex")
    cursor.execute("ALTER TABLE clients ADD COLUMN alias_lookup_digest_hex TEXT NULL")
    cursor.execute(
        "CREATE UNIQUE INDEX " + alias_storage_candidate.UNIQUE_INDEX
        + " ON clients (organization_id, alias_lookup_digest_hex)"
    )
    with pytest.raises(RuntimeError):
        alias_storage_candidate.validate(cursor)


def test_the_validator_refuses_a_hex_column_that_only_contains_the_digest(
    alias_database,
):
    # Appending the revision gives every revision its own value, so the same
    # digest could be stored twice. A substring check would accept it.
    cursor = alias_database.cursor
    cursor.execute("DROP INDEX " + alias_storage_candidate.UNIQUE_INDEX)
    cursor.execute("ALTER TABLE clients DROP COLUMN alias_lookup_digest_hex")
    cursor.execute(
        "ALTER TABLE clients ADD COLUMN alias_lookup_digest_hex TEXT"
        " GENERATED ALWAYS AS"
        " (encode(alias_lookup_digest, 'hex') || nickname_revision::text) STORED"
    )
    cursor.execute(
        "CREATE UNIQUE INDEX " + alias_storage_candidate.UNIQUE_INDEX
        + " ON clients (organization_id, alias_lookup_digest_hex)"
    )
    with pytest.raises(RuntimeError):
        alias_storage_candidate.validate(cursor)
