from datetime import datetime, timedelta
from secrets import token_bytes
from uuid import uuid4

import psycopg
import pytest

from carelog.database import postgres_migrate
from carelog.database.postgres_migrations.v023_account_lifecycle import LIFECYCLE_TABLES
from carelog.database.repositories.insert_session import insert_session
from tests.postgres_helpers import (
    assert_postgres_error,
    insert_active_identity,
    insert_invitation,
    insert_membership,
    insert_organization,
    insert_user,
    utc_now,
)
from tests.test_postgres_migrate import EXPECTED_VERSIONS
from tests.test_postgres_migrate import migration_database
from tests.test_postgres_migrate import use_migrations_until


# Migration v023 (SEC-V1-04): the lifecycle state of an account, the account
# fence and the tables of the account lifecycle.

FUTURE = datetime(2099, 1, 1)
SAFE_LIMIT = 2 ** 62


# 1. THE UPGRADE OF EXISTING DATA


def test_v023_gives_existing_accounts_their_state_and_a_fence(
    postgres_cursor, migration_database, monkeypatch
):
    original_migrations = postgres_migrate.MIGRATIONS
    use_migrations_until(monkeypatch, 22)
    postgres_migrate.run_postgres_migrations(migration_database, password="test-only")
    monkeypatch.setattr(postgres_migrate, "MIGRATIONS", original_migrations)

    # A database of the previous release: an active admin and an inactive worker
    active_id = insert_user(postgres_cursor, "v023.active@example.com", "admin", True)
    inactive_id = insert_user(postgres_cursor, "v023.inactive@example.com", "worker", False)
    postgres_cursor.execute("SELECT id, updated_at FROM users ORDER BY id")
    before = postgres_cursor.fetchall()

    postgres_migrate.run_postgres_migrations(migration_database, password="test-only")

    assert postgres_migrate.get_applied_versions(postgres_cursor) == EXPECTED_VERSIONS
    postgres_migrate.validate_schema(postgres_cursor, EXPECTED_VERSIONS)

    # An active account stays active and an inactive one becomes
    # deactivated. The correction is not an edit, so updated_at is kept.
    postgres_cursor.execute(
        "SELECT id, is_active, lifecycle_state, updated_at FROM users ORDER BY id"
    )
    assert postgres_cursor.fetchall() == [
        (active_id, True, "active", before[0][1]),
        (inactive_id, False, "deactivated", before[1][1]),
    ]

    # Every account has its account fence, and the platform guard row exists
    postgres_cursor.execute("SELECT user_id, fence_version FROM account_fences ORDER BY user_id")
    assert postgres_cursor.fetchall() == [(active_id, 0), (inactive_id, 0)]
    postgres_cursor.execute("SELECT id, guard_version FROM platform_guard")
    assert postgres_cursor.fetchall() == [(1, 0)]

    # Nothing was deleted
    postgres_cursor.execute("SELECT COUNT(*) FROM users")
    assert postgres_cursor.fetchone()[0] == 2


def test_v023_gives_existing_recovery_sets_the_version_zero_and_no_default(
    postgres_cursor, migration_database, monkeypatch
):
    # SEC-V1-04 review: a recovery set records the material version of the
    # recovery digest key that made it. A set of the previous release was made
    # with a key that this table does not manage: version 0 is never current,
    # so such a code fails closed.
    original_migrations = postgres_migrate.MIGRATIONS
    use_migrations_until(monkeypatch, 22)
    postgres_migrate.run_postgres_migrations(migration_database, password="test-only")
    monkeypatch.setattr(postgres_migrate, "MIGRATIONS", original_migrations)
    user_id = insert_user(postgres_cursor, "v023.sets@example.com", "worker", True)
    postgres_cursor.execute(
        "INSERT INTO mfa_recovery_sets (user_id, sequence, code_count) VALUES (%s, 1, 10)",
        (user_id,),
    )

    postgres_migrate.run_postgres_migrations(migration_database, password="test-only")

    postgres_cursor.execute("SELECT user_id, material_version FROM mfa_recovery_sets")
    assert postgres_cursor.fetchall() == [(user_id, 0)]
    postgres_cursor.execute(
        "SELECT column_default, is_nullable FROM information_schema.columns "
        "WHERE table_name = 'mfa_recovery_sets' AND column_name = 'material_version'"
    )
    assert postgres_cursor.fetchall() == [(None, "NO")]
    # Every later insert must name the version
    assert_postgres_error(
        postgres_cursor,
        psycopg.errors.NotNullViolation,
        "INSERT INTO mfa_recovery_sets (user_id, sequence, code_count) VALUES (%s, 2, 10)",
        (user_id,),
    )


def test_a_recovery_set_needs_a_version_that_is_not_negative(migrated_cursor):
    identity = insert_active_identity(migrated_cursor, "v023.version@example.com", False)

    assert_postgres_error(
        migrated_cursor,
        psycopg.errors.CheckViolation,
        "INSERT INTO mfa_recovery_sets (user_id, sequence, code_count, material_version) "
        "VALUES (%s, 1, 10, -1)",
        (identity["user_id"],),
    )
    migrated_cursor.execute(
        "INSERT INTO mfa_recovery_sets (user_id, sequence, code_count, material_version) "
        "VALUES (%s, 1, 10, 1)",
        (identity["user_id"],),
    )


def test_v023_on_an_empty_database_creates_the_guard_row_only(migrated_cursor):
    migrated_cursor.execute("SELECT COUNT(*) FROM account_fences")
    assert migrated_cursor.fetchone()[0] == 0
    migrated_cursor.execute("SELECT id, guard_version FROM platform_guard")
    assert migrated_cursor.fetchall() == [(1, 0)]

    for table in LIFECYCLE_TABLES:
        if table in ("account_fences", "platform_guard"):
            continue
        migrated_cursor.execute("SELECT COUNT(*) FROM " + table)
        assert migrated_cursor.fetchone()[0] == 0, table


def test_v023_is_one_of_the_validated_versions(migrated_cursor):
    # v024 (the definer functions of the activation boundary) follows it and
    # creates no table.
    assert postgres_migrate.MIGRATIONS[22][0] == 23
    assert postgres_migrate.MIGRATIONS[22][1] == LIFECYCLE_TABLES
    assert postgres_migrate.MIGRATIONS[23][0] == 24
    assert postgres_migrate.MIGRATIONS[23][1] is None
    postgres_migrate.validate_schema(migrated_cursor, EXPECTED_VERSIONS)


# 2. THE LIFECYCLE STATE OF AN ACCOUNT


def test_a_new_account_without_values_is_pending_and_inactive(migrated_cursor):
    migrated_cursor.execute(
        "INSERT INTO users (email, display_name) VALUES ('default.test@example.com', 'Default') "
        "RETURNING is_active, lifecycle_state"
    )

    assert migrated_cursor.fetchone() == (False, "pending")


@pytest.mark.parametrize(
    ("is_active", "state"),
    [
        (True, "pending"),
        (True, "deactivated"),
        (False, "active"),
        (True, "unknown"),
        (False, "unknown"),
    ],
)
def test_users_refuse_a_state_that_disagrees_with_the_active_flag(
    migrated_cursor, is_active, state
):
    assert_postgres_error(
        migrated_cursor,
        psycopg.errors.CheckViolation,
        "INSERT INTO users (email, display_name, is_active, lifecycle_state) "
        "VALUES ('tie.test@example.com', 'Tie', %s, %s)",
        (is_active, state),
    )


@pytest.mark.parametrize(
    ("is_active", "state"),
    [(True, "active"), (False, "pending"), (False, "deactivated")],
)
def test_users_accept_the_three_consistent_states(migrated_cursor, is_active, state):
    migrated_cursor.execute(
        "INSERT INTO users (email, display_name, is_active, lifecycle_state) "
        "VALUES ('consistent.test@example.com', 'Consistent', %s, %s) RETURNING id",
        (is_active, state),
    )

    assert migrated_cursor.fetchone()[0] > 0


def test_the_flag_and_the_state_change_only_together(migrated_cursor):
    user_id = insert_user(migrated_cursor, "together.test@example.com")

    assert_postgres_error(
        migrated_cursor,
        psycopg.errors.CheckViolation,
        "UPDATE users SET is_active = FALSE WHERE id = %s",
        (user_id,),
    )
    assert_postgres_error(
        migrated_cursor,
        psycopg.errors.CheckViolation,
        "UPDATE users SET lifecycle_state = 'deactivated' WHERE id = %s",
        (user_id,),
    )

    migrated_cursor.execute(
        "UPDATE users SET is_active = FALSE, lifecycle_state = 'deactivated' WHERE id = %s",
        (user_id,),
    )
    assert migrated_cursor.rowcount == 1


# 3. NO TRIGGER, NO WRITE PATH THAT NEEDS ONE


def test_v023_adds_no_trigger_and_keeps_the_users_trigger_enabled(migrated_cursor):
    migrated_cursor.execute(
        """
        SELECT c.relname, t.tgname
        FROM pg_trigger AS t
        JOIN pg_class AS c ON c.oid = t.tgrelid
        WHERE NOT t.tgisinternal
          AND c.relname = ANY(%s)
        """,
        (list(LIFECYCLE_TABLES),),
    )
    assert migrated_cursor.fetchall() == []

    # The migration disables the update time trigger of users for one
    # statement. It must be enabled again ('O' is "fires in origin mode").
    migrated_cursor.execute(
        "SELECT tgenabled FROM pg_trigger "
        "WHERE tgrelid = 'users'::regclass AND tgname = 'trg_users_updated_at'"
    )
    assert migrated_cursor.fetchone() == ("O",)


def test_lifecycle_foreign_keys_never_null_or_default_their_parent_link(migrated_cursor):
    # ON DELETE is RESTRICT, NO ACTION or CASCADE, never SET NULL or SET
    # DEFAULT: a row never silently loses its link to its parent.
    migrated_cursor.execute(
        """
        SELECT c.relname, con.conname, con.confdeltype
        FROM pg_constraint AS con
        JOIN pg_class AS c ON c.oid = con.conrelid
        WHERE con.contype = 'f'
          AND c.relname = ANY(%s)
        """,
        (list(LIFECYCLE_TABLES),),
    )

    for table, name, delete_rule in migrated_cursor.fetchall():
        assert delete_rule in ("a", "r", "c"), (table, name)


# 4. THE PLATFORM GUARD


def test_platform_guard_has_exactly_one_row(migrated_cursor):
    assert_postgres_error(
        migrated_cursor,
        psycopg.errors.UniqueViolation,
        "INSERT INTO platform_guard (id) VALUES (1)",
    )
    assert_postgres_error(
        migrated_cursor,
        psycopg.errors.CheckViolation,
        "INSERT INTO platform_guard (id) VALUES (2)",
    )
    assert_postgres_error(
        migrated_cursor,
        psycopg.errors.CheckViolation,
        "UPDATE platform_guard SET guard_version = -1",
    )
    assert_postgres_error(
        migrated_cursor,
        psycopg.errors.CheckViolation,
        "UPDATE platform_guard SET guard_version = %s",
        (SAFE_LIMIT + 1,),
    )

    migrated_cursor.execute("UPDATE platform_guard SET guard_version = guard_version + 1")
    migrated_cursor.execute("SELECT guard_version FROM platform_guard")
    assert migrated_cursor.fetchone() == (1,)


# 5. THE CONSTRAINTS OF THE LIFECYCLE TABLES


def insert_row(cursor, table, values):
    # The table and column names are constants of the tests. The values are
    # always parameters.
    columns = []
    placeholders = []
    parameters = []

    for column in values:
        columns.append(column)
        placeholders.append("%s")
        parameters.append(values[column])

    statement = (
        "INSERT INTO " + table + " (" + ", ".join(columns) + ") "
        "VALUES (" + ", ".join(placeholders) + ") RETURNING 1"
    )
    cursor.execute(statement, parameters)


def assert_rejected(cursor, label, error_class, table, values):
    try:
        insert_row(cursor, table, values)
    except psycopg.Error as error:
        assert isinstance(error, error_class), (label, repr(error))
        return

    pytest.fail("The row was accepted: " + label)


@pytest.fixture
def lifecycle_world(migrated_cursor):
    # One organization with an admin, one identity with a credential and a
    # session, and a valid row in every table that the cases below repeat.
    cursor = migrated_cursor
    organization_id = insert_organization(cursor, "Schema organization")
    admin_id = insert_user(cursor, "schema.admin@example.com", "admin")
    insert_membership(cursor, organization_id, admin_id, "admin")

    identity = insert_active_identity(
        cursor, "schema.identity@example.com", with_authenticator=False
    )
    user_id = identity["user_id"]
    session_id = insert_session(cursor, user_id, token_bytes(32), 1, "aal2", FUTURE)

    cursor.execute(
        "INSERT INTO users (email, display_name) VALUES ('schema.unfenced@example.com', 'No fence') "
        "RETURNING id"
    )
    unfenced_id = cursor.fetchone()[0]

    # Three member invitations and one bootstrap invitation
    consumed_id, consumed_digest = insert_invitation(
        cursor, "member", organization_id, "schema.one@example.com", "worker", admin_id
    )
    revoked_id, revoked_digest = insert_invitation(
        cursor, "member", organization_id, "schema.two@example.com", "worker", admin_id
    )
    clean_id, clean_digest = insert_invitation(
        cursor, "member", organization_id, "schema.three@example.com", "worker", admin_id
    )
    cursor.execute(
        "INSERT INTO invitation_consumptions (invitation_id, user_id, mode) "
        "VALUES (%s, %s, 'acceptance')",
        (consumed_id, user_id),
    )
    cursor.execute(
        "INSERT INTO invitation_revocations (invitation_id, reason, revoked_by_user_id) "
        "VALUES (%s, 'revoked', %s)",
        (revoked_id, admin_id),
    )

    # An activation with its completion, a reset with its consumption, a
    # proof with its consumption
    cursor.execute(
        "INSERT INTO account_activations (user_id, invitation_id, process_digest, "
        "auth_generation, credential_id, credential_version, expires_at) "
        "VALUES (%s, %s, %s, 1, %s, %s, %s) RETURNING id",
        (
            user_id,
            consumed_id,
            token_bytes(32),
            identity["credential_id"],
            identity["credential_version"],
            FUTURE,
        ),
    )
    activation_id = cursor.fetchone()[0]
    cursor.execute(
        "INSERT INTO account_activation_completions (activation_id) VALUES (%s)",
        (activation_id,),
    )

    reset_digest = token_bytes(32)
    cursor.execute(
        "INSERT INTO password_resets (user_id, request_digest, auth_generation, "
        "credential_id, credential_version, expires_at) VALUES (%s, %s, 1, %s, %s, %s) "
        "RETURNING id",
        (user_id, reset_digest, identity["credential_id"], identity["credential_version"], FUTURE),
    )
    reset_id = cursor.fetchone()[0]
    cursor.execute("INSERT INTO password_reset_consumptions (reset_id) VALUES (%s)", (reset_id,))

    proof_digest = token_bytes(32)
    cursor.execute(
        "INSERT INTO step_up_proofs (user_id, session_id, purpose, proof_digest, "
        "auth_generation, credential_id, credential_version, expires_at) "
        "VALUES (%s, %s, 'password-change', %s, 1, %s, %s, %s) RETURNING id",
        (
            user_id,
            session_id,
            proof_digest,
            identity["credential_id"],
            identity["credential_version"],
            FUTURE,
        ),
    )
    proof_id = cursor.fetchone()[0]
    cursor.execute("INSERT INTO step_up_proof_consumptions (proof_id) VALUES (%s)", (proof_id,))

    # A platform permission with its revocation
    cursor.execute(
        "INSERT INTO platform_permissions (user_id, permission, sequence, operator_reference) "
        "VALUES (%s, 'organization-provisioning', 1, 'schema-operator') RETURNING id",
        (user_id,),
    )
    permission_id = cursor.fetchone()[0]
    cursor.execute(
        "INSERT INTO platform_permission_revocations (permission_id, operator_reference) "
        "VALUES (%s, 'schema-operator')",
        (permission_id,),
    )

    # A provisioning request and a recovery key
    request_key = uuid4()
    cursor.execute(
        "INSERT INTO organization_provisioning_requests (requested_by_user_id, request_key, "
        "request_digest, organization_id) VALUES (%s, %s, %s, %s)",
        (user_id, request_key, token_bytes(32), organization_id),
    )
    cursor.execute(
        "INSERT INTO recovery_digest_keys (material_version, provider_id, kek_id, kek_version, "
        "dek_id, wrapped_key, operator_reference) "
        "VALUES (1, 'test', 'kek-one', 1, %s, %s, 'schema-operator')",
        (token_bytes(16), token_bytes(40)),
    )

    return {
        "organization_id": organization_id,
        "admin_id": admin_id,
        "user_id": user_id,
        "session_id": session_id,
        "unfenced_id": unfenced_id,
        "credential_id": identity["credential_id"],
        "credential_version": identity["credential_version"],
        "consumed_invitation_id": consumed_id,
        "consumed_digest": consumed_digest,
        "revoked_invitation_id": revoked_id,
        "clean_invitation_id": clean_id,
        "activation_id": activation_id,
        "reset_id": reset_id,
        "reset_digest": reset_digest,
        "proof_id": proof_id,
        "proof_digest": proof_digest,
        "permission_id": permission_id,
        "request_key": request_key,
    }


def member_invitation(world, **changes):
    issued_at = utc_now()
    values = {
        "kind": "member",
        "organization_id": world["organization_id"],
        "email": "member.case@example.com",
        "email_key": "member.case@example.com",
        "role": "worker",
        "invited_by_user_id": world["admin_id"],
        "token_digest": token_bytes(32),
        "issued_at": issued_at,
        "expires_at": issued_at + timedelta(hours=1),
    }

    for key in changes:
        values[key] = changes[key]

    return values


def bootstrap_invitation(**changes):
    issued_at = utc_now()
    values = {
        "kind": "bootstrap",
        "email": "bootstrap.case@example.com",
        "email_key": "bootstrap.case@example.com",
        "operator_reference": "schema-operator",
        "token_digest": token_bytes(32),
        "issued_at": issued_at,
        "expires_at": issued_at + timedelta(hours=1),
    }

    for key in changes:
        values[key] = changes[key]

    return values


def activation_row(world, **changes):
    values = {
        "user_id": world["user_id"],
        "invitation_id": world["clean_invitation_id"],
        "process_digest": token_bytes(32),
        "auth_generation": 1,
        "credential_id": world["credential_id"],
        "credential_version": world["credential_version"],
        "expires_at": FUTURE,
    }

    for key in changes:
        values[key] = changes[key]

    return values


def reset_row(world, **changes):
    values = {
        "user_id": world["user_id"],
        "request_digest": token_bytes(32),
        "auth_generation": 1,
        "credential_id": world["credential_id"],
        "credential_version": world["credential_version"],
        "expires_at": FUTURE,
    }

    for key in changes:
        values[key] = changes[key]

    return values


def proof_row(world, **changes):
    values = {
        "user_id": world["user_id"],
        "session_id": world["session_id"],
        "purpose": "mfa-change",
        "proof_digest": token_bytes(32),
        "auth_generation": 1,
        "credential_id": world["credential_id"],
        "credential_version": world["credential_version"],
        "expires_at": FUTURE,
    }

    for key in changes:
        values[key] = changes[key]

    return values


def key_row(**changes):
    values = {
        "material_version": 2,
        "provider_id": "test",
        "kek_id": "kek-two",
        "kek_version": 1,
        "dek_id": token_bytes(16),
        "wrapped_key": token_bytes(40),
        "operator_reference": "schema-operator",
    }

    for key in changes:
        values[key] = changes[key]

    return values


def rejected_cases(world):
    check = psycopg.errors.CheckViolation
    unique = psycopg.errors.UniqueViolation
    foreign = psycopg.errors.ForeignKeyViolation
    cases = []

    # account_fences
    cases.append(("fence below zero", check, "account_fences",
                  {"user_id": world["unfenced_id"], "fence_version": -1}))
    cases.append(("fence above the safe limit", check, "account_fences",
                  {"user_id": world["unfenced_id"], "fence_version": SAFE_LIMIT + 1}))
    cases.append(("second fence of one account", unique, "account_fences",
                  {"user_id": world["user_id"]}))
    cases.append(("fence of an unknown account", foreign, "account_fences",
                  {"user_id": 999999}))

    # platform permissions
    cases.append(("unknown permission", check, "platform_permissions",
                  {"user_id": world["admin_id"], "permission": "everything", "sequence": 1,
                   "operator_reference": "schema-operator"}))
    cases.append(("sequence zero", check, "platform_permissions",
                  {"user_id": world["admin_id"], "permission": "organization-provisioning",
                   "sequence": 0, "operator_reference": "schema-operator"}))
    cases.append(("same sequence twice", unique, "platform_permissions",
                  {"user_id": world["user_id"], "permission": "organization-provisioning",
                   "sequence": 1, "operator_reference": "schema-operator"}))
    cases.append(("second revocation of one grant", unique, "platform_permission_revocations",
                  {"permission_id": world["permission_id"], "operator_reference": "schema-operator"}))

    # invitations
    cases.append(("unknown kind", check, "invitations", member_invitation(world, kind="other")))
    cases.append(("member without organization", check, "invitations",
                  member_invitation(world, organization_id=None)))
    cases.append(("member without role", check, "invitations",
                  member_invitation(world, role=None)))
    cases.append(("member without inviter", check, "invitations",
                  member_invitation(world, invited_by_user_id=None)))
    cases.append(("member with an operator reference", check, "invitations",
                  member_invitation(world, operator_reference="schema-operator")))
    cases.append(("bootstrap with an organization", check, "invitations",
                  bootstrap_invitation(organization_id=world["organization_id"])))
    cases.append(("bootstrap with a role", check, "invitations",
                  bootstrap_invitation(role="admin")))
    cases.append(("bootstrap without operator reference", check, "invitations",
                  bootstrap_invitation(operator_reference=None)))
    cases.append(("unknown role", check, "invitations", member_invitation(world, role="owner")))
    cases.append(("email key is not the lower case address", check, "invitations",
                  member_invitation(world, email="Member.Case@example.com",
                                    email_key="Member.Case@example.com")))
    cases.append(("short token digest", check, "invitations",
                  member_invitation(world, token_digest=token_bytes(31))))
    cases.append(("long token digest", check, "invitations",
                  member_invitation(world, token_digest=token_bytes(33))))
    cases.append(("expiry not after issue", check, "invitations",
                  member_invitation(world, expires_at=utc_now() - timedelta(days=1))))
    cases.append(("same token digest twice", unique, "invitations",
                  member_invitation(world, token_digest=world["consumed_digest"])))

    # invitation markers
    cases.append(("second consumption of an invitation", unique, "invitation_consumptions",
                  {"invitation_id": world["consumed_invitation_id"], "user_id": world["user_id"],
                   "mode": "acceptance"}))
    cases.append(("unknown consumption mode", check, "invitation_consumptions",
                  {"invitation_id": world["clean_invitation_id"], "user_id": world["user_id"],
                   "mode": "other"}))
    cases.append(("second revocation of an invitation", unique, "invitation_revocations",
                  {"invitation_id": world["revoked_invitation_id"], "reason": "revoked"}))
    cases.append(("unknown revocation reason", check, "invitation_revocations",
                  {"invitation_id": world["clean_invitation_id"], "reason": "other"}))

    # activations
    cases.append(("generation that does not exist", foreign, "account_activations",
                  activation_row(world, auth_generation=99)))
    cases.append(("credential that does not exist", foreign, "account_activations",
                  activation_row(world, credential_id=999999)))
    cases.append(("short process digest", check, "account_activations",
                  activation_row(world, process_digest=token_bytes(31))))
    cases.append(("activation expiry not after issue", check, "account_activations",
                  activation_row(world, expires_at=utc_now() - timedelta(days=1))))
    cases.append(("second activation of an invitation", unique, "account_activations",
                  activation_row(world, invitation_id=world["consumed_invitation_id"])))
    cases.append(("second completion of an activation", unique,
                  "account_activation_completions", {"activation_id": world["activation_id"]}))

    # password resets
    cases.append(("reset generation that does not exist", foreign, "password_resets",
                  reset_row(world, auth_generation=99)))
    cases.append(("short reset digest", check, "password_resets",
                  reset_row(world, request_digest=token_bytes(31))))
    cases.append(("reset expiry not after issue", check, "password_resets",
                  reset_row(world, expires_at=utc_now() - timedelta(days=1))))
    cases.append(("same reset digest twice", unique, "password_resets",
                  reset_row(world, request_digest=world["reset_digest"])))
    cases.append(("second consumption of a reset", unique, "password_reset_consumptions",
                  {"reset_id": world["reset_id"]}))

    # step-up proofs
    cases.append(("unknown proof purpose", check, "step_up_proofs",
                  proof_row(world, purpose="everything")))
    cases.append(("proof generation that does not exist", foreign, "step_up_proofs",
                  proof_row(world, auth_generation=99)))
    cases.append(("proof of an unknown session", foreign, "step_up_proofs",
                  proof_row(world, session_id=999999)))
    cases.append(("short proof digest", check, "step_up_proofs",
                  proof_row(world, proof_digest=token_bytes(31))))
    cases.append(("proof expiry not after issue", check, "step_up_proofs",
                  proof_row(world, expires_at=utc_now() - timedelta(days=1))))
    cases.append(("same proof digest twice", unique, "step_up_proofs",
                  proof_row(world, proof_digest=world["proof_digest"])))
    cases.append(("second consumption of a proof", unique, "step_up_proof_consumptions",
                  {"proof_id": world["proof_id"]}))

    # provisioning requests
    cases.append(("same request key twice for one founder", unique,
                  "organization_provisioning_requests",
                  {"requested_by_user_id": world["user_id"], "request_key": world["request_key"],
                   "request_digest": token_bytes(32),
                   "organization_id": world["organization_id"]}))
    cases.append(("short request digest", check, "organization_provisioning_requests",
                  {"requested_by_user_id": world["user_id"], "request_key": uuid4(),
                   "request_digest": token_bytes(31),
                   "organization_id": world["organization_id"]}))

    # recovery digest keys
    cases.append(("material version zero", check, "recovery_digest_keys",
                  key_row(material_version=0)))
    cases.append(("short key id", check, "recovery_digest_keys",
                  key_row(dek_id=token_bytes(15))))
    cases.append(("same material, KEK and version twice", unique, "recovery_digest_keys",
                  key_row(material_version=1, kek_id="kek-one", kek_version=1)))

    return cases


def test_lifecycle_tables_refuse_invalid_rows(migrated_cursor, lifecycle_world):
    for label, error_class, table, values in rejected_cases(lifecycle_world):
        assert_rejected(migrated_cursor, label, error_class, table, values)


def test_lifecycle_tables_accept_valid_rows(migrated_cursor, lifecycle_world):
    # The valid counterparts of the rejected cases: a refusal above is about
    # the one changed value, not about a broken fixture.
    world = lifecycle_world
    accepted = [
        ("account_fences", {"user_id": world["unfenced_id"]}),
        ("invitations", member_invitation(world)),
        ("invitations", bootstrap_invitation()),
        ("password_resets", reset_row(world)),
        ("step_up_proofs", proof_row(world)),
        ("recovery_digest_keys", key_row()),
        (
            "organization_provisioning_requests",
            {
                "requested_by_user_id": world["user_id"],
                "request_key": uuid4(),
                "request_digest": token_bytes(32),
                "organization_id": world["organization_id"],
            },
        ),
        (
            "platform_permissions",
            {
                "user_id": world["user_id"],
                "permission": "organization-provisioning",
                "sequence": 2,
                "operator_reference": "schema-operator",
            },
        ),
    ]

    for table, values in accepted:
        insert_row(migrated_cursor, table, values)
        assert migrated_cursor.fetchone() == (1,), table


def test_a_marker_goes_with_its_parent_but_a_parent_is_kept_by_its_account(
    migrated_cursor, lifecycle_world
):
    world = lifecycle_world

    # An invitation with its markers can be removed (the expiry cleanup)
    migrated_cursor.execute(
        "DELETE FROM invitations WHERE id = %s", (world["revoked_invitation_id"],)
    )
    migrated_cursor.execute(
        "SELECT COUNT(*) FROM invitation_revocations WHERE invitation_id = %s",
        (world["revoked_invitation_id"],),
    )
    assert migrated_cursor.fetchone()[0] == 0

    # An invitation that an activation refers to is kept (RESTRICT)
    assert_postgres_error(
        migrated_cursor,
        psycopg.errors.ForeignKeyViolation,
        "DELETE FROM invitations WHERE id = %s",
        (world["consumed_invitation_id"],),
    )

    # An account that has an authorization record is never removed
    assert_postgres_error(
        migrated_cursor,
        psycopg.errors.ForeignKeyViolation,
        "DELETE FROM users WHERE id = %s",
        (world["user_id"],),
    )
