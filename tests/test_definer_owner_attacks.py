from secrets import token_hex

import psycopg
import pytest
from psycopg import sql

from carelog.database import postgres_migrate, postgres_permissions
from tests.postgres_helpers import (
    create_definer_role,
    drop_definer_role,
    set_token_logging_settings,
)


# SEC-V1-04C attack and regression tests for finding F-04C: the checks of the
# owner of the SECURITY DEFINER functions must accept only the table
# owner (the inert state, migration validation only) or exactly the expected
# definer role, never any other NOLOGIN role without attributes.
#
# Group A calls the checks with the production default (no definer_role): a
# random fixture owner is never carelog_activation_definer, so both checks must
# refuse it. Group B binds the checks to the fixture role with definer_role=.
# Group C guards that the activation account cannot take over the functions.
#
# Every role has a random carelog_test_ name, because roles belong to the whole
# test server. All ownership changes happen only inside the per-test database,
# and every role is dropped by the fixture finalizer.

ACTIVATION = "activation"
# Every definer function: the three of v024 and the seven of v025.
FUNCTION_COUNT = len(postgres_permissions.DEFINER_FUNCTIONS)


class DefinerEnvironment:
    # The disposable roles of one test: the table owner (the account of the
    # test cursor), the fixture definer role that owns the functions, a
    # login role with the activation capability, and any extra roles that a
    # test creates. cleanup() removes every role that was created.

    def __init__(self, cursor, admin_connection, database, owner):
        self.cursor = cursor
        self.admin_connection = admin_connection
        self.database = database
        self.owner = owner
        self.definer_role = None
        self.runtime_role = None
        self.runtime_password = None
        self.extra_roles = []

    def create_extra_role(self, name=None):
        # A NOLOGIN role without attributes. The table owner becomes a member
        # (INHERIT and SET), so it can give functions to the role, as it does
        # for the real definer role.
        if name is None:
            name = f"carelog_test_actother_{token_hex(6)}"

        assert name.startswith("carelog_test_")
        self.admin_connection.execute(
            sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(name))
        )
        self.extra_roles.append(name)
        self.admin_connection.execute(
            sql.SQL("GRANT {} TO {} WITH INHERIT TRUE, SET TRUE").format(
                sql.Identifier(name), sql.Identifier(self.owner)
            )
        )
        return name

    def give_functions(self, new_owner, indexes=None):
        # Gives the listed definer functions (indexes into DEFINER_FUNCTIONS,
        # all of them when none are listed: the v024 functions and the v025
        # functions of the activation verifier) to new_owner. PostgreSQL needs CREATE on the schema for the new
        # owner, so it is granted only for the change and revoked at once.
        schema = sql.Identifier(postgres_permissions.DEFINER_SCHEMA)
        role = sql.Identifier(new_owner)
        if indexes is None:
            indexes = range(len(postgres_permissions.DEFINER_FUNCTIONS))

        for index in indexes:
            name, argument_types = postgres_permissions.DEFINER_FUNCTIONS[index]
            signature = postgres_permissions.get_function_signature(name, argument_types)
            self.cursor.execute(sql.SQL("GRANT CREATE ON SCHEMA {} TO {}").format(schema, role))
            self.cursor.execute(
                sql.SQL("ALTER FUNCTION {} OWNER TO {}").format(signature, role)
            )
            self.cursor.execute(
                sql.SQL("REVOKE CREATE ON SCHEMA {} FROM {}").format(schema, role)
            )

    def function_owners(self):
        owners = []

        for name, argument_types in postgres_permissions.DEFINER_FUNCTIONS:
            owners.append(
                postgres_permissions.get_definer_function_owner(
                    self.cursor, name, argument_types
                )
            )

        return owners

    def admin_is_superuser(self):
        self.cursor.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
        return self.cursor.fetchone()[0]

    def connect_as_runtime_role(self, connect_to_test_postgres):
        return connect_to_test_postgres(
            database=self.database,
            user=self.runtime_role,
            password=self.runtime_password,
            autocommit=True,
        )

    def cleanup(self):
        # Every step runs even if an earlier one fails. The first error is
        # raised at the end, so a problem is never hidden.
        first_error = None
        steps = []

        for role in self.extra_roles:
            steps.append((self.drop_extra_role, role))

        if self.runtime_role is not None:
            steps.append((self.drop_runtime_role, self.runtime_role))

        if self.definer_role is not None:
            steps.append((self.drop_definer, self.definer_role))

        for step, role in steps:
            try:
                step(role)
            except Exception as error:
                if first_error is None:
                    first_error = error

        if first_error is not None:
            raise first_error

    def drop_extra_role(self, role):
        identifier = sql.Identifier(role)
        self.cursor.execute(
            sql.SQL("REASSIGN OWNED BY {} TO {}").format(
                identifier, sql.Identifier(self.owner)
            )
        )
        self.cursor.execute(sql.SQL("DROP OWNED BY {}").format(identifier))
        self.admin_connection.execute(
            sql.SQL("DROP ROLE IF EXISTS {}").format(identifier)
        )

    def drop_runtime_role(self, role):
        identifier = sql.Identifier(role)
        self.cursor.execute(
            sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {}").format(identifier)
        )
        self.cursor.execute(
            sql.SQL("REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {}").format(identifier)
        )
        self.cursor.execute(sql.SQL("REVOKE ALL ON SCHEMA public FROM {}").format(identifier))
        self.cursor.execute(sql.SQL("DROP OWNED BY {}").format(identifier))
        self.admin_connection.execute(
            sql.SQL("DROP ROLE IF EXISTS {}").format(identifier)
        )

    def drop_definer(self, role):
        drop_definer_role(self.admin_connection, self.cursor, role, self.owner)


@pytest.fixture
def definer_env(migrated_cursor, connect_to_test_postgres):
    # A migrated test database whose definer functions are owned by a random
    # NOLOGIN, attribute-free definer role (the normal test setup), with a
    # random login role that may execute them (the activation capability).
    database = migrated_cursor.connection.info.dbname
    assert database.startswith("carelog_test_")

    migrated_cursor.execute("SELECT current_user")
    owner = migrated_cursor.fetchone()[0]

    admin_connection = connect_to_test_postgres(autocommit=True)
    env = DefinerEnvironment(migrated_cursor, admin_connection, database, owner)

    try:
        env.definer_role = create_definer_role(admin_connection, migrated_cursor, owner)

        runtime_role = f"carelog_test_activation_{token_hex(6)}"
        password = token_hex(16)
        admin_connection.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                sql.Identifier(runtime_role), sql.Literal(password)
            )
        )
        env.runtime_role = runtime_role
        env.runtime_password = password

        set_token_logging_settings(admin_connection, runtime_role)
        postgres_permissions.grant_runtime_permissions(
            migrated_cursor, runtime_role, owner, ACTIVATION
        )

        yield env

    finally:
        try:
            env.cleanup()
        finally:
            admin_connection.close()


# The two checks, with and without the explicit definer role. The default call
# is the production call: it never passes definer_role.


def run_migration_check(env, definer_role=None):
    if definer_role is None:
        postgres_migrate.validate_definer_functions(env.cursor)
    else:
        postgres_migrate.validate_definer_functions(env.cursor, definer_role=definer_role)


def run_runtime_check(env, definer_role=None):
    if definer_role is None:
        postgres_permissions.check_runtime_permissions(
            env.cursor, env.runtime_role, ACTIVATION
        )
    else:
        postgres_permissions.check_runtime_permissions(
            env.cursor, env.runtime_role, ACTIVATION, definer_role=definer_role
        )


def assert_both_checks_accept(env, definer_role):
    run_migration_check(env, definer_role)
    run_runtime_check(env, definer_role)


def assert_both_checks_refuse(env, definer_role):
    with pytest.raises(RuntimeError) as migration_error:
        run_migration_check(env, definer_role)

    assert str(migration_error.value) != ""

    with pytest.raises(RuntimeError) as runtime_error:
        run_runtime_check(env, definer_role)

    assert str(runtime_error.value) != ""


def make_similar_names(definer_role):
    # A suffix and a changed word in the middle of the fixture role name
    return {
        "suffix": definer_role + "x",
        "prefix_change": definer_role.replace("actdefiner", "actdefinor"),
    }


# GROUP A: production default, no definer_role. Today these tests FAIL,
# because any NOLOGIN attribute-free owner is accepted (F-04C).


def test_production_default_refuses_fixture_owner_in_migration_validation(definer_env):
    # The owner is a random fixture role, not carelog_activation_definer
    assert definer_env.definer_role != postgres_permissions.DEFINER_ROLE
    assert definer_env.function_owners() == [definer_env.definer_role] * FUNCTION_COUNT

    with pytest.raises(RuntimeError) as error:
        postgres_migrate.validate_definer_functions(definer_env.cursor)

    assert str(error.value) != ""


def test_production_default_refuses_fixture_owner_in_runtime_check(definer_env):
    assert definer_env.definer_role != postgres_permissions.DEFINER_ROLE

    with pytest.raises(RuntimeError) as error:
        postgres_permissions.check_runtime_permissions(
            definer_env.cursor, definer_env.runtime_role, ACTIVATION
        )

    assert str(error.value) != ""


@pytest.mark.parametrize("variant", ("suffix", "prefix_change"))
def test_production_default_refuses_similar_name_owner(definer_env, variant):
    similar = make_similar_names(definer_env.definer_role)[variant]
    assert similar != definer_env.definer_role
    assert similar != postgres_permissions.DEFINER_ROLE

    definer_env.create_extra_role(similar)
    definer_env.give_functions(similar)
    assert definer_env.function_owners() == [similar] * FUNCTION_COUNT

    with pytest.raises(RuntimeError) as migration_error:
        postgres_migrate.validate_definer_functions(definer_env.cursor)

    assert str(migration_error.value) != ""

    with pytest.raises(RuntimeError) as runtime_error:
        postgres_permissions.check_runtime_permissions(
            definer_env.cursor, definer_env.runtime_role, ACTIVATION
        )

    assert str(runtime_error.value) != ""


# GROUP B: explicit binding with definer_role=<fixture role>. Today these
# tests FAIL with TypeError (unexpected keyword argument 'definer_role').


def test_correct_fixture_owner_is_accepted_by_both_checks(definer_env):
    assert_both_checks_accept(definer_env, definer_env.definer_role)


def test_other_random_nologin_owner_is_refused(definer_env):
    assert_both_checks_accept(definer_env, definer_env.definer_role)

    other = definer_env.create_extra_role()
    definer_env.give_functions(other)
    assert definer_env.function_owners() == [other] * FUNCTION_COUNT

    assert_both_checks_refuse(definer_env, definer_env.definer_role)


@pytest.mark.parametrize("variant", ("suffix", "prefix_change"))
def test_similar_name_owner_is_refused(definer_env, variant):
    assert_both_checks_accept(definer_env, definer_env.definer_role)

    similar = make_similar_names(definer_env.definer_role)[variant]
    definer_env.create_extra_role(similar)
    definer_env.give_functions(similar)
    assert definer_env.function_owners() == [similar] * FUNCTION_COUNT

    assert_both_checks_refuse(definer_env, definer_env.definer_role)


@pytest.mark.parametrize(
    "attribute",
    ("CREATEROLE", "CREATEDB", "LOGIN", "BYPASSRLS", "REPLICATION", "SUPERUSER"),
)
def test_correct_name_owner_with_extra_attribute_is_refused(definer_env, attribute):
    # BYPASSRLS, REPLICATION and SUPERUSER can be given only by a superuser.
    # The role is NOLOGIN (except in the LOGIN case), random and dropped by the
    # fixture, so granting them is safe; without a superuser test account the
    # case is skipped.
    if attribute in ("BYPASSRLS", "REPLICATION", "SUPERUSER"):
        if not definer_env.admin_is_superuser():
            pytest.skip("The test account is not a superuser and cannot grant " + attribute)

    assert_both_checks_accept(definer_env, definer_env.definer_role)

    definer_env.cursor.execute(
        sql.SQL("ALTER ROLE {} " + attribute).format(sql.Identifier(definer_env.definer_role))
    )
    assert definer_env.function_owners() == [definer_env.definer_role] * FUNCTION_COUNT

    assert_both_checks_refuse(definer_env, definer_env.definer_role)


@pytest.mark.parametrize(
    "extra_grant",
    (
        "GRANT DELETE ON TABLE users TO {}",
        "GRANT SELECT ON TABLE admin_guard TO {}",
        "GRANT SELECT (display_name) ON TABLE users TO {}",
    ),
)
def test_correct_name_owner_with_extra_table_privilege_is_refused(definer_env, extra_grant):
    # A table privilege, a table DELETE and an extra column beyond the exact
    # DEFINER_PRIVILEGES.
    assert_both_checks_accept(definer_env, definer_env.definer_role)

    definer_env.cursor.execute(
        sql.SQL(extra_grant).format(sql.Identifier(definer_env.definer_role))
    )

    assert_both_checks_refuse(definer_env, definer_env.definer_role)


@pytest.mark.parametrize(
    "direction",
    ("owner_is_member_of_other", "other_is_member_inherit_set", "other_is_member_set_only"),
)
def test_correct_name_owner_with_extra_membership_is_refused(definer_env, direction):
    assert_both_checks_accept(definer_env, definer_env.definer_role)

    other = definer_env.create_extra_role()
    definer = sql.Identifier(definer_env.definer_role)
    other_identifier = sql.Identifier(other)

    if direction == "owner_is_member_of_other":
        # The definer role inherits the rights of another role
        definer_env.cursor.execute(
            sql.SQL("GRANT {} TO {}").format(other_identifier, definer)
        )
    elif direction == "other_is_member_inherit_set":
        # Another role inherits the rights of the definer role and can SET ROLE
        definer_env.cursor.execute(
            sql.SQL("GRANT {} TO {} WITH INHERIT TRUE, SET TRUE").format(
                definer, other_identifier
            )
        )
    else:
        # Another role can only SET ROLE to the definer role
        definer_env.cursor.execute(
            sql.SQL("GRANT {} TO {} WITH INHERIT FALSE, SET TRUE").format(
                definer, other_identifier
            )
        )

    assert_both_checks_refuse(definer_env, definer_env.definer_role)


@pytest.mark.parametrize("index", tuple(range(FUNCTION_COUNT)))
def test_changing_the_owner_of_one_function_is_refused(definer_env, index):
    assert_both_checks_accept(definer_env, definer_env.definer_role)

    other = definer_env.create_extra_role()
    definer_env.give_functions(other, (index,))

    owners = definer_env.function_owners()
    assert owners[index] == other
    assert len(set(owners)) == 2

    assert_both_checks_refuse(definer_env, definer_env.definer_role)


def test_inert_state_is_accepted_by_migration_validation(definer_env):
    # The state right after the migration: the table owner owns the
    # functions and nobody else may execute them.
    assert_both_checks_accept(definer_env, definer_env.definer_role)

    for name, argument_types in postgres_permissions.DEFINER_FUNCTIONS:
        signature = postgres_permissions.get_function_signature(name, argument_types)
        definer_env.cursor.execute(
            sql.SQL("REVOKE ALL ON FUNCTION {} FROM {}").format(
                signature, sql.Identifier(definer_env.runtime_role)
            )
        )

    definer_env.give_functions(definer_env.owner)
    assert definer_env.function_owners() == [definer_env.owner] * FUNCTION_COUNT

    run_migration_check(definer_env, definer_env.definer_role)


def test_inert_state_is_refused_by_the_runtime_check(definer_env):
    assert_both_checks_accept(definer_env, definer_env.definer_role)

    definer_env.give_functions(definer_env.owner)
    assert definer_env.function_owners() == [definer_env.owner] * FUNCTION_COUNT

    with pytest.raises(RuntimeError) as error:
        run_runtime_check(definer_env, definer_env.definer_role)

    assert str(error.value) != ""


# GROUP C: regression guards that pass today. The activation account cannot
# take over, replace or drop the definer functions.


def assert_refused_with_42501(connection, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege) as error:
        connection.execute(statement)

    assert error.value.sqlstate == "42501"


def read_function_acl(env, index):
    name, argument_types = postgres_permissions.DEFINER_FUNCTIONS[index]
    env.cursor.execute(
        """
        SELECT p.proacl::text, md5(p.prosrc)
        FROM pg_proc AS p
        JOIN pg_namespace AS n
          ON n.oid = p.pronamespace
        WHERE n.nspname = %s
          AND p.proname = %s
          AND oidvectortypes(p.proargtypes) = %s
        """,
        (postgres_permissions.DEFINER_SCHEMA, name, argument_types),
    )
    return env.cursor.fetchone()


@pytest.mark.parametrize("target", ("runtime_role", "table_owner", "second_random_role"))
@pytest.mark.parametrize("index", tuple(range(FUNCTION_COUNT)))
def test_activation_account_cannot_alter_the_owner_of_a_function(
    definer_env, connect_to_test_postgres, index, target
):
    # Each target is a separate refused step. The connection is autocommit
    # (see connect_as_runtime_role), so a refusal leaves it usable.
    name, argument_types = postgres_permissions.DEFINER_FUNCTIONS[index]
    signature = postgres_permissions.get_function_signature(name, argument_types)

    if target == "runtime_role":
        new_owner = definer_env.runtime_role
    elif target == "table_owner":
        new_owner = definer_env.owner
    else:
        new_owner = definer_env.create_extra_role()

    before = read_function_acl(definer_env, index)
    connection = definer_env.connect_as_runtime_role(connect_to_test_postgres)

    try:
        assert_refused_with_42501(
            connection,
            sql.SQL("ALTER FUNCTION {} OWNER TO {}").format(
                signature, sql.Identifier(new_owner)
            ),
        )
    finally:
        connection.close()

    assert definer_env.function_owners() == [definer_env.definer_role] * FUNCTION_COUNT
    assert read_function_acl(definer_env, index) == before


@pytest.mark.parametrize("index", tuple(range(FUNCTION_COUNT)))
def test_alter_owner_to_the_current_owner_is_a_harmless_no_op(
    definer_env, connect_to_test_postgres, index
):
    # PostgreSQL skips every permission check when the new owner equals the
    # current owner (AlterObjectOwner_internal), so this statement cannot be a
    # privilege test: it succeeds for any caller and changes nothing. It is
    # asserted only to document that behavior.
    name, argument_types = postgres_permissions.DEFINER_FUNCTIONS[index]
    signature = postgres_permissions.get_function_signature(name, argument_types)
    before = read_function_acl(definer_env, index)
    connection = definer_env.connect_as_runtime_role(connect_to_test_postgres)

    try:
        connection.execute(
            sql.SQL("ALTER FUNCTION {} OWNER TO {}").format(
                signature, sql.Identifier(definer_env.definer_role)
            )
        )
    finally:
        connection.close()

    assert definer_env.function_owners() == [definer_env.definer_role] * FUNCTION_COUNT
    assert read_function_acl(definer_env, index) == before


def test_activation_account_cannot_set_role_to_the_owner(
    definer_env, connect_to_test_postgres
):
    connection = definer_env.connect_as_runtime_role(connect_to_test_postgres)

    try:
        assert_refused_with_42501(
            connection,
            sql.SQL("SET ROLE {}").format(sql.Identifier(definer_env.definer_role)),
        )
        assert_refused_with_42501(
            connection,
            sql.SQL("SET ROLE {}").format(sql.Identifier(definer_env.owner)),
        )
    finally:
        connection.close()


@pytest.mark.parametrize("index", tuple(range(FUNCTION_COUNT)))
def test_activation_account_cannot_replace_or_drop_a_function(
    definer_env, connect_to_test_postgres, index
):
    name, argument_types = postgres_permissions.DEFINER_FUNCTIONS[index]
    signature = postgres_permissions.get_function_signature(name, argument_types)
    connection = definer_env.connect_as_runtime_role(connect_to_test_postgres)

    try:
        assert_refused_with_42501(
            connection,
            sql.SQL(
                "CREATE OR REPLACE FUNCTION {} RETURNS void LANGUAGE sql AS 'SELECT 1'"
            ).format(signature),
        )
        assert_refused_with_42501(
            connection, sql.SQL("DROP FUNCTION {}").format(signature)
        )
    finally:
        connection.close()

    # Nothing changed: the fixture role still owns the functions
    assert definer_env.function_owners() == [definer_env.definer_role] * FUNCTION_COUNT


def test_the_fixture_uses_only_random_disposable_roles(definer_env):
    # The workers share one test server, so every role of the test must be a
    # random carelog_test_ name, never the production definer name, and the
    # database must be a per-test database.
    other = definer_env.create_extra_role()

    names = [
        definer_env.definer_role,
        definer_env.runtime_role,
        other,
    ]

    for name in names:
        assert name.startswith("carelog_test_")
        assert name != postgres_permissions.DEFINER_ROLE
        assert name != postgres_permissions.MIGRATION_USER

    assert len(set(names)) == 3
    assert definer_env.database.startswith("carelog_test_")
