"""DEK reseal of one stored value (SEC-11).

A reseal decrypts a value and encrypts it again with a new data key, nonce and
dek_id. The logical revision stays the same, because the content does not
change. It is needed when a data key may have been exposed: a KEK rewrap keeps
the data key and therefore repairs nothing in that case. A reseal protects the
new copy only. It cannot make an already disclosed value confidential again,
and old copies in history, exports and backups keep the old data key.

This is the only maintenance operation that handles plaintext. It belongs to an
isolated, temporary and separately authorized workload with its own
credentials, never to the rewrap maintenance or to the running application.

A value under a quarantined key cannot be unwrapped. It must first be moved to
an approved key with the separately authorized rewrap, and then resealed.

The protocol is the same as in key_rotation.py: read, build a new envelope,
verify it independently and commit with compare-and-swap. A repeated or
discarded attempt always uses a new data key.

AAD version 2 (SEC-V1-05): the trusted location decides the version. A value
with a binding is opened and sealed again with open_organization_field and
seal_organization_field and the same binding, so the record, the revision and
the binding stay the same. A stored envelope of the other version is refused
by read_checked_envelope. While the version 2 write gate is closed
(envelope.ORGANIZATION_SEALING_ENABLED), the reseal of a version 2 value is
refused before the store is read or any key is used, so the stored value
stays as it is.
"""

from dataclasses import dataclass

from carelog.security.aad import DEK_ID_BYTE_LENGTH
from carelog.security.envelope import EncryptedEnvelope
from carelog.security.envelope import open_field
from carelog.security.envelope import open_organization_field
from carelog.security.envelope import require_organization_sealing
from carelog.security.envelope import seal_field
from carelog.security.envelope import seal_organization_field
from carelog.security.key_management import RuntimeKeyProvider
from carelog.security.key_management import WrappedDataKey
from carelog.security.key_management import check_wrapped_data_key
from carelog.security.key_rotation import OUTCOME_ALREADY_APPLIED
from carelog.security.key_rotation import OUTCOME_CONFLICT
from carelog.security.key_rotation import TASK_TYPE_ERROR
from carelog.security.key_rotation import TASK_VALUE_ERROR
from carelog.security.key_rotation import EnvelopeStore
from carelog.security.key_rotation import FieldLocation
from carelog.security.key_rotation import StoredEnvelope
from carelog.security.key_rotation import Verifier
from carelog.security.key_rotation import check_location
from carelog.security.key_rotation import check_positive_number
from carelog.security.key_rotation import commit_envelope
from carelog.security.key_rotation import read_checked_envelope
from carelog.security.key_rotation import require_verified


@dataclass(frozen=True, kw_only=True)
class ResealTask:
    """The request to reseal one stored value, made from trusted state."""

    location: FieldLocation
    revision: int
    expected_generation: int
    expected_wrapped: WrappedDataKey
    expected_dek_id: bytes

    def __post_init__(self) -> None:
        check_location(self.location)
        check_positive_number(self.revision)
        check_positive_number(self.expected_generation)
        check_wrapped_data_key(self.expected_wrapped)
        if type(self.expected_dek_id) is not bytes:
            raise TypeError(TASK_TYPE_ERROR)
        if len(self.expected_dek_id) != DEK_ID_BYTE_LENGTH:
            raise ValueError(TASK_VALUE_ERROR)


def reseal_stored_envelope(
    store: EnvelopeStore,
    *,
    reader: RuntimeKeyProvider,
    sealer: RuntimeKeyProvider,
    verifier: Verifier,
    task: ResealTask,
) -> str:
    """Reseal one stored value and return the outcome.

    The outcomes and error behavior are those of rewrap_stored_envelope.
    """
    if type(task) is not ResealTask:
        raise TypeError(TASK_TYPE_ERROR)
    location = task.location
    # A reseal writes a new version 2 value: refused while the gate is closed
    if location.binding is not None:
        require_organization_sealing()

    stored = read_checked_envelope(store, location)
    if stored is None:
        return OUTCOME_CONFLICT
    if stored.revision != task.revision:
        return OUTCOME_CONFLICT
    if not _matches_task(stored, task):
        # A repeated delivery finds the new data key of its earlier commit.
        is_next = stored.generation == task.expected_generation + 1
        if is_next and stored.envelope.dek_id != task.expected_dek_id:
            return OUTCOME_ALREADY_APPLIED
        return OUTCOME_CONFLICT

    # The plaintext is a local value of this call only.
    candidate = _reseal(reader, sealer, stored.envelope, location, task.revision)
    require_verified(verifier, candidate, location, task.revision)

    return commit_envelope(
        store,
        location,
        expected_generation=task.expected_generation,
        expected_wrapped=task.expected_wrapped,
        new_envelope=candidate,
    )


def _reseal(
    reader: RuntimeKeyProvider,
    sealer: RuntimeKeyProvider,
    envelope: EncryptedEnvelope,
    location: FieldLocation,
    revision: int,
) -> EncryptedEnvelope:
    """Open the value and seal it again in the version of its location."""
    if location.binding is None:
        plaintext = open_field(
            reader,
            envelope,
            scope_id=location.scope_id,
            field=location.field,
            record_id=location.record_id,
            revision=revision,
        )
        return seal_field(
            sealer,
            scope_id=location.scope_id,
            field=location.field,
            record_id=location.record_id,
            revision=revision,
            plaintext=plaintext,
        )

    plaintext = open_organization_field(
        reader,
        envelope,
        scope_id=location.scope_id,
        field=location.field,
        record_id=location.record_id,
        revision=revision,
        binding=location.binding,
    )
    return seal_organization_field(
        sealer,
        scope_id=location.scope_id,
        field=location.field,
        record_id=location.record_id,
        revision=revision,
        binding=location.binding,
        plaintext=plaintext,
    )


def _matches_task(stored: StoredEnvelope, task: ResealTask) -> bool:
    """Tell whether the stored value is still the one the task was made for."""
    if stored.generation != task.expected_generation:
        return False
    if stored.envelope.dek_id != task.expected_dek_id:
        return False
    return stored.envelope.wrapped == task.expected_wrapped
