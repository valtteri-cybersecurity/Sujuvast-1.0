# PROFILE-02: tests of the unregistered migration that adds the customer
# profile type (clients.profile_type) to the client rows. The migration is
# applied by hand here, because postgres_migrate.py does not run it yet.
# Only synthetic test data is used.

from secrets import token_hex

import psycopg
import pytest
from psycopg import sql

from carelog.database import postgres_migrate, postgres_permissions
from carelog.database.postgres_migrations import v026_customer_profile_type
from carelog.database.repositories.insert_client import (
    insert_client as repository_insert_client,
)
from tests.postgres_helpers import (
    assert_postgres_error,
    get_columns,
    insert_client,
    insert_organization,
    insert_service,
    insert_test_users,
    insert_visit,
)


REJECTED_PROFILE_TYPES = ["alias", "name", "company", "", "Person"]

PROFILE_TYPE_COLUMN_ROW = ("profile_type", "text", "NO", "'person'::text")


@pytest.fixture
def pre_profile_cursor(
    postgres_cursor, connect_to_test_postgres, monkeypatch
):
    # Reconstruct the historical schema for isolated DDL tests.
    database = postgres_cursor.connection.info.dbname
    assert database.startswith("carelog_test_")

    with monkeypatch.context() as patch:
        patch.setattr(
            postgres_migrate,
            "MIGRATIONS",
            [
                migration
                for migration in postgres_migrate.MIGRATIONS
                if migration[0] <= 25
            ],
        )
        with connect_to_test_postgres(database=database) as connection:
            postgres_migrate.apply_migrations(connection)

    return postgres_cursor


def apply_profile_migration(cursor):
    v026_customer_profile_type.upgrade(cursor)


def get_column_names(cursor, table):
    names = []
    for column in get_columns(cursor, table):
        names.append(column[0])
    return names


def select_rows(cursor, table, columns):
    identifiers = []
    for column in columns:
        identifiers.append(sql.Identifier(column))

    query = sql.SQL("SELECT {} FROM {} ORDER BY id").format(
        sql.SQL(", ").join(identifiers),
        sql.Identifier(table),
    )
    cursor.execute(query)
    return cursor.fetchall()


def get_constraints(cursor):
    # Every constraint of every table of the schema, foreign keys included.
    cursor.execute("""
        SELECT conrelid::regclass::text, conname, contype,
               pg_get_constraintdef(oid), convalidated
        FROM pg_constraint
        WHERE connamespace = current_schema()::regnamespace
        ORDER BY 1, 2
    """)
    return cursor.fetchall()


def get_all_columns(cursor):
    cursor.execute("""
        SELECT table_name, column_name, data_type, is_nullable, column_default
        FROM information_schema.columns
        WHERE table_schema = current_schema()
        ORDER BY table_name, ordinal_position
    """)
    return cursor.fetchall()


def insert_client_with_profile(cursor, organization_id, user_id, profile_type):
    cursor.execute(
        "INSERT INTO clients "
        "(organization_id, first_name, last_name, created_by_user_id, profile_type) "
        "VALUES (%s, 'Testi', 'Asiakas', %s, %s) RETURNING id",
        (organization_id, user_id, profile_type),
    )
    return cursor.fetchone()[0]


def get_profile_type(cursor, client_id):
    cursor.execute("SELECT profile_type FROM clients WHERE id = %s", (client_id,))
    return cursor.fetchone()[0]


# Applying the migration


def test_upgrade_on_empty_migrated_schema(pre_profile_cursor):
    cursor = pre_profile_cursor
    columns_before = get_all_columns(cursor)
    constraints_before = get_constraints(cursor)

    apply_profile_migration(cursor)
    v026_customer_profile_type.validate(cursor)

    client_columns = get_columns(cursor, "clients")
    assert PROFILE_TYPE_COLUMN_ROW in client_columns

    # Only the new column was added: no other column changed and no new
    # personal data column appeared.
    columns_after = get_all_columns(cursor)
    expected_columns = []
    for column in columns_before:
        expected_columns.append(column)
    expected_columns.append(("clients",) + PROFILE_TYPE_COLUMN_ROW)
    assert sorted(columns_after) == sorted(expected_columns)

    # first_name and last_name stay required
    for column in client_columns:
        if column[0] == "first_name" or column[0] == "last_name":
            assert column[2] == "NO"

    # Only the new CHECK was added: ids, organization ids and every
    # foreign key reference stay as they were.
    constraints_after = get_constraints(cursor)
    remaining = []
    added = []
    for constraint in constraints_after:
        if constraint[0] == "clients" and constraint[1] == "chk_clients_profile_type":
            added.append(constraint)
        else:
            remaining.append(constraint)
    assert remaining == constraints_before
    assert len(added) == 1
    assert added[0][2] == "c"
    assert added[0][3] == "CHECK ((profile_type = 'person'::text))"
    assert added[0][4] is True


def test_upgrade_preserves_existing_clients_visits_and_trips(pre_profile_cursor):
    cursor = pre_profile_cursor
    users = insert_test_users(cursor)
    worker_id = users["worker"]
    organization_id = users.organization_id

    visit_id = insert_visit(cursor, worker_id)
    second_client_id = insert_client(cursor, worker_id)
    cursor.execute(
        "INSERT INTO trips "
        "(organization_id, client_id, start_location, destination, created_by_user_id) "
        "VALUES (%s, %s, 'Koti', 'Kauppa', %s) RETURNING id",
        (organization_id, second_client_id, worker_id),
    )
    trip_id = cursor.fetchone()[0]

    client_columns = get_column_names(cursor, "clients")
    visit_columns = get_column_names(cursor, "visits")
    trip_columns = get_column_names(cursor, "trips")
    clients_before = select_rows(cursor, "clients", client_columns)
    visits_before = select_rows(cursor, "visits", visit_columns)
    trips_before = select_rows(cursor, "trips", trip_columns)
    assert len(clients_before) == 2
    assert len(visits_before) == 1
    assert len(trips_before) == 1

    apply_profile_migration(cursor)
    v026_customer_profile_type.validate(cursor)

    # Every old value is unchanged, updated_at included
    assert select_rows(cursor, "clients", client_columns) == clients_before
    assert select_rows(cursor, "visits", visit_columns) == visits_before
    assert select_rows(cursor, "trips", trip_columns) == trips_before
    assert "updated_at" in client_columns

    cursor.execute("SELECT id, profile_type FROM clients ORDER BY id")
    for row in cursor.fetchall():
        assert row[1] == "person"

    cursor.execute("SELECT client_id FROM visits WHERE id = %s", (visit_id,))
    assert cursor.fetchone()[0] == clients_before[0][client_columns.index("id")]
    cursor.execute("SELECT client_id FROM trips WHERE id = %s", (trip_id,))
    assert cursor.fetchone()[0] == second_client_id


def test_upgrade_from_older_schema_built_step_by_step(postgres_cursor):
    # A database built migration by migration up to the registered
    # version, as an earlier release left it.
    cursor = postgres_cursor

    # The cursor is in autocommit mode, but LOCK TABLE in several
    # migrations needs a transaction.
    with cursor.connection.transaction():
        postgres_migrate.create_migrations_table(cursor)

        for version, table, upgrade in postgres_migrate.MIGRATIONS:
            if version > 25:
                continue
            if version == postgres_migrate.ORGANIZATION_MIGRATION:
                upgrade(cursor, None)
            else:
                upgrade(cursor)
            postgres_migrate.record_migration(cursor, version)

    with pytest.raises(RuntimeError):
        v026_customer_profile_type.validate(cursor)

    with cursor.connection.transaction():
        apply_profile_migration(cursor)
    v026_customer_profile_type.validate(cursor)

    # The migration does not record a version of its own
    assert 26 not in postgres_migrate.get_applied_versions(cursor)


def test_migration_is_registered():
    # v026 and v027 are registered in migration order before v028.
    versions = []
    upgrades = []
    for version, table, upgrade in postgres_migrate.MIGRATIONS:
        versions.append(version)
        upgrades.append(upgrade)

    assert 26 in versions
    assert 23 in versions
    assert 24 in versions
    assert 25 in versions
    assert v026_customer_profile_type.upgrade in upgrades
    assert max(versions) == 29
    assert versions[-4:] == [26, 27, 28, 29]


def test_registered_schema_has_profile_type(migrated_cursor):
    assert "profile_type" in get_column_names(migrated_cursor, "clients")
    assert 26 in postgres_migrate.get_applied_versions(migrated_cursor)
    v026_customer_profile_type.validate(migrated_cursor)


def test_registered_upgrade_from_v025(
    postgres_cursor, connect_to_test_postgres, monkeypatch
):
    database = postgres_cursor.connection.info.dbname
    assert database.startswith("carelog_test_")

    with monkeypatch.context() as patch:
        patch.setattr(
            postgres_migrate,
            "MIGRATIONS",
            [
                migration
                for migration in postgres_migrate.MIGRATIONS
                if migration[0] <= 25
            ],
        )
        with connect_to_test_postgres(database=database) as connection:
            postgres_migrate.apply_migrations(connection)

    with connect_to_test_postgres(database=database) as connection:
        postgres_migrate.apply_migrations(connection)

    assert postgres_migrate.get_applied_versions(postgres_cursor) == (
        set(range(1, 30))
    )
    v026_customer_profile_type.validate(postgres_cursor)


def test_legacy_v028_history_is_rejected_without_changes(
    postgres_cursor, connect_to_test_postgres, monkeypatch
):
    database = postgres_cursor.connection.info.dbname
    assert database.startswith("carelog_test_")

    legacy_versions = set(range(1, 26)) | {28}

    with monkeypatch.context() as patch:
        patch.setattr(
            postgres_migrate,
            "MIGRATIONS",
            [
                migration
                for migration in postgres_migrate.MIGRATIONS
                if migration[0] in legacy_versions
            ],
        )
        with connect_to_test_postgres(database=database) as connection:
            postgres_migrate.apply_migrations(connection)

    assert postgres_migrate.get_applied_versions(
        postgres_cursor
    ) == legacy_versions

    with pytest.raises(RuntimeError, match="missing versions"):
        with connect_to_test_postgres(database=database) as connection:
            postgres_migrate.apply_migrations(connection)

    assert postgres_migrate.get_applied_versions(
        postgres_cursor
    ) == legacy_versions
    assert "profile_type" not in get_column_names(
        postgres_cursor, "clients"
    )


# Inserts and updates after the migration


def test_current_repository_insert_works_without_the_column(pre_profile_cursor):
    cursor = pre_profile_cursor
    users = insert_test_users(cursor)
    apply_profile_migration(cursor)

    client_id = repository_insert_client(
        cursor, users.organization_id, users["worker"], "Testi", "Asiakas"
    )
    assert get_profile_type(cursor, client_id) == "person"

    helper_client_id = insert_client(cursor, users["worker"])
    assert get_profile_type(cursor, helper_client_id) == "person"


def test_explicit_person_is_accepted(pre_profile_cursor):
    cursor = pre_profile_cursor
    users = insert_test_users(cursor)
    apply_profile_migration(cursor)

    client_id = insert_client_with_profile(
        cursor, users.organization_id, users["worker"], "person"
    )
    assert get_profile_type(cursor, client_id) == "person"

    cursor.execute(
        "UPDATE clients SET profile_type = 'person' WHERE id = %s", (client_id,)
    )
    assert get_profile_type(cursor, client_id) == "person"


@pytest.mark.parametrize("profile_type", REJECTED_PROFILE_TYPES)
def test_other_profile_types_are_rejected_on_insert(pre_profile_cursor, profile_type):
    cursor = pre_profile_cursor
    users = insert_test_users(cursor)
    apply_profile_migration(cursor)

    with pytest.raises(psycopg.errors.CheckViolation):
        insert_client_with_profile(
            cursor, users.organization_id, users["worker"], profile_type
        )

    cursor.execute("SELECT COUNT(*) FROM clients")
    assert cursor.fetchone()[0] == 0


@pytest.mark.parametrize("profile_type", REJECTED_PROFILE_TYPES)
def test_other_profile_types_are_rejected_on_update(pre_profile_cursor, profile_type):
    cursor = pre_profile_cursor
    users = insert_test_users(cursor)
    apply_profile_migration(cursor)
    client_id = insert_client(cursor, users["worker"])

    assert_postgres_error(
        cursor, psycopg.errors.CheckViolation,
        "UPDATE clients SET profile_type = %s WHERE id = %s", (profile_type, client_id),
    )
    assert get_profile_type(cursor, client_id) == "person"


def test_null_profile_type_is_rejected(pre_profile_cursor):
    cursor = pre_profile_cursor
    users = insert_test_users(cursor)
    apply_profile_migration(cursor)

    with pytest.raises(psycopg.errors.NotNullViolation):
        insert_client_with_profile(cursor, users.organization_id, users["worker"], None)

    client_id = insert_client(cursor, users["worker"])
    assert_postgres_error(
        cursor, psycopg.errors.NotNullViolation,
        "UPDATE clients SET profile_type = NULL WHERE id = %s", (client_id,),
    )
    assert get_profile_type(cursor, client_id) == "person"


@pytest.mark.parametrize("column", ["first_name", "last_name"])
def test_names_are_still_required(pre_profile_cursor, column):
    cursor = pre_profile_cursor
    users = insert_test_users(cursor)
    apply_profile_migration(cursor)

    first_name = "Testi"
    last_name = "Asiakas"
    if column == "first_name":
        first_name = None
    else:
        last_name = None

    assert_postgres_error(
        cursor, psycopg.errors.NotNullViolation,
        "INSERT INTO clients "
        "(organization_id, first_name, last_name, created_by_user_id, profile_type) "
        "VALUES (%s, %s, %s, %s, 'person')",
        (users.organization_id, first_name, last_name, users["worker"]),
    )

    client_id = insert_client(cursor, users["worker"])
    assert_postgres_error(
        cursor, psycopg.errors.NotNullViolation,
        sql.SQL("UPDATE clients SET {} = NULL WHERE id = %s").format(
            sql.Identifier(column)
        ),
        (client_id,),
    )


def test_cross_organization_visit_is_still_refused(pre_profile_cursor):
    cursor = pre_profile_cursor
    users = insert_test_users(cursor)
    apply_profile_migration(cursor)

    organization_a = users.organization_id
    organization_b = insert_organization(cursor, "Other test organization")
    client_b = insert_client(cursor, users["admin"], organization_b)
    client_a = insert_client(cursor, users["admin"], organization_a)
    service_a = insert_service(cursor, users["admin"], organization_a)

    visit_sql = (
        "INSERT INTO visits "
        "(organization_id, client_id, service_id, user_id, created_by_user_id) "
        "VALUES (%s, %s, %s, %s, %s)"
    )

    assert_postgres_error(
        cursor, psycopg.errors.ForeignKeyViolation, visit_sql,
        (organization_a, client_b, service_a, users["worker"], users["admin"]),
    )

    # The same statement inside one organization still works
    cursor.execute(
        visit_sql, (organization_a, client_a, service_a, users["worker"], users["admin"])
    )
    cursor.execute("SELECT COUNT(*) FROM visits")
    assert cursor.fetchone()[0] == 1


# validate()


def test_validate_raises_before_upgrade(pre_profile_cursor):
    with pytest.raises(RuntimeError):
        v026_customer_profile_type.validate(pre_profile_cursor)


@pytest.mark.parametrize(
    "statement",
    [
        "ALTER TABLE clients DROP COLUMN profile_type",
        "ALTER TABLE clients DROP CONSTRAINT chk_clients_profile_type",
        "ALTER TABLE clients ALTER COLUMN profile_type DROP NOT NULL",
        "ALTER TABLE clients ALTER COLUMN profile_type DROP DEFAULT",
        "ALTER TABLE clients ALTER COLUMN profile_type SET DEFAULT 'alias'",
        "ALTER TABLE clients ALTER COLUMN profile_type TYPE VARCHAR(20)",
    ],
)
def test_validate_raises_when_column_or_constraint_is_changed(pre_profile_cursor, statement):
    cursor = pre_profile_cursor
    apply_profile_migration(cursor)
    v026_customer_profile_type.validate(cursor)

    cursor.execute(statement)

    with pytest.raises(RuntimeError):
        v026_customer_profile_type.validate(cursor)


@pytest.mark.parametrize(
    "check_condition",
    [
        "profile_type IN ('person', 'alias')",
        "profile_type <> 'alias'",
        "lower(profile_type) = 'person'",
    ],
)
def test_validate_raises_when_check_is_widened(pre_profile_cursor, check_condition):
    cursor = pre_profile_cursor
    apply_profile_migration(cursor)

    cursor.execute("ALTER TABLE clients DROP CONSTRAINT chk_clients_profile_type")
    cursor.execute(
        sql.SQL(
            "ALTER TABLE clients ADD CONSTRAINT chk_clients_profile_type CHECK ({})"
        ).format(sql.SQL(check_condition))
    )

    with pytest.raises(RuntimeError):
        v026_customer_profile_type.validate(cursor)


def test_validate_raises_when_check_is_not_validated(pre_profile_cursor):
    cursor = pre_profile_cursor
    apply_profile_migration(cursor)

    cursor.execute("ALTER TABLE clients DROP CONSTRAINT chk_clients_profile_type")
    cursor.execute(
        "ALTER TABLE clients ADD CONSTRAINT chk_clients_profile_type "
        "CHECK (profile_type = 'person') NOT VALID"
    )

    with pytest.raises(RuntimeError):
        v026_customer_profile_type.validate(cursor)


def test_validate_raises_when_check_has_another_name(pre_profile_cursor):
    cursor = pre_profile_cursor
    apply_profile_migration(cursor)

    cursor.execute(
        "ALTER TABLE clients RENAME CONSTRAINT chk_clients_profile_type "
        "TO chk_clients_profile_type_old"
    )

    with pytest.raises(RuntimeError):
        v026_customer_profile_type.validate(cursor)


# The application account


def get_table_owner(cursor):
    cursor.execute("SELECT current_user")
    return cursor.fetchone()[0]


@pytest.fixture
def profile_app_database(pre_profile_cursor, connect_to_test_postgres):
    # A temporary login account in the role of carelog_app, as the
    # app_database fixture of test_postgres_permissions.py makes it. The
    # profile migration is applied BEFORE the privileges are granted, as
    # an installation would do. Use only a disposable test server.
    postgres_cursor = pre_profile_cursor
    app_user = f"carelog_test_app_{token_hex(8)}"
    app_password = token_hex(16)

    postgres_cursor.execute("SELECT current_database()")
    database = postgres_cursor.fetchone()[0]

    # Only a temporary test database is ever used
    assert database.startswith("carelog_test_")

    apply_profile_migration(postgres_cursor)
    users = insert_test_users(postgres_cursor)

    admin_connection = connect_to_test_postgres(autocommit=True)

    with admin_connection:
        admin_connection.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                sql.Identifier(app_user),
                sql.Literal(app_password),
            )
        )

        try:
            postgres_permissions.grant_app_permissions(
                postgres_cursor, app_user, get_table_owner(postgres_cursor)
            )

            def connect_as_app():
                return connect_to_test_postgres(
                    database=database,
                    user=app_user,
                    password=app_password,
                )

            yield postgres_cursor, app_user, connect_as_app, users

        finally:
            # The privileges must be removed before the account can be dropped
            user = sql.Identifier(app_user)
            owner = sql.Identifier(get_table_owner(postgres_cursor))
            postgres_cursor.execute(
                sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {}").format(user)
            )
            postgres_cursor.execute(
                sql.SQL("REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {}").format(
                    user
                )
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


def test_app_account_privileges_are_unchanged_after_migration(profile_app_database):
    # The account keeps table-level UPDATE on clients; only the CHECK
    # stops values other than 'person'.
    cursor, app_user, connect_as_app, users = profile_app_database

    postgres_permissions.check_app_permissions(cursor, app_user)

    for table in postgres_permissions.APP_TABLE_PRIVILEGES:
        for privilege in postgres_permissions.TABLE_PRIVILEGES:
            cursor.execute(
                "SELECT has_table_privilege(%s, %s, %s)",
                (app_user, table, privilege),
            )
            expected = privilege in postgres_permissions.APP_TABLE_PRIVILEGES[table]
            assert cursor.fetchone()[0] == expected, (table, privilege)

    # The account owns nothing, so it cannot change the table
    cursor.execute(
        "SELECT pg_get_userbyid(relowner) = %s FROM pg_class "
        "WHERE oid = 'clients'::regclass",
        (app_user,),
    )
    assert cursor.fetchone()[0] is False


def test_app_account_can_insert_person_but_not_alias(profile_app_database):
    cursor, app_user, connect_as_app, users = profile_app_database
    worker_id = users["worker"]
    organization_id = users.organization_id

    connection = connect_as_app()

    # autocommit: a failed statement does not stop the next ones
    connection.autocommit = True

    with connection, connection.cursor() as app_cursor:
        client_id = repository_insert_client(
            app_cursor, organization_id, worker_id, "Testi", "Asiakas"
        )
        assert get_profile_type(app_cursor, client_id) == "person"

        person_id = insert_client_with_profile(
            app_cursor, organization_id, worker_id, "person"
        )
        assert get_profile_type(app_cursor, person_id) == "person"

        with pytest.raises(psycopg.errors.CheckViolation):
            insert_client_with_profile(app_cursor, organization_id, worker_id, "alias")

        assert_postgres_error(
            app_cursor, psycopg.errors.CheckViolation,
            "UPDATE clients SET profile_type = 'alias' WHERE id = %s", (client_id,),
        )

        forbidden_sql = [
            "ALTER TABLE clients DROP CONSTRAINT chk_clients_profile_type",
            "ALTER TABLE clients ALTER COLUMN profile_type DROP NOT NULL",
            "ALTER TABLE clients ALTER COLUMN profile_type SET DEFAULT 'alias'",
            "ALTER TABLE clients ALTER COLUMN profile_type TYPE VARCHAR(20)",
            "ALTER TABLE clients DROP COLUMN profile_type",
        ]

        for statement in forbidden_sql:
            assert_postgres_error(
                app_cursor, psycopg.errors.InsufficientPrivilege, statement
            )

    # Nothing of the schema changed and no alias row exists
    v026_customer_profile_type.validate(cursor)
    cursor.execute("SELECT profile_type, COUNT(*) FROM clients GROUP BY profile_type")
    assert cursor.fetchall() == [("person", 2)]
