"""The authentication flow over HTTP on real PostgreSQL (SEC-V1-03).

The application runs with a REAL security runtime: the roles auth, auth_state,
mfa and rate_limit, the application account and a PostgresRateLimitStore (see
auth_http_support.py). A Browser keeps the cookies. The tests walk through the
flow like a browser would: the CSRF cookie, the password step, the second
factor, the session cookie, the business routes and the logout. They also try
to attack every step. The rate limits are relaxed here, and the rate limit
behavior is tested in test_auth_failures_http.py.

Every account, password, email and key is synthetic.
"""

from datetime import timedelta

import pytest

from carelog.api.session_transport import CSRF_COOKIE_NAME
from carelog.api.session_transport import MFA_COOKIE_NAME
from carelog.api.session_transport import SESSION_COOKIE_NAME
from carelog.database.repositories.advance_auth_generation import advance_auth_generation
from carelog.security import session_service
from carelog.security.mfa_policy import CHALLENGE_LIFETIME
from tests.api.auth_http_support import CSRF_PATH
from tests.api.auth_http_support import LOGIN_PATH
from tests.api.auth_http_support import LOGOUT_ALL_PATH
from tests.api.auth_http_support import LOGOUT_PATH
from tests.api.auth_http_support import MFA_PATH
from tests.api.auth_http_support import SESSION_PATH
from tests.api.auth_http_support import WRONG_PASSWORD
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import cookie_problems
from tests.api.auth_http_support import error_signature
from tests.api.auth_http_support import get_set_cookies
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import make_organization
from tests.api.auth_http_support import runtime_roles
from tests.api.auth_http_support import seed_account
from tests.test_mfa_flow import code_at
from tests.test_session_service import CHANGE_SCENARIOS
from tests.test_session_service import WIDE_POLICY
from tests.test_session_service import apply_change
from tests.test_session_service import ledger_max

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, http_env, runtime_roles)

CLIENTS_PATH = "/api/v1/clients"
ORGANIZATION_PATH = "/api/v1/organization"
USERS_PATH = "/api/v1/users"

AUTHENTICATION_FAILED = {"detail": "Authentication failed"}
AUTHENTICATION_REQUIRED = {"detail": "Authentication required"}
FORBIDDEN = {"detail": "Forbidden"}

# A token of the right form that is not the CSRF token of the browser
OTHER_TOKEN = "A" * 43


class Flow:
    # One organization with an admin account (can log in with a TOTP code)
    def __init__(self, env, org):
        self.env = env
        self.org = org
        self.account = None


@pytest.fixture
def flow(http_env):
    env = http_env
    org = make_organization(env, "Flow organization")
    flow = Flow(env, org)
    flow.account = seed_account(
        env, "flow.admin.sec23@example.com", memberships=((org, "admin"),)
    )
    return flow


def start_login(browser, env, account):
    # The password step. The clock moves on first, so the code is of a newer
    # time step than the last one that was used. Returns a valid code.
    env.clock.advance(timedelta(seconds=30))
    response = browser.login(account.email, account.password)
    assert response.status_code == 200
    return code_at(account.seed, env.clock)


def wrong_code_for(code):
    return str((int(code) + 1) % 1000000).zfill(6)


def fetch_csrf_response(browser):
    return browser.send("GET", CSRF_PATH, csrf=False, origin=False)


def assert_no_cookies_set(response):
    assert len(response.headers.get_list("set-cookie")) == 0


def assert_no_store(response):
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"


# A. THE CSRF COOKIE


def test_csrf_endpoint_sets_a_cookie_with_the_right_flags():
    browser = Browser()

    response = fetch_csrf_response(browser)

    assert response.status_code == 204
    assert response.content == b""
    cookies = get_set_cookies(response)
    assert list(cookies.keys()) == [CSRF_COOKIE_NAME]
    csrf = cookies[CSRF_COOKIE_NAME]
    # The CSRF cookie is the only one that JavaScript may read: no HttpOnly
    assert cookie_problems(csrf, False) == []
    assert "httponly" not in csrf.attributes
    assert csrf.attributes["samesite"].lower() == "strict"
    assert csrf.attributes["path"] == "/"
    assert "domain" not in csrf.attributes
    assert len(csrf.value) == 43
    assert_no_store(response)


def test_every_csrf_cookie_is_new():
    browser = Browser()

    first = get_set_cookies(fetch_csrf_response(browser))[CSRF_COOKIE_NAME].value
    second = get_set_cookies(fetch_csrf_response(browser))[CSRF_COOKIE_NAME].value

    assert first != second


# B. THE PASSWORD STEP


def test_correct_password_asks_for_the_second_factor_and_gives_no_session(flow):
    browser = Browser()

    response = browser.login(flow.account.email, flow.account.password)

    assert response.status_code == 200
    assert response.json() == {"status": "mfa_required"}
    cookies = get_set_cookies(response)
    assert list(cookies.keys()) == [MFA_COOKIE_NAME]
    mfa = cookies[MFA_COOKIE_NAME]
    assert cookie_problems(mfa, True) == []
    assert "httponly" in mfa.attributes
    assert "secure" in mfa.attributes
    assert mfa.attributes["samesite"].lower() == "strict"
    assert "domain" not in mfa.attributes
    assert int(mfa.attributes["max-age"]) == int(CHALLENGE_LIFETIME.total_seconds())
    # No session, no token and no user data in the body
    assert SESSION_COOKIE_NAME not in cookies
    assert mfa.value not in response.text
    assert flow.account.email not in response.text
    assert list(response.json().keys()) == ["status"]
    assert flow.env.count("sessions", flow.account.user_id) == 0
    assert flow.env.count("mfa_challenges", flow.account.user_id) == 1
    assert_no_store(response)


def test_every_login_gets_its_own_challenge(flow):
    first = Browser()
    second = Browser()

    first.login(flow.account.email, flow.account.password)
    second.login(flow.account.email, flow.account.password)

    assert first.mfa_token != second.mfa_token
    assert flow.env.count("mfa_challenges", flow.account.user_id) == 2


def test_login_matches_the_email_without_regard_to_letter_case(flow):
    browser = Browser()

    response = browser.login(flow.account.email.upper(), flow.account.password)

    assert response.status_code == 200
    assert response.json() == {"status": "mfa_required"}


def test_password_only_state_cannot_use_any_business_route(flow):
    browser = Browser()
    assert browser.login(flow.account.email, flow.account.password).status_code == 200
    assert browser.mfa_token is not None

    read = browser.get(CLIENTS_PATH, org=flow.org)
    write = browser.post(CLIENTS_PATH, {"first_name": "A", "last_name": "B"}, org=flow.org)
    session = browser.get(SESSION_PATH)
    logout_all = browser.post(LOGOUT_ALL_PATH)

    for response in (read, write, session, logout_all):
        assert response.status_code == 401
        assert response.json() == AUTHENTICATION_REQUIRED
        assert_no_cookies_set(response)
    assert flow.env.count("clients") == 0


def test_the_challenge_token_is_not_accepted_as_a_session_token(flow):
    browser = Browser()
    assert browser.login(flow.account.email, flow.account.password).status_code == 200
    swapped = {SESSION_COOKIE_NAME: browser.mfa_token}

    response = browser.get(
        SESSION_PATH, drop_cookies=(MFA_COOKIE_NAME,), cookie_overrides=swapped
    )
    business = browser.get(
        CLIENTS_PATH, org=flow.org, drop_cookies=(MFA_COOKIE_NAME,), cookie_overrides=swapped
    )

    assert response.status_code == 401
    assert business.status_code == 401


def test_no_session_is_a_plain_401_on_every_kind_of_request(flow):
    browser = Browser()

    session = browser.get(SESSION_PATH)
    read = browser.get(CLIENTS_PATH, org=flow.org)
    write = browser.post(CLIENTS_PATH, {"first_name": "A", "last_name": "B"}, org=flow.org)

    for response in (session, read, write):
        assert response.status_code == 401
        assert response.json() == AUTHENTICATION_REQUIRED
        assert_no_store(response)


# C. UNIFORM REFUSALS OF THE PASSWORD STEP


def test_every_refusal_of_the_password_step_is_the_same_response(flow):
    env = flow.env
    org = flow.org
    seed_account(env, "no.authenticator.sec23@example.com", ((org, "worker"),), with_mfa=False)
    seed_account(env, "no.credential.sec23@example.com", ((org, "worker"),), with_password=False, with_mfa=False)
    inactive = seed_account(
        env, "inactive.sec23@example.com", ((org, "worker"),), with_mfa=False
    )
    env.cursor.execute("UPDATE users SET is_active = false, lifecycle_state = 'deactivated' WHERE id = %s", (inactive.user_id,))
    password = flow.account.password

    attempts = (
        ("unknown", "nobody.sec23@example.com", password),
        ("wrong password", flow.account.email, WRONG_PASSWORD),
        ("no authenticator", "no.authenticator.sec23@example.com", password),
        ("no credential", "no.credential.sec23@example.com", password),
        ("inactive account", "inactive.sec23@example.com", password),
        ("not an email", "not an email", password),
        ("empty password", flow.account.email, ""),
    )

    signatures = {}
    for name, email, attempt_password in attempts:
        response = Browser().login(email, attempt_password)
        assert response.status_code == 401, name
        assert response.json() == AUTHENTICATION_FAILED, name
        assert_no_cookies_set(response)
        signatures[name] = error_signature(response)

    reference = signatures["unknown"]
    for name in signatures:
        assert signatures[name] == reference, name
    assert env.count("sessions") == 0
    assert env.count("mfa_challenges") == 0


def test_a_malformed_login_body_is_a_422_and_changes_nothing(flow):
    browser = Browser()
    bodies = (
        {"email": flow.account.email},
        {"password": "x"},
        {"email": flow.account.email, "password": 12345},
        {"email": 5, "password": "x"},
        {"email": flow.account.email, "password": "x", "role": "admin"},
        {"email": flow.account.email, "password": "x", "user_id": 1},
        ["email", "password"],
    )

    for body in bodies:
        response = browser.post(LOGIN_PATH, body)
        assert response.status_code == 422
        assert response.json() == {"detail": "Invalid input"}
        assert_no_cookies_set(response)

    not_json = browser.post(LOGIN_PATH, content=b"email=a&password=b")
    assert not_json.status_code == 422
    assert flow.env.count("mfa_challenges") == 0
    assert flow.env.count("sessions") == 0


# D. THE SECOND FACTOR


def test_correct_code_creates_the_session_cookie_and_nothing_else(flow):
    env = flow.env
    browser = Browser()
    code = start_login(browser, env, flow.account)
    challenge = browser.mfa_token

    response = browser.verify(code)

    assert response.status_code == 200
    assert response.json() == {"status": "authenticated"}
    cookies = get_set_cookies(response)
    session = cookies[SESSION_COOKIE_NAME]
    assert cookie_problems(session, True) == []
    assert "httponly" in session.attributes
    assert "secure" in session.attributes
    assert session.attributes["samesite"].lower() == "strict"
    assert session.attributes["path"] == "/"
    assert "domain" not in session.attributes
    # The lifetime comes from the server policy, not from the client
    max_age = int(session.attributes["max-age"])
    lifetime = int(WIDE_POLICY.absolute_lifetime.total_seconds())
    assert lifetime - 5 <= max_age <= lifetime
    # The challenge cookie is removed and the CSRF cookie is renewed
    assert cookies[MFA_COOKIE_NAME].attributes["max-age"] == "0"
    assert cookie_problems(cookies[CSRF_COOKIE_NAME], False) == []
    # The token is only in the cookie: not in the body and not in any header
    # other than Set-Cookie
    assert session.value not in response.text
    assert challenge not in response.text
    assert list(response.json().keys()) == ["status"]
    for name in response.headers:
        if name.lower() != "set-cookie":
            assert session.value not in response.headers[name]
    assert env.count("sessions", flow.account.user_id) == 1
    assert_no_store(response)


def test_session_cookie_authenticates_the_session_and_business_routes(flow):
    env = flow.env
    browser = Browser()
    browser.full_login(env, flow.account)

    session = browser.get(SESSION_PATH)
    clients = browser.get(CLIENTS_PATH, org=flow.org)
    organization = browser.get(ORGANIZATION_PATH, org=flow.org)
    created = browser.post(
        CLIENTS_PATH, {"first_name": "Hilma", "last_name": "Testi"}, org=flow.org
    )

    assert session.status_code == 200
    body = session.json()
    assert sorted(body.keys()) == ["assurance_level", "authenticated", "expires_at"]
    assert body["authenticated"] is True
    assert body["assurance_level"] == "aal2"
    assert clients.status_code == 200
    assert clients.json() == []
    assert organization.status_code == 200
    assert organization.json()["id"] == flow.org
    assert organization.json()["name"] == "Flow organization"
    assert created.status_code == 201
    env.cursor.execute(
        "SELECT organization_id, created_by_user_id FROM clients WHERE id = %s",
        (created.json()["id"],),
    )
    assert env.cursor.fetchone() == (flow.org, flow.account.user_id)


def test_organization_header_is_required_and_membership_is_checked(flow):
    env = flow.env
    other_org = make_organization(env, "Other organization")
    browser = Browser()
    browser.full_login(env, flow.account)

    missing = browser.get(CLIENTS_PATH)
    foreign = browser.get(CLIENTS_PATH, org=other_org)
    unknown = browser.get(CLIENTS_PATH, org=9999999)
    not_a_number = browser.get(CLIENTS_PATH, headers={"x-organization-id": "1; DROP"})
    two_values = browser.get(
        CLIENTS_PATH, headers={"x-organization-id": str(flow.org) + ", " + str(other_org)}
    )

    assert missing.status_code == 422
    assert foreign.status_code == 403
    assert unknown.status_code == 403
    assert foreign.json() == unknown.json() == FORBIDDEN
    assert not_a_number.status_code == 422
    assert two_values.status_code == 422


def test_every_auth_response_is_marked_no_store(flow):
    env = flow.env
    browser = Browser()

    browser.get(SESSION_PATH)
    browser.login(flow.account.email, WRONG_PASSWORD)
    code = start_login(browser, env, flow.account)
    browser.verify(wrong_code_for(code))
    browser.verify(code)
    browser.get(SESSION_PATH)
    browser.get(CLIENTS_PATH, org=flow.org)
    browser.login(flow.account.email, flow.account.password, csrf=False)
    browser.post(LOGOUT_PATH)
    browser.get(SESSION_PATH)
    browser.post(LOGOUT_ALL_PATH)

    assert len(browser.history) >= 10
    for response in browser.history:
        assert_no_store(response)


def test_wrong_code_is_a_uniform_401_and_keeps_the_challenge(flow):
    env = flow.env
    browser = Browser()
    code = start_login(browser, env, flow.account)

    wrong = browser.verify(wrong_code_for(code))
    no_challenge = Browser().verify(code)

    assert wrong.status_code == 401
    assert wrong.json() == AUTHENTICATION_FAILED
    assert no_challenge.status_code == 401
    assert no_challenge.json() == wrong.json()
    assert_no_cookies_set(wrong)
    assert env.count("sessions", flow.account.user_id) == 0
    # The challenge was not consumed by the wrong code
    assert browser.verify(code).status_code == 200
    assert env.count("sessions", flow.account.user_id) == 1


def test_missing_or_bad_challenge_cookie_is_a_uniform_401(flow):
    env = flow.env
    browser = Browser()
    code = start_login(browser, env, flow.account)
    challenge = browser.mfa_token

    absent = browser.verify(code, drop_cookies=(MFA_COOKIE_NAME,))
    garbage = browser.verify(code, cookie_overrides={MFA_COOKIE_NAME: "abc"})
    well_formed = browser.verify(code, cookie_overrides={MFA_COOKIE_NAME: OTHER_TOKEN})
    in_body = browser.post(MFA_PATH, {"code": code, "challenge": challenge}, drop_cookies=(MFA_COOKIE_NAME,))

    for response in (absent, garbage, well_formed):
        assert response.status_code == 401
        assert response.json() == AUTHENTICATION_FAILED
        # The useless cookie is removed
        assert get_set_cookies(response)[MFA_COOKIE_NAME].attributes["max-age"] == "0"
    # A challenge in the body is not a field of the request
    assert in_body.status_code == 422
    assert env.count("sessions", flow.account.user_id) == 0


@pytest.mark.parametrize("code", ["12345", "1234567", "abcdef", "12 456", "١٢٣٤٥٦", ""])
def test_malformed_code_is_a_422(flow, code):
    env = flow.env
    browser = Browser()
    start_login(browser, env, flow.account)

    response = browser.verify(code)

    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid input"}
    assert env.count("sessions", flow.account.user_id) == 0


def test_code_must_be_a_string_and_unknown_fields_are_refused(flow):
    env = flow.env
    browser = Browser()
    start_login(browser, env, flow.account)

    as_number = browser.post(MFA_PATH, {"code": 123456})
    extra = browser.post(MFA_PATH, {"code": "123456", "user_id": 1})
    empty = browser.post(MFA_PATH, {})

    for response in (as_number, extra, empty):
        assert response.status_code == 422
    assert env.count("sessions", flow.account.user_id) == 0


def test_used_code_cannot_create_a_second_session_with_a_fresh_challenge(flow):
    env = flow.env
    first = Browser()
    code = start_login(first, env, flow.account)
    assert first.verify(code).status_code == 200

    second = Browser()
    assert second.login(flow.account.email, flow.account.password).status_code == 200
    replay = second.verify(code)

    assert replay.status_code == 401
    assert replay.json() == AUTHENTICATION_FAILED
    assert SESSION_COOKIE_NAME not in get_set_cookies(replay)
    assert env.count("sessions", flow.account.user_id) == 1
    # The same challenge works with a code of a new time step
    env.clock.advance(timedelta(seconds=30))
    assert second.verify(code_at(flow.account.seed, env.clock)).status_code == 200
    assert env.count("sessions", flow.account.user_id) == 2


def test_challenge_can_be_used_only_once(flow):
    env = flow.env
    browser = Browser()
    code = start_login(browser, env, flow.account)
    challenge = browser.mfa_token
    assert browser.verify(code).status_code == 200

    # A code of a new time step, so only the challenge can be the reason
    env.clock.advance(timedelta(seconds=30))
    new_code = code_at(flow.account.seed, env.clock)
    replay = Browser().verify(new_code, cookie_overrides={MFA_COOKIE_NAME: challenge})

    assert replay.status_code == 401
    assert replay.json() == AUTHENTICATION_FAILED
    assert env.count("sessions", flow.account.user_id) == 1


def test_expired_challenge_is_refused(flow):
    env = flow.env
    browser = Browser()
    start_login(browser, env, flow.account)
    env.clock.advance(CHALLENGE_LIFETIME + timedelta(seconds=1))
    code = code_at(flow.account.seed, env.clock)

    response = browser.verify(code)

    assert response.status_code == 401
    assert response.json() == AUTHENTICATION_FAILED
    assert SESSION_COOKIE_NAME not in get_set_cookies(response)
    assert env.count("sessions", flow.account.user_id) == 0


@pytest.mark.parametrize("change", CHANGE_SCENARIOS)
def test_change_between_the_two_steps_is_refused(flow, change):
    env = flow.env
    browser = Browser()
    code = start_login(browser, env, flow.account)
    apply_change(env, flow.account.user_id, change)

    response = browser.verify(code)

    assert response.status_code == 401
    assert response.json() == AUTHENTICATION_FAILED
    assert SESSION_COOKIE_NAME not in get_set_cookies(response)
    assert env.count("sessions", flow.account.user_id) == 0


def test_new_generation_between_the_steps_is_refused_and_a_new_login_works(flow):
    env = flow.env
    browser = Browser()
    code = start_login(browser, env, flow.account)
    current = ledger_max(env.cursor, flow.account.user_id)
    assert advance_auth_generation(env.cursor, flow.account.user_id, current) == current + 1

    refused = browser.verify(code)
    assert refused.status_code == 401
    assert env.count("sessions", flow.account.user_id) == 0

    # A new password step reads the new generation
    other = Browser()
    other.full_login(env, flow.account)
    assert other.get(SESSION_PATH).status_code == 200


# E. THE SESSION


def test_logout_revokes_the_session_on_the_server(flow):
    env = flow.env
    browser = Browser()
    browser.full_login(env, flow.account)
    stolen = browser.session_token
    assert browser.get(SESSION_PATH).status_code == 200

    response = browser.post(LOGOUT_PATH)

    assert response.status_code == 204
    assert response.content == b""
    cleared = get_set_cookies(response)[SESSION_COOKIE_NAME]
    assert cleared.attributes["max-age"] == "0"
    assert cookie_problems(cleared, True) == []
    assert SESSION_COOKIE_NAME not in browser.cookies
    assert_no_store(response)

    # Replaying the old cookie in another browser: the server refuses it
    replay = Browser()
    replay.cookies[SESSION_COOKIE_NAME] = stolen
    assert replay.get(SESSION_PATH).status_code == 401
    assert replay.get(CLIENTS_PATH, org=flow.org).status_code == 401
    assert replay.post(CLIENTS_PATH, {"first_name": "A", "last_name": "B"}, org=flow.org).status_code == 401
    assert env.count("clients") == 0


def test_logout_is_harmless_without_a_session_or_with_an_unknown_one(flow):
    browser = Browser()

    without = browser.post(LOGOUT_PATH)
    unknown = browser.post(
        LOGOUT_PATH, cookie_overrides={SESSION_COOKIE_NAME: OTHER_TOKEN}
    )
    garbage = browser.post(LOGOUT_PATH, cookie_overrides={SESSION_COOKIE_NAME: "abc"})

    for response in (without, unknown, garbage):
        assert response.status_code == 204
        # The cookie is removed in every case
        cleared = get_set_cookies(response)[SESSION_COOKIE_NAME]
        assert cleared.attributes["max-age"] == "0"


def test_logout_all_revokes_every_session_of_the_user(flow):
    env = flow.env
    first = Browser()
    second = Browser()
    first.full_login(env, flow.account)
    second.full_login(env, flow.account)
    assert first.get(SESSION_PATH).status_code == 200
    assert second.get(SESSION_PATH).status_code == 200

    response = first.post(LOGOUT_ALL_PATH)

    assert response.status_code == 204
    assert get_set_cookies(response)[SESSION_COOKIE_NAME].attributes["max-age"] == "0"
    assert first.get(SESSION_PATH).status_code == 401
    assert second.get(SESSION_PATH).status_code == 401
    assert second.get(CLIENTS_PATH, org=flow.org).status_code == 401
    # A new login works: the account is not locked
    third = Browser()
    third.full_login(env, flow.account)
    assert third.get(SESSION_PATH).status_code == 200


def test_logout_all_does_not_touch_the_sessions_of_other_users(flow):
    env = flow.env
    other = seed_account(env, "other.sec23@example.com", ((flow.org, "worker"),))
    mine = Browser()
    theirs = Browser()
    mine.full_login(env, flow.account)
    theirs.full_login(env, other)

    assert mine.post(LOGOUT_ALL_PATH).status_code == 204

    assert mine.get(SESSION_PATH).status_code == 401
    assert theirs.get(SESSION_PATH).status_code == 200


def test_session_revoked_on_the_server_is_refused(flow):
    env = flow.env
    browser = Browser()
    browser.full_login(env, flow.account)
    assert session_service.revoke_session(browser.session_token, env.connect_as_auth, WIDE_POLICY)

    session = browser.get(SESSION_PATH)
    clients = browser.get(CLIENTS_PATH, org=flow.org)

    assert session.status_code == 401
    assert session.json() == AUTHENTICATION_REQUIRED
    assert clients.status_code == 401


def test_expired_session_is_refused(flow):
    env = flow.env
    browser = Browser()
    browser.full_login(env, flow.account)
    assert browser.get(SESSION_PATH).status_code == 200

    env.clock.advance(WIDE_POLICY.absolute_lifetime + timedelta(seconds=1))

    session = browser.get(SESSION_PATH)
    clients = browser.get(CLIENTS_PATH, org=flow.org)
    assert session.status_code == 401
    assert clients.status_code == 401


def test_session_of_a_deactivated_account_is_refused(flow):
    env = flow.env
    browser = Browser()
    browser.full_login(env, flow.account)
    env.cursor.execute("UPDATE users SET is_active = false, lifecycle_state = 'deactivated' WHERE id = %s", (flow.account.user_id,))

    assert browser.get(SESSION_PATH).status_code == 401
    assert browser.get(CLIENTS_PATH, org=flow.org).status_code == 401


def test_session_with_a_new_generation_is_refused(flow):
    env = flow.env
    browser = Browser()
    browser.full_login(env, flow.account)
    current = ledger_max(env.cursor, flow.account.user_id)
    advance_auth_generation(env.cursor, flow.account.user_id, current)

    assert browser.get(SESSION_PATH).status_code == 401


# F. THE TOKEN TRAVELS ONLY IN THE COOKIE


def test_session_token_is_not_accepted_in_the_url_the_body_or_a_header(flow):
    env = flow.env
    owner = Browser()
    owner.full_login(env, flow.account)
    token = owner.session_token
    attacker = Browser()

    attempts = []
    for name in ("session", "token", "access_token", "sid", SESSION_COOKIE_NAME):
        attempts.append(attacker.get(CLIENTS_PATH, org=flow.org, query={name: token}))
        attempts.append(attacker.get(SESSION_PATH, query={name: token}))
    for header in ("authorization", "x-session-token", "x-auth-token", "x-access-token"):
        attempts.append(
            attacker.get(CLIENTS_PATH, org=flow.org, headers={header: "Bearer " + token})
        )
        attempts.append(attacker.get(SESSION_PATH, headers={header: token}))
    attempts.append(
        attacker.post(
            CLIENTS_PATH,
            {"first_name": "A", "last_name": "B", "session": token},
            org=flow.org,
        )
    )
    attempts.append(attacker.post(SESSION_PATH, {"session": token}))
    attempts.append(
        attacker.post(
            LOGOUT_ALL_PATH, headers={"authorization": "Bearer " + token}
        )
    )

    for response in attempts:
        assert response.status_code in (401, 405)
    assert env.count("clients") == 0
    # The real cookie still works, so the token itself was good
    assert owner.get(SESSION_PATH).status_code == 200


def test_cookie_without_the_host_prefix_is_not_a_session(flow):
    env = flow.env
    owner = Browser()
    owner.full_login(env, flow.account)
    token = owner.session_token
    attacker = Browser()

    plain = attacker.get(SESSION_PATH, cookie_overrides={"carelog_session": token})
    other = attacker.get(SESSION_PATH, cookie_overrides={"session": token})
    secure = attacker.get(SESSION_PATH, cookie_overrides={"__Secure-carelog_session": token})

    assert plain.status_code == 401
    assert other.status_code == 401
    assert secure.status_code == 401


# G. CLIENT SUPPLIED IDENTITY IS IGNORED


def test_identity_headers_query_and_body_fields_are_ignored(flow):
    env = flow.env
    org = flow.org
    worker = seed_account(
        env, "worker.sec23@example.com", ((org, "worker"),), global_role="admin"
    )
    browser = Browser()
    browser.full_login(env, worker)
    spoof_headers = {
        "x-user-id": str(flow.account.user_id),
        "x-user-role": "admin",
        "x-role": "admin",
        "x-organization-role": "admin",
        "x-forwarded-user": str(flow.account.user_id),
        "x-authenticated-user": str(flow.account.user_id),
        "remote-user": str(flow.account.user_id),
    }
    spoof_query = {"user_id": flow.account.user_id, "role": "admin", "is_admin": "true"}

    # The membership of the worker decides, not the global role of the account
    # and not a header: listing the users needs an admin of the organization
    plain_list = browser.get(USERS_PATH, org=org)
    spoofed_list = browser.get(USERS_PATH, org=org, headers=spoof_headers, query=spoof_query)
    assert plain_list.status_code == 403
    assert spoofed_list.status_code == 403
    assert spoofed_list.json() == plain_list.json() == FORBIDDEN

    # A worker reads only their own account: the id of the admin in a header
    # does not change whose account it is
    other_path = USERS_PATH + "/" + str(flow.account.user_id)
    plain_other = browser.get(other_path, org=org)
    spoofed_other = browser.get(other_path, org=org, headers=spoof_headers)
    assert plain_other.status_code == 404
    assert spoofed_other.status_code == 404
    assert spoofed_other.json() == plain_other.json()

    # Fields of the body that name an actor are not accepted
    body = {"first_name": "A", "last_name": "B", "created_by_user_id": flow.account.user_id}
    created = browser.post(CLIENTS_PATH, body, org=org, headers=spoof_headers)
    assert created.status_code == 422
    expense = browser.post(
        "/api/v1/expenses",
        {
            "expense_date": "2025-03-10",
            "amount": "5.00",
            "category": "customer",
            "user_id": flow.account.user_id,
        },
        org=org,
    )
    assert expense.status_code == 422
    assert env.count("clients") == 0
    assert env.count("expenses") == 0


def test_identity_headers_without_a_session_give_nothing(flow):
    browser = Browser()
    headers = {
        "x-user-id": str(flow.account.user_id),
        "x-user-role": "admin",
        "x-organization-id": str(flow.org),
    }

    response = browser.get(USERS_PATH, headers=headers)

    assert response.status_code == 401
    assert response.json() == AUTHENTICATION_REQUIRED


def test_development_user_variables_have_no_effect(flow, monkeypatch):
    monkeypatch.setenv("CARELOG_DEV_USER_ID", str(flow.account.user_id))
    monkeypatch.setenv("CARELOG_DEV_ORGANIZATION_ID", str(flow.org))
    anonymous = Browser()
    password_only = Browser()
    assert password_only.login(flow.account.email, flow.account.password).status_code == 200

    for browser in (anonymous, password_only):
        read = browser.get(CLIENTS_PATH, org=flow.org)
        write = browser.post(CLIENTS_PATH, {"first_name": "A", "last_name": "B"}, org=flow.org)
        users = browser.get(USERS_PATH, org=flow.org)
        session = browser.get(SESSION_PATH)
        for response in (read, write, users, session):
            assert response.status_code == 401
            assert response.json() == AUTHENTICATION_REQUIRED
    assert flow.env.count("clients") == 0


# H. CSRF AND ORIGIN OF THE AUTHENTICATION ENDPOINTS

# name, the keywords of Browser.send that break one part of the protection
CSRF_ATTACKS = (
    ("no_csrf_header", {"csrf": False}),
    ("no_csrf_cookie", {"drop_cookies": (CSRF_COOKIE_NAME,)}),
    ("csrf_header_does_not_match", {"csrf_header_value": OTHER_TOKEN}),
    ("csrf_header_malformed", {"csrf_header_value": "short"}),
    ("csrf_header_empty", {"csrf_header_value": ""}),
    ("no_origin", {"origin": False}),
    ("foreign_origin", {"origin": "https://evil.example"}),
    ("null_origin", {"origin": "null"}),
    ("origin_with_other_scheme", {"origin": "http://app.carelog.example"}),
    ("origin_with_other_case", {"origin": "https://APP.carelog.example"}),
    ("origin_with_trailing_slash", {"origin": "https://app.carelog.example/"}),
    ("origin_with_suffix", {"origin": "https://app.carelog.example.evil.example"}),
    ("origin_with_port", {"origin": "https://app.carelog.example:8443"}),
    ("no_csrf_and_foreign_origin", {"csrf": False, "origin": "https://evil.example"}),
)


@pytest.mark.parametrize("name,keywords", CSRF_ATTACKS)
def test_login_attack_is_refused_without_any_state_change(flow, name, keywords):
    env = flow.env
    browser = Browser()
    browser.fetch_csrf()

    response = browser.login(flow.account.email, flow.account.password, **keywords)

    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert_no_cookies_set(response)
    assert env.count("mfa_challenges") == 0
    assert env.count("sessions") == 0


@pytest.mark.parametrize("name,keywords", CSRF_ATTACKS)
def test_mfa_attack_is_refused_and_consumes_nothing(flow, name, keywords):
    env = flow.env
    browser = Browser()
    code = start_login(browser, env, flow.account)

    response = browser.verify(code, **keywords)

    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert_no_cookies_set(response)
    assert env.count("sessions", flow.account.user_id) == 0
    # The challenge and the code were not used up by the attack
    assert browser.verify(code).status_code == 200
    assert env.count("sessions", flow.account.user_id) == 1


@pytest.mark.parametrize("name,keywords", CSRF_ATTACKS)
def test_logout_attack_is_refused_and_the_session_stays(flow, name, keywords):
    env = flow.env
    browser = Browser()
    browser.full_login(env, flow.account)

    response = browser.post(LOGOUT_PATH, **keywords)

    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert_no_cookies_set(response)
    assert browser.get(SESSION_PATH).status_code == 200


@pytest.mark.parametrize("name,keywords", CSRF_ATTACKS)
def test_logout_all_attack_is_refused_and_the_sessions_stay(flow, name, keywords):
    env = flow.env
    browser = Browser()
    browser.full_login(env, flow.account)

    response = browser.post(LOGOUT_ALL_PATH, **keywords)

    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert browser.get(SESSION_PATH).status_code == 200


def test_login_refusal_of_a_bad_csrf_does_not_count_a_password_attempt(flow):
    # The CSRF check comes first: no password work is done for a forged request
    browser = Browser()
    browser.fetch_csrf()

    response = browser.login(flow.account.email, WRONG_PASSWORD, csrf=False)

    assert response.status_code == 403
    assert flow.env.count("rate_limit_counters") == 0


def test_safe_requests_need_neither_origin_nor_csrf(flow):
    env = flow.env
    browser = Browser()
    browser.full_login(env, flow.account)

    session = browser.get(SESSION_PATH, csrf=False, origin=False)
    clients = browser.get(CLIENTS_PATH, org=flow.org, csrf=False, origin=False)

    assert session.status_code == 200
    assert clients.status_code == 200
