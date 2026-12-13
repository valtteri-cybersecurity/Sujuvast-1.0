from contextlib import nullcontext
from datetime import datetime
from secrets import token_bytes, token_hex

import psycopg
import pytest
from psycopg import sql

from carelog.database import postgres_permissions
from carelog.database.postgres_migrations import activation_verifier_candidate
from carelog.database.repositories.advance_auth_generation import advance_auth_generation
from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.database.repositories.consume_one_time_token import consume_one_time_token
from carelog.database.repositories.delete_expired_auth_records import (
    delete_expired_auth_records,
)
from carelog.database.repositories.insert_account_auth_state import (
    insert_account_auth_state,
)
from carelog.database.repositories.insert_external_identity import (
    insert_external_identity,
)
from carelog.database.repositories.insert_password_credential import (
    insert_password_credential,
)
from carelog.database.repositories.insert_session import insert_session
from carelog.database.repositories.select_external_identity import (
    select_external_identity,
)
from carelog.database.repositories.select_password_credential import (
    select_password_credential,
)
from carelog.database.repositories.select_session import select_session
from carelog.database.repositories.delete_password_credential import (
    delete_password_credential,
)
from carelog.database.repositories.revoke_user_sessions import revoke_user_sessions
from carelog.database.repositories.update_password_credential import (
    update_password_credential,
)
from tests.legacy_activation_matrix import LEGACY_ACTIVATION
from tests.legacy_activation_matrix import legacy_activation_registered
from tests.postgres_helpers import (
    assert_postgres_error,
    create_definer_role,
    drop_definer_role,
    insert_membership,
    insert_organization,
    insert_user,
    set_token_logging_settings,
)


# Least privilege of the runtime database accounts (SEC-13). Each capability
# gets its own disposable login role. The tests run statements as that role,
# so the database itself decides what is allowed.

FUTURE = datetime(2099, 1, 1)
PAST = datetime(2000, 1, 1)
EARLIER = datetime(1999, 1, 1)

AUTH_TABLES = (
    "account_auth_state",
    "password_credentials",
    "external_identities",
    "sessions",
    "one_time_tokens",
    "admin_guard",
)

CAPABILITIES = (
    "auth",
    "auth_state",
    "credential",
    "identity",
    "auth_maintenance",
    "mfa",
    "rate_limit",
    "rate_limit_maintenance",
    "mfa_maintenance",
    "activation",
    "recovery",
    "operator",
)


@pytest.fixture
def runtime_roles(migrated_cursor, connect_to_test_postgres):
    # Creates disposable login roles on the test server. Roles are shared by
    # the whole server, so they get random names and are removed after the
    # test, after their privileges are revoked.
    database = migrated_cursor.connection.info.dbname
    assert database.startswith("carelog_test_")

    migrated_cursor.execute("SELECT current_user")
    owner = migrated_cursor.fetchone()[0]

    # autocommit: CREATE ROLE and DROP ROLE cannot run in a transaction
    admin_connection = connect_to_test_postgres(autocommit=True)
    created = []
    # The owner role of the definer functions (v024), made once per test for
    # the first capability that executes them, and the runtime roles that
    # may execute them.
    definer_roles = []
    executors = []

    def create_role(capability):
        role = f"carelog_test_{capability.replace('_', '')}_{token_hex(6)}"
        password = token_hex(16)

        # F-R04: as in production, the verifier login is NOINHERIT (the
        # check refuses an inheriting one); every other login keeps the
        # default INHERIT.
        attributes = "LOGIN"
        if capability == "activation_verifier":
            attributes = "LOGIN NOINHERIT"

        admin_connection.execute(
            sql.SQL("CREATE ROLE {} " + attributes + " PASSWORD {}").format(
                sql.Identifier(role), sql.Literal(password)
            )
        )

        created.append(role)
        # The test-only v024 activation matrix exists only for this grant
        # and check (tests/legacy_activation_matrix.py).
        registration = nullcontext()
        if capability == LEGACY_ACTIVATION:
            registration = legacy_activation_registered()
        with registration:
            executes_functions = len(postgres_permissions.get_runtime_functions(capability)) > 0

            if executes_functions:
                # As in an installation: the definer role owns the functions
                # before EXECUTE is granted, and the role settings keep the raw
                # token out of the server log.
                if len(definer_roles) == 0:
                    definer_roles.append(
                        create_definer_role(admin_connection, migrated_cursor, owner)
                    )
                set_token_logging_settings(admin_connection, role)
                executors.append(role)

            postgres_permissions.grant_runtime_permissions(migrated_cursor, role, owner, capability)

            if executes_functions:
                # SEC-V1-04C: the check accepts only the definer role that this
                # fixture created, never the production default name
                postgres_permissions.check_runtime_permissions(
                    migrated_cursor, role, capability, definer_role=definer_roles[0]
                )
                postgres_permissions.check_definer_permissions(
                    migrated_cursor, definer_roles[0], owner, tuple(executors)
                )
            else:
                postgres_permissions.check_runtime_permissions(migrated_cursor, role, capability)

        def connect_as_role():
            return connect_to_test_postgres(database=database, user=role, password=password)

        return role, connect_as_role

    def create_activation_verifier(activation_role):
        role = f"carelog_test_verifier_{token_hex(6)}"
        password = token_hex(16)
        with admin_connection.cursor() as admin_cursor:
            activation_verifier_candidate.create_verifier_role(admin_cursor, role)
            created.append(role)
            admin_cursor.execute(
                sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                    sql.Identifier(role), sql.Literal(password)
                )
            )
        # The registered matrix of v025, as install.sh applies it
        postgres_permissions.grant_runtime_permissions(
            migrated_cursor, role, owner, "activation_verifier"
        )
        executors.append(role)
        activation_verifier_candidate.validate(
            migrated_cursor,
            activation_role=activation_role,
            verifier_role=role,
            owner=owner,
            definer_role=definer_roles[0],
        )

        def connect_as_verifier():
            return connect_to_test_postgres(database=database, user=role, password=password)

        return role, connect_as_verifier

    # The definer role of this test (none until a capability that executes
    # the definer functions is created). check_capability_permissions reads
    # it, so a test can run the check again without a second fixture.
    create_role.definer_roles = definer_roles
    create_role.create_activation_verifier = create_activation_verifier

    yield owner, create_role

    for role in created:
        user = sql.Identifier(role)
        migrated_cursor.execute(
            sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {}").format(user)
        )
        migrated_cursor.execute(
            sql.SQL("REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {}").format(user)
        )
        migrated_cursor.execute(
            sql.SQL("REVOKE ALL ON SCHEMA public FROM {}").format(user)
        )
        # Also the EXECUTE and USAGE of the definer functions and their schema
        migrated_cursor.execute(sql.SQL("DROP OWNED BY {}").format(user))

        admin_connection.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(user))

    for definer_role in definer_roles:
        drop_definer_role(admin_connection, migrated_cursor, definer_role, owner)

    admin_connection.close()


def check_capability_permissions(cursor, create_role, role, capability):
    # check_runtime_permissions for a role made by create_role of
    # runtime_roles. A capability that executes the definer functions is
    # checked against the random definer role that the fixture created for
    # this test (SEC-V1-04C): the production default name does not own the
    # functions on the test server.
    if len(postgres_permissions.get_runtime_functions(capability)) == 0:
        postgres_permissions.check_runtime_permissions(cursor, role, capability)
        return

    postgres_permissions.check_runtime_permissions(
        cursor, role, capability, definer_role=create_role.definer_roles[0]
    )


def seed_account(cursor):
    # One account with an authorization state, a credential, an identity,
    # a session and a token, all created by the owner of the tables.
    user_id = insert_user(cursor)
    insert_account_auth_state(cursor, user_id)
    insert_password_credential(cursor, user_id, "test-only-hash-1", "legacy")
    insert_external_identity(cursor, user_id, "https://issuer.test.example", "seed-subject", PAST)
    insert_session(cursor, user_id, token_bytes(32), 1, "aal1", FUTURE)
    return user_id


# GRANTS AND CHECKS


@pytest.mark.parametrize("capability", CAPABILITIES)
def test_runtime_role_passes_check_after_grant(runtime_roles, capability):
    owner, create_role = runtime_roles

    # create_role runs grant and check; a failing check would raise here
    create_role(capability)


def test_check_detects_extra_grant_on_runtime_role(migrated_cursor, runtime_roles):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth_maintenance")

    migrated_cursor.execute(
        sql.SQL("GRANT SELECT (token_digest) ON sessions TO {}").format(sql.Identifier(role))
    )

    with pytest.raises(RuntimeError, match="excessive privilege: SELECT on sessions.token_digest"):
        postgres_permissions.check_runtime_permissions(migrated_cursor, role, "auth_maintenance")


def test_check_detects_table_grant_on_runtime_role(migrated_cursor, runtime_roles):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("mfa")

    migrated_cursor.execute(
        sql.SQL("GRANT SELECT ON admin_guard TO {}").format(sql.Identifier(role))
    )

    with pytest.raises(RuntimeError, match="excessive privilege: SELECT on admin_guard"):
        postgres_permissions.check_runtime_permissions(migrated_cursor, role, "mfa")


def test_check_detects_grant_option_on_runtime_role(migrated_cursor, runtime_roles):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("identity")

    # A grant option on a column the role may already read. The table
    # privileges are correct, so only the grant option check can fail.
    migrated_cursor.execute(
        sql.SQL("GRANT SELECT (id) ON external_identities TO {} WITH GRANT OPTION").format(
            sql.Identifier(role)
        )
    )

    with pytest.raises(RuntimeError, match="grant options"):
        postgres_permissions.check_runtime_permissions(migrated_cursor, role, "identity")


def test_check_detects_ddl_right_of_runtime_role(migrated_cursor, runtime_roles):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")

    migrated_cursor.execute(
        sql.SQL("GRANT CREATE ON SCHEMA public TO {}").format(sql.Identifier(role))
    )

    with pytest.raises(RuntimeError, match="can create database objects"):
        postgres_permissions.check_runtime_permissions(migrated_cursor, role, "auth")


# Privileges that a role from a v017 environment could still hold. The v017
# runtime roles could update and delete the rows that v018 makes append-only.
APPEND_ONLY_TABLES = (
    "account_auth_state",
    "sessions",
    "session_revocations",
    "one_time_tokens",
    "one_time_token_consumptions",
    # The account lifecycle tables of v023 (SEC-V1-04). A marker, a grant or
    # a process row is never updated; only the expiry cleanup of the
    # maintenance capability deletes the process rows.
    "invitations",
    "invitation_consumptions",
    "invitation_revocations",
    "account_activations",
    "account_activation_completions",
    "password_resets",
    "password_reset_consumptions",
    "step_up_proofs",
    "step_up_proof_consumptions",
    "platform_permissions",
    "platform_permission_revocations",
    "organization_provisioning_requests",
    "recovery_digest_keys",
)


def count_forbidden_privileges(cursor, role, capability):
    # Counts UPDATE and DELETE privileges of the role on the append-only
    # tables, at table level and on any single column. A DELETE that the
    # capability is approved for (expiry cleanup) is not counted.
    approved = postgres_permissions.RUNTIME_CAPABILITIES[capability]
    count = 0
    for table in APPEND_ONLY_TABLES:
        cursor.execute(
            "SELECT has_table_privilege(%s, %s, 'UPDATE'), "
            "has_table_privilege(%s, %s, 'DELETE')",
            (role, table, role, table),
        )
        row = cursor.fetchone()
        if row[0]:
            count += 1
        table_approved = approved.get(table, {})
        if row[1] and "DELETE" not in table_approved:
            count += 1

        cursor.execute(
            "SELECT count(*) FROM information_schema.column_privileges "
            "WHERE grantee = %s AND table_name = %s AND privilege_type = 'UPDATE'",
            (role, table),
        )
        count += cursor.fetchone()[0]
    return count


@pytest.mark.parametrize("capability", CAPABILITIES)
def test_grant_removes_update_and_delete_left_from_an_older_environment(
    migrated_cursor, runtime_roles, capability
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role(capability)
    user = sql.Identifier(role)

    # Simulate a role of a v017 environment that was upgraded to v018
    for table in APPEND_ONLY_TABLES:
        migrated_cursor.execute(
            sql.SQL("GRANT UPDATE, DELETE ON TABLE {} TO {}").format(sql.Identifier(table), user)
        )
    assert count_forbidden_privileges(migrated_cursor, role, capability) > 0

    # The check refuses the leftover privileges
    with pytest.raises(RuntimeError, match="excessive privilege"):
        check_capability_permissions(migrated_cursor, create_role, role, capability)

    # The approved grant process removes them, and the check then passes
    postgres_permissions.grant_runtime_permissions(migrated_cursor, role, owner, capability)
    check_capability_permissions(migrated_cursor, create_role, role, capability)
    assert count_forbidden_privileges(migrated_cursor, role, capability) == 0


def test_runtime_roles_never_hold_update_or_delete_on_append_only_tables(
    migrated_cursor, runtime_roles
):
    owner, create_role = runtime_roles

    for capability in CAPABILITIES:
        role, connect_as_role = create_role(capability)
        assert count_forbidden_privileges(migrated_cursor, role, capability) == 0


# AUTH STATE AND CREDENTIAL ROLES (SEC-V1-01)


def test_auth_state_role_can_run_its_statements(migrated_cursor, runtime_roles):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth_state")
    user_id = seed_account(migrated_cursor)

    connection = connect_as_role()
    connection.autocommit = True

    with connection, connection.cursor() as cursor:
        assert advance_auth_generation(cursor, user_id, 1) == 2
        assert advance_auth_generation(cursor, user_id, 1) is None
        assert revoke_user_sessions(cursor, user_id) == 1


def test_credential_role_can_run_its_statements(migrated_cursor, runtime_roles):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("credential")
    user_id = seed_account(migrated_cursor)

    connection = connect_as_role()
    connection.autocommit = True

    with connection, connection.cursor() as cursor:
        assert update_password_credential(cursor, user_id, 1, "test-only-hash-2", "legacy") is True
        assert advance_auth_generation(cursor, user_id, 1) == 2
        assert delete_password_credential(cursor, user_id) is True
        insert_password_credential(cursor, user_id, "test-only-hash-3", "legacy")
        assert select_password_credential(cursor, user_id)["verifier"] == "test-only-hash-3"


# MEMBERSHIP FENCES (SEC-V1-02)


# "activation" is in neither list: it reads memberships and organizations
# for the activation of an invitation. Since SEC-V1-04 section 20 it writes
# neither; its definer functions do.
FENCE_CAPABILITIES = ("auth", "auth_state", "credential", "recovery", "operator")
NO_FENCE_CAPABILITIES = (
    "identity",
    "auth_maintenance",
    "mfa",
    "rate_limit",
    "rate_limit_maintenance",
    "mfa_maintenance",
)


@pytest.mark.parametrize("capability", FENCE_CAPABILITIES)
def test_fence_roles_can_only_move_the_fence_of_a_membership(
    migrated_cursor, runtime_roles, capability
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role(capability)
    user_id = seed_account(migrated_cursor)
    organization_id = insert_organization(migrated_cursor, "Fence organization")
    membership_id = insert_membership(migrated_cursor, organization_id, user_id, "worker")

    connection = connect_as_role()
    connection.autocommit = True

    with connection, connection.cursor() as cursor:
        cursor.execute(
            "SELECT fence_version FROM organization_memberships WHERE user_id = %s",
            (user_id,),
        )
        assert cursor.fetchall() == [(1,)]

        cursor.execute(
            "UPDATE organization_memberships SET fence_version = fence_version + 1 "
            "WHERE user_id = %s",
            (user_id,),
        )
        assert cursor.rowcount == 1

        # Nothing else of a membership is readable or writable
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "SELECT role FROM organization_memberships",
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "SELECT is_active FROM organization_memberships",
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "UPDATE organization_memberships SET role = 'admin'",
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "UPDATE organization_memberships SET is_active = false",
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "UPDATE organization_memberships SET security_version = security_version + 1",
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "INSERT INTO organization_memberships (organization_id, user_id, role) "
            "VALUES (%s, %s, 'admin')",
            (organization_id, user_id),
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "DELETE FROM organization_memberships",
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "SELECT * FROM organizations",
        )

    migrated_cursor.execute(
        "SELECT role, is_active, fence_version FROM organization_memberships WHERE id = %s",
        (membership_id,),
    )
    assert migrated_cursor.fetchone() == ("worker", True, 2)


@pytest.mark.parametrize("capability", NO_FENCE_CAPABILITIES)
def test_other_runtime_roles_cannot_use_memberships(migrated_cursor, runtime_roles, capability):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role(capability)
    user_id = seed_account(migrated_cursor)
    organization_id = insert_organization(migrated_cursor, "Fence organization")
    insert_membership(migrated_cursor, organization_id, user_id, "worker")

    connection = connect_as_role()
    connection.autocommit = True

    with connection, connection.cursor() as cursor:
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "SELECT fence_version FROM organization_memberships",
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "UPDATE organization_memberships SET fence_version = fence_version + 1",
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "SELECT * FROM organizations",
        )

    migrated_cursor.execute("SELECT fence_version FROM organization_memberships")
    assert migrated_cursor.fetchall() == [(1,)]


@pytest.mark.parametrize("capability", FENCE_CAPABILITIES)
def test_check_detects_extra_membership_grant_on_fence_role(
    migrated_cursor, runtime_roles, capability
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role(capability)

    migrated_cursor.execute(
        sql.SQL("GRANT UPDATE (role) ON organization_memberships TO {}").format(
            sql.Identifier(role)
        )
    )

    with pytest.raises(
        RuntimeError, match="excessive privilege: UPDATE on organization_memberships.role"
    ):
        postgres_permissions.check_runtime_permissions(migrated_cursor, role, capability)


# AUTH ROLE


def test_auth_role_can_run_its_statements(migrated_cursor, runtime_roles):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")
    user_id = seed_account(migrated_cursor)
    digest = token_bytes(32)

    connection = connect_as_role()
    connection.autocommit = True

    with connection, connection.cursor() as cursor:
        assert insert_session(cursor, user_id, digest, 1, "aal2", FUTURE) > 0
        assert select_session(cursor, digest)["user_id"] == user_id
        assert select_password_credential(cursor, user_id)["verifier_format"] == "legacy"

        token_digest = token_bytes(32)
        cursor.execute(
            "INSERT INTO one_time_tokens (user_id, purpose, token_digest, expires_at) "
            "VALUES (%s, 'activation', %s, %s)",
            (user_id, token_digest, FUTURE),
        )
        assert consume_one_time_token(cursor, "activation", token_digest) == user_id


def test_auth_role_cannot_touch_external_identities(migrated_cursor, runtime_roles):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")
    user_id = seed_account(migrated_cursor)

    connection = connect_as_role()
    connection.autocommit = True

    with connection, connection.cursor() as cursor:
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "SELECT * FROM external_identities",
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "DELETE FROM external_identities",
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "UPDATE external_identities SET state = 'disabled'",
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "INSERT INTO external_identities (user_id, issuer, subject, verified_at) "
            "VALUES (%s, 'https://issuer.test.example', 'new', %s)",
            (user_id, FUTURE),
        )

    migrated_cursor.execute("SELECT COUNT(*) FROM external_identities")
    assert migrated_cursor.fetchone()[0] == 1


def test_auth_role_cannot_read_user_profile_columns(migrated_cursor, runtime_roles):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")
    seed_account(migrated_cursor)

    connection = connect_as_role()
    connection.autocommit = True

    with connection, connection.cursor() as cursor:
        assert_postgres_error(cursor, psycopg.errors.InsufficientPrivilege, "SELECT email FROM users")
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege, "SELECT display_name FROM users"
        )
        assert_postgres_error(cursor, psycopg.errors.InsufficientPrivilege, "CREATE TABLE extra (id INT)")
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege, "ALTER TABLE sessions ADD COLUMN x INT"
        )


# IDENTITY ROLE


def test_identity_role_can_run_its_statements(migrated_cursor, runtime_roles):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("identity")
    user_id = seed_account(migrated_cursor)

    connection = connect_as_role()
    connection.autocommit = True

    insert_external_identity(
        migrated_cursor, user_id, "https://issuer.test.example", "identity-role", PAST
    )

    with connection, connection.cursor() as cursor:
        assert select_external_identity(
            cursor, "https://issuer.test.example", "identity-role"
        )["user_id"] == user_id

        # SEC-V1-01: identity is read only. It cannot link, re-enable or
        # remove a binding, and it cannot touch the admin guard.
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "INSERT INTO external_identities (user_id, issuer, subject, verified_at) "
            "VALUES (%s, 'https://attacker.test.example', 'attacker', %s)",
            (user_id, PAST),
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "UPDATE external_identities SET state = 'linked'",
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "DELETE FROM external_identities",
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "UPDATE admin_guard SET guard_version = guard_version + 1",
        )

        # v018: identity may read the generation but not append one. Only
        # the auth capability advances it.
        with pytest.raises(AuthStatementError) as error:
            advance_auth_generation(cursor, user_id, 1)

        assert error.value.sqlstate == psycopg.errors.InsufficientPrivilege.sqlstate


def test_identity_role_cannot_read_credentials_sessions_or_tokens(migrated_cursor, runtime_roles):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("identity")
    seed_account(migrated_cursor)

    connection = connect_as_role()
    connection.autocommit = True

    with connection, connection.cursor() as cursor:
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege, "SELECT verifier FROM password_credentials"
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege, "SELECT token_digest FROM sessions"
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege, "SELECT token_digest FROM one_time_tokens"
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege, "DELETE FROM sessions"
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege, "SELECT email FROM users"
        )


# AUTH MAINTENANCE ROLE


def test_auth_maintenance_role_removes_expired_rows(migrated_cursor, runtime_roles):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth_maintenance")
    user_id = insert_user(migrated_cursor)
    # A session needs a generation row of its user (migration 21)
    insert_account_auth_state(migrated_cursor, user_id)
    migrated_cursor.execute(
        "INSERT INTO sessions (user_id, token_digest, auth_generation, assurance_level, "
        "created_at, expires_at) VALUES (%s, %s, 1, 'aal1', %s, %s)",
        (user_id, token_bytes(32), EARLIER, PAST),
    )

    connection = connect_as_role()
    connection.autocommit = True

    with connection, connection.cursor() as cursor:
        deleted = delete_expired_auth_records(cursor, 100)
        cursor.execute("SELECT id, expires_at FROM sessions")
        remaining = cursor.fetchall()

    assert deleted == {"sessions": 1, "one_time_tokens": 0}
    assert remaining == []


def test_auth_maintenance_role_cannot_read_digests_or_write(migrated_cursor, runtime_roles):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth_maintenance")
    user_id = seed_account(migrated_cursor)

    connection = connect_as_role()
    connection.autocommit = True

    with connection, connection.cursor() as cursor:
        # Only id and expires_at are readable
        cursor.execute("SELECT id, expires_at FROM sessions")
        assert len(cursor.fetchall()) == 1

        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege, "SELECT token_digest FROM sessions"
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege, "SELECT user_id FROM sessions"
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege, "SELECT token_digest FROM one_time_tokens"
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "UPDATE sessions SET expires_at = CURRENT_TIMESTAMP",
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "INSERT INTO sessions (user_id, token_digest, auth_generation, assurance_level, "
            "expires_at) VALUES (%s, %s, 1, 'aal1', %s)",
            (user_id, token_bytes(32), FUTURE),
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege,
            "SELECT verifier FROM password_credentials",
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege, "SELECT email FROM users"
        )

    migrated_cursor.execute("SELECT COUNT(*) FROM sessions")
    assert migrated_cursor.fetchone()[0] == 1


# MFA ROLE (no table access before SEC-24)


@pytest.mark.parametrize("table", AUTH_TABLES)
def test_mfa_role_has_no_access_to_any_auth_table(migrated_cursor, runtime_roles, table):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("mfa")
    seed_account(migrated_cursor)

    connection = connect_as_role()
    connection.autocommit = True

    with connection, connection.cursor() as cursor:
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege, "SELECT * FROM " + table
        )
        assert_postgres_error(
            cursor, psycopg.errors.InsufficientPrivilege, "DELETE FROM " + table
        )


def test_mfa_role_cannot_read_user_profile(migrated_cursor, runtime_roles):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("mfa")

    connection = connect_as_role()
    connection.autocommit = True

    with connection, connection.cursor() as cursor:
        assert_postgres_error(cursor, psycopg.errors.InsufficientPrivilege, "SELECT id FROM users")
