"""Shared setup of the HTTP security tests (SEC-V1-03).

The tests in test_auth_http_flow.py, test_api_protection_http.py,
test_auth_failures_http.py and test_security_removal_detection.py use the REAL
application over HTTP (FastAPI TestClient on https://testserver) with a REAL
security runtime: real PostgreSQL runtime roles (auth, auth_state, mfa,
rate_limit), the real application account and a real PostgresRateLimitStore.
Nothing of the authentication is replaced by a mock, except where a test
injects a failure on purpose.

What this module gives:

- http_env: the roles, the clock, the limiters and the security runtime that is
  set on app.state.security_runtime for the time of the test.
- Browser: a client that keeps cookies like a browser (it sends them in an
  explicit Cookie header, so a test controls every cookie) and that adds the
  Origin header and the double submit CSRF token.
- seed_account / seed_light_account: accounts with a real password, with an
  enrolled authenticator, or with a session that the session service issued.
- world: two organizations with business data, and sessions of several users.
- list_routes / build_route_cases: the real route table of the application.

All data is synthetic. The only real secrets are the throw-away keys of the
test provider.
"""

import dataclasses
from datetime import date
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from decimal import Decimal

import psycopg
import pytest
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

from carelog.api.dependencies import get_current_access
from carelog.api.main import app
from carelog.api.route_protection import PUBLIC_ROUTES
from carelog.api.route_protection import TOKEN_ROUTES
from carelog.api.security_runtime import RUNTIME_ATTRIBUTE
from carelog.api.security_runtime import SecurityRuntime
from carelog.api.session_transport import CSRF_COOKIE_NAME
from carelog.api.session_transport import MFA_COOKIE_NAME
from carelog.api.session_transport import SESSION_COOKIE_NAME
from carelog.database import postgres_permissions
from carelog.database.repositories.insert_account_auth_state import (
    insert_account_auth_state,
)
from carelog.database.repositories.insert_password_credential import (
    insert_password_credential,
)
from carelog.notifications.delivery import LifecycleNotifier
from carelog.notifications.synthetic import SyntheticNotificationProvider
from carelog.security import rate_limit_policy as policy
from carelog.security.lifecycle_api import LifecycleApi
from carelog.security.lifecycle_gates import InvitationIssuer
from carelog.security.lifecycle_gates import ProvisioningGate
from carelog.security.lifecycle_policy import DEVELOPMENT_INVITATION_ISSUE_POLICY
from carelog.security.lifecycle_policy import DEVELOPMENT_LIFECYCLE_TOKEN_POLICY
from carelog.security.lifecycle_policy import DEVELOPMENT_PASSWORD_RESET_REQUEST_POLICY
from carelog.security.lifecycle_policy import DEVELOPMENT_REAUTHENTICATION_POLICY
from carelog.security.mfa_policy import DEVELOPMENT_ACCOUNT_RECOVERY_POLICY
from carelog.security.mfa_policy import DEVELOPMENT_MFA_VERIFY_POLICY
from carelog.security.mfa_recovery import RecoveryCodeDigester
from carelog.security.organization_key_hook import DevelopmentOrganizationKeyHook
from carelog.security.passwords import hash_password
from carelog.security.postgres_rate_limit_store import PostgresRateLimitStore
from carelog.security.rate_limiter import DistributedRateLimiter
from carelog.security.rate_limiter import RateLimitPseudonymizer
from carelog.services.clients import add_client
from carelog.services.expenses import add_expense
from carelog.services.services import add_service
from carelog.services.trips import add_trip
from carelog.services.visit_notes import add_visit_note
from carelog.services.visits import add_planned_visit
from carelog.services.visits import complete_visit
from tests.document_support import install_test_documents
from tests.postgres_helpers import insert_invitation
from tests.postgres_helpers import insert_membership
from tests.postgres_helpers import insert_organization
from tests.postgres_helpers import insert_recovery_digest_key_row
from tests.postgres_helpers import insert_user
from tests.postgres_helpers import make_access
from tests.test_auth_runtime_roles import runtime_roles
from tests.security.test_rate_limiter_unit import FakeStore
from tests.test_mfa_flow import DIGEST_KEY
from tests.test_mfa_flow import SCOPE_ID
from tests.test_mfa_flow import activate
from tests.test_mfa_flow import code_at
from tests.test_mfa_flow import half
from tests.test_mfa_flow import make_provider
from tests.test_mfa_flow import no_sleep
from tests.test_postgres_permissions import SERVICE_MODULES
from tests.test_postgres_permissions import app_database
from tests.test_postgres_permissions import get_table_owner
from tests.test_session_service import VERIFIER
from tests.test_session_service import WIDE_POLICY
from tests.test_session_service import FakeClock
from tests.test_session_service import issue_token
from tests.test_session_service import result_for

# Imported so that the test modules can import them from here. pytest finds a
# fixture only in the module (or conftest) of the test that asks for it.
__all__ = [
    "app_database",
    "runtime_roles",
]

BASE_URL = "https://testserver"
ORIGIN = "https://app.carelog.example"
FOREIGN_ORIGIN = "https://evil.example"
DEFAULT_ADDRESS = ("192.0.2.10", 50000)

PASSWORD = "synthetic sec23 passphrase 1"
WRONG_PASSWORD = "synthetic sec23 passphrase 2"
OTHER_VERIFIER = "$argon2id$v=19$m=19456,t=2,p=1$" + "B" * 22 + "$" + "B" * 43

CSRF_PATH = "/api/v1/auth/csrf"
LOGIN_PATH = "/api/v1/auth/login"
MFA_PATH = "/api/v1/auth/mfa"
SESSION_PATH = "/api/v1/auth/session"
LOGOUT_PATH = "/api/v1/auth/logout"
LOGOUT_ALL_PATH = "/api/v1/auth/logout-all"

CSRF_HEADER = "x-csrf-token"
ORGANIZATION_HEADER = "x-organization-id"

# The clock of the rate limiters. It is aligned to a minute and an hour, so a
# test never meets the end of a counting window by chance, and it lies in the
# future of the real time, so no cleanup can touch its counters.
LIMITER_START = datetime(2030, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

PLANNED_DATE = date(2030, 1, 8)
PAST_DATE = date(2025, 3, 10)

# A limit that no test reaches
RELAXED_ATTEMPTS = 1000

# Texts that must never be in a generic failure response
FORBIDDEN_RESPONSE_WORDS = (
    "select",
    "insert",
    "update",
    "psycopg",
    "postgres",
    "error",
    "exception",
    "traceback",
    "capacity",
    "lease",
    "key_service",
    "rate_limiter",
    "connection",
    "password",
    "token",
    "session",
    "commit",
    "mfa",
)

_PASSWORD_HASHES = {}


def get_password_hash(password):
    # Argon2id is slow on purpose: every password is hashed only once per run
    if password not in _PASSWORD_HASHES:
        _PASSWORD_HASHES[password] = hash_password(password)
    return _PASSWORD_HASHES[password]


# COOKIES


class ParsedCookie:
    def __init__(self, name, value, attributes):
        self.name = name
        self.value = value
        self.attributes = attributes


def parse_set_cookie(text):
    # name=value; Attribute; Attribute=value ...  (no regex, plain splitting)
    parts = text.split(";")
    name, separator, value = parts[0].strip().partition("=")
    attributes = {}
    index = 1
    while index < len(parts):
        key, separator, attribute_value = parts[index].strip().partition("=")
        attributes[key.strip().lower()] = attribute_value.strip()
        index += 1
    return ParsedCookie(name.strip(), value.strip(), attributes)


def get_set_cookies(response):
    # Every cookie that the response sets, by name
    cookies = {}
    for text in response.headers.get_list("set-cookie"):
        parsed = parse_set_cookie(text)
        cookies[parsed.name] = parsed
    return cookies


def cookie_problems(cookie, http_only):
    # What is wrong with the flags of a cookie. An empty list means: correct.
    problems = []
    if not cookie.name.startswith("__Host-"):
        problems.append("prefix")
    if "secure" not in cookie.attributes:
        problems.append("secure")
    if cookie.attributes.get("samesite", "").lower() != "strict":
        problems.append("samesite")
    if cookie.attributes.get("path") != "/":
        problems.append("path")
    if "domain" in cookie.attributes:
        problems.append("domain")
    has_http_only = "httponly" in cookie.attributes
    if has_http_only != http_only:
        problems.append("httponly")
    if "max-age" not in cookie.attributes:
        problems.append("max-age")
    return problems


def error_signature(response):
    # The complete response: status, headers and body
    headers = []
    for name, value in response.headers.items():
        headers.append((name, value))
    return (response.status_code, sorted(headers), response.content)


# BROWSER


class Browser:
    # A client with a cookie jar of its own. The cookies are sent in an
    # explicit Cookie header, so a test sees and controls every one of them.

    def __init__(self, address=DEFAULT_ADDRESS, origin=ORIGIN, application=None):
        if application is None:
            application = app
        self.address = address
        self.application = application
        self.client = TestClient(
            application,
            base_url=BASE_URL,
            client=address,
            raise_server_exceptions=False,
        )
        self.cookies = {}
        self.origin = origin
        self.history = []

    def clone(self):
        # Another browser of the same address with the same cookies
        other = Browser(self.address, self.origin, self.application)
        for name in self.cookies:
            other.cookies[name] = self.cookies[name]
        return other

    def absorb(self, response):
        for text in response.headers.get_list("set-cookie"):
            parsed = parse_set_cookie(text)
            deleted = parsed.attributes.get("max-age") == "0"
            if parsed.value == "":
                deleted = True
            if deleted:
                self.cookies.pop(parsed.name, None)
            else:
                self.cookies[parsed.name] = parsed.value

    def fetch_csrf(self):
        response = self.send("GET", CSRF_PATH, csrf=False, origin=False)
        assert response.status_code == 204
        return self.cookies[CSRF_COOKIE_NAME]

    def send(
        self,
        method,
        path,
        body=None,
        headers=None,
        csrf=True,
        origin=True,
        org=None,
        drop_cookies=(),
        cookie_overrides=None,
        query=None,
        content=None,
        csrf_header_value=None,
    ):
        request_headers = {}
        if headers is not None:
            for name in headers:
                request_headers[name] = headers[name]

        if origin is True:
            request_headers["origin"] = self.origin
        elif origin is not False:
            request_headers["origin"] = origin

        if csrf is True:
            token = self.cookies.get(CSRF_COOKIE_NAME)
            if token is None:
                token = self.fetch_csrf()
            if csrf_header_value is None:
                request_headers[CSRF_HEADER] = token
            else:
                request_headers[CSRF_HEADER] = csrf_header_value

        if org is not None:
            request_headers[ORGANIZATION_HEADER] = str(org)

        sent = {}
        for name in self.cookies:
            sent[name] = self.cookies[name]
        if cookie_overrides is not None:
            for name in cookie_overrides:
                sent[name] = cookie_overrides[name]
        for name in drop_cookies:
            sent.pop(name, None)
        if len(sent) > 0:
            pairs = []
            for name in sent:
                pairs.append(name + "=" + sent[name])
            request_headers["cookie"] = "; ".join(pairs)

        keywords = {"headers": request_headers}
        if body is not None:
            keywords["json"] = body
        if content is not None:
            keywords["content"] = content
        if query is not None:
            keywords["params"] = query

        response = self.client.request(method, path, **keywords)
        # The jar of the HTTP library is never used
        self.client.cookies.clear()
        self.absorb(response)
        self.history.append(response)
        return response

    def get(self, path, **keywords):
        return self.send("GET", path, **keywords)

    def post(self, path, body=None, **keywords):
        return self.send("POST", path, body=body, **keywords)

    def login(self, email, password, **keywords):
        return self.send(
            "POST", LOGIN_PATH, body={"email": email, "password": password}, **keywords
        )

    def verify(self, code, **keywords):
        return self.send("POST", MFA_PATH, body={"code": code}, **keywords)

    def full_login(self, env, account):
        # Password step and second factor, with a new TOTP time step
        env.clock.advance(timedelta(seconds=30))
        first = self.login(account.email, account.password)
        assert first.status_code == 200
        second = self.verify(code_at(account.seed, env.clock))
        assert second.status_code == 200
        return second

    @property
    def session_token(self):
        return self.cookies.get(SESSION_COOKIE_NAME)

    @property
    def mfa_token(self):
        return self.cookies.get(MFA_COOKIE_NAME)


# ENVIRONMENT


class Account:
    def __init__(self, user_id, email, password, seed):
        self.user_id = user_id
        self.email = email
        self.password = password
        self.seed = seed


class HttpEnv:
    # The owner cursor and the connection factories of the real roles. The
    # names auth, mfa, state and provider are those that test_mfa_flow.activate
    # expects, and connect_as_auth is the name that the helpers of
    # test_session_service expect.

    def __init__(self, cursor, database, connect_to_test_postgres, monkeypatch):
        self.cursor = cursor
        self.database = database
        self.connect_to_test_postgres = connect_to_test_postgres
        self.monkeypatch = monkeypatch
        self.clock = FakeClock(datetime.now(timezone.utc).replace(microsecond=0))
        self.limiter_clock = FakeClock(LIMITER_START)
        self.provider = make_provider()
        self.runtime = None

    def make_limiter(self, policy_value, store=None):
        if store is None:
            store = PostgresRateLimitStore(self.connect_rate_limit)
        return DistributedRateLimiter(
            store=store,
            policy=policy_value,
            pseudonymizer=RateLimitPseudonymizer(key=b"h" * 32),
            clock=self.limiter_clock,
            sleep=no_sleep,
            random_fraction=half,
        )

    def install(self, runtime):
        # The runtime that the application uses. The fixture that created this
        # environment puts the previous state back after the test.
        self.runtime = runtime
        set_runtime(runtime)

    def reconfigure(self, **changes):
        runtime = dataclasses.replace(self.runtime, **changes)
        self.install(runtime)
        return runtime

    def use_limits(self, login_policy=None, mfa_policy=None, login_store=None, mfa_store=None):
        # Replaces one or both limiters. None keeps the relaxed limiter.
        changes = {}
        if login_policy is not None:
            changes["login_limiter"] = self.make_limiter(login_policy, login_store)
        if mfa_policy is not None:
            changes["mfa_limiter"] = self.make_limiter(mfa_policy, mfa_store)
        return self.reconfigure(**changes)

    def count(self, table, user_id=None):
        if user_id is None:
            self.cursor.execute("SELECT COUNT(*) FROM " + table)
        else:
            self.cursor.execute(
                "SELECT COUNT(*) FROM " + table + " WHERE user_id = %s", (user_id,)
            )
        return self.cursor.fetchone()[0]


def set_runtime(runtime):
    setattr(app.state, RUNTIME_ATTRIBUTE, runtime)


def remove_runtime():
    # Starlette's State raises KeyError when a missing attribute is deleted
    app.state._state.pop(RUNTIME_ATTRIBUTE, None)


def restore_runtime(previous):
    # previous is what getattr(app.state, RUNTIME_ATTRIBUTE, None) returned
    # before the test: None means that there was no runtime at all.
    if previous is None:
        remove_runtime()
    else:
        set_runtime(previous)


@pytest.fixture
def without_runtime():
    # The application without a security runtime, as it is when nothing has
    # configured one. The previous state is restored, whatever the test does.
    previous = getattr(app.state, RUNTIME_ATTRIBUTE, None)
    remove_runtime()
    try:
        yield
    finally:
        restore_runtime(previous)


def relaxed_policy(base, standard_slots=8):
    # The rules of the policy with limits that no test reaches
    rules = []
    for rule in base.rules:
        rules.append(policy.LimitRule(rule.dimension, rule.window_seconds, RELAXED_ATTEMPTS))
    capacity = (
        policy.CapacityRule(policy.POOL_ARGON2ID_STANDARD, standard_slots),
        policy.CapacityRule(policy.POOL_ARGON2ID_STRONG, 2),
    )
    return dataclasses.replace(base, rules=tuple(rules), capacity=capacity)


def with_standard_slots(base, standard_slots):
    capacity = (
        policy.CapacityRule(policy.POOL_ARGON2ID_STANDARD, standard_slots),
        policy.CapacityRule(policy.POOL_ARGON2ID_STRONG, 2),
    )
    return dataclasses.replace(base, capacity=capacity)


# The modules of the services that open their own database connection. All of
# them get the application account (as in test_organization_isolation).
APP_SERVICE_MODULES = SERVICE_MODULES + (
    "carelog.services.users",
    "carelog.services.alias_clients",
    "carelog.services.organizations",
    "carelog.services.reports",
    "carelog.services.reporting_source",
    "carelog.services.invitations",
    "carelog.services.platform_provisioning",
)


@pytest.fixture
def http_env(
    migrated_cursor, app_database, runtime_roles, connect_to_test_postgres, monkeypatch
):
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    owner, create_role = runtime_roles
    auth_role, connect_auth = create_role("auth")
    state_role, connect_state = create_role("auth_state")
    mfa_role, connect_mfa = create_role("mfa")
    rate_role, connect_rate_limit = create_role("rate_limit")
    # The roles of the account lifecycle (SEC-V1-04): the invitation and the
    # activation, the password reset and the recovery, the password change.
    activation_role, connect_activation = create_role("activation")
    recovery_role, connect_recovery = create_role("recovery")
    credential_role, connect_credential = create_role("credential")
    verifier_role, connect_verifier = create_role.create_activation_verifier(activation_role)

    for module in APP_SERVICE_MODULES:
        monkeypatch.setattr(module + ".get_postgres_connection", connect_as_app)

    # The recovery digester of the runtime has material version 1, and a set of
    # recovery codes is stored only under the current key version.
    insert_recovery_digest_key_row(cursor)
    install_test_documents(cursor, monkeypatch)

    env = HttpEnv(
        cursor,
        cursor.connection.info.dbname,
        connect_to_test_postgres,
        monkeypatch,
    )
    env.connect_app = connect_as_app
    env.auth = connect_auth
    env.connect_as_auth = connect_auth
    env.state = connect_state
    env.mfa = connect_mfa
    env.connect_rate_limit = connect_rate_limit
    env.auth_role = auth_role
    env.rate_role = rate_role
    env.connect_activation = connect_activation
    env.activation_role = activation_role
    env.connect_verifier = connect_verifier
    env.verifier_role = verifier_role
    env.connect_recovery = connect_recovery
    env.connect_credential = connect_credential

    login_limiter = env.make_limiter(relaxed_policy(policy.DEVELOPMENT_PASSWORD_LOGIN_POLICY))
    mfa_limiter = env.make_limiter(relaxed_policy(DEVELOPMENT_MFA_VERIFY_POLICY))
    lifecycle_parts = make_lifecycle_parts(env)
    runtime = SecurityRuntime(
        directory_connect=connect_as_app,
        auth_connect=connect_auth,
        state_connect=connect_state,
        mfa_connect=connect_mfa,
        login_limiter=login_limiter,
        mfa_limiter=mfa_limiter,
        key_provider=env.provider,
        scope_id=SCOPE_ID,
        session_policy=WIDE_POLICY,
        clock=env.clock,
        allowed_origins=(ORIGIN,),
        trusted_proxy_networks=(),
        **lifecycle_parts,
    )
    previous_runtime = getattr(app.state, RUNTIME_ATTRIBUTE, None)
    try:
        env.install(runtime)
        yield env
    finally:
        restore_runtime(previous_runtime)


def make_lifecycle_parts(env):
    # The parts of the runtime of the account lifecycle (SEC-V1-04, P4): the
    # connections of the three roles, one limiter per purpose with limits that
    # no test reaches, the invitation issuer and the provisioning gate, the
    # notifier with an in-memory provider (env.mailbox reads the messages), the
    # recovery digester, the development key hook and the facade.
    env.mailbox = SyntheticNotificationProvider()
    notifier = LifecycleNotifier(env.mailbox, ORIGIN)
    invitation_limiter = env.make_limiter(relaxed_policy(DEVELOPMENT_INVITATION_ISSUE_POLICY))
    return {
        "activation_connect": env.connect_activation,
        "activation_verifier_connect": env.connect_verifier,
        "recovery_connect": env.connect_recovery,
        "credential_connect": env.connect_credential,
        "recovery_digester": RecoveryCodeDigester(key=DIGEST_KEY),
        "password_reset_limiter": env.make_limiter(
            relaxed_policy(DEVELOPMENT_PASSWORD_RESET_REQUEST_POLICY)
        ),
        "lifecycle_token_limiter": env.make_limiter(
            relaxed_policy(DEVELOPMENT_LIFECYCLE_TOKEN_POLICY)
        ),
        "reauthentication_limiter": env.make_limiter(
            relaxed_policy(DEVELOPMENT_REAUTHENTICATION_POLICY)
        ),
        "recovery_limiter": env.make_limiter(relaxed_policy(DEVELOPMENT_ACCOUNT_RECOVERY_POLICY)),
        "invitation_issuer": InvitationIssuer(limiter=invitation_limiter),
        "provisioning_gate": ProvisioningGate(),
        "notifier": notifier,
        "public_base_url": ORIGIN,
        "key_hook": DevelopmentOrganizationKeyHook(),
        "lifecycle": LifecycleApi(),
    }


def refuse_connection():
    raise psycopg.OperationalError("synthetic offline runtime")


@pytest.fixture
def offline_runtime():
    # A runtime without a database. Every connection fails, so a test that must
    # not reach the database sees a 503 when it does. The allowed origin is set,
    # so the authentication routes can pass their CSRF check.
    limiter_clock = FakeClock(LIMITER_START)

    def make_offline_limiter(policy_value):
        return DistributedRateLimiter(
            store=FakeStore(),
            policy=policy_value,
            pseudonymizer=RateLimitPseudonymizer(key=b"h" * 32),
            clock=limiter_clock,
            sleep=no_sleep,
            random_fraction=half,
        )

    runtime = SecurityRuntime(
        directory_connect=refuse_connection,
        auth_connect=refuse_connection,
        state_connect=refuse_connection,
        mfa_connect=refuse_connection,
        login_limiter=make_offline_limiter(policy.DEVELOPMENT_PASSWORD_LOGIN_POLICY),
        mfa_limiter=make_offline_limiter(DEVELOPMENT_MFA_VERIFY_POLICY),
        key_provider=make_provider(),
        scope_id=SCOPE_ID,
        session_policy=WIDE_POLICY,
        clock=FakeClock(datetime.now(timezone.utc).replace(microsecond=0)),
        allowed_origins=(ORIGIN,),
        trusted_proxy_networks=(),
    )
    previous_runtime = getattr(app.state, RUNTIME_ATTRIBUTE, None)
    try:
        set_runtime(runtime)
        yield runtime
    finally:
        restore_runtime(previous_runtime)


# ACCOUNTS


def seed_account(
    env,
    email,
    memberships=(),
    global_role="worker",
    with_password=True,
    with_mfa=True,
    is_active=True,
):
    # An account that can really log in: a real Argon2id password and an
    # active TOTP authenticator. memberships is a sequence of
    # (organization id, role).
    user_id = insert_user(env.cursor, email, global_role, is_active)
    insert_account_auth_state(env.cursor, user_id)
    if with_password:
        insert_password_credential(
            env.cursor, user_id, get_password_hash(PASSWORD), "argon2id"
        )
    for membership in memberships:
        insert_membership(env.cursor, membership[0], user_id, membership[1])

    seed = None
    if with_mfa:
        seed, authenticator_id = activate(env, env.clock, user_id)
    return Account(user_id, email, PASSWORD, seed)


def seed_light_account(env, email, global_role="worker", memberships=()):
    # An account with a synthetic verifier. It cannot log in with a password:
    # its sessions are issued by the session service (issue_session_token).
    user_id = insert_user(env.cursor, email, global_role, True)
    insert_account_auth_state(env.cursor, user_id)
    insert_password_credential(env.cursor, user_id, VERIFIER, "argon2id")
    for membership in memberships:
        insert_membership(env.cursor, membership[0], user_id, membership[1])
    return user_id


def issue_session_token(env, user_id):
    # A real session of the session service. It seeds its own authenticator,
    # so use it only for accounts without a real one.
    result = result_for(env.cursor, user_id)
    return issue_token(env, result, env.clock, WIDE_POLICY)


def make_organization(env, name):
    return insert_organization(env.cursor, name)


# TWO ORGANIZATIONS WITH DATA


class World:
    # The two organizations A and B, their users, a session of each user and
    # the ids of the business rows of each organization.
    #
    # alice     admin of A
    # worker_a  worker of A
    # bob       admin of B
    # worker_b  worker of B
    # dual      worker of A and admin of B (the global role is admin on
    #           purpose: a global role must never decide)
    # outsider  member of no organization

    def __init__(self, env):
        self.env = env
        self.org = {}
        self.user = {}
        self.token = {}
        self.ids = {}

    def browser(self, name, address=DEFAULT_ADDRESS):
        browser = Browser(address)
        browser.cookies[SESSION_COOKIE_NAME] = self.token[name]
        return browser


def create_organization_data(world, org_name, admin_name, worker_name):
    org_id = world.org[org_name]
    admin_access = make_access(world.user[admin_name], org_id)
    worker_access = make_access(world.user[worker_name], org_id)
    worker_id = world.user[worker_name]

    ids = {}
    ids["client"] = add_client(admin_access, "Client", "Of" + org_name)
    ids["service"] = add_service(
        admin_access, "Service " + org_name, default_hourly_rate=Decimal("30.00")
    )
    ids["trip"] = add_trip(worker_access, ids["client"], "Home", "Shop", Decimal("3.20"))
    ids["visit"] = add_planned_visit(
        admin_access,
        ids["client"],
        ids["service"],
        planned_date=PLANNED_DATE,
        user_id=worker_id,
    )
    ids["note"] = add_visit_note(worker_access, ids["visit"], "Note of " + org_name)
    ids["done_visit"] = add_planned_visit(
        admin_access,
        ids["client"],
        ids["service"],
        planned_date=PAST_DATE,
        user_id=worker_id,
    )
    assert complete_visit(
        worker_access, ids["done_visit"], completed_date=PAST_DATE, duration_minutes=60
    )
    ids["expense"] = add_expense(
        worker_access,
        PAST_DATE,
        Decimal("12.50"),
        "customer",
        visit_id=ids["done_visit"],
    )
    ids["user"] = worker_id
    ids["admin_user"] = world.user[admin_name]
    # An open invitation of the organization, as the owner of the tables made
    # it (no token is known: the digest is random).
    invitation_id, digest = insert_invitation(
        world.env.cursor,
        "member",
        org_id,
        "invited." + org_name.lower() + ".sec23@example.com",
        "worker",
        world.user[admin_name],
    )
    ids["invitation"] = invitation_id
    return ids


@pytest.fixture
def world(http_env):
    env = http_env
    world = World(env)
    world.org["A"] = make_organization(env, "Organization A")
    world.org["B"] = make_organization(env, "Organization B")
    org_a = world.org["A"]
    org_b = world.org["B"]

    accounts = (
        ("alice", "admin", ((org_a, "admin"),)),
        ("worker_a", "worker", ((org_a, "worker"),)),
        ("bob", "admin", ((org_b, "admin"),)),
        ("worker_b", "worker", ((org_b, "worker"),)),
        ("dual", "admin", ((org_a, "worker"), (org_b, "admin"))),
        ("outsider", "worker", ()),
    )
    for name, global_role, memberships in accounts:
        world.user[name] = seed_light_account(
            env, name + ".sec23@example.com", global_role, memberships
        )

    world.ids["A"] = create_organization_data(world, "A", "alice", "worker_a")
    world.ids["B"] = create_organization_data(world, "B", "bob", "worker_b")

    # The sessions are issued last, with the clock of the runtime
    for name in world.user:
        world.token[name] = issue_session_token(env, world.user[name])
    return world


SNAPSHOT_TABLES = (
    "clients",
    "services",
    "trips",
    "visits",
    "visit_notes",
    "visit_note_history",
    "expenses",
    "visit_trip_legs",
    "users",
    "organizations",
    "organization_memberships",
)


# Bookkeeping columns that every protected call changes on purpose, as
# test_organization_isolation leaves them out too: authorize_write writes the
# fence of the membership and the user administration locks the organization
# row. Every other column of these tables is still compared, including the
# role and is_active.
BOOKKEEPING_COLUMNS = {
    "organizations": ("security_version", "updated_at"),
    "organization_memberships": ("fence_version", "security_version", "updated_at"),
}


def snapshot_expression(table):
    # The row of the table as jsonb text, without its bookkeeping columns
    expression = "to_jsonb(t)"
    for column in BOOKKEEPING_COLUMNS.get(table, ()):
        expression = expression + " - '" + column + "'"
    return "(" + expression + ")::text"


def take_snapshot(cursor, tables=SNAPSHOT_TABLES):
    # Every row of the tables as text. A rejected call must leave it the same.
    snapshot = {}
    for table in tables:
        cursor.execute(
            "SELECT " + snapshot_expression(table) + " FROM " + table + " AS t ORDER BY 1"
        )
        rows = []
        for row in cursor.fetchall():
            rows.append(row[0])
        snapshot[table] = rows
    return snapshot


# THE ROUTE TABLE


class RouteInfo:
    def __init__(self, method, path, kind):
        self.method = method
        self.path = path
        # "public", "token" (an emailed token or a process cookie, no session),
        # "organization" (needs X-Organization-Id) or "session"
        self.kind = kind


def depends_on(dependant, function):
    # The dependency tree is walked with a plain stack
    pending = [dependant]
    while len(pending) > 0:
        current = pending.pop()
        if current.call is function:
            return True
        for child in current.dependencies:
            pending.append(child)
    return False


def route_methods(route):
    methods = route.methods
    if methods is None:
        return ["*"]
    found = []
    for method in sorted(methods):
        if method == "HEAD":
            if "GET" in methods:
                continue
        found.append(method)
    return found


def list_routes(application=None):
    # Every (method, path) of the real route table, with its kind
    if application is None:
        application = app
    found = []
    for route in iter_route_contexts(application.routes):
        path = route.path
        if path is None:
            path = ""
        dependant = getattr(route, "dependant", None)
        for method in route_methods(route):
            kind = "session"
            if (method, path) in PUBLIC_ROUTES:
                kind = "public"
            elif (method, path) in TOKEN_ROUTES:
                kind = "token"
            elif dependant is not None:
                if depends_on(dependant, get_current_access):
                    kind = "organization"
            found.append(RouteInfo(method, path, kind))
    return found


class RouteCase:
    def __init__(self, method, template, path, query, body):
        self.method = method
        self.template = template
        self.path = path
        self.query = query
        self.body = body

    @property
    def is_unsafe(self):
        return self.method not in ("GET", "HEAD", "OPTIONS")


PATH_KINDS = ("client", "service", "trip", "visit", "note", "expense", "user", "invitation")


def fill_path(template, ids):
    path = template
    for kind in PATH_KINDS:
        path = path.replace("{" + kind + "_id}", str(ids[kind]))
    return path


def build_route_cases(ids):
    # One valid request for EVERY organization route of the application, with
    # the ids of one organization. The bodies are valid, so a refusal comes
    # from the authentication or the authorization and not from the validation.
    report_query = {"start_date": "2025-03-01", "end_date": "2025-03-31"}
    week_query = {"year": 2030, "week": 2}
    base = "/api/v1"
    leg = {"start_location": "A", "destination": "B", "distance_km": "1.5"}

    entries = (
        ("GET", base + "/organization", None, None),
        ("GET", base + "/clients", None, None),
        ("POST", base + "/clients", None, {"first_name": "New", "last_name": "Client"}),
        ("GET", base + "/clients/{client_id}", None, None),
        ("PATCH", base + "/clients/{client_id}", None, {"first_name": "Changed"}),
        ("POST", base + "/clients/{client_id}/archive", None, None),
        ("GET", base + "/clients/{client_id}/visits", None, None),
        ("GET", base + "/clients/{client_id}/trips", None, None),
        (
            "POST",
            base + "/clients/{client_id}/trips",
            None,
            {"start_location": "A", "destination": "B"},
        ),
        ("GET", base + "/clients/{client_id}/notes", None, None),
        ("GET", base + "/alias-clients", None, None),
        ("POST", base + "/alias-clients", None, {"nickname": "New"}),
        ("GET", base + "/alias-clients/{client_id}", None, None),
        ("PATCH", base + "/alias-clients/{client_id}", None, {"nickname": "Changed"}),
        ("POST", base + "/alias-clients/{client_id}/archive", None, None),
        ("POST", base + "/alias-clients/{client_id}/restore", None, None),
        ("GET", base + "/services", None, None),
        ("POST", base + "/services", None, {"name": "New service"}),
        ("GET", base + "/services/{service_id}", None, None),
        ("PATCH", base + "/services/{service_id}", None, {"name": "Changed"}),
        ("GET", base + "/trips/{trip_id}", None, None),
        ("PATCH", base + "/trips/{trip_id}", None, {"destination": "Changed"}),
        ("DELETE", base + "/trips/{trip_id}", None, None),
        ("GET", base + "/visits", report_query, None),
        ("GET", base + "/visits/planned", None, None),
        (
            "POST",
            base + "/visits/planned",
            None,
            {
                "client_id": ids["client"],
                "service_id": ids["service"],
                "planned_date": "2030-02-05",
            },
        ),
        (
            "POST",
            base + "/visits/completed",
            None,
            {
                "client_id": ids["client"],
                "service_id": ids["service"],
                "completed_date": "2025-03-10",
                "duration_minutes": 30,
            },
        ),
        ("GET", base + "/visits/{visit_id}", None, None),
        ("PATCH", base + "/visits/{visit_id}", None, {"description": "Changed"}),
        (
            "POST",
            base + "/visits/{visit_id}/complete",
            None,
            {"completed_date": "2025-03-10", "duration_minutes": 30},
        ),
        ("POST", base + "/visits/{visit_id}/cancel", None, None),
        ("PATCH", base + "/visits/{visit_id}/worker", None, {"user_id": ids["user"]}),
        ("GET", base + "/visits/{visit_id}/trip", None, None),
        ("PUT", base + "/visits/{visit_id}/trip", None, {"legs": [leg]}),
        ("GET", base + "/visits/{visit_id}/notes", None, None),
        ("POST", base + "/visits/{visit_id}/notes", None, {"content": "New note"}),
        ("GET", base + "/notes/{note_id}", None, None),
        ("PATCH", base + "/notes/{note_id}", None, {"content": "Changed"}),
        ("GET", base + "/planning/week", week_query, None),
        ("GET", base + "/planning/week/summary", week_query, None),
        ("GET", base + "/planning/overdue", None, None),
        ("GET", base + "/expenses", None, None),
        (
            "POST",
            base + "/expenses",
            None,
            # A company expense needs no visit. A customer expense without a
            # visit is refused by the input validation (422) before the
            # organization is checked, so it would hide the denial.
            {"expense_date": "2025-03-10", "amount": "5.00", "category": "company"},
        ),
        ("GET", base + "/expenses/{expense_id}", None, None),
        ("PATCH", base + "/expenses/{expense_id}", None, {"description": "Changed"}),
        ("GET", base + "/reports/work-hours", report_query, None),
        ("GET", base + "/reports/mileage", report_query, None),
        ("GET", base + "/reports/expenses", report_query, None),
        ("GET", base + "/reports/revenue", report_query, None),
        ("GET", base + "/reports/clients", report_query, None),
        ("GET", base + "/reports/monthly-summary", {"year": 2025, "month": 3}, None),
        ("GET", base + "/reports/summary", {"period": "month", "anchor": "2025-03-15"}, None),
        (
            "GET",
            base + "/reports/comparison",
            {
                "period": "month",
                "anchor": "2025-03-15",
                "metric": "completed_visit_count",
                "comparison": "previous",
            },
            None,
        ),
        ("GET", base + "/reports/export", {"period": "month", "anchor": "2025-03-15"}, None),
        ("GET", base + "/users", None, None),
        ("GET", base + "/users/{user_id}", None, None),
        ("PATCH", base + "/users/{user_id}", None, {"role": "admin"}),
        ("POST", base + "/users/{user_id}/deactivate", None, None),
        ("GET", base + "/organization/invitations", None, None),
        (
            "POST",
            base + "/organization/invitations",
            None,
            {"email": "invitee.sec23@example.com", "role": "worker"},
        ),
        ("DELETE", base + "/organization/invitations/{invitation_id}", None, None),
        ("POST", base + "/organization/invitations/{invitation_id}/resend", None, None),
    )

    cases = []
    for method, template, query, body in entries:
        cases.append(RouteCase(method, template, fill_path(template, ids), query, body))
    return cases


def send_case(browser, case, org, **keywords):
    # Sends the request of a case with the given organization header
    return browser.send(
        case.method, case.path, body=case.body, query=case.query, org=org, **keywords
    )


def assert_generic_unavailable(response, secrets=()):
    # A temporary failure: one generic body, no cookie, nothing internal
    assert response.status_code == 503
    assert response.json() == {"detail": "Service unavailable"}
    assert len(response.headers.get_list("set-cookie")) == 0
    text = response.text.lower()
    for word in FORBIDDEN_RESPONSE_WORDS:
        assert word not in text
    for secret in secrets:
        assert secret not in response.text
        assert secret not in str(response.headers)


def assert_outcome_unknown(response, secrets=()):
    # A commit with an unknown result (SEC-V1-04D-R4B, H3): its own 503 body,
    # no cookie, nothing internal. The change may have been saved.
    assert response.status_code == 503
    assert response.json() == {"detail": "Outcome unknown"}
    assert len(response.headers.get_list("set-cookie")) == 0
    text = response.text.lower()
    for word in FORBIDDEN_RESPONSE_WORDS:
        assert word not in text
    for secret in secrets:
        assert secret not in response.text
        assert secret not in str(response.headers)
