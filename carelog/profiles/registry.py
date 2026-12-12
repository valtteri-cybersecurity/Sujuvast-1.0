"""The registry of the customer profiles of one deployment.

Trusted server code builds the registry from its own definitions. A lookup
returns the definition of exactly the requested profile type or refuses. It
never returns another profile.
"""

from typing import NoReturn

from carelog.profiles.definitions import ProfileDefinition
from carelog.profiles.errors import ProfileDenialReason
from carelog.profiles.errors import ProfileDeniedError
from carelog.profiles.profile_types import ProfileType

# Error messages are fixed so that input values never appear in them.
DEFINITIONS_TYPE_ERROR = "definitions must be a list or a tuple"
DEFINITIONS_EMPTY_ERROR = "definitions must not be empty"
DEFINITION_TYPE_ERROR = "definition must be ProfileDefinition"
DUPLICATE_DEFINITION_ERROR = "duplicate profile_type"
REGISTRY_CHANGE_ERROR = "profile registry objects cannot be changed"
REGISTRY_COPY_ERROR = "profile registry objects cannot be pickled or copied"


class ProfileRegistry:
    """An immutable set of profile definitions, at most one per profile type."""

    __slots__ = ("_definitions",)

    def __init__(
        self, definitions: list[ProfileDefinition] | tuple[ProfileDefinition, ...]
    ) -> None:
        # Calling __init__ a second time would change an accepted registry.
        if hasattr(self, "_definitions"):
            raise AttributeError(REGISTRY_CHANGE_ERROR)
        if type(definitions) is not list and type(definitions) is not tuple:
            raise TypeError(DEFINITIONS_TYPE_ERROR)

        # A later change to the list of the caller must not reach the registry.
        accepted_definitions = tuple(definitions)
        if len(accepted_definitions) == 0:
            raise ValueError(DEFINITIONS_EMPTY_ERROR)
        seen_types = set()
        for definition in accepted_definitions:
            if type(definition) is not ProfileDefinition:
                raise TypeError(DEFINITION_TYPE_ERROR)
            if definition.profile_type in seen_types:
                raise ValueError(DUPLICATE_DEFINITION_ERROR)
            seen_types.add(definition.profile_type)

        object.__setattr__(self, "_definitions", accepted_definitions)

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(REGISTRY_CHANGE_ERROR)

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(REGISTRY_CHANGE_ERROR)

    def __reduce__(self) -> NoReturn:
        raise TypeError(REGISTRY_COPY_ERROR)

    @property
    def definitions(self) -> tuple[ProfileDefinition, ...]:
        """Return the definitions in the order they were given."""
        return self._definitions

    def get_definition(self, profile_type: object) -> ProfileDefinition:
        """Return the definition of exactly this profile type, or refuse."""
        if type(profile_type) is not ProfileType:
            raise ProfileDeniedError(ProfileDenialReason.UNKNOWN_PROFILE)
        for definition in self._definitions:
            if definition.profile_type is profile_type:
                return definition
        raise ProfileDeniedError(ProfileDenialReason.NOT_REGISTERED)
