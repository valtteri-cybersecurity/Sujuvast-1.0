"""Envelope encryption of one field value (SEC-09).

Every sealing attempt asks the key provider for a new data encryption key (DEK),
encrypts exactly once with it and returns an EncryptedEnvelope. The envelope
holds only the wrapped form of the DEK, so it can be stored as it is.

The scope id, field, record id and revision must come from trusted server state
after the user has been authorized, never from a request body or from the
envelope. Only the DEK id is read from the protected envelope metadata.

A caller that retries after a failed or uncertain write must either store a
finished envelope again unchanged or call seal_field again, which creates a new
DEK. This module has no way to encrypt with an existing DEK.

No plaintext DEK is cached or kept after a call has ended, so nothing is shared
between requests, transaction retries or serverless invocations. Python bytes
cannot be erased reliably, so a key may still remain in process memory.

Error contract:

    TypeError, ValueError   the calling code passed a wrong argument
    EncryptedDataError      the envelope or its wrapped key was rejected
    KeyUnavailableError     a key or the key provider cannot be used

A service must give the same generic response for the last two.

AAD versions (SEC-V1-05). seal_field and open_field handle version 1 only.
seal_organization_field and open_organization_field handle version 2 only and
always need an OrganizationBinding; their key context carries the organization
id. Each opener refuses an envelope of the other version with
EncryptedDataError before any key provider call. The version is chosen by the
caller's trusted context, never by stored data, and a failure is never retried
with another version. Nothing falls back to clear text.
"""

import secrets
from dataclasses import dataclass
from dataclasses import field as dataclass_field

from carelog.security.aad import DEK_ID_BYTE_LENGTH
from carelog.security.aad import EXPENSE_ATTACHMENT_CONTENT
from carelog.security.aad import DEK_ID_TYPE_ERROR
from carelog.security.aad import DEK_ID_VALUE_ERROR
from carelog.security.aad import OrganizationBinding
from carelog.security.aad import build_field_aad
from carelog.security.aad import build_organization_field_aad
from carelog.security.aad import check_organization_binding
from carelog.security.aead import MAX_PLAINTEXT_BYTE_LENGTH
from carelog.security.aead import PLAINTEXT_LENGTH_ERROR
from carelog.security.aead import PLAINTEXT_TYPE_ERROR
from carelog.security.aead import decrypt_bytes
from carelog.security.aead import encrypt_bytes
from carelog.security.aead import validate_payload
from carelog.security.chunked_aead import MAX_CHUNK_BYTE_LENGTH
from carelog.security.chunked_aead import check_stored_object
from carelog.security.chunked_aead import encrypt_chunked
from carelog.security.chunked_aead import object_digest
from carelog.security.chunked_aead import object_size
from carelog.security.chunked_aead import open_chunked
from carelog.security.errors import EncryptedDataError
from carelog.security.errors import KeyUnavailableError
from carelog.security.key_management import KeyContext
from carelog.security.key_management import RuntimeKeyProvider
from carelog.security.key_management import WrappedDataKey
from carelog.security.key_management import check_wrapped_data_key
from carelog.security.key_management import create_checked_data_key
from carelog.security.key_management import is_valid_wrapped_data_key
from carelog.security.key_management import key_purpose_for_id
from carelog.security.key_management import unwrap_checked_data_key
from carelog.security.key_management import wrapped_data_key_from_storage

# The AAD version of seal_field and open_field. A new version must be added
# explicitly, together with its own way to build the AAD. A stored value is
# never tried with another version after a failure.
ENVELOPE_AAD_VERSION = 1
# The AAD version of seal_organization_field and open_organization_field.
ORGANIZATION_ENVELOPE_AAD_VERSION = 2
# Exactly these versions can be stored. Every other value is refused.
SUPPORTED_AAD_VERSIONS = (ENVELOPE_AAD_VERSION, ORGANIZATION_ENVELOPE_AAD_VERSION)

# A field is a (purpose id, resource id, field id) tuple, see aad.py.
FIELD_PART_COUNT = 3

# Error messages are fixed so that keys and input values never appear in them.
AAD_VERSION_TYPE_ERROR = "aad_version must be int"
AAD_VERSION_VALUE_ERROR = "unsupported aad_version"
WRAPPED_VALUE_ERROR = "invalid wrapped key"
FIELD_TYPE_ERROR = "field must be tuple"
FIELD_LENGTH_ERROR = "unsupported field context"
ENVELOPE_TYPE_ERROR = "envelope must be EncryptedEnvelope"
REJECTED_ENVELOPE_ERROR = "encrypted envelope was rejected"
RANDOM_SOURCE_ERROR = "random source returned an unusable value"
ORGANIZATION_SEALING_CLOSED_ERROR = "organization field sealing is not enabled"

# The write gate of AAD version 2 (SEC-INTEGRATION-FINAL). Version 2 is
# passive code: no value may be sealed under it until disaster recovery can
# verify version 2 values and the other activation conditions are met. While
# this is not exactly True, seal_organization_field refuses before any random
# value, AAD or key provider call, and so does the reseal of a version 2
# value. Opening a version 2 value is not gated. It is trusted code and never
# comes from the environment or a setting: only a reviewed code change opens
# it.
ORGANIZATION_SEALING_ENABLED = False


@dataclass(frozen=True, kw_only=True)
class EncryptedEnvelope:
    """One encrypted value and everything stored with it.

    The object cannot be changed after it is created. It never holds a
    plaintext key or plaintext data.
    """

    aad_version: int
    dek_id: bytes
    wrapped: WrappedDataKey
    # Encrypted bytes are kept out of logs.
    payload: bytes = dataclass_field(repr=False)

    def __post_init__(self) -> None:
        self.check_values()

    def check_values(self) -> None:
        """Raise an error unless every value is acceptable.

        A wrong type raises TypeError, an unacceptable value raises ValueError
        and a malformed payload raises EncryptedDataError. Passing this check
        does not prove that the data is authentic.
        """
        _check_aad_version(self.aad_version)
        _check_dek_id(self.dek_id)
        check_wrapped_data_key(self.wrapped)
        if not is_valid_wrapped_data_key(self.wrapped):
            raise ValueError(WRAPPED_VALUE_ERROR)
        validate_payload(self.payload)


def encrypted_envelope_from_storage(
    *,
    aad_version: int,
    dek_id: bytes,
    provider_id: str,
    kek_id: str,
    kek_version: int,
    wrapped_key: bytes,
    payload: bytes,
) -> EncryptedEnvelope:
    """Build an EncryptedEnvelope from values that were read from storage.

    Any unacceptable value means that the stored data was damaged or changed,
    so it raises EncryptedDataError.
    """
    wrapped = wrapped_data_key_from_storage(
        provider_id=provider_id,
        kek_id=kek_id,
        kek_version=kek_version,
        wrapped_key=wrapped_key,
    )

    envelope = None
    try:
        envelope = EncryptedEnvelope(
            aad_version=aad_version,
            dek_id=dek_id,
            wrapped=wrapped,
            payload=payload,
        )
    except (TypeError, ValueError):
        # The new error is raised below, outside this block, so that the first
        # error is not attached to it in the exception chain.
        pass

    if envelope is None:
        raise EncryptedDataError(REJECTED_ENVELOPE_ERROR)

    return envelope


def seal_field(
    provider: RuntimeKeyProvider,
    *,
    scope_id: bytes,
    field: tuple[int, int, int],
    record_id: int,
    revision: int,
    plaintext: bytes,
) -> EncryptedEnvelope:
    """Encrypt one field value with a new data key.

    All input is checked before the provider is asked for a key. Any error
    means that no envelope was produced.
    """
    _check_plaintext(plaintext)
    _check_field_shape(field)

    dek_id = secrets.token_bytes(DEK_ID_BYTE_LENGTH)
    # An id of only zero bytes means that the random source is broken.
    if dek_id == bytes(DEK_ID_BYTE_LENGTH):
        raise KeyUnavailableError(RANDOM_SOURCE_ERROR)

    # Building the AAD and the context also checks the remaining input.
    aad = _build_envelope_aad(scope_id, field, record_id, revision, dek_id)
    context = _build_key_context(scope_id, field)

    # The data key is used for this one encryption only. It is a local value,
    # so it is not available to any later call.
    generated = create_checked_data_key(provider, context=context)
    payload = encrypt_bytes(generated.plaintext_key, plaintext, aad)

    return EncryptedEnvelope(
        aad_version=ENVELOPE_AAD_VERSION,
        dek_id=dek_id,
        wrapped=generated.wrapped,
        payload=payload,
    )


def open_field(
    provider: RuntimeKeyProvider,
    envelope: EncryptedEnvelope,
    *,
    scope_id: bytes,
    field: tuple[int, int, int],
    record_id: int,
    revision: int,
) -> bytes:
    """Return the plaintext of an authentic envelope or raise an error.

    The envelope and the expected context are checked before the provider is
    asked to unwrap the data key. Every call unwraps the key again. Only an
    envelope of AAD version 1 is opened; version 2 needs
    open_organization_field.
    """
    _check_envelope(envelope)
    _check_envelope_version(envelope, ENVELOPE_AAD_VERSION)
    _check_field_shape(field)

    aad = _build_envelope_aad(
        scope_id, field, record_id, revision, envelope.dek_id
    )
    context = _build_key_context(scope_id, field)

    plaintext_key = unwrap_checked_data_key(
        provider, envelope.wrapped, context=context
    )

    # Plaintext is returned only if the authentication succeeds.
    return decrypt_bytes(plaintext_key, envelope.payload, aad)


def seal_organization_field(
    provider: RuntimeKeyProvider,
    *,
    scope_id: bytes,
    field: tuple[int, int, int],
    record_id: int,
    revision: int,
    binding: OrganizationBinding,
    plaintext: bytes,
) -> EncryptedEnvelope:
    """Encrypt one field value of an organization with a new data key.

    AAD version 2: the organization, the client, the profile type and the
    blind index of the binding are authenticated, and the key context carries
    the organization id. All input is checked before the provider is asked
    for a key. Any error means that no envelope was produced. While the write
    gate ORGANIZATION_SEALING_ENABLED is closed, every call is refused with
    KeyUnavailableError before anything else happens.
    """
    require_organization_sealing()
    _check_plaintext(plaintext)
    _check_field_shape(field)
    check_organization_binding(binding)

    dek_id = secrets.token_bytes(DEK_ID_BYTE_LENGTH)
    # An id of only zero bytes means that the random source is broken.
    if dek_id == bytes(DEK_ID_BYTE_LENGTH):
        raise KeyUnavailableError(RANDOM_SOURCE_ERROR)

    # Building the AAD and the context also checks the remaining input.
    aad = _build_organization_aad(
        scope_id, field, record_id, revision, binding, dek_id
    )
    context = _build_organization_key_context(scope_id, field, binding)

    generated = create_checked_data_key(provider, context=context)
    payload = encrypt_bytes(generated.plaintext_key, plaintext, aad)

    return EncryptedEnvelope(
        aad_version=ORGANIZATION_ENVELOPE_AAD_VERSION,
        dek_id=dek_id,
        wrapped=generated.wrapped,
        payload=payload,
    )


def require_organization_sealing() -> None:
    """Raise KeyUnavailableError unless the version 2 write gate is open.

    Only the exact value True opens it; any other value, also a truthy one,
    keeps it closed.
    """
    if ORGANIZATION_SEALING_ENABLED is not True:
        raise KeyUnavailableError(ORGANIZATION_SEALING_CLOSED_ERROR)


def open_organization_field(
    provider: RuntimeKeyProvider,
    envelope: EncryptedEnvelope,
    *,
    scope_id: bytes,
    field: tuple[int, int, int],
    record_id: int,
    revision: int,
    binding: OrganizationBinding,
) -> bytes:
    """Return the plaintext of an authentic version 2 envelope or raise.

    The envelope, its version and the expected context are checked before the
    provider is asked to unwrap the data key. An envelope of version 1 is
    refused with EncryptedDataError and is never opened as version 1.
    """
    _check_envelope(envelope)
    _check_envelope_version(envelope, ORGANIZATION_ENVELOPE_AAD_VERSION)
    _check_field_shape(field)
    check_organization_binding(binding)

    aad = _build_organization_aad(
        scope_id, field, record_id, revision, binding, envelope.dek_id
    )
    context = _build_organization_key_context(scope_id, field, binding)

    plaintext_key = unwrap_checked_data_key(
        provider, envelope.wrapped, context=context
    )

    # Plaintext is returned only if the authentication succeeds.
    return decrypt_bytes(plaintext_key, envelope.payload, aad)


def _build_organization_aad(
    scope_id: bytes,
    field: tuple[int, int, int],
    record_id: int,
    revision: int,
    binding: OrganizationBinding,
    dek_id: bytes,
) -> bytes:
    """Return the version 2 AAD of the trusted context and the DEK id."""
    purpose_id, resource_id, field_id = field

    return build_organization_field_aad(
        scope_id=scope_id,
        purpose_id=purpose_id,
        resource_id=resource_id,
        field_id=field_id,
        binding=binding,
        record_id=record_id,
        revision=revision,
        dek_id=dek_id,
    )


def _build_organization_key_context(
    scope_id: bytes, field: tuple[int, int, int], binding: OrganizationBinding
) -> KeyContext:
    """Return the key context of version 2, with the organization id."""
    purpose_id = field[0]

    return KeyContext(
        scope_id=scope_id,
        key_purpose=key_purpose_for_id(purpose_id),
        organization_id=binding.organization_id,
    )


def _check_envelope_version(envelope: EncryptedEnvelope, expected: int) -> None:
    """Raise EncryptedDataError unless the envelope has the expected version.

    The version decides how the AAD is built, so a stored value of another
    version is refused and never tried as the other version.
    """
    if envelope.aad_version != expected:
        raise EncryptedDataError(REJECTED_ENVELOPE_ERROR)


def _build_envelope_aad(
    scope_id: bytes,
    field: tuple[int, int, int],
    record_id: int,
    revision: int,
    dek_id: bytes,
) -> bytes:
    """Return the version 1 AAD of the trusted context and the DEK id."""
    purpose_id, resource_id, field_id = field

    return build_field_aad(
        scope_id=scope_id,
        purpose_id=purpose_id,
        resource_id=resource_id,
        field_id=field_id,
        record_id=record_id,
        revision=revision,
        dek_id=dek_id,
    )


def _build_key_context(
    scope_id: bytes, field: tuple[int, int, int]
) -> KeyContext:
    """Return the key context that matches the purpose of the field."""
    purpose_id = field[0]

    return KeyContext(
        scope_id=scope_id, key_purpose=key_purpose_for_id(purpose_id)
    )


def _check_envelope(envelope: EncryptedEnvelope) -> None:
    """Raise an error unless the value is a complete and valid envelope."""
    if type(envelope) is not EncryptedEnvelope:
        raise TypeError(ENVELOPE_TYPE_ERROR)

    # Check the contents again, because an object can be built or changed
    # without calling __post_init__.
    is_valid = True
    try:
        envelope.check_values()
    except (AttributeError, TypeError, ValueError):
        is_valid = False
    if not is_valid:
        raise EncryptedDataError(REJECTED_ENVELOPE_ERROR)


def _check_aad_version(aad_version: int) -> None:
    """Raise an error unless the AAD version is explicitly supported."""
    # Compare the exact type, because True would otherwise be equal to 1.
    if type(aad_version) is not int:
        raise TypeError(AAD_VERSION_TYPE_ERROR)
    if aad_version not in SUPPORTED_AAD_VERSIONS:
        raise ValueError(AAD_VERSION_VALUE_ERROR)


def _check_dek_id(dek_id: bytes) -> None:
    """Raise an error unless the DEK id is usable."""
    if type(dek_id) is not bytes:
        raise TypeError(DEK_ID_TYPE_ERROR)
    if len(dek_id) != DEK_ID_BYTE_LENGTH:
        raise ValueError(DEK_ID_VALUE_ERROR)
    if dek_id == bytes(DEK_ID_BYTE_LENGTH):
        raise ValueError(DEK_ID_VALUE_ERROR)


def _check_field_shape(field: tuple[int, int, int]) -> None:
    """Raise an error unless the field is a tuple of three parts.

    The AAD builder checks that the three codes form an approved field.
    """
    if type(field) is not tuple:
        raise TypeError(FIELD_TYPE_ERROR)
    if len(field) != FIELD_PART_COUNT:
        raise ValueError(FIELD_LENGTH_ERROR)


def _check_plaintext(plaintext: bytes) -> None:
    """Raise an error unless the plaintext can be encrypted.

    The encryption primitive checks this too, but a wrong value must be
    rejected before a data key is created.
    """
    if type(plaintext) is not bytes:
        raise TypeError(PLAINTEXT_TYPE_ERROR)
    if len(plaintext) > MAX_PLAINTEXT_BYTE_LENGTH:
        raise ValueError(PLAINTEXT_LENGTH_ERROR)


# Receipt files (RECEIPT-SEC-01). One new data key per stored file version;
# the plaintext data key stays a local variable of these functions and the
# chunked AEAD code and is never given to a caller (S1). The AAD is version 2
# of EXPENSE_ATTACHMENT_CONTENT: organization, record = expense id, revision
# = attachment id, client 0 and profile type 0 (an expense has no fixed
# client, so a new visit link needs no new encryption).


@dataclass(frozen=True, kw_only=True)
class SealedFile:
    """A sealed receipt file: the values of its database row and its object.

    It never holds a plaintext key or plaintext data.
    """

    aad_version: int
    dek_id: bytes
    wrapped: WrappedDataKey
    plaintext_size: int
    chunk_size: int
    object_sha256: bytes
    # Encrypted bytes are kept out of logs.
    stored_object: bytes = dataclass_field(repr=False)


def seal_organization_file(
    provider: RuntimeKeyProvider,
    *,
    scope_id: bytes,
    binding: OrganizationBinding,
    expense_id: int,
    attachment_id: int,
    plaintext: bytes,
    chunk_size: int = MAX_CHUNK_BYTE_LENGTH,
) -> SealedFile:
    """Encrypt one receipt file version with a new data key.

    Gated like seal_organization_field: while ORGANIZATION_SEALING_ENABLED is
    closed, every call is refused with KeyUnavailableError before anything
    else. All input is checked before the provider is asked for a key.
    """
    require_organization_sealing()
    if type(plaintext) is not bytes:
        raise TypeError(PLAINTEXT_TYPE_ERROR)
    check_organization_binding(binding)

    dek_id = secrets.token_bytes(DEK_ID_BYTE_LENGTH)
    if dek_id == bytes(DEK_ID_BYTE_LENGTH):
        raise KeyUnavailableError(RANDOM_SOURCE_ERROR)

    field = EXPENSE_ATTACHMENT_CONTENT
    # Building the AAD checks the binding rule, the ids and the scope.
    aad = _build_organization_aad(scope_id, field, expense_id, attachment_id, binding, dek_id)
    context = _build_organization_key_context(scope_id, field, binding)
    # The sizes are checked before the key call (object_size raises).
    object_size(len(plaintext), chunk_size)

    generated = create_checked_data_key(provider, context=context)
    stored_object = encrypt_chunked(generated.plaintext_key, plaintext, aad, chunk_size)

    return SealedFile(
        aad_version=ORGANIZATION_ENVELOPE_AAD_VERSION,
        dek_id=dek_id,
        wrapped=generated.wrapped,
        plaintext_size=len(plaintext),
        chunk_size=chunk_size,
        object_sha256=object_digest(stored_object),
        stored_object=stored_object,
    )


def open_organization_file(
    provider: RuntimeKeyProvider,
    *,
    scope_id: bytes,
    binding: OrganizationBinding,
    expense_id: int,
    attachment_id: int,
    aad_version: int,
    dek_id: bytes,
    wrapped: WrappedDataKey,
    plaintext_size: int,
    chunk_size: int,
    object_sha256: bytes,
    stored_object: bytes,
):
    """Return an iterator of the plaintext chunks of an authentic file.

    The stored values are checked first, and the object's digest, size and
    format are checked without a key, so a damaged or swapped object is
    refused before the provider is called. The whole object is authenticated
    before the iterator is returned (no partial content). Opening is not
    gated, like open_organization_field.
    """
    if type(aad_version) is not int or aad_version != ORGANIZATION_ENVELOPE_AAD_VERSION:
        raise EncryptedDataError(REJECTED_ENVELOPE_ERROR)
    _check_stored_dek_id(dek_id)
    check_wrapped_data_key(wrapped)
    if not is_valid_wrapped_data_key(wrapped):
        raise EncryptedDataError(REJECTED_ENVELOPE_ERROR)
    check_organization_binding(binding)
    check_stored_object(
        stored_object,
        plaintext_size=plaintext_size,
        chunk_size=chunk_size,
        expected_digest=object_sha256,
    )

    field = EXPENSE_ATTACHMENT_CONTENT
    aad = _build_organization_aad(scope_id, field, expense_id, attachment_id, binding, dek_id)
    context = _build_organization_key_context(scope_id, field, binding)

    plaintext_key = unwrap_checked_data_key(provider, wrapped, context=context)
    return open_chunked(
        plaintext_key,
        stored_object,
        aad,
        plaintext_size=plaintext_size,
        chunk_size=chunk_size,
        expected_digest=object_sha256,
    )


def _check_stored_dek_id(dek_id: bytes) -> None:
    """A stored DEK id of a wrong form is damaged data."""
    is_valid = True
    try:
        _check_dek_id(dek_id)
    except (TypeError, ValueError):
        is_valid = False
    if not is_valid:
        raise EncryptedDataError(REJECTED_ENVELOPE_ERROR)
