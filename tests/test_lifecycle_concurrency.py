"""Independent concurrency, multi-instance and unknown-commit attack tests of
the account lifecycle (SEC-V1-04).

The requests of one test really run at the same moment, on real PostgreSQL
with the real runtime roles. The order is never decided by a sleep:

- A row lock is held by the owner of the test database (the account fence of
  the founder, the row of the organization, or an uncommitted marker). The
  requests start and block on that row. The test waits until the database
  itself reports the waiting sessions (pg_stat_activity) and only then
  releases the lock. Requests that must be ordered are started one after the
  other, each time after the database reported its waiter, so the order of
  the lock queue is the order of the start. A request that takes the lock
  inside a database function (v024) is found by its call, and the database
  must name the holder as the reason of its wait.
- A "second instance" is a second application object with its own, separately
  built runtime. It shares only the database with the first one.
- An unknown commit result is made by a connection that really commits and
  then raises a driver error. The tests count the commits, so a retry of a
  write would be seen.

A test that fails here shows a real weakness: do not weaken the test.
"""

import pytest

from carelog.api.session_transport import ACTIVATION_COOKIE_NAME
from carelog.api.session_transport import STEP_UP_COOKIE_NAME
from carelog.notifications.provider import KIND_PASSWORD_RESET
from carelog.security.account_activation import ACTIVATION_TOKEN_PURPOSE
from carelog.security.account_activation import INVITATION_TOKEN_PURPOSE
from carelog.security.passwords import verify_password
from carelog.security.operator_commands import OperatorCommands
from carelog.security.tokens import hash_token
from carelog.notifications.delivery import LifecycleNotifier
from tests.api.auth_http_support import LOGOUT_ALL_PATH
from tests.api.auth_http_support import ORIGIN
from tests.api.auth_http_support import Account
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import assert_outcome_unknown
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import runtime_roles
from tests.api.auth_http_support import world
from tests.api.test_lifecycle_api import ACTIVATION_COMPLETE_PATH
from tests.api.test_lifecycle_api import ACTIVATION_START_PATH
from tests.api.test_lifecycle_api import INVITATIONS_PATH
from tests.api.test_lifecycle_api import NEW_PASSWORD
from tests.api.test_lifecycle_api import OTHER_NEW_PASSWORD
from tests.api.test_lifecycle_api import PASSWORD_PATH
from tests.api.test_lifecycle_api import RECOVERY_PATH
from tests.api.test_lifecycle_api import REDEEM_PATH
from tests.api.test_lifecycle_api import RESET_COMPLETE_PATH
from tests.api.test_lifecycle_api import RESET_REQUEST_PATH
from tests.api.test_lifecycle_api import STEP_UP_REQUIRED
from tests.api.test_lifecycle_api import assert_failed
from tests.api.test_lifecycle_api import invite_new_address
from tests.api.test_lifecycle_api import mails_of_kind
from tests.api.test_lifecycle_api import new_recovery_codes
from tests.api.test_lifecycle_api import redeem_body
from tests.api.test_lifecycle_api import request_reset
from tests.api.test_lifecycle_api import seed_of
from tests.api.test_lifecycle_api import setting
from tests.api.test_lifecycle_api import sign_in
from tests.api.test_lifecycle_api import start_challenge
from tests.api.test_lifecycle_api import step_up
from tests.api.test_platform_api import PLATFORM_PATH
from tests.api.test_platform_api import QUOTA
from tests.api.test_platform_api import founding
from tests.api.test_platform_api import get_proof
from tests.api.test_platform_api import provision_body
from tests.api.test_platform_api import sign_in as sign_in_founder
from tests.lifecycle_attack_support import CommitThenFailFactory
from tests.lifecycle_attack_support import CommitThenFailOnNthFactory
from tests.lifecycle_attack_support import PostAction
from tests.lifecycle_attack_support import hold_account_fence
from tests.lifecycle_attack_support import hold_all_recovery_code_markers
from tests.lifecycle_attack_support import hold_organization_row
from tests.lifecycle_attack_support import make_second_instance
from tests.lifecycle_attack_support import start_worker
from tests.lifecycle_attack_support import status_codes
from tests.lifecycle_attack_support import wait_for_blocked_calls
from tests.lifecycle_attack_support import wait_for_lock_waiters
from tests.test_mfa_flow import code_at

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, http_env, runtime_roles, setting, world, founding)

REFERENCE = "ATTACK-CC-1"
PERMISSION = "organization-provisioning"


# HELPERS


def credential_version(env, user_id):
    env.cursor.execute("SELECT version FROM password_credentials WHERE user_id = %s", (user_id,))
    return env.cursor.fetchone()[0]


def hold_and_run(env, holder, actions, fragment):
    # Starts every action (they block on the lock of the holder), waits until
    # the database reports them all as waiting, lets them go (release) and
    # returns their results in the order of the actions.
    workers = []
    try:
        for action in actions:
            workers.append(start_worker(action))
        wait_for_lock_waiters(env.cursor, len(actions), fragment)
    finally:
        holder.release()
    results = []
    for worker in workers:
        results.append(worker.finish())
    return results


def hold_and_run_calls(env, holder, actions, call):
    # The same as hold_and_run, for requests that take the held lock inside a
    # database function. The database shows only their top-level call, so they
    # are found by `call`, and each of them must wait for the transaction of
    # the holder (directly, or queued behind another of the requests).
    workers = []
    try:
        for action in actions:
            workers.append(start_worker(action))
        wait_for_blocked_calls(env.cursor, len(actions), call, holder.backend_pid)
    finally:
        holder.release()
    results = []
    for worker in workers:
        results.append(worker.finish())
    return results


def run_in_order(env, user_id, first_action, second_action):
    # The first action queues on the account fence before the second one. The
    # queue of the row lock decides the order, so the first goes first. The
    # holder must roll back: a committed holder update would create a new row
    # version, and the waiters would race for it without a queue.
    holder = hold_account_fence(env, user_id)
    try:
        first = start_worker(first_action)
        wait_for_lock_waiters(env.cursor, 1, "account_fences")
        second = start_worker(second_action)
        wait_for_lock_waiters(env.cursor, 2, "account_fences")
    finally:
        holder.abandon()
    return first.finish(), second.finish()


class Action:
    # An action for a thread: a function and its arguments
    def __init__(self, function, *arguments):
        self.function = function
        self.arguments = arguments

    def __call__(self):
        return self.function(*self.arguments)


def make_operator(env, runtime_roles):
    owner, create_role = runtime_roles
    role, connect = create_role("operator")
    return OperatorCommands(connect, notifier=LifecycleNotifier(env.mailbox, ORIGIN))


def move_to(application, browser):
    # The same cookies, sent to another application object
    moved = Browser(application=application)
    for name in browser.cookies:
        moved.cookies[name] = browser.cookies[name]
    return moved


def ready_founder(founding):
    # A founder with a session and a proof, and the number of organizations
    env = founding.env
    browser = sign_in_founder(env, founding.founder)
    get_proof(env, browser, founding.founder)
    return browser


# A. THE SAME TOKEN, PROOF OR CODE AT THE SAME MOMENT


@pytest.mark.parametrize("across_instances", [False, True])
def test_a_reset_token_is_consumed_once_by_two_concurrent_requests(setting, across_instances):
    env = setting.env
    account = setting.member
    codes = new_recovery_codes(env, account)
    token = request_reset(env, account.email)
    other_application = None
    if across_instances:
        other_application, other_mailbox = make_second_instance(env)
    first = Browser()
    second = Browser(application=other_application)
    before = credential_version(env, account.user_id)
    actions = [
        PostAction(
            first,
            RESET_COMPLETE_PATH,
            {"reset_token": token, "new_password": NEW_PASSWORD, "recovery_code": codes[0]},
        ),
        PostAction(
            second,
            RESET_COMPLETE_PATH,
            {"reset_token": token, "new_password": OTHER_NEW_PASSWORD, "recovery_code": codes[1]},
        ),
    ]

    holder = hold_account_fence(env, account.user_id)
    responses = hold_and_run(env, holder, actions, "account_fences")

    assert status_codes(responses) == [204, 401]
    assert env.count("password_reset_consumptions") == 1
    assert credential_version(env, account.user_id) == before + 1
    winner = NEW_PASSWORD
    loser = OTHER_NEW_PASSWORD
    if responses[0].status_code != 204:
        winner = OTHER_NEW_PASSWORD
        loser = NEW_PASSWORD
    assert Browser().login(account.email, winner).status_code == 200
    assert Browser().login(account.email, loser).status_code == 401


@pytest.mark.parametrize("across_instances", [False, True])
def test_a_recovery_code_is_consumed_once_by_two_concurrent_challenges(setting, across_instances):
    env = setting.env
    account = setting.member
    codes = new_recovery_codes(env, account)
    first = start_challenge(account)
    second = start_challenge(account)
    if across_instances:
        other_application, other_mailbox = make_second_instance(env)
        second = move_to(other_application, second)
    actions = [
        PostAction(first, RECOVERY_PATH, {"recovery_code": codes[0]}),
        PostAction(second, RECOVERY_PATH, {"recovery_code": codes[0]}),
    ]

    # Every code of the account is "used" by an uncommitted transaction, so
    # both requests wait on the marker of the same code. The rollback lets
    # both go at the same moment.
    holder = hold_all_recovery_code_markers(env, account.user_id)
    workers = []
    try:
        for action in actions:
            workers.append(start_worker(action))
        wait_for_lock_waiters(env.cursor, 2, "mfa_recovery_code_consumptions")
    finally:
        holder.abandon()
    responses = []
    for worker in workers:
        responses.append(worker.finish())

    assert status_codes(responses) == [200, 401]
    assert env.count("mfa_recovery_code_consumptions") == 1


@pytest.mark.parametrize("across_instances", [False, True])
def test_a_step_up_proof_is_consumed_once_by_two_concurrent_password_changes(
    setting, across_instances
):
    env = setting.env
    account = setting.member
    browser = sign_in(env, account)
    step_up(env, browser, account, "password-change")
    twin = browser.clone()
    if across_instances:
        other_application, other_mailbox = make_second_instance(env)
        twin = move_to(other_application, browser)
    before = credential_version(env, account.user_id)
    actions = [
        PostAction(browser, PASSWORD_PATH, {"new_password": NEW_PASSWORD}),
        PostAction(twin, PASSWORD_PATH, {"new_password": OTHER_NEW_PASSWORD}),
    ]

    holder = hold_account_fence(env, account.user_id)
    responses = hold_and_run(env, holder, actions, "account_fences")

    assert status_codes(responses) == [204, 403]
    for response in responses:
        if response.status_code == 403:
            assert response.json() == STEP_UP_REQUIRED
    assert env.count("step_up_proof_consumptions") == 1
    assert credential_version(env, account.user_id) == before + 1


@pytest.mark.parametrize("across_instances", [False, True])
def test_an_invitation_is_redeemed_once_by_two_concurrent_requests(setting, across_instances):
    env = setting.env
    email = "concurrent.attack@example.com"
    admin_browser = sign_in(env, setting.admin)
    token = invite_new_address(env, admin_browser, setting.org, email)
    env.cursor.execute(
        "SELECT id FROM invitations WHERE token_digest = %s",
        (hash_token(token, purpose=INVITATION_TOKEN_PURPOSE),),
    )
    invitation_id = env.cursor.fetchone()[0]
    other_application = None
    if across_instances:
        other_application, other_mailbox = make_second_instance(env)
    first = Browser()
    second = Browser(application=other_application)
    users_before = env.count("users")
    fences_before = env.count("account_fences")
    generations_before = env.count("account_auth_state")
    credentials_before = env.count("password_credentials")
    memberships_before = env.count("organization_memberships")
    actions = [
        PostAction(first, REDEEM_PATH, redeem_body(token, password=NEW_PASSWORD)),
        PostAction(second, REDEEM_PATH, redeem_body(token, password=OTHER_NEW_PASSWORD)),
    ]

    # Since v024 the whole redemption is one call of
    # carelog_definer.redeem_invitation. For a member invitation the first
    # lock of the call is the organization row (design 5.1 step 2; the
    # platform guard of step 1 is taken only for a bootstrap invitation). The
    # owner holds that row, and both requests must be seen waiting for the
    # holder inside the call before the row is let go.
    holder = hold_organization_row(env, setting.org)
    responses = hold_and_run_calls(env, holder, actions, "carelog_definer.redeem_documented_invitation(")

    # One request wins, the other one gets the uniform refusal
    assert status_codes(responses) == [200, 401]
    winner = first
    winning_response = responses[0]
    loser = second
    losing_response = responses[1]
    winning_password = NEW_PASSWORD
    losing_password = OTHER_NEW_PASSWORD
    if responses[0].status_code != 200:
        winner = second
        winning_response = responses[1]
        loser = first
        losing_response = responses[0]
        winning_password = OTHER_NEW_PASSWORD
        losing_password = NEW_PASSWORD
    assert winning_response.json() == {"status": "activation_started"}
    assert_failed(losing_response)
    assert ACTIVATION_COOKIE_NAME in winner.cookies
    assert ACTIVATION_COOKIE_NAME not in loser.cookies

    # Single use in the database: one pending identity, one consumption of the
    # invitation and one process, and the process is the one of the cookie of
    # the winner
    assert env.count("invitation_consumptions") == 1
    assert env.count("account_activations") == 1
    assert env.count("users") == users_before + 1
    env.cursor.execute(
        "SELECT id, lifecycle_state, is_active FROM users WHERE lower(email) = %s", (email,)
    )
    identities = env.cursor.fetchall()
    assert len(identities) == 1
    user_id = identities[0][0]
    assert identities[0][1] == "pending"
    assert identities[0][2] is False
    env.cursor.execute("SELECT invitation_id, user_id, mode FROM invitation_consumptions")
    assert env.cursor.fetchall() == [(invitation_id, user_id, "redemption")]
    env.cursor.execute(
        "SELECT user_id, invitation_id, auth_generation, process_digest FROM account_activations"
    )
    processes = env.cursor.fetchall()
    assert processes[0][0] == user_id
    assert processes[0][1] == invitation_id
    assert processes[0][2] == 1
    winner_digest = hash_token(
        winner.cookies[ACTIVATION_COOKIE_NAME], purpose=ACTIVATION_TOKEN_PURPOSE
    )
    assert bytes(processes[0][3]) == winner_digest

    # Exactly one fence, one generation and one credential, all of the new
    # identity, and no membership before the activation is completed. The
    # refused request left no row of its own.
    assert env.count("account_fences") == fences_before + 1
    assert env.count("account_fences", user_id) == 1
    assert env.count("account_auth_state") == generations_before + 1
    env.cursor.execute(
        "SELECT auth_generation FROM account_auth_state WHERE user_id = %s", (user_id,)
    )
    assert env.cursor.fetchall() == [(1,)]
    assert env.count("password_credentials") == credentials_before + 1
    env.cursor.execute(
        "SELECT version, verifier FROM password_credentials WHERE user_id = %s", (user_id,)
    )
    credential_rows = env.cursor.fetchall()
    assert len(credential_rows) == 1
    version, verifier = credential_rows[0]
    assert version == 1
    assert verify_password(winning_password, verifier)
    assert not verify_password(losing_password, verifier)
    assert env.count("organization_memberships") == memberships_before


# B. ORGANIZATION PROVISIONING AT THE SAME MOMENT


def test_a_request_key_used_twice_at_once_makes_exactly_one_organization(founding):
    env = founding.env
    first = ready_founder(founding)
    second = ready_founder(founding)
    body = provision_body()
    organizations = env.count("organizations")
    requests = env.count("organization_provisioning_requests")
    actions = [PostAction(first, PLATFORM_PATH, body), PostAction(second, PLATFORM_PATH, body)]

    holder = hold_account_fence(env, founding.founder.user_id)
    responses = hold_and_run(env, holder, actions, "account_fences")

    # One request makes the organization, the other one is its replay
    assert status_codes(responses) == [200, 201]
    assert responses[0].json() == responses[1].json()
    assert env.count("organizations") == organizations + 1
    assert env.count("organization_provisioning_requests") == requests + 1
    assert env.count("step_up_proof_consumptions") == 1


def test_concurrent_requests_beyond_the_quota_make_only_the_quota(founding):
    env = founding.env
    browsers = []
    for index in range(QUOTA + 2):
        browsers.append(ready_founder(founding))
    organizations = env.count("organizations")
    actions = []
    for browser in browsers:
        actions.append(PostAction(browser, PLATFORM_PATH, provision_body()))

    holder = hold_account_fence(env, founding.founder.user_id)
    responses = hold_and_run(env, holder, actions, "account_fences")

    created = 0
    refused = 0
    for response in responses:
        if response.status_code == 201:
            created += 1
        else:
            assert response.status_code == 429
            refused += 1
    assert created == QUOTA
    assert refused == 2
    assert env.count("organizations") == organizations + QUOTA


@pytest.mark.parametrize("order", ["revocation first", "provisioning first"])
def test_a_permission_revocation_and_a_provisioning_request_are_never_both(
    founding, runtime_roles, order
):
    env = founding.env
    commands = make_operator(env, runtime_roles)
    browser = ready_founder(founding)
    organizations = env.count("organizations")
    provision = PostAction(browser.clone(), PLATFORM_PATH, provision_body())
    revoke = Action(
        commands.revoke_platform_permission, REFERENCE, founding.founder.email, PERMISSION
    )

    if order == "revocation first":
        revoked, provisioned = run_in_order(env, founding.founder.user_id, revoke, provision)
    else:
        provisioned, revoked = run_in_order(env, founding.founder.user_id, provision, revoke)

    assert revoked.exit_code == 0
    if order == "revocation first":
        # The revocation committed first: the request must not make an
        # organization with a permission that is gone
        assert provisioned.status_code in (401, 403)
        assert env.count("organizations") == organizations
        assert env.count("step_up_proof_consumptions") == 0
    else:
        assert provisioned.status_code == 201
        assert env.count("organizations") == organizations + 1


@pytest.mark.parametrize("order", ["logout first", "provisioning first"])
def test_a_session_revocation_and_a_provisioning_request_are_never_both(founding, order):
    # SEC-V1-04D-R4B (H1), decide then drain: the revocation writes its
    # markers in a first transaction that takes no fence, so the decision is
    # visible at once. A provisioning request that reads the state of its
    # session after that commit is refused in BOTH orders; before the change
    # the request that queued first was accepted. The set of accepted
    # requests can only shrink (the security assertion is stricter).
    env = founding.env
    browser = ready_founder(founding)
    organizations = env.count("organizations")
    provision = PostAction(browser.clone(), PLATFORM_PATH, provision_body())
    logout = PostAction(browser.clone(), LOGOUT_ALL_PATH)

    if order == "logout first":
        # The logout decides first (phase 1 commits, phase 2 waits for the
        # fence). The provisioning request then fails the validation of its
        # session at once: it never waits for the fence.
        holder = hold_account_fence(env, founding.founder.user_id)
        provision_worker = None
        try:
            logout_worker = start_worker(logout)
            wait_for_lock_waiters(env.cursor, 1, "account_fences")
            provision_worker = start_worker(provision)
            provisioned = provision_worker.finish()
        finally:
            holder.abandon()
        logged_out = logout_worker.finish()
        assert env.count("session_revocations") >= 1
    else:
        provisioned, logged_out = run_in_order(
            env, founding.founder.user_id, provision, logout
        )

    assert logged_out.status_code == 204
    # The provisioning request does not make an organization after the
    # revocation was decided, whatever the order of the requests
    assert provisioned.status_code in (401, 403)
    assert env.count("organizations") == organizations
    assert env.count("step_up_proof_consumptions") == 0


def test_a_deactivation_that_commits_first_stops_a_provisioning_request(
    founding, runtime_roles
):
    env = founding.env
    commands = make_operator(env, runtime_roles)
    browser = ready_founder(founding)
    organizations = env.count("organizations")
    provision = PostAction(browser.clone(), PLATFORM_PATH, provision_body())
    deactivate = Action(commands.deactivate_account, REFERENCE, founding.founder.email)

    deactivated, provisioned = run_in_order(
        env, founding.founder.user_id, deactivate, provision
    )

    assert deactivated.exit_code == 0
    assert provisioned.status_code in (401, 403)
    assert env.count("organizations") == organizations


# C. MORE THAN ONE INSTANCE, STEP BY STEP


def test_an_activation_started_on_one_instance_is_completed_on_another(setting):
    env = setting.env
    other_application, other_mailbox = make_second_instance(env)
    admin_browser = sign_in(env, setting.admin)
    email = "instances.attack@example.com"
    token = invite_new_address(env, admin_browser, setting.org, email)
    on_first = Browser()
    assert on_first.post(REDEEM_PATH, redeem_body(token)).status_code == 200
    started = on_first.post(ACTIVATION_START_PATH)
    assert started.status_code == 200
    seed = seed_of(started.json())
    on_second = move_to(other_application, on_first)

    completed = on_second.post(
        ACTIVATION_COMPLETE_PATH,
        {"authenticator_id": started.json()["authenticator_id"], "code": code_at(seed, env.clock)},
    )

    assert completed.status_code == 200
    env.cursor.execute("SELECT id FROM users WHERE lower(email) = lower(%s)", (email,))
    user_id = env.cursor.fetchone()[0]
    account = Account(user_id, email, NEW_PASSWORD, seed)
    assert sign_in(env, account).get("/api/v1/auth/session").status_code == 200
    # The process works once, also on the instance that started it
    assert ACTIVATION_COOKIE_NAME in on_first.cookies
    again = on_first.post(
        ACTIVATION_COMPLETE_PATH,
        {"authenticator_id": started.json()["authenticator_id"], "code": code_at(seed, env.clock)},
    )
    assert_failed(again)


def test_a_reset_requested_on_one_instance_is_completed_on_another(setting):
    env = setting.env
    account = setting.member
    other_application, other_mailbox = make_second_instance(env)
    codes = new_recovery_codes(env, account)
    requested = Browser(application=other_application).post(
        RESET_REQUEST_PATH, {"email": account.email}
    )
    assert requested.status_code == 202
    mails = []
    for message in other_mailbox.messages:
        if message.kind == KIND_PASSWORD_RESET:
            mails.append(message)
    assert len(mails) == 1
    assert len(mails_of_kind(env, KIND_PASSWORD_RESET)) == 0

    done = Browser().post(
        RESET_COMPLETE_PATH,
        {"reset_token": mails[0].link_token, "new_password": NEW_PASSWORD, "recovery_code": codes[0]},
    )

    assert done.status_code == 204
    assert Browser().login(account.email, NEW_PASSWORD).status_code == 200


def test_a_proof_issued_on_one_instance_is_consumed_on_another_and_only_once(setting):
    env = setting.env
    account = setting.member
    other_application, other_mailbox = make_second_instance(env)
    browser = sign_in(env, account)
    proof = step_up(env, browser, account, "password-change")
    on_second = move_to(other_application, browser)

    changed = on_second.post(PASSWORD_PATH, {"new_password": NEW_PASSWORD})
    replay = browser.post(
        PASSWORD_PATH,
        {"new_password": OTHER_NEW_PASSWORD},
        cookie_overrides={STEP_UP_COOKIE_NAME: proof},
    )

    assert changed.status_code == 204
    assert replay.status_code in (401, 403)
    assert Browser().login(account.email, NEW_PASSWORD).status_code == 200
    assert Browser().login(account.email, OTHER_NEW_PASSWORD).status_code == 401


# D. A COMMIT WITH AN UNKNOWN RESULT IS NEVER A SUCCESS AND NEVER RETRIED


def test_an_unknown_commit_of_a_redemption_is_a_503_and_is_not_retried(setting):
    env = setting.env
    admin_browser = sign_in(env, setting.admin)
    token = invite_new_address(env, admin_browser, setting.org, "unknown.redeem@example.com")
    factory = CommitThenFailFactory(env.connect_verifier)
    env.reconfigure(activation_verifier_connect=factory)
    visitor = Browser()

    response = visitor.post(REDEEM_PATH, redeem_body(token))

    assert_outcome_unknown(response, secrets=(token, NEW_PASSWORD))
    assert factory.commits == 1
    assert ACTIVATION_COOKIE_NAME not in visitor.cookies
    # The write is there once: the invitation is used up, so a repeat cannot
    # redeem it again
    assert env.count("invitation_consumptions") == 1
    assert env.count("account_activations") == 1
    env.reconfigure(activation_verifier_connect=env.connect_verifier)
    assert_failed(Browser().post(REDEEM_PATH, redeem_body(token)))
    assert factory.commits == 1


def test_an_unknown_commit_of_a_reset_is_a_503_and_is_not_retried(setting):
    env = setting.env
    account = setting.member
    codes = new_recovery_codes(env, account)
    token = request_reset(env, account.email)
    factory = CommitThenFailFactory(env.connect_recovery)
    env.reconfigure(recovery_connect=factory)
    before = credential_version(env, account.user_id)

    response = Browser().post(
        RESET_COMPLETE_PATH,
        {"reset_token": token, "new_password": NEW_PASSWORD, "recovery_code": codes[0]},
    )

    assert_outcome_unknown(response, secrets=(token, NEW_PASSWORD, codes[0]))
    assert factory.commits == 1
    assert credential_version(env, account.user_id) == before + 1
    env.reconfigure(recovery_connect=env.connect_recovery)
    replay = Browser().post(
        RESET_COMPLETE_PATH,
        {"reset_token": token, "new_password": OTHER_NEW_PASSWORD, "recovery_code": codes[1]},
    )
    assert_failed(replay)
    assert factory.commits == 1
    assert credential_version(env, account.user_id) == before + 1
    assert Browser().login(account.email, NEW_PASSWORD).status_code == 200


def test_an_unknown_commit_of_a_password_change_is_a_503_and_is_not_retried(setting):
    env = setting.env
    account = setting.member
    browser = sign_in(env, account)
    step_up(env, browser, account, "password-change")
    factory = CommitThenFailFactory(env.connect_credential)
    env.reconfigure(credential_connect=factory)
    before = credential_version(env, account.user_id)

    response = browser.post(PASSWORD_PATH, {"new_password": NEW_PASSWORD})

    assert_outcome_unknown(response, secrets=(NEW_PASSWORD,))
    assert factory.commits == 1
    assert credential_version(env, account.user_id) == before + 1
    env.reconfigure(credential_connect=env.connect_credential)
    replay = browser.post(PASSWORD_PATH, {"new_password": OTHER_NEW_PASSWORD})
    assert replay.status_code in (401, 403)
    assert factory.commits == 1
    assert credential_version(env, account.user_id) == before + 1


def test_an_unknown_commit_of_an_invitation_is_a_503_that_sends_nothing_and_is_not_retried(
    setting,
):
    # The issue runs two transactions of the application account, each with a
    # connection of its own (carelog/services/invitations.py): first the short
    # read transaction that checks the admin (_read_admin_organization), then
    # the write transaction that inserts the invitation (_issue). The commit of
    # the SECOND one is the unknown one.
    env = setting.env
    admin_browser = sign_in(env, setting.admin)
    factory = CommitThenFailOnNthFactory(env.connect_app, 2)
    env.monkeypatch.setattr("carelog.services.invitations.get_postgres_connection", factory)
    invitations = env.count("invitations")
    mails = len(env.mailbox.messages)

    response = admin_browser.post(
        INVITATIONS_PATH,
        {"email": "unknown.invite@example.com", "role": "worker"},
        org=setting.org,
    )

    assert_outcome_unknown(response)
    # One failed commit, and no third connection: the write was not retried
    assert factory.commits == 1
    assert factory.connections == 2
    # The invitation was really committed, and nothing was sent
    assert env.count("invitations") == invitations + 1
    env.cursor.execute(
        "SELECT COUNT(*) FROM invitations WHERE email_key = 'unknown.invite@example.com'"
    )
    assert env.cursor.fetchone()[0] == 1
    assert len(env.mailbox.messages) == mails


def test_an_unknown_commit_of_a_provisioning_is_a_503_and_a_replay_resolves_it(founding):
    env = founding.env
    browser = ready_founder(founding)
    factory = CommitThenFailFactory(env.connect_app)
    env.monkeypatch.setattr(
        "carelog.services.platform_provisioning.get_postgres_connection", factory
    )
    organizations = env.count("organizations")
    body = provision_body()

    response = browser.post(PLATFORM_PATH, body)

    assert_outcome_unknown(response)
    assert factory.commits == 1
    assert env.count("organizations") == organizations + 1
    env.monkeypatch.setattr(
        "carelog.services.platform_provisioning.get_postgres_connection", env.connect_app
    )
    replay = browser.post(PLATFORM_PATH, body)
    assert replay.status_code == 200
    env.cursor.execute("SELECT MAX(id) FROM organizations")
    assert replay.json() == {"organization_id": env.cursor.fetchone()[0]}
    assert env.count("organizations") == organizations + 1
    assert factory.commits == 1
