"""The server side gate of the business (Nimimalli) customer profile.

Every service that reads or writes person data of a customer (names, contact
details, address, distance or route text) calls require_business_profile in
its own transaction, after it has authorized the actor. The deployment policy
of the process is the ceiling: under production-v1 the business profile is
refused, so no request, role, industry or organization grant can activate it
in a 1.0 production environment.

Archiving a client and deleting a saved trip are not gated. They store no new
content and return none, and they stay available for data minimisation.

The database holds no profile type and no profile grant yet (the migrations
belong to the database line), so every stored customer row is a business row.
"""

from carelog.profiles.definitions import ProfileDefinition
from carelog.database.postgres_connection import get_postgres_connection
from carelog.database.repositories.profile_grants import lock_profile_guard
from carelog.database.repositories.profile_grants import load_profile_policy
from carelog.profiles.errors import ProfileDeniedError
from carelog.profiles.policies import OrganizationProfilePolicy
from carelog.profiles.profile_types import CustomerOperation
from carelog.profiles.profile_types import ProfileType
from carelog.profiles.resolver import ProfileResolver
from carelog.services.exceptions import CustomerProfileRefusedError
from carelog.services.profile_runtime import build_available_alias_profile_resolver
from carelog.services.profile_runtime import build_profile_resolver

# The only customer rows of the current schema are business rows, so every
# organization holds this grant until a grant table exists. The deployment
# policy still decides: a grant never widens it. The alias profile is not
# granted here, so it stays refused for every organization.
LEGACY_ORGANIZATION_GRANT = frozenset({ProfileType.PERSON})

# The message is fixed: it names no profile, organization or policy.
PROFILE_REFUSED_ERROR = "Customer profile is not available"


def load_organization_profile_policy(
    organization_id: int,
) -> OrganizationProfilePolicy:
    """Return the profiles granted to one organization.

    The grant table of the database replaces this function when it exists.
    """
    return OrganizationProfilePolicy(
        organization_id=organization_id,
        allowed_profiles=LEGACY_ORGANIZATION_GRANT,
    )


def load_database_organization_profile_policy(
    organization_id: int,
) -> OrganizationProfilePolicy:
    """Read operator grants from the database, refusing missing grants."""
    connection = get_postgres_connection()
    try:
        with connection.cursor() as cursor:
            return load_profile_policy(cursor, organization_id)
    finally:
        connection.close()


def resolve_profile(
    resolver: ProfileResolver,
    organization_policy: OrganizationProfilePolicy,
    profile_type: ProfileType,
    organization_id: int,
    operation: CustomerOperation,
) -> ProfileDefinition:
    """Return the definition of one profile for one operation, or refuse.

    The one place where a refusal of the engine becomes a service error. Both
    customer profiles go through it.
    """
    try:
        if operation is CustomerOperation.CREATE:
            return resolver.resolve_new_customer(
                requested_profile=profile_type,
                organization_id=organization_id,
                organization_policy=organization_policy,
            )
        return resolver.resolve_profile_operation(
            requested_profile=profile_type,
            operation=operation,
            organization_id=organization_id,
            organization_policy=organization_policy,
        )
    except ProfileDeniedError:
        raise CustomerProfileRefusedError(PROFILE_REFUSED_ERROR) from None


def require_business_profile(
    organization_id: int, operation: CustomerOperation
) -> None:
    """Refuse the operation unless the business profile may be used.

    organization_id is the one of the authorized actor, never one of a
    request. Raises CustomerProfileRefusedError, and ConfigurationError when
    the runtime mode or the profile policy of the process is missing or not
    allowed. Both refuse the operation.
    """
    resolve_profile(
        build_profile_resolver(),
        load_organization_profile_policy(organization_id),
        ProfileType.PERSON,
        organization_id,
        operation,
    )


def require_alias_profile(
    cursor: object,
    organization_id: int,
    operation: CustomerOperation,
    return_definition: bool = False,
    resolver: ProfileResolver | None = None,
) -> ProfileDefinition | None:
    """Refuse the operation unless Alias is granted in this transaction.

    The guard lock and grant read use the caller's cursor. This keeps a write
    decision serialized with an operator revocation and prevents a missing
    guard from being treated as an available profile.
    """
    if resolver is None:
        resolver = build_available_alias_profile_resolver()
    if not lock_profile_guard(cursor, organization_id):
        raise CustomerProfileRefusedError(PROFILE_REFUSED_ERROR)
    organization_policy = load_profile_policy(cursor, organization_id)
    definition = resolve_profile(
        resolver,
        organization_policy,
        ProfileType.ALIAS,
        organization_id,
        operation,
    )
    if return_definition:
        return definition
    return None


def require_plaintext_free_text(organization_id: int) -> None:
    """Refuse a new free text about a customer while it is stored in clear.

    Visit descriptions and notes, note history and expense descriptions can
    hold anything about a customer, also special categories (health). They
    are stored in clear text today, which the business profile accepts only
    in development. Under production-v1 a non-empty text is refused here, on
    the server; clearing a text and reading are allowed. The block ends when
    these fields are encrypted (SEC-V1-05, agent A).
    """
    resolve_profile(
        build_profile_resolver(),
        load_organization_profile_policy(organization_id),
        ProfileType.PERSON,
        organization_id,
        CustomerOperation.UPDATE,
    )
