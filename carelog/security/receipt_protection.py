"""The protection of receipts for the service layer (RECEIPT-SEC-01).

The receipt service never handles keys, AAD, bindings or primitives. It
names only the functions and errors of this module, which build the
organization binding from the organization id of the authorized actor
(client 0 and profile type 0: an expense has no fixed client), and seal or
open with the version 2 envelope code:

    details  the merchant and the notes as one value of the field
             EXPENSE_RECEIPT_DETAILS; record = expense id, revision = the
             receipt's revision;
    files    one data key per file version, chunked payload format 2;
             record = expense id, revision = attachment id.

Sealing is refused with ReceiptProtectionClosedError while the write gate
of version 2 is closed. Opening is not gated. Any refused stored value gives
ReceiptDataRejectedError, any key failure ReceiptKeyUnavailableError; the
messages are fixed and hold no value.
"""

from carelog.security import envelope
from carelog.security.aad import EXPENSE_RECEIPT_DETAILS
from carelog.security.aad import PROFILE_TYPE_NONE
from carelog.security.aad import OrganizationBinding
from carelog.security.errors import EncryptedDataError
from carelog.security.errors import KeyUnavailableError
from carelog.security.key_management import wrapped_data_key_from_storage


CLOSED_ERROR = "receipt protection is not enabled"
KEY_ERROR = "receipt protection key is not available"
REJECTED_ERROR = "protected receipt data was rejected"


class ReceiptProtectionClosedError(RuntimeError):
    """The write gate of version 2 is closed: nothing can be sealed."""


class ReceiptKeyUnavailableError(RuntimeError):
    """The key provider did not give a key."""


class ReceiptDataRejectedError(RuntimeError):
    """A stored value or object failed its checks. Never partial content."""


def require_receipt_sealing() -> None:
    """Raise ReceiptProtectionClosedError unless sealing is enabled."""
    try:
        envelope.require_organization_sealing()
    except KeyUnavailableError:
        raise ReceiptProtectionClosedError(CLOSED_ERROR) from None


def _binding(organization_id):
    return OrganizationBinding(
        organization_id=organization_id,
        client_id=0,
        profile_type=PROFILE_TYPE_NONE,
    )


def seal_receipt_details(provider, *, scope_id: bytes, organization_id: int,
                         expense_id: int, revision: int, plaintext: bytes) -> dict:
    """Seal the details and return the values of the details_* columns."""
    require_receipt_sealing()
    try:
        sealed = envelope.seal_organization_field(
            provider,
            scope_id=scope_id,
            field=EXPENSE_RECEIPT_DETAILS,
            record_id=expense_id,
            revision=revision,
            binding=_binding(organization_id),
            plaintext=plaintext,
        )
    except KeyUnavailableError:
        raise ReceiptKeyUnavailableError(KEY_ERROR) from None

    return {
        "aad_version": sealed.aad_version,
        "dek_id": sealed.dek_id,
        "provider_id": sealed.wrapped.provider_id,
        "kek_id": sealed.wrapped.kek_id,
        "kek_version": sealed.wrapped.kek_version,
        "wrapped_key": sealed.wrapped.wrapped_key,
        "payload": sealed.payload,
    }


def open_receipt_details(provider, *, scope_id: bytes, organization_id: int,
                         expense_id: int, revision: int, stored: dict) -> bytes:
    """Return the plaintext of stored details, or raise."""
    try:
        sealed = envelope.encrypted_envelope_from_storage(
            aad_version=stored["aad_version"],
            dek_id=stored["dek_id"],
            provider_id=stored["provider_id"],
            kek_id=stored["kek_id"],
            kek_version=stored["kek_version"],
            wrapped_key=stored["wrapped_key"],
            payload=stored["payload"],
        )
        return envelope.open_organization_field(
            provider,
            sealed,
            scope_id=scope_id,
            field=EXPENSE_RECEIPT_DETAILS,
            record_id=expense_id,
            revision=revision,
            binding=_binding(organization_id),
        )
    except KeyUnavailableError:
        raise ReceiptKeyUnavailableError(KEY_ERROR) from None
    except (EncryptedDataError, KeyError, TypeError, ValueError):
        raise ReceiptDataRejectedError(REJECTED_ERROR) from None


def seal_receipt_file(provider, *, scope_id: bytes, organization_id: int, expense_id: int,
                      attachment_id: int, plaintext: bytes) -> dict:
    """Seal one file version. Returns the row values and the object."""
    require_receipt_sealing()
    try:
        sealed = envelope.seal_organization_file(
            provider,
            scope_id=scope_id,
            binding=_binding(organization_id),
            expense_id=expense_id,
            attachment_id=attachment_id,
            plaintext=plaintext,
        )
    except KeyUnavailableError:
        raise ReceiptKeyUnavailableError(KEY_ERROR) from None

    return {
        "aad_version": sealed.aad_version,
        "dek_id": sealed.dek_id,
        "provider_id": sealed.wrapped.provider_id,
        "kek_id": sealed.wrapped.kek_id,
        "kek_version": sealed.wrapped.kek_version,
        "wrapped_key": sealed.wrapped.wrapped_key,
        "plaintext_size": sealed.plaintext_size,
        "chunk_size": sealed.chunk_size,
        "ciphertext_size": len(sealed.stored_object),
        "ciphertext_sha256": sealed.object_sha256,
        "stored_object": sealed.stored_object,
    }


def open_receipt_file(provider, *, scope_id: bytes, organization_id: int, expense_id: int,
                      attachment_id: int, stored: dict, stored_object: bytes):
    """Return the chunk iterator of an authentic file version, or raise."""
    try:
        wrapped = wrapped_data_key_from_storage(
            provider_id=stored["provider_id"],
            kek_id=stored["kek_id"],
            kek_version=stored["kek_version"],
            wrapped_key=stored["wrapped_key"],
        )
        return envelope.open_organization_file(
            provider,
            scope_id=scope_id,
            binding=_binding(organization_id),
            expense_id=expense_id,
            attachment_id=attachment_id,
            aad_version=stored["aad_version"],
            dek_id=stored["dek_id"],
            wrapped=wrapped,
            plaintext_size=stored["plaintext_size"],
            chunk_size=stored["chunk_size"],
            object_sha256=stored["ciphertext_sha256"],
            stored_object=stored_object,
        )
    except KeyUnavailableError:
        raise ReceiptKeyUnavailableError(KEY_ERROR) from None
    except (EncryptedDataError, KeyError, TypeError, ValueError):
        raise ReceiptDataRejectedError(REJECTED_ERROR) from None
