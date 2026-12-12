"""Independent attack tests: old security state that comes back after a restore
of a backup (SEC-V1-04).

A restore can bring back rows of an earlier time: a session without its
revocation, an old password verifier, an invitation without its use marker.
The tests make such a state as the owner of the test database (as a restore
tool would) and then try to use what the old state would allow. The generation
ledger, the credential version binding and the markers must refuse it, and the
operator command quarantine-lifecycle-after-restore must close every open
invitation.

If the database itself refuses the restore step, the attack is stopped one
layer earlier and the test ends there (the statement is the attack).

A test that fails here shows a real weakness: do not weaken the test.

All accounts, addresses and passwords are synthetic.
"""

import psycopg

from carelog.api.session_transport import SESSION_COOKIE_NAME
from carelog.api.session_transport import STEP_UP_COOKIE_NAME
from carelog.notifications.provider import KIND_INVITATION_BOOTSTRAP
from tests.api.auth_http_support import PASSWORD
from tests.api.auth_http_support import SESSION_PATH
from tests.api.auth_http_support import Account
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import runtime_roles
from tests.api.auth_http_support import world
from tests.api.test_lifecycle_api import MFA_REPLACE_PATH
from tests.api.test_lifecycle_api import NEW_PASSWORD
from tests.api.test_lifecycle_api import OTHER_NEW_PASSWORD
from tests.api.test_lifecycle_api import PASSWORD_PATH
from tests.api.test_lifecycle_api import REDEEM_PATH
from tests.api.test_lifecycle_api import RESET_COMPLETE_PATH
from tests.api.test_lifecycle_api import assert_failed
from tests.api.test_lifecycle_api import invite_new_address
from tests.api.test_lifecycle_api import redeem_body
from tests.api.test_lifecycle_api import request_reset
from tests.api.test_lifecycle_api import reset_body
from tests.api.test_lifecycle_api import setting
from tests.api.test_lifecycle_api import sign_in
from tests.api.test_lifecycle_api import step_up
from tests.api.test_lifecycle_attacks_http import complete_activation
from tests.api.test_lifecycle_attacks_http import last_link_token
from tests.api.test_lifecycle_attacks_http import make_operator
from tests.api.test_lifecycle_attacks_http import onboard
from tests.api.test_lifecycle_attacks_http import redeem_and_start
from tests.api.test_lifecycle_attacks_http import user_id_of
from tests.lifecycle_attack_support import factor_fingerprint

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, http_env, runtime_roles, setting, world)

REFERENCE = "ATTACK-RS-1"


# HELPERS


def restore(env, statements):
    # Runs the restore steps as the owner. Returns False if the database
    # refused one of them (the attack stopped there).
    try:
        for statement, values in statements:
            env.cursor.execute(statement, values)
    except psycopg.Error:
        return False
    return True


def restore_sessions(env, user_id):
    # Every session of the account comes back without its revocation
    return restore(
        env,
        (
            (
                "DELETE FROM session_revocations WHERE session_id IN "
                "(SELECT id FROM sessions WHERE user_id = %s)",
                (user_id,),
            ),
            ("UPDATE sessions SET revoked_at = NULL WHERE user_id = %s", (user_id,)),
        ),
    )


def read_credential(env, user_id):
    env.cursor.execute(
        "SELECT verifier, version FROM password_credentials WHERE user_id = %s", (user_id,)
    )
    return env.cursor.fetchone()


def change_password_legitimately(env, account, new_password):
    browser = sign_in(env, account)
    step_up(env, browser, account, "password-change")
    response = browser.post(PASSWORD_PATH, {"new_password": new_password})
    assert response.status_code == 204


# A. SESSIONS AND CREDENTIALS


def test_a_restored_session_without_its_revocation_is_refused_with_its_old_proof(setting):
    env = setting.env
    account = setting.member
    old_browser = sign_in(env, account)
    old_proof = step_up(env, old_browser, account, "mfa-change")
    old_session = old_browser.session_token
    assert old_browser.get(SESSION_PATH).status_code == 200
    change_password_legitimately(env, account, NEW_PASSWORD)
    assert old_browser.get(SESSION_PATH).status_code == 401

    if not restore_sessions(env, account.user_id):
        return

    # The session row is as it was before the change, but the generation of
    # the account is newer: the session stays dead
    restored = Browser()
    restored.cookies[SESSION_COOKIE_NAME] = old_session
    assert restored.get(SESSION_PATH).status_code == 401
    # The old proof belongs to the old generation, session and credential
    refused = restored.post(MFA_REPLACE_PATH, cookie_overrides={STEP_UP_COOKIE_NAME: old_proof})
    assert refused.status_code == 401
    assert env.count("step_up_proof_consumptions") == 0


def test_an_old_reset_token_does_not_work_after_the_old_credential_row_comes_back(setting):
    env = setting.env
    account = setting.member
    token = request_reset(env, account.email)
    old_verifier, old_version = read_credential(env, account.user_id)
    change_password_legitimately(env, account, NEW_PASSWORD)
    fresh = Account(account.user_id, account.email, NEW_PASSWORD, account.seed)

    restored = restore(
        env,
        (
            (
                "UPDATE password_credentials SET verifier = %s, version = %s WHERE user_id = %s",
                (old_verifier, old_version, account.user_id),
            ),
        ),
    )
    if not restored:
        return
    fingerprint = factor_fingerprint(env.cursor, account.user_id)

    # The token was made for the generation and the credential of before the
    # change. The row is back, but the generation ledger is newer.
    response = Browser().post(RESET_COMPLETE_PATH, reset_body(token, fresh, env))

    assert_failed(response)
    assert factor_fingerprint(env.cursor, account.user_id) == fingerprint
    assert env.count("password_reset_consumptions") == 0


def test_a_restored_old_verifier_gives_no_session_that_outlives_a_later_change(setting):
    env = setting.env
    account = setting.member
    old_verifier, old_version = read_credential(env, account.user_id)
    change_password_legitimately(env, account, NEW_PASSWORD)
    restored = restore(
        env,
        (
            (
                "UPDATE password_credentials SET verifier = %s, version = %s WHERE user_id = %s",
                (old_verifier, old_version, account.user_id),
            ),
        ),
    )
    if not restored:
        return
    # With the old verifier back, the old password signs in again: that is what
    # was restored. A session of this state must still die with the next change.
    back = Account(account.user_id, account.email, PASSWORD, account.seed)
    session_browser = sign_in(env, back)
    assert session_browser.get(SESSION_PATH).status_code == 200

    change_password_legitimately(env, back, OTHER_NEW_PASSWORD)

    assert session_browser.get(SESSION_PATH).status_code == 401
    assert Browser().login(account.email, OTHER_NEW_PASSWORD).status_code == 200


# B. INVITATIONS


def test_an_invitation_without_its_use_marker_cannot_replace_an_active_account(setting):
    env = setting.env
    admin_browser = sign_in(env, setting.admin)
    email = "restored.invitation@example.com"
    token = invite_new_address(env, admin_browser, setting.org, email)
    person = onboard_from_token(env, token, email)
    fingerprint = factor_fingerprint(env.cursor, person.user_id)
    # The marker table comes back from an earlier time: no use of the invitation
    if not restore(env, (("DELETE FROM invitation_consumptions", ()),)):
        return

    again = Browser().post(REDEEM_PATH, redeem_body(token, password=OTHER_NEW_PASSWORD))

    assert_failed(again)
    assert factor_fingerprint(env.cursor, person.user_id) == fingerprint
    assert Browser().login(email, OTHER_NEW_PASSWORD).status_code == 401
    assert Browser().login(email, NEW_PASSWORD).status_code == 200


def onboard_from_token(env, token, email):
    # The way from a known invitation token to an account (see onboard)
    visitor, enrollment, seed = redeem_and_start(env, token)
    completed = complete_activation(env, visitor, enrollment, seed)
    assert completed.status_code == 200
    return Account(user_id_of(env, email), email, NEW_PASSWORD, seed)


def test_quarantine_after_restore_closes_every_open_invitation_and_nothing_else(
    setting, runtime_roles
):
    env = setting.env
    commands = make_operator(env, runtime_roles)
    admin_browser = sign_in(env, setting.admin)
    first = invite_new_address(env, admin_browser, setting.org, "quarantine.first@example.com")
    second = invite_new_address(env, admin_browser, setting.org, "quarantine.second@example.com")
    assert commands.bootstrap_platform_user(REFERENCE, "quarantine.boot@example.com").exit_code == 0
    bootstrap = last_link_token(env)
    assert env.mailbox.messages[len(env.mailbox.messages) - 1].kind == KIND_INVITATION_BOOTSTRAP
    consumed = onboard(env, admin_browser, setting.org, "quarantine.done@example.com")
    users = env.count("users")

    result = commands.quarantine_lifecycle_after_restore(REFERENCE)

    assert result.exit_code == 0
    for token in (first, second, bootstrap):
        assert_failed(Browser().post(REDEEM_PATH, redeem_body(token)))
    assert env.count("users") == users
    # A person who was onboarded before is not touched
    assert sign_in(env, consumed.account).get(SESSION_PATH).status_code == 200
    # The command is repeatable, and a new invitation works after it
    again = commands.quarantine_lifecycle_after_restore(REFERENCE)
    assert again.exit_code == 0
    fresh = invite_new_address(env, admin_browser, setting.org, "quarantine.fresh@example.com")
    assert Browser().post(REDEEM_PATH, redeem_body(fresh)).status_code == 200
    env.cursor.execute("SELECT COUNT(*) FROM invitation_revocations WHERE reason = 'restored'")
    assert env.cursor.fetchone()[0] == 3
