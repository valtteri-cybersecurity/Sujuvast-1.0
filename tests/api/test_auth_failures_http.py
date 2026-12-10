"""Failures and attacks on the authentication endpoints over HTTP (SEC-V1-03).

The application runs with a REAL security runtime on real PostgreSQL (see
auth_http_support.py). Failures are injected only where the real thing cannot
fail on demand: a store that raises, a connection factory that refuses, a key
provider that cannot open a key. Everything else (the Postgres rate limit
store, the roles, Argon2id, TOTP, the sessions) is real.

What is shown:

- every failure of the rate limiter, the database or the key service gives one
  generic 503, never a success, never a refusal of the credentials, and the
  work is not done anyway (no challenge, no session, no cookie)
- a lease that ended during the password check is not used
- rate limits: 429 with Retry-After, the same for known and unknown accounts,
  no password work for a refused attempt, per account, per source, MFA and
  login counted apart, a new challenge does not give a new budget
- forwarding headers are ignored unless the peer is a trusted proxy
- deterministic concurrency: capacity, one challenge or one code gives one
  session, the limit holds under parallel attempts
- the event loop is not blocked by a login
- logs hold no password, token, code, address or error text of a failure

Concurrency is ordered by events and barriers, never by sleeping.
"""

import dataclasses
import ipaddress
import logging
import threading
from datetime import timedelta

import pytest

from carelog.api.main import app
from carelog.api.security_runtime import RUNTIME_ATTRIBUTE
from carelog.api.session_transport import CSRF_COOKIE_NAME
from carelog.api.session_transport import MFA_COOKIE_NAME
from carelog.api.session_transport import SESSION_COOKIE_NAME
from carelog.security import rate_limit_policy as policy
from carelog.security.errors import KeyUnavailableError
from carelog.security.mfa_policy import DEVELOPMENT_MFA_VERIFY_POLICY
from carelog.security.postgres_rate_limit_store import PostgresRateLimitStore
from carelog.security.rate_limiter import StoreCommitUnknownError
from carelog.security.rate_limiter import StoreConflictError
from carelog.security.rate_limiter import StoreUnavailableError
from tests.api.auth_http_support import ORIGIN
from tests.api.auth_http_support import PASSWORD
from tests.api.auth_http_support import SESSION_PATH
from tests.api.auth_http_support import WRONG_PASSWORD
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import assert_generic_unavailable
from tests.api.auth_http_support import error_signature
from tests.api.auth_http_support import get_set_cookies
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import make_organization
from tests.api.auth_http_support import refuse_connection
from tests.api.auth_http_support import relaxed_policy
from tests.api.auth_http_support import runtime_roles
from tests.api.auth_http_support import seed_account
from tests.api.auth_http_support import without_runtime
from tests.test_mfa_flow import OTHER_SEED_KEY_BYTES
from tests.test_mfa_flow import Counting
from tests.test_mfa_flow import code_at
from tests.test_mfa_flow import make_provider

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, http_env, runtime_roles, without_runtime)

CLIENTS_PATH = "/api/v1/clients"
LOGIN_PATH = "/api/v1/auth/login"
LOGOUT_PATH = "/api/v1/auth/logout"
LOGOUT_ALL_PATH = "/api/v1/auth/logout-all"

AUTHENTICATION_FAILED = {"detail": "Authentication failed"}
TOO_MANY_REQUESTS = {"detail": "Too many requests"}

# The longest time that a test waits for another thread
WAIT_SECONDS = 30
# The time that the event loop gets to answer while a login is blocked
LOOP_WAIT_SECONDS = 10

SECRET_MARKER = "synthetic-secret-marker-7391"

LOGIN_BASE = policy.DEVELOPMENT_PASSWORD_LOGIN_POLICY
MFA_BASE = DEVELOPMENT_MFA_VERIFY_POLICY


# HELPERS


class Scene:
    # One organization with an admin account that can log in with a TOTP code
    def __init__(self, env, org, account):
        self.env = env
        self.org = org
        self.account = account


@pytest.fixture
def scene(http_env):
    env = http_env
    org = make_organization(env, "Failure organization")
    account = seed_account(
        env, "failure.admin.sec23@example.com", memberships=((org, "admin"),)
    )
    return Scene(env, org, account)


def start_login(browser, env, account):
    # The password step on a new TOTP time step. Returns a valid code.
    env.clock.advance(timedelta(seconds=30))
    response = browser.login(account.email, account.password)
    assert response.status_code == 200
    return code_at(account.seed, env.clock)


def wrong_code_for(code):
    return str((int(code) + 1) % 1000000).zfill(6)


def tight_policy(base, dimension, burst, standard_slots=8):
    # The rules of the policy with limits that no test reaches, except for the
    # short window of one dimension, which allows only "burst" attempts.
    relaxed = relaxed_policy(base, standard_slots)
    rules = []
    for rule in relaxed.rules:
        if rule.dimension != dimension:
            rules.append(rule)
        elif rule.window_seconds <= policy.MAX_BURST_WINDOW_SECONDS:
            rules.append(policy.LimitRule(dimension, rule.window_seconds, burst))
        else:
            rules.append(rule)
    return dataclasses.replace(relaxed, rules=tuple(rules))


def use_login_limiter(env, store=None, login_policy=None):
    if login_policy is None:
        login_policy = relaxed_policy(LOGIN_BASE)
    return env.use_limits(login_policy=login_policy, login_store=store)


def use_mfa_limiter(env, store=None, mfa_policy=None):
    if mfa_policy is None:
        mfa_policy = relaxed_policy(MFA_BASE)
    return env.use_limits(mfa_policy=mfa_policy, mfa_store=store)


def assert_rate_limited(response):
    assert response.status_code == 429
    assert response.json() == TOO_MANY_REQUESTS
    assert len(response.headers.get_list("set-cookie")) == 0
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["retry-after"].isdigit()
    seconds = int(response.headers["retry-after"])
    assert 1 <= seconds <= 3600
    return seconds


def assert_no_work_done(env, account):
    assert env.count("sessions", account.user_id) == 0
    assert env.count("mfa_challenges", account.user_id) == 0


class FailingStore:
    # A rate limit store that always fails
    def __init__(self, error):
        self.error = error
        self.reserve_calls = 0

    def reserve(self, request):
        self.reserve_calls += 1
        raise self.error

    def release(self, pool, lease_id):
        return None


class WrongAnswerStore:
    # A store that answers with something that is not a decision
    def __init__(self):
        self.reserve_calls = 0

    def reserve(self, request):
        self.reserve_calls += 1
        return "allowed"

    def release(self, pool, lease_id):
        return None


class BrokenProvider:
    # A key provider whose keys cannot be used
    def __init__(self, error):
        self.error = error

    def create_data_key(self, *, context):
        raise self.error

    def unwrap_data_key(self, wrapped, *, context):
        raise self.error


class BlockingConnect:
    # Wraps a connection factory. The first call tells the test that it has
    # arrived and then waits until the test lets it go.
    def __init__(self, connect):
        self.connect = connect
        self.entered = threading.Event()
        self.release = threading.Event()
        self.lock = threading.Lock()
        self.calls = 0

    def __call__(self):
        with self.lock:
            self.calls += 1
            first = self.calls == 1
        if first:
            self.entered.set()
            if not self.release.wait(WAIT_SECONDS):
                raise RuntimeError("the test did not release the connection")
        return self.connect()


class AdvancingConnect:
    # Wraps a connection factory. Every call moves a clock on first.
    def __init__(self, connect, clock, delta):
        self.connect = connect
        self.clock = clock
        self.delta = delta

    def __call__(self):
        self.clock.advance(self.delta)
        return self.connect()


class Worker:
    # Runs one action in a thread and keeps its result or its error
    def __init__(self, action):
        self.action = action
        self.result = None
        self.error = None
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def start(self):
        self.thread.start()

    def run(self):
        try:
            self.result = self.action()
        except BaseException as error:
            self.error = error
        finally:
            self.done.set()

    def finish(self):
        self.thread.join(WAIT_SECONDS)
        assert not self.thread.is_alive()
        assert self.error is None
        return self.result


def run_in_parallel(actions):
    # Starts every action at the same moment (a barrier) and returns the results
    barrier = threading.Barrier(len(actions))
    workers = []

    for action in actions:
        workers.append(Worker(BarrierAction(action, barrier)))
    for worker in workers:
        worker.start()

    results = []
    for worker in workers:
        results.append(worker.finish())
    return results


class BarrierAction:
    def __init__(self, action, barrier):
        self.action = action
        self.barrier = barrier

    def __call__(self):
        self.barrier.wait(WAIT_SECONDS)
        return self.action()


class VerifyAction:
    def __init__(self, browser, code):
        self.browser = browser
        self.code = code

    def __call__(self):
        return self.browser.verify(self.code)


class LoginAction:
    def __init__(self, browser, email, password):
        self.browser = browser
        self.email = email
        self.password = password

    def __call__(self):
        return self.browser.login(self.email, self.password)


def status_codes(responses):
    codes = []
    for response in responses:
        codes.append(response.status_code)
    return codes


# A. THE RATE LIMITER FAILS


STORE_FAILURES = (
    ("unavailable", StoreUnavailableError(SECRET_MARKER)),
    ("conflict", StoreConflictError(SECRET_MARKER)),
    ("commit_unknown", StoreCommitUnknownError(SECRET_MARKER)),
    ("unexpected", RuntimeError(SECRET_MARKER)),
)


@pytest.mark.parametrize("name,error", STORE_FAILURES)
def test_login_fails_closed_when_the_rate_limiter_fails(scene, name, error):
    env = scene.env
    store = FailingStore(error)
    use_login_limiter(env, store)
    browser = Browser()

    # The credentials are correct: a failure must not become a success
    response = browser.login(scene.account.email, scene.account.password)

    assert_generic_unavailable(
        response, secrets=(SECRET_MARKER, PASSWORD, scene.account.email)
    )
    assert store.reserve_calls >= 1
    assert_no_work_done(env, scene.account)
    assert browser.mfa_token is None

    # Nothing was used up: with a working limiter the same login succeeds
    use_login_limiter(env)
    assert browser.login(scene.account.email, scene.account.password).status_code == 200


def test_login_fails_closed_when_the_limiter_answers_with_nonsense(scene):
    env = scene.env
    store = WrongAnswerStore()
    use_login_limiter(env, store)
    browser = Browser()

    response = browser.login(scene.account.email, scene.account.password)

    assert_generic_unavailable(response)
    assert store.reserve_calls >= 1
    assert_no_work_done(env, scene.account)


def test_login_fails_closed_when_the_postgres_store_cannot_connect(scene):
    env = scene.env
    store = PostgresRateLimitStore(refuse_connection)
    use_login_limiter(env, store)
    browser = Browser()

    response = browser.login(scene.account.email, scene.account.password)

    assert_generic_unavailable(response, secrets=("synthetic offline runtime",))
    assert_no_work_done(env, scene.account)


@pytest.mark.parametrize("name,error", STORE_FAILURES)
def test_mfa_fails_closed_when_the_rate_limiter_fails(scene, name, error):
    env = scene.env
    browser = Browser()
    code = start_login(browser, env, scene.account)
    store = FailingStore(error)
    use_mfa_limiter(env, store)

    # The code is correct: a failure must not become a session
    response = browser.verify(code)

    assert_generic_unavailable(response, secrets=(SECRET_MARKER, code))
    assert store.reserve_calls >= 1
    assert env.count("sessions", scene.account.user_id) == 0
    # The challenge cookie is kept, and nothing was consumed
    assert browser.mfa_token is not None
    use_mfa_limiter(env)
    assert browser.verify(code).status_code == 200
    assert env.count("sessions", scene.account.user_id) == 1


def test_mfa_fails_closed_when_the_postgres_store_cannot_connect(scene):
    env = scene.env
    browser = Browser()
    code = start_login(browser, env, scene.account)
    use_mfa_limiter(env, PostgresRateLimitStore(refuse_connection))

    response = browser.verify(code)

    assert_generic_unavailable(response)
    assert env.count("sessions", scene.account.user_id) == 0


def test_a_lease_that_ended_during_the_check_is_not_used(scene):
    env = scene.env
    runtime = use_login_limiter(env)
    lease = LOGIN_BASE.lease_seconds
    # The limiter clock jumps over the lease while the password is checked
    late = AdvancingConnect(
        runtime.directory_connect, env.limiter_clock, timedelta(seconds=lease + 1)
    )
    env.reconfigure(directory_connect=late)
    browser = Browser()

    response = browser.login(scene.account.email, scene.account.password)

    # The password was right, but the capacity may have been given away
    assert_generic_unavailable(response, secrets=(PASSWORD,))
    assert_no_work_done(env, scene.account)


# B. THE DATABASE FAILS


@pytest.mark.parametrize("name", ["directory_connect", "auth_connect"])
def test_login_is_a_503_and_not_a_refusal_when_the_database_fails(scene, name):
    env = scene.env
    original = getattr(env.runtime, name)
    env.reconfigure(**{name: refuse_connection})
    browser = Browser()

    response = browser.login(scene.account.email, scene.account.password)

    assert_generic_unavailable(response, secrets=("synthetic offline runtime", PASSWORD))
    assert browser.mfa_token is None
    env.reconfigure(**{name: original})
    assert browser.login(scene.account.email, scene.account.password).status_code == 200


@pytest.mark.parametrize("name", ["auth_connect", "mfa_connect"])
def test_mfa_is_a_503_and_not_a_refusal_when_the_database_fails(scene, name):
    env = scene.env
    browser = Browser()
    code = start_login(browser, env, scene.account)
    original = getattr(env.runtime, name)
    env.reconfigure(**{name: refuse_connection})

    response = browser.verify(code)

    assert_generic_unavailable(response, secrets=("synthetic offline runtime", code))
    assert env.count("sessions", scene.account.user_id) == 0
    # The challenge survives a temporary failure
    env.reconfigure(**{name: original})
    assert browser.verify(code).status_code == 200


def test_session_and_business_routes_are_a_503_when_the_database_fails(scene):
    env = scene.env
    browser = Browser()
    browser.full_login(env, scene.account)
    assert browser.get(SESSION_PATH).status_code == 200
    runtime = env.runtime
    env.reconfigure(
        directory_connect=refuse_connection,
        auth_connect=refuse_connection,
        state_connect=refuse_connection,
        mfa_connect=refuse_connection,
    )

    session = browser.get(SESSION_PATH)
    clients = browser.get(CLIENTS_PATH, org=scene.org)

    # Never a success, and not a refusal that would log the user out
    assert_generic_unavailable(session)
    assert_generic_unavailable(clients)
    env.reconfigure(
        directory_connect=runtime.directory_connect,
        auth_connect=runtime.auth_connect,
        state_connect=runtime.state_connect,
        mfa_connect=runtime.mfa_connect,
    )
    assert browser.get(SESSION_PATH).status_code == 200


def test_a_failing_service_connection_is_a_503(scene):
    env = scene.env
    browser = Browser()
    browser.full_login(env, scene.account)
    env.monkeypatch.setattr(
        "carelog.services.clients.get_postgres_connection", refuse_connection
    )

    response = browser.get(CLIENTS_PATH, org=scene.org)

    assert_generic_unavailable(response, secrets=("synthetic offline runtime",))


def test_logout_never_claims_success_when_the_revocation_fails(scene):
    env = scene.env
    browser = Browser()
    browser.full_login(env, scene.account)
    token = browser.session_token
    original = env.runtime.auth_connect
    env.reconfigure(auth_connect=refuse_connection)

    response = browser.post(LOGOUT_PATH)

    assert response.status_code == 503
    assert response.json() == {"detail": "Service unavailable"}
    # SEC-V1-04D-R4B (H1): the cookie is KEPT. The server side session is
    # still alive (nothing was written), and the HttpOnly cookie is the only
    # handle of the client to repeat the logout. Before R4B the cookie was
    # removed here, and the live session was out of the reach of its owner.
    assert get_set_cookies(response) == {}
    assert SESSION_COOKIE_NAME in browser.cookies
    env.reconfigure(auth_connect=original)
    kept = Browser()
    kept.cookies[SESSION_COOKIE_NAME] = token
    assert kept.get(SESSION_PATH).status_code == 200
    # The same request, repeated with the kept cookie, now ends the session
    repeated = browser.post(LOGOUT_PATH)
    assert repeated.status_code == 204
    assert get_set_cookies(repeated)[SESSION_COOKIE_NAME].attributes["max-age"] == "0"
    assert kept.get(SESSION_PATH).status_code == 401


def test_logout_all_does_not_claim_success_when_the_state_role_fails(scene):
    env = scene.env
    browser = Browser()
    browser.full_login(env, scene.account)
    original = env.runtime.state_connect
    env.reconfigure(state_connect=refuse_connection)

    response = browser.post(LOGOUT_ALL_PATH)

    assert response.status_code == 503
    env.reconfigure(state_connect=original)
    # Nothing was revoked
    assert browser.get(SESSION_PATH).status_code == 200


# C. THE KEY SERVICE FAILS


def test_mfa_is_a_503_when_the_key_cannot_open_the_seed(scene):
    env = scene.env
    browser = Browser()
    code = start_login(browser, env, scene.account)
    original = env.runtime.key_provider
    # A key that is not the one that sealed the seed
    env.reconfigure(key_provider=make_provider(OTHER_SEED_KEY_BYTES))

    response = browser.verify(code)

    assert_generic_unavailable(response, secrets=(code,))
    assert env.count("sessions", scene.account.user_id) == 0
    # No fallback: with the right key the same challenge works
    env.reconfigure(key_provider=original)
    assert browser.verify(code).status_code == 200


def test_mfa_is_a_503_when_the_key_service_is_unavailable(scene):
    env = scene.env
    browser = Browser()
    code = start_login(browser, env, scene.account)
    env.reconfigure(key_provider=BrokenProvider(KeyUnavailableError(SECRET_MARKER)))

    response = browser.verify(code)

    assert_generic_unavailable(response, secrets=(SECRET_MARKER, code))
    assert env.count("sessions", scene.account.user_id) == 0


def test_mfa_never_succeeds_when_the_key_provider_fails_unexpectedly(scene):
    env = scene.env
    browser = Browser()
    code = start_login(browser, env, scene.account)
    env.reconfigure(key_provider=BrokenProvider(RuntimeError(SECRET_MARKER)))

    response = browser.verify(code)

    # An unexpected error may be a 500 instead of a 503, but it is never a
    # success, never a session and never a detail of the failure
    assert response.status_code in (500, 503)
    assert SECRET_MARKER not in response.text
    assert SECRET_MARKER not in str(response.headers)
    assert len(response.headers.get_list("set-cookie")) == 0
    assert env.count("sessions", scene.account.user_id) == 0


# D. THE RUNTIME IS MISSING


def test_every_authentication_route_fails_closed_without_a_runtime(
    without_runtime, monkeypatch
):
    # The fixture removes the runtime and puts the previous state back
    assert getattr(app.state, RUNTIME_ATTRIBUTE, None) is None
    # The origin is allowed by the setting, so only the missing runtime stops
    monkeypatch.setenv("CARELOG_ALLOWED_ORIGINS", ORIGIN)
    browser = Browser()
    browser.fetch_csrf()
    browser.cookies[SESSION_COOKIE_NAME] = "A" * 43
    browser.cookies[MFA_COOKIE_NAME] = "A" * 43

    login = browser.login("nobody.sec23@example.com", PASSWORD)
    mfa = browser.verify("123456")
    session = browser.get(SESSION_PATH)
    clients = browser.get(CLIENTS_PATH, org=1)
    logout_all = browser.post(LOGOUT_ALL_PATH)

    for response in (login, mfa, session, clients, logout_all):
        assert_generic_unavailable(response)


# E. RATE LIMITS


def test_login_is_limited_with_a_retry_after_and_without_password_work(scene):
    env = scene.env
    other = seed_account(
        env, "other.failure.sec23@example.com", memberships=((scene.org, "worker"),)
    )
    use_login_limiter(
        env,
        login_policy=tight_policy(LOGIN_BASE, policy.DIMENSION_SOURCE, 2),
    )
    directory = Counting(env.runtime.directory_connect)
    env.reconfigure(directory_connect=directory)
    browser = Browser()

    first = browser.login("unknown.one.sec23@example.com", WRONG_PASSWORD)
    second = browser.login("unknown.two.sec23@example.com", WRONG_PASSWORD)
    assert first.status_code == 401
    assert second.status_code == 401
    lookups = directory.count

    # The next attempts are refused. The password of the real account is right,
    # but it is not even looked at.
    known = browser.login(scene.account.email, scene.account.password)
    unknown = browser.login("unknown.three.sec23@example.com", WRONG_PASSWORD)

    seconds = assert_rate_limited(known)
    assert_rate_limited(unknown)
    assert 1 <= seconds <= 60
    # Known and unknown accounts cannot be told apart
    assert error_signature(known) == error_signature(unknown)
    assert directory.count == lookups
    assert_no_work_done(env, scene.account)
    assert browser.mfa_token is None

    # The time left becomes shorter when time passes
    env.limiter_clock.advance(timedelta(seconds=20))
    later = assert_rate_limited(browser.login(other.email, other.password))
    assert later < seconds

    # In the next window the attempt is allowed again
    env.limiter_clock.advance(timedelta(seconds=41))
    allowed = browser.login(scene.account.email, scene.account.password)
    assert allowed.status_code == 200
    assert allowed.json() == {"status": "mfa_required"}


def test_the_limit_of_an_account_holds_for_every_spelling_of_the_address(scene):
    env = scene.env
    other = seed_account(
        env, "other.failure.sec23@example.com", memberships=((scene.org, "worker"),)
    )
    use_login_limiter(
        env,
        login_policy=tight_policy(LOGIN_BASE, policy.DIMENSION_ACCOUNT, 3),
    )
    browser = Browser()

    for number in range(3):
        response = browser.login(scene.account.email, WRONG_PASSWORD)
        assert response.status_code == 401

    same = browser.login(scene.account.email, scene.account.password)
    upper = browser.login(scene.account.email.upper(), scene.account.password)
    mixed = browser.login("  " + scene.account.email.capitalize(), scene.account.password)

    assert_rate_limited(same)
    assert_rate_limited(upper)
    # A padded address is not an address, and it is refused without work
    assert mixed.status_code in (401, 422, 429)
    assert_no_work_done(env, scene.account)
    # Another account is not affected, also from the same source
    assert browser.login(other.email, other.password).status_code == 200


def test_the_mfa_limit_is_separate_from_the_login_limit(scene):
    env = scene.env
    use_mfa_limiter(
        env,
        mfa_policy=tight_policy(MFA_BASE, policy.DIMENSION_ACCOUNT, 3),
    )
    browser = Browser()
    code = start_login(browser, env, scene.account)
    wrong = wrong_code_for(code)

    for number in range(3):
        refused = browser.verify(wrong)
        assert refused.status_code == 401
        assert refused.json() == AUTHENTICATION_FAILED

    # The code is right now, but the budget of the second factor is used up
    limited = browser.verify(code)
    assert_rate_limited(limited)
    assert env.count("sessions", scene.account.user_id) == 0

    # The password step has its own budget and still works
    other = Browser()
    assert other.login(scene.account.email, scene.account.password).status_code == 200


def test_the_login_limit_does_not_use_up_the_second_factor(scene):
    env = scene.env
    use_login_limiter(
        env,
        login_policy=tight_policy(LOGIN_BASE, policy.DIMENSION_ACCOUNT, 3),
    )
    browser = Browser()
    code = start_login(browser, env, scene.account)
    other = Browser()
    assert other.login(scene.account.email, WRONG_PASSWORD).status_code == 401
    assert other.login(scene.account.email, WRONG_PASSWORD).status_code == 401
    assert_rate_limited(other.login(scene.account.email, scene.account.password))

    # The challenge from before is still good, and its budget is untouched
    response = browser.verify(code)

    assert response.status_code == 200
    assert env.count("sessions", scene.account.user_id) == 1


def test_a_new_challenge_does_not_give_a_new_second_factor_budget(scene):
    env = scene.env
    use_mfa_limiter(
        env,
        mfa_policy=tight_policy(MFA_BASE, policy.DIMENSION_ACCOUNT, 3),
    )
    code = ""
    attempts = []
    for number in range(3):
        browser = Browser()
        code = start_login(browser, env, scene.account)
        attempts.append(browser.verify(wrong_code_for(code)))
    fresh = Browser()
    code = start_login(fresh, env, scene.account)

    response = fresh.verify(code)

    assert status_codes(attempts) == [401, 401, 401]
    assert_rate_limited(response)
    assert env.count("sessions", scene.account.user_id) == 0


# F. FORWARDING HEADERS AND THE SOURCE


def run_probes(browser, label, header_values, extra_headers=None):
    # One login per entry, each with another unknown account, so only the
    # source can be the reason for a refusal
    statuses = []
    number = 0
    for value in header_values:
        headers = {}
        if extra_headers is not None:
            headers.update(extra_headers)
        if value is not None:
            headers["x-forwarded-for"] = value
        email = "probe." + label + "." + str(number) + ".sec23@example.com"
        response = browser.login(email, PASSWORD, headers=headers)
        statuses.append(response.status_code)
        number += 1
    return statuses


def use_source_limit(env, burst, proxy_networks=()):
    use_login_limiter(
        env,
        login_policy=tight_policy(LOGIN_BASE, policy.DIMENSION_SOURCE, burst),
    )
    env.reconfigure(trusted_proxy_networks=proxy_networks)


PROXY_NETWORKS = (ipaddress.ip_network("192.0.2.0/24"),)


def test_forwarding_headers_are_ignored_without_trusted_proxies(http_env):
    use_source_limit(http_env, 2)
    peer = Browser(("198.51.100.7", 40000))

    spoofed = run_probes(
        peer,
        "spoof",
        ("203.0.113.1", "203.0.113.2", "203.0.113.3"),
        extra_headers={"x-real-ip": "203.0.113.9", "forwarded": "for=203.0.113.8"},
    )
    other_peer = Browser(("198.51.100.8", 40000))
    separate = run_probes(other_peer, "other", (None,))

    # Three spoofed sources count as one: the address of the peer
    assert spoofed == [401, 401, 429]
    assert separate == [401]


def test_ipv6_peers_of_one_64_network_share_one_budget(http_env):
    use_source_limit(http_env, 2)
    first = Browser(("2001:db8:0:1::1", 40000))
    second = Browser(("2001:db8:0:1:ffff::2", 40000))
    other = Browser(("2001:db8:0:2::1", 40000))

    used = run_probes(first, "v6a", (None, None))
    shared = run_probes(second, "v6b", (None,))
    apart = run_probes(other, "v6c", (None,))

    # One customer can use a whole /64, so a single address is no way around
    assert used == [401, 401]
    assert shared == [429]
    assert apart == [401]


def test_the_forwarded_client_is_the_source_for_a_trusted_proxy(http_env):
    env = http_env
    use_source_limit(env, 2, PROXY_NETWORKS)
    proxy = Browser(("192.0.2.10", 40000))

    different = run_probes(
        proxy, "a", ("203.0.113.10", "203.0.113.11", "203.0.113.12")
    )
    same = run_probes(proxy, "b", ("203.0.113.20", "203.0.113.20", "203.0.113.20"))
    # Entries that the client added on the left are not trusted: the right-most
    # entry that is not a proxy is the client
    prepended = run_probes(
        proxy,
        "c",
        (
            "10.9.9.1, 203.0.113.30",
            "10.9.9.2, 203.0.113.30",
            "10.9.9.3, 203.0.113.30",
        ),
    )
    # A proxy in front of the proxy is skipped
    chained = run_probes(
        proxy,
        "d",
        (
            "203.0.113.40, 192.0.2.50",
            "203.0.113.40, 192.0.2.51",
            "203.0.113.40, 192.0.2.52",
        ),
    )

    assert different == [401, 401, 401]
    assert same == [401, 401, 429]
    assert prepended == [401, 401, 429]
    assert chained == [401, 401, 429]


def test_an_untrusted_peer_cannot_use_forwarding_when_proxies_exist(http_env):
    use_source_limit(http_env, 2, PROXY_NETWORKS)
    peer = Browser(("198.51.100.7", 40000))

    statuses = run_probes(peer, "x", ("203.0.113.1", "203.0.113.2", "203.0.113.3"))

    assert statuses == [401, 401, 429]


def test_a_bad_forwarding_header_gives_the_shared_unknown_source(http_env):
    env = http_env
    use_source_limit(env, 2, PROXY_NETWORKS)
    proxy = Browser(("192.0.2.10", 40000))

    statuses = run_probes(
        proxy,
        "bad",
        ("not-an-address", "999.1.1.1", "203.0.113.5, not-an-address"),
    )
    # A client that sends no usable address shares the unknown source, and so
    # does a peer that has no address at all
    nameless = Browser(("testclient", 40000))
    shared = run_probes(nameless, "nameless", (None,))

    assert statuses == [401, 401, 429]
    assert shared == [429]


def test_an_oversized_forwarding_header_gives_the_shared_unknown_source(http_env):
    env = http_env
    use_source_limit(env, 2, PROXY_NETWORKS)
    proxy = Browser(("192.0.2.10", 40000))
    long_header = "203.0.113.1, " * 400
    many_entries = ", ".join(["203.0.113.2"] * 40)

    statuses = run_probes(proxy, "long", (long_header, many_entries, long_header))

    assert statuses == [401, 401, 429]


# G. CONCURRENCY


def test_a_full_capacity_refuses_without_work_and_frees_the_slot(scene):
    env = scene.env
    other = seed_account(
        env, "other.failure.sec23@example.com", memberships=((scene.org, "worker"),)
    )
    # One slot for the Argon2id work of the whole runtime
    use_login_limiter(env, login_policy=relaxed_policy(LOGIN_BASE, 1))
    blocking = BlockingConnect(env.runtime.directory_connect)
    env.reconfigure(directory_connect=blocking)
    first = Browser()
    first.fetch_csrf()
    worker = Worker(LoginAction(first, scene.account.email, scene.account.password))

    worker.start()
    # The first login now holds the slot: it has reached the database
    assert blocking.entered.wait(WAIT_SECONDS)

    second = Browser()
    refused = second.login(other.email, other.password)

    assert_generic_unavailable(refused, secrets=(PASSWORD,))
    # The refused attempt did no work: it never reached the database
    assert blocking.calls == 1
    assert_no_work_done(env, other)

    blocking.release.set()
    response = worker.finish()
    assert response.status_code == 200
    # The slot is free again
    third = Browser()
    assert third.login(other.email, other.password).status_code == 200


def test_two_parallel_requests_with_one_challenge_give_one_session(scene):
    env = scene.env
    browser = Browser()
    code = start_login(browser, env, scene.account)
    first = browser.clone()
    second = browser.clone()

    responses = run_in_parallel([VerifyAction(first, code), VerifyAction(second, code)])

    assert sorted(status_codes(responses)) == [200, 401]
    assert env.count("sessions", scene.account.user_id) == 1


def test_two_parallel_requests_with_one_code_give_one_session(scene):
    env = scene.env
    env.clock.advance(timedelta(seconds=30))
    first = Browser()
    second = Browser()
    assert first.login(scene.account.email, scene.account.password).status_code == 200
    assert second.login(scene.account.email, scene.account.password).status_code == 200
    # Two challenges, one time step, one code
    code = code_at(scene.account.seed, env.clock)

    responses = run_in_parallel([VerifyAction(first, code), VerifyAction(second, code)])

    assert sorted(status_codes(responses)) == [200, 401]
    assert env.count("sessions", scene.account.user_id) == 1


def test_parallel_attempts_never_exceed_the_limit(scene):
    env = scene.env
    limit = 3
    use_login_limiter(
        env,
        login_policy=tight_policy(LOGIN_BASE, policy.DIMENSION_ACCOUNT, limit),
    )
    actions = []
    for number in range(6):
        browser = Browser()
        browser.fetch_csrf()
        actions.append(LoginAction(browser, scene.account.email, WRONG_PASSWORD))

    responses = run_in_parallel(actions)

    admitted = 0
    for response in responses:
        assert response.status_code in (401, 429, 503)
        if response.status_code == 401:
            admitted += 1
        if response.status_code == 429:
            assert_rate_limited(response)
    # The reservation is atomic: no more than the limit pass, whatever the order
    assert admitted <= limit
    assert_no_work_done(env, scene.account)
    if admitted == limit:
        refused = Browser().login(scene.account.email, scene.account.password)
        assert_rate_limited(refused)


# H. THE EVENT LOOP


def test_a_login_does_not_block_the_event_loop(scene):
    env = scene.env
    blocking = BlockingConnect(env.runtime.directory_connect)
    env.reconfigure(directory_connect=blocking)
    browser = Browser()

    # One portal and so one event loop for both threads
    with browser.client:
        browser.fetch_csrf()
        login_worker = Worker(
            LoginAction(browser, scene.account.email, scene.account.password)
        )
        login_worker.start()
        assert blocking.entered.wait(WAIT_SECONDS)

        health_worker = Worker(HealthAction(browser))
        health_worker.start()
        # The login is blocked inside the database call. If the endpoint ran
        # on the event loop, the loop would be blocked too and the health
        # check could not be answered.
        answered = health_worker.done.wait(LOOP_WAIT_SECONDS)
        still_blocked = not login_worker.done.is_set()

        blocking.release.set()
        health = health_worker.finish()
        login = login_worker.finish()

    assert answered
    assert still_blocked
    assert health.status_code == 200
    assert login.status_code == 200


class HealthAction:
    def __init__(self, browser):
        self.browser = browser

    def __call__(self):
        return self.browser.client.get("/health")


# I. LOGS


def collect_log_text(caplog, prefix):
    parts = []
    for record in caplog.records:
        if prefix is not None:
            if not record.name.startswith(prefix):
                continue
        parts.append(record.getMessage())
        parts.append(str(record.args))
        if record.exc_text is not None:
            parts.append(record.exc_text)
        if record.exc_info is not None:
            parts.append(repr(record.exc_info[1]))
    return "\n".join(parts)


def test_logs_hold_no_credential_token_code_address_or_failure_text(scene, caplog):
    caplog.set_level(logging.DEBUG)
    env = scene.env
    account = scene.account
    address = "192.0.2.77"
    limited_address = "192.0.2.78"
    stale_address = "192.0.2.79"
    browser = Browser((address, 51000))
    secrets = [
        PASSWORD,
        WRONG_PASSWORD,
        account.email,
        "failure.admin",
        address,
        limited_address,
        stale_address,
    ]

    # Refusals
    browser.login(account.email, WRONG_PASSWORD)
    browser.login("unknown.sec23@example.com", PASSWORD)
    browser.get(SESSION_PATH)
    browser.post(LOGOUT_ALL_PATH, csrf=False)

    # A full login with a wrong code first
    code = start_login(browser, env, account)
    wrong = wrong_code_for(code)
    browser.verify(wrong)
    challenge = browser.mfa_token
    browser.verify(code)
    session = browser.session_token
    csrf = browser.cookies[CSRF_COOKIE_NAME]
    secrets.append(code)
    secrets.append(wrong)
    secrets.append(challenge)
    secrets.append(session)
    secrets.append(csrf)

    # Use of the session, a refused organization and a failure
    browser.get(CLIENTS_PATH, org=scene.org)
    browser.get(CLIENTS_PATH, org=scene.org + 1000)
    browser.post(CLIENTS_PATH, {"first_name": "Aino", "last_name": "Testi"}, org=scene.org)
    use_login_limiter(env, FailingStore(StoreUnavailableError(SECRET_MARKER)))
    failed = Browser((address, 51000)).login(account.email, PASSWORD)
    assert failed.status_code == 503
    use_login_limiter(env, login_policy=tight_policy(LOGIN_BASE, policy.DIMENSION_SOURCE, 1))
    # The source limit counts per address. Both addresses below are new, so
    # the first attempt of each is within the limit of one attempt, and the
    # attempts that earlier steps made from the first address do not count.
    limited = Browser((limited_address, 51000))
    assert limited.login("a.sec23@example.com", WRONG_PASSWORD).status_code == 401
    assert limited.login("b.sec23@example.com", WRONG_PASSWORD).status_code == 429
    use_mfa_limiter(env, FailingStore(RuntimeError(SECRET_MARKER)))
    stale = Browser((stale_address, 51000))
    stale_code = start_login(stale, env, account)
    stale.verify(stale_code)
    secrets.append(stale_code)
    secrets.append(stale.mfa_token)
    browser.post(LOGOUT_PATH)
    secrets.append(SECRET_MARKER)

    application_text = collect_log_text(caplog, "carelog")
    all_text = collect_log_text(caplog, None)

    # The rejections and failures are logged, so this test can find a leak
    assert "Request rejected" in application_text
    assert "Request failed" in application_text
    for secret in secrets:
        assert secret not in application_text
    # Whatever the libraries log, a credential or a token is not in it
    for secret in (PASSWORD, WRONG_PASSWORD, challenge, session, csrf, SECRET_MARKER):
        assert secret not in all_text
