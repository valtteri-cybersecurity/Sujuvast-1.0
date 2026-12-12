"""The unregistered F-R04 migration v026 (DSQL-LITE-02A).

v026 installs the objects of the activation verifier candidate as a numbered
migration. These tests check both owner states of v024 (inert and an
installed definer role), that a failure leaves nothing behind, that the
registered checks refuse the new state until registration updates them, and
that neither v025 nor v026 is registered.
"""

from secrets import token_hex

import psycopg
import pytest

from carelog.database import postgres_migrate
from carelog.database.postgres_migrations import activation_verifier_contract as contract
from carelog.database.postgres_migrations import v026_activation_verifier as v026
from tests.test_auth_runtime_roles import runtime_roles  # noqa: F401


def count_definer_functions(cursor):
    cursor.execute("""
        SELECT count(*)
        FROM pg_proc AS p
        JOIN pg_namespace AS n ON n.oid = p.pronamespace
        WHERE n.nspname = 'carelog_definer'
    """)
    return cursor.fetchone()[0]


def bindings_exist(cursor):
    cursor.execute("SELECT to_regclass('public.activation_authenticator_bindings')")
    return cursor.fetchone()[0] is not None


def test_neither_version_25_nor_version_26_is_registered():
    versions = []
    for version, table, upgrade in postgres_migrate.MIGRATIONS:
        versions.append(version)

    assert max(versions) == 24
    assert 25 not in versions
    assert 26 not in versions


def test_the_inert_upgrade_adds_exactly_the_candidate_objects(migrated_cursor):
    cursor = migrated_cursor
    before = count_definer_functions(cursor)

    v026.upgrade(cursor)

    assert bindings_exist(cursor)
    assert count_definer_functions(cursor) == before + len(contract.DEFINITIONS)
    # The candidate check knows the functions and accepts the inert owner,
    # with no grant to PUBLIC or anybody else
    postgres_migrate.validate_definer_functions(cursor, verifier_mfa=True)


def test_the_registered_check_refuses_the_new_functions_until_registration(migrated_cursor):
    cursor = migrated_cursor
    v026.upgrade(cursor)

    with pytest.raises(RuntimeError):
        postgres_migrate.validate_definer_functions(cursor)


def test_the_upgrade_gives_the_new_functions_the_installed_definer_role(
    migrated_cursor, runtime_roles  # noqa: F811
):
    # create_role makes the definer role of the installation and moves the
    # v024 functions to it, as install.sh does
    cursor = migrated_cursor
    owner, create_role = runtime_roles
    activation_role, connect = create_role("activation")
    definer_role = create_role.definer_roles[0]

    v026.upgrade(cursor)

    postgres_migrate.validate_definer_functions(
        cursor, definer_role=definer_role, verifier_mfa=True
    )
    cursor.execute("""
        SELECT DISTINCT o.rolname
        FROM pg_proc AS p
        JOIN pg_namespace AS n ON n.oid = p.pronamespace
        JOIN pg_roles AS o ON o.oid = p.proowner
        WHERE n.nspname = 'carelog_definer'
    """)
    assert cursor.fetchall() == [(definer_role,)]
    # The temporary CREATE on the schema is taken back
    cursor.execute(
        "SELECT has_schema_privilege(%s, 'carelog_definer', 'CREATE')", (definer_role,)
    )
    assert cursor.fetchone()[0] is False
    # Nobody is granted EXECUTE by the migration, not even the runtime role
    for name, parameters, argument_types, return_type, body in contract.DEFINITIONS:
        cursor.execute(
            "SELECT has_function_privilege(%s, %s, 'EXECUTE')",
            (activation_role, "carelog_definer." + name + "(" + argument_types + ")"),
        )
        assert cursor.fetchone()[0] is False


def test_an_existing_binding_table_stops_the_upgrade_and_leaves_nothing(migrated_cursor):
    cursor = migrated_cursor
    before = count_definer_functions(cursor)

    with pytest.raises(RuntimeError) as raised:
        with cursor.connection.transaction():
            cursor.execute("CREATE TABLE public.activation_authenticator_bindings (id int)")
            v026.upgrade(cursor)

    assert str(raised.value) == v026.BINDINGS_EXIST_ERROR

    assert not bindings_exist(cursor)
    assert count_definer_functions(cursor) == before


def test_a_failure_in_the_middle_rolls_back_every_object(migrated_cursor):
    # The second function exists already, so only the upgrade itself can
    # raise DuplicateFunction, after the table and the first function: all of
    # them are rolled back with the migration transaction
    cursor = migrated_cursor
    before = count_definer_functions(cursor)
    name, parameters, argument_types, return_type, body = contract.DEFINITIONS[1]

    with pytest.raises(psycopg.errors.DuplicateFunction):
        with cursor.connection.transaction():
            cursor.execute(
                "CREATE FUNCTION carelog_definer." + name + "(" + argument_types + ") "
                "RETURNS " + return_type + " LANGUAGE sql "
                "AS 'SELECT NULL::" + return_type + "'"
            )
            v026.upgrade(cursor)

    assert not bindings_exist(cursor)
    assert count_definer_functions(cursor) == before


def test_a_missing_v024_function_stops_the_upgrade(migrated_cursor):
    cursor = migrated_cursor

    with pytest.raises(RuntimeError) as raised:
        with cursor.connection.transaction():
            cursor.execute(
                "ALTER FUNCTION carelog_definer.redeem_invitation"
                "(bytea, text, text, bytea, integer) RENAME TO moved_redeem_invitation"
            )
            v026.upgrade(cursor)

    assert str(raised.value) == v026.OWNER_MISSING_ERROR
    assert not bindings_exist(cursor)


@pytest.mark.parametrize("attributes", ["LOGIN", "NOLOGIN CREATEDB", "NOLOGIN BYPASSRLS"])
def test_an_owner_that_is_no_plain_nologin_role_stops_the_upgrade(migrated_cursor, attributes):
    # The role and the owner change are inside the rolled back transaction,
    # so nothing stays on the shared test server
    cursor = migrated_cursor
    before = count_definer_functions(cursor)
    role = "carelog_test_v026_owner_" + token_hex(8)

    with pytest.raises(RuntimeError) as raised:
        with cursor.connection.transaction():
            cursor.execute("CREATE ROLE " + role + " " + attributes)
            cursor.execute(
                "ALTER FUNCTION carelog_definer.redeem_invitation"
                "(bytea, text, text, bytea, integer) OWNER TO " + role
            )
            v026.upgrade(cursor)

    assert str(raised.value) == v026.OWNER_UNKNOWN_ERROR
    assert not bindings_exist(cursor)
    assert count_definer_functions(cursor) == before
    cursor.execute("SELECT count(*) FROM pg_roles WHERE rolname = %s", (role,))
    assert cursor.fetchone()[0] == 0


def test_the_migration_does_not_import_the_permission_or_migration_modules():
    # Registration must not create an import cycle
    with open(v026.__file__, encoding="utf-8") as source_file:
        source = source_file.read()

    assert "import postgres_migrate" not in source
    assert "import postgres_permissions" not in source
    assert "from carelog.database.postgres_migrate " not in source
    assert "from carelog.database.postgres_permissions " not in source
