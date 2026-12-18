"""The receipt protection facade (RECEIPT-SEC-01, S1, C1, C7).

No database, network or cloud service; synthetic keys and data. The write
gate is opened only inside the tests that need it (existing monkeypatch
pattern); the shipped value stays False.
"""

import secrets

import pytest

from carelog.security import envelope as env
from carelog.security import receipt_protection as protection
from tests.security.test_receipt_file_envelope import RecordingProvider


SCOPE_ID = bytes(range(1, 17))
ORGANIZATION = 7
OTHER_ORGANIZATION = 8
EXPENSE_ID = 41
DETAILS = b'\x01{"merchant":"Apteekki","notes":null}'
FILE = b"%PDF-1.7\n" + secrets.token_bytes(5000) + b"\n%%EOF\n"


@pytest.fixture
def open_gate(monkeypatch):
    monkeypatch.setattr(env, "ORGANIZATION_SEALING_ENABLED", True)


def seal_details(provider, revision=2):
    return protection.seal_receipt_details(
        provider, scope_id=SCOPE_ID, organization_id=ORGANIZATION,
        expense_id=EXPENSE_ID, revision=revision, plaintext=DETAILS,
    )


def open_details(provider, stored, organization_id=ORGANIZATION, expense_id=EXPENSE_ID,
                 revision=2):
    return protection.open_receipt_details(
        provider, scope_id=SCOPE_ID, organization_id=organization_id,
        expense_id=expense_id, revision=revision, stored=stored,
    )


def seal_file(provider, attachment_id=5):
    return protection.seal_receipt_file(
        provider, scope_id=SCOPE_ID, organization_id=ORGANIZATION, expense_id=EXPENSE_ID,
        attachment_id=attachment_id, plaintext=FILE,
    )


def open_file(provider, sealed, organization_id=ORGANIZATION, expense_id=EXPENSE_ID,
              attachment_id=5, stored_object=None):
    if stored_object is None:
        stored_object = sealed["stored_object"]
    chunks = protection.open_receipt_file(
        provider, scope_id=SCOPE_ID, organization_id=organization_id, expense_id=expense_id,
        attachment_id=attachment_id, stored=sealed, stored_object=stored_object,
    )
    parts = []
    for chunk in chunks:
        parts.append(chunk)
    return b"".join(parts)


def test_gate_closed_refuses_every_seal_before_any_key_call():
    provider = RecordingProvider()
    with pytest.raises(protection.ReceiptProtectionClosedError):
        protection.require_receipt_sealing()
    with pytest.raises(protection.ReceiptProtectionClosedError):
        seal_details(provider)
    with pytest.raises(protection.ReceiptProtectionClosedError):
        seal_file(provider)
    assert provider.create_contexts == []


def test_details_round_trip_costs_one_key_call_each_way(open_gate):
    provider = RecordingProvider()
    stored = seal_details(provider)
    assert sorted(stored.keys()) == [
        "aad_version", "dek_id", "kek_id", "kek_version", "payload", "provider_id", "wrapped_key",
    ]
    assert stored["aad_version"] == 2
    assert b"Apteekki" not in stored["payload"]
    assert open_details(provider, stored) == DETAILS
    assert len(provider.create_contexts) == 1
    assert len(provider.unwrap_contexts) == 1
    assert provider.create_contexts[0].organization_id == ORGANIZATION


@pytest.mark.parametrize(
    "overrides",
    [{"organization_id": OTHER_ORGANIZATION}, {"expense_id": EXPENSE_ID + 1}, {"revision": 3}],
)
def test_details_of_another_context_are_rejected(open_gate, overrides):
    provider = RecordingProvider()
    stored = seal_details(provider)
    with pytest.raises((protection.ReceiptDataRejectedError, protection.ReceiptKeyUnavailableError)):
        open_details(provider, stored, **overrides)


def test_damaged_stored_details_are_rejected(open_gate):
    provider = RecordingProvider()
    stored = seal_details(provider)
    for name in ("aad_version", "dek_id", "payload"):
        changed = dict(stored)
        if name == "aad_version":
            changed[name] = 1
        elif name == "dek_id":
            changed[name] = bytes(16)
        else:
            payload = bytearray(stored["payload"])
            payload[-1] = payload[-1] ^ 1
            changed[name] = bytes(payload)
        with pytest.raises(protection.ReceiptDataRejectedError):
            open_details(provider, changed)
    with pytest.raises(protection.ReceiptDataRejectedError):
        open_details(provider, {})


def test_file_round_trip_costs_one_key_call_each_way(open_gate):
    provider = RecordingProvider()
    sealed = seal_file(provider)
    assert sealed["ciphertext_size"] == len(sealed["stored_object"])
    assert open_file(provider, sealed) == FILE
    assert len(provider.create_contexts) == 1
    assert len(provider.unwrap_contexts) == 1


@pytest.mark.parametrize(
    "overrides",
    [{"organization_id": OTHER_ORGANIZATION}, {"expense_id": EXPENSE_ID + 1}, {"attachment_id": 6}],
)
def test_file_of_another_context_is_rejected(open_gate, overrides):
    provider = RecordingProvider()
    sealed = seal_file(provider)
    with pytest.raises((protection.ReceiptDataRejectedError, protection.ReceiptKeyUnavailableError)):
        open_file(provider, sealed, **overrides)


def test_swapped_object_is_rejected_before_any_key_call(open_gate):
    provider = RecordingProvider()
    sealed = seal_file(provider)
    other = seal_file(provider, attachment_id=6)
    with pytest.raises(protection.ReceiptDataRejectedError):
        open_file(provider, sealed, stored_object=other["stored_object"])
    assert provider.unwrap_contexts == []


def test_facade_returns_no_key_material(open_gate):
    provider = RecordingProvider()
    sealed = seal_file(provider)
    details = seal_details(provider)
    for value in list(sealed.values()) + list(details.values()):
        assert type(value) in (int, str, bytes)
    assert "plaintext_key" not in sealed
    assert "plaintext_key" not in details
