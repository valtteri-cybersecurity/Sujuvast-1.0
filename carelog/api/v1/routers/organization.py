from fastapi import APIRouter, Depends, Response, status

from carelog.api.dependencies import SessionContext
from carelog.api.dependencies import get_current_access
from carelog.api.errors import (
    AuthenticationRequiredResponse,
    ForbiddenResponse,
    InvalidInputResponse,
    ServiceUnavailableResponse,
)
from carelog.api.session_transport import apply_no_store
from carelog.api.v1.schemas.organization import MembershipItem
from carelog.api.v1.schemas.organization import OrganizationResponse
from carelog.services.authorization import OrganizationAccess
from carelog.services.exceptions import OrganizationAccessDeniedError
from carelog.services.organizations import get_organization
from carelog.services.organizations import list_own_memberships

router = APIRouter()

# Only the read of the own organization and the read of the own memberships are
# exposed here. The operator functions of the organization service (create the
# organization, add a member, set the active flag) are not available over HTTP.
# A new organization is made by the provisioning route (routers/platform.py).


@router.get(
    "/organization",
    response_model=OrganizationResponse,
    status_code=status.HTTP_200_OK,
    responses={
        401: {
            "model": AuthenticationRequiredResponse,
            "description": "Authentication required",
        },
        403: {
            "model": ForbiddenResponse,
            "description": "Forbidden",
        },
        422: {
            "model": InvalidInputResponse,
            "description": "Invalid input",
        },
    },
)
def read_organization(
    access: OrganizationAccess = Depends(get_current_access),
):
    # The organization of the caller. The service checks the active
    # membership of the user in its own transaction.
    organization = get_organization(access=access)

    if organization is None:
        # Not reachable for an active member. Treated as a denial.
        raise OrganizationAccessDeniedError()

    return organization


@router.get(
    "/auth/organizations",
    response_model=list[MembershipItem],
    status_code=status.HTTP_200_OK,
    responses={
        401: {
            "model": AuthenticationRequiredResponse,
            "description": "Authentication required",
        },
        503: {
            "model": ServiceUnavailableResponse,
            "description": "Service unavailable",
        },
    },
)
def list_own_organizations(
    response: Response,
    context: SessionContext,
):
    # The organizations that the signed-in person can select with the
    # X-Organization-Id header, with the role of the person in each. Only the
    # session decides whose memberships are listed: there is no way to ask for
    # another person. A read: it changes nothing.
    apply_no_store(response)
    return list_own_memberships(context)
