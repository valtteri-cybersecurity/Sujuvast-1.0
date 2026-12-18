# RECEIPT-SEC-01: the merchant ("Ostopaikka") and the notes
# ("Muistiinpano") of a receipt are sealed together as one value of the field
# EXPENSE_RECEIPT_DETAILS. This module turns them into the canonical,
# versioned plaintext of that value and back. Pure functions: no key, no
# database. The texts are personal data (a pharmacy, a name): they are never
# logged and never stored in plaintext.
#
# Format version 1: one byte 0x01, then UTF-8 JSON with exactly the keys
# "merchant" and "notes" (a text or null), sorted keys, no spaces. The same
# input always gives the same bytes.

import json

from carelog.services.exceptions import InputValidationError
from carelog.services.text_validation import reject_null_character


DETAILS_FORMAT = 1
MAX_MERCHANT_LENGTH = 120
MAX_NOTES_LENGTH = 500
DETAIL_KEYS = ("merchant", "notes")

MERCHANT_ERROR = "Ostopaikka saa olla enintään 120 merkkiä."
NOTES_ERROR = "Muistiinpano saa olla enintään 500 merkkiä."
DETAILS_DAMAGED_ERROR = "receipt details are damaged"


class ReceiptDetailsDamagedError(ValueError):
    # Stored details that do not follow the format. The message is fixed.
    pass


def validate_detail_text(value, maximum, message):
    # Returns the trimmed text, or None for a missing or blank text
    if value is None:
        return None
    if type(value) is not str:
        raise InputValidationError(message)
    reject_null_character(value, "Receipt detail")
    value = value.strip()
    if value == "":
        return None
    if len(value) > maximum:
        raise InputValidationError(message)
    return value


def validate_details(merchant, notes):
    """Return (merchant, notes) checked and trimmed; blanks become None."""
    merchant = validate_detail_text(merchant, MAX_MERCHANT_LENGTH, MERCHANT_ERROR)
    notes = validate_detail_text(notes, MAX_NOTES_LENGTH, NOTES_ERROR)
    return merchant, notes


def has_details(merchant, notes):
    return merchant is not None or notes is not None


def serialize_details(merchant, notes) -> bytes:
    """Return the canonical plaintext of checked details."""
    merchant, notes = validate_details(merchant, notes)
    document = {"merchant": merchant, "notes": notes}
    text = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return bytes([DETAILS_FORMAT]) + text.encode("utf-8")


def parse_details(plaintext: bytes) -> dict:
    """Return {"merchant": ..., "notes": ...} of an opened details value."""
    if type(plaintext) is not bytes or len(plaintext) < 2:
        raise ReceiptDetailsDamagedError(DETAILS_DAMAGED_ERROR)
    if plaintext[0] != DETAILS_FORMAT:
        raise ReceiptDetailsDamagedError(DETAILS_DAMAGED_ERROR)

    try:
        document = json.loads(plaintext[1:].decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ReceiptDetailsDamagedError(DETAILS_DAMAGED_ERROR) from None

    if type(document) is not dict or sorted(document.keys()) != list(DETAIL_KEYS):
        raise ReceiptDetailsDamagedError(DETAILS_DAMAGED_ERROR)

    result = {}
    for key in DETAIL_KEYS:
        value = document[key]
        if value is not None and type(value) is not str:
            raise ReceiptDetailsDamagedError(DETAILS_DAMAGED_ERROR)
        result[key] = value

    # The stored bytes must be exactly the canonical form
    if serialize_details(result["merchant"], result["notes"]) != plaintext:
        raise ReceiptDetailsDamagedError(DETAILS_DAMAGED_ERROR)
    return result
