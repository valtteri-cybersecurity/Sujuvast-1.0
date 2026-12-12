"""The adapter of the alias profile (Kutsumanimimalli).

The adapter works on an already opened nickname. It neither encrypts nor
decrypts anything: opening the stored value belongs to the protector of
carelog/services/alias_protection.py. An alias row must hold no person field
at all (PRIV-PROF-003), so a row with any of them is refused and is never
shown.
"""

from collections.abc import Mapping
from typing import NoReturn

from carelog.profiles.alias.alias_rules import NICKNAME_FIELD
from carelog.profiles.alias.alias_rules import validate_nickname
from carelog.profiles.errors import ProfileFieldError
from carelog.profiles.profile_types import ProfileType

# The columns that are always NULL for an alias customer (PRIV-PROF-003).
# Listed here, because this package must not import the business profile.
# tests/profiles/test_alias_adapter.py pins the list to the person fields.
PERSON_COLUMNS_REFUSED = (
    "first_name",
    "last_name",
    "phone",
    "email",
    "street_address",
    "postal_code",
    "city",
    "distance_from_home_km",
)

# Error messages are fixed so that input values never appear in them.
DISPLAY_NAME_ERROR = "invalid stored alias"
CHANGE_ERROR = "alias profile objects cannot be changed"


class AliasProfileAdapter:
    """Resolves the display name of an alias customer. Stateless."""

    __slots__ = ()

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(CHANGE_ERROR)

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(CHANGE_ERROR)

    @property
    def profile_type(self) -> ProfileType:
        """Return ProfileType.ALIAS."""
        return ProfileType.ALIAS

    def resolve_display_name(self, stored_fields: Mapping[str, object]) -> str:
        """Return the opened nickname of an alias row.

        A row with any person field, without a nickname or with a nickname
        that the input rules refuse is refused with a fixed message that
        holds no value. So a stored ciphertext, bytes or a value that was
        written around the rules is never shown as a name.
        """
        if not isinstance(stored_fields, Mapping):
            raise ValueError(DISPLAY_NAME_ERROR)
        for column in PERSON_COLUMNS_REFUSED:
            if stored_fields.get(column) is not None:
                raise ValueError(DISPLAY_NAME_ERROR)
        if NICKNAME_FIELD not in stored_fields:
            raise ValueError(DISPLAY_NAME_ERROR)

        stored_nickname = stored_fields[NICKNAME_FIELD]
        try:
            nickname = validate_nickname(stored_nickname)
        except ProfileFieldError:
            raise ValueError(DISPLAY_NAME_ERROR) from None
        # A stored value is already in its accepted form.
        if nickname != stored_nickname:
            raise ValueError(DISPLAY_NAME_ERROR)
        return nickname
