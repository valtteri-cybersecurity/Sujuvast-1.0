"""Independent attack tests of the compromise of a runtime credential
(SEC-V1-04D-R4, findings F-04D-8 and F-04D-9).

Written by a test engineer who did not write the implementation. Threat model:
the attacker holds the password of a runtime database account. PostgreSQL 16
lets every role change its own password, so no privilege can make a stolen
credential harmless. R4 therefore closes the account instead (an administrator
procedure, carelog/database/postgres_role_lockdown.py) and removes what a
credential holder could still use on the server (large objects, parameter
privileges, prepared transactions, other databases).

The tests run on the real PostgreSQL 16 test server as real login roles with
random names. Rules that keep a parallel run (pytest -n N) safe:

- only sessions of the random roles of the test are ever ended, by the
  procedure under test; the session of the test administrator is never ended;
- no setting of the server is changed. A setting row that the production check
  reads from the whole server (a lo_compat_privileges role setting, a parameter
  privilege of PUBLIC) is made in a transaction that is rolled back, so no
  other worker can see it;
- a parameter privilege that is committed is granted for a custom parameter
  name that is unique to the test and only to the random role of the test, and
  revoked afterwards;
- passwords are synthetic (secrets.token_hex) and never appear in an assertion,
  a message or a test id: outcomes are booleans and SQLSTATEs. Every ALTER ROLE
  ... PASSWORD of this file (also a refused one, which the server logs with its
  statement text) sends a client-side SCRAM-SHA-256 verifier, never the plain
  text; a login with the plain text still works against the verifier. (The
  shared fixtures that create the roles, runtime_roles and app_database, send
  the plain text in CREATE ROLE; they are not changed here.)

Not testable here: a prepared transaction (the test server has
max_prepared_transactions = 0, which the check requires), the ending of
sessions of other databases (never touched on purpose).
"""

import contextlib
from pathlib import Path
from secrets import token_hex

import psycopg
import pytest
from psycopg import sql

from carelog.database import postgres_permissions
from carelog.database import postgres_role_lockdown
from tests.conftest import create_test_database
from tests.lifecycle_attack_support import role_setting_names
from tests.postgres_helpers import start_in_thread
from tests.postgres_helpers import wait_until_waiting_for_lock
from tests.test_auth_runtime_roles import CAPABILITIES
from tests.test_auth_runtime_roles import check_capability_permissions
from tests.test_auth_runtime_roles import runtime_roles
from tests.test_definer_boundary_attacks import INSUFFICIENT_PRIVILEGE
from tests.test_definer_boundary_attacks import STATEMENT_OK
from tests.test_definer_boundary_attacks import open_autocommit
from tests.test_definer_boundary_attacks import statement_result
from tests.test_postgres_permissions import app_database
from tests.test_postgres_permissions import get_table_owner

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (runtime_roles, app_database)

REPOSITORY_DIRECTORY = Path(__file__).resolve().parent.parent

# PostgreSQL 16 property, characterized and NOT presented as secure: every role
# can change its own password, so a stolen credential cannot be made harmless
# by a privilege. The control is operational (the lockdown procedure).
PG_PROPERTY_OWN_PASSWORD_CHANGE = STATEMENT_OK

# Statements that tests/test_parallel_isolation.py exempts for this file only
# (SERVER_WIDE_EXEMPT_FRAGMENTS_BY_FILE): the signal is sent only by a role
# that must be refused, at sessions of this test, and the parameter privilege
# is for a custom name that is unique to the test and for the random role of
# the test only.
SIGNAL_FUNCTION = "pg_terminate_backend"
PARAMETER_GRANT = "GRANT SET ON PARAMETER {} TO {}"
PARAMETER_REVOKE = "REVOKE SET ON PARAMETER {} FROM {}"

BLOCK_ID = "block"
ALLOW_ID = "allow"

AUTOCOMMIT_REQUIRED = "An autocommit administrator connection is required"
ADMINISTRATOR_REQUIRED = "An administrator connection is required"
CANNOT_BE_LOCKED = "Role cannot be locked by this procedure"
SESSIONS_STILL_OPEN = "Sessions of the role are still open"
PREPARED_TRANSACTIONS = "The role has prepared transactions. Manual review required"
COULD_NOT_BE_LOCKED = "Role could not be locked. Manual review required"

LO_COMPAT_MESSAGE = "lo_compat_privileges must be off. Manual review required"
OWNS_LARGE_OBJECTS = "Runtime account owns large objects. Manual review required"
OWNS_OBJECTS = "Runtime account owns database objects. Manual review required"
PARAMETER_PRIVILEGE = (
    "Runtime account or PUBLIC holds a parameter privilege. Manual review required"
)
NOT_APPROVED_ALL_DATABASES = (
    "Runtime account has a role setting that is not approved (all databases). "
    "Manual review required"
)

# The statements that a holder of a runtime credential might try on the large
# object functions
LARGE_OBJECT_CALLS = (
    "SELECT lo_create(0)",
    "SELECT lo_creat(-1)",
    "SELECT lo_from_bytea(0, decode('00', 'hex'))",
    "SELECT lo_import('/etc/hostname')",
)


# HELPERS


def fetch_value(cursor, query, parameters=()):
    # Works for a cursor and for a connection: both return the cursor that
    # holds the result
    result = cursor.execute(query, parameters)
    return result.fetchone()[0]


def get_database(cursor):
    return cursor.connection.info.dbname


def signature_of(name, argument_types):
    # The text form of a function for has_function_privilege()
    return "pg_catalog." + name + "(" + argument_types + ")"


def large_object_refusal(label, name, argument_types):
    # Written here on purpose, not copied from the implementation
    return (
        f"{label} or PUBLIC can execute the large object function "
        f"{name}({argument_types}). An administrator must revoke the large "
        "object functions from PUBLIC in this database"
    )


def runtime_check_message(cursor, role):
    # The text of the refusal of check_runtime_role, or None if it accepts
    message = None
    try:
        postgres_permissions.check_runtime_role(cursor, role)
    except RuntimeError as error:
        message = str(error)
    return message


def large_object_message(cursor, role, label="Runtime account"):
    message = None
    try:
        postgres_permissions.check_large_object_functions(cursor, role, label)
    except RuntimeError as error:
        message = str(error)
    return message


def token_settings_message(cursor, role):
    message = None
    try:
        postgres_permissions.check_token_logging_settings(cursor, role)
    except RuntimeError as error:
        message = str(error)
    return message


def capability_check_message(cursor, create_role, role, capability):
    message = None
    try:
        check_capability_permissions(cursor, create_role, role, capability)
    except RuntimeError as error:
        message = str(error)
    return message


def role_can_login(cursor, role):
    return fetch_value(cursor, "SELECT rolcanlogin FROM pg_roles WHERE rolname = %s", (role,))


def role_exists(cursor, role):
    return fetch_value(cursor, "SELECT COUNT(*) FROM pg_roles WHERE rolname = %s", (role,)) == 1


def count_large_objects(cursor):
    return fetch_value(cursor, "SELECT COUNT(*) FROM pg_largeobject_metadata")


def login_is_refused(connect):
    # True if a new connection cannot be opened. The reason is never read.
    refused = False
    try:
        connection = connect()
        connection.close()
    except psycopg.OperationalError:
        refused = True
    return refused


def session_is_dead(connection):
    dead = False
    try:
        connection.execute("SELECT 1")
    except psycopg.OperationalError:
        dead = True
    return dead


def session_works(connection):
    return connection.execute("SELECT 1").fetchone()[0] == 1


class RoleLogin:
    # A new login of a role with a password that the test chose
    def __init__(self, connect_to_test_postgres, database, role, password):
        self.connect_to_test_postgres = connect_to_test_postgres
        self.database = database
        self.role = role
        self.password = password

    def __call__(self):
        return self.connect_to_test_postgres(
            database=self.database, user=self.role, password=self.password
        )


def make_verifier(connection, role, password):
    # The SCRAM-SHA-256 verifier of a synthetic password, made by the client
    # library (the plain text never reaches the server or its log). Any open
    # connection can make it.
    verifier = connection.pgconn.encrypt_password(
        password.encode(), role.encode(), b"scram-sha-256"
    )
    return verifier.decode()


def password_statement(connection, role, password):
    # ALTER ROLE ... PASSWORD with the verifier of the password
    return sql.SQL("ALTER ROLE {} PASSWORD {}").format(
        sql.Identifier(role), sql.Literal(make_verifier(connection, role, password))
    )


def rotate_password(connection, role):
    # The administrator sets a new synthetic secret as a client-side verifier.
    # The plain text is returned only to log in again and never printed.
    password = token_hex(16)
    connection.execute(password_statement(connection, role, password))
    return password


def set_login(connection, role, allowed):
    if allowed:
        connection.execute(sql.SQL("ALTER ROLE {} LOGIN").format(sql.Identifier(role)))
    else:
        connection.execute(sql.SQL("ALTER ROLE {} NOLOGIN").format(sql.Identifier(role)))


def lockdown_message(function, connection, role):
    # The text of the RuntimeError of a lockdown function, or None
    message = None
    try:
        function(connection, role)
    except RuntimeError as error:
        message = str(error)
    return message


@pytest.fixture
def admin_connection(migrated_cursor, connect_to_test_postgres):
    # An autocommit connection of the test administrator (a superuser) to the
    # database of the test. The procedure under test is given this connection.
    connection = connect_to_test_postgres(database=get_database(migrated_cursor), autocommit=True)
    try:
        assert fetch_value(
            connection, "SELECT rolsuper FROM pg_roles WHERE rolname = current_user"
        )
        yield connection
    finally:
        connection.close()


@pytest.fixture
def other_database(connect_to_test_postgres):
    # A throwaway database of this test. The helper of tests/conftest.py makes
    # it with a random name and drops it after the test.
    yield from create_test_database(connect_to_test_postgres)


@pytest.fixture
def copied_database(connect_to_test_postgres, migrated_template_database):
    # A second database, copied from the template of this worker
    yield from create_test_database(connect_to_test_postgres, migrated_template_database)


class CallRecorder:
    # Wraps a function of postgres_permissions and records each call as
    # (name, the arguments after the cursor)
    def __init__(self, name, calls, function):
        self.name = name
        self.calls = calls
        self.function = function

    def __call__(self, *arguments, **keywords):
        self.calls.append((self.name, arguments[1:]))
        return self.function(*arguments, **keywords)


# A. THE CREDENTIAL HOLDER CAN CHANGE ITS OWN PASSWORD, AND NOTHING ELSE


def test_a_runtime_role_can_change_its_own_password(
    migrated_cursor, runtime_roles, connect_to_test_postgres
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")
    database = get_database(migrated_cursor)
    new_password = token_hex(16)

    connection = open_autocommit(connect_as_role)
    try:
        observed = statement_result(
            connection, password_statement(connection, role, new_password)
        )
    finally:
        connection.close()

    # PostgreSQL property, not accepted as secure: see the constant
    assert observed == PG_PROPERTY_OWN_PASSWORD_CHANGE
    assert login_is_refused(connect_as_role)
    changed = RoleLogin(connect_to_test_postgres, database, role, new_password)
    assert login_is_refused(changed) is False


def build_attacks(role, other_role, owner, definer_role, table, other_verifier):
    # Every statement of the matrix with a label. other_verifier is the
    # client-side SCRAM verifier of a synthetic password: the statement is
    # refused, but the server logs a refused statement with its text.
    attacks = []
    new_role = f"carelog_test_attack_{token_hex(6)}"

    attacks.append(
        (
            "alter_other_role_password",
            sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                sql.Identifier(other_role), sql.Literal(other_verifier)
            ),
        )
    )
    attacks.append(
        (
            "create_role",
            sql.SQL("CREATE ROLE {} LOGIN").format(sql.Identifier(new_role)),
        )
    )
    attacks.append(
        (
            "alter_other_role_setting",
            sql.SQL("ALTER ROLE {} SET work_mem = '1MB'").format(sql.Identifier(other_role)),
        )
    )
    attacks.append(
        (
            "grant_privilege_it_lacks",
            sql.SQL("GRANT SELECT ON TABLE {} TO {}").format(
                sql.Identifier(table), sql.Identifier(role)
            ),
        )
    )
    attacks.append(
        (
            "grant_membership_of_the_owner",
            sql.SQL("GRANT {} TO {}").format(sql.Identifier(owner), sql.Identifier(role)),
        )
    )
    attacks.append(
        ("set_role_owner", sql.SQL("SET ROLE {}").format(sql.Identifier(owner)))
    )

    if definer_role is not None:
        attacks.append(
            ("set_role_definer", sql.SQL("SET ROLE {}").format(sql.Identifier(definer_role)))
        )

    attacks.append(
        (
            "set_session_authorization_owner",
            sql.SQL("SET SESSION AUTHORIZATION {}").format(sql.Identifier(owner)),
        )
    )
    attacks.append(
        (
            "own_nologin",
            sql.SQL("ALTER ROLE {} NOLOGIN").format(sql.Identifier(role)),
        )
    )
    attacks.append(
        (
            "own_connection_limit",
            sql.SQL("ALTER ROLE {} CONNECTION LIMIT 1").format(sql.Identifier(role)),
        )
    )
    attacks.append(
        (
            "own_superuser",
            sql.SQL("ALTER ROLE {} SUPERUSER").format(sql.Identifier(role)),
        )
    )
    attacks.append(
        (
            "own_createrole",
            sql.SQL("ALTER ROLE {} CREATEROLE").format(sql.Identifier(role)),
        )
    )

    return attacks, new_role


@pytest.mark.parametrize("capability", ["activation", "auth"])
def test_a_runtime_role_cannot_change_anything_but_its_own_password(
    migrated_cursor, runtime_roles, capability
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role(capability)
    other_role, connect_as_other = create_role("rate_limit")
    definer_role = None
    if len(create_role.definer_roles) > 0:
        definer_role = create_role.definer_roles[0]

    # A table that this capability has no privilege on at all: a GRANT of the
    # account on it can only be refused, not just ignored with a warning
    table = "schema_migrations"
    assert fetch_value(
        migrated_cursor, "SELECT has_table_privilege(%s, %s, 'SELECT')", (role, table)
    ) is False
    assert fetch_value(
        migrated_cursor, "SELECT has_any_column_privilege(%s, %s, 'SELECT')", (role, table)
    ) is False

    other_verifier = make_verifier(migrated_cursor.connection, other_role, token_hex(16))
    attacks, new_role = build_attacks(
        role, other_role, owner, definer_role, table, other_verifier
    )

    outcomes = {}
    expected = {}
    connection = open_autocommit(connect_as_role)
    try:
        for label, statement in attacks:
            outcomes[label] = statement_result(connection, statement)
            expected[label] = INSUFFICIENT_PRIVILEGE
        # The session is still the role itself and still works
        current = connection.execute("SELECT current_user").fetchone()[0]
    finally:
        connection.close()

    assert outcomes == expected
    assert current == role

    # Nothing changed: no new role, the account is an ordinary login role, and
    # the other account still has its own password
    assert role_exists(migrated_cursor, new_role) is False
    migrated_cursor.execute(
        "SELECT rolcanlogin, rolconnlimit, rolsuper, rolcreaterole FROM pg_roles "
        "WHERE rolname = %s",
        (role,),
    )
    assert migrated_cursor.fetchone() == (True, -1, False, False)
    assert login_is_refused(connect_as_role) is False
    assert login_is_refused(connect_as_other) is False
    assert role_setting_names(migrated_cursor, other_role) == []


def test_a_runtime_role_cannot_signal_the_session_of_another_account(
    migrated_cursor, runtime_roles, connect_to_test_postgres
):
    # PostgreSQL 16: a role that is neither a member of pg_signal_backend nor
    # a superuser is refused for the session of any other account, also the
    # session of a role of the same kind. Only sessions of this test are
    # targeted: the administrator connection and a connection of a second
    # random role.
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")
    other_role, connect_as_other = create_role("rate_limit")
    database = get_database(migrated_cursor)

    victim_admin = connect_to_test_postgres(database=database, autocommit=True)
    victim_other = open_autocommit(connect_as_other)
    attacker = open_autocommit(connect_as_role)
    try:
        outcomes = []
        for pid in (victim_admin.info.backend_pid, victim_other.info.backend_pid):
            statement = sql.SQL("SELECT " + SIGNAL_FUNCTION + "({})").format(sql.Literal(pid))
            outcomes.append(statement_result(attacker, statement))

        admin_session_works = session_works(victim_admin)
        other_session_works = session_works(victim_other)
    finally:
        attacker.close()
        victim_other.close()
        victim_admin.close()

    assert outcomes == [INSUFFICIENT_PRIVILEGE, INSUFFICIENT_PRIVILEGE]
    assert admin_session_works
    assert other_session_works


# B. AN OPEN SESSION SURVIVES A CHANGE OF THE ACCOUNT


def test_an_open_session_survives_a_password_rotation_but_the_old_password_does_not(
    migrated_cursor, runtime_roles, admin_connection, connect_to_test_postgres
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")
    database = get_database(migrated_cursor)

    session = open_autocommit(connect_as_role)
    try:
        assert session_works(session)

        new_password = rotate_password(admin_connection, role)

        # The authentication happened once, at the start of the session
        assert session_works(session)
        # A new login needs the new password
        assert login_is_refused(connect_as_role)
        new_login = RoleLogin(connect_to_test_postgres, database, role, new_password)
        assert login_is_refused(new_login) is False
    finally:
        session.close()


def test_an_open_session_survives_nologin_but_a_new_login_fails(
    migrated_cursor, runtime_roles, admin_connection, connect_to_test_postgres
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")
    database = get_database(migrated_cursor)
    new_password = rotate_password(admin_connection, role)
    new_login = RoleLogin(connect_to_test_postgres, database, role, new_password)

    session = RoleLogin(connect_to_test_postgres, database, role, new_password)()
    try:
        set_login(admin_connection, role, False)

        assert role_can_login(migrated_cursor, role) is False
        # NOLOGIN does not end the session: this is why the procedure
        # terminates the sessions as well
        assert session_works(session)
        # ... but nobody can open another one
        assert login_is_refused(new_login)
        assert login_is_refused(connect_as_role)
    finally:
        session.close()


# C. block_role_logins


def test_block_role_logins_ends_a_session_that_holds_a_row_lock(
    migrated_cursor, runtime_roles, admin_connection, connect_to_test_postgres
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")
    database = get_database(migrated_cursor)
    initial = fetch_value(migrated_cursor, "SELECT guard_version FROM admin_guard WHERE id = 1")

    # The credential holder updates a row that its capability may update and
    # keeps the transaction open: the row stays locked
    holder = connect_as_role()
    waiter = connect_to_test_postgres(database=database, autocommit=True)
    thread = None
    try:
        holder.execute("UPDATE admin_guard SET guard_version = guard_version + 1 WHERE id = 1")

        # A second administrator connection waits for that row
        waiter.execute("SET lock_timeout = '30s'")
        thread, done, outcome = start_in_thread(
            waiter.execute,
            "UPDATE admin_guard SET guard_version = guard_version + 1 WHERE id = 1",
        )
        wait_until_waiting_for_lock(migrated_cursor)
        assert done.is_set() is False

        result = postgres_role_lockdown.block_role_logins(admin_connection, role)

        assert done.wait(20)
        thread.join(20)
        assert thread.is_alive() is False
        assert "error" not in outcome
    finally:
        holder.close()
        if thread is not None:
            thread.join(30)
        waiter.close()

    assert result["terminated"] >= 1
    assert result["prepared_transactions"] == 0
    # The uncommitted write of the account is gone; only the waiter's update
    # was saved
    assert fetch_value(
        migrated_cursor, "SELECT guard_version FROM admin_guard WHERE id = 1"
    ) == initial + 1
    assert postgres_role_lockdown.list_role_sessions(migrated_cursor, role) == []
    assert session_is_dead(holder)
    assert role_can_login(migrated_cursor, role) is False
    assert login_is_refused(connect_as_role)


def test_block_role_logins_ends_an_idle_session_and_can_be_repeated(
    migrated_cursor, runtime_roles, admin_connection
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")

    session = open_autocommit(connect_as_role)
    try:
        assert session_works(session)

        first = postgres_role_lockdown.block_role_logins(admin_connection, role)
        second = postgres_role_lockdown.block_role_logins(admin_connection, role)

        assert first["terminated"] == 1
        assert first["prepared_transactions"] == 0
        assert second == {"terminated": 0, "prepared_transactions": 0}
        assert session_is_dead(session)
        assert postgres_role_lockdown.list_role_sessions(migrated_cursor, role) == []
        assert role_can_login(migrated_cursor, role) is False
    finally:
        session.close()


def test_block_role_logins_succeeds_while_the_account_holds_its_own_password_change(
    migrated_cursor, runtime_roles, admin_connection
):
    # Characterization of a case the procedure is built for: the account
    # changes its own password in an open transaction, which locks its own
    # row in the role catalog, so a plain ALTER ROLE of the administrator would
    # wait. The procedure ends the sessions first, so it does not.
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")

    holder = connect_as_role()
    try:
        holder.execute(password_statement(holder, role, token_hex(16)))

        result = postgres_role_lockdown.block_role_logins(admin_connection, role)

        assert result["terminated"] >= 1
        assert result["prepared_transactions"] == 0
        assert role_can_login(migrated_cursor, role) is False
        assert postgres_role_lockdown.list_role_sessions(migrated_cursor, role) == []
        assert session_is_dead(holder)
    finally:
        holder.close()

    # The uncommitted password change was rolled back: the old password works
    # again once the account is opened
    postgres_role_lockdown.allow_role_logins(admin_connection, role)
    assert login_is_refused(connect_as_role) is False


# D. REFUSALS OF THE HELPERS


LOCKDOWN_FUNCTIONS = [
    pytest.param(postgres_role_lockdown.block_role_logins, id=BLOCK_ID),
    pytest.param(postgres_role_lockdown.allow_role_logins, id=ALLOW_ID),
]


@pytest.mark.parametrize("lockdown", LOCKDOWN_FUNCTIONS)
def test_the_helpers_refuse_a_connection_that_is_not_autocommit(
    migrated_cursor, runtime_roles, connect_to_test_postgres, lockdown
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")

    connection = connect_to_test_postgres(database=get_database(migrated_cursor))
    try:
        message = lockdown_message(lockdown, connection, role)
    finally:
        connection.close()

    assert message == AUTOCOMMIT_REQUIRED
    assert role_can_login(migrated_cursor, role) is True


@pytest.mark.parametrize("lockdown", LOCKDOWN_FUNCTIONS)
def test_the_helpers_refuse_a_caller_that_is_not_a_superuser(
    migrated_cursor, runtime_roles, lockdown
):
    owner, create_role = runtime_roles
    caller, connect_as_caller = create_role("auth")
    target, connect_as_target = create_role("rate_limit")

    connection = open_autocommit(connect_as_caller)
    try:
        message = lockdown_message(lockdown, connection, target)
        # Also its own account
        own_message = lockdown_message(lockdown, connection, caller)
    finally:
        connection.close()

    assert message == ADMINISTRATOR_REQUIRED
    assert own_message == ADMINISTRATOR_REQUIRED
    assert role_can_login(migrated_cursor, target) is True
    assert role_can_login(migrated_cursor, caller) is True


@pytest.mark.parametrize("lockdown", LOCKDOWN_FUNCTIONS)
def test_the_helpers_refuse_the_account_of_the_caller(admin_connection, migrated_cursor, lockdown):
    # The administrator cannot close its own account. The caller is a
    # superuser, so the refusal of a superuser target holds for it too.
    own_name = fetch_value(admin_connection, "SELECT current_user")

    assert lockdown_message(lockdown, admin_connection, own_name) == CANNOT_BE_LOCKED
    assert role_can_login(migrated_cursor, own_name) is True


@pytest.mark.parametrize("lockdown", LOCKDOWN_FUNCTIONS)
def test_the_helpers_refuse_a_superuser_target(admin_connection, migrated_cursor, lockdown):
    superuser = f"carelog_test_super_{token_hex(6)}"
    admin_connection.execute(sql.SQL("CREATE ROLE {} LOGIN SUPERUSER").format(sql.Identifier(superuser)))
    try:
        message = lockdown_message(lockdown, admin_connection, superuser)
        still_login = role_can_login(migrated_cursor, superuser)
    finally:
        admin_connection.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(superuser)))

    assert message == CANNOT_BE_LOCKED
    assert still_login is True


@pytest.mark.parametrize("lockdown", LOCKDOWN_FUNCTIONS)
def test_the_helpers_refuse_a_role_that_does_not_exist(admin_connection, lockdown):
    missing = f"carelog_test_missing_{token_hex(6)}"

    assert lockdown_message(lockdown, admin_connection, missing) == CANNOT_BE_LOCKED


# E. allow_role_logins


def test_allow_role_logins_refuses_while_a_session_is_open(
    migrated_cursor, runtime_roles, admin_connection
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")

    session = open_autocommit(connect_as_role)
    try:
        # The administrator closes the account directly: NOLOGIN does not end
        # the session, which stays open
        set_login(admin_connection, role, False)
        assert session_works(session)

        message = lockdown_message(postgres_role_lockdown.allow_role_logins, admin_connection, role)

        assert message == SESSIONS_STILL_OPEN
        assert role_can_login(migrated_cursor, role) is False

        # The procedure ends the session; then the account can be opened
        result = postgres_role_lockdown.block_role_logins(admin_connection, role)
        assert result["terminated"] == 1
        postgres_role_lockdown.allow_role_logins(admin_connection, role)
        assert role_can_login(migrated_cursor, role) is True
    finally:
        session.close()


def test_the_account_is_rotated_between_block_and_allow_and_passes_the_install_check(
    migrated_cursor, runtime_roles, admin_connection, connect_to_test_postgres
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("activation")
    database = get_database(migrated_cursor)

    session = open_autocommit(connect_as_role)
    try:
        assert session_works(session)

        result = postgres_role_lockdown.block_role_logins(admin_connection, role)
        assert result["terminated"] >= 1

        # The install check of the capability accepts the closed account
        assert capability_check_message(migrated_cursor, create_role, role, "activation") is None
        assert login_is_refused(connect_as_role)

        new_password = rotate_password(admin_connection, role)
        new_login = RoleLogin(connect_to_test_postgres, database, role, new_password)
        # Still closed, with the new secret too
        assert login_is_refused(new_login)

        postgres_role_lockdown.allow_role_logins(admin_connection, role)
    finally:
        session.close()

    assert role_can_login(migrated_cursor, role) is True
    assert login_is_refused(new_login) is False
    assert login_is_refused(connect_as_role)
    assert capability_check_message(migrated_cursor, create_role, role, "activation") is None


def test_the_lockdown_does_not_reset_a_role_setting_that_r3_refuses(
    migrated_cursor, runtime_roles, admin_connection
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("activation")

    assert token_settings_message(migrated_cursor, role) is None
    admin_connection.execute(
        sql.SQL("ALTER ROLE {} SET work_mem = '1MB'").format(sql.Identifier(role))
    )
    try:
        assert token_settings_message(migrated_cursor, role) == NOT_APPROVED_ALL_DATABASES

        postgres_role_lockdown.block_role_logins(admin_connection, role)
        assert token_settings_message(migrated_cursor, role) == NOT_APPROVED_ALL_DATABASES

        postgres_role_lockdown.allow_role_logins(admin_connection, role)
        assert token_settings_message(migrated_cursor, role) == NOT_APPROVED_ALL_DATABASES
        assert "work_mem" in role_setting_names(migrated_cursor, role)
        assert capability_check_message(migrated_cursor, create_role, role, "activation") == (
            NOT_APPROVED_ALL_DATABASES
        )
    finally:
        admin_connection.execute(
            sql.SQL("ALTER ROLE {} RESET work_mem").format(sql.Identifier(role))
        )

    # The administrator's correction is accepted again
    assert token_settings_message(migrated_cursor, role) is None


# F. UNIT TESTS OF THE LOCKDOWN LOGIC WITH A FAKE CONNECTION


class FakeLockdownCursor:
    # The cursor of the lockdown helpers. The queries are told apart by their
    # text; every statement that is not text (ALTER ROLE built with psycopg
    # sql) is counted and may raise.
    def __init__(self, connection):
        self.connection = connection
        self.last_key = None

    def __enter__(self):
        return self

    def __exit__(self, error_type, error, traceback):
        return False

    def execute(self, query, parameters=()):
        self.last_key = None

        if not isinstance(query, str):
            self.connection.statements = self.connection.statements + 1
            self.connection.raise_alter_error()
            return

        if "pg_auth_members" in query:
            self.last_key = "shape"
        elif "r.rolsuper, r.rolname" in query:
            self.last_key = "target"
        elif "FROM pg_roles" in query and "current_user" in query:
            self.last_key = "caller"
        elif SIGNAL_FUNCTION in query:
            self.last_key = "terminate"
            self.connection.terminate_calls = self.connection.terminate_calls + 1
        elif "pg_stat_activity" in query:
            self.last_key = "sessions"
            self.connection.session_queries = self.connection.session_queries + 1
        elif "pg_prepared_xacts" in query:
            self.last_key = "prepared"
        elif "set_config" in query:
            self.last_key = "set_config"
        else:
            raise AssertionError("unexpected query")

    def fetchone(self):
        if self.last_key == "caller":
            return (True,)
        if self.last_key == "target":
            return (False, False)
        if self.last_key == "shape":
            return self.connection.shape_counts
        if self.last_key == "terminate":
            return (self.connection.terminated_per_call,)
        if self.last_key == "prepared":
            return (self.connection.prepared,)
        raise AssertionError("unexpected fetch")

    def fetchall(self):
        assert self.last_key == "sessions"
        return self.connection.next_sessions()


class FakeLockdownConnection:
    # sessions: what every listing shows, unless session_script is given.
    # session_script: one listing per call, in order; the last one repeats.
    # alter_error: raised by every ALTER ROLE; alter_script: one outcome (an
    # error or None) per ALTER ROLE, in order, before alter_error applies.
    def __init__(
        self,
        sessions=(),
        prepared=0,
        terminated_per_call=0,
        alter_error=None,
        alter_script=(),
        session_script=(),
        shape_counts=(0, 0, 0, 0, 0),
    ):
        self.autocommit = True
        self.sessions = sessions
        self.prepared = prepared
        self.terminated_per_call = terminated_per_call
        self.alter_error = alter_error
        self.alter_script = list(alter_script)
        self.session_script = list(session_script)
        self.shape_counts = shape_counts
        self.statements = 0
        self.terminate_calls = 0
        self.session_queries = 0

    def cursor(self):
        return FakeLockdownCursor(self)

    def transaction(self):
        return contextlib.nullcontext()

    def raise_alter_error(self):
        if len(self.alter_script) > 0:
            outcome = self.alter_script.pop(0)
            if outcome is not None:
                raise outcome
            return

        if self.alter_error is not None:
            raise self.alter_error

    def next_sessions(self):
        if len(self.session_script) > 1:
            return list(self.session_script.pop(0))

        if len(self.session_script) == 1:
            return list(self.session_script[0])

        return list(self.sessions)


FAKE_ROLE = "carelog_test_fake_role"
OPEN_SESSION = (1, "idle", None, None, None, None, "x")
CANNOT_BE_OPENED = "Role cannot be opened by this procedure"


def test_allow_role_logins_refuses_prepared_transactions_without_opening_the_account():
    connection = FakeLockdownConnection(prepared=2)

    message = lockdown_message(postgres_role_lockdown.allow_role_logins, connection, FAKE_ROLE)

    assert message == PREPARED_TRANSACTIONS
    assert connection.statements == 0


def test_allow_role_logins_opens_the_account_when_nothing_is_left():
    connection = FakeLockdownConnection()

    message = lockdown_message(postgres_role_lockdown.allow_role_logins, connection, FAKE_ROLE)

    assert message is None
    assert connection.statements == 1


SHAPE_NAMES = ("membership", "database", "table", "function", "schema")


def shape_params():
    params = []

    for index in range(len(SHAPE_NAMES)):
        counts = [0, 0, 0, 0, 0]
        counts[index] = 1
        params.append(pytest.param(tuple(counts), id=SHAPE_NAMES[index]))

    return params


@pytest.mark.parametrize("counts", shape_params())
def test_allow_role_logins_refuses_a_role_that_is_not_shaped_like_a_runtime_account(counts):
    connection = FakeLockdownConnection(shape_counts=counts)

    message = lockdown_message(postgres_role_lockdown.allow_role_logins, connection, FAKE_ROLE)

    assert message == CANNOT_BE_OPENED
    assert connection.statements == 0


def test_allow_role_logins_refuses_a_role_that_the_shape_query_does_not_find():
    connection = FakeLockdownConnection(shape_counts=None)

    message = lockdown_message(postgres_role_lockdown.allow_role_logins, connection, FAKE_ROLE)

    assert message == CANNOT_BE_OPENED
    assert connection.statements == 0


def test_block_role_logins_does_not_ask_for_the_runtime_shape():
    # Closing an account is always allowed, whatever it owns
    connection = FakeLockdownConnection(shape_counts=(1, 1, 1, 1, 1))

    result = postgres_role_lockdown.block_role_logins(connection, FAKE_ROLE)

    assert result["prepared_transactions"] == 0
    assert connection.statements == 1


def test_block_role_logins_reports_the_prepared_transactions_of_the_account():
    connection = FakeLockdownConnection(prepared=3, terminated_per_call=1)

    result = postgres_role_lockdown.block_role_logins(connection, FAKE_ROLE)

    # One termination before the ALTER ROLE, then two empty passes after it
    assert result == {"terminated": 3, "prepared_transactions": 3}
    assert connection.statements == 1
    assert connection.terminate_calls == 3
    assert connection.session_queries == 2


def test_block_role_logins_refuses_when_a_session_stays_open():
    connection = FakeLockdownConnection(sessions=[OPEN_SESSION])

    message = lockdown_message(postgres_role_lockdown.block_role_logins, connection, FAKE_ROLE)

    assert message == SESSIONS_STILL_OPEN
    # The final passes are bounded
    assert connection.session_queries == postgres_role_lockdown.LOCKDOWN_ATTEMPTS


def test_block_role_logins_needs_two_empty_passes_in_a_row():
    # A session appears in the first pass, then two empty passes: success
    connection = FakeLockdownConnection(session_script=[[OPEN_SESSION], []])

    result = postgres_role_lockdown.block_role_logins(connection, FAKE_ROLE)

    assert result["prepared_transactions"] == 0
    assert connection.session_queries == 3
    # one before the ALTER ROLE and one for each final pass
    assert connection.terminate_calls == 4

    # An empty pass, a session, then two empty passes: the session resets the
    # count, so four passes are needed
    connection = FakeLockdownConnection(session_script=[[], [OPEN_SESSION], []])

    result = postgres_role_lockdown.block_role_logins(connection, FAKE_ROLE)

    assert result["prepared_transactions"] == 0
    assert connection.session_queries == 4


def test_block_role_logins_gives_up_when_the_sessions_never_stay_gone_twice():
    # Empty, a session, empty, a session ...: never two empty passes in a row
    script = [[], [OPEN_SESSION], [], [OPEN_SESSION], [], [OPEN_SESSION]]
    connection = FakeLockdownConnection(session_script=script)

    message = lockdown_message(postgres_role_lockdown.block_role_logins, connection, FAKE_ROLE)

    assert message == SESSIONS_STILL_OPEN
    assert connection.session_queries == postgres_role_lockdown.LOCKDOWN_ATTEMPTS


RETRYABLE_ERRORS = [
    pytest.param(psycopg.errors.LockNotAvailable, id="lock_not_available"),
    pytest.param(psycopg.errors.DeadlockDetected, id="deadlock_detected"),
    pytest.param(psycopg.errors.InternalError_, id="tuple_concurrently_updated"),
]

NON_RETRYABLE_ERRORS = [
    pytest.param(psycopg.errors.InsufficientPrivilege, id="insufficient_privilege"),
    pytest.param(psycopg.errors.UndefinedObject, id="undefined_object"),
    pytest.param(psycopg.errors.OperationalError, id="operational_error"),
]


@pytest.mark.parametrize("error_class", RETRYABLE_ERRORS)
def test_block_role_logins_gives_up_after_a_fixed_number_of_attempts(error_class):
    connection = FakeLockdownConnection(alter_error=error_class("busy"))

    message = lockdown_message(postgres_role_lockdown.block_role_logins, connection, FAKE_ROLE)

    assert message == COULD_NOT_BE_LOCKED
    assert connection.statements == postgres_role_lockdown.LOCKDOWN_ATTEMPTS
    # The sessions are ended again before every attempt
    assert connection.terminate_calls == postgres_role_lockdown.LOCKDOWN_ATTEMPTS


@pytest.mark.parametrize("error_class", RETRYABLE_ERRORS)
def test_block_role_logins_retries_a_retryable_error_and_then_succeeds(error_class):
    connection = FakeLockdownConnection(alter_script=[error_class("busy"), None])

    result = postgres_role_lockdown.block_role_logins(connection, FAKE_ROLE)

    assert result["prepared_transactions"] == 0
    assert connection.statements == 2


@pytest.mark.parametrize("error_class", NON_RETRYABLE_ERRORS)
def test_block_role_logins_stops_at_once_on_an_error_that_is_not_a_lock_problem(error_class):
    error = error_class("not a lock problem")
    connection = FakeLockdownConnection(alter_error=error)

    with pytest.raises(RuntimeError) as raised:
        postgres_role_lockdown.block_role_logins(connection, FAKE_ROLE)

    assert str(raised.value) == COULD_NOT_BE_LOCKED
    assert raised.value.__cause__ is error
    # One attempt only: one termination, one ALTER ROLE
    assert connection.statements == 1
    assert connection.terminate_calls == 1


# F2. allow_role_logins ON THE REAL SERVER REFUSES ROLES THAT ARE NOT RUNTIME ACCOUNTS


def test_allow_role_logins_refuses_the_definer_role(
    migrated_cursor, runtime_roles, admin_connection
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("activation")
    definer_role = create_role.definer_roles[0]

    # The definer role is NOLOGIN, owns the definer functions and has the
    # table owner as a member
    assert role_can_login(migrated_cursor, definer_role) is False

    message = lockdown_message(
        postgres_role_lockdown.allow_role_logins, admin_connection, definer_role
    )

    assert message == CANNOT_BE_OPENED
    assert role_can_login(migrated_cursor, definer_role) is False


def test_allow_role_logins_refuses_a_role_that_owns_a_table(
    migrated_cursor, runtime_roles, admin_connection
):
    owner, create_role = runtime_roles
    table_owner = f"carelog_test_tableowner_{token_hex(6)}"
    table = f"carelog_test_owned_{token_hex(6)}"

    admin_connection.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(table_owner)))
    try:
        admin_connection.execute(sql.SQL("CREATE TABLE {} (id integer)").format(sql.Identifier(table)))
        admin_connection.execute(
            sql.SQL("ALTER TABLE {} OWNER TO {}").format(
                sql.Identifier(table), sql.Identifier(table_owner)
            )
        )

        message = lockdown_message(
            postgres_role_lockdown.allow_role_logins, admin_connection, table_owner
        )
        still_closed = role_can_login(migrated_cursor, table_owner) is False
    finally:
        admin_connection.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(table)))
        admin_connection.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(table_owner)))

    assert message == CANNOT_BE_OPENED
    assert still_closed


def test_allow_role_logins_refuses_a_member_of_the_definer_role(
    migrated_cursor, runtime_roles, admin_connection
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("activation")
    definer_role = create_role.definer_roles[0]
    member = f"carelog_test_member_{token_hex(6)}"

    admin_connection.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(member)))
    try:
        admin_connection.execute(
            sql.SQL("GRANT {} TO {}").format(sql.Identifier(definer_role), sql.Identifier(member))
        )

        message = lockdown_message(
            postgres_role_lockdown.allow_role_logins, admin_connection, member
        )
        still_closed = role_can_login(migrated_cursor, member) is False
    finally:
        admin_connection.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(member)))

    assert message == CANNOT_BE_OPENED
    assert still_closed


def test_allow_role_logins_still_opens_a_normal_runtime_role(
    migrated_cursor, runtime_roles, admin_connection
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")

    postgres_role_lockdown.block_role_logins(admin_connection, role)
    assert role_can_login(migrated_cursor, role) is False

    postgres_role_lockdown.allow_role_logins(admin_connection, role)

    assert role_can_login(migrated_cursor, role) is True
    assert login_is_refused(connect_as_role) is False


# G. LARGE OBJECTS


def test_the_test_server_allows_no_prepared_transactions(admin_connection):
    # The install check requires it. A server that allows them makes every
    # check_runtime_permissions of this suite fail, so this names the cause.
    assert fetch_value(admin_connection, "SHOW max_prepared_transactions") == "0"


@pytest.mark.parametrize("capability", CAPABILITIES)
def test_no_runtime_role_can_execute_a_large_object_function(
    migrated_cursor, runtime_roles, capability
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role(capability)

    for name, argument_types in postgres_permissions.LARGE_OBJECT_FUNCTIONS:
        can_execute = fetch_value(
            migrated_cursor,
            "SELECT has_function_privilege(%s, %s, 'EXECUTE')",
            (role, signature_of(name, argument_types)),
        )
        assert can_execute is False, signature_of(name, argument_types)

    # Control: the superuser of the fixture owns the functions and can
    owner_can_execute = fetch_value(
        migrated_cursor,
        "SELECT has_function_privilege(current_user, 'pg_catalog.lo_create(oid)', 'EXECUTE')",
    )
    assert owner_can_execute is True
    assert large_object_message(migrated_cursor, role) is None


def test_the_application_account_cannot_execute_a_large_object_function(app_database):
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    postgres_permissions.check_app_permissions(cursor, app_user)
    for name, argument_types in postgres_permissions.LARGE_OBJECT_FUNCTIONS:
        can_execute = fetch_value(
            cursor,
            "SELECT has_function_privilege(%s, %s, 'EXECUTE')",
            (app_user, signature_of(name, argument_types)),
        )
        assert can_execute is False, signature_of(name, argument_types)

    connection = open_autocommit(connect_as_app)
    try:
        outcomes = []
        for statement in LARGE_OBJECT_CALLS:
            outcomes.append(statement_result(connection, statement))
    finally:
        connection.close()

    assert outcomes == [INSUFFICIENT_PRIVILEGE] * len(LARGE_OBJECT_CALLS)


def test_a_runtime_role_cannot_call_a_large_object_function(migrated_cursor, runtime_roles):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("activation")
    before = count_large_objects(migrated_cursor)

    connection = open_autocommit(connect_as_role)
    try:
        outcomes = []
        for statement in LARGE_OBJECT_CALLS:
            outcomes.append(statement_result(connection, statement))
    finally:
        connection.close()

    assert outcomes == [INSUFFICIENT_PRIVILEGE] * len(LARGE_OBJECT_CALLS)
    assert count_large_objects(migrated_cursor) == before


def test_a_grant_of_a_large_object_function_to_public_is_refused_by_both_checks(
    migrated_cursor, runtime_roles, app_database
):
    # Every one of the 20 signatures is found, one at a time. The grant is in
    # the database of this test only.
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("activation")
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    for name, argument_types in postgres_permissions.LARGE_OBJECT_FUNCTIONS:
        signature = signature_of(name, argument_types)
        migrated_cursor.execute("GRANT EXECUTE ON FUNCTION " + signature + " TO PUBLIC")
        try:
            runtime_message = large_object_message(migrated_cursor, role)
            app_message = large_object_message(migrated_cursor, app_user, "Application account")
            can_execute = fetch_value(
                migrated_cursor, "SELECT has_function_privilege(%s, %s, 'EXECUTE')", (role, signature)
            )
        finally:
            migrated_cursor.execute("REVOKE EXECUTE ON FUNCTION " + signature + " FROM PUBLIC")

        assert can_execute is True, signature
        assert runtime_message == large_object_refusal("Runtime account", name, argument_types)
        assert app_message == large_object_refusal("Application account", name, argument_types)

    # Accepted again after the administrator step
    assert large_object_message(migrated_cursor, role) is None
    assert large_object_message(migrated_cursor, app_user, "Application account") is None


def test_the_install_checks_fail_when_public_can_execute_lo_create(
    migrated_cursor, runtime_roles, app_database
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("activation")
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    expected_runtime = large_object_refusal("Runtime account", "lo_create", "oid")
    expected_app = large_object_refusal("Application account", "lo_create", "oid")

    migrated_cursor.execute("GRANT EXECUTE ON FUNCTION pg_catalog.lo_create(oid) TO PUBLIC")
    try:
        runtime_message = capability_check_message(
            migrated_cursor, create_role, role, "activation"
        )
        app_message = None
        try:
            postgres_permissions.check_app_permissions(migrated_cursor, app_user)
        except RuntimeError as error:
            app_message = str(error)
    finally:
        migrated_cursor.execute(postgres_permissions.LARGE_OBJECT_ADMIN_STEP)

    assert runtime_message == expected_runtime
    assert "lo_create(oid)" in runtime_message
    assert app_message == expected_app
    assert capability_check_message(migrated_cursor, create_role, role, "activation") is None


def test_a_direct_grant_of_a_large_object_function_to_the_role_is_refused(
    migrated_cursor, runtime_roles
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")

    migrated_cursor.execute(
        sql.SQL("GRANT EXECUTE ON FUNCTION pg_catalog.lo_unlink(oid) TO {}").format(
            sql.Identifier(role)
        )
    )
    try:
        message = large_object_message(migrated_cursor, role)
    finally:
        migrated_cursor.execute(
            sql.SQL("REVOKE EXECUTE ON FUNCTION pg_catalog.lo_unlink(oid) FROM {}").format(
                sql.Identifier(role)
            )
        )

    assert message == large_object_refusal("Runtime account", "lo_unlink", "oid")
    assert large_object_message(migrated_cursor, role) is None


def test_the_revoke_is_in_every_fixture_database_and_a_grant_does_not_leak(
    migrated_cursor, runtime_roles, other_database, copied_database
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")

    assert get_database(other_database) != get_database(migrated_cursor)
    assert get_database(copied_database) != get_database(migrated_cursor)

    # A database made empty (the step is applied by the fixture) and a copy of
    # the template (it has the step)
    assert large_object_message(other_database, role) is None
    assert large_object_message(copied_database, role) is None

    # A grant to PUBLIC in the database of the test does not reach the others
    migrated_cursor.execute("GRANT EXECUTE ON FUNCTION pg_catalog.lo_create(oid) TO PUBLIC")
    try:
        own_message = large_object_message(migrated_cursor, role)
        other_message = large_object_message(other_database, role)
        copied_message = large_object_message(copied_database, role)
    finally:
        migrated_cursor.execute(postgres_permissions.LARGE_OBJECT_ADMIN_STEP)

    assert own_message == large_object_refusal("Runtime account", "lo_create", "oid")
    assert other_message is None
    assert copied_message is None


def lo_compat_message_in_rolled_back_transaction(
    connect_to_test_postgres, database, role, statement
):
    # The role setting is made and checked in one transaction of its own and
    # rolled back, so no other worker can see the row (the production check
    # reads the settings of the whole server)
    connection = connect_to_test_postgres(database=database)
    message = None
    try:
        with connection.cursor() as cursor:
            cursor.execute(statement)
            message = large_object_message(cursor, role)
    finally:
        connection.rollback()
        connection.close()
    return message


def test_a_role_setting_of_lo_compat_privileges_is_refused(
    migrated_cursor, runtime_roles, connect_to_test_postgres
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")
    database = get_database(migrated_cursor)
    statements = []
    statements.append(
        sql.SQL("ALTER ROLE {} SET lo_compat_privileges = on").format(sql.Identifier(role))
    )
    statements.append(
        sql.SQL("ALTER ROLE {} IN DATABASE {} SET lo_compat_privileges = on").format(
            sql.Identifier(role), sql.Identifier(database)
        )
    )
    statements.append(
        sql.SQL("ALTER ROLE {} SET lo_compat_privileges = off").format(sql.Identifier(role))
    )

    messages = []
    for statement in statements:
        messages.append(
            lo_compat_message_in_rolled_back_transaction(
                connect_to_test_postgres, database, role, statement
            )
        )

    # Any entry is refused, also one that says "off": the check reads the
    # entries, not the value
    assert messages == [LO_COMPAT_MESSAGE, LO_COMPAT_MESSAGE, LO_COMPAT_MESSAGE]
    # Nothing was saved
    assert fetch_value(
        migrated_cursor,
        "SELECT COUNT(*) FROM pg_db_role_setting AS s "
        "JOIN pg_roles AS r ON r.oid = s.setrole WHERE r.rolname = %s "
        "AND s.setconfig::text LIKE '%%lo_compat_privileges%%'",
        (role,),
    ) == 0
    assert large_object_message(migrated_cursor, role) is None


def test_a_role_setting_of_lo_compat_privileges_for_another_database_is_not_refused(
    migrated_cursor, runtime_roles, other_database, connect_to_test_postgres
):
    # The stored-setting check reads the entries for all databases and for the
    # database that is checked. An entry for another database is invisible to
    # it. Made in a rolled back transaction, so no other worker sees it.
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")
    database = get_database(migrated_cursor)
    other_name = get_database(other_database)

    statement = sql.SQL("ALTER ROLE {} IN DATABASE {} SET lo_compat_privileges = on").format(
        sql.Identifier(role), sql.Identifier(other_name)
    )
    other_message = lo_compat_message_in_rolled_back_transaction(
        connect_to_test_postgres, database, role, statement
    )
    # The same entry in the database that is checked is refused (control)
    own_statement = sql.SQL("ALTER ROLE {} IN DATABASE {} SET lo_compat_privileges = on").format(
        sql.Identifier(role), sql.Identifier(database)
    )
    own_message = lo_compat_message_in_rolled_back_transaction(
        connect_to_test_postgres, database, role, own_statement
    )

    assert other_message is None
    assert own_message == LO_COMPAT_MESSAGE


def test_lo_compat_privileges_on_in_the_checking_session_is_refused(
    migrated_cursor, runtime_roles
):
    # A session setting of the administrator's own connection: it affects
    # nobody else
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")

    migrated_cursor.execute("SET lo_compat_privileges = on")
    try:
        message = large_object_message(migrated_cursor, role)
    finally:
        migrated_cursor.execute("RESET lo_compat_privileges")

    assert message == LO_COMPAT_MESSAGE
    assert large_object_message(migrated_cursor, role) is None


def test_an_owned_large_object_makes_check_runtime_role_refuse_and_is_never_deleted(
    migrated_cursor, runtime_roles
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")

    assert runtime_check_message(migrated_cursor, role) is None

    object_id = fetch_value(migrated_cursor, "SELECT lo_create(0)")
    try:
        migrated_cursor.execute(
            sql.SQL("ALTER LARGE OBJECT {} OWNER TO {}").format(
                sql.Literal(object_id), sql.Identifier(role)
            )
        )

        message = runtime_check_message(migrated_cursor, role)
        full_message = capability_check_message(migrated_cursor, create_role, role, "auth")
        still_there = fetch_value(
            migrated_cursor,
            "SELECT COUNT(*) FROM pg_largeobject_metadata WHERE oid = %s",
            (object_id,),
        )
    finally:
        migrated_cursor.execute("SELECT lo_unlink(%s)", (object_id,))

    assert message == OWNS_LARGE_OBJECTS
    assert full_message == OWNS_LARGE_OBJECTS
    # Neither check deleted it
    assert still_there == 1
    assert runtime_check_message(migrated_cursor, role) is None


def test_a_parameter_privilege_of_the_role_is_refused(migrated_cursor, runtime_roles):
    # pg_parameter_acl is shared by the whole server. The grant is for a custom
    # parameter name that is unique to this test and only for the random role of
    # this test, so no other worker is affected, and it is revoked afterwards.
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")
    namespace = f"carelog_test_{token_hex(4)}"
    leaf = "p" + token_hex(4)

    migrated_cursor.execute(
        sql.SQL(PARAMETER_GRANT).format(sql.Identifier(namespace, leaf), sql.Identifier(role))
    )
    try:
        message = runtime_check_message(migrated_cursor, role)
        full_message = capability_check_message(migrated_cursor, create_role, role, "auth")
    finally:
        migrated_cursor.execute(
            sql.SQL(PARAMETER_REVOKE).format(sql.Identifier(namespace, leaf), sql.Identifier(role))
        )

    assert message == PARAMETER_PRIVILEGE
    assert full_message == PARAMETER_PRIVILEGE
    assert runtime_check_message(migrated_cursor, role) is None
    # The revoke left no row of this test's parameter in the catalog of the
    # whole server
    assert fetch_value(
        migrated_cursor,
        "SELECT COUNT(*) FROM pg_parameter_acl WHERE parname = %s",
        (namespace + "." + leaf,),
    ) == 0


def test_a_parameter_privilege_of_public_is_refused_in_a_rolled_back_transaction(
    migrated_cursor, runtime_roles, connect_to_test_postgres
):
    # The PUBLIC row (grantee 0) of the check, on the real catalog. The grant
    # is made in a transaction that is rolled back and for a custom name that
    # is unique to this test, so no other worker can see it (the unit test with
    # a fake cursor in tests/test_postgres_permissions.py covers the text).
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")
    namespace = f"carelog_test_{token_hex(4)}"
    leaf = "p" + token_hex(4)

    connection = connect_to_test_postgres(database=get_database(migrated_cursor))
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                sql.SQL("GRANT SET ON PARAMETER {} TO PUBLIC").format(
                    sql.Identifier(namespace, leaf)
                )
            )
            message = runtime_check_message(cursor, role)
    finally:
        connection.rollback()
        connection.close()

    assert message == PARAMETER_PRIVILEGE
    assert runtime_check_message(migrated_cursor, role) is None


def test_a_runtime_role_that_owns_another_database_is_refused(
    migrated_cursor, runtime_roles, other_database
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")
    other_name = get_database(other_database)

    assert runtime_check_message(migrated_cursor, role) is None

    migrated_cursor.execute(
        sql.SQL("ALTER DATABASE {} OWNER TO {}").format(
            sql.Identifier(other_name), sql.Identifier(role)
        )
    )
    try:
        message = runtime_check_message(migrated_cursor, role)
        full_message = capability_check_message(migrated_cursor, create_role, role, "auth")
        owns_current = fetch_value(
            migrated_cursor,
            "SELECT COUNT(*) FROM pg_database AS d JOIN pg_roles AS r ON r.oid = d.datdba "
            "WHERE d.datname = current_database() AND r.rolname = %s",
            (role,),
        )
    finally:
        migrated_cursor.execute(
            sql.SQL("ALTER DATABASE {} OWNER TO {}").format(
                sql.Identifier(other_name), sql.Identifier(owner)
            )
        )

    # The role owns nothing in the database that is checked: only the
    # ownership of the whole server finds it
    assert owns_current == 0
    assert message == OWNS_OBJECTS
    assert full_message == OWNS_OBJECTS
    assert runtime_check_message(migrated_cursor, role) is None


def test_the_large_object_check_runs_inside_both_install_checks(
    migrated_cursor, runtime_roles, app_database, monkeypatch
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("activation")
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    calls = []
    names = (
        "check_runtime_role",
        "check_large_object_functions",
        "check_runtime_default_privileges",
        "check_definer_function_access",
    )
    for name in names:
        original = getattr(postgres_permissions, name)
        monkeypatch.setattr(postgres_permissions, name, CallRecorder(name, calls, original))

    check_capability_permissions(migrated_cursor, create_role, role, "activation")

    # The runtime check: right after the role check and before the default
    # privileges. Its label names the runtime account.
    assert calls[0] == ("check_runtime_role", (role,))
    assert calls[1] == ("check_large_object_functions", (role, "Runtime account"))
    assert calls[2] == ("check_runtime_default_privileges", (role,))

    del calls[:]
    postgres_permissions.check_app_permissions(migrated_cursor, app_user)

    # The application check: right after the definer function check
    assert calls == [
        ("check_definer_function_access", (app_user, (), "Application account")),
        ("check_large_object_functions", (app_user, "Application account")),
    ]


# H. THE LOCKDOWN MODULE IS FOR ADMINISTRATORS ONLY

LOCKDOWN_MODULE_NAME = "postgres_role_lockdown"

# The directories of the running application. The module may be used by
# install.sh and by an administrator, never by these.
APPLICATION_DIRECTORIES = ("api", "services", "security", "config")


def find_lockdown_references(file_name, source):
    # The lines of a source that name the lockdown module (plain text search)
    problems = []
    line_number = 0

    for line in source.split("\n"):
        line_number = line_number + 1

        if LOCKDOWN_MODULE_NAME in line:
            problems.append(f"{file_name}:{line_number} {line.strip()}")

    return problems


def test_no_application_module_uses_the_lockdown_module():
    problems = []
    scanned = 0

    for directory in APPLICATION_DIRECTORIES:
        paths = sorted((REPOSITORY_DIRECTORY / "carelog" / directory).rglob("*.py"))
        # A scan that finds no file would pass for every source
        assert len(paths) > 0, directory

        for path in paths:
            name = path.relative_to(REPOSITORY_DIRECTORY).as_posix()
            problems.extend(find_lockdown_references(name, path.read_text(encoding="utf-8")))
            scanned = scanned + 1

    assert scanned > 0
    assert problems == []
    # The module exists, where the administrator procedure expects it
    assert (REPOSITORY_DIRECTORY / "carelog" / "database" / "postgres_role_lockdown.py").is_file()


def test_the_lockdown_scan_notices_a_violation():
    # Controls: the scan above must find what it is made to find
    assert find_lockdown_references(
        "carelog/api/example.py",
        "x = 1\nfrom carelog.database import postgres_role_lockdown\n",
    ) == ["carelog/api/example.py:2 from carelog.database import postgres_role_lockdown"]
    assert find_lockdown_references(
        "carelog/services/example.py", "import carelog.database.postgres_role_lockdown as lock"
    ) == [
        "carelog/services/example.py:1 import carelog.database.postgres_role_lockdown as lock"
    ]
    assert find_lockdown_references(
        "carelog/security/example.py", "from carelog.database import postgres_permissions\n"
    ) == []
