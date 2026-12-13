"""The lookup digest (blind index) of the alias nickname (PROFILE-ALIAS-02).

The nickname of an alias client must be unique within one organization, and
the database enforces it with UNIQUE (organization_id, alias_lookup_digest_hex),
the hex form of the digest (bytea is not indexable on Aurora DSQL).
The nickname itself is encrypted with a new data key per value, so equal
nicknames never give equal ciphertexts. The digest is the comparable value:

    digest = HMAC-SHA-256(lookup key of the organization,
                          label | rule version | organization id | key text)

    lookup key  32 bytes, one per organization, never shared with another
                purpose (key purpose "alias-lookup-digest", approved by the
                Security lead in design). Only its wrapped form is stored,
                next to the organization. It is unwrapped once per request,
                after the database connection is closed, like the recovery
                code digest key (recovery_digest_key.py).
    key text    uniqueness_key() of carelog/profiles/alias/alias_rules.py, the
                only normalization (rule alias-unique-v1). It is never stored.

The rule version and the organization id are part of the input, so a digest
of another rule or another organization never collides with this one, also
if a wrapped key row was moved to another organization. The full 32 bytes are
stored.

Rotation keeps uniqueness: the lookup key itself is long lived, and rotation
of its key encryption key only rewraps it, with the rewrap of the existing
maintenance providers. The rotation targets (alias_lookup_keys and the
nickname columns) are not yet listed in the rotation tooling; that belongs to
the activation. The plaintext
key, and so every digest, stays the same. Replacing the lookup key needs a
reindex of every alias client of the organization behind a write gate, which
Sujuvast 1.0 does not have; no code here replaces it.

The digest is pseudonymous personal data: whoever holds the lookup key can
test guesses of a nickname (nicknames have little entropy). It is never
logged, returned by the API or put into an error.

Known gap until activation: the KMS context of the lookup key has the
deployment scope and the purpose, not the organization. The HMAC input binds
the organization, so a key row copied to another organization gives no
matching digest there, but the key still unwraps. The Security lead adds the
organization id to the context in the same activation as AAD version 2.

Not active yet. "alias-lookup-digest" is not in APPROVED_KEY_PURPOSES of
key_management.py, so every key request with it is refused (fail closed)
until the Security lead registers the purpose, its key entry and the runtime
grant. The encryption of the nickname waits for AAD version 2, which binds the
organization id (aad.py); this module does not encrypt.
"""

import hashlib
import hmac
from typing import NoReturn

from carelog.security.errors import EncryptedDataError
from carelog.security.errors import KeyUnavailableError
from carelog.security.key_management import KeyContext
from carelog.security.key_management import WrappedDataKey
from carelog.security.key_management import create_checked_data_key
from carelog.security.key_management import unwrap_checked_data_key
from carelog.security.key_management import wrapped_data_key_from_storage

# The key purpose of the lookup key. Registered by the Security lead at
# activation; until then key_management refuses it.
KEY_PURPOSE_ALIAS_LOOKUP_DIGEST = "alias-lookup-digest"

LOOKUP_KEY_BYTE_LENGTH = 32
LOOKUP_DIGEST_BYTE_LENGTH = 32
ORGANIZATION_ID_BYTE_LENGTH = 8
MAX_ORGANIZATION_ID = 2**63 - 1
DIGEST_LABEL = b"sujuvast-alias-lookup"
SEPARATOR = b"\x00"
# The rules whose key text this module accepts. Never reuse a version.
SUPPORTED_RULE_VERSIONS = ("alias-unique-v1",)

# The columns of a stored lookup key row.
STORED_KEYS = (
    "organization_id",
    "provider_id",
    "kek_id",
    "kek_version",
    "wrapped_key",
)

# Fixed messages: no key, nickname, digest or stored value ever appears.
KEY_ERROR = "invalid alias lookup key"
ARGUMENT_ERROR = "invalid alias lookup argument"
STORED_ERROR = "stored alias lookup key was rejected"
UNAVAILABLE_ERROR = "alias lookup key is unavailable"
CHANGE_ERROR = "alias lookup digesters cannot be changed"
COPY_ERROR = "alias lookup digesters cannot be pickled or copied"


def _is_organization_id(value: object) -> bool:
    if type(value) is not int:
        return False
    if value < 1:
        return False
    return value <= MAX_ORGANIZATION_ID


class AliasLookupDigester:
    """Computes the lookup digests of one organization. Holds its key.

    It cannot be changed, copied or pickled, and its repr shows nothing.
    """

    __slots__ = ("_key", "_organization_id")

    def __init__(self, *, key: bytes, organization_id: int) -> None:
        valid = True
        if type(key) is not bytes:
            valid = False
        elif len(key) != LOOKUP_KEY_BYTE_LENGTH:
            valid = False
        elif key == bytes(LOOKUP_KEY_BYTE_LENGTH):
            valid = False
        elif not _is_organization_id(organization_id):
            valid = False

        # Raised outside of any except block, so nothing is chained.
        if not valid:
            raise ValueError(KEY_ERROR)
        object.__setattr__(self, "_key", key)
        object.__setattr__(self, "_organization_id", organization_id)

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(CHANGE_ERROR)

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(CHANGE_ERROR)

    def __reduce__(self) -> NoReturn:
        raise TypeError(COPY_ERROR)

    def __repr__(self) -> str:
        return "AliasLookupDigester()"

    @property
    def organization_id(self) -> int:
        """The organization whose key this digester holds."""
        return self._organization_id

    def digest(self, *, rule_version: str, key_text: str) -> bytes:
        """Return the 32 byte lookup digest of one uniqueness key text.

        rule_version names the rule that made key_text. key_text must be the
        output of uniqueness_key(); it is not checked again here.
        """
        if type(rule_version) is not str:
            raise TypeError(ARGUMENT_ERROR)
        if rule_version not in SUPPORTED_RULE_VERSIONS:
            raise ValueError(ARGUMENT_ERROR)
        if type(key_text) is not str:
            raise TypeError(ARGUMENT_ERROR)
        if key_text == "":
            raise ValueError(ARGUMENT_ERROR)

        try:
            text_bytes = key_text.encode("utf-8")
        except UnicodeEncodeError:
            text_bytes = None
        # Raised outside of the except block, so the text is not chained.
        if text_bytes is None:
            raise ValueError(ARGUMENT_ERROR)

        message = (
            DIGEST_LABEL
            + SEPARATOR
            + rule_version.encode("ascii")
            + SEPARATOR
            + self._organization_id.to_bytes(ORGANIZATION_ID_BYTE_LENGTH, "big")
            + SEPARATOR
            + text_bytes
        )
        return hmac.new(self._key, message, hashlib.sha256).digest()


def lookup_key_context(scope_id: bytes) -> KeyContext:
    """Return the key context of the lookup keys of a deployment scope."""
    return KeyContext(scope_id=scope_id, key_purpose=KEY_PURPOSE_ALIAS_LOOKUP_DIGEST)


def create_alias_lookup_key(key_provider: object, *, scope_id: bytes) -> WrappedDataKey:
    """Create a new lookup key and return only its wrapped form.

    For the key hook of organization provisioning: the caller stores the
    wrapped key with the organization id. The plaintext key is dropped here.
    """
    context = lookup_key_context(scope_id)
    generated = create_checked_data_key(key_provider, context=context)
    return generated.wrapped


def load_alias_lookup_digester(
    key_provider: object,
    stored: object,
    *,
    scope_id: bytes,
    organization_id: int,
) -> AliasLookupDigester:
    """Return the digester of one organization from its stored lookup key.

    Call it after the database connection is closed: unwrapping can take a
    network call. organization_id is the organization of the authorized
    actor; a row of another organization is refused. Every failure raises
    KeyUnavailableError with one fixed message, so a caller answers the same
    for a missing key, damaged data and an unusable provider.
    """
    if not _is_organization_id(organization_id):
        raise ValueError(ARGUMENT_ERROR)

    digester = None
    try:
        if type(stored) is not dict:
            raise EncryptedDataError(STORED_ERROR)
        for name in STORED_KEYS:
            if name not in stored:
                raise EncryptedDataError(STORED_ERROR)
        if stored["organization_id"] != organization_id:
            raise EncryptedDataError(STORED_ERROR)

        wrapped = wrapped_data_key_from_storage(
            provider_id=stored["provider_id"],
            kek_id=stored["kek_id"],
            kek_version=stored["kek_version"],
            wrapped_key=stored["wrapped_key"],
        )
        plaintext_key = unwrap_checked_data_key(
            key_provider, wrapped, context=lookup_key_context(scope_id)
        )
        digester = AliasLookupDigester(key=plaintext_key, organization_id=organization_id)
        plaintext_key = None
    except (EncryptedDataError, KeyUnavailableError, TypeError, ValueError):
        # The error could describe key material or stored data, so it is
        # dropped. The answer is the same for every cause.
        digester = None

    if digester is None:
        raise KeyUnavailableError(UNAVAILABLE_ERROR)
    return digester
