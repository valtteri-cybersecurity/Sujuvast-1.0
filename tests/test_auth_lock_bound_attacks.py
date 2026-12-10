"""Independent attack tests of the bounded lock waits of the auth write
transactions (SEC-V1-04D-R4B, defects D1-D15).

Written by a test engineer who did not write the implementation. Threat model:
a holder of a lock (a transaction that stays open on an account fence, a
membership fence, a marker or unique key row, or a foreign key parent row)
makes every request that needs the same lock wait without a limit. R4B puts
set_local_lock_timeout(cursor, <bound>) as the FIRST statement of the retried
`work` function of every user-facing auth write transaction (bound 5 seconds,
CLEANUP_LOCK_TIMEOUT_MS and MFA_PURGE_LOCK_TIMEOUT_MS for the two cleanup
rounds). A wait that is longer than the bound ends with SQLSTATE 55P03, the
transaction is rolled back and the answer is the generic temporary failure
(SessionUnavailableError with the code "database", 503 over HTTP), never
retried. A deadlock (40P01) and a serialization failure (40001) stay retried.

The sites (each one has its own scenario class below):

  D1 password change, D2 password reset completion, D13 password reset
  request, D3 authenticator revocation, D14 start of an enrollment, D4
  confirmation of an enrollment, D8 login completion (session issue), D5
  revoke_session, D6 revoke_all_sessions, D9 step-up issue, D10 start of a
  challenge, D11 redemption of a recovery code, D12 consumption of a
  recovery proof; D7 the lifecycle cleanup round and D15 the MFA purge round
  (their own tests at the end).

What the tests show, per site:

- 1-5. A holder keeps the lock. The request is SEEN waiting (the activity view
  of this database and pg_blocking_pids), ends with the generic failure after
  the (shortened) bound, the database is unchanged, nothing was consumed, only
  ONE write attempt was made, the waiting backend is gone and holds no lock,
  and the same input succeeds once the holder lets go.
- 6. The bound is the first statement of every write attempt, with the exact
  value, and it is set again on every attempt of a forced 40001 or 40P01.
- 8. A holder that lets go inside the bound gives a normal success.
- 10. A commit with an unknown result is still reported as unknown and is
  never retried.

And once: the bound lives only inside its transaction (commit, rollback and
after a 55P03); a request whose evidence expires during a wait SHORTER than
the bound is refused and consumes nothing; the logout and the logout-all
requests under a held fence give a bounded 503 (the cookie of the logout is
removed, the session stays valid on the server); a real deadlock is still a
40P01 that is retried and never a 55P03; a static tripwire over the sources
checks that every writing `work` function starts with the bound.

Determinism: no sleep decides an order. A test waits until the database itself
reports the waiting session, a barrier starts concurrent runs, and every wait
has a time limit that fails the test. The tests use a shortened bound
(monkeypatch of the constant of the service module, which binds it at import)
so that no test waits 5 seconds per site. Holders are rolled back, threads and
connections are closed in finally blocks. Roles and databases are random
(xdist-safe) and every query of the activity and lock views is scoped to the
own database or the own backends. All data is synthetic.
"""

import ast
import io
import time
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path
from secrets import token_bytes

import psycopg
import pytest

from carelog.api.session_transport import SESSION_COOKIE_NAME
from carelog.database.repositories.insert_session import insert_session
from carelog.database.repositories.set_local_lock_timeout import set_local_lock_timeout
from carelog.security import lifecycle_maintenance
from carelog.security import mfa_enrollment
from carelog.security import mfa_recovery
from carelog.security import mfa_service
from carelog.security import password_change
from carelog.security import password_reset
from carelog.security import security_context
from carelog.security import session_service
from carelog.security import step_up
from carelog.security.lifecycle_maintenance import run_lifecycle_cleanup
from carelog.security.password_policy import DEFAULT_BLOCKLIST
from carelog.security.session_service import SessionUnavailableError
from carelog.security.totp import get_time_step
from tests.api.auth_http_support import LOGOUT_ALL_PATH
from tests.api.auth_http_support import LOGOUT_PATH
from tests.api.auth_http_support import SESSION_PATH
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import get_set_cookies
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import runtime_roles
from tests.api.test_lifecycle_api import NEW_PASSWORD
from tests.api.test_lifecycle_api import setting
from tests.api.test_lifecycle_api import sign_in
from tests.lifecycle_attack_support import CommitThenFailFactory
from tests.lifecycle_attack_support import CountingFactory
from tests.lifecycle_attack_support import PostAction
from tests.lifecycle_attack_support import RowLockHolder
from tests.lifecycle_attack_support import changed_tables
from tests.lifecycle_attack_support import database_snapshot
from tests.lifecycle_attack_support import definer_lab
from tests.lifecycle_attack_support import hold_account_fence
from tests.lifecycle_attack_support import join_workers
from tests.lifecycle_attack_support import run_threads
from tests.lifecycle_attack_support import start_worker
from tests.postgres_helpers import insert_active_identity
from tests.postgres_helpers import insert_invitation
from tests.test_account_lifecycle_repositories import FUTURE
from tests.test_account_lifecycle_repositories import expire_session
from tests.test_account_lifecycle_repositories import new_organization
from tests.test_account_lifecycle_repositories import rows
from tests.test_account_lifecycle_repositories import scalar
from tests.test_auth_fresh_clock_attacks import BOUNDED_WAIT_MARGINS
from tests.test_auth_fresh_clock_attacks import AccountFenceHolder
from tests.test_auth_fresh_clock_attacks import CapturedCall
from tests.test_auth_fresh_clock_attacks import ExpirySetter
from tests.test_auth_fresh_clock_attacks import HolderEnvironment
from tests.test_auth_fresh_clock_attacks import MembershipFenceHolder
from tests.test_auth_fresh_clock_attacks import TotpStepHolder
from tests.test_auth_fresh_clock_attacks import credential_of
from tests.test_auth_fresh_clock_attacks import issue_proof
from tests.test_auth_fresh_clock_attacks import password_reset_action
from tests.test_auth_fresh_clock_attacks import prepare_lab
from tests.test_auth_fresh_clock_attacks import prepared_reset
from tests.test_auth_fresh_clock_attacks import run_service_wait
from tests.test_auth_fresh_clock_attacks import signed_in_world
from tests.test_lifecycle_maintenance import ENVIRONMENT
from tests.test_lifecycle_maintenance import make_connect
from tests.test_lifecycle_maintenance import make_old_invitation
from tests.test_mfa_flow import SCOPE_ID
from tests.test_mfa_flow import SOURCE
from tests.test_mfa_flow import clock
from tests.test_mfa_flow import code_at
from tests.test_mfa_flow import env
from tests.test_mfa_flow import login_with_session
from tests.test_mfa_flow import make_codes
from tests.test_mfa_flow import no_sleep
from tests.test_mfa_flow import prepared_user
from tests.test_mfa_flow import redeem
from tests.test_mfa_flow import seed_bytes
from tests.test_session_service import WIDE_POLICY
from tests.test_session_service import result_for

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, clock, definer_lab, env, http_env, runtime_roles, setting)

# The bound of a blocked test. The request is seen waiting and then ends by the
# server after this time. It is far below the 5 seconds of production, and the
# polling of the wait helpers is much faster than it.
BOUND_MS = 1500

# A bound that no test reaches (the holder lets go long before)
LONG_BOUND_MS = 20000

# The production value of every bound of R4B
PRODUCTION_BOUND_MS = 5000

# The text of the statement that every write attempt must start with
TIMEOUT_STATEMENT_TEXT = "set_config('lock_timeout'"

# The statement that arms the statement timeout of the time budget
# (SEC-V1-04D-R4B, H2). The runner sends it before the lock bound (and the
# repository sends it again when the arming is older than 250 ms), so it is
# left out when the statements of a service are judged: it cannot wait for a
# lock, and the lock bound still comes before every statement that can.
ARM_STATEMENT_TEXT = "set_config('statement_timeout'"

# The longest time that a test waits for the database
WAIT_SECONDS = 30

LOCK_NOT_AVAILABLE = "55P03"
SERIALIZATION_FAILURE = "40001"
DEADLOCK_DETECTED = "40P01"

LOGIN_STEP_SECONDS = 30


# HELPERS FOR WAITING AND OBSERVING


def wait_for_waiters(cursor, holder_pid, timeout_seconds=WAIT_SECONDS):
    # Waits until a session of THIS database waits for a lock that the holder
    # keeps. Returns the backend ids of the waiting sessions. A time limit
    # fails the test.
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        cursor.execute(
            "SELECT pid FROM pg_stat_activity "
            "WHERE datname = current_database() AND wait_event_type = 'Lock' "
            "AND %s = ANY(pg_blocking_pids(pid))",
            (holder_pid,),
        )
        pids = []
        for row in cursor.fetchall():
            pids.append(row[0])
        if len(pids) > 0:
            return pids
        time.sleep(0.01)
    pytest.fail("The request did not wait for the holder")


def assert_backends_gone(cursor, pids, timeout_seconds=WAIT_SECONDS):
    # The waiting backends of a request that ended must disappear (its
    # connection is closed) and must hold no lock. The close is asynchronous on
    # the server, so the disappearance is polled with a time limit.
    deadline = time.monotonic() + timeout_seconds
    remaining = len(pids)
    while time.monotonic() < deadline:
        cursor.execute(
            "SELECT COUNT(*) FROM pg_stat_activity "
            "WHERE datname = current_database() AND pid = ANY(%s)",
            (pids,),
        )
        remaining = cursor.fetchone()[0]
        if remaining == 0:
            break
        time.sleep(0.01)
    assert remaining == 0

    cursor.execute("SELECT COUNT(*) FROM pg_locks WHERE pid = ANY(%s)", (pids,))
    assert cursor.fetchone()[0] == 0


def show_lock_timeout(cursor):
    cursor.execute("SELECT current_setting('lock_timeout')")
    return cursor.fetchone()[0]


class ServiceCall:
    # A call for a thread. A database failure of the service is returned as a
    # value: ("unavailable", code). A result is ("ok", result).
    def __init__(self, function, *arguments, **keywords):
        self.function = function
        self.arguments = arguments
        self.keywords = keywords

    def __call__(self):
        try:
            value = self.function(*self.arguments, **self.keywords)
        except SessionUnavailableError as error:
            return ("unavailable", error.code)
        return ("ok", value)


class HolderStatement:
    # One more statement on the connection of a holder, for a thread. A
    # deadlock victim is returned as "deadlock".
    def __init__(self, holder, statement, values):
        self.holder = holder
        self.statement = statement
        self.values = values

    def __call__(self):
        try:
            self.holder.connection.execute(self.statement, self.values)
        except psycopg.errors.DeadlockDetected:
            return "deadlock"
        return "done"


# A TRACE OF THE STATEMENTS OF A SERVICE


class Trace:
    # The statements of one connection, as (text, parameters), and the SQLSTATE
    # of every statement that failed
    def __init__(self):
        self.statements = []
        self.errors = []

    def work_statements(self):
        # The statements without the arming of the statement timeout
        found = []
        for item in self.statements:
            if ARM_STATEMENT_TEXT in item[0]:
                continue
            found.append(item)
        return found

    def first_is_timeout(self):
        found = self.work_statements()
        if len(found) == 0:
            return False
        return TIMEOUT_STATEMENT_TEXT in found[0][0]

    def bound_parameters(self):
        return self.work_statements()[0][1]

    def writes(self):
        for text, parameters in self.statements:
            upper = text.upper()
            if "INSERT INTO" in upper:
                return True
            if "UPDATE " in upper:
                return True
            if "DELETE FROM" in upper:
                return True
        return False


class TracingCursor:
    # A cursor of a real connection that records every statement. It can make
    # a write attempt fail with a retryable error right after its first
    # statement (the bound), and it can end the connection after a DELETE.
    def __init__(self, cursor, connection, trace, factory):
        self.cursor = cursor
        self.connection = connection
        self.trace = trace
        self.factory = factory

    def execute(self, query, params=None, **keywords):
        text = str(query)
        self.trace.statements.append((text, params))
        self.factory.fail_if_forced(self.trace)
        try:
            result = self.cursor.execute(query, params, **keywords)
        except psycopg.Error as error:
            self.trace.errors.append(error.sqlstate)
            raise
        self.factory.interrupt_if_forced(self.trace, self.connection, text)
        return result

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.cursor.close()
        return False

    def __getattr__(self, name):
        return getattr(self.cursor, name)


class TracingConnection:
    def __init__(self, connection, trace, factory):
        self.connection = connection
        self.trace = trace
        self.factory = factory

    def cursor(self, *arguments, **keywords):
        return TracingCursor(
            self.connection.cursor(*arguments, **keywords),
            self.connection,
            self.trace,
            self.factory,
        )

    def __getattr__(self, name):
        return getattr(self.connection, name)


class TracingFactory:
    # A connection factory of one role. counting is a CountingFactory under it
    # (the number of connections that were opened).
    def __init__(self, counting):
        self.counting = counting
        self.traces = []
        self.forced_error = None
        self.forced_left = 0
        self.interrupt_after_delete = False

    def __call__(self):
        connection = self.counting()
        trace = Trace()
        self.traces.append(trace)
        return TracingConnection(connection, trace, self)

    def force(self, sqlstate, count):
        # The next `count` write attempts fail with this retryable error on
        # their second statement (the first one is the bound)
        if sqlstate == SERIALIZATION_FAILURE:
            self.forced_error = psycopg.errors.SerializationFailure
        else:
            self.forced_error = psycopg.errors.DeadlockDetected
        self.forced_left = count

    def fail_if_forced(self, trace):
        if self.forced_left <= 0:
            return
        if not trace.first_is_timeout():
            return
        if len(trace.work_statements()) != 2:
            return
        # The arming of the statement timeout is no statement of the work
        if ARM_STATEMENT_TEXT in trace.statements[len(trace.statements) - 1][0]:
            return
        self.forced_left = self.forced_left - 1
        error = self.forced_error("synthetic failure")
        trace.errors.append(error.sqlstate)
        raise error

    def interrupt_if_forced(self, trace, connection, text):
        if not self.interrupt_after_delete:
            return
        if not trace.first_is_timeout():
            return
        if not text.strip().upper().startswith("DELETE"):
            return
        # One interruption only: the connection ends before the commit
        self.interrupt_after_delete = False
        connection.close()
        raise psycopg.OperationalError("synthetic interruption")

    def write_attempts(self):
        count = 0
        for trace in self.traces:
            if trace.first_is_timeout():
                count = count + 1
        return count


def trace_wrap(connect):
    return TracingFactory(CountingFactory(connect))


def commit_fail_wrap(connect):
    return CommitThenFailFactory(connect)


# THE SCENARIOS OF THE SITES D1-D6 AND D8-D14


def new_session(site_env, account):
    # A full login: a real session of the account. Returns its token.
    browser = sign_in(site_env, account)
    return browser.session_token


def first_authenticator_of(cursor, user_id):
    return scalar(
        cursor,
        "SELECT id FROM mfa_authenticators WHERE user_id = %s ORDER BY id DESC LIMIT 1",
        (user_id,),
    )


def hold_user_row(site_env, user_id):
    # The parent row of the foreign keys of the user: an insert that refers to
    # the user waits for this lock (the key share lock of the check)
    return RowLockHolder(
        site_env,
        "SELECT id FROM users WHERE id = %s FOR UPDATE",
        (user_id,),
    )


def hold_challenge_marker(site_env, user_id, purpose):
    # An uncommitted consumption of every open challenge of the user with this
    # purpose: the consumption of a challenge waits for it (the unique marker)
    # (the challenges that are used up already have a marker of their own)
    return RowLockHolder(
        site_env,
        "INSERT INTO mfa_challenge_consumptions (challenge_id) "
        "SELECT c.id FROM mfa_challenges AS c "
        "WHERE c.user_id = %s AND c.purpose = %s "
        "AND NOT EXISTS ("
        "SELECT 1 FROM mfa_challenge_consumptions AS k WHERE k.challenge_id = c.id)",
        (user_id, purpose),
    )


def is_ok_with(outcome, attribute, expected):
    if outcome[0] != "ok":
        return False
    return getattr(outcome[1], attribute) == expected


class SiteScenario:
    # One site: the real service with real data, a connection factory around
    # the role of its write transaction (wrap), the lock that makes it wait,
    # the answer of a normal run and the check that nothing was used up.
    label = ""
    exact_connections = None
    # The write transactions of a normal run. The two revocation sites decide
    # first and drain second (SEC-V1-04D-R4B, H1), so they write twice.
    write_phases = 1
    # The tables that a refused run (a held lock in its last transaction)
    # changed. The decision of a revocation is committed before its drain
    # waits, so it stays (H1); every other site changes nothing.
    changed_after_refusal = ()

    def __init__(self, setting_value, wrap):
        self.setting = setting_value
        self.env = setting_value.env
        self.account = setting_value.member
        self.user_id = setting_value.member.user_id
        self.cursor = setting_value.env.cursor
        self.runtime = setting_value.env.runtime
        self.policy = setting_value.env.runtime.session_policy
        self.wrap = wrap
        self.factory = None
        self.call = None
        self.bounds = []

    def set_bound(self, monkeypatch, milliseconds):
        for module, name in self.bounds:
            monkeypatch.setattr(module, name, milliseconds)

    def expected_bound_ms(self):
        module, name = self.bounds[0]
        return getattr(module, name)

    def hold(self):
        raise AssertionError("not implemented")

    def is_normal(self, outcome):
        raise AssertionError("not implemented")

    def check_untouched(self):
        raise AssertionError("not implemented")

    def is_repeat_normal(self, outcome):
        # The normal answer of the same call after a refused run
        return self.is_normal(outcome)

    def check_after_refusal(self):
        # The state after a run that was refused by a held lock in its last
        # transaction
        self.check_untouched()


class PasswordChangeSite(SiteScenario):
    # D1: the account fence
    label = "D1_password_change"

    def __init__(self, setting_value, wrap):
        super().__init__(setting_value, wrap)
        runtime = self.runtime
        token = new_session(self.env, self.account)
        outcome = security_context.establish_security_context(
            token, self.env.auth, self.policy, self.env.clock
        )
        context = outcome.context
        assert context is not None
        self.env.clock.advance(timedelta(seconds=LOGIN_STEP_SECONDS))
        code = code_at(self.account.seed, self.env.clock)
        issued = step_up.issue_step_up_proof(
            context,
            "password-change",
            self.account.password,
            code,
            SOURCE,
            runtime.reauthentication_limiter,
            runtime.mfa_limiter,
            self.env.auth,
            runtime.mfa_connect,
            runtime.key_provider,
            runtime.scope_id,
            self.policy,
            clock=runtime.clock,
        )
        assert issued.proof is not None
        self.bounds = [(password_change, "FENCE_LOCK_TIMEOUT_MS")]
        self.factory = wrap(runtime.credential_connect)
        self.call = ServiceCall(
            password_change.change_password,
            context,
            issued.proof.token,
            NEW_PASSWORD,
            self.factory,
            DEFAULT_BLOCKLIST,
            self.policy,
            self.env.clock,
        )
        self.version = scalar(
            self.cursor,
            "SELECT version FROM password_credentials WHERE user_id = %s",
            (self.user_id,),
        )

    def hold(self):
        return hold_account_fence(self.env, self.user_id)

    def is_normal(self, outcome):
        return is_ok_with(outcome, "reason", password_change.REASON_CHANGED)

    def check_untouched(self):
        assert scalar(self.cursor, "SELECT COUNT(*) FROM step_up_proof_consumptions") == 0
        assert scalar(
            self.cursor,
            "SELECT version FROM password_credentials WHERE user_id = %s",
            (self.user_id,),
        ) == self.version
        assert scalar(self.cursor, "SELECT COUNT(*) FROM session_revocations") == 0


class PasswordResetSite(SiteScenario):
    # D2: the account fence
    label = "D2_password_reset_complete"

    def __init__(self, setting_value, wrap):
        super().__init__(setting_value, wrap)
        runtime = self.runtime
        token, reset_id, code = prepared_reset(setting_value)
        self.bounds = [(password_reset, "FENCE_LOCK_TIMEOUT_MS")]
        self.factory = wrap(runtime.recovery_connect)
        self.call = ServiceCall(
            password_reset.complete_password_reset,
            token,
            NEW_PASSWORD,
            code,
            None,
            SOURCE,
            runtime.lifecycle_token_limiter,
            runtime.mfa_limiter,
            runtime.recovery_limiter,
            self.factory,
            runtime.mfa_connect,
            runtime.key_provider,
            runtime.scope_id,
            runtime.recovery_digester,
            DEFAULT_BLOCKLIST,
            self.policy,
            clock=runtime.clock,
        )
        self.credential = credential_of(self.cursor, self.user_id)

    def hold(self):
        return hold_account_fence(self.env, self.user_id)

    def is_normal(self, outcome):
        return is_ok_with(outcome, "reason", password_reset.REASON_RESET)

    def check_untouched(self):
        assert self.env.count("password_reset_consumptions") == 0
        assert credential_of(self.cursor, self.user_id) == self.credential
        assert scalar(self.cursor, "SELECT COUNT(*) FROM session_revocations") == 0


class ResetRequestSite(SiteScenario):
    # D13: the parent row of the foreign keys (the user)
    label = "D13_password_reset_request"
    exact_connections = 1

    def __init__(self, setting_value, wrap):
        super().__init__(setting_value, wrap)
        runtime = self.runtime
        self.bounds = [(password_reset, "FENCE_LOCK_TIMEOUT_MS")]
        self.factory = wrap(runtime.recovery_connect)
        self.call = ServiceCall(
            password_reset.request_password_reset,
            self.account.email,
            SOURCE,
            runtime.password_reset_limiter,
            runtime.directory_connect,
            self.factory,
            self.policy,
            clock=runtime.clock,
            sleep=no_sleep,
        )
        self.resets = scalar(
            self.cursor,
            "SELECT COUNT(*) FROM password_resets WHERE user_id = %s",
            (self.user_id,),
        )

    def hold(self):
        return hold_user_row(self.env, self.user_id)

    def is_normal(self, outcome):
        return is_ok_with(outcome, "issued", True)

    def check_untouched(self):
        assert scalar(
            self.cursor,
            "SELECT COUNT(*) FROM password_resets WHERE user_id = %s",
            (self.user_id,),
        ) == self.resets


class RevokeAuthenticatorSite(SiteScenario):
    # D3: the account fence. The only active authenticator is never revoked
    # (design G9), so the normal decision of this call is the refusal. The
    # test shows that the same input reaches that normal decision once the
    # fence is free.
    label = "D3_revoke_authenticator"
    exact_connections = 1

    def __init__(self, setting_value, wrap):
        super().__init__(setting_value, wrap)
        token = new_session(self.env, self.account)
        authenticator_id = first_authenticator_of(self.cursor, self.user_id)
        self.bounds = [(mfa_enrollment, "FENCE_LOCK_TIMEOUT_MS")]
        self.factory = wrap(self.env.state)
        self.call = ServiceCall(
            mfa_enrollment.revoke_authenticator,
            token,
            authenticator_id,
            self.env.auth,
            self.factory,
            self.policy,
            self.env.clock,
        )

    def hold(self):
        return hold_account_fence(self.env, self.user_id)

    def is_normal(self, outcome):
        return is_ok_with(outcome, "reason", mfa_enrollment.REASON_REFUSED)

    def check_untouched(self):
        assert scalar(self.cursor, "SELECT COUNT(*) FROM mfa_authenticator_revocations") == 0


class BeginEnrollmentSite(SiteScenario):
    # D14: the parent row of the foreign keys (the user)
    label = "D14_begin_enrollment"
    exact_connections = 1

    def __init__(self, setting_value, wrap):
        super().__init__(setting_value, wrap)
        token = new_session(self.env, self.account)
        self.bounds = [(mfa_enrollment, "FENCE_LOCK_TIMEOUT_MS")]
        self.factory = wrap(self.env.mfa)
        self.call = ServiceCall(
            mfa_enrollment.begin_enrollment_with_session,
            token,
            self.env.auth,
            self.factory,
            self.env.provider,
            SCOPE_ID,
            self.policy,
            self.env.clock,
        )
        self.authenticators = scalar(
            self.cursor,
            "SELECT COUNT(*) FROM mfa_authenticators WHERE user_id = %s",
            (self.user_id,),
        )

    def hold(self):
        return hold_user_row(self.env, self.user_id)

    def is_normal(self, outcome):
        return is_ok_with(outcome, "reason", mfa_enrollment.REASON_STARTED)

    def check_untouched(self):
        assert scalar(
            self.cursor,
            "SELECT COUNT(*) FROM mfa_authenticators WHERE user_id = %s",
            (self.user_id,),
        ) == self.authenticators


class ConfirmEnrollmentSite(SiteScenario):
    # D4: the account fence
    label = "D4_confirm_enrollment"
    exact_connections = 1

    def __init__(self, setting_value, wrap):
        super().__init__(setting_value, wrap)
        token = new_session(self.env, self.account)
        started = mfa_enrollment.begin_enrollment_with_session(
            token,
            self.env.auth,
            self.env.mfa,
            self.env.provider,
            SCOPE_ID,
            self.policy,
            self.env.clock,
        )
        assert started.reason == mfa_enrollment.REASON_STARTED
        new_seed = seed_bytes(started.pending)
        self.env.clock.advance(timedelta(seconds=LOGIN_STEP_SECONDS))
        code = code_at(new_seed, self.env.clock)
        self.bounds = [(mfa_enrollment, "FENCE_LOCK_TIMEOUT_MS")]
        self.factory = wrap(self.env.state)
        self.call = ServiceCall(
            mfa_enrollment.confirm_enrollment,
            token,
            started.pending.authenticator_id,
            code,
            SOURCE,
            self.runtime.mfa_limiter,
            self.env.auth,
            self.factory,
            self.env.mfa,
            self.env.provider,
            SCOPE_ID,
            self.policy,
            self.env.clock,
        )
        self.activations = scalar(
            self.cursor,
            "SELECT COUNT(*) FROM mfa_authenticator_activations WHERE user_id = %s",
            (self.user_id,),
        )
        self.steps = scalar(self.cursor, "SELECT COUNT(*) FROM mfa_totp_steps")

    def hold(self):
        return hold_account_fence(self.env, self.user_id)

    def is_normal(self, outcome):
        return is_ok_with(outcome, "reason", mfa_enrollment.REASON_ACTIVATED)

    def check_untouched(self):
        assert scalar(
            self.cursor,
            "SELECT COUNT(*) FROM mfa_authenticator_activations WHERE user_id = %s",
            (self.user_id,),
        ) == self.activations
        assert scalar(self.cursor, "SELECT COUNT(*) FROM mfa_totp_steps") == self.steps


class IssueSessionSite(SiteScenario):
    # D8: the marker of the challenge (a login completion consumes it first)
    label = "D8_issue_session"
    exact_connections = 1

    def __init__(self, setting_value, wrap):
        super().__init__(setting_value, wrap)
        result = result_for(self.cursor, self.user_id)
        started = mfa_service.start_mfa_challenge(
            result, self.env.auth, self.policy, self.env.clock
        )
        assert started.challenge is not None
        self.env.clock.advance(timedelta(seconds=LOGIN_STEP_SECONDS))
        code = code_at(self.account.seed, self.env.clock)
        self.bounds = [(session_service, "FENCE_LOCK_TIMEOUT_MS")]
        self.factory = wrap(self.env.auth)
        self.call = ServiceCall(
            mfa_service.complete_mfa_login,
            result,
            started.challenge.token,
            code,
            SOURCE,
            self.runtime.mfa_limiter,
            self.env.mfa,
            self.factory,
            self.env.provider,
            SCOPE_ID,
            self.policy,
            self.env.clock,
        )
        self.consumptions = scalar(
            self.cursor, "SELECT COUNT(*) FROM mfa_challenge_consumptions"
        )
        self.sessions = scalar(
            self.cursor,
            "SELECT COUNT(*) FROM sessions WHERE user_id = %s",
            (self.user_id,),
        )
        self.steps = scalar(self.cursor, "SELECT COUNT(*) FROM mfa_totp_steps")

    def hold(self):
        return hold_challenge_marker(self.env, self.user_id, "mfa-login")

    def is_normal(self, outcome):
        return is_ok_with(outcome, "reason", session_service.REASON_ISSUED)

    def check_untouched(self):
        assert scalar(
            self.cursor, "SELECT COUNT(*) FROM mfa_challenge_consumptions"
        ) == self.consumptions
        assert scalar(
            self.cursor,
            "SELECT COUNT(*) FROM sessions WHERE user_id = %s",
            (self.user_id,),
        ) == self.sessions
        assert scalar(self.cursor, "SELECT COUNT(*) FROM mfa_totp_steps") == self.steps


class RevokeSessionSite(SiteScenario):
    # D5: the account fence (the drain, phase 2; the decision, phase 1, takes
    # no fence)
    label = "D5_revoke_session"
    exact_connections = 2
    write_phases = 2
    changed_after_refusal = ("session_revocations",)

    def __init__(self, setting_value, wrap):
        super().__init__(setting_value, wrap)
        token = new_session(self.env, self.account)
        self.fence = self.fence_now()
        self.bounds = [(session_service, "FENCE_LOCK_TIMEOUT_MS")]
        self.factory = wrap(self.env.auth)
        self.call = ServiceCall(
            session_service.revoke_session, token, self.factory, self.policy
        )

    def hold(self):
        return hold_account_fence(self.env, self.user_id)

    def is_normal(self, outcome):
        return outcome == ("ok", True)

    def is_repeat_normal(self, outcome):
        # The marker exists already: the repetition revokes nothing new
        return outcome == ("ok", False)

    def check_untouched(self):
        assert scalar(self.cursor, "SELECT COUNT(*) FROM session_revocations") == 0

    def check_after_refusal(self):
        # The decision stayed: the session is revoked. The drain was refused,
        # so no fence moved.
        assert scalar(self.cursor, "SELECT COUNT(*) FROM session_revocations") == 1
        assert self.fence_now() == self.fence

    def fence_now(self):
        return scalar(
            self.cursor,
            "SELECT fence_version FROM account_fences WHERE user_id = %s",
            (self.user_id,),
        )


class RevokeAllSessionsSite(SiteScenario):
    # D6: the account fence (the drain, phase 2; the decision, phase 1, takes
    # no fence)
    label = "D6_revoke_all_sessions"
    exact_connections = 2
    write_phases = 2
    changed_after_refusal = ("session_revocations",)

    def __init__(self, setting_value, wrap):
        super().__init__(setting_value, wrap)
        new_session(self.env, self.account)
        self.bounds = [(session_service, "FENCE_LOCK_TIMEOUT_MS")]
        self.factory = wrap(self.env.state)
        self.call = ServiceCall(
            session_service.revoke_all_sessions, self.user_id, self.factory, self.policy
        )
        self.generation = scalar(
            self.cursor,
            "SELECT MAX(auth_generation) FROM account_auth_state WHERE user_id = %s",
            (self.user_id,),
        )

    def hold(self):
        return hold_account_fence(self.env, self.user_id)

    def is_normal(self, outcome):
        if outcome[0] != "ok":
            return False
        if type(outcome[1]) is not int:
            return False
        return outcome[1] >= 1

    def is_repeat_normal(self, outcome):
        # The markers exist already: the repetition marks none, and still
        # advances the generation
        return outcome == ("ok", 0)

    def check_untouched(self):
        assert scalar(self.cursor, "SELECT COUNT(*) FROM session_revocations") == 0
        assert scalar(
            self.cursor,
            "SELECT MAX(auth_generation) FROM account_auth_state WHERE user_id = %s",
            (self.user_id,),
        ) == self.generation

    def check_after_refusal(self):
        # The decision stayed: every session of the account is revoked. The
        # drain was refused, so no generation was appended.
        sessions = scalar(
            self.cursor,
            "SELECT COUNT(*) FROM sessions WHERE user_id = %s",
            (self.user_id,),
        )
        marked = scalar(
            self.cursor,
            "SELECT COUNT(*) FROM session_revocations AS r "
            "JOIN sessions AS s ON s.id = r.session_id WHERE s.user_id = %s",
            (self.user_id,),
        )
        assert sessions >= 1
        assert marked == sessions
        assert scalar(
            self.cursor,
            "SELECT MAX(auth_generation) FROM account_auth_state WHERE user_id = %s",
            (self.user_id,),
        ) == self.generation


class StepUpSite(SiteScenario):
    # D9: the TOTP step (the unique key of the first statement)
    label = "D9_step_up_issue"

    def __init__(self, setting_value, wrap):
        super().__init__(setting_value, wrap)
        runtime = self.runtime
        token = new_session(self.env, self.account)
        outcome = security_context.establish_security_context(
            token, self.env.auth, self.policy, self.env.clock
        )
        context = outcome.context
        assert context is not None
        self.env.clock.advance(timedelta(seconds=LOGIN_STEP_SECONDS))
        code = code_at(self.account.seed, self.env.clock)
        self.step = get_time_step(self.env.clock.now)
        self.authenticator_id = first_authenticator_of(self.cursor, self.user_id)
        self.bounds = [(step_up, "FENCE_LOCK_TIMEOUT_MS")]
        self.factory = wrap(self.env.auth)
        self.call = ServiceCall(
            step_up.issue_step_up_proof,
            context,
            "password-change",
            self.account.password,
            code,
            SOURCE,
            runtime.reauthentication_limiter,
            runtime.mfa_limiter,
            self.factory,
            runtime.mfa_connect,
            runtime.key_provider,
            runtime.scope_id,
            self.policy,
            clock=runtime.clock,
        )
        self.proofs = scalar(self.cursor, "SELECT COUNT(*) FROM step_up_proofs")
        self.steps = scalar(self.cursor, "SELECT COUNT(*) FROM mfa_totp_steps")

    def hold(self):
        return TotpStepHolder(self.env, self.authenticator_id, self.step)()

    def is_normal(self, outcome):
        return is_ok_with(outcome, "reason", step_up.REASON_ISSUED)

    def check_untouched(self):
        assert scalar(self.cursor, "SELECT COUNT(*) FROM step_up_proofs") == self.proofs
        assert scalar(self.cursor, "SELECT COUNT(*) FROM mfa_totp_steps") == self.steps


class ChallengeSite(SiteScenario):
    # D10: the parent row of the foreign keys (the user)
    label = "D10_start_challenge"
    exact_connections = 1

    def __init__(self, setting_value, wrap):
        super().__init__(setting_value, wrap)
        result = result_for(self.cursor, self.user_id)
        self.bounds = [(mfa_service, "FENCE_LOCK_TIMEOUT_MS")]
        self.factory = wrap(self.env.auth)
        self.call = ServiceCall(
            mfa_service.start_mfa_challenge,
            result,
            self.factory,
            self.policy,
            self.env.clock,
        )
        self.challenges = scalar(
            self.cursor,
            "SELECT COUNT(*) FROM mfa_challenges WHERE user_id = %s",
            (self.user_id,),
        )

    def hold(self):
        return hold_user_row(self.env, self.user_id)

    def is_normal(self, outcome):
        return is_ok_with(outcome, "external_code", mfa_service.EXTERNAL_CHALLENGE_ISSUED)

    def check_untouched(self):
        assert scalar(
            self.cursor,
            "SELECT COUNT(*) FROM mfa_challenges WHERE user_id = %s",
            (self.user_id,),
        ) == self.challenges


class RedeemSite(SiteScenario):
    # D11: the marker of the challenge (the redemption consumes it first)
    label = "D11_redeem_recovery_code"
    exact_connections = 1

    def __init__(self, setting_value, wrap):
        super().__init__(setting_value, wrap)
        codes, token = make_codes(self.env, self.env.clock, self.user_id, self.account.seed)
        result = result_for(self.cursor, self.user_id)
        started = mfa_service.start_mfa_challenge(
            result, self.env.auth, self.policy, self.env.clock
        )
        assert started.challenge is not None
        self.bounds = [(mfa_recovery, "FENCE_LOCK_TIMEOUT_MS")]
        self.factory = wrap(self.env.auth)
        self.call = ServiceCall(
            mfa_recovery.redeem_recovery_code,
            result,
            started.challenge.token,
            codes[0],
            SOURCE,
            self.runtime.recovery_limiter,
            self.factory,
            self.runtime.recovery_digester,
            self.policy,
            self.env.clock,
        )
        self.code_consumptions = scalar(
            self.cursor, "SELECT COUNT(*) FROM mfa_recovery_code_consumptions"
        )
        self.challenge_consumptions = scalar(
            self.cursor, "SELECT COUNT(*) FROM mfa_challenge_consumptions"
        )

    def hold(self):
        return hold_challenge_marker(self.env, self.user_id, "mfa-login")

    def is_normal(self, outcome):
        return is_ok_with(outcome, "reason", mfa_recovery.REASON_REDEEMED)

    def check_untouched(self):
        assert scalar(
            self.cursor, "SELECT COUNT(*) FROM mfa_recovery_code_consumptions"
        ) == self.code_consumptions
        assert scalar(
            self.cursor, "SELECT COUNT(*) FROM mfa_challenge_consumptions"
        ) == self.challenge_consumptions


class RecoveryProofSite(SiteScenario):
    # D12: the marker of the challenge row of the proof
    label = "D12_consume_recovery_proof"
    exact_connections = 1

    def __init__(self, setting_value, wrap):
        super().__init__(setting_value, wrap)
        codes, token = make_codes(self.env, self.env.clock, self.user_id, self.account.seed)
        redeemed = redeem(self.env, self.env.clock, self.user_id, codes[0])
        assert redeemed.proof is not None
        self.bounds = [(mfa_recovery, "FENCE_LOCK_TIMEOUT_MS")]
        self.factory = wrap(self.env.auth)
        self.call = ServiceCall(
            mfa_recovery.consume_recovery_proof_once,
            redeemed.proof.token,
            self.user_id,
            self.factory,
            self.policy,
            self.env.clock,
        )
        self.challenge_consumptions = scalar(
            self.cursor, "SELECT COUNT(*) FROM mfa_challenge_consumptions"
        )

    def hold(self):
        return hold_challenge_marker(self.env, self.user_id, "recovery-proof")

    def is_normal(self, outcome):
        return outcome == ("ok", True)

    def check_untouched(self):
        assert scalar(
            self.cursor, "SELECT COUNT(*) FROM mfa_challenge_consumptions"
        ) == self.challenge_consumptions


SITE_CLASSES = [
    PasswordChangeSite,
    PasswordResetSite,
    ResetRequestSite,
    RevokeAuthenticatorSite,
    BeginEnrollmentSite,
    ConfirmEnrollmentSite,
    IssueSessionSite,
    RevokeSessionSite,
    RevokeAllSessionsSite,
    StepUpSite,
    ChallengeSite,
    RedeemSite,
    RecoveryProofSite,
]

# D3 never commits (its normal decision is a refusal), so no commit can fail
COMMIT_SITE_CLASSES = [
    PasswordChangeSite,
    PasswordResetSite,
    ResetRequestSite,
    BeginEnrollmentSite,
    ConfirmEnrollmentSite,
    IssueSessionSite,
    RevokeSessionSite,
    RevokeAllSessionsSite,
    StepUpSite,
    ChallengeSite,
    RedeemSite,
    RecoveryProofSite,
]


def labels_of(site_classes):
    labels = []
    for site_class in site_classes:
        labels.append(site_class.label)
    return labels


SITE_IDS = labels_of(SITE_CLASSES)
COMMIT_SITE_IDS = labels_of(COMMIT_SITE_CLASSES)


# 1-5. A HELD LOCK GIVES ONE BOUNDED GENERIC FAILURE


@pytest.mark.parametrize("site_class", SITE_CLASSES, ids=SITE_IDS)
def test_a_held_lock_ends_in_one_bounded_generic_failure_and_changes_nothing(
    setting, monkeypatch, site_class
):
    scenario = site_class(setting, trace_wrap)
    scenario.set_bound(monkeypatch, BOUND_MS)
    cursor = scenario.cursor
    holder = scenario.hold()
    worker = None
    pids = []
    before = database_snapshot(cursor)
    try:
        worker = start_worker(scenario.call)
        # The request is SEEN waiting for the holder, then the server ends the
        # wait after the bound while the holder still keeps the lock
        pids = wait_for_waiters(cursor, holder.backend_pid)
        join_workers([worker])
        assert worker.thread.is_alive() is False
    finally:
        holder.abandon()
        if worker is not None:
            join_workers([worker])
    outcome = worker.finish()

    # The generic database failure: not a conflict, not an unknown commit
    assert outcome == ("unavailable", session_service.UNAVAILABLE_DATABASE)
    # Nothing changed and nothing was used up. The two revocation sites are
    # the exception by design (SEC-V1-04D-R4B, H1): their decision committed
    # before the drain waited for the fence, so exactly the markers stayed.
    assert changed_tables(before, database_snapshot(cursor)) == list(
        scenario.changed_after_refusal
    )
    scenario.check_after_refusal()
    # One write attempt per write transaction: 55P03 is never retried. The
    # revocation sites had two (the decision committed, the drain was refused).
    assert scenario.factory.write_attempts() == scenario.write_phases
    if scenario.exact_connections is not None:
        assert scenario.factory.counting.connections == scenario.exact_connections
    # The waiting backend is gone and holds no lock
    assert_backends_gone(cursor, pids)
    # The same input succeeds once the holder has let go
    again = scenario.call()
    assert scenario.is_repeat_normal(again)


@pytest.mark.parametrize("site_class", SITE_CLASSES, ids=SITE_IDS)
def test_a_holder_that_lets_go_inside_the_bound_gives_a_normal_answer(
    setting, monkeypatch, site_class
):
    scenario = site_class(setting, trace_wrap)
    scenario.set_bound(monkeypatch, LONG_BOUND_MS)
    cursor = scenario.cursor
    holder = scenario.hold()
    worker = None
    try:
        worker = start_worker(scenario.call)
        wait_for_waiters(cursor, holder.backend_pid)
    finally:
        holder.abandon()
        if worker is not None:
            join_workers([worker])
    outcome = worker.finish()

    assert scenario.is_normal(outcome)
    assert scenario.factory.write_attempts() == scenario.write_phases


# 6. THE BOUND IS THE FIRST STATEMENT OF EVERY ATTEMPT


@pytest.mark.parametrize("failure", ["none", SERIALIZATION_FAILURE, DEADLOCK_DETECTED])
@pytest.mark.parametrize("site_class", SITE_CLASSES, ids=SITE_IDS)
def test_the_bound_is_the_first_statement_of_every_attempt_and_is_set_again_on_a_retry(
    setting, site_class, failure
):
    scenario = site_class(setting, trace_wrap)
    factory = scenario.factory
    failures = 0
    if failure != "none":
        failures = 2
        factory.force(failure, failures)
    expected = str(scenario.expected_bound_ms()) + "ms"

    outcome = scenario.call()

    # The retried attempts end in the normal answer
    assert scenario.is_normal(outcome)
    assert scenario.expected_bound_ms() == PRODUCTION_BOUND_MS
    # The failed attempts, then one per write transaction of the site (the
    # revocation sites decide and then drain: two)
    assert factory.write_attempts() == failures + scenario.write_phases
    failed = 0
    for trace in factory.traces:
        # A transaction that writes starts with the bound, with its exact value
        if trace.writes():
            assert trace.first_is_timeout()
        if trace.first_is_timeout():
            assert trace.bound_parameters() == (expected,)
        if len(trace.errors) > 0:
            failed = failed + 1
            assert trace.errors == [failure]
            assert len(trace.work_statements()) == 2
    assert failed == failures


@pytest.mark.parametrize("site_class", SITE_CLASSES, ids=SITE_IDS)
def test_a_deadlock_that_repeats_ends_as_a_conflict_after_the_attempts_not_as_a_lock_timeout(
    setting, site_class
):
    scenario = site_class(setting, trace_wrap)
    factory = scenario.factory
    attempts = scenario.policy.max_issue_attempts
    factory.force(DEADLOCK_DETECTED, attempts)
    expected = str(scenario.expected_bound_ms()) + "ms"

    outcome = scenario.call()

    assert outcome == ("unavailable", session_service.UNAVAILABLE_CONFLICT)
    assert factory.write_attempts() == attempts
    for trace in factory.traces:
        if trace.first_is_timeout():
            assert trace.bound_parameters() == (expected,)
            assert trace.errors == [DEADLOCK_DETECTED]
        assert LOCK_NOT_AVAILABLE not in trace.errors
    scenario.check_untouched()


# 10. A COMMIT WITH AN UNKNOWN RESULT STAYS UNKNOWN


@pytest.mark.parametrize("site_class", COMMIT_SITE_CLASSES, ids=COMMIT_SITE_IDS)
def test_a_commit_with_an_unknown_result_is_reported_as_unknown_and_never_retried(
    setting, site_class
):
    scenario = site_class(setting, commit_fail_wrap)

    outcome = scenario.call()

    assert outcome == ("unavailable", session_service.UNAVAILABLE_COMMIT_UNKNOWN)
    # The write was committed once and not repeated
    assert scenario.factory.commits == 1


# THE BOUND LIVES ONLY INSIDE ITS TRANSACTION


def test_the_production_bounds_are_five_seconds_and_never_retried():
    assert password_change.FENCE_LOCK_TIMEOUT_MS == PRODUCTION_BOUND_MS
    assert password_reset.FENCE_LOCK_TIMEOUT_MS == PRODUCTION_BOUND_MS
    assert mfa_enrollment.FENCE_LOCK_TIMEOUT_MS == PRODUCTION_BOUND_MS
    assert session_service.FENCE_LOCK_TIMEOUT_MS == PRODUCTION_BOUND_MS
    assert step_up.FENCE_LOCK_TIMEOUT_MS == PRODUCTION_BOUND_MS
    assert mfa_service.FENCE_LOCK_TIMEOUT_MS == PRODUCTION_BOUND_MS
    assert mfa_recovery.FENCE_LOCK_TIMEOUT_MS == PRODUCTION_BOUND_MS
    assert mfa_service.MFA_PURGE_LOCK_TIMEOUT_MS == PRODUCTION_BOUND_MS
    assert lifecycle_maintenance.CLEANUP_LOCK_TIMEOUT_MS == PRODUCTION_BOUND_MS
    assert LOCK_NOT_AVAILABLE not in session_service.RETRYABLE_SQLSTATES
    assert SERIALIZATION_FAILURE in session_service.RETRYABLE_SQLSTATES
    assert DEADLOCK_DETECTED in session_service.RETRYABLE_SQLSTATES


def test_the_bound_ends_with_the_commit_the_rollback_and_a_lock_timeout(setting):
    # One raw connection of a runtime role: the setting is transaction-local,
    # so it never stays on a connection that is used again
    site_env = setting.env
    user_id = setting.member.user_id
    owner = site_env.connect_to_test_postgres(database=site_env.database)
    connection = site_env.auth()
    holder = None
    try:
        cursor = connection.cursor()
        default = show_lock_timeout(cursor)
        connection.rollback()

        set_local_lock_timeout(cursor, PRODUCTION_BOUND_MS)
        assert show_lock_timeout(cursor) == "5s"
        connection.commit()
        assert show_lock_timeout(cursor) == default
        connection.rollback()

        set_local_lock_timeout(cursor, PRODUCTION_BOUND_MS)
        assert show_lock_timeout(cursor) == "5s"
        connection.rollback()
        assert show_lock_timeout(cursor) == default
        connection.rollback()

        # After a 55P03 on a connection of the table owner: the statement that
        # waits ends, the transaction is rolled back and the setting is gone
        holder = hold_account_fence(site_env, user_id)
        owner_cursor = owner.cursor()
        owner_default = show_lock_timeout(owner_cursor)
        owner.rollback()
        set_local_lock_timeout(owner_cursor, 300)
        assert show_lock_timeout(owner_cursor) == "300ms"
        failed = False
        try:
            owner_cursor.execute(
                "UPDATE account_fences SET fence_version = fence_version + 1 "
                "WHERE user_id = %s",
                (user_id,),
            )
        except psycopg.errors.LockNotAvailable:
            failed = True
        assert failed is True
        owner.rollback()
        assert show_lock_timeout(owner_cursor) == owner_default
        owner.rollback()
    finally:
        if holder is not None:
            holder.abandon()
        connection.close()
        owner.close()


# 9. R2B: EVIDENCE THAT EXPIRES DURING A WAIT SHORTER THAN THE BOUND
#
# The tests of tests/test_auth_fresh_clock_attacks.py that use SERVICE_MARGINS
# raise the bound of the service under test (their margins are longer than the
# production bound). These tests keep the PRODUCTION bound and use margins
# below it, so the expiry passes during a wait that the bound allows.


@pytest.mark.parametrize("target", ["proof", "session"])
def test_a_password_change_whose_proof_expires_during_a_bounded_wait_is_refused(
    definer_lab, app_database, target
):
    assert password_change.FENCE_LOCK_TIMEOUT_MS == PRODUCTION_BOUND_MS
    lab = prepare_lab(definer_lab, app_database)
    cursor = lab.cursor
    world = signed_in_world(lab, "bound.change.password.r4b@example.com")
    user_id = world.identity["user_id"]
    token, proof_id = issue_proof(lab, world, "password-change")
    table = "step_up_proofs"
    row_id = proof_id
    if target == "session":
        table = "sessions"
        row_id = world.context.session_id
    credential_before = credential_of(cursor, user_id)
    action = CapturedCall(
        password_change.change_password,
        world.context,
        token,
        NEW_PASSWORD,
        lab.roles.connect("credential"),
        DEFAULT_BLOCKLIST,
    )

    outcome, before = run_service_wait(
        lab,
        AccountFenceHolder(lab, user_id),
        ExpirySetter(cursor, table, row_id),
        action,
        BOUNDED_WAIT_MARGINS,
    )

    assert outcome[0] == "result"
    assert outcome[1].reason == password_change.REASON_STEP_UP_REQUIRED
    assert credential_of(cursor, user_id) == credential_before
    assert scalar(cursor, "SELECT COUNT(*) FROM step_up_proof_consumptions") == 0
    assert scalar(cursor, "SELECT COUNT(*) FROM session_revocations") == 0
    assert changed_tables(before, database_snapshot(cursor)) == []


def test_a_password_reset_whose_token_expires_during_a_bounded_wait_is_refused(setting):
    assert password_reset.FENCE_LOCK_TIMEOUT_MS == PRODUCTION_BOUND_MS
    site_env = setting.env
    account = setting.member
    token, reset_id, code = prepared_reset(setting)
    credential_before = credential_of(site_env.cursor, account.user_id)
    action = password_reset_action(setting, token, code)

    outcome, before = run_service_wait(
        site_env,
        AccountFenceHolder(site_env, account.user_id),
        ExpirySetter(site_env.cursor, "password_resets", reset_id),
        action,
        BOUNDED_WAIT_MARGINS,
    )

    assert outcome[0] == "result"
    assert outcome[1].reason == password_reset.REASON_REFUSED
    assert outcome[1].completed is False
    assert credential_of(site_env.cursor, account.user_id) == credential_before
    assert site_env.count("password_reset_consumptions") == 0
    assert changed_tables(before, database_snapshot(site_env.cursor)) == []


def test_a_step_up_issue_whose_session_expires_during_a_bounded_wait_issues_no_proof(setting):
    assert step_up.FENCE_LOCK_TIMEOUT_MS == PRODUCTION_BOUND_MS
    scenario = StepUpSite(setting, trace_wrap)
    site_env = scenario.env
    context_session = scalar(
        scenario.cursor,
        "SELECT id FROM sessions WHERE user_id = %s ORDER BY id DESC LIMIT 1",
        (scenario.user_id,),
    )
    action = CapturedCall(scenario.call.function, *scenario.call.arguments, **scenario.call.keywords)

    outcome, before = run_service_wait(
        site_env,
        TotpStepHolder(site_env, scenario.authenticator_id, scenario.step),
        ExpirySetter(scenario.cursor, "sessions", context_session),
        action,
        BOUNDED_WAIT_MARGINS,
    )

    # The statement that inserts the proof refuses on the fresh clock and the
    # whole transaction, including the TOTP step, is rolled back
    assert outcome == ("result", step_up.StepUpOutcome(step_up.REASON_REFUSED, None))
    scenario.check_untouched()
    assert changed_tables(before, database_snapshot(scenario.cursor)) == []


# 11. HTTP: LOGOUT AND LOGOUT-ALL UNDER A HELD FENCE


def test_a_logout_under_a_held_fence_is_a_bounded_503_the_session_is_dead_and_the_cookie_stays(
    setting, monkeypatch
):
    # SEC-V1-04D-R4B (H1), decide then drain. The decision (the marker) needs
    # no fence and commits first. The drain waits for the account fence, ends
    # at the bound, and the answer is the failure. Before R4B the whole
    # revocation was rolled back (the session stayed valid) and the cookie was
    # removed. Now the session is dead for everybody who copied its id, the
    # cookie is kept as the handle to repeat the request, and the repetition
    # is a 204 once the fence is free.
    site_env = setting.env
    account = setting.member
    cursor = site_env.cursor
    monkeypatch.setattr(session_service, "FENCE_LOCK_TIMEOUT_MS", BOUND_MS)
    browser = sign_in(site_env, account)
    token = browser.session_token
    fence_before = fence_of(cursor, account.user_id)
    before = database_snapshot(cursor)
    holder = hold_account_fence(site_env, account.user_id)
    worker = None
    pids = []
    try:
        worker = start_worker(PostAction(browser, LOGOUT_PATH))
        pids = wait_for_waiters(cursor, holder.backend_pid)
        join_workers([worker])
    finally:
        holder.abandon()
        if worker is not None:
            join_workers([worker])
    response = worker.finish()

    # Success is never claimed, and the cookie is kept
    assert response.status_code == 503
    assert response.json() == {"detail": "Service unavailable"}
    assert get_set_cookies(response) == {}
    assert SESSION_COOKIE_NAME in browser.cookies
    text = response.text.lower()
    for word in ("55p03", "lock timeout", "canceling", "account_fences", "sqlstate"):
        assert word not in text
    # The decision stayed: one marker, and nothing else changed (no fence)
    assert scalar(cursor, "SELECT COUNT(*) FROM session_revocations") == 1
    assert changed_tables(before, database_snapshot(cursor)) == ["session_revocations"]
    assert fence_of(cursor, account.user_id) == fence_before
    # The copied session id is dead
    kept = Browser()
    kept.cookies[SESSION_COOKIE_NAME] = token
    assert kept.get(SESSION_PATH).status_code == 401
    assert_backends_gone(cursor, pids)

    # The same request with the kept cookie, after the release: 204
    repeated = browser.post(LOGOUT_PATH)
    assert repeated.status_code == 204
    assert get_set_cookies(repeated)[SESSION_COOKIE_NAME].attributes["max-age"] == "0"
    assert fence_of(cursor, account.user_id) > fence_before
    assert scalar(cursor, "SELECT COUNT(*) FROM session_revocations") == 1


def fence_of(cursor, user_id):
    return scalar(
        cursor, "SELECT fence_version FROM account_fences WHERE user_id = %s", (user_id,)
    )


def test_a_logout_all_under_a_held_fence_is_a_bounded_503_and_every_session_is_dead(
    setting, monkeypatch
):
    # SEC-V1-04D-R4B (H1): the decision marks every session at once. The drain
    # (the fences and the new generation) waits and gives up at the bound.
    site_env = setting.env
    account = setting.member
    cursor = site_env.cursor
    monkeypatch.setattr(session_service, "FENCE_LOCK_TIMEOUT_MS", BOUND_MS)
    browser = sign_in(site_env, account)
    other_device = sign_in(site_env, account)
    generation_before = scalar(
        cursor,
        "SELECT MAX(auth_generation) FROM account_auth_state WHERE user_id = %s",
        (account.user_id,),
    )
    before = database_snapshot(cursor)
    holder = hold_account_fence(site_env, account.user_id)
    worker = None
    pids = []
    try:
        worker = start_worker(PostAction(browser, LOGOUT_ALL_PATH))
        pids = wait_for_waiters(cursor, holder.backend_pid)
        join_workers([worker])
    finally:
        holder.abandon()
        if worker is not None:
            join_workers([worker])
    response = worker.finish()

    assert response.status_code == 503
    assert response.json() == {"detail": "Service unavailable"}
    assert get_set_cookies(response) == {}
    text = response.text.lower()
    for word in ("55p03", "lock timeout", "canceling", "account_fences", "sqlstate"):
        assert word not in text
    # The decision stayed: both sessions are marked, the generation is not
    # advanced, and no other table changed
    assert scalar(cursor, "SELECT COUNT(*) FROM session_revocations") == 2
    assert changed_tables(before, database_snapshot(cursor)) == ["session_revocations"]
    assert scalar(
        cursor,
        "SELECT MAX(auth_generation) FROM account_auth_state WHERE user_id = %s",
        (account.user_id,),
    ) == generation_before
    # Every session is dead; the resolution path of the client is
    # GET /auth/session (401) and then POST /logout to clear the cookie
    assert browser.get(SESSION_PATH).status_code == 401
    assert other_device.get(SESSION_PATH).status_code == 401
    assert_backends_gone(cursor, pids)
    # A repeated logout-all is answered as a dead session: it is resolved
    assert browser.post(LOGOUT_ALL_PATH).status_code == 401
    cleared = browser.post(LOGOUT_PATH)
    assert cleared.status_code == 204
    assert get_set_cookies(cleared)[SESSION_COOKIE_NAME].attributes["max-age"] == "0"


# 12. A REAL DEADLOCK IS STILL A 40P01 THAT IS RETRIED


def test_a_real_deadlock_is_retried_and_is_never_a_lock_timeout(setting, monkeypatch):
    # The holder keeps the membership fence of the user. The request takes the
    # account fence first and waits for the membership fence (seen). The holder
    # then asks for the account fence: a cycle. PostgreSQL ends one of the two
    # with 40P01 after its deadlock timeout (a prerequisite below the bound).
    # Either way no 55P03 is made, the request is answered normally, and when
    # it was the victim it ran again with the bound set again.
    monkeypatch.setattr(session_service, "FENCE_LOCK_TIMEOUT_MS", LONG_BOUND_MS)
    scenario = RevokeAllSessionsSite(setting, trace_wrap)
    site_env = scenario.env
    cursor = scenario.cursor
    holder = MembershipFenceHolder(site_env, setting.org, scenario.user_id)()
    service_worker = None
    holder_worker = None
    try:
        service_worker = start_worker(scenario.call)
        wait_for_waiters(cursor, holder.backend_pid)
        holder_worker = start_worker(
            HolderStatement(
                holder,
                "UPDATE account_fences SET fence_version = fence_version + 1 "
                "WHERE user_id = %s",
                (scenario.user_id,),
            )
        )
        join_workers([holder_worker])
    finally:
        holder.abandon()
        if holder_worker is not None:
            join_workers([holder_worker])
        if service_worker is not None:
            join_workers([service_worker])
    holder_outcome = holder_worker.finish()
    outcome = service_worker.finish()

    assert scenario.is_normal(outcome)
    factory = scenario.factory
    service_deadlocked = False
    for trace in factory.traces:
        assert LOCK_NOT_AVAILABLE not in trace.errors
        if DEADLOCK_DETECTED in trace.errors:
            service_deadlocked = True
        # Every attempt sets the bound first
        assert trace.first_is_timeout()
        assert trace.bound_parameters() == (str(LONG_BOUND_MS) + "ms",)
    holder_deadlocked = holder_outcome == "deadlock"
    # Exactly one of the two was the victim
    assert service_deadlocked or holder_deadlocked
    assert not (service_deadlocked and holder_deadlocked)
    # The decision (phase 1) takes no fence and is never part of the cycle:
    # one write attempt for it, one for the drain, and one more when the drain
    # was the victim
    if service_deadlocked:
        assert factory.write_attempts() == scenario.write_phases + 1
    else:
        assert factory.write_attempts() == scenario.write_phases


# 3. THE STATIC TRIPWIRE

SECURITY_DIRECTORY = Path(__file__).resolve().parent.parent / "carelog" / "security"

# The repository functions that write start with one of these words
WRITE_PREFIXES = (
    "insert_",
    "update_",
    "delete_",
    "consume_",
    "bump_",
    "revoke_",
    "advance_",
    "append_",
)

# The calls that bound the lock waits of a writing work function: the bound
# itself, and the recovery key check (SEC-V1-04D-R1B), whose first statement
# is the bound
BOUND_CALLS = ("set_local_lock_timeout", "require_current_recovery_key")

# The sites of R4B: module -> (function that holds `work`, constant of the bound)
EXPECTED_BOUNDS = {
    "password_change": (("change_password", "FENCE_LOCK_TIMEOUT_MS"),),
    "password_reset": (
        ("_issue_reset", "FENCE_LOCK_TIMEOUT_MS"),
        ("_complete", "FENCE_LOCK_TIMEOUT_MS"),
    ),
    "mfa_enrollment": (
        ("revoke_authenticator", "FENCE_LOCK_TIMEOUT_MS"),
        ("_store_pending", "FENCE_LOCK_TIMEOUT_MS"),
        ("_confirm", "FENCE_LOCK_TIMEOUT_MS"),
    ),
    "session_service": (
        ("issue_session", "FENCE_LOCK_TIMEOUT_MS"),
        ("revoke_session", "FENCE_LOCK_TIMEOUT_MS"),
        ("revoke_all_sessions", "FENCE_LOCK_TIMEOUT_MS"),
    ),
    "lifecycle_maintenance": (("_run_one_round", "CLEANUP_LOCK_TIMEOUT_MS"),),
    "step_up": (("issue_step_up_proof", "FENCE_LOCK_TIMEOUT_MS"),),
    "mfa_service": (
        ("start_mfa_challenge", "FENCE_LOCK_TIMEOUT_MS"),
        ("purge_expired_mfa_records", "MFA_PURGE_LOCK_TIMEOUT_MS"),
    ),
    "mfa_recovery": (
        ("consume_recovery_proof_once", "FENCE_LOCK_TIMEOUT_MS"),
        ("_redeem", "FENCE_LOCK_TIMEOUT_MS"),
    ),
}


def collect_work_functions(node, enclosing, found):
    # Every function named work or ending in _work, with the name of the
    # function that holds it. found receives (holder name, function node).
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.FunctionDef):
            if child.name == "work" or child.name.endswith("_work"):
                found.append((enclosing, child))
            collect_work_functions(child, child.name, found)
        else:
            collect_work_functions(child, enclosing, found)


def list_work_functions(source):
    found = []
    collect_work_functions(ast.parse(source), None, found)
    return found


def first_statement_of(function):
    body = function.body
    index = 0
    if len(body) > 0:
        first = body[0]
        if isinstance(first, ast.Expr):
            if isinstance(first.value, ast.Constant):
                if isinstance(first.value.value, str):
                    index = 1
    if index < len(body):
        return body[index]
    return None


def call_of(statement):
    # The (name, argument names) of a statement that is a plain call of a
    # function by name, or None
    if statement is None:
        return None
    if not isinstance(statement, ast.Expr):
        return None
    if not isinstance(statement.value, ast.Call):
        return None
    call = statement.value
    if not isinstance(call.func, ast.Name):
        return None
    names = []
    for argument in call.args:
        if isinstance(argument, ast.Name):
            names.append(argument.id)
        else:
            names.append(None)
    return (call.func.id, names)


def writes_to_the_database(function):
    for node in ast.walk(function):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                for prefix in WRITE_PREFIXES:
                    if node.func.id.startswith(prefix):
                        return True
    return False


def find_unbounded_writers(source):
    # The work functions that call a writing repository and do not start with a
    # bound. Returns (holder name, function name) pairs.
    problems = []
    for holder, function in list_work_functions(source):
        if not writes_to_the_database(function):
            continue
        call = call_of(first_statement_of(function))
        if call is None:
            problems.append((holder, function.name))
        elif call[0] not in BOUND_CALLS:
            problems.append((holder, function.name))
    return problems


def find_wrong_bounds(source, expected, function_name="work"):
    # expected holds (holder name, constant name) pairs. The function work of
    # the holder (or the function named function_name) must start with
    # set_local_lock_timeout(cursor, <constant>).
    problems = []
    functions = list_work_functions(source)
    for holder_name, constant in expected:
        found = None
        for holder, function in functions:
            if holder == holder_name:
                if function.name == function_name:
                    found = function
        if found is None:
            problems.append((holder_name, "no " + function_name + " function"))
            continue
        call = call_of(first_statement_of(found))
        if call is None:
            problems.append((holder_name, "first statement is no call"))
        elif call[0] != "set_local_lock_timeout":
            problems.append((holder_name, "first call is " + call[0]))
        elif call[1] != ["cursor", constant]:
            problems.append((holder_name, "wrong arguments"))
    return problems


def source_of_module(name):
    return (SECURITY_DIRECTORY / (name + ".py")).read_text(encoding="utf-8")


# The decision transactions of the two revocations (SEC-V1-04D-R4B, H1): the
# function decide_work of the holder is a second writing work function of the
# site, and it starts with the same bound as the drain.
EXPECTED_DECIDE_BOUNDS = {
    "session_service": (
        ("revoke_session", "FENCE_LOCK_TIMEOUT_MS"),
        ("revoke_all_sessions", "FENCE_LOCK_TIMEOUT_MS"),
    ),
}


@pytest.mark.parametrize("module_name", sorted(EXPECTED_BOUNDS.keys()))
def test_every_writing_work_function_starts_with_its_bound(module_name):
    source = source_of_module(module_name)

    assert find_unbounded_writers(source) == []
    assert find_wrong_bounds(source, EXPECTED_BOUNDS[module_name]) == []


@pytest.mark.parametrize("module_name", sorted(EXPECTED_DECIDE_BOUNDS.keys()))
def test_every_decision_function_starts_with_its_bound(module_name):
    source = source_of_module(module_name)

    assert find_wrong_bounds(
        source, EXPECTED_DECIDE_BOUNDS[module_name], "decide_work"
    ) == []


def test_the_tripwire_covers_all_seventeen_sites():
    # The 15 sites of R4B and the two decision transactions of the revocations
    count = 0
    for module_name in EXPECTED_BOUNDS:
        count = count + len(EXPECTED_BOUNDS[module_name])
    for module_name in EXPECTED_DECIDE_BOUNDS:
        count = count + len(EXPECTED_DECIDE_BOUNDS[module_name])

    assert count == 17


BOUNDED_SOURCE = """
def service():
    def work(cursor):
        \"\"\"A docstring is not a statement.\"\"\"
        set_local_lock_timeout(cursor, FENCE_LOCK_TIMEOUT_MS)
        insert_thing(cursor, 1)
        return (1, True)
    return run(work)
"""

MISSING_SOURCE = """
def service():
    def work(cursor):
        insert_thing(cursor, 1)
        return (1, True)
    return run(work)
"""

LATE_SOURCE = """
def service():
    def work(cursor):
        bump_security_fences(cursor, 1)
        set_local_lock_timeout(cursor, FENCE_LOCK_TIMEOUT_MS)
        return (1, True)
    return run(work)
"""

WRONG_CONSTANT_SOURCE = """
def service():
    def work(cursor):
        set_local_lock_timeout(cursor, OTHER_TIMEOUT_MS)
        insert_thing(cursor, 1)
        return (1, True)
    return run(work)
"""

READ_ONLY_SOURCE = """
def service():
    def work(cursor):
        return (select_thing(cursor, 1), False)
    return run(work)
"""


def test_the_tripwire_notices_a_missing_bound_a_late_bound_and_a_wrong_constant():
    # Negative controls: the scan must find what it is made to find
    assert find_unbounded_writers(BOUNDED_SOURCE) == []
    assert find_wrong_bounds(BOUNDED_SOURCE, (("service", "FENCE_LOCK_TIMEOUT_MS"),)) == []

    assert find_unbounded_writers(MISSING_SOURCE) == [("service", "work")]
    assert find_wrong_bounds(MISSING_SOURCE, (("service", "FENCE_LOCK_TIMEOUT_MS"),)) == [
        ("service", "first call is insert_thing")
    ]

    # The bound after the first write is no bound for the first lock wait
    assert find_unbounded_writers(LATE_SOURCE) == [("service", "work")]

    assert find_unbounded_writers(WRONG_CONSTANT_SOURCE) == []
    assert find_wrong_bounds(
        WRONG_CONSTANT_SOURCE, (("service", "FENCE_LOCK_TIMEOUT_MS"),)
    ) == [("service", "wrong arguments")]

    # A work function that reads only needs no bound
    assert find_unbounded_writers(READ_ONLY_SOURCE) == []
    assert find_wrong_bounds(READ_ONLY_SOURCE, (("missing", "FENCE_LOCK_TIMEOUT_MS"),)) == [
        ("missing", "no work function")
    ]


# THE CLEANUP ROUNDS (D7 and D15)
#
# A cleanup round runs in its own transaction. A row that an auth write holds
# (an open transaction on an expired row) must not keep the background job
# waiting for ever: the round ends with 55P03, is rolled back and the run ends
# as unavailable. What earlier rounds removed stays removed, and the next run
# continues.


class FutureClock:
    # A service clock far in the future: every record that ended is past its
    # grace time
    def __call__(self):
        return datetime.now(timezone.utc) + timedelta(days=400)


def expired_session_for(cursor, user_id):
    session_id = insert_session(cursor, user_id, token_bytes(32), 1, "aal2", FUTURE)
    expire_session(cursor, session_id)
    return session_id


def ids_of(cursor, table):
    # The ids of a table of the test, sorted (the table name is a constant)
    result = rows(cursor, "SELECT id FROM " + table + " ORDER BY id")
    ids = []
    for row in result:
        ids.append(row[0])
    return ids


class CleanupWorld:
    # Two expired sessions, a live one, two old invitations (past the
    # retention), one that is still inside the retention and a fresh one
    def __init__(self, cursor):
        organization_id, admin_id = new_organization(cursor)
        identity = insert_active_identity(cursor, "cleanup.bound@example.com", False)
        user_id = identity["user_id"]
        self.first_session = expired_session_for(cursor, user_id)
        self.second_session = expired_session_for(cursor, user_id)
        self.live_session = insert_session(
            cursor, user_id, token_bytes(32), 1, "aal2", FUTURE
        )
        self.first_old = make_old_invitation(
            cursor, organization_id, admin_id, "old.one@example.com", 40
        )
        self.second_old = make_old_invitation(
            cursor, organization_id, admin_id, "old.two@example.com", 40
        )
        self.recent = make_old_invitation(
            cursor, organization_id, admin_id, "recent.bound@example.com", 10
        )
        self.fresh, digest = insert_invitation(
            cursor, "member", organization_id, "fresh.bound@example.com", "worker", admin_id
        )


@pytest.mark.parametrize("entry", ["service", "command"])
def test_a_cleanup_round_behind_a_held_row_is_unavailable_and_earlier_rounds_stay(
    migrated_cursor, runtime_roles, connect_to_test_postgres, monkeypatch, entry
):
    cursor = migrated_cursor
    world = CleanupWorld(cursor)
    connect = make_connect(runtime_roles)
    monkeypatch.setattr(lifecycle_maintenance, "CLEANUP_LOCK_TIMEOUT_MS", BOUND_MS)
    holder_environment = HolderEnvironment(cursor, connect_to_test_postgres)
    # Batches of one row: round 1 removes the first session and the first old
    # invitation, round 2 removes the second session and then waits for the
    # second old invitation, which the holder keeps
    holder = RowLockHolder(
        holder_environment,
        "SELECT id FROM invitations WHERE id = %s FOR UPDATE",
        (world.second_old,),
    )
    stdout = io.StringIO()
    if entry == "service":
        action = RaisedCleanup(connect, 1)
    else:
        action = CommandAction(connect, stdout)
    worker = None
    pids = []
    try:
        worker = start_worker(action)
        pids = wait_for_waiters(cursor, holder.backend_pid)
        join_workers([worker])
    finally:
        holder.abandon()
        if worker is not None:
            join_workers([worker])
    outcome = worker.finish()

    if entry == "service":
        assert outcome[0] == "raised"
        assert outcome[1] == session_service.UNAVAILABLE_DATABASE
    else:
        assert outcome == 4
        assert stdout.getvalue() == "result=unavailable\n"
    # Round 1 was committed. The held round deleted nothing: its session is
    # still there, and so is the held invitation
    sessions = ids_of(cursor, "sessions")
    assert world.first_session not in sessions
    assert world.second_session in sessions
    assert world.live_session in sessions
    invitations = ids_of(cursor, "invitations")
    assert world.first_old not in invitations
    assert world.second_old in invitations
    assert world.recent in invitations
    assert world.fresh in invitations
    assert_backends_gone(cursor, pids)

    # The next run continues: it removes what is left, and only that
    totals = run_lifecycle_cleanup(connect, batch_limit=1)

    assert totals["sessions"] == 1
    assert totals["invitations"] == 1
    assert ids_of(cursor, "sessions") == [world.live_session]
    assert ids_of(cursor, "invitations") == [world.recent, world.fresh]


class CommandAction:
    # The command line entry of the cleanup, for a thread. Returns the exit
    # code.
    def __init__(self, connect, stdout):
        self.connect = connect
        self.stdout = stdout

    def __call__(self):
        return lifecycle_maintenance.main(
            ["cleanup-expired-records", "--batch-limit", "1"],
            environ=ENVIRONMENT,
            connect=self.connect,
            stdout=self.stdout,
        )


class RaisedCleanup:
    # Like CleanupAction, but a database failure is returned as a value
    def __init__(self, connect, batch_limit):
        self.connect = connect
        self.batch_limit = batch_limit

    def __call__(self):
        try:
            return run_lifecycle_cleanup(self.connect, batch_limit=self.batch_limit)
        except SessionUnavailableError as error:
            return ("raised", error.code)


def test_two_concurrent_cleanup_runs_add_up_and_delete_nothing_twice(
    migrated_cursor, runtime_roles
):
    cursor = migrated_cursor
    identity = insert_active_identity(cursor, "cleanup.concurrent@example.com", False)
    user_id = identity["user_id"]
    expired = []
    for index in range(40):
        expired.append(expired_session_for(cursor, user_id))
    live_session = insert_session(cursor, user_id, token_bytes(32), 1, "aal2", FUTURE)
    connect = make_connect(runtime_roles)

    # A barrier starts both runs at the same moment. A retried 40P01 is
    # invisible, any other error would fail the join of the worker.
    results = run_threads(
        [RaisedCleanup(connect, 10), RaisedCleanup(connect, 10)]
    )

    removed = 0
    for result in results:
        assert type(result) is dict
        removed = removed + result["sessions"]
    remaining = ids_of(cursor, "sessions")
    # Every row was removed once: what the runs counted and what is left add up
    assert removed + len(remaining) == len(expired) + 1
    assert live_session in remaining
    # A later run removes the rest, and nothing is counted twice
    later = run_lifecycle_cleanup(connect, batch_limit=10)
    assert removed + later["sessions"] == len(expired)
    assert ids_of(cursor, "sessions") == [live_session]


def test_an_interrupted_cleanup_round_is_rolled_back_and_a_rerun_removes_everything(
    migrated_cursor, runtime_roles
):
    cursor = migrated_cursor
    world = CleanupWorld(cursor)
    factory = trace_wrap(make_connect(runtime_roles))
    sessions_before = ids_of(cursor, "sessions")
    invitations_before = ids_of(cursor, "invitations")
    # The connection ends right after the first DELETE, before the commit
    factory.interrupt_after_delete = True

    outcome = RaisedCleanup(factory, 10)()

    assert outcome == ("raised", session_service.UNAVAILABLE_DATABASE)
    assert ids_of(cursor, "sessions") == sessions_before
    assert ids_of(cursor, "invitations") == invitations_before

    totals = run_lifecycle_cleanup(factory, batch_limit=10)

    assert totals["sessions"] == 2
    assert totals["invitations"] == 2
    assert ids_of(cursor, "sessions") == [world.live_session]
    assert ids_of(cursor, "invitations") == [world.recent, world.fresh]


def test_a_cleanup_that_waits_for_a_held_row_does_not_stop_a_login_or_a_validation(
    setting, runtime_roles, monkeypatch
):
    site_env = setting.env
    cursor = site_env.cursor
    admin_session = expired_session_for(cursor, setting.admin.user_id)
    connect = make_connect(runtime_roles)
    # The cleanup must still be waiting while the others work
    monkeypatch.setattr(lifecycle_maintenance, "CLEANUP_LOCK_TIMEOUT_MS", LONG_BOUND_MS)
    holder = RowLockHolder(
        site_env,
        "SELECT id FROM sessions WHERE id = %s FOR UPDATE",
        (admin_session,),
    )
    worker = None
    try:
        worker = start_worker(RaisedCleanup(connect, 10))
        wait_for_waiters(cursor, holder.backend_pid)
        # A login (password, second factor, new session) and the validation of
        # that session, of another user, while the cleanup waits
        member_browser = sign_in(site_env, setting.member)
        assert member_browser.get(SESSION_PATH).status_code == 200
        assert worker.thread.is_alive() is True
    finally:
        holder.abandon()
        if worker is not None:
            join_workers([worker])
    outcome = worker.finish()

    assert type(outcome) is dict
    assert outcome["sessions"] == 1


def test_a_purge_round_behind_a_held_row_is_unavailable_and_deletes_nothing(
    env, clock, connect_to_test_postgres, monkeypatch
):
    cursor = env.cursor
    user_id, seed, authenticator_id = prepared_user(env, clock)
    token = login_with_session(env, clock, user_id, seed)
    started = mfa_enrollment.begin_enrollment_with_session(
        token, env.auth, env.mfa, env.provider, SCOPE_ID, WIDE_POLICY, clock
    )
    assert started.reason == mfa_enrollment.REASON_STARTED
    pending_id = started.pending.authenticator_id
    result = result_for(cursor, user_id)
    challenge = mfa_service.start_mfa_challenge(
        result, env.auth, WIDE_POLICY, clock
    )
    assert challenge.challenge is not None
    monkeypatch.setattr(mfa_service, "MFA_PURGE_LOCK_TIMEOUT_MS", BOUND_MS)

    # Records that are still inside the retention survive a run with the
    # real clock
    nothing = mfa_service.purge_expired_mfa_records(env.maintenance, clock)
    for kind in nothing:
        assert nothing[kind] == 0
    challenges_before = scalar(cursor, "SELECT COUNT(*) FROM mfa_challenges")
    authenticators_before = scalar(cursor, "SELECT COUNT(*) FROM mfa_authenticators")
    assert challenges_before >= 1
    assert scalar(
        cursor, "SELECT COUNT(*) FROM mfa_authenticators WHERE id = %s", (pending_id,)
    ) == 1

    # The first DELETE of the round (the ended challenges) can run, the second
    # one (the pending authenticators) waits for the holder: the whole round
    # must be rolled back, the challenges included
    holder_environment = HolderEnvironment(cursor, connect_to_test_postgres)
    holder = RowLockHolder(
        holder_environment,
        "SELECT id FROM mfa_authenticators WHERE id = %s FOR UPDATE",
        (pending_id,),
    )
    worker = None
    pids = []
    before = database_snapshot(cursor)
    try:
        worker = start_worker(
            ServiceCall(mfa_service.purge_expired_mfa_records, env.maintenance, FutureClock())
        )
        pids = wait_for_waiters(cursor, holder.backend_pid)
        join_workers([worker])
    finally:
        holder.abandon()
        if worker is not None:
            join_workers([worker])
    outcome = worker.finish()

    assert outcome == ("unavailable", session_service.UNAVAILABLE_DATABASE)
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert scalar(cursor, "SELECT COUNT(*) FROM mfa_challenges") == challenges_before
    assert scalar(cursor, "SELECT COUNT(*) FROM mfa_authenticators") == authenticators_before
    assert_backends_gone(cursor, pids)

    # After the release the same run removes the ended records. The activated
    # authenticator of the user is no pending record and stays.
    counts = mfa_service.purge_expired_mfa_records(env.maintenance, FutureClock())

    assert counts["challenges"] >= 1
    assert counts["pending_authenticators"] == 1
    assert scalar(
        cursor, "SELECT COUNT(*) FROM mfa_authenticators WHERE id = %s", (pending_id,)
    ) == 0
    assert scalar(
        cursor, "SELECT COUNT(*) FROM mfa_authenticators WHERE id = %s", (authenticator_id,)
    ) == 1


@pytest.mark.parametrize("target", ["lifecycle", "purge"])
@pytest.mark.parametrize("failure", ["none", SERIALIZATION_FAILURE, DEADLOCK_DETECTED])
def test_a_cleanup_round_sets_its_bound_first_and_again_on_every_attempt(
    migrated_cursor, runtime_roles, env, clock, failure, target
):
    # D7 (lifecycle cleanup) and D15 (MFA purge): the same checks as for the
    # other sites. The purge runs with the maintenance role of env.
    cursor = migrated_cursor
    if target == "lifecycle":
        CleanupWorld(cursor)
        factory = trace_wrap(make_connect(runtime_roles))
        bound = lifecycle_maintenance.CLEANUP_LOCK_TIMEOUT_MS
    else:
        factory = trace_wrap(env.maintenance)
        bound = mfa_service.MFA_PURGE_LOCK_TIMEOUT_MS
    failures = 0
    if failure != "none":
        failures = 2
        factory.force(failure, failures)

    if target == "lifecycle":
        outcome = RaisedCleanup(factory, 10)()
        assert type(outcome) is dict
    else:
        outcome = mfa_service.purge_expired_mfa_records(factory, clock)
        assert type(outcome) is dict

    assert bound == PRODUCTION_BOUND_MS
    assert factory.write_attempts() == failures + 1
    expected = str(bound) + "ms"
    failed = 0
    for trace in factory.traces:
        if trace.writes():
            assert trace.first_is_timeout()
        if trace.first_is_timeout():
            assert trace.bound_parameters() == (expected,)
        if len(trace.errors) > 0:
            failed = failed + 1
            assert trace.errors == [failure]
    assert failed == failures
