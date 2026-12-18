"""Organization provisioning by an authenticated founder (SEC-V1-04, 5.12).

provision_organization makes an organization and its first admin membership
for the user of a validated SecurityContext. The request has no field that
names a user, so a client cannot choose another first admin. The platform
permission "organization-provisioning" lets the founder do this and gives no
right inside any existing organization.

One protected transaction of the application account (run_protected_transaction)
does these steps in this order, so every later step runs after the fences:

1. The account fence of the founder is written (it must hit one row).
2. ONE statement checks the platform permission: active account, a session
   that is not revoked, not expired and of the current generation, and an
   unrevoked permission. A refusal is PlatformAccessDeniedError.
3. The replay check by (founder, request key): the same digest returns the
   stored organization id and writes nothing, and no proof is consumed; a
   different digest is ProvisioningConflictError.
4. The step-up proof "organization-provision" of this session is consumed. A
   missing, malformed or spent proof is StepUpRequiredError. A proof is
   checked only after the replay check, so a replay needs none.
5. The quota: fewer than the quota of requests of the founder in the window.
6. The organization, the founder as its admin and the request record are
   inserted. All three exist together or not at all: a failure at any step
   rolls the whole transaction back, including the consumed proof.

The fences come first because they serialize two requests of one founder: the
second waits, then finds the stored request (a replay) or the spent proof.

After the commit (and after a replay) the key hook prepares the key scope of
the organization (SEC-V1-05). A failing hook raises
OrganizationKeyPreparationError: the organization exists, and a repeat of the
request with the same request key replays and calls the hook again.

An unknown commit result (CommitUnknownError) is never retried here, and the
hook is not called. The client repeats the request with the same request key:
the replay shows whether the organization was saved. If it was not, the
repeat needs a fresh step-up proof, because the proof was rolled back or is
spent together with the saved organization.

The service keeps no state. The gate (step-up and quota, from the security
package) and the key hook are injected, so this module names no key or token
type.
"""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from carelog.database.postgres_connection import get_postgres_connection
from carelog.database.repositories.bump_account_fence import bump_account_fence
from carelog.database.repositories.count_recent_provisioning_requests import (
    count_recent_provisioning_requests,
)
from carelog.database.repositories.insert_membership import insert_membership
from carelog.database.repositories.insert_organization import insert_organization
from carelog.database.repositories.insert_provisioning_request import (
    insert_provisioning_request,
)
from carelog.database.repositories.select_platform_authorization import (
    select_platform_authorization,
)
from carelog.database.repositories.select_provisioning_request import (
    select_provisioning_request,
)
from carelog.services.authorization import ROLE_ADMIN
from carelog.services.authorization import context_has_expired
from carelog.services.authorization import require_security_context
from carelog.services.authorization import run_protected_transaction
from carelog.services.exceptions import InputValidationError
from carelog.services.exceptions import OrganizationKeyPreparationError
from carelog.services.exceptions import PlatformAccessDeniedError
from carelog.services.exceptions import ProvisioningConflictError
from carelog.services.exceptions import ProvisioningQuotaError
from carelog.services.exceptions import StepUpRequiredError
from carelog.services.organizations import validate_industry
from carelog.services.organizations import validate_organization_name

PLATFORM_PERMISSION_PROVISIONING = "organization-provisioning"
PLATFORM_PERMISSION_STANDALONE_PROVISIONING = (
    "standalone-organization-provisioning"
)

ACCESS_DENIED = "Platform access denied"
COLLABORATOR_ERROR = "invalid provisioning service collaborator"
KEY_PREPARATION_ERROR = "The key scope of the organization could not be prepared"


@dataclass(frozen=True, slots=True)
class ProvisioningResult:
    """The answer of a provisioning request.

    replayed is True when the request key was used before with the same name
    and industry: the stored organization is returned and nothing was written.
    """

    organization_id: int
    replayed: bool


def provision_organization(
    context: object,
    name: object,
    industry: object,
    request_key: object,
    step_up_token: object,
    gate: object,
    key_hook: object,
    connect: Callable | None = None,
) -> ProvisioningResult:
    """Provision an organization for the founder of a security context.

    context is the SecurityContext of the validated session: the founder and
    the session come only from it. step_up_token is the proof token that the
    founder got from the step-up endpoint (None if missing). gate is the
    ProvisioningGate and key_hook the organization key hook. connect opens a
    connection of the application account and defaults to the application
    connection.
    """
    context = require_security_context(context)
    name = validate_organization_name(name)
    industry = validate_industry(industry)
    request_key = _validate_request_key(request_key)
    _check_collaborators(gate, key_hook)
    if connect is None:
        connect = get_postgres_connection

    # In production and staging no policy is approved yet: this raises
    # ConfigurationError before any database work.
    gate.require_available()

    # The policy end of the session is the context's own: only it knows it.
    if context_has_expired(context):
        raise PlatformAccessDeniedError(ACCESS_DENIED)

    request_digest = make_request_digest(name, industry)
    proof_digest = gate.proof_digest(step_up_token)
    quota = gate.quota
    window_seconds = gate.quota_window_seconds

    def work(cursor):
        return _provision_in_transaction(
            cursor,
            context,
            name,
            industry,
            request_key,
            request_digest,
            proof_digest,
            gate,
            quota,
            window_seconds,
        )

    organization_id, replayed = run_protected_transaction(connect, work)

    # After the commit, and again on a replay: the hook is idempotent.
    _prepare_keys(key_hook, organization_id)

    return ProvisioningResult(organization_id, replayed)


def make_request_digest(name: str, industry: str) -> bytes:
    """Return the SHA-256 digest of the canonical tuple (name, industry).

    Each part is written with its length first, so two different tuples never
    give the same text. The digest is not a secret: it only tells a replay of
    the same request from a reuse of the request key for another request.
    """
    name_bytes = name.encode("utf-8")
    industry_bytes = industry.encode("utf-8")
    canonical = (
        str(len(name_bytes)).encode("ascii")
        + b":"
        + name_bytes
        + b"|"
        + str(len(industry_bytes)).encode("ascii")
        + b":"
        + industry_bytes
    )
    return hashlib.sha256(canonical).digest()


def _provision_in_transaction(
    cursor: object,
    context: object,
    name: str,
    industry: str,
    request_key: UUID,
    request_digest: bytes,
    proof_digest: bytes | None,
    gate: object,
    quota: int,
    window_seconds: int,
) -> tuple[int, bool]:
    # No side effect except database writes: a retry of a definite rollback
    # runs this again from the start.
    founder_id = context.user_id

    # 1. The account fence first. A missing fence row fails closed.
    if not bump_account_fence(cursor, founder_id):
        raise PlatformAccessDeniedError(ACCESS_DENIED)

    # 2. The platform permission, read after the fence in a new statement.
    has_bootstrap_permission = select_platform_authorization(
        cursor, founder_id, context.session_id, PLATFORM_PERMISSION_PROVISIONING
    )
    has_standalone_permission = select_platform_authorization(
        cursor,
        founder_id,
        context.session_id,
        PLATFORM_PERMISSION_STANDALONE_PROVISIONING,
    )
    if not has_bootstrap_permission and not has_standalone_permission:
        raise PlatformAccessDeniedError(ACCESS_DENIED)

    # The policy end of the session again, on a clock read after the fence
    # (SEC-V1-04D-R2B): the fence can be held, and the check before the
    # transaction was made before that wait.
    if context_has_expired(context):
        raise PlatformAccessDeniedError(ACCESS_DENIED)

    # 3. The replay check.
    stored = select_provisioning_request(cursor, founder_id, request_key)
    if stored is not None:
        if stored["request_digest"] != request_digest:
            raise ProvisioningConflictError("The request key was used for another request")
        return (stored["organization_id"], True)

    # 4. The step-up proof of this session. A failure rolls everything back.
    if proof_digest is None:
        raise StepUpRequiredError("Step-up required")
    if not gate.consume_proof(cursor, proof_digest, context):
        raise StepUpRequiredError("Step-up required")

    # 5. The quota of the founder in the window (database clock).
    if count_recent_provisioning_requests(cursor, founder_id, window_seconds) >= quota:
        raise ProvisioningQuotaError("The provisioning quota is used")

    # 6. The organization, its first admin and the request record, together.
    organization_id = insert_organization(cursor, name, industry)
    insert_membership(cursor, organization_id, founder_id, ROLE_ADMIN)
    insert_provisioning_request(
        cursor, founder_id, request_key, request_digest, organization_id
    )

    return (organization_id, False)


def _prepare_keys(key_hook: object, organization_id: int) -> None:
    prepared = False
    try:
        key_hook.prepare(organization_id)
        prepared = True
    except Exception:
        # The cause is not shown: it could hold a key identifier. The
        # organization stays and the request can be repeated.
        prepared = False

    # Raise here, outside of the except block, so no chain holds the cause.
    if not prepared:
        raise OrganizationKeyPreparationError(KEY_PREPARATION_ERROR)


def _validate_request_key(request_key: object) -> UUID:
    if type(request_key) is UUID:
        return request_key
    if type(request_key) is not str:
        raise InputValidationError("Request key must be a UUID")

    parsed = None
    try:
        parsed = UUID(request_key)
    except ValueError:
        parsed = None

    if parsed is None:
        raise InputValidationError("Request key must be a UUID")
    return parsed


def _check_collaborators(gate: object, key_hook: object) -> None:
    # The collaborators come from trusted wiring, never from a request.
    if gate is None:
        raise TypeError(COLLABORATOR_ERROR)
    if key_hook is None:
        raise TypeError(COLLABORATOR_ERROR)
    if not callable(getattr(key_hook, "prepare", None)):
        raise TypeError(COLLABORATOR_ERROR)
