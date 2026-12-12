"""Errors of the industry engine (INDUSTRY-01).

Every refusal of an industry raises IndustryDeniedError with the same fixed
message. The reason tells trusted server code which control refused, and it
never contains an input value.
"""

from enum import Enum

INDUSTRY_DENIED_ERROR = "industry refused"
REASON_TYPE_ERROR = "reason must be IndustryDenialReason"


class IndustryDenialReason(Enum):
    """The control that refused an industry."""

    UNKNOWN_INDUSTRY = "unknown_industry"
    NOT_REGISTERED = "not_registered"


class IndustryDeniedError(Exception):
    """An industry was refused. The message is always the same."""

    def __init__(self, reason: IndustryDenialReason) -> None:
        if type(reason) is not IndustryDenialReason:
            raise TypeError(REASON_TYPE_ERROR)
        super().__init__(INDUSTRY_DENIED_ERROR)
        self._reason = reason

    def __reduce__(self) -> tuple[type, tuple[IndustryDenialReason]]:
        # args holds the message, so copying must rebuild from the reason.
        return (IndustryDeniedError, (self._reason,))

    @property
    def reason(self) -> IndustryDenialReason:
        """Return the control that refused the industry."""
        return self._reason
