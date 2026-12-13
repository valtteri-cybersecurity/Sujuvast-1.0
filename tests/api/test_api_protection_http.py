"""Protection of every API route over HTTP on real PostgreSQL (SEC-V1-03).

The real route table of the application is walked, so a new route cannot be
left out of these tests: test_cases_cover_every_organization_route fails when a
route has no case. The application runs with a REAL security runtime and the
real application account (see auth_http_support.py). Two organizations A and B
hold business data; the sessions of the users are issued by the real session
service and travel in the session cookie.

What is shown for every route:

- no cookie, only an MFA cookie, an unknown session token: 401
- a valid session without X-Organization-Id: 422
- a valid session with an organization that the user is not a member of, or
  that does not exist: 403 (the organization boundary holds over HTTP)
- an inactive membership, a deactivated account, a revoked session, a
  deactivated organization: denied
- an unsafe method with the session cookie but without CSRF token or with a
  wrong Origin: 403 and no change

Then the cross-organization behavior (a row of another organization behaves
like a row that does not exist), the roles per organization, the privileged
fields that no route accepts, CORS, the security headers and the interactive
documentation.
"""

import importlib

import pytest

from carelog.api import main as main_module
from carelog.api.main import app
from carelog.api.session_transport import CSRF_COOKIE_NAME
from carelog.api.session_transport import MFA_COOKIE_NAME
from carelog.api.session_transport import SESSION_COOKIE_NAME
from carelog.api.startup_gate import STARTUP_CHECKED_ATTRIBUTE
from carelog.api.startup_gate import record_startup_check
from carelog.database.repositories.advance_auth_generation import advance_auth_generation
from carelog.security import session_service
from carelog.security.tokens import generate_token
from carelog.services.organizations import set_organization_active
from tests.api.auth_http_support import FOREIGN_ORIGIN
from tests.api.auth_http_support import LOGIN_PATH
from tests.api.auth_http_support import LOGOUT_ALL_PATH
from tests.api.auth_http_support import LOGOUT_PATH
from tests.api.auth_http_support import ORIGIN
from tests.api.auth_http_support import SESSION_PATH
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import build_route_cases
from tests.api.auth_http_support import error_signature
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import list_routes
from tests.api.auth_http_support import offline_runtime
from tests.api.auth_http_support import runtime_roles
from tests.api.auth_http_support import send_case
from tests.api.auth_http_support import take_snapshot
from tests.api.auth_http_support import world
from tests.postgres_helpers import insert_pending_identity
from tests.test_session_service import WIDE_POLICY
from tests.test_session_service import ledger_max

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, http_env, offline_runtime, runtime_roles, world)

AUTHENTICATION_REQUIRED = {"detail": "Authentication required"}
FORBIDDEN = {"detail": "Forbidden"}
INVALID_INPUT = {"detail": "Invalid input"}

MISSING_ID = 9_999_999
ALIAS_ROUTE_PREFIX = "/api/v1/alias-clients"
UNKNOWN_ORGANIZATION = 2_000_000

PATH_KIND_NAMES = (
    "client",
    "service",
    "trip",
    "visit",
    "note",
    "expense",
    "user",
    "invitation",
)

PUBLIC_ROUTE_LIST = (
    ("GET", "/health"),
    ("GET", "/ready"),
    ("GET", "/openapi.json"),
    ("GET", "/docs"),
    ("GET", "/docs/oauth2-redirect"),
    ("GET", "/redoc"),
    ("GET", "/api/v1/auth/csrf"),
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/mfa"),
    ("POST", "/api/v1/auth/logout"),
    # SEC-V1-04: the request for a password reset has no session and no token
    ("POST", "/api/v1/auth/password-reset/request"),
)

# The routes that need a session but no organization
SESSION_ROUTE_LIST = (
    ("GET", "/api/v1/auth/session"),
    ("POST", "/api/v1/auth/logout-all"),
    # SEC-V1-04: the account lifecycle of a signed-in person
    ("GET", "/api/v1/auth/organizations"),
    ("GET", "/api/v1/auth/mfa/status"),
    ("POST", "/api/v1/auth/step-up"),
    ("POST", "/api/v1/auth/password"),
    ("POST", "/api/v1/auth/mfa/authenticator"),
    ("POST", "/api/v1/auth/mfa/authenticator/confirm"),
    ("POST", "/api/v1/auth/mfa/recovery-codes"),
    ("POST", "/api/v1/auth/invitations/accept"),
    ("POST", "/api/v1/platform/organizations"),
)

# SEC-V1-04: the routes that a person without a session uses with a token (an
# emailed token in the body, or a process cookie)
TOKEN_ROUTE_LIST = (
    ("POST", "/api/v1/auth/invitations/inspect"),
    ("POST", "/api/v1/auth/invitations/redeem"),
    ("POST", "/api/v1/auth/password-reset/complete"),
    ("POST", "/api/v1/auth/activation/authenticator"),
    ("POST", "/api/v1/auth/activation/complete"),
    ("POST", "/api/v1/auth/mfa/recovery"),
    ("POST", "/api/v1/auth/recovery/authenticator"),
    ("POST", "/api/v1/auth/recovery/complete"),
)

# The organization routes of the lifecycle (SEC-V1-04). Everything else with
# "organization" in its path is refused below: the operator functions of the
# organization (create, add a member, set the active flag) have no route.
REVIEWED_ORGANIZATION_ROUTES = (
    ("GET", "/api/v1/organization"),
    ("GET", "/api/v1/auth/organizations"),
    ("POST", "/api/v1/platform/organizations"),
    ("GET", "/api/v1/organization/invitations"),
    ("POST", "/api/v1/organization/invitations"),
    ("DELETE", "/api/v1/organization/invitations/{invitation_id}"),
    ("POST", "/api/v1/organization/invitations/{invitation_id}/resend"),
)


# HELPERS


def dummy_ids():
    ids = {}
    for kind in PATH_KIND_NAMES:
        ids[kind] = 1
    return ids


def missing_ids():
    ids = {}
    for kind in PATH_KIND_NAMES:
        ids[kind] = MISSING_ID
    return ids


def organization_cases():
    return build_route_cases(dummy_ids())


def describe(case):
    return case.method + " " + case.template


def run_cases(browser, cases, org, **keywords):
    results = []
    for case in cases:
        results.append((case, send_case(browser, case, org, **keywords)))
    return results


def status_failures(results, expected_status, expected_body):
    # Every route that did not answer as expected, as readable text
    failures = []
    for case, response in results:
        if response.status_code != expected_status:
            failures.append(describe(case) + " -> " + str(response.status_code))
            continue
        if response.json() != expected_body:
            failures.append(describe(case) + " -> body " + response.text)
    return failures


def session_route_requests():
    # The routes that need a session but no organization
    requests = []
    for method, path in SESSION_ROUTE_LIST:
        requests.append((method, path))
    return requests


def send_session_route(browser, method, path, **keywords):
    return browser.send(method, path, **keywords)


def has_id_placeholder(case):
    return "{" in case.template


def id_cases(cases):
    # The routes that name a row: through the path, or in the body
    chosen = []
    for case in cases:
        if has_id_placeholder(case):
            chosen.append(case)
        elif case.template == "/api/v1/visits/planned" and case.method == "POST":
            chosen.append(case)
        elif case.template == "/api/v1/visits/completed" and case.method == "POST":
            chosen.append(case)
    return chosen


def outcome_of(response):
    return (response.status_code, response.text)


def ids_of(rows):
    ids = []
    for row in rows:
        ids.append(row["id"])
    return sorted(ids)


def emails_of(rows):
    emails = []
    for row in rows:
        emails.append(row["email"])
    return emails


# A. THE ROUTE TABLE


def test_cases_cover_every_organization_route():
    covered = set()
    for case in organization_cases():
        covered.add((case.method, case.template))

    found = set()
    for info in list_routes():
        if info.kind == "organization":
            found.add((info.method, info.path))

    # A new route needs a case here, so it is tested in every way below
    assert found == covered


def test_only_the_reviewed_routes_are_public_token_or_session_only():
    public = set()
    token = set()
    session_only = set()
    for info in list_routes():
        if info.kind == "public":
            public.add((info.method, info.path))
        elif info.kind == "token":
            token.add((info.method, info.path))
        elif info.kind == "session":
            session_only.add((info.method, info.path))

    assert public == set(PUBLIC_ROUTE_LIST)
    assert token == set(TOKEN_ROUTE_LIST)
    assert session_only == set(SESSION_ROUTE_LIST)


def test_organization_routes_have_no_operator_function():
    paths = []
    for info in list_routes():
        paths.append((info.method, info.path))
        text = info.path.lower()
        assert "member" not in text
        assert "operator" not in text
        assert "admin" not in text
        if "organization" in text:
            # Only the reviewed routes exist: the own organization, the own
            # memberships, the invitations of the organization and the
            # provisioning of a new organization
            assert (info.method, info.path) in REVIEWED_ORGANIZATION_ROUTES
    assert ("GET", "/api/v1/organization") in paths
    for reviewed in REVIEWED_ORGANIZATION_ROUTES:
        assert reviewed in paths


# B. NO SESSION


def test_every_protected_route_without_a_cookie_is_401(offline_runtime):
    browser = Browser()
    failures = []

    results = run_cases(browser, organization_cases(), 1)
    failures.extend(status_failures(results, 401, AUTHENTICATION_REQUIRED))
    for method, path in session_route_requests():
        response = send_session_route(browser, method, path)
        if response.status_code != 401 or response.json() != AUTHENTICATION_REQUIRED:
            failures.append(method + " " + path + " -> " + str(response.status_code))

    assert failures == []
    for response in browser.history:
        assert len(response.headers.get_list("set-cookie")) <= 1
        assert response.headers["cache-control"] == "no-store"


def test_every_protected_route_without_a_cookie_is_401_without_the_header_too(
    offline_runtime,
):
    browser = Browser()

    results = run_cases(browser, organization_cases(), None)

    assert status_failures(results, 401, AUTHENTICATION_REQUIRED) == []


def test_every_protected_route_with_only_an_mfa_cookie_is_401(offline_runtime):
    browser = Browser()
    browser.cookies[MFA_COOKIE_NAME] = generate_token()
    failures = []

    results = run_cases(browser, organization_cases(), 1)
    failures.extend(status_failures(results, 401, AUTHENTICATION_REQUIRED))
    for method, path in session_route_requests():
        response = send_session_route(browser, method, path)
        if response.status_code != 401:
            failures.append(method + " " + path + " -> " + str(response.status_code))

    assert failures == []


def test_every_protected_route_with_an_unknown_session_token_is_401(http_env):
    browser = Browser()
    browser.cookies[SESSION_COOKIE_NAME] = generate_token()
    failures = []

    results = run_cases(browser, organization_cases(), 1)
    failures.extend(status_failures(results, 401, AUTHENTICATION_REQUIRED))
    for method, path in session_route_requests():
        response = send_session_route(browser, method, path)
        if response.status_code != 401:
            failures.append(method + " " + path + " -> " + str(response.status_code))

    assert failures == []


def test_malformed_session_tokens_are_401_for_every_route(http_env):
    browser = Browser()
    failures = []
    for token in ("abc", "A" * 42, "A" * 44, "!" * 43, "../../etc/passwd", "A" * 5000):
        browser.cookies[SESSION_COOKIE_NAME] = token
        results = run_cases(browser, organization_cases(), 1)
        failures.extend(status_failures(results, 401, AUTHENTICATION_REQUIRED))

    assert failures == []


# C. A VALID SESSION WITHOUT OR WITH A BAD ORGANIZATION


def test_every_route_needs_the_organization_header(world):
    browser = world.browser("alice")
    before = take_snapshot(world.env.cursor)

    results = run_cases(browser, build_route_cases(world.ids["A"]), None)

    assert status_failures(results, 422, INVALID_INPUT) == []
    assert take_snapshot(world.env.cursor) == before


@pytest.mark.parametrize("value", ["0", "-1", "abc", "1.5", "", " ", "1 2", "+1", "0x1", "1e3", "99999999999"])
def test_every_route_refuses_a_bad_organization_header(world, value):
    browser = world.browser("alice")
    before = take_snapshot(world.env.cursor)

    results = run_cases(
        browser,
        build_route_cases(world.ids["A"]),
        None,
        headers={"x-organization-id": value},
    )

    assert status_failures(results, 422, INVALID_INPUT) == []
    assert take_snapshot(world.env.cursor) == before


def test_a_list_in_the_organization_header_is_refused(world):
    browser = world.browser("alice")
    org_a = str(world.org["A"])
    org_b = str(world.org["B"])
    both = {"x-organization-id": org_a + "," + org_b}

    results = run_cases(browser, build_route_cases(world.ids["A"]), None, headers=both)

    assert status_failures(results, 422, INVALID_INPUT) == []


def test_every_route_refuses_an_organization_of_which_the_user_is_no_member(world):
    env = world.env
    before = take_snapshot(env.cursor)
    failures = []

    # alice is an admin of A and has nothing to do with B
    alice = world.browser("alice")
    results = run_cases(alice, build_route_cases(world.ids["A"]), world.org["B"])
    failures.extend(status_failures(results, 403, FORBIDDEN))

    # bob is an admin of B and has nothing to do with A
    bob = world.browser("bob")
    results = run_cases(bob, build_route_cases(world.ids["B"]), world.org["A"])
    failures.extend(status_failures(results, 403, FORBIDDEN))

    # outsider is a member of nothing
    outsider = world.browser("outsider")
    for org_name in ("A", "B"):
        results = run_cases(
            outsider, build_route_cases(world.ids[org_name]), world.org[org_name]
        )
        failures.extend(status_failures(results, 403, FORBIDDEN))

    assert failures == []
    assert take_snapshot(env.cursor) == before


def test_a_nonexistent_organization_gives_the_same_403(world):
    env = world.env
    before = take_snapshot(env.cursor)
    alice = world.browser("alice")
    cases = build_route_cases(world.ids["A"])

    unknown = run_cases(alice, cases, UNKNOWN_ORGANIZATION)
    foreign = run_cases(alice, cases, world.org["B"])

    assert status_failures(unknown, 403, FORBIDDEN) == []
    assert status_failures(foreign, 403, FORBIDDEN) == []
    for index in range(len(cases)):
        assert error_signature(unknown[index][1]) == error_signature(foreign[index][1])
    assert take_snapshot(env.cursor) == before


def test_organization_cannot_be_chosen_through_the_query_or_the_body(world):
    alice = world.browser("alice")
    own = alice.get("/api/v1/clients", org=world.org["A"])
    with_query = alice.get(
        "/api/v1/clients",
        org=world.org["A"],
        query={"organization_id": world.org["B"], "org": world.org["B"]},
    )
    in_body = alice.post(
        "/api/v1/clients",
        {"first_name": "A", "last_name": "B", "organization_id": world.org["B"]},
        org=world.org["A"],
    )
    no_header = alice.get("/api/v1/clients", query={"organization_id": world.org["A"]})

    assert own.status_code == 200
    assert with_query.json() == own.json()
    assert in_body.status_code == 422
    assert no_header.status_code == 422


# D. THE DATA OF THE ORGANIZATIONS STAYS APART


def test_lists_hold_only_the_rows_of_the_organization(world):
    alice = world.browser("alice")
    bob = world.browser("bob")
    ids_a = world.ids["A"]
    ids_b = world.ids["B"]

    clients_a = alice.get("/api/v1/clients", org=world.org["A"]).json()
    clients_b = bob.get("/api/v1/clients", org=world.org["B"]).json()
    services_a = alice.get("/api/v1/services", org=world.org["A"]).json()
    visits_a = alice.get("/api/v1/visits/planned", org=world.org["A"]).json()
    expenses_a = alice.get("/api/v1/expenses", org=world.org["A"]).json()
    users_a = alice.get("/api/v1/users", org=world.org["A"]).json()

    assert ids_of(clients_a) == [ids_a["client"]]
    assert ids_of(clients_b) == [ids_b["client"]]
    assert ids_of(services_a) == [ids_a["service"]]
    assert ids_b["visit"] not in ids_of(visits_a)
    assert ids_a["visit"] in ids_of(visits_a)
    assert ids_b["expense"] not in ids_of(expenses_a)
    emails = emails_of(users_a)
    assert "bob.sec23@example.com" not in emails
    assert "worker_b.sec23@example.com" not in emails
    assert "alice.sec23@example.com" in emails


@pytest.mark.parametrize(
    "actor,own,other",
    [
        ("alice", "A", "B"),
        ("worker_a", "A", "B"),
        ("bob", "B", "A"),
        ("worker_b", "B", "A"),
        ("dual", "A", "B"),
        ("dual", "B", "A"),
    ],
)
def test_a_row_of_another_organization_behaves_like_a_missing_row(world, actor, own, other):
    env = world.env
    browser = world.browser(actor)
    before = take_snapshot(env.cursor)

    foreign_cases = id_cases(build_route_cases(world.ids[other]))
    missing_cases = id_cases(build_route_cases(missing_ids()))
    assert len(foreign_cases) == len(missing_cases)
    assert len(foreign_cases) >= 25

    failures = []
    for index in range(len(foreign_cases)):
        foreign = send_case(browser, foreign_cases[index], world.org[own])
        missing = send_case(browser, missing_cases[index], world.org[own])
        if outcome_of(foreign) != outcome_of(missing):
            failures.append(
                describe(foreign_cases[index])
                + ": "
                + str(foreign.status_code)
                + " / "
                + str(missing.status_code)
            )

    assert failures == []
    assert take_snapshot(env.cursor) == before


def test_foreign_rows_are_not_in_any_answer_text(world):
    alice = world.browser("alice")
    ids_b = world.ids["B"]
    responses = []
    for case in id_cases(build_route_cases(ids_b)):
        if case.method == "GET":
            responses.append(send_case(alice, case, world.org["A"]))

    assert len(responses) >= 10
    for response in responses:
        assert "OfB" not in response.text
        assert "Service B" not in response.text
        assert "Note of B" not in response.text
        assert "bob.sec23" not in response.text
        assert "worker_b.sec23" not in response.text


# E. ROLES OF ONE ACCOUNT IN TWO ORGANIZATIONS


def test_a_role_is_decided_per_organization(world):
    env = world.env
    dual = world.browser("dual")
    org_a = world.org["A"]
    org_b = world.org["B"]

    # A worker in A: user administration is refused
    list_a = dual.get("/api/v1/users", org=org_a)
    # An admin in B: allowed, and only the members of B are listed
    list_b = dual.get("/api/v1/users", org=org_b)

    assert list_a.status_code == 403
    assert list_a.json() == FORBIDDEN
    assert list_b.status_code == 200
    emails = emails_of(list_b.json())
    assert "bob.sec23@example.com" in emails
    assert "alice.sec23@example.com" not in emails

    # Changing the role of a member is admin only, in the organization of the
    # request
    worker_a_path = "/api/v1/users/" + str(world.user["worker_a"])
    worker_b_path = "/api/v1/users/" + str(world.user["worker_b"])
    refused = dual.send("PATCH", worker_a_path, body={"role": "admin"}, org=org_a)
    changed = dual.send("PATCH", worker_b_path, body={"role": "admin"}, org=org_b)
    assert refused.status_code == 403
    assert changed.status_code == 204
    env.cursor.execute(
        "SELECT organization_id, role FROM organization_memberships WHERE user_id = %s "
        "ORDER BY organization_id",
        (world.user["worker_b"],),
    )
    assert env.cursor.fetchall() == [(org_b, "admin")]
    env.cursor.execute(
        "SELECT role FROM organization_memberships WHERE user_id = %s",
        (world.user["worker_a"],),
    )
    assert env.cursor.fetchall() == [("worker",)]

    # Changing the worker of a visit is admin only
    visit_a = world.ids["A"]["visit"]
    visit_b = world.ids["B"]["visit"]
    as_worker = dual.send(
        "PATCH",
        "/api/v1/visits/" + str(visit_a) + "/worker",
        body={"user_id": world.user["worker_a"]},
        org=org_a,
    )
    as_admin = dual.send(
        "PATCH",
        "/api/v1/visits/" + str(visit_b) + "/worker",
        body={"user_id": world.user["worker_b"]},
        org=org_b,
    )
    assert as_worker.status_code == 403
    assert as_admin.status_code == 204


def test_the_global_role_of_an_account_is_not_an_authorization(world):
    # "dual" has the global role admin and is only a worker in A
    dual = world.browser("dual")
    org_a = world.org["A"]
    before = take_snapshot(world.env.cursor)

    for method, path, body in (
        ("GET", "/api/v1/users", None),
        ("PATCH", "/api/v1/users/" + str(world.user["worker_a"]), {"role": "admin"}),
        ("POST", "/api/v1/users/" + str(world.user["worker_a"]) + "/deactivate", None),
    ):
        response = dual.send(method, path, body=body, org=org_a)
        assert response.status_code == 403
        assert response.json() == FORBIDDEN

    assert take_snapshot(world.env.cursor) == before


def test_a_worker_cannot_use_the_admin_functions_of_the_own_organization(world):
    worker = world.browser("worker_a")
    org_a = world.org["A"]
    before = take_snapshot(world.env.cursor)

    users = worker.get("/api/v1/users", org=org_a)
    promoted = worker.send(
        "PATCH",
        "/api/v1/users/" + str(world.user["worker_a"]),
        body={"role": "admin"},
        org=org_a,
    )

    for response in (users, promoted):
        assert response.status_code == 403
    assert take_snapshot(world.env.cursor) == before


# F. DENIED STATES


def test_inactive_membership_is_denied_on_every_route(world):
    env = world.env
    worker = world.browser("worker_a")
    env.cursor.execute(
        "UPDATE organization_memberships SET is_active = false "
        "WHERE user_id = %s AND organization_id = %s",
        (world.user["worker_a"], world.org["A"]),
    )
    before = take_snapshot(env.cursor)

    results = run_cases(worker, build_route_cases(world.ids["A"]), world.org["A"])

    assert status_failures(results, 403, FORBIDDEN) == []
    # The session itself is still valid: the account is only out of A
    assert worker.get(SESSION_PATH).status_code == 200
    assert take_snapshot(env.cursor) == before


def test_deactivated_account_is_denied_on_every_route(world):
    env = world.env
    worker = world.browser("worker_a")
    env.cursor.execute("UPDATE users SET is_active = false, lifecycle_state = 'deactivated' WHERE id = %s", (world.user["worker_a"],))
    before = take_snapshot(env.cursor)
    failures = []

    results = run_cases(worker, build_route_cases(world.ids["A"]), world.org["A"])
    failures.extend(status_failures(results, 401, AUTHENTICATION_REQUIRED))
    for method, path in session_route_requests():
        response = send_session_route(worker, method, path)
        if response.status_code != 401:
            failures.append(method + " " + path + " -> " + str(response.status_code))

    assert failures == []
    assert take_snapshot(env.cursor) == before


def test_revoked_session_is_denied_on_every_route(world):
    env = world.env
    worker = world.browser("worker_a")
    revoked = session_service.revoke_session(
        world.token["worker_a"], env.connect_as_auth, WIDE_POLICY
    )
    assert revoked is True
    before = take_snapshot(env.cursor)
    failures = []

    results = run_cases(worker, build_route_cases(world.ids["A"]), world.org["A"])
    failures.extend(status_failures(results, 401, AUTHENTICATION_REQUIRED))
    for method, path in session_route_requests():
        response = send_session_route(worker, method, path)
        if response.status_code != 401:
            failures.append(method + " " + path + " -> " + str(response.status_code))

    assert failures == []
    assert take_snapshot(env.cursor) == before


def test_deactivated_organization_is_denied_on_every_route(world):
    env = world.env
    alice = world.browser("alice")
    assert set_organization_active(world.org["A"], False) is True
    before = take_snapshot(env.cursor)

    results = run_cases(alice, build_route_cases(world.ids["A"]), world.org["A"])

    assert status_failures(results, 403, FORBIDDEN) == []
    # The other organization of the same user, if any, is not affected
    dual = world.browser("dual")
    assert dual.get("/api/v1/clients", org=world.org["B"]).status_code == 200
    assert dual.get("/api/v1/clients", org=world.org["A"]).status_code == 403
    assert take_snapshot(env.cursor) == before


def test_a_new_generation_denies_every_route(world):
    env = world.env
    alice = world.browser("alice")
    current = ledger_max(env.cursor, world.user["alice"])
    # The owner of the tables appends the next generation
    advance_auth_generation(env.cursor, world.user["alice"], current)

    results = run_cases(alice, build_route_cases(world.ids["A"]), world.org["A"])

    assert status_failures(results, 401, AUTHENTICATION_REQUIRED) == []


# G. CSRF AND ORIGIN OF EVERY UNSAFE ROUTE

UNSAFE_ATTACKS = (
    ("no_csrf_header", {"csrf": False}),
    ("no_csrf_cookie", {"drop_cookies": (CSRF_COOKIE_NAME,)}),
    ("wrong_csrf_header", {"csrf_header_value": "A" * 43}),
    ("no_origin", {"origin": False}),
    ("foreign_origin", {"origin": FOREIGN_ORIGIN}),
    ("null_origin", {"origin": "null"}),
    ("nothing", {"csrf": False, "origin": False}),
)


def test_unsafe_routes_enumerated_from_the_route_table_are_all_covered():
    unsafe_in_table = set()
    for info in list_routes():
        if info.kind == "organization":
            if info.method not in ("GET", "HEAD", "OPTIONS"):
                unsafe_in_table.add((info.method, info.path))

    unsafe_cases = set()
    for case in organization_cases():
        if case.is_unsafe:
            unsafe_cases.add((case.method, case.template))

    assert unsafe_in_table == unsafe_cases
    assert len(unsafe_cases) >= 15


@pytest.mark.parametrize("name,keywords", UNSAFE_ATTACKS)
def test_every_unsafe_route_with_a_session_needs_origin_and_csrf(world, name, keywords):
    env = world.env
    alice = world.browser("alice")
    alice.fetch_csrf()
    before = take_snapshot(env.cursor)
    failures = []

    unsafe = []
    for case in build_route_cases(world.ids["A"]):
        if case.is_unsafe:
            unsafe.append(case)
    for case in unsafe:
        response = send_case(alice, case, world.org["A"], **keywords)
        if response.status_code != 403 or response.json() != FORBIDDEN:
            failures.append(describe(case) + " -> " + str(response.status_code))
    response = alice.post(LOGOUT_ALL_PATH, **keywords)
    if response.status_code != 403:
        failures.append("POST logout-all -> " + str(response.status_code))
    response = alice.post(LOGOUT_PATH, **keywords)
    if response.status_code != 403:
        failures.append("POST logout -> " + str(response.status_code))

    assert failures == []
    assert take_snapshot(env.cursor) == before
    # Nothing was revoked either
    assert alice.get(SESSION_PATH).status_code == 200


def unsafe_lifecycle_routes():
    # Every unsafe route of the account lifecycle: the request for a reset, the
    # token routes and the session routes
    routes = []
    for method, path in PUBLIC_ROUTE_LIST:
        if path == "/api/v1/auth/password-reset/request":
            routes.append((method, path))
    for method, path in TOKEN_ROUTE_LIST:
        routes.append((method, path))
    for method, path in SESSION_ROUTE_LIST:
        if method != "GET":
            routes.append((method, path))
    return routes


def test_the_unsafe_lifecycle_routes_are_enumerated_from_the_route_table():
    in_table = set()
    for info in list_routes():
        if info.kind in ("token", "session", "public"):
            if info.method not in ("GET", "HEAD", "OPTIONS"):
                in_table.add((info.method, info.path))

    listed = set(unsafe_lifecycle_routes())
    listed.add(("POST", "/api/v1/auth/login"))
    listed.add(("POST", "/api/v1/auth/mfa"))
    listed.add(("POST", "/api/v1/auth/logout"))

    assert in_table == listed


@pytest.mark.parametrize("name,keywords", UNSAFE_ATTACKS)
def test_every_unsafe_lifecycle_route_needs_origin_and_csrf(world, name, keywords):
    env = world.env
    alice = world.browser("alice")
    alice.fetch_csrf()
    before = take_snapshot(env.cursor)
    failures = []

    for method, path in unsafe_lifecycle_routes():
        response = alice.send(method, path, **keywords)
        if response.status_code != 403 or response.json() != FORBIDDEN:
            failures.append(method + " " + path + " -> " + str(response.status_code))

    assert failures == []
    assert take_snapshot(env.cursor) == before
    # Nothing was revoked either
    assert alice.get(SESSION_PATH).status_code == 200


def test_the_csrf_token_of_another_browser_is_not_accepted(world):
    alice = world.browser("alice")
    other = Browser()
    other_token = other.fetch_csrf()
    before = take_snapshot(world.env.cursor)

    # The header carries a token that the cookie of alice does not hold
    alice.fetch_csrf()
    response = alice.post(
        "/api/v1/clients",
        {"first_name": "A", "last_name": "B"},
        org=world.org["A"],
        csrf_header_value=other_token,
    )

    assert response.status_code == 403
    assert take_snapshot(world.env.cursor) == before


def test_safe_methods_need_no_csrf_and_do_not_change_anything(world):
    alice = world.browser("alice")
    before = take_snapshot(world.env.cursor)
    get_cases = []
    for case in build_route_cases(world.ids["A"]):
        if not case.is_unsafe:
            get_cases.append(case)

    results = run_cases(alice, get_cases, world.org["A"], csrf=False, origin=False)

    for case, response in results:
        if case.template.startswith(ALIAS_ROUTE_PREFIX):
            # The alias profile is not available yet: a member gets 403.
            assert response.status_code == 403, describe(case)
        else:
            assert response.status_code in (200, 404), describe(case)
    assert take_snapshot(world.env.cursor) == before


# H. PRIVILEGED FIELDS AND NEW ACCOUNTS
#
# SEC-V1-04: no route creates an account. An account starts as a pending
# identity (an invitation) and becomes active by its activation.


def test_user_routes_cannot_set_privileged_fields(world):
    env = world.env
    alice = world.browser("alice")
    org_a = world.org["A"]
    worker_path = "/api/v1/users/" + str(world.user["worker_a"])
    extras = (
        {"password": "synthetic new passphrase"},
        {"password_hash": "x"},
        {"verifier": "x"},
        {"is_active": False},
        {"mfa_secret": "JBSWY3DPEHPK3PXP"},
        {"mfa_enabled": True},
        {"auth_generation": 99},
        {"id": 12345},
        {"email": "priv.sec23@example.com"},
        {"display_name": "Priv"},
        {"lifecycle_state": "deactivated"},
        {"organization_id": world.org["B"]},
        {"is_admin": True},
        {"created_at": "2020-01-01T00:00:00"},
    )
    before = take_snapshot(env.cursor)

    for extra in extras:
        update_body = {"role": "admin"}
        update_body.update(extra)
        updated = alice.send("PATCH", worker_path, body=update_body, org=org_a)
        assert updated.status_code == 422, extra
        assert updated.json() == INVALID_INPUT

    assert take_snapshot(env.cursor) == before
    assert env.count("password_credentials", world.user["worker_a"]) == 1


def test_no_route_creates_an_account(world):
    env = world.env
    alice = world.browser("alice")
    before = take_snapshot(env.cursor)
    body = {"email": "newhire.sec23@example.com", "display_name": "New Hire", "role": "worker"}

    created = alice.post("/api/v1/users", body, org=world.org["A"])

    assert created.status_code == 405
    assert take_snapshot(env.cursor) == before


def test_pending_account_cannot_log_in(world):
    env = world.env
    email = "newhire.sec23@example.com"
    user_id = insert_pending_identity(env.cursor, email)

    assert env.count("password_credentials", user_id) == 0
    assert env.count("mfa_authenticators", user_id) == 0
    assert env.count("sessions", user_id) == 0

    unknown = Browser().login("unknown.sec23@example.com", "synthetic guess one")
    attempts = []
    for password in ("synthetic guess one", "", email, "password", "synthetic new passphrase"):
        attempts.append(Browser().login(email, password))
    for response in attempts:
        assert response.status_code == 401
        assert response.json() == {"detail": "Authentication failed"}
        assert len(response.headers.get_list("set-cookie")) == 0
        assert error_signature(response) == error_signature(unknown)
    assert env.count("sessions", user_id) == 0
    assert env.count("mfa_challenges", user_id) == 0


def test_operator_functions_of_the_organization_have_no_http_route(world):
    env = world.env
    alice = world.browser("alice")
    org_a = world.org["A"]
    before = take_snapshot(env.cursor)
    attempts = (
        ("POST", "/api/v1/organization", {"name": "Evil", "industry": "home_assistance"}),
        ("PATCH", "/api/v1/organization", {"is_active": False}),
        ("PUT", "/api/v1/organization", {"name": "Evil"}),
        ("DELETE", "/api/v1/organization", None),
        ("POST", "/api/v1/organizations", {"name": "Evil"}),
        ("GET", "/api/v1/organizations", None),
        ("POST", "/api/v1/organization/members", {"user_id": 1, "role": "admin"}),
        ("POST", "/api/v1/organization/memberships", {"user_id": 1, "role": "admin"}),
        ("PATCH", "/api/v1/organization/active", {"is_active": False}),
        ("POST", "/api/v1/memberships", {"user_id": 1, "role": "admin"}),
    )

    for method, path, body in attempts:
        response = alice.send(method, path, body=body, org=org_a)
        assert response.status_code in (404, 405), method + " " + path

    assert take_snapshot(env.cursor) == before
    organization = alice.get("/api/v1/organization", org=org_a)
    assert organization.status_code == 200
    assert sorted(organization.json().keys()) == ["id", "industry", "is_active", "name"]


# I. CORS


def test_a_disallowed_origin_gets_no_cors_headers_on_an_authenticated_request(world):
    alice = world.browser("alice")

    response = alice.get(
        "/api/v1/clients", org=world.org["A"], origin=FOREIGN_ORIGIN, csrf=False
    )

    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers
    assert "access-control-allow-credentials" not in response.headers


def test_preflight_of_a_disallowed_origin_is_refused():
    browser = Browser()

    response = browser.send(
        "OPTIONS",
        "/api/v1/clients",
        headers={
            "access-control-request-method": "POST",
            "access-control-request-headers": "x-csrf-token",
        },
        csrf=False,
        origin=FOREIGN_ORIGIN,
    )

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers
    assert "access-control-allow-credentials" not in response.headers


def test_the_module_level_application_allows_no_origin_by_default():
    response = Browser().get(
        "/health", csrf=False, origin=ORIGIN
    )

    # Nothing is configured when the application is imported: no CORS header
    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers


@pytest.fixture
def application_with_origin(monkeypatch):
    # CORS is wired when the module is imported, so the module is imported
    # again with the setting in place. Afterwards the module gets back the
    # very objects of its first import, not a third import: other modules
    # keep references to them (devtools/local_app.py reads
    # main.app.router.lifespan_context when it is loaded, and other tests
    # import main.app), so a new app object would make them stale and make
    # later tests depend on the order of the run.
    original_values = dict(vars(main_module))
    monkeypatch.setenv("CARELOG_ALLOWED_ORIGINS", ORIGIN)
    reloaded = importlib.reload(main_module)
    try:
        yield reloaded.app
    finally:
        monkeypatch.delenv("CARELOG_ALLOWED_ORIGINS", raising=False)
        for name in list(vars(main_module)):
            if name not in original_values:
                delattr(main_module, name)
        for name in original_values:
            setattr(main_module, name, original_values[name])
        assert main_module.app is original_values["app"]


def test_an_allowed_origin_gets_an_exact_echo_and_credentials(application_with_origin):
    browser = Browser(application=application_with_origin)

    response = browser.get("/health", csrf=False, origin=ORIGIN)

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert response.headers["access-control-allow-credentials"] == "true"
    assert "origin" in response.headers["vary"].lower()


def test_an_allowed_origin_preflight_names_only_the_known_methods_and_headers(
    application_with_origin,
):
    browser = Browser(application=application_with_origin)

    response = browser.send(
        "OPTIONS",
        "/api/v1/clients",
        headers={
            "access-control-request-method": "POST",
            "access-control-request-headers": "x-csrf-token, x-organization-id, content-type",
        },
        csrf=False,
        origin=ORIGIN,
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert response.headers["access-control-allow-credentials"] == "true"
    allowed_headers = response.headers["access-control-allow-headers"].lower()
    assert "x-csrf-token" in allowed_headers
    assert "x-organization-id" in allowed_headers
    assert "authorization" not in allowed_headers
    assert "*" not in response.headers["access-control-allow-origin"]
    assert "*" not in allowed_headers


def test_other_origins_get_nothing_even_when_one_is_configured(application_with_origin):
    browser = Browser(application=application_with_origin)
    different = (
        FOREIGN_ORIGIN,
        "null",
        "https://APP.carelog.example",
        ORIGIN + ".evil.example",
        "http://app.carelog.example",
        ORIGIN + ":8443",
        "https://evil.example/https://app.carelog.example",
    )

    for origin in different:
        simple = browser.get("/health", csrf=False, origin=origin)
        assert "access-control-allow-origin" not in simple.headers, origin
        preflight = browser.send(
            "OPTIONS",
            "/api/v1/clients",
            headers={"access-control-request-method": "POST"},
            csrf=False,
            origin=origin,
        )
        assert preflight.status_code == 400, origin
        assert "access-control-allow-origin" not in preflight.headers, origin


def test_preflight_of_an_unlisted_header_or_method_is_refused(application_with_origin):
    browser = Browser(application=application_with_origin)

    bad_header = browser.send(
        "OPTIONS",
        "/api/v1/clients",
        headers={
            "access-control-request-method": "POST",
            "access-control-request-headers": "authorization",
        },
        csrf=False,
        origin=ORIGIN,
    )
    bad_method = browser.send(
        "OPTIONS",
        "/api/v1/clients",
        headers={"access-control-request-method": "TRACE"},
        csrf=False,
        origin=ORIGIN,
    )

    assert bad_header.status_code == 400
    assert bad_method.status_code == 400


# J. SECURITY HEADERS AND DOCUMENTATION


@pytest.fixture
def production(monkeypatch):
    monkeypatch.setenv("CARELOG_ENV", "production")
    monkeypatch.setenv("CARELOG_ALLOWED_HOSTS", "testserver")
    # The recorded startup state is put back as it was, so nothing leaks
    previous = getattr(app.state, STARTUP_CHECKED_ATTRIBUTE, False)
    record_startup_check(app, True)
    try:
        yield
    finally:
        record_startup_check(app, previous)


def assert_security_headers(response):
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "default-src 'none'" in response.headers["content-security-policy"]
    assert response.headers["cross-origin-opener-policy"] == "same-origin"
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
    assert "server" not in response.headers


def test_security_headers_are_on_every_kind_of_answer(world):
    alice = world.browser("alice")
    org_a = world.org["A"]
    responses = [
        alice.get("/api/v1/clients", org=org_a),
        alice.get("/api/v1/clients"),
        alice.get("/api/v1/clients", org=world.org["B"]),
        alice.get("/api/v1/clients/" + str(MISSING_ID), org=org_a),
        alice.get("/api/v1/does-not-exist", org=org_a),
        alice.send("DELETE", "/api/v1/clients", org=org_a),
        alice.post("/api/v1/clients", {"first_name": "A", "last_name": "B"}, org=org_a, csrf=False),
        Browser().get("/api/v1/clients"),
        Browser().get("/health"),
        Browser().get("/api/v1/auth/session"),
    ]

    statuses = []
    for response in responses:
        assert_security_headers(response)
        statuses.append(response.status_code)
    assert 200 in statuses
    assert 401 in statuses
    assert 403 in statuses
    assert 404 in statuses
    assert 405 in statuses
    assert 422 in statuses
    for response in responses[:8]:
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["pragma"] == "no-cache"


def test_an_unknown_host_is_refused_before_the_session_is_read(world):
    alice = world.browser("alice")

    response = alice.get(
        "/api/v1/clients", org=world.org["A"], headers={"host": "evil.example"}
    )

    assert response.status_code == 400
    assert response.json() == {"detail": "Bad request"}
    assert_security_headers(response)


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_documentation_exists_in_development(path):
    response = Browser().get(path, csrf=False, origin=False)

    assert response.status_code == 200


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"])
def test_documentation_does_not_exist_in_production(production, path):
    response = Browser().get(path, csrf=False, origin=False)

    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}
    assert_security_headers(response)
    assert "strict-transport-security" in response.headers


def test_openapi_describes_no_route_that_is_not_in_the_route_table():
    response = Browser().get("/openapi.json", csrf=False, origin=False)

    paths = response.json()["paths"]
    described = set()
    for path in paths:
        for method in paths[path]:
            described.add((method.upper(), path))
    in_table = set()
    for info in list_routes():
        if info.path not in ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"):
            in_table.add((info.method, info.path))
    assert described <= in_table
    for info in list_routes():
        if info.kind == "organization":
            assert (info.method, info.path) in described


def test_production_still_refuses_an_unauthenticated_api_request(production):
    browser = Browser()

    read = browser.get("/api/v1/clients", org=1)
    write = browser.post("/api/v1/clients", {"first_name": "A", "last_name": "B"}, org=1)

    assert read.status_code == 401
    assert write.status_code == 401
    assert read.headers["cache-control"] == "no-store"
    assert "strict-transport-security" in read.headers


def test_login_route_is_not_reachable_with_the_get_method():
    response = Browser().get(LOGIN_PATH, csrf=False, origin=False)

    assert response.status_code == 405
