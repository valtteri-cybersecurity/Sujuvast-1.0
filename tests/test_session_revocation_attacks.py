"""Independent attack tests of the session revocation (SEC-V1-04D-R4B, H1).

The finding: a logout used to be ONE transaction that wrote the fences first
and the revocation marker last. A business transaction that held a fence
without bound made the logout wait for the bound (55P03), the whole
revocation was rolled back, and the user kept a live session. The remediation
is "decide, then drain": phase 1 writes only the marker and commits (it takes
no fence), phase 2 is the unchanged fenced transaction that waits for every
protected write that still runs. Success (204) is reported only after both
phases, and the HttpOnly cookie is deleted only on a 204.

Every test here uses the REAL application and the REAL PostgreSQL roles
[real DB], except the two commit tests, which inject the failure of the
commit on a real connection [fault injection]. They assert the final database
state (sessions, session_revocations, fences, generations, credentials,
consumption markers), not only the HTTP status. The synchronization is
deterministic: the owner of the test database or a business transaction of the
application account holds a lock in an open transaction, the test waits until
pg_stat_activity shows the waiting backend, and only then lets go. No sleep
decides the order of anything. The bound of a fence wait is shortened by
monkeypatch where a test must reach it.

A test that fails here shows a real weakness: do not weaken the test.
"""

from datetime import timedelta

import pytest

from carelog.api.session_transport import SESSION_COOKIE_NAME
from carelog.database.repositories.insert_client import insert_client
from carelog.security import password_change
from carelog.security import session_service
from carelog.services import authorization
from tests.api.auth_http_support import LOGOUT_ALL_PATH
from tests.api.auth_http_support import LOGOUT_PATH
from tests.api.auth_http_support import SESSION_PATH
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import assert_generic_unavailable
from tests.api.auth_http_support import assert_outcome_unknown
from tests.api.auth_http_support import get_set_cookies
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import make_organization
from tests.api.auth_http_support import runtime_roles
from tests.api.auth_http_support import seed_account
from tests.api.test_lifecycle_api import NEW_PASSWORD
from tests.api.test_lifecycle_api import PASSWORD_PATH
from tests.api.test_lifecycle_api import setting
from tests.api.test_lifecycle_api import sign_in
from tests.api.test_lifecycle_api import step_up
from tests.budget_attack_support import BOUND_MS
from tests.budget_attack_support import LONG_BOUND_MS
from tests.budget_attack_support import HeldBusinessTransaction
from tests.budget_attack_support import assert_write_refused
from tests.budget_attack_support import establish_context
from tests.budget_attack_support import get_session_id
from tests.budget_attack_support import wait_until_running
from tests.lifecycle_attack_support import CommitThenFailOnNthFactory
from tests.lifecycle_attack_support import PostAction
from tests.lifecycle_attack_support import RowLockHolder
from tests.lifecycle_attack_support import changed_tables
from tests.lifecycle_attack_support import database_snapshot
from tests.lifecycle_attack_support import hold_account_fence
from tests.lifecycle_attack_support import join_workers
from tests.lifecycle_attack_support import run_threads
from tests.lifecycle_attack_support import start_worker
from tests.lifecycle_attack_support import status_codes
from tests.lifecycle_attack_support import wait_for_lock_waiters
from tests.test_account_lifecycle_repositories import expire_session
from tests.test_account_lifecycle_repositories import rows
from tests.test_account_lifecycle_repositories import scalar
from tests.test_auth_lock_bound_attacks import assert_backends_gone
from tests.test_auth_lock_bound_attacks import wait_for_waiters
from tests.test_lifecycle_concurrency import run_in_order
from tests.test_mfa_flow import code_at

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, http_env, runtime_roles, setting)


# HELPERS


def count_markers(cursor):
    return scalar(cursor, "SELECT COUNT(*) FROM session_revocations")


def get_account_fence(cursor, user_id):
    return scalar(
        cursor, "SELECT fence_version FROM account_fences WHERE user_id = %s", (user_id,)
    )


def get_generation(cursor, user_id):
    return scalar(
        cursor,
        "SELECT MAX(auth_generation) FROM account_auth_state WHERE user_id = %s",
        (user_id,),
    )


def get_credential_version(cursor, user_id):
    return scalar(
        cursor, "SELECT version FROM password_credentials WHERE user_id = %s", (user_id,)
    )


def copy_of(token):
    # A browser of a thief or of another device that copied the session id
    browser = Browser()
    browser.cookies[SESSION_COOKIE_NAME] = token
    return browser


def assert_cookie_deleted(response):
    cookies = get_set_cookies(response)
    assert cookies[SESSION_COOKIE_NAME].attributes["max-age"] == "0"


# 1. A BUSINESS TRANSACTION THAT HOLDS A FENCE BEYOND THE BOUND [real DB]


@pytest.mark.parametrize("endpoint", ["logout", "logout-all"])
@pytest.mark.parametrize("fence", ["membership", "account"])
def test_a_revocation_behind_a_business_transaction_is_decided_and_can_be_repeated(
    setting, monkeypatch, endpoint, fence
):
    # A business write holds the membership fence (authorize_write), or a
    # change of the account holds the account fence, longer than the bound of
    # the revocation. The drain gives up at the bound (503), but the decision
    # (the marker) was committed before it waited: every copy of the session
    # id is dead, and authorize_write refuses it. The cookie stays, so the
    # client repeats the request, and after the release it ends with the
    # confirmed answer.
    env = setting.env
    account = setting.member
    cursor = env.cursor
    user_id = account.user_id
    monkeypatch.setattr(session_service, "FENCE_LOCK_TIMEOUT_MS", BOUND_MS)
    browser = sign_in(env, account)
    other_device = sign_in(env, account)
    token = browser.session_token
    context = establish_context(env, token)
    path = LOGOUT_PATH
    expected_markers = 1
    if endpoint == "logout-all":
        path = LOGOUT_ALL_PATH
        expected_markers = 2
    generation_before = get_generation(cursor, user_id)
    fence_before = get_account_fence(cursor, user_id)
    before = database_snapshot(cursor)
    held = HeldBusinessTransaction(
        env, context, setting.org, membership_fence=(fence == "membership")
    )
    if fence == "account":
        held.hold_account_fence(user_id)
    worker = None
    pids = []
    try:
        worker = start_worker(PostAction(browser, path))
        pids = wait_for_waiters(cursor, held.backend_pid)
        join_workers([worker])
    finally:
        # What a service does at the end of its work: the locks are released
        held.rollback()
        if worker is not None:
            join_workers([worker])
    response = worker.finish()

    # Success is never claimed, the cookie is kept, nothing internal is shown
    assert_generic_unavailable(response, secrets=(token,))
    assert SESSION_COOKIE_NAME in browser.cookies
    # The decision stayed, and nothing else changed: no fence moved, no
    # generation was appended
    assert count_markers(cursor) == expected_markers
    assert changed_tables(before, database_snapshot(cursor)) == ["session_revocations"]
    assert get_account_fence(cursor, user_id) == fence_before
    assert get_generation(cursor, user_id) == generation_before
    # The copied session id is dead, on the session route and for a write
    assert copy_of(token).get(SESSION_PATH).status_code == 401
    assert_write_refused(env, context, setting.org)
    if endpoint == "logout":
        assert other_device.get(SESSION_PATH).status_code == 200
    else:
        assert other_device.get(SESSION_PATH).status_code == 401
    assert_backends_gone(cursor, pids)

    # The documented resolution path of the client
    if endpoint == "logout":
        repeated = browser.post(LOGOUT_PATH)
        assert repeated.status_code == 204
        assert_cookie_deleted(repeated)
        assert get_account_fence(cursor, user_id) > fence_before
    else:
        # A repeated logout-all is answered as a dead session: it is resolved
        assert browser.post(LOGOUT_ALL_PATH).status_code == 401
        cleared = browser.post(LOGOUT_PATH)
        assert cleared.status_code == 204
        assert_cookie_deleted(cleared)
    assert count_markers(cursor) == expected_markers


# 2. PHASE 1 IS BLOCKED [real DB]


def test_a_blocked_decision_changes_nothing_keeps_the_session_and_can_be_repeated(
    setting, monkeypatch
):
    # An uncommitted marker of the same session blocks the insert of the
    # decision (the unique key). The wait is bounded (55P03 -> 503). Nothing
    # was decided: the session is still valid, the cookie is kept and the
    # same request ends with the confirmed answer after the release.
    env = setting.env
    account = setting.member
    cursor = env.cursor
    monkeypatch.setattr(session_service, "FENCE_LOCK_TIMEOUT_MS", BOUND_MS)
    browser = sign_in(env, account)
    token = browser.session_token
    session_id = get_session_id(cursor, token)
    fence_before = get_account_fence(cursor, account.user_id)
    before = database_snapshot(cursor)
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
    response = worker.finish()

    assert_generic_unavailable(response, secrets=(token,))
    assert SESSION_COOKIE_NAME in browser.cookies
    assert count_markers(cursor) == 0
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert get_account_fence(cursor, account.user_id) == fence_before
    assert copy_of(token).get(SESSION_PATH).status_code == 200
    assert_backends_gone(cursor, pids)

    repeated = browser.post(LOGOUT_PATH)

    assert repeated.status_code == 204
    assert_cookie_deleted(repeated)
    assert count_markers(cursor) == 1
    assert copy_of(token).get(SESSION_PATH).status_code == 401


# 3. ORDERING: THE WRITER IN FLIGHT COMMITS BEFORE THE 204 [real DB]


def test_a_writer_in_flight_commits_before_the_logout_is_confirmed(setting, monkeypatch):
    # The writer authorized on the old state of its session and holds its
    # fence. The decision is visible at once (a later request is refused), but
    # the confirmation waits for the writer: the writer commits first, then
    # the 204 is sent. A write that was accepted is never lost behind a logout
    # that was already confirmed.
    env = setting.env
    account = setting.member
    cursor = env.cursor
    monkeypatch.setattr(session_service, "FENCE_LOCK_TIMEOUT_MS", LONG_BOUND_MS)
    browser = sign_in(env, account)
    token = browser.session_token
    context = establish_context(env, token)
    clients_before = env.count("clients")
    held = HeldBusinessTransaction(env, context, setting.org)
    insert_client(held.cursor, setting.org, account.user_id, "Inflight", "Writer")
    worker = None
    try:
        worker = start_worker(PostAction(browser, LOGOUT_PATH))
        wait_for_waiters(cursor, held.backend_pid)
        # Decided, not confirmed: the request still waits for the writer
        assert worker.thread.is_alive() is True
        assert count_markers(cursor) == 1
        assert env.count("clients") == clients_before
        held.commit()
    finally:
        held.rollback()
        if worker is not None:
            join_workers([worker])
    response = worker.finish()

    assert response.status_code == 204
    assert_cookie_deleted(response)
    # The write of the writer in flight is there, and the session is dead
    assert env.count("clients") == clients_before + 1
    assert copy_of(token).get(SESSION_PATH).status_code == 401
    assert_write_refused(env, context, setting.org)


# 4. CONCURRENT LOGOUTS [real DB]


def test_concurrent_logouts_of_one_session_all_end_with_204_and_one_marker(setting):
    env = setting.env
    account = setting.member
    cursor = env.cursor
    browser = sign_in(env, account)
    token = browser.session_token
    fence_before = get_account_fence(cursor, account.user_id)
    actions = []
    for index in range(4):
        actions.append(PostAction(browser.clone(), LOGOUT_PATH))

    responses = run_threads(actions)

    assert status_codes(responses) == [204, 204, 204, 204]
    for response in responses:
        assert_cookie_deleted(response)
    # One marker, and every request drained once (one fence write each)
    assert count_markers(cursor) == 1
    assert get_account_fence(cursor, account.user_id) == fence_before + 4
    assert copy_of(token).get(SESSION_PATH).status_code == 401


# 5. LOGOUT AGAINST A PASSWORD CHANGE, IN BOTH ORDERS [real DB]


@pytest.mark.parametrize(
    "order", ["change first", "logout first", "change queued before logout"]
)
def test_a_logout_and_a_password_change_are_never_both_accepted_on_a_stale_session(
    setting, order
):
    env = setting.env
    account = setting.member
    cursor = env.cursor
    user_id = account.user_id
    browser = sign_in(env, account)
    other_device = sign_in(env, account)
    step_up(env, browser, account, "password-change")
    change = PostAction(browser.clone(), PASSWORD_PATH, {"new_password": NEW_PASSWORD})
    logout = PostAction(browser.clone(), LOGOUT_PATH)
    version_before = get_credential_version(cursor, user_id)

    if order == "change first":
        changed = change()
        logged_out = logout()
    elif order == "logout first":
        # The decision of the logout is committed while its drain waits for
        # the fence. The password change then fails the validation of its
        # session at once.
        holder = hold_account_fence(env, user_id)
        logout_worker = None
        try:
            logout_worker = start_worker(logout)
            wait_for_lock_waiters(cursor, 1, "account_fences")
            changed = change()
        finally:
            holder.abandon()
        logged_out = logout_worker.finish()
    else:
        # The change reaches the fence first and waits. The decision of the
        # logout is committed before the change gets the fence, so the change
        # reads its session as revoked and is refused.
        changed, logged_out = run_in_order(env, user_id, change, logout)

    assert logged_out.status_code == 204
    if order == "change first":
        # The change won and ended every session of the account
        assert changed.status_code == 204
        assert get_credential_version(cursor, user_id) == version_before + 1
        assert other_device.get(SESSION_PATH).status_code == 401
        assert Browser().login(account.email, NEW_PASSWORD).status_code == 200
    else:
        # The change was refused: nothing was used up and nothing changed
        assert changed.status_code in (401, 403)
        assert get_credential_version(cursor, user_id) == version_before
        assert env.count("step_up_proof_consumptions") == 0
        assert Browser().login(account.email, account.password).status_code == 200
        assert other_device.get(SESSION_PATH).status_code == 200
    assert copy_of(browser.session_token).get(SESSION_PATH).status_code == 401


# 6. LOGOUT-ALL AGAINST A LOGIN THAT COMPLETES AROUND IT [real DB]


@pytest.mark.parametrize("when", ["between the decision and the drain", "after the 204"])
def test_a_logout_all_leaves_no_valid_session_of_a_login_that_completes_around_it(
    setting, when
):
    env = setting.env
    account = setting.member
    cursor = env.cursor
    user_id = account.user_id
    browser = sign_in(env, account)
    # The password step of a second login, with its challenge and a code
    challenger = Browser()
    env.clock.advance(timedelta(seconds=30))
    assert challenger.login(account.email, account.password).status_code == 200
    code = code_at(account.seed, env.clock)
    generation_before = get_generation(cursor, user_id)

    if when == "between the decision and the drain":
        holder = hold_account_fence(env, user_id)
        logout_worker = None
        try:
            logout_worker = start_worker(PostAction(browser, LOGOUT_ALL_PATH))
            wait_for_lock_waiters(cursor, 1, "account_fences")
            # The decision is committed and the generation is not advanced
            # yet: the login still issues a session of the old generation
            assert count_markers(cursor) == 1
            verified = challenger.verify(code)
        finally:
            holder.abandon()
        logged_out = logout_worker.finish()
        assert verified.status_code == 200
        issued = challenger.session_token
        assert issued is not None
        assert logged_out.status_code == 204
        # The drain marks the session that was issued in the window as well
        assert count_markers(cursor) == 2
    else:
        logged_out = browser.post(LOGOUT_ALL_PATH)
        assert logged_out.status_code == 204
        verified = challenger.verify(code)
        # The challenge belongs to the old generation: no session is issued
        assert verified.status_code in (401, 403)
        assert challenger.session_token is None
        assert env.count("sessions", user_id) == 1

    assert get_generation(cursor, user_id) == generation_before + 1
    assert browser.get(SESSION_PATH).status_code == 401
    assert challenger.get(SESSION_PATH).status_code == 401


# 7. A PASSWORD CHANGE BEHIND A BUSINESS TRANSACTION [real DB]


def test_a_password_change_behind_a_business_transaction_is_a_503_and_runs_after_the_release(
    setting, monkeypatch
):
    env = setting.env
    account = setting.member
    cursor = env.cursor
    user_id = account.user_id
    monkeypatch.setattr(password_change, "FENCE_LOCK_TIMEOUT_MS", BOUND_MS)
    browser = sign_in(env, account)
    proof = step_up(env, browser, account, "password-change")
    context = establish_context(env, browser.session_token)
    version_before = get_credential_version(cursor, user_id)
    before = database_snapshot(cursor)
    held = HeldBusinessTransaction(env, context, setting.org, membership_fence=False)
    held.hold_account_fence(user_id)
    worker = None
    pids = []
    try:
        worker = start_worker(
            PostAction(browser, PASSWORD_PATH, {"new_password": NEW_PASSWORD})
        )
        pids = wait_for_waiters(cursor, held.backend_pid)
        join_workers([worker])
    finally:
        held.rollback()
        if worker is not None:
            join_workers([worker])
    response = worker.finish()

    assert_generic_unavailable(response, secrets=(proof, NEW_PASSWORD))
    # The proof is not used up, nothing changed, the session is valid
    assert get_credential_version(cursor, user_id) == version_before
    assert env.count("step_up_proof_consumptions") == 0
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert browser.get(SESSION_PATH).status_code == 200
    assert_backends_gone(cursor, pids)

    again = browser.post(PASSWORD_PATH, {"new_password": NEW_PASSWORD})

    assert again.status_code == 204
    assert get_credential_version(cursor, user_id) == version_before + 1
    assert env.count("step_up_proof_consumptions") == 1


# 8. A BUSINESS STATEMENT PAST THE CAP ENDS AND RELEASES THE FENCE [real DB]


class SleepingWriter:
    # The business statement of a held transaction that runs longer than its
    # timeout, for a thread. Like a service after an error it then rolls the
    # transaction back, so its fence is released. Returns the SQLSTATE.
    def __init__(self, held):
        self.held = held

    def __call__(self):
        sqlstate = self.held.run_long_statement(30)
        self.held.rollback()
        return sqlstate


def test_the_business_statement_cap_is_below_the_revocation_bound():
    assert authorization.BUSINESS_STATEMENT_TIMEOUT_MS == 4000
    assert session_service.FENCE_LOCK_TIMEOUT_MS == 5000
    assert (
        authorization.BUSINESS_STATEMENT_TIMEOUT_MS < session_service.FENCE_LOCK_TIMEOUT_MS
    )


def test_a_business_statement_that_runs_past_four_seconds_ends_with_57014_and_releases_the_fence(
    setting,
):
    # The production values: the writer holds the fence while a statement runs
    # for 30 s. The statement ends at the cap of 4 s (SQLSTATE 57014), the
    # writer rolls back, and the logout, which waits for the fence for at most
    # 5 s from the start of its wait, is confirmed. Without the cap the logout
    # would give up and answer 503.
    env = setting.env
    account = setting.member
    cursor = env.cursor
    browser = sign_in(env, account)
    token = browser.session_token
    context = establish_context(env, token)
    held = HeldBusinessTransaction(env, context, setting.org)
    sleeper = None
    logout_worker = None
    try:
        sleeper = start_worker(SleepingWriter(held))
        wait_until_running(cursor, held.backend_pid, "pg_sleep")
        logout_worker = start_worker(PostAction(browser, LOGOUT_PATH))
        wait_for_waiters(cursor, held.backend_pid)
        join_workers([sleeper, logout_worker])
    finally:
        held.rollback()
        if sleeper is not None:
            join_workers([sleeper])
        if logout_worker is not None:
            join_workers([logout_worker])
    sqlstate = sleeper.finish()
    response = logout_worker.finish()

    assert sqlstate == "57014"
    assert response.status_code == 204
    assert_cookie_deleted(response)
    assert count_markers(cursor) == 1
    assert copy_of(token).get(SESSION_PATH).status_code == 401


# 9. THE ORGANIZATION BOUNDARIES (snapshot difference) [real DB]


@pytest.mark.parametrize("endpoint", ["logout", "logout-all"])
def test_a_revocation_touches_no_row_of_another_user_or_organization(setting, endpoint):
    env = setting.env
    cursor = env.cursor
    other_organization = make_organization(env, "Other revocation organization")
    stranger = seed_account(
        env,
        "stranger.revocation.r4b@example.com",
        memberships=((other_organization, "worker"),),
    )
    mine = sign_in(env, setting.member)
    colleague = sign_in(env, setting.admin)
    theirs = sign_in(env, stranger)
    others = (setting.admin.user_id, stranger.user_id)
    fences = []
    memberships = []
    generations = []
    for user_id in others:
        fences.append(get_account_fence(cursor, user_id))
        memberships.append(
            rows(
                cursor,
                "SELECT id, fence_version FROM organization_memberships "
                "WHERE user_id = %s ORDER BY id",
                (user_id,),
            )
        )
        generations.append(get_generation(cursor, user_id))
    organizations = rows(cursor, "SELECT id, security_version FROM organizations ORDER BY id")
    before = database_snapshot(cursor)
    path = LOGOUT_PATH
    allowed = ["account_fences", "organization_memberships", "session_revocations"]
    if endpoint == "logout-all":
        path = LOGOUT_ALL_PATH
        allowed.append("account_auth_state")

    response = mine.post(path)

    assert response.status_code == 204
    changed = changed_tables(before, database_snapshot(cursor))
    assert "session_revocations" in changed
    for name in changed:
        assert name in allowed
    # Not one row of the colleague (same organization) or of the stranger
    for index in range(len(others)):
        user_id = others[index]
        assert get_account_fence(cursor, user_id) == fences[index]
        assert get_generation(cursor, user_id) == generations[index]
        assert rows(
            cursor,
            "SELECT id, fence_version FROM organization_memberships "
            "WHERE user_id = %s ORDER BY id",
            (user_id,),
        ) == memberships[index]
    assert rows(cursor, "SELECT id, security_version FROM organizations ORDER BY id") == organizations
    # The markers are for the sessions of the user only
    markers = rows(
        cursor,
        "SELECT DISTINCT s.user_id FROM session_revocations AS r "
        "JOIN sessions AS s ON s.id = r.session_id",
    )
    assert markers == [(setting.member.user_id,)]
    assert colleague.get(SESSION_PATH).status_code == 200
    assert theirs.get(SESSION_PATH).status_code == 200


# 10. POSITIVE CONTROLS [real DB]


def test_the_normal_logout_paths_are_unchanged(setting):
    env = setting.env
    account = setting.member
    cursor = env.cursor
    user_id = account.user_id

    # A normal logout: confirmed, cookie deleted, session dead, one fence write
    browser = sign_in(env, account)
    token = browser.session_token
    context = establish_context(env, token)
    fence_before = get_account_fence(cursor, user_id)
    response = browser.post(LOGOUT_PATH)
    assert response.status_code == 204
    assert response.content == b""
    assert_cookie_deleted(response)
    assert SESSION_COOKIE_NAME not in browser.cookies
    assert count_markers(cursor) == 1
    assert get_account_fence(cursor, user_id) == fence_before + 1
    assert copy_of(token).get(SESSION_PATH).status_code == 401
    assert_write_refused(env, context, setting.org)

    # The same logout again is confirmed again and adds no second marker
    repeated = copy_of(token)
    again = repeated.post(LOGOUT_PATH)
    assert again.status_code == 204
    assert_cookie_deleted(again)
    assert count_markers(cursor) == 1

    # A logout-all: every session, one new generation, cookie deleted
    first = sign_in(env, account)
    second = sign_in(env, account)
    generation_before = get_generation(cursor, user_id)
    response = first.post(LOGOUT_ALL_PATH)
    assert response.status_code == 204
    assert_cookie_deleted(response)
    assert get_generation(cursor, user_id) == generation_before + 1
    assert first.get(SESSION_PATH).status_code == 401
    assert second.get(SESSION_PATH).status_code == 401

    # No cookie, an unknown token and a malformed token are 204 and write no
    # marker
    markers = count_markers(cursor)
    nothing = Browser().post(LOGOUT_PATH)
    unknown = Browser().post(LOGOUT_PATH, cookie_overrides={SESSION_COOKIE_NAME: "Z" * 43})
    garbage = Browser().post(LOGOUT_PATH, cookie_overrides={SESSION_COOKIE_NAME: "abc"})
    for response in (nothing, unknown, garbage):
        assert response.status_code == 204
        assert_cookie_deleted(response)
    assert count_markers(cursor) == markers

    # A session that is expired on both clocks is confirmed and now gets its
    # marker like any other existing session (SEC-V1-04D-R2C, Fix A: the
    # marker has no time predicate, so a logout never depends on clocks). The
    # marker is harmless: the cleanup removes the row and the marker together,
    # and an expired session never validates. A repeat adds no second marker.
    expiring = sign_in(env, account)
    expiring_token = expiring.session_token
    expire_session(cursor, get_session_id(cursor, expiring_token))
    markers = count_markers(cursor)
    response = expiring.post(LOGOUT_PATH)
    assert response.status_code == 204
    assert_cookie_deleted(response)
    assert count_markers(cursor) == markers + 1
    repeated = copy_of(expiring_token).post(LOGOUT_PATH)
    assert repeated.status_code == 204
    assert_cookie_deleted(repeated)
    assert count_markers(cursor) == markers + 1


# 11. THE CLOCK-SKEW LOGOUT [real DB, controlled clock]


def test_a_session_that_the_database_calls_expired_but_the_application_does_not_is_logged_out(
    setting,
):
    # The database judges the session expired, the application clock (the one
    # that validate_session uses) is behind and still counts it as valid. This
    # used to be refused with a 503 and left the session usable (the marker
    # had a database clock predicate). Since SEC-V1-04D-R2C (Fix A) the marker
    # is written for any existing session: the logout is a 204 with the
    # cookie deleted and exactly one marker, never the "conflict" error, on
    # either clock. A repeat is confirmed without a second marker.
    env = setting.env
    account = setting.member
    cursor = env.cursor
    browser = sign_in(env, account)
    token = browser.session_token
    expire_session(cursor, get_session_id(cursor, token))
    real_now = env.clock.now
    env.clock.now = real_now - timedelta(days=5)

    response = browser.post(LOGOUT_PATH)

    assert response.status_code == 204
    assert_cookie_deleted(response)
    assert SESSION_COOKIE_NAME not in browser.cookies
    assert count_markers(cursor) == 1
    # The service never raises "conflict" because of the clocks: the first
    # call of a session that is already marked is False
    assert (
        session_service.revoke_session(
            token, env.auth, env.runtime.session_policy, env.clock
        )
        is False
    )
    assert count_markers(cursor) == 1

    env.clock.now = real_now
    repeated = copy_of(token).post(LOGOUT_PATH)

    assert repeated.status_code == 204
    assert_cookie_deleted(repeated)
    assert count_markers(cursor) == 1


# 12. A COMMIT WITH AN UNKNOWN RESULT IN EITHER PHASE [fault injection]


@pytest.mark.parametrize("endpoint", ["logout", "logout-all"])
@pytest.mark.parametrize("phase", [1, 2])
def test_an_unknown_commit_in_a_revocation_phase_is_outcome_unknown_and_never_retried(
    setting, endpoint, phase
):
    # The connection of the phase commits for real and then raises a driver
    # error: the caller cannot know the result. The answer is "Outcome
    # unknown" with the cookie kept, nothing is retried by the server, the
    # database shows what was really committed, and the repetition resolves
    # it.
    env = setting.env
    account = setting.member
    cursor = env.cursor
    user_id = account.user_id
    browser = sign_in(env, account)
    other_device = sign_in(env, account)
    token = browser.session_token
    attribute = "auth_connect"
    connect = env.auth
    path = LOGOUT_PATH
    expected_markers = 1
    if endpoint == "logout-all":
        attribute = "state_connect"
        connect = env.state
        path = LOGOUT_ALL_PATH
        expected_markers = 2
    fence_before = get_account_fence(cursor, user_id)
    generation_before = get_generation(cursor, user_id)
    factory = CommitThenFailOnNthFactory(connect, phase)
    env.reconfigure(**{attribute: factory})

    response = browser.post(path)

    assert_outcome_unknown(response, secrets=(token,))
    assert SESSION_COOKIE_NAME in browser.cookies
    # One failed commit and no new connection after it: no automatic retry
    assert factory.commits == 1
    assert factory.connections == phase
    # The database shows what was committed
    assert count_markers(cursor) == expected_markers
    if phase == 1:
        assert get_account_fence(cursor, user_id) == fence_before
        assert get_generation(cursor, user_id) == generation_before
    else:
        assert get_account_fence(cursor, user_id) == fence_before + 1
        if endpoint == "logout-all":
            assert get_generation(cursor, user_id) == generation_before + 1

    # The resolution path
    env.reconfigure(**{attribute: connect})
    assert copy_of(token).get(SESSION_PATH).status_code == 401
    if endpoint == "logout":
        assert other_device.get(SESSION_PATH).status_code == 200
        repeated = browser.post(LOGOUT_PATH)
        assert repeated.status_code == 204
        assert_cookie_deleted(repeated)
    else:
        assert other_device.get(SESSION_PATH).status_code == 401
        assert browser.post(LOGOUT_ALL_PATH).status_code == 401
        cleared = browser.post(LOGOUT_PATH)
        assert cleared.status_code == 204
        assert_cookie_deleted(cleared)
    assert count_markers(cursor) == expected_markers
