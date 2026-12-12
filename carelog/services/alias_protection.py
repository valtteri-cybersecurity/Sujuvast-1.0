"""The protection and storage interfaces of the alias nickname.

The nickname (UI term Kutsumanimi) is personal data and is never stored or
logged in clear text, and no unkeyed digest of it is stored either
(PRIV-PROF-002 and 005). Neither the encryption nor the storage exists yet:

    NicknameProtector   needs a data key and a separate lookup key for each
                        organization and an approved AAD version and field for
                        the nickname (SEC-V1-05)
    AliasClientStore    needs the columns of a database migration

Until both exist, the only implementations here refuse every call, so nothing
can be saved. The store interface takes only a ProtectedNickname, never a
text, so an implementation is never given the clear nickname.

Requirements of an implementation:

    - the protector binds the organization and the client id into the AAD and
      uses only values of the authorized server state
    - the lookup tag is a keyed MAC (HMAC-SHA-256) with the lookup key of the
      organization. Equal nicknames are allowed (UD-08), so a tag is for
      lookup only and is never a unique identifier
    - the store reads and changes only rows of the alias profile, always of
      the given organization, and writes no person column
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

# The messages are fixed so that no value ever appears in them.
STORAGE_UNAVAILABLE_ERROR = "Alias storage is not available"
SEALED_VALUE_ERROR = "sealed_value must be bytes of a sealed text"
LOOKUP_TAG_ERROR = "lookup_tag must be 32 bytes"


@dataclass(frozen=True, kw_only=True)
class ProtectedNickname:
    """An encrypted nickname and its keyed lookup tag.

    The sealed value is the stored form of the encrypted envelope. This layer
    treats it as opaque: only the security package may use the primitives.
    """

    # Both are kept out of logs.
    sealed_value: bytes = field(repr=False)
    lookup_tag: bytes = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.sealed_value) is not bytes:
            raise TypeError(SEALED_VALUE_ERROR)
        if len(self.sealed_value) <= SEALED_OVERHEAD_BYTE_LENGTH:
            raise ValueError(SEALED_VALUE_ERROR)
        if type(self.lookup_tag) is not bytes:
            raise TypeError(LOOKUP_TAG_ERROR)
        if len(self.lookup_tag) != LOOKUP_TAG_BYTE_LENGTH:
            raise ValueError(LOOKUP_TAG_ERROR)


class NicknameProtector(Protocol):
    """Encrypts and decrypts the nickname of one client of one organization.

    Any exception of an implementation is answered as unavailable storage.
    """

    def protect(
        self, *, organization_id: int, client_id: int, nickname: str
    ) -> ProtectedNickname:
        """Return the protected form of an accepted nickname."""
        ...

    def reveal(
        self, *, organization_id: int, client_id: int, protected: ProtectedNickname
    ) -> str:
        """Return the nickname."""
        ...


class AliasClientStore(Protocol):
    """The database operations of alias clients, in the caller's transaction.

    A row is a dictionary with the keys "id", "archived_at" and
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
        protected: ProtectedNickname,
    ) -> None:
        ...

    def select(
        self, cursor: object, *, organization_id: int, client_id: int
    ) -> dict | None:
        ...

    def select_active(self, cursor: object, *, organization_id: int) -> list[dict]:
        ...

    def update(
        self,
        cursor: object,
        *,
        organization_id: int,
        actor_id: int,
        client_id: int,
        protected: ProtectedNickname,
    ) -> bool:
        ...

    def archive(
        self, cursor: object, *, organization_id: int, actor_id: int, client_id: int
    ) -> bool:
        ...


def is_safe_to_store(protected: object, nickname: str) -> bool:
    """Refuse a result that is visibly not a protection of the nickname.

    A tripwire against a wrong implementation, such as one that only encodes
    the text or uses an unkeyed digest. It cannot prove that a value is
    encrypted or that a tag is keyed: that belongs to the review of SEC-V1-05.
    """
    if type(protected) is not ProtectedNickname:
        return False
    plain = nickname.encode("utf-8")
    if len(protected.sealed_value) < len(plain) + SEALED_OVERHEAD_BYTE_LENGTH:
        return False
    if len(plain) >= SEARCHED_TEXT_BYTE_LENGTH:
        if plain in protected.sealed_value:
            return False
    if protected.lookup_tag == hashlib.sha256(plain).digest():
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
