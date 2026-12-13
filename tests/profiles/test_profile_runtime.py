"""Tests for the trusted profile runtime construction (PROFILE-03, P3-03).

They cover carelog/services/profile_runtime.py: the registry, the fixed
mapping from the policy name to a deployment policy, and the resolver built
from them. Most environments are explicit dictionaries. The tests of the real
process environment change it only through monkeypatch, which restores it.
The database and the network are not used. The end of the file checks the
import isolation and the coding rules of every new PROFILE-03 module.
"""

import ast
import copy
import inspect
import json
import pickle
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from carelog.config.errors import ConfigurationError
from carelog.config.profile_policy import POLICY_NOT_ALLOWED_ERROR
from carelog.config.profile_policy import POLICY_REQUIRED_ERROR
from carelog.config.runtime_mode import MODE_REQUIRED_ERROR
from carelog.industries.industry_types import IndustryId
from carelog.profiles.definitions import ALIAS_OPERATIONS
from carelog.profiles.definitions import PERSON_OPERATIONS
from carelog.profiles.errors import PROFILE_DENIED_ERROR
from carelog.profiles.errors import ProfileDenialReason
from carelog.profiles.errors import ProfileDeniedError
from carelog.profiles.models import CustomerProfileRecord
from carelog.profiles.business.business_adapter import BusinessAdapter
from carelog.profiles.business.business_adapter import BusinessValidationRules
from carelog.profiles.policies import DEVELOPMENT_DEPLOYMENT_POLICY
from carelog.profiles.policies import PRODUCTION_V1_DEPLOYMENT_POLICY
from carelog.profiles.policies import OrganizationProfilePolicy
from carelog.profiles.profile_types import CustomerOperation
from carelog.profiles.profile_types import ProfileAvailability
from carelog.profiles.profile_types import ProfileType
from carelog.profiles.registry import REGISTRY_CHANGE_ERROR
from carelog.profiles.registry import ProfileRegistry
from carelog.profiles.resolver import ProfileResolver
from carelog.services.profile_runtime import DEPLOYMENT_POLICIES
from carelog.services.profile_runtime import build_profile_registry
from carelog.services.profile_runtime import build_profile_resolver
from carelog.services.profile_runtime import get_deployment_policy

PROJECT_ROOT = Path(__file__).resolve().parents[2]

NEW_SOURCE_FILES = (
    PROJECT_ROOT / "carelog" / "config" / "profile_policy.py",
    PROJECT_ROOT / "carelog" / "profiles" / "business" / "business_adapter.py",
    PROJECT_ROOT / "carelog" / "profiles" / "alias" / "alias_rules.py",
    PROJECT_ROOT / "carelog" / "services" / "profile_runtime.py",
)
NEW_TEST_FILES = (
    PROJECT_ROOT / "tests" / "test_profile_policy_config.py",
    PROJECT_ROOT / "tests" / "profiles" / "test_business_adapter.py",
    PROJECT_ROOT / "tests" / "profiles" / "test_alias_rules.py",
    PROJECT_ROOT / "tests" / "profiles" / "test_profile_runtime.py",
)

ALIAS = ProfileType.ALIAS
PERSON = ProfileType.PERSON
CREATE = CustomerOperation.CREATE
READ = CustomerOperation.READ
UPDATE = CustomerOperation.UPDATE
ARCHIVE = CustomerOperation.ARCHIVE
WRITE_ROUTE_TEXT = CustomerOperation.WRITE_ROUTE_TEXT

ORGANIZATION_A = 11
ORGANIZATION_B = 12
CLIENT_ID = 301

CANARY = "runtimecanary-91c4aa"

DEVELOPMENT_ENV = {
    "CARELOG_ENV": "development",
    "CARELOG_CUSTOMER_PROFILE_POLICY": "development",
}
TEST_ENV = {"CARELOG_ENV": "test", "CARELOG_CUSTOMER_PROFILE_POLICY": "development"}
PRODUCTION_ENV = {
    "CARELOG_ENV": "production",
    "CARELOG_CUSTOMER_PROFILE_POLICY": "production-v1",
}
STAGING_ENV = {
    "CARELOG_ENV": "staging",
    "CARELOG_CUSTOMER_PROFILE_POLICY": "production-v1",
}
DEVELOPMENT_WITH_PRODUCTION_POLICY = {
    "CARELOG_ENV": "development",
    "CARELOG_CUSTOMER_PROFILE_POLICY": "production-v1",
}
ALIAS_ONLY_ENVIRONMENTS = (PRODUCTION_ENV, STAGING_ENV, DEVELOPMENT_WITH_PRODUCTION_POLICY)


def grant(organization_id: int, profiles: tuple) -> OrganizationProfilePolicy:
    return OrganizationProfilePolicy(
        organization_id=organization_id, allowed_profiles=frozenset(profiles)
    )


def record(organization_id: int, profile_type: ProfileType) -> CustomerProfileRecord:
    return CustomerProfileRecord(
        client_id=CLIENT_ID, organization_id=organization_id, profile_type=profile_type
    )


def denial_of_new(resolver: ProfileResolver, requested: object, policy: object) -> object:
    with pytest.raises(ProfileDeniedError) as caught:
        resolver.resolve_new_customer(
            requested_profile=requested,
            organization_id=ORGANIZATION_A,
            organization_policy=policy,
        )
    assert str(caught.value) == PROFILE_DENIED_ERROR
    return caught.value.reason


def denial_of_existing(
    resolver: ProfileResolver,
    requested: object,
    operation: object,
    stored: CustomerProfileRecord,
    policy: object,
) -> object:
    with pytest.raises(ProfileDeniedError) as caught:
        resolver.resolve_existing_customer(
            requested_profile=requested,
            operation=operation,
            record=stored,
            organization_id=ORGANIZATION_A,
            organization_policy=policy,
        )
    return caught.value.reason


# Registry


def test_registry_has_available_person_and_unimplemented_alias() -> None:
    registry = build_profile_registry()
    assert type(registry) is ProfileRegistry

    person = registry.get_definition(PERSON)
    assert person.availability is ProfileAvailability.AVAILABLE
    assert person.supported_operations == PERSON_OPERATIONS
    assert type(person.adapter) is BusinessAdapter
    assert type(person.validation_rules) is BusinessValidationRules

    alias = registry.get_definition(ALIAS)
    assert alias.availability is ProfileAvailability.NOT_IMPLEMENTED
    assert alias.supported_operations == ALIAS_OPERATIONS
    assert alias.adapter is None
    assert alias.validation_rules is None


def test_registry_takes_no_input() -> None:
    assert len(inspect.signature(build_profile_registry).parameters) == 0


def test_every_call_builds_a_new_registry() -> None:
    first = build_profile_registry()
    second = build_profile_registry()
    assert first is not second
    assert first.get_definition(PERSON) is not second.get_definition(PERSON)


def test_registry_cannot_be_changed_copied_or_pickled() -> None:
    registry = build_profile_registry()
    with pytest.raises(AttributeError) as caught:
        registry._definitions = ()
    assert str(caught.value) == REGISTRY_CHANGE_ERROR
    with pytest.raises(AttributeError):
        registry.__init__([])
    with pytest.raises(TypeError):
        pickle.dumps(registry)
    with pytest.raises(TypeError):
        copy.copy(registry)
    with pytest.raises(AttributeError):
        registry.get_definition(ALIAS).availability = ProfileAvailability.AVAILABLE
    assert build_profile_registry().get_definition(ALIAS).availability is (
        ProfileAvailability.NOT_IMPLEMENTED
    )


# Deployment policy


def test_policy_names_map_to_the_code_constants() -> None:
    assert dict(DEPLOYMENT_POLICIES) == {
        "production-v1": PRODUCTION_V1_DEPLOYMENT_POLICY,
        "development": DEVELOPMENT_DEPLOYMENT_POLICY,
    }
    with pytest.raises(TypeError):
        DEPLOYMENT_POLICIES["development"] = PRODUCTION_V1_DEPLOYMENT_POLICY
    assert get_deployment_policy(PRODUCTION_ENV) is PRODUCTION_V1_DEPLOYMENT_POLICY
    assert get_deployment_policy(STAGING_ENV) is PRODUCTION_V1_DEPLOYMENT_POLICY
    assert get_deployment_policy(DEVELOPMENT_ENV) is DEVELOPMENT_DEPLOYMENT_POLICY
    assert get_deployment_policy(TEST_ENV) is DEVELOPMENT_DEPLOYMENT_POLICY


@pytest.mark.parametrize(
    "environ, message",
    (
        ({"CARELOG_ENV": "production"}, POLICY_REQUIRED_ERROR),
        (
            {"CARELOG_ENV": "production", "CARELOG_CUSTOMER_PROFILE_POLICY": "development"},
            POLICY_NOT_ALLOWED_ERROR,
        ),
        (
            {"CARELOG_ENV": "staging", "CARELOG_CUSTOMER_PROFILE_POLICY": "development"},
            POLICY_NOT_ALLOWED_ERROR,
        ),
        (
            {"CARELOG_ENV": "development", "CARELOG_CUSTOMER_PROFILE_POLICY": CANARY},
            POLICY_NOT_ALLOWED_ERROR,
        ),
        ({"CARELOG_CUSTOMER_PROFILE_POLICY": "development"}, MODE_REQUIRED_ERROR),
    ),
)
def test_invalid_configuration_builds_no_resolver(environ: dict, message: str) -> None:
    with pytest.raises(ConfigurationError) as caught:
        build_profile_resolver(environ)
    assert str(caught.value) == message
    assert CANARY not in str(caught.value)


@pytest.mark.parametrize("industry", list(IndustryId))
def test_industry_values_select_no_policy(industry: IndustryId) -> None:
    environ = {"CARELOG_ENV": "development", "CARELOG_CUSTOMER_PROFILE_POLICY": industry.value}
    with pytest.raises(ConfigurationError):
        build_profile_resolver(environ)


# Resolver


def test_every_call_builds_a_new_resolver() -> None:
    first = build_profile_resolver(DEVELOPMENT_ENV)
    second = build_profile_resolver(DEVELOPMENT_ENV)
    assert type(first) is ProfileResolver
    assert first is not second


def test_development_policy_resolves_a_granted_person() -> None:
    resolver = build_profile_resolver(DEVELOPMENT_ENV)
    policy = grant(ORGANIZATION_A, (PERSON,))
    definition = resolver.resolve_new_customer(
        requested_profile=PERSON, organization_id=ORGANIZATION_A, organization_policy=policy
    )
    assert definition.profile_type is PERSON
    accepted = definition.validation_rules.validate(
        CREATE, {"first_name": "Aino", "last_name": "Virtanen"}
    )
    assert accepted["first_name"] == "Aino"
    for operation in (READ, UPDATE, ARCHIVE, WRITE_ROUTE_TEXT):
        existing = resolver.resolve_existing_customer(
            requested_profile=PERSON,
            operation=operation,
            record=record(ORGANIZATION_A, PERSON),
            organization_id=ORGANIZATION_A,
            organization_policy=policy,
        )
        assert existing.profile_type is PERSON


@pytest.mark.parametrize("environ", ALIAS_ONLY_ENVIRONMENTS)
def test_alias_only_policy_refuses_person(environ: dict) -> None:
    resolver = build_profile_resolver(environ)
    policy = grant(ORGANIZATION_A, (ALIAS, PERSON))
    assert denial_of_new(resolver, PERSON, policy) is (
        ProfileDenialReason.NOT_ALLOWED_IN_DEPLOYMENT
    )
    for operation in (READ, UPDATE, ARCHIVE, WRITE_ROUTE_TEXT):
        reason = denial_of_existing(
            resolver, PERSON, operation, record(ORGANIZATION_A, PERSON), policy
        )
        assert reason is ProfileDenialReason.NOT_ALLOWED_IN_DEPLOYMENT


@pytest.mark.parametrize(
    "environ", (DEVELOPMENT_ENV, TEST_ENV) + ALIAS_ONLY_ENVIRONMENTS
)
def test_alias_is_never_activated(environ: dict) -> None:
    resolver = build_profile_resolver(environ)
    policy = grant(ORGANIZATION_A, (ALIAS, PERSON))
    assert denial_of_new(resolver, ALIAS, policy) is ProfileDenialReason.NOT_IMPLEMENTED
    reason = denial_of_existing(resolver, ALIAS, READ, record(ORGANIZATION_A, ALIAS), policy)
    assert reason is ProfileDenialReason.NOT_IMPLEMENTED


def test_alias_refusal_never_falls_back_to_person() -> None:
    resolver = build_profile_resolver(PRODUCTION_ENV)
    policy = grant(ORGANIZATION_A, (ALIAS, PERSON))
    assert denial_of_new(resolver, ALIAS, policy) is ProfileDenialReason.NOT_IMPLEMENTED
    reason = denial_of_existing(resolver, ALIAS, READ, record(ORGANIZATION_A, PERSON), policy)
    assert reason is ProfileDenialReason.NOT_IMPLEMENTED


UNKNOWN_PROFILES = (
    "person",
    "alias",
    "PERSON",
    "",
    None,
    1,
    CANARY,
    IndustryId.HOME_ASSISTANCE,
    IndustryId.CLEANING,
    IndustryId.OTHER,
    "cleaning",
    CustomerOperation.READ,
)


@pytest.mark.parametrize("requested", UNKNOWN_PROFILES)
def test_unknown_profiles_are_refused(requested: object) -> None:
    resolver = build_profile_resolver(DEVELOPMENT_ENV)
    policy = grant(ORGANIZATION_A, (ALIAS, PERSON))
    reason = denial_of_new(resolver, requested, policy)
    assert reason is ProfileDenialReason.UNKNOWN_PROFILE


def test_missing_grant_is_refused() -> None:
    resolver = build_profile_resolver(DEVELOPMENT_ENV)
    assert denial_of_new(resolver, PERSON, grant(ORGANIZATION_A, ())) is (
        ProfileDenialReason.NOT_ALLOWED_FOR_ORGANIZATION
    )
    assert denial_of_new(resolver, PERSON, grant(ORGANIZATION_A, (ALIAS,))) is (
        ProfileDenialReason.NOT_ALLOWED_FOR_ORGANIZATION
    )


def test_grant_of_another_organization_is_refused() -> None:
    resolver = build_profile_resolver(DEVELOPMENT_ENV)
    other_policy = grant(ORGANIZATION_B, (PERSON,))
    assert denial_of_new(resolver, PERSON, other_policy) is (
        ProfileDenialReason.ORGANIZATION_MISMATCH
    )
    reason = denial_of_existing(
        resolver, PERSON, READ, record(ORGANIZATION_B, PERSON), grant(ORGANIZATION_A, (PERSON,))
    )
    assert reason is ProfileDenialReason.ORGANIZATION_MISMATCH


@pytest.mark.parametrize("policy", (None, {"organization_id": ORGANIZATION_A}, "person"))
def test_invalid_grant_objects_are_refused(policy: object) -> None:
    resolver = build_profile_resolver(DEVELOPMENT_ENV)
    with pytest.raises(TypeError):
        resolver.resolve_new_customer(
            requested_profile=PERSON,
            organization_id=ORGANIZATION_A,
            organization_policy=policy,
        )


def test_availability_and_permission_are_separate() -> None:
    resolver = build_profile_resolver(DEVELOPMENT_ENV)
    # Available but not granted: refused.
    assert denial_of_new(resolver, PERSON, grant(ORGANIZATION_A, (ALIAS,))) is (
        ProfileDenialReason.NOT_ALLOWED_FOR_ORGANIZATION
    )
    # Granted and allowed by the deployment but not available: refused.
    assert denial_of_new(resolver, ALIAS, grant(ORGANIZATION_A, (ALIAS,))) is (
        ProfileDenialReason.NOT_IMPLEMENTED
    )


def test_invalid_operations_are_refused() -> None:
    resolver = build_profile_resolver(DEVELOPMENT_ENV)
    policy = grant(ORGANIZATION_A, (PERSON,))
    stored = record(ORGANIZATION_A, PERSON)
    for operation in (CREATE, "read", None, 1, PERSON):
        reason = denial_of_existing(resolver, PERSON, operation, stored, policy)
        assert reason is ProfileDenialReason.OPERATION_NOT_SUPPORTED


def test_record_profile_mismatch_is_refused() -> None:
    resolver = build_profile_resolver(DEVELOPMENT_ENV)
    policy = grant(ORGANIZATION_A, (ALIAS, PERSON))
    reason = denial_of_existing(resolver, PERSON, READ, record(ORGANIZATION_A, ALIAS), policy)
    assert reason is ProfileDenialReason.RECORD_PROFILE_MISMATCH


# No state between calls


def test_no_organization_state_leaks_between_calls() -> None:
    policy_a = grant(ORGANIZATION_A, (PERSON,))
    policy_b = grant(ORGANIZATION_B, ())
    shared = build_profile_resolver(DEVELOPMENT_ENV)

    first = shared.resolve_new_customer(
        requested_profile=PERSON, organization_id=ORGANIZATION_A, organization_policy=policy_a
    )
    with pytest.raises(ProfileDeniedError) as caught:
        shared.resolve_new_customer(
            requested_profile=PERSON,
            organization_id=ORGANIZATION_B,
            organization_policy=policy_b,
        )
    assert caught.value.reason is ProfileDenialReason.NOT_ALLOWED_FOR_ORGANIZATION
    second = shared.resolve_new_customer(
        requested_profile=PERSON, organization_id=ORGANIZATION_A, organization_policy=policy_a
    )
    assert first is second

    # A grant used for A is never reused for B, by a new or the same resolver.
    for resolver in (shared, build_profile_resolver(DEVELOPMENT_ENV)):
        with pytest.raises(ProfileDeniedError) as caught:
            resolver.resolve_new_customer(
                requested_profile=PERSON,
                organization_id=ORGANIZATION_B,
                organization_policy=policy_a,
            )
        assert caught.value.reason is ProfileDenialReason.ORGANIZATION_MISMATCH


LAMBDA_VARIABLES = (
    "AWS_LAMBDA_FUNCTION_NAME",
    "AWS_LAMBDA_RUNTIME_API",
    "LAMBDA_TASK_ROOT",
)


def set_process_environment(
    monkeypatch: pytest.MonkeyPatch, mode: str | None, policy: str | None
) -> None:
    for name in LAMBDA_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    if mode is None:
        monkeypatch.delenv("CARELOG_ENV", raising=False)
    else:
        monkeypatch.setenv("CARELOG_ENV", mode)
    if policy is None:
        monkeypatch.delenv("CARELOG_CUSTOMER_PROFILE_POLICY", raising=False)
    else:
        monkeypatch.setenv("CARELOG_CUSTOMER_PROFILE_POLICY", policy)


def test_the_process_environment_is_read_when_none_is_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_process_environment(monkeypatch, "development", "development")
    assert get_deployment_policy() is DEVELOPMENT_DEPLOYMENT_POLICY
    resolver = build_profile_resolver()
    policy = grant(ORGANIZATION_A, (PERSON,))
    definition = resolver.resolve_new_customer(
        requested_profile=PERSON, organization_id=ORGANIZATION_A, organization_policy=policy
    )
    assert definition.profile_type is PERSON
    assert build_profile_resolver(None) is not resolver


def test_a_process_environment_change_is_seen_by_the_next_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = grant(ORGANIZATION_A, (PERSON,))
    set_process_environment(monkeypatch, "development", "development")
    first = build_profile_resolver()
    first.resolve_new_customer(
        requested_profile=PERSON, organization_id=ORGANIZATION_A, organization_policy=policy
    )

    set_process_environment(monkeypatch, "production", "production-v1")
    second = build_profile_resolver()
    assert denial_of_new(second, PERSON, policy) is (
        ProfileDenialReason.NOT_ALLOWED_IN_DEPLOYMENT
    )

    set_process_environment(monkeypatch, "production", "development")
    with pytest.raises(ConfigurationError) as caught:
        build_profile_resolver()
    assert str(caught.value) == POLICY_NOT_ALLOWED_ERROR

    set_process_environment(monkeypatch, "production", None)
    with pytest.raises(ConfigurationError) as caught:
        build_profile_resolver()
    assert str(caught.value) == POLICY_REQUIRED_ERROR

    set_process_environment(monkeypatch, None, "development")
    with pytest.raises(ConfigurationError) as caught:
        build_profile_resolver()
    assert str(caught.value) == MODE_REQUIRED_ERROR


def test_a_policy_change_is_seen_by_the_next_build() -> None:
    policy = grant(ORGANIZATION_A, (PERSON,))
    development = build_profile_resolver(DEVELOPMENT_ENV)
    development.resolve_new_customer(
        requested_profile=PERSON, organization_id=ORGANIZATION_A, organization_policy=policy
    )
    narrowed = build_profile_resolver(DEVELOPMENT_WITH_PRODUCTION_POLICY)
    assert denial_of_new(narrowed, PERSON, policy) is (
        ProfileDenialReason.NOT_ALLOWED_IN_DEPLOYMENT
    )


def decide(task: tuple) -> str:
    environ, organization_id, profiles = task
    resolver = build_profile_resolver(environ)
    policy = grant(organization_id, profiles)
    try:
        definition = resolver.resolve_new_customer(
            requested_profile=PERSON,
            organization_id=organization_id,
            organization_policy=policy,
        )
    except ProfileDeniedError as error:
        return error.reason.value
    return definition.profile_type.value


def test_concurrent_calls_give_consistent_results() -> None:
    kinds = (
        (DEVELOPMENT_ENV, ORGANIZATION_A, (PERSON,)),
        (DEVELOPMENT_ENV, ORGANIZATION_B, ()),
        (PRODUCTION_ENV, ORGANIZATION_A, (PERSON, ALIAS)),
        (TEST_ENV, ORGANIZATION_B, (ALIAS,)),
    )
    expected = []
    for kind in kinds:
        expected.append(decide(kind))
    assert expected == [
        "person",
        "not_allowed_for_organization",
        "not_allowed_in_deployment",
        "not_allowed_for_organization",
    ]

    tasks = []
    for round_number in range(100):
        for kind in kinds:
            tasks.append(kind)

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(decide, tasks))

    position = 0
    for result in results:
        assert result == expected[position % len(kinds)]
        position = position + 1


def test_denials_carry_no_input() -> None:
    resolver = build_profile_resolver(DEVELOPMENT_ENV)
    with pytest.raises(ProfileDeniedError) as caught:
        resolver.resolve_new_customer(
            requested_profile=CANARY,
            organization_id=ORGANIZATION_A,
            organization_policy=grant(ORGANIZATION_A, (PERSON,)),
        )
    assert CANARY not in str(caught.value)
    assert CANARY not in repr(caught.value)
    assert CANARY not in repr(build_profile_registry().definitions)


# Import isolation and coding rules of the new modules


# The probe scripts set allowed_names and allowed_prefixes before this check.
# Every carelog module must be an allowed name or start with an allowed
# prefix and a dot; no forbidden third party library may be loaded.
PROBE_CHECK = """
import json
import sys

forbidden_roots = [
    "psycopg",
    "psycopg2",
    "psycopg_pool",
    "fastapi",
    "starlette",
    "pydantic",
    "uvicorn",
    "boto3",
    "botocore",
    "dotenv",
    "requests",
    "httpx",
    "urllib3",
]
loaded = []
for name in sorted(sys.modules):
    root = name.split(".")[0]
    if root in forbidden_roots:
        loaded.append(name)
        continue
    if root != "carelog":
        continue
    allowed = False
    if name in allowed_names:
        allowed = True
    for prefix in allowed_prefixes:
        if name.startswith(prefix + "."):
            allowed = True
    if not allowed:
        loaded.append(name)
print(json.dumps(loaded))
"""

# The profile modules load no carelog module outside carelog.profiles.
PROFILE_PROBE = (
    """
import carelog.profiles.alias.alias_rules
import carelog.profiles.business.business_adapter

allowed_names = ["carelog", "carelog.profiles"]
allowed_prefixes = ["carelog.profiles"]
"""
    + PROBE_CHECK
)

# The runtime may additionally load carelog.config and itself, nothing else
# of carelog.services.
RUNTIME_PROBE = (
    """
import carelog.config.profile_policy
import carelog.services.profile_runtime

allowed_names = [
    "carelog",
    "carelog.profiles",
    "carelog.config",
    "carelog.services",
    "carelog.services.profile_runtime",
]
allowed_prefixes = ["carelog.profiles", "carelog.config"]
"""
    + PROBE_CHECK
)


def run_probe(probe: str) -> list:
    completed = subprocess.run(
        [sys.executable, "-B", "-c", probe],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def test_profile_modules_load_no_carelog_code_outside_the_profiles() -> None:
    assert run_probe(PROFILE_PROBE) == []


def test_runtime_loads_only_config_and_profile_code() -> None:
    assert run_probe(RUNTIME_PROBE) == []


def imported_modules(tree: ast.AST) -> list:
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.append(alias.name)
        if isinstance(node, ast.ImportFrom):
            if node.module is not None:
                names.append(node.module)
    return names


PROFILE_SOURCE_FILES = (
    PROJECT_ROOT / "carelog" / "profiles" / "business" / "business_adapter.py",
    PROJECT_ROOT / "carelog" / "profiles" / "alias" / "alias_rules.py",
)
RUNTIME_SOURCE_FILES = (
    PROJECT_ROOT / "carelog" / "config" / "profile_policy.py",
    PROJECT_ROOT / "carelog" / "services" / "profile_runtime.py",
)


@pytest.mark.parametrize("path", PROFILE_SOURCE_FILES, ids=str)
def test_profile_modules_import_only_profile_code(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for name in imported_modules(tree):
        if name == "carelog" or name.startswith("carelog."):
            assert name.startswith("carelog.profiles."), (path.name, name)


@pytest.mark.parametrize("path", RUNTIME_SOURCE_FILES, ids=str)
def test_runtime_modules_import_only_config_and_profile_code(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for name in imported_modules(tree):
        if name == "carelog" or name.startswith("carelog."):
            allowed = False
            if name.startswith("carelog.profiles."):
                allowed = True
            if name.startswith("carelog.config."):
                allowed = True
            assert allowed, (path.name, name)


FORBIDDEN_NODES = (
    ast.Lambda,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
    ast.IfExp,
    ast.NamedExpr,
)


@pytest.mark.parametrize("path", NEW_SOURCE_FILES + NEW_TEST_FILES, ids=str)
def test_new_files_follow_the_python_rules(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        assert not isinstance(node, FORBIDDEN_NODES), (path.name, node.lineno)
    for name in imported_modules(tree):
        assert name != "re"
        assert not name.startswith("re.")
        assert name != "regex"
