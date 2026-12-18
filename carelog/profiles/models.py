"""Profile neutral customer models of the profile engine."""

from dataclasses import dataclass
from dataclasses import field

from carelog.profiles.immutability import refuse_reinitialization
from carelog.profiles.profile_types import ProfileType

# Error messages are fixed so that input values never appear in them.
CLIENT_ID_ERROR = "invalid client_id"
ORGANIZATION_ID_ERROR = "invalid organization_id"
PROFILE_TYPE_ERROR = "invalid profile_type"
DISPLAY_NAME_ERROR = "invalid display_name"
IS_ARCHIVED_ERROR = "invalid is_archived"


def is_positive_id(value: object) -> bool:
    """Return True if the value is an exact int above zero. bool is refused."""
    if type(value) is not int:
        return False
    return value > 0


def _check_record_fields(
    client_id: object, organization_id: object, profile_type: object
) -> None:
    if not is_positive_id(client_id):
        raise ValueError(CLIENT_ID_ERROR)
    if not is_positive_id(organization_id):
        raise ValueError(ORGANIZATION_ID_ERROR)
    if type(profile_type) is not ProfileType:
        raise ValueError(PROFILE_TYPE_ERROR)


@refuse_reinitialization
@dataclass(frozen=True, kw_only=True)
class CustomerProfileRecord:
    """The stored profile of an existing customer, read by trusted server code."""

    client_id: int
    organization_id: int
    profile_type: ProfileType

    def __post_init__(self) -> None:
        _check_record_fields(self.client_id, self.organization_id, self.profile_type)


@refuse_reinitialization
@dataclass(frozen=True, kw_only=True)
class CustomerCore:
    """The profile neutral core of a customer."""

    client_id: int
    organization_id: int
    profile_type: ProfileType
    display_name: str = field(repr=False)
    is_archived: bool

    def __post_init__(self) -> None:
        _check_record_fields(self.client_id, self.organization_id, self.profile_type)
        if type(self.display_name) is not str:
            raise ValueError(DISPLAY_NAME_ERROR)
        if self.display_name.strip() == "":
            raise ValueError(DISPLAY_NAME_ERROR)
        if "\x00" in self.display_name:
            raise ValueError(DISPLAY_NAME_ERROR)
        if type(self.is_archived) is not bool:
            raise ValueError(IS_ARCHIVED_ERROR)
