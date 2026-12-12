"""Industries, industry terms, capabilities and default keys.

An industry adapts the wording, the product features and the defaults of the
application to one line of business. It is not a security control.

A capability names a product feature that an industry offers, for example
trip logging. A capability is not a permission or an entitlement: it never
grants access to anything, it never says who may do what, and it never
overrides a customer profile policy, a role or any other authorization rule.
Those rules are checked separately, and a feature is usable only if they
allow it.

These are plain Enums, not StrEnums, so a raw string never equals a member.
parse_industry_id is the only permitted way from untrusted or stored text to
an IndustryId. IndustryId(value) must not be used for such text: its
ValueError repeats the input.
"""

from enum import Enum

from carelog.industries.errors import IndustryDenialReason
from carelog.industries.errors import IndustryDeniedError


class IndustryId(Enum):
    """The industries that the engine knows.

    The values are the stored industry values of the organizations table.
    """

    HOME_ASSISTANCE = "home_assistance"
    CLEANING = "cleaning"
    OTHER = "other"


class IndustryTerm(Enum):
    """The words of the user interface that an industry names itself."""

    CUSTOMER = "customer"
    CUSTOMERS = "customers"
    VISIT = "visit"
    VISITS = "visits"
    EMPLOYEE = "employee"
    EMPLOYEES = "employees"
    SERVICE = "service"
    SERVICES = "services"


class IndustryCapability(Enum):
    """The product features that an industry may offer. Not permissions."""

    VISIT_PLANNING = "visit_planning"
    VISIT_LOGGING = "visit_logging"
    TRIP_LOGGING = "trip_logging"
    EXPENSE_TRACKING = "expense_tracking"
    REPORTING = "reporting"


class IndustryDefaultKey(Enum):
    """The default settings that every industry defines."""

    # Whether "Kirjaa matka" is on by default when a visit is logged.
    TRIP_LOGGING_ENABLED = "trip_logging_enabled"
    # The default length of a new visit in minutes.
    VISIT_DURATION_MINUTES = "visit_duration_minutes"


def parse_industry_id(value: object) -> IndustryId:
    """Return the IndustryId whose value is exactly the given string.

    The text is not stripped or case folded. Anything else is refused, and an
    unknown value never falls back to another industry.
    """
    if type(value) is str:
        for member in IndustryId:
            if member.value == value:
                return member
    raise IndustryDeniedError(IndustryDenialReason.UNKNOWN_INDUSTRY)
