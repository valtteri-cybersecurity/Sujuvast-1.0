import threading
import time
from datetime import datetime, timedelta, timezone
from secrets import token_bytes, token_hex

import psycopg
import pytest
from psycopg import sql

from carelog.database import postgres_permissions
from carelog.services.authorization import DevelopmentPrincipal, OrganizationAccess
from tests.database_safety import DatabaseConnectionBlocked


def table_exists(cursor, table):
    cursor.execute(
        """
        SELECT 1
        FROM pg_tables
        WHERE schemaname = current_schema()
          AND tablename = %s
        """,
        (table,),
    )
    return cursor.fetchone() is not None


def get_columns(cursor, table):
    cursor.execute(
        """
        SELECT column_name, data_type, is_nullable, column_default
        FROM information_schema.columns
        WHERE table_schema = current_schema() AND table_name = %s
        ORDER BY ordinal_position
        """,
        (table,),
    )
    return cursor.fetchall()


def assert_postgres_error(cursor, error_class, sql, values=()):
    with pytest.raises(error_class):
        cursor.execute(sql, values)


def utc_now():
    # The time of the test machine as the tables store it: UTC, no zone.
    return datetime.now(timezone.utc).replace(tzinfo=None)


def has_account_lifecycle(cursor):
    # Schemas before v023 have no lifecycle state and no account fence.
    cursor.execute(
        """
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'users'
          AND column_name = 'lifecycle_state'
        """
    )
    return cursor.fetchone() is not None


def insert_user(cursor, email="test.user@example.com", role="worker", is_active=True):
    # A test user of a temporary test database. Users have no password
    # hash since v017: the password verifier lives in password_credentials.
    if not has_account_lifecycle(cursor):
        cursor.execute(
            "INSERT INTO users (email, display_name, role, is_active) "
            "VALUES (%s, 'Test User', %s, %s) RETURNING id",
            (email, role, is_active),
        )
        return cursor.fetchone()[0]

    # Since v023 the active flag and the lifecycle state must agree, and
    # every identity has its account fence row (a missing row makes every
    # security change fail closed). An inactive test user is a deactivated
    # one.
    lifecycle_state = "deactivated"
    if is_active:
        lifecycle_state = "active"

    cursor.execute(
        "INSERT INTO users (email, display_name, role, is_active, lifecycle_state) "
        "VALUES (%s, 'Test User', %s, %s, %s) RETURNING id",
        (email, role, is_active, lifecycle_state),
    )
    user_id = cursor.fetchone()[0]
    cursor.execute("INSERT INTO account_fences (user_id) VALUES (%s)", (user_id,))
    return user_id


def deactivate_user_row(cursor, user_id):
    # Deactivates an account of a test database as the owner. Since v023 both
    # columns change together (the CHECK constraint ties is_active to the
    # lifecycle state). Before v023 only the flag exists.
    if has_account_lifecycle(cursor):
        cursor.execute(
            "UPDATE users SET is_active = FALSE, lifecycle_state = 'deactivated' "
            "WHERE id = %s",
            (user_id,),
        )
    else:
        cursor.execute("UPDATE users SET is_active = FALSE WHERE id = %s", (user_id,))


def insert_pending_identity(cursor, email="pending.user@example.com"):
    # A pending identity as the redemption of an invitation creates it: the
    # account, its fence and generation 1. It has no credential yet.
    cursor.execute(
        "INSERT INTO users (email, display_name, role, is_active, lifecycle_state) "
        "VALUES (%s, 'Pending User', 'worker', FALSE, 'pending') RETURNING id",
        (email,),
    )
    user_id = cursor.fetchone()[0]
    cursor.execute("INSERT INTO account_fences (user_id) VALUES (%s)", (user_id,))
    cursor.execute("INSERT INTO account_auth_state (user_id) VALUES (%s)", (user_id,))
    return user_id


def insert_recovery_digest_key_row(cursor, material_version=1):
    # The row of the recovery digest key table that a runtime digester refers
    # to. A set of recovery codes is stored only while the material version of
    # the digester is the highest one of this table, so a test that stores a
    # set needs this row (the digester of the tests has version 1). The
    # wrapped key is a placeholder: no test unwraps it. Returns the row id.
    cursor.execute(
        "INSERT INTO recovery_digest_keys (material_version, provider_id, kek_id, "
        "kek_version, dek_id, wrapped_key, operator_reference) "
        "VALUES (%s, 'test-kms', 'recovery-test-kek', 1, %s, %s, 'test-fixture') "
        "RETURNING id",
        (material_version, bytes(16), b"placeholder-wrapped-key"),
    )
    return cursor.fetchone()[0]


def insert_argon2_credential(cursor, user_id):
    # A password credential with an argon2id verifier (a test value, not a
    # real hash). Returns (credential id, version).
    cursor.execute(
        "INSERT INTO password_credentials (user_id, verifier, verifier_format) "
        "VALUES (%s, '$argon2id$test-only-verifier', 'argon2id') "
        "RETURNING id, version",
        (user_id,),
    )
    row = cursor.fetchone()
    return row[0], row[1]


def insert_active_authenticator(cursor, user_id):
    # An activated authenticator with placeholder envelope bytes: no test of
    # the lifecycle opens a seed. Returns the authenticator id.
    created_at = utc_now()
    cursor.execute(
        "INSERT INTO mfa_authenticators (user_id, kind, aad_version, dek_id, "
        "provider_id, kek_id, kek_version, wrapped_key, payload, created_at, "
        "enrollment_expires_at) VALUES (%s, 'totp', 1, %s, 'test', 'test', 1, "
        "%s, %s, %s, %s) RETURNING id",
        (
            user_id,
            b"\x02" * 16,
            b"\x03" * 8,
            b"\x04" * 8,
            created_at,
            created_at + timedelta(days=1),
        ),
    )
    authenticator_id = cursor.fetchone()[0]
    cursor.execute(
        "INSERT INTO mfa_authenticator_activations (authenticator_id, user_id, "
        "sequence) SELECT %s, %s, COALESCE(MAX(sequence), 0) + 1 "
        "FROM mfa_authenticator_activations WHERE user_id = %s",
        (authenticator_id, user_id, user_id),
    )
    return authenticator_id


def insert_active_identity(cursor, email="active.identity@example.com", with_authenticator=True):
    # An active identity with everything the account lifecycle needs: the
    # account and its fence, generation 1, a password credential and, by
    # default, an activated authenticator. Returns a dict with the ids.
    user_id = insert_user(cursor, email)
    cursor.execute("INSERT INTO account_auth_state (user_id) VALUES (%s)", (user_id,))
    credential_id, credential_version = insert_argon2_credential(cursor, user_id)
    authenticator_id = None
    if with_authenticator:
        authenticator_id = insert_active_authenticator(cursor, user_id)
    return {
        "user_id": user_id,
        "credential_id": credential_id,
        "credential_version": credential_version,
        "authenticator_id": authenticator_id,
    }


def insert_invitation(
    cursor,
    kind="member",
    organization_id=None,
    email="invited.user@example.com",
    role="worker",
    invited_by_user_id=None,
    operator_reference=None,
    lifetime=timedelta(hours=72),
    token_digest=None,
):
    # An invitation row as the owner of the test database. A member
    # invitation needs an organization, a role and the inviting user; a
    # bootstrap or standalone invitation needs only an operator reference.
    # token_digest is random unless the test gives the digest of a token.
    # Returns (invitation id, token digest).
    if token_digest is None:
        token_digest = token_bytes(32)
    issued_at = utc_now()

    if kind == "member":
        cursor.execute(
            "INSERT INTO invitations (kind, organization_id, email, email_key, "
            "role, invited_by_user_id, token_digest, issued_at, expires_at) "
            "VALUES ('member', %s, %s, lower(%s), %s, %s, %s, %s, %s) RETURNING id",
            (
                organization_id,
                email,
                email,
                role,
                invited_by_user_id,
                token_digest,
                issued_at,
                issued_at + lifetime,
            ),
        )
    else:
        cursor.execute(
            "INSERT INTO invitations (kind, email, email_key, operator_reference, "
            "token_digest, issued_at, expires_at) "
            "VALUES (%s, %s, lower(%s), %s, %s, %s, %s) RETURNING id",
            (
                kind,
                email,
                email,
                operator_reference,
                token_digest,
                issued_at,
                issued_at + lifetime,
            ),
        )

    return cursor.fetchone()[0], token_digest


# The owner role of the definer functions of v024 (design 20.6). In an
# installation the administrator creates carelog_activation_definer; the tests
# create a disposable NOLOGIN role with a random name, because roles belong
# to the whole test server.


def create_definer_role(admin_connection, cursor, owner):
    # Creates the role, makes the owner of the tables (the migration account
    # of the test database) a member WITH INHERIT TRUE, SET TRUE, gives it the
    # functions and DEFINER_PRIVILEGES and checks the result. admin_connection
    # is an autocommit connection to the test server, cursor the owner cursor
    # of the test database. Returns the role name.
    role = f"carelog_test_actdefiner_{token_hex(6)}"
    admin_connection.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(role)))
    admin_connection.execute(
        sql.SQL("GRANT {} TO {} WITH INHERIT TRUE, SET TRUE").format(
            sql.Identifier(role), sql.Identifier(owner)
        )
    )
    postgres_permissions.grant_definer_permissions(cursor, role, owner)
    postgres_permissions.check_definer_permissions(cursor, role, owner)
    return role


def set_token_logging_settings(admin_connection, role):
    # The role settings that an administrator gives the activation account,
    # so the server never logs the raw token parameter (design 20.7). Set
    # before the role connects: a role setting applies to new sessions.
    for name in postgres_permissions.TOKEN_LOGGING_SETTINGS:
        admin_connection.execute(
            sql.SQL("ALTER ROLE {} SET {} = 0").format(
                sql.Identifier(role), sql.Identifier(name)
            )
        )


def drop_definer_role(admin_connection, cursor, role, owner):
    # Gives the functions back to the owner of the tables and removes the
    # role. The privileges of the runtime roles must be gone first.
    cursor.execute(
        sql.SQL("REASSIGN OWNED BY {} TO {}").format(
            sql.Identifier(role), sql.Identifier(owner)
        )
    )
    cursor.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
    admin_connection.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))


TEST_ORGANIZATION_NAME = "Test organization"


class UserIdMap(dict):
    # The ids of the standard test users: a normal dict with the four keys
    # admin, worker, other_worker and inactive. It also knows the id of the
    # test organization and makes the access value of a user for a service
    # call.

    def __init__(self, users, organization_id):
        super().__init__(users)
        self.organization_id = organization_id

    def access(self, name):
        return make_access(self[name], self.organization_id)


def insert_test_users(cursor):
    # The standard test users. Use the returned ids; never assume them.
    # Run with the test user that owns the tables: the application account
    # cannot add users.
    #
    # Also creates the test organization (get_test_organization_id) and an
    # active membership in it for every user, with the role of the user.
    users = {
        "admin": insert_user(cursor, "admin.test@example.com", "admin"),
        "worker": insert_user(cursor, "worker.test@example.com", "worker"),
        "other_worker": insert_user(cursor, "other.worker.test@example.com", "worker"),
        "inactive": insert_user(cursor, "inactive.test@example.com", "worker", False),
    }

    organization_id = insert_organization(cursor, TEST_ORGANIZATION_NAME)
    insert_membership(cursor, organization_id, users["admin"], "admin")
    insert_membership(cursor, organization_id, users["worker"], "worker")
    insert_membership(cursor, organization_id, users["other_worker"], "worker")
    insert_membership(cursor, organization_id, users["inactive"], "worker")

    return UserIdMap(users, organization_id)


def insert_organization(cursor, name, industry="home_assistance"):
    cursor.execute(
        "INSERT INTO organizations (name, industry) VALUES (%s, %s) RETURNING id",
        (name, industry),
    )
    return cursor.fetchone()[0]


def insert_membership(cursor, organization_id, user_id, role="worker", is_active=True):
    cursor.execute(
        "INSERT INTO organization_memberships "
        "(organization_id, user_id, role, is_active) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (organization_id, user_id, role, is_active),
    )
    return cursor.fetchone()[0]


def get_test_organization_id(cursor):
    # The organization that insert_test_users() created: the first one.
    cursor.execute("SELECT id FROM organizations ORDER BY id LIMIT 1")
    row = cursor.fetchone()
    if row is None:
        raise AssertionError("The test organization does not exist")
    return row[0]


def make_access(user_id, organization_id):
    # The access value that every service call needs. The development
    # principal is allowed because the tests run in development mode.
    return OrganizationAccess(DevelopmentPrincipal(user_id), organization_id)


def has_organization_column(cursor, table):
    # Old schemas (before v022) have no organization_id column.
    cursor.execute(
        """
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = %s
          AND column_name = 'organization_id'
        """,
        (table,),
    )
    return cursor.fetchone() is not None


def resolve_organization_id(cursor, table, organization_id):
    # Without an explicit organization the test organization is used, but
    # only on a schema that has the column.
    if organization_id is not None:
        return organization_id
    if not has_organization_column(cursor, table):
        return None
    return get_test_organization_id(cursor)


# Without user_id the rows below are added as in the schema before v014,
# which has no user columns. With user_id the same user is the creator
# and, for a visit, also the worker. On a schema with organizations (v022)
# the row belongs to organization_id, or to the test organization.


def insert_client(cursor, user_id=None, organization_id=None):
    organization_id = resolve_organization_id(cursor, "clients", organization_id)

    if organization_id is not None:
        cursor.execute(
            "INSERT INTO clients (first_name, last_name, created_by_user_id, organization_id) "
            "VALUES ('Test', 'Client', %s, %s) RETURNING id",
            (user_id, organization_id),
        )
    elif user_id is None:
        cursor.execute(
            "INSERT INTO clients (first_name, last_name) "
            "VALUES ('Test', 'Client') RETURNING id"
        )
    else:
        cursor.execute(
            "INSERT INTO clients (first_name, last_name, created_by_user_id) "
            "VALUES ('Test', 'Client', %s) RETURNING id",
            (user_id,),
        )

    return cursor.fetchone()[0]


def insert_service(cursor, user_id=None, organization_id=None):
    organization_id = resolve_organization_id(cursor, "services", organization_id)

    if organization_id is not None:
        cursor.execute(
            "INSERT INTO services (name, created_by_user_id, organization_id) "
            "VALUES ('Test service', %s, %s) RETURNING id",
            (user_id, organization_id),
        )
    elif user_id is None:
        cursor.execute("INSERT INTO services (name) VALUES ('Test service') RETURNING id")
    else:
        cursor.execute(
            "INSERT INTO services (name, created_by_user_id) "
            "VALUES ('Test service', %s) RETURNING id",
            (user_id,),
        )

    return cursor.fetchone()[0]


def insert_visit(cursor, user_id=None, organization_id=None):
    organization_id = resolve_organization_id(cursor, "visits", organization_id)
    client_id = insert_client(cursor, user_id, organization_id)
    service_id = insert_service(cursor, user_id, organization_id)

    if organization_id is not None:
        cursor.execute(
            "INSERT INTO visits "
            "(client_id, service_id, user_id, created_by_user_id, organization_id) "
            "VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (client_id, service_id, user_id, user_id, organization_id),
        )
    elif user_id is None:
        cursor.execute(
            "INSERT INTO visits (client_id, service_id) VALUES (%s, %s) RETURNING id",
            (client_id, service_id),
        )
    else:
        cursor.execute(
            "INSERT INTO visits (client_id, service_id, user_id, created_by_user_id) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (client_id, service_id, user_id, user_id),
        )

    return cursor.fetchone()[0]


def set_actor(cursor, user_id):
    # Gives the editor of the next change of a note's content, as the
    # application does since v014. Must be run inside a transaction:
    # the value disappears when the transaction ends.
    cursor.execute(
        "SELECT set_config('carelog.actor_user_id', %s, true)",
        (str(user_id),),
    )


def fake_authorize(cursor, access):
    # Replaces authorize_read() and authorize_write() of a service in tests
    # whose fake cursor cannot run SQL. It mimics the answer: the actor with
    # the organization of the access. The real checks are tested in
    # test_organization_authorization.py.
    return {
        "id": access.user_id,
        "role": "worker",
        "is_active": True,
        "organization_id": access.organization_id,
        "membership_id": 1,
    }


def patch_authorization(monkeypatch, module_path):
    # Replaces both authorization functions in the given service module.
    monkeypatch.setattr(module_path + ".authorize_read", fake_authorize)
    monkeypatch.setattr(module_path + ".authorize_write", fake_authorize)


def start_in_thread(function, *args, **kwargs):
    # Runs the service call in its own thread. done is set when the call
    # has returned or raised, and outcome holds the result or the error.
    outcome = {}
    done = threading.Event()

    def run():
        try:
            outcome["result"] = function(*args, **kwargs)
        except Exception as error:
            outcome["error"] = error
        except DatabaseConnectionBlocked as error:
            # Not an Exception, so it is caught separately to show the
            # real cause in the test.
            outcome["error"] = error
        finally:
            done.set()

    thread = threading.Thread(target=run)
    thread.start()

    return thread, done, outcome


def wait_until_waiting_for_lock(cursor, timeout_seconds=10):
    # Waits until a session of this test database waits for a row lock.
    # The time limit stops the test instead of hanging.
    deadline = time.monotonic() + timeout_seconds

    while time.monotonic() < deadline:
        cursor.execute(
            """
            SELECT COUNT(*)
            FROM pg_stat_activity
            WHERE datname = current_database()
              AND wait_event_type = 'Lock'
            """
        )

        if cursor.fetchone()[0] > 0:
            return

        time.sleep(0.02)

    pytest.fail("The service call did not wait for the row lock")
