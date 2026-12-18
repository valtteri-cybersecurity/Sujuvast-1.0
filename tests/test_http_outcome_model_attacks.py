"""Independent attack tests of the HTTP/database outcome model (SEC-V1-04D-R4B, H3).

The finding: the HTTP deadline and the database work were not connected, and
every database failure was the same generic 503. A client could not tell a
certain rollback (repeat freely) from a commit with an unknown result (check
first). The remediation has six states (design section 6):

1. not started                        -> 503 "Service unavailable"
2. confirmed rollback (before COMMIT) -> 503 "Service unavailable"
3. committed                          -> the normal answer
4. commit with an unknown result      -> 503 "Outcome unknown", never retried
5. the client disconnected            -> the work is not cancelled
6. the HTTP deadline passed           -> the budget is expired: no new statement
                                         and no COMMIT; an unsafe method answers
                                         "Outcome unknown", a safe one
                                         "Service unavailable"

Each test says what it is:

[real DB]          the real application and the real PostgreSQL roles, with a
                   real lock or a real statement.
[fault injection]  a real connection whose COMMIT is made for real and then
                   fails (the caller cannot know the result), a forced
                   serialization failure, or a thread that the HTTP deadline
                   abandons.

The tests assert the final database state, the documented resolution path of
the client (what it checks after "Outcome unknown"), that nothing is retried
by the server, and that no body or log shows SQL, a SQLSTATE, a token or a
digest. Not testable here: the timing of a real TCP black hole.

A test that fails here shows a real weakness: do not weaken the test.
"""

import asyncio
import contextvars
import threading
import time
from datetime import timedelta

import psycopg
import pytest
from fastapi import FastAPI
from fastapi import Response
from fastapi.testclient import TestClient

from carelog.api import http_security
from carelog.api.http_security import HttpSecurityMiddleware
from carelog.api.session_transport import CSRF_COOKIE_NAME
from carelog.api.session_transport import SESSION_COOKIE_NAME
from carelog.api.session_transport import STEP_UP_COOKIE_NAME
from carelog.config.http_settings import REQUEST_TIMEOUT_VARIABLE
from carelog.config.operation_budget import get_current_budget
from carelog.database.repositories.bump_account_fence import bump_account_fence
from carelog.database.repositories.revoke_session_by_digest import revoke_session_by_digest
from carelog.database.repositories.set_local_lock_timeout import set_local_lock_timeout
from carelog.security import password_change
from carelog.security import rate_limit_policy as policy
from carelog.security import session_service
from carelog.security.postgres_rate_limit_store import PostgresRateLimitStore
from carelog.security.session_service import SessionUnavailableError
from carelog.security.tokens import hash_token
from carelog.services import authorization
from carelog.services.exceptions import TransactionRolledBackError
from tests.api.auth_http_support import APP_SERVICE_MODULES
from tests.api.auth_http_support import CSRF_HEADER
from tests.api.auth_http_support import DEFAULT_ADDRESS
from tests.api.auth_http_support import LOGOUT_ALL_PATH
from tests.api.auth_http_support import LOGOUT_PATH
from tests.api.auth_http_support import ORIGIN
from tests.api.auth_http_support import SESSION_PATH
from tests.api.auth_http_support import Account
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import assert_generic_unavailable
from tests.api.auth_http_support import assert_outcome_unknown
from tests.api.auth_http_support import build_route_cases
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import relaxed_policy
from tests.api.auth_http_support import runtime_roles
from tests.api.auth_http_support import send_case
from tests.api.auth_http_support import world
from tests.api.test_lifecycle_api import MFA_CONFIRM_PATH
from tests.api.test_lifecycle_api import MFA_REPLACE_PATH
from tests.api.test_lifecycle_api import NEW_PASSWORD
from tests.api.test_lifecycle_api import OTHER_NEW_PASSWORD
from tests.api.test_lifecycle_api import PASSWORD_PATH
from tests.api.test_lifecycle_api import RECOVERY_PATH
from tests.api.test_lifecycle_api import RESET_COMPLETE_PATH
from tests.api.test_lifecycle_api import STEP_UP_PATH
from tests.api.test_lifecycle_api import assert_failed
from tests.api.test_lifecycle_api import assert_no_store
from tests.api.test_lifecycle_api import new_recovery_codes
from tests.api.test_lifecycle_api import post_step_up
from tests.api.test_lifecycle_api import request_reset
from tests.api.test_lifecycle_api import reset_body
from tests.api.test_lifecycle_api import seed_of
from tests.api.test_lifecycle_api import setting
from tests.api.test_lifecycle_api import sign_in
from tests.api.test_lifecycle_api import start_challenge
from tests.api.test_lifecycle_api import step_up
from tests.budget_attack_support import LONG_BOUND_MS
from tests.budget_attack_support import get_session_id
from tests.lifecycle_attack_support import CommitThenFailFactory
from tests.lifecycle_attack_support import CommitThenFailOnNthFactory
from tests.lifecycle_attack_support import CountingFactory
from tests.lifecycle_attack_support import PostAction
from tests.lifecycle_attack_support import RowLockHolder
from tests.lifecycle_attack_support import SendAction
from tests.lifecycle_attack_support import changed_tables
from tests.lifecycle_attack_support import database_snapshot
from tests.lifecycle_attack_support import hold_account_fence
from tests.lifecycle_attack_support import join_workers
from tests.lifecycle_attack_support import log_hits
from tests.lifecycle_attack_support import response_hits
from tests.lifecycle_attack_support import start_worker
from tests.test_account_lifecycle_repositories import scalar
from tests.test_auth_fresh_clock_attacks import MembershipFenceHolder
from tests.test_auth_lock_bound_attacks import SERIALIZATION_FAILURE
from tests.test_auth_lock_bound_attacks import assert_backends_gone
from tests.test_auth_lock_bound_attacks import trace_wrap
from tests.test_auth_lock_bound_attacks import wait_for_waiters
from tests.test_lifecycle_concurrency import credential_version
from tests.test_mfa_flow import code_at

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, http_env, runtime_roles, setting, world)

# The longest that a test waits for something that must happen
WAIT_SECONDS = 20

# The bound of a fence wait in the tests that need a short one
SHORT_BOUND_MS = 1500


# HELPERS


def count_markers(cursor):
    return scalar(cursor, "SELECT COUNT(*) FROM session_revocations")


def get_account_fence(cursor, user_id):
    return scalar(
        cursor, "SELECT fence_version FROM account_fences WHERE user_id = %s", (user_id,)
    )


def count_connections(env):
    # Wraps the three connection factories that the user operations use
    auth = CountingFactory(env.auth)
    state = CountingFactory(env.state)
    credential = CountingFactory(env.connect_credential)
    env.reconfigure(auth_connect=auth, state_connect=state, credential_connect=credential)
    return (auth, state, credential)


def total_connections(counters):
    total = 0
    for counter in counters:
        total = total + counter.connections
    return total


def copy_of(token):
    browser = Browser()
    browser.cookies[SESSION_COOKIE_NAME] = token
    return browser


def long_budget(http_timeout_seconds):
    # The budget of a request for the tests that need the HTTP deadline to
    # come first (the production budget always ends 10 s before the deadline)
    return 20


# 1. NOT STARTED: THE BUDGET REFUSES BEFORE ANY CONNECTION [real DB]


@pytest.mark.parametrize("timeout", [1, 10, 14])
@pytest.mark.parametrize("operation", ["logout", "logout-all", "password-change"])
def test_a_request_without_time_for_one_attempt_is_refused_before_any_connection(
    setting, monkeypatch, timeout, operation
):
    # A request timeout below 15 s leaves a budget below the smallest request
    # budget (5 s), which is 0: the database endpoints fail closed, in the
    # state "not started": "Service unavailable", no connection, nothing used
    # up.
    env = setting.env
    account = setting.member
    cursor = env.cursor
    browser = sign_in(env, account)
    token = browser.session_token
    secrets = [token]
    path = LOGOUT_PATH
    body = None
    if operation == "logout-all":
        path = LOGOUT_ALL_PATH
    if operation == "password-change":
        proof = step_up(env, browser, account, "password-change")
        secrets.append(proof)
        secrets.append(NEW_PASSWORD)
        path = PASSWORD_PATH
        body = {"new_password": NEW_PASSWORD}
    version_before = credential_version(env, account.user_id)
    counters = count_connections(env)
    before = database_snapshot(cursor)
    monkeypatch.setenv(REQUEST_TIMEOUT_VARIABLE, str(timeout))

    response = browser.post(path, body)

    assert_generic_unavailable(response, secrets=tuple(secrets))
    assert total_connections(counters) == 0
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert SESSION_COOKIE_NAME in browser.cookies
    assert credential_version(env, account.user_id) == version_before

    # The same request with the normal timeout is the control: it works, and
    # a proof that was refused before it started was not used up
    monkeypatch.delenv(REQUEST_TIMEOUT_VARIABLE)
    repeated = browser.post(path, body)

    assert repeated.status_code == 204
    assert total_connections(counters) > 0
    if operation == "password-change":
        assert credential_version(env, account.user_id) == version_before + 1
        assert env.count("step_up_proof_consumptions") == 1
    else:
        assert count_markers(cursor) >= 1


def test_a_request_timeout_of_fifteen_seconds_is_the_lowest_that_starts(
    setting, monkeypatch
):
    # 15 s is the lowest request timeout that leaves a budget (5 s): the
    # request is admitted and works, instead of failing closed like the
    # timeouts below it. It is no promise of more than one attempt.
    env = setting.env
    cursor = env.cursor
    browser = sign_in(env, setting.member)
    token = browser.session_token
    counters = count_connections(env)
    monkeypatch.setenv(REQUEST_TIMEOUT_VARIABLE, "15")

    response = browser.post(LOGOUT_PATH)

    assert response.status_code == 204
    assert total_connections(counters) > 0
    assert count_markers(cursor) == 1
    assert copy_of(token).get(SESSION_PATH).status_code == 401


def count_login_connections(env):
    # Wraps the three connection factories that the password login uses: the
    # rate limit store (the limiter runs first), the directory read of the
    # application account and the authentication account of the snapshot reads
    # and of the challenge
    rate_limit = CountingFactory(env.connect_rate_limit)
    directory = CountingFactory(env.connect_app)
    auth = CountingFactory(env.auth)
    env.use_limits(
        login_policy=relaxed_policy(policy.DEVELOPMENT_PASSWORD_LOGIN_POLICY),
        login_store=PostgresRateLimitStore(rate_limit),
    )
    env.reconfigure(directory_connect=directory, auth_connect=auth)
    return (rate_limit, directory, auth)


@pytest.mark.parametrize("timeout", [1, 10, 14])
def test_a_login_without_time_for_one_attempt_is_refused_before_any_connection(
    setting, monkeypatch, timeout
):
    # A request timeout below 15 s leaves a budget of 0. The login fails closed
    # in the state "not started": the generic 503, and no connection of the
    # rate limiter, the directory read or the authentication account (review
    # finding m1: the rate limit store and the read step did not check the
    # budget). Nothing is changed and no challenge cookie is set.
    env = setting.env
    account = setting.member
    cursor = env.cursor
    browser = Browser()
    # The CSRF cookie needs no database, and it is fetched before the timeout
    browser.fetch_csrf()
    counters = count_login_connections(env)
    before = database_snapshot(cursor)
    monkeypatch.setenv(REQUEST_TIMEOUT_VARIABLE, str(timeout))

    response = browser.login(account.email, account.password)

    assert_generic_unavailable(response, secrets=(account.password,))
    assert total_connections(counters) == 0
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert browser.mfa_token is None

    # The control with the normal timeout: the same login works and uses all
    # three connections, so the refusal came from the missing time only
    monkeypatch.delenv(REQUEST_TIMEOUT_VARIABLE)
    repeated = browser.login(account.email, account.password)

    assert repeated.status_code == 200
    assert repeated.json() == {"status": "mfa_required"}
    assert browser.mfa_token is not None
    for counter in counters:
        assert counter.connections > 0


# 2. CONFIRMED ROLLBACK: A STATEMENT CUT BY THE BUDGET [real DB]


def test_a_lock_wait_cut_by_the_request_budget_is_a_confirmed_rollback_before_the_deadline(
    setting, monkeypatch
):
    # The request timeout is 18 s (budget 8 s, statement timeout about 6 s).
    # The fence bound is made long, so only the budget can end the wait. The
    # answer is "Service unavailable" long before the HTTP deadline, and
    # nothing was used up.
    env = setting.env
    account = setting.member
    cursor = env.cursor
    monkeypatch.setattr(password_change, "FENCE_LOCK_TIMEOUT_MS", LONG_BOUND_MS)
    browser = sign_in(env, account)
    proof = step_up(env, browser, account, "password-change")
    version_before = credential_version(env, account.user_id)
    fence_before = get_account_fence(cursor, account.user_id)
    before = database_snapshot(cursor)
    monkeypatch.setenv(REQUEST_TIMEOUT_VARIABLE, "18")
    holder = hold_account_fence(env, account.user_id)
    started = time.monotonic()
    worker = None
    pids = []
    try:
        worker = start_worker(
            PostAction(browser, PASSWORD_PATH, {"new_password": NEW_PASSWORD})
        )
        pids = wait_for_waiters(cursor, holder.backend_pid)
        # The lock is NOT released: the budget must end the wait
        join_workers([worker])
    finally:
        holder.abandon()
        if worker is not None:
            join_workers([worker])
    response = worker.finish()
    elapsed = time.monotonic() - started

    assert_generic_unavailable(response, secrets=(proof, NEW_PASSWORD))
    # Ended by the budget (about 6 s of statement time), not by the deadline
    assert elapsed < 14
    assert credential_version(env, account.user_id) == version_before
    assert env.count("step_up_proof_consumptions") == 0
    assert get_account_fence(cursor, account.user_id) == fence_before
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert_backends_gone(cursor, pids)

    # The documented resolution: the session is valid (not changed), so the
    # same request is repeated with the same proof
    monkeypatch.delenv(REQUEST_TIMEOUT_VARIABLE)
    assert browser.get(SESSION_PATH).status_code == 200
    again = browser.post(PASSWORD_PATH, {"new_password": NEW_PASSWORD})
    assert again.status_code == 204
    assert credential_version(env, account.user_id) == version_before + 1


def test_serialization_failures_that_repeat_are_a_confirmed_rollback_not_an_unknown_outcome(
    setting
):
    # [fault injection] Every attempt of the decision of a logout fails with
    # 40001 (a certain rollback). After the attempts the answer is "Service
    # unavailable": no commit was made, so nothing may say "Outcome unknown".
    env = setting.env
    account = setting.member
    cursor = env.cursor
    browser = sign_in(env, account)
    token = browser.session_token
    factory = trace_wrap(env.auth)
    env.reconfigure(auth_connect=factory)
    factory.force(SERIALIZATION_FAILURE, env.runtime.session_policy.max_issue_attempts)
    before = database_snapshot(cursor)

    response = browser.post(LOGOUT_PATH)

    assert_generic_unavailable(response, secrets=(token,))
    assert SESSION_COOKIE_NAME in browser.cookies
    assert factory.write_attempts() == env.runtime.session_policy.max_issue_attempts
    assert count_markers(cursor) == 0
    assert changed_tables(before, database_snapshot(cursor)) == []

    # The control: the next request is the normal answer
    env.reconfigure(auth_connect=env.auth)
    assert copy_of(token).get(SESSION_PATH).status_code == 200
    assert browser.post(LOGOUT_PATH).status_code == 204
    assert count_markers(cursor) == 1


# 3. A COMMIT WITH AN UNKNOWN RESULT [fault injection]
#
# The connection of the write commits for real and then fails: the database
# holds the change, the client is told "Outcome unknown", the server does not
# retry, and the client resolves the doubt as documented in design section 6.
# The unknown commits of the logout and the logout-all are in
# tests/test_session_revocation_attacks.py.


def test_an_unknown_commit_of_a_password_change_is_resolved_by_the_session_check(setting):
    env = setting.env
    account = setting.member
    cursor = env.cursor
    browser = sign_in(env, account)
    other_device = sign_in(env, account)
    proof = step_up(env, browser, account, "password-change")
    factory = CommitThenFailFactory(env.connect_credential)
    env.reconfigure(credential_connect=factory)
    version_before = credential_version(env, account.user_id)

    response = browser.post(PASSWORD_PATH, {"new_password": NEW_PASSWORD})

    assert_outcome_unknown(response, secrets=(NEW_PASSWORD, proof))
    assert SESSION_COOKIE_NAME in browser.cookies
    assert factory.commits == 1
    # The database shows the committed change, once
    assert credential_version(env, account.user_id) == version_before + 1
    assert env.count("step_up_proof_consumptions") == 1

    # The resolution: the session is dead (401), so the change was made
    env.reconfigure(credential_connect=env.connect_credential)
    assert browser.get(SESSION_PATH).status_code == 401
    assert other_device.get(SESSION_PATH).status_code == 401
    assert Browser().login(account.email, NEW_PASSWORD).status_code == 200
    assert Browser().login(account.email, account.password).status_code == 401
    # The evidence cannot be used twice, and nothing was retried
    replay = browser.post(
        PASSWORD_PATH,
        {"new_password": OTHER_NEW_PASSWORD},
        cookie_overrides={STEP_UP_COOKIE_NAME: proof},
    )
    assert replay.status_code in (401, 403)
    assert Browser().login(account.email, OTHER_NEW_PASSWORD).status_code == 401
    assert factory.commits == 1
    assert credential_version(env, account.user_id) == version_before + 1
    assert env.count("step_up_proof_consumptions") == 1


def test_an_unknown_commit_of_a_password_reset_is_resolved_by_repeating_it(setting):
    env = setting.env
    account = setting.member
    token = request_reset(env, account.email)
    factory = CommitThenFailFactory(env.connect_recovery)
    env.reconfigure(recovery_connect=factory)
    version_before = credential_version(env, account.user_id)

    response = Browser().post(
        RESET_COMPLETE_PATH, reset_body(token, account, env, NEW_PASSWORD)
    )

    assert_outcome_unknown(response, secrets=(token, NEW_PASSWORD))
    assert factory.commits == 1
    assert credential_version(env, account.user_id) == version_before + 1
    assert env.count("password_reset_consumptions") == 1

    # The resolution: a repeat is refused uniformly because the token is
    # single use, and the new password works
    env.reconfigure(recovery_connect=env.connect_recovery)
    replay = Browser().post(
        RESET_COMPLETE_PATH, reset_body(token, account, env, OTHER_NEW_PASSWORD)
    )
    assert_failed(replay)
    assert factory.commits == 1
    assert credential_version(env, account.user_id) == version_before + 1
    assert Browser().login(account.email, NEW_PASSWORD).status_code == 200
    assert Browser().login(account.email, OTHER_NEW_PASSWORD).status_code == 401
    assert Browser().login(account.email, account.password).status_code == 401


def test_an_unknown_commit_of_an_authenticator_replacement_is_resolved_by_the_session_check(
    setting
):
    env = setting.env
    account = setting.member
    browser = sign_in(env, account)
    other_device = sign_in(env, account)
    step_up(env, browser, account, "mfa-change")
    started = browser.post(MFA_REPLACE_PATH)
    assert started.status_code == 200
    new_seed = seed_of(started.json())
    # The text forms of the seed that a leak would show: the base32 text of the
    # enrollment and the hex of the bytes (the seed itself is bytes)
    seed_text = started.json()["seed_text"]
    authenticator_id = started.json()["authenticator_id"]
    code = code_at(new_seed, env.clock)
    factory = CommitThenFailFactory(env.state)
    env.reconfigure(state_connect=factory)

    response = browser.post(
        MFA_CONFIRM_PATH, {"authenticator_id": authenticator_id, "code": code}
    )

    assert_outcome_unknown(response, secrets=(code, seed_text, new_seed.hex()))
    assert SESSION_COOKIE_NAME in browser.cookies
    assert factory.commits == 1

    # The resolution: the session is dead (401), so the replacement was made
    env.reconfigure(state_connect=env.state)
    assert browser.get(SESSION_PATH).status_code == 401
    assert other_device.get(SESSION_PATH).status_code == 401
    replaced = Account(account.user_id, account.email, account.password, new_seed)
    assert sign_in(env, replaced).get(SESSION_PATH).status_code == 200
    old = Browser()
    old.login(account.email, account.password)
    env.clock.advance(timedelta(seconds=30))
    assert old.verify(code_at(account.seed, env.clock)).status_code == 401
    assert factory.commits == 1


def test_an_unknown_commit_of_a_step_up_gives_no_proof_and_a_new_request_works(setting):
    env = setting.env
    account = setting.member
    browser = sign_in(env, account)
    env.clock.advance(timedelta(seconds=30))
    code = code_at(account.seed, env.clock)
    factory = CommitThenFailFactory(env.auth)
    env.reconfigure(auth_connect=factory)

    response = browser.post(
        STEP_UP_PATH,
        {"purpose": "password-change", "password": account.password, "code": code},
    )

    assert_outcome_unknown(response, secrets=(account.password, code))
    assert STEP_UP_COOKIE_NAME not in browser.cookies
    assert factory.commits == 1
    # The proof was committed but never shown, and the TOTP step is used up
    assert env.count("step_up_proofs") == 1

    # The resolution: the person asks for a new proof with a new code. The
    # code of the used step is not accepted again.
    env.reconfigure(auth_connect=env.auth)
    same_step = post_step_up(env, browser, account, "password-change", code=code)
    assert same_step.status_code in (401, 403)
    assert STEP_UP_COOKIE_NAME not in browser.cookies
    new_proof = post_step_up(env, browser, account, "password-change")
    assert new_proof.status_code == 204
    assert STEP_UP_COOKIE_NAME in browser.cookies
    assert factory.commits == 1


def test_an_unknown_commit_of_a_recovery_code_cannot_be_used_twice(setting):
    env = setting.env
    account = setting.member
    codes = new_recovery_codes(env, account)
    challenger = start_challenge(account)
    factory = CommitThenFailFactory(env.auth)
    env.reconfigure(auth_connect=factory)

    response = challenger.post(RECOVERY_PATH, {"recovery_code": codes[0]})

    assert_outcome_unknown(response, secrets=(codes[0],))
    assert factory.commits == 1
    # The code may be burnt: the database shows its consumption, once
    assert env.count("mfa_recovery_code_consumptions") == 1

    # The resolution: the burnt code is refused uniformly (the person uses the
    # next code), and the server did not retry
    env.reconfigure(auth_connect=env.auth)
    assert_failed(start_challenge(account).post(RECOVERY_PATH, {"recovery_code": codes[0]}))
    accepted = start_challenge(account).post(RECOVERY_PATH, {"recovery_code": codes[1]})
    assert accepted.status_code == 200
    assert factory.commits == 1
    assert env.count("mfa_recovery_code_consumptions") == 2


# 4. THE COMMIT SUCCEEDED BUT THE RESPONSE IS LOST [fault injection]


def test_a_lost_response_after_a_commit_is_resolved_by_the_same_checks(setting):
    # The commit of a logout-all is made and its answer is lost (the failure of
    # the connection after the commit is the same event for the client). The
    # check GET /auth/session answers 401 (done) and the repeated request is a
    # clear refusal, not a second effect.
    env = setting.env
    account = setting.member
    cursor = env.cursor
    browser = sign_in(env, account)
    other_device = sign_in(env, account)
    token = browser.session_token
    factory = CommitThenFailOnNthFactory(env.state, 2)
    env.reconfigure(state_connect=factory)
    generation_before = scalar(
        cursor,
        "SELECT MAX(auth_generation) FROM account_auth_state WHERE user_id = %s",
        (account.user_id,),
    )

    response = browser.post(LOGOUT_ALL_PATH)

    assert_outcome_unknown(response, secrets=(token,))
    assert factory.commits == 1
    assert factory.connections == 2
    env.reconfigure(state_connect=env.state)
    assert copy_of(token).get(SESSION_PATH).status_code == 401
    assert other_device.get(SESSION_PATH).status_code == 401
    assert scalar(
        cursor,
        "SELECT MAX(auth_generation) FROM account_auth_state WHERE user_id = %s",
        (account.user_id,),
    ) == generation_before + 1
    # The repeat is the 401 of a dead session: no second generation
    assert browser.post(LOGOUT_ALL_PATH).status_code == 401
    assert scalar(
        cursor,
        "SELECT MAX(auth_generation) FROM account_auth_state WHERE user_id = %s",
        (account.user_id,),
    ) == generation_before + 1


# 5. THE HTTP DEADLINE [fault injection: a thread that the deadline abandons]
#
# The production budget ends 10 s before the HTTP deadline, so a thread that
# still works when the deadline passes is an unusual case (a stalled network
# call, a lost wakeup). The deadline then expires the budget: the thread sends
# no new statement and no COMMIT. The tests make the case with a budget that is
# longer than the deadline (long_budget) and a real database thread that the
# deadline abandons. The thread is a daemon thread of its own: the executor of
# the event loop is no choice, because the TestClient shuts its loop down after
# every request with shutdown_default_executor(), which joins the threads of the
# executor, so the request would only return after the job had ended.


class DatabaseJob:
    # The database work of one request. It runs in a daemon thread of its own,
    # in the context of the request (the budget of the middleware), like the
    # worker threads of the real application.
    #
    # mode "lock": the work waits for the account fence that a test holds and
    # then writes the revocation marker of the session.
    # mode "gate": the work writes the marker and then waits for the gate (a
    # thread event, no database lock) before it asks for the commit.
    def __init__(self, connect, user_id, digest, mode):
        self.connect = connect
        self.user_id = user_id
        self.digest = digest
        self.mode = mode
        self.gate = threading.Event()
        self.written = threading.Event()
        self.done = threading.Event()
        self.outcome = None
        self.backend_pid = None

    def work(self, cursor):
        cursor.execute("SELECT pg_backend_pid()")
        self.backend_pid = cursor.fetchone()[0]
        set_local_lock_timeout(cursor, LONG_BOUND_MS)
        if self.mode == "lock":
            bump_account_fence(cursor, self.user_id)
            revoke_session_by_digest(cursor, self.digest)
            self.written.set()
            return (True, True)
        revoke_session_by_digest(cursor, self.digest)
        self.written.set()
        self.gate.wait(WAIT_SECONDS)
        return (True, True)

    def execute(self):
        try:
            try:
                value = session_service._run_with_retries(self.connect, self.work, 3)
                self.outcome = ("ok", value)
            except SessionUnavailableError as error:
                self.outcome = ("unavailable", error.code)
        finally:
            self.done.set()


def finish_future(future, error):
    # Runs in the thread of the event loop. The future is done already when the
    # HTTP deadline cancelled the request, and then nothing is set.
    if future.done():
        return
    if error is None:
        future.set_result(None)
    else:
        future.set_exception(error)


def run_job_in_thread(job, context, loop, finished):
    # The body of the job thread: the job in the copied context of the request,
    # then the report to the event loop of the request
    error = None
    try:
        context.run(job.execute)
    except Exception as raised:
        error = raised
    try:
        loop.call_soon_threadsafe(finish_future, finished, error)
    except RuntimeError:
        # The event loop of the request is closed: nobody waits for the job
        pass


class DatabaseApplication:
    # An ASGI application whose request runs a DatabaseJob in a daemon thread
    # of its own, with a copy of the current context (the budget of the
    # middleware). The loop never joins this thread, so the request ends at the
    # HTTP deadline while the thread still works.
    def __init__(self, job):
        self.job = job

    async def __call__(self, scope, receive, send):
        loop = asyncio.get_running_loop()
        finished = loop.create_future()
        # The copy is made inside the request, so it holds the budget
        context = contextvars.copy_context()
        thread = threading.Thread(
            target=run_job_in_thread,
            args=(self.job, context, loop, finished),
            daemon=True,
        )
        thread.start()
        await finished
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})


def make_job_client(job):
    return TestClient(HttpSecurityMiddleware(DatabaseApplication(job)))


@pytest.mark.parametrize(
    "method, expected_detail",
    [("post", "Outcome unknown"), ("get", "Service unavailable")],
)
def test_the_deadline_on_a_blocked_database_thread_expires_the_budget_and_nothing_is_written(
    setting, monkeypatch, method, expected_detail
):
    # [fault injection + real DB] The thread waits for a real lock when the
    # HTTP deadline passes. The answer depends on the method only: an unsafe
    # request may have been committed (unknown), a safe one changed nothing.
    # When the lock is released the thread finds the budget expired: it sends
    # no statement, nothing is committed, and its backend disappears.
    env = setting.env
    account = setting.member
    cursor = env.cursor
    browser = sign_in(env, account)
    token = browser.session_token
    digest = hash_token(token, purpose="session")
    job = DatabaseJob(env.auth, account.user_id, digest, "lock")
    fence_before = get_account_fence(cursor, account.user_id)
    before = database_snapshot(cursor)
    monkeypatch.setattr(http_security, "get_request_budget_seconds", long_budget)
    monkeypatch.setenv(REQUEST_TIMEOUT_VARIABLE, "3")
    client = make_job_client(job)
    holder = hold_account_fence(env, account.user_id)
    pids = []
    try:
        response = getattr(client, method)("/anything")

        assert response.status_code == 503
        assert response.json() == {"detail": expected_detail}
        # The thread is still blocked on the real lock: the deadline does not
        # stop a database thread, it only expires the budget
        pids = wait_for_waiters(cursor, holder.backend_pid)
        assert job.done.is_set() is False
    finally:
        holder.abandon()
        # The thread always ends: the lock is gone, and the budget is expired
        job.done.wait(WAIT_SECONDS)
    assert job.done.wait(WAIT_SECONDS) is True

    # The budget was expired: the write after the wait was refused
    assert job.outcome == ("unavailable", session_service.UNAVAILABLE_BUDGET)
    assert job.written.is_set() is False
    assert count_markers(cursor) == 0
    assert get_account_fence(cursor, account.user_id) == fence_before
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert_backends_gone(cursor, pids)
    monkeypatch.delenv(REQUEST_TIMEOUT_VARIABLE)
    assert copy_of(token).get(SESSION_PATH).status_code == 200


def test_the_deadline_before_the_commit_rolls_back_and_the_evidence_stays_unused(
    setting, monkeypatch
):
    # [fault injection + real DB] The thread has written the revocation marker
    # and waits (no database lock) when the deadline passes. The commit is not
    # sent: the marker never becomes visible.
    env = setting.env
    account = setting.member
    cursor = env.cursor
    browser = sign_in(env, account)
    token = browser.session_token
    digest = hash_token(token, purpose="session")
    job = DatabaseJob(env.auth, account.user_id, digest, "gate")
    before = database_snapshot(cursor)
    monkeypatch.setattr(http_security, "get_request_budget_seconds", long_budget)
    monkeypatch.setenv(REQUEST_TIMEOUT_VARIABLE, "3")
    client = make_job_client(job)
    response = None
    try:
        response = client.post("/anything")

        assert response.status_code == 503
        assert response.json() == {"detail": "Outcome unknown"}
        assert job.written.wait(WAIT_SECONDS) is True
        # The marker is written in an open transaction and is not visible
        assert count_markers(cursor) == 0
        assert job.done.is_set() is False
    finally:
        job.gate.set()
        # The thread always ends: the gate is open
        job.done.wait(WAIT_SECONDS)
    assert job.done.wait(WAIT_SECONDS) is True

    assert job.outcome == ("unavailable", session_service.UNAVAILABLE_BUDGET)
    assert count_markers(cursor) == 0
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert_backends_gone(cursor, [job.backend_pid])
    monkeypatch.delenv(REQUEST_TIMEOUT_VARIABLE)
    assert copy_of(token).get(SESSION_PATH).status_code == 200
    # The same revocation with a budget that lasts is committed
    assert browser.post(LOGOUT_PATH).status_code == 204
    assert count_markers(cursor) == 1


# The same deadline with the REAL threadpool of the application (review finding
# m4). The tests above run the database job in a daemon thread that copies the
# context itself. Here a SYNCHRONOUS endpoint of a small FastAPI application runs
# the job: FastAPI hands it to an anyio worker thread, and anyio copies the
# context of the request into that thread, so the worker sees the budget object
# of the middleware exactly like a real business endpoint does.
#
# What really happens (checked, not assumed): the worker thread is not shielded
# from the deadline. asyncio.wait_for of the middleware cancels the request
# task, the answer is sent at the deadline, and the worker keeps running until
# it is released. The middleware has ended the budget by then, so the
# next statement or the COMMIT of the worker is refused.


def make_threadpool_application(job, budgets):
    # The endpoint is a plain (synchronous) function, so FastAPI runs it in the
    # anyio threadpool. It records the budget that it sees in its own thread.
    application = FastAPI()

    def run_job():
        budgets.append(get_current_budget())
        job.execute()
        return Response(status_code=204)

    application.add_api_route("/anything", run_job, methods=["GET", "POST"])
    return application


@pytest.mark.parametrize(
    "method, expected_detail",
    [("post", "Outcome unknown"), ("get", "Service unavailable")],
)
def test_the_deadline_expires_the_budget_of_a_worker_of_the_real_threadpool_and_nothing_is_written(
    setting, monkeypatch, method, expected_detail
):
    # [fault injection + real DB] The worker waits for a real lock when the
    # HTTP deadline passes. The answer is sent at the deadline (by the method
    # only). The lock is released after that: the worker finds the budget
    # expired, sends no new statement, nothing is committed, its backend goes.
    env = setting.env
    account = setting.member
    cursor = env.cursor
    browser = sign_in(env, account)
    token = browser.session_token
    digest = hash_token(token, purpose="session")
    job = DatabaseJob(env.auth, account.user_id, digest, "lock")
    budgets = []
    fence_before = get_account_fence(cursor, account.user_id)
    before = database_snapshot(cursor)
    monkeypatch.setattr(http_security, "get_request_budget_seconds", long_budget)
    monkeypatch.setenv(REQUEST_TIMEOUT_VARIABLE, "2")
    client = TestClient(HttpSecurityMiddleware(make_threadpool_application(job, budgets)))
    holder = hold_account_fence(env, account.user_id)
    # The bound of the test: the lock is released at the latest after
    # WAIT_SECONDS, so no thread can keep the test or the process waiting
    watchdog = threading.Timer(WAIT_SECONDS, holder.abandon)
    watchdog.daemon = True
    pids = []
    try:
        watchdog.start()
        response = getattr(client, method)("/anything")

        assert response.status_code == 503
        assert response.json() == {"detail": expected_detail}
        # The worker saw the budget of the middleware, and the middleware
        # ended it: the same object
        assert len(budgets) == 1
        assert budgets[0] is not None
        assert budgets[0].remaining_ms() == 0
        # The worker is still blocked on the real lock: the deadline does not
        # stop a database thread, it only ends the budget
        pids = wait_for_waiters(cursor, holder.backend_pid)
        assert job.done.is_set() is False
    finally:
        watchdog.cancel()
        # The release comes after the deadline: the lock is gone and the
        # budget is expired
        holder.abandon()
        job.done.wait(WAIT_SECONDS)
    assert job.done.wait(WAIT_SECONDS) is True

    # The statement after the wait was refused with the budget code
    assert job.outcome == ("unavailable", session_service.UNAVAILABLE_BUDGET)
    assert job.written.is_set() is False
    assert count_markers(cursor) == 0
    assert get_account_fence(cursor, account.user_id) == fence_before
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert_backends_gone(cursor, pids)
    monkeypatch.delenv(REQUEST_TIMEOUT_VARIABLE)
    assert copy_of(token).get(SESSION_PATH).status_code == 200


def test_the_deadline_stops_the_commit_of_a_worker_of_the_real_threadpool(setting, monkeypatch):
    # [fault injection + real DB] The worker has written the revocation marker
    # and waits (no database lock) when the deadline passes. When it goes on it
    # finds the budget expired: no COMMIT is sent, the marker never becomes
    # visible, and the answer of the request was "Outcome unknown".
    env = setting.env
    account = setting.member
    cursor = env.cursor
    browser = sign_in(env, account)
    token = browser.session_token
    digest = hash_token(token, purpose="session")
    job = DatabaseJob(env.auth, account.user_id, digest, "gate")
    budgets = []
    before = database_snapshot(cursor)
    monkeypatch.setattr(http_security, "get_request_budget_seconds", long_budget)
    monkeypatch.setenv(REQUEST_TIMEOUT_VARIABLE, "2")
    client = TestClient(HttpSecurityMiddleware(make_threadpool_application(job, budgets)))
    try:
        response = client.post("/anything")

        assert response.status_code == 503
        assert response.json() == {"detail": "Outcome unknown"}
        assert len(budgets) == 1
        assert budgets[0] is not None
        assert budgets[0].remaining_ms() == 0
        assert job.written.wait(WAIT_SECONDS) is True
        # The marker is written in an open transaction and is not visible
        assert count_markers(cursor) == 0
        assert job.done.is_set() is False
    finally:
        job.gate.set()
        # The worker always ends: the gate is open
        job.done.wait(WAIT_SECONDS)
    assert job.done.wait(WAIT_SECONDS) is True

    assert job.outcome == ("unavailable", session_service.UNAVAILABLE_BUDGET)
    assert count_markers(cursor) == 0
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert_backends_gone(cursor, [job.backend_pid])
    monkeypatch.delenv(REQUEST_TIMEOUT_VARIABLE)
    assert copy_of(token).get(SESSION_PATH).status_code == 200
    # The same revocation with a budget that lasts is committed
    assert browser.post(LOGOUT_PATH).status_code == 204
    assert count_markers(cursor) == 1


def test_a_deadline_without_a_database_thread_is_the_method_dependent_answer(monkeypatch):
    # The control without any database work: the answer is by the method only
    monkeypatch.setenv(REQUEST_TIMEOUT_VARIABLE, "1")

    class NeverAnswers:
        async def __call__(self, scope, receive, send):
            await asyncio.sleep(WAIT_SECONDS)

    client = TestClient(HttpSecurityMiddleware(NeverAnswers()))

    posted = client.post("/anything")
    got = client.get("/anything")

    assert posted.status_code == 503
    assert posted.json() == {"detail": "Outcome unknown"}
    assert got.status_code == 503
    assert got.json() == {"detail": "Service unavailable"}


# 6. THE CLIENT DISCONNECTS [real DB]


class DisconnectingClient:
    # An ASGI client that sends its request and is gone at once: the first
    # receive() is the request, every later one is the disconnect. What the
    # application sends back is only kept.
    def __init__(self):
        self.receives = 0
        self.messages = []

    async def receive(self):
        self.receives = self.receives + 1
        if self.receives == 1:
            return {"type": "http.request", "body": b"", "more_body": False}
        return {"type": "http.disconnect"}

    async def send(self, message):
        self.messages.append(message)


def make_logout_scope(browser):
    pairs = []
    for name in browser.cookies:
        pairs.append(name + "=" + browser.cookies[name])
    headers = [
        (b"host", b"testserver"),
        (b"origin", ORIGIN.encode("ascii")),
        (b"cookie", "; ".join(pairs).encode("ascii")),
        (CSRF_HEADER.encode("ascii"), browser.cookies[CSRF_COOKIE_NAME].encode("ascii")),
        (b"content-length", b"0"),
    ]
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": LOGOUT_PATH,
        "raw_path": LOGOUT_PATH.encode("ascii"),
        "query_string": b"",
        "root_path": "",
        "headers": headers,
        "client": DEFAULT_ADDRESS,
        "server": ("testserver", 443),
    }


def wait_for_markers(cursor, expected):
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        if count_markers(cursor) == expected:
            return True
        time.sleep(0.02)
    return False


def test_a_client_that_disconnects_does_not_stop_the_revocation(setting):
    # The disconnect is not a cancellation of the work (state 5): the logout
    # runs to its end, both phases, and the database shows it as a whole.
    env = setting.env
    account = setting.member
    cursor = env.cursor
    browser = sign_in(env, account)
    token = browser.session_token
    browser.get(SESSION_PATH)
    fence_before = get_account_fence(cursor, account.user_id)
    client = DisconnectingClient()
    scope = make_logout_scope(browser)

    asyncio.run(app(scope, client.receive, client.send))

    assert wait_for_markers(cursor, 1) is True
    # Both phases ran: the marker and the fence of the drain
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        if get_account_fence(cursor, account.user_id) == fence_before + 1:
            break
        time.sleep(0.02)
    assert get_account_fence(cursor, account.user_id) == fence_before + 1
    assert copy_of(token).get(SESSION_PATH).status_code == 401
    # The client resolves its doubt by repeating the logout
    assert copy_of(token).post(LOGOUT_PATH).status_code == 204
    assert count_markers(cursor) == 1


# 7. NO SQL, SQLSTATE, TOKEN OR DIGEST IN A BODY OR A LOG [real DB]

FORBIDDEN_LOG_FRAGMENTS = (
    "55P03",
    "57014",
    "40001",
    "40P01",
    "INSERT INTO",
    "UPDATE account_fences",
    "session_revocations",
    "set_config",
    "statement_timeout",
)


def test_the_new_failure_answers_show_no_sql_sqlstate_token_or_digest(setting, monkeypatch, caplog):
    env = setting.env
    account = setting.member
    cursor = env.cursor
    monkeypatch.setattr(session_service, "FENCE_LOCK_TIMEOUT_MS", SHORT_BOUND_MS)
    browser = sign_in(env, account)
    token = browser.session_token
    session_id = get_session_id(cursor, token)
    digest = hash_token(token, purpose="session")
    secrets = {
        "session token": token,
        "session digest hex": digest.hex(),
        "new password": NEW_PASSWORD,
    }
    caplog.set_level("INFO")

    # 1. A lock timeout (a confirmed rollback): "Service unavailable"
    holder = RowLockHolder(
        env, "INSERT INTO session_revocations (session_id) VALUES (%s)", (session_id,)
    )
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
    unavailable = worker.finish()
    assert_generic_unavailable(unavailable, secrets=(token,))
    assert_backends_gone(cursor, pids)

    # 2. An unknown commit: "Outcome unknown"
    factory = CommitThenFailOnNthFactory(env.auth, 2)
    env.reconfigure(auth_connect=factory)
    unknown = browser.post(LOGOUT_PATH)
    assert_outcome_unknown(unknown, secrets=(token,))
    env.reconfigure(auth_connect=env.auth)

    # 3. A request that had no time at all: "Service unavailable"
    other = sign_in(env, account)
    other_token = other.session_token
    secrets["other session token"] = other_token
    monkeypatch.setenv(REQUEST_TIMEOUT_VARIABLE, "1")
    refused = other.post(LOGOUT_PATH)
    assert_generic_unavailable(refused, secrets=(other_token,))
    monkeypatch.delenv(REQUEST_TIMEOUT_VARIABLE)

    # No secret in any body or header, in the log, or in the database in clear
    for response in (unavailable, unknown, refused):
        assert response_hits(response, secrets) == []
        body = response.text
        for fragment in FORBIDDEN_LOG_FRAGMENTS:
            assert fragment not in body
    assert log_hits(caplog, secrets) == []
    for fragment in FORBIDDEN_LOG_FRAGMENTS:
        assert fragment not in caplog.text


# 8. A DRIVER ERROR OF A BUSINESS ROUTE [fault injection on a real connection]
#
# Review finding M1, contract updated to run_protected_transaction (N1,
# security A approved option B). The business services run every write as one
# unit of work in run_protected_transaction, which commits once:
#
# - a driver error at a statement (OperationalError and its subclasses) is a
#   certain rollback: nothing was committed, the answer is "Service
#   unavailable" also for an unsafe method;
# - a definite conflict (40001, 40P01) at a statement or at the COMMIT runs the
#   whole unit again on a new connection; the answer of the second attempt is
#   the answer, and the effect is written once; when the attempts are used up
#   the answer is "Service unavailable" and nothing is written;
# - any other failure at the COMMIT (also an InterfaceError, which is a
#   psycopg.Error) is "Outcome unknown", never retried, logged as
#   CommitUnknownError;
# - an InterfaceError at a statement is not a certain rollback for the runner
#   and comes through unchanged: an unsafe request answers "Outcome unknown"
#   (the same contrast as in section 9).
# A safe request changes nothing: "Service unavailable". Only the class name is
# logged, never the message, a SQL text or a SQLSTATE.
#
# The tests use the REAL application and a real business route. The connection
# of the business service is a real connection of the application account that
# a wrapper makes fail on purpose: a statement that raises the error before it
# runs, a COMMIT that is made for real and then raises, or a COMMIT that raises
# before anything is committed. A definite conflict is never reported for a
# COMMIT that was applied, so it is injected only before the COMMIT.

# The service module of the visit notes: its get_postgres_connection is the
# connection of the notes routes
NOTES_MODULE = "carelog.services.visit_notes"

NOTE_CONTENT = "A note that the driver error tests write"

# The message of every injected error. It holds what must never reach a body or
# a log: a marker, SQL text, a SQLSTATE and a setting name.
DRIVER_DETAIL = (
    "synthetic driver detail 7391 INSERT INTO visit_notes SQLSTATE 40P01 statement_timeout"
)

COMMIT_FAILS_AFTER = "after"
COMMIT_FAILS_BEFORE = "before"

NOTE_INSERT_FRAGMENT = "INSERT INTO visit_notes"

# The driver errors of a read (a safe request): every class is answered alike.
DRIVER_ERRORS = [
    pytest.param(psycopg.OperationalError, id="OperationalError"),
    pytest.param(psycopg.InterfaceError, id="InterfaceError"),
    pytest.param(psycopg.errors.SerializationFailure, id="SerializationFailure"),
    pytest.param(psycopg.errors.DeadlockDetected, id="DeadlockDetected"),
    pytest.param(psycopg.errors.QueryCanceled, id="QueryCanceled"),
]

# The statement errors of a business write that end in a certain rollback. The
# second value says whether the runner retries them.
BUSINESS_ROLLBACK_ERRORS = [
    pytest.param(psycopg.OperationalError, False, id="OperationalError"),
    pytest.param(psycopg.errors.QueryCanceled, False, id="QueryCanceled"),
    pytest.param(psycopg.errors.SerializationFailure, True, id="SerializationFailure"),
    pytest.param(psycopg.errors.DeadlockDetected, True, id="DeadlockDetected"),
]

BUSINESS_CONFLICT_ERRORS = [
    pytest.param(psycopg.errors.SerializationFailure, id="SerializationFailure"),
    pytest.param(psycopg.errors.DeadlockDetected, id="DeadlockDetected"),
]

# The failures of a COMMIT whose result the server cannot know.
UNKNOWN_COMMIT_ERRORS = [
    pytest.param(psycopg.OperationalError, id="OperationalError"),
    pytest.param(psycopg.InterfaceError, id="InterfaceError"),
    pytest.param(psycopg.errors.QueryCanceled, id="QueryCanceled"),
]


class DriverFaultCursor:
    # Delegates to a real cursor. A statement whose text holds the fragment of
    # the fault raises the driver error instead of running.
    def __init__(self, cursor, fault):
        self._cursor = cursor
        self._fault = fault

    def execute(self, query, params=None, **keywords):
        if self._fault.statement_fails(str(query)):
            raise self._fault.make_error()
        return self._cursor.execute(query, params, **keywords)

    def __enter__(self):
        return self

    def __exit__(self, error_type, error, traceback):
        self._cursor.close()
        return False

    def __getattr__(self, name):
        return getattr(self._cursor, name)


class DriverFaultConnection:
    # Delegates to a real connection. commit() follows the commit mode of the
    # fault: without a mode, or when the fault may fail no more, it is a plain
    # commit.
    def __init__(self, connection, fault):
        self._connection = connection
        self._fault = fault

    def cursor(self, *arguments, **keywords):
        return DriverFaultCursor(
            self._connection.cursor(*arguments, **keywords), self._fault
        )

    def commit(self):
        mode = self._fault.commit_mode
        if not self._fault.may_fail():
            mode = None
        if mode == COMMIT_FAILS_BEFORE:
            # The error comes before the COMMIT is applied: nothing is saved
            raise self._fault.make_error()
        self._connection.commit()
        self._fault.commits += 1
        if mode == COMMIT_FAILS_AFTER:
            # The COMMIT is applied for real and the caller cannot know it
            raise self._fault.make_error()

    def __getattr__(self, name):
        return getattr(self._connection, name)


class DriverFault:
    # A connection factory of the application account. commits counts the
    # COMMITs that were applied, connections the connections that were opened
    # (a retry opens a new one) and failures the errors that were raised.
    # fail_limit is the number of errors the fault raises at most; None means
    # every time.
    def __init__(
        self, connect, error_type, statement_fragment=None, commit_mode=None, fail_limit=None
    ):
        self.connect = connect
        self.error_type = error_type
        self.statement_fragment = statement_fragment
        self.commit_mode = commit_mode
        self.fail_limit = fail_limit
        self.commits = 0
        self.connections = 0
        self.failures = 0

    def __call__(self):
        self.connections += 1
        return DriverFaultConnection(self.connect(), self)

    def may_fail(self):
        if self.fail_limit is None:
            return True
        return self.failures < self.fail_limit

    def statement_fails(self, text):
        if self.statement_fragment is None:
            return False
        if self.statement_fragment not in text:
            return False
        return self.may_fail()

    def make_error(self):
        self.failures += 1
        return self.error_type(DRIVER_DETAIL)


class NoteScene:
    # The worker of organization A and the notes of one of the visits of that
    # worker, through the real routes
    def __init__(self, world):
        self.env = world.env
        self.org = world.org["A"]
        self.visit_id = world.ids["A"]["visit"]
        self.browser = world.browser("worker_a")
        self.path = "/api/v1/visits/" + str(self.visit_id) + "/notes"

    def count_notes(self):
        return scalar(
            self.env.cursor,
            "SELECT COUNT(*) FROM visit_notes WHERE visit_id = %s AND content = %s",
            (self.visit_id, NOTE_CONTENT),
        )

    def post_note(self):
        return self.browser.post(self.path, {"content": NOTE_CONTENT}, org=self.org)

    def list_notes(self):
        return self.browser.get(self.path, org=self.org)

    def install_fault(self, monkeypatch, fault):
        monkeypatch.setattr(NOTES_MODULE + ".get_postgres_connection", fault)

    def remove_fault(self, monkeypatch):
        monkeypatch.setattr(NOTES_MODULE + ".get_postgres_connection", self.env.connect_app)


def assert_only_the_class_name_is_logged(caplog, error_type):
    # The handler logs one line with the class name. The message of the error,
    # SQL text, a SQLSTATE and the note are in no log record.
    lines = []
    for record in caplog.records:
        if record.name == "carelog.api.errors":
            lines.append(record.getMessage())
    assert lines == ["Request failed: " + error_type.__name__]
    secrets = {"driver detail": DRIVER_DETAIL, "note": NOTE_CONTENT}
    assert log_hits(caplog, secrets) == []
    for record in caplog.records:
        text = record.getMessage()
        for fragment in FORBIDDEN_LOG_FRAGMENTS:
            assert fragment not in text


def assert_nothing_is_logged_by_the_handlers(caplog):
    # A request that succeeded after a retry logs no failure, and no log
    # record holds the driver detail, the note, SQL text or a SQLSTATE.
    lines = []
    for record in caplog.records:
        if record.name == "carelog.api.errors":
            lines.append(record.getMessage())
    assert lines == []
    secrets = {"driver detail": DRIVER_DETAIL, "note": NOTE_CONTENT}
    assert log_hits(caplog, secrets) == []
    for record in caplog.records:
        text = record.getMessage()
        for fragment in FORBIDDEN_LOG_FRAGMENTS:
            assert fragment not in text


def get_business_attempts(retried):
    if retried:
        return authorization.DEFAULT_ATTEMPTS
    return 1


@pytest.mark.parametrize("error_type", UNKNOWN_COMMIT_ERRORS)
def test_an_unsafe_business_route_whose_commit_was_made_and_then_failed_is_outcome_unknown(
    world, monkeypatch, caplog, error_type
):
    # [fault injection] The COMMIT of the note is applied for real and then the
    # driver raises: the server cannot know the result, and says so. The row IS
    # in the database, once, and the server did not retry.
    scene = NoteScene(world)
    fault = DriverFault(scene.env.connect_app, error_type, commit_mode=COMMIT_FAILS_AFTER)
    scene.install_fault(monkeypatch, fault)
    caplog.set_level("INFO")
    assert scene.count_notes() == 0
    caplog.clear()

    response = scene.post_note()

    assert_outcome_unknown(response, secrets=(NOTE_CONTENT, DRIVER_DETAIL))
    assert_no_store(response)
    assert fault.commits == 1
    assert fault.connections == 1
    assert fault.failures == 1
    assert scene.count_notes() == 1
    assert_only_the_class_name_is_logged(caplog, authorization.CommitUnknownError)

    # The documented resolution: the client reads before it repeats, and finds
    # the note once
    scene.remove_fault(monkeypatch)
    listed = scene.list_notes()
    assert listed.status_code == 200
    contents = []
    for note in listed.json():
        contents.append(note["content"])
    assert contents.count(NOTE_CONTENT) == 1


@pytest.mark.parametrize("error_type, retried", BUSINESS_ROLLBACK_ERRORS)
def test_an_unsafe_business_route_with_a_statement_error_is_service_unavailable_and_saves_nothing(
    world, monkeypatch, caplog, error_type, retried
):
    # [fault injection] The INSERT of the note fails with the driver error in
    # every attempt, after the fence of the membership was written. Everything
    # is rolled back: a certain rollback, so "Service unavailable". A definite
    # conflict is retried until the attempts are used up.
    scene = NoteScene(world)
    cursor = scene.env.cursor
    attempts = get_business_attempts(retried)
    fault = DriverFault(scene.env.connect_app, error_type, statement_fragment=NOTE_INSERT_FRAGMENT)
    scene.install_fault(monkeypatch, fault)
    caplog.set_level("INFO")
    before = database_snapshot(cursor)
    caplog.clear()

    response = scene.post_note()

    assert_generic_unavailable(response, secrets=(NOTE_CONTENT, DRIVER_DETAIL))
    assert_no_store(response)
    assert fault.failures == attempts
    assert fault.connections == attempts
    assert fault.commits == 0
    assert scene.count_notes() == 0
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert_only_the_class_name_is_logged(caplog, TransactionRolledBackError)

    # The same request without the fault is the normal answer: one note
    scene.remove_fault(monkeypatch)
    assert scene.post_note().status_code == 201
    assert scene.count_notes() == 1


def test_an_interface_error_of_an_unsafe_business_route_is_still_outcome_unknown(
    world, monkeypatch, caplog
):
    # [fault injection] The contrast: an InterfaceError (a broken connection
    # object) at a statement is not a certain rollback for the runner and comes
    # through unchanged, so an unsafe request answers "Outcome unknown". Nothing
    # was committed.
    scene = NoteScene(world)
    cursor = scene.env.cursor
    fault = DriverFault(
        scene.env.connect_app, psycopg.InterfaceError, statement_fragment=NOTE_INSERT_FRAGMENT
    )
    scene.install_fault(monkeypatch, fault)
    caplog.set_level("INFO")
    before = database_snapshot(cursor)
    caplog.clear()

    response = scene.post_note()

    assert_outcome_unknown(response, secrets=(NOTE_CONTENT, DRIVER_DETAIL))
    assert_no_store(response)
    assert fault.failures == 1
    assert fault.connections == 1
    assert fault.commits == 0
    assert scene.count_notes() == 0
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert_only_the_class_name_is_logged(caplog, psycopg.InterfaceError)


@pytest.mark.parametrize("error_type", BUSINESS_CONFLICT_ERRORS)
def test_a_definite_conflict_of_a_business_statement_is_retried_and_saved_once(
    world, monkeypatch, caplog, error_type
):
    # [fault injection] The INSERT of the note fails once with a definite
    # conflict. The runner runs the whole unit again on a new connection: the
    # answer of the second attempt is the answer, and the note is saved once.
    scene = NoteScene(world)
    fault = DriverFault(
        scene.env.connect_app,
        error_type,
        statement_fragment=NOTE_INSERT_FRAGMENT,
        fail_limit=1,
    )
    scene.install_fault(monkeypatch, fault)
    caplog.set_level("INFO")
    assert scene.count_notes() == 0
    caplog.clear()

    response = scene.post_note()

    assert response.status_code == 201
    assert DRIVER_DETAIL not in response.text
    assert fault.failures == 1
    assert fault.connections == 2
    assert fault.commits == 1
    assert scene.count_notes() == 1
    assert_nothing_is_logged_by_the_handlers(caplog)


@pytest.mark.parametrize("error_type", BUSINESS_CONFLICT_ERRORS)
def test_a_definite_conflict_at_the_commit_of_a_business_route_is_retried_and_saved_once(
    world, monkeypatch, caplog, error_type
):
    # [fault injection] The first COMMIT is refused with a definite conflict
    # before anything is applied. The unit runs again and its COMMIT succeeds:
    # one note, one applied COMMIT, two connections.
    scene = NoteScene(world)
    fault = DriverFault(
        scene.env.connect_app, error_type, commit_mode=COMMIT_FAILS_BEFORE, fail_limit=1
    )
    scene.install_fault(monkeypatch, fault)
    caplog.set_level("INFO")
    assert scene.count_notes() == 0
    caplog.clear()

    response = scene.post_note()

    assert response.status_code == 201
    assert DRIVER_DETAIL not in response.text
    assert fault.failures == 1
    assert fault.connections == 2
    assert fault.commits == 1
    assert scene.count_notes() == 1
    assert_nothing_is_logged_by_the_handlers(caplog)


@pytest.mark.parametrize("error_type", BUSINESS_CONFLICT_ERRORS)
def test_an_unsafe_business_route_whose_commit_conflicts_on_every_attempt_is_service_unavailable(
    world, monkeypatch, caplog, error_type
):
    # [fault injection] Every COMMIT is refused with a definite conflict before
    # anything is applied. When the attempts are used up the answer is the
    # fixed "Service unavailable", and nothing of any attempt stays.
    scene = NoteScene(world)
    cursor = scene.env.cursor
    fault = DriverFault(scene.env.connect_app, error_type, commit_mode=COMMIT_FAILS_BEFORE)
    scene.install_fault(monkeypatch, fault)
    caplog.set_level("INFO")
    before = database_snapshot(cursor)
    caplog.clear()

    response = scene.post_note()

    assert_generic_unavailable(response, secrets=(NOTE_CONTENT, DRIVER_DETAIL))
    assert_no_store(response)
    assert fault.connections == authorization.DEFAULT_ATTEMPTS
    assert fault.failures == authorization.DEFAULT_ATTEMPTS
    assert fault.commits == 0
    assert scene.count_notes() == 0
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert_only_the_class_name_is_logged(caplog, TransactionRolledBackError)


@pytest.mark.parametrize(
    "error_type",
    [
        pytest.param(psycopg.OperationalError, id="OperationalError"),
        pytest.param(psycopg.InterfaceError, id="InterfaceError"),
    ],
)
def test_an_unsafe_business_route_whose_commit_fails_before_it_is_applied_is_also_outcome_unknown(
    world, monkeypatch, caplog, error_type
):
    # [fault injection] The driver raises at the COMMIT and nothing was
    # applied. The answer is the same as for a COMMIT that was applied: the
    # server cannot tell the two apart, so the client resolves. No retry.
    scene = NoteScene(world)
    cursor = scene.env.cursor
    fault = DriverFault(scene.env.connect_app, error_type, commit_mode=COMMIT_FAILS_BEFORE)
    scene.install_fault(monkeypatch, fault)
    caplog.set_level("INFO")
    before = database_snapshot(cursor)
    caplog.clear()

    response = scene.post_note()

    assert_outcome_unknown(response, secrets=(NOTE_CONTENT, DRIVER_DETAIL))
    assert_no_store(response)
    assert fault.commits == 0
    assert fault.connections == 1
    assert fault.failures == 1
    assert scene.count_notes() == 0
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert_only_the_class_name_is_logged(caplog, authorization.CommitUnknownError)


@pytest.mark.parametrize("error_type", DRIVER_ERRORS)
def test_a_safe_business_route_with_a_driver_error_is_service_unavailable(
    world, monkeypatch, caplog, error_type
):
    # [fault injection] The read of the notes fails with the driver error. A GET
    # changes nothing, so the client may repeat it: "Service unavailable".
    scene = NoteScene(world)
    cursor = scene.env.cursor
    fault = DriverFault(
        scene.env.connect_app, error_type, statement_fragment="FROM visit_notes AS n"
    )
    scene.install_fault(monkeypatch, fault)
    caplog.set_level("INFO")
    before = database_snapshot(cursor)
    caplog.clear()

    response = scene.list_notes()

    assert_generic_unavailable(response, secrets=(DRIVER_DETAIL,))
    assert_no_store(response)
    assert fault.failures == 1
    assert fault.commits == 0
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert_only_the_class_name_is_logged(caplog, error_type)

    # The control: the same read without the fault is the normal answer
    scene.remove_fault(monkeypatch)
    assert scene.list_notes().status_code == 200


# One real route of every unsafe method of the business API
UNSAFE_BUSINESS_ROUTES = [
    pytest.param("POST", "/api/v1/visits/{visit_id}/notes", id="POST"),
    pytest.param("PATCH", "/api/v1/notes/{note_id}", id="PATCH"),
    pytest.param("PUT", "/api/v1/visits/{visit_id}/trip", id="PUT"),
    pytest.param("DELETE", "/api/v1/trips/{trip_id}", id="DELETE"),
]


def find_route_case(world, method, template):
    for case in build_route_cases(world.ids["A"]):
        if case.method == method:
            if case.template == template:
                return case
    pytest.fail("The route is not one of the route cases")


@pytest.mark.parametrize("method, template", UNSAFE_BUSINESS_ROUTES)
def test_every_unsafe_method_of_a_business_route_answers_service_unavailable_for_a_driver_error(
    world, monkeypatch, caplog, method, template
):
    # [fault injection] The first statement of every business transaction (the
    # statement timeout that the runner sets) fails with a driver error, in
    # every service module. Nothing was committed, so each unsafe method is a
    # certain rollback: "Service unavailable".
    env = world.env
    cursor = env.cursor
    case = find_route_case(world, method, template)
    assert case.is_unsafe is True
    fault = DriverFault(
        env.connect_app,
        psycopg.OperationalError,
        statement_fragment="set_config('statement_timeout'",
    )
    for module in APP_SERVICE_MODULES:
        monkeypatch.setattr(module + ".get_postgres_connection", fault)
    caplog.set_level("INFO")
    before = database_snapshot(cursor)
    caplog.clear()

    response = send_case(world.browser("worker_a"), case, world.org["A"])

    assert_generic_unavailable(response, secrets=(DRIVER_DETAIL,))
    assert_no_store(response)
    assert fault.failures == 1
    assert fault.connections == 1
    assert fault.commits == 0
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert_only_the_class_name_is_logged(caplog, TransactionRolledBackError)


# 9. A CERTAIN ROLLBACK OF A PROTECTED ROUTE [fault injection and real DB]
#
# Review finding r1. The routes of the user administration (and of the
# organizations, the invitations and the provisioning) run in
# run_protected_transaction, which commits once. A database error of its work
# that ends in a certain rollback, or a 40001 or 40P01 of its COMMIT after the
# last attempt, is TransactionRolledBackError: the answer is "Service
# unavailable" also for an unsafe method, because nothing was saved and the
# client may repeat the request without checking first. An unknown commit
# result stays "Outcome unknown". The route is the real PATCH of the role of a
# member: the admin of organization A changes the role of the worker of A.

USERS_MODULE = "carelog.services.users"

# The statement of the role change itself: it runs after the fences of the
# transaction were written, so a failure there leaves partial writes to roll back
ROLE_UPDATE_FRAGMENT = "SET role = %s"

# The errors of the work that end in a certain rollback. The second value says
# whether the runner retries them (a definite conflict is retried until the
# attempts are used up, the others are not retried at all).
ROLLED_BACK_ERRORS = [
    pytest.param(psycopg.OperationalError, False, id="OperationalError"),
    pytest.param(psycopg.errors.QueryCanceled, False, id="QueryCanceled"),
    pytest.param(psycopg.errors.LockNotAvailable, False, id="LockNotAvailable"),
    pytest.param(psycopg.errors.SerializationFailure, True, id="SerializationFailure"),
    pytest.param(psycopg.errors.DeadlockDetected, True, id="DeadlockDetected"),
]

CONFLICT_ERRORS = [
    pytest.param(psycopg.errors.SerializationFailure, id="SerializationFailure"),
    pytest.param(psycopg.errors.DeadlockDetected, id="DeadlockDetected"),
]


class RoleChangeScene:
    # The admin of organization A and the worker of A, through the real route
    def __init__(self, world):
        self.env = world.env
        self.org = world.org["A"]
        self.worker_id = world.ids["A"]["user"]
        self.admin_id = world.ids["A"]["admin_user"]
        self.browser = world.browser("alice")
        self.path = "/api/v1/users/" + str(self.worker_id)

    def change_role(self, role):
        return self.browser.send("PATCH", self.path, body={"role": role}, org=self.org)

    def make_action(self, role):
        return SendAction(
            self.browser, "PATCH", self.path, {"role": role}, org=self.org
        )

    def get_role(self):
        return scalar(
            self.env.cursor,
            "SELECT role FROM organization_memberships "
            "WHERE organization_id = %s AND user_id = %s",
            (self.org, self.worker_id),
        )

    def get_worker_fence(self):
        return get_account_fence(self.env.cursor, self.worker_id)

    def install_fault(self, monkeypatch, fault):
        monkeypatch.setattr(USERS_MODULE + ".get_postgres_connection", fault)

    def remove_fault(self, monkeypatch):
        monkeypatch.setattr(USERS_MODULE + ".get_postgres_connection", self.env.connect_app)


def get_expected_attempts(retried):
    if retried:
        return authorization.DEFAULT_ATTEMPTS
    return 1


@pytest.mark.parametrize("error_type, retried", ROLLED_BACK_ERRORS)
def test_an_unsafe_protected_route_with_a_certain_rollback_is_service_unavailable_and_saves_nothing(
    world, monkeypatch, caplog, error_type, retried
):
    # [fault injection] The statement of the role change fails with the driver
    # error, after the fence of the member and the new generation were written
    # in the transaction. Everything is rolled back and the answer is "Service
    # unavailable", not "Outcome unknown".
    scene = RoleChangeScene(world)
    cursor = scene.env.cursor
    attempts = get_expected_attempts(retried)
    fault = DriverFault(
        scene.env.connect_app, error_type, statement_fragment=ROLE_UPDATE_FRAGMENT
    )
    scene.install_fault(monkeypatch, fault)
    caplog.set_level("INFO")
    fence_before = scene.get_worker_fence()
    before = database_snapshot(cursor)
    caplog.clear()

    response = scene.change_role("admin")

    assert_generic_unavailable(response, secrets=(DRIVER_DETAIL,))
    assert_no_store(response)
    assert fault.connections == attempts
    assert fault.failures == attempts
    assert fault.commits == 0
    assert scene.get_role() == "worker"
    assert scene.get_worker_fence() == fence_before
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert_only_the_class_name_is_logged(caplog, TransactionRolledBackError)

    # The control: the same request without the fault is the normal answer
    scene.remove_fault(monkeypatch)
    assert scene.change_role("admin").status_code == 204
    assert scene.get_role() == "admin"
    assert scene.get_worker_fence() == fence_before + 1


def test_an_interface_error_of_an_unsafe_protected_route_is_still_outcome_unknown(
    world, monkeypatch, caplog
):
    # [fault injection] The contrast: only an OperationalError of the work is a
    # certain rollback. An InterfaceError (a broken connection object) comes
    # through unchanged, and an unsafe request then answers "Outcome unknown".
    scene = RoleChangeScene(world)
    cursor = scene.env.cursor
    fault = DriverFault(
        scene.env.connect_app, psycopg.InterfaceError, statement_fragment=ROLE_UPDATE_FRAGMENT
    )
    scene.install_fault(monkeypatch, fault)
    caplog.set_level("INFO")
    before = database_snapshot(cursor)
    caplog.clear()

    response = scene.change_role("admin")

    assert_outcome_unknown(response, secrets=(DRIVER_DETAIL,))
    assert_no_store(response)
    assert fault.connections == 1
    assert fault.failures == 1
    assert fault.commits == 0
    assert scene.get_role() == "worker"
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert_only_the_class_name_is_logged(caplog, psycopg.InterfaceError)


@pytest.mark.parametrize("error_type", CONFLICT_ERRORS)
def test_an_unsafe_protected_route_whose_commit_conflicts_on_every_attempt_is_service_unavailable(
    world, monkeypatch, caplog, error_type
):
    # [fault injection] The server refuses every COMMIT with a definite
    # conflict, before anything is applied. After the last attempt the answer
    # is "Service unavailable": a certain rollback, nothing was saved.
    scene = RoleChangeScene(world)
    cursor = scene.env.cursor
    fault = DriverFault(scene.env.connect_app, error_type, commit_mode=COMMIT_FAILS_BEFORE)
    scene.install_fault(monkeypatch, fault)
    caplog.set_level("INFO")
    fence_before = scene.get_worker_fence()
    before = database_snapshot(cursor)
    caplog.clear()

    response = scene.change_role("admin")

    assert_generic_unavailable(response, secrets=(DRIVER_DETAIL,))
    assert_no_store(response)
    assert fault.connections == authorization.DEFAULT_ATTEMPTS
    assert fault.failures == authorization.DEFAULT_ATTEMPTS
    assert fault.commits == 0
    assert scene.get_role() == "worker"
    assert scene.get_worker_fence() == fence_before
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert_only_the_class_name_is_logged(caplog, TransactionRolledBackError)


def test_an_unsafe_protected_route_whose_commit_was_made_and_then_failed_is_still_outcome_unknown(
    world, monkeypatch, caplog
):
    # [fault injection] The COMMIT is applied for real and then the driver
    # raises: the server cannot know the result. This is NOT a certain
    # rollback: the role IS changed, once, and the server did not retry.
    scene = RoleChangeScene(world)
    fault = DriverFault(
        scene.env.connect_app, psycopg.OperationalError, commit_mode=COMMIT_FAILS_AFTER
    )
    scene.install_fault(monkeypatch, fault)
    caplog.set_level("INFO")
    caplog.clear()

    response = scene.change_role("admin")

    assert_outcome_unknown(response, secrets=(DRIVER_DETAIL,))
    assert_no_store(response)
    assert fault.connections == 1
    assert fault.commits == 1
    assert fault.failures == 1
    assert scene.get_role() == "admin"
    assert_only_the_class_name_is_logged(caplog, authorization.CommitUnknownError)


def test_an_unsafe_protected_route_whose_fence_wait_is_cut_is_service_unavailable_and_saves_nothing(
    world, monkeypatch, caplog
):
    # [real DB] Another transaction holds the fence of the membership of the
    # admin. The write authorization waits for it and the statement timeout
    # (shortened here) cuts the wait with 57014: a certain rollback, answered
    # long before the HTTP deadline. The wait is never released by the test.
    monkeypatch.setattr(authorization, "BUSINESS_STATEMENT_TIMEOUT_MS", SHORT_BOUND_MS)
    scene = RoleChangeScene(world)
    cursor = scene.env.cursor
    caplog.set_level("INFO")
    fence_before = scene.get_worker_fence()
    before = database_snapshot(cursor)
    caplog.clear()
    holder = MembershipFenceHolder(scene.env, scene.org, scene.admin_id)()
    started = time.monotonic()
    worker = None
    pids = []
    try:
        worker = start_worker(scene.make_action("admin"))
        pids = wait_for_waiters(cursor, holder.backend_pid)
        # The lock is NOT released: the statement timeout must end the wait
        join_workers([worker])
    finally:
        holder.abandon()
        if worker is not None:
            join_workers([worker])
    response = worker.finish()
    elapsed = time.monotonic() - started

    assert_generic_unavailable(response, secrets=(DRIVER_DETAIL,))
    assert_no_store(response)
    assert elapsed < 14
    assert scene.get_role() == "worker"
    assert scene.get_worker_fence() == fence_before
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert_backends_gone(cursor, pids)
    assert_only_the_class_name_is_logged(caplog, TransactionRolledBackError)

    # The control: the holder is gone, so the same request is the normal answer
    assert scene.change_role("admin").status_code == 204
    assert scene.get_role() == "admin"


def test_an_unsafe_protected_route_whose_account_fence_wait_is_cut_is_service_unavailable(
    world, monkeypatch, caplog
):
    # [real DB] Another transaction holds the ACCOUNT fence of the member. That
    # fence is written by an authentication repository (execute_auth_statement),
    # which keeps only the SQLSTATE and raises AuthStatementError, no
    # psycopg.OperationalError. The statement timeout cuts the wait with 57014
    # (a certain rollback). run_protected_transaction turns the
    # AuthStatementError of its work into TransactionRolledBackError, so the
    # answer is the same as above: "Service unavailable" and nothing saved.
    monkeypatch.setattr(authorization, "BUSINESS_STATEMENT_TIMEOUT_MS", SHORT_BOUND_MS)
    scene = RoleChangeScene(world)
    cursor = scene.env.cursor
    caplog.set_level("INFO")
    fence_before = scene.get_worker_fence()
    before = database_snapshot(cursor)
    caplog.clear()
    holder = hold_account_fence(scene.env, scene.worker_id)
    started = time.monotonic()
    worker = None
    pids = []
    try:
        worker = start_worker(scene.make_action("admin"))
        pids = wait_for_waiters(cursor, holder.backend_pid)
        join_workers([worker])
    finally:
        holder.abandon()
        if worker is not None:
            join_workers([worker])
    response = worker.finish()
    elapsed = time.monotonic() - started

    assert_generic_unavailable(response, secrets=(DRIVER_DETAIL,))
    assert_no_store(response)
    assert elapsed < 14
    assert scene.get_role() == "worker"
    assert scene.get_worker_fence() == fence_before
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert_backends_gone(cursor, pids)

    # The control: the holder is gone, so the same request is the normal answer
    assert scene.change_role("admin").status_code == 204
    assert scene.get_role() == "admin"
