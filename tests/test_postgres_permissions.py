import ast
import inspect
from datetime import date
from decimal import Decimal
from pathlib import Path
from secrets import token_hex

import psycopg
import pytest
from psycopg import sql

from carelog.database import postgres_migrate, postgres_permissions
from carelog.database import profile_grant_permissions_candidate
from carelog.services.authorization import authorize_read, authorize_write
from carelog.services.clients import add_client, archive_client, update_client
from carelog.services.expenses import add_expense, update_expense
from carelog.services.services import add_service, update_service
from carelog.services.trips import add_trip, delete_trip, update_trip
from carelog.services.user_validation import get_active_user
from carelog.services.visit_notes import (
    add_visit_note,
    get_visit_note_history,
    update_visit_note,
)
from carelog.services.visit_trips import save_visit_trip
from carelog.services.visits import (
    add_planned_visit,
    cancel_visit,
    change_visit_worker,
    complete_visit,
)
from tests.postgres_helpers import (
    assert_postgres_error,
    insert_test_users,
    insert_visit,
    set_actor,
    get_test_organization_id,
)


# The newest migration version
ALL_VERSIONS = set(range(1, 30))


# The service modules that are run with the application account
SERVICE_MODULES = (
    "carelog.services.clients",
    "carelog.services.expenses",
    "carelog.services.services",
    "carelog.services.trips",
    "carelog.services.visit_notes",
    "carelog.services.visit_trips",
    "carelog.services.visits",
)


# Default privileges on new tables and sequences, as found in an earlier
# local installation: carelog_app=arwd for tables and U for sequences.
SCHEMA_DEFAULT_PRIVILEGES = [
    "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public "
    "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {}",
    "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public "
    "GRANT USAGE ON SEQUENCES TO {}",
]

GLOBAL_DEFAULT_PRIVILEGES = [
    "ALTER DEFAULT PRIVILEGES FOR ROLE {} "
    "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {}",
    "ALTER DEFAULT PRIVILEGES FOR ROLE {} "
    "GRANT USAGE ON SEQUENCES TO {}",
]


def get_table_owner(cursor):
    # The test user creates the tables here, as carelog_migrator does in
    # a real installation.
    cursor.execute("SELECT current_user")
    return cursor.fetchone()[0]


@pytest.fixture
def app_database(migrated_cursor, connect_to_test_postgres):
    # A temporary login account in the role of carelog_app, in a test
    # database with the full current schema. Accounts are shared by the
    # whole server, so the name is random and the account is removed
    # after the test. Use only a disposable test server.
    postgres_cursor = migrated_cursor
    app_user = f"carelog_test_app_{token_hex(8)}"
    app_password = token_hex(16)

    postgres_cursor.execute("SELECT current_database()")
    database = postgres_cursor.fetchone()[0]

    # Only a temporary test database is ever used
    assert database.startswith("carelog_test_")

    admin_connection = connect_to_test_postgres(autocommit=True)

    with admin_connection:
        admin_connection.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                sql.Identifier(app_user),
                sql.Literal(app_password),
            )
        )

        try:
            def connect_as_app():
                return connect_to_test_postgres(
                    database=database,
                    user=app_user,
                    password=app_password,
                )

            yield postgres_cursor, app_user, connect_as_app

        finally:
            # The privileges must be removed before the account can be dropped
            user = sql.Identifier(app_user)
            owner = sql.Identifier(get_table_owner(postgres_cursor))
            postgres_cursor.execute(
                sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {}").format(user)
            )
            postgres_cursor.execute(
                sql.SQL("REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {}").format(user)
            )

            default_privileges = [
                "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public "
                "REVOKE ALL ON TABLES FROM {}",
                "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public "
                "REVOKE ALL ON SEQUENCES FROM {}",
                "ALTER DEFAULT PRIVILEGES FOR ROLE {} REVOKE ALL ON TABLES FROM {}",
                "ALTER DEFAULT PRIVILEGES FOR ROLE {} REVOKE ALL ON SEQUENCES FROM {}",
            ]

            for query in default_privileges:
                postgres_cursor.execute(sql.SQL(query).format(owner, user))
            postgres_cursor.execute(
                sql.SQL("REVOKE ALL ON SCHEMA public FROM {}").format(user)
            )
            admin_connection.execute(
                sql.SQL("DROP ROLE IF EXISTS {}").format(user)
            )


@pytest.fixture
def app_users(app_database):
    # Test users of the temporary test database. The application account
    # cannot add users, so the owner of the tables adds them.
    cursor, app_user, connect_as_app = app_database

    return insert_test_users(cursor)


def test_grant_app_permissions_passes_check(app_database):
    cursor, app_user, connect_as_app = app_database

    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    postgres_permissions.check_app_permissions(cursor, app_user)

    # The table privileges are exactly the listed ones
    for table in postgres_permissions.APP_TABLE_PRIVILEGES:
        for privilege in postgres_permissions.TABLE_PRIVILEGES:
            cursor.execute(
                "SELECT has_table_privilege(%s, %s, %s)",
                (app_user, table, privilege)
            )
            expected = privilege in postgres_permissions.APP_TABLE_PRIVILEGES[table]

            assert cursor.fetchone()[0] == expected


def test_app_table_privileges_match_application_needs(app_database):
    cursor, app_user, connect_as_app = app_database

    # Written here on purpose, not copied from APP_TABLE_PRIVILEGES, so
    # that a privilege added back by mistake makes this test fail. Only
    # trips and visit_trip_legs need DELETE.
    expected_privileges = {
        "clients": ["SELECT", "INSERT", "UPDATE"],
        "services": ["SELECT", "INSERT", "UPDATE"],
        "trips": ["SELECT", "INSERT", "UPDATE", "DELETE"],
        "visits": ["SELECT", "INSERT", "UPDATE"],
        "visit_notes": ["SELECT", "INSERT", "UPDATE"],
        "expenses": ["SELECT", "INSERT", "UPDATE"],
        "visit_trip_legs": ["SELECT", "INSERT", "DELETE"],
        "visit_note_history": ["SELECT"],
        "users": [],
        "schema_migrations": [],
    }

    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    for table, privileges in expected_privileges.items():
        for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE"):
            cursor.execute(
                "SELECT has_table_privilege(%s, %s, %s)",
                (app_user, table, privilege)
            )

            assert cursor.fetchone()[0] == (privilege in privileges), (table, privilege)


def test_grant_app_permissions_removes_old_delete_privileges(app_database):
    cursor, app_user, connect_as_app = app_database
    user = sql.Identifier(app_user)

    # An earlier installation gave DELETE on these tables
    cursor.execute(sql.SQL("GRANT DELETE ON visit_notes, expenses TO {}").format(user))

    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    postgres_permissions.check_app_permissions(cursor, app_user)

    for table in ("visit_notes", "expenses"):
        cursor.execute("SELECT has_table_privilege(%s, %s, 'DELETE')", (app_user, table))
        assert cursor.fetchone()[0] is False

    # trips and visit_trip_legs keep the DELETE they need
    for table in ("trips", "visit_trip_legs"):
        cursor.execute("SELECT has_table_privilege(%s, %s, 'DELETE')", (app_user, table))
        assert cursor.fetchone()[0] is True


def test_app_account_cannot_delete_notes_or_expenses(app_database, app_users):
    cursor, app_user, connect_as_app = app_database
    worker_id = app_users["worker"]
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    connection = connect_as_app()

    # autocommit: a failed statement does not stop the next ones
    connection.autocommit = True

    with connection, connection.cursor() as app_cursor:
        visit_id = insert_visit(app_cursor, worker_id)

        # SELECT, INSERT and UPDATE still work
        app_cursor.execute(
            "INSERT INTO visit_notes (organization_id, visit_id, content, created_by_user_id) "
            "VALUES (%s, %s, 'Muistiinpano', %s) RETURNING id",
            (get_test_organization_id(app_cursor), visit_id, worker_id)
        )
        note_id = app_cursor.fetchone()[0]

        with connection.transaction():
            set_actor(app_cursor, worker_id)
            app_cursor.execute(
                "UPDATE visit_notes SET content = 'Muutettu' WHERE id = %s", (note_id,)
            )

        app_cursor.execute("SELECT content FROM visit_notes WHERE id = %s", (note_id,))
        assert app_cursor.fetchone()[0] == "Muutettu"

        app_cursor.execute(
            "INSERT INTO expenses (organization_id, visit_id, expense_date, amount, category, "
            "user_id, created_by_user_id) "
            "VALUES (%s, %s, '2026-11-20', 12.50, 'customer', %s, %s) RETURNING id",
            (get_test_organization_id(app_cursor), visit_id, worker_id, worker_id)
        )
        expense_id = app_cursor.fetchone()[0]
        app_cursor.execute("UPDATE expenses SET amount = 13.00 WHERE id = %s", (expense_id,))
        app_cursor.execute("SELECT amount FROM expenses WHERE id = %s", (expense_id,))
        assert str(app_cursor.fetchone()[0]) == "13.00"

        # DELETE is denied
        assert_postgres_error(
            app_cursor, psycopg.errors.InsufficientPrivilege,
            "DELETE FROM visit_notes WHERE id = %s", (note_id,),
        )
        assert_postgres_error(
            app_cursor, psycopg.errors.InsufficientPrivilege,
            "DELETE FROM expenses WHERE id = %s", (expense_id,),
        )

    cursor.execute("SELECT COUNT(*) FROM visit_notes")
    assert cursor.fetchone()[0] == 1
    cursor.execute("SELECT COUNT(*) FROM expenses")
    assert cursor.fetchone()[0] == 1


def test_app_account_cannot_change_note_history(app_database, app_users):
    cursor, app_user, connect_as_app = app_database
    worker_id = app_users["worker"]
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    connection = connect_as_app()

    # autocommit: a failed statement does not stop the next ones
    connection.autocommit = True

    with connection, connection.cursor() as app_cursor:
        visit_id = insert_visit(app_cursor, worker_id)
        app_cursor.execute(
            "INSERT INTO visit_notes (organization_id, visit_id, content, created_by_user_id) "
            "VALUES (%s, %s, 'Muistiinpano', %s) RETURNING id",
            (get_test_organization_id(app_cursor), visit_id, worker_id)
        )
        note_id = app_cursor.fetchone()[0]

        # Editing the note writes one history row through the trigger,
        # with the editor that the application gave.
        with connection.transaction():
            set_actor(app_cursor, worker_id)
            app_cursor.execute(
                "UPDATE visit_notes SET content = 'Muutettu' WHERE id = %s", (note_id,)
            )

        app_cursor.execute(
            "SELECT old_content, new_content, edited_by_user_id "
            "FROM visit_note_history WHERE note_id = %s",
            (note_id,)
        )
        assert app_cursor.fetchall() == [("Muistiinpano", "Muutettu", worker_id)]

        # The application cannot write the history, run the trigger
        # function itself, or remove the trigger.
        forbidden_sql = [
            (
                "INSERT INTO visit_note_history "
                "(note_id, old_content, new_content, edited_by_user_id) "
                "VALUES (%s, 'Väärä', 'Väärä', %s)",
                (note_id, worker_id),
            ),
            ("UPDATE visit_note_history SET new_content = 'Väärä'", ()),
            ("DELETE FROM visit_note_history", ()),
            ("TRUNCATE visit_note_history", ()),
            ("SELECT save_visit_note_history()", ()),
            ("DROP TRIGGER trg_visit_notes_history ON visit_notes", ()),
            ("ALTER TABLE visit_notes DISABLE TRIGGER trg_visit_notes_history", ()),
            ("ALTER FUNCTION save_visit_note_history() SECURITY INVOKER", ()),
        ]

        for statement, values in forbidden_sql:
            assert_postgres_error(
                app_cursor, psycopg.errors.InsufficientPrivilege, statement, values
            )

    cursor.execute("SELECT old_content, new_content FROM visit_note_history")
    assert cursor.fetchall() == [("Muistiinpano", "Muutettu")]


@pytest.mark.parametrize(
    "function_name",
    ["save_visit_note_history", "prevent_created_by_change"],
)
def test_other_owner_of_trigger_function_is_rejected(app_database, function_name):
    cursor, app_user, connect_as_app = app_database
    owner = sql.Identifier(get_table_owner(cursor))
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    # An account other than the table owner must not own a trigger
    # function: the owner could replace it, for example with a function
    # that lets created_by_user_id change.
    cursor.execute(
        sql.SQL("ALTER FUNCTION {}() OWNER TO {}").format(
            sql.Identifier(function_name),
            sql.Identifier(app_user),
        )
    )

    try:
        with pytest.raises(RuntimeError, match="Invalid function owner"):
            postgres_migrate.validate_schema(cursor, ALL_VERSIONS)

        with pytest.raises(RuntimeError, match="owns database objects"):
            postgres_permissions.check_app_permissions(cursor, app_user)

    finally:
        # The account can be dropped only when it owns nothing
        cursor.execute(
            sql.SQL("ALTER FUNCTION {}() OWNER TO {}").format(
                sql.Identifier(function_name),
                owner,
            )
        )

    postgres_migrate.validate_schema(cursor, ALL_VERSIONS)
    postgres_permissions.check_app_permissions(cursor, app_user)


def test_grant_app_permissions_removes_old_privileges(app_database):
    cursor, app_user, connect_as_app = app_database
    user = sql.Identifier(app_user)

    cursor.execute(sql.SQL("GRANT ALL ON clients, schema_migrations TO {}").format(user))
    cursor.execute(sql.SQL("GRANT SELECT ON users TO {}").format(user))

    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    postgres_permissions.check_app_permissions(cursor, app_user)


@pytest.mark.parametrize(
    ("grant_sql", "message"),
    [
        ("GRANT DELETE ON clients TO {}", "excessive privilege: DELETE on clients"),
        ("GRANT DELETE ON visit_notes TO {}", "excessive privilege: DELETE on visit_notes"),
        ("GRANT DELETE ON expenses TO {}", "excessive privilege: DELETE on expenses"),
        ("GRANT TRUNCATE ON visits TO {}", "excessive privilege: TRUNCATE on visits"),
        ("GRANT SELECT ON schema_migrations TO {}", "on schema_migrations"),
        # password_credentials is checked column by column since SEC-V1-04,
        # so a table-wide SELECT shows up as "can read every column"
        (
            "GRANT SELECT ON password_credentials TO {}",
            "can read every password_credentials column",
        ),
        ("GRANT UPDATE (id) ON visit_trip_legs TO {}", "UPDATE on visit_trip_legs"),
        (
            "GRANT INSERT ON visit_note_history TO {}",
            "excessive privilege: INSERT on visit_note_history",
        ),
        ("GRANT CREATE ON SCHEMA public TO {}", "can create database objects"),
    ],
)
def test_check_app_permissions_rejects_excessive_privileges(app_database, grant_sql, message):
    cursor, app_user, connect_as_app = app_database

    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    cursor.execute(sql.SQL(grant_sql).format(sql.Identifier(app_user)))

    with pytest.raises(RuntimeError, match=message):
        postgres_permissions.check_app_permissions(cursor, app_user)


@pytest.mark.parametrize(
    ("change_sql", "message"),
    [
        ("GRANT INSERT ON users TO {}", "excessive privilege: INSERT on users"),
        ("GRANT UPDATE ON users TO {}", "excessive privilege: UPDATE on users"),
        ("GRANT UPDATE (verifier) ON password_credentials TO {}", "on password_credentials"),
        ("GRANT INSERT ON sessions TO {}", "excessive privilege: INSERT on sessions"),
        # The application has no INSERT on users since SEC-V1-04 (the
        # activation capability creates accounts), so even a column grant is
        # reported as an excessive INSERT on the table
        ("GRANT INSERT (is_active) ON users TO {}", "excessive privilege: INSERT on users"),
        ("GRANT DELETE ON users TO {}", "excessive privilege: DELETE on users"),
        # SEC-V1-04: no account creation and no write of any column of users,
        # so even a single column grant is reported as an excessive UPDATE on
        # the table
        ("GRANT INSERT (email) ON users TO {}", "excessive privilege: INSERT on users"),
        ("GRANT UPDATE (created_at) ON users TO {}", "excessive privilege: UPDATE on users"),
        ("GRANT UPDATE (email) ON users TO {}", "excessive privilege: UPDATE on users"),
        ("GRANT UPDATE (display_name) ON users TO {}", "excessive privilege: UPDATE on users"),
        (
            "GRANT UPDATE (lifecycle_state) ON users TO {}",
            "excessive privilege: UPDATE on users",
        ),
        # Intentional contract change: the application can no longer change
        # the active flag or the legacy role of an account
        ("GRANT UPDATE (is_active) ON users TO {}", "excessive privilege: UPDATE on users"),
        ("GRANT UPDATE (role) ON users TO {}", "excessive privilege: UPDATE on users"),
        ("REVOKE SELECT (display_name) ON users FROM {}", "cannot read users.display_name"),
        # Organizations and memberships (SEC-V1-02)
        ("GRANT DELETE ON organization_memberships TO {}", "excessive privilege: DELETE"),
        (
            "GRANT UPDATE (user_id) ON organization_memberships TO {}",
            "excessive privilege: UPDATE on organization_memberships.user_id",
        ),
        (
            "GRANT UPDATE (organization_id) ON organization_memberships TO {}",
            "excessive privilege: UPDATE on organization_memberships.organization_id",
        ),
        (
            "GRANT UPDATE (name) ON organizations TO {}",
            "excessive privilege: UPDATE on organizations.name",
        ),
        ("GRANT DELETE ON organizations TO {}", "excessive privilege: DELETE"),
        (
            "REVOKE UPDATE (fence_version) ON organization_memberships FROM {}",
            "missing privilege: UPDATE on organization_memberships.fence_version",
        ),
        (
            "REVOKE SELECT (is_active) ON organizations FROM {}",
            "cannot read organizations.is_active",
        ),
        (
            "GRANT SELECT (token_digest) ON sessions TO {}",
            "can read sessions.token_digest",
        ),
        (
            "GRANT SELECT (revoked_at) ON session_revocations TO {}",
            "can read session_revocations.revoked_at",
        ),
        # A system column is checked like any other column (F-R04, R03D-R3)
        (
            "GRANT SELECT (xmin) ON users TO {}",
            "can read users.xmin",
        ),
        (
            "GRANT SELECT (ctid) ON organization_memberships TO {}",
            "can read organization_memberships.ctid",
        ),
        (
            "GRANT REFERENCES (xmin) ON users TO {}",
            "excessive privilege: REFERENCES on users.xmin",
        ),
        (
            "GRANT SELECT (xmin) ON schema_migrations TO {}",
            "excessive privilege: SELECT on schema_migrations.xmin",
        ),
        (
            "GRANT REFERENCES (ctid) ON clients TO {}",
            "excessive privilege: REFERENCES on clients.ctid",
        ),
        (
            "GRANT UPDATE (auth_generation) ON sessions TO {}",
            "excessive privilege: UPDATE on sessions",
        ),
    ],
)
def test_check_app_permissions_rejects_wrong_user_privileges(app_database, change_sql, message):
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    cursor.execute(sql.SQL(change_sql).format(sql.Identifier(app_user)))

    with pytest.raises(RuntimeError, match=message):
        postgres_permissions.check_app_permissions(cursor, app_user)


def test_check_app_permissions_rejects_a_definer_function_that_public_can_execute(
    app_database,
):
    # F-R04 (R03D-R3): a SECURITY DEFINER function outside the definer schema
    # gets EXECUTE for PUBLIC by default, so every account could run it with
    # the rights of its owner
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    cursor.execute("""
        CREATE FUNCTION public.unreviewed_definer() RETURNS integer
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog
        AS 'SELECT 1'
    """)

    with pytest.raises(
        RuntimeError,
        match="EXECUTE on security definer function public.unreviewed_definer",
    ):
        postgres_permissions.check_app_permissions(cursor, app_user)

    # Revoked from PUBLIC, as the trigger functions of the note history are,
    # the function is not executable and the check passes
    cursor.execute("REVOKE ALL ON FUNCTION public.unreviewed_definer() FROM PUBLIC")
    postgres_permissions.check_app_permissions(cursor, app_user)


def test_app_account_cannot_write_any_column_of_users(app_database, app_users):
    # Since SEC-V1-04 the application account cannot create an account, cannot
    # change the email or the display name of one (an account is created by an
    # invitation and its activation, and the shared identity fields are not
    # editable by an organization admin), and cannot change is_active or role
    # either: ending a membership no longer deactivates the identity, an
    # account is activated and deactivated only by the activation and operator
    # capabilities, and the role that counts is the role of a membership. The
    # application has no write privilege on users at all.
    cursor, app_user, connect_as_app = app_database
    worker_id = app_users["worker"]
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    connection = connect_as_app()
    connection.autocommit = True

    with connection, connection.cursor() as app_cursor:
        # No account can be created, with any column list. The password
        # verifiers are in password_credentials, which the application cannot
        # write either.
        forbidden_insert_sql = [
            (
                "INSERT INTO users (email, display_name, role) "
                "VALUES ('new.worker.test@example.com', 'New Worker', 'worker')",
                (),
            ),
            (
                "INSERT INTO users (email, display_name, role, is_active) "
                "VALUES ('off.test@example.com', 'Off', 'worker', FALSE)",
                (),
            ),
            (
                "INSERT INTO users (email, display_name, role, is_active, lifecycle_state) "
                "VALUES ('active.test@example.com', 'Active', 'worker', TRUE, 'active')",
                (),
            ),
            (
                "INSERT INTO users (id, email, display_name) "
                "VALUES (999, 'id.test@example.com', 'Id')",
                (),
            ),
            (
                "INSERT INTO users (email, display_name, created_at) "
                "VALUES ('time.test@example.com', 'Time', CURRENT_TIMESTAMP)",
                (),
            ),
            (
                "INSERT INTO password_credentials (user_id, verifier, verifier_format) "
                "VALUES (%s, 'test-only-hash-1', 'legacy')",
                (worker_id,),
            ),
        ]

        # No column of users is writable: not the identity fields, not the
        # active flag, the lifecycle state or the legacy role (both the
        # privilege and a constraint would refuse the flag alone, but the
        # privilege is checked first), not the id and not the times.
        forbidden_update_sql = [
            ("UPDATE users SET role = 'admin' WHERE id = %s", (worker_id,)),
            ("UPDATE users SET is_active = FALSE WHERE id = %s", (worker_id,)),
            ("UPDATE users SET email = 'changed@example.com' WHERE id = %s", (worker_id,)),
            ("UPDATE users SET display_name = 'Changed Name' WHERE id = %s", (worker_id,)),
            ("UPDATE users SET lifecycle_state = 'deactivated' WHERE id = %s", (worker_id,)),
            ("UPDATE password_credentials SET verifier = 'x' WHERE user_id = %s", (worker_id,)),
            ("UPDATE users SET id = 999 WHERE id = %s", (worker_id,)),
            ("UPDATE users SET created_at = CURRENT_TIMESTAMP WHERE id = %s", (worker_id,)),
            ("UPDATE users SET updated_at = CURRENT_TIMESTAMP WHERE id = %s", (worker_id,)),
            ("DELETE FROM users WHERE id = %s", (worker_id,)),
            ("TRUNCATE users", ()),
        ]

        for statement, values in forbidden_insert_sql + forbidden_update_sql:
            assert_postgres_error(
                app_cursor, psycopg.errors.InsufficientPrivilege, statement, values
            )

    cursor.execute(
        "SELECT email, display_name, role, is_active, lifecycle_state FROM users "
        "WHERE id = %s",
        (worker_id,),
    )

    assert cursor.fetchone() == (
        "worker.test@example.com", "Test User", "worker", True, "active"
    )

    # The rejected statements created no account and no credential
    cursor.execute("SELECT COUNT(*) FROM users")
    assert cursor.fetchone()[0] == 4

    cursor.execute("SELECT COUNT(*) FROM password_credentials WHERE user_id = %s", (worker_id,))

    assert cursor.fetchone()[0] == 0


@pytest.mark.parametrize("view_kind", ["VIEW", "MATERIALIZED VIEW"])
@pytest.mark.parametrize("grant_to_public", [False, True], ids=["direct", "public"])
def test_check_app_permissions_rejects_view_grants(app_database, view_kind, grant_to_public):
    cursor, app_user, _ = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    cursor.execute(f"CREATE {view_kind} public.test_view AS SELECT 1 AS value")

    postgres_permissions.check_app_permissions(cursor, app_user)

    grantee = sql.Identifier(app_user)
    if grant_to_public:
        grantee = sql.SQL("PUBLIC")
    cursor.execute(sql.SQL("GRANT SELECT ON public.test_view TO {}").format(grantee))

    with pytest.raises(RuntimeError, match=r"excessive privilege: SELECT on view public\.test_view"):
        postgres_permissions.check_app_permissions(cursor, app_user)


def test_check_app_permissions_rejects_public_view_column_grant_in_other_schema(app_database):
    cursor, app_user, _ = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    cursor.execute('CREATE SCHEMA "Test Views"')
    cursor.execute('CREATE VIEW "Test Views".test_view AS SELECT 1 AS value')
    cursor.execute('GRANT USAGE ON SCHEMA "Test Views" TO PUBLIC')
    cursor.execute('GRANT SELECT (value) ON "Test Views".test_view TO PUBLIC')

    with pytest.raises(RuntimeError, match=r"excessive privilege: SELECT on view Test Views\.test_view"):
        postgres_permissions.check_app_permissions(cursor, app_user)


def test_check_app_permissions_rejects_inherited_view_grant(app_database):
    cursor, app_user, _ = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    reader = sql.Identifier(f"{app_user}_reader")
    with cursor.connection.transaction(force_rollback=True):
        cursor.execute(sql.SQL("CREATE ROLE {}").format(reader))
        cursor.execute("CREATE VIEW public.test_view AS SELECT 1 AS value")
        cursor.execute(sql.SQL("GRANT SELECT ON public.test_view TO {}").format(reader))
        cursor.execute(sql.SQL("GRANT {} TO {}").format(reader, sql.Identifier(app_user)))
        cursor.execute(
            "SELECT has_table_privilege(%s, 'public.test_view', 'SELECT')", (app_user,)
        )
        assert cursor.fetchone() == (True,)

        with pytest.raises(RuntimeError, match="is a member of another role"):
            postgres_permissions.check_app_permissions(cursor, app_user)


@pytest.mark.parametrize(
    ("default_sql", "message"),
    [
        (SCHEMA_DEFAULT_PRIVILEGES[0], "on new tables of .* in a schema"),
        (SCHEMA_DEFAULT_PRIVILEGES[1], "USAGE on new sequences of .* in a schema"),
        (GLOBAL_DEFAULT_PRIVILEGES[0], "on new tables of .* in all schemas"),
        (GLOBAL_DEFAULT_PRIVILEGES[1], "USAGE on new sequences of .* in all schemas"),
    ],
)
def test_check_app_permissions_rejects_default_privileges(app_database, default_sql, message):
    cursor, app_user, connect_as_app = app_database
    owner = sql.Identifier(get_table_owner(cursor))

    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    cursor.execute(sql.SQL(default_sql).format(owner, sql.Identifier(app_user)))

    with pytest.raises(RuntimeError, match=message):
        postgres_permissions.check_app_permissions(cursor, app_user)


@pytest.mark.parametrize(
    "default_sql_list",
    [SCHEMA_DEFAULT_PRIVILEGES, GLOBAL_DEFAULT_PRIVILEGES],
    ids=["schema", "global"],
)
def test_grant_app_permissions_removes_default_privileges(app_database, default_sql_list):
    cursor, app_user, connect_as_app = app_database
    owner_user = get_table_owner(cursor)
    user = sql.Identifier(app_user)

    for default_sql in default_sql_list:
        cursor.execute(sql.SQL(default_sql).format(sql.Identifier(owner_user), user))

    # Running the fix twice gives the same result
    postgres_permissions.grant_app_permissions(cursor, app_user, owner_user)
    postgres_permissions.grant_app_permissions(cursor, app_user, owner_user)
    postgres_permissions.check_app_permissions(cursor, app_user)

    # Tables and sequences created after the fix give no privileges
    cursor.execute("CREATE TABLE extra_table (id INT)")
    cursor.execute("CREATE SEQUENCE extra_sequence")

    for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
        cursor.execute(
            "SELECT has_table_privilege(%s, 'extra_table', %s)",
            (app_user, privilege)
        )
        assert cursor.fetchone()[0] is False

    for privilege in ("USAGE", "SELECT", "UPDATE"):
        cursor.execute(
            "SELECT has_sequence_privilege(%s, 'extra_sequence', %s)",
            (app_user, privilege)
        )
        assert cursor.fetchone()[0] is False

    # The new table and sequence do not break the check either
    postgres_permissions.check_app_permissions(cursor, app_user)


@pytest.mark.parametrize(
    ("public_sql", "message"),
    [
        (
            "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public "
            "GRANT SELECT ON TABLES TO PUBLIC",
            "PUBLIC has default privilege SELECT on new tables of .* in a schema",
        ),
        (
            "ALTER DEFAULT PRIVILEGES FOR ROLE {} GRANT SELECT ON TABLES TO PUBLIC",
            "PUBLIC has default privilege SELECT on new tables of .* in all schemas",
        ),
        (
            "ALTER DEFAULT PRIVILEGES FOR ROLE {} GRANT USAGE ON SEQUENCES TO PUBLIC",
            "PUBLIC has default privilege USAGE on new sequences",
        ),
        (
            "GRANT SELECT ON password_credentials TO PUBLIC",
            "can read every password_credentials column",
        ),
    ],
)
def test_check_app_permissions_rejects_public_privileges(app_database, public_sql, message):
    cursor, app_user, connect_as_app = app_database
    owner_user = get_table_owner(cursor)

    cursor.execute(sql.SQL(public_sql).format(sql.Identifier(owner_user)))

    # The fix does not change PUBLIC privileges. The check stops the
    # installation, so that an administrator removes them.
    postgres_permissions.grant_app_permissions(cursor, app_user, owner_user)

    with pytest.raises(RuntimeError, match=message):
        postgres_permissions.check_app_permissions(cursor, app_user)


def test_check_app_permissions_rejects_missing_account(app_database):
    cursor, app_user, connect_as_app = app_database

    with pytest.raises(RuntimeError, match="Application account is missing"):
        postgres_permissions.check_app_permissions(cursor, "carelog_test_no_such_account")


# The authentication tables (SEC-13). The application account has no
# access to most of them: credentials, sessions and tokens belong to the
# runtime accounts of test_auth_runtime_roles.py. Only four columns of
# sessions and one of session_revocations are readable (SEC-V1-02, see
# test_app_account_reads_only_granted_session_columns).
AUTH_TABLES = (
    "account_auth_state",
    "password_credentials",
    "external_identities",
    "sessions",
    "one_time_tokens",
    "admin_guard",
)


# account_auth_state is not listed: since v018 the application account has
# SELECT and INSERT on two of its columns (see test_auth_integrity.py).
# sessions is not listed: since v022 the application account can read four
# of its columns (see the test below).
NO_APP_ACCESS_AUTH_TABLES = (
    "password_credentials",
    "external_identities",
    "one_time_tokens",
    "admin_guard",
)

PROFILE_GRANT_TABLES = (
    "organization_profile_guards",
    "organization_profile_grants",
    "organization_profile_revocations",
)


def test_profile_grant_tables_and_identity_sequence_default_deny(app_database):
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    connection = connect_as_app()
    connection.autocommit = True

    with connection, connection.cursor() as app_cursor:
        for table in PROFILE_GRANT_TABLES:
            assert_postgres_error(
                app_cursor,
                psycopg.errors.InsufficientPrivilege,
                "SELECT * FROM " + table,
            )
        assert_postgres_error(
            app_cursor,
            psycopg.errors.InsufficientPrivilege,
            "SELECT nextval('organization_profile_grants_id_seq')",
        )


def test_profile_grant_candidate_excludes_alias_storage():
    assert profile_grant_permissions_candidate.TABLES == (
        "organization_profile_guards",
        "organization_profile_grants",
        "organization_profile_revocations",
    )
    assert "alias_lookup_keys" not in profile_grant_permissions_candidate.RUNTIME_PRIVILEGES
    assert "alias_lookup_keys" not in profile_grant_permissions_candidate.OPERATOR_PRIVILEGES
    assert "alias_lookup_keys" not in postgres_permissions.PROFILE_GRANT_RUNTIME_PRIVILEGES


def test_profile_grant_candidate_is_not_active_runtime_capability():
    assert "profile_grant" not in postgres_permissions.RUNTIME_CAPABILITIES
    assert "profile_grant" not in postgres_permissions.RUNTIME_FUNCTIONS


def test_profile_guard_function_contract_is_security_definer():
    statement = profile_grant_permissions_candidate.build_guard_function()
    assert "SECURITY DEFINER" in statement
    assert "SET search_path = pg_catalog, pg_temp" in statement
    assert "FOR UPDATE" in statement


def test_profile_guard_function_contract_has_exact_identity():
    assert profile_grant_permissions_candidate.GUARD_FUNCTION == (
        "lock_organization_profile_guards",
        "bigint",
        "bigint",
    )
    assert profile_grant_permissions_candidate.GUARD_FUNCTION_SIGNATURE == (
        "carelog_definer.lock_organization_profile_guards(bigint)"
    )


class GuardFunctionCursor:
    def __init__(self, function_row, acl_rows):
        self.function_row = function_row
        self.acl_rows = acl_rows
        self.queries = []

    def execute(self, query, parameters):
        self.queries.append((query, parameters))

    def fetchone(self):
        return self.function_row

    def fetchall(self):
        return self.acl_rows


def guard_function_row(owner):
    return (
        "sql",
        "f",
        True,
        "v",
        True,
        "u",
        False,
        False,
        ["search_path=pg_catalog, pg_temp"],
        owner,
        profile_grant_permissions_candidate.GUARD[4],
    )


def test_profile_guard_validator_rejects_wrong_owner():
    cursor = GuardFunctionCursor(
        guard_function_row("wrong_owner"),
        [],
    )
    with pytest.raises(RuntimeError, match="Invalid Profile Grant guard function"):
        profile_grant_permissions_candidate.validate_guard_function(
            cursor, "runtime", "owner"
        )


def test_profile_guard_validator_rejects_modified_function():
    row = list(guard_function_row("owner"))
    row[2] = False
    cursor = GuardFunctionCursor(tuple(row), [])
    with pytest.raises(RuntimeError, match="Invalid Profile Grant guard function"):
        profile_grant_permissions_candidate.validate_guard_function(
            cursor, "runtime", "owner"
        )


def test_profile_guard_validator_rejects_changed_body():
    row = list(guard_function_row("owner"))
    row[10] = row[10] + " -- changed"
    cursor = GuardFunctionCursor(tuple(row), [])
    with pytest.raises(RuntimeError, match="Changed definer function body"):
        profile_grant_permissions_candidate.validate_guard_function(
            cursor, "runtime", "owner"
        )


def test_profile_guard_validator_rejects_unauthorized_execute_grant():
    acl_rows = [
        ("owner", "EXECUTE", False),
        ("runtime", "EXECUTE", False),
        ("operator", "EXECUTE", False),
    ]
    cursor = GuardFunctionCursor(guard_function_row("owner"), acl_rows)
    with pytest.raises(RuntimeError, match="Invalid Profile Grant guard function ACL"):
        profile_grant_permissions_candidate.validate_guard_function(
            cursor, "runtime", "owner"
        )


def test_profile_guard_validator_accepts_only_owner_execute():
    cursor = GuardFunctionCursor(
        guard_function_row("owner"),
        [("owner", "EXECUTE", False)],
    )
    profile_grant_permissions_candidate.validate_guard_function(
        cursor, "runtime", "owner"
    )


def test_profile_guard_validator_rejects_public_execute(migrated_cursor):
    cursor = migrated_cursor
    assert cursor.connection.info.dbname.startswith("carelog_test_")
    owner = postgres_migrate.get_table_owner_name(cursor)

    profile_grant_permissions_candidate.validate_guard_function(
        cursor, "inactive", owner
    )

    with cursor.connection.transaction(force_rollback=True):
        cursor.execute(
            "GRANT EXECUTE ON FUNCTION "
            "carelog_definer.lock_organization_profile_guards(bigint) "
            "TO PUBLIC"
        )

        with pytest.raises(
            RuntimeError,
            match="Invalid Profile Grant guard function ACL",
        ):
            profile_grant_permissions_candidate.validate_guard_function(
                cursor, "inactive", owner
            )

    profile_grant_permissions_candidate.validate_guard_function(
        cursor, "inactive", owner
    )


def test_profile_guard_installation_does_not_activate_runtime_access():
    class ApplyCursor:
        def __init__(self):
            self.statements = []

        def execute(self, statement):
            self.statements.append(statement)

    cursor = ApplyCursor()
    profile_grant_permissions_candidate.apply_guard_function(cursor)
    assert len(cursor.statements) == 2
    assert "CREATE FUNCTION" in cursor.statements[0]
    assert "REVOKE ALL" in cursor.statements[1]
    assert all("GRANT" not in statement for statement in cursor.statements)


def test_alias_permission_helper_uses_the_migrated_guard_without_recreating_it():
    from carelog.database import profile_alias_permissions_candidate

    source = inspect.getsource(profile_alias_permissions_candidate.apply)
    assert "validate_guard_function" in source
    assert "apply_guard_function" not in source
    assert "build_guard_function" not in source


def test_current_definer_checks_default_to_v029():
    assert inspect.signature(
        postgres_migrate.validate_definer_functions
    ).parameters["version"].default == postgres_migrate.PROFILE_GRANT_GUARD_VERSION
    assert inspect.signature(
        postgres_permissions.check_definer_permissions
    ).parameters["version"].default == postgres_migrate.PROFILE_GRANT_GUARD_VERSION
    assert inspect.signature(
        postgres_permissions.check_runtime_permissions
    ).parameters["definer_version"].default == postgres_migrate.PROFILE_GRANT_GUARD_VERSION


@pytest.mark.parametrize("table", NO_APP_ACCESS_AUTH_TABLES)
def test_app_account_has_no_access_to_auth_tables(app_database, table):
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    connection = connect_as_app()
    connection.autocommit = True

    with connection, connection.cursor() as app_cursor:
        assert_postgres_error(
            app_cursor, psycopg.errors.InsufficientPrivilege, "SELECT * FROM " + table
        )
        assert_postgres_error(
            app_cursor, psycopg.errors.InsufficientPrivilege, "DELETE FROM " + table
        )


def test_app_account_reads_only_granted_session_columns(app_database):
    # The organization check of every protected write reads the state of
    # the session (SEC-18). Nothing else of a session is readable, and the
    # application can never create, change or remove a session or a
    # revocation.
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    connection = connect_as_app()
    connection.autocommit = True

    with connection, connection.cursor() as app_cursor:
        app_cursor.execute("SELECT id, user_id, auth_generation, expires_at FROM sessions")
        assert app_cursor.fetchall() == []
        app_cursor.execute("SELECT session_id FROM session_revocations")
        assert app_cursor.fetchall() == []

        for statement in (
            "SELECT token_digest FROM sessions",
            "SELECT assurance_level FROM sessions",
            "SELECT created_at FROM sessions",
            "SELECT * FROM sessions",
            "SELECT revoked_at FROM session_revocations",
            "SELECT * FROM session_revocations",
            "INSERT INTO sessions (user_id, auth_generation) VALUES (1, 1)",
            "UPDATE sessions SET auth_generation = 2",
            "DELETE FROM sessions",
            "INSERT INTO session_revocations (session_id) VALUES (1)",
            "UPDATE session_revocations SET session_id = 2",
            "DELETE FROM session_revocations",
        ):
            assert_postgres_error(app_cursor, psycopg.errors.InsufficientPrivilege, statement)


@pytest.mark.parametrize("table", AUTH_TABLES)
def test_check_app_permissions_rejects_auth_table_grant(app_database, table):
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    cursor.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(
        sql.Identifier(table), sql.Identifier(app_user)
    ))

    # account_auth_state has column privileges since v018, so its message
    # differs from the other tables; the table name must be in every one.
    with pytest.raises(RuntimeError, match=table):
        postgres_permissions.check_app_permissions(cursor, app_user)


def test_app_account_cannot_change_schema(app_database):
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    forbidden_sql = [
        "CREATE TABLE extra (id INT)",
        "CREATE SCHEMA extra",
        "ALTER TABLE clients ADD COLUMN extra INT",
        "ALTER TABLE visits DROP CONSTRAINT chk_visits_status",
        "CREATE INDEX extra_index ON clients (city)",
        "DROP TRIGGER trg_clients_updated_at ON clients",
        "DROP TABLE expenses",
        "TRUNCATE visits",
        "DELETE FROM clients",
        "SELECT verifier FROM password_credentials",
        "INSERT INTO schema_migrations (version) VALUES (99)",
        "DELETE FROM schema_migrations",
        # The users table has only column privileges, and only SELECT since
        # SEC-V1-04. The verifiers of v017 are in a table the application
        # cannot read or write.
        "INSERT INTO password_credentials (user_id, verifier, verifier_format) "
        "VALUES (1, 'test-only-hash-1', 'legacy')",
        # Not even role and is_active can be changed
        "UPDATE users SET role = 'admin'",
        "UPDATE users SET is_active = FALSE",
        "UPDATE password_credentials SET verifier = 'x'",
        "UPDATE users SET id = 99",
        "UPDATE users SET created_at = CURRENT_TIMESTAMP",
        "DELETE FROM users",
        # Row locks need UPDATE on some column, so the application cannot
        # lock a user row (it writes the account fence instead). The locked
        # verifier stays unreadable.
        "SELECT verifier FROM password_credentials FOR SHARE",
        "SELECT id FROM users FOR NO KEY UPDATE",
        # The created_by protection of v014 cannot be turned off
        "DROP TRIGGER trg_visits_created_by ON visits",
        "ALTER TABLE clients DISABLE TRIGGER trg_clients_created_by",
        "ALTER FUNCTION prevent_created_by_change() SECURITY DEFINER",
        "CREATE OR REPLACE FUNCTION prevent_created_by_change() RETURNS trigger "
        "LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END; $$",
        "SET session_replication_role = replica",
    ]

    connection = connect_as_app()

    # autocommit: a failed statement does not stop the next ones
    connection.autocommit = True

    with connection, connection.cursor() as app_cursor:
        for statement in forbidden_sql:
            assert_postgres_error(app_cursor, psycopg.errors.InsufficientPrivilege, statement)

    postgres_migrate.validate_schema(cursor, ALL_VERSIONS)


def test_app_account_can_use_user_columns(app_database, app_users):
    cursor, app_user, connect_as_app = app_database
    worker_id = app_users["worker"]
    admin_id = app_users["admin"]
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    connection = connect_as_app()
    connection.autocommit = True

    # The existing privileges are enough for the user columns of v014: a
    # foreign key to users is checked with the rights of the table owner.
    # The admin adds a visit, and the worker it belongs to changes it.
    with connection, connection.cursor() as app_cursor:
        visit_id = insert_visit(app_cursor, admin_id)
        app_cursor.execute(
            "UPDATE visits SET user_id = %s, updated_by_user_id = %s WHERE id = %s",
            (worker_id, worker_id, visit_id)
        )

        # The application can read who the users are
        app_cursor.execute("SELECT role FROM users WHERE id = %s", (admin_id,))

        assert app_cursor.fetchone()[0] == "admin"

    cursor.execute(
        "SELECT user_id, created_by_user_id, updated_by_user_id FROM visits WHERE id = %s",
        (visit_id,)
    )

    assert cursor.fetchone() == (worker_id, admin_id, worker_id)


def test_app_account_can_check_user(app_database, app_users):
    cursor, app_user, connect_as_app = app_database
    worker_id = app_users["worker"]
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    connection = connect_as_app()
    connection.autocommit = True

    with connection, connection.cursor() as app_cursor:
        # The application cannot read password verifiers, so the check works
        # without them.
        assert_postgres_error(
            app_cursor, psycopg.errors.InsufficientPrivilege,
            "SELECT verifier FROM password_credentials",
        )

        user = get_active_user(app_cursor, worker_id)

        assert user == {"id": worker_id, "role": "worker", "is_active": True}

        with pytest.raises(PermissionError):
            get_active_user(app_cursor, app_users["inactive"])

        # The organization check reads the membership, the organization and
        # the session columns with the same account, and writes the fence
        actor = authorize_write(app_cursor, app_users.access("worker"))

        assert actor["id"] == worker_id
        assert actor["role"] == "worker"
        assert actor["organization_id"] == app_users.organization_id

        with pytest.raises(PermissionError):
            authorize_read(app_cursor, app_users.access("inactive"))


def test_app_account_can_run_services(app_database, app_users, monkeypatch):
    cursor, app_user, connect_as_app = app_database
    worker_id = app_users["worker"]
    admin_id = app_users["admin"]
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    for module in SERVICE_MODULES:
        monkeypatch.setattr(f"{module}.get_postgres_connection", connect_as_app)

    # The services use every granted privilege, including SELECT ... FOR
    # UPDATE, which needs UPDATE, and identity columns without sequence
    # privileges.
    # The user check of the services reads users with the application
    # account, and the creator and the latest editor are saved.
    client_id = add_client(app_users.access("admin"), "Hilma", "Testi")
    assert update_client(app_users.access("admin"), client_id, {"city": "Tampere"})

    service_id = add_service(app_users.access("admin"), "Kauppa-asiointi", default_hourly_rate=Decimal("30.00"))
    assert update_service(app_users.access("worker"), service_id, {"description": "Kaupassa käynti"})

    trip_id = add_trip(app_users.access("worker"), client_id, "Koti", "Kauppa", Decimal("3.20"))
    assert update_trip(app_users.access("admin"), trip_id, {"distance_km": Decimal("3.50")})
    assert delete_trip(app_users.access("worker"), trip_id)

    # The admin plans a visit for the worker, who completes it
    visit_id = add_planned_visit(
        app_users.access("admin"), client_id, service_id, planned_date=date(2026, 11, 20), user_id=worker_id
    )
    # The worker writes a note to their visit, the admin corrects it
    note_id = add_visit_note(app_users.access("worker"), visit_id, "Muistiinpano")
    assert update_visit_note(app_users.access("admin"), note_id, "Muutettu muistiinpano")

    # The trigger saved the history although the application account
    # may only read the history table.
    history = get_visit_note_history(app_users.access("worker"), note_id)
    assert len(history) == 1
    assert history[0]["new_content"] == "Muutettu muistiinpano"
    assert history[0]["edited_by_user_id"] == admin_id

    legs = [{"start_location": "Koti", "destination": "Kauppa", "distance_km": Decimal("3.20")}]
    assert save_visit_trip(app_users.access("worker"), visit_id, legs)
    assert complete_visit(
        app_users.access("worker"), visit_id, completed_date=date(2026, 11, 20), duration_minutes=60
    )

    # The worker adds an expense to their visit, the admin corrects it
    expense_id = add_expense(
        app_users.access("worker"), date(2026, 11, 20), Decimal("12.50"), "customer", visit_id=visit_id
    )
    assert update_expense(app_users.access("admin"), expense_id, {"amount": Decimal("13.00")})

    cursor.execute(
        "SELECT user_id, created_by_user_id, updated_by_user_id FROM expenses WHERE id = %s",
        (expense_id,)
    )
    assert cursor.fetchone() == (worker_id, worker_id, admin_id)

    other_visit_id = add_planned_visit(
        app_users.access("worker"), client_id, service_id, planned_date=date(2026, 11, 26)
    )
    assert change_visit_worker(app_users.access("admin"), other_visit_id, admin_id)
    assert cancel_visit(app_users.access("admin"), other_visit_id)

    # Worker, creator and latest editor of both visits
    cursor.execute(
        "SELECT user_id, created_by_user_id, updated_by_user_id FROM visits ORDER BY id"
    )
    assert cursor.fetchall() == [
        (worker_id, admin_id, worker_id),
        (admin_id, worker_id, admin_id),
    ]

    assert archive_client(app_users.access("admin"), client_id)

    cursor.execute(
        "SELECT created_by_user_id, updated_by_user_id FROM clients WHERE id = %s",
        (client_id,)
    )
    assert cursor.fetchone() == (admin_id, admin_id)

    cursor.execute(
        "SELECT created_by_user_id, updated_by_user_id FROM services WHERE id = %s",
        (service_id,)
    )
    assert cursor.fetchone() == (admin_id, worker_id)

    # The application can read the user list, but not the password hashes
    connection = connect_as_app()

    with connection, connection.cursor() as app_cursor:
        app_cursor.execute("SELECT id, email, display_name, role, is_active FROM users")
        assert len(app_cursor.fetchall()) == 4


def test_apply_app_permissions(app_database, connect_to_test_postgres, monkeypatch):
    cursor, app_user, connect_as_app = app_database

    cursor.execute("SELECT current_database()")
    database = cursor.fetchone()[0]

    owner_user = get_table_owner(cursor)

    # A real installation uses carelog_migrator. Here the test user owns
    # the tables, so it takes the place of the migration account.
    assert postgres_permissions.MIGRATION_USER == "carelog_migrator"
    monkeypatch.setattr(postgres_permissions, "MIGRATION_USER", owner_user)

    def get_test_connection(database=None, user=None, password=None):
        assert user == owner_user
        assert password == "test-only"
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr(postgres_permissions, "get_postgres_connection", get_test_connection)

    # A default privilege that the fix must remove in the same transaction
    cursor.execute(
        sql.SQL(GLOBAL_DEFAULT_PRIVILEGES[0]).format(
            sql.Identifier(owner_user),
            sql.Identifier(app_user),
        )
    )

    with pytest.raises(ValueError):
        postgres_permissions.apply_app_permissions(app_user, database, password="")

    postgres_permissions.apply_app_permissions(app_user, database, password="test-only")

    # The privileges were saved, so a new connection sees them
    postgres_permissions.check_app_permissions(cursor, app_user)


# THE OWNER ROLE OF THE DEFINER FUNCTIONS (v024, SEC-V1-04 section 20)


@pytest.fixture
def definer_roles(migrated_cursor, connect_to_test_postgres):
    # Disposable roles for the definer checks. make_role creates a role with
    # the given attributes and, if given, the membership of the table owner
    # with the given options. Every role is removed after the test.
    owner = get_table_owner(migrated_cursor)
    admin_connection = connect_to_test_postgres(autocommit=True)
    created = []

    def make_role(attributes="NOLOGIN", membership="WITH INHERIT TRUE, SET TRUE"):
        role = f"carelog_test_definer_{token_hex(6)}"
        # The attributes and membership options are constants of the tests
        admin_connection.execute(
            sql.SQL("CREATE ROLE {} " + attributes).format(sql.Identifier(role))
        )
        created.append(role)

        if membership is not None:
            admin_connection.execute(
                sql.SQL("GRANT {} TO {} " + membership).format(
                    sql.Identifier(role), sql.Identifier(owner)
                )
            )

        return role

    yield migrated_cursor, owner, admin_connection, make_role

    for role in created:
        migrated_cursor.execute(
            sql.SQL("REASSIGN OWNED BY {} TO {}").format(
                sql.Identifier(role), sql.Identifier(owner)
            )
        )
        migrated_cursor.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
        admin_connection.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))

    admin_connection.close()


def same_owner(name):
    # The owner list of function_owners when name owns every definer function
    owners = []
    for function in postgres_permissions.DEFINER_FUNCTIONS:
        owners.append(name)
    return owners


def function_owners(cursor):
    owners = []
    for name, argument_types in postgres_permissions.DEFINER_FUNCTIONS:
        owners.append(
            postgres_permissions.get_definer_function_owner(cursor, name, argument_types)
        )
    return owners


def test_a_valid_definer_role_owns_the_functions_and_exactly_its_privileges(definer_roles):
    cursor, owner, admin_connection, make_role = definer_roles
    role = make_role()

    postgres_permissions.grant_definer_permissions(cursor, role, owner)
    postgres_permissions.check_definer_permissions(cursor, role, owner)

    assert function_owners(cursor) == same_owner(role)
    # SEC-V1-04C: only the random role of this test is accepted as the owner
    postgres_migrate.validate_definer_functions(cursor, definer_role=role)

    # An excessive table privilege of the definer role is found
    cursor.execute(sql.SQL("GRANT DELETE ON users TO {}").format(sql.Identifier(role)))

    with pytest.raises(RuntimeError):
        postgres_permissions.check_definer_permissions(cursor, role, owner)


@pytest.mark.parametrize(
    "attributes, membership, message",
    [
        ("LOGIN", "WITH INHERIT TRUE, SET TRUE", "can log in"),
        ("NOLOGIN CREATEROLE", "WITH INHERIT TRUE, SET TRUE", "excessive role attributes"),
        ("NOLOGIN", "WITH ADMIN TRUE, INHERIT TRUE, SET TRUE", "without ADMIN"),
        ("NOLOGIN", "WITH INHERIT TRUE, SET FALSE", "without ADMIN"),
        ("NOLOGIN", "WITH INHERIT FALSE, SET TRUE", "without ADMIN"),
        ("NOLOGIN", None, "exactly one member"),
    ],
)
def test_a_definer_role_of_the_wrong_shape_is_refused_before_any_change(
    definer_roles, attributes, membership, message
):
    cursor, owner, admin_connection, make_role = definer_roles
    role = make_role(attributes, membership)

    with pytest.raises(RuntimeError) as error:
        postgres_permissions.grant_definer_permissions(cursor, role, owner)

    assert message in str(error.value)
    # The functions stay inert: owned by the table owner
    assert function_owners(cursor) == same_owner(owner)


def test_a_definer_role_with_another_member_is_refused(definer_roles):
    cursor, owner, admin_connection, make_role = definer_roles
    role = make_role()
    other = make_role("NOLOGIN", None)
    admin_connection.execute(
        sql.SQL("GRANT {} TO {}").format(sql.Identifier(role), sql.Identifier(other))
    )

    with pytest.raises(RuntimeError) as error:
        postgres_permissions.grant_definer_permissions(cursor, role, owner)

    assert "exactly one member" in str(error.value)


def test_a_definer_role_that_is_a_member_of_another_role_is_refused(definer_roles):
    cursor, owner, admin_connection, make_role = definer_roles
    role = make_role()
    other = make_role("NOLOGIN", None)
    admin_connection.execute(
        sql.SQL("GRANT {} TO {}").format(sql.Identifier(other), sql.Identifier(role))
    )

    with pytest.raises(RuntimeError) as error:
        postgres_permissions.grant_definer_permissions(cursor, role, owner)

    assert "member of another role" in str(error.value)


def test_the_owner_or_the_migration_account_is_never_the_definer_role(definer_roles):
    cursor, owner, admin_connection, make_role = definer_roles

    with pytest.raises(ValueError):
        postgres_permissions.grant_definer_permissions(cursor, owner, owner)

    with pytest.raises(ValueError):
        postgres_permissions.grant_definer_permissions(
            cursor, postgres_permissions.MIGRATION_USER, owner
        )


def test_a_missing_definer_role_is_refused(definer_roles):
    cursor, owner, admin_connection, make_role = definer_roles

    with pytest.raises(RuntimeError) as error:
        postgres_permissions.grant_definer_permissions(
            cursor, f"carelog_test_missing_{token_hex(6)}", owner
        )

    assert "Definer role is missing" in str(error.value)


def test_apply_definer_permissions(definer_roles, connect_to_test_postgres, monkeypatch):
    cursor, owner, admin_connection, make_role = definer_roles
    role = make_role()

    cursor.execute("SELECT current_database()")
    database = cursor.fetchone()[0]

    # A real installation uses carelog_migrator. Here the test user owns the
    # tables, so it takes the place of the migration account.
    monkeypatch.setattr(postgres_permissions, "MIGRATION_USER", owner)

    def get_test_connection(database=None, user=None, password=None):
        assert user == owner
        assert password == "test-only"
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr(postgres_permissions, "get_postgres_connection", get_test_connection)

    with pytest.raises(ValueError):
        postgres_permissions.apply_definer_permissions(role, database, password="")

    postgres_permissions.apply_definer_permissions(role, database, password="test-only")

    # Saved: a new connection sees the owner and the privileges
    postgres_permissions.check_definer_permissions(cursor, role, owner)
    assert function_owners(cursor) == same_owner(role)


# THE ROLE SETTINGS THAT KEEP A RAW TOKEN OUT OF THE SERVER LOG


@pytest.mark.parametrize(
    "statements, accepted",
    [
        ((), False),
        (("ALTER ROLE {} SET log_parameter_max_length = 0",), False),
        (("ALTER ROLE {} SET log_parameter_max_length_on_error = 0",), False),
        (
            (
                "ALTER ROLE {} SET log_parameter_max_length = 0",
                "ALTER ROLE {} SET log_parameter_max_length_on_error = 0",
            ),
            True,
        ),
        (
            (
                "ALTER ROLE {} SET log_parameter_max_length = -1",
                "ALTER ROLE {} SET log_parameter_max_length_on_error = 0",
            ),
            False,
        ),
        (
            # A setting of the role in this database wins over the setting
            # of the role in every database
            (
                "ALTER ROLE {} SET log_parameter_max_length = 0",
                "ALTER ROLE {} SET log_parameter_max_length_on_error = 0",
                "ALTER ROLE {} IN DATABASE {} SET log_parameter_max_length = 64",
            ),
            False,
        ),
        (
            (
                "ALTER ROLE {} IN DATABASE {} SET log_parameter_max_length = 0",
                "ALTER ROLE {} IN DATABASE {} SET log_parameter_max_length_on_error = 0",
            ),
            True,
        ),
        (
            # SEC-V1-04D-R3: any other persistent entry is refused, also next
            # to the two approved ones (F-04D-4: debug_print_plan)
            (
                "ALTER ROLE {} SET log_parameter_max_length = 0",
                "ALTER ROLE {} SET log_parameter_max_length_on_error = 0",
                "ALTER ROLE {} SET debug_print_plan = on",
            ),
            False,
        ),
        (
            (
                "ALTER ROLE {} SET log_parameter_max_length = 0",
                "ALTER ROLE {} SET log_parameter_max_length_on_error = 0",
                "ALTER ROLE {} SET work_mem = '64MB'",
            ),
            False,
        ),
        (
            (
                "ALTER ROLE {} SET log_parameter_max_length = 0",
                "ALTER ROLE {} SET log_parameter_max_length_on_error = 0",
                "ALTER ROLE {} IN DATABASE {} SET search_path = public",
            ),
            False,
        ),
        (
            (
                "ALTER ROLE {} SET log_parameter_max_length = 0",
                "ALTER ROLE {} SET log_parameter_max_length_on_error = 0",
                "ALTER ROLE {} SET my.setting = 'x'",
            ),
            False,
        ),
    ],
)
def test_the_token_logging_settings_must_be_zero_for_the_role(
    definer_roles, statements, accepted
):
    cursor, owner, admin_connection, make_role = definer_roles
    role = make_role("NOLOGIN", None)
    cursor.execute("SELECT current_database()")
    database = cursor.fetchone()[0]

    for statement in statements:
        if "IN DATABASE" in statement:
            composed = sql.SQL(statement).format(sql.Identifier(role), sql.Identifier(database))
        else:
            composed = sql.SQL(statement).format(sql.Identifier(role))
        admin_connection.execute(composed)

    if accepted:
        postgres_permissions.check_token_logging_settings(cursor, role)
    else:
        with pytest.raises(RuntimeError):
            postgres_permissions.check_token_logging_settings(cursor, role)


# SEC-V1-04C: THE OWNER OF THE DEFINER FUNCTIONS IS PINNED IN PRODUCTION
#
# validate_schema, validate_definer_functions and check_runtime_permissions
# accept exactly carelog_activation_definer as the owner. Only tests pass
# definer_role, with the random role of their own fixture. The scan of the
# production sources below is a tripwire for the common forms, not a proof.

REPOSITORY_DIRECTORY = Path(__file__).resolve().parent.parent

DEFINER_ROLE_CHECKS = (
    "validate_schema",
    "validate_definer_functions",
    "check_runtime_permissions",
)

# The internal pass-through functions: (file, function, called check). Each
# forwards its own definer_role parameter unchanged. check_definer_permissions
# gets the role from apply_definer_permissions, to which install.sh passes the
# constant DEFINER_ROLE by position.
DEFINER_ROLE_PASS_THROUGHS = (
    ("carelog/database/postgres_migrate.py", "validate_schema", "validate_definer_functions"),
    (
        "carelog/database/postgres_permissions.py",
        "check_definer_permissions",
        "validate_definer_functions",
    ),
    (
        "carelog/database/postgres_permissions.py",
        "check_runtime_permissions",
        "validate_definer_functions",
    ),
)


def read_production_sources():
    # Every Python module under carelog/, with its name relative to the
    # repository root
    sources = []

    for path in sorted((REPOSITORY_DIRECTORY / "carelog").rglob("*.py")):
        name = path.relative_to(REPOSITORY_DIRECTORY).as_posix()
        sources.append((name, path.read_text(encoding="utf-8")))

    return sources


def collect_calls(node, function, calls):
    # Appends (call, innermost enclosing function definition) for every call
    # below node. A call outside any function has the function None.
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            collect_calls(child, child, calls)
            continue

        if isinstance(child, ast.Call):
            calls.append((child, function))

        collect_calls(child, function, calls)


def get_called_name(call):
    # validate_schema(...) or postgres_migrate.validate_schema(...)
    if isinstance(call.func, ast.Name):
        return call.func.id

    if isinstance(call.func, ast.Attribute):
        return call.func.attr

    return None


def has_parameter(function, name):
    arguments = function.args

    for argument in arguments.posonlyargs + arguments.args + arguments.kwonlyargs:
        if argument.arg == name:
            return True

    return False


def is_definer_role_pass_through(file_name, function, called, value):
    # True if the keyword forwards the own definer_role parameter of an
    # allowed pass-through function unchanged
    if function is None:
        return False

    if (file_name, function.name, called) not in DEFINER_ROLE_PASS_THROUGHS:
        return False

    if not has_parameter(function, "definer_role"):
        return False

    return isinstance(value, ast.Name) and value.id == "definer_role"


def scan_definer_role_keywords(file_name, source):
    # Returns (problems, pass_throughs). A problem is a call that passes a
    # definer_role keyword and is not an allowed pass-through, or a call of
    # a definer check with a ** mapping, which could carry definer_role.
    # pass_throughs lists the allowed pass-throughs that were found.
    problems = []
    pass_throughs = []
    calls = []
    collect_calls(ast.parse(source), None, calls)

    for call, function in calls:
        called = get_called_name(call)
        function_name = "<module>"

        if function is not None:
            function_name = function.name

        for keyword in call.keywords:
            if keyword.arg is None:
                if called in DEFINER_ROLE_CHECKS:
                    problems.append(f"{file_name}:{call.lineno} {called}(**...)")
                continue

            if keyword.arg != "definer_role":
                continue

            if is_definer_role_pass_through(file_name, function, called, keyword.value):
                pass_throughs.append((file_name, function_name, called))
                continue

            problems.append(
                f"{file_name}:{call.lineno} {called}(definer_role=...) in {function_name}"
            )

    return problems, pass_throughs


def find_install_script_definer_roles(source):
    # install.sh passes DEFINER_ROLE only by position, to
    # apply_definer_permissions. No line may name definer_role at all: this
    # is stricter than a keyword of the three checks, and it also finds a
    # call that is split over several lines.
    problems = []
    line_number = 0

    for line in source.split("\n"):
        line_number = line_number + 1

        if "definer_role" in line:
            problems.append(f"install.sh:{line_number} {line.strip()}")

    return problems


def test_no_production_code_passes_another_definer_role():
    problems = []
    pass_throughs = []

    for name, source in read_production_sources():
        found_problems, found_pass_throughs = scan_definer_role_keywords(name, source)

        for problem in found_problems:
            problems.append(problem)

        for pass_through in found_pass_throughs:
            pass_throughs.append(pass_through)

    install_source = (REPOSITORY_DIRECTORY / "install.sh").read_text(encoding="utf-8")

    for problem in find_install_script_definer_roles(install_source):
        problems.append(problem)

    assert problems == []
    # Every allowed pass-through still exists, exactly once, so the allow list
    # cannot silently cover a removed or renamed function
    assert sorted(pass_throughs) == sorted(DEFINER_ROLE_PASS_THROUGHS)


def collect_imported_names(source):
    # The module names and the imported names of every import statement of a
    # source, found with the syntax tree (no text search)
    names = []
    tree = ast.parse(source)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.append(alias.name)

        if isinstance(node, ast.ImportFrom):
            if node.module is not None:
                names.append(node.module)
            for alias in node.names:
                names.append(alias.name)

    return names


def test_the_activation_verifier_validator_is_used_by_no_production_module():
    # The combined validator takes a definer role, so nothing in production
    # may call it: no module under carelog/ imports it, and no migration runs
    # it. Only tests supply a definer role to it. Production uses the
    # registered checks of install.sh, which take only the production role.
    candidate = "activation_verifier_candidate"
    importers = []

    for name, source in read_production_sources():
        for imported in collect_imported_names(source):
            if candidate in imported:
                importers.append(name)

    assert importers == []

    registered = []

    for version, tables, upgrade in postgres_migrate.MIGRATIONS:
        if candidate in upgrade.__module__:
            registered.append(version)

    assert registered == []
    # The list is the real one: it ends with the documented invitation boundary
    assert postgres_migrate.MIGRATIONS[-1][0] == postgres_migrate.PROFILE_GRANT_GUARD_VERSION


def test_the_definer_checks_default_to_the_one_production_role():
    # definer_role can be given only by name (keyword-only), its default is
    # bound when the module is loaded, and the name is defined once
    assert postgres_migrate.DEFINER_ROLE == "carelog_activation_definer"
    assert postgres_permissions.DEFINER_ROLE == postgres_migrate.DEFINER_ROLE

    checks = (
        postgres_migrate.validate_schema,
        postgres_migrate.validate_definer_functions,
        postgres_permissions.check_runtime_permissions,
    )

    for check in checks:
        parameter = inspect.signature(check).parameters["definer_role"]
        assert parameter.kind == inspect.Parameter.KEYWORD_ONLY, check.__name__
        assert parameter.default == "carelog_activation_definer", check.__name__

    literal_count = 0

    for name, source in read_production_sources():
        count = source.count('"carelog_activation_definer"')
        count = count + source.count("'carelog_activation_definer'")

        if count > 0:
            assert name == "carelog/database/postgres_migrate.py"

        literal_count = literal_count + count

    assert literal_count == 1


def test_the_definer_role_scan_notices_a_violation():
    # Controls: the scans above must find what they are made to find, or they
    # would pass for every source.
    migrate = "carelog/database/postgres_migrate.py"
    permissions = "carelog/database/postgres_permissions.py"

    # A production caller that chooses the owner
    problems, pass_throughs = scan_definer_role_keywords(
        "carelog/config/startup.py",
        "def check(cursor, versions):\n"
        "    postgres_migrate.validate_schema(cursor, versions, definer_role='x')\n",
    )
    assert problems == ["carelog/config/startup.py:2 validate_schema(definer_role=...) in check"]
    assert pass_throughs == []

    # Outside any function
    problems, pass_throughs = scan_definer_role_keywords(
        "carelog/services/example.py",
        "check_runtime_permissions(cursor, role, 'activation', definer_role=name)\n",
    )
    assert problems == [
        "carelog/services/example.py:1 check_runtime_permissions(definer_role=...) in <module>"
    ]

    # A ** mapping could carry definer_role
    problems, pass_throughs = scan_definer_role_keywords(
        permissions,
        "def run(cursor, options):\n    validate_definer_functions(cursor, **options)\n",
    )
    assert problems == [f"{permissions}:2 validate_definer_functions(**...)"]

    # Another function that forwards its own parameter, in the right file
    problems, pass_throughs = scan_definer_role_keywords(
        permissions,
        "def helper(cursor, role, definer_role):\n"
        "    check_runtime_permissions(cursor, role, 'activation', definer_role=definer_role)\n",
    )
    assert problems == [f"{permissions}:2 check_runtime_permissions(definer_role=...) in helper"]
    assert pass_throughs == []

    # Any other function that is given a definer_role keyword
    problems, pass_throughs = scan_definer_role_keywords(
        "carelog/example.py", "apply_definer_permissions(definer_role=role, password=secret)\n"
    )
    assert len(problems) == 1

    # An allowed pass-through that does not forward its parameter unchanged
    problems, pass_throughs = scan_definer_role_keywords(
        migrate,
        "def validate_schema(cursor, applied_versions, *, definer_role=DEFINER_ROLE):\n"
        "    validate_definer_functions(cursor, definer_role='carelog_test_x')\n",
    )
    assert problems == [
        f"{migrate}:2 validate_definer_functions(definer_role=...) in validate_schema"
    ]
    assert pass_throughs == []

    # The same pass-through in another file
    problems, pass_throughs = scan_definer_role_keywords(
        "carelog/services/users.py",
        "def validate_schema(cursor, applied_versions, *, definer_role=DEFINER_ROLE):\n"
        "    validate_definer_functions(cursor, definer_role=definer_role)\n",
    )
    assert len(problems) == 1
    assert pass_throughs == []

    # A pass-through without its own parameter forwards a global name
    problems, pass_throughs = scan_definer_role_keywords(
        migrate,
        "def validate_schema(cursor, applied_versions):\n"
        "    validate_definer_functions(cursor, definer_role=definer_role)\n",
    )
    assert len(problems) == 1
    assert pass_throughs == []

    # Positive controls: the exact pass-through and a call without the keyword
    problems, pass_throughs = scan_definer_role_keywords(
        migrate,
        "def validate_schema(cursor, applied_versions, *, definer_role=DEFINER_ROLE):\n"
        "    validate_definer_functions(cursor, definer_role=definer_role)\n"
        "    validate_definer_functions(cursor)\n",
    )
    assert problems == []
    assert pass_throughs == [(migrate, "validate_schema", "validate_definer_functions")]

    # install.sh: a keyword is found, also in a call split over lines; the
    # constant given by position to apply_definer_permissions is not
    assert find_install_script_definer_roles(
        "x\ncheck_runtime_permissions(cursor, role, capability, definer_role=name)"
    ) == ["install.sh:2 check_runtime_permissions(cursor, role, capability, definer_role=name)"]
    assert find_install_script_definer_roles(
        "validate_schema(\n    cursor, versions,\n    definer_role=name)"
    ) == ["install.sh:3 definer_role=name)"]
    assert find_install_script_definer_roles(
        "apply_definer_permissions(DEFINER_ROLE, allowed_executors=tuple(executors), "
        "password=password)"
    ) == []


# SEC-V1-04D-R4: THE NEW CHECKS OF check_runtime_role AND
# check_large_object_functions (unit tests with a fake cursor)
#
# The fakes answer the queries by a fragment of their text and return the
# rows that the test prepared. No server is read, so every refusal can be made
# exactly, also the ones that cannot be made safely on the shared test server.

FAKE_ROLE = "carelog_test_fake_role"

ROLE_QUERY_KEYS = (
    ("rolsuper, rolcreatedb", "attributes"),
    ("pg_auth_members", "memberships"),
    # DSQL-LIVE-03R: the independent membership check through pg_has_role
    ("pg_has_role", "role_membership"),
    ("relowner", "owned"),
    ("pg_largeobject_metadata", "large_objects"),
    ("pg_parameter_acl", "parameter_acl"),
    ("max_prepared_transactions", "prepared"),
    ("has_schema_privilege", "create_privileges"),
)


def clean_role_answers():
    # The rows of an ordinary runtime account on a server without prepared
    # transactions
    return {
        "attributes": (False, False, False, False, False),
        "memberships": (0,),
        "role_membership": [("other_role", False, False)],
        "owned": (0, 0, 0, 0),
        "large_objects": (0,),
        "parameter_acl": (0,),
        "prepared": ("0",),
        "create_privileges": (False, False),
    }


class FakeRoleCursor:
    # The cursor of check_runtime_role
    def __init__(self, answers):
        self.answers = answers
        self.queries = []
        self.last_key = None

    def execute(self, query, parameters=()):
        text = str(query)
        self.queries.append(text)
        self.last_key = None

        for fragment, key in ROLE_QUERY_KEYS:
            if fragment in text:
                self.last_key = key
                break

        if self.last_key is None:
            raise AssertionError("unexpected query")

    def fetchone(self):
        return self.answers[self.last_key]

    def fetchall(self):
        return self.answers[self.last_key]


def role_check_message(answers):
    # The text of the refusal of check_runtime_role, or None if it accepts
    cursor = FakeRoleCursor(answers)
    message = None

    try:
        postgres_permissions.check_runtime_role(cursor, FAKE_ROLE)
    except RuntimeError as error:
        message = str(error)

    return message, cursor


def role_answers_with(key, value):
    answers = clean_role_answers()
    answers[key] = value
    return answers


ROLE_REFUSALS = (
    ("missing", "attributes", None, "Runtime account is missing"),
    (
        "superuser",
        "attributes",
        (True, False, False, False, False),
        "Runtime account has excessive role attributes. Manual review required",
    ),
    (
        "bypassrls",
        "attributes",
        (False, False, False, False, True),
        "Runtime account has excessive role attributes. Manual review required",
    ),
    (
        "membership",
        "memberships",
        (1,),
        "Runtime account has role memberships. Manual review required",
    ),
    (
        "member_through_pg_has_role",
        "role_membership",
        [("other_role", True, False)],
        "Runtime account has a role membership. Manual review required",
    ),
    (
        "has_a_member_through_pg_has_role",
        "role_membership",
        [("other_role", False, True)],
        "Runtime account has a role membership. Manual review required",
    ),
    (
        "empty_role_catalog",
        "role_membership",
        [],
        "Runtime account: the role catalog is empty. Manual review required",
    ),
    (
        "owns_table",
        "owned",
        (1, 0, 0, 0),
        "Runtime account owns database objects. Manual review required",
    ),
    (
        "owns_function",
        "owned",
        (0, 1, 0, 0),
        "Runtime account owns database objects. Manual review required",
    ),
    (
        "owns_schema",
        "owned",
        (0, 0, 1, 0),
        "Runtime account owns database objects. Manual review required",
    ),
    (
        "owns_database",
        "owned",
        (0, 0, 0, 1),
        "Runtime account owns database objects. Manual review required",
    ),
    (
        "owns_large_object",
        "large_objects",
        (1,),
        "Runtime account owns large objects. Manual review required",
    ),
    (
        "parameter_privilege",
        "parameter_acl",
        (1,),
        "Runtime account or PUBLIC holds a parameter privilege. Manual review required",
    ),
    (
        "prepared_transactions",
        "prepared",
        ("5",),
        "The server allows prepared transactions. Manual review required",
    ),
    (
        "create_in_schema",
        "create_privileges",
        (True, False),
        "Runtime account can create database objects. Manual review required",
    ),
    (
        "create_in_database",
        "create_privileges",
        (False, True),
        "Runtime account can create database objects. Manual review required",
    ),
)


def test_check_runtime_role_accepts_an_ordinary_account():
    message, cursor = role_check_message(clean_role_answers())

    assert message is None
    # Every query of the check ran
    assert len(cursor.queries) == len(ROLE_QUERY_KEYS)


def role_refusal_params():
    params = []

    for case_id, key, value, message in ROLE_REFUSALS:
        params.append(pytest.param(key, value, message, id=case_id))

    return params


@pytest.mark.parametrize("key,value,expected", role_refusal_params())
def test_check_runtime_role_refuses_each_unsafe_state(key, value, expected):
    message, cursor = role_check_message(role_answers_with(key, value))

    assert message == expected


def test_check_runtime_role_refuses_prepared_transactions_for_every_non_zero_value():
    for value in ("1", "2", "10", "100"):
        message, cursor = role_check_message(role_answers_with("prepared", (value,)))

        assert message == "The server allows prepared transactions. Manual review required"


def test_check_runtime_role_asks_for_the_databases_ownership_of_every_database():
    # The old check counted only the current database. The query must not name
    # it any more (a runtime account that owns another database is found by a
    # real server test in tests/test_credential_compromise_attacks.py).
    message, cursor = role_check_message(clean_role_answers())
    owned_queries = []

    for query in cursor.queries:
        if "relowner" in query:
            owned_queries.append(query)

    assert message is None
    assert len(owned_queries) == 1
    assert "pg_database" in owned_queries[0]
    assert "datdba" in owned_queries[0]
    assert "current_database" not in owned_queries[0]


def test_check_runtime_role_counts_a_parameter_privilege_of_public():
    # The statement reads the rows of PUBLIC (grantee 0) as well as the rows of
    # the account, so a grant to PUBLIC makes the count non-zero. The fake
    # cannot run the statement, so the text is pinned and the refusal is made
    # with the count that PUBLIC's row would give.
    message, cursor = role_check_message(role_answers_with("parameter_acl", (1,)))
    parameter_queries = []

    for query in cursor.queries:
        if "pg_parameter_acl" in query:
            parameter_queries.append(query)

    assert message == "Runtime account or PUBLIC holds a parameter privilege. Manual review required"
    assert len(parameter_queries) == 1
    assert "a.grantee = 0" in parameter_queries[0]
    assert "OR a.grantee = (SELECT oid FROM pg_roles WHERE rolname = %s)" in parameter_queries[0]


# F-R04: THE VERIFIER LOGIN MUST BE NOINHERIT (unit tests with a fake cursor)

NOINHERIT_ERROR = "Runtime account must be a NOINHERIT login. Manual review required"


class FakeInheritCursor:
    # Answers only the rolinherit query with the prepared row; any other
    # statement fails the test, so a grant that goes on after the refusal is
    # found
    def __init__(self, row):
        self.row = row
        self.queries = []

    def execute(self, query, parameters=()):
        text = str(query)
        self.queries.append((text, parameters))

        if "rolinherit" not in text:
            raise AssertionError("unexpected query")

    def fetchone(self):
        return self.row


def test_only_the_verifier_capability_must_be_noinherit():
    assert postgres_permissions.NOINHERIT_CAPABILITIES == ("activation_verifier",)


def test_the_inheritance_check_accepts_a_noinherit_verifier():
    cursor = FakeInheritCursor((False,))

    postgres_permissions.check_runtime_inheritance(
        cursor, FAKE_ROLE, "activation_verifier"
    )

    assert len(cursor.queries) == 1
    assert cursor.queries[0][1] == (FAKE_ROLE,)
    assert "FROM pg_roles" in cursor.queries[0][0]


@pytest.mark.parametrize(
    "row,expected",
    [
        pytest.param((True,), NOINHERIT_ERROR, id="inherit"),
        pytest.param((None,), NOINHERIT_ERROR, id="unknown"),
        pytest.param(None, "Runtime account is missing", id="missing"),
    ],
)
def test_the_inheritance_check_refuses_a_verifier_that_is_not_noinherit(row, expected):
    cursor = FakeInheritCursor(row)

    with pytest.raises(RuntimeError) as raised:
        postgres_permissions.check_runtime_inheritance(
            cursor, FAKE_ROLE, "activation_verifier"
        )

    assert str(raised.value) == expected


def test_the_inheritance_check_reads_nothing_for_another_capability():
    # Existing installations keep their INHERIT logins: no other capability
    # is asked, not even "activation"
    for capability in postgres_permissions.RUNTIME_CAPABILITIES:
        if capability == "activation_verifier":
            continue
        cursor = FakeInheritCursor((True,))

        postgres_permissions.check_runtime_inheritance(cursor, FAKE_ROLE, capability)

        assert cursor.queries == [], capability


def test_the_grant_refuses_an_inheriting_verifier_before_any_statement():
    cursor = FakeInheritCursor((True,))

    with pytest.raises(RuntimeError) as raised:
        postgres_permissions.grant_runtime_permissions(
            cursor, FAKE_ROLE, "carelog_test_fake_owner", "activation_verifier"
        )

    assert str(raised.value) == NOINHERIT_ERROR
    # Only the attribute was read: no REVOKE and no GRANT ran
    assert len(cursor.queries) == 1
    assert "rolinherit" in cursor.queries[0][0]


def test_the_registered_check_runs_the_inheritance_check_after_the_role_check(monkeypatch):
    # The order of check_runtime_permissions: the role check, then the
    # inheritance check with the capability, then the large object check
    calls = []

    def record(name):
        def recorder(*arguments):
            calls.append((name, arguments))
            if name == "check_large_object_functions":
                raise RuntimeError("stop after the recorded checks")
        return recorder

    for name in (
        "check_runtime_role",
        "check_runtime_inheritance",
        "check_large_object_functions",
    ):
        monkeypatch.setattr(postgres_permissions, name, record(name))

    with pytest.raises(RuntimeError) as raised:
        postgres_permissions.check_runtime_permissions(
            None, FAKE_ROLE, "activation_verifier"
        )

    assert str(raised.value) == "stop after the recorded checks"
    assert calls == [
        ("check_runtime_role", (None, FAKE_ROLE)),
        ("check_runtime_inheritance", (None, FAKE_ROLE, "activation_verifier")),
        ("check_large_object_functions", (None, FAKE_ROLE, "Runtime account")),
    ]


LARGE_OBJECT_LABEL = "Runtime account"


def large_object_refusal(label, name, argument_types):
    # Written here on purpose, not copied from the implementation
    return (
        f"{label} or PUBLIC can execute the large object function "
        f"{name}({argument_types}). An administrator must revoke the large "
        "object functions from PUBLIC in this database"
    )


class FakeLargeObjectCursor:
    # The cursor of check_large_object_functions. function_rows holds
    # (name, argument types, a non-owner may execute, the account can execute)
    def __init__(self, function_rows, compat_setting="off", compat_role_entries=0):
        self.function_rows = function_rows
        self.compat_setting = compat_setting
        self.compat_role_entries = compat_role_entries
        self.last_key = None
        self.queries = []

    def execute(self, query, parameters=()):
        text = str(query)
        self.queries.append(text)

        if "FROM pg_proc" in text:
            self.last_key = "functions"
        elif "current_setting('lo_compat_privileges')" in text:
            self.last_key = "setting"
        elif "pg_db_role_setting" in text:
            self.last_key = "role_entries"
        else:
            raise AssertionError("unexpected query")

    def fetchall(self):
        assert self.last_key == "functions"
        return list(self.function_rows)

    def fetchone(self):
        if self.last_key == "setting":
            return (self.compat_setting,)

        assert self.last_key == "role_entries"
        return (self.compat_role_entries,)


def locked_function_rows():
    # The rows of a server where the administrator step was run
    rows = []

    for name, argument_types in postgres_permissions.LARGE_OBJECT_FUNCTIONS:
        rows.append((name, argument_types, False, False))

    return rows


def large_object_message(cursor, label=LARGE_OBJECT_LABEL):
    message = None

    try:
        postgres_permissions.check_large_object_functions(cursor, FAKE_ROLE, label)
    except RuntimeError as error:
        message = str(error)

    return message


def test_the_large_object_function_list_has_the_twenty_reviewed_signatures():
    functions = postgres_permissions.LARGE_OBJECT_FUNCTIONS

    assert len(functions) == 20
    assert len(set(functions)) == 20


def test_the_large_object_admin_step_revokes_exactly_the_listed_functions_from_public():
    step = postgres_permissions.LARGE_OBJECT_ADMIN_STEP

    assert step.startswith("REVOKE EXECUTE ON FUNCTION pg_catalog.")
    assert step.endswith(" FROM PUBLIC")
    assert step == postgres_permissions.build_large_object_admin_step()

    for name, argument_types in postgres_permissions.LARGE_OBJECT_FUNCTIONS:
        assert "pg_catalog." + name + "(" + argument_types + ")" in step

    # One statement, no other kind of change
    assert ";" not in step
    assert "GRANT" not in step
    assert "DROP" not in step


def test_check_large_object_functions_accepts_the_locked_state():
    assert large_object_message(FakeLargeObjectCursor(locked_function_rows())) is None


def test_check_large_object_functions_refuses_every_executable_signature():
    functions = postgres_permissions.LARGE_OBJECT_FUNCTIONS

    # A non-owner entry (or no ACL at all) and an execute right of the account
    for flags in ((True, False), (False, True), (True, True)):
        for index in range(len(functions)):
            rows = locked_function_rows()
            name, argument_types = functions[index]
            rows[index] = (name, argument_types, flags[0], flags[1])

            message = large_object_message(FakeLargeObjectCursor(rows))

            assert message == large_object_refusal(LARGE_OBJECT_LABEL, name, argument_types)


def test_check_large_object_functions_names_the_label_of_the_checked_account():
    rows = locked_function_rows()
    rows[2] = ("lo_create", "oid", True, False)

    message = large_object_message(FakeLargeObjectCursor(rows), "Application account")

    assert message == large_object_refusal("Application account", "lo_create", "oid")
    assert "lo_create(oid)" in message


def test_check_large_object_functions_refuses_another_set_of_functions():
    unexpected = "Unexpected large object functions on this server. Manual review required"

    # A missing function
    rows = locked_function_rows()
    rows.pop()
    assert large_object_message(FakeLargeObjectCursor(rows)) == unexpected

    # An additional function (a newer server)
    rows = locked_function_rows()
    rows.append(("lo_extra", "oid", False, False))
    assert large_object_message(FakeLargeObjectCursor(rows)) == unexpected

    # Another argument list of a known name
    rows = locked_function_rows()
    rows[0] = ("lo_close", "bigint", False, False)
    assert large_object_message(FakeLargeObjectCursor(rows)) == unexpected

    # No function at all
    assert large_object_message(FakeLargeObjectCursor([])) == unexpected


def test_check_large_object_functions_refuses_lo_compat_privileges():
    compat = "lo_compat_privileges must be off. Manual review required"

    # The setting of the checking session
    cursor = FakeLargeObjectCursor(locked_function_rows(), compat_setting="on")
    assert large_object_message(cursor) == compat

    # A role or database setting entry anywhere on the server
    cursor = FakeLargeObjectCursor(locked_function_rows(), compat_role_entries=1)
    assert large_object_message(cursor) == compat

    # Control: both off is accepted
    cursor = FakeLargeObjectCursor(locked_function_rows(), "off", 0)
    assert large_object_message(cursor) is None


def test_check_large_object_functions_refuses_a_function_before_the_setting():
    # An executable function is reported first, with its own text
    rows = locked_function_rows()
    rows[0] = ("lo_close", "integer", True, False)
    cursor = FakeLargeObjectCursor(rows, compat_setting="on", compat_role_entries=1)

    assert large_object_message(cursor) == large_object_refusal(
        LARGE_OBJECT_LABEL, "lo_close", "integer"
    )


def test_the_lo_compat_privileges_entry_count_is_scoped_to_this_database():
    # A stored setting of another database does not make this database
    # unsafe, so the count reads only the entries for all databases and for the
    # current database (any role). The fake cannot run the statement, so the
    # text is pinned; a real server test is in
    # tests/test_credential_compromise_attacks.py.
    cursor = FakeLargeObjectCursor(locked_function_rows())

    assert large_object_message(cursor) is None

    entry_queries = []
    for query in cursor.queries:
        if "pg_db_role_setting" in query:
            entry_queries.append(query)

    assert len(entry_queries) == 1
    assert "lo_compat_privileges=" in entry_queries[0]
    assert "setdatabase = 0" in entry_queries[0]
    assert "setdatabase" in entry_queries[0]
    assert "current_database()" in entry_queries[0]
