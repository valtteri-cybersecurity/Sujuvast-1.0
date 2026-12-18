"""Independent attack tests of the runtime role configuration (SEC-V1-04D-R3,
findings F-04D-4 and F-04D-7).

Written by a test engineer who did not write the implementation. Threat model:
the attacker holds the "activation" runtime database credential. PostgreSQL 16
lets that role persist its own USERSET settings (ALTER ROLE with its own name,
also IN DATABASE) and set them in its session, and no grant prevents it. R3
therefore DETECTS, it does not prevent:

- the install check (postgres_permissions.check_token_logging_settings, run by
  check_runtime_permissions, apply_runtime_permissions and install.sh) refuses
  every persistent setting of the role except the two approved entries, in
  every scope, and the database default and ALTER ROLE ALL rows that carry a
  wrong value;
- the transport guard (token_transport.require_safe_token_transport, run right
  before each definer call) reads the values of its own session and the count
  of unapproved role entries in the catalog, and refuses (503) without sending
  the token.

The tests run on the real PostgreSQL 16 test server as real login roles. A role
setting is changed only on the random role of the fixture (never ALTER ROLE ALL
and never ALTER DATABASE of a shared database). A database level row is made in
a throwaway database of the test, which the helper of tests/conftest.py drops.
Rows of ALTER ROLE ALL are exercised by unit tests with fabricated rows.

Every catalog query of this file is scoped like the isolation audit of
tests/test_parallel_isolation.py demands. Canary tokens are synthetic. A hit
helper returns only the labels of the forms it found, never a token.

Not testable here, separate verification requirements (never claimed by a
green run): the content of the server log (logging_collector is off), a
positive verify-full TLS connection, pgaudit, dsql_audit and Aurora DSQL. The
success of the account activation and acceptance routes through the HTTP layer
is covered by tests/api/test_lifecycle_attacks_http.py and
tests/api/test_lifecycle_api.py.
"""

import ast
import inspect
import logging
from pathlib import Path
from secrets import token_hex

import psycopg
import pytest
from psycopg import sql

from carelog.database import postgres_permissions
from carelog.database.postgres_migrations import activation_verifier_candidate
from carelog.database.repositories import select_token_logging_settings as select_module
from carelog.database.repositories.set_local_lock_timeout import set_local_lock_timeout
from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.security import account_activation
from carelog.security.lifecycle_policy import DEVELOPMENT_LIFECYCLE_TOKEN_POLICY
from carelog.security import token_transport
from carelog.security.lifecycle_support import LifecycleUnavailableError
from carelog.security.token_transport import require_safe_token_transport
from tests.conftest import create_test_database
from tests.lifecycle_attack_support import OUTCOME_VALUE
from tests.lifecycle_attack_support import RoleSession
from tests.lifecycle_attack_support import call_outcome
from tests.lifecycle_attack_support import changed_tables
from tests.lifecycle_attack_support import database_hits
from tests.lifecycle_attack_support import database_snapshot
from tests.lifecycle_attack_support import definer_lab
from tests.lifecycle_attack_support import log_hits
from tests.document_support import install_test_documents
from tests.lifecycle_attack_support import role_setting_names
from tests.lifecycle_attack_support import text_hits
from tests.lifecycle_attack_support import token_canaries
from tests.postgres_helpers import set_token_logging_settings
from tests.test_account_lifecycle_repositories import redemption_setup
from tests.test_account_lifecycle_repositories import scalar
from tests.test_auth_runtime_roles import check_capability_permissions
from tests.test_auth_runtime_roles import runtime_roles
from tests.test_definer_boundary_attacks import FUNCTIONS
from tests.test_definer_boundary_attacks import INSUFFICIENT_PRIVILEGE
from tests.test_definer_boundary_attacks import STATEMENT_OK
from tests.test_definer_boundary_attacks import arrange_call
from tests.test_definer_boundary_attacks import assert_plain_result
from tests.test_definer_boundary_attacks import check_result
from tests.test_definer_boundary_attacks import guard_result
from tests.test_definer_boundary_attacks import open_autocommit
from tests.test_definer_boundary_attacks import own_role_statement
from tests.test_definer_boundary_attacks import statement_result
from tests.test_definer_owner_attacks import assert_refused_with_42501
from tests.security.test_rate_limiter_unit import FakeStore
from tests.security.test_rate_limiter_unit import make_limiter
from tests.security.test_rate_limiter_unit import make_source
from tests.test_definer_race_attacks import CountingDefinerCall
from tests.test_definer_race_attacks import redeem_by_service as redeem_with_verifier

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (definer_lab, runtime_roles)

ROLE_ENTRIES = ["log_parameter_max_length", "log_parameter_max_length_on_error"]

# The exact text of the refusal of a role entry that is not approved. It names
# a fixed scope, never the name or the value of the entry.
NOT_APPROVED_TEMPLATE = (
    "Runtime account has a role setting that is not approved ({}). Manual review required"
)

# The text of the refusal of a missing or wrong value of an approved name
MUST_BE_ZERO_TEMPLATE = (
    "Runtime account must have the role setting {} = 0. "
    "An administrator must run ALTER ROLE ... SET {} = 0"
)

SESSION_DEFAULT_REFUSED_TEMPLATE = "Database default {} is not allowed. Manual review required"
SESSION_DEFAULT_VALUE_TEMPLATE = (
    "Database default {} is not the approved value. Manual review required"
)

# The settings that a holder of the credential can persist on its own role or
# set in its session, and that the guard and the check must both notice. Each
# value is (statement of the persistent role setting, statement in the
# session). A persistent statement is the tail of ALTER ROLE <own role>.
SETTING_CASES = {
    "debug_print_plan": ("SET debug_print_plan = on", "SET debug_print_plan = on"),
    "debug_print_parse": ("SET debug_print_parse = on", "SET debug_print_parse = on"),
    "debug_print_rewritten": (
        "SET debug_print_rewritten = on",
        "SET debug_print_rewritten = on",
    ),
    "log_parameter_max_length_on_error": (
        "SET log_parameter_max_length_on_error = 64",
        "SET log_parameter_max_length_on_error = 64",
    ),
    "standard_conforming_strings": (
        "SET standard_conforming_strings = off",
        "SET standard_conforming_strings = off",
    ),
    "default_transaction_isolation": (
        "SET default_transaction_isolation = 'repeatable read'",
        "SET default_transaction_isolation = 'repeatable read'",
    ),
    "default_transaction_read_only": (
        "SET default_transaction_read_only = on",
        "SET default_transaction_read_only = on",
    ),
    "statement_timeout": ("SET statement_timeout = '5s'", "SET statement_timeout = '5s'"),
    "idle_in_transaction_session_timeout": (
        "SET idle_in_transaction_session_timeout = '5s'",
        "SET idle_in_transaction_session_timeout = '5s'",
    ),
    # A search_path that lists pg_temp first makes the temporary schema exist
    # when the guard reads current_schemas(true), so it is refused as well
    "search_path_pg_temp": (
        "SET search_path = pg_temp, public",
        "SET search_path = pg_temp, public",
    ),
    "search_path_reordered": (
        "SET search_path = public, pg_catalog",
        "SET search_path = public, pg_catalog",
    ),
    "search_path_empty": ("SET search_path = ''", "SET search_path = ''"),
}

# The lock bound of the services (the R1 order: set_local, guard, call)
LOCK_TIMEOUT_MS = account_activation.DEFINER_LOCK_TIMEOUT_MS


# HELPERS


@pytest.fixture
def other_database(connect_to_test_postgres):
    # A throwaway database of this test, for a role row IN DATABASE another
    # database and for database defaults. The helper of tests/conftest.py makes
    # it with a random name and drops it after the test (also its role rows).
    yield from create_test_database(connect_to_test_postgres)


def check_message(cursor, role):
    # The text of the refusal of the production check, or None if it accepts
    message = None
    try:
        postgres_permissions.check_token_logging_settings(cursor, role)
    except RuntimeError as error:
        message = str(error)
    return message


def change_as_role(lab, statement):
    # One statement on an autocommit connection of the activation role itself.
    # Returns STATEMENT_OK or the SQLSTATE.
    connection = open_autocommit(lab.roles.connect("activation"))
    try:
        return statement_result(connection, statement)
    finally:
        connection.close()


def change_as_login(connect, statement):
    # One statement on an autocommit connection of the given login itself.
    # Returns STATEMENT_OK or the SQLSTATE.
    connection = open_autocommit(connect)
    try:
        return statement_result(connection, statement)
    finally:
        connection.close()


def make_verifier(lab, runtime_roles, monkeypatch):
    # Since R03A the redemption sends its raw invitation token on the VERIFIER
    # login (after the transport guard), not on the activation login. The
    # candidate is applied by the fixture helper. Returns (role name, connect).
    owner, create_role = runtime_roles
    install_test_documents(lab.cursor, monkeypatch)
    return create_role.create_activation_verifier(lab.roles.name("activation"))


def redeem_by_service(lab, token_text, connect_verifier):
    return redeem_with_verifier(lab, token_text, connect_verifier)


def restore_approved_settings(lab, role, database_names=()):
    # The administrator puts the random role of the test back to exactly the two
    # approved entries (also after a failure of the test): every row of the
    # role in the listed databases is removed first.
    for database in database_names:
        lab.cursor.execute(
            sql.SQL("ALTER ROLE {} IN DATABASE {} RESET ALL").format(
                sql.Identifier(role), sql.Identifier(database)
            )
        )
    lab.cursor.execute(sql.SQL("ALTER ROLE {} RESET ALL").format(sql.Identifier(role)))
    set_token_logging_settings(lab.cursor, role)


def session_guard_result(session):
    # The transport guard on an open session of the activation account, in its
    # current transaction. The transaction ends afterwards.
    refused = False
    try:
        require_safe_token_transport(session.cursor)
    except LifecycleUnavailableError:
        refused = True
    session.rollback()
    if refused:
        return "refused"
    return "accepted"


def validate_candidate(lab, runtime_roles, verifier_role):
    # The full install check of the candidate (R03A to R03C) with the roles of
    # the lab: it includes the token logging settings of the verifier login
    owner, create_role = runtime_roles
    activation_candidate = activation_verifier_candidate
    activation_candidate.validate(
        lab.cursor,
        activation_role=lab.roles.name("activation"),
        verifier_role=verifier_role,
        owner=owner,
        definer_role=create_role.definer_roles[0],
    )


def connection_guard_result(connect):
    # The transport guard on a NEW connection of the given login. It sends no
    # token. A statement timeout that cancels the guard's own read (57014) is a
    # refusal too: it fails before any token is sent.
    refused = False
    session = RoleSession(connect)
    try:
        try:
            require_safe_token_transport(session.cursor)
        except LifecycleUnavailableError:
            refused = True
        except AuthStatementError as error:
            if error.sqlstate != "57014":
                raise
            refused = True
    finally:
        session.close()
    if refused:
        return "refused"
    return "accepted"


class CallSpy:
    # Wraps a definer call repository function: counts the executions. A call
    # that the guard stopped never reaches it.
    def __init__(self, function):
        self.function = function
        self.calls = 0

    def __call__(self, cursor, *arguments):
        self.calls = self.calls + 1
        return self.function(cursor, *arguments)


def guarded_step(session, spy, arguments):
    # The production order of the services (account_activation._redeem,
    # _complete and _accept): the transaction-local lock bound, the guard on the
    # same cursor as the last statement, then the one definer call. A refusal
    # raises LifecycleUnavailableError before the call.
    set_local_lock_timeout(session.cursor, LOCK_TIMEOUT_MS)
    require_safe_token_transport(session.cursor)
    return call_outcome(spy, session.cursor, arguments)


def activity_texts(cursor):
    # The query texts of every session of this test database
    cursor.execute(
        "SELECT query FROM pg_stat_activity WHERE datname = current_database()"
    )
    texts = []
    for row in cursor.fetchall():
        if row[0] is not None:
            texts.append(row[0])
    return texts


def privilege_fingerprint(cursor, role):
    # Every table, column, schema, function and parameter privilege of the
    # role, as sorted tuples: the exact privileges that a change of a role
    # setting must never change.
    cursor.execute("SELECT oid FROM pg_roles WHERE rolname = %s", (role,))
    role_oid = cursor.fetchone()[0]
    queries = (
        "SELECT c.relname::text, a.privilege_type, a.is_grantable::text "
        "FROM pg_class AS c CROSS JOIN LATERAL aclexplode(c.relacl) AS a "
        "WHERE a.grantee = %s::oid",
        "SELECT c.relname::text || '.' || t.attname::text, a.privilege_type, "
        "a.is_grantable::text FROM pg_attribute AS t "
        "JOIN pg_class AS c ON c.oid = t.attrelid "
        "CROSS JOIN LATERAL aclexplode(t.attacl) AS a WHERE a.grantee = %s::oid",
        "SELECT n.nspname::text, a.privilege_type, a.is_grantable::text "
        "FROM pg_namespace AS n CROSS JOIN LATERAL aclexplode(n.nspacl) AS a "
        "WHERE a.grantee = %s::oid",
        "SELECT p.proname::text, a.privilege_type, a.is_grantable::text "
        "FROM pg_proc AS p CROSS JOIN LATERAL aclexplode(p.proacl) AS a "
        "WHERE a.grantee = %s::oid",
        "SELECT x.parname::text, a.privilege_type, a.is_grantable::text "
        "FROM pg_parameter_acl AS x CROSS JOIN LATERAL aclexplode(x.paracl) AS a "
        "WHERE a.grantee = %s::oid",
    )
    found = []
    for query in queries:
        cursor.execute(query, (role_oid,))
        for row in cursor.fetchall():
            found.append(row)
    return sorted(found)


class FakeSettingsCursor:
    # The cursor of check_token_logging_settings with fabricated catalog rows.
    # Each row is (a row of a role, for all databases, for this database, the
    # setconfig array). No server is read.
    def __init__(self, setting_rows, can_set_superuser_setting=False):
        self.setting_rows = setting_rows
        self.can_set = can_set_superuser_setting
        self.last_query = ""

    def execute(self, query, parameters=()):
        self.last_query = str(query)

    def fetchall(self):
        if "pg_db_role_setting" in self.last_query:
            return list(self.setting_rows)
        if "pg_settings" in self.last_query:
            return [
                ("log_parameter_max_length", "superuser"),
                ("log_parameter_max_length_on_error", "user"),
            ]
        raise AssertionError("unexpected query")

    def fetchone(self):
        if "has_parameter_privilege" in self.last_query:
            return (self.can_set,)
        raise AssertionError("unexpected query")


def fake_role_row(scope, config):
    # scope: "all" (every database), "this" or "other"
    return (True, scope == "all", scope == "this", config)


def fake_default_row(scope, config):
    # A database default (this database) or an ALTER ROLE ALL row
    return (False, scope == "all", scope == "this", config)


def fake_check_message(setting_rows):
    message = None
    try:
        postgres_permissions.check_token_logging_settings(
            FakeSettingsCursor(setting_rows), "carelog_test_fake_role"
        )
    except RuntimeError as error:
        message = str(error)
    return message


APPROVED_ENTRIES = ["log_parameter_max_length=0", "log_parameter_max_length_on_error=0"]


# A. THE APPROVED CONFIGURATION


def test_the_approved_configuration_is_accepted_by_the_check_and_the_guard(definer_lab):
    lab = definer_lab
    role = lab.roles.name("activation")

    assert role_setting_names(lab.cursor, role) == ROLE_ENTRIES
    assert check_message(lab.cursor, role) is None
    assert check_result(lab.cursor, role) == "accepted"
    # The whole install check of the capability (exact privileges, definer
    # functions and the role settings)
    check_capability_permissions(lab.cursor, lab.create_role, role, "activation")
    assert guard_result(lab) == "accepted"


@pytest.mark.parametrize("function_name", FUNCTIONS)
def test_the_guarded_production_sequence_succeeds_with_the_approved_configuration(
    definer_lab, function_name
):
    # Redeem, complete and accept: lock bound, guard and the one definer call on
    # one cursor of a new connection, committed
    lab = definer_lab
    setup = arrange_call(lab, function_name)
    spy = CallSpy(setup["function"])

    session = lab.session()
    try:
        outcome = guarded_step(session, spy, setup["arguments"])
        session.commit()
    finally:
        session.close()

    assert outcome[0] == OUTCOME_VALUE
    assert spy.calls == 1
    assert_plain_result(lab.cursor, function_name, setup)


def test_the_service_redemption_succeeds_with_the_approved_configuration(
    definer_lab, runtime_roles, monkeypatch
):
    lab = definer_lab
    verifier_role, connect_verifier = make_verifier(lab, runtime_roles, monkeypatch)
    cursor = lab.cursor
    setup = redemption_setup(cursor)
    spy = CountingDefinerCall(account_activation.call_redeem_invitation)
    monkeypatch.setattr(account_activation, "call_redeem_invitation", spy)

    redeemed = redeem_by_service(lab, setup["token_text"], connect_verifier)

    assert redeemed.reason == account_activation.REASON_REDEEMED
    assert redeemed.process is not None
    assert spy.calls == 1
    assert spy.sqlstates == []
    assert scalar(cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 1


# B. AN EXTRA PERSISTENT ROLE ENTRY


def test_an_extra_persistent_role_entry_is_refused_by_the_check_and_the_guard(definer_lab):
    lab = definer_lab
    role = lab.roles.name("activation")
    try:
        observed = change_as_role(lab, own_role_statement(role, "SET work_mem = '64MB'"))

        assert observed == STATEMENT_OK
        assert role_setting_names(lab.cursor, role) == [
            "log_parameter_max_length",
            "log_parameter_max_length_on_error",
            "work_mem",
        ]
        assert check_message(lab.cursor, role) == NOT_APPROVED_TEMPLATE.format("all databases")
        assert guard_result(lab) == "refused"
        # The install check of the capability refuses as well
        with pytest.raises(RuntimeError):
            check_capability_permissions(lab.cursor, lab.create_role, role, "activation")
    finally:
        restore_approved_settings(lab, role)

    # Recovery by the administrator: accepted again
    assert check_message(lab.cursor, role) is None
    assert guard_result(lab) == "accepted"


# PostgreSQL 15 and later property, characterized and not flipped: a role that
# is not a superuser cannot persist an unknown custom placeholder (a name such
# as my.<name>) with ALTER ROLE ... SET, also IN DATABASE. It limits the
# attacker: the role can store its own text only under the names that the
# server knows.
PG_PROPERTY_ROLE_PLACEHOLDER_CHANGE = INSUFFICIENT_PRIVILEGE


@pytest.mark.parametrize("scope", ["all_databases", "this_database"])
def test_a_custom_placeholder_is_refused_without_its_name_or_value_in_any_error(
    definer_lab, scope
):
    # The role itself cannot write the placeholder (the PostgreSQL property
    # above), so the administrator connection of the fixture writes it on the
    # random role of the test: the check and the guard must still refuse such
    # an entry (an older installation, a restore or an administrator's
    # mistake) and name a fixed scope only, never the name or the value.
    lab = definer_lab
    role = lab.roles.name("activation")
    name = "my.probe_" + token_hex(6)
    value = "value_" + token_hex(6)
    if scope == "all_databases":
        statement = sql.SQL("ALTER ROLE {} SET {} = {}").format(
            sql.Identifier(role), sql.SQL(name), sql.Literal(value)
        )
        expected = NOT_APPROVED_TEMPLATE.format("all databases")
    else:
        statement = sql.SQL("ALTER ROLE {} IN DATABASE {} SET {} = {}").format(
            sql.Identifier(role), sql.Identifier(lab.database), sql.SQL(name), sql.Literal(value)
        )
        expected = NOT_APPROVED_TEMPLATE.format("this database")

    guard_error = None
    try:
        role_attempt = change_as_role(lab, statement)
        names_after_attempt = role_setting_names(lab.cursor, role)
        # The administrator connection writes the entry
        lab.cursor.execute(statement)
        names_with_entry = role_setting_names(lab.cursor, role)
        message = check_message(lab.cursor, role)
        try:
            lab.env.call("activation", require_safe_token_transport)
        except LifecycleUnavailableError as error:
            guard_error = error
    finally:
        restore_approved_settings(lab, role, [lab.database])

    # The role's own attempt is refused and leaves nothing behind
    assert role_attempt == PG_PROPERTY_ROLE_PLACEHOLDER_CHANGE
    assert names_after_attempt == ROLE_ENTRIES
    # The administrator's entry is in the catalog and is refused
    assert name in names_with_entry
    assert message == expected
    assert name not in message
    assert value not in message
    assert guard_error is not None
    assert guard_error.code == token_transport.UNAVAILABLE_TOKEN_TRANSPORT
    texts = [str(guard_error), repr(guard_error), str(guard_error.args)]
    assert name not in " ".join(texts)
    assert value not in " ".join(texts)
    # Recovery by the administrator
    assert check_message(lab.cursor, role) is None
    assert guard_result(lab) == "accepted"


@pytest.mark.parametrize(
    "statement",
    [
        "SET work_mem = '64MB'",
        "SET lock_timeout = '5s'",
        "SET application_name = 'role_probe'",
        "SET TimeZone = 'UTC'",
        "SET debug_print_plan = off",
        "SET standard_conforming_strings = on",
        "SET default_transaction_isolation = 'read committed'",
        "SET statement_timeout = 0",
    ],
)
def test_even_an_entry_with_a_harmless_or_approved_looking_value_is_refused(
    definer_lab, statement
):
    # The allowlist is the two exact entries: no other name passes, whatever
    # its value is (also the value that the guard would accept)
    lab = definer_lab
    role = lab.roles.name("activation")
    try:
        observed = change_as_role(lab, own_role_statement(role, statement))
        message = check_message(lab.cursor, role)
        guard = guard_result(lab)
    finally:
        restore_approved_settings(lab, role)

    assert observed == STATEMENT_OK
    assert message == NOT_APPROVED_TEMPLATE.format("all databases")
    assert guard == "refused"


# C. A ROW IN DATABASE, FOR THIS DATABASE AND FOR ANOTHER DATABASE


def test_a_role_row_in_this_database_is_refused_by_the_check_and_the_guard(definer_lab):
    lab = definer_lab
    role = lab.roles.name("activation")
    statement = sql.SQL("ALTER ROLE {} IN DATABASE {} SET work_mem = '64MB'").format(
        sql.Identifier(role), sql.Identifier(lab.database)
    )
    try:
        observed = change_as_role(lab, statement)
        message = check_message(lab.cursor, role)
        guard = guard_result(lab)
    finally:
        restore_approved_settings(lab, role, [lab.database])

    assert observed == STATEMENT_OK
    assert message == NOT_APPROVED_TEMPLATE.format("this database")
    assert guard == "refused"


def test_a_role_row_for_another_database_is_refused_by_the_check_and_the_guard(
    definer_lab, other_database
):
    lab = definer_lab
    role = lab.roles.name("activation")
    other_name = other_database.connection.info.dbname
    statement = sql.SQL("ALTER ROLE {} IN DATABASE {} SET work_mem = '64MB'").format(
        sql.Identifier(role), sql.Identifier(other_name)
    )
    try:
        observed = statement_result(lab.cursor.connection, statement)
        message = check_message(lab.cursor, role)
        guard = guard_result(lab)
        # The catalog count of the guard reads the rows of every database
        # (the row of this database does not exist here)
        rows_of_role = role_setting_names(lab.cursor, role)
    finally:
        restore_approved_settings(lab, role, [other_name])

    assert observed == STATEMENT_OK
    assert message == NOT_APPROVED_TEMPLATE.format("another database")
    assert guard == "refused"
    assert "work_mem" in rows_of_role
    assert check_message(lab.cursor, role) is None
    assert guard_result(lab) == "accepted"


def test_the_scope_is_named_from_the_database_of_the_checking_cursor(
    definer_lab, other_database
):
    # The same row of this database is "another database" for a check that
    # runs in the throwaway database
    lab = definer_lab
    role = lab.roles.name("activation")
    statement = sql.SQL("ALTER ROLE {} IN DATABASE {} SET work_mem = '64MB'").format(
        sql.Identifier(role), sql.Identifier(lab.database)
    )
    try:
        observed = change_as_role(lab, statement)
        from_this_database = check_message(lab.cursor, role)
        from_other_database = check_message(other_database, role)
    finally:
        restore_approved_settings(lab, role, [lab.database])

    assert observed == STATEMENT_OK
    assert from_this_database == NOT_APPROVED_TEMPLATE.format("this database")
    assert from_other_database == NOT_APPROVED_TEMPLATE.format("another database")


def test_the_approved_entries_for_another_database_are_accepted(definer_lab, other_database):
    # An approved entry is harmless in every scope
    lab = definer_lab
    role = lab.roles.name("activation")
    other_name = other_database.connection.info.dbname
    statement = sql.SQL(
        "ALTER ROLE {} IN DATABASE {} SET log_parameter_max_length_on_error = 0"
    ).format(sql.Identifier(role), sql.Identifier(other_name))
    try:
        observed = statement_result(lab.cursor.connection, statement)
        message = check_message(lab.cursor, role)
        guard = guard_result(lab)
    finally:
        restore_approved_settings(lab, role, [other_name])

    assert observed == STATEMENT_OK
    assert message is None
    assert guard == "accepted"


def test_an_approved_name_with_another_value_for_another_database_is_refused(
    definer_lab, other_database
):
    lab = definer_lab
    role = lab.roles.name("activation")
    other_name = other_database.connection.info.dbname
    statement = sql.SQL(
        "ALTER ROLE {} IN DATABASE {} SET log_parameter_max_length_on_error = 64"
    ).format(sql.Identifier(role), sql.Identifier(other_name))
    try:
        observed = statement_result(lab.cursor.connection, statement)
        message = check_message(lab.cursor, role)
        guard = guard_result(lab)
    finally:
        restore_approved_settings(lab, role, [other_name])

    name = "log_parameter_max_length_on_error"
    assert observed == STATEMENT_OK
    assert message == MUST_BE_ZERO_TEMPLATE.format(name, name)
    assert guard == "refused"


# The database defaults of a throwaway database: (setting, value, the refusal
# that the check gives, or None if it accepts)
DATABASE_DEFAULT_CASES = [
    ("statement_timeout", "5s", SESSION_DEFAULT_VALUE_TEMPLATE.format("statement_timeout")),
    ("statement_timeout", "0", None),
    ("idle_in_transaction_session_timeout", "5s",
     SESSION_DEFAULT_VALUE_TEMPLATE.format("idle_in_transaction_session_timeout")),
    ("idle_in_transaction_session_timeout", "0", None),
    ("debug_print_plan", "on", SESSION_DEFAULT_VALUE_TEMPLATE.format("debug_print_plan")),
    ("debug_print_plan", "off", None),
    ("debug_print_parse", "on", SESSION_DEFAULT_VALUE_TEMPLATE.format("debug_print_parse")),
    ("debug_print_rewritten", "on", SESSION_DEFAULT_VALUE_TEMPLATE.format("debug_print_rewritten")),
    ("standard_conforming_strings", "off",
     SESSION_DEFAULT_VALUE_TEMPLATE.format("standard_conforming_strings")),
    ("standard_conforming_strings", "on", None),
    ("default_transaction_read_only", "on",
     SESSION_DEFAULT_VALUE_TEMPLATE.format("default_transaction_read_only")),
    ("default_transaction_read_only", "off", None),
    ("default_transaction_isolation", "repeatable read",
     SESSION_DEFAULT_VALUE_TEMPLATE.format("default_transaction_isolation")),
    ("default_transaction_isolation", "read committed", None),
    ("log_parameter_max_length", "64",
     SESSION_DEFAULT_VALUE_TEMPLATE.format("log_parameter_max_length")),
    ("log_parameter_max_length", "0", None),
    ("log_parameter_max_length_on_error", "64",
     SESSION_DEFAULT_VALUE_TEMPLATE.format("log_parameter_max_length_on_error")),
    ("search_path", "public", SESSION_DEFAULT_REFUSED_TEMPLATE.format("search_path")),
    ("search_path", "pg_temp, public", SESSION_DEFAULT_REFUSED_TEMPLATE.format("search_path")),
    # Not a listed setting: ignored by the check
    ("work_mem", "64MB", None),
]


@pytest.mark.parametrize("name, value, expected", DATABASE_DEFAULT_CASES)
def test_a_database_default_is_judged_by_the_check(
    definer_lab, other_database, name, value, expected
):
    # ALTER DATABASE of the throwaway database only; the check runs on a
    # cursor of that database, so the row is the default of "this database"
    lab = definer_lab
    role = lab.roles.name("activation")
    other_database.execute(
        sql.SQL("ALTER DATABASE {} SET {} = {}").format(
            sql.Identifier(other_database.connection.info.dbname),
            sql.SQL(name),
            sql.Literal(value),
        )
    )

    message = check_message(other_database, role)

    assert message == expected
    # The database of the lab has no such row: its check is unaffected
    assert check_message(lab.cursor, role) is None


def test_a_database_default_reaches_the_guard_of_a_new_connection(definer_lab, other_database):
    # A new connection of the activation role to the throwaway database gets
    # the database default as its session value, and the guard refuses a
    # wrong one. The role gets a known password for this one connection (the
    # administrator sets it; no connection of the fixture is used afterwards).
    lab = definer_lab
    role = lab.roles.name("activation")
    other_name = other_database.connection.info.dbname
    password = token_hex(16)
    lab.cursor.execute(
        sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(password))
    )

    cases = (
        ("work_mem", "64MB", "accepted"),
        ("statement_timeout", "5s", "refused"),
        ("debug_print_plan", "on", "refused"),
        ("default_transaction_read_only", "on", "refused"),
        ("standard_conforming_strings", "off", "refused"),
    )
    results = []
    for name, value, expected_guard in cases:
        other_database.execute(
            sql.SQL("ALTER DATABASE {} RESET ALL").format(sql.Identifier(other_name))
        )
        other_database.execute(
            sql.SQL("ALTER DATABASE {} SET {} = {}").format(
                sql.Identifier(other_name), sql.SQL(name), sql.Literal(value)
            )
        )
        connection = lab.connect_to_test_postgres(
            database=other_name, user=role, password=password
        )
        refused = False
        try:
            with connection.cursor() as cursor:
                try:
                    require_safe_token_transport(cursor)
                except LifecycleUnavailableError:
                    refused = True
            connection.rollback()
        finally:
            connection.close()
        observed = "accepted"
        if refused:
            observed = "refused"
        results.append((name, observed, expected_guard))

    for name, observed, expected_guard in results:
        assert observed == expected_guard, name


# D. EVERY SETTING: AS A PERSISTENT ROLE SETTING AND IN THE SESSION


@pytest.mark.parametrize("name", list(SETTING_CASES))
def test_a_persistent_role_setting_is_refused_on_a_new_connection_by_the_check_and_the_guard(
    definer_lab, name
):
    lab = definer_lab
    role = lab.roles.name("activation")
    persistent_statement = SETTING_CASES[name][0]
    try:
        observed = change_as_role(lab, own_role_statement(role, persistent_statement))
        message = check_message(lab.cursor, role)
        guard = guard_result(lab)
    finally:
        restore_approved_settings(lab, role)

    assert observed == STATEMENT_OK
    assert guard == "refused"
    if name == "log_parameter_max_length_on_error":
        # An approved name with another value replaces the approved entry
        assert message == MUST_BE_ZERO_TEMPLATE.format(name, name)
    else:
        assert message == NOT_APPROVED_TEMPLATE.format("all databases")


@pytest.mark.parametrize("name", list(SETTING_CASES))
def test_a_session_setting_inside_the_guarded_session_is_refused_by_the_guard(
    definer_lab, name
):
    lab = definer_lab
    session_statement = SETTING_CASES[name][1]

    session = lab.session("activation")
    try:
        # Control: the same session without the change is accepted
        control = session_guard_result(session)
        session.cursor.execute(session_statement)
        guard = session_guard_result(session)
    finally:
        session.close()

    assert control == "accepted"
    assert guard == "refused"


# E. THE TRANSACTION OF THE CALL


@pytest.mark.parametrize(
    "level",
    [psycopg.IsolationLevel.REPEATABLE_READ, psycopg.IsolationLevel.SERIALIZABLE],
    ids=["repeatable_read", "serializable"],
)
def test_a_transaction_that_begins_at_a_higher_isolation_level_is_refused_by_the_guard(
    definer_lab, level
):
    # BEGIN ISOLATION LEVEL ...: the service never sets a level, so the guard
    # refuses (intended since R3); a raw unguarded call is not affected
    lab = definer_lab
    cursor = lab.cursor
    setup = arrange_call(lab, "redeem")
    spy = CallSpy(setup["function"])
    before = database_snapshot(cursor)

    session = lab.session("activation", level)
    try:
        with pytest.raises(LifecycleUnavailableError) as raised:
            guarded_step(session, spy, setup["arguments"])
        session.rollback()
    finally:
        session.close()

    assert raised.value.code == token_transport.UNAVAILABLE_TOKEN_TRANSPORT
    assert spy.calls == 0
    assert changed_tables(before, database_snapshot(cursor)) == []


TRANSACTION_STATEMENTS = {
    "read_only": ("SET TRANSACTION READ ONLY",),
    "set_repeatable_read": ("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ",),
    "set_serializable": ("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE",),
    "temporary_table": ("CREATE TEMP TABLE guard_probe (x integer)",),
    # The temporary schema of the session stays after the table is dropped
    "dropped_temporary_table": (
        "CREATE TEMP TABLE guard_probe (x integer)",
        "DROP TABLE guard_probe",
    ),
}


@pytest.mark.parametrize("case", list(TRANSACTION_STATEMENTS))
def test_a_transaction_or_session_state_that_the_service_never_creates_is_refused(
    definer_lab, case
):
    lab = definer_lab
    cursor = lab.cursor
    setup = arrange_call(lab, "redeem")
    spy = CallSpy(setup["function"])
    before = database_snapshot(cursor)

    session = lab.session("activation")
    try:
        for statement in TRANSACTION_STATEMENTS[case]:
            session.cursor.execute(statement)
        with pytest.raises(LifecycleUnavailableError) as raised:
            guarded_step(session, spy, setup["arguments"])
        session.rollback()
    finally:
        session.close()

    assert raised.value.code == token_transport.UNAVAILABLE_TOKEN_TRANSPORT
    assert spy.calls == 0
    assert changed_tables(before, database_snapshot(cursor)) == []


def test_a_search_path_that_resolves_to_the_same_schemas_is_not_judged_by_its_name(
    definer_lab,
):
    # Characterization of the guard (not a finding): it reads the effective
    # schemas, so a spelling that resolves exactly like the default, with no
    # temporary schema, is accepted. A role that the attacker controls could
    # set it anyway; what matters is the resolution of the transaction.
    lab = definer_lab
    session = lab.session("activation")
    try:
        session.cursor.execute("SET search_path = public")
        accepted = session_guard_result(session)
        session.cursor.execute("SET search_path = pg_catalog, public")
        also_accepted = session_guard_result(session)
    finally:
        session.close()

    assert accepted == "accepted"
    assert also_accepted == "accepted"


# F. A CHANGE AFTER THE INSTALL CHECK


@pytest.mark.parametrize(
    "name, statement",
    [
        # Not judged by value anywhere: only the catalog count refuses it
        ("work_mem", "SET work_mem = '64MB'"),
        ("statement_timeout", "SET statement_timeout = '5s'"),
    ],
)
def test_a_role_setting_changed_after_the_install_check_is_refused_on_new_and_open_connections(
    definer_lab, runtime_roles, monkeypatch, name, statement
):
    lab = definer_lab
    cursor = lab.cursor
    # The login that SENDS the raw token of a redemption is the verifier
    role, connect_verifier = make_verifier(lab, runtime_roles, monkeypatch)
    setup = redemption_setup(cursor)
    spy = CountingDefinerCall(account_activation.call_redeem_invitation)
    monkeypatch.setattr(account_activation, "call_redeem_invitation", spy)

    # The install check passes, and a connection is open BEFORE the change
    assert check_message(cursor, role) is None
    validate_candidate(lab, runtime_roles, role)
    open_session = RoleSession(connect_verifier)
    try:
        open_before = session_guard_result(open_session)
        observed = change_as_login(connect_verifier, own_role_statement(role, statement))

        new_connection = connection_guard_result(connect_verifier)
        # The open connection has the old values of its own session: only the
        # catalog count of the guard can notice the change
        open_session.cursor.execute("SELECT current_setting('statement_timeout')")
        open_value = open_session.cursor.fetchone()[0]
        open_session.rollback()
        open_after = session_guard_result(open_session)
        message = check_message(cursor, role)
        # The full install check of the candidate refuses the changed verifier
        # role too (the role setting check of check_token_logging_settings)
        with pytest.raises(RuntimeError, match="has a role setting that is not approved"):
            validate_candidate(lab, runtime_roles, role)

        before = database_snapshot(cursor)
        with pytest.raises(LifecycleUnavailableError) as raised:
            redeem_by_service(lab, setup["token_text"], connect_verifier)
        changed = changed_tables(before, database_snapshot(cursor))
        calls_while_refused = spy.calls

        # Recovery by the administrator
        restore_approved_settings(lab, role)
        validate_candidate(lab, runtime_roles, role)
        open_restored = session_guard_result(open_session)
        retried = redeem_by_service(lab, setup["token_text"], connect_verifier)
    finally:
        restore_approved_settings(lab, role)
        open_session.close()

    assert open_before == "accepted"
    assert observed == STATEMENT_OK
    assert new_connection == "refused"
    assert open_value == "0"
    assert open_after == "refused"
    assert message == NOT_APPROVED_TEMPLATE.format("all databases")
    assert raised.value.code == token_transport.UNAVAILABLE_TOKEN_TRANSPORT
    assert calls_while_refused == 0
    assert changed == []
    assert open_restored == "accepted"
    assert retried.reason == account_activation.REASON_REDEEMED
    assert spy.calls == 1


# F2. A VALUE INHERITED FROM A ROLE SETTING THAT WAS REMOVED AGAIN


def setting_source(session, name):
    # The source that PostgreSQL reports for a setting of this session. The
    # setting name is a constant of the test.
    value = session.scalar("SELECT source FROM pg_settings WHERE name = %s", (name,))
    session.rollback()
    return value


@pytest.mark.parametrize(
    "scope, expected_source",
    [("all_databases", "user"), ("this_database", "database user")],
)
def test_a_value_inherited_from_a_removed_role_setting_is_refused_by_the_guard(
    definer_lab, scope, expected_source
):
    # Closed race: the administrator writes an unjudged USERSET setting on the
    # random role, a NEW connection inherits it, the administrator removes the
    # entry again (the catalog count is back to 0), and the open connection
    # still holds the value. Only the inherited count of the guard (the source
    # of the values of this session) can refuse it.
    lab = definer_lab
    cursor = lab.cursor
    role = lab.roles.name("activation")
    setup = arrange_call(lab, "redeem")
    spy = CallSpy(setup["function"])
    if scope == "all_databases":
        write = sql.SQL("ALTER ROLE {} SET synchronous_commit = off").format(
            sql.Identifier(role)
        )
    else:
        write = sql.SQL("ALTER ROLE {} IN DATABASE {} SET synchronous_commit = off").format(
            sql.Identifier(role), sql.Identifier(lab.database)
        )
    before = database_snapshot(cursor)

    victim = None
    try:
        cursor.execute(write)
        victim = lab.session("activation")
        source = setting_source(victim, "synchronous_commit")
        value = victim.scalar("SELECT current_setting('synchronous_commit')")
        victim.rollback()
        # While the entry exists the guard refuses (catalog count)
        with_entry = session_guard_result(victim)

        # The administrator removes the entry: the catalog is clean again
        restore_approved_settings(lab, role, [lab.database])
        catalog_clean = check_message(cursor, role)
        fresh_connection = guard_result(lab)

        # The open connection still holds the inherited value
        still_inherited = victim.scalar("SELECT current_setting('synchronous_commit')")
        victim.rollback()
        with pytest.raises(LifecycleUnavailableError) as raised:
            guarded_step(victim, spy, setup["arguments"])
        victim.rollback()
    finally:
        restore_approved_settings(lab, role, [lab.database])
        if victim is not None:
            victim.close()

    assert source == expected_source
    assert value == "off"
    assert with_entry == "refused"
    # Positive control: the catalog is clean, and a connection opened after the
    # removal is accepted
    assert catalog_clean is None
    assert fresh_connection == "accepted"
    # The open connection is refused by the inherited count, and no definer
    # call happened: not even the counters moved
    assert still_inherited == "off"
    assert raised.value.code == token_transport.UNAVAILABLE_TOKEN_TRANSPORT
    assert spy.calls == 0
    assert changed_tables(before, database_snapshot(cursor)) == []


def test_a_transaction_local_lock_timeout_is_not_an_inherited_value(definer_lab):
    # The service sets lock_timeout with set_config(..., true) right before the
    # guard. Its source is "session", so the inherited count does not trip on
    # it. The normal positive path (the guarded production sequence of group
    # A and the service redemption) covers it end to end.
    lab = definer_lab
    session = lab.session("activation")
    try:
        set_local_lock_timeout(session.cursor, LOCK_TIMEOUT_MS)
        source = session.scalar("SELECT source FROM pg_settings WHERE name = 'lock_timeout'")
        require_safe_token_transport(session.cursor)
        session.rollback()
    finally:
        session.close()

    assert source == "session"


# G. NO RAW TOKEN THROUGH A BADLY CONFIGURED CONNECTION


@pytest.mark.parametrize(
    "statement",
    [
        "SET debug_print_plan = on",
        "SET work_mem = '64MB'",
        "SET log_parameter_max_length_on_error = 64",
    ],
)
def test_the_service_sends_no_token_through_a_role_with_a_wrong_setting(
    definer_lab, runtime_roles, monkeypatch, caplog, capsys, statement
):
    caplog.set_level(logging.DEBUG)
    lab = definer_lab
    cursor = lab.cursor
    # The redemption sends its raw token on the verifier login
    role, connect_verifier = make_verifier(lab, runtime_roles, monkeypatch)
    setup = redemption_setup(cursor)
    canaries = token_canaries(setup["token_text"], setup["token"])
    spy = CountingDefinerCall(account_activation.call_redeem_invitation)
    monkeypatch.setattr(account_activation, "call_redeem_invitation", spy)
    before = database_snapshot(cursor)

    try:
        observed = change_as_login(connect_verifier, own_role_statement(role, statement))
        with pytest.raises(LifecycleUnavailableError) as raised:
            redeem_by_service(lab, setup["token_text"], connect_verifier)
        activity = activity_texts(cursor)
        after = database_snapshot(cursor)
    finally:
        restore_approved_settings(lab, role)

    assert observed == STATEMENT_OK
    assert raised.value.code == token_transport.UNAVAILABLE_TOKEN_TRANSPORT
    # The definer call was never executed: no token left the application
    assert spy.calls == 0
    assert changed_tables(before, after) == []
    # The query texts are reduced to labels first, so that no failing
    # assertion can print a query text
    activity_hits = text_hits(activity, canaries)
    error_hits = text_hits(
        [str(raised.value), repr(raised.value), str(raised.value.args)], canaries
    )
    assert activity_hits == []
    assert error_hits == []
    assert log_hits(caplog, canaries) == []
    assert database_hits(cursor, canaries) == []
    captured = capsys.readouterr()
    assert text_hits([captured.out, captured.err], canaries) == []


@pytest.mark.parametrize(
    "statement",
    [
        "SET debug_print_plan = on",
        "SET work_mem = '64MB'",
        "SET log_parameter_max_length_on_error = 64",
    ],
)
@pytest.mark.parametrize("step", ["inspect", "redeem_pre_read"])
def test_the_activation_login_with_a_wrong_setting_gets_no_raw_invitation_token(
    definer_lab, runtime_roles, monkeypatch, caplog, capsys, statement, step
):
    # R03D: the bounded invitation read sends the RAW invitation token on the
    # ACTIVATION connection (inspection and the pre-read of a redemption). A
    # wrong role setting of the ACTIVATION login must therefore be refused by
    # the transport guard BEFORE the token is bound: the spy on the repository
    # function of the read counts 0 calls. The verifier login stays correct.
    caplog.set_level(logging.DEBUG)
    lab = definer_lab
    cursor = lab.cursor
    verifier_role, connect_verifier = make_verifier(lab, runtime_roles, monkeypatch)
    role = lab.roles.name("activation")
    setup = redemption_setup(cursor)
    canaries = token_canaries(setup["token_text"], setup["token"])
    spy = CountingDefinerCall(account_activation.read_invitation_summary)
    monkeypatch.setattr(account_activation, "read_invitation_summary", spy)
    limiter = make_limiter(FakeStore(), policy_value=DEVELOPMENT_LIFECYCLE_TOKEN_POLICY)
    before = database_snapshot(cursor)

    try:
        observed = change_as_role(lab, own_role_statement(role, statement))
        with pytest.raises(LifecycleUnavailableError) as raised:
            if step == "inspect":
                account_activation.inspect_invitation(
                    setup["token_text"],
                    make_source(),
                    limiter,
                    lab.roles.connect("activation"),
                )
            else:
                redeem_by_service(lab, setup["token_text"], connect_verifier)
        activity = activity_texts(cursor)
        after = database_snapshot(cursor)
    finally:
        restore_approved_settings(lab, role)

    assert observed == STATEMENT_OK
    assert raised.value.code == token_transport.UNAVAILABLE_TOKEN_TRANSPORT
    assert spy.calls == 0
    assert changed_tables(before, after) == []
    assert text_hits(activity, canaries) == []
    assert text_hits(
        [str(raised.value), repr(raised.value), str(raised.value.args)], canaries
    ) == []
    assert log_hits(caplog, canaries) == []
    assert database_hits(cursor, canaries) == []
    captured = capsys.readouterr()
    assert text_hits([captured.out, captured.err], canaries) == []


BAD_SESSION_STATEMENTS = {
    "debug_print_plan": "SET debug_print_plan = on",
    "statement_timeout": "SET statement_timeout = '5s'",
    "default_transaction_isolation": "SET default_transaction_isolation = 'repeatable read'",
    "temporary_table": "CREATE TEMP TABLE guard_probe (x integer)",
}


@pytest.mark.parametrize("function_name", FUNCTIONS)
@pytest.mark.parametrize("case", list(BAD_SESSION_STATEMENTS))
def test_no_definer_function_is_called_through_a_badly_configured_session(
    definer_lab, caplog, capsys, function_name, case
):
    caplog.set_level(logging.DEBUG)
    lab = definer_lab
    cursor = lab.cursor
    setup = arrange_call(lab, function_name)
    canaries = token_canaries(setup["secret_text"], setup["secret"])
    spy = CallSpy(setup["function"])
    before = database_snapshot(cursor)

    session = lab.session("activation")
    try:
        session.cursor.execute(BAD_SESSION_STATEMENTS[case])
        with pytest.raises(LifecycleUnavailableError):
            guarded_step(session, spy, setup["arguments"])
        activity = activity_texts(cursor)
        session.rollback()
    finally:
        session.close()
    after = database_snapshot(cursor)

    # No call: not even the counters that every refused call writes moved
    assert spy.calls == 0
    assert changed_tables(before, after) == []
    activity_hits = text_hits(activity, canaries)
    assert activity_hits == []
    assert log_hits(caplog, canaries) == []
    assert database_hits(cursor, canaries) == []
    captured = capsys.readouterr()
    assert text_hits([captured.out, captured.err], canaries) == []


# H. THE ORDER OF THE R1 LOCK BOUND AND THE GUARD


def test_the_lock_timeout_set_before_the_guard_stays_in_effect_and_ends_with_the_transaction(
    definer_lab,
):
    # The service sets lock_timeout for the transaction right before the guard
    # (tests/security/test_lifecycle_services_unit.py holds the order of the
    # statements). The guard does not judge lock_timeout and does not reset it.
    lab = definer_lab
    session = lab.session("activation")
    try:
        set_local_lock_timeout(session.cursor, LOCK_TIMEOUT_MS)
        before_guard = session.scalar("SELECT current_setting('lock_timeout')")
        require_safe_token_transport(session.cursor)
        after_guard = session.scalar("SELECT current_setting('lock_timeout')")
        session.rollback()
        after_rollback = session.scalar("SELECT current_setting('lock_timeout')")
        session.rollback()
    finally:
        session.close()

    assert before_guard == "5s"
    assert after_guard == "5s"
    assert after_rollback == "0"


def test_the_redemption_runs_the_helper_before_the_pre_read_and_the_triple_before_the_call():
    # Tripwire on the source of _redeem: two transactions. The pre-read of the
    # invitation (R03D, raw token on the activation connection) runs the helper
    # first. The verifier transaction sets the bound, runs the guard, arms the
    # statement timeout of the budget (SEC-V1-04D-R4B, H2) and only then makes
    # the one definer call. The guard demands statement_timeout 0, so the
    # arming must never come before it. Plain string positions.
    source = inspect.getsource(account_activation._redeem)
    marker = "    def work(cursor: object) -> tuple:"
    assert source.count(marker) == 1
    read_part, work_part = source.split(marker)

    assert read_part.count("_prepare_verifier_call(cursor)") == 1
    assert read_part.count("read_invitation_summary(") == 1
    prepared = read_part.find("_prepare_verifier_call(cursor)")
    read = read_part.find("read_invitation_summary(")
    assert 0 <= prepared < read
    assert "execute(" not in read_part[prepared:read]

    bound = work_part.find("set_local_lock_timeout(")
    guard = work_part.find("require_safe_token_transport(")
    arm = work_part.find("arm_statement_timeout(cursor)")
    call = work_part.find("call_redeem_invitation(")
    assert work_part.count("set_local_lock_timeout(") == 1
    assert work_part.count("require_safe_token_transport(") == 1
    assert work_part.count("arm_statement_timeout(cursor)") == 1
    assert work_part.count("call_redeem_invitation(") == 1
    assert 0 <= bound < guard < arm < call
    between = work_part[guard:call]
    assert "execute(" not in between
    assert "select_" not in between
    assert between.count("set_local_") == 0
    # Both runner calls are told not to arm by themselves before the guard
    assert source.count("arm_statement_timeout=False") == 2
    assert source.count("_run_with_retries(") == 2


def test_the_inspection_runs_the_helper_before_the_bounded_invitation_read():
    source = inspect.getsource(account_activation._inspect)

    assert_helper_precedes_every_definer_call(source, ["read_invitation_summary("])


def test_the_process_read_runs_the_helper_before_the_bounded_process_read():
    # R03D: the process read moved to the VERIFIER connection and sends the raw
    # process token, so it is guarded like every other verifier call
    source = inspect.getsource(account_activation._read_process)

    assert_helper_precedes_every_definer_call(source, ["read_activation_process("])


def assert_helper_precedes_every_definer_call(source, call_names):
    # Every definer call of the source is preceded, inside its own work
    # function, by exactly one _prepare_verifier_call(cursor) (the lock bound,
    # the guard and the arming, pinned in the helper by the test below), and
    # nothing that executes SQL or sets a session value sits in between. Each
    # call has its own helper call, and each runner call passes
    # arm_statement_timeout=False (the helper arms it after the guard).
    prepare = "_prepare_verifier_call(cursor)"
    assert source.count(prepare) == len(call_names)
    assert source.count("arm_statement_timeout=False") == len(call_names)
    assert source.count("_run_with_retries(") == len(call_names)
    assert source.count("set_local_lock_timeout(") == 0
    assert source.count("require_safe_token_transport(") == 0
    for name in call_names:
        assert source.count(name) == 1
        call = source.find(name)
        before = source.rfind(prepare, 0, call)
        assert before >= 0
        between = source[before:call]
        assert "execute(" not in between
        assert "set_local_" not in between
        assert "def " not in between
        assert between.count(prepare) == 1


def test_the_helper_holds_the_lock_bound_then_the_guard_then_the_arming_in_order():
    helper = inspect.getsource(account_activation._prepare_verifier_call)
    bound = helper.find("set_local_lock_timeout(")
    guard = helper.find("require_safe_token_transport(")
    arm = helper.find("arm_statement_timeout(cursor)")

    assert helper.count("set_local_lock_timeout(") == 1
    assert helper.count("require_safe_token_transport(") == 1
    assert helper.count("arm_statement_timeout(cursor)") == 1
    assert 0 <= bound < guard < arm


def test_the_completion_runs_the_helper_before_the_verifier_read_and_the_verified_completion():
    # R03B: two verifier transactions, each with its own definer call
    source = inspect.getsource(account_activation._complete)

    assert source.count("call_complete_account_activation(") == 0
    assert_helper_precedes_every_definer_call(
        source, ["read_activation_authenticator(", "complete_verified_activation("]
    )


def test_the_enrollment_start_runs_the_helper_before_the_verifier_start_call():
    # F-R04: the rate limited entry point delegates to _begin_enrollment, which
    # holds the one definer call. The entry point must not make it itself.
    outer = inspect.getsource(account_activation.begin_activation_enrollment)
    assert outer.count("start_activation_enrollment(") == 0
    assert outer.count("_begin_enrollment(") == 1
    assert outer.count("_run_with_retries(") == 0

    source = inspect.getsource(account_activation._begin_enrollment)

    assert_helper_precedes_every_definer_call(source, ["start_activation_enrollment(cursor"])


def test_the_acceptance_runs_the_bound_guard_and_arming_helper_before_each_definer_call():
    # R03C: _accept reaches the lock bound, the guard and the arming of the
    # statement timeout through the one helper _prepare_verifier_call. The
    # same order is pinned in two parts: the helper holds the three statements
    # in order (once each), and _accept calls the helper exactly once, before
    # BOTH definer calls (the replay read and the first acceptance), with
    # nothing but the helper between the helper call and the first call.
    helper = inspect.getsource(account_activation._prepare_verifier_call)
    bound = helper.find("set_local_lock_timeout(")
    guard = helper.find("require_safe_token_transport(")
    arm = helper.find("arm_statement_timeout(cursor)")
    assert helper.count("set_local_lock_timeout(") == 1
    assert helper.count("require_safe_token_transport(") == 1
    assert helper.count("arm_statement_timeout(cursor)") == 1
    assert bound >= 0
    assert bound < guard
    assert guard < arm

    source = inspect.getsource(account_activation._accept)
    prepare = source.find("_prepare_verifier_call(cursor)")
    replay = source.find("call_read_verified_acceptance(")
    first = source.find("call_accept_verified_invitation(")
    assert source.count("_prepare_verifier_call(cursor)") == 1
    assert source.count("call_read_verified_acceptance(") == 1
    assert source.count("call_accept_verified_invitation(") == 1
    # Neither the helper steps nor the legacy call are repeated in _accept
    assert source.count("set_local_lock_timeout(") == 0
    assert source.count("require_safe_token_transport(") == 0
    assert source.count("call_accept_invitation(") == 0
    assert source.count("arm_statement_timeout=False") == 1
    # R03D: the bounded invitation read with the raw token follows the helper
    read = source.find("read_invitation_summary(")
    assert source.count("read_invitation_summary(") == 1
    assert prepare >= 0
    assert prepare < read
    assert read < replay
    assert prepare < first
    for call in (replay, first):
        between = source[prepare:call]
        assert "execute(" not in between
        assert "set_local_" not in between


def test_lock_timeout_is_not_a_judged_setting():
    names = []
    for name, allowed_values in token_transport.REQUIRED_SETTINGS:
        names.append(name)
    assert "lock_timeout" not in names

    settings = safe_settings()
    settings["lock_timeout"] = "5s"
    assert token_transport._has_safe_logging_settings(settings) is True


# I. PRIVILEGES ARE UNCHANGED, WORKERS ARE ISOLATED


def test_the_role_still_cannot_change_the_superuser_setting_and_gets_no_new_grant(definer_lab):
    lab = definer_lab
    cursor = lab.cursor
    role = lab.roles.name("activation")
    before = privilege_fingerprint(cursor, role)

    connection = open_autocommit(lab.roles.connect("activation"))
    try:
        assert_refused_with_42501(connection, "SET log_parameter_max_length = -1")
        assert_refused_with_42501(connection, "RESET log_parameter_max_length")
        assert_refused_with_42501(
            connection, own_role_statement(role, "SET log_parameter_max_length = -1")
        )
    finally:
        connection.close()
    can_set = scalar(
        cursor, "SELECT has_parameter_privilege(%s, 'log_parameter_max_length', 'SET')", (role,)
    )

    # The role changes its own USERSET setting and the guard and the check
    # refuse it: this changes no grant
    try:
        observed = change_as_role(lab, own_role_statement(role, "SET work_mem = '64MB'"))
        during = privilege_fingerprint(cursor, role)
        refused_check = check_message(cursor, role)
        refused_guard = guard_result(lab)
    finally:
        restore_approved_settings(lab, role)
    after = privilege_fingerprint(cursor, role)

    assert can_set is False
    assert observed == STATEMENT_OK
    assert refused_check is not None
    assert refused_guard == "refused"
    assert during == before
    assert after == before
    # The exact privileges of the capability (also the role settings)
    check_capability_permissions(cursor, lab.create_role, role, "activation")
    # No parameter privilege was ever granted to the role
    for entry in after:
        assert entry[0] != "log_parameter_max_length"
        assert entry[0] != "log_parameter_max_length_on_error"


def test_a_second_role_is_not_affected_by_the_settings_of_the_first(definer_lab):
    # Worker isolation: every test has its own random roles, and a role
    # setting reaches only its own role
    lab = definer_lab
    cursor = lab.cursor
    first = lab.roles.name("activation")
    second, connect_second = lab.create_role("activation")
    second_before = role_setting_names(cursor, second)
    try:
        observed = change_as_role(lab, own_role_statement(first, "SET statement_timeout = '5s'"))
        first_message = check_message(cursor, first)
        first_guard = guard_result(lab)
        second_message = check_message(cursor, second)

        connection = connect_second()
        try:
            with connection.cursor() as second_cursor:
                refused = False
                try:
                    require_safe_token_transport(second_cursor)
                except LifecycleUnavailableError:
                    refused = True
            connection.rollback()
        finally:
            connection.close()
    finally:
        restore_approved_settings(lab, first)

    assert first != second
    assert observed == STATEMENT_OK
    assert first_message == NOT_APPROVED_TEMPLATE.format("all databases")
    assert first_guard == "refused"
    assert second_message is None
    assert refused is False
    assert role_setting_names(cursor, second) == second_before == ROLE_ENTRIES


# J. UNIT TESTS WITH FABRICATED ROWS


def safe_settings():
    # A settings dictionary of the guard that holds the first allowed value of
    # every required setting (None only where nothing else is allowed)
    settings = {}
    for name, allowed_values in token_transport.REQUIRED_SETTINGS:
        chosen = allowed_values[0]
        for value in allowed_values:
            if value is not None:
                chosen = value
                break
        settings[name] = chosen
    return settings


def test_the_guard_accepts_the_safe_settings_and_refuses_a_missing_key_or_a_wrong_value():
    assert token_transport._has_safe_logging_settings(safe_settings()) is True

    for name, allowed_values in token_transport.REQUIRED_SETTINGS:
        # A missing key is always refused
        missing = safe_settings()
        del missing[name]
        assert token_transport._has_safe_logging_settings(missing) is False, name

        # None is refused unless None is an allowed value (an extension that
        # is not loaded)
        unknown = safe_settings()
        unknown[name] = None
        expected = None in allowed_values
        assert token_transport._has_safe_logging_settings(unknown) is expected, name

        # A value that is not allowed is refused
        wrong = safe_settings()
        wrong[name] = "not-an-allowed-value"
        assert token_transport._has_safe_logging_settings(wrong) is False, name


def test_the_guard_refuses_an_old_result_without_the_new_keys():
    old_result = {
        "log_parameter_max_length": "0",
        "log_parameter_max_length_on_error": "0",
        "debug_print_plan": "off",
        "auto_explain.log_parameter_max_length": None,
        "pgaudit.log_parameter": None,
        "dsql_audit.log_parameter": None,
    }

    assert token_transport._has_safe_logging_settings(old_result) is False


CHECK_CASES = [
    ("approved_all", [fake_role_row("all", APPROVED_ENTRIES)], None),
    ("approved_this", [fake_role_row("this", APPROVED_ENTRIES)], None),
    (
        "approved_all_and_this",
        [fake_role_row("all", APPROVED_ENTRIES), fake_role_row("this", APPROVED_ENTRIES)],
        None,
    ),
    (
        "approved_split_between_scopes",
        [
            fake_role_row("all", ["log_parameter_max_length=0"]),
            fake_role_row("this", ["log_parameter_max_length_on_error=0"]),
        ],
        None,
    ),
    (
        "null_config_is_skipped",
        [fake_role_row("other", None), fake_role_row("all", APPROVED_ENTRIES)],
        None,
    ),
    (
        "approved_all_and_approved_other",
        [fake_role_row("all", APPROVED_ENTRIES), fake_role_row("other", APPROVED_ENTRIES)],
        None,
    ),
    ("no_rows", [], MUST_BE_ZERO_TEMPLATE.format(ROLE_ENTRIES[0], ROLE_ENTRIES[0])),
    (
        "only_another_database",
        [fake_role_row("other", APPROVED_ENTRIES)],
        MUST_BE_ZERO_TEMPLATE.format(ROLE_ENTRIES[0], ROLE_ENTRIES[0]),
    ),
    (
        "only_max_length",
        [fake_role_row("all", ["log_parameter_max_length=0"])],
        MUST_BE_ZERO_TEMPLATE.format(ROLE_ENTRIES[1], ROLE_ENTRIES[1]),
    ),
    (
        "only_on_error",
        [fake_role_row("all", ["log_parameter_max_length_on_error=0"])],
        MUST_BE_ZERO_TEMPLATE.format(ROLE_ENTRIES[0], ROLE_ENTRIES[0]),
    ),
    (
        "extra_entry_all_databases",
        [fake_role_row("all", APPROVED_ENTRIES + ["debug_print_plan=on"])],
        NOT_APPROVED_TEMPLATE.format("all databases"),
    ),
    (
        "extra_entry_this_database",
        [
            fake_role_row("all", APPROVED_ENTRIES),
            fake_role_row("this", ["work_mem=64MB"]),
        ],
        NOT_APPROVED_TEMPLATE.format("this database"),
    ),
    (
        "extra_entry_another_database",
        [
            fake_role_row("all", APPROVED_ENTRIES),
            fake_role_row("other", ["my.setting=x"]),
        ],
        NOT_APPROVED_TEMPLATE.format("another database"),
    ),
    (
        "extra_entry_before_the_approved_ones",
        [fake_role_row("all", ["my.setting=x"] + APPROVED_ENTRIES)],
        NOT_APPROVED_TEMPLATE.format("all databases"),
    ),
    (
        "max_length_minus_one",
        [fake_role_row("all", ["log_parameter_max_length=-1", APPROVED_ENTRIES[1]])],
        MUST_BE_ZERO_TEMPLATE.format(ROLE_ENTRIES[0], ROLE_ENTRIES[0]),
    ),
    (
        "on_error_64",
        [fake_role_row("all", [APPROVED_ENTRIES[0], "log_parameter_max_length_on_error=64"])],
        MUST_BE_ZERO_TEMPLATE.format(ROLE_ENTRIES[1], ROLE_ENTRIES[1]),
    ),
    (
        "value_with_a_leading_zero",
        [fake_role_row("all", ["log_parameter_max_length=00", APPROVED_ENTRIES[1]])],
        MUST_BE_ZERO_TEMPLATE.format(ROLE_ENTRIES[0], ROLE_ENTRIES[0]),
    ),
    (
        "value_with_a_space",
        [fake_role_row("all", ["log_parameter_max_length= 0", APPROVED_ENTRIES[1]])],
        MUST_BE_ZERO_TEMPLATE.format(ROLE_ENTRIES[0], ROLE_ENTRIES[0]),
    ),
    (
        "value_with_a_trailing_space",
        [fake_role_row("all", [APPROVED_ENTRIES[0], "log_parameter_max_length_on_error=0 "])],
        MUST_BE_ZERO_TEMPLATE.format(ROLE_ENTRIES[1], ROLE_ENTRIES[1]),
    ),
    (
        "empty_value",
        [fake_role_row("all", ["log_parameter_max_length=", APPROVED_ENTRIES[1]])],
        MUST_BE_ZERO_TEMPLATE.format(ROLE_ENTRIES[0], ROLE_ENTRIES[0]),
    ),
    (
        "entry_without_a_separator",
        [fake_role_row("all", ["log_parameter_max_length", APPROVED_ENTRIES[1]])],
        MUST_BE_ZERO_TEMPLATE.format(ROLE_ENTRIES[0], ROLE_ENTRIES[0]),
    ),
    (
        "upper_case_name",
        [fake_role_row("all", ["LOG_PARAMETER_MAX_LENGTH=0"] + APPROVED_ENTRIES)],
        NOT_APPROVED_TEMPLATE.format("all databases"),
    ),
    (
        "longer_name_with_the_approved_prefix",
        [fake_role_row("all", ["log_parameter_max_length_on_error_x=0"] + APPROVED_ENTRIES)],
        NOT_APPROVED_TEMPLATE.format("all databases"),
    ),
    (
        "database_default_search_path",
        [
            fake_role_row("all", APPROVED_ENTRIES),
            fake_default_row("this", ["search_path=public"]),
        ],
        SESSION_DEFAULT_REFUSED_TEMPLATE.format("search_path"),
    ),
    (
        "alter_role_all_search_path",
        [
            fake_role_row("all", APPROVED_ENTRIES),
            fake_default_row("all", ["search_path=pg_temp, public"]),
        ],
        SESSION_DEFAULT_REFUSED_TEMPLATE.format("search_path"),
    ),
    (
        "database_default_statement_timeout",
        [
            fake_role_row("all", APPROVED_ENTRIES),
            fake_default_row("this", ["work_mem=64MB", "statement_timeout=5s"]),
        ],
        SESSION_DEFAULT_VALUE_TEMPLATE.format("statement_timeout"),
    ),
    (
        "alter_role_all_debug_print_plan",
        [
            fake_role_row("all", APPROVED_ENTRIES),
            fake_default_row("all", ["debug_print_plan=on"]),
        ],
        SESSION_DEFAULT_VALUE_TEMPLATE.format("debug_print_plan"),
    ),
    (
        "database_default_log_parameter_max_length",
        [
            fake_role_row("all", APPROVED_ENTRIES),
            fake_default_row("this", ["log_parameter_max_length=-1"]),
        ],
        SESSION_DEFAULT_VALUE_TEMPLATE.format("log_parameter_max_length"),
    ),
    (
        "database_defaults_with_the_approved_values_and_other_names",
        [
            fake_role_row("all", APPROVED_ENTRIES),
            fake_default_row(
                "this",
                [
                    "debug_print_plan=off",
                    "debug_print_parse=off",
                    "debug_print_rewritten=off",
                    "standard_conforming_strings=on",
                    "default_transaction_read_only=off",
                    "default_transaction_isolation=read committed",
                    "statement_timeout=0",
                    "idle_in_transaction_session_timeout=0",
                    "log_parameter_max_length=0",
                    "log_parameter_max_length_on_error=0",
                    "work_mem=64MB",
                    "timezone=UTC",
                ],
            ),
            fake_default_row("all", ["application_name=carelog"]),
        ],
        None,
    ),
]


@pytest.mark.parametrize("name, setting_rows, expected", CHECK_CASES)
def test_the_row_judgement_gives_the_exact_message_for_fabricated_rows(
    name, setting_rows, expected
):
    assert fake_check_message(setting_rows) == expected


def test_a_fabricated_unapproved_entry_never_puts_its_name_or_value_into_the_message():
    name = "my.secret_name_" + token_hex(6)
    value = "secret_value_" + token_hex(6)
    for scope in ("all", "this", "other"):
        message = fake_check_message(
            [fake_role_row("all", APPROVED_ENTRIES), fake_role_row(scope, [name + "=" + value])]
        )

        assert message is not None
        assert name not in message
        assert value not in message


def test_a_superuser_setting_that_the_role_can_set_is_still_refused():
    # The unchanged context block: a role that holds SET on
    # log_parameter_max_length could log its own parameters
    cursor = FakeSettingsCursor(
        [fake_role_row("all", APPROVED_ENTRIES)], can_set_superuser_setting=True
    )

    with pytest.raises(RuntimeError) as error:
        postgres_permissions.check_token_logging_settings(cursor, "carelog_test_fake_role")

    assert str(error.value) == (
        "Runtime account can change the setting log_parameter_max_length. "
        "Manual review required"
    )


def test_check_session_defaults_accepts_every_approved_value_and_refuses_any_other():
    for name, value in postgres_permissions.APPROVED_SESSION_DEFAULTS.items():
        postgres_permissions.check_session_defaults([name + "=" + value])

        with pytest.raises(RuntimeError) as error:
            postgres_permissions.check_session_defaults([name + "=not-approved"])
        assert str(error.value) == SESSION_DEFAULT_VALUE_TEMPLATE.format(name)


def test_check_session_defaults_refuses_search_path_with_any_value_and_ignores_other_names():
    for value in ("public", "", "pg_temp, public", '"$user", public'):
        with pytest.raises(RuntimeError) as error:
            postgres_permissions.check_session_defaults(["search_path=" + value])
        assert str(error.value) == SESSION_DEFAULT_REFUSED_TEMPLATE.format("search_path")

    postgres_permissions.check_session_defaults([])
    postgres_permissions.check_session_defaults(["work_mem=64MB", "timezone=UTC"])
    postgres_permissions.check_session_defaults(["lock_timeout=5s", "application_name=x"])


# K. TRIPWIRES THAT KEEP THE THREE LISTS IN STEP


class FakeSelectCursor:
    # The cursor of select_token_logging_settings: it records the statement
    # and returns one row of the given length
    def __init__(self, width):
        self.query = ""
        self.width = width

    def execute(self, query, parameters=()):
        self.query = str(query)

    def fetchone(self):
        values = []
        for index in range(self.width):
            values.append("value " + str(index))
        return tuple(values)


# The judged settings that are not a database default or an ALTER ROLE ALL row:
# derived values of the session, the catalog count and settings of extensions
NOT_DATABASE_DEFAULTS = (
    "auto_explain.log_parameter_max_length",
    "pgaudit.log_parameter",
    "dsql_audit.log_parameter",
    "transaction_read_only",
    "transaction_isolation",
    "transaction_timeout",
    "effective_schemas",
    "unapproved_role_settings",
    "inherited_role_settings",
)


def array_literals(source, number):
    # The quoted literals of the ARRAY[...] list with this number (0 is the
    # first) in the source text, without the quotes. Plain string positions.
    start = 0
    for index in range(number + 1):
        position = source.find("ARRAY[", start)
        assert position >= 0
        start = position + len("ARRAY[")
    end = source.find("]", start)

    literals = []
    for part in source[start:end].split(","):
        cleaned = part.strip()
        assert cleaned.startswith("'")
        assert cleaned.endswith("'")
        literals.append(cleaned[1:-1])
    return literals


def test_the_approved_role_entries_equal_the_literals_of_the_catalog_query():
    # The count of unapproved entries in select_token_logging_settings and the
    # install check must use the same two entries
    source = inspect.getsource(select_module)
    # Two lists: the approved entries of the catalog count, and the two bare
    # names that the inherited count leaves out
    assert source.count("ARRAY[") == 2
    literals = array_literals(source, 0)
    bare_names = array_literals(source, 1)
    # The count is NULL safe: an entry that cannot be compared counts
    assert "IS NOT TRUE" in source
    assert bare_names == list(postgres_permissions.TOKEN_LOGGING_SETTINGS)

    assert literals == list(postgres_permissions.APPROVED_ROLE_SETTING_ENTRIES)
    assert sorted(literals) == sorted(APPROVED_ENTRIES)

    # Each approved entry is a logging setting with the value 0
    names = []
    for entry in literals:
        name, separator, value = entry.partition("=")
        assert value == "0"
        names.append(name)
    assert sorted(names) == sorted(postgres_permissions.TOKEN_LOGGING_SETTINGS)


def test_every_approved_session_default_matches_the_guard_and_every_guard_setting_is_named():
    required = {}
    for name, allowed_values in token_transport.REQUIRED_SETTINGS:
        required[name] = allowed_values

    for name, value in postgres_permissions.APPROVED_SESSION_DEFAULTS.items():
        assert name in required, name
        assert value in required[name], name

    # A new judged setting must be a database default of the check or be
    # listed as one that cannot be one
    for name in required:
        if name in NOT_DATABASE_DEFAULTS:
            assert name not in postgres_permissions.APPROVED_SESSION_DEFAULTS
        else:
            assert name in postgres_permissions.APPROVED_SESSION_DEFAULTS, name

    # search_path is refused as a default, and the guard reads its effect
    assert "search_path" in postgres_permissions.REFUSED_SESSION_DEFAULTS
    assert required["effective_schemas"] == ("{pg_catalog,public}",)


def test_the_catalog_query_returns_exactly_the_settings_that_the_guard_judges():
    width = len(token_transport.REQUIRED_SETTINGS)
    cursor = FakeSelectCursor(width)

    result = select_module.select_token_logging_settings(cursor)

    names = []
    for name, allowed_values in token_transport.REQUIRED_SETTINGS:
        names.append(name)
    assert sorted(result.keys()) == sorted(names)
    assert len(result) == width
    for name in names:
        if name in (
            "effective_schemas",
            "unapproved_role_settings",
            "inherited_role_settings",
        ):
            continue
        assert "current_setting('" + name + "', true)" in cursor.query, name
    assert "current_schemas(true)" in cursor.query
    assert "session_user" in cursor.query
    # The inherited count reads the source of the values of this session
    assert "pg_catalog.pg_settings" in cursor.query
    assert "'user', 'database user'" in cursor.query


def test_postgres_permissions_does_not_import_the_security_package():
    # The install check must not depend on the runtime security package; this
    # test does the cross-check instead
    tree = ast.parse(Path(postgres_permissions.__file__).read_text(encoding="utf-8"))

    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.append(alias.name)
        if isinstance(node, ast.ImportFrom):
            module = node.module
            if module is None:
                module = ""
            imported.append(module)
            for alias in node.names:
                imported.append(module + "." + alias.name)

    for name in imported:
        assert not name.startswith("carelog.security"), name
        assert name != "carelog.security", name
