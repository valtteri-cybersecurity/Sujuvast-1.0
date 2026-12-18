"""Independent attack tests of the account lifecycle over HTTP (SEC-V1-04).

These tests were written by a test engineer who did not write the
implementation. They try to BREAK the lifecycle and so do not repeat the
behavior tests of test_lifecycle_api.py, test_platform_api.py and
test_invitations_api.py. They use the same REAL application, REAL PostgreSQL
runtime roles and real rate limiter store (see auth_http_support.py). A test
that fails here shows a real weakness: do not weaken the test.

What is attacked:

- the bootstrap of the first platform user (A)
- an identity that is pending or in an activation process (B)
- tokens and cookies of one purpose used for another (C)
- expired tokens, processes and proofs (D)
- invitations that outlive the authority of the inviter (E)
- the step-up proof: purpose, session, credential version (F)
- what a password change must end (G)
- control of the mailbox alone, and total loss of the factors (H)
- the restricted recovery proof (I)
- failures of the limiter, the database and the key service (J)
- notification failures and duplicate deliveries (K)
- secrets in the database, the log and the responses (L)

Every account, address, password and key is synthetic.
"""

import logging
import uuid
from datetime import timedelta

import pytest

from carelog.api.route_protection import PUBLIC_ROUTES
from carelog.api.session_transport import ACTIVATION_COOKIE_NAME
from carelog.api.session_transport import MFA_COOKIE_NAME
from carelog.api.session_transport import RECOVERY_COOKIE_NAME
from carelog.api.session_transport import SESSION_COOKIE_NAME
from carelog.api.session_transport import STEP_UP_COOKIE_NAME
from carelog.notifications.delivery import LifecycleNotifier
from carelog.notifications.provider import KIND_INVITATION_BOOTSTRAP
from carelog.notifications.provider import KIND_INVITATION_EXISTING_ACCOUNT
from carelog.notifications.provider import KIND_INVITATION_NEW_ACCOUNT
from carelog.notifications.provider import KIND_PASSWORD_RESET
from carelog.notifications.provider import KIND_SECURITY_MFA_CHANGED
from carelog.notifications.provider import KIND_SECURITY_PASSWORD_CHANGED
from carelog.security.errors import KeyUnavailableError
from carelog.security.lifecycle_gates import InvitationIssuer
from carelog.security.lifecycle_policy import DEVELOPMENT_INVITATION_ISSUE_POLICY
from carelog.security.lifecycle_policy import DEVELOPMENT_LIFECYCLE_TOKEN_POLICY
from carelog.security.lifecycle_policy import DEVELOPMENT_PASSWORD_RESET_REQUEST_POLICY
from carelog.security.lifecycle_policy import DEVELOPMENT_REAUTHENTICATION_POLICY
from carelog.security.mfa_policy import DEVELOPMENT_ACCOUNT_RECOVERY_POLICY
from carelog.security.operator_commands import OperatorCommands
from carelog.security.rate_limiter import StoreUnavailableError
from tests.document_support import accept_body
from tests.api.auth_http_support import ORIGIN
from tests.api.auth_http_support import PASSWORD
from tests.api.auth_http_support import SESSION_PATH
from tests.api.auth_http_support import Account
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import assert_generic_unavailable
from tests.api.auth_http_support import error_signature
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import list_routes
from tests.api.auth_http_support import make_organization
from tests.api.auth_http_support import refuse_connection
from tests.api.auth_http_support import relaxed_policy
from tests.api.auth_http_support import runtime_roles
from tests.api.auth_http_support import seed_account
from tests.api.auth_http_support import world
from tests.api.test_auth_failures_http import BrokenProvider
from tests.api.test_auth_failures_http import FailingStore
from tests.api.test_lifecycle_api import ACCEPT_PATH
from tests.api.test_lifecycle_api import ACTIVATION_COMPLETE_PATH
from tests.api.test_lifecycle_api import ACTIVATION_START_PATH
from tests.api.test_lifecycle_api import CLIENTS_PATH
from tests.api.test_lifecycle_api import COOKIE_ROUTES
from tests.api.test_lifecycle_api import INVITATIONS_PATH
from tests.api.test_lifecycle_api import MEMBERSHIPS_PATH
from tests.api.test_lifecycle_api import MFA_CONFIRM_PATH
from tests.api.test_lifecycle_api import MFA_REPLACE_PATH
from tests.api.test_lifecycle_api import MFA_STATUS_PATH
from tests.api.test_lifecycle_api import NEW_PASSWORD
from tests.api.test_lifecycle_api import OTHER_NEW_PASSWORD
from tests.api.test_lifecycle_api import PASSWORD_PATH
from tests.api.test_lifecycle_api import RECOVERY_CODES_PATH
from tests.api.test_lifecycle_api import RECOVERY_PATH
from tests.api.test_lifecycle_api import RECOVERY_START_PATH
from tests.api.test_lifecycle_api import REDEEM_PATH
from tests.api.test_lifecycle_api import RESET_COMPLETE_PATH
from tests.api.test_lifecycle_api import RESET_REQUEST_PATH
from tests.api.test_lifecycle_api import STEP_UP_PATH
from tests.api.test_lifecycle_api import STEP_UP_REQUIRED
from tests.api.test_lifecycle_api import UNKNOWN_RECOVERY_CODE
from tests.api.test_lifecycle_api import assert_failed
from tests.api.test_lifecycle_api import assert_no_cookies_set
from tests.api.test_lifecycle_api import invite_new_address
from tests.api.test_lifecycle_api import mails_of_kind
from tests.api.test_lifecycle_api import new_recovery_codes
from tests.api.test_lifecycle_api import post_step_up
from tests.api.test_lifecycle_api import redeem_body
from tests.api.test_lifecycle_api import request_reset
from tests.api.test_lifecycle_api import reset_body
from tests.api.test_lifecycle_api import seed_of
from tests.api.test_lifecycle_api import setting
from tests.api.test_lifecycle_api import sign_in
from tests.api.test_lifecycle_api import start_challenge
from tests.api.test_lifecycle_api import step_up
from tests.api.test_lifecycle_api import wrong_code_for
from tests.api.test_platform_api import PLATFORM_PATH
from tests.lifecycle_attack_support import database_hits
from tests.lifecycle_attack_support import factor_fingerprint
from tests.lifecycle_attack_support import log_hits
from tests.lifecycle_attack_support import response_hits
from tests.test_mfa_flow import code_at

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, http_env, runtime_roles, setting, world)

USERS_PATH = "/api/v1/users"
THIRD_PASSWORD = "synthetic lifecycle passphrase 9"
BOOTSTRAP_REFERENCE = "ATTACK-1"


# HELPERS


def user_id_of(env, email):
    env.cursor.execute("SELECT id FROM users WHERE lower(email) = lower(%s)", (email,))
    return env.cursor.fetchone()[0]


def make_operator(env, runtime_roles):
    # The operator commands with the real "operator" capability of the database
    owner, create_role = runtime_roles
    role, connect = create_role("operator")
    notifier = LifecycleNotifier(env.mailbox, ORIGIN)
    return OperatorCommands(connect, notifier=notifier)


def last_link_token(env):
    messages = env.mailbox.messages
    return messages[len(messages) - 1].link_token


def redeem_and_start(env, token, password=NEW_PASSWORD):
    # An invitation is redeemed and the authenticator enrollment is started.
    # Returns (browser with the activation cookie, enrollment, seed).
    visitor = Browser()
    redeemed = visitor.post(REDEEM_PATH, redeem_body(token, password=password))
    assert redeemed.status_code == 200
    started = visitor.post(ACTIVATION_START_PATH)
    assert started.status_code == 200
    enrollment = started.json()
    return visitor, enrollment, seed_of(enrollment)


def complete_activation(env, visitor, enrollment, seed):
    return visitor.post(
        ACTIVATION_COMPLETE_PATH,
        {"authenticator_id": enrollment["authenticator_id"], "code": code_at(seed, env.clock)},
    )


class Onboarded:
    # A person who went through the whole way from an invitation
    def __init__(self, account, codes, enrollment):
        self.account = account
        self.codes = codes
        self.enrollment = enrollment


def onboard(env, inviter_browser, org, email, password=NEW_PASSWORD, role="worker"):
    token = invite_new_address(env, inviter_browser, org, email, role)
    visitor, enrollment, seed = redeem_and_start(env, token, password)
    completed = complete_activation(env, visitor, enrollment, seed)
    assert completed.status_code == 200
    account = Account(user_id_of(env, email), email, password, seed)
    return Onboarded(account, completed.json()["recovery_codes"], enrollment)


def count_platform_holders(env):
    env.cursor.execute(
        "SELECT COUNT(*) FROM platform_permissions WHERE permission = 'organization-provisioning'"
    )
    return env.cursor.fetchone()[0]


def count_session_cookies(browser):
    count = 0
    for response in browser.history:
        for text in response.headers.get_list("set-cookie"):
            if text.startswith(SESSION_COOKIE_NAME + "="):
                count += 1
    return count


def provision_body(key=None):
    if key is None:
        key = str(uuid.uuid4())
    return {"request_key": key, "name": "Attack Organization", "industry": "cleaning"}


# A. THE BOOTSTRAP OF THE FIRST PLATFORM USER


def test_there_is_no_public_route_that_bootstraps_or_grants_a_platform_user(http_env):
    # Detects: a public endpoint (or any route) that makes the first platform user
    for route in list_routes():
        assert "bootstrap" not in route.path
        if "platform" in route.path:
            assert route.kind != "public"
    for method, path in PUBLIC_ROUTES:
        assert "platform" not in path


def test_a_second_bootstrap_is_refused_while_the_first_activation_is_in_progress(
    http_env, runtime_roles
):
    # The first bootstrap invitation is redeemed (consumed) but its activation is
    # not complete: no platform holder exists yet and no invitation is "open".
    # The operator command must still refuse a second bootstrap.
    env = http_env
    commands = make_operator(env, runtime_roles)
    first = commands.bootstrap_platform_user(BOOTSTRAP_REFERENCE, "first.platform@example.com")
    assert first.exit_code == 0
    visitor, enrollment, seed = redeem_and_start(env, last_link_token(env))
    assert count_platform_holders(env) == 0

    second = commands.bootstrap_platform_user(BOOTSTRAP_REFERENCE, "second.platform@example.com")

    assert second.exit_code == 2
    assert env.count("invitations") == 1
    assert len(mails_of_kind(env, KIND_INVITATION_BOOTSTRAP)) == 1


def test_two_bootstrap_activations_never_leave_two_platform_holders(http_env, runtime_roles):
    # The consequence of the window above: both people finish their activation
    env = http_env
    commands = make_operator(env, runtime_roles)
    first = commands.bootstrap_platform_user(BOOTSTRAP_REFERENCE, "first.platform@example.com")
    assert first.exit_code == 0
    first_visitor, first_enrollment, first_seed = redeem_and_start(env, last_link_token(env))

    second = commands.bootstrap_platform_user(BOOTSTRAP_REFERENCE, "second.platform@example.com")
    if second.exit_code == 0:
        second_visitor, second_enrollment, second_seed = redeem_and_start(
            env, last_link_token(env), OTHER_NEW_PASSWORD
        )
        complete_activation(env, second_visitor, second_enrollment, second_seed)
    complete_activation(env, first_visitor, first_enrollment, first_seed)

    assert count_platform_holders(env) <= 1


def test_a_bootstrap_token_is_single_use_and_is_no_member_invitation(setting, runtime_roles):
    env = setting.env
    commands = make_operator(env, runtime_roles)
    assert commands.bootstrap_platform_user(BOOTSTRAP_REFERENCE, "boot.platform@example.com").exit_code == 0
    token = last_link_token(env)
    # An active signed-in person cannot accept the bootstrap invitation
    member_browser = sign_in(env, setting.member)

    accepted = member_browser.post(ACCEPT_PATH, accept_body(token))

    assert_failed(accepted)
    assert count_platform_holders(env) == 0
    first = Browser().post(REDEEM_PATH, redeem_body(token))
    second = Browser().post(REDEEM_PATH, redeem_body(token))
    assert first.status_code == 200
    assert_failed(second)


# B. A PENDING IDENTITY GETS NOTHING


def test_a_pending_identity_gets_no_session_and_no_access_before_the_activation_is_complete(
    setting,
):
    env = setting.env
    admin_browser = sign_in(env, setting.admin)
    email = "pending.attack@example.com"
    token = invite_new_address(env, admin_browser, setting.org, email)
    visitor, enrollment, seed = redeem_and_start(env, token)
    activation_value = visitor.cookies[ACTIVATION_COOKIE_NAME]
    user_id = user_id_of(env, email)

    # The password alone gives nothing, and the second factor is not enrolled
    assert Browser().login(email, NEW_PASSWORD).status_code == 401
    # The activation cookie is no session, in its own slot or in the session slot
    stolen = Browser()
    stolen.cookies[SESSION_COOKIE_NAME] = activation_value
    for browser in (visitor, stolen):
        assert browser.get(SESSION_PATH).status_code == 401
        assert browser.get(CLIENTS_PATH, org=setting.org).status_code == 401
        assert browser.get(MEMBERSHIPS_PATH).status_code == 401
        assert browser.post(PLATFORM_PATH, provision_body()).status_code == 401
        assert browser.post(PASSWORD_PATH, {"new_password": THIRD_PASSWORD}).status_code == 401
        assert browser.get(INVITATIONS_PATH, org=setting.org).status_code == 401
    # A wrong code does not finish the activation
    wrong = visitor.post(
        ACTIVATION_COMPLETE_PATH,
        {
            "authenticator_id": enrollment["authenticator_id"],
            "code": wrong_code_for(code_at(seed, env.clock)),
        },
    )
    assert_failed(wrong)

    env.cursor.execute("SELECT lifecycle_state, is_active FROM users WHERE id = %s", (user_id,))
    assert env.cursor.fetchone() == ("pending", False)
    assert env.count("sessions", user_id) == 0
    assert count_session_cookies(visitor) == 0
    assert Browser().login(email, NEW_PASSWORD).status_code == 401


def test_a_pending_identity_cannot_found_an_organization_even_with_the_permission(setting):
    # Even a platform permission row of a pending identity gives no organization
    env = setting.env
    admin_browser = sign_in(env, setting.admin)
    email = "pending.founder.attack@example.com"
    token = invite_new_address(env, admin_browser, setting.org, email)
    visitor, enrollment, seed = redeem_and_start(env, token)
    user_id = user_id_of(env, email)
    env.cursor.execute(
        "INSERT INTO platform_permissions (user_id, permission, sequence, operator_reference) "
        "VALUES (%s, 'organization-provisioning', 1, 'ATTACK-2')",
        (user_id,),
    )
    before = env.count("organizations")

    response = visitor.post(PLATFORM_PATH, provision_body())
    login = Browser().login(email, NEW_PASSWORD)

    assert response.status_code == 401
    assert login.status_code == 401
    assert env.count("organizations") == before


# C. TOKENS AND COOKIES OF ONE PURPOSE USED FOR ANOTHER


def test_a_reset_token_is_neither_an_invitation_nor_an_acceptance(setting):
    env = setting.env
    account = setting.member
    reset_token = request_reset(env, account.email)
    before = env.count("users")

    redeemed = Browser().post(REDEEM_PATH, redeem_body(reset_token))
    browser = sign_in(env, account)
    accepted = browser.post(ACCEPT_PATH, accept_body(reset_token))

    assert_failed(redeemed)
    assert_failed(accepted)
    assert env.count("users") == before
    # The reset token still works for its own purpose
    done = Browser().post(RESET_COMPLETE_PATH, reset_body(reset_token, account, env))
    assert done.status_code == 204


def test_process_cookies_are_not_interchangeable(setting):
    env = setting.env
    account = setting.member
    codes = new_recovery_codes(env, account)
    admin_browser = sign_in(env, setting.admin)
    token = invite_new_address(env, admin_browser, setting.org, "interchange.attack@example.com")

    activation_browser = Browser()
    assert activation_browser.post(REDEEM_PATH, redeem_body(token)).status_code == 200
    challenge_browser = start_challenge(account)
    recovery_browser = start_challenge(account)
    assert recovery_browser.post(RECOVERY_PATH, {"recovery_code": codes[0]}).status_code == 200
    proof_browser = sign_in(env, account)
    proof_value = step_up(env, proof_browser, account, "password-change")
    other_session = sign_in(env, account)

    real = {
        ACTIVATION_COOKIE_NAME: activation_browser.cookies[ACTIVATION_COOKIE_NAME],
        MFA_COOKIE_NAME: challenge_browser.mfa_token,
        RECOVERY_COOKIE_NAME: recovery_browser.cookies[RECOVERY_COOKIE_NAME],
        STEP_UP_COOKIE_NAME: proof_value,
    }

    # Every process cookie route accepts its own cookie only
    for path, body, cookie_name in COOKIE_ROUTES:
        for other_name in real:
            if other_name == cookie_name:
                continue
            response = Browser().post(path, body, cookie_overrides={cookie_name: real[other_name]})
            assert_failed(response)
    # None of them is a session
    for name in real:
        browser = Browser()
        browser.cookies[SESSION_COOKIE_NAME] = real[name]
        assert browser.get(SESSION_PATH).status_code == 401
    # None of them is a step-up proof (and a session token is not one either)
    stolen_values = [
        real[ACTIVATION_COOKIE_NAME],
        real[MFA_COOKIE_NAME],
        real[RECOVERY_COOKIE_NAME],
        other_session.session_token,
    ]
    for value in stolen_values:
        response = other_session.post(
            PASSWORD_PATH,
            {"new_password": THIRD_PASSWORD},
            cookie_overrides={STEP_UP_COOKIE_NAME: value},
        )
        assert response.status_code == 403
        assert response.json() == STEP_UP_REQUIRED
    assert Browser().login(account.email, account.password).status_code == 200

    # The wrong presentations burned nothing: every real token still works
    assert activation_browser.post(ACTIVATION_START_PATH).status_code == 200
    assert recovery_browser.post(RECOVERY_START_PATH).status_code == 200
    assert proof_browser.post(PASSWORD_PATH, {"new_password": NEW_PASSWORD}).status_code == 204


# D. EXPIRED TOKENS, PROCESSES AND PROOFS


EXPIRE_STATEMENTS = {
    "invitations": (
        "UPDATE invitations SET issued_at = issued_at - interval '30 days', "
        "expires_at = expires_at - interval '30 days'"
    ),
    "password_resets": (
        "UPDATE password_resets SET issued_at = issued_at - interval '30 days', "
        "expires_at = expires_at - interval '30 days'"
    ),
    "account_activations": (
        "UPDATE account_activations SET issued_at = issued_at - interval '30 days', "
        "expires_at = expires_at - interval '30 days'"
    ),
    "step_up_proofs": (
        "UPDATE step_up_proofs SET issued_at = issued_at - interval '30 days', "
        "expires_at = expires_at - interval '30 days'"
    ),
}


@pytest.mark.parametrize("kind", ["invitation", "reset", "activation", "step-up"])
def test_an_expired_token_process_or_proof_is_refused(setting, kind):
    env = setting.env
    account = setting.member
    admin_browser = sign_in(env, setting.admin)
    fingerprint = factor_fingerprint(env.cursor, account.user_id)

    if kind == "invitation":
        token = invite_new_address(env, admin_browser, setting.org, "expired.attack@example.com")
        env.cursor.execute(EXPIRE_STATEMENTS["invitations"])
        response = Browser().post(REDEEM_PATH, redeem_body(token))
        assert_failed(response)
        assert env.count("invitation_consumptions") == 0
    elif kind == "reset":
        token = request_reset(env, account.email)
        env.cursor.execute(EXPIRE_STATEMENTS["password_resets"])
        response = Browser().post(RESET_COMPLETE_PATH, reset_body(token, account, env))
        assert_failed(response)
        assert env.count("password_reset_consumptions") == 0
        assert factor_fingerprint(env.cursor, account.user_id) == fingerprint
    elif kind == "activation":
        token = invite_new_address(env, admin_browser, setting.org, "expired.process@example.com")
        visitor, enrollment, seed = redeem_and_start(env, token)
        env.cursor.execute(EXPIRE_STATEMENTS["account_activations"])
        late = complete_activation(env, visitor, enrollment, seed)
        again = visitor.post(ACTIVATION_START_PATH)
        assert_failed(late)
        assert_failed(again)
        assert env.count("account_activation_completions") == 0
    else:
        browser = sign_in(env, account)
        step_up(env, browser, account, "password-change")
        env.cursor.execute(EXPIRE_STATEMENTS["step_up_proofs"])
        response = browser.post(PASSWORD_PATH, {"new_password": NEW_PASSWORD})
        assert response.status_code == 403
        assert response.json() == STEP_UP_REQUIRED
        assert factor_fingerprint(env.cursor, account.user_id) == fingerprint


# E. INVITATIONS THAT OUTLIVE THE AUTHORITY OF THE INVITER


def make_second_admin(setting):
    return seed_account(
        setting.env,
        "second.admin.attack@example.com",
        memberships=((setting.org, "admin"),),
    )


def change_authority(env, setting, other_browser, inviter_id, change):
    if change == "demoted":
        response = other_browser.send(
            "PATCH", USERS_PATH + "/" + str(inviter_id), body={"role": "worker"}, org=setting.org
        )
        assert response.status_code == 204
    elif change == "deactivated":
        response = other_browser.post(
            USERS_PATH + "/" + str(inviter_id) + "/deactivate", org=setting.org
        )
        assert response.status_code == 204
    else:
        env.cursor.execute(
            "UPDATE organizations SET is_active = FALSE WHERE id = %s", (setting.org,)
        )


@pytest.mark.parametrize("change", ["demoted", "deactivated", "organization_inactive"])
def test_an_open_invitation_dies_with_the_authority_of_its_inviter(setting, change):
    env = setting.env
    second = make_second_admin(setting)
    inviter_browser = sign_in(env, setting.admin)
    other_browser = sign_in(env, second)
    token = invite_new_address(env, inviter_browser, setting.org, "authority.attack@example.com")
    users_before = env.count("users")

    change_authority(env, setting, other_browser, setting.admin.user_id, change)
    response = Browser().post(REDEEM_PATH, redeem_body(token))

    assert_failed(response)
    assert env.count("users") == users_before
    assert env.count("invitation_consumptions") == 0


@pytest.mark.parametrize("change", ["demoted", "deactivated", "organization_inactive"])
def test_an_activation_in_progress_dies_with_the_authority_of_the_inviter(setting, change):
    env = setting.env
    second = make_second_admin(setting)
    inviter_browser = sign_in(env, setting.admin)
    other_browser = sign_in(env, second)
    email = "authority.process@example.com"
    token = invite_new_address(env, inviter_browser, setting.org, email)
    visitor, enrollment, seed = redeem_and_start(env, token)
    user_id = user_id_of(env, email)

    change_authority(env, setting, other_browser, setting.admin.user_id, change)
    completed = complete_activation(env, visitor, enrollment, seed)

    assert_failed(completed)
    env.cursor.execute("SELECT lifecycle_state FROM users WHERE id = %s", (user_id,))
    assert env.cursor.fetchone()[0] == "pending"
    assert Browser().login(email, NEW_PASSWORD).status_code == 401


def test_a_deactivated_account_is_not_revived_by_an_old_or_a_new_invitation(
    setting, runtime_roles
):
    env = setting.env
    commands = make_operator(env, runtime_roles)
    carol = setting.member
    org_b = make_organization(env, "Attack organization B")
    bob = seed_account(env, "bob.attack@example.com", memberships=((org_b, "admin"),))
    bob_browser = sign_in(env, bob)
    old_token = invite_new_address(env, bob_browser, org_b, carol.email)

    deactivated = commands.deactivate_account(BOOTSTRAP_REFERENCE, carol.email)
    assert deactivated.exit_code == 0
    old = Browser().post(REDEEM_PATH, redeem_body(old_token))
    # A new invitation for the deactivated address gets the same uniform answer
    issued = bob_browser.post(
        INVITATIONS_PATH, {"email": carol.email, "role": "worker"}, org=org_b
    )
    assert issued.status_code == 202
    new_responses = []
    for message in env.mailbox.messages:
        if message.recipient != carol.email:
            continue
        if message.kind not in (KIND_INVITATION_NEW_ACCOUNT, KIND_INVITATION_EXISTING_ACCOUNT):
            continue
        if message.link_token == old_token:
            continue
        new_responses.append(Browser().post(REDEEM_PATH, redeem_body(message.link_token)))

    assert_failed(old)
    for response in new_responses:
        assert_failed(response)
    env.cursor.execute(
        "SELECT lifecycle_state, is_active FROM users WHERE id = %s", (carol.user_id,)
    )
    assert env.cursor.fetchone() == ("deactivated", False)
    env.cursor.execute(
        "SELECT COUNT(*) FROM organization_memberships WHERE organization_id = %s AND user_id = %s",
        (org_b, carol.user_id),
    )
    assert env.cursor.fetchone()[0] == 0
    assert Browser().login(carol.email, carol.password).status_code == 401


def test_removing_one_membership_keeps_the_identity_and_its_other_memberships(world):
    env = world.env
    org_a = world.org["A"]
    org_b = world.org["B"]
    dual_id = world.user["dual"]
    alice = world.browser("alice")
    dual = world.browser("dual")
    assert dual.get(CLIENTS_PATH, org=org_b).status_code == 200

    response = alice.post(USERS_PATH + "/" + str(dual_id) + "/deactivate", org=org_a)

    assert response.status_code == 204
    env.cursor.execute("SELECT lifecycle_state, is_active FROM users WHERE id = %s", (dual_id,))
    assert env.cursor.fetchone() == ("active", True)
    assert dual.get(CLIENTS_PATH, org=org_a).status_code == 403
    assert dual.get(CLIENTS_PATH, org=org_b).status_code == 200


# F. THE STEP-UP PROOF


STEP_UP_PURPOSES = ("password-change", "mfa-change", "recovery-codes", "organization-provision")


def send_for_purpose(browser, purpose):
    # The one request of a purpose that needs its proof
    if purpose == "password-change":
        return browser.post(PASSWORD_PATH, {"new_password": THIRD_PASSWORD})
    if purpose == "mfa-change":
        return browser.post(MFA_REPLACE_PATH)
    if purpose == "recovery-codes":
        return browser.post(RECOVERY_CODES_PATH)
    return browser.post(PLATFORM_PATH, provision_body())


def make_wrong_pairs():
    pairs = []
    for given in STEP_UP_PURPOSES:
        for wanted in STEP_UP_PURPOSES:
            if given != wanted:
                pairs.append((given, wanted))
    return pairs


@pytest.mark.parametrize("given,wanted", make_wrong_pairs())
def test_a_proof_works_only_for_its_own_purpose(setting, given, wanted):
    env = setting.env
    account = setting.member
    # The account also holds the platform permission, so only the purpose of
    # the proof can stop the request
    env.cursor.execute(
        "INSERT INTO platform_permissions (user_id, permission, sequence, operator_reference) "
        "VALUES (%s, 'organization-provisioning', 1, 'ATTACK-3')",
        (account.user_id,),
    )
    browser = sign_in(env, account)
    step_up(env, browser, account, given)
    fingerprint = factor_fingerprint(env.cursor, account.user_id)
    organizations = env.count("organizations")

    response = send_for_purpose(browser, wanted)

    assert response.status_code == 403
    assert response.json() == STEP_UP_REQUIRED
    assert factor_fingerprint(env.cursor, account.user_id) == fingerprint
    assert env.count("organizations") == organizations
    assert env.count("step_up_proof_consumptions") == 0


def test_a_proof_of_one_session_is_refused_in_another_session_of_the_same_account(setting):
    env = setting.env
    account = setting.member
    first = sign_in(env, account)
    proof = step_up(env, first, account, "password-change")
    second = sign_in(env, account)

    response = second.post(
        PASSWORD_PATH,
        {"new_password": THIRD_PASSWORD},
        cookie_overrides={STEP_UP_COOKIE_NAME: proof},
    )

    assert response.status_code == 403
    assert response.json() == STEP_UP_REQUIRED
    assert Browser().login(account.email, account.password).status_code == 200
    assert env.count("step_up_proof_consumptions") == 0


def test_a_proof_is_refused_after_the_credential_changed_underneath_it(setting):
    env = setting.env
    account = setting.member
    browser = sign_in(env, account)
    step_up(env, browser, account, "password-change")
    fingerprint = factor_fingerprint(env.cursor, account.user_id)
    # The credential version moves without a new generation, as a restored or
    # replayed state could leave it
    env.cursor.execute(
        "UPDATE password_credentials SET version = version + 1 WHERE user_id = %s",
        (account.user_id,),
    )
    moved = factor_fingerprint(env.cursor, account.user_id)

    response = browser.post(PASSWORD_PATH, {"new_password": THIRD_PASSWORD})

    assert response.status_code in (401, 403)
    assert response.status_code != 204
    assert factor_fingerprint(env.cursor, account.user_id) == moved
    assert moved != fingerprint


# G. WHAT A PASSWORD CHANGE MUST END


def test_a_password_change_ends_every_older_session_proof_token_challenge_and_recovery_proof(
    setting,
):
    env = setting.env
    account = setting.member
    codes = new_recovery_codes(env, account)
    other_device = sign_in(env, account)
    other_proof = step_up(env, other_device, account, "mfa-change")
    reset_token = request_reset(env, account.email)
    challenger = start_challenge(account)
    recovering = start_challenge(account)
    assert recovering.post(RECOVERY_PATH, {"recovery_code": codes[0]}).status_code == 200
    browser = sign_in(env, account)
    step_up(env, browser, account, "password-change")

    changed = browser.post(PASSWORD_PATH, {"new_password": NEW_PASSWORD})

    assert changed.status_code == 204
    assert other_device.get(SESSION_PATH).status_code == 401
    assert browser.get(SESSION_PATH).status_code == 401
    # A new session with the new password cannot use an old proof
    fresh = Account(account.user_id, account.email, NEW_PASSWORD, account.seed)
    fresh_browser = sign_in(env, fresh)
    stale = fresh_browser.post(MFA_REPLACE_PATH, cookie_overrides={STEP_UP_COOKIE_NAME: other_proof})
    assert stale.status_code == 403
    assert stale.json() == STEP_UP_REQUIRED
    # An old reset token is dead, also with a valid second factor
    old_reset = Browser().post(RESET_COMPLETE_PATH, reset_body(reset_token, fresh, env))
    assert_failed(old_reset)
    # An open MFA challenge is dead, also with a valid code
    env.clock.advance(timedelta(seconds=30))
    challenge_code = code_at(account.seed, env.clock)
    assert challenger.verify(challenge_code).status_code == 401
    # The recovery proof is dead
    assert_failed(recovering.post(RECOVERY_START_PATH))
    # The old password does not sign in
    assert Browser().login(account.email, PASSWORD).status_code == 401
    assert Browser().login(account.email, NEW_PASSWORD).status_code == 200


# H. THE MAILBOX ALONE, AND TOTAL LOSS OF THE FACTORS


def test_control_of_the_mailbox_alone_changes_no_factor_and_gives_no_session(setting):
    env = setting.env
    account = setting.member
    new_recovery_codes(env, account)
    token = request_reset(env, account.email)
    fingerprint = factor_fingerprint(env.cursor, account.user_id)
    env.clock.advance(timedelta(seconds=30))
    good_code = code_at(account.seed, env.clock)
    attempts = (
        {"reset_token": token, "new_password": THIRD_PASSWORD},
        {"reset_token": token, "new_password": THIRD_PASSWORD, "code": wrong_code_for(good_code)},
        {"reset_token": token, "new_password": THIRD_PASSWORD, "recovery_code": UNKNOWN_RECOVERY_CODE},
        {
            "reset_token": token,
            "new_password": THIRD_PASSWORD,
            "code": good_code,
            "disable_mfa": True,
        },
        {
            "reset_token": token,
            "new_password": THIRD_PASSWORD,
            "code": good_code,
            "authenticator_id": 1,
        },
    )

    for body in attempts:
        response = Browser().post(RESET_COMPLETE_PATH, body)
        assert response.status_code in (401, 422)
        assert_no_cookies_set(response)

    assert factor_fingerprint(env.cursor, account.user_id) == fingerprint
    assert len(mails_of_kind(env, KIND_SECURITY_PASSWORD_CHANGED)) == 0
    assert len(mails_of_kind(env, KIND_SECURITY_MFA_CHANGED)) == 0
    # With the token and a real factor only the password changes: no factor,
    # no recovery code and no session
    done = Browser().post(RESET_COMPLETE_PATH, reset_body(token, account, env))
    assert done.status_code == 204
    assert_no_cookies_set(done)
    after = factor_fingerprint(env.cursor, account.user_id)
    assert after[0:6] == fingerprint[0:6]
    assert len(mails_of_kind(env, KIND_SECURITY_MFA_CHANGED)) == 0


def test_total_loss_of_the_factors_has_no_path_even_with_password_and_mailbox(setting):
    # The person has the password and the mailbox, but neither the
    # authenticator nor a recovery code
    env = setting.env
    account = setting.member
    fingerprint = factor_fingerprint(env.cursor, account.user_id)
    attacker = Browser()
    assert attacker.login(account.email, account.password).status_code == 200
    token = request_reset(env, account.email)
    guesses = (
        "AAAAAAAAAAAAAAAAAAAAAA",
        "BBBBBBBBBBBBBBBBBBBBBB",
        "abcdefghijklmnopqrstuv",
        "0123456789012345678901",
    )

    responses = []
    for guess in guesses:
        responses.append(attacker.post(RECOVERY_PATH, {"recovery_code": guess}))
        responses.append(
            Browser().post(
                RESET_COMPLETE_PATH,
                {"reset_token": token, "new_password": THIRD_PASSWORD, "recovery_code": guess},
            )
        )
    env.clock.advance(timedelta(seconds=30))
    responses.append(attacker.verify(wrong_code_for(code_at(account.seed, env.clock))))
    responses.append(Browser().post(RESET_COMPLETE_PATH, {"reset_token": token, "new_password": THIRD_PASSWORD}))

    for response in responses:
        assert response.status_code in (401, 422)
    assert count_session_cookies(attacker) == 0
    assert RECOVERY_COOKIE_NAME not in attacker.cookies
    assert factor_fingerprint(env.cursor, account.user_id) == fingerprint
    assert env.count("sessions", account.user_id) == 0


def test_no_admin_or_operator_path_sets_or_shows_a_password_or_a_factor(setting):
    env = setting.env
    admin_browser = sign_in(env, setting.admin)
    member = setting.member
    fingerprint = factor_fingerprint(env.cursor, member.user_id)
    url = USERS_PATH + "/" + str(member.user_id)

    forbidden_changes = (
        {"password": THIRD_PASSWORD},
        {"new_password": THIRD_PASSWORD},
        {"verifier": "$argon2id$synthetic"},
        {"mfa_seed": "A" * 32},
        {"authenticator_id": 1},
        {"recovery_codes": []},
        {"lifecycle_state": "active"},
        {"email": "taken.over@example.com"},
    )
    for body in forbidden_changes:
        response = admin_browser.send("PATCH", url, body=body, org=setting.org)
        assert response.status_code == 422
    shown = admin_browser.get(url, org=setting.org)
    assert shown.status_code == 200
    text = shown.text.lower()
    for word in ("password", "verifier", "seed", "recovery", "digest", "secret"):
        assert word not in text
    assert factor_fingerprint(env.cursor, member.user_id) == fingerprint
    # No route of the application takes a password or a factor for another user
    for route in list_routes():
        assert "password" not in route.path or route.path.startswith("/api/v1/auth/")
        assert "{user_id}" not in route.path or "password" not in route.path


# I. THE RESTRICTED RECOVERY PROOF


RECOVERY_ATTACK_ROUTES = (
    ("GET", SESSION_PATH, None, False),
    ("GET", CLIENTS_PATH, None, True),
    ("GET", MFA_STATUS_PATH, None, False),
    ("GET", MEMBERSHIPS_PATH, None, False),
    ("GET", USERS_PATH, None, True),
    ("GET", INVITATIONS_PATH, None, True),
    ("POST", INVITATIONS_PATH, {"email": "recovery.attack@example.com", "role": "worker"}, True),
    ("POST", PASSWORD_PATH, {"new_password": THIRD_PASSWORD}, False),
    (
        "POST",
        STEP_UP_PATH,
        {"purpose": "password-change", "password": PASSWORD, "code": "123456"},
        False,
    ),
    ("POST", RECOVERY_CODES_PATH, None, False),
    ("POST", MFA_REPLACE_PATH, None, False),
    ("POST", MFA_CONFIRM_PATH, {"authenticator_id": 1, "code": "123456"}, False),
    ("POST", ACCEPT_PATH, accept_body("A" * 43), False),
)


def test_a_recovery_proof_is_no_session_for_any_route(setting):
    env = setting.env
    account = setting.member
    codes = new_recovery_codes(env, account)
    challenger = start_challenge(account)
    assert challenger.post(RECOVERY_PATH, {"recovery_code": codes[0]}).status_code == 200
    recovery_value = challenger.cookies[RECOVERY_COOKIE_NAME]
    in_session_slot = Browser()
    in_session_slot.cookies[SESSION_COOKIE_NAME] = recovery_value
    organizations = env.count("organizations")
    invitations = env.count("invitations")

    for browser in (challenger, in_session_slot):
        for method, path, body, needs_org in RECOVERY_ATTACK_ROUTES:
            org = None
            if needs_org:
                org = setting.org
            response = browser.send(method, path, body=body, org=org)
            assert response.status_code == 401
        platform = browser.post(PLATFORM_PATH, provision_body())
        assert platform.status_code == 401

    assert env.count("organizations") == organizations
    assert env.count("invitations") == invitations
    assert count_session_cookies(challenger) == 0


# J. FAILURES OF THE LIMITER, THE DATABASE AND THE KEY SERVICE


LIMITER_BASES = {
    "password_reset_limiter": DEVELOPMENT_PASSWORD_RESET_REQUEST_POLICY,
    "lifecycle_token_limiter": DEVELOPMENT_LIFECYCLE_TOKEN_POLICY,
    "reauthentication_limiter": DEVELOPMENT_REAUTHENTICATION_POLICY,
    "recovery_limiter": DEVELOPMENT_ACCOUNT_RECOVERY_POLICY,
}


@pytest.mark.parametrize(
    "name",
    [
        "password_reset_limiter",
        "lifecycle_token_limiter",
        "reauthentication_limiter",
        "recovery_limiter",
        "invitation_issuer",
    ],
)
def test_a_failing_limiter_store_is_a_503_that_burns_and_changes_nothing(setting, name):
    env = setting.env
    account = setting.member
    codes = new_recovery_codes(env, account)
    admin_browser = sign_in(env, setting.admin)
    member_browser = sign_in(env, account)
    invitation_token = invite_new_address(env, admin_browser, setting.org, "limiter.attack@example.com")
    challenger = start_challenge(account)
    healthy = getattr(env.runtime, name)
    failing_store = FailingStore(StoreUnavailableError("synthetic"))
    if name == "invitation_issuer":
        broken = InvitationIssuer(
            limiter=env.make_limiter(
                relaxed_policy(DEVELOPMENT_INVITATION_ISSUE_POLICY), store=failing_store
            )
        )
    else:
        broken = env.make_limiter(relaxed_policy(LIMITER_BASES[name]), store=failing_store)
    env.reconfigure(**{name: broken})
    # The setup above wrote rows too (for example the step-up proof that
    # new_recovery_codes used), so only the change made by the failing request
    # counts: the numbers are measured here, after the setup.
    tables = (
        "password_resets",
        "invitation_consumptions",
        "step_up_proofs",
        "step_up_proof_consumptions",
        "mfa_recovery_code_consumptions",
        "invitations",
    )
    before = {}
    for table in tables:
        before[table] = env.count(table)
    mails = len(env.mailbox.messages)

    if name == "password_reset_limiter":
        response = Browser().post(RESET_REQUEST_PATH, {"email": account.email})
    elif name == "lifecycle_token_limiter":
        response = Browser().post(REDEEM_PATH, redeem_body(invitation_token))
    elif name == "reauthentication_limiter":
        response = post_step_up(env, member_browser, account, "password-change")
    elif name == "recovery_limiter":
        response = challenger.post(RECOVERY_PATH, {"recovery_code": codes[0]})
    else:
        response = admin_browser.post(
            INVITATIONS_PATH, {"email": "limiter.second@example.com", "role": "worker"}, org=setting.org
        )

    assert_generic_unavailable(response)
    for table in tables:
        assert env.count(table) == before[table], table
    assert len(env.mailbox.messages) == mails
    # Nothing was burned: with a healthy limiter the same input works
    env.reconfigure(**{name: healthy})
    if name == "lifecycle_token_limiter":
        assert Browser().post(REDEEM_PATH, redeem_body(invitation_token)).status_code == 200
    elif name == "recovery_limiter":
        assert challenger.post(RECOVERY_PATH, {"recovery_code": codes[0]}).status_code == 200


@pytest.mark.parametrize(
    "part", ["activation_connect", "recovery_connect", "credential_connect"]
)
def test_a_database_failure_of_a_lifecycle_role_is_a_503_that_burns_nothing(setting, part):
    env = setting.env
    account = setting.member
    admin_browser = sign_in(env, setting.admin)
    token = invite_new_address(env, admin_browser, setting.org, "database.attack@example.com")
    reset_token = request_reset(env, account.email)
    browser = sign_in(env, account)
    step_up(env, browser, account, "password-change")
    healthy = getattr(env.runtime, part)
    env.reconfigure(**{part: refuse_connection})
    fingerprint = factor_fingerprint(env.cursor, account.user_id)

    if part == "activation_connect":
        response = Browser().post(REDEEM_PATH, redeem_body(token))
    elif part == "recovery_connect":
        response = Browser().post(RESET_COMPLETE_PATH, reset_body(reset_token, account, env))
    else:
        response = browser.post(PASSWORD_PATH, {"new_password": THIRD_PASSWORD})

    assert_generic_unavailable(response, secrets=(THIRD_PASSWORD, NEW_PASSWORD))
    assert env.count("invitation_consumptions") == 0
    assert env.count("password_reset_consumptions") == 0
    assert env.count("step_up_proof_consumptions") == 0
    assert factor_fingerprint(env.cursor, account.user_id) == fingerprint
    # Nothing was used up: the same input works when the database is back
    env.reconfigure(**{part: healthy})
    if part == "activation_connect":
        assert Browser().post(REDEEM_PATH, redeem_body(token)).status_code == 200
    elif part == "recovery_connect":
        again = Browser().post(RESET_COMPLETE_PATH, reset_body(reset_token, account, env))
        assert again.status_code == 204
    else:
        assert browser.post(PASSWORD_PATH, {"new_password": THIRD_PASSWORD}).status_code == 204


@pytest.mark.parametrize("route", ["activation", "mfa-replacement"])
def test_a_key_service_failure_is_a_503_and_leaves_no_half_enrolled_factor(setting, route):
    env = setting.env
    account = setting.member
    admin_browser = sign_in(env, setting.admin)
    token = invite_new_address(env, admin_browser, setting.org, "keys.attack@example.com")
    visitor = Browser()
    assert visitor.post(REDEEM_PATH, redeem_body(token)).status_code == 200
    browser = sign_in(env, account)
    step_up(env, browser, account, "mfa-change")
    healthy = env.runtime.key_provider
    authenticators = env.count("mfa_authenticators")
    env.reconfigure(key_provider=BrokenProvider(KeyUnavailableError("synthetic key failure")))

    if route == "activation":
        response = visitor.post(ACTIVATION_START_PATH)
    else:
        response = browser.post(MFA_REPLACE_PATH)

    assert_generic_unavailable(response, secrets=("synthetic key failure",))
    assert env.count("mfa_authenticators") == authenticators
    env.reconfigure(key_provider=healthy)
    if route == "activation":
        assert visitor.post(ACTIVATION_START_PATH).status_code == 200
    else:
        assert browser.post(MFA_REPLACE_PATH).status_code == 200


# K. NOTIFICATION FAILURES AND DUPLICATE DELIVERIES


def test_a_failing_provider_never_changes_the_answer_and_never_opens_a_door(setting, caplog):
    caplog.set_level(logging.DEBUG)
    env = setting.env
    account = setting.member
    healthy = Browser().post(RESET_REQUEST_PATH, {"email": account.email})
    unknown = Browser().post(RESET_REQUEST_PATH, {"email": "nobody.attack@example.com"})
    env.mailbox.set_failing(True)

    failing = Browser().post(RESET_REQUEST_PATH, {"email": account.email})

    assert failing.status_code == healthy.status_code
    assert error_signature(failing) == error_signature(unknown)
    assert_no_cookies_set(failing)
    # The reset token only ever reaches the person by mail: nothing here
    assert failing.text == healthy.text
    assert env.count("sessions", account.user_id) == 0
    # The address of the person is not written to the log by the failure
    assert log_hits(caplog, {"address": account.email}) == []


def test_a_failing_security_notice_never_undoes_a_committed_change(setting):
    env = setting.env
    account = setting.member
    browser = sign_in(env, account)
    other_device = sign_in(env, account)
    step_up(env, browser, account, "password-change")
    env.mailbox.set_failing(True)

    changed = browser.post(PASSWORD_PATH, {"new_password": NEW_PASSWORD})

    assert changed.status_code in (204, 503)
    # The state is the committed one in both cases: the sessions are dead
    # exactly when the password changed
    fresh_works = Browser().login(account.email, NEW_PASSWORD).status_code == 200
    old_works = Browser().login(account.email, PASSWORD).status_code == 200
    assert fresh_works != old_works
    if fresh_works:
        assert other_device.get(SESSION_PATH).status_code == 401
    else:
        assert other_device.get(SESSION_PATH).status_code == 200


def test_duplicate_reset_mails_are_independent_until_one_is_used(setting):
    env = setting.env
    account = setting.member
    codes = new_recovery_codes(env, account)
    first = request_reset(env, account.email)
    second = request_reset(env, account.email)
    assert first != second
    assert len(mails_of_kind(env, KIND_PASSWORD_RESET)) == 2

    used = Browser().post(
        RESET_COMPLETE_PATH,
        {"reset_token": first, "new_password": NEW_PASSWORD, "recovery_code": codes[0]},
    )
    other = Browser().post(
        RESET_COMPLETE_PATH,
        {"reset_token": second, "new_password": OTHER_NEW_PASSWORD, "recovery_code": codes[1]},
    )

    assert used.status_code == 204
    # The change of the password ended every older reset token
    assert_failed(other)
    assert Browser().login(account.email, NEW_PASSWORD).status_code == 200
    assert Browser().login(account.email, OTHER_NEW_PASSWORD).status_code == 401


# L. SECRETS IN THE DATABASE, THE LOG AND THE RESPONSES


def test_no_secret_of_the_lifecycle_reaches_the_database_the_log_or_a_response(
    setting, caplog
):
    caplog.set_level(logging.DEBUG)
    env = setting.env
    email = "secrets.attack@example.com"
    admin_browser = sign_in(env, setting.admin)
    invitation_token = invite_new_address(env, admin_browser, setting.org, email)

    visitor, enrollment, seed = redeem_and_start(env, invitation_token)
    activation_value = visitor.cookies[ACTIVATION_COOKIE_NAME]
    completed = complete_activation(env, visitor, enrollment, seed)
    assert completed.status_code == 200
    codes = completed.json()["recovery_codes"]
    account = Account(user_id_of(env, email), email, NEW_PASSWORD, seed)

    browser = sign_in(env, account)
    session_value = browser.session_token
    proof_value = step_up(env, browser, account, "password-change")
    assert browser.post(PASSWORD_PATH, {"new_password": OTHER_NEW_PASSWORD}).status_code == 204
    reset_token = request_reset(env, email)
    reset = Browser().post(
        RESET_COMPLETE_PATH,
        {"reset_token": reset_token, "new_password": THIRD_PASSWORD, "recovery_code": codes[0]},
    )
    assert reset.status_code == 204

    never_in_a_response = {
        "invitation token": invitation_token,
        "reset token": reset_token,
        "first password": NEW_PASSWORD,
        "second password": OTHER_NEW_PASSWORD,
        "third password": THIRD_PASSWORD,
    }
    never_in_a_body = {
        "activation cookie": activation_value,
        "session token": session_value,
        "step-up proof": proof_value,
    }
    for item in (visitor, admin_browser, browser):
        for response in item.history:
            assert response_hits(response, never_in_a_response) == []
            for label in never_in_a_body:
                assert never_in_a_body[label] not in response.text

    stored_secrets = {
        "invitation token": invitation_token,
        "reset token": reset_token,
        "first password": NEW_PASSWORD,
        "second password": OTHER_NEW_PASSWORD,
        "third password": THIRD_PASSWORD,
        "activation cookie": activation_value,
        "session token": session_value,
        "step-up proof": proof_value,
        "seed text": enrollment["seed_text"],
        "seed bytes": seed.hex(),
    }
    for index in range(len(codes)):
        stored_secrets["recovery code " + str(index)] = codes[index]
    assert database_hits(env.cursor, stored_secrets) == []

    logged_secrets = dict(stored_secrets)
    logged_secrets["address"] = email
    logged_secrets["inviter address"] = setting.admin.email
    assert log_hits(caplog, logged_secrets) == []
