"""The registry of the industries of one deployment.

Trusted server code builds the registry from its own definitions. A lookup
returns the definition of exactly the requested industry or refuses. It never
falls back to the generic industry or to any other definition.
"""

from typing import NoReturn

from carelog.industries.definitions import IndustryDefinition
from carelog.industries.errors import IndustryDenialReason
from carelog.industries.errors import IndustryDeniedError
from carelog.industries.industry_types import IndustryId

# Error messages are fixed so that input values never appear in them.
DEFINITIONS_TYPE_ERROR = "definitions must be a list or a tuple"
DEFINITIONS_EMPTY_ERROR = "definitions must not be empty"
DEFINITION_TYPE_ERROR = "definition must be IndustryDefinition"
DUPLICATE_DEFINITION_ERROR = "duplicate industry_id"
REGISTRY_CHANGE_ERROR = "industry registry objects cannot be changed"
REGISTRY_COPY_ERROR = "industry registry objects cannot be pickled or copied"


class IndustryRegistry:
    """An immutable set of industry definitions, at most one per industry."""

    __slots__ = ("_definitions",)

    def __init__(
        self, definitions: list[IndustryDefinition] | tuple[IndustryDefinition, ...]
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
        seen_industries = set()
        for definition in accepted_definitions:
            if type(definition) is not IndustryDefinition:
                raise TypeError(DEFINITION_TYPE_ERROR)
            if definition.industry_id in seen_industries:
                raise ValueError(DUPLICATE_DEFINITION_ERROR)
            seen_industries.add(definition.industry_id)

        object.__setattr__(self, "_definitions", accepted_definitions)

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(REGISTRY_CHANGE_ERROR)

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(REGISTRY_CHANGE_ERROR)

    def __reduce__(self) -> NoReturn:
        raise TypeError(REGISTRY_COPY_ERROR)

    @property
    def definitions(self) -> tuple[IndustryDefinition, ...]:
        """Return the definitions in the order they were given."""
        return self._definitions

    def get_definition(self, industry_id: object) -> IndustryDefinition:
        """Return the definition of exactly this industry, or refuse."""
        if type(industry_id) is not IndustryId:
            raise IndustryDeniedError(IndustryDenialReason.UNKNOWN_INDUSTRY)
        for definition in self._definitions:
            if definition.industry_id is industry_id:
                return definition
        raise IndustryDeniedError(IndustryDenialReason.NOT_REGISTERED)
