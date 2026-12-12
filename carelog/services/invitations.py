"""Member invitations of one organization (SEC-V1-04, design 3.2 and 5.2).

An admin of an organization offers a membership (a role) to an email address.
An invitation is an offer, not an identity: the identity is made only when the
person redeems the invitation (the activation service of the security
package). Nothing
here creates, changes or reads an identity beyond the three flags that tell the
notification kind.

Authorization. Every function runs in ONE transaction of the application
account (run_protected_transaction) that authorizes the caller as an admin of
the SELECTED organization (OrganizationAccess), locks the organization row and
writes the membership fence of the actor before it reads anything (SEC-18). An
admin who was demoted or deactivated cannot finish a change.

Issue (issue_invitation). Before the transaction: the email and the role are
validated, then a short READ transaction checks that the caller is an admin of
the selected organization (not authoritative, no fence write). Only then the
rate limit "invitation_issue" is passed, with the organization AND the
normalized address as the account key, and a token and its digest are made. A
caller who is not an admin, or not a member, gets the normal refusal without
touching the limiter: nobody can spend the budget of another organization or
find out from the limit whether an address was invited recently. The
authoritative admin check stays in the write transaction. That transaction
supersedes every older open invitation of the same organization and address,
refuses at the cap of open invitations and inserts the new one. The token is sent AFTER the commit, once, and only its digest is
stored. The work function has no side effect (no network, no token
generation), so a retry of a definite rollback is safe. After an unknown
commit result nothing is sent (CommitUnknownError): the admin issues again,
which supersedes whatever was saved.

What the inviter sees. The answer, the list, the revocation and the resend
never depend on whether the address has an identity, a pending identity, a
membership elsewhere or a deactivated identity. The only refusal that depends
on an identity is an address that already has an ACTIVE membership in the SAME
organization (InputValidationError): that is data of the caller's own
organization. The three flags of select_invitation_target stay in local
variables and only choose the notification kind.

Resend is a new issue for the same address and role. It supersedes the old
token, so only the newest link works.

Open invitations and the state of the organization (the design, 5.3 to 5.6):
an invitation is checked when it is USED, not revoked when the state changes.
The redemption, the activation completion and the acceptance lock the
organization row and refuse while the organization is inactive, and their
statements re-check it. An invitation therefore stays in the list and is
unusable while the organization is inactive, and it works again if the
organization is activated again before it expires.

The same three steps also require that the INVITER is still an active admin
member of the organization with an active account. An invitation is an offer
of the person who issued it, so it ends with the right to invite: if the
inviter is demoted, removed or deactivated, the open invitation is unusable
(the uniform invalid-invitation answer) and nothing is written. It is not
revoked by that change, so it stays in the list, and another admin can list
and revoke it, or issue it again (which supersedes it and makes the new
invitation an offer of that admin).

The services keep no state and take their collaborators as arguments: the
issuer (rate limit, token and lifetime, from the security package) and the
notifier (after the commit). Delivery failure is reported in the result
(delivered is False) and never changes the committed invitation.
"""

from collections.abc import Callable
from dataclasses import dataclass

from carelog.database.postgres_connection import get_postgres_connection
from carelog.database.repositories.count_open_member_invitations import (
    count_open_member_invitations,
)
from carelog.database.repositories.insert_member_invitation import (
    insert_member_invitation,
)
from carelog.database.repositories.revoke_member_invitation import (
    revoke_member_invitation,
)
from carelog.database.repositories.select_invitation_target import (
    select_invitation_target,
)
from carelog.database.repositories.select_member_invitation import (
    select_member_invitation,
)
from carelog.database.repositories.select_organization import select_organization
from carelog.database.repositories.select_organization_invitations import (
    select_organization_invitations,
)
from carelog.database.repositories.supersede_open_invitations import (
    supersede_open_invitations,
)
from carelog.notifications.provider import KIND_INVITATION_EXISTING_ACCOUNT
from carelog.notifications.provider import KIND_INVITATION_NEW_ACCOUNT
from carelog.services.account_validation import validate_email
from carelog.services.authorization import authorize_read
from carelog.services.authorization import run_protected_transaction
from carelog.services.authorization import validate_access
from carelog.services.exceptions import AdminRequiredError
from carelog.services.exceptions import InputValidationError
from carelog.services.exceptions import InvitationLimitError
from carelog.services.exceptions import InvitationNotFoundError
from carelog.services.user_validation import is_admin
from carelog.services.users import require_organization_admin
from carelog.services.users import validate_role

STATUS_PENDING = "pending"
STATUS_REVOKED = "revoked"

COLLABORATOR_ERROR = "invalid invitation service collaborator"


@dataclass(frozen=True, slots=True)
class InvitationIssueResult:
    """The answer of an issue or a resend.

    delivered is False when the notification could not be delivered after the
    commit. The invitation exists then, and the admin can resend it. The API
    answers the same way in both cases (design 5.2).
    """

    invitation_id: int
    status: str
    delivered: bool


def issue_invitation(
    access: object,
    email: object,
    role: object,
    source: object,
    issuer: object,
    notifier: object,
    connect: Callable | None = None,
) -> InvitationIssueResult:
    """Issue a member invitation as an admin of the selected organization.

    source is the TrustedSourceContext of the request (for the rate limit),
    issuer the InvitationIssuer and notifier the LifecycleNotifier. connect
    opens a connection of the application account and defaults to the
    application connection.
    """
    validate_access(access)
    email = validate_email(email)
    role = validate_role(role)
    _check_collaborators(issuer, notifier)
    if connect is None:
        connect = get_postgres_connection

    # Not authoritative: the transaction of the issue checks the admin again.
    _read_admin_organization(access, connect)

    return _issue(access, email, role, None, source, issuer, notifier, connect)


def resend_invitation(
    access: object,
    invitation_id: object,
    source: object,
    issuer: object,
    notifier: object,
    connect: Callable | None = None,
) -> InvitationIssueResult:
    """Issue the invitation of an earlier one again (a new token, a new mail).

    The address and the role are those of the earlier invitation of THIS
    organization. An unknown id, or the id of another organization, is
    InvitationNotFoundError. The earlier token stops working.
    """
    validate_access(access)
    invitation_id = _validate_invitation_id(invitation_id)
    _check_collaborators(issuer, notifier)
    if connect is None:
        connect = get_postgres_connection

    def read_work(cursor):
        # The admin check comes before the rate limit of the issue, so a
        # caller who is not an admin never spends it.
        actor = authorize_read(cursor, access)
        if not is_admin(actor):
            raise AdminRequiredError("Only an admin can manage invitations")
        invitation = select_member_invitation(
            cursor, actor["organization_id"], invitation_id
        )
        if invitation is None:
            raise InvitationNotFoundError("Invitation not found")
        return (invitation["email"], invitation["role"])

    email, role = run_protected_transaction(connect, read_work)
    return _issue(access, email, role, invitation_id, source, issuer, notifier, connect)


def list_invitations(access: object, connect: Callable | None = None) -> list[dict]:
    """List the member invitations of the selected organization (admin only).

    Each item has the id, the address and the role that the inviter supplied,
    the issue and expiry time and a status derived from the markers of the
    invitation (pending, redeemed, accepted, revoked, expired). It shows
    nothing about the identity behind the address.
    """
    validate_access(access)
    if connect is None:
        connect = get_postgres_connection

    def work(cursor):
        actor = authorize_read(cursor, access)
        if not is_admin(actor):
            raise AdminRequiredError("Only an admin can manage invitations")
        return select_organization_invitations(cursor, actor["organization_id"])

    return run_protected_transaction(connect, work)


def revoke_invitation(
    access: object, invitation_id: object, connect: Callable | None = None
) -> str:
    """Revoke a member invitation of the selected organization (admin only).

    Returns the status of the invitation afterwards: "revoked", or "accepted"
    if the invitation was accepted or its activation was completed first (it
    can never be revoked then). Revoking a revoked invitation succeeds again.
    An unknown id, or the id of another organization, is
    InvitationNotFoundError.
    """
    validate_access(access)
    invitation_id = _validate_invitation_id(invitation_id)
    if connect is None:
        connect = get_postgres_connection

    def work(cursor):
        actor = require_organization_admin(cursor, access)
        organization_id = actor["organization_id"]

        invitation = select_member_invitation(cursor, organization_id, invitation_id)
        if invitation is None:
            raise InvitationNotFoundError("Invitation not found")
        if invitation["status"] == STATUS_REVOKED:
            return STATUS_REVOKED

        if revoke_member_invitation(cursor, organization_id, invitation_id, actor["id"]):
            return STATUS_REVOKED

        # A guard refused: the invitation was accepted or completed.
        current = select_member_invitation(cursor, organization_id, invitation_id)
        return current["status"]

    return run_protected_transaction(connect, work)


def _issue(
    access: object,
    email: str,
    role: str,
    resend_of: int | None,
    source: object,
    issuer: object,
    notifier: object,
    connect: Callable,
) -> InvitationIssueResult:
    email_key = email.lower()

    # Before the transaction: the rate limit, then the token and its digest.
    # No connection is open here. The caller was checked as an admin of this
    # organization by the read transaction of the caller of this function, and
    # the budget is that of this organization and address.
    issuer.admit(access.organization_id, email_key, source)
    token, digest = issuer.new_token()
    lifetime_seconds = issuer.lifetime_seconds
    cap = issuer.max_open_invitations

    def work(cursor):
        return _issue_in_transaction(
            cursor,
            access,
            email,
            email_key,
            role,
            resend_of,
            digest,
            lifetime_seconds,
            cap,
        )

    issued = run_protected_transaction(connect, work)

    # After the commit: one notification, never inside the transaction.
    kind = KIND_INVITATION_NEW_ACCOUNT
    if issued["account_exists"]:
        kind = KIND_INVITATION_EXISTING_ACCOUNT
    delivered = notifier.send_invitation(
        kind, email, token, issued["organization_name"], issued["expires_at"]
    )
    token = None

    return InvitationIssueResult(issued["invitation_id"], issued["status"], delivered)


def _issue_in_transaction(
    cursor: object,
    access: object,
    email: str,
    email_key: str,
    role: str,
    resend_of: int | None,
    digest: bytes,
    lifetime_seconds: int,
    cap: int,
) -> dict:
    # No side effect except database writes: a retry of a definite rollback
    # runs this again with the same digest.
    actor = require_organization_admin(cursor, access)
    organization_id = actor["organization_id"]

    if resend_of is not None:
        if select_member_invitation(cursor, organization_id, resend_of) is None:
            raise InvitationNotFoundError("Invitation not found")

    target = select_invitation_target(cursor, organization_id, email_key)

    # The only refusal that depends on an identity: an active member of THIS
    # organization. That is data of the caller's own organization.
    if target is not None:
        if target["membership_id"] is not None:
            if target["membership_is_active"] is True:
                raise InputValidationError("The user is already a member")

    # Older open invitations of the same address stop working.
    supersede_open_invitations(cursor, organization_id, email_key, actor["id"])

    if count_open_member_invitations(cursor, organization_id) >= cap:
        raise InvitationLimitError("Too many open invitations")

    invitation_id = insert_member_invitation(
        cursor, organization_id, email, role, actor["id"], digest, lifetime_seconds
    )
    invitation = select_member_invitation(cursor, organization_id, invitation_id)
    organization = select_organization(cursor, organization_id)

    # An identity elsewhere only chooses the text of the notification. It is
    # an active identity: a pending or deactivated one is invited like a new
    # address.
    account_exists = False
    if target is not None:
        if target["user_is_active"] is True:
            account_exists = True

    return {
        "invitation_id": invitation_id,
        "status": invitation["status"],
        "expires_at": invitation["expires_at"],
        "organization_name": organization["name"],
        "account_exists": account_exists,
    }


def _read_admin_organization(access: object, connect: Callable) -> int:
    # A short read transaction (no fence write, no organization lock) that
    # refuses a caller who is not an admin of the selected organization. It is
    # not authoritative: the write transaction checks again. It exists so that
    # the rate limit of the issue is spent only by an admin.
    def read_work(cursor):
        actor = authorize_read(cursor, access)
        if not is_admin(actor):
            raise AdminRequiredError("Only an admin can manage invitations")
        return actor["organization_id"]

    return run_protected_transaction(connect, read_work)


def _validate_invitation_id(invitation_id: object) -> int:
    if type(invitation_id) is not int:
        raise InputValidationError("Invitation ID must be an integer")
    if invitation_id <= 0:
        raise InputValidationError("Invitation ID must be positive")
    return invitation_id


def _check_collaborators(issuer: object, notifier: object) -> None:
    # The collaborators come from trusted wiring, never from a request. A
    # missing one is a wiring error, found before any work.
    if issuer is None:
        raise TypeError(COLLABORATOR_ERROR)
    if notifier is None:
        raise TypeError(COLLABORATOR_ERROR)
