"""The built-in industry definitions and the standard registry.

The generic, industry independent base profile is IndustryId.OTHER: neutral
words and conservative defaults, trip logging off by default. Home assistance
(kotiapupalvelu) and cleaning (siivouspalvelu) have trip logging on by
default, which is an approved product rule. Every IndustryId is registered,
so every stored industry value resolves to its own definition.

Each function builds new objects on every call, so the module holds no state.
"""

from carelog.industries.definitions import IndustryDefinition
from carelog.industries.industry_types import IndustryCapability
from carelog.industries.industry_types import IndustryDefaultKey
from carelog.industries.industry_types import IndustryId
from carelog.industries.industry_types import IndustryTerm
from carelog.industries.registry import IndustryRegistry

STANDARD_VISIT_DURATION_MINUTES = 60
# A home cleaning visit typically lasts 2 to 4 hours, and 120 minutes is a
# common minimum booking. Window washing and moving cleaning vary more. They
# may later become service categories of cleaning (kotisiivous,
# toimitilasiivous, muuttosiivous, ikkunanpesu), but no such categories exist.
CLEANING_VISIT_DURATION_MINUTES = 120


def _all_capabilities() -> frozenset[IndustryCapability]:
    # Every capability is an implemented product feature with its own backend
    # router: planning, visits, trips, expenses and reports. A capability is
    # not a permission, so offering all of them grants no access.
    capabilities = set()
    for capability in IndustryCapability:
        capabilities.add(capability)
    return frozenset(capabilities)


def build_other_definition() -> IndustryDefinition:
    """Return the generic industry independent base definition."""
    return IndustryDefinition(
        industry_id=IndustryId.OTHER,
        display_name="Muu toimiala",
        terminology={
            IndustryTerm.CUSTOMER: "asiakas",
            IndustryTerm.CUSTOMERS: "asiakkaat",
            IndustryTerm.VISIT: "käynti",
            IndustryTerm.VISITS: "käynnit",
            IndustryTerm.EMPLOYEE: "työntekijä",
            IndustryTerm.EMPLOYEES: "työntekijät",
            IndustryTerm.SERVICE: "palvelu",
            IndustryTerm.SERVICES: "palvelut",
        },
        # All implemented features are offered. They are not permissions.
        capabilities=_all_capabilities(),
        defaults={
            # Conservative: trip logging is off until the organization turns
            # it on.
            IndustryDefaultKey.TRIP_LOGGING_ENABLED: False,
            IndustryDefaultKey.VISIT_DURATION_MINUTES: STANDARD_VISIT_DURATION_MINUTES,
        },
    )


def build_home_assistance_definition() -> IndustryDefinition:
    """Return the definition of home assistance (kotiapupalvelu)."""
    return IndustryDefinition(
        industry_id=IndustryId.HOME_ASSISTANCE,
        display_name="Kotiapupalvelu",
        terminology={
            IndustryTerm.CUSTOMER: "asiakas",
            IndustryTerm.CUSTOMERS: "asiakkaat",
            IndustryTerm.VISIT: "kotikäynti",
            IndustryTerm.VISITS: "kotikäynnit",
            IndustryTerm.EMPLOYEE: "kotiavustaja",
            IndustryTerm.EMPLOYEES: "kotiavustajat",
            IndustryTerm.SERVICE: "palvelu",
            IndustryTerm.SERVICES: "palvelut",
        },
        capabilities=_all_capabilities(),
        defaults={
            # Approved product rule: "Kirjaa matka" is on by default.
            IndustryDefaultKey.TRIP_LOGGING_ENABLED: True,
            IndustryDefaultKey.VISIT_DURATION_MINUTES: STANDARD_VISIT_DURATION_MINUTES,
        },
    )


def build_cleaning_definition() -> IndustryDefinition:
    """Return the definition of cleaning (siivouspalvelu)."""
    return IndustryDefinition(
        industry_id=IndustryId.CLEANING,
        display_name="Siivouspalvelu",
        terminology={
            IndustryTerm.CUSTOMER: "asiakas",
            IndustryTerm.CUSTOMERS: "asiakkaat",
            IndustryTerm.VISIT: "siivouskäynti",
            IndustryTerm.VISITS: "siivouskäynnit",
            IndustryTerm.EMPLOYEE: "siivooja",
            IndustryTerm.EMPLOYEES: "siivoojat",
            IndustryTerm.SERVICE: "siivouspalvelu",
            IndustryTerm.SERVICES: "siivouspalvelut",
        },
        capabilities=_all_capabilities(),
        defaults={
            # Cleaners travel to the homes and premises of the customers, so
            # "Kirjaa matka" is on by default as the product rule says.
            IndustryDefaultKey.TRIP_LOGGING_ENABLED: True,
            IndustryDefaultKey.VISIT_DURATION_MINUTES: CLEANING_VISIT_DURATION_MINUTES,
        },
    )


def build_standard_registry() -> IndustryRegistry:
    """Return a new registry of every known industry."""
    return IndustryRegistry(
        (
            build_other_definition(),
            build_home_assistance_definition(),
            build_cleaning_definition(),
        )
    )
