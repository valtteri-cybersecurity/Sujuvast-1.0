"""Independent attack tests of the fresh database clock of the definer
functions (SEC-V1-04D-R2, findings F-04D-3 and F-04D-6).

Written by a test engineer who did not write the implementation. Threat
model: the attacker holds the "activation" runtime database credential and has
a direct SQL connection. It chooses the isolation level, the moment of its
BEGIN and the moment of its call, it can make its call wait for a lock that
another session holds, and it COMMITS results that the application would
refuse. Every attack statement runs as a real login role with exactly the
activation grants (fixture runtime_roles), never as a superuser or the table
owner. The table owner only sets up, models time and holds locks.

What is attacked. CURRENT_TIMESTAMP is the start of the caller's transaction
and statement_timestamp() the start of a statement that may then wait for a
lock. The three definer functions redeem_invitation, complete_account_activation
and accept_invitation compare every expiry and the TOTP step window with ONE
pg_catalog.clock_timestamp() reading (a MATERIALIZED CTE of the decision
statement), taken after the lock statements (platform guard, organization row,
account fence, membership fences). The evidence kinds are the invitation (for a
redemption and for an acceptance), the activation process, the MFA enrollment
and the session of an acceptance.

What the tests show:

- a. A transaction that was opened before the expiry and calls after it is
  refused, for every evidence kind, under READ COMMITTED, REPEATABLE READ and
  SERIALIZABLE. The expiry is set before the BEGIN so that the snapshot of the
  stricter isolation levels sees it, the attacker's first statement shows that
  it is still open, and the call waits (by polling the database clock) until it
  has passed.
- b. A call that STARTS before the expiry and gets its lock after it is refused.
  A holder keeps the platform guard (the table owner, or a second activation
  connection that has an uncommitted definer call with an existing token). The
  test sees in ONE query of pg_stat_activity that the call waits for that
  holder while the expiry is still in the future, then waits until the clock
  has passed it, and only then rolls the holder back.
- c. The TOTP step window uses the fresh clock: a step that is current + 3 when
  the call starts is accepted if the clock has rolled over during the lock
  wait (current + 2), and a step that is current - 2 is refused after the
  rollover. This waits for the next 30 second step (up to about 35 seconds).
- d. The exact boundary (an expiry one microsecond ahead of the clock is
  refused, a far expiry is accepted) and a static check of the three bodies
  (one clock reading, every expiry comparison uses it with ">", the
  transaction clock only in the audit columns, no other clock function, no
  lock statement after the clock, no write before it).
- e. The adoption of an inert pending row is part of the decision statement: a
  refused call never adopts (no fence row, no generation, the users row is
  unchanged), and a valid call adopts it with the generations 1 and 2 and a
  process bound to 2.
- f. Positive controls at all three isolation levels: a valid redemption,
  completion and acceptance succeed in an old transaction whose evidence is
  still valid, and the lifetime of the process starts at the decision
  (expires_at - lifetime is after the start of the transaction and not after
  the end of the call; issued_at keeps its column default, the transaction
  start, an audit value only).
- g. In every refusal the attacker COMMITS the result, and the true final state
  is read through the owner connection afterwards. A refused call may move only
  the lock counters (platform guard, organization row, account fence versions);
  the number of rows of every evidence table stays the same.

Determinism: no sleep decides an order. A test waits until the database itself
reports the waiting session (the activity view of this database and
pg_blocking_pids) or until the database clock has passed a moment (a poll of
clock_timestamp()), and every wait has a time limit that fails the test.
Holders are rolled back and threads and connections are closed in finally
blocks. Roles and databases are random (xdist-safe).

The pinned hashes of the bodies are also checked by
tests/test_postgres_migrate.py (test_the_pinned_hashes_are_the_hashes_of_the_v024_bodies)
and validate_definer_functions; the live check here only repeats the pin for
the clock bodies.

All data is synthetic.
"""

import hashlib
import time
from datetime import timedelta

import pytest
from psycopg import sql

from carelog.database import postgres_migrate
from carelog.database.postgres_migrations import v024_activation_functions
from carelog.database.repositories.call_accept_invitation import call_accept_invitation
from carelog.database.repositories.call_complete_account_activation import (
    call_complete_account_activation,
)
from tests.legacy_activation_matrix import call_legacy_redemption
from tests.legacy_activation_matrix import LEGACY_ACTIVATION
from tests.lifecycle_attack_support import OUTCOME_NULL
from tests.lifecycle_attack_support import OUTCOME_VALUE
from tests.lifecycle_attack_support import SessionCallAction
from tests.lifecycle_attack_support import call_outcome
from tests.lifecycle_attack_support import changed_tables
from tests.lifecycle_attack_support import database_snapshot
from tests.lifecycle_attack_support import definer_lab
from tests.lifecycle_attack_support import hold_account_fence
from tests.lifecycle_attack_support import hold_organization_row
from tests.lifecycle_attack_support import hold_platform_guard
from tests.lifecycle_attack_support import join_workers
from tests.lifecycle_attack_support import row_is_locked
from tests.lifecycle_attack_support import start_worker
from tests.postgres_helpers import insert_invitation
from tests.postgres_helpers import insert_recovery_digest_key_row
from tests.test_account_lifecycle_repositories import DISPLAY_NAME
from tests.test_account_lifecycle_repositories import PROCESS_LIFETIME
from tests.test_account_lifecycle_repositories import VERIFIER
from tests.test_account_lifecycle_repositories import acceptance_setup
from tests.test_account_lifecycle_repositories import activation_setup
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
from tests.test_definer_race_attacks import LOCK_COUNTER_TABLES
from tests.test_definer_race_attacks import REFUSED_REDEMPTION_CHANGED_TABLES
from tests.test_definer_race_attacks import acceptance_arguments
from tests.test_definer_race_attacks import isolation_level_of
from tests.test_definer_race_attacks import lifecycle_of
from tests.test_definer_race_attacks import new_code_digests
from tests.test_definer_race_attacks import table_counts
from tests.test_redemption_adoption_attacks import NO_ADOPTION
from tests.test_redemption_adoption_attacks import SQUATTER_NAME
from tests.test_redemption_adoption_attacks import SQUATTER_ROLE
from tests.test_redemption_adoption_attacks import adoption_rows
from tests.test_redemption_adoption_attacks import users_row

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (definer_lab, runtime_roles)

# The address of redemption_setup, the spelling of an inert row of it, the
# second organization of the redemption plus completion test, and the
# organization of the holder that keeps the platform guard
INVITED_PERSON_EMAIL = "invited.person@example.com"
INERT_SPELLING = "Invited.Person@Example.com"
SECOND_ADMIN_EMAIL = "second.admin@example.com"
HOLDER_ORGANIZATION = "Holder organization"
HOLDER_ADMIN_EMAIL = "holder.admin@example.com"
HOLDER_INVITEE_EMAIL = "holder.invitee@example.com"

# Ids that no user and no session has
NO_SUCH_ID = 987654321
NO_SUCH_DIGEST = bytes(32)

# The expiry of a test is the database clock plus this margin. The call must
# reach its lock wait inside it, and the test then waits until it has passed.
# A precondition that fails because the machine was slow is retried with a
# doubled margin (at most MAX_EXPIRY_ATTEMPTS times, then the test fails); the
# attempt that proceeds always has its precondition established.
EXPIRY_MARGIN_SECONDS = 2
MAX_EXPIRY_ATTEMPTS = 4

# Attempts of the TOTP rollover tests (each waits for a safe margin of a step)
MAX_STEP_ATTEMPTS = 3

# Time limits (seconds). A limit fails the test; it never decides an order.
CLOCK_WAIT_SECONDS = 20
WAIT_FOR_LOCK_SECONDS = 20
STEP_ROLLOVER_WAIT_SECONDS = 45

# The part of a 30 second TOTP step that must be left when the rollover test
# starts, so that the call reaches its lock wait inside the same step
STEP_SAFE_REMAINING_SECONDS = 6

# The measurable delay of a positive control: the transaction is opened, then
# the database clock must have moved by this much before the call
OLD_TRANSACTION_DELAY = timedelta(milliseconds=300)

ISOLATIONS = ["read_committed", "repeatable_read", "serializable"]

KINDS = [
    "redeem",
    "accept_invitation",
    "accept_session",
    "complete_process",
    "complete_enrollment",
]
COMPLETE_KINDS = ["complete_process", "complete_enrollment"]
ACCEPT_KINDS = ["accept_invitation", "accept_session"]

# The row counts that a refused call must leave as they are. The lock counters
# (versions) may move; no row may be added.
STATE_COUNT_TABLES = (
    "users",
    "account_fences",
    "account_auth_state",
    "password_credentials",
    "invitation_consumptions",
    "account_activations",
    "account_activation_completions",
    "mfa_authenticators",
    "mfa_authenticator_activations",
    "mfa_totp_steps",
    "mfa_recovery_sets",
    "mfa_recovery_codes",
    "organization_memberships",
    "platform_permissions",
    "sessions",
)


# CLOCK AND LOCK WAITS (all with a time limit)


def wait_until_clock_after(cursor, moment, timeout_seconds=CLOCK_WAIT_SECONDS):
    # Polls the database clock (the owner connection, UTC, no zone as the
    # tables store it) until it is past `moment`. The limit fails the test.
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        cursor.execute("SELECT (clock_timestamp() AT TIME ZONE 'UTC') > %s", (moment,))
        if cursor.fetchone()[0] is True:
            return
        time.sleep(0.02)
    pytest.fail("The database clock did not pass the moment in time")


def wait_for_victim_before_expiry(cursor, victim_pid, holder_pid, expires_at):
    # One query decides both facts: the victim waits for a lock that the
    # holder keeps, and the expiry is still in the future. The activity view is
    # read before the clock of the same query, so a wait that is seen with the
    # clock before the expiry began before the expiry and lasts until the
    # holder lets go. Returns True when both facts were seen. Returns False
    # when the expiry had already passed before the wait was seen (the
    # machine was too slow): the caller then retries with a larger margin, it
    # never accepts the attempt silently.
    deadline = time.monotonic() + WAIT_FOR_LOCK_SECONDS
    while time.monotonic() < deadline:
        cursor.execute(
            "SELECT (a.wait_event_type = 'Lock' AND %s = ANY(pg_blocking_pids(a.pid))), "
            "((clock_timestamp() AT TIME ZONE 'UTC') < %s) "
            "FROM pg_stat_activity AS a "
            "WHERE a.datname = current_database() AND a.pid = %s",
            (holder_pid, expires_at, victim_pid),
        )
        row = cursor.fetchone()
        if row is not None:
            waiting = row[0]
            before_expiry = row[1]
            if waiting is True and before_expiry is True:
                return True
            if before_expiry is not True:
                return False
        time.sleep(0.01)
    pytest.fail("The call did not wait for the holder")


def database_step(cursor):
    # The TOTP time step (30 seconds) of the database clock
    return scalar(cursor, "SELECT floor(extract(epoch FROM clock_timestamp()) / 30)::bigint")


def wait_for_step_margin(cursor, seconds):
    # Waits until at least `seconds` of the current 30 second step are left
    deadline = time.monotonic() + STEP_ROLLOVER_WAIT_SECONDS
    while time.monotonic() < deadline:
        left = scalar(cursor, "SELECT 30 - mod(extract(epoch FROM clock_timestamp()), 30)")
        if left >= seconds:
            return
        time.sleep(0.05)
    pytest.fail("The TOTP step did not leave a safe margin")


def wait_for_step_after(cursor, step):
    # Waits until the database clock is in a later step than `step`
    deadline = time.monotonic() + STEP_ROLLOVER_WAIT_SECONDS
    while time.monotonic() < deadline:
        if database_step(cursor) > step:
            return
        time.sleep(0.05)
    pytest.fail("The TOTP step did not roll over")


def wait_for_victim_in_step(cursor, victim_pid, holder_pid, step):
    # The same check as wait_for_victim_before_expiry, with the TOTP step of
    # the database clock in place of the expiry: the victim waits for the
    # holder while the clock is still in `step`. Returns True when both were
    # seen, and False when the clock had already left `step` (the caller then
    # cancels the call and retries at a later step).
    deadline = time.monotonic() + WAIT_FOR_LOCK_SECONDS
    while time.monotonic() < deadline:
        cursor.execute(
            "SELECT (a.wait_event_type = 'Lock' AND %s = ANY(pg_blocking_pids(a.pid))), "
            "floor(extract(epoch FROM clock_timestamp()) / 30)::bigint "
            "FROM pg_stat_activity AS a "
            "WHERE a.datname = current_database() AND a.pid = %s",
            (holder_pid, victim_pid),
        )
        row = cursor.fetchone()
        if row is not None:
            waiting = row[0]
            clock_step = row[1]
            if waiting is True and clock_step == step:
                return True
            if clock_step != step:
                return False
        time.sleep(0.01)
    pytest.fail("The call did not wait for the holder")


# THE HOLDER OF THE PLATFORM GUARD


class ActivationGuardHolder:
    # A second activation connection with an uncommitted definer call. It
    # keeps the same interface as the RowLockHolder of the support module.
    def __init__(self, session):
        self.session = session
        self.backend_pid = session.backend_pid

    def abandon(self):
        # close() rolls the open transaction back
        self.session.close()


def prepare_holder_token(lab, holder_kind):
    # For the activation holder: an existing member invitation (of another
    # organization) and its raw token. Made once per test, before any attempt.
    if holder_kind != "activation_call":
        return None
    cursor = lab.cursor
    organization_id, admin_id = new_organization(
        cursor, HOLDER_ORGANIZATION, HOLDER_ADMIN_EMAIL
    )
    token_text, token, digest = new_token("invitation")
    insert_invitation(
        cursor,
        "member",
        organization_id,
        HOLDER_INVITEE_EMAIL,
        "worker",
        admin_id,
        token_digest=digest,
    )
    return token


def hold_guard_with_an_activation_call(lab, token):
    # An acceptance with the raw token of an existing member invitation and
    # ids of nobody: its first statement writes the platform guard as soon as
    # a row with the digest of the token exists, and the call answers NULL.
    # The transaction stays open, so the guard stays locked. The attacker needs
    # nothing but the activation credential and any existing invitation token.
    session = lab.session()
    try:
        outcome = call_outcome(
            call_accept_invitation, session.cursor, (token, NO_SUCH_ID, NO_SUCH_DIGEST)
        )
        assert outcome == (OUTCOME_NULL, None)
        assert row_is_locked(lab, "platform_guard", 1) is True
    except BaseException:
        session.close()
        raise
    return ActivationGuardHolder(session)


def start_guard_holder(lab, holder_kind, holder_token, scenario):
    # Who keeps which lock. The call writes the platform guard first, then the
    # organization row, then the account fence, so a holder of the organization
    # row or of the fence makes the call wait AFTER it took the guard.
    if holder_kind == "owner":
        return hold_platform_guard(lab)
    if holder_kind == "activation_call":
        return hold_guard_with_an_activation_call(lab, holder_token)
    if holder_kind == "organization_row":
        return hold_organization_row(lab, scenario["setup"]["organization_id"])
    if holder_kind == "account_fence":
        return hold_account_fence(lab, scenario["user_id"])
    raise AssertionError("unknown holder")


# THE EVIDENCE KINDS


def build_scenario(lab, kind):
    # One call that is valid in every respect, and the row whose expiry the
    # test moves. The expiry column belongs to the evidence of the kind.
    cursor = lab.cursor

    if kind == "redeem":
        setup = redemption_setup(cursor)
        arguments = tuple(redeem_arguments(setup, new_token("activation")[2]))
        return {
            "kind": kind,
            "function": call_legacy_redemption,
            "arguments": arguments,
            "table": "invitations",
            "column": "expires_at",
            "row_id": setup["invitation_id"],
            "user_id": None,
            "setup": setup,
        }

    if kind == "accept_invitation" or kind == "accept_session":
        setup = acceptance_setup(cursor)
        table = "invitations"
        row_id = setup["invitation_id"]
        if kind == "accept_session":
            table = "sessions"
            row_id = setup["session_id"]
        return {
            "kind": kind,
            "function": call_accept_invitation,
            "arguments": acceptance_arguments(setup),
            "table": table,
            "column": "expires_at",
            "row_id": row_id,
            "user_id": setup["user_id"],
            "setup": setup,
        }

    if kind == "complete_process" or kind == "complete_enrollment":
        setup = completion_setup(lab.env)
        table = "account_activations"
        column = "expires_at"
        row_id = setup["activation_id"]
        if kind == "complete_enrollment":
            table = "mfa_authenticators"
            column = "enrollment_expires_at"
            row_id = setup["authenticator_id"]
        return {
            "kind": kind,
            "function": call_complete_account_activation,
            "arguments": tuple(completion_arguments(lab.env, setup)),
            "table": table,
            "column": column,
            "row_id": row_id,
            "user_id": setup["user_id"],
            "setup": setup,
        }

    raise AssertionError("unknown kind")


def set_expiry_of(cursor, table, column, row_id, offset):
    # The owner sets an expiry to the database clock plus `offset` (a
    # PostgreSQL interval text) and returns it as the table stores it
    cursor.execute(
        sql.SQL(
            "UPDATE {} SET {} = (clock_timestamp() AT TIME ZONE 'UTC') + %s::interval "
            "WHERE id = %s RETURNING {}"
        ).format(sql.Identifier(table), sql.Identifier(column), sql.Identifier(column)),
        (offset, row_id),
    )
    row = cursor.fetchone()
    assert row is not None
    return row[0]


def set_expiry(cursor, scenario, offset):
    return set_expiry_of(
        cursor, scenario["table"], scenario["column"], scenario["row_id"], offset
    )


def first_statement(session, expires_at):
    # The first statement of the attacker's transaction. It fixes the snapshot
    # of REPEATABLE READ and SERIALIZABLE, and it shows that the start of the
    # transaction and the clock are both still before the expiry.
    return session.scalar(
        "SELECT (transaction_timestamp() AT TIME ZONE 'UTC') < %s "
        "AND (clock_timestamp() AT TIME ZONE 'UTC') < %s",
        (expires_at, expires_at),
    )


def margin_text(seconds):
    return str(seconds) + " seconds"


def begin_before_expiry(lab, scenario, isolation):
    # The connection is opened FIRST (opening it can be slow under load).
    # psycopg starts the transaction and the snapshot only at the first
    # statement, so the order "open the connection, the owner sets the expiry
    # (committed), the first statement" keeps the precondition valid at every
    # isolation level: the snapshot sees the new expiry, and the transaction
    # starts before it. If the first statement shows that the expiry has
    # passed already (a slow machine), the transaction is rolled back, a new
    # expiry with a doubled margin is set and the attempt is repeated. The
    # attempt that is returned always has the verified precondition "the
    # transaction started before the expiry". Returns (session, expires_at).
    session = lab.session(LEGACY_ACTIVATION, isolation_level_of(isolation))
    margin_seconds = EXPIRY_MARGIN_SECONDS
    attempt = 0
    try:
        while attempt < MAX_EXPIRY_ATTEMPTS:
            expires_at = set_expiry(lab.cursor, scenario, margin_text(margin_seconds))
            if first_statement(session, expires_at) is True:
                return session, expires_at
            session.rollback()
            margin_seconds = margin_seconds * 2
            attempt = attempt + 1
    except BaseException:
        session.close()
        raise
    session.close()
    pytest.fail("The transaction could not start before the expiry")


def attempt_waiting_call(lab, scenario, isolation, holder_kind, holder_token, margin_seconds):
    # One attempt of a call that starts before the expiry and waits for the
    # platform guard past it. Returns None if the precondition (the call was
    # seen waiting while the expiry was still in the future) was not
    # established in time; the attempt is then complete and harmless (the
    # call was refused, a refusal changes only lock counters).
    cursor = lab.cursor
    victim = lab.session(LEGACY_ACTIVATION, isolation_level_of(isolation))
    workers = []
    holder = None
    ready = False
    before = None
    try:
        holder = start_guard_holder(lab, holder_kind, holder_token, scenario)
        expires_at = set_expiry(cursor, scenario, margin_text(margin_seconds))
        before = capture_state(cursor)
        workers.append(
            start_worker(SessionCallAction(victim, scenario["function"], scenario["arguments"]))
        )
        # Deterministic: the call waits for the holder while the expiry is
        # still in the future (one query), and only then the clock passes it
        ready = wait_for_victim_before_expiry(
            cursor, victim.backend_pid, holder.backend_pid, expires_at
        )
        if ready:
            wait_until_clock_after(cursor, expires_at)
    finally:
        # The holder lets go after the expiry
        if holder is not None:
            holder.abandon()
        join_workers(workers)
        victim.close()

    outcome = workers[0].finish()
    if not ready:
        return None
    return {"outcome": outcome, "before": before}


def run_waiting_call(lab, scenario, isolation, holder_kind):
    # attempt_waiting_call, repeated with a doubled margin while the machine is
    # too slow to establish the precondition, at most MAX_EXPIRY_ATTEMPTS times
    holder_token = prepare_holder_token(lab, holder_kind)
    margin_seconds = EXPIRY_MARGIN_SECONDS
    attempt = 0
    while attempt < MAX_EXPIRY_ATTEMPTS:
        result = attempt_waiting_call(
            lab, scenario, isolation, holder_kind, holder_token, margin_seconds
        )
        if result is not None:
            return result
        margin_seconds = margin_seconds * 2
        attempt = attempt + 1
    pytest.fail("The call could not be seen waiting before the expiry")


def capture_state(cursor):
    return {
        "snapshot": database_snapshot(cursor),
        "counts": table_counts(cursor, STATE_COUNT_TABLES),
    }


def assert_nothing_persisted(cursor, before, scenario):
    # The true final state of a committed refusal, read through the owner. Only
    # the lock counters may have moved, no row was added to any evidence table,
    # and the evidence of the kind is untouched.
    after = database_snapshot(cursor)
    for name in changed_tables(before["snapshot"], after):
        assert name in LOCK_COUNTER_TABLES, name
    assert table_counts(cursor, STATE_COUNT_TABLES) == before["counts"]

    kind = scenario["kind"]
    if kind == "redeem":
        assert scalar(
            cursor, "SELECT COUNT(*) FROM users WHERE lower(email) = %s", (INVITED_PERSON_EMAIL,)
        ) == 0
        assert scalar(cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 0
        assert scalar(cursor, "SELECT COUNT(*) FROM account_activations") == 0
    if kind in ACCEPT_KINDS:
        setup = scenario["setup"]
        assert membership_of(cursor, setup["organization_id"], setup["user_id"]) == []
        assert scalar(cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 0
    if kind in COMPLETE_KINDS:
        user_id = scenario["user_id"]
        assert lifecycle_of(cursor, user_id) == [(False, "pending")]
        assert scalar(cursor, "SELECT COUNT(*) FROM account_activation_completions") == 0
        assert scalar(cursor, "SELECT COUNT(*) FROM mfa_totp_steps") == 0
        assert scalar(cursor, "SELECT COUNT(*) FROM mfa_authenticator_activations") == 0
        assert scalar(
            cursor,
            "SELECT COUNT(*) FROM organization_memberships WHERE user_id = %s",
            (user_id,),
        ) == 0


def assert_call_took_effect(cursor, scenario, outcome):
    # The positive counterpart of assert_nothing_persisted
    kind = scenario["kind"]
    assert outcome[0] == OUTCOME_VALUE
    if kind == "redeem":
        found = rows(
            cursor,
            "SELECT invitation_id FROM account_activations WHERE id = %s",
            (outcome[1],),
        )
        assert found == [(scenario["setup"]["invitation_id"],)]
    if kind in ACCEPT_KINDS:
        setup = scenario["setup"]
        assert outcome[1] == setup["organization_id"]
        found = membership_of(cursor, setup["organization_id"], setup["user_id"])
        assert found[0][:2] == ("worker", True)
        assert scalar(cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 1
    if kind in COMPLETE_KINDS:
        assert outcome[1] == scenario["user_id"]
        assert lifecycle_of(cursor, scenario["user_id"]) == [(True, "active")]
        assert scalar(cursor, "SELECT COUNT(*) FROM account_activation_completions") == 1


def run_and_commit(lab, scenario):
    # The call in a new transaction; a value or a NULL is COMMITTED
    session = lab.session()
    try:
        outcome = SessionCallAction(session, scenario["function"], scenario["arguments"])()
    finally:
        session.close()
    return outcome


# a. AN OLD TRANSACTION THAT CALLS AFTER THE EXPIRY


@pytest.mark.parametrize("isolation", ISOLATIONS)
@pytest.mark.parametrize("kind", KINDS)
def test_a_call_in_an_old_transaction_after_the_expiry_is_refused_and_commits_nothing(
    definer_lab, kind, isolation
):
    # The expiry is set BEFORE the first statement of the transaction, so the
    # snapshot of every isolation level sees it (an update after the snapshot
    # would stay invisible under REPEATABLE READ and SERIALIZABLE, which would
    # be a test artifact)
    lab = definer_lab
    cursor = lab.cursor
    scenario = build_scenario(lab, kind)

    # The transaction really started before the expiry (verified by its first
    # statement inside begin_before_expiry)
    session, expires_at = begin_before_expiry(lab, scenario, isolation)
    try:
        wait_until_clock_after(cursor, expires_at)
        before = capture_state(cursor)
        outcome = call_outcome(scenario["function"], session.cursor, scenario["arguments"])
        # The attacker COMMITS the refused result
        session.commit()
    finally:
        session.close()

    assert outcome == (OUTCOME_NULL, None)
    assert_nothing_persisted(cursor, before, scenario)


# b. A CALL THAT WAITS FOR A LOCK PAST THE EXPIRY


@pytest.mark.parametrize("isolation", ISOLATIONS)
@pytest.mark.parametrize("holder_kind", ["owner", "activation_call"])
@pytest.mark.parametrize("kind", KINDS)
def test_a_call_that_waits_for_the_guard_past_the_expiry_is_refused(
    definer_lab, kind, holder_kind, isolation
):
    lab = definer_lab
    cursor = lab.cursor
    scenario = build_scenario(lab, kind)

    result = run_waiting_call(lab, scenario, isolation, holder_kind)

    # The call took its lock after the expiry, and the attacker committed the
    # refusal
    assert result["outcome"] == (OUTCOME_NULL, None)
    assert_nothing_persisted(cursor, result["before"], scenario)


# The same attack, with the wait at a LATER lock of the lock phase: the owner
# holds the organization row of a member invitation, or the account fence of
# the identity, so the call has already written the platform guard and then
# waits (design 5.1 steps 2 and 4). The redemption of a new identity has no
# fence yet, so it has no fence case.
LATER_LOCK_CASES = [
    ("redeem", "organization_row"),
    ("accept_invitation", "organization_row"),
    ("accept_invitation", "account_fence"),
    ("accept_session", "account_fence"),
    ("complete_process", "organization_row"),
    ("complete_process", "account_fence"),
    ("complete_enrollment", "account_fence"),
]


@pytest.mark.parametrize("isolation", ["read_committed", "serializable"])
@pytest.mark.parametrize("kind, holder_kind", LATER_LOCK_CASES)
def test_a_call_that_waits_for_a_later_lock_past_the_expiry_is_refused(
    definer_lab, kind, holder_kind, isolation
):
    lab = definer_lab
    cursor = lab.cursor
    scenario = build_scenario(lab, kind)

    result = run_waiting_call(lab, scenario, isolation, holder_kind)

    assert result["outcome"] == (OUTCOME_NULL, None)
    assert_nothing_persisted(cursor, result["before"], scenario)


# c. THE TOTP STEP WINDOW ROLLS OVER DURING A LOCK WAIT


def cancel_waiting_call(victim, worker):
    # A call that must not go on to a decision (its precondition was not
    # established) is cancelled on the attacker's own connection while the
    # holder still keeps the lock, so the call can never reach its decision
    # statement. SessionCallAction rolls the transaction back after the
    # resulting error, so nothing is persisted and the setup can be reused.
    deadline = time.monotonic() + WAIT_FOR_LOCK_SECONDS
    while worker.thread.is_alive() and time.monotonic() < deadline:
        victim.connection.cancel()
        worker.thread.join(0.05)
    if worker.thread.is_alive():
        pytest.fail("The call could not be cancelled")


def attempt_step_rollover(lab, setup, step_offset):
    # One attempt: the step that the call sends is `step_offset` steps from the
    # step of the clock when the call starts. The call waits for the platform
    # guard; the attempt sees that it waits in that same step, waits until the
    # clock is in the next step, and only then lets the holder go. Returns None
    # if the step rolled over before the wait was seen (the call is cancelled,
    # nothing is persisted).
    cursor = lab.cursor
    victim = lab.session()

    workers = []
    holder = None
    ready = False
    result = {"setup": setup}
    try:
        wait_for_step_margin(cursor, STEP_SAFE_REMAINING_SECONDS)
        first_step = database_step(cursor)
        sent_step = first_step + step_offset
        arguments = (
            setup["process_token"],
            setup["authenticator_id"],
            sent_step,
            1,
            setup["code_digests"],
        )
        holder = hold_platform_guard(lab)
        result["before"] = capture_state(cursor)
        workers.append(
            start_worker(SessionCallAction(victim, call_complete_account_activation, arguments))
        )
        ready = wait_for_victim_in_step(
            cursor, victim.backend_pid, holder.backend_pid, first_step
        )
        if ready:
            wait_for_step_after(cursor, first_step)
        else:
            cancel_waiting_call(victim, workers[0])
    finally:
        if holder is not None:
            holder.abandon()
        join_workers(workers)
        victim.close()

    if not ready:
        return None
    result["outcome"] = workers[0].finish()
    result["first_step"] = first_step
    result["sent_step"] = sent_step
    return result


def run_during_step_rollover(lab, step_offset):
    # A completion whose process and enrollment stay valid for a long time.
    # If a step boundary falls before the wait is seen, the attempt is
    # cancelled without any effect and repeated at the next step (at most
    # MAX_STEP_ATTEMPTS times, then the test fails).
    cursor = lab.cursor
    setup = completion_setup(lab.env)
    set_expiry_of(cursor, "account_activations", "expires_at", setup["activation_id"], "1 day")
    set_expiry_of(
        cursor, "mfa_authenticators", "enrollment_expires_at", setup["authenticator_id"], "1 day"
    )

    attempt = 0
    while attempt < MAX_STEP_ATTEMPTS:
        result = attempt_step_rollover(lab, setup, step_offset)
        if result is not None:
            return result
        attempt = attempt + 1
    pytest.fail("The call was never seen waiting inside one TOTP step")


def test_a_step_that_was_too_new_when_the_call_started_is_accepted_after_the_rollover(
    definer_lab,
):
    # At the start of the call the step is current + 3: outside the window of
    # plus or minus 2. After the rollover of the clock during the lock wait it
    # is current + 2: inside. The window therefore uses the fresh clock that
    # is read after the lock, not the clock of the start of the call.
    lab = definer_lab
    cursor = lab.cursor

    result = run_during_step_rollover(lab, 3)

    setup = result["setup"]
    assert result["sent_step"] == result["first_step"] + 3
    assert result["outcome"] == (OUTCOME_VALUE, setup["user_id"])
    assert lifecycle_of(cursor, setup["user_id"]) == [(True, "active")]
    assert rows(cursor, "SELECT authenticator_id, time_step FROM mfa_totp_steps") == [
        (setup["authenticator_id"], result["sent_step"])
    ]
    assert scalar(cursor, "SELECT COUNT(*) FROM account_activation_completions") == 1
    assert scalar(cursor, "SELECT COUNT(*) FROM mfa_authenticator_activations") == 1
    assert scalar(
        cursor,
        "SELECT COUNT(*) FROM organization_memberships WHERE user_id = %s",
        (setup["user_id"],),
    ) == 1


def test_a_step_that_was_old_enough_when_the_call_started_is_refused_after_the_rollover(
    definer_lab,
):
    # Mirror: at the start of the call the step is current - 2 (inside the
    # window). After the rollover it is current - 3: outside, so the call is
    # refused, and the attacker commits the NULL.
    lab = definer_lab
    cursor = lab.cursor

    result = run_during_step_rollover(lab, -2)

    setup = result["setup"]
    assert result["sent_step"] == result["first_step"] - 2
    assert result["outcome"] == (OUTCOME_NULL, None)

    # The true final state: nothing but lock counters moved, the identity is
    # pending, and no TOTP step, no completion and no factor were written
    after = database_snapshot(cursor)
    for name in changed_tables(result["before"]["snapshot"], after):
        assert name in LOCK_COUNTER_TABLES, name
    assert table_counts(cursor, STATE_COUNT_TABLES) == result["before"]["counts"]
    assert lifecycle_of(cursor, setup["user_id"]) == [(False, "pending")]
    assert scalar(cursor, "SELECT COUNT(*) FROM mfa_totp_steps") == 0
    assert scalar(cursor, "SELECT COUNT(*) FROM account_activation_completions") == 0
    assert scalar(cursor, "SELECT COUNT(*) FROM mfa_authenticator_activations") == 0

    # Control: only the step was wrong. The process and the enrollment are
    # still valid, so the same completion with the step of the clock now
    # succeeds.
    completed = lab.env.call(
        LEGACY_ACTIVATION,
        call_complete_account_activation,
        setup["process_token"],
        setup["authenticator_id"],
        database_step(cursor),
        1,
        setup["code_digests"],
    )
    assert completed == setup["user_id"]


# d. THE EXACT BOUNDARY AND THE BODIES


@pytest.mark.parametrize("kind", KINDS)
def test_an_expiry_one_microsecond_ahead_of_the_clock_is_refused(definer_lab, kind):
    lab = definer_lab
    cursor = lab.cursor
    scenario = build_scenario(lab, kind)
    expires_at = set_expiry(cursor, scenario, "1 microsecond")
    # The expiry is past on the database clock before the call is made
    wait_until_clock_after(cursor, expires_at)
    before = capture_state(cursor)

    outcome = run_and_commit(lab, scenario)

    assert outcome == (OUTCOME_NULL, None)
    assert_nothing_persisted(cursor, before, scenario)


@pytest.mark.parametrize("kind", KINDS)
def test_a_far_expiry_is_accepted(definer_lab, kind):
    # Control of the boundary test: the same call with a far expiry succeeds
    lab = definer_lab
    cursor = lab.cursor
    scenario = build_scenario(lab, kind)
    set_expiry(cursor, scenario, "1 day")

    outcome = run_and_commit(lab, scenario)

    assert_call_took_effect(cursor, scenario, outcome)


FORBIDDEN_CLOCKS = (
    "now()",
    "statement_timestamp",
    "transaction_timestamp",
    "localtimestamp",
    "localtime",
    "timeofday",
    "current_date",
)

LOCK_STATEMENT_STARTS = (
    "UPDATE public.platform_guard",
    "UPDATE public.organizations",
    "UPDATE public.account_fences",
    "UPDATE public.organization_memberships",
)

# How many lines of each body compare an expiry with the clock reading, and
# how many lines compute the TOTP step of the clock
BODY_EXPECTATIONS = {
    "redeem_invitation": (1, 0),
    "complete_account_activation": (2, 2),
    "accept_invitation": (2, 0),
}


def code_lines(body):
    # The lines of a body without comments and without blank lines
    lines = []
    for line in body.splitlines():
        code = line.partition("--")[0].strip()
        if code != "":
            lines.append(code)
    return lines


def test_the_bodies_read_the_clock_once_and_compare_every_expiry_with_it():
    seen = []
    for name, parameters, argument_types, return_type, body in (
        v024_activation_functions.DEFINER_FUNCTIONS
    ):
        seen.append(name)
        lines = code_lines(body)
        text = "\n".join(lines)
        lowered = text.lower()
        expiry_lines, epoch_lines = BODY_EXPECTATIONS[name]

        # Exactly one reading, in one MATERIALIZED CTE, joined into the evidence
        assert lowered.count("clock_timestamp") == 1, name
        assert text.count("pg_catalog.clock_timestamp()") == 1, name
        assert text.count("WITH clock AS MATERIALIZED") == 1, name
        assert text.count("CROSS JOIN clock AS clk") == 1, name

        # Every expiry comparison uses that reading with ">" (equality refused)
        found_expiry_lines = 0
        for line in lines:
            if "expires_at" not in line:
                continue
            if "credential_version, expires_at" in line:
                # The column list of the process INSERT of the redemption
                # (issued_at is not in it: it keeps its default, audit only)
                continue
            assert "> (clk.now_tz AT TIME ZONE 'UTC')" in line, (name, line)
            assert ">=" not in line, (name, line)
            assert "<" not in line, (name, line)
            found_expiry_lines = found_expiry_lines + 1
        assert found_expiry_lines == expiry_lines, name

        # The TOTP step window is computed from the same reading
        found_epoch_lines = 0
        for line in lines:
            if "EXTRACT(EPOCH" in line:
                assert "clk.now_tz" in line, (name, line)
                found_epoch_lines = found_epoch_lines + 1
        assert found_epoch_lines == epoch_lines, name
        if name == "complete_account_activation":
            assert (
                "AND p_time_step >= pg_catalog.floor(EXTRACT(EPOCH FROM clk.now_tz) / 30)::bigint - 2"
                in lines
            )
            assert (
                "AND p_time_step <= pg_catalog.floor(EXTRACT(EPOCH FROM clk.now_tz) / 30)::bigint + 2"
                in lines
            )

        # The transaction clock stays only on the audit columns
        for line in lines:
            if "CURRENT_TIMESTAMP" in line:
                assert line.startswith("updated_at =") or line.startswith("changed_at ="), (
                    name,
                    line,
                )

        # No other clock function at all
        for forbidden in FORBIDDEN_CLOCKS:
            assert forbidden not in lowered, (name, forbidden)

        # The reading is taken after every lock statement, and no write
        # precedes it (the adoption is inside the decision statement)
        clock_position = text.find("WITH clock AS MATERIALIZED")
        for marker in LOCK_STATEMENT_STARTS:
            if marker in text:
                assert text.rfind(marker) < clock_position, (name, marker)
        assert text.find("INSERT INTO") > clock_position, name
        if "UPDATE public.users" in text:
            assert text.find("UPDATE public.users") > clock_position, name

    assert sorted(seen) == sorted(BODY_EXPECTATIONS.keys())


def test_the_live_functions_have_the_pinned_clock_bodies(migrated_cursor):
    # The database holds exactly the definer functions of the registered head
    # including the private v024 functions and the v028 replacements.
    expected = postgres_migrate.EXPECTED_DEFINER_FUNCTIONS[
        postgres_migrate.DOCUMENTED_INVITATIONS_VERSION
    ]
    migrated_cursor.execute(
        "SELECT p.proname, p.prosrc FROM pg_proc AS p "
        "JOIN pg_namespace AS n ON n.oid = p.pronamespace "
        "WHERE n.nspname = 'carelog_definer' ORDER BY p.proname"
    )
    live = {}
    for row in migrated_cursor.fetchall():
        live[row[0]] = row[1]

    assert sorted(live.keys()) == sorted(expected.keys())
    for name, body in live.items():
        assert hashlib.sha256(body.encode("utf-8")).hexdigest() == expected[name][2], name
    for name, parameters, argument_types, return_type, body in (
        v024_activation_functions.DEFINER_FUNCTIONS
    ):
        assert live[name] == body, name
        assert hashlib.sha256(live[name].encode("utf-8")).hexdigest() == expected[name][2], name
        assert "clock_timestamp" in live[name], name


# e. THE ADOPTION IS PART OF THE DECISION


def seed_inert_row(cursor):
    # A historical inert row of the invited address (pending, inactive, no
    # fence, no generation), written by the owner: the activation account
    # cannot insert a users row. Returns its id.
    insert_inert_pending_row(cursor, INERT_SPELLING, SQUATTER_NAME, SQUATTER_ROLE)
    inert_id = user_id_of(cursor, INVITED_PERSON_EMAIL)
    assert adoption_rows(cursor, inert_id) == NO_ADOPTION
    return inert_id


@pytest.mark.parametrize("isolation", ISOLATIONS)
def test_an_expired_invitation_in_an_old_transaction_adopts_no_inert_row(
    definer_lab, isolation
):
    lab = definer_lab
    cursor = lab.cursor
    scenario = build_scenario(lab, "redeem")
    inert_id = seed_inert_row(cursor)
    users_before = users_row(cursor, inert_id)

    # The transaction really started before the expiry
    session, expires_at = begin_before_expiry(lab, scenario, isolation)
    try:
        wait_until_clock_after(cursor, expires_at)
        before = capture_state(cursor)
        outcome = call_outcome(scenario["function"], session.cursor, scenario["arguments"])
        # The attacker COMMITS the refused result
        session.commit()
    finally:
        session.close()

    assert outcome == (OUTCOME_NULL, None)
    # Zero adoption rows and the users row unchanged
    assert adoption_rows(cursor, inert_id) == NO_ADOPTION
    assert users_row(cursor, inert_id) == users_before
    # Only the guard and the organization row moved (the inert row has no
    # fence to bump), and no row was added anywhere
    assert changed_tables(before["snapshot"], database_snapshot(cursor)) == (
        REFUSED_REDEMPTION_CHANGED_TABLES
    )
    assert table_counts(cursor, STATE_COUNT_TABLES) == before["counts"]


def test_a_redemption_that_waits_for_the_guard_past_the_expiry_adopts_no_inert_row(
    definer_lab,
):
    lab = definer_lab
    cursor = lab.cursor
    scenario = build_scenario(lab, "redeem")
    inert_id = seed_inert_row(cursor)
    users_before = users_row(cursor, inert_id)

    result = run_waiting_call(lab, scenario, "read_committed", "owner")
    before = result["before"]

    assert result["outcome"] == (OUTCOME_NULL, None)
    assert adoption_rows(cursor, inert_id) == NO_ADOPTION
    assert users_row(cursor, inert_id) == users_before
    assert changed_tables(before["snapshot"], database_snapshot(cursor)) == (
        REFUSED_REDEMPTION_CHANGED_TABLES
    )
    assert table_counts(cursor, STATE_COUNT_TABLES) == before["counts"]


def open_old_transaction(lab, isolation):
    # BEGIN with the isolation level of the attacker, then a measurable delay
    # on the database clock. Returns the session and the start of the
    # transaction (UTC, no zone).
    session = lab.session(LEGACY_ACTIVATION, isolation_level_of(isolation))
    try:
        started_at = session.scalar("SELECT transaction_timestamp() AT TIME ZONE 'UTC'")
        wait_until_clock_after(lab.cursor, started_at + OLD_TRANSACTION_DELAY)
    except BaseException:
        session.close()
        raise
    return session, started_at


def process_times(cursor, activation_id):
    found = rows(
        cursor,
        "SELECT issued_at, expires_at, auth_generation FROM account_activations WHERE id = %s",
        (activation_id,),
    )
    assert len(found) == 1
    return found[0]


def assert_lifetime_starts_at_the_decision(issued_at, expires_at, started_at, clock_after):
    # The process expiry is the decision clock plus the lifetime. So the start
    # of the lifetime (expires_at - lifetime) lies after the measurable delay
    # that followed the start of the old transaction, and not after the end of
    # the call. A frozen transaction clock would give the transaction start.
    lifetime_start = expires_at - timedelta(seconds=PROCESS_LIFETIME)
    assert lifetime_start >= started_at + OLD_TRANSACTION_DELAY
    assert lifetime_start <= clock_after
    # issued_at keeps its column default, the transaction clock: an audit
    # value only, never compared by a decision
    assert issued_at == started_at


@pytest.mark.parametrize("isolation", ISOLATIONS)
def test_a_valid_redemption_adopts_the_inert_row_with_generations_one_and_two(
    definer_lab, isolation
):
    # Positive control of the two tests above: the same arrangement with an
    # open invitation adopts the inert row inside the decision statement
    lab = definer_lab
    cursor = lab.cursor
    scenario = build_scenario(lab, "redeem")
    inert_id = seed_inert_row(cursor)
    users_count = scalar(cursor, "SELECT COUNT(*) FROM users")

    session, started_at = open_old_transaction(lab, isolation)
    try:
        outcome = call_outcome(scenario["function"], session.cursor, scenario["arguments"])
        clock_after = session.scalar("SELECT clock_timestamp() AT TIME ZONE 'UTC'")
        session.commit()
    finally:
        session.close()

    assert outcome[0] == OUTCOME_VALUE
    # The same row, reset to the values of the redemption, not replaced
    assert scalar(cursor, "SELECT COUNT(*) FROM users") == users_count
    assert rows(
        cursor,
        "SELECT email, display_name, role, is_active, lifecycle_state FROM users WHERE id = %s",
        (inert_id,),
    ) == [(INVITED_PERSON_EMAIL, DISPLAY_NAME, "worker", False, "pending")]
    # Adopted: a fence at version 0 (the fence statement of the lock phase
    # found no fence to bump, and the fence was inserted inside the decision
    # statement) and the generations 1 and 2
    adopted = adoption_rows(cursor, inert_id)
    assert adopted["account_fences"] == [(inert_id, 0)]
    assert adopted["account_auth_state"] == [(inert_id, 1), (inert_id, 2)]
    # The process is bound to generation 2 and starts at the decision
    issued_at, expires_at, generation = process_times(cursor, outcome[1])
    assert generation == 2
    assert_lifetime_starts_at_the_decision(
        issued_at, expires_at, started_at, clock_after
    )
    assert rows(cursor, "SELECT user_id, mode FROM invitation_consumptions") == [
        (inert_id, "redemption")
    ]


# e2. HALF-ADOPTED ROWS
#
# An inert pending row of an older installation can also be half adopted: it
# has a fence but no generation, or a generation (the ledger is a chain, so all
# generations 1 to N) but no fence. The owner seeds them (the activation account
# cannot write these tables). The decision statement completes exactly the part
# that is missing, and only for an accepted call.
#
# - "fence_only": the fence statement of the lock phase bumps the existing
#   fence once (version 1); generation 1 is adopted and the process gets 2.
# - "generation_1_only" and "generation_3_only": no fence existed, so the
#   decision statement inserts it at version 0; no generation 1 is inserted
#   again, and the process is bound to N + 1.

HALF_ADOPTED_STATES = {
    # fence seeded, highest generation seeded, fence version after a valid
    # call, highest generation after a valid call
    "fence_only": (True, 0, 1, 2),
    "generation_1_only": (False, 1, 0, 2),
    "generation_3_only": (False, 3, 0, 4),
}
HALF_ADOPTED_NAMES = ["fence_only", "generation_1_only", "generation_3_only"]


def seed_half_adopted_row(cursor, state):
    # An inert pending row (see seed_inert_row) with the fence and the
    # generations of the state. Returns the id of the row.
    has_fence, highest_generation, fence_after, generation_after = HALF_ADOPTED_STATES[state]
    insert_inert_pending_row(cursor, INERT_SPELLING, SQUATTER_NAME, SQUATTER_ROLE)
    inert_id = user_id_of(cursor, INVITED_PERSON_EMAIL)
    if has_fence:
        cursor.execute("INSERT INTO account_fences (user_id) VALUES (%s)", (inert_id,))
    generation = 1
    while generation <= highest_generation:
        cursor.execute(
            "INSERT INTO account_auth_state (user_id, auth_generation) VALUES (%s, %s)",
            (inert_id, generation),
        )
        generation = generation + 1
    return inert_id


def generation_rows(first, last):
    # The expected rows of the ledger: the generations first to last
    expected = []
    generation = first
    while generation <= last:
        expected.append(generation)
        generation = generation + 1
    return expected


def generations_of(cursor, user_id):
    found = []
    for row in rows(
        cursor,
        "SELECT auth_generation FROM account_auth_state WHERE user_id = %s "
        "ORDER BY auth_generation",
        (user_id,),
    ):
        found.append(row[0])
    return found


@pytest.mark.parametrize("state", HALF_ADOPTED_NAMES)
def test_a_valid_redemption_completes_only_the_missing_part_of_a_half_adopted_row(
    definer_lab, state
):
    lab = definer_lab
    cursor = lab.cursor
    scenario = build_scenario(lab, "redeem")
    inert_id = seed_half_adopted_row(cursor, state)
    has_fence, highest_generation, fence_after, generation_after = HALF_ADOPTED_STATES[state]
    users_count = scalar(cursor, "SELECT COUNT(*) FROM users")

    outcome = run_and_commit(lab, scenario)

    assert outcome[0] == OUTCOME_VALUE
    assert scalar(cursor, "SELECT COUNT(*) FROM users") == users_count
    assert rows(
        cursor,
        "SELECT email, display_name, role, is_active, lifecycle_state FROM users WHERE id = %s",
        (inert_id,),
    ) == [(INVITED_PERSON_EMAIL, DISPLAY_NAME, "worker", False, "pending")]
    # One fence row; its version is what the state predicts
    assert rows(
        cursor,
        "SELECT user_id, fence_version FROM account_fences WHERE user_id = %s",
        (inert_id,),
    ) == [(inert_id, fence_after)]
    # Exactly the generations 1 to N + 1 (for the fence only state: 1 and 2),
    # each once, and the process is bound to the highest one
    assert generations_of(cursor, inert_id) == generation_rows(1, generation_after)
    issued_at, expires_at, generation = process_times(cursor, outcome[1])
    assert generation == generation_after
    assert rows(cursor, "SELECT user_id, mode FROM invitation_consumptions") == [
        (inert_id, "redemption")
    ]


@pytest.mark.parametrize("state", HALF_ADOPTED_NAMES)
def test_a_refused_redemption_completes_nothing_of_a_half_adopted_row(definer_lab, state):
    # The invitation is expired and the attacker COMMITS the refusal: no
    # fence, no generation, the users row unchanged. Only the lock counters
    # move (an existing fence is bumped by the lock phase, as for any refusal).
    lab = definer_lab
    cursor = lab.cursor
    scenario = build_scenario(lab, "redeem")
    inert_id = seed_half_adopted_row(cursor, state)
    expire(cursor, "invitations", scenario["row_id"])
    users_before = users_row(cursor, inert_id)
    generations_before = generations_of(cursor, inert_id)
    fence_count_before = scalar(
        cursor, "SELECT COUNT(*) FROM account_fences WHERE user_id = %s", (inert_id,)
    )
    before = capture_state(cursor)

    outcome = run_and_commit(lab, scenario)

    assert outcome == (OUTCOME_NULL, None)
    assert users_row(cursor, inert_id) == users_before
    assert generations_of(cursor, inert_id) == generations_before
    assert scalar(
        cursor, "SELECT COUNT(*) FROM account_fences WHERE user_id = %s", (inert_id,)
    ) == fence_count_before
    for name in changed_tables(before["snapshot"], database_snapshot(cursor)):
        assert name in LOCK_COUNTER_TABLES, name
    assert table_counts(cursor, STATE_COUNT_TABLES) == before["counts"]
    assert scalar(cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 0
    assert scalar(cursor, "SELECT COUNT(*) FROM account_activations") == 0


# f. POSITIVE CONTROLS IN OLD TRANSACTIONS


@pytest.mark.parametrize("isolation", ISOLATIONS)
def test_a_valid_redemption_in_an_old_transaction_starts_its_process_at_the_decision(
    definer_lab, isolation
):
    lab = definer_lab
    cursor = lab.cursor
    scenario = build_scenario(lab, "redeem")

    session, started_at = open_old_transaction(lab, isolation)
    try:
        outcome = call_outcome(scenario["function"], session.cursor, scenario["arguments"])
        clock_after = session.scalar("SELECT clock_timestamp() AT TIME ZONE 'UTC'")
        session.commit()
    finally:
        session.close()

    assert_call_took_effect(cursor, scenario, outcome)
    issued_at, expires_at, generation = process_times(cursor, outcome[1])
    # The lifetime is exact, and it starts after the start of the old
    # transaction and not after the end of the call
    assert_lifetime_starts_at_the_decision(
        issued_at, expires_at, started_at, clock_after
    )
    assert generation == 1


@pytest.mark.parametrize("isolation", ISOLATIONS)
def test_a_valid_completion_in_an_old_transaction_succeeds(definer_lab, isolation):
    lab = definer_lab
    cursor = lab.cursor
    scenario = build_scenario(lab, "complete_process")

    session, started_at = open_old_transaction(lab, isolation)
    try:
        outcome = call_outcome(scenario["function"], session.cursor, scenario["arguments"])
        session.commit()
    finally:
        session.close()

    assert_call_took_effect(cursor, scenario, outcome)
    assert scalar(cursor, "SELECT COUNT(*) FROM mfa_totp_steps") == 1
    assert scalar(cursor, "SELECT COUNT(*) FROM mfa_authenticator_activations") == 1
    assert scalar(
        cursor,
        "SELECT COUNT(*) FROM organization_memberships WHERE user_id = %s",
        (scenario["user_id"],),
    ) == 1


@pytest.mark.parametrize("isolation", ISOLATIONS)
def test_a_valid_acceptance_in_an_old_transaction_succeeds(definer_lab, isolation):
    lab = definer_lab
    cursor = lab.cursor
    scenario = build_scenario(lab, "accept_invitation")

    session, started_at = open_old_transaction(lab, isolation)
    try:
        outcome = call_outcome(scenario["function"], session.cursor, scenario["arguments"])
        session.commit()
    finally:
        session.close()

    assert_call_took_effect(cursor, scenario, outcome)


@pytest.mark.parametrize("isolation", ISOLATIONS)
def test_a_redemption_and_a_completion_in_one_old_transaction_succeed(
    definer_lab, isolation
):
    # The identity is a pending one that already redeemed a first invitation
    # and enrolled an authenticator (owner rows model the committed
    # enrollment). A second invitation of the address restarts the identity,
    # and the new process is completed in the same transaction.
    lab = definer_lab
    cursor = lab.cursor
    first = activation_setup(lab.env)
    user_id = first["user_id"]
    authenticator_id = insert_pending_authenticator(cursor, user_id)
    insert_recovery_digest_key_row(cursor)
    organization_id, admin_id = new_organization(cursor, "Second organization", SECOND_ADMIN_EMAIL)
    token_text, token, digest = new_token("invitation")
    invitation_id, digest = insert_invitation(
        cursor,
        "member",
        organization_id,
        INVITED_PERSON_EMAIL,
        "worker",
        admin_id,
        token_digest=digest,
    )
    process_text, process_token, process_digest = new_token("activation")
    redeem_call = (token, DISPLAY_NAME, VERIFIER, process_digest, PROCESS_LIFETIME)

    session, started_at = open_old_transaction(lab, isolation)
    try:
        redeemed = call_outcome(call_legacy_redemption, session.cursor, redeem_call)
        completed = call_outcome(
            call_complete_account_activation,
            session.cursor,
            (process_token, authenticator_id, current_step(cursor), 1, new_code_digests()),
        )
        clock_after = session.scalar("SELECT clock_timestamp() AT TIME ZONE 'UTC'")
        session.commit()
    finally:
        session.close()

    assert redeemed[0] == OUTCOME_VALUE
    assert completed == (OUTCOME_VALUE, user_id)
    issued_at, expires_at, generation = process_times(cursor, redeemed[1])
    assert_lifetime_starts_at_the_decision(
        issued_at, expires_at, started_at, clock_after
    )
    assert generation == 2
    assert lifecycle_of(cursor, user_id) == [(True, "active")]
    assert rows(
        cursor,
        "SELECT organization_id, role, is_active FROM organization_memberships "
        "WHERE user_id = %s",
        (user_id,),
    ) == [(organization_id, "worker", True)]
    assert scalar(
        cursor,
        "SELECT COUNT(*) FROM invitation_consumptions WHERE invitation_id = %s",
        (invitation_id,),
    ) == 1
    assert scalar(cursor, "SELECT COUNT(*) FROM account_activation_completions") == 1
