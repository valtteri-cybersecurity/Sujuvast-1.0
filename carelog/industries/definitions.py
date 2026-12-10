"""Industry definitions: wording, product features and defaults of an industry.

A definition is complete: it names every IndustryTerm and sets every
IndustryDefaultKey, so a lookup never falls back to another industry or to a
built-in word. The given mappings are copied, so a later change by the caller
never reaches an accepted definition.

A capability in a definition is not a permission or an entitlement. It never
grants access, never expresses a role and never overrides a customer profile
policy or any other authorization rule.

Defaults are applied only when a new setting or a new visit is created. They
never overwrite an existing user setting or a historical visit. The engine
has no write API: it only answers lookups, and applying a default is the job
of the code that creates the new setting or visit.

The display name and the terminology are plain text. They must always be
rendered as text and never as HTML, so the user interface must escape them.
check_text refuses characters of the Unicode categories Cc, Cf, Cs, Co and Cn,
characters that str.isprintable refuses, text that is not in NFC form and
text with leading or trailing white space. It does not refuse homoglyphs,
combining marks or every filler character, because these texts come only from
trusted server code. The Cn (unassigned) check depends on the Unicode database
of the running interpreter. check_text is not an HTML sanitizer, and markup
characters such as < and & are accepted as plain text.

A definition is intentionally not hashable, not picklable and not deep
copyable, because its read-only mappings refuse it. There is no use case for
that today, and the immutability must not be weakened to allow it.
"""

import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from carelog.industries.immutability import refuse_reinitialization
from carelog.industries.industry_types import IndustryCapability
from carelog.industries.industry_types import IndustryDefaultKey
from carelog.industries.industry_types import IndustryId
from carelog.industries.industry_types import IndustryTerm

MAX_TEXT_LENGTH = 80
MIN_VISIT_DURATION_MINUTES = 15
MAX_VISIT_DURATION_MINUTES = 480

# The exact type of every default. bool is not accepted for int.
DEFAULT_VALUE_TYPES = MappingProxyType(
    {
        IndustryDefaultKey.TRIP_LOGGING_ENABLED: bool,
        IndustryDefaultKey.VISIT_DURATION_MINUTES: int,
    }
)
# The inclusive bounds of every int default.
INTEGER_DEFAULT_BOUNDS = MappingProxyType(
    {
        IndustryDefaultKey.VISIT_DURATION_MINUTES: (
            MIN_VISIT_DURATION_MINUTES,
            MAX_VISIT_DURATION_MINUTES,
        ),
    }
)
# A bool default that is on by default needs the capability of its feature.
CAPABILITY_OF_ENABLED_DEFAULT = MappingProxyType(
    {
        IndustryDefaultKey.TRIP_LOGGING_ENABLED: IndustryCapability.TRIP_LOGGING,
    }
)

# Error messages are fixed so that input values never appear in them.
INDUSTRY_ID_ERROR = "industry_id must be IndustryId"
DISPLAY_NAME_ERROR = "invalid display_name"
TERMINOLOGY_TYPE_ERROR = "terminology must be a mapping of IndustryTerm to str"
TERMINOLOGY_INCOMPLETE_ERROR = "terminology must name every IndustryTerm"
TERMINOLOGY_TEXT_ERROR = "invalid terminology text"
CAPABILITIES_ERROR = "capabilities must be a frozenset of IndustryCapability"
DEFAULTS_TYPE_ERROR = "defaults must be a mapping of IndustryDefaultKey"
DEFAULTS_INCOMPLETE_ERROR = "defaults must set every IndustryDefaultKey"
DEFAULT_VALUE_ERROR = "invalid default value"
DEFAULT_CAPABILITY_ERROR = "an enabled default requires a missing capability"
TERM_ERROR = "term must be IndustryTerm"
DEFAULT_KEY_ERROR = "key must be IndustryDefaultKey"


# Unicode general categories that are never accepted in a text: control
# characters (Cc, for example NUL), format characters (Cf, for example
# zero-width and bidirectional controls), surrogates (Cs, a lone surrogate),
# private use (Co) and unassigned code points (Cn).
REFUSED_CHARACTER_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn"})


def check_text(value: object, error: str) -> None:
    """Refuse a value that is not a short, visible, trimmed NFC exact str.

    Letters of every language are accepted, for example the Finnish ä, ö and
    å. The accepted text is plain text and must be rendered as text, never as
    HTML.
    """
    if type(value) is not str:
        raise TypeError(error)
    if len(value) == 0 or len(value) > MAX_TEXT_LENGTH:
        raise ValueError(error)
    for character in value:
        if unicodedata.category(character) in REFUSED_CHARACTER_CATEGORIES:
            raise ValueError(error)
    # isprintable also refuses line and paragraph separators and every space
    # character other than the ASCII space.
    if not value.isprintable():
        raise ValueError(error)
    # A decomposed text looks the same as its composed form, so only the
    # composed (NFC) form is accepted.
    if not unicodedata.is_normalized("NFC", value):
        raise ValueError(error)
    if value.strip() == "":
        raise ValueError(error)
    if value != value.strip():
        raise ValueError(error)


def _copy_mapping(value: object, error: str) -> dict:
    # Only an exact dict or a read-only view of one is accepted. The items are
    # read once, so every check runs on the copy and not on the caller's data.
    if type(value) is not dict and type(value) is not MappingProxyType:
        raise TypeError(error)
    copied = {}
    for key, item in value.items():
        copied[key] = item
    return copied


def _accept_terminology(terminology: object) -> MappingProxyType:
    copied = _copy_mapping(terminology, TERMINOLOGY_TYPE_ERROR)
    for term in copied:
        if type(term) is not IndustryTerm:
            raise TypeError(TERMINOLOGY_TYPE_ERROR)
    accepted = {}
    for term in IndustryTerm:
        if term not in copied:
            raise ValueError(TERMINOLOGY_INCOMPLETE_ERROR)
        check_text(copied[term], TERMINOLOGY_TEXT_ERROR)
        accepted[term] = copied[term]
    return MappingProxyType(accepted)


def _check_capabilities(capabilities: object) -> None:
    if type(capabilities) is not frozenset:
        raise TypeError(CAPABILITIES_ERROR)
    for capability in capabilities:
        if type(capability) is not IndustryCapability:
            raise TypeError(CAPABILITIES_ERROR)


def _check_default_value(key: IndustryDefaultKey, value: object) -> None:
    if type(value) is not DEFAULT_VALUE_TYPES[key]:
        raise TypeError(DEFAULT_VALUE_ERROR)
    if key in INTEGER_DEFAULT_BOUNDS:
        minimum, maximum = INTEGER_DEFAULT_BOUNDS[key]
        if value < minimum or value > maximum:
            raise ValueError(DEFAULT_VALUE_ERROR)


def _accept_defaults(
    defaults: object, capabilities: frozenset[IndustryCapability]
) -> MappingProxyType:
    copied = _copy_mapping(defaults, DEFAULTS_TYPE_ERROR)
    for key in copied:
        if type(key) is not IndustryDefaultKey:
            raise TypeError(DEFAULTS_TYPE_ERROR)
    accepted = {}
    for key in IndustryDefaultKey:
        if key not in copied:
            raise ValueError(DEFAULTS_INCOMPLETE_ERROR)
        _check_default_value(key, copied[key])
        accepted[key] = copied[key]
    for key in CAPABILITY_OF_ENABLED_DEFAULT:
        if accepted[key] is True:
            if CAPABILITY_OF_ENABLED_DEFAULT[key] not in capabilities:
                raise ValueError(DEFAULT_CAPABILITY_ERROR)
    return MappingProxyType(accepted)


@refuse_reinitialization
@dataclass(frozen=True, kw_only=True)
class IndustryDefinition:
    """One industry as trusted server code registers it."""

    industry_id: IndustryId
    # The Finnish name of the industry for the user interface. Plain text.
    display_name: str
    # The Finnish word of every IndustryTerm. Plain text.
    terminology: Mapping[IndustryTerm, str]
    # Product features only. Not permissions or entitlements.
    capabilities: frozenset[IndustryCapability]
    # Used only when a new setting or a new visit is created.
    defaults: Mapping[IndustryDefaultKey, bool | int]

    def __post_init__(self) -> None:
        if type(self.industry_id) is not IndustryId:
            raise TypeError(INDUSTRY_ID_ERROR)
        check_text(self.display_name, DISPLAY_NAME_ERROR)
        accepted_terminology = _accept_terminology(self.terminology)
        _check_capabilities(self.capabilities)
        accepted_defaults = _accept_defaults(self.defaults, self.capabilities)
        object.__setattr__(self, "terminology", accepted_terminology)
        object.__setattr__(self, "defaults", accepted_defaults)

    def term(self, term: object) -> str:
        """Return the Finnish word of exactly this term."""
        if type(term) is not IndustryTerm:
            raise TypeError(TERM_ERROR)
        return self.terminology[term]

    def has_capability(self, capability: object) -> bool:
        """Return True only for an exact IndustryCapability of the industry."""
        if type(capability) is not IndustryCapability:
            return False
        return capability in self.capabilities

    def default_value(self, key: object) -> bool | int:
        """Return the default of exactly this key.

        The value is meant only for a new setting or a new visit. It never
        replaces an existing user setting or a historical visit.
        """
        if type(key) is not IndustryDefaultKey:
            raise TypeError(DEFAULT_KEY_ERROR)
        return self.defaults[key]
