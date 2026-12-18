"""Tests for the customer profile resolver (PROFILE-01).

They cover carelog.profiles.resolver with fake adapters and fake validation
rules, and check that importing carelog.profiles loads no other dependency.
The tests do not use the database, the network or environment variables.
Every refusal asserts its specific reason, so a test cannot pass because a
different control refused.
"""

import copy
import json
import pickle
import subprocess
import sys
from pathlib import Path

import pytest

from carelog.profiles.definitions import ALIAS_OPERATIONS
from carelog.profiles.definitions import PERSON_OPERATIONS
from carelog.profiles.definitions import ProfileDefinition
from carelog.profiles.errors import PROFILE_DENIED_ERROR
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
from carelog.profiles.registry import ProfileRegistry
from carelog.profiles.immutability import REINITIALIZATION_ERROR
from carelog.profiles.resolver import DEPLOYMENT_POLICY_TYPE_ERROR
from carelog.profiles.resolver import ORGANIZATION_ID_ERROR
from carelog.profiles.resolver import ORGANIZATION_POLICY_TYPE_ERROR
from carelog.profiles.resolver import RECORD_TYPE_ERROR
from carelog.profiles.resolver import REGISTRY_TYPE_ERROR
from carelog.profiles.resolver import ProfileResolver

PROJECT_ROOT = Path(__file__).resolve().parents[2]

ALIAS = ProfileType.ALIAS
PERSON = ProfileType.PERSON
CREATE = CustomerOperation.CREATE
READ = CustomerOperation.READ
UPDATE = CustomerOperation.UPDATE
ARCHIVE = CustomerOperation.ARCHIVE
WRITE_ROUTE_TEXT = CustomerOperation.WRITE_ROUTE_TEXT

ORGANIZATION_ID = 7
OTHER_ORGANIZATION_ID = 8
CLIENT_ID = 41

# The canary is a synthetic input value that is easy to search for.
CANARY = "resolvercanary-2b9d4f"


class FakeAdapter:
    """A stateless fake adapter of one profile type."""

    def __init__(self, profile_type: ProfileType) -> None:
        self._profile_type = profile_type

    @property
    def profile_type(self) -> ProfileType:
        return self._profile_type

    def resolve_display_name(self, stored_fields: object) -> str:
        return CANARY


class FakeRules:
    """Fake validation rules that accept only the field nickname."""

    def validate(self, operation: object, fields: object) -> object:
        accepted = {}
        for name in fields:
            if name != "nickname":
                raise ValueError("field not allowed")
            accepted[name] = fields[name]
        return accepted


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


def unimplemented_definition(
    profile_type: ProfileType, operations: frozenset
) -> ProfileDefinition:
    return ProfileDefinition(
        profile_type=profile_type,
        availability=ProfileAvailability.NOT_IMPLEMENTED,
        supported_operations=operations,
        adapter=None,
        validation_rules=None,
    )


ALIAS_DEFINITION = available_definition(ALIAS, ALIAS_OPERATIONS)
PERSON_DEFINITION = available_definition(PERSON, PERSON_OPERATIONS)
UNIMPLEMENTED_PERSON_DEFINITION = unimplemented_definition(PERSON, PERSON_OPERATIONS)


def make_resolver(
    deployment_policy: DeploymentProfilePolicy,
) -> ProfileResolver:
    registry = ProfileRegistry([ALIAS_DEFINITION, PERSON_DEFINITION])
    return ProfileResolver(registry=registry, deployment_policy=deployment_policy)


def make_resolver_with(
    definitions: list, deployment_policy: DeploymentProfilePolicy
) -> ProfileResolver:
    registry = ProfileRegistry(definitions)
    return ProfileResolver(registry=registry, deployment_policy=deployment_policy)


def grant(allowed_profiles: frozenset) -> OrganizationProfilePolicy:
    return OrganizationProfilePolicy(
        organization_id=ORGANIZATION_ID, allowed_profiles=allowed_profiles
    )


def full_grant() -> OrganizationProfilePolicy:
    return grant(frozenset({ALIAS, PERSON}))


def record_of(profile_type: ProfileType) -> CustomerProfileRecord:
    return CustomerProfileRecord(
        client_id=CLIENT_ID,
        organization_id=ORGANIZATION_ID,
        profile_type=profile_type,
    )


def denied_new(
    resolver: ProfileResolver,
    requested_profile: object,
    organization_policy: object,
) -> ProfileDenialReason:
    with pytest.raises(ProfileDeniedError) as caught:
        resolver.resolve_new_customer(
            requested_profile=requested_profile,
            organization_id=ORGANIZATION_ID,
            organization_policy=organization_policy,
        )
    assert str(caught.value) == PROFILE_DENIED_ERROR
    assert caught.value.args == (PROFILE_DENIED_ERROR,)
    return caught.value.reason


def denied_existing(
    resolver: ProfileResolver,
    requested_profile: object,
    operation: object,
    record: object,
    organization_policy: object,
) -> ProfileDenialReason:
    with pytest.raises(ProfileDeniedError) as caught:
        resolver.resolve_existing_customer(
            requested_profile=requested_profile,
            operation=operation,
            record=record,
            organization_id=ORGANIZATION_ID,
            organization_policy=organization_policy,
        )
    assert str(caught.value) == PROFILE_DENIED_ERROR
    assert caught.value.args == (PROFILE_DENIED_ERROR,)
    return caught.value.reason


# Construction and immutability


@pytest.mark.parametrize(
    "registry, deployment_policy",
    [
        (None, PRODUCTION_V1_DEPLOYMENT_POLICY),
        ([ALIAS_DEFINITION], PRODUCTION_V1_DEPLOYMENT_POLICY),
        ((ALIAS_DEFINITION,), PRODUCTION_V1_DEPLOYMENT_POLICY),
        ("registry", PRODUCTION_V1_DEPLOYMENT_POLICY),
        (ProfileRegistry([ALIAS_DEFINITION]), None),
        (ProfileRegistry([ALIAS_DEFINITION]), frozenset({ALIAS})),
        (
            ProfileRegistry([ALIAS_DEFINITION]),
            OrganizationProfilePolicy(
                organization_id=ORGANIZATION_ID, allowed_profiles=frozenset({ALIAS})
            ),
        ),
    ],
)
def test_resolver_refuses_wrong_argument_types(
    registry: object, deployment_policy: object
) -> None:
    with pytest.raises(TypeError) as caught:
        ProfileResolver(registry=registry, deployment_policy=deployment_policy)
    message = str(caught.value)
    assert message in [REGISTRY_TYPE_ERROR, DEPLOYMENT_POLICY_TYPE_ERROR]
    if type(registry) is ProfileRegistry:
        assert message == DEPLOYMENT_POLICY_TYPE_ERROR
    else:
        assert message == REGISTRY_TYPE_ERROR


def test_resolver_arguments_are_keyword_only() -> None:
    registry = ProfileRegistry([ALIAS_DEFINITION])
    with pytest.raises(TypeError):
        ProfileResolver(registry, PRODUCTION_V1_DEPLOYMENT_POLICY)
    resolver = make_resolver(PRODUCTION_V1_DEPLOYMENT_POLICY)
    with pytest.raises(TypeError):
        resolver.resolve_new_customer(ALIAS, ORGANIZATION_ID, grant(frozenset({ALIAS})))


def test_resolver_is_immutable() -> None:
    resolver = make_resolver(PRODUCTION_V1_DEPLOYMENT_POLICY)
    with pytest.raises(AttributeError):
        resolver._deployment_policy = DEVELOPMENT_DEPLOYMENT_POLICY
    with pytest.raises(AttributeError):
        resolver._registry = ProfileRegistry([PERSON_DEFINITION])
    with pytest.raises(AttributeError):
        resolver.extra_field = 1
    with pytest.raises(AttributeError):
        del resolver._deployment_policy
    with pytest.raises(AttributeError):
        resolver.__init__(
            registry=ProfileRegistry([ALIAS_DEFINITION, PERSON_DEFINITION]),
            deployment_policy=DEVELOPMENT_DEPLOYMENT_POLICY,
        )
    # The production ceiling still refuses the person profile.
    reason = denied_new(resolver, PERSON, full_grant())
    assert reason is ProfileDenialReason.NOT_ALLOWED_IN_DEPLOYMENT


def test_resolver_cannot_be_copied_or_pickled() -> None:
    resolver = make_resolver(PRODUCTION_V1_DEPLOYMENT_POLICY)
    with pytest.raises(TypeError):
        copy.copy(resolver)
    with pytest.raises(TypeError):
        copy.deepcopy(resolver)
    with pytest.raises(TypeError):
        pickle.dumps(resolver)


# Allowed requests


def test_alias_new_customer_is_allowed_when_all_conditions_hold() -> None:
    for deployment_policy in [
        PRODUCTION_V1_DEPLOYMENT_POLICY,
        DEVELOPMENT_DEPLOYMENT_POLICY,
    ]:
        resolver = make_resolver(deployment_policy)
        for organization_policy in [grant(frozenset({ALIAS})), full_grant()]:
            definition = resolver.resolve_new_customer(
                requested_profile=ALIAS,
                organization_id=ORGANIZATION_ID,
                organization_policy=organization_policy,
            )
            assert definition is ALIAS_DEFINITION


@pytest.mark.parametrize("operation", [READ, UPDATE, ARCHIVE])
def test_alias_existing_customer_is_allowed_when_all_conditions_hold(
    operation: CustomerOperation,
) -> None:
    resolver = make_resolver(PRODUCTION_V1_DEPLOYMENT_POLICY)
    definition = resolver.resolve_existing_customer(
        requested_profile=ALIAS,
        operation=operation,
        record=record_of(ALIAS),
        organization_id=ORGANIZATION_ID,
        organization_policy=grant(frozenset({ALIAS})),
    )
    assert definition is ALIAS_DEFINITION


def test_person_is_allowed_in_development_with_a_grant() -> None:
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    for organization_policy in [grant(frozenset({PERSON})), full_grant()]:
        definition = resolver.resolve_new_customer(
            requested_profile=PERSON,
            organization_id=ORGANIZATION_ID,
            organization_policy=organization_policy,
        )
        assert definition is PERSON_DEFINITION
        for operation in [READ, UPDATE, ARCHIVE, WRITE_ROUTE_TEXT]:
            definition = resolver.resolve_existing_customer(
                requested_profile=PERSON,
                operation=operation,
                record=record_of(PERSON),
                organization_id=ORGANIZATION_ID,
                organization_policy=organization_policy,
            )
            assert definition is PERSON_DEFINITION


# Deployment limits


def test_person_is_refused_in_production_v1_for_a_new_customer() -> None:
    resolver = make_resolver(PRODUCTION_V1_DEPLOYMENT_POLICY)
    for organization_policy in [grant(frozenset({PERSON})), full_grant()]:
        reason = denied_new(resolver, PERSON, organization_policy)
        assert reason is ProfileDenialReason.NOT_ALLOWED_IN_DEPLOYMENT


@pytest.mark.parametrize("operation", [READ, UPDATE, ARCHIVE, WRITE_ROUTE_TEXT])
def test_person_is_refused_in_production_v1_for_an_existing_record(
    operation: CustomerOperation,
) -> None:
    resolver = make_resolver(PRODUCTION_V1_DEPLOYMENT_POLICY)
    for organization_policy in [grant(frozenset({PERSON})), full_grant()]:
        reason = denied_existing(
            resolver, PERSON, operation, record_of(PERSON), organization_policy
        )
        assert reason is ProfileDenialReason.NOT_ALLOWED_IN_DEPLOYMENT


def test_an_empty_deployment_ceiling_refuses_every_profile() -> None:
    resolver = make_resolver(DeploymentProfilePolicy(allowed_profiles=frozenset()))
    for profile_type in ProfileType:
        reason = denied_new(resolver, profile_type, full_grant())
        assert reason is ProfileDenialReason.NOT_ALLOWED_IN_DEPLOYMENT
        reason = denied_existing(
            resolver, profile_type, READ, record_of(profile_type), full_grant()
        )
        assert reason is ProfileDenialReason.NOT_ALLOWED_IN_DEPLOYMENT


def test_deployment_ceiling_is_checked_before_the_organization_grant() -> None:
    resolver = make_resolver(PRODUCTION_V1_DEPLOYMENT_POLICY)
    reason = denied_new(resolver, PERSON, grant(frozenset()))
    assert reason is ProfileDenialReason.NOT_ALLOWED_IN_DEPLOYMENT


# Organization limits and missing grants


def test_organization_without_a_person_grant_is_refused_person() -> None:
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    organization_policy = grant(frozenset({ALIAS}))
    reason = denied_new(resolver, PERSON, organization_policy)
    assert reason is ProfileDenialReason.NOT_ALLOWED_FOR_ORGANIZATION
    reason = denied_existing(
        resolver, PERSON, READ, record_of(PERSON), organization_policy
    )
    assert reason is ProfileDenialReason.NOT_ALLOWED_FOR_ORGANIZATION


def test_organization_without_an_alias_grant_is_refused_alias() -> None:
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    organization_policy = grant(frozenset({PERSON}))
    reason = denied_new(resolver, ALIAS, organization_policy)
    assert reason is ProfileDenialReason.NOT_ALLOWED_FOR_ORGANIZATION


def test_missing_grant_refuses_every_profile() -> None:
    for deployment_policy in [
        PRODUCTION_V1_DEPLOYMENT_POLICY,
        DEVELOPMENT_DEPLOYMENT_POLICY,
    ]:
        resolver = make_resolver(deployment_policy)
        empty_grant = grant(frozenset())
        reason = denied_new(resolver, ALIAS, empty_grant)
        assert reason is ProfileDenialReason.NOT_ALLOWED_FOR_ORGANIZATION
        for operation in [READ, UPDATE, ARCHIVE]:
            reason = denied_existing(
                resolver, ALIAS, operation, record_of(ALIAS), empty_grant
            )
            assert reason is ProfileDenialReason.NOT_ALLOWED_FOR_ORGANIZATION


# Record and organization mismatches


def test_record_profile_mismatch_is_refused() -> None:
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    reason = denied_existing(resolver, ALIAS, READ, record_of(PERSON), full_grant())
    assert reason is ProfileDenialReason.RECORD_PROFILE_MISMATCH
    reason = denied_existing(resolver, PERSON, READ, record_of(ALIAS), full_grant())
    assert reason is ProfileDenialReason.RECORD_PROFILE_MISMATCH
    # Requesting alias for a person record must not open route text.
    reason = denied_existing(
        resolver, ALIAS, WRITE_ROUTE_TEXT, record_of(PERSON), full_grant()
    )
    assert reason is ProfileDenialReason.RECORD_PROFILE_MISMATCH


def test_record_of_a_person_cannot_be_read_as_alias_in_production() -> None:
    resolver = make_resolver(PRODUCTION_V1_DEPLOYMENT_POLICY)
    reason = denied_existing(resolver, ALIAS, READ, record_of(PERSON), full_grant())
    assert reason is ProfileDenialReason.RECORD_PROFILE_MISMATCH


def test_organization_policy_of_another_organization_is_refused() -> None:
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    other_policy = OrganizationProfilePolicy(
        organization_id=OTHER_ORGANIZATION_ID,
        allowed_profiles=frozenset({ALIAS, PERSON}),
    )
    reason = denied_new(resolver, ALIAS, other_policy)
    assert reason is ProfileDenialReason.ORGANIZATION_MISMATCH
    reason = denied_existing(resolver, ALIAS, READ, record_of(ALIAS), other_policy)
    assert reason is ProfileDenialReason.ORGANIZATION_MISMATCH


def test_record_of_another_organization_is_refused() -> None:
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    other_record = CustomerProfileRecord(
        client_id=CLIENT_ID,
        organization_id=OTHER_ORGANIZATION_ID,
        profile_type=ALIAS,
    )
    reason = denied_existing(resolver, ALIAS, READ, other_record, full_grant())
    assert reason is ProfileDenialReason.ORGANIZATION_MISMATCH


def test_organization_mismatch_is_checked_before_the_profile() -> None:
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    other_policy = OrganizationProfilePolicy(
        organization_id=OTHER_ORGANIZATION_ID, allowed_profiles=frozenset()
    )
    reason = denied_new(resolver, "alias", other_policy)
    assert reason is ProfileDenialReason.ORGANIZATION_MISMATCH
    other_record = CustomerProfileRecord(
        client_id=CLIENT_ID,
        organization_id=OTHER_ORGANIZATION_ID,
        profile_type=PERSON,
    )
    reason = denied_existing(resolver, "alias", "read", other_record, full_grant())
    assert reason is ProfileDenialReason.ORGANIZATION_MISMATCH


# Unsupported operations


def test_alias_can_never_write_route_text() -> None:
    for deployment_policy in [
        PRODUCTION_V1_DEPLOYMENT_POLICY,
        DEVELOPMENT_DEPLOYMENT_POLICY,
    ]:
        resolver = make_resolver(deployment_policy)
        reason = denied_existing(
            resolver, ALIAS, WRITE_ROUTE_TEXT, record_of(ALIAS), full_grant()
        )
        assert reason is ProfileDenialReason.OPERATION_NOT_SUPPORTED


def test_create_on_an_existing_customer_is_refused() -> None:
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    for profile_type in ProfileType:
        reason = denied_existing(
            resolver, profile_type, CREATE, record_of(profile_type), full_grant()
        )
        assert reason is ProfileDenialReason.OPERATION_NOT_SUPPORTED


def test_a_narrowed_definition_refuses_the_removed_operations() -> None:
    read_only_alias = available_definition(ALIAS, frozenset({READ}))
    resolver = make_resolver_with([read_only_alias], PRODUCTION_V1_DEPLOYMENT_POLICY)
    organization_policy = grant(frozenset({ALIAS}))
    reason = denied_new(resolver, ALIAS, organization_policy)
    assert reason is ProfileDenialReason.OPERATION_NOT_SUPPORTED
    for operation in [UPDATE, ARCHIVE]:
        reason = denied_existing(
            resolver, ALIAS, operation, record_of(ALIAS), organization_policy
        )
        assert reason is ProfileDenialReason.OPERATION_NOT_SUPPORTED
    definition = resolver.resolve_existing_customer(
        requested_profile=ALIAS,
        operation=READ,
        record=record_of(ALIAS),
        organization_id=ORGANIZATION_ID,
        organization_policy=organization_policy,
    )
    assert definition is read_only_alias


@pytest.mark.parametrize(
    "operation",
    ["read", "create", None, 1, ALIAS, CANARY, ProfileAvailability.AVAILABLE],
)
def test_an_operation_of_another_type_is_refused(operation: object) -> None:
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    reason = denied_existing(resolver, ALIAS, operation, record_of(ALIAS), full_grant())
    assert reason is ProfileDenialReason.OPERATION_NOT_SUPPORTED


# Unknown, unregistered and unimplemented profiles


def test_an_unimplemented_profile_is_refused() -> None:
    for deployment_policy in [
        DEVELOPMENT_DEPLOYMENT_POLICY,
        PRODUCTION_V1_DEPLOYMENT_POLICY,
    ]:
        resolver = make_resolver_with(
            [ALIAS_DEFINITION, UNIMPLEMENTED_PERSON_DEFINITION], deployment_policy
        )
        reason = denied_new(resolver, PERSON, full_grant())
        assert reason is ProfileDenialReason.NOT_IMPLEMENTED
        reason = denied_existing(
            resolver, PERSON, READ, record_of(PERSON), full_grant()
        )
        assert reason is ProfileDenialReason.NOT_IMPLEMENTED


def test_a_profile_that_is_not_registered_is_refused() -> None:
    resolver = make_resolver_with([ALIAS_DEFINITION], DEVELOPMENT_DEPLOYMENT_POLICY)
    reason = denied_new(resolver, PERSON, full_grant())
    assert reason is ProfileDenialReason.NOT_REGISTERED
    reason = denied_existing(resolver, PERSON, READ, record_of(PERSON), full_grant())
    assert reason is ProfileDenialReason.NOT_REGISTERED


@pytest.mark.parametrize(
    "requested_profile",
    [
        "alias",
        "person",
        "Alias",
        "",
        CANARY,
        None,
        1,
        b"alias",
        READ,
        ProfileAvailability.AVAILABLE,
    ],
)
def test_raw_strings_and_wrong_types_are_refused_as_unknown(
    requested_profile: object,
) -> None:
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    reason = denied_new(resolver, requested_profile, full_grant())
    assert reason is ProfileDenialReason.UNKNOWN_PROFILE
    reason = denied_existing(
        resolver, requested_profile, READ, record_of(ALIAS), full_grant()
    )
    assert reason is ProfileDenialReason.UNKNOWN_PROFILE


# Trusted arguments


@pytest.mark.parametrize("organization_id", [0, -1, True, False, "7", 7.0, None])
def test_an_invalid_organization_id_is_refused(organization_id: object) -> None:
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    with pytest.raises(ValueError) as caught:
        resolver.resolve_new_customer(
            requested_profile=ALIAS,
            organization_id=organization_id,
            organization_policy=full_grant(),
        )
    assert str(caught.value) == ORGANIZATION_ID_ERROR
    with pytest.raises(ValueError) as caught:
        resolver.resolve_existing_customer(
            requested_profile=ALIAS,
            operation=READ,
            record=record_of(ALIAS),
            organization_id=organization_id,
            organization_policy=full_grant(),
        )
    assert str(caught.value) == ORGANIZATION_ID_ERROR


@pytest.mark.parametrize(
    "organization_policy",
    [
        None,
        DEVELOPMENT_DEPLOYMENT_POLICY,
        frozenset({ALIAS, PERSON}),
        {"organization_id": ORGANIZATION_ID, "allowed_profiles": ["alias"]},
    ],
)
def test_an_organization_policy_of_another_type_is_refused(
    organization_policy: object,
) -> None:
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    with pytest.raises(TypeError) as caught:
        resolver.resolve_new_customer(
            requested_profile=ALIAS,
            organization_id=ORGANIZATION_ID,
            organization_policy=organization_policy,
        )
    assert str(caught.value) == ORGANIZATION_POLICY_TYPE_ERROR
    with pytest.raises(TypeError) as caught:
        resolver.resolve_existing_customer(
            requested_profile=ALIAS,
            operation=READ,
            record=record_of(ALIAS),
            organization_id=ORGANIZATION_ID,
            organization_policy=organization_policy,
        )
    assert str(caught.value) == ORGANIZATION_POLICY_TYPE_ERROR


@pytest.mark.parametrize(
    "record",
    [
        None,
        ALIAS,
        {"client_id": CLIENT_ID, "organization_id": ORGANIZATION_ID},
        (CLIENT_ID, ORGANIZATION_ID, ALIAS),
    ],
)
def test_a_record_of_another_type_is_refused(record: object) -> None:
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    with pytest.raises(TypeError) as caught:
        resolver.resolve_existing_customer(
            requested_profile=ALIAS,
            operation=READ,
            record=record,
            organization_id=ORGANIZATION_ID,
            organization_policy=full_grant(),
        )
    assert str(caught.value) == RECORD_TYPE_ERROR


# Order of the later checks


def test_organization_grant_is_checked_before_the_record_profile() -> None:
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    reason = denied_existing(
        resolver, PERSON, READ, record_of(ALIAS), grant(frozenset({ALIAS}))
    )
    assert reason is ProfileDenialReason.NOT_ALLOWED_FOR_ORGANIZATION


def test_record_profile_is_checked_before_the_operation() -> None:
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    reason = denied_existing(resolver, PERSON, CREATE, record_of(ALIAS), full_grant())
    assert reason is ProfileDenialReason.RECORD_PROFILE_MISMATCH


# Leaks and determinism


def test_refusals_do_not_leak_inputs_or_display_names() -> None:
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    with pytest.raises(ProfileDeniedError) as caught:
        resolver.resolve_new_customer(
            requested_profile=CANARY,
            organization_id=ORGANIZATION_ID,
            organization_policy=full_grant(),
        )
    assert CANARY not in str(caught.value)
    assert CANARY not in repr(caught.value)
    with pytest.raises(ProfileDeniedError) as caught:
        resolver.resolve_existing_customer(
            requested_profile=ALIAS,
            operation=CANARY,
            record=record_of(ALIAS),
            organization_id=ORGANIZATION_ID,
            organization_policy=full_grant(),
        )
    assert CANARY not in str(caught.value)
    assert CANARY not in repr(caught.value)
    with pytest.raises(ValueError) as value_error:
        resolver.resolve_new_customer(
            requested_profile=ALIAS,
            organization_id=CANARY,
            organization_policy=full_grant(),
        )
    assert CANARY not in str(value_error.value)
    with pytest.raises(TypeError) as type_error:
        resolver.resolve_new_customer(
            requested_profile=ALIAS,
            organization_id=ORGANIZATION_ID,
            organization_policy=CANARY,
        )
    assert CANARY not in str(type_error.value)
    with pytest.raises(TypeError) as type_error:
        resolver.resolve_existing_customer(
            requested_profile=ALIAS,
            operation=READ,
            record=CANARY,
            organization_id=ORGANIZATION_ID,
            organization_policy=full_grant(),
        )
    assert CANARY not in str(type_error.value)


def test_resolver_repr_does_not_contain_the_display_name() -> None:
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    assert CANARY not in repr(resolver)
    definition = resolver.resolve_new_customer(
        requested_profile=ALIAS,
        organization_id=ORGANIZATION_ID,
        organization_policy=full_grant(),
    )
    assert CANARY not in repr(definition)


def test_resolution_is_deterministic() -> None:
    resolver = make_resolver(PRODUCTION_V1_DEPLOYMENT_POLICY)
    organization_policy = grant(frozenset({ALIAS, PERSON}))
    for attempt in range(5):
        definition = resolver.resolve_new_customer(
            requested_profile=ALIAS,
            organization_id=ORGANIZATION_ID,
            organization_policy=organization_policy,
        )
        assert definition is ALIAS_DEFINITION
        definition = resolver.resolve_existing_customer(
            requested_profile=ALIAS,
            operation=UPDATE,
            record=record_of(ALIAS),
            organization_id=ORGANIZATION_ID,
            organization_policy=organization_policy,
        )
        assert definition is ALIAS_DEFINITION
        reason = denied_new(resolver, PERSON, organization_policy)
        assert reason is ProfileDenialReason.NOT_ALLOWED_IN_DEPLOYMENT
        reason = denied_existing(
            resolver, ALIAS, WRITE_ROUTE_TEXT, record_of(ALIAS), organization_policy
        )
        assert reason is ProfileDenialReason.OPERATION_NOT_SUPPORTED
    # Refusals and successes in any order leave the resolver unchanged.
    other_resolver = make_resolver(PRODUCTION_V1_DEPLOYMENT_POLICY)
    reason = denied_new(other_resolver, PERSON, organization_policy)
    assert reason is ProfileDenialReason.NOT_ALLOWED_IN_DEPLOYMENT


def test_policies_and_definitions_are_not_changed_by_resolution() -> None:
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    organization_policy = grant(frozenset({ALIAS}))
    denied_new(resolver, PERSON, organization_policy)
    resolver.resolve_new_customer(
        requested_profile=ALIAS,
        organization_id=ORGANIZATION_ID,
        organization_policy=organization_policy,
    )
    assert organization_policy.allowed_profiles == frozenset({ALIAS})
    assert PRODUCTION_V1_DEPLOYMENT_POLICY.allowed_profiles == frozenset({ALIAS})
    assert ALIAS_DEFINITION.supported_operations == ALIAS_OPERATIONS
    assert PERSON_DEFINITION.supported_operations == PERSON_OPERATIONS


# Import isolation

PROBE = """
import json
import sys

import carelog.profiles
import carelog.profiles.alias.alias_rules
import carelog.profiles.contracts
import carelog.profiles.definitions
import carelog.profiles.errors
import carelog.profiles.immutability
import carelog.profiles.models
import carelog.profiles.business.business_adapter
import carelog.profiles.policies
import carelog.profiles.profile_types
import carelog.profiles.registry
import carelog.profiles.resolver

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
    if root == "carelog":
        if name != "carelog" and name != "carelog.profiles":
            if not name.startswith("carelog.profiles."):
                loaded.append(name)
print(json.dumps(loaded))
"""


def test_importing_the_profile_engine_loads_no_other_dependency() -> None:
    completed = subprocess.run(
        [sys.executable, "-B", "-c", PROBE],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == []


# Regression tests of the review fixes


def test_reinitialized_production_policy_still_refuses_person() -> None:
    with pytest.raises(AttributeError) as caught:
        PRODUCTION_V1_DEPLOYMENT_POLICY.__init__(
            allowed_profiles=frozenset({ALIAS, PERSON})
        )
    assert str(caught.value) == REINITIALIZATION_ERROR
    organization_policy = full_grant()
    with pytest.raises(AttributeError):
        organization_policy.__init__(
            organization_id=OTHER_ORGANIZATION_ID, allowed_profiles=frozenset()
        )
    with pytest.raises(AttributeError):
        ALIAS_DEFINITION.__init__(
            profile_type=ALIAS,
            availability=ProfileAvailability.AVAILABLE,
            supported_operations=frozenset({READ}),
            adapter=FakeAdapter(ALIAS),
            validation_rules=FakeRules(),
        )
    resolver = make_resolver(PRODUCTION_V1_DEPLOYMENT_POLICY)
    reason = denied_new(resolver, PERSON, organization_policy)
    assert reason is ProfileDenialReason.NOT_ALLOWED_IN_DEPLOYMENT
    reason = denied_existing(
        resolver, PERSON, READ, record_of(PERSON), organization_policy
    )
    assert reason is ProfileDenialReason.NOT_ALLOWED_IN_DEPLOYMENT
    definition = resolver.resolve_new_customer(
        requested_profile=ALIAS,
        organization_id=ORGANIZATION_ID,
        organization_policy=organization_policy,
    )
    assert definition is ALIAS_DEFINITION
    assert definition.supported_operations == ALIAS_OPERATIONS


def test_reinitialized_record_keeps_its_organization_and_profile() -> None:
    record = record_of(ALIAS)
    with pytest.raises(AttributeError) as caught:
        record.__init__(
            client_id=CLIENT_ID,
            organization_id=OTHER_ORGANIZATION_ID,
            profile_type=PERSON,
        )
    assert str(caught.value) == REINITIALIZATION_ERROR
    resolver = make_resolver(DEVELOPMENT_DEPLOYMENT_POLICY)
    reason = denied_existing(resolver, PERSON, READ, record, full_grant())
    assert reason is ProfileDenialReason.RECORD_PROFILE_MISMATCH


# Operations that name no single record


def test_collection_operation_is_refused_by_the_production_policy() -> None:
    resolver = ProfileResolver(
        registry=ProfileRegistry((PERSON_DEFINITION,)),
        deployment_policy=PRODUCTION_V1_DEPLOYMENT_POLICY,
    )
    with pytest.raises(ProfileDeniedError) as caught:
        resolver.resolve_profile_operation(
            requested_profile=PERSON,
            operation=CustomerOperation.READ,
            organization_id=ORGANIZATION_ID,
            organization_policy=full_grant(),
        )
    assert caught.value.reason is ProfileDenialReason.NOT_ALLOWED_IN_DEPLOYMENT


@pytest.mark.parametrize(
    "operation", [CustomerOperation.CREATE, "read", None, ProfileType.PERSON]
)
def test_collection_operation_refuses_create_and_unknown_operations(
    operation: object,
) -> None:
    resolver = ProfileResolver(
        registry=ProfileRegistry((PERSON_DEFINITION,)),
        deployment_policy=DEVELOPMENT_DEPLOYMENT_POLICY,
    )
    with pytest.raises(ProfileDeniedError) as caught:
        resolver.resolve_profile_operation(
            requested_profile=PERSON,
            operation=operation,
            organization_id=ORGANIZATION_ID,
            organization_policy=full_grant(),
        )
    assert caught.value.reason is ProfileDenialReason.OPERATION_NOT_SUPPORTED


def test_collection_operation_refuses_another_organizations_grant() -> None:
    resolver = ProfileResolver(
        registry=ProfileRegistry((PERSON_DEFINITION,)),
        deployment_policy=DEVELOPMENT_DEPLOYMENT_POLICY,
    )
    with pytest.raises(ProfileDeniedError) as caught:
        resolver.resolve_profile_operation(
            requested_profile=PERSON,
            operation=CustomerOperation.READ,
            organization_id=OTHER_ORGANIZATION_ID,
            organization_policy=full_grant(),
        )
    assert caught.value.reason is ProfileDenialReason.ORGANIZATION_MISMATCH
