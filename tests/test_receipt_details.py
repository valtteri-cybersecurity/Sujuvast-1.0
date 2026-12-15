# RECEIPT-02: tests of the canonical details plaintext (merchant and notes).

import pytest

from carelog.services.exceptions import InputValidationError
from carelog.services.receipt_details import (
    ReceiptDetailsDamagedError,
    has_details,
    parse_details,
    serialize_details,
    validate_details,
)


def test_round_trip():
    plaintext = serialize_details("Apteekki Ääkkönen", "Lääkkeet, kuitti 2/2")
    assert plaintext[0] == 1
    assert parse_details(plaintext) == {
        "merchant": "Apteekki Ääkkönen",
        "notes": "Lääkkeet, kuitti 2/2",
    }


def test_serialization_is_canonical():
    first = serialize_details("  K-Market ", None)
    second = serialize_details("K-Market", "")
    assert first == second
    assert first == b'\x01{"merchant":"K-Market","notes":null}'


def test_blank_texts_become_none():
    assert validate_details("   ", "") == (None, None)
    assert has_details(None, None) is False
    assert has_details(None, "x") is True


@pytest.mark.parametrize(
    "merchant, notes",
    [
        ("x" * 121, None),
        (None, "x" * 501),
        ("a\x00b", None),
        (12, None),
        (None, ["x"]),
    ],
)
def test_invalid_details_are_refused(merchant, notes):
    with pytest.raises(InputValidationError):
        validate_details(merchant, notes)


@pytest.mark.parametrize(
    "plaintext",
    [
        b"",
        b"\x01",
        b"\x02{\"merchant\":null,\"notes\":null}",
        b"\x01not json",
        b"\x01[]",
        b"\x01{\"merchant\":null}",
        b"\x01{\"merchant\":null,\"notes\":null,\"extra\":1}",
        b"\x01{\"merchant\":1,\"notes\":null}",
        # Valid JSON but not the canonical form
        b"\x01{\"notes\": null, \"merchant\": \"K\"}",
        b"\x01\xff\xfe",
        bytearray(b"\x01{}"),
    ],
)
def test_damaged_details_are_refused(plaintext):
    with pytest.raises(ReceiptDetailsDamagedError) as error:
        parse_details(plaintext)
    assert str(error.value) == "receipt details are damaged"
