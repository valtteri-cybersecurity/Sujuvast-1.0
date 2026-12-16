from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status

from carelog.api.dependencies import get_current_access
from carelog.api.errors import (
    AuthenticationRequiredResponse,
    ForbiddenResponse,
    InvalidInputResponse,
    NicknameInUseResponse,
    ServiceUnavailableResponse,
)
from carelog.api.v1.schemas.alias_clients import (
    AliasClientResponse,
    AliasClientWrite,
)
from carelog.api.v1.schemas.clients import (
    ClientCreateResponse,
    ClientNotFoundResponse,
)
from carelog.services import alias_clients as alias_service
from carelog.services.alias_clients import (
    AliasComponents,
    AliasRuntimeConfiguration,
    add_alias_client,
    archive_alias_client,
    get_alias_client,
    get_alias_clients,
    restore_alias_client,
    update_alias_client,
)
from carelog.services.exceptions import AliasStorageUnavailableError
from carelog.services.authorization import OrganizationAccess

# The alias clients of Sujuvast 1.0. A path of their own, so the business
# contract of /clients and the alias contract never share a schema. Without
# trusted startup wiring the routes remain closed by the default components.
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
NICKNAME_CONFLICT = {
    409: {"model": NicknameInUseResponse, "description": "Nickname in use"},
}

router = APIRouter()


def get_alias_components(request: Request) -> AliasComponents:
    configuration = getattr(request.app.state, "alias_runtime_configuration", None)
    if configuration is not None and type(configuration) is not AliasRuntimeConfiguration:
        raise AliasStorageUnavailableError("Alias storage is not available")
    if configuration is None:
        return alias_service.build_alias_components()
    return alias_service.build_alias_components(configuration)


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
def list_alias_clients(
    after_id: int = Query(default=0, ge=0, le=2147483647),
    limit: int = Query(default=50, ge=1, le=50),
    access: OrganizationAccess = Depends(get_current_access),
    components: AliasComponents = Depends(get_alias_components),
):
    # Bounded pages by id: every listed nickname costs one decryption.
    return get_alias_clients(access, components, after_id=after_id, limit=limit)


@router.post(
    "/alias-clients",
    response_model=ClientCreateResponse,
    status_code=status.HTTP_201_CREATED,
    responses={**ERROR_RESPONSES, **NICKNAME_CONFLICT},
)
def create_alias_client(
    client: AliasClientWrite,
    access: OrganizationAccess = Depends(get_current_access),
    components: AliasComponents = Depends(get_alias_components),
):
    client_id = add_alias_client(access, client.model_dump(), components)
    return {"id": client_id}


@router.get(
    "/alias-clients/{client_id}",
    response_model=AliasClientResponse,
    responses=RECORD_ERROR_RESPONSES,
)
def get_alias_client_by_id(
    client_id: int = Path(gt=0, le=2147483647),
    access: OrganizationAccess = Depends(get_current_access),
    components: AliasComponents = Depends(get_alias_components),
):
    client = get_alias_client(access, client_id, components)
    if client is None:
        raise _not_found()
    return client


@router.patch(
    "/alias-clients/{client_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={**RECORD_ERROR_RESPONSES, **NICKNAME_CONFLICT},
)
def update_alias_client_by_id(
    changes: AliasClientWrite,
    client_id: int = Path(gt=0, le=2147483647),
    access: OrganizationAccess = Depends(get_current_access),
    components: AliasComponents = Depends(get_alias_components),
):
    if update_alias_client(access, client_id, changes.model_dump(), components) is False:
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
    components: AliasComponents = Depends(get_alias_components),
):
    if archive_alias_client(access, client_id, components) is False:
        raise _not_found()
    return None


@router.post(
    "/alias-clients/{client_id}/restore",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=RECORD_ERROR_RESPONSES,
)
def restore_alias_client_by_id(
    client_id: int = Path(gt=0, le=2147483647),
    access: OrganizationAccess = Depends(get_current_access),
    components: AliasComponents = Depends(get_alias_components),
):
    if restore_alias_client(access, client_id, components) is False:
        raise _not_found()
    return None
