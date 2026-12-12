"""Integrity of the authentication state in the database (SEC-V1-01).

Migration 21 closes the open findings of SEC-14 in the database: a safe
generation limit, a gap free generation chain and sessions and MFA challenges
bound to an existing generation of the same user. The runtime privileges are
split into "auth", "auth_state" and "credential". These tests run the
statements as the real runtime roles, the application account and the owner,
so the database itself decides. The "removal" tests drop one protection in the
disposable test database and show that the same write then succeeds, so the
tests would notice if the protection disappeared.
"""

import threading
import time

import psycopg
import pytest
from psycopg import sql

from carelog.database import postgres_migrate
from carelog.database import postgres_permissions
from carelog.database.repositories.advance_auth_generation import (
    advance_auth_generation,
)
from carelog.database.repositories.select_account_auth_state import (
    select_account_auth_state,
)
from carelog.security import session_service as service
from carelog.security.tokens import generate_token
from tests.test_auth_runtime_roles import runtime_roles
from tests.test_postgres_permissions import app_database
from tests.test_postgres_permissions import app_users
from tests.test_session_service import EMAIL
from tests.test_session_service import POLICY
from tests.test_session_service import WIDE_POLICY
from tests.test_session_service import clock
from tests.test_session_service import digest_of
from tests.test_session_service import env
from tests.test_session_service import issue_token
from tests.test_session_service import ledger_rows
from tests.test_session_service import result_for
from tests.test_session_service import seed_user
from tests.test_session_service import seed_user_with_credential
from tests.test_session_service import session_count
from tests.test_session_service import to_database_time
from tests.test_session_service import validate

BIGINT_MAXIMUM = 9223372036854775807
OTHER_EMAIL = "other.integrity.test@example.com"

# The accounts that may append a generation, and so are limited only by the
# constraints: the owner, "auth_state", "credential" and the application
# account (user administration).
LEDGER_WRITERS = ("owner", "auth_state", "credential", "application")

# A lock wait is polled at most this long (the test fails, it does not hang).
WAIT_SECONDS = 10


def connect_writer(env, runtime_roles, writer):
    # A new autocommit connection of the named account
    if writer == "owner":
        connection = env.connect_to_test_postgres(database=env.database)
    elif writer == "application":
        connection = env.connect_as_app()
    else:
        owner, create_role = runtime_roles
        role, connect = create_role(writer)
        connection = connect()
    connection.autocommit = True
    return connection


def insert_generation(cursor, user_id, generation):
    cursor.execute(
        "INSERT INTO account_auth_state (user_id, auth_generation) VALUES (%s, %s)",
        (user_id, generation),
    )


def insert_session_as(cursor, user_id, generation, clock):
    cursor.execute(
        "INSERT INTO sessions (user_id, token_digest, auth_generation, "
        "assurance_level, expires_at) VALUES (%s, %s, %s, 'aal2', %s)",
        (
            user_id,
            digest_of(generate_token()),
            generation,
            to_database_time(clock.now + POLICY.absolute_lifetime),
        ),
    )


def insert_challenge_as(cursor, user_id, generation, clock):
    cursor.execute(
        "INSERT INTO mfa_challenges (user_id, purpose, challenge_digest, "
        "credential_id, credential_version, auth_generation, issued_at, "
        "expires_at) VALUES (%s, 'mfa-login', %s, 1, 1, %s, %s, %s)",
        (
            user_id,
            digest_of(generate_token()),
            generation,
            to_database_time(clock.now),
            to_database_time(clock.now + POLICY.absolute_lifetime),
        ),
    )


def challenge_count(cursor, user_id):
    cursor.execute("SELECT COUNT(*) FROM mfa_challenges WHERE user_id = %s", (user_id,))
    return cursor.fetchone()[0]


def drop_constraint(cursor, table, name):
    cursor.execute(
        sql.SQL("ALTER TABLE {} DROP CONSTRAINT {}").format(
            sql.Identifier(table), sql.Identifier(name)
        )
    )


def applied_versions(cursor):
    return postgres_migrate.get_applied_versions(cursor)


# 1. THE GENERATION LEDGER: SAFE LIMIT AND GAP FREE CHAIN


@pytest.mark.parametrize("writer", LEDGER_WRITERS)
def test_no_writer_can_store_a_generation_at_the_bigint_maximum(env, runtime_roles, writer):
    user_id = seed_user(env.cursor, EMAIL)

    connection = connect_writer(env, runtime_roles, writer)
    with connection, connection.cursor() as cursor:
        with pytest.raises(psycopg.errors.CheckViolation):
            insert_generation(cursor, user_id, BIGINT_MAXIMUM)
        with pytest.raises(psycopg.errors.CheckViolation):
            insert_generation(cursor, user_id, service.MAX_SAFE_GENERATION)

    assert ledger_rows(env.cursor, user_id) == [1]


@pytest.mark.parametrize("writer", LEDGER_WRITERS)
def test_every_writer_can_only_append_the_next_generation(env, runtime_roles, writer):
    user_id = seed_user(env.cursor, EMAIL)

    connection = connect_writer(env, runtime_roles, writer)
    with connection, connection.cursor() as cursor:
        # A gap (3 while only 1 exists) and a value just below the safe limit
        # are refused by the chain
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            insert_generation(cursor, user_id, 3)
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            insert_generation(cursor, user_id, service.MAX_SAFE_GENERATION - 1)
        # The next generation is accepted
        insert_generation(cursor, user_id, 2)
        # A generation cannot be stored twice
        with pytest.raises(psycopg.errors.UniqueViolation):
            insert_generation(cursor, user_id, 2)

    assert ledger_rows(env.cursor, user_id) == [1, 2]


def test_previous_generation_is_computed_by_the_database(env):
    user_id = seed_user(env.cursor, EMAIL)

    # A writer cannot choose the column that the chain is checked with
    with pytest.raises(psycopg.errors.GeneratedAlways):
        env.cursor.execute(
            "INSERT INTO account_auth_state (user_id, auth_generation, "
            "previous_generation) VALUES (%s, 5, 4)",
            (user_id,),
        )
    with pytest.raises(psycopg.errors.GeneratedAlways):
        env.cursor.execute(
            "UPDATE account_auth_state SET previous_generation = NULL WHERE user_id = %s",
            (user_id,),
        )

    env.cursor.execute(
        "SELECT auth_generation, previous_generation FROM account_auth_state "
        "WHERE user_id = %s",
        (user_id,),
    )
    assert env.cursor.fetchall() == [(1, None)]


def test_chain_of_one_user_does_not_allow_a_jump_of_another(env):
    # The chain is per user: generation 2 of user A is no base for user B
    user_a = seed_user(env.cursor, EMAIL)
    user_b = seed_user(env.cursor, OTHER_EMAIL)
    insert_generation(env.cursor, user_a, 2)

    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        insert_generation(env.cursor, user_b, 3)

    assert ledger_rows(env.cursor, user_b) == [1]


def test_a_referenced_generation_cannot_be_deleted_by_the_owner(env, clock):
    user_id = seed_user_with_credential(env.cursor, EMAIL)
    insert_generation(env.cursor, user_id, 2)

    # Generation 1 is the base of generation 2
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        env.cursor.execute(
            "DELETE FROM account_auth_state WHERE user_id = %s AND auth_generation = 1",
            (user_id,),
        )

    # Generation 2 is the generation of a session
    insert_session_as(env.cursor, user_id, 2, clock)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        env.cursor.execute(
            "DELETE FROM account_auth_state WHERE user_id = %s AND auth_generation = 2",
            (user_id,),
        )

    assert ledger_rows(env.cursor, user_id) == [1, 2]


# 2. SESSIONS AND CHALLENGES ARE BOUND TO AN EXISTING GENERATION OF THE USER


def test_auth_role_can_insert_a_session_of_the_current_generation(env, clock):
    # The positive case: the constraint does not stop the normal write
    user_id = seed_user_with_credential(env.cursor, EMAIL)

    connection = env.connect_as_auth()
    connection.autocommit = True
    with connection, connection.cursor() as cursor:
        insert_session_as(cursor, user_id, 1, clock)

    assert session_count(env.cursor, user_id) == 1


@pytest.mark.parametrize("generation", [0, 2, 5, BIGINT_MAXIMUM])
def test_session_with_a_generation_outside_the_ledger_is_refused(env, clock, generation):
    user_id = seed_user_with_credential(env.cursor, EMAIL)

    connection = env.connect_as_auth()
    connection.autocommit = True
    with connection, connection.cursor() as cursor:
        # 0 also breaks the CHECK of the sessions table
        with pytest.raises((psycopg.errors.ForeignKeyViolation, psycopg.errors.CheckViolation)):
            insert_session_as(cursor, user_id, generation, clock)

    assert session_count(env.cursor, user_id) == 0


def test_session_cannot_use_the_generation_of_another_user(env, clock):
    # User B has generation 2, user A only 1: a session of A with
    # generation 2 has no ledger row of the SAME user
    user_a = seed_user_with_credential(env.cursor, EMAIL)
    user_b = seed_user(env.cursor, OTHER_EMAIL)
    insert_generation(env.cursor, user_b, 2)

    connection = env.connect_as_auth()
    connection.autocommit = True
    with connection, connection.cursor() as cursor:
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            insert_session_as(cursor, user_a, 2, clock)

    assert session_count(env.cursor, user_a) == 0


def test_owner_cannot_insert_a_future_generation_session_either(env, clock):
    user_id = seed_user_with_credential(env.cursor, EMAIL)

    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        insert_session_as(env.cursor, user_id, 2, clock)

    assert session_count(env.cursor, user_id) == 0


def test_future_session_cannot_be_stored_so_it_never_becomes_valid(env, clock):
    # The scenario of SEC-14: a session stored for generation 2 would become
    # valid after a legitimate bump. It can no longer be stored at all, and the
    # bump leaves the account without any such session.
    user_id = seed_user_with_credential(env.cursor, EMAIL)

    connection = env.connect_as_auth()
    connection.autocommit = True
    with connection, connection.cursor() as cursor:
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            insert_session_as(cursor, user_id, 2, clock)

    assert service.revoke_all_sessions(user_id, env.connect_as_state, WIDE_POLICY) == 0
    assert ledger_rows(env.cursor, user_id) == [1, 2]
    assert session_count(env.cursor, user_id) == 0


def test_challenge_with_a_future_generation_is_refused(env, clock):
    user_id = seed_user_with_credential(env.cursor, EMAIL)

    connection = env.connect_as_auth()
    connection.autocommit = True
    with connection, connection.cursor() as cursor:
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            insert_challenge_as(cursor, user_id, 2, clock)
        # The current generation is accepted
        insert_challenge_as(cursor, user_id, 1, clock)

    assert challenge_count(env.cursor, user_id) == 1


# 3. THE PROTECTIONS ARE REALLY THE CAUSE (REMOVAL IS DETECTED)


def test_without_the_session_foreign_key_a_future_session_would_be_stored(env, clock):
    user_id = seed_user_with_credential(env.cursor, EMAIL)
    drop_constraint(env.cursor, "sessions", "fk_sessions_user_generation")

    connection = env.connect_as_auth()
    connection.autocommit = True
    with connection, connection.cursor() as cursor:
        insert_session_as(cursor, user_id, 2, clock)

    assert session_count(env.cursor, user_id) == 1


def test_without_the_challenge_foreign_key_a_future_challenge_would_be_stored(env, clock):
    user_id = seed_user_with_credential(env.cursor, EMAIL)
    drop_constraint(env.cursor, "mfa_challenges", "fk_mfa_challenges_user_generation")

    connection = env.connect_as_auth()
    connection.autocommit = True
    with connection, connection.cursor() as cursor:
        insert_challenge_as(cursor, user_id, 2, clock)

    assert challenge_count(env.cursor, user_id) == 1


def test_check_and_chain_each_stop_an_unsafe_generation(env, runtime_roles):
    # Each of the two protections stops a huge value alone. Only without
    # both is the value stored, so the removal of either one is visible.
    user_id = seed_user(env.cursor, EMAIL)
    connection = connect_writer(env, runtime_roles, "auth_state")
    with connection, connection.cursor() as cursor:
        drop_constraint(
            env.cursor, "account_auth_state", "fk_account_auth_state_previous_generation"
        )
        with pytest.raises(psycopg.errors.CheckViolation):
            insert_generation(cursor, user_id, BIGINT_MAXIMUM)
        # Without the chain a gap below the limit is stored
        insert_generation(cursor, user_id, service.MAX_SAFE_GENERATION - 1)

        drop_constraint(env.cursor, "account_auth_state", "chk_account_auth_state_safe_generation")
        insert_generation(cursor, user_id, BIGINT_MAXIMUM)

    assert ledger_rows(env.cursor, user_id) == [
        1,
        service.MAX_SAFE_GENERATION - 1,
        BIGINT_MAXIMUM,
    ]


def test_chain_alone_stops_a_jump_when_the_check_is_removed(env, runtime_roles):
    user_id = seed_user(env.cursor, EMAIL)
    drop_constraint(env.cursor, "account_auth_state", "chk_account_auth_state_safe_generation")

    connection = connect_writer(env, runtime_roles, "auth_state")
    with connection, connection.cursor() as cursor:
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            insert_generation(cursor, user_id, BIGINT_MAXIMUM)

    assert ledger_rows(env.cursor, user_id) == [1]


@pytest.mark.parametrize(
    ("table", "name", "message"),
    [
        ("sessions", "fk_sessions_user_generation", "Invalid foreign keys in table: sessions"),
        (
            "mfa_challenges",
            "fk_mfa_challenges_user_generation",
            "Invalid foreign keys in table: mfa_challenges",
        ),
        (
            "account_auth_state",
            "fk_account_auth_state_previous_generation",
            "Invalid foreign keys in table: account_auth_state",
        ),
        (
            "account_auth_state",
            "chk_account_auth_state_safe_generation",
            "chk_account_auth_state_safe_generation",
        ),
    ],
)
def test_schema_validation_notices_a_removed_protection(migrated_cursor, table, name, message):
    versions = applied_versions(migrated_cursor)
    postgres_migrate.validate_schema(migrated_cursor, versions)

    drop_constraint(migrated_cursor, table, name)

    with pytest.raises(RuntimeError) as error:
        postgres_migrate.validate_schema(migrated_cursor, versions)
    assert message in str(error.value)


@pytest.mark.parametrize(
    "change",
    [
        "ALTER TABLE sessions DISABLE TRIGGER ALL",
        "ALTER TABLE account_auth_state DISABLE TRIGGER ALL",
        "ALTER TABLE sessions ALTER CONSTRAINT fk_sessions_user_generation "
        "DEFERRABLE INITIALLY DEFERRED",
    ],
)
def test_schema_validation_notices_a_foreign_key_that_is_not_enforced(migrated_cursor, change):
    versions = applied_versions(migrated_cursor)
    migrated_cursor.execute(change)

    with pytest.raises(RuntimeError) as error:
        postgres_migrate.validate_schema(migrated_cursor, versions)
    assert "Invalid foreign keys in table" in str(error.value)


def test_schema_validation_notices_a_plain_previous_generation_column(migrated_cursor):
    # A writable column in place of the generated one would let a writer
    # choose the base of the chain
    versions = applied_versions(migrated_cursor)
    migrated_cursor.execute(
        "ALTER TABLE account_auth_state ALTER COLUMN previous_generation DROP EXPRESSION"
    )

    with pytest.raises(RuntimeError) as error:
        postgres_migrate.validate_schema(migrated_cursor, versions)
    assert "account_auth_state.previous_generation" in str(error.value)


def test_migration_fails_closed_on_an_existing_future_session(
    connect_to_test_postgres, migrated_cursor
):
    # Simulates a database that already holds an inconsistent row before
    # migration 21: the migration refuses, it does not repair or delete.
    from carelog.database.postgres_migrations import v021_authentication_integrity

    cursor = migrated_cursor
    cursor.execute("ALTER TABLE sessions DROP CONSTRAINT fk_sessions_user_generation")
    cursor.execute(
        "ALTER TABLE mfa_challenges DROP CONSTRAINT fk_mfa_challenges_user_generation"
    )
    cursor.execute(
        "ALTER TABLE account_auth_state "
        "DROP CONSTRAINT fk_account_auth_state_previous_generation"
    )
    cursor.execute(
        "ALTER TABLE account_auth_state DROP CONSTRAINT chk_account_auth_state_safe_generation"
    )
    cursor.execute("ALTER TABLE account_auth_state DROP COLUMN previous_generation")
    user_id = seed_user_with_credential(cursor, EMAIL)
    cursor.execute(
        "INSERT INTO sessions (user_id, token_digest, auth_generation, "
        "assurance_level, expires_at) VALUES (%s, %s, 2, 'aal2', '2099-01-01')",
        (user_id, digest_of(generate_token())),
    )

    connection = connect_to_test_postgres(database=cursor.connection.info.dbname)
    with connection:
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            with connection.transaction():
                with connection.cursor() as migration_cursor:
                    v021_authentication_integrity.upgrade(migration_cursor)

    # Nothing was changed: the row is still there and no constraint was added
    assert session_count(cursor, user_id) == 1
    cursor.execute(
        "SELECT COUNT(*) FROM pg_constraint WHERE conname = 'fk_sessions_user_generation'"
    )
    assert cursor.fetchone()[0] == 0


def test_migration_fails_closed_on_a_too_long_generation_history(
    connect_to_test_postgres, migrated_cursor
):
    # A generation above the fill limit cannot come from normal use, so the
    # migration stops instead of writing a huge number of history rows.
    from carelog.database.postgres_migrations import v021_authentication_integrity

    cursor = migrated_cursor
    cursor.execute(
        "ALTER TABLE sessions DROP CONSTRAINT fk_sessions_user_generation"
    )
    cursor.execute(
        "ALTER TABLE mfa_challenges DROP CONSTRAINT fk_mfa_challenges_user_generation"
    )
    cursor.execute(
        "ALTER TABLE account_auth_state "
        "DROP CONSTRAINT fk_account_auth_state_previous_generation"
    )
    cursor.execute(
        "ALTER TABLE account_auth_state DROP CONSTRAINT chk_account_auth_state_safe_generation"
    )
    cursor.execute("ALTER TABLE account_auth_state DROP COLUMN previous_generation")
    user_id = seed_user(cursor, EMAIL)
    # Rows 1 and high exist, so high - 2 rows are missing: one above the limit
    high = v021_authentication_integrity.MAX_FILLED_ROWS + 3
    insert_generation(cursor, user_id, high)

    connection = connect_to_test_postgres(database=cursor.connection.info.dbname)
    with connection:
        with pytest.raises(RuntimeError) as error:
            with connection.transaction():
                with connection.cursor() as migration_cursor:
                    v021_authentication_integrity.upgrade(migration_cursor)

    assert str(error.value) == v021_authentication_integrity.HISTORY_ERROR
    assert ledger_rows(cursor, user_id) == [1, high]


def test_migration_fills_only_the_missing_history(connect_to_test_postgres, migrated_cursor):
    # An account upgraded from v017 with only generation 3 and an old session
    # of generation 1: the history 1 .. 2 is filled, the current generation
    # stays 3, and the old session stays stale.
    from carelog.database.postgres_migrations import v021_authentication_integrity

    cursor = migrated_cursor
    cursor.execute("ALTER TABLE sessions DROP CONSTRAINT fk_sessions_user_generation")
    cursor.execute(
        "ALTER TABLE mfa_challenges DROP CONSTRAINT fk_mfa_challenges_user_generation"
    )
    cursor.execute(
        "ALTER TABLE account_auth_state "
        "DROP CONSTRAINT fk_account_auth_state_previous_generation"
    )
    cursor.execute(
        "ALTER TABLE account_auth_state DROP CONSTRAINT chk_account_auth_state_safe_generation"
    )
    cursor.execute("ALTER TABLE account_auth_state DROP COLUMN previous_generation")
    user_id = seed_user_with_credential(cursor, OTHER_EMAIL)
    cursor.execute(
        "DELETE FROM account_auth_state WHERE user_id = %s", (user_id,)
    )
    insert_generation(cursor, user_id, 3)
    cursor.execute(
        "INSERT INTO sessions (user_id, token_digest, auth_generation, "
        "assurance_level, expires_at) VALUES (%s, %s, 1, 'aal2', '2099-01-01')",
        (user_id, digest_of(generate_token())),
    )

    connection = connect_to_test_postgres(database=cursor.connection.info.dbname)
    with connection:
        with connection.transaction():
            with connection.cursor() as migration_cursor:
                v021_authentication_integrity.upgrade(migration_cursor)

    assert ledger_rows(cursor, user_id) == [1, 2, 3]
    assert select_account_auth_state(cursor, user_id)["auth_generation"] == 3
    assert session_count(cursor, user_id) == 1
    postgres_migrate.validate_schema(cursor, applied_versions(cursor))


# 4. SEPARATED RUNTIME PRIVILEGES


def test_auth_role_cannot_append_generation_or_change_credentials(env):
    user_id = seed_user_with_credential(env.cursor, EMAIL)

    connection = env.connect_as_auth()
    connection.autocommit = True
    with connection, connection.cursor() as cursor:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            insert_generation(cursor, user_id, 2)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cursor.execute(
                "UPDATE password_credentials SET verifier = 'x' WHERE user_id = %s",
                (user_id,),
            )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cursor.execute(
                "DELETE FROM password_credentials WHERE user_id = %s", (user_id,)
            )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cursor.execute(
                "INSERT INTO password_credentials (user_id, verifier, verifier_format) "
                "VALUES (%s, 'x', 'argon2id')",
                (user_id,),
            )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cursor.execute(
                "INSERT INTO mfa_authenticator_revocations (authenticator_id) VALUES (1)"
            )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cursor.execute(
                "INSERT INTO mfa_authenticator_activations (authenticator_id, user_id, "
                "sequence) VALUES (1, %s, 1)",
                (user_id,),
            )

    assert ledger_rows(env.cursor, user_id) == [1]


def get_account_fence(cursor, user_id):
    cursor.execute(
        "SELECT fence_version FROM account_fences WHERE user_id = %s", (user_id,)
    )
    return cursor.fetchone()[0]


def test_auth_role_cannot_revoke_all_sessions(env, clock):
    user_id = seed_user_with_credential(env.cursor, EMAIL)
    token = issue_token(env, result_for(env.cursor, user_id), clock, WIDE_POLICY)
    fence_before = get_account_fence(env.cursor, user_id)

    with pytest.raises(service.SessionUnavailableError):
        service.revoke_all_sessions(user_id, env.connect_as_auth, WIDE_POLICY)

    # The auth role still cannot do the real revoke-all: the fences and the new
    # generation (phase 2) are refused, so the generation is not advanced and
    # the account fence is unchanged.
    assert ledger_rows(env.cursor, user_id) == [1]
    assert get_account_fence(env.cursor, user_id) == fence_before

    # SEC-V1-04D-R4B (H1): revoke_all_sessions decides first and drains after.
    # Phase 1 only inserts the revocation markers, with the connection of the
    # caller, and the auth role holds that privilege already (it is the logout
    # privilege). So the marker committed and the session is revoked although
    # phase 2 failed: a failed revoke-all fails toward revocation and is never
    # reported as a success.
    outcome = validate(env, token, clock, WIDE_POLICY)
    assert not outcome.valid
    assert outcome.reason == service.REASON_REVOKED


def test_state_role_cannot_issue_sessions_or_read_secrets(env, runtime_roles, clock):
    user_id = seed_user_with_credential(env.cursor, EMAIL)

    connection = connect_writer(env, runtime_roles, "auth_state")
    with connection, connection.cursor() as cursor:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            insert_session_as(cursor, user_id, 1, clock)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            insert_challenge_as(cursor, user_id, 1, clock)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cursor.execute("SELECT verifier FROM password_credentials")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cursor.execute("SELECT token_digest FROM sessions")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cursor.execute("SELECT payload FROM mfa_authenticators")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cursor.execute(
                "UPDATE password_credentials SET verifier = 'x' WHERE user_id = %s",
                (user_id,),
            )

    assert session_count(env.cursor, user_id) == 0


def test_credential_role_cannot_issue_sessions_or_touch_mfa(env, runtime_roles, clock):
    # Since SEC-V1-04 the credential role reads the session columns that the
    # step-up proof needs and writes the revocation markers of a password
    # change. It still cannot issue or change a session, read a token digest
    # or touch any MFA table.
    user_id = seed_user_with_credential(env.cursor, EMAIL)

    connection = connect_writer(env, runtime_roles, "credential")
    with connection, connection.cursor() as cursor:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            insert_session_as(cursor, user_id, 1, clock)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cursor.execute("SELECT token_digest FROM sessions")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cursor.execute("UPDATE sessions SET expires_at = expires_at")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cursor.execute("DELETE FROM sessions")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cursor.execute("UPDATE session_revocations SET revoked_at = revoked_at")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cursor.execute("DELETE FROM session_revocations")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cursor.execute("SELECT id FROM mfa_authenticators")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            insert_challenge_as(cursor, user_id, 1, clock)

    assert session_count(env.cursor, user_id) == 0


def test_runtime_check_refuses_a_ledger_insert_given_back_to_auth(env):
    # If the separation were undone by a grant, the check would notice
    env.cursor.execute(
        sql.SQL("GRANT INSERT (user_id, auth_generation) ON account_auth_state TO {}").format(
            sql.Identifier(env.auth_role)
        )
    )

    with pytest.raises(RuntimeError) as error:
        postgres_permissions.check_runtime_permissions(env.cursor, env.auth_role, "auth")
    assert "excessive privilege: INSERT on account_auth_state" in str(error.value)


def test_capability_table_keeps_the_separation():
    capabilities = postgres_permissions.RUNTIME_CAPABILITIES
    auth = capabilities["auth"]
    state = capabilities["auth_state"]
    credential = capabilities["credential"]

    assert "INSERT" not in auth["account_auth_state"]
    assert set(auth["password_credentials"]) == {"SELECT"}
    assert "INSERT" not in auth["mfa_authenticator_activations"]
    assert "INSERT" not in auth["mfa_authenticator_revocations"]

    assert "sessions" in state
    assert "INSERT" not in state["sessions"]
    assert "token_digest" not in state["sessions"]["SELECT"]

    # SEC-V1-04: the state role reads the id, the owner and the version of a
    # credential (the binding of a step-up proof) and the columns of a
    # recovery proof, never a verifier, a challenge write or a seed.
    assert set(state["password_credentials"]) == {"SELECT"}
    assert "verifier" not in state["password_credentials"]["SELECT"]
    assert set(state["mfa_challenges"]) == {"SELECT"}
    assert "INSERT" not in state["mfa_challenges"]

    # SEC-V1-04: the credential role reads session columns without the token
    # digest and writes revocation markers of a password change. It never
    # issues or changes a session.
    assert set(credential["sessions"]) == {"SELECT"}
    assert "token_digest" not in credential["sessions"]["SELECT"]
    assert set(credential["session_revocations"]) == {"SELECT", "INSERT"}
    assert credential["session_revocations"]["INSERT"] == ("session_id",)
    assert "mfa_authenticators" not in credential


# 5. CONCURRENT APPENDS (DETERMINISTIC)


def wait_until_blocked(owner_cursor, pid):
    # Polls pg_locks until the backend waits for a lock. Bounded, so a
    # failure stops the test instead of hanging it.
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        owner_cursor.execute(
            "SELECT COUNT(*) FROM pg_locks WHERE pid = %s AND NOT granted", (pid,)
        )
        if owner_cursor.fetchone()[0] > 0:
            return
        time.sleep(0.02)
    raise AssertionError("the second writer never waited for the first one")


@pytest.mark.parametrize("first_commits", [True, False])
def test_two_writers_append_the_same_generation_only_once(
    env, runtime_roles, first_commits
):
    # The first writer ("auth_state") holds generation 2 uncommitted. The
    # second writer (application account) tries the same generation and must
    # wait. If the first commits, the second fails; if it rolls back, the
    # second succeeds. Exactly one generation 2 exists either way.
    user_id = seed_user(env.cursor, EMAIL)
    first = connect_writer(env, runtime_roles, "auth_state")
    second = connect_writer(env, runtime_roles, "application")
    first.autocommit = False
    errors = []

    def second_writer():
        try:
            with second.cursor() as cursor:
                insert_generation(cursor, user_id, 2)
        except psycopg.Error as error:
            errors.append(type(error))

    with first, second:
        with first.cursor() as cursor:
            insert_generation(cursor, user_id, 2)

        thread = threading.Thread(target=second_writer)
        thread.start()
        wait_until_blocked(env.cursor, second.info.backend_pid)

        if first_commits:
            first.commit()
        else:
            first.rollback()
        thread.join(WAIT_SECONDS)
        assert not thread.is_alive()

    if first_commits:
        assert errors == [psycopg.errors.UniqueViolation]
    else:
        assert errors == []
    assert ledger_rows(env.cursor, user_id) == [1, 2]


def test_next_generation_cannot_build_on_an_uncommitted_base(env, runtime_roles):
    # Generation 3 needs generation 2. While 2 is uncommitted, it is not
    # visible to the second writer, so generation 3 is refused at once. After
    # the rollback of 2, generation 3 is still refused: the chain never gets
    # a gap.
    user_id = seed_user(env.cursor, EMAIL)
    first = connect_writer(env, runtime_roles, "auth_state")
    second = connect_writer(env, runtime_roles, "credential")
    first.autocommit = False

    with first, second:
        with first.cursor() as cursor:
            insert_generation(cursor, user_id, 2)

        with second.cursor() as cursor:
            with pytest.raises(psycopg.errors.ForeignKeyViolation):
                insert_generation(cursor, user_id, 3)

        first.rollback()

        with second.cursor() as cursor:
            with pytest.raises(psycopg.errors.ForeignKeyViolation):
                insert_generation(cursor, user_id, 3)

    assert ledger_rows(env.cursor, user_id) == [1]


def test_compare_and_set_advance_never_skips_under_a_concurrent_bump(env, runtime_roles):
    # advance_auth_generation of a stale reader adds nothing after another
    # writer already appended: the ledger stays a chain.
    user_id = seed_user(env.cursor, EMAIL)
    connection = connect_writer(env, runtime_roles, "auth_state")
    with connection, connection.cursor() as cursor:
        state = select_account_auth_state(cursor, user_id)
        insert_generation(env.cursor, user_id, 2)
        assert advance_auth_generation(cursor, user_id, state["auth_generation"]) is None
        assert advance_auth_generation(cursor, user_id, 2) == 3

    assert ledger_rows(env.cursor, user_id) == [1, 2, 3]
