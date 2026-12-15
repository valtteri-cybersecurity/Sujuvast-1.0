"""The account lifecycle endpoints over HTTP on real PostgreSQL (SEC-V1-04, P4).

The application runs with a REAL security runtime (see auth_http_support.py):
the roles auth, auth_state, mfa, rate_limit, activation, recovery and credential,
the real application account, the real rate limiter store and an in-memory
mailbox. A Browser keeps the cookies, and a test reads the emailed tokens from
the mailbox like a person reads their mail.

What is shown:

- the whole way from an invitation to an account that can sign in
- the uniform refusal of every token route (one 401 body, no reason)
- the password reset (the same answer for every address, no session)
- the restricted recovery with a recovery code
- the step-up proof, the password change, the replacement of the authenticator
  and new recovery codes of a signed-in person
- the invitation that an existing identity accepts
- the rate limits and the temporary failures (429 and 503, never a success)

Every account, password, email and key is synthetic.
"""

import base64
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from email.utils import parsedate_to_datetime
from secrets import token_bytes

import pytest

from carelog.api.session_transport import ACTIVATION_COOKIE_NAME
from carelog.api.session_transport import MFA_COOKIE_NAME
from carelog.api.session_transport import RECOVERY_COOKIE_NAME
from carelog.api.session_transport import SESSION_COOKIE_NAME
from carelog.api.session_transport import STEP_UP_COOKIE_NAME
from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.database.repositories.insert_session import insert_session
from carelog.notifications.provider import KIND_INVITATION_EXISTING_ACCOUNT
from carelog.notifications.provider import KIND_INVITATION_NEW_ACCOUNT
from carelog.notifications.provider import KIND_PASSWORD_RESET
from carelog.notifications.provider import KIND_SECURITY_MFA_CHANGED
from carelog.notifications.provider import KIND_SECURITY_PASSWORD_CHANGED
from carelog.notifications.provider import KIND_SECURITY_RECOVERY_CODE_USED
from carelog.security import account_activation
from carelog.security import security_context
from carelog.security.lifecycle_api import LifecycleApi
from carelog.security.lifecycle_policy import DEVELOPMENT_LIFECYCLE_POLICY
from carelog.security.lifecycle_policy import DEVELOPMENT_PASSWORD_RESET_REQUEST_POLICY
from carelog.security.lifecycle_policy import DEVELOPMENT_LIFECYCLE_TOKEN_POLICY
from carelog.security.session_service import UNAVAILABLE_DATABASE
from carelog.security.session_service import SessionCommitUnknownError
from carelog.security.session_service import SessionUnavailableError
from carelog.security.tokens import generate_token
from carelog.security.tokens import hash_token
from tests.document_support import accept_body
from tests.document_support import acknowledgements
from tests.api.auth_http_support import PASSWORD
from tests.api.auth_http_support import SESSION_PATH
from tests.api.auth_http_support import WRONG_PASSWORD
from tests.api.auth_http_support import Account
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import assert_generic_unavailable
from tests.api.auth_http_support import assert_outcome_unknown
from tests.api.auth_http_support import cookie_problems
from tests.api.auth_http_support import error_signature
from tests.api.auth_http_support import get_set_cookies
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import make_organization
from tests.api.auth_http_support import runtime_roles
from tests.api.auth_http_support import seed_account
from tests.api.auth_http_support import world
from tests.lifecycle_attack_support import changed_tables
from tests.lifecycle_attack_support import database_snapshot
from tests.lifecycle_attack_support import hold_platform_guard
from tests.lifecycle_attack_support import log_hits
from tests.lifecycle_attack_support import response_hits
from tests.postgres_helpers import insert_active_identity
from tests.postgres_helpers import insert_invitation
from tests.postgres_helpers import insert_pending_identity
from tests.security.test_rate_limiter_unit import make_source
from tests.test_mfa_flow import code_at

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, http_env, runtime_roles, world)

AUTH = "/api/v1/auth"
INSPECT_PATH = AUTH + "/invitations/inspect"
REDEEM_PATH = AUTH + "/invitations/redeem"
ACCEPT_PATH = AUTH + "/invitations/accept"
ACTIVATION_START_PATH = AUTH + "/activation/authenticator"
ACTIVATION_COMPLETE_PATH = AUTH + "/activation/complete"
RESET_REQUEST_PATH = AUTH + "/password-reset/request"
RESET_COMPLETE_PATH = AUTH + "/password-reset/complete"
RECOVERY_PATH = AUTH + "/mfa/recovery"
RECOVERY_START_PATH = AUTH + "/recovery/authenticator"
RECOVERY_COMPLETE_PATH = AUTH + "/recovery/complete"
STEP_UP_PATH = AUTH + "/step-up"
PASSWORD_PATH = AUTH + "/password"
MFA_STATUS_PATH = AUTH + "/mfa/status"
MFA_REPLACE_PATH = AUTH + "/mfa/authenticator"
MFA_CONFIRM_PATH = AUTH + "/mfa/authenticator/confirm"
RECOVERY_CODES_PATH = AUTH + "/mfa/recovery-codes"
MEMBERSHIPS_PATH = AUTH + "/organizations"
INVITATIONS_PATH = "/api/v1/organization/invitations"
CLIENTS_PATH = "/api/v1/clients"

AUTHENTICATION_FAILED = {"detail": "Authentication failed"}
AUTHENTICATION_REQUIRED = {"detail": "Authentication required"}
STEP_UP_REQUIRED = {"detail": "Step-up required"}
INVALID_INPUT = {"detail": "Invalid input"}
TOO_MANY_REQUESTS = {"detail": "Too many requests"}

NEW_PASSWORD = "synthetic lifecycle passphrase 7"
OTHER_NEW_PASSWORD = "synthetic lifecycle passphrase 8"
WEAK_PASSWORD = "short"

# A recovery code of the right shape that no set holds
UNKNOWN_RECOVERY_CODE = "A" * 22

RECOVERY_CODE_COUNT = DEVELOPMENT_LIFECYCLE_POLICY.recovery_code_count
STEP_UP_LIFETIME = int(DEVELOPMENT_LIFECYCLE_POLICY.step_up_proof_lifetime.total_seconds())


# HELPERS


def seed_of(enrollment):
    # The secret of an authenticator that an enrollment answer shows once
    text = enrollment["seed_text"]
    padding = "=" * (-len(text) % 8)
    return base64.b32decode(text + padding)


def wrong_code_for(code):
    return str((int(code) + 1) % 1000000).zfill(6)


def assert_no_store(response):
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"


def assert_no_cookies_set(response):
    assert len(response.headers.get_list("set-cookie")) == 0


def assert_failed(response):
    # The one answer of a token, a proof or a code that was not accepted
    assert response.status_code == 401
    assert response.json() == AUTHENTICATION_FAILED
    assert_no_store(response)


def mails_of_kind(env, kind):
    found = []
    for message in env.mailbox.messages:
        if message.kind == kind:
            found.append(message)
    return found


class Setting:
    # An organization and an admin who can sign in, and a member account
    def __init__(self, env, org, admin, member):
        self.env = env
        self.org = org
        self.admin = admin
        self.member = member


@pytest.fixture
def setting(http_env):
    env = http_env
    org = make_organization(env, "Lifecycle organization")
    admin = seed_account(env, "lifecycle.admin.sec27@example.com", memberships=((org, "admin"),))
    member = seed_account(env, "lifecycle.member.sec27@example.com", memberships=((org, "worker"),))
    return Setting(env, org, admin, member)


def sign_in(env, account):
    browser = Browser()
    browser.full_login(env, account)
    return browser


def post_step_up(env, browser, account, purpose, password=None, code=None):
    # The clock moves on first, so the code is of a newer time step than the
    # last one that was used
    env.clock.advance(timedelta(seconds=30))
    if password is None:
        password = account.password
    if code is None:
        code = code_at(account.seed, env.clock)
    return browser.post(
        STEP_UP_PATH, {"purpose": purpose, "password": password, "code": code}
    )


def step_up(env, browser, account, purpose):
    response = post_step_up(env, browser, account, purpose)
    assert response.status_code == 204
    return browser.cookies[STEP_UP_COOKIE_NAME]


def new_recovery_codes(env, account):
    browser = sign_in(env, account)
    step_up(env, browser, account, "recovery-codes")
    response = browser.post(RECOVERY_CODES_PATH)
    assert response.status_code == 200
    return response.json()["recovery_codes"]


def invite_new_address(env, admin_browser, org, email, role="worker"):
    # An admin invites an address. Returns the token from the mailbox.
    response = admin_browser.post(
        INVITATIONS_PATH, {"email": email, "role": role}, org=org
    )
    assert response.status_code == 202
    mails = env.mailbox.messages
    last = mails[len(mails) - 1]
    assert last.recipient == email
    return last.link_token


def redeem_body(token, name="New Person", password=NEW_PASSWORD):
    body = accept_body(token)
    body.update(display_name=name, new_password=password)
    return body


# A. FROM AN INVITATION TO AN ACCOUNT THAT CAN SIGN IN


def test_an_invitation_leads_through_activation_to_a_working_account(world):
    env = world.env
    org_a = world.org["A"]
    alice = world.browser("alice")
    email = "new.person.sec27@example.com"

    issued = alice.post(INVITATIONS_PATH, {"email": email, "role": "worker"}, org=org_a)

    assert issued.status_code == 202
    assert sorted(issued.json().keys()) == ["invitation_id", "status"]
    invitations = mails_of_kind(env, KIND_INVITATION_NEW_ACCOUNT)
    assert len(invitations) == 1
    assert invitations[0].recipient == email
    invitation_token = invitations[0].link_token
    # The token is in the mail only
    assert invitation_token not in issued.text

    visitor = Browser()
    redeemed = visitor.post(REDEEM_PATH, redeem_body(invitation_token))

    assert redeemed.status_code == 200
    assert redeemed.json() == {"status": "activation_started"}
    cookies = get_set_cookies(redeemed)
    assert list(cookies.keys()) == [ACTIVATION_COOKIE_NAME]
    activation = cookies[ACTIVATION_COOKIE_NAME]
    assert cookie_problems(activation, True) == []
    assert 1 <= int(activation.attributes["max-age"]) <= 7200
    assert len(activation.value) == 43
    assert activation.value not in redeemed.text
    assert invitation_token not in redeemed.text
    assert_no_store(redeemed)
    # The identity is pending: the password alone gives nothing
    assert Browser().login(email, NEW_PASSWORD).status_code == 401

    started = visitor.post(ACTIVATION_START_PATH)

    assert started.status_code == 200
    enrollment = started.json()
    assert sorted(enrollment.keys()) == [
        "authenticator_id",
        "expires_at",
        "provisioning_uri",
        "seed_text",
    ]
    assert_no_store(started)
    seed = seed_of(enrollment)
    activation_value = visitor.cookies[ACTIVATION_COOKIE_NAME]

    completed = visitor.post(
        ACTIVATION_COMPLETE_PATH,
        {"authenticator_id": enrollment["authenticator_id"], "code": code_at(seed, env.clock)},
    )

    assert completed.status_code == 200
    codes = completed.json()["recovery_codes"]
    assert len(codes) == RECOVERY_CODE_COUNT
    for code in codes:
        assert len(code) == 22
    assert get_set_cookies(completed)[ACTIVATION_COOKIE_NAME].attributes["max-age"] == "0"
    assert ACTIVATION_COOKIE_NAME not in visitor.cookies
    # Nothing signs the person in: no session cookie
    assert SESSION_COOKIE_NAME not in get_set_cookies(completed)
    assert_no_store(completed)

    # The process works once
    replay = visitor.post(
        ACTIVATION_COMPLETE_PATH,
        {"authenticator_id": enrollment["authenticator_id"], "code": code_at(seed, env.clock)},
        cookie_overrides={ACTIVATION_COOKIE_NAME: activation_value},
    )
    assert_failed(replay)

    # The person signs in normally, and holds the role of the invitation
    account = Account(None, email, NEW_PASSWORD, seed)
    newcomer = sign_in(env, account)
    assert newcomer.get(SESSION_PATH).status_code == 200
    assert newcomer.get(CLIENTS_PATH, org=org_a).status_code == 200
    memberships = newcomer.get(MEMBERSHIPS_PATH)
    assert memberships.status_code == 200
    assert memberships.json() == [
        {"id": org_a, "name": "Organization A", "industry": "home_assistance", "role": "worker"}
    ]


# A2. WHAT AN INVITATION IS FOR (THE INSPECTION)

INSPECT_KEYS = ["accepted_documents", "expires_at", "flow", "organization_name", "role"]


def inspect_body(token):
    return {"invitation_token": token}


def count_lifecycle_rows(env):
    # Every table that an inspection could change by mistake
    counts = []
    for table in (
        "users",
        "invitations",
        "invitation_consumptions",
        "account_document_events",
        "invitation_revocations",
        "account_activations",
        "password_credentials",
        "account_fences",
        "organization_memberships",
    ):
        counts.append(env.count(table))
    return counts


def test_an_invitation_shows_what_it_is_for_and_is_not_consumed(world):
    env = world.env
    org_a = world.org["A"]
    alice = world.browser("alice")
    email = "inspect.new.sec27@example.com"
    token = invite_new_address(env, alice, org_a, email, role="admin")
    before = count_lifecycle_rows(env)

    visitor = Browser()
    first = visitor.post(INSPECT_PATH, inspect_body(token))
    second = visitor.post(INSPECT_PATH, inspect_body(token))

    assert first.status_code == 200
    body = first.json()
    assert sorted(body.keys()) == INSPECT_KEYS
    assert body["organization_name"] == "Organization A"
    assert body["role"] == "admin"
    assert body["flow"] == "new_account"
    assert type(body["expires_at"]) is str
    assert second.json() == body
    assert_no_store(first)
    assert_no_cookies_set(first)
    # Neither the token nor the address is in the answer
    assert token not in first.text
    assert email not in first.text
    assert count_lifecycle_rows(env) == before
    # The invitation is still usable
    redeemed = Browser().post(REDEEM_PATH, redeem_body(token))
    assert redeemed.status_code == 200


def test_the_flow_of_an_invitation_tells_whether_the_address_has_an_active_account(world):
    env = world.env
    org_a = world.org["A"]
    org_b = world.org["B"]
    bob_browser = world.browser("bob")
    alice = world.browser("alice")
    carol = seed_account(env, "inspect.carol.sec27@example.com", memberships=((org_a, "worker"),))
    insert_pending_identity(env.cursor, "inspect.pending.sec27@example.com")
    gone = seed_account(env, "inspect.gone.sec27@example.com", with_mfa=False, is_active=False)
    flows = {}
    flows["active"] = invite_new_address(env, bob_browser, org_b, carol.email)
    flows["pending"] = invite_new_address(
        env, alice, org_a, "inspect.pending.sec27@example.com"
    )
    flows["deactivated"] = invite_new_address(env, alice, org_a, gone.email)
    flows["unknown"] = invite_new_address(env, alice, org_a, "inspect.unknown.sec27@example.com")

    answers = {}
    for name in flows:
        response = Browser().post(INSPECT_PATH, inspect_body(flows[name]))
        assert response.status_code == 200
        assert sorted(response.json().keys()) == INSPECT_KEYS
        answers[name] = response.json()["flow"]

    assert answers == {
        "active": "existing_account",
        "pending": "new_account",
        "deactivated": "new_account",
        "unknown": "new_account",
    }


def test_a_bootstrap_invitation_has_no_organization(world):
    env = world.env
    invitation_id, digest = insert_invitation(
        env.cursor, kind="bootstrap", email="inspect.boot.sec27@example.com",
        operator_reference="BOOT-INSPECT",
    )
    token = generate_token()
    env.cursor.execute(
        "UPDATE invitations SET token_digest = %s WHERE id = %s",
        (hash_token(token, purpose="invitation"), invitation_id),
    )

    response = Browser().post(INSPECT_PATH, inspect_body(token))

    assert response.status_code == 200
    body = response.json()
    assert sorted(body.keys()) == INSPECT_KEYS
    assert body["organization_name"] is None
    assert body["role"] is None
    assert body["flow"] == "new_account"


def test_every_unusable_invitation_is_refused_with_the_same_answer(world):
    env = world.env
    org_a = world.org["A"]
    alice = world.browser("alice")
    tokens = {}
    tokens["unknown"] = generate_token()

    tokens["expired"] = invite_new_address(env, alice, org_a, "inspect.expired.sec27@example.com")
    env.cursor.execute(
        "UPDATE invitations SET issued_at = issued_at - interval '2 days', "
        "expires_at = issued_at - interval '1 day' WHERE email_key = %s",
        ("inspect.expired.sec27@example.com",),
    )

    tokens["revoked"] = invite_new_address(env, alice, org_a, "inspect.revoked.sec27@example.com")
    env.cursor.execute(
        "SELECT id FROM invitations WHERE email_key = %s", ("inspect.revoked.sec27@example.com",)
    )
    revoked_id = env.cursor.fetchone()[0]
    assert alice.send("DELETE", INVITATIONS_PATH + "/" + str(revoked_id), org=org_a).status_code == 204

    tokens["consumed"] = invite_new_address(env, alice, org_a, "inspect.used.sec27@example.com")
    assert Browser().post(REDEEM_PATH, redeem_body(tokens["consumed"])).status_code == 200

    before = count_lifecycle_rows(env)
    answers = {}
    for name in tokens:
        response = Browser().post(INSPECT_PATH, inspect_body(tokens[name]))
        assert_failed(response)
        assert_no_cookies_set(response)
        answers[name] = error_signature(response)

    for name in answers:
        assert answers[name] == answers["unknown"]
    assert count_lifecycle_rows(env) == before


def test_inspecting_refuses_a_malformed_or_misplaced_token(world):
    env = world.env
    alice = world.browser("alice")
    token = invite_new_address(env, alice, world.org["A"], "inspect.shape.sec27@example.com")
    before = count_lifecycle_rows(env)

    short_token = Browser().post(INSPECT_PATH, inspect_body("abc"))
    wrong_type = Browser().post(INSPECT_PATH, inspect_body(7))
    missing = Browser().post(INSPECT_PATH, {})
    extra = Browser().post(INSPECT_PATH, {"invitation_token": token, "organization_id": 1})
    # The token is read from the body only
    in_query = Browser().post(INSPECT_PATH, query={"invitation_token": token})
    in_cookie = Browser().post(
        INSPECT_PATH, {}, cookie_overrides={ACTIVATION_COOKIE_NAME: token}
    )

    for response in (short_token, wrong_type, missing, extra, in_query, in_cookie):
        assert response.status_code in (401, 422)
        assert "organization_name" not in response.text
    assert extra.status_code == 422
    assert in_query.status_code == 422
    assert count_lifecycle_rows(env) == before


def test_guessing_a_token_with_the_inspection_is_rate_limited(world):
    env = world.env
    env.reconfigure(
        lifecycle_token_limiter=env.make_limiter(DEVELOPMENT_LIFECYCLE_TOKEN_POLICY)
    )
    unknown = generate_token()

    def send():
        return Browser().post(INSPECT_PATH, inspect_body(unknown))

    responses = send_until_limited(send)

    # The attempt is counted before the lookup, like every token route
    assert_failed(responses[0])
    assert_rate_limited(responses[len(responses) - 1])
    for response in responses[:-1]:
        assert_failed(response)


def test_a_deactivated_pending_identity_is_not_opened_again_by_an_invitation(world):
    # SEC-V1-04 review: an identity that was pending when it was deactivated
    # stays deactivated. An invitation is not a way back (only the operator
    # command reactivate-account is). The answer is the uniform refusal.
    env = world.env
    org_a = world.org["A"]
    alice = world.browser("alice")
    email = "stalled.deactivated.sec27@example.com"
    user_id = insert_pending_identity(env.cursor, email)
    env.cursor.execute(
        "UPDATE users SET is_active = FALSE, lifecycle_state = 'deactivated' WHERE id = %s",
        (user_id,),
    )
    token = invite_new_address(env, alice, org_a, email)
    before = count_lifecycle_rows(env)

    redeemed = Browser().post(REDEEM_PATH, redeem_body(token))

    assert_failed(redeemed)
    assert_no_cookies_set(redeemed)
    assert count_lifecycle_rows(env) == before
    env.cursor.execute(
        "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (user_id,)
    )
    assert env.cursor.fetchone() == (False, "deactivated")
    assert env.count("password_credentials", user_id) == 0


def test_an_invitation_can_be_redeemed_once(world):
    alice = world.browser("alice")
    token = invite_new_address(world.env, alice, world.org["A"], "once.sec27@example.com")

    first = Browser().post(REDEEM_PATH, redeem_body(token))
    second = Browser().post(REDEEM_PATH, redeem_body(token))

    assert first.status_code == 200
    assert_failed(second)
    assert_no_cookies_set(second)


def test_a_weak_password_is_refused_and_the_invitation_stays_usable(world):
    alice = world.browser("alice")
    token = invite_new_address(world.env, alice, world.org["A"], "weak.sec27@example.com")
    visitor = Browser()

    weak = visitor.post(REDEEM_PATH, redeem_body(token, password=WEAK_PASSWORD))

    assert weak.status_code == 422
    assert weak.json() == INVALID_INPUT
    assert_no_cookies_set(weak)
    strong = visitor.post(REDEEM_PATH, redeem_body(token))
    assert strong.status_code == 200


def test_redeeming_refuses_every_bad_token_with_the_same_answer(world):
    unknown = generate_token()
    bodies = (
        redeem_body(unknown),
        redeem_body("abc"),
        redeem_body("A" * 42),
        redeem_body("!" * 43),
        redeem_body("A" * 5000),
        {"display_name": "New Person", "new_password": NEW_PASSWORD},
        {"invitation_token": 7, "display_name": "New Person", "new_password": NEW_PASSWORD},
        {"invitation_token": None, "display_name": "New Person", "new_password": NEW_PASSWORD},
    )
    before = world.env.count("users")

    responses = []
    for body in bodies:
        response = Browser().post(REDEEM_PATH, body)
        assert_failed(response)
        assert_no_cookies_set(response)
        responses.append(response)

    for response in responses:
        assert error_signature(response) == error_signature(responses[0])
    assert world.env.count("users") == before


def test_redeeming_refuses_a_body_that_is_not_an_object(world):
    visitor = Browser()

    not_json = visitor.send("POST", REDEEM_PATH, content=b"{not json")
    not_an_object = visitor.send("POST", REDEEM_PATH, content=b"[]")
    empty = visitor.send("POST", REDEEM_PATH)

    for response in (not_json, not_an_object, empty):
        assert response.status_code == 422
        assert response.json() == INVALID_INPUT
        assert_no_cookies_set(response)


def test_redeeming_refuses_unknown_fields_and_a_token_outside_the_body(world):
    alice = world.browser("alice")
    token = invite_new_address(world.env, alice, world.org["A"], "fields.sec27@example.com")
    visitor = Browser()

    extra = redeem_body(token)
    extra["organization_id"] = world.org["B"]
    with_extra = visitor.post(REDEEM_PATH, extra)
    # A token in the query, a header or a cookie is never read
    in_query = visitor.post(
        REDEEM_PATH,
        {"display_name": "New Person", "new_password": NEW_PASSWORD},
        query={"invitation_token": token},
    )
    in_header = visitor.post(
        REDEEM_PATH,
        {"display_name": "New Person", "new_password": NEW_PASSWORD},
        headers={"x-invitation-token": token},
    )

    assert with_extra.status_code == 422
    assert_failed(in_query)
    assert_failed(in_header)
    # Nothing was consumed
    assert visitor.post(REDEEM_PATH, redeem_body(token)).status_code == 200


def test_a_session_token_in_a_process_cookie_is_refused(world):
    # The tokens are never interchangeable: every digest is bound to its purpose
    session_token = world.token["alice"]
    cases = (
        (ACTIVATION_START_PATH, None),
        (ACTIVATION_COMPLETE_PATH, {"authenticator_id": 1, "code": "123456"}),
        (RECOVERY_PATH, {"recovery_code": UNKNOWN_RECOVERY_CODE}),
        (RECOVERY_START_PATH, None),
        (RECOVERY_COMPLETE_PATH, {"authenticator_id": 1, "code": "123456"}),
    )

    for path, body in cases:
        stolen = Browser()
        stolen.cookies[ACTIVATION_COOKIE_NAME] = session_token
        stolen.cookies[RECOVERY_COOKIE_NAME] = session_token
        stolen.cookies[MFA_COOKIE_NAME] = session_token
        response = stolen.post(path, body)
        assert_failed(response)


# B. THE COOKIE TOKEN ROUTES


COOKIE_ROUTES = (
    (ACTIVATION_START_PATH, None, ACTIVATION_COOKIE_NAME),
    (ACTIVATION_COMPLETE_PATH, {"authenticator_id": 1, "code": "123456"}, ACTIVATION_COOKIE_NAME),
    (RECOVERY_PATH, {"recovery_code": UNKNOWN_RECOVERY_CODE}, MFA_COOKIE_NAME),
    (RECOVERY_START_PATH, None, RECOVERY_COOKIE_NAME),
    (RECOVERY_COMPLETE_PATH, {"authenticator_id": 1, "code": "123456"}, RECOVERY_COOKIE_NAME),
)


CHECKED_EXPIRY = "expires=<checked>"


def without_cookie_expiry(signature):
    # The signature of error_signature with the expires= attribute of every
    # Set-Cookie header replaced by a fixed marker. The server writes its
    # current second there, so two requests on either side of a second
    # boundary differ. Each expiry is checked on its own
    # (assert_removed_cookie); every other byte is still compared. The
    # attributes are split on ";" only: each Set-Cookie header is its own
    # list item here, never several cookies merged with ", ".
    status, headers, body = signature
    normalized = []
    for name, value in headers:
        if name.lower() == "set-cookie":
            parts = []
            for part in value.split(";"):
                if part.strip().lower().startswith("expires="):
                    parts.append(" " + CHECKED_EXPIRY)
                else:
                    parts.append(part)
            value = ";".join(parts)
        normalized.append((name, value))
    return (status, sorted(normalized), body)


def assert_removed_cookie(response, cookie_name, sent_at, received_at):
    # The response removes the cookie: Max-Age=0 and an Expires that is not
    # later than the answer (the second of the server, between the request
    # and the answer), with the flags of the cookie itself
    cookies = get_set_cookies(response)
    # The removal is the only cookie of the answer, so the one expiry that
    # without_cookie_expiry hides is the one checked here
    assert list(cookies) == [cookie_name]
    cookie = cookies[cookie_name]
    assert cookie_problems(cookie, True) == []
    assert cookie.attributes["max-age"] == "0"
    expires = parsedate_to_datetime(cookie.attributes["expires"])
    assert expires.tzinfo is not None
    assert sent_at.replace(microsecond=0) <= expires
    assert expires <= received_at


@pytest.mark.parametrize("path,body,cookie_name", COOKIE_ROUTES)
def test_a_missing_or_malformed_cookie_is_refused_and_removed(http_env, path, body, cookie_name):
    browser = Browser()

    sent_at = datetime.now(timezone.utc)
    missing = browser.post(path, body)
    malformed = browser.post(path, body, cookie_overrides={cookie_name: "abc"})
    received_at = datetime.now(timezone.utc)

    for response in (missing, malformed):
        assert_failed(response)
        assert_removed_cookie(response, cookie_name, sent_at, received_at)
    assert without_cookie_expiry(error_signature(missing)) == without_cookie_expiry(
        error_signature(malformed)
    )


@pytest.mark.parametrize("path,body,cookie_name", COOKIE_ROUTES)
def test_an_unknown_token_in_the_cookie_gets_the_same_401(http_env, path, body, cookie_name):
    browser = Browser()

    response = browser.post(path, body, cookie_overrides={cookie_name: generate_token()})

    assert_failed(response)


@pytest.mark.parametrize("path,body,cookie_name", COOKIE_ROUTES)
def test_a_cookie_route_never_reads_the_token_from_the_body(http_env, path, body, cookie_name):
    browser = Browser()
    sent = {}
    if body is not None:
        sent.update(body)
    sent["token"] = generate_token()

    response = browser.post(path, sent)

    # An unknown field is refused, but the missing cookie decides first
    assert_failed(response)


# C. THE PASSWORD RESET


def test_the_answer_of_a_reset_request_is_the_same_for_every_address(setting):
    env = setting.env
    insert_pending_identity(env.cursor, "pending.sec27@example.com")
    gone = seed_account(env, "gone.sec27@example.com", with_mfa=False, is_active=False)
    addresses = (
        setting.member.email,
        "nobody.sec27@example.com",
        "pending.sec27@example.com",
        gone.email,
    )

    responses = []
    mail_counts = []
    for address in addresses:
        before = len(env.mailbox.messages)
        responses.append(Browser().post(RESET_REQUEST_PATH, {"email": address}))
        mail_counts.append(len(env.mailbox.messages) - before)

    for response in responses:
        assert response.status_code == 202
        assert response.json() == {"status": "accepted"}
        assert_no_cookies_set(response)
        assert_no_store(response)
        assert error_signature(response) == error_signature(responses[0])
    # Only the address of an active account gets a mail. It is sent inside the
    # request, before the answer (no task runs after the response).
    assert mail_counts == [1, 0, 0, 0]
    reset_mails = mails_of_kind(env, KIND_PASSWORD_RESET)
    assert len(reset_mails) == 1
    assert reset_mails[0].recipient == setting.member.email
    # The token is in the mail only
    for response in responses:
        assert reset_mails[0].link_token not in response.text


def test_a_reset_request_refuses_a_bad_body(http_env):
    browser = Browser()

    for body in (
        {},
        {"email": ""},
        {"email": 7},
        {"email": "a" * 300},
        {"email": "a@example.com", "extra": 1},
    ):
        response = browser.post(RESET_REQUEST_PATH, body)
        assert response.status_code == 422
        assert response.json() == INVALID_INPUT
    assert len(http_env.mailbox.messages) == 0


def request_reset(env, email):
    response = Browser().post(RESET_REQUEST_PATH, {"email": email})
    assert response.status_code == 202
    mails = mails_of_kind(env, KIND_PASSWORD_RESET)
    return mails[len(mails) - 1].link_token


def reset_body(token, account, env, password=NEW_PASSWORD):
    env.clock.advance(timedelta(seconds=30))
    return {
        "reset_token": token,
        "new_password": password,
        "code": code_at(account.seed, env.clock),
    }


def test_a_reset_with_a_code_changes_the_password_and_issues_no_session(setting):
    env = setting.env
    account = setting.member
    token = request_reset(env, account.email)
    old_session = sign_in(env, account).session_token

    response = Browser().post(RESET_COMPLETE_PATH, reset_body(token, account, env))

    assert response.status_code == 204
    assert response.content == b""
    assert_no_cookies_set(response)
    assert_no_store(response)
    # Every session of the account ended
    stale = Browser()
    stale.cookies[SESSION_COOKIE_NAME] = old_session
    assert stale.get(SESSION_PATH).status_code == 401
    # The old password is useless, the new one works with the second factor
    assert Browser().login(account.email, account.password).status_code == 401
    changed = Account(account.user_id, account.email, NEW_PASSWORD, account.seed)
    assert sign_in(env, changed).get(SESSION_PATH).status_code == 200
    assert len(mails_of_kind(env, KIND_SECURITY_PASSWORD_CHANGED)) == 1
    # The token works once
    again = Browser().post(RESET_COMPLETE_PATH, reset_body(token, account, env))
    assert_failed(again)


def test_a_reset_with_a_recovery_code_uses_the_code_up(setting):
    env = setting.env
    account = setting.member
    codes = new_recovery_codes(env, account)
    token = request_reset(env, account.email)
    body = {"reset_token": token, "new_password": NEW_PASSWORD, "recovery_code": codes[0]}

    response = Browser().post(RESET_COMPLETE_PATH, body)

    assert response.status_code == 204
    assert len(mails_of_kind(env, KIND_SECURITY_PASSWORD_CHANGED)) == 1
    assert len(mails_of_kind(env, KIND_SECURITY_RECOVERY_CODE_USED)) == 1
    # The same code does not work for a second reset
    second_token = request_reset(env, account.email)
    second = Browser().post(
        RESET_COMPLETE_PATH,
        {"reset_token": second_token, "new_password": OTHER_NEW_PASSWORD, "recovery_code": codes[0]},
    )
    assert_failed(second)
    changed = Account(account.user_id, account.email, NEW_PASSWORD, account.seed)
    assert sign_in(env, changed).get(SESSION_PATH).status_code == 200


def test_a_wrong_code_refuses_the_reset_and_keeps_the_token(setting):
    env = setting.env
    account = setting.member
    token = request_reset(env, account.email)
    body = reset_body(token, account, env)
    wrong = dict(body)
    wrong["code"] = wrong_code_for(body["code"])

    refused = Browser().post(RESET_COMPLETE_PATH, wrong)

    assert_failed(refused)
    assert_no_cookies_set(refused)
    assert Browser().login(account.email, account.password).status_code == 200
    # The token and the password are unchanged: the right code works
    accepted = Browser().post(RESET_COMPLETE_PATH, body)
    assert accepted.status_code == 204


def test_a_weak_password_refuses_the_reset_and_changes_nothing(setting):
    env = setting.env
    account = setting.member
    token = request_reset(env, account.email)

    weak = Browser().post(
        RESET_COMPLETE_PATH, reset_body(token, account, env, password=WEAK_PASSWORD)
    )

    assert weak.status_code == 422
    assert weak.json() == INVALID_INPUT
    assert Browser().login(account.email, account.password).status_code == 200


@pytest.mark.parametrize("factors", ["both", "neither"])
def test_a_reset_needs_exactly_one_second_factor(setting, factors):
    env = setting.env
    account = setting.member
    token = request_reset(env, account.email)
    body = {"reset_token": token, "new_password": NEW_PASSWORD}
    if factors == "both":
        body["code"] = "123456"
        body["recovery_code"] = UNKNOWN_RECOVERY_CODE

    response = Browser().post(RESET_COMPLETE_PATH, body)

    assert response.status_code == 422
    assert response.json() == INVALID_INPUT


def test_a_reset_token_of_the_wrong_shape_or_unknown_is_refused(setting):
    account = setting.member
    for token in ("abc", "A" * 5000, generate_token()):
        body = {"reset_token": token, "new_password": NEW_PASSWORD, "code": "123456"}
        response = Browser().post(RESET_COMPLETE_PATH, body)
        assert_failed(response)
        assert_no_cookies_set(response)
    assert Browser().login(account.email, account.password).status_code == 200


def test_a_reset_token_is_not_an_invitation_token(world):
    # The digests are bound to their purpose
    env = world.env
    alice = world.browser("alice")
    token = invite_new_address(env, alice, world.org["A"], "purpose.sec27@example.com")

    response = Browser().post(
        RESET_COMPLETE_PATH,
        {"reset_token": token, "new_password": NEW_PASSWORD, "code": "123456"},
    )

    assert_failed(response)


# D. THE RESTRICTED RECOVERY


def start_challenge(account):
    browser = Browser()
    first = browser.login(account.email, account.password)
    assert first.status_code == 200
    assert browser.mfa_token is not None
    return browser


def test_a_recovery_code_replaces_the_lost_authenticator(setting):
    env = setting.env
    account = setting.member
    codes = new_recovery_codes(env, account)
    challenger = start_challenge(account)

    redeemed = challenger.post(RECOVERY_PATH, {"recovery_code": codes[0]})

    assert redeemed.status_code == 200
    assert redeemed.json() == {"status": "recovery_started"}
    cookies = get_set_cookies(redeemed)
    assert sorted(cookies.keys()) == sorted([MFA_COOKIE_NAME, RECOVERY_COOKIE_NAME])
    assert cookies[MFA_COOKIE_NAME].attributes["max-age"] == "0"
    assert cookie_problems(cookies[RECOVERY_COOKIE_NAME], True) == []
    # A recovery code gives no session
    assert SESSION_COOKIE_NAME not in challenger.cookies
    assert challenger.get(SESSION_PATH).status_code == 401
    assert len(mails_of_kind(env, KIND_SECURITY_RECOVERY_CODE_USED)) == 1

    started = challenger.post(RECOVERY_START_PATH)

    assert started.status_code == 200
    new_seed = seed_of(started.json())
    assert_no_store(started)
    completed = challenger.post(
        RECOVERY_COMPLETE_PATH,
        {
            "authenticator_id": started.json()["authenticator_id"],
            "code": code_at(new_seed, env.clock),
        },
    )

    assert completed.status_code == 200
    new_codes = completed.json()["recovery_codes"]
    assert len(new_codes) == RECOVERY_CODE_COUNT
    assert get_set_cookies(completed)[RECOVERY_COOKIE_NAME].attributes["max-age"] == "0"
    assert RECOVERY_COOKIE_NAME not in challenger.cookies
    assert SESSION_COOKIE_NAME not in challenger.cookies
    assert len(mails_of_kind(env, KIND_SECURITY_MFA_CHANGED)) == 1
    # The old authenticator no longer signs in, the new one does
    old = Browser()
    old.login(account.email, account.password)
    env.clock.advance(timedelta(seconds=30))
    assert old.verify(code_at(account.seed, env.clock)).status_code == 401
    replaced = Account(account.user_id, account.email, account.password, new_seed)
    assert sign_in(env, replaced).get(SESSION_PATH).status_code == 200


def test_a_recovery_code_works_once(setting):
    env = setting.env
    account = setting.member
    codes = new_recovery_codes(env, account)

    first = start_challenge(account).post(RECOVERY_PATH, {"recovery_code": codes[0]})
    second = start_challenge(account).post(RECOVERY_PATH, {"recovery_code": codes[0]})

    assert first.status_code == 200
    assert_failed(second)


def test_a_wrong_recovery_code_leaves_the_challenge_usable(setting):
    env = setting.env
    account = setting.member
    codes = new_recovery_codes(env, account)
    challenger = start_challenge(account)

    refused = challenger.post(RECOVERY_PATH, {"recovery_code": UNKNOWN_RECOVERY_CODE})

    assert_failed(refused)
    assert_no_cookies_set(refused)
    assert challenger.mfa_token is not None
    accepted = challenger.post(RECOVERY_PATH, {"recovery_code": codes[0]})
    assert accepted.status_code == 200


def test_an_unknown_challenge_is_refused_and_its_cookie_removed(setting):
    env = setting.env
    new_recovery_codes(env, setting.member)
    browser = Browser()

    response = browser.post(
        RECOVERY_PATH,
        {"recovery_code": UNKNOWN_RECOVERY_CODE},
        cookie_overrides={MFA_COOKIE_NAME: generate_token()},
    )

    assert_failed(response)
    assert get_set_cookies(response)[MFA_COOKIE_NAME].attributes["max-age"] == "0"


def test_a_recovery_code_of_another_account_does_not_work(setting):
    env = setting.env
    codes_of_member = new_recovery_codes(env, setting.member)
    challenger = start_challenge(setting.admin)

    response = challenger.post(RECOVERY_PATH, {"recovery_code": codes_of_member[0]})

    assert_failed(response)


@pytest.mark.parametrize(
    "code",
    ["", "short", "A" * 21, "A" * 23, "!" * 22, "A" * 21 + " ", 123456, None],
)
def test_a_recovery_code_of_the_wrong_shape_is_refused(setting, code):
    challenger = start_challenge(setting.member)

    response = challenger.post(RECOVERY_PATH, {"recovery_code": code})

    assert response.status_code == 422
    assert response.json() == INVALID_INPUT


# E. THE STEP-UP PROOF


def test_a_step_up_proof_comes_only_in_its_cookie(setting):
    env = setting.env
    account = setting.member
    browser = sign_in(env, account)

    response = post_step_up(env, browser, account, "password-change")

    assert response.status_code == 204
    assert response.content == b""
    cookies = get_set_cookies(response)
    assert list(cookies.keys()) == [STEP_UP_COOKIE_NAME]
    proof = cookies[STEP_UP_COOKIE_NAME]
    assert cookie_problems(proof, True) == []
    assert 1 <= int(proof.attributes["max-age"]) <= STEP_UP_LIFETIME
    assert len(proof.value) == 43
    assert_no_store(response)


def test_a_wrong_password_or_a_wrong_code_gives_no_proof(setting):
    env = setting.env
    account = setting.member
    browser = sign_in(env, account)

    wrong_password = post_step_up(
        env, browser, account, "password-change", password=WRONG_PASSWORD
    )
    wrong_code = post_step_up(
        env,
        browser,
        account,
        "password-change",
        code=wrong_code_for(code_at(account.seed, env.clock)),
    )

    for response in (wrong_password, wrong_code):
        assert_failed(response)
        assert_no_cookies_set(response)
    assert env.count("step_up_proofs", account.user_id) == 0


@pytest.mark.parametrize(
    "body",
    [
        {"purpose": "anything", "password": PASSWORD, "code": "123456"},
        {"purpose": "password-change", "password": PASSWORD},
        {"purpose": "password-change", "password": PASSWORD, "code": "12345"},
        {"purpose": "password-change", "password": PASSWORD, "code": "12345a"},
        {"purpose": "password-change", "password": PASSWORD, "code": 123456},
        {"purpose": "password-change", "password": PASSWORD, "code": "123456", "user_id": 1},
        {"purpose": "password-change", "password": "", "code": "123456"},
    ],
)
def test_a_step_up_request_is_validated_strictly(setting, body):
    browser = sign_in(setting.env, setting.member)

    response = browser.post(STEP_UP_PATH, body)

    assert response.status_code == 422
    assert response.json() == INVALID_INPUT
    assert setting.env.count("step_up_proofs", setting.member.user_id) == 0


def test_a_step_up_proof_is_not_a_session(setting):
    env = setting.env
    account = setting.member
    browser = sign_in(env, account)
    proof = step_up(env, browser, account, "password-change")

    elsewhere = Browser()
    elsewhere.cookies[STEP_UP_COOKIE_NAME] = proof
    response = elsewhere.get(SESSION_PATH)

    assert response.status_code == 401
    assert response.json() == AUTHENTICATION_REQUIRED


# F. THE PASSWORD CHANGE


def test_a_password_change_ends_every_session(setting):
    env = setting.env
    account = setting.member
    browser = sign_in(env, account)
    other_device = sign_in(env, account)
    session_token = browser.session_token
    step_up(env, browser, account, "password-change")

    response = browser.post(PASSWORD_PATH, {"new_password": NEW_PASSWORD})

    assert response.status_code == 204
    assert response.content == b""
    cookies = get_set_cookies(response)
    assert cookies[SESSION_COOKIE_NAME].attributes["max-age"] == "0"
    assert cookies[STEP_UP_COOKIE_NAME].attributes["max-age"] == "0"
    assert_no_store(response)
    stale = Browser()
    stale.cookies[SESSION_COOKIE_NAME] = session_token
    assert stale.get(SESSION_PATH).status_code == 401
    assert other_device.get(SESSION_PATH).status_code == 401
    assert Browser().login(account.email, account.password).status_code == 401
    changed = Account(account.user_id, account.email, NEW_PASSWORD, account.seed)
    assert sign_in(env, changed).get(SESSION_PATH).status_code == 200
    assert len(mails_of_kind(env, KIND_SECURITY_PASSWORD_CHANGED)) == 1


def test_a_password_change_needs_a_proof(setting):
    env = setting.env
    browser = sign_in(env, setting.member)

    response = browser.post(PASSWORD_PATH, {"new_password": NEW_PASSWORD})

    assert response.status_code == 403
    assert response.json() == STEP_UP_REQUIRED
    assert_no_store(response)
    assert browser.get(SESSION_PATH).status_code == 200


def test_a_proof_for_another_purpose_does_not_change_the_password(setting):
    env = setting.env
    account = setting.member
    browser = sign_in(env, account)
    step_up(env, browser, account, "mfa-change")

    response = browser.post(PASSWORD_PATH, {"new_password": NEW_PASSWORD})

    assert response.status_code == 403
    assert response.json() == STEP_UP_REQUIRED
    assert Browser().login(account.email, account.password).status_code == 200


def test_a_proof_works_once(setting):
    env = setting.env
    account = setting.member
    browser = sign_in(env, account)
    proof = step_up(env, browser, account, "password-change")
    assert browser.post(PASSWORD_PATH, {"new_password": NEW_PASSWORD}).status_code == 204

    changed = Account(account.user_id, account.email, NEW_PASSWORD, account.seed)
    second = sign_in(env, changed)
    replay = second.post(
        PASSWORD_PATH,
        {"new_password": OTHER_NEW_PASSWORD},
        cookie_overrides={STEP_UP_COOKIE_NAME: proof},
    )

    assert replay.status_code == 403
    assert replay.json() == STEP_UP_REQUIRED
    assert Browser().login(account.email, NEW_PASSWORD).status_code == 200


def test_a_weak_new_password_is_refused_and_the_proof_stays_usable(setting):
    env = setting.env
    account = setting.member
    browser = sign_in(env, account)
    step_up(env, browser, account, "password-change")

    weak = browser.post(PASSWORD_PATH, {"new_password": WEAK_PASSWORD})
    strong = browser.post(PASSWORD_PATH, {"new_password": NEW_PASSWORD})

    assert weak.status_code == 422
    assert weak.json() == INVALID_INPUT
    assert strong.status_code == 204


def test_the_proof_of_another_account_does_not_work(setting):
    env = setting.env
    member = setting.member
    admin = setting.admin
    admin_browser = sign_in(env, admin)
    admin_proof = step_up(env, admin_browser, admin, "password-change")
    member_browser = sign_in(env, member)

    response = member_browser.post(
        PASSWORD_PATH,
        {"new_password": NEW_PASSWORD},
        cookie_overrides={STEP_UP_COOKIE_NAME: admin_proof},
    )

    assert response.status_code == 403
    assert response.json() == STEP_UP_REQUIRED
    assert Browser().login(member.email, member.password).status_code == 200


def test_a_malformed_proof_cookie_is_refused_before_any_work(setting):
    browser = sign_in(setting.env, setting.member)

    response = browser.post(
        PASSWORD_PATH,
        {"new_password": NEW_PASSWORD},
        cookie_overrides={STEP_UP_COOKIE_NAME: "abc"},
    )

    assert response.status_code == 403
    assert response.json() == STEP_UP_REQUIRED
    assert get_set_cookies(response)[STEP_UP_COOKIE_NAME].attributes["max-age"] == "0"


# G. THE SECOND FACTOR OF A SIGNED-IN PERSON


def test_the_mfa_status_shows_flags_and_counts_only(setting):
    env = setting.env
    account = setting.member
    browser = sign_in(env, account)

    before = browser.get(MFA_STATUS_PATH)
    new_recovery_codes(env, account)
    after = browser.get(MFA_STATUS_PATH)

    assert before.status_code == 200
    assert before.json() == {"authenticator_active": True, "recovery_codes_remaining": 0}
    assert after.json() == {
        "authenticator_active": True,
        "recovery_codes_remaining": RECOVERY_CODE_COUNT,
    }
    assert_no_store(before)


def test_the_mfa_status_is_the_status_of_the_session_account_only(setting):
    env = setting.env
    new_recovery_codes(env, setting.member)
    admin_browser = sign_in(env, setting.admin)

    status = admin_browser.get(MFA_STATUS_PATH, query={"user_id": setting.member.user_id})

    assert status.json() == {"authenticator_active": True, "recovery_codes_remaining": 0}


def test_new_recovery_codes_stop_the_earlier_ones(setting):
    env = setting.env
    account = setting.member
    first = new_recovery_codes(env, account)
    browser = sign_in(env, account)
    step_up(env, browser, account, "recovery-codes")

    response = browser.post(RECOVERY_CODES_PATH)

    assert response.status_code == 200
    second = response.json()["recovery_codes"]
    assert len(second) == RECOVERY_CODE_COUNT
    for code in second:
        assert len(code) == 22
    assert set(first).isdisjoint(set(second))
    assert get_set_cookies(response)[STEP_UP_COOKIE_NAME].attributes["max-age"] == "0"
    assert_no_store(response)
    # The earlier set no longer works, the new one does
    assert_failed(start_challenge(account).post(RECOVERY_PATH, {"recovery_code": first[0]}))
    accepted = start_challenge(account).post(RECOVERY_PATH, {"recovery_code": second[0]})
    assert accepted.status_code == 200


def test_new_recovery_codes_need_a_proof_for_that_purpose(setting):
    env = setting.env
    account = setting.member
    browser = sign_in(env, account)

    without = browser.post(RECOVERY_CODES_PATH)
    step_up(env, browser, account, "password-change")
    other_purpose = browser.post(RECOVERY_CODES_PATH)

    for response in (without, other_purpose):
        assert response.status_code == 403
        assert response.json() == STEP_UP_REQUIRED
    assert env.count("mfa_recovery_sets", account.user_id) == 0


def test_the_authenticator_is_replaced_and_every_session_ends(setting):
    env = setting.env
    account = setting.member
    browser = sign_in(env, account)
    other_device = sign_in(env, account)
    step_up(env, browser, account, "mfa-change")

    started = browser.post(MFA_REPLACE_PATH)

    assert started.status_code == 200
    new_seed = seed_of(started.json())
    assert_no_store(started)
    # Starting does not use the proof up
    assert STEP_UP_COOKIE_NAME in browser.cookies

    confirmed = browser.post(
        MFA_CONFIRM_PATH,
        {
            "authenticator_id": started.json()["authenticator_id"],
            "code": code_at(new_seed, env.clock),
        },
    )

    assert confirmed.status_code == 204
    cookies = get_set_cookies(confirmed)
    assert cookies[SESSION_COOKIE_NAME].attributes["max-age"] == "0"
    assert cookies[STEP_UP_COOKIE_NAME].attributes["max-age"] == "0"
    assert other_device.get(SESSION_PATH).status_code == 401
    assert len(mails_of_kind(env, KIND_SECURITY_MFA_CHANGED)) == 1
    old = Browser()
    old.login(account.email, account.password)
    env.clock.advance(timedelta(seconds=30))
    assert old.verify(code_at(account.seed, env.clock)).status_code == 401
    replaced = Account(account.user_id, account.email, account.password, new_seed)
    assert sign_in(env, replaced).get(SESSION_PATH).status_code == 200


def test_a_wrong_code_does_not_replace_the_authenticator(setting):
    env = setting.env
    account = setting.member
    browser = sign_in(env, account)
    step_up(env, browser, account, "mfa-change")
    started = browser.post(MFA_REPLACE_PATH)
    new_seed = seed_of(started.json())
    good = code_at(new_seed, env.clock)

    refused = browser.post(
        MFA_CONFIRM_PATH,
        {"authenticator_id": started.json()["authenticator_id"], "code": wrong_code_for(good)},
    )

    assert_failed(refused)
    assert_no_cookies_set(refused)
    assert browser.get(SESSION_PATH).status_code == 200
    # The proof is still there: the right code replaces the authenticator
    accepted = browser.post(
        MFA_CONFIRM_PATH,
        {"authenticator_id": started.json()["authenticator_id"], "code": good},
    )
    assert accepted.status_code == 204


def test_replacing_the_authenticator_needs_a_proof(setting):
    env = setting.env
    account = setting.member
    browser = sign_in(env, account)

    start_without = browser.post(MFA_REPLACE_PATH)
    confirm_without = browser.post(MFA_CONFIRM_PATH, {"authenticator_id": 1, "code": "123456"})
    step_up(env, browser, account, "password-change")
    start_other = browser.post(MFA_REPLACE_PATH)

    for response in (start_without, confirm_without, start_other):
        assert response.status_code == 403
        assert response.json() == STEP_UP_REQUIRED
    assert env.count("mfa_authenticators", account.user_id) == 1


# H. AN INVITATION THAT AN EXISTING IDENTITY ACCEPTS


def test_an_existing_identity_accepts_an_invitation_of_its_address(world):
    env = world.env
    org_a = world.org["A"]
    org_b = world.org["B"]
    bob_browser = world.browser("bob")
    carol = seed_account(env, "carol.sec27@example.com", memberships=((org_a, "worker"),))
    token = invite_new_address(env, bob_browser, org_b, carol.email, role="admin")
    invitations = mails_of_kind(env, KIND_INVITATION_EXISTING_ACCOUNT)
    assert len(invitations) == 1
    browser = sign_in(env, carol)
    assert browser.get(CLIENTS_PATH, org=org_b).status_code == 403

    accepted = browser.post(ACCEPT_PATH, accept_body(token))

    assert accepted.status_code == 200
    assert accepted.json() == {"organization_id": org_b}
    assert_no_store(accepted)
    assert browser.get(CLIENTS_PATH, org=org_b).status_code == 200
    memberships = browser.get(MEMBERSHIPS_PATH).json()
    roles = {}
    for item in memberships:
        roles[item["id"]] = item["role"]
    assert roles == {org_a: "worker", org_b: "admin"}


def test_an_invitation_of_another_address_is_not_accepted(world):
    env = world.env
    org_b = world.org["B"]
    bob_browser = world.browser("bob")
    carol = seed_account(env, "carol.sec27@example.com")
    dave = seed_account(env, "dave.sec27@example.com")
    token_of_dave = invite_new_address(env, bob_browser, org_b, dave.email)
    browser = sign_in(env, carol)

    response = browser.post(ACCEPT_PATH, accept_body(token_of_dave))
    unknown = browser.post(ACCEPT_PATH, accept_body(generate_token()))
    malformed = browser.post(ACCEPT_PATH, accept_body("abc"))

    assert_failed(response)
    assert error_signature(response) == error_signature(unknown)
    assert malformed.status_code == 422
    assert browser.get(CLIENTS_PATH, org=org_b).status_code == 403


def test_accepting_needs_a_session(world):
    env = world.env
    org_b = world.org["B"]
    bob_browser = world.browser("bob")
    carol = seed_account(env, "carol.sec27@example.com")
    token = invite_new_address(env, bob_browser, org_b, carol.email)

    response = Browser().post(ACCEPT_PATH, accept_body(token))

    assert response.status_code == 401
    assert response.json() == AUTHENTICATION_REQUIRED


# I. THE OWN MEMBERSHIPS


def test_the_own_memberships_list_only_the_own_organizations(world):
    dual = world.browser("dual")
    outsider = world.browser("outsider")

    listed = dual.get(MEMBERSHIPS_PATH)
    nothing = outsider.get(MEMBERSHIPS_PATH)

    assert listed.status_code == 200
    roles = {}
    for item in listed.json():
        assert sorted(item.keys()) == ["id", "industry", "name", "role"]
        roles[item["id"]] = item["role"]
    assert roles == {world.org["A"]: "worker", world.org["B"]: "admin"}
    assert nothing.status_code == 200
    assert nothing.json() == []
    assert_no_store(listed)


def test_the_own_memberships_need_a_session(http_env):
    response = Browser().get(MEMBERSHIPS_PATH)

    assert response.status_code == 401
    assert response.json() == AUTHENTICATION_REQUIRED


# J. THE LIMITS


MOST_ATTEMPTS = 10


def send_until_limited(send):
    # Calls send() until a 429 arrives, or MOST_ATTEMPTS were made. The policy
    # decides after how many attempts: the test only needs the first 429.
    responses = []
    attempts = 0
    while attempts < MOST_ATTEMPTS:
        response = send()
        responses.append(response)
        attempts += 1
        if response.status_code == 429:
            return responses
    return responses


def assert_rate_limited(response):
    assert response.status_code == 429
    assert response.json() == TOO_MANY_REQUESTS
    assert 1 <= int(response.headers["retry-after"]) <= 3600
    assert_no_cookies_set(response)
    assert_no_store(response)


def test_the_reset_request_is_rate_limited_for_every_address_alike(setting):
    env = setting.env
    # The real development policy (not the relaxed one of the other tests)
    env.reconfigure(
        password_reset_limiter=env.make_limiter(DEVELOPMENT_PASSWORD_RESET_REQUEST_POLICY)
    )

    def send():
        return Browser().post(RESET_REQUEST_PATH, {"email": "limit.sec27@example.com"})

    responses = send_until_limited(send)

    # The first attempts are accepted, then the limit holds
    assert responses[0].status_code == 202
    assert_rate_limited(responses[len(responses) - 1])
    for response in responses[:-1]:
        assert response.status_code == 202
    # The limit counts the address, not the answer: a mail is sent only for an
    # account, and this address has none
    assert len(mails_of_kind(env, KIND_PASSWORD_RESET)) == 0


def test_guessing_a_token_is_rate_limited(world):
    env = world.env
    env.reconfigure(
        lifecycle_token_limiter=env.make_limiter(DEVELOPMENT_LIFECYCLE_TOKEN_POLICY)
    )
    unknown = generate_token()

    def send():
        return Browser().post(REDEEM_PATH, redeem_body(unknown))

    responses = send_until_limited(send)

    # A token that is guessed is refused with the uniform answer until the
    # limit of that token holds
    assert_failed(responses[0])
    assert_rate_limited(responses[len(responses) - 1])
    for response in responses[:-1]:
        assert_failed(response)


# K. TEMPORARY FAILURES ARE NEVER A SUCCESS


def test_a_runtime_without_the_facade_answers_503_on_every_lifecycle_route(world):
    env = world.env
    env.reconfigure(lifecycle=None)
    alice = world.browser("alice")
    visitor = Browser()
    token = generate_token()

    responses = (
        visitor.post(RESET_REQUEST_PATH, {"email": "someone.sec27@example.com"}),
        visitor.post(
            RESET_COMPLETE_PATH,
            {"reset_token": token, "new_password": NEW_PASSWORD, "code": "123456"},
        ),
        visitor.post(INSPECT_PATH, inspect_body(token)),
        visitor.post(REDEEM_PATH, redeem_body(token)),
        alice.get(MFA_STATUS_PATH),
        alice.post(
            STEP_UP_PATH, {"purpose": "password-change", "password": PASSWORD, "code": "123456"}
        ),
    )

    for response in responses:
        assert_generic_unavailable(response)


def send_for_missing_part(world, missing):
    # One request that needs the missing part of the wiring. Every token is of
    # the right shape and unknown, so only the missing part can stop the request.
    alice = world.browser("alice")
    visitor = Browser()
    token = generate_token()

    if missing == "activation_connect":
        inspected = visitor.post(INSPECT_PATH, inspect_body(token))
        assert_generic_unavailable(inspected)
        return visitor.post(REDEEM_PATH, redeem_body(token))
    if missing == "activation_verifier_connect":
        return visitor.post(REDEEM_PATH, redeem_body(token))
    if missing == "recovery_connect":
        return visitor.post(RESET_REQUEST_PATH, {"email": "wiring.sec27@example.com"})
    if missing == "recovery_digester":
        return visitor.post(
            RECOVERY_PATH,
            {"recovery_code": UNKNOWN_RECOVERY_CODE},
            cookie_overrides={MFA_COOKIE_NAME: token},
        )
    if missing == "reauthentication_limiter":
        return alice.post(
            STEP_UP_PATH,
            {"purpose": "password-change", "password": PASSWORD, "code": "123456"},
        )
    if missing == "credential_connect":
        return alice.post(
            PASSWORD_PATH,
            {"new_password": NEW_PASSWORD},
            cookie_overrides={STEP_UP_COOKIE_NAME: token},
        )
    raise AssertionError("unknown part of the wiring")


@pytest.mark.parametrize(
    "missing",
    [
        "activation_connect",
        "activation_verifier_connect",
        "recovery_connect",
        "recovery_digester",
        "reauthentication_limiter",
        "credential_connect",
    ],
)
def test_a_missing_part_of_the_wiring_is_a_503_and_never_a_refusal_or_a_success(
    world, missing
):
    world.env.reconfigure(**{missing: None})

    response = send_for_missing_part(world, missing)

    assert_generic_unavailable(response)


class UnknownCommitApi(LifecycleApi):
    # A facade whose commits have an unknown result
    __slots__ = ()

    def redeem_invitation(self, runtime, *arguments, acknowledgements):
        raise SessionCommitUnknownError()

    def complete_activation(self, runtime, *arguments):
        raise SessionCommitUnknownError()

    def change_password(self, runtime, *arguments):
        raise SessionCommitUnknownError()


def test_an_unknown_commit_result_is_a_503_without_cookies_or_a_body_of_success(setting):
    env = setting.env
    account = setting.member
    browser = sign_in(env, account)
    proof = step_up(env, browser, account, "password-change")
    env.reconfigure(lifecycle=UnknownCommitApi())

    change = browser.post(PASSWORD_PATH, {"new_password": NEW_PASSWORD})
    redeem = Browser().post(REDEEM_PATH, redeem_body(generate_token()))
    activation = Browser().post(
        ACTIVATION_COMPLETE_PATH,
        {"authenticator_id": 1, "code": "123456"},
        cookie_overrides={ACTIVATION_COOKIE_NAME: generate_token()},
    )

    # SEC-V1-04D-R4B (H3): an unknown commit result has its own body, so the
    # client resolves the state before it repeats
    assert_outcome_unknown(change, secrets=(proof, NEW_PASSWORD))
    assert_outcome_unknown(redeem, secrets=(NEW_PASSWORD,))
    assert_outcome_unknown(activation)


# L. A LOCK WAIT OF THE ACTIVATION IS BOUNDED (SEC-V1-04D-R1, F-04D-5)
#
# Every definer call sets a transaction-local lock_timeout first. A call that
# waits longer for a lock (the platform guard held by another transaction, or
# an uncommitted inert users row of the invited address) ends with SQLSTATE
# 55P03: the connection is closed without a commit and the service raises the
# generic SessionUnavailableError, without a retry that would send the token
# again. The tests use a short bound instead of the production 5 seconds. The
# holder keeps its transaction open for the whole failed call, so no sleep
# decides anything, and the later call runs after the holder has ended.

SHORT_LOCK_TIMEOUT_MS = 300
LOCK_NOT_AVAILABLE = "55P03"
BOUNDED_DISPLAY_NAME = "Bounded Person"
SESSION_END = datetime(2099, 1, 1)


class RecordingDefinerCall:
    # Wraps the definer call of one activation step: counts the calls and
    # keeps the SQLSTATE of each failed one. No argument is kept.
    def __init__(self, function):
        self.function = function
        self.calls = 0
        self.sqlstates = []

    def __call__(self, *arguments):
        self.calls += 1
        try:
            return self.function(*arguments)
        except AuthStatementError as error:
            self.sqlstates.append(error.sqlstate)
            raise


class RecordingLockTimeout:
    # Wraps set_local_lock_timeout and keeps every bound it was given
    def __init__(self, function):
        self.function = function
        self.values = []

    def __call__(self, cursor, milliseconds):
        self.values.append(milliseconds)
        return self.function(cursor, milliseconds)


def bound_definer_waits(monkeypatch, call_name):
    # The short bound, and recorders of the bound and of the definer call of
    # one step. Returns (definer call recorder, bound recorder).
    monkeypatch.setattr(account_activation, "DEFINER_LOCK_TIMEOUT_MS", SHORT_LOCK_TIMEOUT_MS)
    timeouts = RecordingLockTimeout(account_activation.set_local_lock_timeout)
    monkeypatch.setattr(account_activation, "set_local_lock_timeout", timeouts)
    call = RecordingDefinerCall(getattr(account_activation, call_name))
    monkeypatch.setattr(account_activation, call_name, call)
    return call, timeouts


def invite_by_owner(setting, email):
    # An open member invitation of the organization of the setting, as the
    # owner of the tables makes it. Returns the token.
    token = generate_token()
    insert_invitation(
        setting.env.cursor,
        "member",
        setting.org,
        email,
        "worker",
        setting.admin.user_id,
        token_digest=hash_token(token, purpose="invitation"),
    )
    return token


def started_activation(setting, email):
    # A redeemed invitation and a started first authenticator. Returns the
    # process token, the authenticator id and a correct code.
    token = invite_by_owner(setting, email)
    visitor = Browser()
    redeemed = visitor.post(REDEEM_PATH, redeem_body(token))
    assert redeemed.status_code == 200
    started = visitor.post(ACTIVATION_START_PATH)
    assert started.status_code == 200
    enrollment = started.json()
    code = code_at(seed_of(enrollment), setting.env.clock)
    return visitor.cookies[ACTIVATION_COOKIE_NAME], enrollment["authenticator_id"], code


def acceptance_context(env, email, session_token=None):
    # An active identity with a live session of its current generation, and
    # the context that a validation of that session gives. The session row
    # and the context hold the digest of a real generated session token
    # (SEC-V1-04F-R03C, F-03); the raw token is given to the acceptance
    # separately and the database verifies it itself.
    identity = insert_active_identity(env.cursor, email, with_authenticator=False)
    if session_token is None:
        session_token = generate_token()
    session_digest = hash_token(session_token, purpose="session")
    session_id = insert_session(
        env.cursor, identity["user_id"], session_digest, 1, "aal2", SESSION_END
    )
    now = datetime.now(timezone.utc)
    return security_context.SecurityContext(
        security_context._CONTEXT_KEY,
        identity["user_id"],
        session_id,
        1,
        "aal2",
        now - timedelta(minutes=5),
        now + timedelta(hours=1),
        session_digest,
    )


def redeem_by_service(env, token):
    runtime = env.runtime
    return runtime.lifecycle.redeem_invitation(
        runtime, token, BOUNDED_DISPLAY_NAME, NEW_PASSWORD, make_source(), acknowledgements()
    )


def complete_by_service(env, process_token, authenticator_id, code):
    runtime = env.runtime
    return runtime.lifecycle.complete_activation(
        runtime, process_token, authenticator_id, code, make_source()
    )


def accept_by_service(env, context, token, session_token):
    runtime = env.runtime
    return runtime.lifecycle.accept_invitation(
        runtime, context, token, make_source(), session_token, acknowledgements()
    )


def assert_one_bounded_wait(raised, call, timeouts, bounded_transactions=1):
    # A generic temporary failure after one call that waited for the short
    # bound and was not retried. bounded_transactions is the number of
    # transactions of the step that set the bound. R03D: a redemption first
    # makes the bounded invitation read (2 transactions in all), a completion
    # reads the process, then the bound authenticator, then makes the one
    # definer call (3 transactions in all). Only the last one waits.
    assert type(raised.value) is SessionUnavailableError
    assert raised.value.code == UNAVAILABLE_DATABASE
    assert timeouts.values == [SHORT_LOCK_TIMEOUT_MS] * bounded_transactions
    assert call.calls == 1
    assert call.sqlstates == [LOCK_NOT_AVAILABLE]


def test_a_redemption_behind_a_held_platform_guard_is_unavailable_and_writes_nothing(
    setting, monkeypatch
):
    env = setting.env
    token = invite_by_owner(setting, "bounded.redeem.sec27@example.com")
    call, timeouts = bound_definer_waits(monkeypatch, "call_redeem_invitation")
    consumptions = env.count("invitation_consumptions")
    before = database_snapshot(env.cursor)

    holder = hold_platform_guard(env)
    try:
        with pytest.raises(SessionUnavailableError) as raised:
            redeem_by_service(env, token)
    finally:
        holder.abandon()

    assert_one_bounded_wait(raised, call, timeouts, bounded_transactions=2)
    assert changed_tables(before, database_snapshot(env.cursor)) == []

    process = redeem_by_service(env, token)

    assert process is not None
    assert call.calls == 2
    assert env.count("invitation_consumptions") == consumptions + 1


def test_a_completion_behind_a_held_platform_guard_is_unavailable_and_consumes_nothing(
    setting, monkeypatch
):
    env = setting.env
    process_token, authenticator_id, code = started_activation(
        setting, "bounded.complete.sec27@example.com"
    )
    # R03B: the verifier reads the bound authenticator first (a short bounded
    # transaction that takes no lock), and the completion is the one call that
    # waits for the guard. Both transactions set the short bound.
    call, timeouts = bound_definer_waits(monkeypatch, "complete_verified_activation")
    completions = env.count("account_activation_completions")
    before = database_snapshot(env.cursor)

    holder = hold_platform_guard(env)
    try:
        with pytest.raises(SessionUnavailableError) as raised:
            complete_by_service(env, process_token, authenticator_id, code)
    finally:
        holder.abandon()

    assert_one_bounded_wait(raised, call, timeouts, bounded_transactions=3)
    assert changed_tables(before, database_snapshot(env.cursor)) == []

    # The process, the authenticator and the code are still unused
    code_set = complete_by_service(env, process_token, authenticator_id, code)

    assert code_set is not None
    assert call.calls == 2
    assert env.count("account_activation_completions") == completions + 1


def test_an_acceptance_behind_a_held_platform_guard_is_unavailable_and_writes_nothing(
    setting, monkeypatch
):
    env = setting.env
    email = "bounded.accept.sec27@example.com"
    session_token = generate_token()
    context = acceptance_context(env, email, session_token)
    token = invite_by_owner(setting, email)
    call, timeouts = bound_definer_waits(monkeypatch, "call_accept_verified_invitation")
    before = database_snapshot(env.cursor)

    holder = hold_platform_guard(env)
    try:
        with pytest.raises(SessionUnavailableError) as raised:
            accept_by_service(env, context, token, session_token)
    finally:
        holder.abandon()

    assert_one_bounded_wait(raised, call, timeouts)
    assert changed_tables(before, database_snapshot(env.cursor)) == []

    organization_id = accept_by_service(env, context, token, session_token)

    assert organization_id == setting.org
    assert call.calls == 2


def test_an_acceptance_replay_is_preceded_by_the_bounded_lock_timeout_and_the_guard(
    setting, monkeypatch
):
    # The replay reads only, so it takes no guard lock to wait on. It still
    # sets the bounded lock timeout and passes the transport guard before the
    # raw tokens are bound to the definer call.
    env = setting.env
    email = "bounded.replay.sec27@example.com"
    session_token = generate_token()
    context = acceptance_context(env, email, session_token)
    token = invite_by_owner(setting, email)
    call, timeouts = bound_definer_waits(monkeypatch, "call_read_verified_acceptance")

    first = accept_by_service(env, context, token, session_token)
    assert first == setting.org
    assert call.calls == 0
    before = database_snapshot(env.cursor)

    replayed = accept_by_service(env, context, token, session_token)

    assert replayed == setting.org
    assert call.calls == 1
    assert timeouts.values == [SHORT_LOCK_TIMEOUT_MS, SHORT_LOCK_TIMEOUT_MS]
    assert changed_tables(before, database_snapshot(env.cursor)) == []


def test_a_redemption_behind_an_uncommitted_inert_row_of_the_address_is_unavailable(
    setting, monkeypatch
):
    # F-04D-5: an uncommitted inert users row of the address. Since
    # SEC-V1-04D-R1B the activation account cannot insert one (42501), so
    # the owner stands in for the holder (an older installation). While that
    # transaction stays open, a redemption of the address waits on the unique
    # address while it holds the platform guard and the organization row. The
    # bound ends that wait. After the holder's commit the redemption adopts
    # and resets the row.
    env = setting.env
    email = "bounded.squat.sec27@example.com"
    token = invite_by_owner(setting, email)
    call, timeouts = bound_definer_waits(monkeypatch, "call_redeem_invitation")
    before = database_snapshot(env.cursor)

    squatter = env.connect_to_test_postgres(database=env.database)
    try:
        squatter.execute(
            "INSERT INTO users (email, display_name, role) VALUES (%s, 'Squatter', 'admin')",
            (email,),
        )
        with pytest.raises(SessionUnavailableError) as raised:
            redeem_by_service(env, token)
        assert changed_tables(before, database_snapshot(env.cursor)) == []
        squatter.commit()
    finally:
        squatter.close()

    assert_one_bounded_wait(raised, call, timeouts, bounded_transactions=2)

    process = redeem_by_service(env, token)

    assert process is not None
    assert call.calls == 2
    env.cursor.execute(
        "SELECT display_name, role, lifecycle_state FROM users WHERE lower(email) = %s",
        (email,),
    )
    assert env.cursor.fetchall() == [(BOUNDED_DISPLAY_NAME, "worker", "pending")]


def test_a_redemption_that_waits_too_long_for_a_lock_is_a_generic_503(
    setting, monkeypatch, caplog
):
    env = setting.env
    token = invite_by_owner(setting, "bounded.http.sec27@example.com")
    call, timeouts = bound_definer_waits(monkeypatch, "call_redeem_invitation")
    secrets = {"invitation token": token, "password": NEW_PASSWORD}
    before = database_snapshot(env.cursor)
    visitor = Browser()

    holder = hold_platform_guard(env)
    try:
        response = visitor.post(REDEEM_PATH, redeem_body(token))
    finally:
        holder.abandon()

    # The one generic body: no token, no SQL text, no cookie, no process
    assert_generic_unavailable(response)
    assert_no_store(response)
    assert response_hits(response, secrets) == []
    assert log_hits(caplog, secrets) == []
    assert ACTIVATION_COOKIE_NAME not in visitor.cookies
    assert timeouts.values == [SHORT_LOCK_TIMEOUT_MS] * 2
    assert call.calls == 1
    assert call.sqlstates == [LOCK_NOT_AVAILABLE]
    assert changed_tables(before, database_snapshot(env.cursor)) == []

    # The same invitation works once the lock is free
    redeemed = visitor.post(REDEEM_PATH, redeem_body(token))

    assert redeemed.status_code == 200
    assert ACTIVATION_COOKIE_NAME in visitor.cookies
    assert call.calls == 2
