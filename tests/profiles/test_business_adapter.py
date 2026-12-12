"""Tests for the person profile adapter and validation rules (PROFILE-03, P3-02).

The rules mirror the field checks of add_client and update_client in
carelog/services/clients.py. The pinning tests at the end compare both for
representative inputs: the refusal message, or the normalized values that the
service passes to insert_client or update_client_record. They replace the
access check, the database connection, the authorization and the two
repository functions of the client service module with fakes, so no database
is opened. The other tests use no database, network or environment variable.
"""

from decimal import Decimal

import pytest

import carelog.services.clients as clients_service
from carelog.database.repositories.update_client import ALLOWED_FIELDS
from carelog.profiles.definitions import PERSON_OPERATIONS
from carelog.profiles.definitions import ProfileDefinition
from carelog.profiles.errors import ProfileFieldError
from carelog.profiles.business.business_adapter import CHANGE_ERROR
from carelog.profiles.business.business_adapter import DISPLAY_NAME_ERROR
from carelog.profiles.business.business_adapter import INVALID_FIELD_ERROR
from carelog.profiles.business.business_adapter import NO_FIELDS_ALLOWED_ERROR
from carelog.profiles.business.business_adapter import OPERATION_NOT_VALIDATED_ERROR
from carelog.profiles.business.business_adapter import OPERATION_TYPE_ERROR
from carelog.profiles.business.business_adapter import PERSON_FIELD_MAX_LENGTHS
from carelog.profiles.business.business_adapter import PERSON_FIELDS
from carelog.profiles.business.business_adapter import BusinessAdapter
from carelog.profiles.business.business_adapter import BusinessValidationRules
from carelog.profiles.business.business_adapter import validate_distance_km
from carelog.profiles.business.business_adapter import validate_postal_code
from carelog.profiles.profile_types import CustomerOperation
from carelog.profiles.profile_types import ProfileAvailability
from carelog.profiles.profile_types import ProfileType
from carelog.services.exceptions import InputValidationError
from carelog.services.trips import validate_distance_km as service_validate_distance_km

CREATE = CustomerOperation.CREATE
READ = CustomerOperation.READ
UPDATE = CustomerOperation.UPDATE
ARCHIVE = CustomerOperation.ARCHIVE
WRITE_ROUTE_TEXT = CustomerOperation.WRITE_ROUTE_TEXT

CANARY = "personcanary-5c81e0"

RULES = BusinessValidationRules()
ADAPTER = BusinessAdapter()


def refusal_message(operation: CustomerOperation, fields: object) -> str:
    with pytest.raises(ProfileFieldError) as caught:
        RULES.validate(operation, fields)
    return str(caught.value)


# Adapter


def test_adapter_serves_the_person_profile() -> None:
    assert ADAPTER.profile_type is ProfileType.PERSON


def test_adapter_resolves_first_and_last_name() -> None:
    stored = {"id": 4, "first_name": "Aino", "last_name": "Virtanen", "city": "Turku"}
    assert ADAPTER.resolve_display_name(stored) == "Aino Virtanen"


@pytest.mark.parametrize(
    "stored",
    (
        {},
        {"first_name": "Aino"},
        {"last_name": "Virtanen"},
        {"first_name": None, "last_name": "Virtanen"},
        {"first_name": "Aino", "last_name": 5},
        {"first_name": "  ", "last_name": "Virtanen"},
        {"first_name": "Aino", "last_name": ""},
        {"first_name": "Ai\x00no", "last_name": "Virtanen"},
        {"first_name": CANARY, "last_name": None},
    ),
)
def test_adapter_refuses_invalid_stored_names(stored: dict) -> None:
    with pytest.raises(ValueError) as caught:
        ADAPTER.resolve_display_name(stored)
    assert str(caught.value) == DISPLAY_NAME_ERROR
    assert CANARY not in str(caught.value)


def test_adapter_refuses_a_non_mapping() -> None:
    with pytest.raises(ValueError):
        ADAPTER.resolve_display_name([("first_name", "Aino")])


def test_adapter_and_rules_cannot_be_changed() -> None:
    for item in (ADAPTER, RULES):
        with pytest.raises(AttributeError) as caught:
            item.marker = 1
        assert str(caught.value) == CHANGE_ERROR
        with pytest.raises(AttributeError):
            del item.marker
    assert CANARY not in repr(ADAPTER)
    assert CANARY not in repr(RULES)


def test_adapter_and_rules_are_accepted_by_an_available_definition() -> None:
    definition = ProfileDefinition(
        profile_type=ProfileType.PERSON,
        availability=ProfileAvailability.AVAILABLE,
        supported_operations=PERSON_OPERATIONS,
        adapter=ADAPTER,
        validation_rules=RULES,
    )
    assert definition.adapter is ADAPTER


# CREATE


def test_create_accepts_and_normalizes_all_fields() -> None:
    accepted = RULES.validate(
        CREATE,
        {
            "first_name": "  Aino ",
            "last_name": " Virtanen",
            "phone": " 040 123 ",
            "email": " aino@example.test ",
            "street_address": " Katu 1 ",
            "postal_code": " 00100 ",
            "city": " Turku ",
            "distance_from_home_km": 2.5,
        },
    )
    assert dict(accepted) == {
        "first_name": "Aino",
        "last_name": "Virtanen",
        "phone": "040 123",
        "email": "aino@example.test",
        "street_address": "Katu 1",
        "postal_code": "00100",
        "city": "Turku",
        "distance_from_home_km": Decimal("2.5"),
    }


def test_create_fills_missing_optional_fields_with_none() -> None:
    accepted = RULES.validate(CREATE, {"first_name": "Aino", "last_name": "Virtanen"})
    assert tuple(accepted) == PERSON_FIELDS
    assert accepted["phone"] is None
    assert accepted["distance_from_home_km"] is None


def test_create_turns_empty_optional_text_into_none() -> None:
    accepted = RULES.validate(
        CREATE,
        {"first_name": "A", "last_name": "B", "phone": "", "email": "", "city": ""},
    )
    assert accepted["phone"] is None
    assert accepted["email"] is None
    assert accepted["city"] is None


def test_create_requires_both_names() -> None:
    assert refusal_message(CREATE, {}) == "Names must be strings"
    assert refusal_message(CREATE, {"first_name": "A"}) == "Names must be strings"


@pytest.mark.parametrize(
    "field",
    (
        "profile_type",
        "organization_id",
        "id",
        "client_id",
        "archived_at",
        "created_at",
        "created_by_user_id",
        "updated_by_user_id",
        "updated_at",
        "nickname",
        "alias",
        "FIRST_NAME",
        "first_name ",
        "ssn",
        "role",
        CANARY,
    ),
)
def test_create_refuses_every_unknown_field(field: str) -> None:
    fields = {"first_name": "A", "last_name": "B", field: "x"}
    message = refusal_message(CREATE, fields)
    assert message == INVALID_FIELD_ERROR
    assert CANARY not in message


def test_create_refuses_a_non_text_key() -> None:
    assert refusal_message(CREATE, {"first_name": "A", "last_name": "B", 1: "x"}) == (
        INVALID_FIELD_ERROR
    )


def test_create_refuses_unknown_fields_before_validating_values() -> None:
    fields = {"first_name": 5, "last_name": "B", "profile_type": "alias"}
    assert refusal_message(CREATE, fields) == INVALID_FIELD_ERROR


def test_create_refuses_a_non_dictionary() -> None:
    assert refusal_message(CREATE, [("first_name", "A")]) == "Fields must be a dictionary"
    assert refusal_message(CREATE, None) == "Fields must be a dictionary"


def test_a_later_change_of_the_input_does_not_change_the_result() -> None:
    fields = {"first_name": "A", "last_name": "B"}
    accepted = RULES.validate(CREATE, fields)
    fields["first_name"] = CANARY
    fields["profile_type"] = "alias"
    assert accepted["first_name"] == "A"
    assert "profile_type" not in accepted


def test_the_result_is_read_only() -> None:
    accepted = RULES.validate(CREATE, {"first_name": "A", "last_name": "B"})
    with pytest.raises(TypeError):
        accepted["profile_type"] = "alias"


def test_refusals_never_contain_the_input() -> None:
    cases = (
        (CREATE, {"first_name": CANARY + "\x00", "last_name": "B"}),
        (CREATE, {"first_name": CANARY * 20, "last_name": "B"}),
        (CREATE, {"first_name": "A", "last_name": "B", "email": CANARY}),
        (CREATE, {"first_name": "A", "last_name": "B", "postal_code": CANARY}),
        (UPDATE, {"email": CANARY}),
        (UPDATE, {"phone": CANARY * 10}),
    )
    for operation, fields in cases:
        with pytest.raises(ProfileFieldError) as caught:
            RULES.validate(operation, fields)
        assert CANARY not in str(caught.value)
        assert CANARY not in repr(caught.value)
        assert caught.value.__cause__ is None


# UPDATE


def test_update_returns_only_the_given_fields() -> None:
    accepted = RULES.validate(UPDATE, {"city": " Oulu ", "phone": None})
    assert dict(accepted) == {"city": "Oulu", "phone": None}


def test_update_refuses_no_fields() -> None:
    assert refusal_message(UPDATE, {}) == "No fields to update"


@pytest.mark.parametrize(
    "field",
    ("profile_type", "organization_id", "archived_at", "created_by_user_id", "nickname"),
)
def test_update_refuses_forbidden_fields(field: str) -> None:
    assert refusal_message(UPDATE, {"city": "Oulu", field: 1}) == INVALID_FIELD_ERROR


def test_update_refuses_a_non_dictionary() -> None:
    assert refusal_message(UPDATE, [("city", "Oulu")]) == "Changes must be a dictionary"


# Other operations


@pytest.mark.parametrize("operation", (READ, ARCHIVE))
def test_read_and_archive_accept_no_fields(operation: CustomerOperation) -> None:
    assert dict(RULES.validate(operation, {})) == {}
    assert refusal_message(operation, {"city": "Oulu"}) == NO_FIELDS_ALLOWED_ERROR


def test_route_text_is_not_validated_by_the_person_rules() -> None:
    with pytest.raises(ValueError) as caught:
        RULES.validate(WRITE_ROUTE_TEXT, {})
    assert str(caught.value) == OPERATION_NOT_VALIDATED_ERROR
    assert type(caught.value) is ValueError


@pytest.mark.parametrize("operation", ("create", None, 1, ProfileType.PERSON))
def test_invalid_operations_are_refused(operation: object) -> None:
    with pytest.raises(TypeError) as caught:
        RULES.validate(operation, {"first_name": "A", "last_name": "B"})
    assert str(caught.value) == OPERATION_TYPE_ERROR


# Pinning to the client service


def test_field_limits_are_the_limits_of_the_client_repository() -> None:
    assert dict(PERSON_FIELD_MAX_LENGTHS) == ALLOWED_FIELDS
    assert PERSON_FIELDS == tuple(ALLOWED_FIELDS)


def outcome(function: object, value: object) -> tuple:
    try:
        result = function(value)
    except ProfileFieldError as error:
        return ("refused", str(error))
    except InputValidationError as error:
        return ("refused", str(error))
    return ("accepted", result)


def test_rules_raise_a_profile_error_and_never_a_service_error() -> None:
    with pytest.raises(ProfileFieldError) as caught:
        RULES.validate(UPDATE, {"city": 5})
    assert type(caught.value) is ProfileFieldError
    assert not isinstance(caught.value, InputValidationError)
    assert isinstance(caught.value, ValueError)


POSTAL_CODES = (
    None,
    "",
    "   ",
    "00100",
    " 00100 ",
    "1" * 20,
    "1" * 21,
    "12a45",
    "１２３",
    "12 34",
    123,
    True,
)


@pytest.mark.parametrize("value", POSTAL_CODES)
def test_postal_code_matches_the_client_service(value: object) -> None:
    assert outcome(validate_postal_code, value) == outcome(
        clients_service.validate_postal_code, value
    )


DISTANCES = (
    None,
    0,
    1,
    1.5,
    2.25,
    1.234,
    -1,
    -0.01,
    True,
    False,
    "5",
    float("nan"),
    float("inf"),
    Decimal("99999999.99"),
    Decimal("100000000"),
    Decimal("1.10"),
)


@pytest.mark.parametrize("value", DISTANCES)
def test_distance_matches_the_trip_service(value: object) -> None:
    assert outcome(validate_distance_km, value) == outcome(
        service_validate_distance_km, value
    )


class FakeCursor:
    """Stands in for a database cursor. Nothing is executed."""

    def execute(self, statement: object, parameters: object = None) -> None:
        # The protected runner sets the statement timeout of every attempt.
        # The service must send no other statement itself.
        assert statement == "SELECT set_config('statement_timeout', %s, true)"

    def close(self) -> None:
        return None


class FakeConnection:
    """Stands in for a database connection. Nothing is opened."""

    def cursor(self) -> FakeCursor:
        return FakeCursor()

    def commit(self) -> None:
        return None

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        return None


def accept_any_access(access: object) -> None:
    return None


def open_fake_connection() -> FakeConnection:
    return FakeConnection()


def authorize_fake_admin(cursor: object, access: object) -> dict:
    return {"organization_id": 1, "id": 1, "role": "admin"}


def is_fake_admin(actor: object) -> bool:
    return True


def typed_items(values: object) -> list:
    # The order, the type and the value of every field.
    items = []
    for name, value in values.items():
        items.append((name, type(value), value))
    return items


class RepositoryCapture:
    """Records the values that the client service passes to the repository."""

    def __init__(self) -> None:
        self.calls = []

    def insert_client(self, cursor: object, *args: object) -> int:
        # args: organization id, actor id and the eight person fields in the
        # order of PERSON_FIELDS.
        values = {}
        position = 2
        for name in PERSON_FIELDS:
            values[name] = args[position]
            position = position + 1
        self.calls.append(values)
        return 1

    def update_client_record(
        self,
        cursor: object,
        organization_id: object,
        actor_id: object,
        client_id: object,
        changes: dict,
    ) -> bool:
        self.calls.append(dict(changes))
        return True


def service_outcome(capture: RepositoryCapture, call: object) -> tuple:
    try:
        call()
    except InputValidationError as error:
        assert capture.calls == []
        return ("refused", str(error))
    assert len(capture.calls) == 1
    return ("accepted", typed_items(capture.calls[0]))


def rules_outcome(operation: CustomerOperation, fields: object) -> tuple:
    try:
        accepted = RULES.validate(operation, fields)
    except ProfileFieldError as error:
        return ("refused", str(error))
    return ("accepted", typed_items(accepted))


@pytest.fixture
def isolated_client_service(monkeypatch: pytest.MonkeyPatch) -> RepositoryCapture:
    capture = RepositoryCapture()
    monkeypatch.setattr(clients_service, "validate_access", accept_any_access)
    monkeypatch.setattr(clients_service, "get_postgres_connection", open_fake_connection)
    monkeypatch.setattr(clients_service, "authorize_write", authorize_fake_admin)
    monkeypatch.setattr(clients_service, "is_admin", is_fake_admin)
    monkeypatch.setattr(clients_service, "insert_client", capture.insert_client)
    monkeypatch.setattr(
        clients_service, "update_client_record", capture.update_client_record
    )
    return capture


class TextSubclass(str):
    """A str subclass, which the client service accepts like a str."""


class StrippingText(str):
    """A str subclass with its own strip, used by both implementations."""

    def strip(self, characters: object = None) -> str:
        return "Stripped"


NEW_PERSON_CASES = (
    {"first_name": "Aino", "last_name": "Virtanen"},
    {"first_name": " Aino ", "last_name": " Virtanen "},
    {"first_name": "A" * 100, "last_name": "B"},
    {"first_name": "A" * 101, "last_name": "B"},
    {"first_name": "A", "last_name": " " * 3},
    {"first_name": 5, "last_name": "B"},
    {"first_name": "A\x00", "last_name": "B"},
    {"first_name": "A", "last_name": "B\x00"},
    {"first_name": "A", "last_name": "B", "phone": ""},
    {"first_name": "A", "last_name": "B", "phone": "  "},
    {"first_name": "A", "last_name": "B", "phone": "1" * 50},
    {"first_name": "A", "last_name": "B", "phone": "1" * 51},
    {"first_name": "A", "last_name": "B", "phone": "1\x00"},
    {"first_name": "A", "last_name": "B", "phone": 123},
    {"first_name": "A", "last_name": "B", "email": "a@b"},
    {"first_name": "A", "last_name": "B", "email": "ab"},
    {"first_name": "A", "last_name": "B", "email": "a@@b"},
    {"first_name": "A", "last_name": "B", "email": "@b"},
    {"first_name": "A", "last_name": "B", "email": "a@"},
    {"first_name": "A", "last_name": "B", "email": "a b@c"},
    {"first_name": "A", "last_name": "B", "email": "  "},
    {"first_name": "A", "last_name": "B", "email": "a@" + "b" * 254},
    {"first_name": "A", "last_name": "B", "email": 5},
    {"first_name": "A", "last_name": "B", "street_address": "K" * 255},
    {"first_name": "A", "last_name": "B", "street_address": "K" * 256},
    {"first_name": "A", "last_name": "B", "street_address": "\t"},
    {"first_name": "A", "last_name": "B", "postal_code": "00100"},
    {"first_name": "A", "last_name": "B", "postal_code": "abc"},
    {"first_name": "A", "last_name": "B", "city": "C" * 100},
    {"first_name": "A", "last_name": "B", "city": "C" * 101},
    {"first_name": "A", "last_name": "B", "city": " "},
    {"first_name": "A", "last_name": "B", "city": 7},
    {"first_name": "A", "last_name": "B", "distance_from_home_km": 1.25},
    {"first_name": "A", "last_name": "B", "distance_from_home_km": 1.255},
    {"first_name": "A", "last_name": "B", "distance_from_home_km": -3},
    {"first_name": "A", "last_name": "B", "distance_from_home_km": "3"},
    {"first_name": "", "last_name": "B", "phone": 5, "distance_from_home_km": -1},
    {"first_name": "A", "last_name": "B", "phone": "1" * 51, "email": "bad"},
    {"first_name": "A", "last_name": "B", "email": "a\x00@b"},
    {"first_name": "A", "last_name": "B", "street_address": "K\x00"},
    {"first_name": "A", "last_name": "B", "city": "C\x00"},
    {"first_name": "A", "last_name": "B", "email": "a@" + "b" * 253},
    {"first_name": "A", "last_name": "B", "email": "a\u00a0b@c"},
    {"first_name": "A", "last_name": "B", "email": "a@b\u3000c"},
    {"first_name": "A", "last_name": "B", "email": "\u2003a@b\u2003"},
    {"first_name": "A", "last_name": "B", "email": "a@b\u2028c"},
    {"first_name": "\u3000", "last_name": "B"},
    {
        "first_name": TextSubclass(" Aino "),
        "last_name": TextSubclass("Virtanen"),
        "phone": TextSubclass(" 040 "),
        "email": TextSubclass(" a@b "),
        "street_address": TextSubclass(" Katu 1 "),
        "postal_code": TextSubclass(" 00100 "),
        "city": TextSubclass(" Turku "),
    },
    {"first_name": StrippingText("A"), "last_name": "B", "city": StrippingText(" ")},
    {
        "city": " Turku ",
        "distance_from_home_km": Decimal("1.50"),
        "last_name": " Virtanen ",
        "first_name": " Aino ",
        "postal_code": "",
        "email": None,
    },
)


@pytest.mark.parametrize("fields", NEW_PERSON_CASES)
def test_create_matches_add_client(
    isolated_client_service: RepositoryCapture, fields: dict
) -> None:
    def call_service() -> None:
        clients_service.add_client(None, **fields)

    expected = service_outcome(isolated_client_service, call_service)
    assert rules_outcome(CREATE, fields) == expected


CHANGE_CASES = (
    {"first_name": " Aino "},
    {"first_name": ""},
    {"first_name": None},
    {"first_name": "A" * 101},
    {"last_name": "B\x00"},
    {"phone": None},
    {"phone": ""},
    {"phone": "  "},
    {"phone": 5},
    {"phone": "1" * 51},
    {"email": "bad"},
    {"email": "a@b"},
    {"email": "a @b"},
    {"email": "@b"},
    {"street_address": "K" * 256},
    {"postal_code": "12a"},
    {"postal_code": None},
    {"city": "C" * 101},
    {"distance_from_home_km": -1},
    {"distance_from_home_km": 2.5},
    {"profile_type": "alias"},
    {"organization_id": 2},
    {"city": "Oulu", "archived_at": None},
    {},
    [],
    {"email": "a\x00@b"},
    {"street_address": "K\x00"},
    {"city": "C\x00"},
    {"phone": "1\x00"},
    {"email": "a@" + "b" * 253},
    {"email": "a@" + "b" * 254},
    {"email": None},
    {"email": ""},
    {"email": "  "},
    {"email": " a@b "},
    {"email": "a\u00a0b@c"},
    {"email": "a@b\u3000c"},
    {"email": "\u2003a@b\u2003"},
    {"email": "a@b\u2028c"},
    {"first_name": "   "},
    {"last_name": "\t"},
    {"last_name": "\u3000"},
    {"first_name": "\u00a0Aino\u00a0"},
    {
        "city": " Oulu ",
        "first_name": " Aino ",
        "phone": None,
        "distance_from_home_km": 1.5,
        "postal_code": " 90100 ",
        "email": "",
    },
    {"phone": "1" * 51, "email": "bad"},
    {"email": "bad", "phone": "1" * 51},
    {"city": "Oulu", "first_name": "", "profile_type": "alias"},
    {"first_name": TextSubclass(" Aino ")},
    {"city": TextSubclass(" Oulu "), "email": TextSubclass(" a@b ")},
    {"postal_code": TextSubclass(" 00100 ")},
    {"city": StrippingText(" "), "last_name": StrippingText("B")},
)


@pytest.mark.parametrize("changes", CHANGE_CASES)
def test_update_matches_update_client(
    isolated_client_service: RepositoryCapture, changes: object
) -> None:
    def call_service() -> None:
        clients_service.update_client(None, 1, changes)

    expected = service_outcome(isolated_client_service, call_service)
    assert rules_outcome(UPDATE, changes) == expected


def test_accepted_parity_cases_compare_normalized_values(
    isolated_client_service: RepositoryCapture,
) -> None:
    # A guard that the pinning above compares values and not only the result.
    changes = {"city": " Oulu ", "first_name": TextSubclass(" Aino ")}

    def call_service() -> None:
        clients_service.update_client(None, 1, changes)

    expected = service_outcome(isolated_client_service, call_service)
    assert expected == (
        "accepted",
        [("city", str, "Oulu"), ("first_name", str, "Aino")],
    )
    assert rules_outcome(UPDATE, changes) == expected
