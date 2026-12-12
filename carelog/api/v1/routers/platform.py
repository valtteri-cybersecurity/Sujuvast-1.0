"""Organization provisioning (SEC-V1-04, P4, design 5.12).

A signed-in person with the platform permission "organization-provisioning" and
a fresh step-up proof (purpose "organization-provision") founds an organization
and becomes its first admin. The founder is the user of the session: no field of
the request names a user. The permission gives no right inside any existing
organization.

The step-up proof is read from its own cookie. A replay of an earlier request
(the same request key, the same name and industry) needs no proof and writes
nothing. The service checks the platform permission, the proof and the quota in
one protected transaction, and the key hook prepares the key scope of the new
organization after the commit. An unknown commit result is a 503 and is never
retried here: the client repeats the request with the same request key.
"""

from fastapi import APIRouter, Depends, Response, status
from fastapi.responses import JSONResponse

from carelog.api.auth_errors import SecurityRuntimeUnavailableError
from carelog.api.dependencies import SessionContext
from carelog.api.dependencies import read_optional_step_up_token
from carelog.api.dependencies import require_csrf
from carelog.api.errors import ConflictResponse
from carelog.api.errors import AuthenticationRequiredResponse
from carelog.api.errors import ForbiddenResponse
from carelog.api.errors import InvalidInputResponse
from carelog.api.errors import ServiceUnavailableResponse
from carelog.api.errors import TooManyRequestsResponse
from carelog.api.security_runtime import SecurityRuntime
from carelog.api.security_runtime import get_security_runtime
from carelog.api.session_transport import apply_no_store
from carelog.api.session_transport import delete_step_up_cookie
from carelog.api.v1.schemas.platform import OrganizationProvision
from carelog.api.v1.schemas.platform import OrganizationProvisionResponse
from carelog.services.platform_provisioning import provision_organization

router = APIRouter(prefix="/platform", tags=["platform"])


@router.post(
    "/organizations",
    status_code=status.HTTP_201_CREATED,
    response_model=OrganizationProvisionResponse,
    dependencies=[Depends(require_csrf)],
    responses={
        status.HTTP_200_OK: {
            "model": OrganizationProvisionResponse,
            "description": "A replay of an earlier request with the same request key",
        },
        status.HTTP_401_UNAUTHORIZED: {"model": AuthenticationRequiredResponse},
        # No platform permission ("Forbidden"), or a step-up proof that is
        # missing or used up ("Step-up required").
        status.HTTP_403_FORBIDDEN: {
            "model": ForbiddenResponse,
            "description": "Forbidden, or a step-up proof is needed",
        },
        status.HTTP_409_CONFLICT: {"model": ConflictResponse},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": InvalidInputResponse},
        status.HTTP_429_TOO_MANY_REQUESTS: {"model": TooManyRequestsResponse},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ServiceUnavailableResponse},
    },
)
def provision_new_organization(
    body: OrganizationProvision,
    context: SessionContext,
    step_up_token: str | None = Depends(read_optional_step_up_token),
    runtime: SecurityRuntime = Depends(get_security_runtime),
) -> Response:
    # The gate (step-up proof and quota) and the key hook come from the trusted
    # wiring. Without them an organization cannot be made.
    if runtime.provisioning_gate is None:
        raise SecurityRuntimeUnavailableError()
    if runtime.key_hook is None:
        raise SecurityRuntimeUnavailableError()

    result = provision_organization(
        context,
        body.name,
        body.industry,
        body.request_key,
        step_up_token,
        runtime.provisioning_gate,
        runtime.key_hook,
    )

    status_code = status.HTTP_201_CREATED
    if result.replayed:
        status_code = status.HTTP_200_OK
    response = JSONResponse(
        status_code=status_code,
        content={"organization_id": result.organization_id},
    )
    apply_no_store(response)
    if not result.replayed:
        # The proof was used up in the commit.
        delete_step_up_cookie(response)
    return response
