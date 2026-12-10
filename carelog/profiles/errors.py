"""Errors of the customer profile engine (PROFILE-01).

Every refusal of the engine raises ProfileDeniedError with the same fixed
message. The reason tells trusted server code which control refused, and it
never contains an input value.
"""

from enum import Enum

PROFILE_DENIED_ERROR = "customer profile refused"
REASON_TYPE_ERROR = "reason must be ProfileDenialReason"


class ProfileDenialReason(Enum):
    """The control that refused a customer profile."""

    UNKNOWN_PROFILE = "unknown_profile"
    NOT_REGISTERED = "not_registered"
    NOT_IMPLEMENTED = "not_implemented"
    NOT_ALLOWED_IN_DEPLOYMENT = "not_allowed_in_deployment"
    NOT_ALLOWED_FOR_ORGANIZATION = "not_allowed_for_organization"
    ORGANIZATION_MISMATCH = "organization_mismatch"
    RECORD_PROFILE_MISMATCH = "record_profile_mismatch"
    OPERATION_NOT_SUPPORTED = "operation_not_supported"


class ProfileDeniedError(Exception):
    """A customer profile was refused. The message is always the same."""

    def __init__(self, reason: ProfileDenialReason) -> None:
        if type(reason) is not ProfileDenialReason:
            raise TypeError(REASON_TYPE_ERROR)
        super().__init__(PROFILE_DENIED_ERROR)
        self._reason = reason

    def __reduce__(self) -> tuple[type, tuple[ProfileDenialReason]]:
        # args holds the message, so copying must rebuild from the reason.
        return (ProfileDeniedError, (self._reason,))

    @property
    def reason(self) -> ProfileDenialReason:
        """Return the control that refused the profile."""
        return self._reason
