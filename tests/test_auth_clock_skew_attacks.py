"""Independent security tests of clock skew in the session and MFA services
(SEC-V1-04D-R2C).

Written by a test engineer who did not write the implementation. Findings that
these tests prove (and the contract of the fix they pin):

- F1 (logout under skew): revoke_session_by_digest wrote the marker only while
  the DATABASE clock said "not expired", but validate_session judged expiry on
  the injected APPLICATION clock. A session that the database calls expired
  and an application clock that is behind still calls valid could not be
  logged out (503) and kept validating. Fix A: the marker is written for ANY
  existing session with that digest (no time predicate), so a logout is never
  refused because of clocks.
- F2 (validate-only paths): validate_session used only the application clock
  while every database side judge uses clock_timestamp(). Fix B: the state
  read returns the column "database_now" (one clock_timestamp() reading in the
  same statement) and validate_session refuses a session whose effective
  expiry min(expires_at, created_at + lifetime) is at or before it. The
  application clock stays as an extra refuse-only guard.
- S1 (step-up issue) and S3 (issue_session): the time (TOTP step bounds, the
  MFA challenge consumption time, the new session expiry) was read BEFORE the
  retried transaction, so a connect, a retry pause or a lock wait made it
  stale. Fix S1/S3: the time is read inside the retried body, per attempt,
  after the lock bound statement.
- F4 (recovery code redemption) and F5 (recovery proof consumption): the same
  bug class. mfa_recovery._redeem read the time (the challenge consumption
  time, the proof issue time and the proof expiry) before the retried
  transaction, and consume_recovery_proof_once read the time for the expiry
  and the age of the proof before it. Fix F4/F5: the time is read inside the
  retried body, per attempt, after the lock bound statement.

Every test carries a status line:

- DEFECT PROOF: expected to FAIL on the code before the fix and to pass after.
- REGRESSION GUARD: passes before and after the fix.
- FIX A CONTRACT: pins the accepted cost of Fix A (the cleanup race). It
  behaves differently on the old code.

Sections: A. session skew [real DB and HTTP], B. stale time before the
transaction [fault injection on real connections], C. step-up properties that
no other test covered.

Time control: only injected application clocks (FakeClock) and shifted row
timestamps written by the table owner (the same as a database clock that is
ahead for that row). The OS and server clock are never changed. No sleep
decides anything: a test waits until pg_stat_activity shows the lock waiter or
until clock_timestamp() has passed a moment. The faults of section B are
injected on REAL connections (a connect factory in front of the real one) and
are kept apart from the real integration tests by section and by the class
names Faulty*. All data is synthetic. A test that fails here shows a real
weakness: do not weaken the test.
"""

import dataclasses
from datetime import timedelta
from datetime import timezone

import psycopg
import pytest

from carelog.api.security_runtime import RUNTIME_ATTRIBUTE
from carelog.api.session_transport import SESSION_COOKIE_NAME
from carelog.database.repositories.advance_auth_generation import advance_auth_generation
from carelog.database.repositories.delete_expired_auth_records import (
    delete_expired_auth_records,
)
from carelog.database.repositories.select_session_state import select_session_state
from carelog.security import mfa_enrollment
from carelog.security import mfa_recovery
from carelog.security import mfa_service
from carelog.security import password_change
from carelog.security import session_service
from carelog.security import step_up
from carelog.security.mfa_policy import CHALLENGE_LIFETIME
from carelog.security.mfa_policy import RECOVERY_PROOF_LIFETIME
from carelog.security.password_policy import DEFAULT_BLOCKLIST
from carelog.security.session_policy import to_database_time
from carelog.security.session_service import SessionUnavailableError
from carelog.security.tokens import generate_token
from carelog.security.tokens import hash_token
from carelog.security.totp import get_time_step
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import assert_generic_unavailable
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import runtime_roles
from tests.api.auth_http_support import seed_light_account
from tests.api.test_lifecycle_api import NEW_PASSWORD
from tests.api.test_lifecycle_api import PASSWORD_PATH
from tests.api.test_lifecycle_api import setting
from tests.api.test_lifecycle_api import sign_in
from tests.api.test_lifecycle_api import step_up as obtain_step_up_cookie
from tests.budget_attack_support import BOUND_MS
from tests.budget_attack_support import LONG_BOUND_MS
from tests.budget_attack_support import FakeMonotonic
from tests.budget_attack_support import establish_context
from tests.budget_attack_support import get_session_id
from tests.lifecycle_attack_support import PostAction
from tests.lifecycle_attack_support import RowLockHolder
from tests.lifecycle_attack_support import changed_tables
from tests.lifecycle_attack_support import database_snapshot
from tests.lifecycle_attack_support import hold_account_fence
from tests.lifecycle_attack_support import join_workers
from tests.lifecycle_attack_support import make_second_instance
from tests.lifecycle_attack_support import run_threads
from tests.lifecycle_attack_support import start_worker
from tests.lifecycle_attack_support import status_codes
from tests.security.test_rate_limiter_unit import make_source
from tests.test_account_lifecycle_repositories import expire_session
from tests.test_account_lifecycle_repositories import rows
from tests.test_account_lifecycle_repositories import scalar
from tests.test_auth_lock_bound_attacks import assert_backends_gone
from tests.test_auth_lock_bound_attacks import wait_for_waiters
from tests.test_fresh_clock_attacks import set_expiry_of
from tests.test_fresh_clock_attacks import wait_until_clock_after
from tests.test_mfa_flow import SCOPE_ID
from tests.test_mfa_flow import SOURCE
from tests.test_mfa_flow import code_at
from tests.test_mfa_flow import make_codes
from tests.test_mfa_flow import redeem
from tests.test_operation_budget_attacks import new_budget
from tests.test_operation_budget_attacks import run_under_budget
from tests.test_session_revocation_attacks import assert_cookie_deleted
from tests.test_session_revocation_attacks import copy_of
from tests.test_session_revocation_attacks import count_markers
from tests.test_session_revocation_attacks import get_account_fence
from tests.test_session_revocation_attacks import get_credential_version
from tests.test_session_revocation_attacks import get_generation
from tests.test_session_service import FakeClock
from tests.test_session_service import issue_token
from tests.test_session_service import make_evidence
from tests.test_session_service import result_for
from tests.test_session_service import seed_authenticator
from tests.test_session_service import seed_challenge
from tests.test_session_service import WIDE_POLICY

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, http_env, runtime_roles, setting)

LOGOUT_PATH = "/api/v1/auth/logout"
LOGOUT_ALL_PATH = "/api/v1/auth/logout-all"
SESSION_PATH = "/api/v1/auth/session"

# A session that the database calls expired while the application clock is
# behind it: created 70 minutes ago and ended 60 minutes ago on the database
# clock, and the application clock is 65 minutes behind the database clock
# (so it is after the creation and before the end: the session still validates
# there, and it is fresh for the step-up freshness window of five minutes).
SKEW_CREATED_AGO = timedelta(minutes=70)
SKEW_EXPIRED_AGO = timedelta(minutes=60)
SKEW_APP_BEHIND = timedelta(minutes=65)
SKEW_APP_BEHIND_ENROLLMENT = timedelta(minutes=68)

# An application clock that is far ahead of the database clock
APP_AHEAD = timedelta(days=5)

# Far outside the TOTP window of one step to each side (a step is 30 seconds)
OUT_OF_WINDOW = timedelta(seconds=120)

ONE_MICROSECOND = timedelta(microseconds=1)


# HELPERS


def as_utc(value):
    # A stored time has no zone (UTC); an aware time is converted
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def read_database_now(cursor):
    cursor.execute("SELECT clock_timestamp() AT TIME ZONE 'UTC'")
    return as_utc(cursor.fetchone()[0])


def skew_session(env, token):
    # The table owner moves the session into the past on the database clock:
    # it ended 60 minutes ago. Returns the application clock value that still
    # accepts it (65 minutes behind the database clock). The caller sets
    # env.clock.now to it. Both times move so that chk_sessions_expiry holds.
    cursor = env.cursor
    session_id = get_session_id(cursor, token)
    database_now = read_database_now(cursor)
    cursor.execute(
        "UPDATE sessions SET created_at = %s, expires_at = %s WHERE id = %s",
        (
            to_database_time(database_now - SKEW_CREATED_AGO),
            to_database_time(database_now - SKEW_EXPIRED_AGO),
            session_id,
        ),
    )
    return database_now - SKEW_APP_BEHIND


def session_times(cursor, session_id):
    cursor.execute(
        "SELECT created_at, expires_at FROM sessions WHERE id = %s", (session_id,)
    )
    created_at, expires_at = cursor.fetchone()
    return as_utc(created_at), as_utc(expires_at)


def effective_expiry(cursor, session_id, policy):
    # The earlier of the stored expiry and created_at plus the policy lifetime
    created_at, expires_at = session_times(cursor, session_id)
    policy_end = created_at + policy.absolute_lifetime
    if policy_end < expires_at:
        return policy_end
    return expires_at


def validate_at(env, token, moment):
    # The real validation with an application clock that stands at `moment`
    return session_service.validate_session(
        token, env.auth, env.runtime.session_policy, FakeClock(moment)
    )


def count_marker_of(cursor, session_id):
    return scalar(
        cursor,
        "SELECT COUNT(*) FROM session_revocations WHERE session_id = %s",
        (session_id,),
    )


def count_session_rows(cursor, session_id):
    return scalar(cursor, "SELECT COUNT(*) FROM sessions WHERE id = %s", (session_id,))


def build_instance_with_clock(env, instance_clock):
    # Another instance of the application (its own runtime, only the database
    # is shared) whose application clock is the given one
    application, mailbox = make_second_instance(env)
    runtime = getattr(application.state, RUNTIME_ATTRIBUTE)
    changed = dataclasses.replace(runtime, clock=instance_clock)
    setattr(application.state, RUNTIME_ATTRIBUTE, changed)
    return application


def run_cleanup(runtime_roles):
    # The scheduled cleanup of expired sessions, as the maintenance role
    owner, create_role = runtime_roles
    role, connect = create_role("auth_maintenance")
    connection = connect()
    try:
        cursor = connection.cursor()
        counts = delete_expired_auth_records(cursor, 100)
        connection.commit()
    finally:
        connection.close()
    return counts


# A. SESSION SKEW [real DB and HTTP]
#
# A1. A DB-expired session that the application clock still accepts


def test_a_logout_of_a_db_expired_but_app_valid_session_is_204_and_ends_the_session(setting):
    # Proves: a logout is never refused because of clock skew (Fix A), the
    # cookie is deleted, exactly one marker is written, and the session answers
    # 401 afterwards.
    # Status: DEFECT PROOF (F1). The old code answers 503 and writes no marker.
    env = setting.env
    cursor = env.cursor
    browser = sign_in(env, setting.member)
    token = browser.session_token
    session_id = get_session_id(cursor, token)
    env.clock.now = skew_session(env, token)

    response = browser.post(LOGOUT_PATH)

    assert response.status_code == 204
    assert response.content == b""
    assert_cookie_deleted(response)
    assert SESSION_COOKIE_NAME not in browser.cookies
    assert count_markers(cursor) == 1
    assert count_marker_of(cursor, session_id) == 1
    assert copy_of(token).get(SESSION_PATH).status_code == 401


def test_revoke_session_of_a_db_expired_but_app_valid_session_is_true_then_false_with_one_marker(
    setting,
):
    # Proves: at service level the first revocation returns True, a repeat
    # returns False, and it never raises the "conflict" error because of
    # clocks (Fix A). The marker count stays 1.
    # Status: DEFECT PROOF (F1). The old code raises SessionUnavailableError
    # with the code "conflict" on the first call.
    env = setting.env
    cursor = env.cursor
    browser = sign_in(env, setting.member)
    token = browser.session_token
    session_id = get_session_id(cursor, token)
    env.clock.now = skew_session(env, token)
    policy = env.runtime.session_policy

    first = session_service.revoke_session(token, env.auth, policy, env.clock)
    second = session_service.revoke_session(token, env.auth, policy, env.clock)

    assert first is True
    assert second is False
    assert count_markers(cursor) == 1
    assert count_marker_of(cursor, session_id) == 1


def test_a_db_expired_session_is_refused_on_validate_only_paths_when_the_app_clock_is_behind(
    setting,
):
    # Proves: a session that the database clock calls expired is refused by the
    # validation although the application clock is behind and still accepts it
    # (Fix B): GET /auth/session is 401 and validate_session says "expired".
    # Status: DEFECT PROOF (F2). The old code answers 200 and "valid".
    env = setting.env
    browser = sign_in(env, setting.member)
    token = browser.session_token
    env.clock.now = skew_session(env, token)

    response = browser.get(SESSION_PATH)
    outcome = session_service.validate_session(
        token, env.auth, env.runtime.session_policy, env.clock
    )

    assert response.status_code == 401
    assert outcome.valid is False
    assert outcome.reason == session_service.REASON_EXPIRED
    assert outcome.descriptor is None


def test_two_instances_refuse_a_db_expired_session_and_the_one_that_is_behind_can_log_it_out(
    setting,
):
    # Proves: the instance whose clock is behind the database by more than the
    # remaining life refuses the session as well as the instance with the
    # right clock (Fix B), and a logout through the instance that is behind is
    # confirmed (Fix A).
    # Status: DEFECT PROOF (F1, F2). The old code lets the instance that is
    # behind answer 200 and then answer 503 to the logout.
    env = setting.env
    cursor = env.cursor
    browser = sign_in(env, setting.member)
    token = browser.session_token
    behind_moment = skew_session(env, token)
    behind_application = build_instance_with_clock(env, FakeClock(behind_moment))
    behind = Browser(application=behind_application)
    behind.cookies[SESSION_COOKIE_NAME] = token

    # The instance with the right clock refuses (the application clock agrees)
    assert browser.get(SESSION_PATH).status_code == 401
    # The instance that is behind must refuse as well
    assert behind.get(SESSION_PATH).status_code == 401
    outcome = session_service.validate_session(
        token,
        env.auth,
        env.runtime.session_policy,
        FakeClock(behind_moment),
    )
    assert outcome.reason == session_service.REASON_EXPIRED

    # The logout through the instance that is behind is confirmed
    response = behind.post(LOGOUT_PATH)
    assert response.status_code == 204
    assert count_markers(cursor) == 1


def test_a_logout_all_is_not_authorized_by_a_db_expired_session_on_a_validator_that_is_behind(
    setting,
):
    # Proves: the validate-only authorization of logout-all refuses a DB-expired
    # session on an instance that is behind (Fix B): 401, no marker, no new
    # generation, no fence write.
    # Status: DEFECT PROOF (F2). The old code authorizes it (204) and ends
    # the sessions of the account.
    env = setting.env
    cursor = env.cursor
    user_id = setting.member.user_id
    browser = sign_in(env, setting.member)
    other_device = sign_in(env, setting.member)
    token = browser.session_token
    behind_moment = skew_session(env, token)
    behind_application = build_instance_with_clock(env, FakeClock(behind_moment))
    behind = Browser(application=behind_application)
    behind.cookies[SESSION_COOKIE_NAME] = token
    generation_before = get_generation(cursor, user_id)
    fence_before = get_account_fence(cursor, user_id)
    before = database_snapshot(cursor)

    response = behind.post(LOGOUT_ALL_PATH)

    assert response.status_code == 401
    assert get_generation(cursor, user_id) == generation_before
    assert get_account_fence(cursor, user_id) == fence_before
    assert count_markers(cursor) == 0
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert other_device.get(SESSION_PATH).status_code == 200


def test_a_logout_all_whose_drain_fails_still_leaves_a_db_expired_session_dead(
    setting, monkeypatch
):
    # Proves: when phase 1 of a logout-all is committed and phase 2 fails (503,
    # a held account fence), a second session of the account that the database
    # calls expired but the application clock still accepts answers 401
    # afterwards (Fix B). The phase 1 marker covers only the unexpired
    # sessions (the SQL of revoke_user_sessions is unchanged), and no new
    # generation was written, so only the database clock can stop it. The 503
    # of the logout-all is expected and unchanged.
    # Status: DEFECT PROOF (F2). The old code answers 200 for that session.
    env = setting.env
    cursor = env.cursor
    user_id = setting.member.user_id
    monkeypatch.setattr(session_service, "FENCE_LOCK_TIMEOUT_MS", BOUND_MS)
    caller = sign_in(env, setting.member)
    skewed = sign_in(env, setting.member)
    caller_token = caller.session_token
    skewed_token = skewed.session_token
    env.clock.now = skew_session(env, skewed_token)
    generation_before = get_generation(cursor, user_id)
    holder = hold_account_fence(env, user_id)
    worker = None
    pids = []
    try:
        worker = start_worker(PostAction(caller, LOGOUT_ALL_PATH))
        pids = wait_for_waiters(cursor, holder.backend_pid)
        join_workers([worker])
    finally:
        holder.abandon()
        if worker is not None:
            join_workers([worker])
    response = worker.finish()

    # The expected, unchanged failure of the drain
    assert_generic_unavailable(response, secrets=(caller_token, skewed_token))
    assert_backends_gone(cursor, pids)
    # The decision of phase 1 stayed: the caller's session is marked, the
    # session that the database calls expired got no marker, and the
    # generation did not move
    assert count_markers(cursor) == 1
    assert get_generation(cursor, user_id) == generation_before
    assert copy_of(caller_token).get(SESSION_PATH).status_code == 401
    # The defect: this one must be dead as well
    assert copy_of(skewed_token).get(SESSION_PATH).status_code == 401


def test_the_enrollment_start_refuses_a_db_expired_session_that_the_app_clock_accepts(setting):
    # Proves: the early validation of mfa_enrollment (a validate-only path)
    # refuses a DB-expired session although the application clock accepts it
    # and the session is fresh for the step-up window (Fix B). Nothing is
    # stored.
    # Status: DEFECT PROOF (F2). The old code starts a replacement
    # authenticator for the expired session.
    env = setting.env
    cursor = env.cursor
    browser = sign_in(env, setting.member)
    token = browser.session_token
    database_now = read_database_now(cursor)
    session_id = get_session_id(cursor, token)
    cursor.execute(
        "UPDATE sessions SET created_at = %s, expires_at = %s WHERE id = %s",
        (
            to_database_time(database_now - SKEW_CREATED_AGO),
            to_database_time(database_now - SKEW_EXPIRED_AGO),
            session_id,
        ),
    )
    # Two minutes after the creation: fresh, and still before the end
    app_moment = database_now - SKEW_APP_BEHIND_ENROLLMENT
    authenticators_before = scalar(cursor, "SELECT COUNT(*) FROM mfa_authenticators")

    outcome = mfa_enrollment.begin_enrollment_with_session(
        token,
        env.auth,
        env.mfa,
        env.provider,
        SCOPE_ID,
        env.runtime.session_policy,
        FakeClock(app_moment),
    )

    assert outcome.reason == mfa_enrollment.REASON_STEP_UP_REQUIRED
    assert scalar(cursor, "SELECT COUNT(*) FROM mfa_authenticators") == authenticators_before


def test_a_session_state_read_carries_one_database_clock_reading(setting):
    # Proves: select_session_state returns the extra column "database_now",
    # one clock_timestamp() reading of the same statement. It lies between two
    # readings of the owner connection (no sleep, the brackets decide).
    # Status: DEFECT PROOF (Fix B contract). The old code has no such key.
    env = setting.env
    cursor = env.cursor
    browser = sign_in(env, setting.member)
    digest = hash_token(browser.session_token, purpose="session")
    connection = env.auth()
    try:
        auth_cursor = connection.cursor()
        before = read_database_now(cursor)
        state = select_session_state(auth_cursor, digest)
        after = read_database_now(cursor)
        connection.rollback()
    finally:
        connection.close()

    assert state is not None
    assert "database_now" in state
    reading = as_utc(state["database_now"])
    assert before <= reading
    assert reading <= after


# A2. The database clock decides at and past the boundary


class FixedDatabaseNowState:
    # [simulated DB reading] Replaces select_session_state of the session
    # service: the real state, with "database_now" set to the effective expiry
    # plus an offset, in the same type (zone or no zone) as the real reading.
    # A moving database clock cannot be made equal to an expiry, so the tie is
    # simulated here; the real clock is polled in the test after this one.
    def __init__(self, real_function, policy, offset):
        self.real_function = real_function
        self.policy = policy
        self.offset = offset

    def __call__(self, cursor, digest):
        state = self.real_function(cursor, digest)
        if state is None:
            return None
        expires_at = as_utc(state["expires_at"])
        created_at = as_utc(state["created_at"])
        policy_end = created_at + self.policy.absolute_lifetime
        expiry = expires_at
        if policy_end < expires_at:
            expiry = policy_end
        value = expiry + self.offset
        reference = state.get("database_now")
        if reference is not None:
            if reference.tzinfo is None:
                value = value.replace(tzinfo=None)
        state["database_now"] = value
        return state


@pytest.mark.parametrize(
    "offset",
    [
        pytest.param(timedelta(0), id="the database reading equals the expiry"),
        pytest.param(ONE_MICROSECOND, id="one microsecond past the expiry"),
    ],
)
def test_a_session_is_refused_when_the_database_reading_reaches_its_effective_expiry(
    setting, monkeypatch, offset
):
    # Proves: the effective expiry equal to the database reading refuses, and
    # so does anything later (Fix B), also with an application clock that is a
    # day behind.
    # Status: DEFECT PROOF (F2) [simulated DB reading]. The old code ignores
    # the database reading and accepts.
    env = setting.env
    browser = sign_in(env, setting.member)
    token = browser.session_token
    policy = env.runtime.session_policy
    expiry = effective_expiry(env.cursor, get_session_id(env.cursor, token), policy)
    monkeypatch.setattr(
        session_service,
        "select_session_state",
        FixedDatabaseNowState(select_session_state, policy, offset),
    )

    outcome = validate_at(env, token, expiry - timedelta(days=1))

    assert outcome.valid is False
    assert outcome.reason == session_service.REASON_EXPIRED


def test_a_session_is_accepted_when_the_database_reading_is_one_microsecond_before_its_expiry(
    setting, monkeypatch
):
    # Proves: the other side of the boundary. One microsecond before the
    # effective expiry on the database reading the session is accepted.
    # Status: REGRESSION GUARD [simulated DB reading].
    env = setting.env
    browser = sign_in(env, setting.member)
    token = browser.session_token
    policy = env.runtime.session_policy
    expiry = effective_expiry(env.cursor, get_session_id(env.cursor, token), policy)
    monkeypatch.setattr(
        session_service,
        "select_session_state",
        FixedDatabaseNowState(select_session_state, policy, -ONE_MICROSECOND),
    )

    outcome = validate_at(env, token, expiry - timedelta(days=1))

    assert outcome.valid is True
    assert outcome.reason == session_service.REASON_VALID


def test_the_real_database_clock_refuses_a_session_once_it_has_reached_the_expiry(setting):
    # Proves: on the real database clock a session that the database has
    # judged expired is refused although the application clock is an hour
    # behind. The test polls clock_timestamp() until it passed the expiry (no
    # sleep decides). A session that the database still calls valid is
    # accepted with the same application clock: the application clock being
    # behind never refuses and the database clock decides.
    # Status: DEFECT PROOF (F2) for the refusal; the acceptance is a
    # regression guard.
    env = setting.env
    cursor = env.cursor
    expiring = sign_in(env, setting.member)
    lasting = sign_in(env, setting.admin)
    expiring_id = get_session_id(cursor, expiring.session_token)
    lasting_id = get_session_id(cursor, lasting.session_token)
    expires_at = as_utc(
        set_expiry_of(cursor, "sessions", "expires_at", expiring_id, "1 second")
    )
    set_expiry_of(cursor, "sessions", "expires_at", lasting_id, "1 hour")
    behind_moment = read_database_now(cursor) - timedelta(hours=1)

    lasting_outcome = validate_at(env, lasting.session_token, behind_moment)
    wait_until_clock_after(cursor, expires_at.replace(tzinfo=None))
    expiring_outcome = validate_at(env, expiring.session_token, behind_moment)

    assert lasting_outcome.valid is True
    assert expiring_outcome.valid is False
    assert expiring_outcome.reason == session_service.REASON_EXPIRED


# A3. Regression guards of the logout and the validation under skew


def test_an_application_clock_ahead_of_the_database_ends_a_session_early_never_late(setting):
    # Proves: with the application clock ahead, a logout of a session that the
    # database still calls valid is 204 with a marker, and the same session on
    # a second device is refused (it ends early), while it is still valid when
    # the clocks agree again (the end is never later than the database says).
    # Status: REGRESSION GUARD.
    env = setting.env
    cursor = env.cursor
    logging_out = sign_in(env, setting.member)
    watching = sign_in(env, setting.member)
    token = logging_out.session_token
    real_now = env.clock.now
    env.clock.now = real_now + APP_AHEAD

    refused_early = watching.get(SESSION_PATH)
    response = logging_out.post(LOGOUT_PATH)

    assert refused_early.status_code == 401
    assert response.status_code == 204
    assert_cookie_deleted(response)
    assert count_markers(cursor) == 1
    assert copy_of(token).get(SESSION_PATH).status_code == 401
    env.clock.now = real_now
    assert watching.get(SESSION_PATH).status_code == 200


def test_a_session_is_refused_exactly_at_its_effective_expiry_on_the_application_clock(setting):
    # Proves: the refuse-only guard of the application clock keeps its exact
    # boundary. A clock equal to the effective expiry refuses, one microsecond
    # before accepts (the database clock is hours away from the expiry).
    # Status: REGRESSION GUARD.
    env = setting.env
    browser = sign_in(env, setting.member)
    token = browser.session_token
    expiry = effective_expiry(
        env.cursor, get_session_id(env.cursor, token), env.runtime.session_policy
    )

    at_expiry = validate_at(env, token, expiry)
    just_before = validate_at(env, token, expiry - ONE_MICROSECOND)

    assert at_expiry.valid is False
    assert at_expiry.reason == session_service.REASON_EXPIRED
    assert just_before.valid is True
    assert just_before.descriptor.expires_at == expiry


def test_a_session_issued_by_an_instance_that_is_ahead_is_capped_at_created_at_plus_lifetime(
    setting,
):
    # Proves: an issuer whose clock is 20 days ahead writes a far future
    # expires_at, but the session ends at created_at (database clock) plus the
    # policy lifetime: refused after that, accepted before it, and the
    # descriptor shows the capped end.
    # Status: REGRESSION GUARD.
    env = setting.env
    cursor = env.cursor
    user_id = seed_light_account(env, "ahead.issuer.skew@example.com")
    result = result_for(cursor, user_id)
    database_now = read_database_now(cursor)
    ahead = FakeClock(database_now.replace(microsecond=0) + timedelta(days=20))
    token = issue_token(env, result, ahead, WIDE_POLICY)
    session_id = get_session_id(cursor, token)
    created_at, expires_at = session_times(cursor, session_id)
    lifetime = WIDE_POLICY.absolute_lifetime
    assert expires_at > created_at + timedelta(days=19)

    after_cap = validate_at(env, token, created_at + lifetime + timedelta(seconds=1))
    before_cap = validate_at(env, token, created_at + lifetime - timedelta(minutes=1))

    assert after_cap.valid is False
    assert after_cap.reason == session_service.REASON_EXPIRED
    assert before_cap.valid is True
    assert before_cap.descriptor.expires_at == created_at + lifetime


def test_a_logout_of_a_db_expired_session_marks_only_that_session(setting):
    # Proves: the logout of a DB-expired session writes exactly one marker, for
    # that session only. Another session of the same user and the session of
    # another user are untouched and keep validating.
    # Status: DEFECT PROOF (F1). The old code answers 503 and writes nothing.
    env = setting.env
    cursor = env.cursor
    skewed = sign_in(env, setting.member)
    same_user = sign_in(env, setting.member)
    other_user = sign_in(env, setting.admin)
    skewed_id = get_session_id(cursor, skewed.session_token)
    env.clock.now = skew_session(env, skewed.session_token)

    response = skewed.post(LOGOUT_PATH)

    assert response.status_code == 204
    assert rows(cursor, "SELECT session_id FROM session_revocations") == [(skewed_id,)]
    assert same_user.get(SESSION_PATH).status_code == 200
    assert other_user.get(SESSION_PATH).status_code == 200


def test_parallel_logouts_of_a_db_expired_session_all_end_with_204_and_one_marker(setting):
    # Proves: the marker is idempotent under N parallel logouts of the
    # session that the database calls expired (Fix A).
    # Status: DEFECT PROOF (F1). The old code answers 503 four times.
    env = setting.env
    cursor = env.cursor
    browser = sign_in(env, setting.member)
    token = browser.session_token
    env.clock.now = skew_session(env, token)
    actions = []
    for index in range(4):
        actions.append(PostAction(browser.clone(), LOGOUT_PATH))

    responses = run_threads(actions)

    assert status_codes(responses) == [204, 204, 204, 204]
    for response in responses:
        assert_cookie_deleted(response)
    assert count_markers(cursor) == 1
    assert copy_of(token).get(SESSION_PATH).status_code == 401


def test_a_cleanup_after_a_marker_on_an_expired_session_removes_the_row_and_the_marker(
    setting, runtime_roles
):
    # Proves: the cleanup removes an expired session together with its marker
    # (the foreign key cascades) and leaves a valid session alone. This is the
    # property that makes a marker on an expired session harmless.
    # Status: REGRESSION GUARD.
    env = setting.env
    cursor = env.cursor
    expiring = sign_in(env, setting.member)
    keeper = sign_in(env, setting.admin)
    expired_id = get_session_id(cursor, expiring.session_token)
    keeper_id = get_session_id(cursor, keeper.session_token)
    expire_session(cursor, expired_id)
    cursor.execute("INSERT INTO session_revocations (session_id) VALUES (%s)", (expired_id,))
    assert count_marker_of(cursor, expired_id) == 1

    counts = run_cleanup(runtime_roles)

    assert counts["sessions"] == 1
    assert count_session_rows(cursor, expired_id) == 0
    assert count_marker_of(cursor, expired_id) == 0
    assert count_session_rows(cursor, keeper_id) == 1
    assert keeper.get(SESSION_PATH).status_code == 200


def test_the_logout_and_validation_paths_work_when_the_clocks_agree(setting):
    # Proves: positive control with agreeing clocks. A login gives a session
    # that validates (200, service valid), a logout-all ends every session, a
    # new login and a logout end that session.
    # Status: REGRESSION GUARD.
    env = setting.env
    cursor = env.cursor
    first = sign_in(env, setting.member)
    second = sign_in(env, setting.member)
    first_token = first.session_token
    assert first.get(SESSION_PATH).status_code == 200
    outcome = session_service.validate_session(
        first_token, env.auth, env.runtime.session_policy, env.clock
    )
    assert outcome.valid is True
    assert outcome.reason == session_service.REASON_VALID

    assert first.post(LOGOUT_ALL_PATH).status_code == 204
    assert copy_of(first_token).get(SESSION_PATH).status_code == 401
    assert second.get(SESSION_PATH).status_code == 401

    third = sign_in(env, setting.member)
    token = third.session_token
    response = third.post(LOGOUT_PATH)

    assert response.status_code == 204
    assert_cookie_deleted(response)
    assert copy_of(token).get(SESSION_PATH).status_code == 401
    assert count_markers(cursor) == 3


# A4. The cleanup race that Fix A accepts [real DB, FIX A CONTRACT]
#
# A cleanup that deletes an expired session (a DELETE that is still
# uncommitted, held by the table owner) meets a logout whose phase 1 inserts
# the marker. The foreign key check of the marker waits for the delete. The
# wait is bounded by the lock timeout of the revocation (FENCE_LOCK_TIMEOUT_MS,
# 5 s in production). Both ends are deterministic: the test waits until
# pg_stat_activity shows the waiting backend and only then ends the delete.


def prepare_cleanup_race(env, member):
    browser = sign_in(env, member)
    token = browser.session_token
    session_id = get_session_id(env.cursor, token)
    env.clock.now = skew_session(env, token)
    return browser, token, session_id


def test_a_logout_that_waits_for_a_committed_cleanup_is_a_503_and_the_repeat_is_204(
    setting, monkeypatch
):
    # Proves: when the cleanup commits while the logout waits for the foreign
    # key check, the logout answers the generic 503 (the marker would point to
    # a session that is gone), the cookie is kept, no marker exists, and the
    # repeated logout is a 204 (no session: nothing to revoke) with the cookie
    # deleted.
    # Status: FIX A CONTRACT (accepted cost). On the old code no marker insert
    # was attempted for the expired session, so there was no wait and the
    # answer differed.
    env = setting.env
    cursor = env.cursor
    monkeypatch.setattr(session_service, "FENCE_LOCK_TIMEOUT_MS", LONG_BOUND_MS)
    browser, token, session_id = prepare_cleanup_race(env, setting.member)
    holder = RowLockHolder(env, "DELETE FROM sessions WHERE id = %s", (session_id,))
    worker = None
    pids = []
    try:
        worker = start_worker(PostAction(browser, LOGOUT_PATH))
        pids = wait_for_waiters(cursor, holder.backend_pid)
        # The cleanup commits while the logout waits
        holder.release()
        join_workers([worker])
    finally:
        holder.abandon()
        if worker is not None:
            join_workers([worker])
    response = worker.finish()

    assert_generic_unavailable(response, secrets=(token,))
    assert SESSION_COOKIE_NAME in browser.cookies
    assert count_session_rows(cursor, session_id) == 0
    assert count_markers(cursor) == 0
    assert_backends_gone(cursor, pids)

    repeated = browser.post(LOGOUT_PATH)

    assert repeated.status_code == 204
    assert_cookie_deleted(repeated)
    assert count_markers(cursor) == 0


def test_a_logout_that_waits_for_a_rolled_back_cleanup_is_204_with_one_marker(
    setting, monkeypatch
):
    # Proves: when the cleanup rolls back while the logout waits, the logout
    # continues and ends with 204, the cookie deleted and exactly one marker,
    # and the session is dead.
    # Status: FIX A CONTRACT (accepted cost). On the old code no marker was
    # written for the expired session (and no wait happened).
    env = setting.env
    cursor = env.cursor
    monkeypatch.setattr(session_service, "FENCE_LOCK_TIMEOUT_MS", LONG_BOUND_MS)
    browser, token, session_id = prepare_cleanup_race(env, setting.member)
    holder = RowLockHolder(env, "DELETE FROM sessions WHERE id = %s", (session_id,))
    worker = None
    pids = []
    try:
        worker = start_worker(PostAction(browser, LOGOUT_PATH))
        pids = wait_for_waiters(cursor, holder.backend_pid)
        # The cleanup is rolled back while the logout waits
        holder.abandon()
        join_workers([worker])
    finally:
        holder.abandon()
        if worker is not None:
            join_workers([worker])
    response = worker.finish()

    assert response.status_code == 204
    assert_cookie_deleted(response)
    assert count_session_rows(cursor, session_id) == 1
    assert count_markers(cursor) == 1
    assert count_marker_of(cursor, session_id) == 1
    assert copy_of(token).get(SESSION_PATH).status_code == 401
    assert_backends_gone(cursor, pids)


def test_a_logout_that_waits_for_a_cleanup_past_the_bound_is_a_503_and_can_be_repeated(
    setting, monkeypatch
):
    # Proves: the wait for the foreign key check is bounded. When the cleanup
    # is still not ended at the bound (the short test bound of 1.5 s instead of
    # 5 s), the logout answers the generic 503 with the cookie kept and writes
    # nothing; after the cleanup is rolled back the repeated logout is 204
    # with one marker.
    # Status: FIX A CONTRACT (accepted cost).
    env = setting.env
    cursor = env.cursor
    monkeypatch.setattr(session_service, "FENCE_LOCK_TIMEOUT_MS", BOUND_MS)
    browser, token, session_id = prepare_cleanup_race(env, setting.member)
    holder = RowLockHolder(env, "DELETE FROM sessions WHERE id = %s", (session_id,))
    worker = None
    pids = []
    try:
        worker = start_worker(PostAction(browser, LOGOUT_PATH))
        pids = wait_for_waiters(cursor, holder.backend_pid)
        # The holder is kept until the bound has ended the request
        join_workers([worker])
    finally:
        holder.abandon()
        if worker is not None:
            join_workers([worker])
    response = worker.finish()

    assert_generic_unavailable(response, secrets=(token,))
    assert SESSION_COOKIE_NAME in browser.cookies
    assert count_markers(cursor) == 0
    assert count_session_rows(cursor, session_id) == 1
    assert_backends_gone(cursor, pids)

    repeated = browser.post(LOGOUT_PATH)

    assert repeated.status_code == 204
    assert_cookie_deleted(repeated)
    assert count_markers(cursor) == 1


# A5. TOTP replay and the MFA challenge under skew [real DB, service level]


def prepare_login(env, email):
    # A user with a password credential and one active authenticator, and the
    # result of the password step
    user_id = seed_light_account(env, email)
    result = result_for(env.cursor, user_id)
    authenticator = seed_authenticator(env.cursor, env.clock, user_id)
    return user_id, result, authenticator


def seed_login_challenge(cursor, result, issued_at, expires_at):
    # A stored MFA login challenge with explicit times. Returns its digest.
    digest = hash_token(generate_token(), purpose="mfa-challenge")
    cursor.execute(
        "INSERT INTO mfa_challenges (user_id, purpose, challenge_digest, "
        "credential_id, credential_version, auth_generation, issued_at, "
        "expires_at) VALUES (%s, 'mfa-login', %s, %s, %s, %s, %s, %s)",
        (
            result.user_id,
            digest,
            result.credential_id,
            result.credential_version,
            result.auth_generation,
            to_database_time(issued_at),
            to_database_time(expires_at),
        ),
    )
    return digest


def build_login_evidence(
    clock, result, authenticator, digest, issued_at, expires_at, time_step
):
    # Evidence that belongs to a stored challenge. The age of the evidence
    # counts from issued_at.
    return make_evidence(
        clock,
        result.user_id,
        result.auth_generation,
        expires_in=expires_at - clock.now,
        challenge_digest=digest,
        credential_id=result.credential_id,
        credential_version=result.credential_version,
        authenticator_id=authenticator[0],
        authenticator_version=authenticator[1],
        issued_at=issued_at,
        time_step=time_step,
    )


def new_login_evidence(env, clock, result, authenticator, time_step):
    # A fresh challenge of five minutes (issued now) and its evidence
    digest = seed_challenge(env.cursor, clock, result)
    return make_evidence(
        clock,
        result.user_id,
        result.auth_generation,
        challenge_digest=digest,
        credential_id=result.credential_id,
        credential_version=result.credential_version,
        authenticator_id=authenticator[0],
        authenticator_version=authenticator[1],
        time_step=time_step,
    )


def login_at(env, clock, result, authenticator, time_step):
    evidence = new_login_evidence(env, clock, result, authenticator, time_step)
    return session_service.issue_session(
        result, evidence, env.auth, WIDE_POLICY, clock
    )


def test_a_totp_step_that_was_accepted_is_refused_again_on_an_instance_with_a_shifted_clock(
    setting,
):
    # Proves: the replay protection of a TOTP step is in the database, not in
    # the clock. After a step was accepted, the same step is refused for a
    # second challenge on another instance whose clock is shifted by 30 s
    # (the step is still inside its window), and a LOWER step is refused after
    # a higher one. A higher step is accepted. Refusals write nothing.
    # Status: REGRESSION GUARD.
    env = setting.env
    cursor = env.cursor
    user_id, result, authenticator = prepare_login(env, "replay.skew.one@example.com")
    first_clock = FakeClock(env.clock.now)
    shifted_clock = FakeClock(env.clock.now + timedelta(seconds=30))
    step = get_time_step(first_clock.now)

    accepted = login_at(env, first_clock, result, authenticator, step)
    assert accepted.reason == session_service.REASON_ISSUED
    sessions_after_first = env.count("sessions", user_id)
    steps_after_first = env.count("mfa_totp_steps")
    consumptions_after_first = env.count("mfa_challenge_consumptions")

    replayed = login_at(env, shifted_clock, result, authenticator, step)
    lower = login_at(env, first_clock, result, authenticator, step - 1)

    assert replayed.reason == session_service.REASON_INVALID_EVIDENCE
    assert replayed.issued is None
    assert lower.reason == session_service.REASON_INVALID_EVIDENCE
    assert lower.issued is None
    assert env.count("sessions", user_id) == sessions_after_first
    assert env.count("mfa_totp_steps") == steps_after_first
    assert env.count("mfa_challenge_consumptions") == consumptions_after_first

    higher = login_at(env, shifted_clock, result, authenticator, step + 1)

    assert higher.reason == session_service.REASON_ISSUED
    assert env.count("sessions", user_id) == sessions_after_first + 1
    assert env.count("mfa_totp_steps") == steps_after_first + 1
    assert scalar(cursor, "SELECT COUNT(*) FROM mfa_challenge_consumptions") == (
        consumptions_after_first + 1
    )


@pytest.mark.parametrize(
    "offset, accepted",
    [
        pytest.param(timedelta(seconds=-1), False, id="one second after the expiry"),
        pytest.param(timedelta(0), False, id="exactly at the expiry"),
        pytest.param(ONE_MICROSECOND, True, id="one microsecond before the expiry"),
    ],
)
def test_an_mfa_login_challenge_is_refused_at_and_past_its_expiry(setting, offset, accepted):
    # Proves: the challenge expiry is judged on the clock of the call with an
    # exclusive end: a challenge whose expiry equals the clock is refused, one
    # that ends a microsecond later is accepted. A refused challenge is not
    # consumed and writes no step and no session.
    # Status: REGRESSION GUARD.
    env = setting.env
    cursor = env.cursor
    user_id, result, authenticator = prepare_login(env, "challenge.boundary@example.com")
    clock = FakeClock(env.clock.now)
    issued_at = clock.now - timedelta(seconds=60)
    expires_at = clock.now + offset
    digest = seed_login_challenge(cursor, result, issued_at, expires_at)
    evidence = build_login_evidence(
        clock,
        result,
        authenticator,
        digest,
        issued_at,
        clock.now + timedelta(seconds=60),
        get_time_step(clock.now),
    )

    consumptions_before = env.count("mfa_challenge_consumptions")
    before = database_snapshot(cursor)

    outcome = session_service.issue_session(
        result, evidence, env.auth, WIDE_POLICY, clock
    )

    if accepted:
        assert outcome.reason == session_service.REASON_ISSUED
        assert env.count("sessions", user_id) == 1
        assert env.count("mfa_challenge_consumptions") == consumptions_before + 1
    else:
        assert outcome.reason == session_service.REASON_INVALID_EVIDENCE
        assert outcome.issued is None
        assert env.count("sessions", user_id) == 0
        assert changed_tables(before, database_snapshot(cursor)) == []


# B. STALE TIME BEFORE THE TRANSACTION [fault injection on real connections]
#
# The faults are injected by a connect factory in front of the REAL factory of
# the auth role: it can run an action before the connection number n is opened
# (an advance of the injected clock, as a slow connect, a retry pause or a lock
# wait would do) and it can make the commit of connection number n fail with a
# certain rollback (40001, after a real rollback, so nothing of that attempt
# stays). Everything else is the real service and the real database.


class AdvanceClockAction:
    # Moves an injected application clock forward
    def __init__(self, clock, delta):
        self.clock = clock
        self.delta = delta

    def __call__(self):
        self.clock.advance(self.delta)


class AdvanceMonotonicAction:
    # Moves the monotonic clock of an operation budget forward
    def __init__(self, monotonic, seconds):
        self.monotonic = monotonic
        self.seconds = seconds

    def __call__(self):
        self.monotonic.advance(self.seconds)


class FaultyRolledBackCommitConnection:
    # Delegates to a real connection. commit() rolls back for real and then
    # raises a serialization failure (40001): a certain rollback, so the
    # service runs the attempt again.
    def __init__(self, connection):
        self._connection = connection

    def commit(self):
        self._connection.rollback()
        raise psycopg.errors.SerializationFailure("synthetic conflict")

    def __getattr__(self, name):
        return getattr(self._connection, name)


class FaultyConnect:
    # A connect factory in front of a real one. before_connect maps a
    # connection number (1 is the first) to an action that runs before that
    # connection is opened. conflict_on lists the connection numbers whose
    # commit fails with 40001.
    def __init__(self, connect):
        self.connect = connect
        self.connections = 0
        self.before_connect = {}
        self.conflict_on = []

    def __call__(self):
        self.connections += 1
        number = self.connections
        action = self.before_connect.get(number)
        if action is not None:
            action()
        connection = self.connect()
        if number in self.conflict_on:
            return FaultyRolledBackCommitConnection(connection)
        return connection


# B1. issue_step_up_proof (S1)
#
# The password check opens two read connections of the auth role (before and
# after the Argon2id step), so the transaction that records the TOTP step and
# inserts the proof is connection number 3 (and number 4 after a certain
# rollback). The tests assert the connection count, so a change of that
# structure fails loudly instead of silently testing nothing.

STEP_UP_TRANSACTION_CONNECTION = 3


def prepare_step_up(env, account):
    # A signed-in session, its context and a code of a new TOTP step
    browser = sign_in(env, account)
    context = establish_context(env, browser.session_token)
    env.clock.advance(timedelta(seconds=30))
    code = code_at(account.seed, env.clock)
    return context, code


def issue_proof(env, account, context, code, connect):
    runtime = env.runtime
    return step_up.issue_step_up_proof(
        context,
        "password-change",
        account.password,
        code,
        make_source(),
        runtime.reauthentication_limiter,
        runtime.mfa_limiter,
        connect,
        runtime.mfa_connect,
        runtime.key_provider,
        runtime.scope_id,
        runtime.session_policy,
        clock=env.clock,
    )


def assert_step_up_refused_and_nothing_written(outcome, env, before):
    assert outcome.reason == step_up.REASON_REFUSED
    assert outcome.proof is None
    assert changed_tables(before, database_snapshot(env.cursor)) == []


def test_a_step_up_issue_refuses_a_code_that_left_the_window_during_the_connect(setting):
    # Proves: the TOTP step bounds are read inside the transaction, after the
    # connect. The clock moves 120 s while the connection of the transaction is
    # opened; the code of the earlier step is then outside the window, so no
    # step row and no proof are written.
    # Status: DEFECT PROOF (S1). The old code read the bounds before the
    # transaction, records the step and issues the proof.
    env = setting.env
    account = setting.member
    context, code = prepare_step_up(env, account)
    connect = FaultyConnect(env.auth)
    connect.before_connect[STEP_UP_TRANSACTION_CONNECTION] = AdvanceClockAction(
        env.clock, OUT_OF_WINDOW
    )
    before = database_snapshot(env.cursor)

    outcome = issue_proof(env, account, context, code, connect)

    assert connect.connections == STEP_UP_TRANSACTION_CONNECTION
    assert_step_up_refused_and_nothing_written(outcome, env, before)


def test_a_step_up_issue_refuses_a_code_that_left_the_window_before_the_retry(setting):
    # Proves: the bounds are read again for every attempt. The first attempt
    # ends in a certain rollback (40001); the clock moves 120 s before the
    # retry; the retry must use fresh bounds and refuse the old step.
    # Status: DEFECT PROOF (S1). The old code keeps the stale bounds of
    # before the first attempt and issues the proof on the retry.
    env = setting.env
    account = setting.member
    context, code = prepare_step_up(env, account)
    connect = FaultyConnect(env.auth)
    connect.conflict_on.append(STEP_UP_TRANSACTION_CONNECTION)
    connect.before_connect[STEP_UP_TRANSACTION_CONNECTION + 1] = AdvanceClockAction(
        env.clock, OUT_OF_WINDOW
    )
    before = database_snapshot(env.cursor)

    outcome = issue_proof(env, account, context, code, connect)

    assert connect.connections == STEP_UP_TRANSACTION_CONNECTION + 1
    assert_step_up_refused_and_nothing_written(outcome, env, before)


def test_a_step_up_issue_with_a_stable_clock_succeeds_also_after_a_certain_rollback(setting):
    # Proves: positive controls. With a stable clock the proof is issued at the
    # first attempt (three connections in all), and also at the retry after a
    # 40001 (four connections), with exactly one step row and one proof.
    # Status: REGRESSION GUARD.
    env = setting.env
    account = setting.member
    context, code = prepare_step_up(env, account)
    steps_before = env.count("mfa_totp_steps")
    proofs_before = env.count("step_up_proofs")
    plain = FaultyConnect(env.auth)

    first = issue_proof(env, account, context, code, plain)

    assert plain.connections == STEP_UP_TRANSACTION_CONNECTION
    assert first.reason == step_up.REASON_ISSUED
    assert first.proof is not None
    assert env.count("mfa_totp_steps") == steps_before + 1
    assert env.count("step_up_proofs") == proofs_before + 1

    # A second request with a new code, and a conflict at the first attempt
    env.clock.advance(timedelta(seconds=30))
    new_code = code_at(account.seed, env.clock)
    conflicting = FaultyConnect(env.auth)
    conflicting.conflict_on.append(STEP_UP_TRANSACTION_CONNECTION)

    second = issue_proof(env, account, context, new_code, conflicting)

    assert conflicting.connections == STEP_UP_TRANSACTION_CONNECTION + 1
    assert second.reason == step_up.REASON_ISSUED
    assert env.count("mfa_totp_steps") == steps_before + 2
    assert env.count("step_up_proofs") == proofs_before + 2


def test_a_step_up_issue_whose_budget_ends_during_the_connect_writes_nothing(setting):
    # Proves: when the operation budget is used up while the connection of the
    # transaction is opened, the attempt writes nothing and raises the budget
    # error (a certain rollback, no proof, no step).
    # Status: REGRESSION GUARD.
    env = setting.env
    account = setting.member
    context, code = prepare_step_up(env, account)
    monotonic = FakeMonotonic()
    connect = FaultyConnect(env.auth)
    connect.before_connect[STEP_UP_TRANSACTION_CONNECTION] = AdvanceMonotonicAction(
        monotonic, 25
    )
    before = database_snapshot(env.cursor)

    with pytest.raises(SessionUnavailableError) as raised:
        run_under_budget(
            new_budget(20, monotonic),
            issue_proof,
            env,
            account,
            context,
            code,
            connect,
        )

    assert raised.value.code == session_service.UNAVAILABLE_BUDGET
    assert changed_tables(before, database_snapshot(env.cursor)) == []


# B2. issue_session (S3)
#
# issue_session uses its connect factory only for the one transaction, so the
# transaction is connection number 1 (and number 2 after a certain rollback).

TOTP_SHAPE = "totp window"
CHALLENGE_SHAPE = "challenge expiry"


def prepare_issue_case(env, email, shape):
    # Returns (user id, result, evidence, clock) for one of two shapes.
    #
    # TOTP_SHAPE: the challenge lasts five minutes and the code is of the
    # current step; a clock that moves 120 s leaves the window, the challenge
    # stays valid.
    #
    # CHALLENGE_SHAPE: the challenge ends 5 s after the clock and the code is of
    # the current step; a clock that moves 10 s passes the challenge expiry and
    # the step is still inside its window.
    user_id, result, authenticator = prepare_login(env, email)
    clock = FakeClock(env.clock.now)
    step = get_time_step(clock.now)
    issued_at = clock.now
    expires_at = clock.now + timedelta(minutes=5)
    if shape == CHALLENGE_SHAPE:
        issued_at = clock.now - timedelta(seconds=60)
        expires_at = clock.now + timedelta(seconds=5)
    digest = seed_login_challenge(env.cursor, result, issued_at, expires_at)
    evidence_expires_at = expires_at
    if shape == CHALLENGE_SHAPE:
        evidence_expires_at = clock.now + timedelta(seconds=60)
    evidence = build_login_evidence(
        clock, result, authenticator, digest, issued_at, evidence_expires_at, step
    )
    return user_id, result, evidence, clock


def stale_delta(shape):
    if shape == CHALLENGE_SHAPE:
        return timedelta(seconds=10)
    return OUT_OF_WINDOW


def assert_login_refused_and_nothing_written(outcome, env, user_id, before):
    # The snapshot covers the consumption of the challenge, the TOTP step and
    # the sessions: a refused attempt leaves every table as it was.
    assert outcome.reason == session_service.REASON_INVALID_EVIDENCE
    assert outcome.issued is None
    assert env.count("sessions", user_id) == 0
    assert changed_tables(before, database_snapshot(env.cursor)) == []


@pytest.mark.parametrize("shape", [TOTP_SHAPE, CHALLENGE_SHAPE])
def test_an_issue_session_refuses_what_became_stale_during_the_connect(setting, shape):
    # Proves: the time of the challenge consumption and of the TOTP step bounds
    # is read inside the transaction, after the connect. The clock moves while
    # the connection is opened; a code that left its window (TOTP_SHAPE) or a
    # challenge that expired (CHALLENGE_SHAPE) is refused: the challenge is
    # not consumed, no step is recorded, no session exists.
    # Status: DEFECT PROOF (S3). The old code used the time read before the
    # transaction and issues the session.
    env = setting.env
    user_id, result, evidence, clock = prepare_issue_case(
        env, "stale.connect.skew@example.com", shape
    )
    connect = FaultyConnect(env.auth)
    connect.before_connect[1] = AdvanceClockAction(clock, stale_delta(shape))
    before = database_snapshot(env.cursor)

    outcome = session_service.issue_session(result, evidence, connect, WIDE_POLICY, clock)

    assert connect.connections == 1
    assert_login_refused_and_nothing_written(outcome, env, user_id, before)


@pytest.mark.parametrize("shape", [TOTP_SHAPE, CHALLENGE_SHAPE])
def test_an_issue_session_refuses_what_became_stale_before_the_retry(setting, shape):
    # Proves: the time is read again for every attempt. The first attempt ends
    # in a certain rollback (40001); the clock moves before the retry; the
    # retry refuses, writes nothing and consumes nothing.
    # Status: DEFECT PROOF (S3). The old code keeps the stale time through the
    # retry and issues the session.
    env = setting.env
    user_id, result, evidence, clock = prepare_issue_case(
        env, "stale.retry.skew@example.com", shape
    )
    connect = FaultyConnect(env.auth)
    connect.conflict_on.append(1)
    connect.before_connect[2] = AdvanceClockAction(clock, stale_delta(shape))
    before = database_snapshot(env.cursor)

    outcome = session_service.issue_session(result, evidence, connect, WIDE_POLICY, clock)

    assert connect.connections == 2
    assert_login_refused_and_nothing_written(outcome, env, user_id, before)


def test_the_expiry_of_a_new_session_is_computed_from_the_time_read_inside_the_attempt(
    setting,
):
    # Proves: the new session ends at the time of the attempt that committed it
    # plus the policy lifetime, not at a time that was read before the connect.
    # The clock moves 10 s while the connection is opened (the code and the
    # challenge stay valid); the stored expiry and the descriptor show the
    # later time.
    # Status: DEFECT PROOF (S3). The old code used the time read before the
    # connect.
    env = setting.env
    user_id, result, authenticator = prepare_login(env, "expiry.inside.skew@example.com")
    clock = FakeClock(env.clock.now)
    started_at = clock.now
    evidence = new_login_evidence(
        env, clock, result, authenticator, get_time_step(clock.now)
    )
    connect = FaultyConnect(env.auth)
    connect.before_connect[1] = AdvanceClockAction(clock, timedelta(seconds=10))

    outcome = session_service.issue_session(result, evidence, connect, WIDE_POLICY, clock)

    assert outcome.reason == session_service.REASON_ISSUED
    expected = started_at + timedelta(seconds=10) + WIDE_POLICY.absolute_lifetime
    session_id = get_session_id(env.cursor, outcome.issued.token)
    stored = session_times(env.cursor, session_id)[1]
    assert stored == expected
    assert outcome.issued.descriptor.expires_at == expected


def test_an_issue_session_with_a_stable_clock_succeeds_at_the_first_attempt_and_after_a_rollback(
    setting,
):
    # Proves: positive controls. With a stable clock a session is issued at the
    # first attempt (one connection) and, after a certain rollback (40001),
    # at the retry (two connections) with exactly one session, one consumption
    # and one step. The expiry is the clock plus the policy lifetime.
    # Status: REGRESSION GUARD.
    env = setting.env
    user_id, result, authenticator = prepare_login(env, "stable.issue.skew@example.com")
    clock = FakeClock(env.clock.now)
    step = get_time_step(clock.now)
    plain = FaultyConnect(env.auth)
    first_evidence = new_login_evidence(env, clock, result, authenticator, step)
    consumptions_before = env.count("mfa_challenge_consumptions")
    steps_before = env.count("mfa_totp_steps")

    first = session_service.issue_session(
        result, first_evidence, plain, WIDE_POLICY, clock
    )

    assert plain.connections == 1
    assert first.reason == session_service.REASON_ISSUED
    assert first.issued.descriptor.expires_at == clock.now + WIDE_POLICY.absolute_lifetime
    assert env.count("sessions", user_id) == 1

    conflicting = FaultyConnect(env.auth)
    conflicting.conflict_on.append(1)
    second_evidence = new_login_evidence(env, clock, result, authenticator, step + 1)

    second = session_service.issue_session(
        result, second_evidence, conflicting, WIDE_POLICY, clock
    )

    assert conflicting.connections == 2
    assert second.reason == session_service.REASON_ISSUED
    assert env.count("sessions", user_id) == 2
    assert env.count("mfa_challenge_consumptions") == consumptions_before + 2
    assert env.count("mfa_totp_steps") == steps_before + 2


def test_an_issue_session_with_an_exhausted_budget_writes_nothing_and_leaves_the_challenge_usable(
    setting,
):
    # Proves: when the operation budget is used up before the first attempt, no
    # connection is opened, nothing is written (the challenge is not consumed,
    # no step, no session), and the same challenge issues a session later with
    # a budget that lasts.
    # Status: REGRESSION GUARD.
    env = setting.env
    user_id, result, authenticator = prepare_login(env, "budget.issue.skew@example.com")
    clock = FakeClock(env.clock.now)
    step = get_time_step(clock.now)
    digest = seed_challenge(env.cursor, clock, result)

    def evidence_for_the_challenge():
        return make_evidence(
            clock,
            result.user_id,
            result.auth_generation,
            challenge_digest=digest,
            credential_id=result.credential_id,
            credential_version=result.credential_version,
            authenticator_id=authenticator[0],
            authenticator_version=authenticator[1],
            time_step=step,
        )

    exhausted_clock = FakeMonotonic()
    exhausted = new_budget(20, exhausted_clock)
    exhausted_clock.advance(25)
    connect = FaultyConnect(env.auth)
    before = database_snapshot(env.cursor)

    with pytest.raises(SessionUnavailableError) as raised:
        run_under_budget(
            exhausted,
            session_service.issue_session,
            result,
            evidence_for_the_challenge(),
            connect,
            WIDE_POLICY,
            clock,
        )

    assert raised.value.code == session_service.UNAVAILABLE_BUDGET
    assert connect.connections == 0
    assert changed_tables(before, database_snapshot(env.cursor)) == []

    outcome = session_service.issue_session(
        result, evidence_for_the_challenge(), env.auth, WIDE_POLICY, clock
    )

    assert outcome.reason == session_service.REASON_ISSUED
    assert env.count("sessions", user_id) == 1


# B3. redeem_recovery_code (F4)
#
# The redemption opens its auth connect factory only for the one transaction
# that consumes the MFA login challenge and the recovery code and inserts the
# recovery proof, so the transaction is connection number 1 (and number 2 after
# a certain rollback). The rate limiter has a connection factory of its own.
# The clock of the call is a private FakeClock, so a clock that moves does not
# touch the clock that started the challenge.

# A moment past the life of an MFA login challenge
PAST_CHALLENGE = CHALLENGE_LIFETIME + timedelta(seconds=10)
# A moment past the life of a recovery proof
PAST_PROOF = RECOVERY_PROOF_LIFETIME + timedelta(seconds=10)


def count_recovery_proofs(cursor, user_id):
    return scalar(
        cursor,
        "SELECT COUNT(*) FROM mfa_challenges "
        "WHERE user_id = %s AND purpose = 'recovery-proof'",
        (user_id,),
    )


def count_recovery_state(env, user_id):
    # The challenge consumptions, the recovery code consumptions and the
    # recovery proofs: what a redemption or a proof consumption may write
    return (
        env.count("mfa_challenge_consumptions"),
        env.count("mfa_recovery_code_consumptions"),
        count_recovery_proofs(env.cursor, user_id),
    )


def start_login_challenge(env, result, clock):
    # A real MFA login challenge. Returns its token.
    started = mfa_service.start_mfa_challenge(result, env.auth, WIDE_POLICY, clock)
    assert started.challenge is not None
    return started.challenge.token


def prepare_recovery(setting):
    # A real account with a set of recovery codes. Returns (user id, result,
    # codes, a private clock at the time of the environment).
    env = setting.env
    account = setting.member
    codes, token = make_codes(env, env.clock, account.user_id, account.seed)
    result = result_for(env.cursor, account.user_id)
    return account.user_id, result, codes, FakeClock(env.clock.now)


def redeem_with(env, result, challenge_token, code, connect, clock):
    return mfa_recovery.redeem_recovery_code(
        result,
        challenge_token,
        code,
        SOURCE,
        env.runtime.recovery_limiter,
        connect,
        env.runtime.recovery_digester,
        WIDE_POLICY,
        clock,
    )


def assert_redemption_refused_and_nothing_consumed(
    outcome, env, user_id, result, code, state_before, clock
):
    assert outcome.reason == mfa_recovery.REASON_REFUSED
    assert outcome.proof is None
    assert count_recovery_state(env, user_id) == state_before
    # The code was not used up: the same code redeems with a new challenge
    token = start_login_challenge(env, result, clock)
    again = redeem_with(env, result, token, code, env.auth, clock)
    assert again.reason == mfa_recovery.REASON_REDEEMED


def test_a_recovery_redemption_refuses_a_challenge_that_expired_during_the_connect(
    setting,
):
    # Proves: the time of the challenge consumption is read inside the
    # transaction, after the connect. The clock moves past the life of the MFA
    # login challenge while the connection is opened; the redemption is
    # refused, the challenge is not consumed, the recovery code is not used up
    # and no recovery proof is stored.
    # Status: DEFECT PROOF (F4). The old code used the time read before the
    # connect and redeems an expired challenge.
    env = setting.env
    user_id, result, codes, clock = prepare_recovery(setting)
    token = start_login_challenge(env, result, clock)
    connect = FaultyConnect(env.auth)
    connect.before_connect[1] = AdvanceClockAction(clock, PAST_CHALLENGE)
    state_before = count_recovery_state(env, user_id)

    outcome = redeem_with(env, result, token, codes[0], connect, clock)

    assert connect.connections == 1
    assert_redemption_refused_and_nothing_consumed(
        outcome, env, user_id, result, codes[0], state_before, clock
    )


def test_a_recovery_redemption_refuses_a_challenge_that_expired_before_the_retry(
    setting,
):
    # Proves: the time is read again for every attempt. The first attempt ends
    # in a certain rollback (40001); the clock moves past the life of the
    # challenge before the retry; the retry refuses and writes nothing.
    # Status: DEFECT PROOF (F4). The old code keeps the stale time through the
    # retry and redeems an expired challenge.
    env = setting.env
    user_id, result, codes, clock = prepare_recovery(setting)
    token = start_login_challenge(env, result, clock)
    connect = FaultyConnect(env.auth)
    connect.conflict_on.append(1)
    connect.before_connect[2] = AdvanceClockAction(clock, PAST_CHALLENGE)
    state_before = count_recovery_state(env, user_id)

    outcome = redeem_with(env, result, token, codes[0], connect, clock)

    assert connect.connections == 2
    assert_redemption_refused_and_nothing_consumed(
        outcome, env, user_id, result, codes[0], state_before, clock
    )


def test_the_expiry_of_a_recovery_proof_is_computed_from_the_time_read_inside_the_attempt(
    setting,
):
    # Proves: the recovery proof ends at the time of the attempt that committed
    # it plus the proof lifetime, not at a time that was read before the
    # connect. The clock moves 10 s while the connection is opened (the
    # challenge stays valid); the stored issue and expiry times and the
    # returned proof show the later time.
    # Status: DEFECT PROOF (F4). The old code used the time read before the
    # connect.
    env = setting.env
    user_id, result, codes, clock = prepare_recovery(setting)
    token = start_login_challenge(env, result, clock)
    started_at = clock.now
    connect = FaultyConnect(env.auth)
    connect.before_connect[1] = AdvanceClockAction(clock, timedelta(seconds=10))

    outcome = redeem_with(env, result, token, codes[0], connect, clock)

    assert outcome.reason == mfa_recovery.REASON_REDEEMED
    attempt_at = started_at + timedelta(seconds=10)
    env.cursor.execute(
        "SELECT issued_at, expires_at FROM mfa_challenges "
        "WHERE user_id = %s AND purpose = 'recovery-proof'",
        (user_id,),
    )
    issued_at, expires_at = env.cursor.fetchone()
    assert as_utc(issued_at) == attempt_at
    assert as_utc(expires_at) == attempt_at + RECOVERY_PROOF_LIFETIME
    assert as_utc(outcome.proof.expires_at) == attempt_at + RECOVERY_PROOF_LIFETIME


@pytest.mark.parametrize(
    "rollback_first",
    [
        pytest.param(False, id="first attempt"),
        pytest.param(True, id="after a certain rollback"),
    ],
)
def test_a_recovery_redemption_with_a_stable_clock_succeeds_once(setting, rollback_first):
    # Proves: positive control. With a stable clock a code is redeemed at the
    # first attempt (one connection) or, after a certain rollback (40001), at
    # the retry (two connections), with exactly one challenge consumption, one
    # code consumption and one proof. The proof ends at the clock plus the
    # proof lifetime. The same code is refused afterwards.
    # Status: REGRESSION GUARD.
    env = setting.env
    user_id, result, codes, clock = prepare_recovery(setting)
    token = start_login_challenge(env, result, clock)
    connect = FaultyConnect(env.auth)
    expected_connections = 1
    if rollback_first:
        connect.conflict_on.append(1)
        expected_connections = 2
    consumptions, code_consumptions, proofs = count_recovery_state(env, user_id)

    outcome = redeem_with(env, result, token, codes[0], connect, clock)

    assert connect.connections == expected_connections
    assert outcome.reason == mfa_recovery.REASON_REDEEMED
    assert as_utc(outcome.proof.expires_at) == clock.now + RECOVERY_PROOF_LIFETIME
    assert count_recovery_state(env, user_id) == (
        consumptions + 1,
        code_consumptions + 1,
        proofs + 1,
    )

    repeat_token = start_login_challenge(env, result, clock)
    repeated = redeem_with(env, result, repeat_token, codes[0], env.auth, clock)

    assert repeated.reason == mfa_recovery.REASON_REFUSED
    assert repeated.proof is None


# B4. consume_recovery_proof_once (F5)
#
# The consumption opens its connect factory only for the one transaction, so
# the transaction is connection number 1 (and number 2 after a certain
# rollback). The service judges the expiry and the age of the proof; both
# count from the same moment (the proof ends exactly its lifetime after it was
# issued), so one clock that passes the end of the life passes both.


def prepare_recovery_proof(setting):
    # A real recovery proof. Returns (user id, token, a private clock at the
    # time of the issue).
    env = setting.env
    account = setting.member
    codes, session_token = make_codes(env, env.clock, account.user_id, account.seed)
    redeemed = redeem(env, env.clock, account.user_id, codes[0])
    assert redeemed.reason == mfa_recovery.REASON_REDEEMED
    return account.user_id, redeemed.proof.token, FakeClock(env.clock.now)


def consume_with(env, proof_token, user_id, connect, clock):
    return mfa_recovery.consume_recovery_proof_once(
        proof_token, user_id, connect, WIDE_POLICY, clock
    )


def assert_proof_refused_and_unconsumed(consumed, env, user_id, proof_token, state_before):
    assert consumed is False
    assert count_recovery_state(env, user_id) == state_before
    # The proof was not used up: at a moment inside its life it is consumed
    inside_life = FakeClock(env.clock.now)
    assert consume_with(env, proof_token, user_id, env.auth, inside_life) is True


def test_a_recovery_proof_that_ended_during_the_connect_is_not_consumed(setting):
    # Proves: the expiry and the age of the proof are judged on a time read
    # inside the transaction, after the connect. The clock moves past the life
    # of the proof while the connection is opened; the call returns False and
    # the proof stays unconsumed (it still consumes at a moment inside its
    # life).
    # Status: DEFECT PROOF (F5). The old code used the time read before the
    # connect and consumes an ended proof.
    env = setting.env
    user_id, proof_token, clock = prepare_recovery_proof(setting)
    connect = FaultyConnect(env.auth)
    connect.before_connect[1] = AdvanceClockAction(clock, PAST_PROOF)
    state_before = count_recovery_state(env, user_id)

    consumed = consume_with(env, proof_token, user_id, connect, clock)

    assert connect.connections == 1
    assert_proof_refused_and_unconsumed(consumed, env, user_id, proof_token, state_before)


def test_a_recovery_proof_that_ended_before_the_retry_is_not_consumed(setting):
    # Proves: the time is read again for every attempt. The first attempt ends
    # in a certain rollback (40001); the clock moves past the life of the proof
    # before the retry; the retry returns False and the proof stays
    # unconsumed.
    # Status: DEFECT PROOF (F5). The old code keeps the stale time through the
    # retry and consumes an ended proof.
    env = setting.env
    user_id, proof_token, clock = prepare_recovery_proof(setting)
    connect = FaultyConnect(env.auth)
    connect.conflict_on.append(1)
    connect.before_connect[2] = AdvanceClockAction(clock, PAST_PROOF)
    state_before = count_recovery_state(env, user_id)

    consumed = consume_with(env, proof_token, user_id, connect, clock)

    assert connect.connections == 2
    assert_proof_refused_and_unconsumed(consumed, env, user_id, proof_token, state_before)


@pytest.mark.parametrize(
    "rollback_first",
    [
        pytest.param(False, id="first attempt"),
        pytest.param(True, id="after a certain rollback"),
    ],
)
def test_a_recovery_proof_with_a_stable_clock_is_consumed_once(setting, rollback_first):
    # Proves: positive control. With a stable clock the proof is consumed at
    # the first attempt (one connection) or, after a certain rollback (40001),
    # at the retry (two connections), with exactly one consumption marker. A
    # second call returns False and writes nothing.
    # Status: REGRESSION GUARD.
    env = setting.env
    user_id, proof_token, clock = prepare_recovery_proof(setting)
    connect = FaultyConnect(env.auth)
    expected_connections = 1
    if rollback_first:
        connect.conflict_on.append(1)
        expected_connections = 2
    consumptions, code_consumptions, proofs = count_recovery_state(env, user_id)

    first = consume_with(env, proof_token, user_id, connect, clock)

    assert connect.connections == expected_connections
    assert first is True
    assert count_recovery_state(env, user_id) == (
        consumptions + 1,
        code_consumptions,
        proofs,
    )

    second_connect = FaultyConnect(env.auth)
    second = consume_with(env, proof_token, user_id, second_connect, clock)

    assert second is False
    assert second_connect.connections == 1
    assert count_recovery_state(env, user_id) == (
        consumptions + 1,
        code_consumptions,
        proofs,
    )


# C. STEP-UP PROPERTIES THAT NO OTHER TEST COVERED
#
# Already covered elsewhere (see the report): the exact boundary on
# clock_timestamp(), a proof that expires while the consumer waits for the
# account fence, single use under parallel consumption, a wrong user, session
# or purpose, an unknown commit. The gaps are below.


@pytest.mark.parametrize(
    "ending",
    [
        pytest.param("logout-all from another device", id="logout-all"),
        pytest.param("generation advanced by the owner", id="generation"),
    ],
)
def test_a_proof_is_not_consumed_after_its_session_was_ended_by_a_logout_all_or_a_generation_change(
    setting, ending
):
    # Proves: a proof that was issued to a session cannot be consumed after the
    # session ended through a logout-all (markers and a new generation) or a
    # new generation alone (a stale session). The password change is refused,
    # the proof is not consumed, and the password is unchanged.
    # Status: REGRESSION GUARD (the repository level is covered by
    # test_a_proof_is_refused_and_writes_nothing; this is the HTTP level).
    env = setting.env
    cursor = env.cursor
    account = setting.member
    user_id = account.user_id
    browser = sign_in(env, account)
    other_device = sign_in(env, account)
    obtain_step_up_cookie(env, browser, account, "password-change")
    version_before = get_credential_version(cursor, user_id)
    if ending == "logout-all from another device":
        assert other_device.post(LOGOUT_ALL_PATH).status_code == 204
    else:
        current = get_generation(cursor, user_id)
        assert advance_auth_generation(cursor, user_id, current) == current + 1
    before = database_snapshot(cursor)

    response = browser.post(PASSWORD_PATH, {"new_password": NEW_PASSWORD})

    assert response.status_code in (401, 403)
    assert env.count("step_up_proof_consumptions") == 0
    assert get_credential_version(cursor, user_id) == version_before
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert Browser().login(account.email, account.password).status_code == 200


class AdvanceAfterStatementCursor:
    # Delegates to a real cursor. After a statement whose text holds the
    # fragment, an action runs (it moves the monotonic clock of a budget).
    def __init__(self, cursor, fragment, action):
        self._cursor = cursor
        self._fragment = fragment
        self._action = action

    def __enter__(self):
        return self

    def __exit__(self, error_type, error, traceback):
        return self._cursor.__exit__(error_type, error, traceback)

    def execute(self, query, params=None, **keywords):
        result = self._cursor.execute(query, params, **keywords)
        if self._fragment in str(query):
            self._action()
        return result

    def __getattr__(self, name):
        return getattr(self._cursor, name)


class FaultyAdvanceAfterStatementConnection:
    def __init__(self, connection, fragment, action):
        self._connection = connection
        self._fragment = fragment
        self._action = action

    def cursor(self, *arguments, **keywords):
        return AdvanceAfterStatementCursor(
            self._connection.cursor(*arguments, **keywords), self._fragment, self._action
        )

    def __getattr__(self, name):
        return getattr(self._connection, name)


class FaultyAdvanceAfterStatementConnect:
    def __init__(self, connect, fragment, action):
        self.connect = connect
        self.fragment = fragment
        self.action = action

    def __call__(self):
        return FaultyAdvanceAfterStatementConnection(
            self.connect(), self.fragment, self.action
        )


def test_a_budget_that_ends_before_the_commit_of_a_password_change_leaves_the_proof_unconsumed(
    setting,
):
    # Proves: the password change writes the fences, consumes the proof,
    # changes the credential, appends the generation and revokes the sessions
    # in one transaction. When the operation budget is used up after the last
    # statement and before the COMMIT, no commit is sent: the proof is not
    # consumed, the credential and the generation are unchanged, no marker
    # exists, and the same proof still works with a budget that lasts.
    # Status: REGRESSION GUARD.
    env = setting.env
    cursor = env.cursor
    account = setting.member
    user_id = account.user_id
    browser = sign_in(env, account)
    proof = obtain_step_up_cookie(env, browser, account, "password-change")
    context = establish_context(env, browser.session_token)
    version_before = get_credential_version(cursor, user_id)
    generation_before = get_generation(cursor, user_id)
    monotonic = FakeMonotonic()
    connect = FaultyAdvanceAfterStatementConnect(
        env.connect_credential,
        "INSERT INTO session_revocations",
        AdvanceMonotonicAction(monotonic, 25),
    )
    policy = env.runtime.session_policy
    before = database_snapshot(cursor)

    with pytest.raises(SessionUnavailableError) as raised:
        run_under_budget(
            new_budget(20, monotonic),
            password_change.change_password,
            context,
            proof,
            NEW_PASSWORD,
            connect,
            DEFAULT_BLOCKLIST,
            policy,
            env.clock,
        )

    assert raised.value.code == session_service.UNAVAILABLE_BUDGET
    assert env.count("step_up_proof_consumptions") == 0
    assert get_credential_version(cursor, user_id) == version_before
    assert get_generation(cursor, user_id) == generation_before
    assert count_markers(cursor) == 0
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert step_up.validate_step_up(
        context, proof, "password-change", env.connect_credential, policy
    ) is True

    outcome = password_change.change_password(
        context,
        proof,
        NEW_PASSWORD,
        env.connect_credential,
        DEFAULT_BLOCKLIST,
        policy,
        env.clock,
    )

    assert outcome.reason == password_change.REASON_CHANGED
    assert env.count("step_up_proof_consumptions") == 1
    assert get_credential_version(cursor, user_id) == version_before + 1
