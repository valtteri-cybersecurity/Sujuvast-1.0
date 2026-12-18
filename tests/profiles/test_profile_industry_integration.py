"""Checks between the customer profile engine and the industry engine.

The industry engine adapts wording, product features and defaults. These
tests check that no industry value can select, widen or switch a customer
profile: the profile resolver and the profile policies give the same results
with any industry, and refuse every industry value given in place of a
profile value. The tests use fake adapters and no database or network.

This file travels with the profile engine, so the industry tests never need
carelog.profiles.
"""

import ast
import inspect
from pathlib import Path

import pytest

from carelog.industries.definitions import IndustryDefinition
from carelog.industries.errors import IndustryDenialReason
from carelog.industries.errors import IndustryDeniedError
from carelog.industries.industry_types import IndustryCapability
from carelog.industries.industry_types import IndustryDefaultKey
from carelog.industries.industry_types import IndustryId
from carelog.industries.industry_types import IndustryTerm
from carelog.industries.industry_types import parse_industry_id
from carelog.industries.registry import IndustryRegistry
from carelog.industries.standard import build_standard_registry
from carelog.profiles.definitions import ALIAS_OPERATIONS
from carelog.profiles.definitions import MAXIMUM_OPERATIONS
from carelog.profiles.definitions import PERSON_OPERATIONS
from carelog.profiles.definitions import ProfileDefinition
from carelog.profiles.errors import ProfileDenialReason
from carelog.profiles.errors import ProfileDeniedError
from carelog.profiles.models import CustomerProfileRecord
from carelog.profiles.policies import DEVELOPMENT_DEPLOYMENT_POLICY
from carelog.profiles.policies import PRODUCTION_V1_DEPLOYMENT_POLICY
from carelog.profiles.policies import DeploymentProfilePolicy
from carelog.profiles.policies import OrganizationProfilePolicy
from carelog.profiles.profile_types import CustomerOperation
from carelog.profiles.profile_types import ProfileAvailability
from carelog.profiles.profile_types import ProfileType
from carelog.profiles.profile_types import parse_profile_type
from carelog.profiles.registry import ProfileRegistry
from carelog.profiles.resolver import ProfileResolver

PROJECT_ROOT = Path(__file__).resolve().parents[2]
INDUSTRIES_DIRECTORY = PROJECT_ROOT / "carelog" / "industries"
PROFILES_DIRECTORY = PROJECT_ROOT / "carelog" / "profiles"
THIS_FILE = Path(__file__).resolve()

ALIAS = ProfileType.ALIAS
PERSON = ProfileType.PERSON
WRITE_ROUTE_TEXT = CustomerOperation.WRITE_ROUTE_TEXT

ORGANIZATION_ID = 7
CLIENT_ID = 41

# Python constructs that the project rules forbid.
FORBIDDEN_NODE_TYPES = (
    ast.Lambda,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
    ast.IfExp,
    ast.NamedExpr,
    ast.Global,
    ast.Nonlocal,
)


class FakeAdapter:
    """A stateless fake adapter of one profile type."""

    def __init__(self, profile_type: ProfileType) -> None:
        self._profile_type = profile_type

    @property
    def profile_type(self) -> ProfileType:
        return self._profile_type

    def resolve_display_name(self, stored_fields: object) -> str:
        return "Kutsumanimi"


class FakeRules:
    """Fake validation rules that accept nothing."""

    def validate(self, operation: object, fields: object) -> object:
        if len(fields) > 0:
            raise ValueError("field not allowed")
        return {}


def available_definition(
    profile_type: ProfileType, operations: frozenset
) -> ProfileDefinition:
    return ProfileDefinition(
        profile_type=profile_type,
        availability=ProfileAvailability.AVAILABLE,
        supported_operations=operations,
        adapter=FakeAdapter(profile_type),
        validation_rules=FakeRules(),
    )


def make_resolver(deployment_policy: DeploymentProfilePolicy) -> ProfileResolver:
    registry = ProfileRegistry(
        [
            available_definition(ALIAS, ALIAS_OPERATIONS),
            available_definition(PERSON, PERSON_OPERATIONS),
        ]
    )
    return ProfileResolver(registry=registry, deployment_policy=deployment_policy)


def full_grant() -> OrganizationProfilePolicy:
    # The organization is granted both profiles, so only the deployment
    # policy and the profile definitions can refuse.
    return OrganizationProfilePolicy(
        organization_id=ORGANIZATION_ID, allowed_profiles=frozenset({ALIAS, PERSON})
    )


def record_of(profile_type: ProfileType) -> CustomerProfileRecord:
    return CustomerProfileRecord(
        client_id=CLIENT_ID,
        organization_id=ORGANIZATION_ID,
        profile_type=profile_type,
    )


def outcome_new(
    resolver: ProfileResolver, requested_profile: object
) -> tuple[str, object]:
    try:
        definition = resolver.resolve_new_customer(
            requested_profile=requested_profile,
            organization_id=ORGANIZATION_ID,
            organization_policy=full_grant(),
        )
    except ProfileDeniedError as error:
        return ("denied", error.reason)
    return ("resolved", definition.profile_type)


def outcome_existing(
    resolver: ProfileResolver,
    requested_profile: object,
    operation: object,
    record: CustomerProfileRecord,
) -> tuple[str, object]:
    try:
        definition = resolver.resolve_existing_customer(
            requested_profile=requested_profile,
            operation=operation,
            record=record,
            organization_id=ORGANIZATION_ID,
            organization_policy=full_grant(),
        )
    except ProfileDeniedError as error:
        return ("denied", error.reason)
    return ("resolved", definition.profile_type)


def profile_results() -> list[object]:
    """Return every resolver and policy result for the known profile values."""
    results = []
    policies = [PRODUCTION_V1_DEPLOYMENT_POLICY, DEVELOPMENT_DEPLOYMENT_POLICY]
    for policy in policies:
        results.append(policy.allowed_profiles)
        resolver = make_resolver(policy)
        for profile_type in ProfileType:
            results.append(policy.allows(profile_type))
            results.append(outcome_new(resolver, profile_type))
            for record_type in ProfileType:
                for operation in CustomerOperation:
                    results.append(
                        outcome_existing(
                            resolver, profile_type, operation, record_of(record_type)
                        )
                    )
    for profile_type in ProfileType:
        results.append(MAXIMUM_OPERATIONS[profile_type])
    return results


def enum_values(enum_type: type) -> list[str]:
    values = []
    for member in enum_type:
        values.append(member.value)
    return values


def industry_values() -> list[object]:
    """Return every value of the industry engine that could be misused."""
    values = []
    registry = build_standard_registry()
    values.append(registry)
    enums = [IndustryId, IndustryTerm, IndustryCapability, IndustryDefaultKey]
    for enum_type in enums:
        for member in enum_type:
            values.append(member)
            values.append(member.value)
            values.append(member.name)
    for definition in registry.definitions:
        values.append(definition)
        values.append(definition.display_name)
        values.append(definition.capabilities)
        values.append(definition.terminology)
        values.append(definition.defaults)
        for term in IndustryTerm:
            values.append(definition.term(term))
        for key in IndustryDefaultKey:
            values.append(definition.default_value(key))
    return values


def hashable_industry_values() -> list[object]:
    values = []
    for value in industry_values():
        try:
            hash(value)
        except TypeError:
            continue
        values.append(value)
    return values


def python_files(directory: Path) -> list[Path]:
    files = []
    for path in sorted(directory.iterdir()):
        if path.suffix == ".py":
            files.append(path)
    return files


def parse_file(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def imported_modules(tree: ast.Module) -> list[str]:
    modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.append(alias.name)
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0
            modules.append(node.module)
    return modules


def string_values(tree: ast.Module) -> list[str]:
    docstrings = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            docstrings.append(node.value)
    values = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and type(node.value) is str:
            is_docstring = False
            for docstring in docstrings:
                if docstring is node:
                    is_docstring = True
            if not is_docstring:
                values.append(node.value)
    return values


# Static separation of the two engines


def test_this_file_follows_the_python_rules() -> None:
    for node in ast.walk(parse_file(THIS_FILE)):
        assert not isinstance(node, FORBIDDEN_NODE_TYPES)


def test_the_profile_engine_does_not_import_the_industry_engine() -> None:
    for path in python_files(PROFILES_DIRECTORY):
        for module in imported_modules(parse_file(path)):
            assert not module.startswith("carelog.industries"), path.name


def test_the_industry_engine_uses_no_profile_values() -> None:
    forbidden_values = []
    for value in enum_values(CustomerOperation):
        forbidden_values.append(value)
    for value in enum_values(ProfileType):
        forbidden_values.append(value)
    for path in python_files(INDUSTRIES_DIRECTORY):
        for value in string_values(parse_file(path)):
            assert value not in forbidden_values, path.name


# Disjoint vocabularies


def test_industry_values_are_disjoint_from_profile_values() -> None:
    profile_values = []
    for value in enum_values(CustomerOperation):
        profile_values.append(value)
    for value in enum_values(ProfileType):
        profile_values.append(value)
    enums = [IndustryId, IndustryTerm, IndustryCapability, IndustryDefaultKey]
    for enum_type in enums:
        for value in enum_values(enum_type):
            assert value not in profile_values


def test_profile_values_are_not_industries() -> None:
    values = []
    for member in ProfileType:
        values.append(member)
        values.append(member.value)
    for member in CustomerOperation:
        values.append(member)
        values.append(member.value)
    registry = build_standard_registry()
    for value in values:
        with pytest.raises(IndustryDeniedError) as caught:
            parse_industry_id(value)
        assert caught.value.reason is IndustryDenialReason.UNKNOWN_INDUSTRY
        with pytest.raises(IndustryDeniedError) as caught:
            registry.get_definition(value)
        assert caught.value.reason is IndustryDenialReason.UNKNOWN_INDUSTRY


# No industry value is accepted as a profile value


def test_parse_profile_type_refuses_every_industry_value() -> None:
    for value in industry_values():
        with pytest.raises(ProfileDeniedError) as caught:
            parse_profile_type(value)
        assert caught.value.reason is ProfileDenialReason.UNKNOWN_PROFILE


def test_profile_policies_refuse_every_industry_value() -> None:
    policies = [
        PRODUCTION_V1_DEPLOYMENT_POLICY,
        DEVELOPMENT_DEPLOYMENT_POLICY,
        full_grant(),
    ]
    for value in industry_values():
        for policy in policies:
            assert policy.allows(value) is False


def test_profile_policies_cannot_be_built_from_industry_values() -> None:
    values = hashable_industry_values()
    assert IndustryId.HOME_ASSISTANCE in values
    for value in values:
        with pytest.raises(TypeError):
            DeploymentProfilePolicy(allowed_profiles=frozenset({value}))
        with pytest.raises(TypeError):
            OrganizationProfilePolicy(
                organization_id=ORGANIZATION_ID, allowed_profiles=frozenset({value})
            )
    for definition in build_standard_registry().definitions:
        with pytest.raises(TypeError):
            DeploymentProfilePolicy(allowed_profiles=definition.capabilities)
        with pytest.raises(TypeError):
            DeploymentProfilePolicy(allowed_profiles=definition)


def test_resolver_refuses_industry_values_as_profile_or_operation() -> None:
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    for value in industry_values():
        assert outcome_new(resolver, value) == (
            "denied",
            ProfileDenialReason.UNKNOWN_PROFILE,
        )
        assert outcome_existing(
            resolver, value, CustomerOperation.READ, record_of(ALIAS)
        ) == ("denied", ProfileDenialReason.UNKNOWN_PROFILE)
        for profile_type in ProfileType:
            assert outcome_existing(
                resolver, profile_type, value, record_of(profile_type)
            ) == ("denied", ProfileDenialReason.OPERATION_NOT_SUPPORTED)


def test_resolver_refuses_industry_values_as_trusted_arguments() -> None:
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    for value in industry_values():
        with pytest.raises(TypeError):
            resolver.resolve_new_customer(
                requested_profile=ALIAS,
                organization_id=ORGANIZATION_ID,
                organization_policy=value,
            )
        with pytest.raises(TypeError):
            resolver.resolve_existing_customer(
                requested_profile=ALIAS,
                operation=CustomerOperation.READ,
                record=value,
                organization_id=ORGANIZATION_ID,
                organization_policy=full_grant(),
            )
        if type(value) is not int:
            with pytest.raises(ValueError):
                resolver.resolve_new_customer(
                    requested_profile=ALIAS,
                    organization_id=value,
                    organization_policy=full_grant(),
                )
    for registry_value in (build_standard_registry(), IndustryRegistry):
        with pytest.raises(TypeError):
            ProfileResolver(
                registry=registry_value,
                deployment_policy=PRODUCTION_V1_DEPLOYMENT_POLICY,
            )
    profile_registry = ProfileRegistry(
        [available_definition(ALIAS, ALIAS_OPERATIONS)]
    )
    for definition in build_standard_registry().definitions:
        with pytest.raises(TypeError):
            ProfileResolver(registry=profile_registry, deployment_policy=definition)
        with pytest.raises(TypeError):
            ProfileRegistry([definition])


# Industries never widen or switch a customer profile

# The profile entry points whose parameters are pinned below.
PROFILE_ENTRY_POINTS = (
    ProfileResolver,
    DeploymentProfilePolicy,
    OrganizationProfilePolicy,
    ProfileRegistry,
    parse_profile_type,
)
# Parameter name fragments that would let an industry reach the profile code.
INDUSTRY_PARAMETER_FRAGMENTS = ("industry", "capabilit")


def public_callables(entry_point: object) -> list[object]:
    """Return the entry point and, for a class, its public callables."""
    callables = [entry_point]
    if not isinstance(entry_point, type):
        return callables
    for name in dir(entry_point):
        if name.startswith("_"):
            continue
        attribute = inspect.getattr_static(entry_point, name)
        if isinstance(attribute, property):
            callables.append(attribute.fget)
            continue
        if isinstance(attribute, (staticmethod, classmethod)):
            callables.append(attribute.__func__)
            continue
        if callable(attribute):
            callables.append(attribute)
    return callables


def test_no_profile_entry_point_accepts_an_industry_parameter() -> None:
    # The structural guarantee behind the regression baselines below: no
    # public profile callable can even receive an industry or a capability.
    checked = 0
    for entry_point in PROFILE_ENTRY_POINTS:
        for candidate in public_callables(entry_point):
            signature = inspect.signature(candidate)
            for parameter_name in signature.parameters:
                lowered = parameter_name.lower()
                for fragment in INDUSTRY_PARAMETER_FRAGMENTS:
                    assert fragment not in lowered, (candidate, parameter_name)
            checked = checked + 1
    # The class constructors and at least resolve_new_customer,
    # resolve_existing_customer, allows and get_definition were checked.
    assert checked >= 10


def test_no_industry_capability_lets_an_alias_write_route_text() -> None:
    """Regression baseline: the resolver never receives the industry here.

    The loop over industries cannot fail because of an industry value; the
    structural guarantee is test_no_profile_entry_point_accepts_an_industry_parameter.
    """
    registry = build_standard_registry()
    for policy in (PRODUCTION_V1_DEPLOYMENT_POLICY, DEVELOPMENT_DEPLOYMENT_POLICY):
        resolver = make_resolver(policy)
        for industry_id in IndustryId:
            definition = registry.get_definition(industry_id)
            for capability in IndustryCapability:
                definition.has_capability(capability)
                assert outcome_existing(
                    resolver, ALIAS, WRITE_ROUTE_TEXT, record_of(ALIAS)
                ) == ("denied", ProfileDenialReason.OPERATION_NOT_SUPPORTED)
                assert outcome_existing(
                    resolver, ALIAS, capability, record_of(ALIAS)
                ) == ("denied", ProfileDenialReason.OPERATION_NOT_SUPPORTED)
            assert WRITE_ROUTE_TEXT not in MAXIMUM_OPERATIONS[ALIAS]


def test_trip_logging_industries_cannot_enable_the_person_profile() -> None:
    """Regression baseline: the resolver never receives the industry here.

    The loop over industries cannot fail because of an industry value; the
    structural guarantee is test_no_profile_entry_point_accepts_an_industry_parameter.
    """
    registry = build_standard_registry()
    resolver = make_resolver(PRODUCTION_V1_DEPLOYMENT_POLICY)
    trip_logging_industries = []
    for definition in registry.definitions:
        if definition.default_value(IndustryDefaultKey.TRIP_LOGGING_ENABLED):
            trip_logging_industries.append(definition.industry_id)
        assert outcome_new(resolver, PERSON) == (
            "denied",
            ProfileDenialReason.NOT_ALLOWED_IN_DEPLOYMENT,
        )
        for operation in CustomerOperation:
            assert outcome_existing(
                resolver, PERSON, operation, record_of(PERSON)
            ) == ("denied", ProfileDenialReason.NOT_ALLOWED_IN_DEPLOYMENT)
        assert PRODUCTION_V1_DEPLOYMENT_POLICY.allows(PERSON) is False
    assert IndustryId.HOME_ASSISTANCE in trip_logging_industries
    assert IndustryId.CLEANING in trip_logging_industries


def test_an_industry_cannot_switch_the_profile_of_a_customer() -> None:
    """Regression baseline: the resolver never receives the industry here.

    Apart from the industry id given as a profile value, the loop cannot fail
    because of an industry value; the structural guarantee is
    test_no_profile_entry_point_accepts_an_industry_parameter.
    """
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    for definition in build_standard_registry().definitions:
        assert type(definition) is IndustryDefinition
        assert outcome_existing(
            resolver, PERSON, CustomerOperation.UPDATE, record_of(ALIAS)
        ) == ("denied", ProfileDenialReason.RECORD_PROFILE_MISMATCH)
        assert outcome_existing(
            resolver, ALIAS, CustomerOperation.UPDATE, record_of(PERSON)
        ) == ("denied", ProfileDenialReason.RECORD_PROFILE_MISMATCH)
        industry_id = definition.industry_id
        assert outcome_existing(
            resolver, industry_id, CustomerOperation.UPDATE, record_of(ALIAS)
        ) == ("denied", ProfileDenialReason.UNKNOWN_PROFILE)


def test_building_industry_registries_leaves_profile_results_unchanged() -> None:
    """Regression baseline: the resolver never receives the industry here.

    It only shows that using the industry engine leaves no state behind that
    changes profile results; the structural guarantee is
    test_no_profile_entry_point_accepts_an_industry_parameter.
    """
    before = profile_results()
    rounds = 0
    while rounds < 3:
        rounds = rounds + 1
        registry = build_standard_registry()
        for industry_id in IndustryId:
            definition = registry.get_definition(industry_id)
            for capability in IndustryCapability:
                definition.has_capability(capability)
            for key in IndustryDefaultKey:
                definition.default_value(key)
            for term in IndustryTerm:
                definition.term(term)
        assert profile_results() == before
    assert PRODUCTION_V1_DEPLOYMENT_POLICY.allowed_profiles == frozenset({ALIAS})
    assert ("resolved", ALIAS) in before
    assert ("denied", ProfileDenialReason.NOT_ALLOWED_IN_DEPLOYMENT) in before
