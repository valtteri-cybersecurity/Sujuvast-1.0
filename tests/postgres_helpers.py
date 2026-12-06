import threading
import time

import psycopg
import pytest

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


def insert_user(cursor, email="test.user@example.com", role="worker", is_active=True):
    # A test user of a temporary test database. Users have no password
    # hash since v017: the password verifier lives in password_credentials.
    cursor.execute(
        "INSERT INTO users (email, display_name, role, is_active) "
        "VALUES (%s, 'Test User', %s, %s) RETURNING id",
        (email, role, is_active),
    )
    return cursor.fetchone()[0]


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
