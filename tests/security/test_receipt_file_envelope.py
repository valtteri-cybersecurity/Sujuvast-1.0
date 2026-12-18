"""Receipt files: seal_organization_file and open_organization_file (RECEIPT-SEC-01).

No database, network or cloud service. Keys, identifiers and file bytes are
synthetic. The write gate is opened only inside the tests that need it, with
the existing monkeypatch pattern (C1); the shipped value stays False.
"""

import secrets

import pytest

from carelog.security import aad
from carelog.security import chunked_aead
from carelog.security import envelope as env
from carelog.security import key_management as km
from carelog.security.dev_key_provider import DevKeyProvider
from carelog.security.dev_keyring import DevKey
from carelog.security.dev_keyring import DevKeyring
from carelog.security.errors import EncryptedDataError
from carelog.security.errors import KeyUnavailableError


SCOPE_ID = bytes(range(1, 17))
ORGANIZATION_A = 7
ORGANIZATION_B = 8
EXPENSE_ID = 41
ATTACHMENT_ID = 5
FILE = b"\xff\xd8\xff" + secrets.token_bytes(70000) + b"\xff\xd9"
SMALL_CHUNK = 1024


def binding(organization_id=ORGANIZATION_A, client_id=0, profile_type=aad.PROFILE_TYPE_NONE):
    return aad.OrganizationBinding(
        organization_id=organization_id, client_id=client_id, profile_type=profile_type
    )


class RecordingProvider:
    """Passes calls to a development provider and counts them."""

    def __init__(self):
        business_key = DevKey(
            key_purpose=km.KEY_PURPOSE_BUSINESS_FIELD,
            kek_id="org-kek",
            kek_version=1,
            key_bytes=bytes(range(1, 33)),
        )
        keyring = DevKeyring(environment="test", keys=(business_key,))
        self.inner = DevKeyProvider(keyring=keyring)
        self.create_contexts = []
        self.unwrap_contexts = []

    @property
    def provider_id(self):
        return self.inner.provider_id

    def create_data_key(self, *, context):
        self.create_contexts.append(context)
        return self.inner.create_data_key(context=context)

    def unwrap_data_key(self, wrapped, *, context):
        self.unwrap_contexts.append(context)
        return self.inner.unwrap_data_key(wrapped, context=context)


@pytest.fixture
def open_gate(monkeypatch):
    monkeypatch.setattr(env, "ORGANIZATION_SEALING_ENABLED", True)


def seal(provider, **overrides):
    values = {
        "scope_id": SCOPE_ID,
        "binding": binding(),
        "expense_id": EXPENSE_ID,
        "attachment_id": ATTACHMENT_ID,
        "plaintext": FILE,
        "chunk_size": SMALL_CHUNK,
    }
    for name in overrides:
        values[name] = overrides[name]
    return env.seal_organization_file(provider, **values)


def open_file(provider, sealed, **overrides):
    values = {
        "scope_id": SCOPE_ID,
        "binding": binding(),
        "expense_id": EXPENSE_ID,
        "attachment_id": ATTACHMENT_ID,
        "aad_version": sealed.aad_version,
        "dek_id": sealed.dek_id,
        "wrapped": sealed.wrapped,
        "plaintext_size": sealed.plaintext_size,
        "chunk_size": sealed.chunk_size,
        "object_sha256": sealed.object_sha256,
        "stored_object": sealed.stored_object,
    }
    for name in overrides:
        values[name] = overrides[name]
    chunks = env.open_organization_file(provider, **values)
    parts = []
    for chunk in chunks:
        parts.append(chunk)
    return b"".join(parts)


def test_gate_closed_refuses_before_any_key_call():
    provider = RecordingProvider()
    assert env.ORGANIZATION_SEALING_ENABLED is False

    with pytest.raises(KeyUnavailableError):
        seal(provider)

    assert provider.create_contexts == []


def test_round_trip_uses_one_key_call_each_way(open_gate):
    provider = RecordingProvider()
    sealed = seal(provider)

    assert len(provider.create_contexts) == 1
    assert provider.create_contexts[0].organization_id == ORGANIZATION_A
    assert sealed.aad_version == 2
    assert sealed.plaintext_size == len(FILE)
    assert sealed.object_sha256 == chunked_aead.object_digest(sealed.stored_object)
    assert len(sealed.stored_object) == chunked_aead.object_size(len(FILE), SMALL_CHUNK)
    assert FILE[3:40] not in sealed.stored_object
    assert "stored_object" not in repr(sealed)

    assert open_file(provider, sealed) == FILE
    assert len(provider.unwrap_contexts) == 1


def test_every_file_version_gets_a_new_data_key(open_gate):
    provider = RecordingProvider()
    first = seal(provider)
    second = seal(provider)
    assert first.dek_id != second.dek_id
    assert first.wrapped.wrapped_key != second.wrapped.wrapped_key
    assert first.stored_object != second.stored_object


@pytest.mark.parametrize(
    "overrides",
    [
        {"binding": binding(organization_id=ORGANIZATION_B)},
        {"expense_id": EXPENSE_ID + 1},
        {"attachment_id": ATTACHMENT_ID + 1},
    ],
)
def test_other_context_is_rejected(open_gate, overrides):
    provider = RecordingProvider()
    sealed = seal(provider)
    with pytest.raises((EncryptedDataError, KeyUnavailableError)):
        open_file(provider, sealed, **overrides)


def test_wrong_plaintext_size_is_rejected_before_any_key_call(open_gate):
    provider = RecordingProvider()
    sealed = seal(provider)
    with pytest.raises(EncryptedDataError):
        open_file(provider, sealed, plaintext_size=len(FILE) - 1)
    assert provider.unwrap_contexts == []


def test_client_binding_is_refused_before_any_key_call(open_gate):
    # An expense has no fixed client: client 0 and profile type 0 only
    provider = RecordingProvider()
    with pytest.raises(ValueError):
        seal(provider, binding=binding(client_id=3))
    with pytest.raises(ValueError):
        seal(provider, binding=binding(profile_type=aad.PROFILE_TYPE_BUSINESS_CUSTOMER))
    assert provider.create_contexts == []


def test_damaged_or_swapped_object_is_rejected_before_any_key_call(open_gate):
    provider = RecordingProvider()
    sealed = seal(provider)
    other = seal(provider, expense_id=EXPENSE_ID + 1)

    changed = bytearray(sealed.stored_object)
    changed[100] = changed[100] ^ 1
    with pytest.raises(EncryptedDataError):
        open_file(provider, sealed, stored_object=bytes(changed))

    # Another receipt's object under this row: the row's digest refuses it
    with pytest.raises(EncryptedDataError):
        open_file(provider, sealed, stored_object=other.stored_object)

    assert provider.unwrap_contexts == []


def test_object_swap_with_matching_digest_is_rejected(open_gate):
    # Both the object and its digest swapped in the row: the tags refuse it
    provider = RecordingProvider()
    sealed = seal(provider)
    other = seal(provider, expense_id=EXPENSE_ID + 1)
    with pytest.raises((EncryptedDataError, KeyUnavailableError)):
        open_file(
            provider, sealed,
            stored_object=other.stored_object, object_sha256=other.object_sha256,
        )


def test_another_rows_wrapped_key_is_rejected(open_gate):
    provider = RecordingProvider()
    sealed = seal(provider)
    other = seal(provider)
    with pytest.raises((EncryptedDataError, KeyUnavailableError)):
        open_file(provider, sealed, wrapped=other.wrapped)


@pytest.mark.parametrize(
    "overrides",
    [
        {"aad_version": 1},
        {"aad_version": True},
        {"dek_id": bytes(16)},
        {"dek_id": b"short"},
        {"object_sha256": secrets.token_bytes(32)},
    ],
)
def test_damaged_row_values_are_rejected_before_any_key_call(open_gate, overrides):
    provider = RecordingProvider()
    sealed = seal(provider)
    with pytest.raises(EncryptedDataError):
        open_file(provider, sealed, **overrides)
    assert provider.unwrap_contexts == []


@pytest.mark.parametrize(
    "plaintext, error",
    [(b"", ValueError), (bytes(chunked_aead.MAX_FILE_BYTE_LENGTH + 1), ValueError),
     (bytearray(b"x"), TypeError)],
)
def test_invalid_file_is_refused_before_any_key_call(open_gate, plaintext, error):
    provider = RecordingProvider()
    with pytest.raises(error):
        seal(provider, plaintext=plaintext)
    assert provider.create_contexts == []


def test_opening_is_not_gated(open_gate, monkeypatch):
    provider = RecordingProvider()
    sealed = seal(provider)
    monkeypatch.setattr(env, "ORGANIZATION_SEALING_ENABLED", False)
    assert open_file(provider, sealed) == FILE
