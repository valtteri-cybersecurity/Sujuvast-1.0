"""Business Adapter: the adapter and the rules of the Nimimalli (Sujuvast 2.0).

The profile identifier of the code stays ProfileType.PERSON, stored as
"person" in the unregistered profile migration (v026). The target identifier
is "business"; it is renamed only together with that migration, before it is
registered, so no stored value ever changes. Until then "person" and the
Business Adapter mean the same profile.

The Business Adapter is the current clients structure. These rules repeat the
field checks of add_client (CREATE) and update_client (UPDATE) in
carelog/services/clients.py exactly: the same fields, limits, normalization
and messages, in the same order. They add no field and process no new
personal data.

The checks are mirrored, not imported, because their current homes
(services/clients.py, services/trips.py and the update_client repository)
import psycopg, and this package must load no database, web or cloud library
and no other carelog package. tests/profiles/test_business_adapter.py pins the
mirrored rules to the originals, including the normalized values that the
service passes to the repository.

A refusal raises ProfileFieldError (carelog/profiles/errors.py) with the same
message text as the client service. The future service gate (I-07) translates
it into InputValidationError, which the API answers with 422.

The client services still run their own copies of these checks. The gate of
carelog/services/profile_gate.py decides whether they may run at all.
"""

from collections.abc import Mapping
from decimal import Decimal
from types import MappingProxyType
from typing import NoReturn

from carelog.profiles.errors import ProfileFieldError
from carelog.profiles.profile_types import CustomerOperation
from carelog.profiles.profile_types import ProfileType

# The fields of a person customer and their maximum lengths. A mirror of
# ALLOWED_FIELDS in carelog/database/repositories/update_client.py.
# distance_from_home_km is a number and has no length.
PERSON_FIELD_MAX_LENGTHS = MappingProxyType(
    {
        "first_name": 100,
        "last_name": 100,
        "phone": 50,
        "email": 255,
        "street_address": 255,
        "postal_code": 20,
        "city": 100,
        "distance_from_home_km": None,
    }
)
PERSON_FIELDS = tuple(PERSON_FIELD_MAX_LENGTHS)

# The limits of validate_distance_km in carelog/services/trips.py.
MAXIMUM_DISTANCE_KM = Decimal("99999999.99")
DISTANCE_STEP = Decimal("0.01")

# Error messages are fixed so that input values never appear in them. The
# texts of the client service are kept as they are.
INVALID_FIELD_ERROR = "Invalid client field"
FIELDS_TYPE_ERROR = "Fields must be a dictionary"
CHANGES_TYPE_ERROR = "Changes must be a dictionary"
NO_CHANGES_ERROR = "No fields to update"
NO_FIELDS_ALLOWED_ERROR = "This operation accepts no client fields"
OPERATION_TYPE_ERROR = "operation must be CustomerOperation"
OPERATION_NOT_VALIDATED_ERROR = "operation is not validated by the person rules"
DISPLAY_NAME_ERROR = "invalid stored person name"
CHANGE_ERROR = "person profile objects cannot be changed"


def _refuse(message: str) -> NoReturn:
    raise ProfileFieldError(message)


def _reject_null_character(value: str, field_name: str) -> None:
    # The same check and message as reject_null_character in
    # carelog/services/text_validation.py.
    if "\x00" in value:
        raise ProfileFieldError(field_name + " cannot contain a null character")


def validate_postal_code(postal_code: object) -> str | None:
    """A mirror of validate_postal_code in carelog/services/clients.py."""
    if not isinstance(postal_code, str) and postal_code is not None:
        _refuse("Postal code must be a string")

    if not postal_code:
        return None

    postal_code = postal_code.strip()

    if not postal_code:
        _refuse("Postal code cannot be spaces")

    if len(postal_code) > 20:
        _refuse("Postal code cannot exceed 20 characters")

    if not postal_code.isascii() or not postal_code.isdigit():
        _refuse("Postal code must contain only digits")

    return postal_code


def validate_distance_km(distance_km: object) -> Decimal | None:
    """A mirror of validate_distance_km in carelog/services/trips.py."""
    if distance_km is None:
        return None

    if isinstance(distance_km, bool):
        _refuse("Distance must be a number")

    if not isinstance(distance_km, (int, float, Decimal)):
        _refuse("Distance must be a number")

    distance_km = Decimal(str(distance_km))

    if not distance_km.is_finite():
        _refuse("Distance must be finite")

    if distance_km < 0:
        _refuse("Distance cannot be negative")

    if distance_km > MAXIMUM_DISTANCE_KM:
        _refuse("Distance exceeds database limit")

    if distance_km != distance_km.quantize(DISTANCE_STEP):
        _refuse("Distance cannot exceed two decimal places")

    return distance_km


def _copy_fields(fields: Mapping[str, object]) -> dict:
    # A later change to the mapping of the caller must not change the result,
    # and every key is checked before any value is validated.
    copied = {}
    for name, value in fields.items():
        if name not in PERSON_FIELD_MAX_LENGTHS:
            _refuse(INVALID_FIELD_ERROR)
        copied[name] = value
    return copied


def _validate_optional_text(
    value: object, field_name: str, type_message: str, max_length: int
) -> str | None:
    # The phone, email, street address and city checks of add_client.
    if not isinstance(value, str) and value is not None:
        _refuse(type_message)

    if not value:
        return None

    _reject_null_character(value, field_name)
    value = value.strip()

    if value == "":
        _refuse(field_name + " cannot be spaces")

    if len(value) > max_length:
        _refuse(field_name + " cannot exceed " + str(max_length) + " characters")

    return value


def _validate_new_person(fields: Mapping[str, object]) -> dict:
    # The field checks of add_client, in the same order.
    if not isinstance(fields, dict):
        _refuse(FIELDS_TYPE_ERROR)

    copied = _copy_fields(fields)

    first_name = copied.get("first_name")
    last_name = copied.get("last_name")

    if not isinstance(first_name, str) or not isinstance(last_name, str):
        _refuse("Names must be strings")

    _reject_null_character(first_name, "First name")
    _reject_null_character(last_name, "Last name")

    first_name = first_name.strip()
    last_name = last_name.strip()

    if not first_name or not last_name:
        _refuse("Names cannot be empty")

    if len(first_name) > 100 or len(last_name) > 100:
        _refuse("Names cannot exceed 100 characters")

    phone = _validate_optional_text(
        copied.get("phone"), "Phone number", "Phone number must be strings", 50
    )

    email = copied.get("email")
    if not isinstance(email, str) and email is not None:
        _refuse("Email must be strings")

    if not email:
        email = None
    else:
        _reject_null_character(email, "Email")
        email = email.strip()

        if email == "":
            _refuse("Email cannot be spaces")

        if len(email) > 255:
            _refuse("Email cannot exceed 255 characters")

        if email.count("@") != 1:
            _refuse("Email must contain exactly one '@'")

        parts = email.split("@")
        if not parts[0] or not parts[1]:
            _refuse("Email must contain a local part and domain")

        for character in email:
            if character.isspace():
                _refuse("Email cannot contain whitespace")

    street_address = _validate_optional_text(
        copied.get("street_address"),
        "Street address",
        "Street address must be strings",
        255,
    )

    postal_code = validate_postal_code(copied.get("postal_code"))

    city = copied.get("city")
    if not isinstance(city, str) and city is not None:
        _refuse("City must be a string")

    if not city:
        city = None
    else:
        _reject_null_character(city, "City")
        city = city.strip()

        if not city:
            _refuse("City cannot be spaces")

        if len(city) > 100:
            _refuse("City cannot exceed 100 characters")

    distance_from_home_km = validate_distance_km(copied.get("distance_from_home_km"))

    return {
        "first_name": first_name,
        "last_name": last_name,
        "phone": phone,
        "email": email,
        "street_address": street_address,
        "postal_code": postal_code,
        "city": city,
        "distance_from_home_km": distance_from_home_km,
    }


def _validate_person_changes(changes: Mapping[str, object]) -> dict:
    # The field checks of update_client, in the same order.
    if not isinstance(changes, dict):
        _refuse(CHANGES_TYPE_ERROR)

    if not changes:
        _refuse(NO_CHANGES_ERROR)

    validated_changes = {}

    for field, value in changes.items():

        if field not in PERSON_FIELD_MAX_LENGTHS:
            _refuse(INVALID_FIELD_ERROR)

        if field == "distance_from_home_km":
            validated_changes[field] = validate_distance_km(value)
            continue

        if field == "postal_code":
            validated_changes[field] = validate_postal_code(value)
            continue

        if field == "first_name" or field == "last_name":

            if not isinstance(value, str):
                _refuse("Name must be a string")

            _reject_null_character(value, "Name")

            value = value.strip()

            if not value:
                _refuse("Name cannot be empty")

        else:
            if value is None or value == "":
                validated_changes[field] = None
                continue

            if not isinstance(value, str):
                _refuse("Field must be a string")

            _reject_null_character(value, "Field")

            value = value.strip()

            if not value:
                _refuse("Field cannot be spaces")

        if len(value) > PERSON_FIELD_MAX_LENGTHS[field]:
            _refuse("Field exceeds maximum length")

        if field == "email":

            if value.count("@") != 1:
                _refuse("Invalid email address")

            parts = value.split("@")

            if not parts[0] or not parts[1]:
                _refuse("Invalid email address")

            for character in value:
                if character.isspace():
                    _refuse("Email cannot contain whitespace")

        validated_changes[field] = value

    return validated_changes


def _validate_no_fields(fields: object) -> dict:
    # READ and ARCHIVE take no client fields at all.
    if not isinstance(fields, dict):
        _refuse(FIELDS_TYPE_ERROR)
    if len(fields) > 0:
        _refuse(NO_FIELDS_ALLOWED_ERROR)
    return {}


class BusinessAdapter:
    """Resolves the display name of a person customer. Stateless."""

    __slots__ = ()

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(CHANGE_ERROR)

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(CHANGE_ERROR)

    @property
    def profile_type(self) -> ProfileType:
        """Return ProfileType.PERSON."""
        return ProfileType.PERSON

    def resolve_display_name(self, stored_fields: Mapping[str, object]) -> str:
        """Return "first_name last_name" from a stored person row.

        Other stored columns are ignored. A missing, empty or invalid name is
        refused with a fixed message that holds no value.
        """
        if not isinstance(stored_fields, Mapping):
            raise ValueError(DISPLAY_NAME_ERROR)
        if "first_name" not in stored_fields or "last_name" not in stored_fields:
            raise ValueError(DISPLAY_NAME_ERROR)

        first_name = stored_fields["first_name"]
        last_name = stored_fields["last_name"]
        if type(first_name) is not str or type(last_name) is not str:
            raise ValueError(DISPLAY_NAME_ERROR)
        if "\x00" in first_name or "\x00" in last_name:
            raise ValueError(DISPLAY_NAME_ERROR)

        first_name = first_name.strip()
        last_name = last_name.strip()
        if first_name == "" or last_name == "":
            raise ValueError(DISPLAY_NAME_ERROR)

        return first_name + " " + last_name


class BusinessValidationRules:
    """Validates the fields of a person customer for one operation. Stateless.

    CREATE  the checks of add_client. Returns all eight person fields, with
            None for an optional field that was not given.
    UPDATE  the checks of update_client. Returns only the given fields.
    READ, ARCHIVE  accept no fields and return an empty mapping.

    Every field that is not a person field is refused (no mass assignment),
    for example profile_type, organization_id, id or archived_at. Route text
    (WRITE_ROUTE_TEXT) belongs to the trip services and is refused here.
    """

    __slots__ = ()

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(CHANGE_ERROR)

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(CHANGE_ERROR)

    def validate(
        self, operation: CustomerOperation, fields: Mapping[str, object]
    ) -> Mapping[str, object]:
        """Return the accepted and normalized values as a read only mapping."""
        if type(operation) is not CustomerOperation:
            raise TypeError(OPERATION_TYPE_ERROR)

        if operation is CustomerOperation.CREATE:
            accepted = _validate_new_person(fields)
        elif operation is CustomerOperation.UPDATE:
            accepted = _validate_person_changes(fields)
        elif operation is CustomerOperation.READ:
            accepted = _validate_no_fields(fields)
        elif operation is CustomerOperation.ARCHIVE:
            accepted = _validate_no_fields(fields)
        else:
            raise ValueError(OPERATION_NOT_VALIDATED_ERROR)

        return MappingProxyType(accepted)
