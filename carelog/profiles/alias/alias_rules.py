"""The validation rules of the alias profile (Kutsumanimimalli).

An alias customer has only an internal id and a nickname (UI term
Kutsumanimi). These rules check the nickname. They do not store or encrypt
it: the storage contract belongs to SEC-V1-05 (OD-A-21). The alias profile
stays NOT_IMPLEMENTED in the runtime registry until that contract exists,
even though its rules and its adapter (adapter.py) do.

Input rules of the nickname (PRIV-01 document 03 section 5.1, kept in force by
PRIV-PROF-007 of document 20):

    - the field is required on CREATE and UPDATE and must be an exact str
    - NUL, control, format, unassigned, private use and surrogate characters
      and line or paragraph separators are refused, before anything is
      stripped
    - the known blank and filler characters of BLANK_CHARACTERS are refused
      anywhere, because they look empty but are letters, symbols or marks
    - the invisible variation selectors of VARIATION_SELECTOR_RANGES are
      refused anywhere, so "Hilma" and "Hilma" followed by U+FE0F can never
      be two nicknames that look the same; as a result an emoji written
      with U+FE0F (emoji presentation) is refused too
    - the character @ is refused, also in its compatibility forms, for
      example the fullwidth and the small commercial at
    - the value is normalized to Unicode NFC (PROFILE-03C decision,
      10.12.2026); the stored and returned nickname is always the NFC form
    - leading and trailing whitespace is stripped after the normalization
      (the common text rule of document 03 section 4); nothing else is
      changed
    - after stripping: at least one visible character, which is a character
      of a general category that starts with L (letter), N (number),
      P (punctuation) or S (symbol). A value of only whitespace or only
      combining marks counts as empty.
    - after stripping: 1 to 60 characters, counted as Unicode code points of
      the NFC value
    - at most 4 digit characters, counted both in the NFC value and in its
      NFKC form (so circled or other compatibility numerals count too), to
      make a phone number, a personal identity code or a postal code harder
      to type. A vulgar fraction counts as its component digits after NFKC.
      Numerals that are not digits even after NFKC, such as roman numerals,
      are not counted (accepted residual risk).
    - the reserved word Koti is refused in any letter case and form

These rules reduce accidental identifiers. They are no guarantee: a user can
still type a real name, and the nickname is personal data.

Comparison key. The reserved word and the character @ are checked against a
comparison key, never against the stored value: NFKC, then casefold, then NFKD
with every mark (categories Mn, Mc and Me) removed, then surrounding whitespace
stripped. So "KOTİ", fullwidth "Ｋｏｔｉ" and "Kotí" are refused like "Koti".
The key is used only for these checks and is never stored or returned.

Accepted residual risk: letters of other scripts that only look like Latin
letters (homoglyphs), for example a Cyrillic or Greek letter in "Кoti", or
the dotless i in "Kotı", are not mapped to Latin and are accepted. The
nickname is a free text label and not a security identifier, so this only
lets a user type a lookalike of the reserved word on purpose. A nickname may
also start with a combining mark after stripping; it is stored as given and
the user interface renders it.

Order of the checks: (1) exact str type and a raw input of at most
NICKNAME_MAX_INPUT_LENGTH code points; (2) forbidden categories, blank
characters, variation selectors and @ on the raw input, so nothing is
hidden by a later step;
(3) @ on the comparison key; (4) NFC normalization; (5) stripping;
(6) visible character, length and digits on the stripped NFC value;
(7) reserved word on the comparison key. NFC is a canonical normalization:
it composes "Rene" + combining acute into one code point but keeps
compatibility forms such as fullwidth letters as given. So a composed and a
decomposed spelling are stored identically and have the same length. The
comparison key (NFKC, casefold, no marks) is a separate value and is never
stored as the nickname.

Unicode version: the category checks use the Unicode database of the running
Python (unicodedata.unidata_version). A character that is unassigned (Cn) in
one version can be assigned in a later one, and a character can move between
categories, so the accepted set can change with a Python upgrade. The explicit
BLANK_CHARACTERS list does not depend on the version.

Two clients of one organization may not have the same nickname (owner
decision of PROFILE-ALIAS-02, which replaces UD-08): uniqueness_key() below
decides what "the same" means, and the database enforces it on the keyed
lookup digest. The nickname is still no identifier of a customer and no
permission identifier: the internal client id identifies the customer.

Every other field is refused, including every person field (names, contact
details, address, distance), so no personal field can be assigned to an alias
customer. A refusal raises ProfileFieldError (carelog/profiles/errors.py),
which the future service gate (I-07) translates into InputValidationError.
Error messages are fixed and never contain the nickname.
"""

import unicodedata
from collections.abc import Mapping
from types import MappingProxyType
from typing import NoReturn

from carelog.profiles.errors import ProfileFieldError
from carelog.profiles.profile_types import CustomerOperation

# The API and storage field name of the nickname (PROFILE-03C decision,
# 10.12.2026). UI term: Kutsumanimi.
NICKNAME_FIELD = "nickname"

# The version of the uniqueness rule below. It is part of the input of the
# lookup digest, so a later rule can never produce a digest that collides
# with one of this rule. Changing the rule needs a reindex of every alias
# client (a migration), never an edit of this version.
NICKNAME_UNIQUENESS_VERSION = "alias-unique-v1"
NICKNAME_NORMALIZATION_FORM = "NFC"
ALIAS_FIELDS = (NICKNAME_FIELD,)

NICKNAME_MAX_LENGTH = 60
# The longest raw input that is looked at. The checks below read every
# character several times and NFC reorders runs of combining marks, so an
# unbounded input could use much processor time. The bound leaves room for a
# decomposed spelling and surrounding whitespace of a 60 character nickname.
NICKNAME_MAX_INPUT_LENGTH = 512
NICKNAME_MAX_DIGITS = 4
NICKNAME_RESERVED_WORD = "koti"
NICKNAME_FORBIDDEN_CHARACTERS = ("@",)

# Unicode general categories that a nickname may never contain:
# Cc control, Cf format (for example bidirectional overrides and zero width
# characters), Cn unassigned, Co private use, Cs surrogate, Zl line separator
# and Zp paragraph separator.
FORBIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Cn", "Co", "Cs", "Zl", "Zp"})

# Known blank and filler characters that are not in a forbidden category but
# look empty: Hangul fillers (Lo), the braille blank and the object
# replacement character (So), the combining grapheme joiner and the Khmer
# inherent vowels (Mn), and the Mongolian vowel separator (Cf in current
# Unicode, Zs in older versions). They are refused anywhere in a nickname.
BLANK_CHARACTERS = frozenset(
    {
        "\u034f",  # COMBINING GRAPHEME JOINER
        "\u115f",  # HANGUL CHOSEONG FILLER
        "\u1160",  # HANGUL JUNGSEONG FILLER
        "\u17b4",  # KHMER VOWEL INHERENT AQ
        "\u17b5",  # KHMER VOWEL INHERENT AA
        "\u180e",  # MONGOLIAN VOWEL SEPARATOR
        "\u2800",  # BRAILLE PATTERN BLANK
        "\u3164",  # HANGUL FILLER
        "\uffa0",  # HALFWIDTH HANGUL FILLER
        "\ufffc",  # OBJECT REPLACEMENT CHARACTER
    }
)

# The invisible variation selectors (Mn), as inclusive ranges of code points:
# the Mongolian free variation selectors, the variation selectors and the
# variation selectors supplement. They only change how the character before
# them is drawn, so a nickname with one would look the same as one without.
# They are refused anywhere in a nickname; the uniqueness rule is unchanged.
VARIATION_SELECTOR_RANGES = (
    (0x180B, 0x180D),  # MONGOLIAN FREE VARIATION SELECTOR ONE..THREE
    (0x180F, 0x180F),  # MONGOLIAN FREE VARIATION SELECTOR FOUR
    (0xFE00, 0xFE0F),  # VARIATION SELECTOR-1..16
    (0xE0100, 0xE01EF),  # VARIATION SELECTOR-17..256
)

# The first letter of the general categories of a visible character: letter,
# number, punctuation and symbol.
VISIBLE_CATEGORY_PREFIXES = ("L", "N", "P", "S")

# Error messages are fixed so that input values never appear in them.
INVALID_FIELD_ERROR = "Invalid client field"
FIELDS_TYPE_ERROR = "Fields must be a dictionary"
NICKNAME_REQUIRED_ERROR = "Nickname is required"
NICKNAME_TYPE_ERROR = "Nickname must be a string"
NICKNAME_CHARACTER_ERROR = "Nickname contains a character that is not allowed"
NICKNAME_EMPTY_ERROR = "Nickname cannot be empty"
NICKNAME_LENGTH_ERROR = "Nickname cannot exceed 60 characters"
NICKNAME_DIGITS_ERROR = "Nickname cannot contain more than 4 digits"
NICKNAME_RESERVED_ERROR = "Nickname is a reserved word"
NO_FIELDS_ALLOWED_ERROR = "This operation accepts no client fields"
OPERATION_TYPE_ERROR = "operation must be CustomerOperation"
OPERATION_NOT_VALIDATED_ERROR = "operation is not validated by the alias rules"
CHANGE_ERROR = "alias profile objects cannot be changed"


def _refuse(message: str) -> NoReturn:
    raise ProfileFieldError(message)


def comparison_key(value: str) -> str:
    """Return the key that the reserved word and @ checks compare.

    NFKC, casefold, NFKD without marks (every category M: Mn, Mc, Me),
    stripped. The key is only compared and is never stored.
    """
    folded = unicodedata.normalize("NFKC", value).casefold()
    decomposed = unicodedata.normalize("NFKD", folded)
    kept = []
    for character in decomposed:
        if not unicodedata.category(character).startswith("M"):
            kept.append(character)
    return "".join(kept).strip()


def _is_variation_selector(character: str) -> bool:
    code_point = ord(character)
    for first, last in VARIATION_SELECTOR_RANGES:
        if first <= code_point <= last:
            return True
    return False


def _has_visible_character(value: str) -> bool:
    for character in value:
        if character in BLANK_CHARACTERS:
            continue
        category = unicodedata.category(character)
        if category[0] in VISIBLE_CATEGORY_PREFIXES:
            return True
    return False


def _count_digits(value: str) -> int:
    digit_count = 0
    for character in value:
        if character.isdigit():
            digit_count = digit_count + 1
    return digit_count


def validate_nickname(value: object) -> str:
    """Return the accepted nickname in NFC, stripped of surrounding whitespace."""
    if type(value) is not str:
        _refuse(NICKNAME_TYPE_ERROR)

    if len(value) > NICKNAME_MAX_INPUT_LENGTH:
        _refuse(NICKNAME_LENGTH_ERROR)

    for character in value:
        if unicodedata.category(character) in FORBIDDEN_CATEGORIES:
            _refuse(NICKNAME_CHARACTER_ERROR)
        if character in BLANK_CHARACTERS:
            _refuse(NICKNAME_CHARACTER_ERROR)
        if _is_variation_selector(character):
            _refuse(NICKNAME_CHARACTER_ERROR)
        if character in NICKNAME_FORBIDDEN_CHARACTERS:
            _refuse(NICKNAME_CHARACTER_ERROR)

    key = comparison_key(value)
    for forbidden in NICKNAME_FORBIDDEN_CHARACTERS:
        if forbidden in key:
            _refuse(NICKNAME_CHARACTER_ERROR)

    # The stored form is NFC; the checks below run on that form.
    nickname = unicodedata.normalize(NICKNAME_NORMALIZATION_FORM, value).strip()

    if not _has_visible_character(nickname):
        _refuse(NICKNAME_EMPTY_ERROR)

    if len(nickname) > NICKNAME_MAX_LENGTH:
        _refuse(NICKNAME_LENGTH_ERROR)

    # Digits are counted in the NFC value and in its NFKC form, so that
    # compatibility numerals such as circled numbers cannot hide a phone
    # number. The larger count decides.
    if _count_digits(nickname) > NICKNAME_MAX_DIGITS:
        _refuse(NICKNAME_DIGITS_ERROR)
    if _count_digits(unicodedata.normalize("NFKC", nickname)) > NICKNAME_MAX_DIGITS:
        _refuse(NICKNAME_DIGITS_ERROR)

    if key == NICKNAME_RESERVED_WORD:
        _refuse(NICKNAME_RESERVED_ERROR)

    return nickname


def uniqueness_key(nickname: object) -> str:
    """Return the value that decides whether two nicknames are the same.

    Rule alias-unique-v1, the only one (the backend is authoritative; no other
    layer computes it). The input must be an accepted nickname, the output of
    validate_nickname: NFKC, then Unicode case folding, then NFKC again
    (folding can leave a sequence that is not normalized), then surrounding
    whitespace stripped and every inner run of whitespace made one space.

    Marks are kept, so the Finnish letters stay letters of their own:
    "Hilma", "hilma", " HILMA " and the fullwidth "Ｈｉｌｍａ" are the same,
    "Sää" and "Saa" are not. "Hilma" and "Hilma 2" are different.

    The key is personal data. It is only the input of the keyed lookup digest
    and is never stored, logged or returned.

    NFKC and case folding come from the Unicode database of the running
    Python. A Python upgrade with another Unicode version can change the key
    of a stored nickname, so its digest would no longer match and a duplicate
    could be stored. tests/profiles/test_alias_rules.py pins the version and
    golden keys: when they fail after an upgrade, every alias client of every
    organization must be reindexed (a migration) before the upgrade goes out.
    """
    accepted = validate_nickname(nickname)
    folded = unicodedata.normalize("NFKC", accepted).casefold()
    folded = unicodedata.normalize("NFKC", folded)
    return " ".join(folded.split())


def _copy_alias_fields(fields: object) -> dict:
    # Every key is checked before any value is validated, and a later change
    # to the mapping of the caller cannot change the result.
    if not isinstance(fields, dict):
        _refuse(FIELDS_TYPE_ERROR)
    copied = {}
    for name, value in fields.items():
        if type(name) is not str:
            _refuse(INVALID_FIELD_ERROR)
        if name not in ALIAS_FIELDS:
            _refuse(INVALID_FIELD_ERROR)
        copied[name] = value
    return copied


def _validate_nickname_fields(fields: object) -> dict:
    # CREATE and UPDATE: the nickname is the only field and it is required,
    # because an alias customer always has a nickname.
    copied = _copy_alias_fields(fields)
    if NICKNAME_FIELD not in copied:
        _refuse(NICKNAME_REQUIRED_ERROR)
    return {NICKNAME_FIELD: validate_nickname(copied[NICKNAME_FIELD])}


def _validate_no_fields(fields: object) -> dict:
    if not isinstance(fields, dict):
        _refuse(FIELDS_TYPE_ERROR)
    if len(fields) > 0:
        _refuse(NO_FIELDS_ALLOWED_ERROR)
    return {}


class AliasValidationRules:
    """Validates the fields of an alias customer for one operation. Stateless.

    CREATE, UPDATE  exactly the nickname field, which is required.
    READ, ARCHIVE   no fields; an empty mapping is returned.
    WRITE_ROUTE_TEXT is never an alias operation and is refused.
    """

    __slots__ = ()

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(CHANGE_ERROR)

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(CHANGE_ERROR)

    def validate(
        self, operation: CustomerOperation, fields: Mapping[str, object]
    ) -> Mapping[str, object]:
        """Return the accepted values as a read only mapping."""
        if type(operation) is not CustomerOperation:
            raise TypeError(OPERATION_TYPE_ERROR)

        if operation is CustomerOperation.CREATE:
            accepted = _validate_nickname_fields(fields)
        elif operation is CustomerOperation.UPDATE:
            accepted = _validate_nickname_fields(fields)
        elif operation is CustomerOperation.READ:
            accepted = _validate_no_fields(fields)
        elif operation is CustomerOperation.ARCHIVE:
            accepted = _validate_no_fields(fields)
        else:
            raise ValueError(OPERATION_NOT_VALIDATED_ERROR)

        return MappingProxyType(accepted)
