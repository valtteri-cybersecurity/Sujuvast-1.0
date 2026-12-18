"""Customer profile types, customer operations and profile availability.

These are plain Enums, not StrEnums, so a raw string never equals a member.
parse_profile_type is the only permitted way from untrusted or stored text to a
ProfileType. ProfileType(value) must not be used for such text: its ValueError
repeats the input.
"""

from enum import Enum

from carelog.profiles.errors import ProfileDenialReason
from carelog.profiles.errors import ProfileDeniedError


class ProfileType(Enum):
    """The customer profile types that the engine knows."""

    ALIAS = "alias"
    PERSON = "person"


class CustomerOperation(Enum):
    """The operations on a customer that a profile may support."""

    CREATE = "create"
    READ = "read"
    UPDATE = "update"
    ARCHIVE = "archive"
    # Storing address based route or trip free text for a customer.
    WRITE_ROUTE_TEXT = "write_route_text"


class ProfileAvailability(Enum):
    """Whether a profile has an implementation in this build."""

    AVAILABLE = "available"
    NOT_IMPLEMENTED = "not_implemented"


def parse_profile_type(value: object) -> ProfileType:
    """Return the ProfileType whose value is exactly the given string.

    The text is not stripped or case folded. Anything else is refused.
    """
    if type(value) is str:
        for member in ProfileType:
            if member.value == value:
                return member
    raise ProfileDeniedError(ProfileDenialReason.UNKNOWN_PROFILE)
