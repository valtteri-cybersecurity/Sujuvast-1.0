"""Removal detection for the controls of the account lifecycle (SEC-V1-04).

An attack test is only worth something if it FAILS when the control that it
guards is removed. Each test here takes one control away (a monkeypatch that
makes the check permissive, as a careless change would) and shows that the
attack then succeeds. Where the design has more than one independent layer for
the same protection, the test shows both facts: removing one layer alone does
not open the door (defense in depth), and removing the layers together does.
So the attack tests of test_lifecycle_attacks_http.py and
test_lifecycle_concurrency.py are sensitive to the removal of:

- the step-up proof (validation and consumption)
- the account fence write (the serialization point of security changes)
- the condition that the inviter is still an admin (the Python lookup, and the
  definer function redeem_invitation in the database, which no Python change
  can remove: shown by a direct call and a positive control)
- the single use of an invitation (the same two layers)
- the refusal to revoke the last authenticator
- the CSRF middleware for the three new process cookies
- the startup verification of the token routes
- the separation of the process cookies from the session cookie

Every account, address and password is synthetic.
"""

import pytest
from fastapi import Depends
from fastapi import FastAPI

from carelog.api.dependencies import require_csrf
from carelog.api.main import app
from carelog.api.dependencies import require_invitation_token
from carelog.api.route_protection import find_unprotected_routes
from carelog.api.session_transport import ACTIVATION_COOKIE_NAME
from carelog.api.session_transport import RECOVERY_COOKIE_NAME
from carelog.api.session_transport import SESSION_COOKIE_NAME
from carelog.api.session_transport import read_activation_token
from carelog.api.session_transport import read_session_token
from carelog.api.session_transport import STEP_UP_COOKIE_NAME
from carelog.database.repositories.call_redeem_invitation import call_redeem_invitation
from carelog.security import account_activation
from carelog.security import mfa_enrollment
from carelog.security.tokens import decode_token
from carelog.security.tokens import generate_token
from carelog.security.tokens import hash_token
from tests.api.auth_http_support import FOREIGN_ORIGIN
from tests.api.auth_http_support import SESSION_PATH
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import offline_runtime
from tests.api.auth_http_support import runtime_roles
from tests.api.auth_http_support import world
from tests.api.test_lifecycle_api import ACTIVATION_START_PATH
from tests.api.test_lifecycle_api import PASSWORD_PATH
from tests.api.test_lifecycle_api import REDEEM_PATH
from tests.api.test_lifecycle_api import STEP_UP_REQUIRED
from tests.api.test_lifecycle_api import assert_failed
from tests.api.test_lifecycle_api import assert_no_cookies_set
from tests.api.test_lifecycle_api import invite_new_address
from tests.api.test_lifecycle_api import redeem_body
from tests.api.test_lifecycle_api import setting
from tests.api.test_lifecycle_api import sign_in
from tests.api.test_lifecycle_attacks_http import THIRD_PASSWORD
from tests.api.test_lifecycle_attacks_http import change_authority
from tests.api.test_lifecycle_attacks_http import make_second_admin
from tests.api.test_lifecycle_attacks_http import provision_body
from tests.api.test_lifecycle_attacks_http import redeem_and_start
from tests.api.test_platform_api import PLATFORM_PATH
from tests.api.test_platform_api import founding
from tests.lifecycle_attack_support import hold_account_fence
from tests.lifecycle_attack_support import start_worker
from tests.lifecycle_attack_support import PostAction
from tests.test_lifecycle_concurrency import ready_founder
from tests.test_mfa_flow import clock
from tests.test_mfa_flow import env as mfa_env
from tests.test_mfa_flow import login_with_session
from tests.test_mfa_flow import prepared_user
from tests.test_mfa_flow import count_rows
from tests.test_session_service import WIDE_POLICY

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, http_env, offline_runtime, runtime_roles, setting, world, founding, clock)

FAKE_TOKEN = "A" * 43


# STUBS THAT MAKE A CHECK PERMISSIVE


def permissive_validate(context, token, purpose, connect, policy=None):
    return True


def permissive_consume(cursor, digest, purpose, context):
    return True


def pretend_the_fence_was_written(cursor, user_id):
    return True


def pretend_another_authenticator_is_active(cursor, user_id):
    return {"id": 0}


def read_nothing(request):
    return None


DIRECT_VERIFIER = "$argon2id$v=19$m=65536,t=3,p=4$test-only-salt$test-only-hash"


def redeem_directly(env, token):
    # carelog_definer.redeem_invitation called as the real activation account
    # with the raw token, without any Python check of the service, and
    # committed as an attacker with the account would. Returns the id of the
    # activation process or None (refused).
    process_digest = hash_token(generate_token(), purpose="activation")
    connection = env.connect_activation()
    try:
        with connection.cursor() as cursor:
            result = call_redeem_invitation(
                cursor, decode_token(token), "Direct Caller", DIRECT_VERIFIER, process_digest, 3600
            )
        connection.commit()
    finally:
        connection.close()
    return result


class ForcedOpenSelect:
    # The invitation lookup that always says "open"
    def __init__(self, original):
        self.original = original

    def __call__(self, cursor, digest):
        row = self.original(cursor, digest)
        if row is None:
            return None
        forced = dict(row)
        forced["is_open"] = True
        return forced


def read_activation_cookie_as_session(request):
    return read_activation_token(request)


def read_session_cookie_as_activation(request):
    return read_session_token(request)


# THE STEP-UP PROOF


def test_the_step_up_proof_is_what_stops_a_password_change_with_a_forged_proof(
    setting, monkeypatch
):
    env = setting.env
    account = setting.member
    browser = sign_in(env, account)
    forged = {STEP_UP_COOKIE_NAME: generate_token()}

    def attack():
        return browser.post(
            PASSWORD_PATH, {"new_password": THIRD_PASSWORD}, cookie_overrides=forged
        )

    # With the control in place the forged proof is refused
    baseline = attack()
    assert baseline.status_code == 403
    assert baseline.json() == STEP_UP_REQUIRED
    # Removing one of the two layers is not enough
    with monkeypatch.context() as patch:
        patch.setattr("carelog.security.password_change.validate_step_up", permissive_validate)
        only_validation_removed = attack()
    with monkeypatch.context() as patch:
        patch.setattr("carelog.security.password_change.consume_step_up", permissive_consume)
        only_consumption_removed = attack()
    assert only_validation_removed.status_code == 403
    assert only_consumption_removed.status_code == 403
    assert Browser().login(account.email, account.password).status_code == 200
    # Removing both lets the forged proof change the password
    with monkeypatch.context() as patch:
        patch.setattr("carelog.security.password_change.validate_step_up", permissive_validate)
        patch.setattr("carelog.security.password_change.consume_step_up", permissive_consume)
        removed = attack()
    assert removed.status_code == 204
    assert Browser().login(account.email, THIRD_PASSWORD).status_code == 200


# THE ACCOUNT FENCE


def test_the_account_fence_is_what_makes_a_provisioning_request_wait(founding, monkeypatch):
    env = founding.env
    browser = ready_founder(founding)
    monkeypatch.setattr(
        "carelog.services.platform_provisioning.bump_account_fence",
        pretend_the_fence_was_written,
    )

    holder = hold_account_fence(env, founding.founder.user_id)
    try:
        worker = start_worker(PostAction(browser, PLATFORM_PATH, provision_body()))
        # Without the fence write the request does not wait for the held fence:
        # a test that holds the fence (test_lifecycle_concurrency.py) sees it
        response = worker.finish()
    finally:
        holder.release()

    assert response.status_code == 201


# THE INVITER IS STILL AN ADMIN


def test_the_inviter_condition_is_what_stops_the_invitation_of_a_demoted_admin(
    setting, monkeypatch
):
    env = setting.env
    second = make_second_admin(setting)
    inviter_browser = sign_in(env, setting.admin)
    other_browser = sign_in(env, second)
    email = "removal.inviter@example.com"
    token = invite_new_address(env, inviter_browser, setting.org, email)
    change_authority(env, setting, other_browser, setting.admin.user_id, "demoted")
    users = env.count("users")
    consumptions = env.count("invitation_consumptions")

    # The first layer (the Python lookup) removed: the definer function still
    # refuses
    with monkeypatch.context() as patch:
        patch.setattr(
            "carelog.security.account_activation.select_invitation_by_digest",
            ForcedOpenSelect(account_activation.select_invitation_by_digest),
        )
        first_layer_removed = Browser().post(REDEEM_PATH, redeem_body(token))
    assert_failed(first_layer_removed)
    assert env.count("users") == users

    # The second layer lives in the database (design 20.2.1: the inviter
    # condition of the evidence of carelog_definer.redeem_invitation), so no
    # change of the Python code can remove it. A direct call as the activation
    # account, with no Python check at all, is refused and writes nothing.
    assert redeem_directly(env, token) is None
    assert env.count("users") == users
    assert env.count("invitation_consumptions") == consumptions
    assert env.count("account_activations") == 0

    # Positive control: with the inviter an admin again, the very same call
    # redeems. So the inviter condition is what refused it above, and not the
    # shape of the call.
    env.cursor.execute(
        "UPDATE organization_memberships SET role = 'admin' "
        "WHERE organization_id = %s AND user_id = %s",
        (setting.org, setting.admin.user_id),
    )
    assert redeem_directly(env, token) is not None
    assert env.count("users") == users + 1
    assert env.count("invitation_consumptions") == consumptions + 1
    env.cursor.execute(
        "SELECT lifecycle_state FROM users WHERE lower(email) = lower(%s)", (email,)
    )
    assert env.cursor.fetchone()[0] == "pending"


def test_the_database_refuses_a_second_redemption_without_the_python_pre_check(
    setting, monkeypatch
):
    # The single use of an invitation is checked twice: by the Python lookup
    # (is_open) and by the definer function (no consumption marker, and the
    # unique marker as the last line). Removing the Python layer alone never
    # allows a second redemption, through the API or directly.
    env = setting.env
    admin_browser = sign_in(env, setting.admin)
    email = "removal.reuse@example.com"
    token = invite_new_address(env, admin_browser, setting.org, email)
    first = Browser().post(REDEEM_PATH, redeem_body(token))
    assert first.status_code == 200
    users = env.count("users")
    activations = env.count("account_activations")

    with monkeypatch.context() as patch:
        patch.setattr(
            "carelog.security.account_activation.select_invitation_by_digest",
            ForcedOpenSelect(account_activation.select_invitation_by_digest),
        )
        second = Browser().post(REDEEM_PATH, redeem_body(token, name="Second Person"))
    assert_failed(second)
    assert_no_cookies_set(second)

    # The consumed token, sent straight to the function, is refused too
    assert redeem_directly(env, token) is None

    assert env.count("users") == users
    assert env.count("account_activations") == activations
    assert env.count("invitation_consumptions") == 1
    env.cursor.execute(
        "SELECT display_name, lifecycle_state FROM users WHERE lower(email) = lower(%s)",
        (email,),
    )
    assert env.cursor.fetchone() == ("New Person", "pending")


# THE LAST AUTHENTICATOR


def test_the_last_authenticator_refusal_is_what_stops_a_lockout(mfa_env, clock, monkeypatch):
    user_id, seed, authenticator_id = prepared_user(mfa_env, clock)
    token = login_with_session(mfa_env, clock, user_id, seed)

    refused = mfa_enrollment.revoke_authenticator(
        token, authenticator_id, mfa_env.auth, mfa_env.state, WIDE_POLICY, clock
    )
    assert refused.reason == mfa_enrollment.REASON_REFUSED
    assert count_rows(mfa_env.cursor, "mfa_authenticator_revocations") == 0

    monkeypatch.setattr(
        "carelog.security.mfa_enrollment.select_active_mfa_authenticator_state",
        pretend_another_authenticator_is_active,
    )
    removed = mfa_enrollment.revoke_authenticator(
        token, authenticator_id, mfa_env.auth, mfa_env.state, WIDE_POLICY, clock
    )

    assert removed.reason == mfa_enrollment.REASON_REVOKED
    assert count_rows(mfa_env.cursor, "mfa_authenticator_revocations") == 1


# THE CSRF MIDDLEWARE FOR THE NEW COOKIES


PROCESS_COOKIE_READERS = [
    (ACTIVATION_COOKIE_NAME, "read_activation_token"),
    (RECOVERY_COOKIE_NAME, "read_recovery_token"),
    (STEP_UP_COOKIE_NAME, "read_step_up_token"),
]

BUSINESS_PATH = "/api/v1/clients"


def permissive_csrf():
    return None


def cross_site_post(browser, path, body):
    return browser.post(path, body, csrf=False, origin=FOREIGN_ORIGIN, org=1)


@pytest.mark.parametrize("cookie_name,reader", PROCESS_COOKIE_READERS)
def test_the_middleware_check_for_a_process_cookie_is_what_stops_a_cross_site_post(
    offline_runtime, monkeypatch, cookie_name, reader
):
    # A route without a CSRF dependency of its own (a business route) relies on
    # the middleware alone, which finds the cookie with the reader.
    browser = Browser()
    browser.cookies[cookie_name] = FAKE_TOKEN

    baseline = cross_site_post(browser, BUSINESS_PATH, {})
    monkeypatch.setattr("carelog.api.csrf_protection." + reader, read_nothing)
    removed = cross_site_post(browser, BUSINESS_PATH, {})

    assert baseline.status_code == 403
    assert baseline.json() == {"detail": "Forbidden"}
    # Without the detection the cross-site request reaches the route
    assert removed.status_code == 401


@pytest.mark.parametrize("cookie_name,reader", PROCESS_COOKIE_READERS)
def test_the_provisioning_route_has_a_second_csrf_layer_besides_the_middleware(
    offline_runtime, monkeypatch, cookie_name, reader
):
    # The provisioning route has require_csrf of its own: removing the
    # middleware detection alone does not open it, removing both does.
    browser = Browser()
    browser.cookies[cookie_name] = FAKE_TOKEN
    body = provision_body()

    baseline = cross_site_post(browser, PLATFORM_PATH, body)
    monkeypatch.setattr("carelog.api.csrf_protection." + reader, read_nothing)
    middleware_removed = cross_site_post(browser, PLATFORM_PATH, body)
    app.dependency_overrides[require_csrf] = permissive_csrf
    try:
        both_removed = cross_site_post(browser, PLATFORM_PATH, body)
    finally:
        app.dependency_overrides.pop(require_csrf, None)

    assert baseline.status_code == 403
    assert middleware_removed.status_code == 403
    assert both_removed.status_code == 401


# THE STARTUP VERIFICATION OF THE ROUTES


def make_rogue_application(path, dependencies_list):
    application = FastAPI()

    def handler():
        return {}

    application.add_api_route(
        path, handler, methods=["POST"], dependencies=dependencies_list
    )
    return application


def test_the_startup_verification_is_what_rejects_a_token_route_without_csrf(monkeypatch):
    # A token route that has its token dependency but not the CSRF dependency
    application = make_rogue_application(
        "/api/v1/auth/invitations/redeem", [Depends(require_invitation_token)]
    )
    assert find_unprotected_routes(application) == [
        ("POST", "/api/v1/auth/invitations/redeem")
    ]
    complete = make_rogue_application(
        "/api/v1/auth/invitations/redeem",
        [Depends(require_invitation_token), Depends(require_csrf)],
    )
    assert find_unprotected_routes(complete) == []

    monkeypatch.setattr(
        "carelog.api.route_protection._is_valid_token_route", pretend_valid_token_route
    )

    assert find_unprotected_routes(application) == []


def test_the_startup_verification_is_what_rejects_a_route_without_any_protection(monkeypatch):
    application = make_rogue_application("/api/v1/auth/rogue", [])
    assert find_unprotected_routes(application) == [("POST", "/api/v1/auth/rogue")]

    monkeypatch.setattr("carelog.api.route_protection._has_protection", pretend_protected)

    assert find_unprotected_routes(application) == []


def pretend_valid_token_route(method, path, used_tokens, calls):
    return True


def pretend_protected(calls):
    return True


# THE SEPARATION OF PROCESS COOKIES AND SESSION COOKIE


def test_the_cookie_names_are_not_the_only_barrier_between_process_and_session_tokens(
    setting, monkeypatch
):
    env = setting.env
    account = setting.member
    admin_browser = sign_in(env, setting.admin)
    token = invite_new_address(env, admin_browser, setting.org, "removal.cookies@example.com")
    visitor, enrollment, seed = redeem_and_start(env, token)
    session_browser = sign_in(env, account)

    # The transport reads the activation cookie where the session cookie is
    # expected: the digests are bound to their purpose, so it is still refused
    with monkeypatch.context() as patch:
        patch.setattr("carelog.api.dependencies.read_session_token", read_activation_cookie_as_session)
        as_session = visitor.get(SESSION_PATH)
    assert as_session.status_code == 401

    # And the reverse: a real session token read as an activation cookie
    with monkeypatch.context() as patch:
        patch.setattr(
            "carelog.api.dependencies.read_activation_token", read_session_cookie_as_activation
        )
        stolen = Browser()
        stolen.cookies[SESSION_COOKIE_NAME] = session_browser.session_token
        as_activation = stolen.post(ACTIVATION_START_PATH)
    assert_failed(as_activation)
    # The session of the person is untouched
    assert session_browser.get(SESSION_PATH).status_code == 200
