"""Profile definitions and the maximum operations of each profile type.

A definition may narrow the operations of a profile, never widen them beyond
MAXIMUM_OPERATIONS. So an alias profile can never write route text.
"""

from dataclasses import dataclass
from dataclasses import field
from types import MappingProxyType

from carelog.profiles.contracts import CustomerProfileAdapter
from carelog.profiles.contracts import ProfileValidationRules
from carelog.profiles.immutability import refuse_reinitialization
from carelog.profiles.profile_types import CustomerOperation
from carelog.profiles.profile_types import ProfileAvailability
from carelog.profiles.profile_types import ProfileType

ALIAS_OPERATIONS = frozenset(
    {
        CustomerOperation.CREATE,
        CustomerOperation.READ,
        CustomerOperation.UPDATE,
        CustomerOperation.ARCHIVE,
    }
)
PERSON_OPERATIONS = frozenset(ALIAS_OPERATIONS | {CustomerOperation.WRITE_ROUTE_TEXT})
MAXIMUM_OPERATIONS = MappingProxyType(
    {
        ProfileType.ALIAS: ALIAS_OPERATIONS,
        ProfileType.PERSON: PERSON_OPERATIONS,
    }
)

# Error messages are fixed so that input values never appear in them.
PROFILE_TYPE_ERROR = "profile_type must be ProfileType"
AVAILABILITY_ERROR = "availability must be ProfileAvailability"
OPERATIONS_TYPE_ERROR = "supported_operations must be a frozenset of CustomerOperation"
OPERATIONS_WIDEN_ERROR = "supported_operations exceed the profile maximum"
ADAPTER_ERROR = "invalid adapter"
VALIDATION_RULES_ERROR = "invalid validation_rules"
NOT_IMPLEMENTED_ERROR = "an unimplemented profile has no adapter or validation_rules"


@refuse_reinitialization
@dataclass(frozen=True, kw_only=True)
class ProfileDefinition:
    """One customer profile as trusted server code registers it."""

    profile_type: ProfileType
    availability: ProfileAvailability
    supported_operations: frozenset[CustomerOperation]
    # Left out of repr: an implementation may hold keys or other secrets.
    adapter: CustomerProfileAdapter | None = field(repr=False)
    validation_rules: ProfileValidationRules | None = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.profile_type) is not ProfileType:
            raise TypeError(PROFILE_TYPE_ERROR)
        if type(self.availability) is not ProfileAvailability:
            raise TypeError(AVAILABILITY_ERROR)
        if type(self.supported_operations) is not frozenset:
            raise TypeError(OPERATIONS_TYPE_ERROR)
        for operation in self.supported_operations:
            if type(operation) is not CustomerOperation:
                raise TypeError(OPERATIONS_TYPE_ERROR)
        if not self.supported_operations <= MAXIMUM_OPERATIONS[self.profile_type]:
            raise ValueError(OPERATIONS_WIDEN_ERROR)

        if self.availability is ProfileAvailability.AVAILABLE:
            _check_adapter(self.adapter, self.profile_type)
            _check_validation_rules(self.validation_rules)
        else:
            if self.adapter is not None or self.validation_rules is not None:
                raise ValueError(NOT_IMPLEMENTED_ERROR)


def _check_adapter(adapter: object, profile_type: ProfileType) -> None:
    if adapter is None:
        raise ValueError(ADAPTER_ERROR)
    if getattr(adapter, "profile_type", None) is not profile_type:
        raise ValueError(ADAPTER_ERROR)
    if not callable(getattr(adapter, "resolve_display_name", None)):
        raise ValueError(ADAPTER_ERROR)


def _check_validation_rules(validation_rules: object) -> None:
    if validation_rules is None:
        raise ValueError(VALIDATION_RULES_ERROR)
    if not callable(getattr(validation_rules, "validate", None)):
        raise ValueError(VALIDATION_RULES_ERROR)
