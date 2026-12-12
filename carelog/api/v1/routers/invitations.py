"""Member invitations of the selected organization (SEC-V1-04, P4).

An admin of the selected organization invites a person by email, lists the
invitations of the organization, revokes one and sends one again. The service
authorizes the caller as an admin of the SELECTED organization in its own
transaction (OrganizationAccess), so the organization header only selects and
proves nothing. The inviter is the admin of the session: no field of a request
names an organization, an inviter or a status.

Every answer is the same whether the address has an identity, a pending
identity, a membership elsewhere or a deactivated identity. The only refusal
that depends on an identity is an address that already has an active membership
in this organization (422), which is data of the organization of the caller. The
token of an invitation is never in an answer: it is sent by email only, after
the commit. A failed delivery does not change the answer; the admin can resend.
"""

from fastapi import APIRouter, Depends, Path, Request, Response, status
from fastapi.responses import JSONResponse

from carelog.api.auth_errors import SecurityRuntimeUnavailableError
from carelog.api.client_source import get_trusted_source
from carelog.api.dependencies import get_current_access
from carelog.api.dependencies import require_csrf
from carelog.api.security_runtime import SecurityRuntime
from carelog.api.security_runtime import get_security_runtime
from carelog.api.session_transport import apply_no_store
from carelog.api.v1.routers.lifecycle_responses import INVITATION_RESPONSES
from carelog.api.v1.schemas.invitations import InvitationCreate
from carelog.api.v1.schemas.invitations import InvitationIssueResponse
from carelog.api.v1.schemas.invitations import InvitationItem
from carelog.services.authorization import OrganizationAccess
from carelog.services.invitations import issue_invitation
from carelog.services.invitations import list_invitations
from carelog.services.invitations import resend_invitation
from carelog.services.invitations import revoke_invitation

router = APIRouter(prefix="/organization/invitations", tags=["invitations"])

# The largest id that the database holds in a bigint.
MAX_INVITATION_ID = 2**63 - 1

# The status of an invitation that was accepted or activated before it was
# revoked: it can never be revoked then.
STATUS_ACCEPTED = "accepted"


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=InvitationIssueResponse,
    dependencies=[Depends(require_csrf)],
    responses=INVITATION_RESPONSES,
)
def create_invitation(
    body: InvitationCreate,
    request: Request,
    access: OrganizationAccess = Depends(get_current_access),
    runtime: SecurityRuntime = Depends(get_security_runtime),
) -> Response:
    # An admin of the selected organization invites an address with a role. The
    # rate limit and the token come from the issuer of the runtime, and the mail
    # is sent after the commit by the notifier of the runtime.
    _require_invitation_wiring(runtime)
    source = get_trusted_source(request, runtime.trusted_proxy_networks)
    result = issue_invitation(
        access,
        body.email,
        body.role,
        source,
        runtime.invitation_issuer,
        runtime.notifier,
    )
    return _issue_response(result)


@router.get(
    "",
    response_model=list[InvitationItem],
    responses=INVITATION_RESPONSES,
)
def read_invitations(
    response: Response,
    access: OrganizationAccess = Depends(get_current_access),
):
    # The invitations of the selected organization, newest first. A read: it
    # changes nothing and shows no token.
    invitations = list_invitations(access)

    apply_no_store(response)
    return invitations


@router.delete(
    "/{invitation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    dependencies=[Depends(require_csrf)],
    responses=INVITATION_RESPONSES,
)
def delete_invitation(
    invitation_id: int = Path(gt=0, le=MAX_INVITATION_ID),
    access: OrganizationAccess = Depends(get_current_access),
) -> Response:
    # The invitation stops working. Revoking a revoked invitation succeeds
    # again. An invitation that was accepted first cannot be revoked (409).
    # An invitation of another organization is "not found".
    final_status = revoke_invitation(access, invitation_id)

    if final_status == STATUS_ACCEPTED:
        conflict = JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": "Conflict"},
        )
        apply_no_store(conflict)
        return conflict

    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    apply_no_store(response)
    return response


@router.post(
    "/{invitation_id}/resend",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=InvitationIssueResponse,
    dependencies=[Depends(require_csrf)],
    responses=INVITATION_RESPONSES,
)
def resend_invitation_by_id(
    request: Request,
    invitation_id: int = Path(gt=0, le=MAX_INVITATION_ID),
    access: OrganizationAccess = Depends(get_current_access),
    runtime: SecurityRuntime = Depends(get_security_runtime),
) -> Response:
    # A new token for the same address and role. The earlier token stops
    # working, so only the newest link is valid.
    _require_invitation_wiring(runtime)
    source = get_trusted_source(request, runtime.trusted_proxy_networks)
    result = resend_invitation(
        access,
        invitation_id,
        source,
        runtime.invitation_issuer,
        runtime.notifier,
    )
    return _issue_response(result)


def _require_invitation_wiring(runtime: SecurityRuntime) -> None:
    # The issuer (rate limit, token, lifetime) and the notifier (the mail) come
    # from the trusted wiring. Without them an invitation cannot be made: a
    # temporary failure, never a silent success.
    if runtime.invitation_issuer is None:
        raise SecurityRuntimeUnavailableError()
    if runtime.notifier is None:
        raise SecurityRuntimeUnavailableError()


def _issue_response(result: object) -> Response:
    # The same answer whether the mail was delivered or not, and whatever the
    # address is. Only the id and the status of the invitation.
    response = JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content={"invitation_id": result.invitation_id, "status": result.status},
    )
    apply_no_store(response)
    return response
