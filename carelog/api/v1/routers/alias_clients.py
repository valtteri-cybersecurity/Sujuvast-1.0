from fastapi import APIRouter, Depends, HTTPException, Path, status

from carelog.api.dependencies import get_current_access
from carelog.api.errors import (
    AuthenticationRequiredResponse,
    ForbiddenResponse,
    InvalidInputResponse,
    ServiceUnavailableResponse,
)
from carelog.api.v1.schemas.alias_clients import (
    AliasClientCreateResponse,
    AliasClientResponse,
    AliasClientWrite,
)
from carelog.api.v1.schemas.clients import ClientNotFoundResponse
from carelog.services.alias_clients import (
    add_alias_client,
    archive_alias_client,
    get_alias_client,
    get_alias_clients,
    update_alias_client,
)
from carelog.services.authorization import OrganizationAccess

# The alias clients of Sujuvast 1.0. A path of their own, so the business
# contract of /clients and the alias contract never share a schema. Today
# every route answers 403: the profile is not available yet.
ERROR_RESPONSES = {
    401: {"model": AuthenticationRequiredResponse, "description": "Authentication required"},
    403: {"model": ForbiddenResponse, "description": "Forbidden"},
    422: {"model": InvalidInputResponse, "description": "Invalid input"},
    503: {"model": ServiceUnavailableResponse, "description": "Service unavailable"},
}
RECORD_ERROR_RESPONSES = {
    **ERROR_RESPONSES,
    404: {"model": ClientNotFoundResponse, "description": "Client not found"},
}

router = APIRouter()


def _not_found() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Client not found",
    )


@router.get(
    "/alias-clients",
    response_model=list[AliasClientResponse],
    responses=ERROR_RESPONSES,
)
def list_alias_clients(access: OrganizationAccess = Depends(get_current_access)):
    return get_alias_clients(access)


@router.post(
    "/alias-clients",
    response_model=AliasClientCreateResponse,
    status_code=status.HTTP_201_CREATED,
    responses=ERROR_RESPONSES,
)
def create_alias_client(
    client: AliasClientWrite,
    access: OrganizationAccess = Depends(get_current_access),
):
    client_id = add_alias_client(access, client.model_dump())
    return {"id": client_id}


@router.get(
    "/alias-clients/{client_id}",
    response_model=AliasClientResponse,
    responses=RECORD_ERROR_RESPONSES,
)
def get_alias_client_by_id(
    client_id: int = Path(gt=0, le=2147483647),
    access: OrganizationAccess = Depends(get_current_access),
):
    client = get_alias_client(access, client_id)
    if client is None:
        raise _not_found()
    return client


@router.patch(
    "/alias-clients/{client_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=RECORD_ERROR_RESPONSES,
)
def update_alias_client_by_id(
    changes: AliasClientWrite,
    client_id: int = Path(gt=0, le=2147483647),
    access: OrganizationAccess = Depends(get_current_access),
):
    if update_alias_client(access, client_id, changes.model_dump()) is False:
        raise _not_found()
    return None


@router.post(
    "/alias-clients/{client_id}/archive",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=RECORD_ERROR_RESPONSES,
)
def archive_alias_client_by_id(
    client_id: int = Path(gt=0, le=2147483647),
    access: OrganizationAccess = Depends(get_current_access),
):
    if archive_alias_client(access, client_id) is False:
        raise _not_found()
    return None
