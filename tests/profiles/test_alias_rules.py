"""Tests for the alias profile validation rules (PROFILE-03, P3-04).

They cover carelog/profiles/alias/alias_rules.py: the nickname input rules, the
refusal of every other field, and that the rules hold no state and repeat no
input. The tests use no database, network or environment variable.
"""

import unicodedata

import pytest

from carelog.profiles.alias.alias_rules import ALIAS_FIELDS
from carelog.profiles.alias.alias_rules import NICKNAME_UNIQUENESS_VERSION
from carelog.profiles.alias.alias_rules import uniqueness_key
from carelog.profiles.alias.alias_rules import BLANK_CHARACTERS
from carelog.profiles.alias.alias_rules import CHANGE_ERROR
from carelog.profiles.alias.alias_rules import FIELDS_TYPE_ERROR
from carelog.profiles.alias.alias_rules import INVALID_FIELD_ERROR
from carelog.profiles.alias.alias_rules import NICKNAME_CHARACTER_ERROR
from carelog.profiles.alias.alias_rules import NICKNAME_DIGITS_ERROR
from carelog.profiles.alias.alias_rules import NICKNAME_EMPTY_ERROR
from carelog.profiles.alias.alias_rules import NICKNAME_FIELD
from carelog.profiles.alias.alias_rules import NICKNAME_LENGTH_ERROR
from carelog.profiles.alias.alias_rules import NICKNAME_MAX_LENGTH
from carelog.profiles.alias.alias_rules import NICKNAME_NORMALIZATION_FORM
from carelog.profiles.alias.alias_rules import NICKNAME_REQUIRED_ERROR
from carelog.profiles.alias.alias_rules import NICKNAME_RESERVED_ERROR
from carelog.profiles.alias.alias_rules import NICKNAME_TYPE_ERROR
from carelog.profiles.alias.alias_rules import NO_FIELDS_ALLOWED_ERROR
from carelog.profiles.alias.alias_rules import OPERATION_NOT_VALIDATED_ERROR
from carelog.profiles.alias.alias_rules import OPERATION_TYPE_ERROR
from carelog.profiles.alias.alias_rules import VARIATION_SELECTOR_RANGES
from carelog.profiles.alias.alias_rules import AliasValidationRules
from carelog.profiles.alias.alias_rules import comparison_key
from carelog.profiles.alias.alias_rules import validate_nickname
from carelog.profiles.definitions import ALIAS_OPERATIONS
from carelog.profiles.definitions import NOT_IMPLEMENTED_ERROR
from carelog.profiles.definitions import ProfileDefinition
from carelog.profiles.business.business_adapter import PERSON_FIELDS
from carelog.profiles.profile_types import CustomerOperation
from carelog.profiles.profile_types import ProfileAvailability
from carelog.profiles.profile_types import ProfileType
from carelog.profiles.errors import ProfileFieldError

CREATE = CustomerOperation.CREATE
READ = CustomerOperation.READ
UPDATE = CustomerOperation.UPDATE
ARCHIVE = CustomerOperation.ARCHIVE
WRITE_ROUTE_TEXT = CustomerOperation.WRITE_ROUTE_TEXT

CANARY = "aliascanary-e4d2b7"

RULES = AliasValidationRules()


def refusal_message(operation: CustomerOperation, fields: object) -> str:
    with pytest.raises(ProfileFieldError) as caught:
        RULES.validate(operation, fields)
    return str(caught.value)


def nickname_refusal(value: object) -> str:
    return refusal_message(CREATE, {NICKNAME_FIELD: value})


# Normal cases


def test_the_only_field_is_the_nickname() -> None:
    assert NICKNAME_FIELD == "nickname"
    assert ALIAS_FIELDS == ("nickname",)


@pytest.mark.parametrize("operation", (CREATE, UPDATE))
def test_a_valid_nickname_is_accepted(operation: CustomerOperation) -> None:
    accepted = RULES.validate(operation, {"nickname": "Mummo Rantala"})
    assert dict(accepted) == {"nickname": "Mummo Rantala"}


@pytest.mark.parametrize(
    "value",
    ("Äiti Åsa", "Herra Ö.", "Asiakas 1234", "🙂 Mummo", "Kotikäynti", "Koti 2", "A"),
)
def test_ordinary_text_is_accepted(value: str) -> None:
    assert validate_nickname(value) == value


def test_surrounding_whitespace_is_stripped() -> None:
    assert validate_nickname("  Mummo  ") == "Mummo"
    assert validate_nickname(" Mummo　") == "Mummo"


def test_inner_whitespace_is_kept() -> None:
    assert validate_nickname("Mummo  Rantala") == "Mummo  Rantala"


def test_the_stored_value_is_nfc() -> None:
    # PROFILE-03C decision: the stored nickname is the NFC form.
    decomposed = "René"
    composed = "René"
    assert len(decomposed) == 5
    assert NICKNAME_NORMALIZATION_FORM == "NFC"
    assert validate_nickname(decomposed) == composed
    assert validate_nickname(composed) == composed
    assert unicodedata.is_normalized("NFC", validate_nickname(decomposed))


def test_composed_and_decomposed_spellings_are_stored_identically() -> None:
    # A-ring and o-diaeresis as one code point or as letter plus mark.
    assert validate_nickname("Åsa") == validate_nickname("Åsa")
    assert validate_nickname("Jörn") == validate_nickname("Jörn")


def test_nfc_keeps_compatibility_forms() -> None:
    # NFC is canonical only: fullwidth letters and ligatures stay as given,
    # and the compatibility comparison key is never stored.
    assert validate_nickname("Ｍｕｍｍｏ") == (
        "Ｍｕｍｍｏ"
    )
    assert validate_nickname("ﬁona") == "ﬁona"


def test_whitespace_is_stripped_after_normalization() -> None:
    assert validate_nickname("  René  ") == "René"


def test_forbidden_characters_are_checked_before_normalization() -> None:
    # A zero width joiner (Cf) inside a decomposed letter is refused: the raw
    # input is checked before anything is normalized or stripped.
    assert nickname_refusal("Rene‍́") == NICKNAME_CHARACTER_ERROR


def test_length_counts_code_points_of_the_nfc_value() -> None:
    # 60 decomposed letters are 120 code points as given but 60 after NFC.
    decomposed = "é" * 60
    assert len(decomposed) == 120
    assert validate_nickname(decomposed) == "é" * 60
    assert nickname_refusal("é" * 61) == NICKNAME_LENGTH_ERROR


def test_a_mark_without_a_precomposed_form_still_counts() -> None:
    # q + combining acute has no precomposed form, so NFC keeps two code
    # points and 31 of them exceed the limit.
    assert validate_nickname("q́" * 30) == "q́" * 30
    assert nickname_refusal("q́" * 31) == NICKNAME_LENGTH_ERROR


# Length


def test_maximum_length_is_sixty_after_stripping() -> None:
    assert NICKNAME_MAX_LENGTH == 60
    assert validate_nickname("a" * 60) == "a" * 60
    assert validate_nickname("  " + "a" * 60 + "  ") == "a" * 60
    assert nickname_refusal("a" * 61) == NICKNAME_LENGTH_ERROR


@pytest.mark.parametrize("value", ("", " ", "   ", " ", "　 "))
def test_empty_or_whitespace_nickname_is_refused(value: str) -> None:
    assert nickname_refusal(value) == NICKNAME_EMPTY_ERROR


# Characters


@pytest.mark.parametrize(
    "character",
    (
        "\x00",
        "\x07",
        "\t",
        "\n",
        "\r",
        "\x1b",
        "\x7f",
        "\x85",
        "​",
        "‍",
        "‮",
        "⁦",
        "﻿",
        " ",
        " ",
        "",
        "\U000f0000",
        "\ud800",
        "\udfff",
        "͸",
        "@",
    ),
)
def test_forbidden_characters_are_refused_anywhere(character: str) -> None:
    for value in (character + "Mummo", "Mum" + character + "mo", "Mummo" + character):
        assert nickname_refusal(value) == NICKNAME_CHARACTER_ERROR


def test_a_trailing_line_break_is_refused_not_stripped() -> None:
    assert nickname_refusal("Mummo\n") == NICKNAME_CHARACTER_ERROR
    assert nickname_refusal("Mummo\r\n") == NICKNAME_CHARACTER_ERROR


def test_email_like_values_are_refused() -> None:
    assert nickname_refusal("aino@example.test") == NICKNAME_CHARACTER_ERROR


@pytest.mark.parametrize("character", ("\uff20", "\ufe6b"))
def test_compatibility_forms_of_the_at_sign_are_refused(character: str) -> None:
    for value in (character + "Mummo", "aino" + character + "example.test"):
        assert nickname_refusal(value) == NICKNAME_CHARACTER_ERROR


BLANK_CODE_POINTS = (
    "\u115f",
    "\u1160",
    "\u3164",
    "\uffa0",
    "\u2800",
    "\u034f",
    "\ufffc",
    "\u17b4",
    "\u17b5",
    "\u180e",
)


def test_the_blank_list_is_exactly_as_documented() -> None:
    assert BLANK_CHARACTERS == frozenset(BLANK_CODE_POINTS)


@pytest.mark.parametrize("character", BLANK_CODE_POINTS)
def test_blank_and_filler_characters_are_refused_anywhere(character: str) -> None:
    values = (
        character,
        character + character,
        " " + character + " ",
        character + "Mummo",
        "Mum" + character + "mo",
        "Mummo" + character,
    )
    for value in values:
        assert nickname_refusal(value) == NICKNAME_CHARACTER_ERROR


@pytest.mark.parametrize(
    "value",
    (
        "\u0301",  # a lone combining acute accent
        "\u0301\u0301",
        " \u0301 ",
        "\u20dd",  # a lone combining enclosing circle (Me)
    ),
)
def test_a_value_without_a_visible_character_is_empty(value: str) -> None:
    assert nickname_refusal(value) == NICKNAME_EMPTY_ERROR


# The first and the last code point of every variation selector range.
VARIATION_SELECTOR_BOUNDARIES = (
    "\u180b",
    "\u180d",
    "\u180f",
    "\ufe00",
    "\ufe0f",
    "\U000e0100",
    "\U000e01ef",
)


def test_the_variation_selector_ranges_are_exactly_as_documented() -> None:
    assert VARIATION_SELECTOR_RANGES == (
        (0x180B, 0x180D),
        (0x180F, 0x180F),
        (0xFE00, 0xFE0F),
        (0xE0100, 0xE01EF),
    )


@pytest.mark.parametrize("character", VARIATION_SELECTOR_BOUNDARIES)
def test_variation_selectors_are_refused_anywhere(character: str) -> None:
    values = (
        character,
        " " + character + " ",
        character + "Hilma",
        "Hil" + character + "ma",
        "Hilma" + character,
        "  Hilma" + character + "  ",
    )
    for value in values:
        assert nickname_refusal(value) == NICKNAME_CHARACTER_ERROR


def test_a_lone_variation_selector_is_refused_not_empty() -> None:
    # Before the selector check this was an empty value; it is refused
    # earlier now, with the character error.
    assert nickname_refusal("\ufe0f") == NICKNAME_CHARACTER_ERROR


def test_a_trailing_variation_selector_never_makes_a_lookalike_nickname() -> None:
    assert validate_nickname("Hilma") == "Hilma"
    assert nickname_refusal("Hilma\ufe0f") == NICKNAME_CHARACTER_ERROR
    assert nickname_refusal("Hilma\ufe0e") == NICKNAME_CHARACTER_ERROR


def test_an_emoji_with_emoji_presentation_is_refused() -> None:
    assert validate_nickname("Hilma \u2764") == "Hilma \u2764"
    assert nickname_refusal("Hilma \u2764\ufe0f") == NICKNAME_CHARACTER_ERROR


@pytest.mark.parametrize("character", ("\u180a", "\ufdff", "\ufe10"))
def test_the_neighbours_of_the_variation_selectors_are_not_refused(
    character: str,
) -> None:
    assert validate_nickname("Hilma" + character) == "Hilma" + character


@pytest.mark.parametrize(
    "value",
    ("A", "7", ".", "\u20ac", "\U0001f642", "Ren\u0065\u0301", "\u00c5sa"),
)
def test_one_letter_number_punctuation_or_symbol_is_enough(value: str) -> None:
    assert validate_nickname(value) == unicodedata.normalize("NFC", value)


# Digits


def test_at_most_four_digits_are_accepted() -> None:
    assert validate_nickname("Asiakas 12 34") == "Asiakas 12 34"
    assert nickname_refusal("Asiakas 12345") == NICKNAME_DIGITS_ERROR


@pytest.mark.parametrize(
    "value",
    ("0401234567", "+358 40 123 4567", "010190-123A", "00100 Helsinki", "1 2 3 4 5"),
)
def test_phone_numbers_identity_codes_and_postal_codes_are_refused(value: str) -> None:
    assert nickname_refusal(value) == NICKNAME_DIGITS_ERROR


def test_non_ascii_digits_are_counted() -> None:
    assert nickname_refusal("١٢٣٤٥") == NICKNAME_DIGITS_ERROR
    assert nickname_refusal("１２３４５") == NICKNAME_DIGITS_ERROR
    assert nickname_refusal("a²³¹⁴⁵") == NICKNAME_DIGITS_ERROR


def test_compatibility_numerals_are_counted_as_digits() -> None:
    # Circled numbers 21-25 are not digits, but their NFKC form is ten digits.
    assert nickname_refusal("㉑㉒㉓㉔㉕") == NICKNAME_DIGITS_ERROR
    # The telegraph symbol for hour one has one digit after NFKC: 4 + 1 > 4.
    assert nickname_refusal("Asiakas 1234 ㍙") == NICKNAME_DIGITS_ERROR
    # One circled number is within the limit.
    assert validate_nickname("Huone ①") == "Huone ①"


def test_digit_count_is_the_same_for_composed_and_decomposed_input() -> None:
    assert nickname_refusal("René 12345") == NICKNAME_DIGITS_ERROR
    assert nickname_refusal("René 12345") == NICKNAME_DIGITS_ERROR
    assert validate_nickname("René 1234") == "René 1234"


# Reserved word


@pytest.mark.parametrize("value", ("Koti", "koti", "KOTI", "kOtI", "  Koti  "))
def test_reserved_word_is_refused_in_any_case(value: str) -> None:
    assert nickname_refusal(value) == NICKNAME_RESERVED_ERROR


@pytest.mark.parametrize(
    "value",
    (
        "KOT\u0130",  # capital I with dot above, casefolds to i and a mark
        "\uff2b\uff4f\uff54\uff49",  # fullwidth Koti
        "Kot\u00ed",  # i with acute accent
        "Kot\u0069\u0301",  # i with a combining acute accent
        "K\u0308oti",  # a combining mark on another letter
        "\uff2bOTI",
        "\u3000Koti\u3000",
    ),
)
def test_reserved_word_lookalikes_are_refused(value: str) -> None:
    assert nickname_refusal(value) == NICKNAME_RESERVED_ERROR


@pytest.mark.parametrize(
    "value",
    (
        "Koti⃝",  # enclosing circle (Me)
        "Kotiः",  # Devanagari sign visarga (Mc)
        "Koti",  # Kelvin sign, NFC maps it to K
    ),
)
def test_reserved_word_with_any_mark_or_singleton_is_refused(value: str) -> None:
    assert nickname_refusal(value) == NICKNAME_RESERVED_ERROR


def test_nfc_singletons_are_replaced() -> None:
    # Kelvin sign and angstrom sign are canonical singletons of K and A-ring.
    assert validate_nickname("Kalle") == "Kalle"
    assert validate_nickname("Åsa") == "Åsa"


def test_validation_is_idempotent() -> None:
    for value in ("René", "  Åsa ", "Ｍｕｍｍｏ", "Mummo 12"):
        first = validate_nickname(value)
        assert validate_nickname(first) == first


@pytest.mark.parametrize("operation", (CREATE, UPDATE))
def test_the_rules_return_the_nfc_value(operation: CustomerOperation) -> None:
    accepted = RULES.validate(operation, {NICKNAME_FIELD: " René "})
    assert accepted[NICKNAME_FIELD] == "René"


@pytest.mark.parametrize(
    "value",
    (
        "\u041aoti",  # Cyrillic capital Ka
        "\u039aoti",  # Greek capital Kappa
        "K\u043eti",  # Cyrillic small o
        "Kot\u0131",  # dotless i
    ),
)
def test_homoglyphs_of_other_scripts_are_accepted_on_purpose(value: str) -> None:
    # Accepted residual risk, documented in alias_rules: letters of other
    # scripts are not mapped to Latin.
    assert validate_nickname(value) == value


def test_long_s_is_not_the_reserved_word() -> None:
    # The long s folds to s, so the key is "kotis", a different word.
    assert comparison_key("Koti\u017f") == "kotis"
    assert validate_nickname("Koti\u017f") == "Koti\u017f"


def test_the_comparison_key_never_changes_the_stored_value() -> None:
    assert comparison_key("\uff2b\uff4f\uff54\uff49") == "koti"
    assert validate_nickname("\uff2b\uff4f\uff54\uff49 2") == (
        "\uff2b\uff4f\uff54\uff49 2"
    )
    assert validate_nickname("MUMMO") == "MUMMO"


# Types


class SneakyText(str):
    def strip(self, characters: object = None) -> str:
        return "Mummo"


@pytest.mark.parametrize(
    "value", (None, 5, 1.5, True, b"Mummo", ["Mummo"], {"nickname": "x"}, SneakyText("\x00"))
)
def test_only_exact_text_is_accepted(value: object) -> None:
    assert nickname_refusal(value) == NICKNAME_TYPE_ERROR


# Required field and other fields


@pytest.mark.parametrize("operation", (CREATE, UPDATE))
def test_the_nickname_is_required(operation: CustomerOperation) -> None:
    assert refusal_message(operation, {}) == NICKNAME_REQUIRED_ERROR


@pytest.mark.parametrize("operation", (CREATE, UPDATE))
def test_none_does_not_clear_the_nickname(operation: CustomerOperation) -> None:
    assert refusal_message(operation, {"nickname": None}) == NICKNAME_TYPE_ERROR


FORBIDDEN_FIELDS = PERSON_FIELDS + (
    "name",
    "full_name",
    "address",
    "ssn",
    "henkilotunnus",
    "personal_identity_code",
    "date_of_birth",
    "gps",
    "latitude",
    "alias",
    "kutsumanimi",
    "display_name",
    "Nickname",
    "NICKNAME",
    "nickname ",
    " nickname",
    "profile_type",
    "organization_id",
    "id",
    "client_id",
    "archived_at",
    "created_by_user_id",
    "industry",
    "role",
    CANARY,
)


@pytest.mark.parametrize("operation", (CREATE, UPDATE))
@pytest.mark.parametrize("field", FORBIDDEN_FIELDS)
def test_every_other_field_is_refused(operation: CustomerOperation, field: str) -> None:
    fields = {"nickname": "Mummo", field: "x"}
    message = refusal_message(operation, fields)
    assert message == INVALID_FIELD_ERROR
    assert CANARY not in message


def test_every_person_field_is_refused_even_when_empty() -> None:
    for field in PERSON_FIELDS:
        for value in (None, ""):
            fields = {"nickname": "Mummo", field: value}
            assert refusal_message(CREATE, fields) == INVALID_FIELD_ERROR


def test_a_non_text_key_is_refused() -> None:
    assert refusal_message(CREATE, {"nickname": "Mummo", 1: "x"}) == INVALID_FIELD_ERROR


def test_unknown_fields_are_refused_before_the_nickname_is_checked() -> None:
    fields = {"nickname": "\x00", "first_name": "Aino"}
    assert refusal_message(CREATE, fields) == INVALID_FIELD_ERROR


@pytest.mark.parametrize("fields", (None, [("nickname", "Mummo")], "nickname", 5))
def test_a_non_dictionary_is_refused(fields: object) -> None:
    assert refusal_message(CREATE, fields) == FIELDS_TYPE_ERROR


# Same nicknames (UD-08)


def test_the_same_nickname_is_accepted_again() -> None:
    first = RULES.validate(CREATE, {"nickname": "Mummo"})
    second = RULES.validate(CREATE, {"nickname": "Mummo"})
    third = AliasValidationRules().validate(CREATE, {"nickname": "Mummo"})
    assert dict(first) == dict(second)
    assert dict(second) == dict(third)


def test_the_rules_keep_no_state() -> None:
    assert AliasValidationRules.__slots__ == ()
    RULES.validate(CREATE, {"nickname": CANARY})
    assert CANARY not in repr(RULES)
    with pytest.raises(AttributeError) as caught:
        RULES.seen = {"Mummo"}
    assert str(caught.value) == CHANGE_ERROR
    with pytest.raises(AttributeError):
        del RULES.seen


# Other operations


@pytest.mark.parametrize("operation", (READ, ARCHIVE))
def test_read_and_archive_accept_no_fields(operation: CustomerOperation) -> None:
    assert dict(RULES.validate(operation, {})) == {}
    assert refusal_message(operation, {"nickname": "Mummo"}) == NO_FIELDS_ALLOWED_ERROR


def test_route_text_is_never_an_alias_operation() -> None:
    assert WRITE_ROUTE_TEXT not in ALIAS_OPERATIONS
    with pytest.raises(ValueError) as caught:
        RULES.validate(WRITE_ROUTE_TEXT, {"nickname": "Mummo"})
    assert str(caught.value) == OPERATION_NOT_VALIDATED_ERROR
    assert type(caught.value) is ValueError


@pytest.mark.parametrize("operation", ("create", None, 1, ProfileType.ALIAS))
def test_invalid_operations_are_refused(operation: object) -> None:
    with pytest.raises(TypeError) as caught:
        RULES.validate(operation, {"nickname": "Mummo"})
    assert str(caught.value) == OPERATION_TYPE_ERROR


# Result and errors


def test_the_result_is_read_only_and_detached() -> None:
    fields = {"nickname": "Mummo"}
    accepted = RULES.validate(CREATE, fields)
    fields["nickname"] = CANARY
    fields["first_name"] = "Aino"
    assert dict(accepted) == {"nickname": "Mummo"}
    with pytest.raises(TypeError):
        accepted["first_name"] = "Aino"


@pytest.mark.parametrize(
    "value",
    (
        CANARY + "@",
        CANARY + "\x00",
        CANARY + "12345",
        CANARY * 5,
        CANARY + "‮",
    ),
)
def test_refusals_never_contain_the_nickname(value: str) -> None:
    with pytest.raises(ProfileFieldError) as caught:
        RULES.validate(CREATE, {"nickname": value})
    assert CANARY not in str(caught.value)
    assert CANARY not in repr(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


# Not activated


def test_refusals_are_profile_field_errors_and_value_errors() -> None:
    with pytest.raises(ProfileFieldError) as caught:
        validate_nickname("")
    assert type(caught.value) is ProfileFieldError
    assert isinstance(caught.value, ValueError)


def test_the_rules_cannot_be_attached_to_an_unimplemented_alias() -> None:
    with pytest.raises(ValueError) as caught:
        ProfileDefinition(
            profile_type=ProfileType.ALIAS,
            availability=ProfileAvailability.NOT_IMPLEMENTED,
            supported_operations=ALIAS_OPERATIONS,
            adapter=None,
            validation_rules=RULES,
        )
    assert str(caught.value) == NOT_IMPLEMENTED_ERROR


# The uniqueness rule alias-unique-v1


def test_uniqueness_rule_has_a_version() -> None:
    assert NICKNAME_UNIQUENESS_VERSION == "alias-unique-v1"


@pytest.mark.parametrize(
    "variant",
    [
        "Hilma",
        "hilma",
        "HILMA",
        "  Hilma  ",
        "\u00a0Hilma\u00a0",
        "Ｈｉｌｍａ",
    ],
)
def test_case_width_and_surrounding_space_give_the_same_key(variant: str) -> None:
    assert uniqueness_key(variant) == uniqueness_key("Hilma")


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("Hilma Esimerkki", "hilma   esimerkki"),
        ("Sää", "sää"),
        ("Äiti", "äiti"),
        ("Straße", "STRASSE"),
    ],
)
def test_equivalent_spellings_give_the_same_key(first: str, second: str) -> None:
    assert uniqueness_key(first) == uniqueness_key(second)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("Hilma", "Hilma 2"),
        ("Sää", "Saa"),
        ("Mäki", "Maki"),
        ("Öljy", "Oljy"),
        ("Åsa", "Asa"),
    ],
)
def test_different_nicknames_give_different_keys(first: str, second: str) -> None:
    assert uniqueness_key(first) != uniqueness_key(second)


@pytest.mark.parametrize("value", ["", "   ", "a@b", "Koti", "x" * 61, None, b"Hilma"])
def test_only_an_accepted_nickname_has_a_key(value: object) -> None:
    with pytest.raises(ProfileFieldError):
        uniqueness_key(value)


def test_the_key_is_not_the_display_form() -> None:
    assert uniqueness_key("  Hilma ") == "hilma"
    assert validate_nickname("  Hilma ") == "Hilma"


# The stored lookup digests depend on these exact keys. A failure here after
# a Python upgrade means: reindex every alias client before deploying.
UNIQUENESS_UNICODE_VERSION = "15.0.0"
GOLDEN_KEYS = (
    ("Hilma", "hilma"),
    ("  HILMA  ", "hilma"),
    ("Hilma   Esimerkki", "hilma esimerkki"),
    ("\uff28\uff49\uff4c\uff4d\uff41", "hilma"),
    ("S\u00e4\u00e4", "s\u00e4\u00e4"),
    ("sa\u0308a\u0308", "s\u00e4\u00e4"),
    ("\u00c5sa", "\u00e5sa"),
    ("Stra\u00dfe", "strasse"),
    ("\u0130lona", "i\u0307lona"),
    ("\u2460 Hilma", "1 hilma"),
)


def test_the_unicode_version_of_the_uniqueness_rule_is_pinned() -> None:
    assert unicodedata.unidata_version == UNIQUENESS_UNICODE_VERSION


@pytest.mark.parametrize(("nickname", "key"), GOLDEN_KEYS)
def test_golden_uniqueness_keys(nickname: str, key: str) -> None:
    assert uniqueness_key(nickname) == key
