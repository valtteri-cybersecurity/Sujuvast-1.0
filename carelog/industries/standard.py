"""The built-in industry definitions and the standard registry.

The generic, industry independent base profile is IndustryId.OTHER: neutral
words and conservative defaults, trip logging off by default. Home assistance
(kotiapupalvelu) has trip logging on by default, which is an approved product
rule. Cleaning is a known industry but not implemented yet, so it is not
registered and a lookup of it is refused.

Each function builds new objects on every call, so the module holds no state.
"""

from carelog.industries.definitions import IndustryDefinition
from carelog.industries.industry_types import IndustryCapability
from carelog.industries.industry_types import IndustryDefaultKey
from carelog.industries.industry_types import IndustryId
from carelog.industries.industry_types import IndustryTerm
from carelog.industries.registry import IndustryRegistry

STANDARD_VISIT_DURATION_MINUTES = 60


def _all_capabilities() -> frozenset[IndustryCapability]:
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
        capabilities=_all_capabilities(),
        defaults={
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


def build_standard_registry() -> IndustryRegistry:
    """Return a new registry of the implemented industries."""
    return IndustryRegistry(
        (
            build_other_definition(),
            build_home_assistance_definition(),
        )
    )
