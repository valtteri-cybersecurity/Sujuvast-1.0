"""The protection and storage interfaces of the alias nickname.

The nickname (UI term Kutsumanimi) is personal data and is never stored or
logged in clear text, and no unkeyed digest of it is stored either
(PRIV-PROF-002 and 005). A protected nickname has the columns of the existing
encrypted envelope, the same as the MFA seed (migration v020), so the
implementation seals with seal_field and opens with
encrypted_envelope_from_storage and open_field, as
carelog/security/mfa_seed_protection.py does. Neither the encryption of the
nickname nor its storage exists yet:

    NicknameProtector   needs a data key and a separate lookup key for each
                        organization and an approved AAD version and field for
                        the nickname (SEC-V1-05)
    AliasClientStore    needs the columns of a database migration

Until both exist, the only implementations here refuse every call, so nothing
can be saved. The store interface takes only a ProtectedNickname, never a
text, so an implementation is never given the clear nickname.

Requirements of an implementation:

    - the protector binds the organization (its own key scope), the client id
      and the revision into the AAD, from authorized server state only
    - every change of a nickname raises the revision of the row by one, and
      the store checks it in the same transaction
    - the lookup digest is the keyed digest of the uniqueness key of the
      nickname (carelog/security/alias_nickname_protection.py). It decides
      uniqueness only and identifies no client
    - the store reads and changes only rows of the alias profile, always of
      the given organization, and writes no person column. The database
      refuses a second client with the same digest in one organization
      (UNIQUE (organization_id, alias_lookup_digest_hex), the hex form of the digest), archived clients
      included; the store turns that refusal into AliasNicknameTakenError.
      A SELECT before the write is never the check.
"""

import hashlib
from dataclasses import dataclass
from dataclasses import field
from typing import NoReturn
from typing import Protocol

from carelog.services.exceptions import AliasStorageUnavailableError

# The length of an HMAC-SHA-256 value.
LOOKUP_TAG_BYTE_LENGTH = 32
# A sealed value holds at least this much besides the text: a header, a nonce
# and an authentication tag (carelog/security/aead.py).
SEALED_OVERHEAD_BYTE_LENGTH = 34
# A shorter text could appear in random ciphertext by chance.
SEARCHED_TEXT_BYTE_LENGTH = 8
# The column limits of the stored envelope, as in migration v020.
DEK_ID_BYTE_LENGTH = 16
MAXIMUM_NAME_LENGTH = 64
MAXIMUM_WRAPPED_KEY_BYTE_LENGTH = 4096
# AAD version 2 binds the organization id (Security lead decision).
MIN_AAD_VERSION = 2

# The messages are fixed so that no value ever appears in them.
STORAGE_UNAVAILABLE_ERROR = "Alias storage is not available"
ENVELOPE_VALUE_ERROR = "not a stored envelope"
LOOKUP_TAG_ERROR = "lookup_digest must be 32 bytes"


def _check_number(value: object) -> None:
    if type(value) is not int:
        raise TypeError(ENVELOPE_VALUE_ERROR)
    if value < 1:
        raise ValueError(ENVELOPE_VALUE_ERROR)


def _check_name(value: object) -> None:
    if type(value) is not str:
        raise TypeError(ENVELOPE_VALUE_ERROR)
    if len(value) < 1 or len(value) > MAXIMUM_NAME_LENGTH:
        raise ValueError(ENVELOPE_VALUE_ERROR)


def _check_bytes(value: object, minimum: int, maximum: int | None) -> None:
    if type(value) is not bytes:
        raise TypeError(ENVELOPE_VALUE_ERROR)
    if len(value) < minimum:
        raise ValueError(ENVELOPE_VALUE_ERROR)
    if maximum is not None:
        if len(value) > maximum:
            raise ValueError(ENVELOPE_VALUE_ERROR)


@dataclass(frozen=True, kw_only=True)
class ProtectedNickname:
    """The stored envelope of a nickname and its keyed lookup tag.

    This layer treats the envelope as opaque: only the security package may
    use the primitives and check that the values are authentic.
    """

    aad_version: int
    dek_id: bytes
    provider_id: str
    kek_id: str
    kek_version: int
    # Encrypted bytes and the tag are kept out of logs.
    wrapped_key: bytes = field(repr=False)
    payload: bytes = field(repr=False)
    lookup_digest: bytes = field(repr=False)

    def __post_init__(self) -> None:
        _check_number(self.aad_version)
        # AAD v1 does not bind the organization: no nickname under it.
        if self.aad_version < MIN_AAD_VERSION:
            raise ValueError(ENVELOPE_VALUE_ERROR)
        _check_bytes(self.dek_id, DEK_ID_BYTE_LENGTH, DEK_ID_BYTE_LENGTH)
        _check_name(self.provider_id)
        _check_name(self.kek_id)
        _check_number(self.kek_version)
        _check_bytes(self.wrapped_key, 1, MAXIMUM_WRAPPED_KEY_BYTE_LENGTH)
        _check_bytes(self.payload, SEALED_OVERHEAD_BYTE_LENGTH + 1, None)
        if type(self.lookup_digest) is not bytes:
            raise TypeError(LOOKUP_TAG_ERROR)
        if len(self.lookup_digest) != LOOKUP_TAG_BYTE_LENGTH:
            raise ValueError(LOOKUP_TAG_ERROR)


class NicknameProtector(Protocol):
    """Encrypts and decrypts the nickname of one client of one organization.

    Any exception of an implementation is answered as unavailable storage.
    """

    def protect(
        self,
        *,
        organization_id: int,
        client_id: int,
        revision: int,
        nickname: str,
        key_text: str,
    ) -> ProtectedNickname:
        """Return the protected form of an accepted nickname.

        key_text is uniqueness_key(nickname), the input of the lookup digest.
        """
        ...

    def reveal(
        self,
        *,
        organization_id: int,
        client_id: int,
        revision: int,
        protected: ProtectedNickname,
    ) -> str:
        """Return the nickname."""
        ...


class AliasClientStore(Protocol):
    """The database operations of alias clients, in the caller's transaction.

    A row is a dictionary with the keys "id", "revision", "archived_at" and
    "protected_nickname". It may also carry the person columns of the row,
    which must all be empty.
    """

    def reserve_client_id(self, cursor: object) -> int:
        """Return a new client id, which the AAD needs before encryption."""
        ...

    def insert(
        self,
        cursor: object,
        *,
        organization_id: int,
        actor_id: int,
        client_id: int,
        revision: int,
        protected: ProtectedNickname,
    ) -> None:
        ...

    def select(
        self,
        cursor: object,
        *,
        organization_id: int,
        client_id: int,
        for_update: bool = False,
    ) -> dict | None:
        """Return one row, locked until the transaction ends with for_update."""
        ...

    def select_active(
        self, cursor: object, *, organization_id: int, after_id: int, limit: int
    ) -> list[dict]:
        """Return at most limit active rows with an id above after_id, by id."""
        ...

    def update(
        self,
        cursor: object,
        *,
        organization_id: int,
        actor_id: int,
        client_id: int,
        revision: int,
        protected: ProtectedNickname,
    ) -> bool:
        ...

    def archive(
        self, cursor: object, *, organization_id: int, actor_id: int, client_id: int
    ) -> bool:
        ...

    def restore(
        self, cursor: object, *, organization_id: int, actor_id: int, client_id: int
    ) -> bool:
        """Make an archived client active again. Its nickname stayed reserved."""
        ...


def is_safe_to_store(protected: object, nickname: str, key_text: str) -> bool:
    """Refuse a result that is visibly not a protection of the nickname.

    A tripwire against a wrong implementation, such as one that only encodes
    the text or uses an unkeyed digest. It cannot prove that a value is
    encrypted or that a tag is keyed: that belongs to the review of SEC-V1-05.
    """
    if type(protected) is not ProtectedNickname:
        return False
    plain = nickname.encode("utf-8")
    if len(protected.payload) < len(plain) + SEALED_OVERHEAD_BYTE_LENGTH:
        return False
    if len(plain) >= SEARCHED_TEXT_BYTE_LENGTH:
        if plain in protected.payload:
            return False
        if plain in protected.wrapped_key:
            return False
    key_bytes = key_text.encode("utf-8")
    if len(key_bytes) >= SEARCHED_TEXT_BYTE_LENGTH:
        if key_bytes in protected.payload:
            return False
        if key_bytes in protected.wrapped_key:
            return False
    for text in (plain, key_bytes):
        if protected.lookup_digest == hashlib.sha256(text).digest():
            return False
    return True


def _unavailable() -> NoReturn:
    raise AliasStorageUnavailableError(STORAGE_UNAVAILABLE_ERROR)


class UnavailableNicknameProtector:
    """The protector until SEC-V1-05 provides one. Refuses every call."""

    def protect(self, **values: object) -> NoReturn:
        _unavailable()

    def reveal(self, **values: object) -> NoReturn:
        _unavailable()


class UnavailableAliasClientStore:
    """The store until the migration exists. Refuses every call."""

    def reserve_client_id(self, cursor: object) -> NoReturn:
        _unavailable()

    def insert(self, cursor: object, **values: object) -> NoReturn:
        _unavailable()

    def select(self, cursor: object, **values: object) -> NoReturn:
        _unavailable()

    def select_active(self, cursor: object, **values: object) -> NoReturn:
        _unavailable()

    def update(self, cursor: object, **values: object) -> NoReturn:
        _unavailable()

    def archive(self, cursor: object, **values: object) -> NoReturn:
        _unavailable()

    def restore(self, cursor: object, **values: object) -> NoReturn:
        _unavailable()
