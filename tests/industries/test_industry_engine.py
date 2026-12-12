"""Tests for the industry engine building blocks (INDUSTRY-01).

They cover carelog.industries errors, industry types, definitions, the
registry and the standard definitions. The tests do not use the database, the
network or environment variables.
"""

import copy
import dataclasses
import pickle
import unicodedata
from types import MappingProxyType

import pytest

import carelog.industries.definitions as definitions_module
from carelog.industries.definitions import CAPABILITIES_ERROR
from carelog.industries.definitions import CAPABILITY_OF_ENABLED_DEFAULT
from carelog.industries.definitions import DEFAULT_CAPABILITY_ERROR
from carelog.industries.definitions import DEFAULT_KEY_ERROR
from carelog.industries.definitions import DEFAULT_VALUE_ERROR
from carelog.industries.definitions import DEFAULT_VALUE_TYPES
from carelog.industries.definitions import DEFAULTS_INCOMPLETE_ERROR
from carelog.industries.definitions import DEFAULTS_TYPE_ERROR
from carelog.industries.definitions import DISPLAY_NAME_ERROR
from carelog.industries.definitions import INDUSTRY_ID_ERROR
from carelog.industries.definitions import INTEGER_DEFAULT_BOUNDS
from carelog.industries.definitions import MAX_TEXT_LENGTH
from carelog.industries.definitions import MAX_VISIT_DURATION_MINUTES
from carelog.industries.definitions import MIN_VISIT_DURATION_MINUTES
from carelog.industries.definitions import REFUSED_CHARACTER_CATEGORIES
from carelog.industries.definitions import TERM_ERROR
from carelog.industries.definitions import TERMINOLOGY_INCOMPLETE_ERROR
from carelog.industries.definitions import TERMINOLOGY_TEXT_ERROR
from carelog.industries.definitions import TERMINOLOGY_TYPE_ERROR
from carelog.industries.definitions import IndustryDefinition
from carelog.industries.definitions import check_text
from carelog.industries.errors import INDUSTRY_DENIED_ERROR
from carelog.industries.errors import IndustryDenialReason
from carelog.industries.errors import IndustryDeniedError
from carelog.industries.immutability import REINITIALIZATION_ERROR
from carelog.industries.industry_types import IndustryCapability
from carelog.industries.industry_types import IndustryDefaultKey
from carelog.industries.industry_types import IndustryId
from carelog.industries.industry_types import IndustryTerm
from carelog.industries.industry_types import parse_industry_id
from carelog.industries.registry import DEFINITION_TYPE_ERROR
from carelog.industries.registry import DEFINITIONS_EMPTY_ERROR
from carelog.industries.registry import DEFINITIONS_TYPE_ERROR
from carelog.industries.registry import DUPLICATE_DEFINITION_ERROR
from carelog.industries.registry import REGISTRY_CHANGE_ERROR
from carelog.industries.registry import REGISTRY_COPY_ERROR
from carelog.industries.registry import IndustryRegistry
from carelog.industries.standard import CLEANING_VISIT_DURATION_MINUTES
from carelog.industries.standard import STANDARD_VISIT_DURATION_MINUTES
from carelog.industries.standard import build_cleaning_definition
from carelog.industries.standard import build_home_assistance_definition
from carelog.industries.standard import build_other_definition
from carelog.industries.standard import build_standard_registry

HOME = IndustryId.HOME_ASSISTANCE
CLEANING = IndustryId.CLEANING
OTHER = IndustryId.OTHER
TRIP_ENABLED = IndustryDefaultKey.TRIP_LOGGING_ENABLED
DURATION = IndustryDefaultKey.VISIT_DURATION_MINUTES

# The canary is a synthetic input value that is easy to search for.
CANARY = "industrycanary-5d2f9b"


class HostileStr(str):
    """A str subclass that could change comparison or hashing."""

    def strip(self, chars: object = None) -> str:
        return "hostile"


class HostileDict(dict):
    """A dict subclass whose items could differ from what was checked."""

    def items(self) -> object:
        return []


class HostileFrozenset(frozenset):
    """A frozenset subclass that could change membership tests."""

    def __contains__(self, item: object) -> bool:
        return True


class HostileInt(int):
    """An int subclass that could change comparisons."""

    def __lt__(self, other: object) -> bool:
        return False


class HostileList(list):
    """A list subclass."""


def all_capabilities() -> frozenset:
    capabilities = set()
    for capability in IndustryCapability:
        capabilities.add(capability)
    return frozenset(capabilities)


def valid_terminology() -> dict:
    terminology = {}
    for term in IndustryTerm:
        terminology[term] = "sana " + term.name.lower()
    return terminology


def valid_defaults() -> dict:
    return {TRIP_ENABLED: False, DURATION: 60}


def definition_arguments() -> dict:
    return {
        "industry_id": OTHER,
        "display_name": "Testitoimiala",
        "terminology": valid_terminology(),
        "capabilities": all_capabilities(),
        "defaults": valid_defaults(),
    }


def make_definition(changes: dict) -> IndustryDefinition:
    arguments = definition_arguments()
    for name in changes:
        arguments[name] = changes[name]
    return IndustryDefinition(**arguments)


def assert_fixed_error(error: BaseException, message: str) -> None:
    assert str(error) == message
    assert error.args == (message,)
    assert CANARY not in str(error)
    assert CANARY not in repr(error)


def assert_definition_refused(
    changes: dict, error_type: type, message: str
) -> None:
    with pytest.raises(error_type) as caught:
        make_definition(changes)
    assert type(caught.value) is error_type
    assert_fixed_error(caught.value, message)


def assert_denied(caught: pytest.ExceptionInfo, reason: IndustryDenialReason) -> None:
    assert type(caught.value) is IndustryDeniedError
    assert caught.value.reason is reason
    assert_fixed_error(caught.value, INDUSTRY_DENIED_ERROR)


def terminology_with(term: IndustryTerm, text: object) -> dict:
    terminology = valid_terminology()
    terminology[term] = text
    return terminology


def defaults_with(key: IndustryDefaultKey, value: object) -> dict:
    defaults = valid_defaults()
    defaults[key] = value
    return defaults


# Invalid text values. Each contains the canary where it can.
INVALID_TEXTS = [
    "",
    " ",
    "\t",
    " " + CANARY,
    CANARY + " ",
    CANARY + "\n",
    " " + CANARY,
    CANARY + "\x00",
    CANARY + "\x00x",
    CANARY + "\nx",
    CANARY + "\tx",
    CANARY + "\rx",
    CANARY + "\x1bx",
    CANARY + "\x7fx",
    CANARY + "​x",
    CANARY + " x",
    CANARY * 10,
    "a" * (MAX_TEXT_LENGTH + 1),
]
WRONG_TEXT_TYPES = [
    None,
    1,
    b"industrycanary-5d2f9b",
    ["industrycanary-5d2f9b"],
    HostileStr(CANARY),
    HostileStr("Kotiapupalvelu"),
]


# Errors


def test_denied_error_has_the_fixed_message_for_every_reason() -> None:
    for reason in IndustryDenialReason:
        error = IndustryDeniedError(reason)
        assert str(error) == INDUSTRY_DENIED_ERROR
        assert error.args == (INDUSTRY_DENIED_ERROR,)
        assert error.reason is reason


def test_denial_reasons_are_lower_snake_case_strings() -> None:
    names = []
    for reason in IndustryDenialReason:
        names.append(reason.name)
        assert type(reason.value) is str
        assert reason.value == reason.name.lower()
    assert sorted(names) == ["NOT_REGISTERED", "UNKNOWN_INDUSTRY"]


@pytest.mark.parametrize(
    "reason", ["unknown_industry", None, 1, IndustryId.OTHER, CANARY]
)
def test_denied_error_refuses_a_reason_of_another_type(reason: object) -> None:
    with pytest.raises(TypeError) as caught:
        IndustryDeniedError(reason)
    assert CANARY not in str(caught.value)


def test_denied_error_reason_is_read_only() -> None:
    error = IndustryDeniedError(IndustryDenialReason.UNKNOWN_INDUSTRY)
    with pytest.raises(AttributeError):
        error.reason = IndustryDenialReason.NOT_REGISTERED
    assert error.reason is IndustryDenialReason.UNKNOWN_INDUSTRY


def test_denied_error_survives_pickle_and_copy_with_its_reason() -> None:
    error = IndustryDeniedError(IndustryDenialReason.NOT_REGISTERED)
    copies = [
        pickle.loads(pickle.dumps(error)),
        copy.copy(error),
        copy.deepcopy(error),
    ]
    for copied in copies:
        assert type(copied) is IndustryDeniedError
        assert copied.reason is IndustryDenialReason.NOT_REGISTERED
        assert str(copied) == INDUSTRY_DENIED_ERROR


# Industry types


def test_industry_ids_have_exactly_the_stored_values() -> None:
    values = []
    for member in IndustryId:
        values.append(member.value)
        assert not isinstance(member, str)
    assert values == ["home_assistance", "cleaning", "other"]
    assert HOME != "home_assistance"
    assert OTHER != "other"


def test_closed_enums_are_plain_enums_with_exact_values() -> None:
    term_values = []
    for term in IndustryTerm:
        term_values.append(term.value)
        assert not isinstance(term, str)
    assert term_values == [
        "customer",
        "customers",
        "visit",
        "visits",
        "employee",
        "employees",
        "service",
        "services",
    ]
    capability_values = []
    for capability in IndustryCapability:
        capability_values.append(capability.value)
        assert not isinstance(capability, str)
    assert capability_values == [
        "visit_planning",
        "visit_logging",
        "trip_logging",
        "expense_tracking",
        "reporting",
    ]
    key_values = []
    for key in IndustryDefaultKey:
        key_values.append(key.value)
        assert not isinstance(key, str)
    assert key_values == ["trip_logging_enabled", "visit_duration_minutes"]


def test_every_enum_value_is_its_lower_case_name() -> None:
    enums = [IndustryId, IndustryTerm, IndustryCapability, IndustryDefaultKey]
    for enum_type in enums:
        for member in enum_type:
            assert type(member.value) is str
            assert member.value == member.name.lower()


def test_parse_industry_id_accepts_exact_values() -> None:
    assert parse_industry_id("home_assistance") is HOME
    assert parse_industry_id("cleaning") is CLEANING
    assert parse_industry_id("other") is OTHER


@pytest.mark.parametrize(
    "value",
    [
        "",
        " other",
        "other ",
        "other\n",
        "\tother",
        "OTHER",
        "Other",
        "HOME_ASSISTANCE",
        "Home_assistance",
        "home-assistance",
        "home assistance",
        "homeassistance",
        "kotiapupalvelu",
        "Kotiapupalvelu",
        "other\x00",
        "\x00other",
        "othe",
        "others",
        "generic",
        "unknown",
        "alias",
        "person",
        "admin",
        "worker",
        CANARY,
        None,
        0,
        1,
        True,
        b"other",
        bytearray(b"other"),
        ["other"],
        ("other",),
        {"other": "other"},
        HostileStr("other"),
        HostileStr("home_assistance"),
        IndustryId.OTHER,
        IndustryTerm.CUSTOMER,
    ],
)
def test_parse_industry_id_refuses_everything_else(value: object) -> None:
    with pytest.raises(IndustryDeniedError) as caught:
        parse_industry_id(value)
    assert_denied(caught, IndustryDenialReason.UNKNOWN_INDUSTRY)


def test_parse_industry_id_error_never_repeats_the_input() -> None:
    hostile_values = [CANARY, " " + CANARY, CANARY + "\x00", HostileStr(CANARY)]
    for value in hostile_values:
        with pytest.raises(IndustryDeniedError) as caught:
            parse_industry_id(value)
        assert_denied(caught, IndustryDenialReason.UNKNOWN_INDUSTRY)
        assert caught.value.__cause__ is None
        assert caught.value.__context__ is None


# Definitions: accepted values


def test_valid_definition_is_accepted_with_read_only_copies() -> None:
    definition = make_definition({})
    assert definition.industry_id is OTHER
    assert definition.display_name == "Testitoimiala"
    assert type(definition.terminology) is MappingProxyType
    assert type(definition.defaults) is MappingProxyType
    assert type(definition.capabilities) is frozenset
    assert dict(definition.terminology) == valid_terminology()
    assert dict(definition.defaults) == valid_defaults()


def test_definition_has_only_the_expected_fields() -> None:
    names = []
    for definition_field in dataclasses.fields(IndustryDefinition):
        names.append(definition_field.name)
    assert names == [
        "industry_id",
        "display_name",
        "terminology",
        "capabilities",
        "defaults",
    ]


def test_definition_orders_terms_and_defaults_by_enum_order() -> None:
    terminology = {}
    reversed_terms = list(IndustryTerm)
    reversed_terms.reverse()
    for term in reversed_terms:
        terminology[term] = "sana"
    defaults = {DURATION: 30, TRIP_ENABLED: False}
    definition = make_definition({"terminology": terminology, "defaults": defaults})
    assert list(definition.terminology) == list(IndustryTerm)
    assert list(definition.defaults) == list(IndustryDefaultKey)


@pytest.mark.parametrize(
    "text",
    ["a", "a" * MAX_TEXT_LENGTH, "Kotiapupalvelu", "Muu toimiala", "Ääkköset öö"],
)
def test_display_name_accepts_valid_text(text: str) -> None:
    definition = make_definition({"display_name": text})
    assert definition.display_name == text


def test_definition_accepts_a_read_only_view_and_copies_it() -> None:
    terminology = valid_terminology()
    defaults = valid_defaults()
    definition = make_definition(
        {
            "terminology": MappingProxyType(terminology),
            "defaults": MappingProxyType(defaults),
        }
    )
    terminology[IndustryTerm.CUSTOMER] = CANARY
    defaults[DURATION] = 15
    assert definition.term(IndustryTerm.CUSTOMER) == "sana customer"
    assert definition.default_value(DURATION) == 60


def test_caller_mutation_never_reaches_an_accepted_definition() -> None:
    terminology = valid_terminology()
    defaults = valid_defaults()
    definition = make_definition({"terminology": terminology, "defaults": defaults})
    terminology[IndustryTerm.CUSTOMER] = CANARY
    terminology.clear()
    defaults[TRIP_ENABLED] = True
    defaults[DURATION] = 15
    assert definition.term(IndustryTerm.CUSTOMER) == "sana customer"
    assert len(definition.terminology) == len(IndustryTerm)
    assert definition.default_value(TRIP_ENABLED) is False
    assert definition.default_value(DURATION) == 60


def test_definition_mappings_cannot_be_changed() -> None:
    definition = make_definition({})
    with pytest.raises(TypeError):
        definition.terminology[IndustryTerm.CUSTOMER] = CANARY
    with pytest.raises(TypeError):
        definition.defaults[TRIP_ENABLED] = True
    with pytest.raises(TypeError):
        del definition.terminology[IndustryTerm.CUSTOMER]
    with pytest.raises(AttributeError):
        definition.capabilities.add(IndustryCapability.REPORTING)
    assert definition.term(IndustryTerm.CUSTOMER) == "sana customer"


def test_definition_attributes_cannot_be_assigned_or_deleted() -> None:
    definition = make_definition({})
    with pytest.raises(dataclasses.FrozenInstanceError):
        definition.industry_id = HOME
    with pytest.raises(dataclasses.FrozenInstanceError):
        definition.terminology = {}
    with pytest.raises(dataclasses.FrozenInstanceError):
        definition.defaults = {}
    with pytest.raises(dataclasses.FrozenInstanceError):
        del definition.capabilities
    assert definition.industry_id is OTHER


def test_definition_refuses_a_second_init() -> None:
    definition = make_definition({})
    with pytest.raises(AttributeError) as caught:
        definition.__init__(
            industry_id=HOME,
            display_name=CANARY,
            terminology=valid_terminology(),
            capabilities=frozenset(),
            defaults=valid_defaults(),
        )
    assert str(caught.value) == REINITIALIZATION_ERROR
    assert CANARY not in str(caught.value)
    assert definition.industry_id is OTHER
    assert definition.display_name == "Testitoimiala"
    assert definition.capabilities == all_capabilities()


def test_replace_validates_the_new_definition() -> None:
    definition = make_definition({})
    changed = dataclasses.replace(definition, display_name="Uusi nimi")
    assert changed.display_name == "Uusi nimi"
    assert changed.terminology == definition.terminology
    with pytest.raises(ValueError) as caught:
        dataclasses.replace(definition, display_name=" " + CANARY)
    assert_fixed_error(caught.value, DISPLAY_NAME_ERROR)


# Text safety

# One refused character of each kind, with the Unicode category it must have.
REFUSED_CHARACTERS = [
    ("\x00", "Cc"),
    ("\x1b", "Cc"),
    ("\x7f", "Cc"),
    ("\x85", "Cc"),
    ("\u200b", "Cf"),
    ("\u200c", "Cf"),
    ("\u200d", "Cf"),
    ("\u2060", "Cf"),
    ("\ufeff", "Cf"),
    ("\u00ad", "Cf"),
    ("\u061c", "Cf"),
    ("\u200e", "Cf"),
    ("\u200f", "Cf"),
    ("\u202a", "Cf"),
    ("\u202e", "Cf"),
    ("\u2066", "Cf"),
    ("\u2069", "Cf"),
    ("\U000e0041", "Cf"),
    ("\ud800", "Cs"),
    ("\udfff", "Cs"),
    ("\ue000", "Co"),
    ("\U000f0000", "Co"),
    ("\u0378", "Cn"),
    ("\U000e0080", "Cn"),
]
# Separators other than the ASCII space are refused as well.
REFUSED_SEPARATORS = ["\u00a0", "\u2028", "\u2029", "\u3000"]
# Words of Finnish, Swedish, Sami, Russian and Greek. All are NFC.
ACCEPTED_WORDS = [
    "siivouskäynti",
    "Ääkköset öö",
    "työntekijä",
    "Åbo hemtjänst",
    "städning",
    "bálvalus",
    "čorgen ja đ ŋ ŧ ž",
    "Anárašgiella â",
    "уборка",
    "клиент",
    "καθαρισμός",
]
# Markup characters are plain text. The user interface must escape them.
MARKUP_TEXTS = [
    "<b>asiakas</b>",
    "<script>x</script>",
    "Siivous & kotiapu",
    '"lainaus"',
    "'heittomerkki'",
    "a > b < c",
]


def test_refused_characters_have_the_expected_categories() -> None:
    assert REFUSED_CHARACTER_CATEGORIES == frozenset(
        {"Cc", "Cf", "Cs", "Co", "Cn"}
    )
    categories = set()
    for character, category in REFUSED_CHARACTERS:
        assert unicodedata.category(character) == category
        categories.add(category)
    assert categories == set(REFUSED_CHARACTER_CATEGORIES)


@pytest.mark.parametrize("character, category", REFUSED_CHARACTERS)
def test_text_refuses_every_refused_category(character: str, category: str) -> None:
    texts = [CANARY + character + "x", character + CANARY, CANARY + character]
    for text in texts:
        with pytest.raises(ValueError) as caught:
            check_text(text, DISPLAY_NAME_ERROR)
        assert_fixed_error(caught.value, DISPLAY_NAME_ERROR)
        assert_definition_refused(
            {"display_name": text}, ValueError, DISPLAY_NAME_ERROR
        )
        assert_definition_refused(
            {"terminology": terminology_with(IndustryTerm.VISIT, text)},
            ValueError,
            TERMINOLOGY_TEXT_ERROR,
        )


def test_text_refuses_a_lone_surrogate_alone() -> None:
    for surrogate in ("\ud800", "\udbff", "\udc00", "\udfff"):
        assert_definition_refused(
            {"display_name": surrogate}, ValueError, DISPLAY_NAME_ERROR
        )


@pytest.mark.parametrize("separator", REFUSED_SEPARATORS)
def test_text_refuses_separators_other_than_the_ascii_space(separator: str) -> None:
    assert_definition_refused(
        {"display_name": CANARY + separator + "x"}, ValueError, DISPLAY_NAME_ERROR
    )


def test_text_refuses_decomposed_letters() -> None:
    decomposed = "a\u0308"
    assert unicodedata.normalize("NFD", "ä") == decomposed
    assert unicodedata.normalize("NFC", decomposed) == "ä"
    texts = [decomposed, CANARY + decomposed, "siivouska\u0308ynti"]
    for text in texts:
        assert_definition_refused(
            {"display_name": text}, ValueError, DISPLAY_NAME_ERROR
        )
        assert_definition_refused(
            {"terminology": terminology_with(IndustryTerm.CUSTOMER, text)},
            ValueError,
            TERMINOLOGY_TEXT_ERROR,
        )


@pytest.mark.parametrize("word", ACCEPTED_WORDS)
def test_text_accepts_letters_of_other_languages(word: str) -> None:
    assert unicodedata.is_normalized("NFC", word)
    check_text(word, DISPLAY_NAME_ERROR)
    definition = make_definition(
        {
            "display_name": word,
            "terminology": terminology_with(IndustryTerm.EMPLOYEE, word),
        }
    )
    assert definition.display_name == word
    assert definition.term(IndustryTerm.EMPLOYEE) == word


@pytest.mark.parametrize("text", MARKUP_TEXTS)
def test_text_accepts_markup_characters_as_plain_text(text: str) -> None:
    # The engine is no HTML sanitizer. The text is kept exactly as given and
    # the user interface must render it as text.
    definition = make_definition(
        {
            "display_name": text,
            "terminology": terminology_with(IndustryTerm.VISIT, text),
        }
    )
    assert definition.display_name == text
    assert definition.term(IndustryTerm.VISIT) == text


def test_plain_text_rule_is_documented() -> None:
    flat = " ".join(definitions_module.__doc__.split())
    assert "plain text" in flat
    assert "never as HTML" in flat
    assert "must escape" in flat


# Definitions: intentionally not hashable, picklable or deep copyable


def test_definition_is_not_hashable() -> None:
    definition = make_definition({})
    with pytest.raises(TypeError):
        hash(definition)
    with pytest.raises(TypeError):
        frozenset({definition})


def test_definition_cannot_be_pickled() -> None:
    for definition in (make_definition({}), build_cleaning_definition()):
        with pytest.raises(TypeError):
            pickle.dumps(definition)


def test_definition_cannot_be_deep_copied() -> None:
    for definition in (make_definition({}), build_home_assistance_definition()):
        with pytest.raises(TypeError):
            copy.deepcopy(definition)


# Definitions: refused values


@pytest.mark.parametrize(
    "industry_id",
    [
        "other",
        "home_assistance",
        None,
        1,
        HostileStr("other"),
        IndustryTerm.CUSTOMER,
        IndustryCapability.REPORTING,
        CANARY,
    ],
)
def test_definition_refuses_an_industry_id_of_another_type(
    industry_id: object,
) -> None:
    assert_definition_refused(
        {"industry_id": industry_id}, TypeError, INDUSTRY_ID_ERROR
    )


@pytest.mark.parametrize("text", INVALID_TEXTS)
def test_display_name_refuses_invalid_text(text: str) -> None:
    assert_definition_refused({"display_name": text}, ValueError, DISPLAY_NAME_ERROR)


@pytest.mark.parametrize("value", WRONG_TEXT_TYPES)
def test_display_name_refuses_a_value_of_another_type(value: object) -> None:
    assert_definition_refused({"display_name": value}, TypeError, DISPLAY_NAME_ERROR)


@pytest.mark.parametrize(
    "terminology",
    [
        None,
        [],
        (),
        "customer",
        frozenset(),
        HostileDict(valid_terminology()),
        [(IndustryTerm.CUSTOMER, "asiakas")],
    ],
)
def test_terminology_refuses_a_value_of_another_type(terminology: object) -> None:
    assert_definition_refused(
        {"terminology": terminology}, TypeError, TERMINOLOGY_TYPE_ERROR
    )


@pytest.mark.parametrize(
    "extra_key",
    ["customer", CANARY, HostileStr("customer"), IndustryCapability.REPORTING, 1],
)
def test_terminology_refuses_a_key_that_is_not_an_industry_term(
    extra_key: object,
) -> None:
    terminology = valid_terminology()
    terminology[extra_key] = "sana"
    assert_definition_refused(
        {"terminology": terminology}, TypeError, TERMINOLOGY_TYPE_ERROR
    )


def test_terminology_refuses_raw_string_keys_even_when_complete() -> None:
    terminology = {}
    for term in IndustryTerm:
        terminology[term.value] = "sana"
    assert_definition_refused(
        {"terminology": terminology}, TypeError, TERMINOLOGY_TYPE_ERROR
    )


def test_terminology_must_name_every_term_without_fallback() -> None:
    for missing_term in IndustryTerm:
        terminology = valid_terminology()
        del terminology[missing_term]
        assert_definition_refused(
            {"terminology": terminology}, ValueError, TERMINOLOGY_INCOMPLETE_ERROR
        )
    assert_definition_refused(
        {"terminology": {}}, ValueError, TERMINOLOGY_INCOMPLETE_ERROR
    )


@pytest.mark.parametrize("text", INVALID_TEXTS)
def test_terminology_refuses_invalid_text(text: str) -> None:
    for term in IndustryTerm:
        assert_definition_refused(
            {"terminology": terminology_with(term, text)},
            ValueError,
            TERMINOLOGY_TEXT_ERROR,
        )


@pytest.mark.parametrize("value", WRONG_TEXT_TYPES)
def test_terminology_refuses_text_of_another_type(value: object) -> None:
    assert_definition_refused(
        {"terminology": terminology_with(IndustryTerm.VISIT, value)},
        TypeError,
        TERMINOLOGY_TEXT_ERROR,
    )


@pytest.mark.parametrize(
    "capabilities",
    [
        None,
        set(),
        {IndustryCapability.REPORTING},
        [IndustryCapability.REPORTING],
        (IndustryCapability.REPORTING,),
        HostileFrozenset({IndustryCapability.REPORTING}),
        frozenset({"reporting"}),
        frozenset({HostileStr("trip_logging")}),
        frozenset({IndustryTerm.CUSTOMER}),
        frozenset({IndustryDefaultKey.TRIP_LOGGING_ENABLED}),
        frozenset({IndustryCapability.REPORTING, CANARY}),
    ],
)
def test_capabilities_refuse_values_of_another_type(capabilities: object) -> None:
    assert_definition_refused(
        {"capabilities": capabilities}, TypeError, CAPABILITIES_ERROR
    )


def test_hostile_frozenset_cannot_claim_trip_logging() -> None:
    # The subclass would answer True to every membership test.
    changes = {
        "capabilities": HostileFrozenset(),
        "defaults": defaults_with(TRIP_ENABLED, True),
    }
    assert_definition_refused(changes, TypeError, CAPABILITIES_ERROR)


def test_capabilities_may_be_empty_when_no_default_needs_one() -> None:
    definition = make_definition({"capabilities": frozenset()})
    assert definition.capabilities == frozenset()
    for capability in IndustryCapability:
        assert definition.has_capability(capability) is False


@pytest.mark.parametrize(
    "defaults",
    [None, [], "defaults", frozenset(), HostileDict(valid_defaults())],
)
def test_defaults_refuse_a_value_of_another_type(defaults: object) -> None:
    assert_definition_refused({"defaults": defaults}, TypeError, DEFAULTS_TYPE_ERROR)


@pytest.mark.parametrize(
    "extra_key",
    ["trip_logging_enabled", CANARY, IndustryTerm.VISIT, IndustryCapability.TRIP_LOGGING],
)
def test_defaults_refuse_a_key_that_is_not_a_default_key(extra_key: object) -> None:
    defaults = valid_defaults()
    defaults[extra_key] = True
    assert_definition_refused({"defaults": defaults}, TypeError, DEFAULTS_TYPE_ERROR)


def test_defaults_must_set_every_key_without_fallback() -> None:
    for missing_key in IndustryDefaultKey:
        defaults = valid_defaults()
        del defaults[missing_key]
        assert_definition_refused(
            {"defaults": defaults}, ValueError, DEFAULTS_INCOMPLETE_ERROR
        )
    assert_definition_refused({"defaults": {}}, ValueError, DEFAULTS_INCOMPLETE_ERROR)


def test_every_default_key_has_a_type_and_int_keys_have_bounds() -> None:
    for key in IndustryDefaultKey:
        assert key in DEFAULT_VALUE_TYPES
        if DEFAULT_VALUE_TYPES[key] is int:
            assert key in INTEGER_DEFAULT_BOUNDS
    for key in CAPABILITY_OF_ENABLED_DEFAULT:
        assert DEFAULT_VALUE_TYPES[key] is bool


@pytest.mark.parametrize(
    "value", [1, 0, None, "true", "True", HostileStr("true"), CANARY, 1.0]
)
def test_trip_logging_default_must_be_an_exact_bool(value: object) -> None:
    assert_definition_refused(
        {"defaults": defaults_with(TRIP_ENABLED, value)},
        TypeError,
        DEFAULT_VALUE_ERROR,
    )


@pytest.mark.parametrize(
    "value",
    [True, False, None, 60.0, "60", HostileInt(60), HostileStr("60"), CANARY],
)
def test_visit_duration_default_must_be_an_exact_int(value: object) -> None:
    assert_definition_refused(
        {"defaults": defaults_with(DURATION, value)},
        TypeError,
        DEFAULT_VALUE_ERROR,
    )


@pytest.mark.parametrize(
    "value",
    [
        MIN_VISIT_DURATION_MINUTES - 1,
        MAX_VISIT_DURATION_MINUTES + 1,
        0,
        -1,
        -60,
        10**100,
        -(10**100),
    ],
)
def test_visit_duration_default_must_be_within_bounds(value: int) -> None:
    assert_definition_refused(
        {"defaults": defaults_with(DURATION, value)},
        ValueError,
        DEFAULT_VALUE_ERROR,
    )


@pytest.mark.parametrize(
    "value", [MIN_VISIT_DURATION_MINUTES, 60, MAX_VISIT_DURATION_MINUTES]
)
def test_visit_duration_default_accepts_the_bounds(value: int) -> None:
    definition = make_definition({"defaults": defaults_with(DURATION, value)})
    assert definition.default_value(DURATION) == value


def test_enabled_trip_logging_without_the_capability_is_refused() -> None:
    capabilities = set()
    for capability in IndustryCapability:
        if capability is not IndustryCapability.TRIP_LOGGING:
            capabilities.add(capability)
    changes = {
        "capabilities": frozenset(capabilities),
        "defaults": defaults_with(TRIP_ENABLED, True),
    }
    assert_definition_refused(changes, ValueError, DEFAULT_CAPABILITY_ERROR)
    assert_definition_refused(
        {"capabilities": frozenset(), "defaults": defaults_with(TRIP_ENABLED, True)},
        ValueError,
        DEFAULT_CAPABILITY_ERROR,
    )


def test_disabled_trip_logging_without_the_capability_is_accepted() -> None:
    changes = {
        "capabilities": frozenset({IndustryCapability.VISIT_LOGGING}),
        "defaults": defaults_with(TRIP_ENABLED, False),
    }
    definition = make_definition(changes)
    assert definition.default_value(TRIP_ENABLED) is False
    assert definition.has_capability(IndustryCapability.TRIP_LOGGING) is False


def test_enabled_trip_logging_with_the_capability_is_accepted() -> None:
    changes = {
        "capabilities": frozenset({IndustryCapability.TRIP_LOGGING}),
        "defaults": defaults_with(TRIP_ENABLED, True),
    }
    definition = make_definition(changes)
    assert definition.default_value(TRIP_ENABLED) is True


# Definitions: accessors


def test_term_returns_exactly_the_word_of_the_term() -> None:
    definition = make_definition({})
    for term in IndustryTerm:
        assert definition.term(term) == "sana " + term.name.lower()


@pytest.mark.parametrize(
    "term", ["customer", HostileStr("customer"), None, IndustryCapability.REPORTING]
)
def test_term_refuses_a_key_of_another_type(term: object) -> None:
    definition = make_definition({})
    with pytest.raises(TypeError) as caught:
        definition.term(term)
    assert_fixed_error(caught.value, TERM_ERROR)


@pytest.mark.parametrize(
    "capability",
    ["trip_logging", HostileStr("trip_logging"), None, IndustryTerm.VISIT, CANARY],
)
def test_has_capability_is_false_for_values_of_another_type(
    capability: object,
) -> None:
    definition = make_definition({})
    assert definition.has_capability(capability) is False


@pytest.mark.parametrize(
    "key", ["trip_logging_enabled", None, IndustryCapability.TRIP_LOGGING, CANARY]
)
def test_default_value_refuses_a_key_of_another_type(key: object) -> None:
    definition = make_definition({})
    with pytest.raises(TypeError) as caught:
        definition.default_value(key)
    assert_fixed_error(caught.value, DEFAULT_KEY_ERROR)


# Registry


def test_registry_returns_exactly_the_requested_definition() -> None:
    other = make_definition({})
    home = make_definition(
        {"industry_id": HOME, "defaults": defaults_with(TRIP_ENABLED, True)}
    )
    registry = IndustryRegistry([other, home])
    assert registry.get_definition(OTHER) is other
    assert registry.get_definition(HOME) is home
    assert registry.definitions == (other, home)


@pytest.mark.parametrize(
    "definitions",
    [None, "definitions", set(), {}, frozenset(), HostileList()],
)
def test_registry_refuses_definitions_of_another_type(definitions: object) -> None:
    with pytest.raises(TypeError) as caught:
        IndustryRegistry(definitions)
    assert_fixed_error(caught.value, DEFINITIONS_TYPE_ERROR)


def test_registry_refuses_a_single_definition_or_an_iterator() -> None:
    definition = make_definition({})
    with pytest.raises(TypeError):
        IndustryRegistry(definition)
    with pytest.raises(TypeError):
        IndustryRegistry(iter([definition]))
    with pytest.raises(TypeError):
        IndustryRegistry(HostileList([definition]))


def test_registry_refuses_an_empty_list() -> None:
    for empty in ([], ()):
        with pytest.raises(ValueError) as caught:
            IndustryRegistry(empty)
        assert_fixed_error(caught.value, DEFINITIONS_EMPTY_ERROR)


@pytest.mark.parametrize(
    "item", [None, CANARY, {"industry_id": "other"}, IndustryId.OTHER]
)
def test_registry_refuses_an_item_that_is_not_a_definition(item: object) -> None:
    with pytest.raises(TypeError) as caught:
        IndustryRegistry([make_definition({}), item])
    assert_fixed_error(caught.value, DEFINITION_TYPE_ERROR)


def test_registry_refuses_duplicate_industries() -> None:
    first = make_definition({})
    second = make_definition({"display_name": "Toinen"})
    with pytest.raises(ValueError) as caught:
        IndustryRegistry([first, second])
    assert_fixed_error(caught.value, DUPLICATE_DEFINITION_ERROR)
    with pytest.raises(ValueError):
        IndustryRegistry((first, first))


def test_caller_list_change_never_reaches_the_registry() -> None:
    other = make_definition({})
    definitions = [other]
    registry = IndustryRegistry(definitions)
    definitions.append(
        make_definition(
            {"industry_id": HOME, "defaults": defaults_with(TRIP_ENABLED, True)}
        )
    )
    definitions.clear()
    assert registry.definitions == (other,)
    with pytest.raises(IndustryDeniedError) as caught:
        registry.get_definition(HOME)
    assert_denied(caught, IndustryDenialReason.NOT_REGISTERED)


def test_registry_cannot_be_changed() -> None:
    other = make_definition({})
    registry = IndustryRegistry([other])
    with pytest.raises(AttributeError) as caught:
        registry._definitions = ()
    assert str(caught.value) == REGISTRY_CHANGE_ERROR
    with pytest.raises(AttributeError):
        registry.definitions = ()
    with pytest.raises(AttributeError):
        registry.extra = CANARY
    with pytest.raises(AttributeError):
        del registry._definitions
    assert not hasattr(registry, "__dict__")
    assert registry.definitions == (other,)


def test_registry_refuses_a_second_init() -> None:
    other = make_definition({})
    registry = IndustryRegistry([other])
    home = make_definition(
        {"industry_id": HOME, "defaults": defaults_with(TRIP_ENABLED, True)}
    )
    with pytest.raises(AttributeError) as caught:
        registry.__init__([home])
    assert str(caught.value) == REGISTRY_CHANGE_ERROR
    assert registry.definitions == (other,)


def test_registry_cannot_be_pickled_or_copied() -> None:
    registry = build_standard_registry()
    with pytest.raises(TypeError) as caught:
        pickle.dumps(registry)
    assert str(caught.value) == REGISTRY_COPY_ERROR
    with pytest.raises(TypeError):
        copy.copy(registry)
    with pytest.raises(TypeError):
        copy.deepcopy(registry)


@pytest.mark.parametrize(
    "industry_id",
    [
        "other",
        "home_assistance",
        HostileStr("other"),
        None,
        0,
        IndustryTerm.CUSTOMER,
        IndustryCapability.REPORTING,
        CANARY,
    ],
)
def test_registry_refuses_a_lookup_that_is_not_an_industry_id(
    industry_id: object,
) -> None:
    registry = build_standard_registry()
    with pytest.raises(IndustryDeniedError) as caught:
        registry.get_definition(industry_id)
    assert_denied(caught, IndustryDenialReason.UNKNOWN_INDUSTRY)


def test_registry_never_falls_back_to_the_generic_industry() -> None:
    registry = IndustryRegistry([build_other_definition()])
    for industry_id in (HOME, CLEANING):
        with pytest.raises(IndustryDeniedError) as caught:
            registry.get_definition(industry_id)
        assert_denied(caught, IndustryDenialReason.NOT_REGISTERED)


def test_registry_without_the_generic_industry_refuses_it() -> None:
    registry = IndustryRegistry([build_home_assistance_definition()])
    with pytest.raises(IndustryDeniedError) as caught:
        registry.get_definition(OTHER)
    assert_denied(caught, IndustryDenialReason.NOT_REGISTERED)


# Standard definitions


def test_standard_registry_has_the_industries_in_order() -> None:
    registry = build_standard_registry()
    industry_ids = []
    for definition in registry.definitions:
        industry_ids.append(definition.industry_id)
    assert industry_ids == [OTHER, HOME, CLEANING]


def test_standard_registry_registers_exactly_every_industry_id() -> None:
    registry = build_standard_registry()
    registered = []
    for definition in registry.definitions:
        registered.append(definition.industry_id)
    known = []
    for industry_id in IndustryId:
        known.append(industry_id)
        assert registry.get_definition(industry_id).industry_id is industry_id
    assert len(registered) == len(known)
    assert set(registered) == set(known)


def test_parsed_stored_values_resolve_without_fallback() -> None:
    registry = build_standard_registry()
    other = registry.get_definition(parse_industry_id("other"))
    home = registry.get_definition(parse_industry_id("home_assistance"))
    cleaning = registry.get_definition(parse_industry_id("cleaning"))
    assert other.industry_id is OTHER
    assert home.industry_id is HOME
    assert cleaning.industry_id is CLEANING
    assert other is not home
    assert other is not cleaning
    assert home is not cleaning


def test_generic_definition_is_neutral_and_conservative() -> None:
    definition = build_other_definition()
    assert definition.industry_id is OTHER
    assert definition.display_name == "Muu toimiala"
    assert definition.term(IndustryTerm.CUSTOMER) == "asiakas"
    assert definition.term(IndustryTerm.VISIT) == "käynti"
    assert definition.term(IndustryTerm.EMPLOYEE) == "työntekijä"
    assert definition.default_value(TRIP_ENABLED) is False
    assert definition.default_value(DURATION) == STANDARD_VISIT_DURATION_MINUTES


def test_home_assistance_definition_follows_the_product_rules() -> None:
    definition = build_home_assistance_definition()
    assert definition.industry_id is HOME
    assert definition.display_name == "Kotiapupalvelu"
    assert definition.term(IndustryTerm.VISIT) == "kotikäynti"
    assert definition.term(IndustryTerm.EMPLOYEE) == "kotiavustaja"
    assert definition.default_value(TRIP_ENABLED) is True
    assert definition.has_capability(IndustryCapability.TRIP_LOGGING) is True
    assert definition.default_value(DURATION) == 60


def test_cleaning_definition_follows_the_product_rules() -> None:
    definition = build_cleaning_definition()
    assert definition.industry_id is CLEANING
    assert definition.display_name == "Siivouspalvelu"
    expected_terms = {
        IndustryTerm.CUSTOMER: "asiakas",
        IndustryTerm.CUSTOMERS: "asiakkaat",
        IndustryTerm.VISIT: "siivouskäynti",
        IndustryTerm.VISITS: "siivouskäynnit",
        IndustryTerm.EMPLOYEE: "siivooja",
        IndustryTerm.EMPLOYEES: "siivoojat",
        IndustryTerm.SERVICE: "siivouspalvelu",
        IndustryTerm.SERVICES: "siivouspalvelut",
    }
    assert dict(definition.terminology) == expected_terms
    assert definition.capabilities == all_capabilities()
    assert definition.default_value(TRIP_ENABLED) is True
    assert definition.has_capability(IndustryCapability.TRIP_LOGGING) is True
    assert CLEANING_VISIT_DURATION_MINUTES == 120
    assert definition.default_value(DURATION) == CLEANING_VISIT_DURATION_MINUTES


def test_generic_definition_offers_every_implemented_feature() -> None:
    # Capabilities are implemented features, not permissions, so the generic
    # industry offers all of them while trip logging stays off by default.
    definition = build_other_definition()
    assert definition.capabilities == all_capabilities()
    assert definition.default_value(TRIP_ENABLED) is False


def test_built_in_terms_are_finnish_words_not_enum_values() -> None:
    definitions = [
        build_other_definition(),
        build_home_assistance_definition(),
        build_cleaning_definition(),
    ]
    for definition in definitions:
        assert len(definition.terminology) == len(IndustryTerm)
        for term in IndustryTerm:
            assert definition.term(term) != term.value
            assert definition.term(term) != term.name


def test_standard_definitions_are_deterministic_and_new_on_each_call() -> None:
    first = build_standard_registry()
    second = build_standard_registry()
    assert first is not second
    assert len(first.definitions) == len(second.definitions)
    index = 0
    while index < len(first.definitions):
        first_definition = first.definitions[index]
        second_definition = second.definitions[index]
        assert first_definition is not second_definition
        assert first_definition == second_definition
        assert list(first_definition.terminology.items()) == list(
            second_definition.terminology.items()
        )
        assert list(first_definition.defaults.items()) == list(
            second_definition.defaults.items()
        )
        index = index + 1
    assert first.get_definition(HOME) is first.get_definition(HOME)
    assert first.get_definition(CLEANING) is not second.get_definition(CLEANING)
