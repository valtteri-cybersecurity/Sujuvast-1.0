"""The member invitation endpoints over HTTP on real PostgreSQL (SEC-V1-04, P4).

An admin of the selected organization invites a person by email, lists the
invitations of the organization, revokes one and sends one again. The tests use
the REAL application with a REAL security runtime (see auth_http_support.py):
the real invitation issuer, the real notifier with an in-memory mailbox, and the
sessions of the two organizations A and B of the world fixture.

What is shown:

- an admin issues an invitation, and the token is only in the mail
- the answer is the same for every kind of address
- a worker, an admin of another organization and a stranger get nothing
- the list, the revocation (repeatable) and the resend (the old token dies)
- a bad request, the cap, the rate limit and a missing part of the wiring
- a failed delivery does not change the answer

Every account, password, email and key is synthetic.
"""

import dataclasses

import pytest

from carelog.api.session_transport import SESSION_COOKIE_NAME
from carelog.notifications.provider import KIND_INVITATION_EXISTING_ACCOUNT
from carelog.notifications.provider import KIND_INVITATION_NEW_ACCOUNT
from carelog.security.lifecycle_gates import InvitationIssuer
from carelog.security.lifecycle_policy import DEVELOPMENT_INVITATION_ISSUE_POLICY
from carelog.security.lifecycle_policy import DEVELOPMENT_LIFECYCLE_POLICY
from tests.document_support import accept_body
from tests.document_support import acknowledgements
from tests.api.auth_http_support import FOREIGN_ORIGIN
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import assert_generic_unavailable
from tests.api.auth_http_support import error_signature
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import relaxed_policy
from tests.api.auth_http_support import runtime_roles
from tests.api.auth_http_support import seed_account
from tests.api.auth_http_support import world
from tests.postgres_helpers import insert_pending_identity

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, http_env, runtime_roles, world)

INVITATIONS_PATH = "/api/v1/organization/invitations"
REDEEM_PATH = "/api/v1/auth/invitations/redeem"
ACCEPT_PATH = "/api/v1/auth/invitations/accept"

FORBIDDEN = {"detail": "Forbidden"}
NOT_FOUND = {"detail": "Invitation not found"}
CONFLICT = {"detail": "Conflict"}
INVALID_INPUT = {"detail": "Invalid input"}
AUTHENTICATION_REQUIRED = {"detail": "Authentication required"}
AUTHENTICATION_FAILED = {"detail": "Authentication failed"}
TOO_MANY_REQUESTS = {"detail": "Too many requests"}

NEW_PASSWORD = "synthetic invitation passphrase 3"

# An id that no invitation has
UNKNOWN_ID = 999999999

MOST_ATTEMPTS = 10


# HELPERS


def invitation_path(invitation_id, suffix=""):
    return INVITATIONS_PATH + "/" + str(invitation_id) + suffix


def issue(browser, org, email, role="worker"):
    return browser.post(INVITATIONS_PATH, {"email": email, "role": role}, org=org)


def assert_no_store(response):
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"


def assert_no_cookies_set(response):
    assert len(response.headers.get_list("set-cookie")) == 0


def header_names(response):
    names = []
    for name in response.headers.keys():
        names.append(name)
    return sorted(names)


def last_mail(env):
    messages = env.mailbox.messages
    return messages[len(messages) - 1]


def redeem_body(token):
    return {
        "invitation_token": token,
        "display_name": "Invited Person",
        "acknowledgements": acknowledgements(),
        "new_password": NEW_PASSWORD,
    }


def find_item(items, invitation_id):
    for item in items:
        if item["id"] == invitation_id:
            return item
    return None


# A. ISSUING


def test_an_admin_issues_an_invitation_and_the_token_is_only_in_the_mail(world):
    env = world.env
    alice = world.browser("alice")
    before = env.count("invitations")

    response = issue(alice, world.org["A"], "first.sec27@example.com")

    assert response.status_code == 202
    body = response.json()
    assert sorted(body.keys()) == ["invitation_id", "status"]
    assert body["status"] == "pending"
    assert type(body["invitation_id"]) is int
    assert_no_store(response)
    assert_no_cookies_set(response)
    assert env.count("invitations") == before + 1
    assert len(env.mailbox.messages) == 1
    mail = last_mail(env)
    assert mail.kind == KIND_INVITATION_NEW_ACCOUNT
    assert mail.recipient == "first.sec27@example.com"
    assert len(mail.link_token) == 43
    # The token is in the mail only
    assert mail.link_token not in response.text
    assert mail.link_token not in str(response.headers)


def test_the_role_of_the_invitation_is_the_role_that_the_admin_chose(world):
    alice = world.browser("alice")
    org_a = world.org["A"]

    as_admin = issue(alice, org_a, "role.admin.sec27@example.com", role="admin")
    as_worker = issue(alice, org_a, "role.worker.sec27@example.com", role="worker")

    items = alice.get(INVITATIONS_PATH, org=org_a).json()
    assert find_item(items, as_admin.json()["invitation_id"])["role"] == "admin"
    assert find_item(items, as_worker.json()["invitation_id"])["role"] == "worker"


def test_the_answer_is_the_same_for_every_kind_of_address(world):
    env = world.env
    alice = world.browser("alice")
    insert_pending_identity(env.cursor, "pending.sec27@example.com")
    seed_account(env, "gone.sec27@example.com", with_mfa=False, is_active=False)
    addresses = (
        "brand.new.sec27@example.com",
        # An active identity of the other organization
        "bob.sec23@example.com",
        "pending.sec27@example.com",
        "gone.sec27@example.com",
    )

    responses = []
    for address in addresses:
        responses.append(issue(alice, world.org["A"], address))

    for response in responses:
        assert response.status_code == 202
        assert sorted(response.json().keys()) == ["invitation_id", "status"]
        assert response.json()["status"] == "pending"
        assert header_names(response) == header_names(responses[0])
    # Only the mail differs: an active identity gets the text for an account
    kinds = []
    for message in env.mailbox.messages:
        kinds.append(message.kind)
    assert kinds == [
        KIND_INVITATION_NEW_ACCOUNT,
        KIND_INVITATION_EXISTING_ACCOUNT,
        KIND_INVITATION_NEW_ACCOUNT,
        KIND_INVITATION_NEW_ACCOUNT,
    ]


def test_an_active_member_of_the_organization_is_not_invited_again(world):
    env = world.env
    alice = world.browser("alice")
    before = env.count("invitations")

    response = issue(alice, world.org["A"], "worker_a.sec23@example.com")

    assert response.status_code == 422
    assert response.json() == INVALID_INPUT
    assert env.count("invitations") == before
    assert len(env.mailbox.messages) == 0


def test_an_identity_of_another_organization_can_be_invited(world):
    # A membership elsewhere is not a reason to refuse: the answer is the same
    alice = world.browser("alice")

    response = issue(alice, world.org["A"], "worker_b.sec23@example.com")

    assert response.status_code == 202


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"email": "", "role": "worker"},
        {"email": "not-an-email", "role": "worker"},
        {"email": "a" * 300 + "@example.com", "role": "worker"},
        {"email": "valid.sec27@example.com", "role": "owner"},
        {"email": "valid.sec27@example.com"},
        {"email": 5, "role": "worker"},
        {"email": "valid.sec27@example.com", "role": "worker", "organization_id": 1},
        {"email": "valid.sec27@example.com", "role": "worker", "status": "accepted"},
        {"email": "valid.sec27@example.com", "role": "worker", "invited_by_user_id": 1},
    ],
)
def test_a_bad_invitation_request_is_refused_and_changes_nothing(world, body):
    env = world.env
    alice = world.browser("alice")
    before = env.count("invitations")

    response = alice.post(INVITATIONS_PATH, body, org=world.org["A"])

    assert response.status_code == 422
    assert response.json() == INVALID_INPUT
    assert env.count("invitations") == before
    assert len(env.mailbox.messages) == 0


def test_the_organization_header_is_required_and_must_be_a_number(world):
    alice = world.browser("alice")
    body = {"email": "header.sec27@example.com", "role": "worker"}

    missing = alice.post(INVITATIONS_PATH, body)
    not_a_number = alice.post(INVITATIONS_PATH, body, org="abc")

    for response in (missing, not_a_number):
        assert response.status_code == 422
        assert response.json() == INVALID_INPUT
    assert len(world.env.mailbox.messages) == 0


# B. WHO MAY MANAGE INVITATIONS


def test_a_worker_cannot_manage_invitations(world):
    env = world.env
    worker = world.browser("worker_a")
    org_a = world.org["A"]
    invitation_id = world.ids["A"]["invitation"]
    before = env.count("invitations")

    responses = (
        issue(worker, org_a, "worker.try.sec27@example.com"),
        worker.get(INVITATIONS_PATH, org=org_a),
        worker.send("DELETE", invitation_path(invitation_id), org=org_a),
        worker.post(invitation_path(invitation_id, "/resend"), org=org_a),
    )

    for response in responses:
        assert response.status_code == 403
        assert response.json() == FORBIDDEN
    assert env.count("invitations") == before
    assert len(env.mailbox.messages) == 0


def test_an_admin_of_another_organization_cannot_manage_these_invitations(world):
    env = world.env
    bob = world.browser("bob")
    org_a = world.org["A"]
    invitation_id = world.ids["A"]["invitation"]
    before = env.count("invitations")

    # The header selects an organization, and bob is no member of it
    responses = (
        issue(bob, org_a, "bob.try.sec27@example.com"),
        bob.get(INVITATIONS_PATH, org=org_a),
        bob.send("DELETE", invitation_path(invitation_id), org=org_a),
        bob.post(invitation_path(invitation_id, "/resend"), org=org_a),
    )

    for response in responses:
        assert response.status_code == 403
        assert response.json() == FORBIDDEN
    assert env.count("invitations") == before
    assert len(env.mailbox.messages) == 0


def test_a_foreign_invitation_looks_exactly_like_a_missing_one(world):
    env = world.env
    bob = world.browser("bob")
    org_b = world.org["B"]
    foreign_id = world.ids["A"]["invitation"]

    revoke_foreign = bob.send("DELETE", invitation_path(foreign_id), org=org_b)
    revoke_missing = bob.send("DELETE", invitation_path(UNKNOWN_ID), org=org_b)
    resend_foreign = bob.post(invitation_path(foreign_id, "/resend"), org=org_b)
    resend_missing = bob.post(invitation_path(UNKNOWN_ID, "/resend"), org=org_b)

    for response in (revoke_foreign, revoke_missing, resend_foreign, resend_missing):
        assert response.status_code == 404
        assert response.json() == NOT_FOUND
        assert_no_store(response)
    assert error_signature(revoke_foreign) == error_signature(revoke_missing)
    assert error_signature(resend_foreign) == error_signature(resend_missing)
    # Nothing of organization A changed, and no mail was sent
    items = world.browser("alice").get(INVITATIONS_PATH, org=world.org["A"]).json()
    assert find_item(items, foreign_id)["status"] == "pending"
    assert len(env.mailbox.messages) == 0


def test_the_routes_need_a_session(http_env):
    browser = Browser()

    responses = (
        browser.get(INVITATIONS_PATH, org=1),
        browser.post(INVITATIONS_PATH, {"email": "a@example.com", "role": "worker"}, org=1),
        browser.send("DELETE", invitation_path(1), org=1),
        browser.post(invitation_path(1, "/resend"), org=1),
    )

    for response in responses:
        assert response.status_code == 401
        assert response.json() == AUTHENTICATION_REQUIRED
        assert_no_cookies_set(response)
    assert len(http_env.mailbox.messages) == 0


def test_the_unsafe_routes_need_the_csrf_token_and_the_origin(world):
    env = world.env
    alice = world.browser("alice")
    org_a = world.org["A"]
    invitation_id = world.ids["A"]["invitation"]
    body = {"email": "csrf.sec27@example.com", "role": "worker"}
    before = env.count("invitations")

    responses = (
        alice.post(INVITATIONS_PATH, body, org=org_a, csrf=False),
        alice.post(INVITATIONS_PATH, body, org=org_a, origin=FOREIGN_ORIGIN),
        alice.send("DELETE", invitation_path(invitation_id), org=org_a, csrf=False),
        alice.send("DELETE", invitation_path(invitation_id), org=org_a, origin=FOREIGN_ORIGIN),
        alice.post(invitation_path(invitation_id, "/resend"), org=org_a, csrf=False),
        alice.post(invitation_path(invitation_id, "/resend"), org=org_a, origin=FOREIGN_ORIGIN),
    )

    for response in responses:
        assert response.status_code == 403
        assert response.json() == FORBIDDEN
    assert env.count("invitations") == before
    assert len(env.mailbox.messages) == 0
    items = alice.get(INVITATIONS_PATH, org=org_a).json()
    assert find_item(items, invitation_id)["status"] == "pending"


# C. LISTING


def test_the_list_shows_the_own_organization_only_and_no_secret(world):
    alice = world.browser("alice")
    org_a = world.org["A"]
    issue(alice, org_a, "listed.sec27@example.com")
    seeded_id = world.ids["A"]["invitation"]

    response = alice.get(INVITATIONS_PATH, org=org_a)

    assert response.status_code == 200
    assert_no_store(response)
    items = response.json()
    assert len(items) == 2
    # Newest first
    assert items[0]["email"] == "listed.sec27@example.com"
    for item in items:
        assert sorted(item.keys()) == [
            "email",
            "expires_at",
            "id",
            "issued_at",
            "role",
            "status",
        ]
    assert find_item(items, seeded_id)["status"] == "pending"
    # Organization B has its own invitation: it is not here
    assert "invited.b.sec23@example.com" not in response.text
    assert find_item(items, world.ids["B"]["invitation"]) is None
    text = response.text.lower()
    assert "token" not in text
    assert "digest" not in text


def test_a_get_never_changes_an_invitation(world):
    alice = world.browser("alice")
    org_a = world.org["A"]
    seeded_id = world.ids["A"]["invitation"]

    first = alice.get(INVITATIONS_PATH, org=org_a).json()
    second = alice.get(INVITATIONS_PATH, org=org_a).json()

    assert first == second
    assert find_item(second, seeded_id)["status"] == "pending"
    assert len(world.env.mailbox.messages) == 0


# D. REVOKING


def test_revoking_ends_the_invitation_and_can_be_repeated(world):
    alice = world.browser("alice")
    org_a = world.org["A"]
    invitation_id = world.ids["A"]["invitation"]

    first = alice.send("DELETE", invitation_path(invitation_id), org=org_a)
    second = alice.send("DELETE", invitation_path(invitation_id), org=org_a)

    for response in (first, second):
        assert response.status_code == 204
        assert response.content == b""
        assert_no_store(response)
    items = alice.get(INVITATIONS_PATH, org=org_a).json()
    assert find_item(items, invitation_id)["status"] == "revoked"


def test_a_revoked_invitation_cannot_be_redeemed(world):
    env = world.env
    alice = world.browser("alice")
    org_a = world.org["A"]
    issued = issue(alice, org_a, "revoked.sec27@example.com")
    token = last_mail(env).link_token

    revoked = alice.send("DELETE", invitation_path(issued.json()["invitation_id"]), org=org_a)
    redeemed = Browser().post(REDEEM_PATH, redeem_body(token))

    assert revoked.status_code == 204
    assert redeemed.status_code == 401
    assert redeemed.json() == AUTHENTICATION_FAILED
    assert env.count("users") == len(world.user)


def test_an_accepted_invitation_cannot_be_revoked(world):
    env = world.env
    alice = world.browser("alice")
    org_a = world.org["A"]
    carol = seed_account(env, "carol.sec27@example.com")
    issued = issue(alice, org_a, carol.email)
    token = last_mail(env).link_token
    carol_browser = Browser()
    carol_browser.full_login(env, carol)
    accepted = carol_browser.post(ACCEPT_PATH, accept_body(token))
    assert accepted.status_code == 200

    response = alice.send("DELETE", invitation_path(issued.json()["invitation_id"]), org=org_a)

    assert response.status_code == 409
    assert response.json() == CONFLICT
    assert_no_store(response)
    items = alice.get(INVITATIONS_PATH, org=org_a).json()
    assert find_item(items, issued.json()["invitation_id"])["status"] == "accepted"


@pytest.mark.parametrize("path_id", ["0", "-1", "abc", "99999999999999999999", "1.5"])
def test_a_bad_invitation_id_is_refused(world, path_id):
    alice = world.browser("alice")
    org_a = world.org["A"]

    revoked = alice.send("DELETE", INVITATIONS_PATH + "/" + path_id, org=org_a)
    resent = alice.post(INVITATIONS_PATH + "/" + path_id + "/resend", org=org_a)

    for response in (revoked, resent):
        assert response.status_code == 422
        assert response.json() == INVALID_INPUT
    assert len(world.env.mailbox.messages) == 0


# E. RESENDING


def test_a_resend_gives_a_new_token_and_the_old_one_stops_working(world):
    env = world.env
    alice = world.browser("alice")
    org_a = world.org["A"]
    first = issue(alice, org_a, "again.sec27@example.com")
    old_token = last_mail(env).link_token

    resent = alice.post(invitation_path(first.json()["invitation_id"], "/resend"), org=org_a)

    assert resent.status_code == 202
    assert sorted(resent.json().keys()) == ["invitation_id", "status"]
    assert resent.json()["invitation_id"] != first.json()["invitation_id"]
    assert_no_store(resent)
    assert len(env.mailbox.messages) == 2
    new_mail = last_mail(env)
    assert new_mail.recipient == "again.sec27@example.com"
    assert new_mail.link_token != old_token
    assert new_mail.link_token not in resent.text
    # Only the newest link works
    items = alice.get(INVITATIONS_PATH, org=org_a).json()
    assert find_item(items, first.json()["invitation_id"])["status"] == "revoked"
    refused = Browser().post(REDEEM_PATH, redeem_body(old_token))
    assert refused.status_code == 401
    assert refused.json() == AUTHENTICATION_FAILED
    accepted = Browser().post(REDEEM_PATH, redeem_body(new_mail.link_token))
    assert accepted.status_code == 200


def test_issuing_again_for_the_same_address_replaces_the_open_invitation(world):
    env = world.env
    alice = world.browser("alice")
    org_a = world.org["A"]
    first = issue(alice, org_a, "same.sec27@example.com")
    second = issue(alice, org_a, "same.sec27@example.com")

    items = alice.get(INVITATIONS_PATH, org=org_a).json()

    assert find_item(items, first.json()["invitation_id"])["status"] == "revoked"
    assert find_item(items, second.json()["invitation_id"])["status"] == "pending"
    assert len(env.mailbox.messages) == 2


# F. LIMITS AND TEMPORARY FAILURES


def test_the_cap_of_open_invitations_is_a_conflict_and_changes_nothing(world):
    env = world.env
    alice = world.browser("alice")
    org_a = world.org["A"]
    small = dataclasses.replace(
        DEVELOPMENT_LIFECYCLE_POLICY, max_open_invitations_per_organization=2
    )
    limiter = env.make_limiter(relaxed_policy(DEVELOPMENT_INVITATION_ISSUE_POLICY))
    env.reconfigure(invitation_issuer=InvitationIssuer(limiter=limiter, lifecycle_policy=small))

    # Organization A has one open invitation already (the one of the fixture)
    first = issue(alice, org_a, "cap.one.sec27@example.com")
    before = env.count("invitations")
    mails = len(env.mailbox.messages)
    second = issue(alice, org_a, "cap.two.sec27@example.com")

    assert first.status_code == 202
    assert second.status_code == 409
    assert second.json() == CONFLICT
    assert_no_store(second)
    assert_no_cookies_set(second)
    assert env.count("invitations") == before
    assert len(env.mailbox.messages) == mails


def test_invitations_are_rate_limited_for_an_address(world):
    env = world.env
    alice = world.browser("alice")
    org_a = world.org["A"]
    # The real development policy (not the relaxed one of the other tests)
    limiter = env.make_limiter(DEVELOPMENT_INVITATION_ISSUE_POLICY)
    env.reconfigure(invitation_issuer=InvitationIssuer(limiter=limiter))

    responses = []
    attempts = 0
    while attempts < MOST_ATTEMPTS:
        response = issue(alice, org_a, "limit.sec27@example.com")
        responses.append(response)
        attempts += 1
        if response.status_code == 429:
            break

    limited = responses[len(responses) - 1]
    assert responses[0].status_code == 202
    assert limited.status_code == 429
    assert limited.json() == TOO_MANY_REQUESTS
    assert 1 <= int(limited.headers["retry-after"]) <= 3600
    assert_no_store(limited)
    assert_no_cookies_set(limited)
    accepted = 0
    for response in responses[:-1]:
        assert response.status_code == 202
        accepted += 1
    # A refused request sends no mail
    assert len(env.mailbox.messages) == accepted


def test_a_caller_who_is_not_an_admin_does_not_spend_the_invitation_limit(world):
    # SEC-V1-04 review: the admin check comes before the limiter. A worker or
    # the admin of another organization gets the normal 403 each time and
    # never a 429, and the budget of the organization stays whole.
    env = world.env
    alice = world.browser("alice")
    worker = world.browser("worker_a")
    bob = world.browser("bob")
    org_a = world.org["A"]
    limiter = env.make_limiter(DEVELOPMENT_INVITATION_ISSUE_POLICY)
    env.reconfigure(invitation_issuer=InvitationIssuer(limiter=limiter))
    address = "spend.sec27@example.com"

    refused = []
    attempts = 0
    while attempts < MOST_ATTEMPTS:
        refused.append(issue(worker, org_a, address))
        refused.append(issue(bob, org_a, address))
        attempts += 1

    for response in refused:
        assert response.status_code == 403
        assert response.json() == FORBIDDEN
    allowed = issue(alice, org_a, address)
    assert allowed.status_code == 202


def test_the_address_budget_belongs_to_one_organization(world):
    # The account bucket of the invitation limit is (organization, address):
    # an admin who used up the budget of an address in his own organization
    # does not block the admin of another organization for the same address.
    env = world.env
    alice = world.browser("alice")
    bob = world.browser("bob")
    limiter = env.make_limiter(DEVELOPMENT_INVITATION_ISSUE_POLICY)
    env.reconfigure(invitation_issuer=InvitationIssuer(limiter=limiter))
    address = "shared.budget.sec27@example.com"

    first_organization = []
    attempts = 0
    while attempts < MOST_ATTEMPTS:
        response = issue(alice, world.org["A"], address)
        first_organization.append(response.status_code)
        attempts += 1
        if response.status_code == 429:
            break
    other_organization = issue(bob, world.org["B"], address)

    assert first_organization[len(first_organization) - 1] == 429
    assert other_organization.status_code == 202


@pytest.mark.parametrize("missing", ["invitation_issuer", "notifier"])
def test_a_missing_part_of_the_wiring_is_a_503_and_changes_nothing(world, missing):
    env = world.env
    alice = world.browser("alice")
    org_a = world.org["A"]
    invitation_id = world.ids["A"]["invitation"]
    mails = len(env.mailbox.messages)
    before = env.count("invitations")
    env.reconfigure(**{missing: None})

    created = issue(alice, org_a, "wiring.sec27@example.com")
    resent = alice.post(invitation_path(invitation_id, "/resend"), org=org_a)

    assert_generic_unavailable(created)
    assert_generic_unavailable(resent)
    assert env.count("invitations") == before
    assert len(env.mailbox.messages) == mails


def test_a_failed_delivery_does_not_change_the_answer_and_a_resend_repairs_it(world):
    env = world.env
    alice = world.browser("alice")
    org_a = world.org["A"]
    before = env.count("invitations")
    env.mailbox.set_failing(True)

    created = issue(alice, org_a, "lost.sec27@example.com")

    # The same answer as for a delivered mail, and the invitation exists
    assert created.status_code == 202
    assert sorted(created.json().keys()) == ["invitation_id", "status"]
    assert created.json()["status"] == "pending"
    assert env.count("invitations") == before + 1
    assert len(env.mailbox.messages) == 0

    env.mailbox.set_failing(False)
    resent = alice.post(invitation_path(created.json()["invitation_id"], "/resend"), org=org_a)

    assert resent.status_code == 202
    assert len(env.mailbox.messages) == 1
    assert last_mail(env).recipient == "lost.sec27@example.com"


def test_the_session_cookie_of_the_admin_is_not_changed_by_any_invitation_route(world):
    alice = world.browser("alice")
    org_a = world.org["A"]
    token = alice.cookies[SESSION_COOKIE_NAME]

    issued = issue(alice, org_a, "cookie.sec27@example.com")
    listed = alice.get(INVITATIONS_PATH, org=org_a)

    assert_no_cookies_set(issued)
    assert_no_cookies_set(listed)
    assert alice.cookies[SESSION_COOKIE_NAME] == token
