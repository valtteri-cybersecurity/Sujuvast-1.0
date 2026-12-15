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

The key context also binds the organization. A copied key row cannot unwrap
under another organization, even if its stored organization id is changed.

The lookup purpose is registered in the code and needs its own active key
entry in every registry. The nickname write gate stays closed in production;
the protector uses the version 2 envelope only when that gate is approved.
"""

import hashlib
import hmac
from collections.abc import Callable
from typing import NoReturn

from carelog.profiles.alias.alias_rules import uniqueness_key
from carelog.security import aad
from carelog.security.envelope import encrypted_envelope_from_storage
from carelog.security.envelope import open_organization_field
from carelog.security.envelope import seal_organization_field
from carelog.security.errors import EncryptedDataError
from carelog.security.errors import KeyUnavailableError
from carelog.security.key_management import KEY_PURPOSE_ALIAS_LOOKUP_DIGEST
from carelog.security.key_management import KeyContext
from carelog.security.key_management import WrappedDataKey
from carelog.security.key_management import create_checked_data_key
from carelog.security.key_management import unwrap_checked_data_key
from carelog.security.key_management import wrapped_data_key_from_storage
from carelog.services.alias_protection import ProtectedNickname

# The lookup purpose belongs to a distinct KEK and a bound organization.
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


def lookup_key_context(scope_id: bytes, organization_id: int) -> KeyContext:
    """Bind the lookup key to the authorized organization as well as its scope."""
    return KeyContext(
        scope_id=scope_id,
        key_purpose=KEY_PURPOSE_ALIAS_LOOKUP_DIGEST,
        organization_id=organization_id,
    )


def create_alias_lookup_key(
    key_provider: object, *, scope_id: bytes, organization_id: int
) -> WrappedDataKey:
    """Create a new lookup key and return only its wrapped form.

    For the key hook of organization provisioning: the caller stores the
    wrapped key with the organization id. The plaintext key is dropped here.
    """
    context = lookup_key_context(scope_id, organization_id)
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
            key_provider, wrapped, context=lookup_key_context(scope_id, organization_id)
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


class EnvelopeNicknameProtector:
    """Protect alias nicknames with the approved envelope and lookup key."""

    def __init__(
        self,
        key_provider: object,
        scope_id: bytes,
        load_stored_key: Callable[[int], object],
    ) -> None:
        if not callable(load_stored_key):
            raise TypeError(ARGUMENT_ERROR)
        self._provider = key_provider
        self._scope_id = scope_id
        self._load_stored_key = load_stored_key

    def protect(
        self,
        *,
        organization_id: int,
        client_id: int,
        revision: int,
        nickname: str,
        key_text: str,
    ) -> ProtectedNickname:
        if key_text != uniqueness_key(nickname):
            raise ValueError(ARGUMENT_ERROR)
        stored = self._load_stored_key(organization_id)
        digester = load_alias_lookup_digester(
            self._provider, stored, scope_id=self._scope_id,
            organization_id=organization_id,
        )
        digest = digester.digest(rule_version="alias-unique-v1", key_text=key_text)
        binding = aad.OrganizationBinding(
            organization_id=organization_id,
            client_id=client_id,
            profile_type=aad.PROFILE_TYPE_ALIAS_CUSTOMER,
            blind_index=digest,
        )
        envelope = seal_organization_field(
            self._provider,
            scope_id=self._scope_id,
            field=aad.CLIENT_NICKNAME,
            record_id=client_id,
            revision=revision,
            binding=binding,
            plaintext=nickname.encode("utf-8"),
        )
        return ProtectedNickname(
            aad_version=envelope.aad_version,
            dek_id=envelope.dek_id,
            provider_id=envelope.wrapped.provider_id,
            kek_id=envelope.wrapped.kek_id,
            kek_version=envelope.wrapped.kek_version,
            wrapped_key=envelope.wrapped.wrapped_key,
            payload=envelope.payload,
            lookup_digest=digest,
        )

    def reveal(
        self,
        *,
        organization_id: int,
        client_id: int,
        revision: int,
        protected: ProtectedNickname,
    ) -> str:
        if type(protected) is not ProtectedNickname:
            raise EncryptedDataError(STORED_ERROR)
        envelope = encrypted_envelope_from_storage(
            aad_version=protected.aad_version,
            dek_id=protected.dek_id,
            provider_id=protected.provider_id,
            kek_id=protected.kek_id,
            kek_version=protected.kek_version,
            wrapped_key=protected.wrapped_key,
            payload=protected.payload,
        )
        binding = aad.OrganizationBinding(
            organization_id=organization_id,
            client_id=client_id,
            profile_type=aad.PROFILE_TYPE_ALIAS_CUSTOMER,
            blind_index=protected.lookup_digest,
        )
        plaintext = open_organization_field(
            self._provider,
            envelope,
            scope_id=self._scope_id,
            field=aad.CLIENT_NICKNAME,
            record_id=client_id,
            revision=revision,
            binding=binding,
        )
        try:
            return plaintext.decode("utf-8")
        except UnicodeDecodeError:
            raise EncryptedDataError(STORED_ERROR) from None
