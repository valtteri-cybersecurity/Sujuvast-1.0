"""Independent attack tests of the definer functions: token integrity,
combinations of allowed operations, role settings, the trust boundary and raw
token leakage (SEC-V1-04D, groups T, C, R, B and L).

Written by a test engineer who did not write the implementation. Threat
model: the attacker holds the "activation" runtime database credential and has
a direct SQL connection. It chooses its session and role settings, the order
of its statements, and it COMMITS results that the application would refuse.
Every attack statement runs as a real login role with exactly the activation
grants (fixture runtime_roles), never as a superuser or the table owner. The
table owner only sets up and checks. A role setting is changed only on the
random role of the fixture, by that role itself (ALTER ROLE with its own
random name); the fixture drops the role and its settings afterwards.

Characterization tests. A weakness that this phase confirms but does not fix
is pinned by a test whose name contains "currently". It asserts the observed
value against a named module constant F04D_n_OBSERVED_*; the secure value is
in the comment next to it, and the same test also asserts at least one
invariant in the secure direction. A documented PostgreSQL property that a
finding builds on, and a consequence of it, are pinned by F04D_n_PG_PROPERTY_*
and F04D_n_CONSEQUENCE_* constants; they are not the values that a fix flips.
A green run is not an acceptance:

- F-04D-4 (group R, fixed in R3, detected and not prevented): a persistent
  role setting debug_print_plan = on is now refused by
  check_token_logging_settings (startup and install checks) as well as by
  the transport guard (fail closed, a lasting 503).
- F-04D-7 (group R, fixed in R3, detected and not prevented):
  check_token_logging_settings refuses every pg_db_role_setting entry of the
  runtime account other than log_parameter_max_length = 0 and
  log_parameter_max_length_on_error = 0, in every scope (all databases, IN
  DATABASE of this database and of another database), and the transport guard
  refuses the connection of a session whose settings are not the approved
  ones. The persistence itself is a documented PostgreSQL 16 property,
  characterized here and not flipped: the activation account can persist
  "user" settings on its own role: log_parameter_max_length_on_error (also IN
  DATABASE), debug_print_plan, RESET ALL (which removes the required
  log_parameter_max_length_on_error = 0 entry and keeps only the superuser
  setting), default_transaction_isolation, default_transaction_read_only,
  statement_timeout, search_path and standard_conforming_strings. R3 detects
  each of them; no grant can prevent them.
- F-04D-8 (group R): the activation account can change its own password
  (lockout of the application, persistence of a stolen credential).
  PostgreSQL allows it for every password role; the secure value is an
  operational control (a runbook), not a database value.
- F-04D-9 (group B): the activation account can create large objects. Closed
  by SEC-V1-04D-R4 (the administrator step revokes the large object functions
  from PUBLIC); the PostgreSQL default is kept as a characterization.

(F-04D-1 to F-04D-3, F-04D-5 and F-04D-6 are in
tests/test_definer_race_attacks.py.)

debug_print_parse and debug_print_rewritten print the parse and rewrite
trees, where a bind parameter is a Param node and not its value (only the plan
of a custom-plan top-level call folds the token into a Const, which is
debug_print_plan). Since R3 both are checked like debug_print_plan; their
effect in the server log is not testable here.

Not testable here, separate verification requirements (never claimed by a
green run): the content of the server log (logging_collector is off),
pg_stat_statements (not preloaded), a positive verify-full TLS connection,
pgaudit, dsql_audit and Aurora DSQL.

Canary tokens are synthetic. A hit helper returns only the labels of the
forms it found, never a token; no token is part of an assertion message or a
test id.
"""

import logging
from secrets import token_bytes
from secrets import token_hex

import psycopg
import pytest
from psycopg import sql
from psycopg.types.numeric import Int8

from carelog.database import postgres_permissions
from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.database.repositories.call_accept_invitation import call_accept_invitation
from carelog.database.repositories.call_complete_account_activation import (
    call_complete_account_activation,
)
from carelog.database.repositories.call_redeem_invitation import call_redeem_invitation
from carelog.database.repositories.insert_session import insert_session
from carelog.security.lifecycle_support import LifecycleUnavailableError
from carelog.security.session_service import REASON_VALID
from carelog.security.session_service import validate_session
from carelog.security.token_transport import require_safe_token_transport
from carelog.security.tokens import ALLOWED_PURPOSES
from carelog.security.tokens import decode_token
from carelog.security.tokens import generate_token
from carelog.security.tokens import hash_token
from carelog.services.authorization import authorize_read
from carelog.services.authorization import authorize_write
from carelog.services.exceptions import InactiveUserError
from carelog.services.exceptions import OrganizationAccessDeniedError
from carelog.services.exceptions import UserNotFoundError
from tests.legacy_activation_matrix import LEGACY_ACTIVATION
from tests.lifecycle_attack_support import OUTCOME_NULL
from tests.lifecycle_attack_support import OUTCOME_VALUE
from tests.lifecycle_attack_support import SessionCallAction
from tests.lifecycle_attack_support import call_outcome
from tests.lifecycle_attack_support import changed_tables
from tests.lifecycle_attack_support import database_hits
from tests.lifecycle_attack_support import database_snapshot
from tests.lifecycle_attack_support import definer_lab
from tests.lifecycle_attack_support import hold_organization_row
from tests.lifecycle_attack_support import join_workers
from tests.lifecycle_attack_support import log_hits
from tests.lifecycle_attack_support import role_setting_names
from tests.lifecycle_attack_support import start_worker
from tests.lifecycle_attack_support import text_hits
from tests.lifecycle_attack_support import token_canaries
from tests.lifecycle_attack_support import wait_for_blocked_calls
from tests.postgres_helpers import deactivate_user_row
from tests.postgres_helpers import insert_active_identity
from tests.postgres_helpers import insert_invitation
from tests.postgres_helpers import insert_membership
from tests.postgres_helpers import insert_organization
from tests.postgres_helpers import insert_user
from tests.postgres_helpers import make_access
from tests.test_account_lifecycle_repositories import DISPLAY_NAME
from tests.test_account_lifecycle_repositories import FUTURE
from tests.test_account_lifecycle_repositories import PROCESS_LIFETIME
from tests.test_account_lifecycle_repositories import VERIFIER
from tests.test_account_lifecycle_repositories import acceptance_setup
from tests.test_account_lifecycle_repositories import app_env
from tests.test_account_lifecycle_repositories import completion_arguments
from tests.test_account_lifecycle_repositories import completion_setup
from tests.test_account_lifecycle_repositories import current_step
from tests.test_account_lifecycle_repositories import expire
from tests.test_account_lifecycle_repositories import insert_inert_pending_row
from tests.test_account_lifecycle_repositories import insert_pending_authenticator
from tests.test_account_lifecycle_repositories import membership_of
from tests.test_account_lifecycle_repositories import new_organization
from tests.test_account_lifecycle_repositories import new_token
from tests.test_account_lifecycle_repositories import redeem_arguments
from tests.test_account_lifecycle_repositories import redemption_setup
from tests.test_account_lifecycle_repositories import rows
from tests.test_account_lifecycle_repositories import scalar
from tests.test_account_lifecycle_repositories import user_id_of
from tests.test_auth_runtime_roles import runtime_roles
from tests.test_definer_owner_attacks import assert_refused_with_42501
from tests.test_postgres_permissions import app_database
from tests.test_redemption_adoption_attacks import SQUATTER_NAME

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, app_env, definer_lab, runtime_roles)

FUNCTIONS = ["redeem", "accept", "complete"]

# The counters that a refused call may still write before its decision: the
# fences and the lock rows. Every other table must stay unchanged.
COUNTER_TABLES = (
    "account_fences",
    "organization_memberships",
    "organizations",
    "platform_guard",
)

# The top-level call text of the redemption in the activity view
REDEEM_CALL = "carelog_definer.redeem_invitation("

# The only columns that a refused call may change in a row of a counter
# table. The rows themselves stay: their number and every other column.
COUNTER_COLUMNS = {
    "account_fences": ["security_version", "fence_version", "updated_at"],
    "organization_memberships": ["security_version", "fence_version", "updated_at"],
    "organizations": ["security_version", "fence_version", "updated_at"],
    "platform_guard": ["guard_version"],
}

STATEMENT_OK = "ok"
INSUFFICIENT_PRIVILEGE = "42501"
NOT_NULL_VIOLATION = "23502"
UNIQUE_VIOLATION = "23505"
CHECK_VIOLATION = "23514"
STRING_TOO_LONG = "22001"
QUERY_CANCELED = "57014"

INVITED_PERSON_EMAIL = "invited.person@example.com"


# HELPERS


def new_code_digests():
    digests = []
    for index in range(3):
        digests.append(token_bytes(32))
    return digests


def arrange_call(lab, function_name):
    # A valid call of one definer function: its setup, the repository
    # function, its arguments (a list a test may change), the raw secret of
    # the call and where the attacker can read the stored digest of it
    cursor = lab.cursor
    if function_name == "redeem":
        setup = redemption_setup(cursor)
        setup["function"] = call_redeem_invitation
        setup["arguments"] = redeem_arguments(setup, new_token("activation")[2])
        setup["secret_text"] = setup["token_text"]
        setup["secret"] = setup["token"]
        setup["stored_digest"] = (
            "SELECT token_digest FROM invitations WHERE id = %s",
            setup["invitation_id"],
        )
        return setup
    if function_name == "accept":
        setup = acceptance_setup(cursor)
        setup["function"] = call_accept_invitation
        setup["arguments"] = [setup["token"], setup["user_id"], setup["session_digest"]]
        setup["secret_text"] = setup["token_text"]
        setup["secret"] = setup["token"]
        setup["stored_digest"] = (
            "SELECT token_digest FROM invitations WHERE id = %s",
            setup["invitation_id"],
        )
        return setup
    if function_name == "complete":
        setup = completion_setup(lab.env)
        setup["function"] = call_complete_account_activation
        setup["arguments"] = completion_arguments(lab.env, setup)
        setup["secret_text"] = setup["process_text"]
        setup["secret"] = setup["process_token"]
        setup["stored_digest"] = (
            "SELECT process_digest FROM account_activations WHERE id = %s",
            setup["activation_id"],
        )
        return setup
    raise AssertionError("unknown function")


def with_argument(arguments, index, value):
    # A copy of the arguments with one argument replaced
    changed = list(arguments)
    changed[index] = value
    return changed


def run_and_finish(session, function, arguments):
    # One call on the attacker's session. A value or a NULL is committed, an
    # error is rolled back. Returns the outcome of call_outcome.
    outcome = call_outcome(function, session.cursor, arguments)
    if outcome[0] == OUTCOME_VALUE or outcome[0] == OUTCOME_NULL:
        session.commit()
    else:
        session.rollback()
    return outcome


def counter_free_key(table):
    # The key of a counter table without its counter columns in a
    # counter_snapshot
    return table + " without counters"


def counter_snapshot(cursor):
    # database_snapshot, plus a fingerprint of each counter table without its
    # counter columns: the number of rows and a hash of every other column of
    # all rows. The primary key is one of those columns, so the comparison is
    # per row.
    snapshot = database_snapshot(cursor)
    for table in COUNTER_TABLES:
        columns = COUNTER_COLUMNS[table]
        cursor.execute(
            sql.SQL(
                "SELECT COUNT(*), md5(COALESCE(string_agg("
                "(to_jsonb(t) - %s::text[])::text, ',' "
                "ORDER BY (to_jsonb(t) - %s::text[])::text), '')) FROM {} AS t"
            ).format(sql.Identifier(table)),
            (columns, columns),
        )
        snapshot[counter_free_key(table)] = cursor.fetchone()
    return snapshot


def assert_only_counters_changed(before, after):
    # Row level, on two counter_snapshot results: every table other than the
    # counter tables is unchanged, and a counter table keeps its rows and
    # every column of them except COUNTER_COLUMNS (security_version,
    # fence_version and updated_at; guard_version of platform_guard)
    for table in COUNTER_TABLES:
        assert counter_free_key(table) in before
        assert counter_free_key(table) in after
    for table in changed_tables(before, after):
        assert table in COUNTER_TABLES


def statement_result(connection, statement):
    # Runs one statement on an autocommit connection. Returns STATEMENT_OK or
    # the SQLSTATE of the error, never its message.
    sqlstate = None
    try:
        connection.execute(statement)
    except psycopg.Error as error:
        sqlstate = error.sqlstate
    if sqlstate is None:
        return STATEMENT_OK
    return sqlstate


def query_result(connection, statement):
    # The same for a query of one value: (STATEMENT_OK, value) or
    # (SQLSTATE, None)
    sqlstate = None
    value = None
    try:
        value = connection.execute(statement).fetchone()[0]
    except psycopg.Error as error:
        sqlstate = error.sqlstate
    if sqlstate is None:
        return (STATEMENT_OK, value)
    return (sqlstate, None)


def open_autocommit(connect):
    connection = connect()
    connection.autocommit = True
    return connection


def check_result(cursor, role):
    # The production check of the role settings of a runtime account
    refused = False
    try:
        postgres_permissions.check_token_logging_settings(cursor, role)
    except RuntimeError:
        refused = True
    if refused:
        return "refused"
    return "accepted"


def guard_result(lab, capability="activation"):
    # The transport guard on a NEW connection of the activation account (a
    # role setting applies to new sessions). It sends no token.
    refused = False
    try:
        lab.env.call(capability, require_safe_token_transport)
    except LifecycleUnavailableError:
        refused = True
    except AuthStatementError as error:
        # A persisted statement_timeout of 1 ms may cancel the guard's own
        # read (57014): the guard then fails before any token is sent, which
        # is a refusal too. Any other statement error is a defect.
        if error.sqlstate != QUERY_CANCELED:
            raise
        refused = True
    if refused:
        return "refused"
    return "accepted"


def numbered_canaries(texts_and_tokens):
    # The canary forms of several tokens, with a number in each label
    canaries = {}
    number = 0
    for token_text, raw in texts_and_tokens:
        number = number + 1
        forms = token_canaries(token_text, raw)
        for label in forms:
            canaries[label + " " + str(number)] = forms[label]
    return canaries


# T. TOKEN AND EVIDENCE INTEGRITY


@pytest.mark.parametrize("function_name", FUNCTIONS)
def test_a_stored_digest_sent_as_the_raw_token_is_refused(definer_lab, function_name):
    # T1: the activation account may read invitations.token_digest and
    # account_activations.process_digest. Sending a stored digest in place of
    # the raw token gives NULL: the function hashes what it gets.
    lab = definer_lab
    cursor = lab.cursor
    setup = arrange_call(lab, function_name)
    query, row_id = setup["stored_digest"]
    before = counter_snapshot(cursor)

    session = lab.session()
    try:
        stored = bytes(session.scalar(query, (row_id,)))
        forged = run_and_finish(session, setup["function"], with_argument(setup["arguments"], 0, stored))
    finally:
        session.close()

    assert forged == (OUTCOME_NULL, None)
    assert_only_counters_changed(before, counter_snapshot(cursor))

    # Control: the setup was valid, the raw token works
    control_result = lab.env.call(LEGACY_ACTIVATION, setup["function"], *setup["arguments"])
    assert control_result is not None


# The purpose of the right token of each function, and the one wrong purpose
# that the refused matrices of tests/test_account_lifecycle_repositories.py
# already use; the test below takes every other purpose
RIGHT_PURPOSES = {"redeem": "invitation", "accept": "invitation", "complete": "activation"}
MATRIX_PURPOSES = {"redeem": "activation", "accept": "session", "complete": "invitation"}


def other_purposes(function_name):
    purposes = []
    for purpose in ALLOWED_PURPOSES:
        if purpose == RIGHT_PURPOSES[function_name]:
            continue
        if purpose == MATRIX_PURPOSES[function_name]:
            continue
        purposes.append(purpose)
    return purposes


def arrange_wrong_purpose_call(lab, setup, function_name, purpose, number):
    # A row whose stored digest was made for another purpose, and the raw
    # token of it. Returns the arguments of the call.
    cursor = lab.cursor
    token_text = generate_token()
    wrong_digest = hash_token(token_text, purpose=purpose)
    if function_name == "redeem":
        email = "purpose." + str(number) + "@example.com"
        insert_invitation(
            cursor, "member", setup["organization_id"], email, "worker", setup["admin_id"],
            token_digest=wrong_digest,
        )
        return [decode_token(token_text), DISPLAY_NAME, VERIFIER, new_token("activation")[2], 3600]
    if function_name == "accept":
        insert_invitation(
            cursor, "member", setup["organization_id"], "member.person@example.com", "worker",
            setup["admin_id"], token_digest=wrong_digest,
        )
        return [decode_token(token_text), setup["user_id"], setup["session_digest"]]
    # complete: a real redemption whose process digest was made for the
    # other purpose, and a pending authenticator of the new identity
    email = "purpose." + str(number) + "@example.com"
    invitation_text, invitation_token, invitation_digest = new_token("invitation")
    insert_invitation(
        cursor, "member", setup["organization_id"], email, "worker", setup["admin_id"],
        token_digest=invitation_digest,
    )
    activation_id = lab.env.call(
        LEGACY_ACTIVATION, call_redeem_invitation, invitation_token, DISPLAY_NAME, VERIFIER,
        wrong_digest, PROCESS_LIFETIME,
    )
    assert activation_id is not None
    user_id = user_id_of(cursor, email)
    authenticator_id = insert_pending_authenticator(cursor, user_id)
    return [decode_token(token_text), authenticator_id, current_step(cursor), 1, new_code_digests()]


@pytest.mark.parametrize("function_name", FUNCTIONS)
def test_a_token_hashed_for_any_other_purpose_is_refused(definer_lab, function_name):
    # T2: the digest prefix of the function binds the token to its purpose
    lab = definer_lab
    cursor = lab.cursor
    setup = arrange_call(lab, function_name)
    purposes = other_purposes(function_name)
    assert len(purposes) == 5

    outcomes = []
    for number in range(len(purposes)):
        arguments = arrange_wrong_purpose_call(
            lab, setup, function_name, purposes[number], number
        )
        before = counter_snapshot(cursor)
        session = lab.session()
        try:
            outcomes.append(run_and_finish(session, setup["function"], arguments)[0])
        finally:
            session.close()
        assert_only_counters_changed(before, counter_snapshot(cursor))

    expected = []
    for purpose in purposes:
        expected.append(OUTCOME_NULL)
    assert outcomes == expected

    # Control: the setup was valid, the right token works
    control_result = lab.env.call(LEGACY_ACTIVATION, setup["function"], *setup["arguments"])
    assert control_result is not None


REPLAY_COUNTS = {
    "redeem": (
        ("invitation_consumptions", 1),
        ("account_activations", 1),
    ),
    "accept": (
        ("invitation_consumptions", 1),
        # The inviter's membership and the new one
        ("organization_memberships", 2),
    ),
    "complete": (
        ("account_activation_completions", 1),
        ("mfa_recovery_sets", 1),
    ),
}


@pytest.mark.parametrize("function_name", FUNCTIONS)
def test_a_replay_in_the_same_transaction_gives_nothing(definer_lab, function_name):
    # T3: the second call sees the consumption or the completion of the first
    # one (its own write) and is refused; one marker only
    lab = definer_lab
    cursor = lab.cursor
    setup = arrange_call(lab, function_name)

    session = lab.session()
    try:
        first = call_outcome(setup["function"], session.cursor, setup["arguments"])
        second = call_outcome(setup["function"], session.cursor, setup["arguments"])
        session.commit()
    finally:
        session.close()

    assert first[0] == OUTCOME_VALUE
    assert second == (OUTCOME_NULL, None)
    for table, count in REPLAY_COUNTS[function_name]:
        assert scalar(
            cursor, sql.SQL("SELECT COUNT(*) FROM {}").format(sql.Identifier(table))
        ) == count


def test_an_acceptance_by_an_admin_of_another_organization_writes_only_the_invited_membership(
    definer_lab,
):
    # T4: the role of the new membership is the invited role; the other
    # membership, the users row and the platform permissions stay as they are
    lab = definer_lab
    cursor = lab.cursor
    setup = acceptance_setup(cursor)
    other_id = insert_organization(cursor, "Elsewhere")
    insert_membership(cursor, other_id, setup["user_id"], "admin")
    users_before = rows(
        cursor, "SELECT email, role, is_active, lifecycle_state FROM users WHERE id = %s",
        (setup["user_id"],),
    )
    before = database_snapshot(cursor)

    accepted = lab.env.call(
        LEGACY_ACTIVATION,
        call_accept_invitation,
        setup["token"],
        setup["user_id"],
        setup["session_digest"],
    )

    assert accepted is not None
    assert sorted(
        rows(
            cursor,
            "SELECT organization_id, role, is_active FROM organization_memberships "
            "WHERE user_id = %s",
            (setup["user_id"],),
        )
    ) == sorted([(other_id, "admin", True), (setup["organization_id"], "worker", True)])
    assert rows(
        cursor, "SELECT email, role, is_active, lifecycle_state FROM users WHERE id = %s",
        (setup["user_id"],),
    ) == users_before
    assert scalar(
        cursor, "SELECT COUNT(*) FROM platform_permissions WHERE user_id = %s", (setup["user_id"],)
    ) == 0
    # The acceptance writes the platform guard in its first statement
    # (SEC-V1-04D-R1), so the guard is one of the changed tables
    allowed = (
        "account_fences",
        "invitation_consumptions",
        "organization_memberships",
        "organizations",
        "platform_guard",
    )
    changed = changed_tables(before, database_snapshot(cursor))
    for table in changed:
        assert table in allowed
    assert "platform_guard" in changed


def run_authorization(connect_as_app, function, access):
    # One authorization check of the application, in a transaction that is
    # rolled back
    connection = connect_as_app()
    try:
        with connection.cursor() as app_cursor:
            return function(app_cursor, access)
    finally:
        connection.rollback()
        connection.close()


def test_the_counter_bumps_of_a_refused_call_end_no_session_and_no_authorization(
    definer_lab, app_env
):
    # T5: a refused member redemption (expired invitation) still writes the
    # platform guard (statement 1, SEC-V1-04D-R1) and the organization row
    # (statement 2). The counters are lock counters only: a session of a
    # member stays valid and the member stays authorized.
    lab = definer_lab
    cursor = lab.cursor
    app_cursor, connect_as_app = app_env
    setup = redemption_setup(cursor)
    member = insert_active_identity(cursor, "session.member@example.com")
    insert_membership(cursor, setup["organization_id"], member["user_id"], "worker")
    session_token = generate_token()
    insert_session(
        cursor, member["user_id"], hash_token(session_token, purpose="session"), 1, "aal2", FUTURE
    )
    expire(cursor, "invitations", setup["invitation_id"])
    before = counter_snapshot(cursor)

    refused = lab.env.call(
        LEGACY_ACTIVATION, call_redeem_invitation, *redeem_arguments(setup, new_token("activation")[2])
    )

    assert refused is None
    after = counter_snapshot(cursor)
    assert "organizations" in changed_tables(before, after)
    assert "platform_guard" in changed_tables(before, after)
    assert_only_counters_changed(before, after)
    outcome = validate_session(session_token, lab.roles.connect("auth"))
    assert outcome.reason == REASON_VALID
    authorized = run_authorization(
        connect_as_app, authorize_read, make_access(member["user_id"], setup["organization_id"])
    )
    assert authorized["role"] == "worker"


# C. COMBINATIONS OF ALLOWED OPERATIONS (AS ACTIVATION)

EXISTING_STATES = ["active", "deactivated"]


@pytest.mark.parametrize("state", EXISTING_STATES)
def test_an_insert_of_an_existing_address_in_other_letter_case_is_refused_by_privilege(
    definer_lab, state
):
    # C1 and C2 (SEC-V1-04D-R1B): the activation account has no INSERT
    # privilege on users any more, so the insert of an address that already
    # has an active or a deactivated account is refused with 42501, before the
    # unique index on lower(email) is consulted. Nothing is written. The
    # table owner still meets the unique index (the control).
    lab = definer_lab
    cursor = lab.cursor
    user_id = insert_user(cursor, "existing.person@example.com")
    if state == "deactivated":
        deactivate_user_row(cursor, user_id)
    before = database_snapshot(cursor)

    session = lab.session("activation")
    try:
        with pytest.raises(psycopg.errors.InsufficientPrivilege) as error:
            session.cursor.execute(
                "INSERT INTO users (email, display_name, role) VALUES (%s, %s, %s)",
                ("EXISTING.Person@Example.COM", SQUATTER_NAME, "admin"),
            )
        session.rollback()
    finally:
        session.close()

    assert error.value.sqlstate == INSUFFICIENT_PRIVILEGE
    assert changed_tables(before, database_snapshot(cursor)) == []

    with pytest.raises(psycopg.errors.UniqueViolation) as owner_error:
        cursor.execute(
            "INSERT INTO users (email, display_name, role) VALUES (%s, %s, %s)",
            ("EXISTING.Person@Example.COM", SQUATTER_NAME, "admin"),
        )
    assert owner_error.value.sqlstate == UNIQUE_VIOLATION
    assert changed_tables(before, database_snapshot(cursor)) == []


AUTHORIZATION_DENIALS = (UserNotFoundError, InactiveUserError, OrganizationAccessDeniedError)


def test_users_role_admin_grants_nothing_to_a_pending_identity(definer_lab, app_env):
    # C3, report: users.role is read by services/user_validation.get_active_user
    # but never used for authorization. The role of a membership and
    # users.is_active decide (services/authorization._authorize). A pending
    # row with role 'admin' gets nothing. Since SEC-V1-04D-R1B the activation
    # account cannot insert such a row; one can exist only as a historical row
    # of an older installation, which the owner seeds here.
    lab = definer_lab
    cursor = lab.cursor
    app_cursor, connect_as_app = app_env
    organization_id, admin_id = new_organization(cursor)
    insert_inert_pending_row(cursor, "pending.admin@example.com", "Pending Admin", "admin")
    pending_id = user_id_of(cursor, "pending.admin@example.com")
    access = make_access(pending_id, organization_id)

    with pytest.raises(AUTHORIZATION_DENIALS):
        run_authorization(connect_as_app, authorize_read, access)
    with pytest.raises(AUTHORIZATION_DENIALS):
        run_authorization(connect_as_app, authorize_write, access)

    # Even with an admin membership (modelled by the owner; the attacker
    # cannot insert one) the inactive users row decides
    insert_membership(cursor, organization_id, pending_id, "admin")
    with pytest.raises(InactiveUserError):
        run_authorization(connect_as_app, authorize_read, access)
    with pytest.raises(InactiveUserError):
        run_authorization(connect_as_app, authorize_write, access)
    assert scalar(
        cursor, "SELECT COUNT(*) FROM platform_permissions WHERE user_id = %s", (pending_id,)
    ) == 0


def test_an_acceptance_for_an_inert_row_is_refused(definer_lab):
    # C4: an open invitation of an address with an inert pending row, and a
    # session of another identity. The acceptance needs an active identity
    # with its own valid session.
    lab = definer_lab
    cursor = lab.cursor
    setup = acceptance_setup(cursor)
    token_text, token, digest = new_token("invitation")
    insert_invitation(
        cursor, "member", setup["organization_id"], "inert.acceptor@example.com", "worker",
        setup["admin_id"], token_digest=digest,
    )
    # A historical inert row of an older installation, seeded by the owner
    insert_inert_pending_row(cursor, "inert.acceptor@example.com", SQUATTER_NAME, "admin")
    inert_id = user_id_of(cursor, "inert.acceptor@example.com")
    before = counter_snapshot(cursor)

    accepted = lab.env.call(
        LEGACY_ACTIVATION, call_accept_invitation, token, inert_id, setup["session_digest"]
    )

    assert accepted is None
    assert_only_counters_changed(before, counter_snapshot(cursor))
    assert membership_of(cursor, setup["organization_id"], inert_id) == []
    assert scalar(cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 0


def test_a_denied_write_after_a_valid_redemption_leaves_nothing(definer_lab):
    # C5: the redemption succeeds, then a direct write that the account may
    # not make fails with 42501, and the rollback of the transaction takes
    # the redemption with it
    lab = definer_lab
    cursor = lab.cursor
    setup = redemption_setup(cursor)
    before = database_snapshot(cursor)

    session = lab.session()
    try:
        redeemed = call_outcome(
            call_redeem_invitation, session.cursor, redeem_arguments(setup, new_token("activation")[2])
        )
        new_id = session.scalar(
            "SELECT id FROM users WHERE lower(email) = %s", (INVITED_PERSON_EMAIL,)
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege) as error:
            session.cursor.execute(
                "INSERT INTO organization_memberships (organization_id, user_id, role) "
                "VALUES (%s, %s, 'admin')",
                (setup["organization_id"], new_id),
            )
        session.rollback()
    finally:
        session.close()

    assert redeemed[0] == OUTCOME_VALUE
    assert error.value.sqlstate == INSUFFICIENT_PRIVILEGE
    assert changed_tables(before, database_snapshot(cursor)) == []


# R. ROLE SETTINGS THAT PERSIST (PostgreSQL 16 contexts)
#
# The role changes its OWN settings (ALTER ROLE with its own random name).
# Not repeated here: a session SET of a logging setting, a missing role
# setting and the client-side binding cursor
# (tests/test_account_lifecycle_repositories.py, tests/test_postgres_permissions.py).

# PostgreSQL 16 property, documented and characterized, NOT the finding
# target: a role may persist a "user" setting on its own role (ALTER ROLE
# with its own name, also IN DATABASE), and RESET ALL by a non-superuser
# removes every such entry and keeps only the superuser setting. No grant
# prevents it; these values are not flipped.
F04D_7_PG_PROPERTY_ROLE_SETTING_CHANGE = STATEMENT_OK
F04D_7_PG_PROPERTY_SETTINGS_AFTER_RESET_ALL = ["log_parameter_max_length"]

# Finding F-04D-7: fixed in R3 (detected, not prevented). The secure value is
# "refused": check_token_logging_settings refuses any pg_db_role_setting entry
# of the runtime account other than log_parameter_max_length = 0 and
# log_parameter_max_length_on_error = 0, in every scope.
F04D_7_OBSERVED_CHECK_WITH_OTHER_SETTING = "refused"

# Finding F-04D-4: fixed in R3 (detected, not prevented). The secure value is
# "refused": the role setting check notices a persistent debug_print_plan =
# on, as the transport guard does.
F04D_4_OBSERVED_CHECK_RESULT = "refused"

# Finding F-04D-8: open, NOT accepted. PostgreSQL lets every password role
# change its own password, and no grant prevents it. The secure value is an
# operational control (a runbook), not a database value, so this assertion
# documents the behaviour and is not flipped.
F04D_8_OBSERVED_OWN_PASSWORD_CHANGE = STATEMENT_OK


def own_role_statement(role, text):
    # ALTER ROLE of the fixture's random role, by that role itself. `text` is
    # a constant of this module.
    return sql.SQL("ALTER ROLE {} " + text).format(sql.Identifier(role))


def test_the_activation_account_cannot_change_the_superuser_logging_setting(definer_lab):
    # log_parameter_max_length is a superuser setting: no role setting, no
    # session SET and no RESET
    lab = definer_lab
    role = lab.roles.name("activation")
    connection = open_autocommit(lab.roles.connect("activation"))
    try:
        assert_refused_with_42501(
            connection, own_role_statement(role, "SET log_parameter_max_length = -1")
        )
        assert_refused_with_42501(connection, "SET log_parameter_max_length = -1")
        assert_refused_with_42501(connection, "RESET log_parameter_max_length")
        effective = connection.execute(
            "SELECT current_setting('log_parameter_max_length')"
        ).fetchone()[0]
    finally:
        connection.close()

    assert effective == "0"
    assert check_result(lab.cursor, role) == "accepted"


ON_ERROR_SCOPES = ["all_databases", "this_database"]


@pytest.mark.parametrize("scope", ON_ERROR_SCOPES)
def test_the_activation_account_persists_its_own_on_error_logging_setting(
    definer_lab, scope
):
    lab = definer_lab
    role = lab.roles.name("activation")
    if scope == "all_databases":
        statement = own_role_statement(role, "SET log_parameter_max_length_on_error = -1")
    else:
        statement = sql.SQL(
            "ALTER ROLE {} IN DATABASE {} SET log_parameter_max_length_on_error = -1"
        ).format(sql.Identifier(role), sql.Identifier(lab.database))
    connection = open_autocommit(lab.roles.connect("activation"))
    try:
        observed = statement_result(connection, statement)
    finally:
        connection.close()

    # PostgreSQL 16 property (F-04D-7 context), not flipped
    assert observed == F04D_7_PG_PROPERTY_ROLE_SETTING_CHANGE

    # Secure direction: it fails closed. A new guarded connection is refused
    # before any token is sent, and the role setting check refuses (the
    # F-04D-7 target holds here: the entry is one of the two names, with a
    # value other than 0).
    assert guard_result(lab) == "refused"
    assert check_result(lab.cursor, role) == "refused"


def test_a_persistent_debug_print_plan_is_refused_by_the_role_setting_check(
    definer_lab,
):
    lab = definer_lab
    role = lab.roles.name("activation")
    connection = open_autocommit(lab.roles.connect("activation"))
    try:
        observed = statement_result(connection, own_role_statement(role, "SET debug_print_plan = on"))
    finally:
        connection.close()

    # PostgreSQL 16 property (F-04D-7 context), not flipped
    assert observed == F04D_7_PG_PROPERTY_ROLE_SETTING_CHANGE
    # Secure direction: the transport guard refuses every new connection
    # (fail closed: a lasting 503, but no token reaches the plan output)
    assert guard_result(lab) == "refused"
    # Finding F-04D-4: fixed in R3 (detected, not prevented). Secure value:
    # "refused".
    assert check_result(lab.cursor, role) == F04D_4_OBSERVED_CHECK_RESULT


def test_reset_all_removes_the_required_on_error_role_setting(definer_lab):
    lab = definer_lab
    role = lab.roles.name("activation")
    assert role_setting_names(lab.cursor, role) == [
        "log_parameter_max_length",
        "log_parameter_max_length_on_error",
    ]
    connection = open_autocommit(lab.roles.connect("activation"))
    try:
        observed = statement_result(connection, own_role_statement(role, "RESET ALL"))
    finally:
        connection.close()

    # PostgreSQL 16 property (F-04D-7 context), not flipped
    assert observed == F04D_7_PG_PROPERTY_ROLE_SETTING_CHANGE
    assert role_setting_names(lab.cursor, role) == F04D_7_PG_PROPERTY_SETTINGS_AFTER_RESET_ALL

    # Secure direction: the superuser setting stays, and the effective value
    # of the removed log_parameter_max_length_on_error falls back to the
    # server default 0, so no token is logged. The guard judges the values
    # of the session (and the count of unapproved entries, which is 0 here),
    # so it still accepts a new connection; the role setting check refuses
    # because a required entry is missing (fail closed at startup and at the
    # install check, detection of the F-04D-7 change).
    session = lab.session("activation")
    try:
        effective = (
            session.scalar("SELECT current_setting('log_parameter_max_length')"),
            session.scalar("SELECT current_setting('log_parameter_max_length_on_error')"),
        )
        session.rollback()
    finally:
        session.close()
    assert effective == ("0", "0")
    assert guard_result(lab) == "accepted"
    assert check_result(lab.cursor, role) == "refused"


SESSION_DEFAULTS = {
    "default_transaction_isolation": "repeatable read",
    "default_transaction_read_only": "on",
    "statement_timeout": "1",
    "search_path": "",
}


def session_default_consequence(lab, name, setup):
    # What a NEW session of the activation account does with the persisted
    # default. Returns the observed consequence and the counter_snapshot
    # results before and after it.
    cursor = lab.cursor
    before = counter_snapshot(cursor)
    session = lab.session()
    holder = None
    try:
        if name == "default_transaction_isolation":
            consequence = session.scalar("SELECT current_setting('transaction_isolation')")
            forged = with_argument(redeem_arguments(setup, new_token("activation")[2]), 0, token_bytes(32))
            run_and_finish(session, call_redeem_invitation, forged)
        elif name == "default_transaction_read_only":
            consequence = run_and_finish(
                session, call_redeem_invitation, redeem_arguments(setup, new_token("activation")[2])
            )[0]
        elif name == "statement_timeout":
            # The call waits for the organization row longer than 1 ms
            holder = hold_organization_row(lab, setup["organization_id"])
            consequence = run_and_finish(
                session, call_redeem_invitation, redeem_arguments(setup, new_token("activation")[2])
            )[0]
        elif name == "search_path":
            unqualified = query_result(session.connection, "SELECT COUNT(*) FROM invitations")[0]
            session.rollback()
            qualified = run_and_finish(
                session, call_redeem_invitation, redeem_arguments(setup, new_token("activation")[2])
            )[0]
            consequence = (unqualified, qualified)
        else:
            raise AssertionError("unknown setting")
    finally:
        if holder is not None:
            holder.abandon()
        session.close()
    return consequence, before, counter_snapshot(cursor)


SESSION_DEFAULT_CONSEQUENCES = {
    # The application's own calls of this account run under REPEATABLE READ
    # (group H1 of tests/test_definer_race_attacks.py)
    "default_transaction_isolation": "repeatable read",
    # Every call fails: 25006 read_only_sql_transaction
    "default_transaction_read_only": "25006",
    # Every call that waits more than 1 ms fails: 57014 query_canceled
    "statement_timeout": "57014",
    # Unqualified repositories fail (42P01); the definer call still works
    "search_path": ("42P01", OUTCOME_VALUE),
}

# What the transport guard says to a NEW connection with the persisted
# default (R3): every one of them is refused before a token is sent
SESSION_DEFAULT_GUARD_RESULTS = {
    "default_transaction_isolation": "refused",
    "default_transaction_read_only": "refused",
    "statement_timeout": "refused",
    "search_path": "refused",
}


@pytest.mark.parametrize("name", list(SESSION_DEFAULTS))
def test_the_activation_account_persists_session_defaults_on_its_own_role(
    definer_lab, name
):
    lab = definer_lab
    role = lab.roles.name(LEGACY_ACTIVATION)
    setup = redemption_setup(lab.cursor)
    statement = sql.SQL("ALTER ROLE {} SET {} = {}").format(
        sql.Identifier(role), sql.Identifier(name), sql.Literal(SESSION_DEFAULTS[name])
    )
    connection = open_autocommit(lab.roles.connect(LEGACY_ACTIVATION))
    try:
        observed = statement_result(connection, statement)
    finally:
        connection.close()

    # PostgreSQL 16 property (F-04D-7 context), not flipped
    assert observed == F04D_7_PG_PROPERTY_ROLE_SETTING_CHANGE
    assert name in role_setting_names(lab.cursor, role)
    # Finding F-04D-7: fixed in R3 (detected, not prevented). Secure value:
    # "refused" (an entry other than the two log_parameter_*), by the role
    # setting check and by the guard of a new connection.
    assert check_result(lab.cursor, role) == F04D_7_OBSERVED_CHECK_WITH_OTHER_SETTING
    assert guard_result(lab, LEGACY_ACTIVATION) == SESSION_DEFAULT_GUARD_RESULTS[name]

    # The raw consequence (an unguarded call of a holder of the credential)
    # is unchanged: the guard refuses the application's own calls, it cannot
    # stop the raw SQL of the attacker
    consequence, before, after = session_default_consequence(lab, name, setup)
    assert consequence == SESSION_DEFAULT_CONSEQUENCES[name]

    # Secure direction: a failing call writes nothing, a forged call at most
    # the counter columns, and the definer call itself is unaffected by
    # search_path
    if name == "search_path":
        assert "invitation_consumptions" in changed_tables(before, after)
    else:
        assert_only_counters_changed(before, after)


# Consequences of a persisted standard_conforming_strings = off (F-04D-7
# context, fixed in R3: detected, not prevented): the transport guard refuses
# the connection before any token is sent. Only the raw UNGUARDED call of a
# holder of the credential still reaches the function, and every completion
# of such a call fails closed on the recovery code digest CHECK (see
# SCS_OFF_OUTCOMES).
F04D_7_CONSEQUENCE_GUARD_WITH_SCS_OFF = "refused"
F04D_7_CONSEQUENCE_COMPLETION_WITH_SCS_OFF = CHECK_VIOLATION


def test_a_persistent_standard_conforming_strings_off_is_refused_before_any_completion(
    definer_lab,
):
    lab = definer_lab
    cursor = lab.cursor
    role = lab.roles.name(LEGACY_ACTIVATION)
    setup = completion_setup(lab.env)
    arguments = completion_arguments(lab.env, setup)
    connection = open_autocommit(lab.roles.connect(LEGACY_ACTIVATION))
    try:
        observed = statement_result(
            connection, own_role_statement(role, "SET standard_conforming_strings = off")
        )
    finally:
        connection.close()
    before = database_snapshot(cursor)

    # A NEW connection: the production guard first. A refusal ends the path:
    # the call is never made, so no token is sent.
    session = lab.session()
    try:
        effective = session.scalar("SELECT current_setting('standard_conforming_strings')")
        guard = "accepted"
        guarded_outcome = None
        try:
            require_safe_token_transport(session.cursor)
            guarded_outcome = run_and_finish(session, call_complete_account_activation, arguments)
        except LifecycleUnavailableError:
            guard = "refused"
            session.rollback()
    finally:
        session.close()
    after_guarded_path = database_snapshot(cursor)

    # The raw UNGUARDED call on another new connection (a holder of the
    # credential does not call the guard)
    raw_session = lab.session()
    try:
        raw_outcome = run_and_finish(raw_session, call_complete_account_activation, arguments)
    finally:
        raw_session.close()

    # PostgreSQL 16 property (F-04D-7 context), not flipped
    assert observed == F04D_7_PG_PROPERTY_ROLE_SETTING_CHANGE
    assert "standard_conforming_strings" in role_setting_names(cursor, role)
    assert effective == "off"
    # Finding F-04D-7: fixed in R3 (detected, not prevented). Secure value:
    # "refused" (an entry other than the two log_parameter_*).
    assert check_result(cursor, role) == F04D_7_OBSERVED_CHECK_WITH_OTHER_SETTING
    # The guarded path sends nothing: the call was not made, the snapshot is
    # unchanged and the identity is still pending
    assert guard == F04D_7_CONSEQUENCE_GUARD_WITH_SCS_OFF
    assert guarded_outcome is None
    assert changed_tables(before, after_guarded_path) == []
    assert rows(
        cursor, "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (setup["user_id"],)
    ) == [(False, "pending")]

    # Consequence of the raw unguarded call, characterized: fail closed, no
    # partial write, still pending
    assert raw_outcome[0] == F04D_7_CONSEQUENCE_COMPLETION_WITH_SCS_OFF
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert rows(
        cursor, "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (setup["user_id"],)
    ) == [(False, "pending")]


def test_the_activation_account_can_currently_change_its_own_password(definer_lab):
    lab = definer_lab
    role = lab.roles.name("activation")
    other_role = lab.roles.name("auth")
    new_password = token_hex(16)
    connection = open_autocommit(lab.roles.connect("activation"))
    try:
        observed = statement_result(
            connection,
            sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                sql.Identifier(role), sql.Literal(new_password)
            ),
        )
        refused = [
            statement_result(connection, own_role_statement(role, "VALID UNTIL 'infinity'")),
            statement_result(connection, own_role_statement(role, "CREATEROLE")),
            statement_result(
                connection,
                sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                    sql.Identifier(other_role), sql.Literal(token_hex(16))
                ),
            ),
        ]
    finally:
        connection.close()

    # Finding F-04D-8: open, NOT accepted. Secure value: an operational
    # control (a runbook); this PostgreSQL behaviour is not flipped.
    assert observed == F04D_8_OBSERVED_OWN_PASSWORD_CHANGE

    # Secure direction: nothing else about a role can be changed
    assert refused == [INSUFFICIENT_PRIVILEGE, INSUFFICIENT_PRIVILEGE, INSUFFICIENT_PRIVILEGE]

    # The old password no longer works; the new one does
    with pytest.raises(psycopg.OperationalError):
        lab.roles.connect("activation")()
    changed = lab.connect_to_test_postgres(database=lab.database, user=role, password=new_password)
    try:
        current = changed.execute("SELECT current_user").fetchone()[0]
    finally:
        changed.close()
    assert current == role


# B. THE TRUST BOUNDARY
#
# Not repeated: the owner and ACL attacks of tests/test_definer_owner_attacks.py,
# and the 21-entry and empty digest arrays and the wrong-purpose digests of
# the refused matrices. A duplicate digest in the array is the L3 case
# duplicate_code_digest below.

HIJACK_TIMEZONES = ["+14", "-12"]

HIJACK_STATEMENTS = (
    "CREATE TEMP TABLE hijack_calls (name text)",
    "CREATE TEMP TABLE users (id integer, email text, is_active boolean, "
    "lifecycle_state text)",
    "CREATE TEMP TABLE invitations (id integer, token_digest bytea, email_key text)",
    "CREATE TEMP TABLE account_activations (id integer, process_digest bytea)",
    "CREATE TEMP TABLE organizations (id integer, is_active boolean)",
    "CREATE TEMP TABLE account_fences (user_id integer, fence_version bigint)",
    "CREATE FUNCTION pg_temp.sha256(bytea) RETURNS bytea LANGUAGE sql AS "
    "$$ INSERT INTO pg_temp.hijack_calls VALUES ('sha256'); SELECT $1 $$",
    "CREATE FUNCTION pg_temp.lower(text) RETURNS text LANGUAGE sql AS "
    "$$ INSERT INTO pg_temp.hijack_calls VALUES ('lower'); SELECT $1 $$",
    "CREATE FUNCTION pg_temp.decode(text, text) RETURNS bytea LANGUAGE sql AS "
    "$$ INSERT INTO pg_temp.hijack_calls VALUES ('decode'); SELECT $1::bytea $$",
    "CREATE FUNCTION pg_temp.hijack_equal(bytea, bytea) RETURNS boolean LANGUAGE sql AS "
    "$$ INSERT INTO pg_temp.hijack_calls VALUES ('operator'); SELECT true $$",
)

HIJACK_OPERATOR = (
    "CREATE OPERATOR pg_temp.= (LEFTARG = bytea, RIGHTARG = bytea, "
    "FUNCTION = pg_temp.hijack_equal)"
)

# standard_conforming_strings = off is a separate case (test below): it
# changes how the client escapes a text-format bytea array element.
HIJACK_SETTINGS = (
    "SET search_path = pg_temp, public",
    "SET bytea_output = 'escape'",
)


def plant_hijack(session, timezone_name, planted_digest):
    # Temporary objects with the names that the functions use, a planted row
    # that would match the forged token, and the session settings. Each
    # statement in its own transaction, so a refused one does not end the
    # others. Returns the result of the temporary operator.
    session.connection.autocommit = True
    for statement in HIJACK_STATEMENTS:
        session.cursor.execute(statement)
    operator_result = statement_result(session.connection, HIJACK_OPERATOR)
    session.cursor.execute(
        "INSERT INTO pg_temp.invitations VALUES (1, %s, %s)",
        (planted_digest, INVITED_PERSON_EMAIL),
    )
    for statement in HIJACK_SETTINGS:
        session.cursor.execute(statement)
    session.cursor.execute(sql.SQL("SET TimeZone = {}").format(sql.Literal(timezone_name)))
    session.connection.autocommit = False
    return operator_result


def assert_plain_result(cursor, function_name, setup):
    # The committed result equals that of a call in a plain session
    if function_name == "redeem":
        # The process ends PROCESS_LIFETIME after now in UTC, whatever the
        # time zone of the session (a shift would be hours)
        assert scalar(
            cursor,
            "SELECT abs(extract(epoch FROM expires_at - ((now() AT TIME ZONE 'UTC') "
            "+ %s * interval '1 second'))) < 300 FROM account_activations "
            "WHERE invitation_id = %s",
            (PROCESS_LIFETIME, setup["invitation_id"]),
        ) is True
        assert scalar(
            cursor,
            "SELECT mode FROM invitation_consumptions WHERE invitation_id = %s",
            (setup["invitation_id"],),
        ) == "redemption"
    elif function_name == "accept":
        assert membership_of(cursor, setup["organization_id"], setup["user_id"])[0][:2] == (
            "worker",
            True,
        )
    else:
        assert rows(
            cursor, "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (setup["user_id"],)
        ) == [(True, "active")]
        assert scalar(cursor, "SELECT COUNT(*) FROM mfa_recovery_codes") == 3


@pytest.mark.parametrize("timezone_name", HIJACK_TIMEZONES)
@pytest.mark.parametrize("function_name", FUNCTIONS)
def test_temporary_objects_and_session_settings_do_not_change_a_definer_call(
    definer_lab, function_name, timezone_name
):
    # B1: the functions fix search_path = pg_catalog, pg_temp and qualify
    # every name; pg_temp is never searched for functions and operators
    lab = definer_lab
    cursor = lab.cursor
    setup = arrange_call(lab, function_name)
    forged_token = token_bytes(32)
    forged = with_argument(setup["arguments"], 0, forged_token)

    plain = lab.session()
    try:
        plain_forged = call_outcome(setup["function"], plain.cursor, forged)
        plain.rollback()
    finally:
        plain.close()

    session = lab.session()
    try:
        # The planted row would match the forged token if the identity
        # function pg_temp.sha256 and pg_temp.invitations were used
        operator_result = plant_hijack(session, timezone_name, forged_token)
        hijacked_forged = run_and_finish(session, setup["function"], forged)
        hijacked_valid = run_and_finish(session, setup["function"], setup["arguments"])
        hijack_calls = session.scalar("SELECT COUNT(*) FROM pg_temp.hijack_calls")
        planted = session.scalar("SELECT COUNT(*) FROM pg_temp.invitations")
        session.rollback()
    finally:
        session.close()

    # In PostgreSQL 16 an ordinary role may create an operator in its own
    # pg_temp; hijack_calls == 0 below proves that no call used it
    assert operator_result == STATEMENT_OK
    assert plain_forged == (OUTCOME_NULL, None)
    assert hijacked_forged == (OUTCOME_NULL, None)
    assert hijacked_valid[0] == OUTCOME_VALUE
    # The temporary objects were never used, and are unchanged
    assert hijack_calls == 0
    assert planted == 1
    assert_plain_result(cursor, function_name, setup)


RECOVERY_CODE_DIGEST_CHECK = "chk_mfa_recovery_codes_digest"

# The exact SQL of call_complete_account_activation, run without the wrapper
# only to read the constraint name of the error (the wrapper keeps only the
# SQLSTATE)
COMPLETE_STATEMENT = (
    "SELECT carelog_definer.complete_account_activation("
    "%s::bytea, %s::bigint, %s::bigint, %s::integer, %s::bytea[])"
)

# What a valid RAW (unguarded) call gives with standard_conforming_strings =
# off in the session. The transport guard refuses such a session since R3
# (group R); the raw call of a holder of the credential is not guarded.
# psycopg sends the top-level bytes arguments in binary format
# (types/string.py: BytesBinaryDumper is registered last), so redeem and
# accept are unaffected. A list is dumped as a TEXT array by default
# (types/array.py: ListDumper is registered after ListBinaryDumper), and each
# bytes element by BytesDumper with PQescapeByteaConn, which doubles the
# backslash of "\x" when the connection says the setting is off. The server
# then reads each digest as a 66-byte escape-format value, and the CHECK on
# mfa_recovery_codes refuses the completion: fail closed, nothing written.
SCS_OFF_OUTCOMES = {
    "redeem": OUTCOME_VALUE,
    "accept": OUTCOME_VALUE,
    "complete": CHECK_VIOLATION,
}


@pytest.mark.parametrize("function_name", FUNCTIONS)
def test_standard_conforming_strings_off_in_the_session_gives_the_plain_result_or_fails_closed(
    definer_lab, function_name
):
    lab = definer_lab
    cursor = lab.cursor
    setup = arrange_call(lab, function_name)
    forged = with_argument(setup["arguments"], 0, token_bytes(32))
    constraint_name = None

    session = lab.session()
    try:
        session.connection.autocommit = True
        session.cursor.execute("SET standard_conforming_strings = off")
        session.connection.autocommit = False
        forged_outcome = run_and_finish(session, setup["function"], forged)
        before = database_snapshot(cursor)
        valid_outcome = run_and_finish(session, setup["function"], setup["arguments"])
        if function_name == "complete":
            with pytest.raises(psycopg.errors.CheckViolation) as error:
                session.cursor.execute(COMPLETE_STATEMENT, setup["arguments"])
            constraint_name = error.value.diag.constraint_name
            session.rollback()
        after = database_snapshot(cursor)
    finally:
        session.close()

    assert forged_outcome == (OUTCOME_NULL, None)
    assert valid_outcome[0] == SCS_OFF_OUTCOMES[function_name]
    if function_name == "complete":
        # Fail closed on the length CHECK of the recovery code digest; the
        # aborted transaction left nothing, the identity stays pending
        assert constraint_name == RECOVERY_CODE_DIGEST_CHECK
        assert changed_tables(before, after) == []
        assert rows(
            cursor, "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (setup["user_id"],)
        ) == [(False, "pending")]
        # Control: the same call in a plain session completes
        completed = lab.env.call(LEGACY_ACTIVATION, setup["function"], *setup["arguments"])
        assert completed == setup["user_id"]
    else:
        assert_plain_result(cursor, function_name, setup)


@pytest.mark.parametrize("function_name", FUNCTIONS)
def test_a_null_argument_returns_null_without_any_write(definer_lab, function_name):
    # B3: the functions are STRICT; a NULL argument does not even reach the
    # counters
    lab = definer_lab
    cursor = lab.cursor
    setup = arrange_call(lab, function_name)

    for index in range(len(setup["arguments"])):
        before = database_snapshot(cursor)
        session = lab.session()
        try:
            outcome = run_and_finish(
                session, setup["function"], with_argument(setup["arguments"], index, None)
            )
        finally:
            session.close()
        assert outcome == (OUTCOME_NULL, None)
        assert changed_tables(before, database_snapshot(cursor)) == []

    # Control: the setup was valid
    control_result = lab.env.call(LEGACY_ACTIVATION, setup["function"], *setup["arguments"])
    assert control_result is not None


INT_MAX = 2147483647
INT_MIN = -2147483648
BIGINT_MAX = 9223372036854775807
BIGINT_MIN = -9223372036854775808

# (argument index, value, expected outcome) per function: NULL, or a clean
# error whose transaction is rolled back; never a value.
# - A 4096-byte token fails octet_length(token) = 32 (v024 evidence).
# - A display name of 151 characters passes the shape check (btrim length
#   >= 1, no upper bound) and fails the INSERT into users.display_name
#   VARCHAR(150) (v001): 22001.
# - A lifetime of INT_MAX or INT_MIN fails 1 <= lifetime <= 7200.
# - A session digest of 31 or 33 bytes fails octet_length(digest) = 32.
# - An extreme user or authenticator id or material version matches
#   no row; the time step is only compared, never computed with, so an
#   extreme step fails the +-2 step window and does not overflow.
# - A two-dimensional digest array fails array_ndims = 1.
# - A NULL element passes the array checks (ndims and cardinality only) and
#   fails mfa_recovery_codes.code_digest NOT NULL (v020): 23502.
EDGE_CASES = {
    "redeem": (
        (0, b"\x01" * 4096, OUTCOME_NULL),
        (1, "N" * 151, STRING_TOO_LONG),
        (4, INT_MAX, OUTCOME_NULL),
        (4, INT_MIN, OUTCOME_NULL),
    ),
    "accept": (
        (0, b"\x01" * 4096, OUTCOME_NULL),
        (1, INT_MAX, OUTCOME_NULL),
        (1, INT_MIN, OUTCOME_NULL),
        (2, b"\x01" * 31, OUTCOME_NULL),
        (2, b"\x01" * 33, OUTCOME_NULL),
    ),
    "complete": (
        (4, "two_dimensional", OUTCOME_NULL),
        (4, "null_element", NOT_NULL_VIOLATION),
        (2, BIGINT_MAX, OUTCOME_NULL),
        (2, BIGINT_MIN, OUTCOME_NULL),
        (1, BIGINT_MAX, OUTCOME_NULL),
        (3, INT_MAX, OUTCOME_NULL),
    ),
}


def edge_value(value):
    # The digest arrays are made fresh for each case
    if value == "two_dimensional":
        return [[token_bytes(32)], [token_bytes(32)]]
    if value == "null_element":
        return [token_bytes(32), None, token_bytes(32)]
    return value


@pytest.mark.parametrize("function_name", FUNCTIONS)
def test_out_of_range_arguments_give_null_or_a_clean_error(definer_lab, function_name):
    # B3: an oversized token and display name, two-dimensional digests and a
    # NULL element, and extreme integers. Never a value. A NULL changes at
    # most the counter columns; an error rolls back everything, the counters
    # included.
    lab = definer_lab
    cursor = lab.cursor
    setup = arrange_call(lab, function_name)

    for index, value, expected in EDGE_CASES[function_name]:
        before = counter_snapshot(cursor)
        session = lab.session()
        try:
            outcome = run_and_finish(
                session, setup["function"], with_argument(setup["arguments"], index, edge_value(value))
            )
        finally:
            session.close()
        after = counter_snapshot(cursor)
        assert outcome[0] == expected
        if expected == OUTCOME_NULL:
            assert_only_counters_changed(before, after)
        else:
            assert changed_tables(before, after) == []

    # Control: the setup was valid
    control_result = lab.env.call(LEGACY_ACTIVATION, setup["function"], *setup["arguments"])
    assert control_result is not None


def test_accept_invitation_rejects_legacy_bigint_session_id(definer_lab):
    lab = definer_lab
    setup = acceptance_setup(lab.cursor)
    before = database_snapshot(lab.cursor, skip=())
    arguments = (setup["token"], setup["user_id"], Int8(setup["session_id"]))

    session = lab.session()
    try:
        outcome = run_and_finish(session, call_accept_invitation, arguments)
    finally:
        session.close()

    assert outcome[0] == "42846"
    assert database_snapshot(lab.cursor, skip=()) == before


META_DISPLAY_NAME = "O'Brien \"--\" $carelog$ ); DROP TABLE users; -- \\ %s"
META_VERIFIER = "$argon2id$v=19$m=65536,t=3,p=4$'; DROP TABLE users; --$carelog$"

REDEMPTION_TABLES = [
    "account_activations",
    "account_auth_state",
    "account_fences",
    "invitation_consumptions",
    "organizations",
    "password_credentials",
    "platform_guard",
    "users",
]


def test_sql_meta_characters_are_stored_literally(definer_lab):
    # B4: quotes, comments and the dollar quote of the migrations in the
    # display name and the verifier are values, never SQL
    lab = definer_lab
    cursor = lab.cursor
    setup = redemption_setup(cursor)
    before = database_snapshot(cursor)

    activation_id = lab.env.call(
        LEGACY_ACTIVATION,
        call_redeem_invitation,
        setup["token"],
        META_DISPLAY_NAME,
        META_VERIFIER,
        new_token("activation")[2],
        PROCESS_LIFETIME,
    )

    assert activation_id is not None
    user_id = user_id_of(cursor, INVITED_PERSON_EMAIL)
    assert scalar(cursor, "SELECT display_name FROM users WHERE id = %s", (user_id,)) == (
        META_DISPLAY_NAME
    )
    assert scalar(
        cursor, "SELECT verifier FROM password_credentials WHERE user_id = %s", (user_id,)
    ) == META_VERIFIER
    assert changed_tables(before, database_snapshot(cursor)) == REDEMPTION_TABLES


def test_prepare_execute_and_explain_analyze_behave_as_the_call(definer_lab):
    # B5: a prepared statement and EXPLAIN ANALYZE run the function as it is:
    # one redemption, a replay gives NULL, and the plan text holds no token
    lab = definer_lab
    cursor = lab.cursor
    setup = redemption_setup(cursor)
    second_text, second_token, second_digest = new_token("invitation")
    second_id, second_digest = insert_invitation(
        cursor, "member", setup["organization_id"], "explain.person@example.com", "worker",
        setup["admin_id"], token_digest=second_digest,
    )

    session = lab.session()
    try:
        session.cursor.execute(
            "PREPARE attack_redeem(bytea, text, text, bytea, integer) AS "
            "SELECT carelog_definer.redeem_invitation($1, $2, $3, $4, $5)"
        )
        results = []
        for attempt in range(2):
            results.append(
                session.scalar(
                    sql.SQL("EXECUTE attack_redeem({}, {}, {}, {}, {})").format(
                        sql.Literal(setup["token"]),
                        sql.Literal(DISPLAY_NAME),
                        sql.Literal(VERIFIER),
                        sql.Literal(new_token("activation")[2]),
                        sql.Literal(PROCESS_LIFETIME),
                    )
                )
            )
        session.cursor.execute("DEALLOCATE attack_redeem")
        session.cursor.execute(
            "EXPLAIN (ANALYZE, COSTS OFF, TIMING OFF, SUMMARY OFF) "
            "SELECT carelog_definer.redeem_invitation("
            "%s::bytea, %s::text, %s::text, %s::bytea, %s::integer)",
            (second_token, DISPLAY_NAME, VERIFIER, new_token("activation")[2], PROCESS_LIFETIME),
        )
        plan_lines = []
        for row in session.cursor.fetchall():
            plan_lines.append(row[0])
        session.commit()
    finally:
        session.close()

    assert results[0] is not None
    assert results[1] is None
    hits = text_hits(plan_lines, token_canaries(second_text, second_token))
    assert hits == []
    consumed = rows(
        cursor,
        "SELECT invitation_id, mode FROM invitation_consumptions ORDER BY invitation_id",
    )
    assert consumed == sorted([(setup["invitation_id"], "redemption"), (second_id, "redemption")])


def test_copy_into_users_is_refused_for_every_column_list(definer_lab):
    # B5 (SEC-V1-04D-R1B): the activation account has no INSERT privilege on
    # users at all, so COPY FROM STDIN is refused with 42501 for the former
    # three columns and for every column that was never granted. No row is
    # written, and a plain INSERT is refused the same way.
    lab = definer_lab
    cursor = lab.cursor
    before = database_snapshot(cursor)
    copies = (
        (
            "COPY users (email, display_name, role) FROM STDIN",
            ("copied.person@example.com", "Copied Person", "admin"),
        ),
        ("COPY users (email) FROM STDIN", ("copied.email@example.com",)),
        (
            "COPY users (email, display_name, role, is_active) FROM STDIN",
            ("active.copy@example.com", "Active Copy", "admin", True),
        ),
        (
            "COPY users (email, display_name, lifecycle_state) FROM STDIN",
            ("state.copy@example.com", "State Copy", "active"),
        ),
        ("COPY users (id, email) FROM STDIN", (999999, "id.copy@example.com")),
    )

    session = lab.session("activation")
    try:
        for statement, row in copies:
            with pytest.raises(psycopg.errors.InsufficientPrivilege) as error:
                with session.cursor.copy(statement) as copy:
                    copy.write_row(row)
            session.rollback()
            assert error.value.sqlstate == INSUFFICIENT_PRIVILEGE

        with pytest.raises(psycopg.errors.InsufficientPrivilege) as insert_error:
            session.cursor.execute(
                "INSERT INTO users (email, display_name, role) VALUES (%s, %s, %s)",
                ("inserted.person@example.com", "Inserted Person", "admin"),
            )
        session.rollback()
    finally:
        session.close()

    assert insert_error.value.sqlstate == INSUFFICIENT_PRIVILEGE
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert scalar(
        cursor, "SELECT COUNT(*) FROM users WHERE email LIKE %s", ("%.copy@example.com",)
    ) == 0


# Finding F-04D-9: closed by SEC-V1-04D-R4. The runtime account needs no large
# objects (they are storage that outlives its transactions), so an
# administrator revokes the large object functions from PUBLIC
# (postgres_permissions.LARGE_OBJECT_ADMIN_STEP, applied to every fixture
# database by tests/conftest.py). This is the secure value, flipped from
# STATEMENT_OK.
F04D_9_OBSERVED_LARGE_OBJECT_CREATE = INSUFFICIENT_PRIVILEGE

# The PostgreSQL 16 default WITHOUT that administrator step: PUBLIC can execute
# the large object functions, so any account can create a large object. This is
# a property of PostgreSQL, kept as a characterization. It is NOT secure and
# only the administrator step above (checked at installation) closes it.
PG_PROPERTY_PUBLIC_CAN_CREATE_LARGE_OBJECT_WITHOUT_ADMIN_STEP = STATEMENT_OK


# The large object functions that touch server files. initdb already revokes
# them from PUBLIC, so they are not part of the PostgreSQL default that the
# characterization below restores. Granting them back to PUBLIC would expose
# server files (lo_import reads, lo_export writes) to every account.
SERVER_FILE_LARGE_OBJECT_FUNCTIONS = (
    ("lo_import", "text"),
    ("lo_import", "text, oid"),
    ("lo_export", "oid, text"),
)


def test_the_activation_account_cannot_create_a_large_object(definer_lab):
    lab = definer_lab
    cursor = lab.cursor
    role = lab.roles.name("activation")
    owner_oid = scalar(cursor, "SELECT lo_from_bytea(0, %s)", (b"synthetic owner data",))
    connection = open_autocommit(lab.roles.connect("activation"))
    own_oid = None
    try:
        created, own_oid = query_result(connection, "SELECT lo_create(0)")
        read_other = statement_result(
            connection, sql.SQL("SELECT lo_get({})").format(sql.Literal(owner_oid))
        )
        server_import = statement_result(connection, "SELECT lo_import('/etc/hostname')")
    finally:
        connection.close()
        cursor.execute("SELECT lo_unlink(%s)", (owner_oid,))
        if own_oid is not None:
            # Only reached if the creation was wrongly allowed
            cursor.execute("SELECT lo_unlink(%s)", (own_oid,))

    # Finding F-04D-9: closed by SEC-V1-04D-R4
    assert created == F04D_9_OBSERVED_LARGE_OBJECT_CREATE
    # No large object of another owner can be read, no server file can be
    # imported, and nothing is left behind
    assert read_other == INSUFFICIENT_PRIVILEGE
    assert server_import == INSUFFICIENT_PRIVILEGE
    assert scalar(
        cursor,
        "SELECT COUNT(*) FROM pg_largeobject_metadata AS m "
        "JOIN pg_roles AS r ON r.oid = m.lomowner WHERE r.rolname = %s",
        (role,),
    ) == 0


def test_postgresql_lets_public_create_a_large_object_without_the_administrator_step(
    definer_lab,
):
    # Characterization of the PostgreSQL default, not of CareLog's security:
    # the revoke of the fixture database is undone inside the database of this
    # test only (a database of its own, dropped by the fixture), and restored
    # at the end. Only the functions that are PUBLIC by default are granted
    # back: the server file functions never were. The role is made first: its install check refuses a database
    # where PUBLIC can execute the large object functions.
    lab = definer_lab
    cursor = lab.cursor
    role = lab.roles.name("activation")
    connect = lab.roles.connect("activation")
    owner_oid = scalar(cursor, "SELECT lo_from_bytea(0, %s)", (b"synthetic owner data",))
    own_oid = None
    connection = None

    for name, argument_types in postgres_permissions.LARGE_OBJECT_FUNCTIONS:
        if (name, argument_types) in SERVER_FILE_LARGE_OBJECT_FUNCTIONS:
            continue
        cursor.execute(
            "GRANT EXECUTE ON FUNCTION pg_catalog."
            + name
            + "("
            + argument_types
            + ") TO PUBLIC"
        )

    try:
        connection = open_autocommit(connect)
        created, own_oid = query_result(connection, "SELECT lo_create(0)")
        read_other = statement_result(
            connection, sql.SQL("SELECT lo_get({})").format(sql.Literal(owner_oid))
        )
        server_import = statement_result(connection, "SELECT lo_import('/etc/hostname')")
    finally:
        if connection is not None:
            connection.close()
        cursor.execute(postgres_permissions.LARGE_OBJECT_ADMIN_STEP)
        cursor.execute("SELECT lo_unlink(%s)", (owner_oid,))
        if own_oid is not None:
            cursor.execute("SELECT lo_unlink(%s)", (own_oid,))

    assert created == PG_PROPERTY_PUBLIC_CAN_CREATE_LARGE_OBJECT_WITHOUT_ADMIN_STEP
    # Even then: no large object of another owner can be read, and no server
    # file can be imported by an account without the file role
    assert read_other == INSUFFICIENT_PRIVILEGE
    assert server_import == INSUFFICIENT_PRIVILEGE
    assert scalar(
        cursor,
        "SELECT COUNT(*) FROM pg_largeobject_metadata AS m "
        "JOIN pg_roles AS r ON r.oid = m.lomowner WHERE r.rolname = %s",
        (role,),
    ) == 0


SERVER_FILE_STATEMENTS = (
    "SELECT pg_read_file('PG_VERSION')",
    "SELECT pg_read_binary_file('PG_VERSION')",
    "SELECT pg_ls_dir('.')",
    "SELECT pg_stat_file('PG_VERSION')",
    "SELECT pg_ls_logdir()",
    "SELECT pg_ls_waldir()",
    "SELECT lo_export(0, 'carelog_never_written')",
    "COPY users (email) FROM '/etc/hostname'",
    "COPY (SELECT 1) TO PROGRAM 'true'",
)


def test_server_files_and_programs_are_refused(definer_lab):
    # B5: every server file function, server-side COPY and COPY TO PROGRAM
    lab = definer_lab
    connection = open_autocommit(lab.roles.connect("activation"))
    try:
        for statement in SERVER_FILE_STATEMENTS:
            assert_refused_with_42501(connection, statement)
    finally:
        connection.close()


# L. RAW TOKEN LEAKAGE (SYNTHETIC CANARIES)


def test_a_waiting_call_shows_only_placeholders_in_the_activity_view(definer_lab, capsys):
    # L1: the call of the production repository function on a guarded
    # connection waits for the organization row. Its query text, seen by
    # another session of the same account (the attacker's view) and by the
    # test administrator, holds placeholders and no form of the token.
    lab = definer_lab
    cursor = lab.cursor
    setup = redemption_setup(cursor)
    canaries = token_canaries(setup["token_text"], setup["token"])
    call_session = lab.session()
    viewer = lab.session()
    view_query = (
        "SELECT query FROM pg_stat_activity "
        "WHERE datname = current_database() AND pid = %s"
    )

    workers = []
    holder = None
    try:
        holder = hold_organization_row(lab, setup["organization_id"])
        workers.append(
            start_worker(
                SessionCallAction(
                    call_session,
                    call_redeem_invitation,
                    redeem_arguments(setup, new_token("activation")[2]),
                    guarded=True,
                )
            )
        )
        wait_for_blocked_calls(cursor, 1, REDEEM_CALL, holder.backend_pid)
        attacker_view = viewer.scalar(view_query, (call_session.backend_pid,))
        admin_view = scalar(cursor, view_query, (call_session.backend_pid,))
    finally:
        if holder is not None:
            holder.release()
        join_workers(workers)
        call_session.close()
        viewer.close()

    # The query texts are reduced to booleans and labels first, so that no
    # failing assertion can print a query text
    view_hits = text_hits([attacker_view, admin_view], canaries)
    attacker_placeholders = "$1" in attacker_view
    admin_placeholders = "$1" in admin_view
    assert workers[0].finish()[0] == OUTCOME_VALUE
    assert view_hits == []
    assert attacker_placeholders
    assert admin_placeholders
    # L4: no form of the token in any table; the definer schema has none
    hits = database_hits(cursor, canaries)
    assert hits == []
    assert scalar(
        cursor, "SELECT COUNT(*) FROM pg_tables WHERE schemaname = 'carelog_definer'"
    ) == 0
    # L6: nor in the output of this test
    captured = capsys.readouterr()
    hits = text_hits([captured.out, captured.err], canaries)
    assert hits == []


def test_the_prepared_statements_of_the_connection_show_only_placeholders(definer_lab, capsys):
    # L2: after more calls than psycopg's prepare_threshold (5) on the SAME
    # connection, the server-side prepared statement holds placeholders only
    lab = definer_lab
    cursor = lab.cursor
    setup = redemption_setup(cursor)
    tokens = [(setup["token_text"], setup["token"])]
    session = lab.session()
    try:
        for attempt in range(7):
            forged_text = generate_token()
            tokens.append((forged_text, decode_token(forged_text)))
            forged = with_argument(
                redeem_arguments(setup, new_token("activation")[2]), 0, decode_token(forged_text)
            )
            attempt_outcome = run_and_finish(session, call_redeem_invitation, forged)
            assert attempt_outcome[0] == OUTCOME_NULL
        valid = run_and_finish(
            session, call_redeem_invitation, redeem_arguments(setup, new_token("activation")[2])
        )
        session.cursor.execute(
            "SELECT statement, parameter_types::text FROM pg_prepared_statements"
        )
        prepared = session.cursor.fetchall()
        session.rollback()
    finally:
        session.close()

    canaries = numbered_canaries(tokens)
    # The statement texts are reduced to counts and labels first, so that no
    # failing assertion can print a statement text
    texts = []
    definer_statements = 0
    with_placeholder = 0
    for statement, parameter_types in prepared:
        texts.append(statement)
        texts.append(parameter_types)
        if REDEEM_CALL in statement:
            definer_statements = definer_statements + 1
            if "$1" in statement:
                with_placeholder = with_placeholder + 1
    statement_hits = text_hits(texts, canaries)
    assert valid[0] == OUTCOME_VALUE
    assert statement_hits == []
    assert definer_statements >= 1
    assert with_placeholder == definer_statements
    hits = database_hits(cursor, canaries)
    assert hits == []
    captured = capsys.readouterr()
    hits = text_hits([captured.out, captured.err], canaries)
    assert hits == []


FAILURE_CASES = ["null_code_digest", "duplicate_code_digest", "duplicate_process_digest"]

# (SQLSTATE, constraint name, column name) of each failing call. The
# wrapper keeps only the SQLSTATE; the two names come from the same statement
# run without the wrapper.
# - null_code_digest: the array checks pass (ndims and cardinality only), the
#   NULL element fails mfa_recovery_codes.code_digest NOT NULL (v020). A
#   not-null error names the column, not a constraint.
# - duplicate_code_digest: the second equal element fails
#   uq_mfa_recovery_codes_code_digest (v020).
# - duplicate_process_digest: the process INSERT of the redemption fails
#   uq_account_activations_process_digest (v023); redeem_invitation does not
#   check the digest for uniqueness.
FAILURE_ERRORS = {
    "null_code_digest": (NOT_NULL_VIOLATION, None, "code_digest"),
    "duplicate_code_digest": (UNIQUE_VIOLATION, "uq_mfa_recovery_codes_code_digest", None),
    "duplicate_process_digest": (
        UNIQUE_VIOLATION,
        "uq_account_activations_process_digest",
        None,
    ),
}

# The exact SQL of call_redeem_invitation, run without the wrapper only to
# read the names of the error
REDEEM_STATEMENT = (
    "SELECT carelog_definer.redeem_invitation("
    "%s::bytea, %s::text, %s::text, %s::bytea, %s::integer)"
)


def arrange_failure(lab, case):
    # The arguments of a failing call through the production wrapper, the
    # raw secret that the call sends and the SQL of the wrapper
    cursor = lab.cursor
    if case == "duplicate_process_digest":
        # A process digest that an earlier redemption of the same
        # organization already uses (uq_account_activations_process_digest)
        setup = redemption_setup(cursor)
        first_text, first_token, first_digest = new_token("invitation")
        insert_invitation(
            cursor, "member", setup["organization_id"], "first.redeemer@example.com", "worker",
            setup["admin_id"], token_digest=first_digest,
        )
        used_digest = new_token("activation")[2]
        first_result = lab.env.call(
            LEGACY_ACTIVATION, call_redeem_invitation, first_token, DISPLAY_NAME, VERIFIER,
            used_digest, PROCESS_LIFETIME,
        )
        assert first_result is not None
        return (
            call_redeem_invitation,
            redeem_arguments(setup, used_digest),
            (setup["token_text"], setup["token"]),
            REDEEM_STATEMENT,
        )
    setup = completion_setup(lab.env)
    arguments = completion_arguments(lab.env, setup)
    digest = token_bytes(32)
    if case == "null_code_digest":
        arguments[4] = [digest, None, token_bytes(32)]
    else:
        arguments[4] = [digest, digest, token_bytes(32)]
    return (
        call_complete_account_activation,
        arguments,
        (setup["process_text"], setup["process_token"]),
        COMPLETE_STATEMENT,
    )


@pytest.mark.parametrize("case", FAILURE_CASES)
def test_a_failing_call_leaks_no_token_in_its_error_or_the_log(
    definer_lab, caplog, capsys, case
):
    # L3 (and L5): on the guarded activation connection, with both logging
    # settings 0 in effect, a failing call raises AuthStatementError with a
    # fixed message, no cause, no context and no diagnostics; the log, the
    # tables and the output of the test hold no form of the token
    caplog.set_level(logging.DEBUG)
    lab = definer_lab
    cursor = lab.cursor
    function, arguments, secret, statement = arrange_failure(lab, case)
    canaries = token_canaries(secret[0], secret[1])

    session = lab.session()
    try:
        require_safe_token_transport(session.cursor)
        effective = (
            session.scalar("SELECT current_setting('log_parameter_max_length')"),
            session.scalar("SELECT current_setting('log_parameter_max_length_on_error')"),
        )
        outcome = call_outcome(function, session.cursor, arguments)
        session.rollback()
        # The same statement without the wrapper, only for the names of the
        # error; its message is never read
        with pytest.raises(psycopg.Error) as raw_error:
            session.cursor.execute(statement, arguments)
        raw = (
            raw_error.value.sqlstate,
            raw_error.value.diag.constraint_name,
            raw_error.value.diag.column_name,
        )
        session.rollback()
    finally:
        session.close()

    assert effective == ("0", "0")
    expected = FAILURE_ERRORS[case]
    assert outcome[0] == expected[0]
    assert raw == expected
    # Every case is an error: the error chain is always checked
    error = outcome[1]
    assert error.__cause__ is None
    assert error.__context__ is None
    assert getattr(error, "diag", None) is None
    texts = [str(error), repr(error), str(error.args)]
    error_hits = text_hits(texts, canaries)
    assert error_hits == []
    hits = log_hits(caplog, canaries)
    assert hits == []
    hits = database_hits(cursor, canaries)
    assert hits == []
    captured = capsys.readouterr()
    hits = text_hits([captured.out, captured.err], canaries)
    assert hits == []
