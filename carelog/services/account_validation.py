# Validation of account fields (email and display name). It has no database
# or authorization dependency, so the authentication layer can use it
# without importing the user administration.

from carelog.services.exceptions import InputValidationError
from carelog.services.text_validation import reject_null_character


def validate_text(value: str, field_name: str, max_length: int) -> str:

    # Error messages name only the field, never the given value, because
    # names and email addresses are personal data.

    if not isinstance(value, str):
        raise InputValidationError(f"{field_name} must be a string")

    reject_null_character(value, field_name)

    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise InputValidationError(f"{field_name} is not valid text") from None

    value = value.strip()

    if not value:
        raise InputValidationError(f"{field_name} cannot be empty")

    if len(value) > max_length:
        raise InputValidationError(f"{field_name} is too long")

    return value


def validate_email(email: str) -> str:

    # The same shape rules as for the email of a client. The letter case is
    # kept; the database compares addresses without it.

    email = validate_text(email, "Email", 254)

    if email.count("@") != 1:
        raise InputValidationError("Email must contain exactly one '@'")

    local, domain = email.split("@")

    if not local or not domain:
        raise InputValidationError("Email must contain a local part and domain")

    for character in email:
        if character.isspace():
            raise InputValidationError("Email cannot contain whitespace")

    return email


def validate_display_name(display_name: str) -> str:

    return validate_text(display_name, "Display name", 150)
