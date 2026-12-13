"""The resolver that decides which profile definition a customer request uses.

The resolver neither authenticates anyone nor grants permissions. Trusted
server code must authenticate and authorize the caller first and pass the
organization and its profile policy from trusted data.

Checks, in this order, and all must pass:

    1. organization_id, organization_policy and record have the exact types
    2. the organization policy and the record belong to organization_id
    3. the requested profile is a known and registered profile type
    4. the definition is implemented
    5. the deployment policy allows the profile
    6. the organization policy allows the profile
    7. an existing record has exactly the requested profile type
    8. the definition supports the operation, and an existing customer is never
       created again

There is no profile change operation and no bypass for any operation.
"""

from typing import NoReturn

from carelog.profiles.definitions import ProfileDefinition
from carelog.profiles.errors import ProfileDenialReason
from carelog.profiles.errors import ProfileDeniedError
from carelog.profiles.models import CustomerProfileRecord
from carelog.profiles.models import is_positive_id
from carelog.profiles.policies import DeploymentProfilePolicy
from carelog.profiles.policies import OrganizationProfilePolicy
from carelog.profiles.profile_types import CustomerOperation
from carelog.profiles.profile_types import ProfileAvailability
from carelog.profiles.registry import ProfileRegistry

# Error messages are fixed so that input values never appear in them.
REGISTRY_TYPE_ERROR = "registry must be ProfileRegistry"
DEPLOYMENT_POLICY_TYPE_ERROR = "deployment_policy must be DeploymentProfilePolicy"
ORGANIZATION_ID_ERROR = "invalid organization_id"
ORGANIZATION_POLICY_TYPE_ERROR = "organization_policy must be OrganizationProfilePolicy"
RECORD_TYPE_ERROR = "record must be CustomerProfileRecord"
RESOLVER_CHANGE_ERROR = "profile resolver objects cannot be changed"
RESOLVER_COPY_ERROR = "profile resolver objects cannot be pickled or copied"


def _deny(reason: ProfileDenialReason) -> NoReturn:
    raise ProfileDeniedError(reason)


class ProfileResolver:
    """Resolves the profile definition of a customer request. Stateless."""

    __slots__ = ("_registry", "_deployment_policy")

    def __init__(
        self,
        *,
        registry: ProfileRegistry,
        deployment_policy: DeploymentProfilePolicy,
    ) -> None:
        # Calling __init__ a second time would change an accepted resolver.
        if hasattr(self, "_registry"):
            raise AttributeError(RESOLVER_CHANGE_ERROR)
        if type(registry) is not ProfileRegistry:
            raise TypeError(REGISTRY_TYPE_ERROR)
        if type(deployment_policy) is not DeploymentProfilePolicy:
            raise TypeError(DEPLOYMENT_POLICY_TYPE_ERROR)
        object.__setattr__(self, "_registry", registry)
        object.__setattr__(self, "_deployment_policy", deployment_policy)

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(RESOLVER_CHANGE_ERROR)

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(RESOLVER_CHANGE_ERROR)

    def __reduce__(self) -> NoReturn:
        raise TypeError(RESOLVER_COPY_ERROR)

    def resolve_new_customer(
        self,
        *,
        requested_profile: object,
        organization_id: object,
        organization_policy: object,
    ) -> ProfileDefinition:
        """Return the definition for creating a new customer, or refuse."""
        _check_trusted_arguments(organization_id, organization_policy)
        if organization_policy.organization_id != organization_id:
            _deny(ProfileDenialReason.ORGANIZATION_MISMATCH)

        definition = self._resolve_usable_definition(
            requested_profile, organization_policy
        )
        _check_operation(definition, CustomerOperation.CREATE)
        return definition

    def resolve_profile_operation(
        self,
        *,
        requested_profile: object,
        operation: object,
        organization_id: object,
        organization_policy: object,
    ) -> ProfileDefinition:
        """Return the definition for an operation that names no single record.

        For operations on a collection, such as a list, and for rows that
        hold no profile type yet. CREATE is refused here: a new customer goes
        through resolve_new_customer. When the profile of the row is known,
        use resolve_existing_customer.
        """
        _check_trusted_arguments(organization_id, organization_policy)
        if organization_policy.organization_id != organization_id:
            _deny(ProfileDenialReason.ORGANIZATION_MISMATCH)

        definition = self._resolve_usable_definition(
            requested_profile, organization_policy
        )
        if operation is CustomerOperation.CREATE:
            _deny(ProfileDenialReason.OPERATION_NOT_SUPPORTED)
        _check_operation(definition, operation)
        return definition

    def resolve_existing_customer(
        self,
        *,
        requested_profile: object,
        operation: object,
        record: object,
        organization_id: object,
        organization_policy: object,
    ) -> ProfileDefinition:
        """Return the definition for an operation on an existing customer."""
        _check_trusted_arguments(organization_id, organization_policy)
        if type(record) is not CustomerProfileRecord:
            raise TypeError(RECORD_TYPE_ERROR)
        if organization_policy.organization_id != organization_id:
            _deny(ProfileDenialReason.ORGANIZATION_MISMATCH)
        if record.organization_id != organization_id:
            _deny(ProfileDenialReason.ORGANIZATION_MISMATCH)

        definition = self._resolve_usable_definition(
            requested_profile, organization_policy
        )
        if record.profile_type is not requested_profile:
            _deny(ProfileDenialReason.RECORD_PROFILE_MISMATCH)
        # An existing customer is never created again.
        if operation is CustomerOperation.CREATE:
            _deny(ProfileDenialReason.OPERATION_NOT_SUPPORTED)
        _check_operation(definition, operation)
        return definition

    def _resolve_usable_definition(
        self,
        requested_profile: object,
        organization_policy: OrganizationProfilePolicy,
    ) -> ProfileDefinition:
        # Checks 3 to 6 of the module docstring.
        definition = self._registry.get_definition(requested_profile)
        if definition.availability is not ProfileAvailability.AVAILABLE:
            _deny(ProfileDenialReason.NOT_IMPLEMENTED)
        if not self._deployment_policy.allows(definition.profile_type):
            _deny(ProfileDenialReason.NOT_ALLOWED_IN_DEPLOYMENT)
        if not organization_policy.allows(definition.profile_type):
            _deny(ProfileDenialReason.NOT_ALLOWED_FOR_ORGANIZATION)
        return definition


def _check_trusted_arguments(
    organization_id: object, organization_policy: object
) -> None:
    if not is_positive_id(organization_id):
        raise ValueError(ORGANIZATION_ID_ERROR)
    if type(organization_policy) is not OrganizationProfilePolicy:
        raise TypeError(ORGANIZATION_POLICY_TYPE_ERROR)


def _check_operation(definition: ProfileDefinition, operation: object) -> None:
    if type(operation) is not CustomerOperation:
        _deny(ProfileDenialReason.OPERATION_NOT_SUPPORTED)
    if operation not in definition.supported_operations:
        _deny(ProfileDenialReason.OPERATION_NOT_SUPPORTED)
