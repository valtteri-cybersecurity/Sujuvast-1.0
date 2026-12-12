"""Invitation service on real PostgreSQL (SEC-V1-04, P3).

The service runs with the real application account and its real grants. The
rate limiter is replaced by a small synthetic issuer (the limiter itself is
tested elsewhere); the notification provider is the in-memory one. Two
organizations: A (an admin and a worker) and B (an admin who is also an active
identity elsewhere). Every address and token is synthetic.
"""

import psycopg
import pytest

from carelog.database import postgres_permissions
from carelog.notifications.delivery import LifecycleNotifier
from carelog.notifications.provider import KIND_INVITATION_EXISTING_ACCOUNT
from carelog.notifications.provider import KIND_INVITATION_NEW_ACCOUNT
from carelog.notifications.synthetic import SyntheticNotificationProvider
from carelog.security.lifecycle_gates import new_invitation_token
from carelog.security.tokens import hash_token
from carelog.services import invitations
from carelog.services.authorization import CommitUnknownError
from carelog.services.authorization import OrganizationAccess
from carelog.services.exceptions import AdminRequiredError
from carelog.services.exceptions import InputValidationError
from carelog.services.exceptions import InvitationLimitError
from carelog.services.exceptions import InvitationNotFoundError
from tests.postgres_helpers import insert_active_identity
from tests.test_organization_authorization import make_context
from tests.test_postgres_permissions import app_database
from tests.test_postgres_permissions import get_table_owner

BASE_URL = "https://app.carelog.example"
ADMIN_A_EMAIL = "admin.a@example.com"
WORKER_A_EMAIL = "worker.a@example.com"
ADMIN_B_EMAIL = "admin.b@example.com"


class SyntheticIssuer:
    # The same surface as InvitationIssuer, without the rate limiter.
    def __init__(self, max_open_invitations=100, lifetime_seconds=3600):
        self.max_open_invitations = max_open_invitations
        self.lifetime_seconds = lifetime_seconds
        self.admitted = []

    def admit(self, organization_id, email_key, source):
        self.admitted.append((organization_id, email_key))

    def new_token(self):
        return new_invitation_token()


class LimitedError(Exception):
    pass


class LimitedIssuer(SyntheticIssuer):
    def admit(self, organization_id, email_key, source):
        raise LimitedError()


@pytest.fixture
def world(app_database):
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    users = {}
    users["admin_a"] = insert_active_identity(cursor, ADMIN_A_EMAIL, False)["user_id"]
    users["worker_a"] = insert_active_identity(cursor, WORKER_A_EMAIL, False)["user_id"]
    users["admin_b"] = insert_active_identity(cursor, ADMIN_B_EMAIL, False)["user_id"]

    organizations = {}
    for name in ("A", "B"):
        cursor.execute(
            "INSERT INTO organizations (name, industry) VALUES (%s, 'home_assistance') "
            "RETURNING id",
            ("Organization " + name,),
        )
        organizations[name] = cursor.fetchone()[0]

    memberships = [
        ("A", "admin_a", "admin"),
        ("A", "worker_a", "worker"),
        ("B", "admin_b", "admin"),
    ]
    for organization, user, role in memberships:
        cursor.execute(
            "INSERT INTO organization_memberships (organization_id, user_id, role) "
            "VALUES (%s, %s, %s)",
            (organizations[organization], users[user], role),
        )

    provider = SyntheticNotificationProvider()
    return {
        "cursor": cursor,
        "connect": connect_as_app,
        "users": users,
        "organizations": organizations,
        "provider": provider,
        "notifier": LifecycleNotifier(provider, BASE_URL),
    }


def access_for(world, user, organization):
    context = make_context(world["cursor"], world["users"][user])
    return OrganizationAccess(context, world["organizations"][organization])


def issue(world, access, email, role="worker", issuer=None):
    if issuer is None:
        issuer = SyntheticIssuer()
    return invitations.issue_invitation(
        access, email, role, None, issuer, world["notifier"], world["connect"]
    )


def count_invitations(cursor):
    cursor.execute("SELECT COUNT(*) FROM invitations")
    return cursor.fetchone()[0]


# ISSUE


def test_issue_stores_only_the_digest_and_sends_the_token_after_the_commit(world):
    issuer = SyntheticIssuer()
    access = access_for(world, "admin_a", "A")

    result = invitations.issue_invitation(
        access,
        "New.Person@Example.com",
        "worker",
        None,
        issuer,
        world["notifier"],
        world["connect"],
    )

    assert result.status == "pending"
    assert result.delivered is True
    message = world["provider"].messages[0]
    assert message.kind == KIND_INVITATION_NEW_ACCOUNT
    assert message.recipient == "New.Person@Example.com"
    world["cursor"].execute(
        "SELECT email, email_key, role, invited_by_user_id, token_digest "
        "FROM invitations WHERE id = %s",
        (result.invitation_id,),
    )
    row = world["cursor"].fetchone()
    assert row[0] == "New.Person@Example.com"
    assert row[1] == "new.person@example.com"
    assert row[2] == "worker"
    assert row[3] == world["users"]["admin_a"]
    assert bytes(row[4]) == hash_token(message.link_token, purpose="invitation")
    # The budget is that of the organization and the normalized address.
    assert issuer.admitted == [
        (access.organization_id, "new.person@example.com")
    ]


def test_the_answer_does_not_depend_on_an_identity_elsewhere(world):
    access = access_for(world, "admin_a", "A")

    new_address = issue(world, access, "brand.new@example.com")
    existing_identity = issue(world, access, ADMIN_B_EMAIL)

    assert new_address.status == existing_identity.status == "pending"
    assert new_address.delivered is True
    assert existing_identity.delivered is True
    # Only the text of the message differs.
    assert world["provider"].messages[0].kind == KIND_INVITATION_NEW_ACCOUNT
    assert world["provider"].messages[1].kind == KIND_INVITATION_EXISTING_ACCOUNT
    listed = invitations.list_invitations(access, world["connect"])
    assert len(listed) == 2
    for item in listed:
        assert sorted(item.keys()) == [
            "email",
            "expires_at",
            "id",
            "issued_at",
            "role",
            "status",
        ]


def test_a_new_issue_supersedes_the_older_invitation_of_the_address(world):
    access = access_for(world, "admin_a", "A")

    first = issue(world, access, "again@example.com")
    second = issue(world, access, "Again@Example.com")

    statuses = {}
    for item in invitations.list_invitations(access, world["connect"]):
        statuses[item["id"]] = item["status"]
    assert statuses[first.invitation_id] == "revoked"
    assert statuses[second.invitation_id] == "pending"
    tokens = world["provider"].messages
    assert tokens[0].link_token != tokens[1].link_token


def test_an_active_member_of_the_own_organization_is_refused(world):
    access = access_for(world, "admin_a", "A")

    with pytest.raises(InputValidationError):
        issue(world, access, WORKER_A_EMAIL)

    assert count_invitations(world["cursor"]) == 0
    assert world["provider"].messages == ()


def test_a_worker_cannot_manage_invitations(world):
    admin = access_for(world, "admin_a", "A")
    worker = access_for(world, "worker_a", "A")
    created = issue(world, admin, "someone@example.com")

    with pytest.raises(AdminRequiredError):
        issue(world, worker, "other@example.com")
    with pytest.raises(AdminRequiredError):
        invitations.list_invitations(worker, world["connect"])
    with pytest.raises(AdminRequiredError):
        invitations.revoke_invitation(worker, created.invitation_id, world["connect"])
    with pytest.raises(AdminRequiredError):
        invitations.resend_invitation(
            worker,
            created.invitation_id,
            None,
            SyntheticIssuer(),
            world["notifier"],
            world["connect"],
        )

    assert count_invitations(world["cursor"]) == 1


def test_a_caller_who_is_not_an_admin_never_spends_the_rate_limit(world):
    # SEC-V1-04 review: the admin check comes before the limiter, so a worker,
    # a member of another organization or a stranger cannot spend the budget of
    # an organization (a denial of service) or learn from the limit whether an
    # address was invited recently.
    worker = access_for(world, "worker_a", "A")
    admin_a = access_for(world, "admin_a", "A")
    created = issue(world, admin_a, "someone@example.com")

    # A caller of another organization, who selects organization A, is not a
    # member of it.
    foreign = OrganizationAccess(
        make_context(world["cursor"], world["users"]["admin_b"]),
        world["organizations"]["A"],
    )

    for caller in (worker, foreign):
        issuer = SyntheticIssuer()
        with pytest.raises(Exception) as refused:
            issue(world, caller, "someone@example.com", issuer=issuer)
        assert issuer.admitted == []
        assert type(refused.value) is not LimitedError

    # The same for a resend
    for caller in (worker, foreign):
        issuer = SyntheticIssuer()
        with pytest.raises(Exception):
            invitations.resend_invitation(
                caller,
                created.invitation_id,
                None,
                issuer,
                world["notifier"],
                world["connect"],
            )
        assert issuer.admitted == []

    # Even a limiter that always refuses is not reached: the normal refusal
    # comes first.
    with pytest.raises(AdminRequiredError):
        issue(world, worker, "other@example.com", issuer=LimitedIssuer())

    assert count_invitations(world["cursor"]) == 1


def test_the_budget_is_per_organization_and_address(world):
    admin_a = access_for(world, "admin_a", "A")
    admin_b = access_for(world, "admin_b", "B")
    issuer = SyntheticIssuer()

    issue(world, admin_a, "Shared.Target@Example.com", issuer=issuer)
    issue(world, admin_b, "shared.target@example.com", issuer=issuer)

    assert issuer.admitted == [
        (world["organizations"]["A"], "shared.target@example.com"),
        (world["organizations"]["B"], "shared.target@example.com"),
    ]


def test_the_cap_of_open_invitations_is_enforced(world):
    access = access_for(world, "admin_a", "A")
    issuer = SyntheticIssuer(max_open_invitations=1)

    issue(world, access, "first@example.com", issuer=issuer)
    with pytest.raises(InvitationLimitError):
        issue(world, access, "second@example.com", issuer=issuer)
    # The same address replaces its own open invitation and stays within the cap.
    issue(world, access, "first@example.com", issuer=issuer)

    assert len(world["provider"].messages) == 2


@pytest.mark.parametrize("email", ["", "no-at-sign", "a@@b", "with space@example.com", None])
def test_a_bad_address_is_refused_before_any_work(world, email):
    access = access_for(world, "admin_a", "A")

    with pytest.raises(InputValidationError):
        issue(world, access, email)

    assert count_invitations(world["cursor"]) == 0


def test_a_bad_role_is_refused(world):
    access = access_for(world, "admin_a", "A")

    with pytest.raises(InputValidationError):
        issue(world, access, "someone@example.com", role="owner")

    assert count_invitations(world["cursor"]) == 0


def test_a_rate_limit_refusal_writes_nothing_and_sends_nothing(world):
    access = access_for(world, "admin_a", "A")

    with pytest.raises(LimitedError):
        issue(world, access, "limited@example.com", issuer=LimitedIssuer())

    assert count_invitations(world["cursor"]) == 0
    assert world["provider"].messages == ()


def test_a_delivery_failure_keeps_the_invitation_and_reports_it(world):
    access = access_for(world, "admin_a", "A")
    world["provider"].set_failing(True)

    result = issue(world, access, "undelivered@example.com")

    assert result.delivered is False
    assert result.status == "pending"
    listed = invitations.list_invitations(access, world["connect"])
    assert listed[0]["status"] == "pending"


class CommitFailingConnection:
    # A connection whose commit fails: the outcome is unknown to the caller.
    def __init__(self, connection):
        self.connection = connection

    def cursor(self):
        return self.connection.cursor()

    def rollback(self):
        self.connection.rollback()

    def commit(self):
        raise psycopg.OperationalError("synthetic commit failure")

    def close(self):
        self.connection.close()


def test_an_unknown_commit_is_not_retried_and_sends_nothing(world):
    access = access_for(world, "admin_a", "A")
    calls = []

    def connect():
        calls.append(1)
        return CommitFailingConnection(world["connect"]())

    with pytest.raises(CommitUnknownError):
        invitations.issue_invitation(
            access,
            "unknown.commit@example.com",
            "worker",
            None,
            SyntheticIssuer(),
            world["notifier"],
            connect,
        )

    assert len(calls) == 1
    assert world["provider"].messages == ()


# REVOKE, LIST AND RESEND


def test_revoking_is_idempotent(world):
    access = access_for(world, "admin_a", "A")
    created = issue(world, access, "revoked@example.com")

    first = invitations.revoke_invitation(access, created.invitation_id, world["connect"])
    second = invitations.revoke_invitation(access, created.invitation_id, world["connect"])

    assert first == "revoked"
    assert second == "revoked"


def test_an_admin_of_another_organization_finds_nothing(world):
    admin_a = access_for(world, "admin_a", "A")
    admin_b = access_for(world, "admin_b", "B")
    created = issue(world, admin_a, "private@example.com")

    with pytest.raises(InvitationNotFoundError):
        invitations.revoke_invitation(admin_b, created.invitation_id, world["connect"])
    with pytest.raises(InvitationNotFoundError):
        invitations.resend_invitation(
            admin_b,
            created.invitation_id,
            None,
            SyntheticIssuer(),
            world["notifier"],
            world["connect"],
        )
    assert invitations.list_invitations(admin_b, world["connect"]) == []
    listed = invitations.list_invitations(admin_a, world["connect"])
    assert listed[0]["status"] == "pending"


def test_an_unknown_invitation_is_not_found(world):
    access = access_for(world, "admin_a", "A")

    with pytest.raises(InvitationNotFoundError):
        invitations.revoke_invitation(access, 9_999_999, world["connect"])


@pytest.mark.parametrize("invitation_id", [0, -1, "1", None, True])
def test_a_bad_invitation_id_is_refused(world, invitation_id):
    access = access_for(world, "admin_a", "A")

    with pytest.raises(InputValidationError):
        invitations.revoke_invitation(access, invitation_id, world["connect"])


def test_resend_issues_a_new_token_and_stops_the_old_one(world):
    access = access_for(world, "admin_a", "A")
    first = issue(world, access, "resend@example.com", role="admin")

    second = invitations.resend_invitation(
        access,
        first.invitation_id,
        None,
        SyntheticIssuer(),
        world["notifier"],
        world["connect"],
    )

    assert second.invitation_id != first.invitation_id
    messages = world["provider"].messages
    assert len(messages) == 2
    assert messages[0].link_token != messages[1].link_token
    assert messages[1].recipient == "resend@example.com"
    statuses = {}
    for item in invitations.list_invitations(access, world["connect"]):
        statuses[item["id"]] = (item["status"], item["role"])
    assert statuses[first.invitation_id] == ("revoked", "admin")
    assert statuses[second.invitation_id] == ("pending", "admin")


def test_the_list_shows_only_the_data_the_inviter_supplied(world):
    access = access_for(world, "admin_a", "A")
    issue(world, access, ADMIN_B_EMAIL)
    issue(world, access, "nobody.knows@example.com")

    listed = invitations.list_invitations(access, world["connect"])

    assert len(listed) == 2
    for item in listed:
        assert "token_digest" not in item
        assert "user_id" not in item
        assert "is_active" not in item
