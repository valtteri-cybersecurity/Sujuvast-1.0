"""Tests for the customer profile engine building blocks (PROFILE-01).

They cover carelog.profiles errors, profile types, models, definitions, the
registry and the policies. The adapters and validation rules are fakes. The
tests do not use the database, the network or environment variables.
"""

import copy
import dataclasses
import pickle
from types import MappingProxyType

import pytest

from carelog.profiles.definitions import ALIAS_OPERATIONS
from carelog.profiles.definitions import MAXIMUM_OPERATIONS
from carelog.profiles.definitions import PERSON_OPERATIONS
from carelog.profiles.definitions import ProfileDefinition
from carelog.profiles.errors import PROFILE_DENIED_ERROR
from carelog.profiles.errors import ProfileDenialReason
from carelog.profiles.errors import ProfileDeniedError
from carelog.profiles.immutability import REINITIALIZATION_ERROR
from carelog.profiles.models import CustomerCore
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

ALIAS = ProfileType.ALIAS
PERSON = ProfileType.PERSON
AVAILABLE = ProfileAvailability.AVAILABLE
NOT_IMPLEMENTED = ProfileAvailability.NOT_IMPLEMENTED

# The canary is a synthetic input value that is easy to search for.
CANARY = "profilecanary-8c3e1a"


class FakeAdapter:
    """A stateless fake adapter of one profile type."""

    def __init__(self, profile_type: object) -> None:
        self._profile_type = profile_type

    @property
    def profile_type(self) -> object:
        return self._profile_type

    def resolve_display_name(self, stored_fields: object) -> str:
        return "Fake customer"


class FakeAdapterWithoutResolver:
    """A fake adapter whose resolve_display_name is not callable."""

    resolve_display_name = "not callable"

    def __init__(self, profile_type: object) -> None:
        self.profile_type = profile_type


class FakeRules:
    """Fake validation rules that accept only the field nickname."""

    def validate(self, operation: object, fields: object) -> object:
        accepted = {}
        for name in fields:
            if name != "nickname":
                raise ValueError("field not allowed")
            accepted[name] = fields[name]
        return MappingProxyType(accepted)


class FakeRulesWithoutValidate:
    """Fake validation rules whose validate is not callable."""

    validate = None


def available_definition(
    profile_type: ProfileType, operations: frozenset
) -> ProfileDefinition:
    return ProfileDefinition(
        profile_type=profile_type,
        availability=AVAILABLE,
        supported_operations=operations,
        adapter=FakeAdapter(profile_type),
        validation_rules=FakeRules(),
    )


def unimplemented_definition(
    profile_type: ProfileType, operations: frozenset
) -> ProfileDefinition:
    return ProfileDefinition(
        profile_type=profile_type,
        availability=NOT_IMPLEMENTED,
        supported_operations=operations,
        adapter=None,
        validation_rules=None,
    )


def alias_definition() -> ProfileDefinition:
    return available_definition(ALIAS, ALIAS_OPERATIONS)


def person_definition() -> ProfileDefinition:
    return available_definition(PERSON, PERSON_OPERATIONS)


# Errors


def test_denied_error_has_the_fixed_message_for_every_reason() -> None:
    for reason in ProfileDenialReason:
        error = ProfileDeniedError(reason)
        assert str(error) == PROFILE_DENIED_ERROR
        assert error.args == (PROFILE_DENIED_ERROR,)
        assert error.reason is reason


def test_denial_reason_values_are_lower_snake_case_strings() -> None:
    expected_names = [
        "UNKNOWN_PROFILE",
        "NOT_REGISTERED",
        "NOT_IMPLEMENTED",
        "NOT_ALLOWED_IN_DEPLOYMENT",
        "NOT_ALLOWED_FOR_ORGANIZATION",
        "ORGANIZATION_MISMATCH",
        "RECORD_PROFILE_MISMATCH",
        "OPERATION_NOT_SUPPORTED",
    ]
    names = []
    for reason in ProfileDenialReason:
        names.append(reason.name)
        assert type(reason.value) is str
        assert reason.value == reason.name.lower()
    assert sorted(names) == sorted(expected_names)


@pytest.mark.parametrize(
    "reason", ["unknown_profile", None, 1, ProfileType.ALIAS, CANARY]
)
def test_denied_error_refuses_a_reason_of_another_type(reason: object) -> None:
    with pytest.raises(TypeError) as caught:
        ProfileDeniedError(reason)
    assert CANARY not in str(caught.value)


def test_denied_error_reason_is_read_only() -> None:
    error = ProfileDeniedError(ProfileDenialReason.UNKNOWN_PROFILE)
    with pytest.raises(AttributeError):
        error.reason = ProfileDenialReason.NOT_REGISTERED
    assert error.reason is ProfileDenialReason.UNKNOWN_PROFILE


# Profile types


def test_profile_types_are_plain_enums_without_company() -> None:
    values = []
    for member in ProfileType:
        values.append(member.value)
        assert not isinstance(member, str)
    assert sorted(values) == ["alias", "person"]
    assert ALIAS.value == "alias"
    assert PERSON.value == "person"
    assert ALIAS != "alias"
    assert PERSON != "person"
    assert not hasattr(ProfileType, "COMPANY")


def test_customer_operations_and_availability_values() -> None:
    operation_values = []
    for operation in CustomerOperation:
        operation_values.append(operation.value)
        assert not isinstance(operation, str)
    assert sorted(operation_values) == [
        "archive",
        "create",
        "read",
        "update",
        "write_route_text",
    ]
    assert CustomerOperation.READ != "read"
    availability_names = []
    for availability in ProfileAvailability:
        availability_names.append(availability.name)
        assert not isinstance(availability, str)
    assert sorted(availability_names) == ["AVAILABLE", "NOT_IMPLEMENTED"]


def test_parse_profile_type_accepts_exact_values() -> None:
    assert parse_profile_type("alias") is ALIAS
    assert parse_profile_type("person") is PERSON


class StrSubclass(str):
    """A str subclass must not pass as text."""


@pytest.mark.parametrize(
    "value",
    [
        "Alias",
        "ALIAS",
        " alias",
        "alias ",
        "alias\n",
        "",
        "company",
        "PERSON",
        CANARY,
        StrSubclass("alias"),
        b"alias",
        None,
        1,
        ["alias"],
        ProfileType.ALIAS,
        ProfileAvailability.AVAILABLE,
    ],
)
def test_parse_profile_type_refuses_everything_else(value: object) -> None:
    with pytest.raises(ProfileDeniedError) as caught:
        parse_profile_type(value)
    assert caught.value.reason is ProfileDenialReason.UNKNOWN_PROFILE
    assert str(caught.value) == PROFILE_DENIED_ERROR
    assert CANARY not in repr(caught.value)


# Models


def test_customer_profile_record_accepts_valid_values() -> None:
    record = CustomerProfileRecord(client_id=1, organization_id=2, profile_type=ALIAS)
    assert record.client_id == 1
    assert record.organization_id == 2
    assert record.profile_type is ALIAS


def test_customer_core_accepts_valid_values_and_has_only_core_fields() -> None:
    core = CustomerCore(
        client_id=3,
        organization_id=4,
        profile_type=PERSON,
        display_name="Customer",
        is_archived=False,
    )
    assert core.display_name == "Customer"
    assert core.is_archived is False
    names = []
    for item in dataclasses.fields(CustomerCore):
        names.append(item.name)
    assert names == [
        "client_id",
        "organization_id",
        "profile_type",
        "display_name",
        "is_archived",
    ]


@pytest.mark.parametrize(
    "client_id, organization_id, profile_type",
    [
        (0, 1, ALIAS),
        (-1, 1, ALIAS),
        (True, 1, ALIAS),
        ("1", 1, ALIAS),
        (1.0, 1, ALIAS),
        (None, 1, ALIAS),
        (1, 0, ALIAS),
        (1, -5, ALIAS),
        (1, True, ALIAS),
        (1, "1", ALIAS),
        (1, None, ALIAS),
        (1, 1, "alias"),
        (1, 1, None),
        (1, 1, CustomerOperation.READ),
    ],
)
def test_models_refuse_invalid_ids_and_profile_types(
    client_id: object, organization_id: object, profile_type: object
) -> None:
    with pytest.raises(ValueError):
        CustomerProfileRecord(
            client_id=client_id,
            organization_id=organization_id,
            profile_type=profile_type,
        )
    with pytest.raises(ValueError):
        CustomerCore(
            client_id=client_id,
            organization_id=organization_id,
            profile_type=profile_type,
            display_name="Customer",
            is_archived=False,
        )


@pytest.mark.parametrize(
    "display_name",
    ["", "   ", "\t\n", CANARY + "\x00", b"Customer", None, 1],
)
def test_customer_core_refuses_invalid_display_names(display_name: object) -> None:
    with pytest.raises(ValueError) as caught:
        CustomerCore(
            client_id=1,
            organization_id=1,
            profile_type=ALIAS,
            display_name=display_name,
            is_archived=False,
        )
    assert CANARY not in str(caught.value)


@pytest.mark.parametrize("is_archived", [0, 1, None, "false", "True"])
def test_customer_core_refuses_a_non_bool_archive_flag(is_archived: object) -> None:
    with pytest.raises(ValueError):
        CustomerCore(
            client_id=1,
            organization_id=1,
            profile_type=ALIAS,
            display_name="Customer",
            is_archived=is_archived,
        )


def test_customer_core_repr_hides_the_display_name() -> None:
    core = CustomerCore(
        client_id=1,
        organization_id=1,
        profile_type=ALIAS,
        display_name=CANARY,
        is_archived=True,
    )
    assert CANARY not in repr(core)
    assert CANARY not in str(core)


def test_models_are_frozen_and_keyword_only() -> None:
    record = CustomerProfileRecord(client_id=1, organization_id=1, profile_type=ALIAS)
    with pytest.raises(AttributeError):
        record.profile_type = PERSON
    with pytest.raises(AttributeError):
        record.organization_id = 2
    core = CustomerCore(
        client_id=1,
        organization_id=1,
        profile_type=ALIAS,
        display_name="Customer",
        is_archived=False,
    )
    with pytest.raises(AttributeError):
        core.display_name = "Other"
    with pytest.raises(AttributeError):
        core.extra_field = 1
    with pytest.raises(TypeError):
        CustomerProfileRecord(1, 1, ALIAS)
    assert record.profile_type is ALIAS
    assert core.display_name == "Customer"


# Definitions


def test_operation_constants_match_the_contract() -> None:
    assert type(ALIAS_OPERATIONS) is frozenset
    assert type(PERSON_OPERATIONS) is frozenset
    assert ALIAS_OPERATIONS == frozenset(
        {
            CustomerOperation.CREATE,
            CustomerOperation.READ,
            CustomerOperation.UPDATE,
            CustomerOperation.ARCHIVE,
        }
    )
    assert PERSON_OPERATIONS == ALIAS_OPERATIONS | {CustomerOperation.WRITE_ROUTE_TEXT}
    assert CustomerOperation.WRITE_ROUTE_TEXT not in ALIAS_OPERATIONS
    assert MAXIMUM_OPERATIONS[ALIAS] == ALIAS_OPERATIONS
    assert MAXIMUM_OPERATIONS[PERSON] == PERSON_OPERATIONS
    assert len(MAXIMUM_OPERATIONS) == 2


def test_maximum_operations_cannot_be_changed() -> None:
    with pytest.raises(TypeError):
        MAXIMUM_OPERATIONS[ALIAS] = PERSON_OPERATIONS
    with pytest.raises(TypeError):
        del MAXIMUM_OPERATIONS[PERSON]
    assert MAXIMUM_OPERATIONS[ALIAS] == ALIAS_OPERATIONS


def test_valid_definitions_are_accepted() -> None:
    alias = alias_definition()
    assert alias.profile_type is ALIAS
    assert alias.availability is AVAILABLE
    assert alias.supported_operations == ALIAS_OPERATIONS
    person = person_definition()
    assert CustomerOperation.WRITE_ROUTE_TEXT in person.supported_operations
    narrowed = available_definition(ALIAS, frozenset({CustomerOperation.READ}))
    assert narrowed.supported_operations == frozenset({CustomerOperation.READ})
    unimplemented = unimplemented_definition(PERSON, PERSON_OPERATIONS)
    assert unimplemented.adapter is None
    assert unimplemented.validation_rules is None


def test_fake_validation_rules_reject_unknown_fields() -> None:
    rules = alias_definition().validation_rules
    accepted = rules.validate(CustomerOperation.CREATE, {"nickname": "Bee"})
    assert dict(accepted) == {"nickname": "Bee"}
    with pytest.raises(ValueError):
        rules.validate(CustomerOperation.CREATE, {"nickname": "Bee", "ssn": "x"})


@pytest.mark.parametrize(
    "profile_type, availability",
    [
        ("alias", AVAILABLE),
        (None, AVAILABLE),
        (CustomerOperation.READ, AVAILABLE),
        (ALIAS, "available"),
        (ALIAS, None),
        (ALIAS, ProfileType.ALIAS),
    ],
)
def test_definition_refuses_wrong_profile_or_availability_types(
    profile_type: object, availability: object
) -> None:
    with pytest.raises(TypeError):
        ProfileDefinition(
            profile_type=profile_type,
            availability=availability,
            supported_operations=ALIAS_OPERATIONS,
            adapter=FakeAdapter(ALIAS),
            validation_rules=FakeRules(),
        )


@pytest.mark.parametrize(
    "operations",
    [
        {CustomerOperation.READ},
        [CustomerOperation.READ],
        (CustomerOperation.READ,),
        frozenset({"read"}),
        frozenset({CustomerOperation.READ, "update"}),
        frozenset({ProfileType.ALIAS}),
        None,
    ],
)
def test_definition_refuses_wrong_operation_types(operations: object) -> None:
    with pytest.raises(TypeError):
        available_definition(ALIAS, operations)


def test_definition_can_never_widen_alias_to_route_text() -> None:
    with pytest.raises(ValueError):
        available_definition(ALIAS, PERSON_OPERATIONS)
    with pytest.raises(ValueError):
        available_definition(
            ALIAS, frozenset({CustomerOperation.WRITE_ROUTE_TEXT})
        )
    with pytest.raises(ValueError):
        unimplemented_definition(ALIAS, PERSON_OPERATIONS)


@pytest.mark.parametrize(
    "adapter",
    [
        None,
        FakeAdapter(PERSON),
        FakeAdapter("alias"),
        FakeAdapter(None),
        FakeAdapterWithoutResolver(ALIAS),
        object(),
    ],
)
def test_available_definition_refuses_an_invalid_adapter(adapter: object) -> None:
    with pytest.raises(ValueError):
        ProfileDefinition(
            profile_type=ALIAS,
            availability=AVAILABLE,
            supported_operations=ALIAS_OPERATIONS,
            adapter=adapter,
            validation_rules=FakeRules(),
        )


@pytest.mark.parametrize(
    "validation_rules", [None, FakeRulesWithoutValidate(), object()]
)
def test_available_definition_refuses_invalid_validation_rules(
    validation_rules: object,
) -> None:
    with pytest.raises(ValueError):
        ProfileDefinition(
            profile_type=ALIAS,
            availability=AVAILABLE,
            supported_operations=ALIAS_OPERATIONS,
            adapter=FakeAdapter(ALIAS),
            validation_rules=validation_rules,
        )


def test_unimplemented_definition_refuses_an_adapter_or_rules() -> None:
    with pytest.raises(ValueError):
        ProfileDefinition(
            profile_type=PERSON,
            availability=NOT_IMPLEMENTED,
            supported_operations=PERSON_OPERATIONS,
            adapter=FakeAdapter(PERSON),
            validation_rules=None,
        )
    with pytest.raises(ValueError):
        ProfileDefinition(
            profile_type=PERSON,
            availability=NOT_IMPLEMENTED,
            supported_operations=PERSON_OPERATIONS,
            adapter=None,
            validation_rules=FakeRules(),
        )


def test_definition_requires_all_fields_as_keywords() -> None:
    with pytest.raises(TypeError):
        ProfileDefinition(
            profile_type=ALIAS,
            availability=AVAILABLE,
            supported_operations=ALIAS_OPERATIONS,
            adapter=FakeAdapter(ALIAS),
        )
    with pytest.raises(TypeError):
        ProfileDefinition(
            profile_type=ALIAS,
            availability=NOT_IMPLEMENTED,
            supported_operations=ALIAS_OPERATIONS,
        )
    with pytest.raises(TypeError):
        ProfileDefinition(
            ALIAS, AVAILABLE, ALIAS_OPERATIONS, FakeAdapter(ALIAS), FakeRules()
        )


def test_definition_is_immutable() -> None:
    definition = alias_definition()
    with pytest.raises(AttributeError):
        definition.supported_operations = PERSON_OPERATIONS
    with pytest.raises(AttributeError):
        definition.profile_type = PERSON
    with pytest.raises(AttributeError):
        definition.availability = NOT_IMPLEMENTED
    with pytest.raises(AttributeError):
        definition.extra_field = 1
    assert definition.supported_operations == ALIAS_OPERATIONS
    assert definition.profile_type is ALIAS


# Registry


def test_registry_keeps_the_given_order_and_returns_the_exact_definition() -> None:
    alias = alias_definition()
    person = person_definition()
    registry = ProfileRegistry([person, alias])
    assert type(registry.definitions) is tuple
    assert len(registry.definitions) == 2
    assert registry.definitions[0] is person
    assert registry.definitions[1] is alias
    assert registry.get_definition(ALIAS) is alias
    assert registry.get_definition(PERSON) is person


def test_registry_accepts_a_tuple() -> None:
    alias = alias_definition()
    registry = ProfileRegistry((alias,))
    assert registry.definitions == (alias,)


def test_registry_copies_the_given_list() -> None:
    alias = alias_definition()
    given = [alias]
    registry = ProfileRegistry(given)
    given.append(person_definition())
    given[0] = None
    assert registry.definitions == (alias,)
    with pytest.raises(ProfileDeniedError) as caught:
        registry.get_definition(PERSON)
    assert caught.value.reason is ProfileDenialReason.NOT_REGISTERED


@pytest.mark.parametrize(
    "definitions",
    [None, "alias", {"alias": 1}, frozenset(), set(), 1],
)
def test_registry_refuses_other_container_types(definitions: object) -> None:
    with pytest.raises(TypeError):
        ProfileRegistry(definitions)


def test_registry_refuses_other_iterables_of_definitions() -> None:
    with pytest.raises(TypeError):
        ProfileRegistry(iter([alias_definition()]))
    with pytest.raises(TypeError):
        ProfileRegistry({alias_definition()})


def test_registry_refuses_an_empty_input() -> None:
    with pytest.raises(ValueError):
        ProfileRegistry([])
    with pytest.raises(ValueError):
        ProfileRegistry(())


@pytest.mark.parametrize("item", [None, "alias", ALIAS, CANARY, 1])
def test_registry_refuses_an_item_that_is_not_a_definition(item: object) -> None:
    with pytest.raises(TypeError) as caught:
        ProfileRegistry([alias_definition(), item])
    assert CANARY not in str(caught.value)


def test_registry_refuses_duplicate_profile_types() -> None:
    with pytest.raises(ValueError):
        ProfileRegistry([alias_definition(), alias_definition()])
    narrowed = available_definition(ALIAS, frozenset({CustomerOperation.READ}))
    with pytest.raises(ValueError):
        ProfileRegistry([alias_definition(), person_definition(), narrowed])
    unimplemented = unimplemented_definition(PERSON, PERSON_OPERATIONS)
    with pytest.raises(ValueError):
        ProfileRegistry((person_definition(), unimplemented))


@pytest.mark.parametrize(
    "profile_type",
    [
        "alias",
        "person",
        CANARY,
        None,
        1,
        ProfileAvailability.AVAILABLE,
        CustomerOperation.READ,
    ],
)
def test_registry_refuses_an_unknown_profile(profile_type: object) -> None:
    registry = ProfileRegistry([alias_definition(), person_definition()])
    with pytest.raises(ProfileDeniedError) as caught:
        registry.get_definition(profile_type)
    assert caught.value.reason is ProfileDenialReason.UNKNOWN_PROFILE
    assert str(caught.value) == PROFILE_DENIED_ERROR


def test_registry_refuses_a_profile_that_is_not_registered() -> None:
    registry = ProfileRegistry([alias_definition()])
    with pytest.raises(ProfileDeniedError) as caught:
        registry.get_definition(PERSON)
    assert caught.value.reason is ProfileDenialReason.NOT_REGISTERED


def test_registry_is_immutable() -> None:
    alias = alias_definition()
    registry = ProfileRegistry([alias])
    with pytest.raises(AttributeError):
        registry._definitions = (person_definition(),)
    with pytest.raises(AttributeError):
        registry.definitions = (person_definition(),)
    with pytest.raises(AttributeError):
        registry.extra_field = 1
    with pytest.raises(AttributeError):
        del registry._definitions
    with pytest.raises(AttributeError):
        registry.__init__([person_definition()])
    assert registry.definitions == (alias,)
    assert registry.get_definition(ALIAS) is alias


def test_registry_cannot_be_copied_or_pickled() -> None:
    registry = ProfileRegistry([alias_definition()])
    with pytest.raises(TypeError):
        copy.copy(registry)
    with pytest.raises(TypeError):
        copy.deepcopy(registry)
    with pytest.raises(TypeError):
        pickle.dumps(registry)


# Policies


def test_deployment_policies_of_the_contract() -> None:
    assert PRODUCTION_V1_DEPLOYMENT_POLICY.allowed_profiles == frozenset({ALIAS})
    assert PRODUCTION_V1_DEPLOYMENT_POLICY.allows(ALIAS) is True
    assert PRODUCTION_V1_DEPLOYMENT_POLICY.allows(PERSON) is False
    assert DEVELOPMENT_DEPLOYMENT_POLICY.allowed_profiles == frozenset(
        {ALIAS, PERSON}
    )
    assert DEVELOPMENT_DEPLOYMENT_POLICY.allows(ALIAS) is True
    assert DEVELOPMENT_DEPLOYMENT_POLICY.allows(PERSON) is True


@pytest.mark.parametrize(
    "profile_type",
    ["alias", "person", None, 1, CANARY, ProfileAvailability.AVAILABLE],
)
def test_policies_allow_only_exact_profile_types(profile_type: object) -> None:
    organization_policy = OrganizationProfilePolicy(
        organization_id=7, allowed_profiles=frozenset({ALIAS, PERSON})
    )
    assert DEVELOPMENT_DEPLOYMENT_POLICY.allows(profile_type) is False
    assert organization_policy.allows(profile_type) is False


def test_empty_policies_allow_nothing() -> None:
    deployment_policy = DeploymentProfilePolicy(allowed_profiles=frozenset())
    organization_policy = OrganizationProfilePolicy(
        organization_id=7, allowed_profiles=frozenset()
    )
    for profile_type in ProfileType:
        assert deployment_policy.allows(profile_type) is False
        assert organization_policy.allows(profile_type) is False


def test_organization_policy_allows_only_its_grant() -> None:
    policy = OrganizationProfilePolicy(
        organization_id=7, allowed_profiles=frozenset({PERSON})
    )
    assert policy.organization_id == 7
    assert policy.allows(PERSON) is True
    assert policy.allows(ALIAS) is False


@pytest.mark.parametrize(
    "allowed_profiles",
    [
        {ALIAS},
        [ALIAS],
        (ALIAS,),
        frozenset({"alias"}),
        frozenset({ALIAS, "person"}),
        frozenset({CustomerOperation.READ}),
        None,
    ],
)
def test_policies_refuse_wrong_allowed_profile_types(
    allowed_profiles: object,
) -> None:
    with pytest.raises(TypeError):
        DeploymentProfilePolicy(allowed_profiles=allowed_profiles)
    with pytest.raises(TypeError):
        OrganizationProfilePolicy(organization_id=7, allowed_profiles=allowed_profiles)


@pytest.mark.parametrize("organization_id", [0, -1, True, "7", 7.0, None])
def test_organization_policy_refuses_an_invalid_organization_id(
    organization_id: object,
) -> None:
    with pytest.raises(ValueError):
        OrganizationProfilePolicy(
            organization_id=organization_id, allowed_profiles=frozenset({ALIAS})
        )


def test_policies_are_immutable_and_keyword_only() -> None:
    with pytest.raises(AttributeError):
        PRODUCTION_V1_DEPLOYMENT_POLICY.allowed_profiles = frozenset({ALIAS, PERSON})
    assert PRODUCTION_V1_DEPLOYMENT_POLICY.allows(PERSON) is False
    organization_policy = OrganizationProfilePolicy(
        organization_id=7, allowed_profiles=frozenset({ALIAS})
    )
    with pytest.raises(AttributeError):
        organization_policy.organization_id = 8
    with pytest.raises(AttributeError):
        organization_policy.allowed_profiles = frozenset({PERSON})
    with pytest.raises(AttributeError):
        organization_policy.extra_field = 1
    with pytest.raises(TypeError):
        DeploymentProfilePolicy(frozenset({ALIAS}))
    with pytest.raises(TypeError):
        OrganizationProfilePolicy(7, frozenset({ALIAS}))
    assert organization_policy.organization_id == 7
    assert organization_policy.allows(PERSON) is False


# Regression tests of the review fixes


class RecognisableAdapter(FakeAdapter):
    """A fake adapter whose repr is easy to search for."""

    def __repr__(self) -> str:
        return "adaptercanary-41f0"


class RecognisableRules(FakeRules):
    """Fake validation rules whose repr is easy to search for."""

    def __repr__(self) -> str:
        return "rulescanary-9a7e"


def test_denied_error_survives_copy_and_pickle() -> None:
    for reason in ProfileDenialReason:
        error = ProfileDeniedError(reason)
        copies = [
            copy.copy(error),
            copy.deepcopy(error),
            pickle.loads(pickle.dumps(error)),
        ]
        for copied in copies:
            assert type(copied) is ProfileDeniedError
            assert copied.reason is reason
            assert str(copied) == PROFILE_DENIED_ERROR
            assert copied.args == (PROFILE_DENIED_ERROR,)


def test_definition_repr_shows_no_adapter_or_validation_rules() -> None:
    definition = ProfileDefinition(
        profile_type=ALIAS,
        availability=AVAILABLE,
        supported_operations=ALIAS_OPERATIONS,
        adapter=RecognisableAdapter(ALIAS),
        validation_rules=RecognisableRules(),
    )
    text = repr(definition)
    assert "adaptercanary-41f0" not in text
    assert "rulescanary-9a7e" not in text
    assert "FakeAdapter" not in text
    assert "FakeRules" not in text
    assert "adaptercanary-41f0" not in str(definition)


def test_record_cannot_be_initialized_again() -> None:
    record = CustomerProfileRecord(client_id=1, organization_id=2, profile_type=ALIAS)
    with pytest.raises(AttributeError) as caught:
        record.__init__(client_id=9, organization_id=9, profile_type=PERSON)
    assert str(caught.value) == REINITIALIZATION_ERROR
    assert record.client_id == 1
    assert record.organization_id == 2
    assert record.profile_type is ALIAS


def test_customer_core_cannot_be_initialized_again() -> None:
    core = CustomerCore(
        client_id=1,
        organization_id=2,
        profile_type=ALIAS,
        display_name="Customer",
        is_archived=False,
    )
    with pytest.raises(AttributeError) as caught:
        core.__init__(
            client_id=9,
            organization_id=9,
            profile_type=PERSON,
            display_name="Other",
            is_archived=True,
        )
    assert str(caught.value) == REINITIALIZATION_ERROR
    assert core.client_id == 1
    assert core.organization_id == 2
    assert core.profile_type is ALIAS
    assert core.display_name == "Customer"
    assert core.is_archived is False


def test_definition_cannot_be_initialized_again() -> None:
    definition = available_definition(ALIAS, frozenset({CustomerOperation.READ}))
    adapter = definition.adapter
    rules = definition.validation_rules
    with pytest.raises(AttributeError) as caught:
        definition.__init__(
            profile_type=PERSON,
            availability=AVAILABLE,
            supported_operations=PERSON_OPERATIONS,
            adapter=FakeAdapter(PERSON),
            validation_rules=FakeRules(),
        )
    assert str(caught.value) == REINITIALIZATION_ERROR
    assert definition.profile_type is ALIAS
    assert definition.availability is AVAILABLE
    assert definition.supported_operations == frozenset({CustomerOperation.READ})
    assert definition.adapter is adapter
    assert definition.validation_rules is rules


def test_deployment_policies_cannot_be_initialized_again() -> None:
    policy = DeploymentProfilePolicy(allowed_profiles=frozenset())
    policies = [policy, PRODUCTION_V1_DEPLOYMENT_POLICY, DEVELOPMENT_DEPLOYMENT_POLICY]
    for current in policies:
        before = current.allowed_profiles
        with pytest.raises(AttributeError) as caught:
            current.__init__(allowed_profiles=frozenset({ALIAS, PERSON}))
        assert str(caught.value) == REINITIALIZATION_ERROR
        assert current.allowed_profiles == before
    assert policy.allows(ALIAS) is False
    assert PRODUCTION_V1_DEPLOYMENT_POLICY.allowed_profiles == frozenset({ALIAS})
    assert PRODUCTION_V1_DEPLOYMENT_POLICY.allows(PERSON) is False


def test_organization_policy_cannot_be_initialized_again() -> None:
    policy = OrganizationProfilePolicy(
        organization_id=7, allowed_profiles=frozenset({ALIAS})
    )
    with pytest.raises(AttributeError) as caught:
        policy.__init__(
            organization_id=8, allowed_profiles=frozenset({ALIAS, PERSON})
        )
    assert str(caught.value) == REINITIALIZATION_ERROR
    assert policy.organization_id == 7
    assert policy.allowed_profiles == frozenset({ALIAS})
    assert policy.allows(PERSON) is False
