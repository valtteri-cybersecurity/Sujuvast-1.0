"""The registered F-R04 migration v025 (SEC-V1-04F).

v025 installs the objects of the activation verifier boundary. These tests
check the numbering (F-R04 is v025, PROFILE stays unregistered as v026), a
fresh installation, the upgrade of a v024 database in the inert state and in
an installed state with the legacy activation grants, the repeated run,
that a failure leaves nothing behind, and that nobody is granted EXECUTE by
the migration itself.
"""

from secrets import token_hex

import psycopg
import pytest
from psycopg import sql

from carelog.database import postgres_migrate
from carelog.database import postgres_permissions
from carelog.database.postgres_migrations import activation_verifier_contract as contract
from carelog.database.postgres_migrations import v025_activation_verifier as v025
from carelog.database.postgres_migrations import v028_documented_invitations as v028
from carelog.database.postgres_migrations import documented_invitation_sql
from tests.postgres_helpers import drop_definer_role
from tests.postgres_helpers import set_token_logging_settings
from tests.test_postgres_migrate import build_database_until

# The legacy grants of the activation login before v025: table privileges
# (F-05) and EXECUTE on the legacy acceptance and completion (F-03).
LEGACY_TABLE_GRANTS = (
    "GRANT SELECT (id, email, is_active, lifecycle_state) ON users TO {}",
    "GRANT SELECT (id, kind, organization_id, email_key, role, token_digest) "
    "ON invitations TO {}",
)
LEGACY_FUNCTIONS = (contract.LEGACY_ACCEPTANCE, contract.LEGACY_COMPLETION)

# F-R04: the verifier login of production is LOGIN NOINHERIT, and the
# registered check and grant refuse an inheriting one with this text.
VERIFIER_ATTRIBUTES = "LOGIN NOINHERIT"
NOINHERIT_ERROR = "Runtime account must be a NOINHERIT login. Manual review required"
LEGACY_ACCEPTANCE_ERROR = (
    "Runtime account has excessive privilege: EXECUTE on accept_invitation. "
    "Manual review required"
)
MISSING_FUNCTION_PREFIX = "Missing definer function: "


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


def signature_text(function):
    name, argument_types = function
    return "carelog_definer." + name + "(" + argument_types + ")"


def can_execute(cursor, role, function):
    cursor.execute(
        "SELECT has_function_privilege(%s, %s, 'EXECUTE')", (role, signature_text(function))
    )
    return cursor.fetchone()[0]


def table_privilege_count(cursor, role):
    cursor.execute("""
        SELECT count(*)
        FROM information_schema.column_privileges
        WHERE grantee = %s AND table_schema = 'public'
    """, (role,))
    columns = cursor.fetchone()[0]
    cursor.execute("""
        SELECT count(*)
        FROM information_schema.table_privileges
        WHERE grantee = %s AND table_schema = 'public'
    """, (role,))
    return columns + cursor.fetchone()[0]


def role_inherits(cursor, role):
    cursor.execute("SELECT rolinherit FROM pg_roles WHERE rolname = %s", (role,))
    return cursor.fetchone()[0]


def has_definer_schema_usage(cursor, role):
    cursor.execute(
        "SELECT has_schema_privilege(%s, 'carelog_definer', 'USAGE')", (role,)
    )
    return cursor.fetchone()[0]


def upgrade_to_head(cursor, definer_role, owner):
    # The migration, then the definer step of install.sh
    with cursor.connection.transaction():
        v025.upgrade(cursor)
        postgres_migrate.record_migration(cursor, 25)
        v028.upgrade(cursor)
        postgres_migrate.record_migration(cursor, 28)
    postgres_permissions.grant_definer_permissions(cursor, definer_role, owner)


@pytest.fixture
def v024_database(postgres_cursor, connect_to_test_postgres):
    # A database as the release with v024 left it, and the roles of an
    # installation on it. Roles are shared by the whole server: random
    # names, removed after the test.
    cursor = postgres_cursor
    cursor.connection.autocommit = False
    build_database_until(cursor, 24)
    cursor.connection.commit()
    cursor.execute("SELECT current_user")
    owner = cursor.fetchone()[0]
    admin_connection = connect_to_test_postgres(autocommit=True)
    created = []
    definer_roles = []

    def create_login(prefix, attributes="LOGIN"):
        # attributes is a constant of the tests. The verifier login of
        # production is LOGIN NOINHERIT (F-R04).
        role = "carelog_test_" + prefix + "_" + token_hex(6)
        admin_connection.execute(
            sql.SQL("CREATE ROLE {} " + attributes).format(sql.Identifier(role))
        )
        created.append(role)
        set_token_logging_settings(admin_connection, role)
        return role

    def create_v024_definer_role(monkeypatch):
        # install.sh of the v024 release: only the three functions and the
        # privileges of v024
        role = "carelog_test_actdefiner_" + token_hex(6)
        admin_connection.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(role)))
        admin_connection.execute(
            sql.SQL("GRANT {} TO {} WITH INHERIT TRUE, SET TRUE").format(
                sql.Identifier(role), sql.Identifier(owner)
            )
        )
        definer_roles.append(role)
        with monkeypatch.context() as patch:
            patch.setattr(
                postgres_permissions, "DEFINER_FUNCTIONS",
                postgres_permissions.V024_DEFINER_FUNCTIONS,
            )
            patch.setattr(
                postgres_permissions, "DEFINER_PRIVILEGES",
                postgres_permissions.V024_DEFINER_PRIVILEGES,
            )
            postgres_permissions.grant_definer_permissions(cursor, role, owner)
        postgres_permissions.check_definer_permissions(
            cursor, role, owner, version=postgres_migrate.DEFINER_FUNCTIONS_VERSION
        )
        cursor.connection.commit()
        return role

    yield cursor, owner, create_login, create_v024_definer_role

    # Each cleanup statement commits at once, so the roles can be dropped
    cursor.connection.rollback()
    cursor.connection.autocommit = True
    for role in created:
        cursor.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
        admin_connection.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))
    for role in definer_roles:
        drop_definer_role(admin_connection, cursor, role, owner)
    admin_connection.close()


def test_f_r04_is_version_25_and_profile_is_version_26():
    versions = []
    upgrades = []
    for version, table, upgrade in postgres_migrate.MIGRATIONS:
        versions.append(version)
        upgrades.append(upgrade)

    assert max(versions) == 29
    assert versions[-5:] == [25, 26, 27, 28, 29]
    assert upgrades[-5:] == [
        v025.upgrade,
        postgres_migrate.v026_customer_profile_type.upgrade,
        postgres_migrate.profile_grants_candidate.upgrade,
        v028.upgrade,
        postgres_migrate.v029_profile_grant_guard.upgrade,
    ]
    assert 27 in versions
    assert 26 in versions
    assert postgres_migrate.ACTIVATION_VERIFIER_VERSION == 25


def test_a_fresh_installation_has_the_objects_inert(migrated_cursor):
    cursor = migrated_cursor

    assert bindings_exist(cursor)
    assert count_definer_functions(cursor) == len(postgres_permissions.PROFILE_GRANT_GUARD_FUNCTIONS)
    assert count_definer_functions(cursor) == 13
    # The owner of the tables owns every function, nobody else may execute
    postgres_migrate.validate_definer_functions(cursor)


def test_v029_validator_refuses_a_missing_profile_guard(migrated_cursor):
    cursor = migrated_cursor
    cursor.execute(
        "DROP FUNCTION carelog_definer.lock_organization_profile_guards(bigint)"
    )
    with pytest.raises(
        RuntimeError,
        match="Missing definer function: lock_organization_profile_guards",
    ):
        postgres_migrate.validate_definer_functions(cursor)


def test_the_check_of_a_v024_history_still_expects_only_the_three_functions(
    v024_database,
):
    cursor, owner, create_login, create_v024_definer_role = v024_database

    postgres_migrate.validate_definer_functions(
        cursor, version=postgres_migrate.DEFINER_FUNCTIONS_VERSION
    )
    # The check of the latest version refuses the old schema, because a
    # function of v025 is missing (not for any other reason)
    with pytest.raises(RuntimeError) as raised:
        postgres_migrate.validate_definer_functions(cursor)

    message = str(raised.value)
    assert message.startswith(MISSING_FUNCTION_PREFIX)
    v025_names = []
    for name, argument_types in contract.FUNCTIONS:
        v025_names.append(name)
    assert message[len(MISSING_FUNCTION_PREFIX):] in v025_names


def test_the_inert_upgrade_from_v024_adds_exactly_the_verifier_objects(v024_database):
    cursor, owner, create_login, create_v024_definer_role = v024_database
    before = count_definer_functions(cursor)

    with cursor.connection.transaction():
        v025.upgrade(cursor)
        postgres_migrate.record_migration(cursor, 25)

    assert bindings_exist(cursor)
    assert count_definer_functions(cursor) == before + len(contract.DEFINITIONS) == 10
    applied = postgres_migrate.get_applied_versions(cursor)
    assert applied == set(range(1, 26))
    postgres_migrate.validate_schema(cursor, applied)


def test_the_upgrade_of_an_installation_closes_f_03_and_f_05(v024_database, monkeypatch):
    # The real upgrade path: a v024 installation whose activation login holds
    # the legacy grants, then the migration, then install.sh
    cursor, owner, create_login, create_v024_definer_role = v024_database
    definer_role = create_v024_definer_role(monkeypatch)
    activation = create_login("activation")
    verifier = create_login("verifier", VERIFIER_ATTRIBUTES)
    for template in LEGACY_TABLE_GRANTS:
        cursor.execute(sql.SQL(template).format(sql.Identifier(activation)))
    cursor.execute(
        sql.SQL("GRANT USAGE ON SCHEMA carelog_definer TO {}").format(sql.Identifier(activation))
    )
    for function in LEGACY_FUNCTIONS:
        cursor.execute(
            sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(
                postgres_permissions.get_function_signature(*function),
                sql.Identifier(activation),
            )
        )
    cursor.connection.commit()
    assert can_execute(cursor, activation, contract.LEGACY_ACCEPTANCE)
    assert table_privilege_count(cursor, activation) > 0

    # The migration: the new functions get the installed definer role
    with cursor.connection.transaction():
        v025.upgrade(cursor)
        postgres_migrate.record_migration(cursor, 25)
    postgres_migrate.validate_schema(
        cursor, postgres_migrate.get_applied_versions(cursor), definer_role=definer_role
    )
    # The migration grants nobody anything
    for name, argument_types in contract.FUNCTIONS:
        assert not can_execute(cursor, activation, (name, argument_types))
        assert not can_execute(cursor, verifier, (name, argument_types))

    # Exercise the v025 grants still present at the actual upgrade boundary.
    for role, functions in ((activation, contract.ACTIVATION_FUNCTIONS), (verifier, contract.VERIFIER_FUNCTIONS)):
        for function in functions:
            cursor.execute(
                sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(
                    postgres_permissions.get_function_signature(*function), sql.Identifier(role),
                )
            )
    with cursor.connection.transaction():
        v028.upgrade(cursor)
        postgres_migrate.record_migration(cursor, 28)
    postgres_migrate.validate_schema(
        cursor, postgres_migrate.get_applied_versions(cursor), definer_role=definer_role
    )
    for role in (activation, verifier):
        for function in postgres_permissions.DEFINER_FUNCTIONS:
            if function[0] in v028.PRIVATE_FUNCTIONS or function[0] in (
                "redeem_documented_invitation", "accept_documented_invitation"
            ):
                assert not can_execute(cursor, role, function)

    # install.sh: the definer role first, then every runtime login is reset
    postgres_permissions.grant_definer_permissions(cursor, definer_role, owner)
    postgres_permissions.grant_runtime_permissions(cursor, activation, owner, "activation")
    postgres_permissions.grant_runtime_permissions(
        cursor, verifier, owner, "activation_verifier"
    )
    cursor.connection.commit()

    # F-03: nobody executes the legacy acceptance or completion
    for function in LEGACY_FUNCTIONS:
        assert not can_execute(cursor, activation, function)
        assert not can_execute(cursor, verifier, function)
    # F-05: no table privilege of either login
    assert table_privilege_count(cursor, activation) == 0
    assert table_privilege_count(cursor, verifier) == 0
    for function in documented_invitation_sql.ACTIVATION_FUNCTIONS:
        assert can_execute(cursor, activation, function)
        assert not can_execute(cursor, verifier, function)
    for function in documented_invitation_sql.VERIFIER_FUNCTIONS:
        assert can_execute(cursor, verifier, function)
        assert not can_execute(cursor, activation, function)
    # The exact registered checks of install.sh accept the result
    postgres_permissions.check_definer_permissions(
        cursor,
        definer_role,
        owner,
        (activation, verifier),
        version=postgres_migrate.DOCUMENTED_INVITATIONS_VERSION,
    )
    postgres_permissions.check_runtime_permissions(
        cursor, activation, "activation", definer_role=definer_role,
        definer_version=postgres_migrate.DOCUMENTED_INVITATIONS_VERSION
    )
    postgres_permissions.check_runtime_permissions(
        cursor, verifier, "activation_verifier", definer_role=definer_role,
        definer_version=postgres_migrate.DOCUMENTED_INVITATIONS_VERSION
    )

    # A second run of install.sh changes nothing (idempotent)
    postgres_permissions.grant_definer_permissions(cursor, definer_role, owner)
    postgres_permissions.grant_runtime_permissions(cursor, activation, owner, "activation")
    postgres_permissions.grant_runtime_permissions(
        cursor, verifier, owner, "activation_verifier"
    )
    cursor.connection.commit()
    postgres_permissions.check_definer_permissions(
        cursor,
        definer_role,
        owner,
        (activation, verifier),
        version=postgres_migrate.DOCUMENTED_INVITATIONS_VERSION,
    )
    postgres_permissions.check_runtime_permissions(
        cursor, activation, "activation", definer_role=definer_role,
        definer_version=postgres_migrate.DOCUMENTED_INVITATIONS_VERSION
    )


def test_the_registered_check_refuses_a_legacy_grant_left_on_the_activation_login(
    v024_database, monkeypatch
):
    cursor, owner, create_login, create_v024_definer_role = v024_database
    definer_role = create_v024_definer_role(monkeypatch)
    activation = create_login("activation")
    with cursor.connection.transaction():
        v025.upgrade(cursor)
        postgres_migrate.record_migration(cursor, 25)
        v028.upgrade(cursor)
        postgres_migrate.record_migration(cursor, 28)
    postgres_permissions.grant_definer_permissions(cursor, definer_role, owner)
    postgres_permissions.grant_runtime_permissions(cursor, activation, owner, "activation")
    cursor.execute(
        sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(
            postgres_permissions.get_function_signature(*contract.LEGACY_ACCEPTANCE),
            sql.Identifier(activation),
        )
    )

    # Refused exactly for the legacy EXECUTE grant
    with pytest.raises(RuntimeError) as raised:
        postgres_permissions.check_runtime_permissions(
            cursor,
            activation,
            "activation",
            definer_role=definer_role,
            definer_version=postgres_migrate.DOCUMENTED_INVITATIONS_VERSION,
        )
    assert str(raised.value) == LEGACY_ACCEPTANCE_ERROR
    cursor.connection.rollback()


def test_an_inheriting_verifier_gets_no_grant_and_is_refused_by_the_registered_check(
    v024_database, monkeypatch
):
    # F-R04: install.sh grants and then checks in one transaction
    # (apply_runtime_permissions), which is rolled back on any failure. The
    # grant itself refuses an inheriting verifier before any statement, so
    # such a login never gets the verifier functions. The activation login
    # keeps the default INHERIT and is still accepted.
    cursor, owner, create_login, create_v024_definer_role = v024_database
    definer_role = create_v024_definer_role(monkeypatch)
    activation = create_login("activation")
    verifier = create_login("verifier", "LOGIN INHERIT")
    upgrade_to_head(cursor, definer_role, owner)
    postgres_permissions.grant_runtime_permissions(cursor, activation, owner, "activation")
    cursor.connection.commit()
    assert role_inherits(cursor, activation) is True
    assert role_inherits(cursor, verifier) is True

    with pytest.raises(RuntimeError) as raised:
        postgres_permissions.grant_runtime_permissions(
            cursor, verifier, owner, "activation_verifier"
        )
    assert str(raised.value) == NOINHERIT_ERROR

    # Nothing was granted to the inheriting login
    assert len(postgres_permissions.DEFINER_FUNCTIONS) == 12
    for function in postgres_permissions.DEFINER_FUNCTIONS:
        assert not can_execute(cursor, verifier, function)
    assert not has_definer_schema_usage(cursor, verifier)
    assert table_privilege_count(cursor, verifier) == 0

    with pytest.raises(RuntimeError) as raised:
        postgres_permissions.check_runtime_permissions(
            cursor,
            verifier,
            "activation_verifier",
            definer_role=definer_role,
            definer_version=postgres_migrate.DOCUMENTED_INVITATIONS_VERSION,
        )
    assert str(raised.value) == NOINHERIT_ERROR

    # Only the verifier must be NOINHERIT: the inheriting activation login
    # passes the same registered check
    postgres_permissions.check_runtime_permissions(
        cursor,
        activation,
        "activation",
        definer_role=definer_role,
        definer_version=postgres_migrate.DOCUMENTED_INVITATIONS_VERSION,
    )
    cursor.connection.rollback()


def test_the_registered_check_refuses_a_verifier_that_was_made_inheriting(
    v024_database, monkeypatch
):
    # A NOINHERIT verifier is granted and accepted. An administrator later
    # makes it INHERIT: the check and a new grant run refuse it, and the
    # refused grant changes nothing. NOINHERIT again: accepted again.
    cursor, owner, create_login, create_v024_definer_role = v024_database
    definer_role = create_v024_definer_role(monkeypatch)
    verifier = create_login("verifier", VERIFIER_ATTRIBUTES)
    upgrade_to_head(cursor, definer_role, owner)
    postgres_permissions.grant_runtime_permissions(
        cursor, verifier, owner, "activation_verifier"
    )
    cursor.connection.commit()
    assert role_inherits(cursor, verifier) is False
    postgres_permissions.check_runtime_permissions(
        cursor,
        verifier,
        "activation_verifier",
        definer_role=definer_role,
        definer_version=postgres_migrate.DOCUMENTED_INVITATIONS_VERSION,
    )

    cursor.execute(sql.SQL("ALTER ROLE {} INHERIT").format(sql.Identifier(verifier)))
    assert role_inherits(cursor, verifier) is True

    with pytest.raises(RuntimeError) as raised:
        postgres_permissions.check_runtime_permissions(
            cursor,
            verifier,
            "activation_verifier",
            definer_role=definer_role,
            definer_version=postgres_migrate.DOCUMENTED_INVITATIONS_VERSION,
        )
    assert str(raised.value) == NOINHERIT_ERROR

    with pytest.raises(RuntimeError) as raised:
        postgres_permissions.grant_runtime_permissions(
            cursor, verifier, owner, "activation_verifier"
        )
    assert str(raised.value) == NOINHERIT_ERROR
    # The refused grant ran no statement: the earlier grants are unchanged
    for function in documented_invitation_sql.VERIFIER_FUNCTIONS:
        assert can_execute(cursor, verifier, function)
    assert has_definer_schema_usage(cursor, verifier)

    cursor.execute(sql.SQL("ALTER ROLE {} NOINHERIT").format(sql.Identifier(verifier)))
    postgres_permissions.check_runtime_permissions(
        cursor,
        verifier,
        "activation_verifier",
        definer_role=definer_role,
        definer_version=postgres_migrate.DOCUMENTED_INVITATIONS_VERSION,
    )
    cursor.connection.rollback()


def test_an_existing_binding_table_stops_the_upgrade_and_leaves_nothing(v024_database):
    cursor, owner, create_login, create_v024_definer_role = v024_database
    before = count_definer_functions(cursor)

    with pytest.raises(RuntimeError) as raised:
        with cursor.connection.transaction():
            cursor.execute("CREATE TABLE public.activation_authenticator_bindings (id int)")
            v025.upgrade(cursor)

    assert str(raised.value) == v025.BINDINGS_EXIST_ERROR
    assert not bindings_exist(cursor)
    assert count_definer_functions(cursor) == before


def test_a_failure_in_the_middle_rolls_back_every_object(v024_database):
    # The second function exists already, so only the upgrade itself can
    # raise DuplicateFunction, after the table and the first function: all of
    # them are rolled back with the migration transaction
    cursor, owner, create_login, create_v024_definer_role = v024_database
    before = count_definer_functions(cursor)
    name, parameters, argument_types, return_type, body = contract.DEFINITIONS[1]

    with pytest.raises(psycopg.errors.DuplicateFunction):
        with cursor.connection.transaction():
            cursor.execute(
                "CREATE FUNCTION carelog_definer." + name + "(" + argument_types + ") "
                "RETURNS " + return_type + " LANGUAGE sql "
                "AS 'SELECT NULL::" + return_type + "'"
            )
            assert count_definer_functions(cursor) == before + 1
            v025.upgrade(cursor)

    assert not bindings_exist(cursor)
    assert count_definer_functions(cursor) == before


def test_a_missing_v024_function_stops_the_upgrade(v024_database):
    cursor, owner, create_login, create_v024_definer_role = v024_database

    with pytest.raises(RuntimeError) as raised:
        with cursor.connection.transaction():
            cursor.execute(
                "ALTER FUNCTION carelog_definer.redeem_invitation"
                "(bytea, text, text, bytea, integer) RENAME TO moved_redeem_invitation"
            )
            v025.upgrade(cursor)

    assert str(raised.value) == v025.OWNER_MISSING_ERROR
    assert not bindings_exist(cursor)


@pytest.mark.parametrize("attributes", ["LOGIN", "NOLOGIN CREATEDB", "NOLOGIN BYPASSRLS"])
def test_an_owner_that_is_no_plain_nologin_role_stops_the_upgrade(v024_database, attributes):
    # The role and the owner change are inside the rolled back transaction,
    # so nothing stays on the shared test server
    cursor, owner, create_login, create_v024_definer_role = v024_database
    before = count_definer_functions(cursor)
    role = "carelog_test_v025_owner_" + token_hex(8)

    with pytest.raises(RuntimeError) as raised:
        with cursor.connection.transaction():
            cursor.execute("CREATE ROLE " + role + " " + attributes)
            cursor.execute(
                "ALTER FUNCTION carelog_definer.redeem_invitation"
                "(bytea, text, text, bytea, integer) OWNER TO " + role
            )
            v025.upgrade(cursor)

    assert str(raised.value) == v025.OWNER_UNKNOWN_ERROR
    assert not bindings_exist(cursor)
    assert count_definer_functions(cursor) == before
    cursor.execute("SELECT count(*) FROM pg_roles WHERE rolname = %s", (role,))
    assert cursor.fetchone()[0] == 0


def test_the_migration_does_not_import_the_permission_or_migration_modules():
    # The migration list imports this module: no import cycle
    with open(v025.__file__, encoding="utf-8") as source_file:
        source = source_file.read()

    assert "import postgres_migrate" not in source
    assert "import postgres_permissions" not in source
    assert "from carelog.database.postgres_migrate " not in source
    assert "from carelog.database.postgres_permissions " not in source
