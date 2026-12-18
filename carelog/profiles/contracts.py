"""Interfaces that every implemented customer profile provides.

These are typing Protocols only. The implementations belong to the profiles.
"""

from collections.abc import Mapping
from typing import Protocol

from carelog.profiles.profile_types import CustomerOperation
from carelog.profiles.profile_types import ProfileType


class CustomerProfileAdapter(Protocol):
    """Turns the stored fields of one profile into profile neutral values.

    An adapter is stateless. The display name it resolves is for use only, and
    the core never persists it in clear text.
    """

    @property
    def profile_type(self) -> ProfileType:
        """Return the profile type that the adapter serves."""
        ...

    def resolve_display_name(self, stored_fields: Mapping[str, object]) -> str:
        """Return the display name of a customer from its stored fields."""
        ...


class ProfileValidationRules(Protocol):
    """Validates the fields of one profile for one operation."""

    def validate(
        self, operation: CustomerOperation, fields: Mapping[str, object]
    ) -> Mapping[str, object]:
        """Return the accepted values of the given fields.

        Every field that the profile does not allow must be rejected, so a
        caller can never assign fields in bulk. Error messages must carry no
        input values.
        """
        ...
