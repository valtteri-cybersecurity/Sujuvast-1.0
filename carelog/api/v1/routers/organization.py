from fastapi import APIRouter, Depends, status

from carelog.api.dependencies import get_current_access
from carelog.api.errors import (
    AuthenticationRequiredResponse,
    ForbiddenResponse,
    InvalidInputResponse,
)
from carelog.api.v1.schemas.organization import OrganizationResponse
from carelog.services.authorization import OrganizationAccess
from carelog.services.exceptions import OrganizationAccessDeniedError
from carelog.services.organizations import get_organization

router = APIRouter()

# Only this read is exposed. The operator functions of the organization
# service (create the organization, add a member, set the active flag) are not
# available over HTTP.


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
