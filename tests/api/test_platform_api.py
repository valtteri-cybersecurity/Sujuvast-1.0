"""Organization provisioning over HTTP on real PostgreSQL (SEC-V1-04, P4).

A signed-in person with the platform permission "organization-provisioning" and
a fresh step-up proof (purpose "organization-provision") founds an organization
and becomes its first admin. The tests use the REAL application with a REAL
security runtime (see auth_http_support.py). The founder signs in with a real
password and a real TOTP code, gets the step-up proof from the step-up endpoint
and sends the proof in its cookie. The platform permission is a row that the
owner of the test database inserts, as the operator command does.

What is shown:

- a founder makes an organization and becomes its admin (and sees it in the list)
- a replay of the same request key writes nothing and needs no proof
- no permission, no proof, a wrong proof, a reused key and the quota are refused
- the permission gives no right inside an existing organization
- a bad request, a missing part of the wiring and a failing key hook

Every account, password, email and key is synthetic.
"""

import uuid
from datetime import timedelta

import pytest

from carelog.api.session_transport import STEP_UP_COOKIE_NAME
from carelog.security.lifecycle_policy import DEVELOPMENT_LIFECYCLE_POLICY
from tests.api.auth_http_support import FOREIGN_ORIGIN
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import assert_generic_unavailable
from tests.api.auth_http_support import get_set_cookies
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import runtime_roles
from tests.api.auth_http_support import seed_account
from tests.api.auth_http_support import world
from tests.test_mfa_flow import code_at

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, http_env, runtime_roles, world)

PLATFORM_PATH = "/api/v1/platform/organizations"
STEP_UP_PATH = "/api/v1/auth/step-up"
MEMBERSHIPS_PATH = "/api/v1/auth/organizations"
ORGANIZATION_PATH = "/api/v1/organization"
CLIENTS_PATH = "/api/v1/clients"

PURPOSE = "organization-provision"

FORBIDDEN = {"detail": "Forbidden"}
STEP_UP_REQUIRED = {"detail": "Step-up required"}
CONFLICT = {"detail": "Conflict"}
INVALID_INPUT = {"detail": "Invalid input"}
AUTHENTICATION_REQUIRED = {"detail": "Authentication required"}
TOO_MANY_REQUESTS = {"detail": "Too many requests"}

QUOTA = DEVELOPMENT_LIFECYCLE_POLICY.provisioning_quota


# HELPERS


class Founding:
    # The world of the two organizations, a founder with the platform permission
    # and a stranger without it. Both can sign in with a password and a code.
    def __init__(self, world, founder, stranger):
        self.world = world
        self.env = world.env
        self.founder = founder
        self.stranger = stranger


@pytest.fixture
def founding(world):
    env = world.env
    founder = seed_account(env, "founder.sec27@example.com")
    stranger = seed_account(env, "stranger.sec27@example.com")
    # The operator command writes this row. Only the founder holds it.
    env.cursor.execute(
        "INSERT INTO platform_permissions (user_id, permission, sequence, operator_reference) "
        "VALUES (%s, 'organization-provisioning', 1, 'TEST-1')",
        (founder.user_id,),
    )
    return Founding(world, founder, stranger)


def sign_in(env, account):
    browser = Browser()
    browser.full_login(env, account)
    return browser


def get_proof(env, browser, account, purpose=PURPOSE):
    # The clock moves on first, so the code is of a newer time step than the
    # last one that was used
    env.clock.advance(timedelta(seconds=30))
    response = browser.post(
        STEP_UP_PATH,
        {
            "purpose": purpose,
            "password": account.password,
            "code": code_at(account.seed, env.clock),
        },
    )
    assert response.status_code == 204
    return browser.cookies[STEP_UP_COOKIE_NAME]


def provision_body(name="Founded Organization", industry="cleaning", key=None):
    if key is None:
        key = str(uuid.uuid4())
    return {"request_key": key, "name": name, "industry": industry}


def assert_no_store(response):
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"


def memberships_of(browser):
    response = browser.get(MEMBERSHIPS_PATH)
    assert response.status_code == 200
    return response.json()


def find_membership(items, organization_id):
    for item in items:
        if item["id"] == organization_id:
            return item
    return None


# A. THE FOUNDER MAKES AN ORGANIZATION


def test_a_founder_makes_an_organization_and_becomes_its_admin(founding):
    env = founding.env
    browser = sign_in(env, founding.founder)
    get_proof(env, browser, founding.founder)
    before = env.count("organizations")

    response = browser.post(PLATFORM_PATH, provision_body("Founded Organization", "cleaning"))

    assert response.status_code == 201
    body = response.json()
    assert list(body.keys()) == ["organization_id"]
    organization_id = body["organization_id"]
    assert type(organization_id) is int
    assert_no_store(response)
    assert env.count("organizations") == before + 1
    # The proof was used up in the commit: its cookie is deleted
    cookies = get_set_cookies(response)
    assert cookies[STEP_UP_COOKIE_NAME].attributes["max-age"] == "0"
    assert STEP_UP_COOKIE_NAME not in browser.cookies
    # The founder is the first admin, and sees the organization
    membership = find_membership(memberships_of(browser), organization_id)
    assert membership == {
        "id": organization_id,
        "name": "Founded Organization",
        "industry": "cleaning",
        "role": "admin",
    }
    read = browser.get(ORGANIZATION_PATH, org=organization_id)
    assert read.status_code == 200
    assert read.json()["name"] == "Founded Organization"


def test_a_replay_of_the_same_request_writes_nothing_and_needs_no_proof(founding):
    env = founding.env
    browser = sign_in(env, founding.founder)
    get_proof(env, browser, founding.founder)
    body = provision_body()
    first = browser.post(PLATFORM_PATH, body)
    assert first.status_code == 201
    before = env.count("organizations")

    replay = browser.post(PLATFORM_PATH, body)

    assert replay.status_code == 200
    assert replay.json() == first.json()
    assert_no_store(replay)
    assert env.count("organizations") == before


def test_a_request_key_cannot_be_used_for_another_request(founding):
    env = founding.env
    browser = sign_in(env, founding.founder)
    get_proof(env, browser, founding.founder)
    key = str(uuid.uuid4())
    first = browser.post(PLATFORM_PATH, provision_body("First Name", "cleaning", key))
    assert first.status_code == 201
    before = env.count("organizations")

    other_name = browser.post(PLATFORM_PATH, provision_body("Other Name", "cleaning", key))
    other_industry = browser.post(PLATFORM_PATH, provision_body("First Name", "other", key))

    for response in (other_name, other_industry):
        assert response.status_code == 409
        assert response.json() == CONFLICT
        assert_no_store(response)
    assert env.count("organizations") == before


def test_the_same_request_key_of_another_founder_is_another_request(founding):
    env = founding.env
    # The stranger gets the permission too: the key is single use per founder
    env.cursor.execute(
        "INSERT INTO platform_permissions (user_id, permission, sequence, operator_reference) "
        "VALUES (%s, 'organization-provisioning', 1, 'TEST-2')",
        (founding.stranger.user_id,),
    )
    key = str(uuid.uuid4())
    first_browser = sign_in(env, founding.founder)
    get_proof(env, first_browser, founding.founder)
    second_browser = sign_in(env, founding.stranger)
    get_proof(env, second_browser, founding.stranger)

    first = first_browser.post(PLATFORM_PATH, provision_body("Same Name", "cleaning", key))
    second = second_browser.post(PLATFORM_PATH, provision_body("Same Name", "cleaning", key))

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["organization_id"] != second.json()["organization_id"]


def test_the_quota_of_a_founder_is_used_up(founding):
    env = founding.env
    browser = sign_in(env, founding.founder)
    before = env.count("organizations")

    created = []
    for index in range(QUOTA):
        get_proof(env, browser, founding.founder)
        response = browser.post(PLATFORM_PATH, provision_body("Quota Organization " + str(index)))
        assert response.status_code == 201
        created.append(response.json()["organization_id"])
    get_proof(env, browser, founding.founder)
    refused = browser.post(PLATFORM_PATH, provision_body("One Too Many"))

    assert refused.status_code == 429
    assert refused.json() == TOO_MANY_REQUESTS
    assert 1 <= int(refused.headers["retry-after"]) <= 3600
    assert_no_store(refused)
    assert env.count("organizations") == before + QUOTA
    assert len(set(created)) == QUOTA


# B. WHAT IS REFUSED


def test_a_founder_without_a_proof_gets_step_up_required_and_nothing_is_made(founding):
    env = founding.env
    browser = sign_in(env, founding.founder)
    before = env.count("organizations")

    response = browser.post(PLATFORM_PATH, provision_body())

    assert response.status_code == 403
    assert response.json() == STEP_UP_REQUIRED
    assert_no_store(response)
    assert env.count("organizations") == before


def test_a_proof_for_another_purpose_or_a_malformed_proof_does_not_work(founding):
    env = founding.env
    browser = sign_in(env, founding.founder)
    get_proof(env, browser, founding.founder, "password-change")
    before = env.count("organizations")

    wrong_purpose = browser.post(PLATFORM_PATH, provision_body())
    malformed = browser.post(
        PLATFORM_PATH,
        provision_body(),
        cookie_overrides={STEP_UP_COOKIE_NAME: "abc"},
    )

    for response in (wrong_purpose, malformed):
        assert response.status_code == 403
        assert response.json() == STEP_UP_REQUIRED
    assert env.count("organizations") == before


def test_a_proof_works_once_only(founding):
    env = founding.env
    browser = sign_in(env, founding.founder)
    proof = get_proof(env, browser, founding.founder)
    first = browser.post(PLATFORM_PATH, provision_body())
    assert first.status_code == 201
    before = env.count("organizations")

    second = browser.post(
        PLATFORM_PATH,
        provision_body(),
        cookie_overrides={STEP_UP_COOKIE_NAME: proof},
    )

    assert second.status_code == 403
    assert second.json() == STEP_UP_REQUIRED
    assert env.count("organizations") == before


def test_a_person_without_the_platform_permission_is_forbidden(founding):
    env = founding.env
    browser = sign_in(env, founding.stranger)
    get_proof(env, browser, founding.stranger)
    before = env.count("organizations")

    response = browser.post(PLATFORM_PATH, provision_body())

    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert_no_store(response)
    assert env.count("organizations") == before
    assert memberships_of(browser) == []


def test_the_platform_permission_gives_no_right_inside_an_organization(founding):
    # The founder has the permission, but is no member of organization A
    env = founding.env
    browser = sign_in(env, founding.founder)
    org_a = founding.world.org["A"]

    clients = browser.get(CLIENTS_PATH, org=org_a)
    organization = browser.get(ORGANIZATION_PATH, org=org_a)

    for response in (clients, organization):
        assert response.status_code == 403
        assert response.json() == FORBIDDEN


def test_the_founder_is_never_named_by_the_request(founding):
    env = founding.env
    browser = sign_in(env, founding.founder)
    get_proof(env, browser, founding.founder)
    before = env.count("organizations")
    body = provision_body()
    body["user_id"] = founding.stranger.user_id

    response = browser.post(PLATFORM_PATH, body)

    assert response.status_code == 422
    assert response.json() == INVALID_INPUT
    assert env.count("organizations") == before
    assert len(memberships_of(sign_in(env, founding.stranger))) == 0


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"name": "No Key", "industry": "cleaning"},
        {"request_key": "abc", "name": "Short Key", "industry": "cleaning"},
        {"request_key": "x" * 36, "name": "Not A Uuid", "industry": "cleaning"},
        {"request_key": 12345, "name": "Number Key", "industry": "cleaning"},
        {"request_key": "00000000-0000-4000-8000-000000000001", "name": "", "industry": "cleaning"},
        {"request_key": "00000000-0000-4000-8000-000000000002", "name": "   ", "industry": "cleaning"},
        {
            "request_key": "00000000-0000-4000-8000-000000000003",
            "name": "N" * 201,
            "industry": "cleaning",
        },
        {"request_key": "00000000-0000-4000-8000-000000000004", "name": "Bad", "industry": "mining"},
        {"request_key": "00000000-0000-4000-8000-000000000005", "name": "Bad"},
        {
            "request_key": "00000000-0000-4000-8000-000000000006",
            "name": "Extra",
            "industry": "cleaning",
            "organization_id": 1,
        },
        {
            "request_key": "00000000-0000-4000-8000-000000000007",
            "name": "Extra",
            "industry": "cleaning",
            "is_active": False,
        },
    ],
)
def test_a_bad_provisioning_request_is_refused_and_keeps_the_proof(founding, body):
    env = founding.env
    browser = sign_in(env, founding.founder)
    get_proof(env, browser, founding.founder)
    before = env.count("organizations")

    response = browser.post(PLATFORM_PATH, body)

    assert response.status_code == 422
    assert response.json() == INVALID_INPUT
    assert env.count("organizations") == before
    # The proof is still usable for a correct request
    good = browser.post(PLATFORM_PATH, provision_body())
    assert good.status_code == 201


def test_the_route_needs_a_session(http_env):
    browser = Browser()

    response = browser.post(PLATFORM_PATH, provision_body())

    assert response.status_code == 401
    assert response.json() == AUTHENTICATION_REQUIRED
    assert len(response.headers.get_list("set-cookie")) == 0


def test_the_route_needs_the_csrf_token_and_the_origin(founding):
    env = founding.env
    browser = sign_in(env, founding.founder)
    get_proof(env, browser, founding.founder)
    before = env.count("organizations")

    without_csrf = browser.post(PLATFORM_PATH, provision_body(), csrf=False)
    foreign_origin = browser.post(PLATFORM_PATH, provision_body(), origin=FOREIGN_ORIGIN)

    for response in (without_csrf, foreign_origin):
        assert response.status_code == 403
        assert response.json() == FORBIDDEN
    assert env.count("organizations") == before
    # Nothing was used up: the proof still works
    assert browser.post(PLATFORM_PATH, provision_body()).status_code == 201


# C. TEMPORARY FAILURES ARE NEVER A SUCCESS


@pytest.mark.parametrize("missing", ["provisioning_gate", "key_hook"])
def test_a_missing_part_of_the_wiring_is_a_503_and_makes_nothing(founding, missing):
    env = founding.env
    browser = sign_in(env, founding.founder)
    proof = get_proof(env, browser, founding.founder)
    before = env.count("organizations")
    env.reconfigure(**{missing: None})

    response = browser.post(PLATFORM_PATH, provision_body())

    assert_generic_unavailable(response, secrets=(proof,))
    assert env.count("organizations") == before


class FailingHook:
    # A key hook that fails after the organization was committed
    is_development = True

    def prepare(self, organization_id):
        raise RuntimeError("synthetic key failure")


def test_a_failing_key_hook_is_a_503_and_the_repeat_replays_the_organization(founding):
    env = founding.env
    working_hook = env.runtime.key_hook
    browser = sign_in(env, founding.founder)
    get_proof(env, browser, founding.founder)
    before = env.count("organizations")
    body = provision_body()
    env.reconfigure(key_hook=FailingHook())

    failed = browser.post(PLATFORM_PATH, body)

    assert_generic_unavailable(failed)
    # The organization exists, so the answer was not a plain failure
    assert env.count("organizations") == before + 1

    env.reconfigure(key_hook=working_hook)
    repeated = browser.post(PLATFORM_PATH, body)

    # The repeat needs no new proof: it is a replay, and the hook runs again
    assert repeated.status_code == 200
    assert env.count("organizations") == before + 1
    organization_id = repeated.json()["organization_id"]
    membership = find_membership(memberships_of(browser), organization_id)
    assert membership["role"] == "admin"
