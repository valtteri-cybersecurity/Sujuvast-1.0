"""AAD version 2: the organization-bound envelope (SEC-V1-05).

carelog.security.aad builds the 111-byte AAD version 2, and
carelog.security.envelope seals and opens it with seal_organization_field and
open_organization_field. The organization id also goes into the key context,
and every key provider and maintenance path must bind it. These tests use no
database, network or cloud service. All keys, identifiers and values are
synthetic.
"""

import ast
import dataclasses
import struct
from pathlib import Path

import pytest

from carelog.security import aad
from carelog.security import aead
from carelog.security import dev_keyring as dkr
from carelog.security import envelope as env
from carelog.security import envelope_reseal as reseal
from carelog.security import key_management as km
from carelog.security import key_registry as kr
from carelog.security import key_rotation as rot
from carelog.security import mfa_seed_protection as seeds
from carelog.security.dev_key_maintenance import DevMaintenanceKeyProvider
from carelog.security.dev_key_provider import DevKeyProvider
from carelog.security.dev_keyring import DevKey
from carelog.security.dev_keyring import DevKeyring
from carelog.security.envelope_verifier import EnvelopeVerifier
from carelog.security.errors import EncryptedDataError
from tests.security import test_kms_key_provider as kms_support
from tests.security import test_organization_sealing_gate as gate_support

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PACKAGE_ROOT = PROJECT_ROOT / "carelog"

BUSINESS_KEY_BYTES = bytes(range(1, 33))
SEED_KEY_BYTES = bytes(range(33, 65))
NEW_BUSINESS_KEY_BYTES = bytes(range(65, 97))
SCOPE_ID = bytes(range(1, 17))
OTHER_SCOPE_ID = bytes(range(17, 33))
DEK_ID = bytes(range(0x11, 0x21))
BLIND_INDEX = bytes(range(0x40, 0x60))
OTHER_BLIND_INDEX = bytes(range(0x60, 0x80))
ORGANIZATION_A = 7
ORGANIZATION_B = 8
CLIENT_ID = 5
OTHER_CLIENT_ID = 6
RECORD_ID = 10
REVISION = 3
PLAINTEXT = b"CANARY-V2 synthetic destination 12"

# A saved trip: two fields, a fixed client and no profile type
TRIP_FIELD = aad.SAVED_TRIP_START_LOCATION
OTHER_TRIP_FIELD = aad.SAVED_TRIP_DESTINATION
TRIP_BINDING = aad.OrganizationBinding(
    organization_id=ORGANIZATION_A, client_id=CLIENT_ID, profile_type=aad.PROFILE_TYPE_NONE
)

# Written out by hand, part by part, from the layout of aad.py
KNOWN_ANSWER_NICKNAME_HEX = (
    "434c4144"  # magic "CLAD"
    "02"  # AAD version 2
    "01"  # payload format
    "01"  # algorithm suite
    "0102030405060708090a0b0c0d0e0f10"  # scope id
    "0001"  # purpose: business field
    "0002"  # resource: client
    "0008"  # field: nickname
    "0102030405060708"  # organization id
    "000000000000002a"  # client id 42
    "02"  # profile type: alias customer
    "000000000000002a"  # record id 42
    "0000000000000003"  # revision 3
    "01"  # blind index version 1
    "404142434445464748494a4b4c4d4e4f505152535455565758595a5b5c5d5e5f"  # blind index
    "1112131415161718191a1b1c1d1e1f20"  # DEK id
)
KNOWN_ANSWER_EXPENSE_HEX = (
    "434c4144"
    "02"
    "01"
    "01"
    "0102030405060708090a0b0c0d0e0f10"
    "0001"  # purpose: business field
    "0004"  # resource: expense
    "0001"  # field: description
    "0000000000000007"  # organization id 7
    "0000000000000000"  # client id 0: an expense has no fixed client
    "00"  # profile type: none
    "0000000000000009"  # record id 9
    "0000000000000001"  # revision 1
    "00"  # blind index version 0
    "0000000000000000000000000000000000000000000000000000000000000000"
    "1112131415161718191a1b1c1d1e1f20"
)


# SEC-INTEGRATION-FINAL: sealing under version 2 is shipped closed
# (envelope.ORGANIZATION_SEALING_ENABLED). These tests describe the passive
# version 2 code, so this explicit fixture opens the gate for every test of
# this module, and only for the length of one test. The closed gate is tested
# in tests/security/test_organization_sealing_gate.py.


@pytest.fixture(autouse=True)
def open_organization_sealing(monkeypatch):
    monkeypatch.setattr(env, "ORGANIZATION_SEALING_ENABLED", True)


# Providers


def dev_keyring(business_bytes=BUSINESS_KEY_BYTES):
    business_key = DevKey(
        key_purpose=km.KEY_PURPOSE_BUSINESS_FIELD,
        kek_id="org-kek",
        kek_version=1,
        key_bytes=business_bytes,
    )
    seed_key = DevKey(
        key_purpose=km.KEY_PURPOSE_AUTHENTICATOR_SEED,
        kek_id="org-seed-kek",
        kek_version=1,
        key_bytes=SEED_KEY_BYTES,
    )
    return DevKeyring(environment="test", keys=(business_key, seed_key))


class RecordingProvider:
    """Passes calls to a development provider and records the contexts."""

    def __init__(self):
        self.inner = DevKeyProvider(keyring=dev_keyring())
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


def trip_values(**overrides):
    values = {
        "scope_id": SCOPE_ID,
        "field": TRIP_FIELD,
        "record_id": RECORD_ID,
        "revision": REVISION,
        "binding": TRIP_BINDING,
    }
    for name in overrides:
        values[name] = overrides[name]
    return values


def seal_trip(provider, plaintext=PLAINTEXT, **overrides):
    return env.seal_organization_field(provider, plaintext=plaintext, **trip_values(**overrides))


def open_trip(provider, sealed, **overrides):
    return env.open_organization_field(provider, sealed, **trip_values(**overrides))


def nickname_binding(blind_index=BLIND_INDEX, client_id=RECORD_ID, organization_id=ORGANIZATION_A):
    return aad.OrganizationBinding(
        organization_id=organization_id,
        client_id=client_id,
        profile_type=aad.PROFILE_TYPE_ALIAS_CUSTOMER,
        blind_index=blind_index,
    )


def nickname_values(**overrides):
    values = {
        "scope_id": SCOPE_ID,
        "field": aad.CLIENT_NICKNAME,
        "record_id": RECORD_ID,
        "revision": REVISION,
        "binding": nickname_binding(),
    }
    for name in overrides:
        values[name] = overrides[name]
    return values


def organization_context(organization_id=ORGANIZATION_A, scope_id=SCOPE_ID):
    return km.KeyContext(
        scope_id=scope_id,
        key_purpose=km.KEY_PURPOSE_BUSINESS_FIELD,
        organization_id=organization_id,
    )


# The layout and the known answers


def test_the_version_2_layout_is_exactly_111_bytes_and_version_1_is_unchanged():
    assert aad.AAD_V2_LAYOUT == ">4sBBB16sHHHQQBQQB32s16s"
    assert struct.calcsize(aad.AAD_V2_LAYOUT) == 111
    assert aad.AAD_V2_BYTE_LENGTH == 111
    assert aead.AAD_V2_BYTE_LENGTH == 111
    # Version 1 stays as it was
    assert aad.AAD_LAYOUT == ">4sBBB16sHHHQQ16s"
    assert struct.calcsize(aad.AAD_LAYOUT) == 61
    assert aad.AAD_VERSION == 1
    assert aead.ACCEPTED_AAD_BYTE_LENGTHS == (61, 111)


def test_the_nickname_known_answer_vector():
    built = aad.build_organization_field_aad(
        scope_id=SCOPE_ID,
        purpose_id=1,
        resource_id=2,
        field_id=8,
        binding=aad.OrganizationBinding(
            organization_id=0x0102030405060708,
            client_id=42,
            profile_type=2,
            blind_index=BLIND_INDEX,
        ),
        record_id=42,
        revision=3,
        dek_id=DEK_ID,
    )

    assert built == bytes.fromhex(KNOWN_ANSWER_NICKNAME_HEX)
    assert len(built) == 111


def test_the_expense_known_answer_vector_binds_no_client_and_no_blind_index():
    built = aad.build_organization_field_aad(
        scope_id=SCOPE_ID,
        purpose_id=1,
        resource_id=4,
        field_id=1,
        binding=aad.OrganizationBinding(organization_id=7, client_id=0, profile_type=0),
        record_id=9,
        revision=1,
        dek_id=DEK_ID,
    )

    assert built == bytes.fromhex(KNOWN_ANSWER_EXPENSE_HEX)


def test_version_1_and_version_2_of_the_same_field_never_give_the_same_bytes():
    version_1 = aad.build_field_aad(
        scope_id=SCOPE_ID,
        purpose_id=1,
        resource_id=4,
        field_id=1,
        record_id=9,
        revision=1,
        dek_id=DEK_ID,
    )
    version_2 = bytes.fromhex(KNOWN_ANSWER_EXPENSE_HEX)

    assert len(version_1) == 61
    assert version_1[4] == 1
    assert version_2[4] == 2
    assert version_1 != version_2[: len(version_1)]


# The approved fields


def test_version_1_still_approves_exactly_the_17_fields_and_not_the_nickname():
    assert len(aad.APPROVED_FIELDS) == 17
    assert aad.CLIENT_NICKNAME == (1, 2, 8)
    assert aad.CLIENT_NICKNAME not in aad.APPROVED_FIELDS


def test_version_2_approves_the_organization_fields_and_the_nickname_only():
    expected = set(aad.APPROVED_FIELDS)
    expected.discard(aad.USER_PROFILE_EMAIL)
    expected.discard(aad.USER_PROFILE_DISPLAY_NAME)
    expected.discard(aad.AUTHENTICATOR_TOTP_SEED)
    expected.add(aad.CLIENT_NICKNAME)
    # Receipt storage (RECEIPT-SEC-01): version 2 only
    expected.add(aad.EXPENSE_RECEIPT_DETAILS)
    expected.add(aad.EXPENSE_ATTACHMENT_CONTENT)

    assert aad.APPROVED_FIELDS_V2 == expected
    assert len(aad.APPROVED_FIELDS_V2) == 17


@pytest.mark.parametrize("field", [aad.EXPENSE_RECEIPT_DETAILS, aad.EXPENSE_ATTACHMENT_CONTENT])
def test_receipt_fields_are_refused_by_version_1_before_any_key_call(field):
    provider = RecordingProvider()

    assert field not in aad.APPROVED_FIELDS
    with pytest.raises(ValueError) as raised:
        env.seal_field(
            provider,
            scope_id=SCOPE_ID,
            field=field,
            record_id=RECORD_ID,
            revision=REVISION,
            plaintext=PLAINTEXT,
        )

    assert str(raised.value) == aad.FIELD_VALUE_ERROR
    assert provider.create_contexts == []


def test_the_nickname_is_refused_by_version_1_before_any_key_call():
    provider = RecordingProvider()

    with pytest.raises(ValueError) as raised:
        env.seal_field(
            provider,
            scope_id=SCOPE_ID,
            field=aad.CLIENT_NICKNAME,
            record_id=RECORD_ID,
            revision=REVISION,
            plaintext=PLAINTEXT,
        )

    assert str(raised.value) == aad.FIELD_VALUE_ERROR
    assert provider.create_contexts == []


@pytest.mark.parametrize(
    "field",
    [aad.USER_PROFILE_EMAIL, aad.USER_PROFILE_DISPLAY_NAME, aad.AUTHENTICATOR_TOTP_SEED],
    ids=["user-email", "user-display-name", "authenticator-seed"],
)
def test_a_user_global_field_is_refused_by_version_2_before_any_key_call(field):
    provider = RecordingProvider()

    with pytest.raises(ValueError) as raised:
        seal_trip(provider, field=field)

    assert str(raised.value) == aad.FIELD_VALUE_ERROR
    assert provider.create_contexts == []


# Round trip and the key context


def test_a_value_sealed_under_version_2_opens_with_the_same_binding():
    provider = RecordingProvider()

    sealed = seal_trip(provider)

    assert sealed.aad_version == 2
    assert open_trip(provider, sealed) == PLAINTEXT
    expected = organization_context()
    assert provider.create_contexts == [expected]
    assert provider.unwrap_contexts == [expected]


def test_the_payload_is_bound_to_the_version_2_aad():
    provider = RecordingProvider()
    sealed = seal_trip(provider)
    data_key = provider.inner.unwrap_data_key(sealed.wrapped, context=organization_context())

    expected_aad = aad.build_organization_field_aad(
        scope_id=SCOPE_ID,
        purpose_id=TRIP_FIELD[0],
        resource_id=TRIP_FIELD[1],
        field_id=TRIP_FIELD[2],
        binding=TRIP_BINDING,
        record_id=RECORD_ID,
        revision=REVISION,
        dek_id=sealed.dek_id,
    )

    assert aead.decrypt_bytes(data_key, sealed.payload, expected_aad) == PLAINTEXT


def test_the_nickname_round_trip_needs_the_same_blind_index():
    provider = RecordingProvider()
    sealed = env.seal_organization_field(provider, plaintext=PLAINTEXT, **nickname_values())

    assert env.open_organization_field(provider, sealed, **nickname_values()) == PLAINTEXT
    with pytest.raises(EncryptedDataError):
        env.open_organization_field(
            provider,
            sealed,
            **nickname_values(binding=nickname_binding(blind_index=OTHER_BLIND_INDEX)),
        )


# Every bound value changed alone


BOUND_VALUE_CHANGES = [
    ("scope", {"scope_id": OTHER_SCOPE_ID}),
    ("field", {"field": OTHER_TRIP_FIELD}),
    (
        "organization",
        {
            "binding": aad.OrganizationBinding(
                organization_id=ORGANIZATION_B, client_id=CLIENT_ID, profile_type=0
            )
        },
    ),
    (
        "client",
        {
            "binding": aad.OrganizationBinding(
                organization_id=ORGANIZATION_A, client_id=OTHER_CLIENT_ID, profile_type=0
            )
        },
    ),
    ("record", {"record_id": RECORD_ID + 1}),
    ("revision", {"revision": REVISION + 1}),
]


def change_ids(cases):
    ids = []
    for case in cases:
        ids.append(case[0])
    return ids


@pytest.mark.parametrize(("label", "changes"), BOUND_VALUE_CHANGES, ids=change_ids(BOUND_VALUE_CHANGES))
def test_every_bound_value_changed_alone_fails_to_open(label, changes):
    provider = RecordingProvider()
    sealed = seal_trip(provider)

    with pytest.raises(EncryptedDataError):
        open_trip(provider, sealed, **changes)


def test_a_changed_dek_id_fails_to_open():
    provider = RecordingProvider()
    sealed = seal_trip(provider)
    moved = dataclasses.replace(sealed, dek_id=bytes(range(0x21, 0x31)))

    with pytest.raises(EncryptedDataError):
        open_trip(provider, moved)


def test_a_changed_blind_index_fails_to_open():
    provider = RecordingProvider()
    sealed = env.seal_organization_field(provider, plaintext=PLAINTEXT, **nickname_values())

    with pytest.raises(EncryptedDataError):
        env.open_organization_field(
            provider,
            sealed,
            **nickname_values(binding=nickname_binding(blind_index=OTHER_BLIND_INDEX)),
        )


def test_a_changed_profile_type_is_refused_before_any_key_call():
    # Each resource allows exactly one profile type, so a changed type is an
    # invalid binding: refused before the provider is asked
    provider = RecordingProvider()
    sealed = env.seal_organization_field(provider, plaintext=PLAINTEXT, **nickname_values())
    person = aad.OrganizationBinding(
        organization_id=ORGANIZATION_A,
        client_id=RECORD_ID,
        profile_type=aad.PROFILE_TYPE_BUSINESS_CUSTOMER,
        blind_index=BLIND_INDEX,
    )

    with pytest.raises(ValueError):
        env.open_organization_field(provider, sealed, **nickname_values(binding=person))

    assert provider.unwrap_contexts == []


def test_every_byte_of_the_version_2_aad_is_authenticated():
    data_key = bytes(range(100, 132))
    built = bytes.fromhex(KNOWN_ANSWER_NICKNAME_HEX)
    payload = aead.encrypt_bytes(data_key, PLAINTEXT, built)

    for position in range(len(built)):
        changed = bytearray(built)
        changed[position] ^= 1
        with pytest.raises(EncryptedDataError):
            aead.decrypt_bytes(data_key, payload, bytes(changed))


# Moves between organizations and clients


def test_a_ciphertext_moved_to_another_organization_is_refused():
    provider = RecordingProvider()
    sealed = seal_trip(provider)
    other_organization = aad.OrganizationBinding(
        organization_id=ORGANIZATION_B, client_id=CLIENT_ID, profile_type=0
    )

    with pytest.raises(EncryptedDataError):
        open_trip(provider, sealed, binding=other_organization)

    # The key context of the other organization was used, and refused
    assert provider.unwrap_contexts == [organization_context(ORGANIZATION_B)]


def test_a_ciphertext_moved_to_another_client_of_the_same_organization_is_refused():
    provider = RecordingProvider()
    sealed = seal_trip(provider)
    other_client = aad.OrganizationBinding(
        organization_id=ORGANIZATION_A, client_id=OTHER_CLIENT_ID, profile_type=0
    )

    with pytest.raises(EncryptedDataError):
        open_trip(provider, sealed, binding=other_client)


def test_a_client_field_moved_to_another_client_record_is_refused():
    provider = RecordingProvider()
    person = aad.OrganizationBinding(
        organization_id=ORGANIZATION_A, client_id=RECORD_ID, profile_type=1
    )
    sealed = env.seal_organization_field(
        provider,
        scope_id=SCOPE_ID,
        field=aad.CLIENT_CITY,
        record_id=RECORD_ID,
        revision=REVISION,
        binding=person,
        plaintext=PLAINTEXT,
    )
    other = aad.OrganizationBinding(
        organization_id=ORGANIZATION_A, client_id=RECORD_ID + 1, profile_type=1
    )

    with pytest.raises(EncryptedDataError):
        env.open_organization_field(
            provider,
            sealed,
            scope_id=SCOPE_ID,
            field=aad.CLIENT_CITY,
            record_id=RECORD_ID + 1,
            revision=REVISION,
            binding=other,
        )


# Version confusion


def test_open_field_refuses_a_version_2_envelope_before_any_key_call():
    provider = RecordingProvider()
    sealed = seal_trip(provider)

    with pytest.raises(EncryptedDataError) as raised:
        env.open_field(
            provider,
            sealed,
            scope_id=SCOPE_ID,
            field=TRIP_FIELD,
            record_id=RECORD_ID,
            revision=REVISION,
        )

    assert str(raised.value) == env.REJECTED_ENVELOPE_ERROR
    assert provider.unwrap_contexts == []


def test_open_organization_field_refuses_a_version_1_envelope_before_any_key_call():
    provider = RecordingProvider()
    sealed = env.seal_field(
        provider,
        scope_id=SCOPE_ID,
        field=TRIP_FIELD,
        record_id=RECORD_ID,
        revision=REVISION,
        plaintext=PLAINTEXT,
    )

    with pytest.raises(EncryptedDataError) as raised:
        open_trip(provider, sealed)

    assert str(raised.value) == env.REJECTED_ENVELOPE_ERROR
    assert provider.unwrap_contexts == []


def test_a_version_2_envelope_relabelled_as_version_1_does_not_open():
    provider = RecordingProvider()
    sealed = seal_trip(provider)
    relabelled = dataclasses.replace(sealed, aad_version=1)

    with pytest.raises(EncryptedDataError):
        env.open_field(
            provider,
            relabelled,
            scope_id=SCOPE_ID,
            field=TRIP_FIELD,
            record_id=RECORD_ID,
            revision=REVISION,
        )


def test_a_version_1_envelope_relabelled_as_version_2_does_not_open():
    provider = RecordingProvider()
    sealed = env.seal_field(
        provider,
        scope_id=SCOPE_ID,
        field=TRIP_FIELD,
        record_id=RECORD_ID,
        revision=REVISION,
        plaintext=PLAINTEXT,
    )
    relabelled = dataclasses.replace(sealed, aad_version=2)

    with pytest.raises(EncryptedDataError):
        open_trip(provider, relabelled)


@pytest.mark.parametrize("version", [0, 3, 255, -1])
def test_an_unknown_version_is_refused_from_storage_and_by_the_constructor(version):
    provider = RecordingProvider()
    sealed = seal_trip(provider)
    values = {
        "aad_version": version,
        "dek_id": sealed.dek_id,
        "provider_id": sealed.wrapped.provider_id,
        "kek_id": sealed.wrapped.kek_id,
        "kek_version": sealed.wrapped.kek_version,
        "wrapped_key": sealed.wrapped.wrapped_key,
        "payload": sealed.payload,
    }

    with pytest.raises(EncryptedDataError):
        env.encrypted_envelope_from_storage(**values)
    with pytest.raises(ValueError):
        dataclasses.replace(sealed, aad_version=version)


@pytest.mark.parametrize("version", [3, 0])
def test_a_bypassed_unknown_version_is_refused_before_any_key_call(version):
    provider = RecordingProvider()
    sealed = seal_trip(provider)
    object.__setattr__(sealed, "aad_version", version)

    with pytest.raises(EncryptedDataError):
        open_trip(provider, sealed)

    assert provider.unwrap_contexts == []


def test_a_version_2_envelope_from_storage_opens():
    provider = RecordingProvider()
    sealed = seal_trip(provider)

    restored = env.encrypted_envelope_from_storage(
        aad_version=sealed.aad_version,
        dek_id=sealed.dek_id,
        provider_id=sealed.wrapped.provider_id,
        kek_id=sealed.wrapped.kek_id,
        kek_version=sealed.wrapped.kek_version,
        wrapped_key=sealed.wrapped.wrapped_key,
        payload=sealed.payload,
    )

    assert restored == sealed
    assert open_trip(provider, restored) == PLAINTEXT


# The strict rule of each resource


def person(client_id=RECORD_ID):
    return aad.OrganizationBinding(organization_id=ORGANIZATION_A, client_id=client_id, profile_type=1)


def plain(client_id, profile_type=0):
    return aad.OrganizationBinding(
        organization_id=ORGANIZATION_A, client_id=client_id, profile_type=profile_type
    )


# (label, field, binding, accepted). The record id is always RECORD_ID.
RESOURCE_RULE_CASES = [
    ("client-person-field", aad.CLIENT_CITY, person(), True),
    ("client-other-client", aad.CLIENT_CITY, person(RECORD_ID + 1), False),
    ("client-profile-none", aad.CLIENT_CITY, plain(RECORD_ID), False),
    ("client-profile-alias", aad.CLIENT_CITY, plain(RECORD_ID, 2), False),
    (
        "client-with-blind-index",
        aad.CLIENT_CITY,
        aad.OrganizationBinding(
            organization_id=ORGANIZATION_A, client_id=RECORD_ID, profile_type=1, blind_index=BLIND_INDEX
        ),
        False,
    ),
    ("nickname", aad.CLIENT_NICKNAME, nickname_binding(), True),
    ("nickname-without-blind-index", aad.CLIENT_NICKNAME, plain(RECORD_ID, 2), False),
    (
        "nickname-person-profile",
        aad.CLIENT_NICKNAME,
        aad.OrganizationBinding(
            organization_id=ORGANIZATION_A, client_id=RECORD_ID, profile_type=1, blind_index=BLIND_INDEX
        ),
        False,
    ),
    ("nickname-other-client", aad.CLIENT_NICKNAME, nickname_binding(client_id=RECORD_ID + 1), False),
    ("visit", aad.VISIT_DESCRIPTION, plain(CLIENT_ID), True),
    ("visit-no-client", aad.VISIT_DESCRIPTION, plain(0), False),
    ("visit-profile", aad.VISIT_DESCRIPTION, plain(CLIENT_ID, 1), False),
    (
        "visit-blind-index",
        aad.VISIT_DESCRIPTION,
        aad.OrganizationBinding(
            organization_id=ORGANIZATION_A, client_id=CLIENT_ID, profile_type=0, blind_index=BLIND_INDEX
        ),
        False,
    ),
    ("note-revision", aad.VISIT_NOTE_CONTENT, plain(CLIENT_ID), True),
    ("note-revision-no-client", aad.VISIT_NOTE_CONTENT, plain(0), False),
    ("trip-leg", aad.TRIP_LEG_DESTINATION, plain(CLIENT_ID), True),
    ("trip-leg-no-client", aad.TRIP_LEG_DESTINATION, plain(0), False),
    ("saved-trip", aad.SAVED_TRIP_DESTINATION, plain(CLIENT_ID), True),
    ("saved-trip-no-client", aad.SAVED_TRIP_DESTINATION, plain(0), False),
    ("saved-trip-profile", aad.SAVED_TRIP_DESTINATION, plain(CLIENT_ID, 2), False),
    ("expense", aad.EXPENSE_DESCRIPTION, plain(0), True),
    ("expense-with-client", aad.EXPENSE_DESCRIPTION, plain(CLIENT_ID), False),
    ("expense-profile", aad.EXPENSE_DESCRIPTION, plain(0, 1), False),
]


@pytest.mark.parametrize(
    ("label", "field", "binding", "accepted"),
    RESOURCE_RULE_CASES,
    ids=change_ids(RESOURCE_RULE_CASES),
)
def test_the_strict_rule_of_each_resource(label, field, binding, accepted):
    provider = RecordingProvider()

    if accepted:
        sealed = env.seal_organization_field(
            provider,
            scope_id=SCOPE_ID,
            field=field,
            record_id=RECORD_ID,
            revision=REVISION,
            binding=binding,
            plaintext=PLAINTEXT,
        )
        opened = env.open_organization_field(
            provider,
            sealed,
            scope_id=SCOPE_ID,
            field=field,
            record_id=RECORD_ID,
            revision=REVISION,
            binding=binding,
        )
        assert opened == PLAINTEXT
        return

    with pytest.raises(ValueError) as raised:
        env.seal_organization_field(
            provider,
            scope_id=SCOPE_ID,
            field=field,
            record_id=RECORD_ID,
            revision=REVISION,
            binding=binding,
            plaintext=PLAINTEXT,
        )

    assert str(raised.value) == aad.BINDING_VALUE_ERROR
    assert provider.create_contexts == []


# The binding object


INVALID_BINDINGS = [
    ("organization-zero", {"organization_id": 0}, ValueError),
    ("organization-above-bigint", {"organization_id": 2**63}, ValueError),
    ("organization-bool", {"organization_id": True}, TypeError),
    ("organization-text", {"organization_id": "7"}, TypeError),
    ("client-negative", {"client_id": -1}, ValueError),
    ("client-above-bigint", {"client_id": 2**63}, ValueError),
    ("client-bool", {"client_id": False}, TypeError),
    ("profile-unknown", {"profile_type": 3}, ValueError),
    ("profile-bool", {"profile_type": True}, TypeError),
    ("blind-index-short", {"blind_index": bytes(range(1, 32))}, ValueError),
    ("blind-index-long", {"blind_index": bytes(range(1, 34))}, ValueError),
    ("blind-index-zero", {"blind_index": bytes(32)}, ValueError),
    ("blind-index-bytearray", {"blind_index": bytearray(BLIND_INDEX)}, TypeError),
    ("blind-index-text", {"blind_index": "digest"}, TypeError),
]


@pytest.mark.parametrize(("label", "changes", "error"), INVALID_BINDINGS, ids=change_ids(INVALID_BINDINGS))
def test_an_invalid_binding_is_refused(label, changes, error):
    values = {"organization_id": ORGANIZATION_A, "client_id": CLIENT_ID, "profile_type": 0}
    for name in changes:
        values[name] = changes[name]

    with pytest.raises(error):
        aad.OrganizationBinding(**values)


def test_the_blind_index_version_is_derived_and_the_digest_is_kept_out_of_the_repr():
    with_index = nickname_binding()
    without_index = TRIP_BINDING

    assert with_index.blind_index_version == aad.BLIND_INDEX_VERSION_ALIAS_UNIQUE_V1
    assert without_index.blind_index_version == aad.BLIND_INDEX_VERSION_NONE
    assert BLIND_INDEX.hex() not in repr(with_index)
    assert repr(BLIND_INDEX) not in repr(with_index)
    assert "blind_index" not in repr(with_index)
    with pytest.raises(TypeError):
        aad.OrganizationBinding(organization_id=1, client_id=1, profile_type=0, blind_index_version=1)


def test_the_binding_cannot_be_changed():
    binding = nickname_binding()

    with pytest.raises(dataclasses.FrozenInstanceError):
        binding.organization_id = ORGANIZATION_B


@pytest.mark.parametrize(
    "binding",
    [None, {"organization_id": 7}, (7, 5, 0)],
    ids=["none", "dict", "tuple"],
)
def test_a_binding_of_another_type_is_refused_before_any_key_call(binding):
    provider = RecordingProvider()
    sealed = seal_trip(provider)

    with pytest.raises(TypeError):
        seal_trip(provider, binding=binding)
    with pytest.raises(TypeError):
        open_trip(provider, sealed, binding=binding)

    assert len(provider.create_contexts) == 1
    assert provider.unwrap_contexts == []


def test_a_bypassed_binding_is_checked_again_before_any_key_call():
    provider = RecordingProvider()
    broken = aad.OrganizationBinding(organization_id=ORGANIZATION_A, client_id=CLIENT_ID, profile_type=0)
    object.__setattr__(broken, "organization_id", 0)

    with pytest.raises(ValueError):
        seal_trip(provider, binding=broken)

    assert provider.create_contexts == []


INVALID_SEAL_INPUT = [
    ("scope", {"scope_id": bytes(16)}, ValueError),
    ("field-shape", {"field": [1, 5, 1]}, TypeError),
    ("field-unknown", {"field": (1, 5, 9)}, ValueError),
    ("record", {"record_id": 0}, ValueError),
    ("revision", {"revision": True}, TypeError),
    ("plaintext", {"plaintext": "text"}, TypeError),
]


@pytest.mark.parametrize(("label", "changes", "error"), INVALID_SEAL_INPUT, ids=change_ids(INVALID_SEAL_INPUT))
def test_invalid_input_makes_no_key_provider_call(label, changes, error):
    provider = RecordingProvider()
    values = trip_values()
    values["plaintext"] = PLAINTEXT
    for name in changes:
        values[name] = changes[name]

    with pytest.raises(error):
        env.seal_organization_field(provider, **values)

    assert provider.create_contexts == []
    assert provider.unwrap_contexts == []


# The organization in the key context


def test_the_key_context_accepts_an_organization_for_business_fields_only():
    context = organization_context()

    assert context.organization_id == ORGANIZATION_A
    assert km.KeyContext(scope_id=SCOPE_ID, key_purpose=km.KEY_PURPOSE_BUSINESS_FIELD).organization_id is None


@pytest.mark.parametrize(
    "purpose",
    [km.KEY_PURPOSE_AUTHENTICATOR_SEED, km.KEY_PURPOSE_RECOVERY_CODE_DIGEST],
    ids=["authenticator-seed", "recovery-code-digest"],
)
def test_a_user_global_key_purpose_refuses_an_organization(purpose):
    with pytest.raises(ValueError) as raised:
        km.KeyContext(scope_id=SCOPE_ID, key_purpose=purpose, organization_id=ORGANIZATION_A)

    assert str(raised.value) == km.ORGANIZATION_ID_VALUE_ERROR


@pytest.mark.parametrize(
    ("value", "error"),
    [(0, ValueError), (2**63, ValueError), (-1, ValueError), (True, TypeError), ("7", TypeError), (7.0, TypeError)],
    ids=["zero", "above-bigint", "negative", "bool", "text", "float"],
)
def test_an_invalid_organization_id_is_refused_by_the_key_context(value, error):
    with pytest.raises(error):
        km.KeyContext(scope_id=SCOPE_ID, key_purpose=km.KEY_PURPOSE_BUSINESS_FIELD, organization_id=value)


def test_the_alias_lookup_digest_purpose_requires_an_organization():
    assert km.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST == "alias-lookup-digest"
    assert km.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST in km.APPROVED_KEY_PURPOSES
    assert km.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST in km.ORGANIZATION_KEY_PURPOSES
    for grant in kr.RUNTIME_GRANTS:
        if km.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST in grant:
            assert grant == ("alias-runtime", "Decrypt", km.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST)

    with pytest.raises(ValueError) as raised:
        km.KeyContext(
            scope_id=SCOPE_ID,
            key_purpose=km.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST,
        )

    assert str(raised.value) == km.ORGANIZATION_ID_VALUE_ERROR
    context = km.KeyContext(
        scope_id=SCOPE_ID,
        key_purpose=km.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST,
        organization_id=ORGANIZATION_A,
    )
    assert context.organization_id == ORGANIZATION_A


def test_the_kms_context_has_the_organization_only_when_it_is_set():
    registry = kms_support.make_registry()
    entry = registry.select_active_entry(key_purpose=km.KEY_PURPOSE_BUSINESS_FIELD)
    plain_context = km.KeyContext(scope_id=SCOPE_ID, key_purpose=km.KEY_PURPOSE_BUSINESS_FIELD)

    without = registry.build_encryption_context(context=plain_context, entry=entry)
    with_organization = registry.build_encryption_context(context=organization_context(), entry=entry)

    # Version 1: exactly the four keys of before, byte for byte
    assert dict(without) == {
        "app": "CareLog",
        "scope": SCOPE_ID.hex(),
        "purpose": "business-field",
        "profile": "kms-context-v1",
    }
    expected = dict(without)
    expected["organization"] = "7"
    assert dict(with_organization) == expected


# The KMS adapter (fake client of tests/security/test_kms_key_provider.py)


def kms_expected_context(organization_id):
    context = kms_support.expected_context(scope_id=SCOPE_ID)
    context["organization"] = str(organization_id)
    return context


def test_kms_seal_and_open_of_version_2_send_the_organization_with_one_call_each():
    harness = kms_support.Harness()
    provider = harness.runtime()

    sealed = seal_trip(provider)
    opened = open_trip(provider, sealed)

    assert opened == PLAINTEXT
    assert kms_support.operation_names(harness.client) == [kms_support.OP_GENERATE, kms_support.OP_DECRYPT]
    generate_request = harness.client.calls[0][1]
    decrypt_request = harness.client.calls[1][1]
    assert generate_request["EncryptionContext"] == kms_expected_context(ORGANIZATION_A)
    assert decrypt_request["EncryptionContext"] == kms_expected_context(ORGANIZATION_A)


def test_kms_call_counts_of_version_2_equal_version_1():
    harness = kms_support.Harness()
    provider = harness.runtime()

    version_1 = env.seal_field(
        provider,
        scope_id=SCOPE_ID,
        field=TRIP_FIELD,
        record_id=RECORD_ID,
        revision=REVISION,
        plaintext=PLAINTEXT,
    )
    env.open_field(
        provider,
        version_1,
        scope_id=SCOPE_ID,
        field=TRIP_FIELD,
        record_id=RECORD_ID,
        revision=REVISION,
    )
    version_1_calls = kms_support.operation_names(harness.client)
    harness.client.calls.clear()

    version_2 = seal_trip(provider)
    open_trip(provider, version_2)

    assert kms_support.operation_names(harness.client) == version_1_calls
    # Version 1 sends no organization
    assert "organization" not in harness.client.store[version_1.wrapped.wrapped_key][1]


def test_kms_refuses_to_unwrap_a_key_of_organization_a_with_the_context_of_b():
    harness = kms_support.Harness()
    provider = harness.runtime()
    generated = provider.create_data_key(context=organization_context(ORGANIZATION_A))
    harness.client.calls.clear()

    with pytest.raises(EncryptedDataError):
        provider.unwrap_data_key(generated.wrapped, context=organization_context(ORGANIZATION_B))
    with pytest.raises(EncryptedDataError):
        provider.unwrap_data_key(
            generated.wrapped,
            context=km.KeyContext(scope_id=SCOPE_ID, key_purpose=km.KEY_PURPOSE_BUSINESS_FIELD),
        )

    assert harness.client.calls[0][1]["EncryptionContext"] == kms_expected_context(ORGANIZATION_B)


def test_kms_rewrap_keeps_the_organization_on_both_sides():
    harness = kms_support.Harness()
    old_provider = harness.runtime(registry=harness.old_registry)
    generated = old_provider.create_data_key(context=organization_context())
    harness.client.calls.clear()
    maintenance = harness.maintenance(approved=kms_support.business_epochs(harness))

    rewrapped = maintenance.rewrap_data_key(generated.wrapped, context=organization_context())

    request = harness.client.calls[0][1]
    assert request["SourceEncryptionContext"] == kms_expected_context(ORGANIZATION_A)
    assert request["DestinationEncryptionContext"] == kms_expected_context(ORGANIZATION_A)
    runtime = harness.runtime()
    assert runtime.unwrap_data_key(rewrapped, context=organization_context()) == generated.plaintext_key
    with pytest.raises(EncryptedDataError):
        maintenance.rewrap_data_key(generated.wrapped, context=organization_context(ORGANIZATION_B))


# The development providers


def test_the_development_wrap_aad_is_unchanged_without_an_organization():
    # A key wrapped before SEC-V1-05 (no organization in the context) still
    # opens: the wrap AAD has exactly the six parts of before
    keyring = dev_keyring()
    key = keyring.find_active_key(km.KEY_PURPOSE_BUSINESS_FIELD)
    context = km.KeyContext(scope_id=SCOPE_ID, key_purpose=km.KEY_PURPOSE_BUSINESS_FIELD)
    # The private builder is read directly here: the six parts of version 1
    built = dkr._build_wrap_aad(key, context)
    assert built == (
        "carelog-dev-key-wrap-v2|dev-in-memory|org-kek|1|business-field|" + SCOPE_ID.hex()
    ).encode("ascii")
    assert dkr._build_wrap_aad(key, organization_context()) == built + b"|organization=7"


def test_the_development_maintenance_rewrap_binds_the_organization():
    old_keyring = dev_keyring()
    old_key = old_keyring.keys[0]
    rotated = DevKeyring(
        environment="test",
        keys=(
            DevKey(
                key_purpose=km.KEY_PURPOSE_BUSINESS_FIELD,
                kek_id="org-kek",
                kek_version=1,
                key_bytes=old_key.key_bytes,
                key_state="decrypt-only",
            ),
            DevKey(
                key_purpose=km.KEY_PURPOSE_BUSINESS_FIELD,
                kek_id="org-kek",
                kek_version=2,
                key_bytes=NEW_BUSINESS_KEY_BYTES,
            ),
            old_keyring.keys[1],
        ),
    )
    generated = DevKeyProvider(keyring=old_keyring).create_data_key(context=organization_context())
    maintenance = DevMaintenanceKeyProvider(keyring=rotated)

    rewrapped = maintenance.rewrap_data_key(generated.wrapped, context=organization_context())

    runtime = DevKeyProvider(keyring=rotated)
    assert runtime.unwrap_data_key(rewrapped, context=organization_context()) == generated.plaintext_key
    with pytest.raises(EncryptedDataError):
        runtime.unwrap_data_key(rewrapped, context=organization_context(ORGANIZATION_B))
    with pytest.raises(EncryptedDataError):
        maintenance.rewrap_data_key(generated.wrapped, context=organization_context(ORGANIZATION_B))


# Rewrap, reseal and verification of a version 2 value


class MemoryStore:
    """One stored value in memory, with compare-and-swap."""

    def __init__(self, stored):
        self.current = stored
        self.writes = 0

    def read_envelope(self, location):
        return self.current

    def replace_envelope(self, location, *, expected_generation, expected_wrapped, new_envelope):
        if self.current.generation != expected_generation:
            return False
        if self.current.envelope.wrapped != expected_wrapped:
            return False
        self.current = rot.StoredEnvelope(
            generation=self.current.generation + 1,
            revision=self.current.revision,
            envelope=new_envelope,
        )
        self.writes = self.writes + 1
        return True


def rotated_keyring():
    old = DevKey(
        key_purpose=km.KEY_PURPOSE_BUSINESS_FIELD,
        kek_id="org-kek",
        kek_version=1,
        key_bytes=BUSINESS_KEY_BYTES,
        key_state="decrypt-only",
    )
    new = DevKey(
        key_purpose=km.KEY_PURPOSE_BUSINESS_FIELD,
        kek_id="org-kek",
        kek_version=2,
        key_bytes=NEW_BUSINESS_KEY_BYTES,
    )
    seed = DevKey(
        key_purpose=km.KEY_PURPOSE_AUTHENTICATOR_SEED,
        kek_id="org-seed-kek",
        kek_version=1,
        key_bytes=SEED_KEY_BYTES,
    )
    return DevKeyring(environment="test", keys=(old, new, seed))


def organization_location(binding=TRIP_BINDING):
    return rot.FieldLocation(scope_id=SCOPE_ID, field=TRIP_FIELD, record_id=RECORD_ID, binding=binding)


def stored_trip():
    sealed = seal_trip(DevKeyProvider(keyring=dev_keyring()))
    return rot.StoredEnvelope(generation=1, revision=REVISION, envelope=sealed)


def test_a_rewrap_of_version_2_keeps_the_binding_and_the_payload():
    runtime = DevKeyProvider(keyring=rotated_keyring())
    store = MemoryStore(stored_trip())
    before = store.current
    task = rot.RewrapTask(
        location=organization_location(),
        revision=REVISION,
        expected_generation=1,
        expected_wrapped=before.envelope.wrapped,
        destination_kek_id="org-kek",
        destination_kek_version=2,
    )

    outcome = rot.rewrap_stored_envelope(
        store,
        DevMaintenanceKeyProvider(keyring=rotated_keyring()),
        EnvelopeVerifier(provider=runtime),
        task,
    )

    after = store.current.envelope
    assert outcome == rot.OUTCOME_COMMITTED
    assert after.aad_version == 2
    assert after.dek_id == before.envelope.dek_id
    assert after.payload == before.envelope.payload
    assert after.wrapped.kek_version == 2
    assert open_trip(runtime, after) == PLAINTEXT
    with pytest.raises(EncryptedDataError):
        open_trip(runtime, after, binding=aad.OrganizationBinding(
            organization_id=ORGANIZATION_B, client_id=CLIENT_ID, profile_type=0
        ))


def test_a_reseal_of_version_2_keeps_the_record_the_revision_and_the_binding():
    runtime = DevKeyProvider(keyring=rotated_keyring())
    store = MemoryStore(stored_trip())
    before = store.current
    task = reseal.ResealTask(
        location=organization_location(),
        revision=REVISION,
        expected_generation=1,
        expected_wrapped=before.envelope.wrapped,
        expected_dek_id=before.envelope.dek_id,
    )

    outcome = reseal.reseal_stored_envelope(
        store,
        reader=runtime,
        sealer=runtime,
        verifier=EnvelopeVerifier(provider=runtime),
        task=task,
    )

    after = store.current
    assert outcome == rot.OUTCOME_COMMITTED
    assert after.revision == REVISION
    assert after.envelope.aad_version == 2
    assert after.envelope.dek_id != before.envelope.dek_id
    assert open_trip(runtime, after.envelope) == PLAINTEXT


def test_a_stored_version_that_does_not_match_the_location_is_refused():
    # The trusted location decides the version, never the stored envelope
    runtime = DevKeyProvider(keyring=rotated_keyring())
    version_2_store = MemoryStore(stored_trip())
    version_1_location = rot.FieldLocation(scope_id=SCOPE_ID, field=TRIP_FIELD, record_id=RECORD_ID)
    task = rot.RewrapTask(
        location=version_1_location,
        revision=REVISION,
        expected_generation=1,
        expected_wrapped=version_2_store.current.envelope.wrapped,
        destination_kek_id="org-kek",
        destination_kek_version=2,
    )

    with pytest.raises(EncryptedDataError) as raised:
        rot.rewrap_stored_envelope(
            version_2_store,
            DevMaintenanceKeyProvider(keyring=rotated_keyring()),
            EnvelopeVerifier(provider=runtime),
            task,
        )
    assert str(raised.value) == rot.VERSION_MISMATCH_ERROR
    assert version_2_store.writes == 0

    version_1_envelope = env.seal_field(
        DevKeyProvider(keyring=dev_keyring()),
        scope_id=SCOPE_ID,
        field=TRIP_FIELD,
        record_id=RECORD_ID,
        revision=REVISION,
        plaintext=PLAINTEXT,
    )
    version_1_store = MemoryStore(
        rot.StoredEnvelope(generation=1, revision=REVISION, envelope=version_1_envelope)
    )
    reseal_task = reseal.ResealTask(
        location=organization_location(),
        revision=REVISION,
        expected_generation=1,
        expected_wrapped=version_1_envelope.wrapped,
        expected_dek_id=version_1_envelope.dek_id,
    )
    with pytest.raises(EncryptedDataError) as raised:
        reseal.reseal_stored_envelope(
            version_1_store,
            reader=runtime,
            sealer=runtime,
            verifier=EnvelopeVerifier(provider=runtime),
            task=reseal_task,
        )
    assert str(raised.value) == rot.VERSION_MISMATCH_ERROR
    assert version_1_store.writes == 0


def test_a_location_refuses_a_binding_of_another_type():
    with pytest.raises(TypeError):
        rot.FieldLocation(scope_id=SCOPE_ID, field=TRIP_FIELD, record_id=RECORD_ID, binding={"organization_id": 7})


def test_the_verifier_opens_version_2_only_with_the_binding():
    runtime = DevKeyProvider(keyring=dev_keyring())
    sealed = seal_trip(runtime)
    verifier = EnvelopeVerifier(provider=runtime)

    assert verifier.verify_envelope(
        sealed,
        scope_id=SCOPE_ID,
        field=TRIP_FIELD,
        record_id=RECORD_ID,
        revision=REVISION,
        binding=TRIP_BINDING,
    ) is True
    with pytest.raises(EncryptedDataError):
        verifier.verify_envelope(
            sealed, scope_id=SCOPE_ID, field=TRIP_FIELD, record_id=RECORD_ID, revision=REVISION
        )


# The authenticator seed stays version 1


def test_the_authenticator_seed_is_still_sealed_under_version_1_without_an_organization():
    provider = RecordingProvider()
    seed = bytes(range(1, seeds.SECRET_BYTE_LENGTH + 1))

    sealed = seeds.seal_totp_seed(provider, scope_id=SCOPE_ID, authenticator_id=4, seed=seed)

    assert sealed.aad_version == 1
    assert provider.create_contexts == [
        km.KeyContext(scope_id=SCOPE_ID, key_purpose=km.KEY_PURPOSE_AUTHENTICATOR_SEED)
    ]


def test_a_stored_seed_that_claims_version_2_is_refused_before_any_key_call():
    provider = RecordingProvider()
    seed = bytes(range(1, seeds.SECRET_BYTE_LENGTH + 1))
    sealed = seeds.seal_totp_seed(provider, scope_id=SCOPE_ID, authenticator_id=4, seed=seed)
    stored = {
        "id": 4,
        "version": 1,
        "aad_version": 2,
        "dek_id": sealed.dek_id,
        "provider_id": sealed.wrapped.provider_id,
        "kek_id": sealed.wrapped.kek_id,
        "kek_version": sealed.wrapped.kek_version,
        "wrapped_key": sealed.wrapped.wrapped_key,
        "payload": sealed.payload,
    }

    with pytest.raises(EncryptedDataError):
        seeds.open_totp_seed(provider, stored, scope_id=SCOPE_ID)

    assert provider.unwrap_contexts == []


# Static tripwire: who may seal under version 1


# The modules that may call seal_field (version 1). New business code must
# use seal_organization_field, which binds the organization.
SEAL_FIELD_CALLERS = (
    "carelog/security/envelope_reseal.py",
    "carelog/security/mfa_seed_protection.py",
)


def seal_field_users(path):
    # True when the module imports seal_field or calls it by any name
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "seal_field":
                    return True
        if isinstance(node, ast.Attribute):
            if node.attr == "seal_field":
                return True
        if isinstance(node, ast.Name):
            if node.id == "seal_field":
                return True
    return False


def test_only_the_known_modules_use_seal_field():
    users = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        relative = path.relative_to(PROJECT_ROOT).as_posix()
        if relative == "carelog/security/envelope.py":
            continue
        if seal_field_users(path):
            users.append(relative)

    assert users == list(SEAL_FIELD_CALLERS)


# The modules that may call seal_organization_field (version 2). Every new
# caller is a new way to write version 2 data and needs a review.
# RECEIPT-02: the receipt protection facade checks its write gate.
SEAL_ORGANIZATION_FIELD_CALLERS = (
    "carelog/security/alias_nickname_protection.py",
    "carelog/security/envelope_reseal.py",
    "carelog/security/receipt_protection.py",
)


def name_users(path, wanted):
    # True when the module imports the name or uses it by any name or attribute
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == wanted:
                    return True
        if isinstance(node, ast.Attribute):
            if node.attr == wanted:
                return True
        if isinstance(node, ast.Name):
            if node.id == wanted:
                return True
    return False


def test_only_the_known_modules_use_seal_organization_field():
    users = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        relative = path.relative_to(PROJECT_ROOT).as_posix()
        if relative == "carelog/security/envelope.py":
            continue
        if name_users(path, "seal_organization_field"):
            users.append(relative)

    assert users == list(SEAL_ORGANIZATION_FIELD_CALLERS)


def test_the_organization_tripwire_finds_a_new_caller(tmp_path):
    source = tmp_path / "new_business_code.py"
    source.write_text(
        "from carelog.security import envelope\n"
        "def store(provider):\n"
        "    return envelope.seal_organization_field(provider)\n",
        encoding="utf-8",
    )

    assert name_users(source, "seal_organization_field") is True
    assert seal_field_users(source) is False


# Exact allow-lists of the version 2 building blocks, over every non-test
# Python file of the repository (the same listing as the gate tripwire).
# AAD_VERSION_2 is used only where it is defined: envelope.py writes version 2
# through its own ORGANIZATION_ENVELOPE_AAD_VERSION. A "def" is not a use for
# name_users, so the defining module aad.py of build_organization_field_aad is
# not in its list (the definition is checked separately).
VERSION_2_NAME_USERS = {
    "build_organization_field_aad": ["carelog/security/envelope.py"],
    "AAD_VERSION_2": ["carelog/security/aad.py"],
    "ORGANIZATION_ENVELOPE_AAD_VERSION": [
        "carelog/security/envelope.py",
        "carelog/security/key_rotation.py",
    ],
}
# The only module that calls EncryptedEnvelope(...) today. The rewrap of
# key_rotation.py makes its new envelope with dataclasses.replace of the stored
# one (same version, DEK id and payload), which is not a construction call;
# the other modules only name the class for type checks.
ENVELOPE_CONSTRUCTORS = ["carelog/security/envelope.py"]


def constructs_envelope(path):
    # True when the module calls EncryptedEnvelope(...) by name or attribute
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name) and node.func.id == "EncryptedEnvelope":
            return True
        if isinstance(node.func, ast.Attribute) and node.func.attr == "EncryptedEnvelope":
            return True
    return False


@pytest.mark.parametrize("wanted", sorted(VERSION_2_NAME_USERS.keys()))
def test_the_version_2_building_blocks_are_used_only_where_allowed(wanted):
    users = []
    for path in gate_support.non_test_python_files():
        if name_users(path, wanted):
            users.append(path.relative_to(PROJECT_ROOT).as_posix())

    assert users == VERSION_2_NAME_USERS[wanted]


def test_build_organization_field_aad_is_defined_in_aad_only():
    defining = []
    for path in gate_support.non_test_python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name == "build_organization_field_aad":
                    defining.append(path.relative_to(PROJECT_ROOT).as_posix())

    assert defining == ["carelog/security/aad.py"]


def test_only_the_envelope_module_constructs_an_envelope():
    constructors = []
    for path in gate_support.non_test_python_files():
        if constructs_envelope(path):
            constructors.append(path.relative_to(PROJECT_ROOT).as_posix())

    assert constructors == ENVELOPE_CONSTRUCTORS


def test_the_version_2_tripwires_find_a_planted_caller(tmp_path):
    source = tmp_path / "new_business_code.py"
    source.write_text(
        "from carelog.security import aad\n"
        "from carelog.security import envelope\n"
        "from carelog.security.envelope import ORGANIZATION_ENVELOPE_AAD_VERSION\n"
        "def forge(values):\n"
        "    header = aad.build_organization_field_aad(**values)\n"
        "    version = aad.AAD_VERSION_2\n"
        "    return envelope.EncryptedEnvelope(aad_version=version, **values)\n",
        encoding="utf-8",
    )

    for wanted in VERSION_2_NAME_USERS:
        assert name_users(source, wanted) is True
    assert constructs_envelope(source) is True

    plain = tmp_path / "type_check_only.py"
    plain.write_text(
        "from carelog.security.envelope import EncryptedEnvelope\n"
        "def check(value):\n"
        "    return type(value) is EncryptedEnvelope\n",
        encoding="utf-8",
    )
    assert constructs_envelope(plain) is False


def test_the_tripwire_finds_a_new_caller(tmp_path):
    source = tmp_path / "new_business_code.py"
    source.write_text(
        "from carelog.security import envelope\n"
        "def store(provider):\n"
        "    return envelope.seal_field(provider)\n",
        encoding="utf-8",
    )

    assert seal_field_users(source) is True
