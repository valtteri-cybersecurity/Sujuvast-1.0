"""Tests for alias lookup and envelope protection with synthetic keys."""

import copy
import hashlib
import hmac
import pickle
import secrets
from pathlib import Path

import pytest

from carelog.profiles.alias.alias_rules import NICKNAME_UNIQUENESS_VERSION
from carelog.profiles.alias.alias_rules import uniqueness_key
from carelog.security import alias_nickname_protection as lookup
from carelog.security import envelope
from carelog.security import key_management as km
from carelog.security.dev_key_maintenance import DevMaintenanceKeyProvider
from carelog.security.dev_key_provider import DevKeyProvider
from carelog.security.dev_keyring import DevKey
from carelog.security.dev_keyring import DevKeyring
from carelog.security.errors import KeyUnavailableError
from carelog.security.errors import EncryptedDataError
from carelog.security.key_lifecycle import KEY_STATE_DECRYPT_ONLY

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCOPE_ID = bytes(range(1, 17))
ORGANIZATION_A = 11
ORGANIZATION_B = 12
VERSION = NICKNAME_UNIQUENESS_VERSION
CANARY = "Lookupcanary Hilma"


class CountingProvider:
    """Passes calls to a development provider and counts them by kind."""

    def __init__(self, inner):
        self.inner = inner
        self.creates = 0
        self.unwraps = 0
        self.fail = None

    @property
    def provider_id(self):
        return self.inner.provider_id

    def create_data_key(self, *, context):
        self.creates = self.creates + 1
        if self.fail is not None:
            raise self.fail
        return self.inner.create_data_key(context=context)

    def unwrap_data_key(self, wrapped, *, context):
        self.unwraps = self.unwraps + 1
        if self.fail is not None:
            raise self.fail
        return self.inner.unwrap_data_key(wrapped, context=context)


@pytest.fixture
def activated():
    """Require the real purpose registration for the lookup tests."""
    assert lookup.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST in km.APPROVED_KEY_PURPOSES


def dev_provider(purpose):
    key = DevKey(
        key_purpose=purpose,
        kek_id="alias-lookup-kek",
        kek_version=1,
        key_bytes=secrets.token_bytes(32),
    )
    return CountingProvider(DevKeyProvider(keyring=DevKeyring(environment="test", keys=(key,))))


def stored_row(wrapped, organization_id):
    return {
        "organization_id": organization_id,
        "provider_id": wrapped.provider_id,
        "kek_id": wrapped.kek_id,
        "kek_version": wrapped.kek_version,
        "wrapped_key": wrapped.wrapped_key,
    }


def digester(organization_id=ORGANIZATION_A, key=None):
    if key is None:
        key = secrets.token_bytes(32)
    return lookup.AliasLookupDigester(key=key, organization_id=organization_id)


def digest_of(target, nickname):
    return target.digest(rule_version=VERSION, key_text=uniqueness_key(nickname))


# The digest


def test_equal_nicknames_give_equal_full_length_digests():
    target = digester()
    first = digest_of(target, "Hilma")
    assert len(first) == 32
    for variant in ("hilma", "  HILMA ", "Ｈｉｌｍａ"):
        assert digest_of(target, variant) == first


@pytest.mark.parametrize("other", ["Hilma 2", "Hilda", "Hälma"])
def test_different_nicknames_give_different_digests(other):
    target = digester()
    assert digest_of(target, other) != digest_of(target, "Hilma")


def test_organizations_cannot_compare_digests():
    key = secrets.token_bytes(32)
    # Different keys: unrelated digests.
    assert digest_of(digester(ORGANIZATION_A), "Hilma") != digest_of(
        digester(ORGANIZATION_B), "Hilma"
    )
    # Even the same key moved to another organization gives another digest.
    assert digest_of(digester(ORGANIZATION_A, key), "Hilma") != digest_of(
        digester(ORGANIZATION_B, key), "Hilma"
    )


def test_the_digest_is_keyed_and_holds_no_text():
    target = digester()
    value = digest_of(target, CANARY)
    key_text = uniqueness_key(CANARY)
    assert value != hashlib.sha256(key_text.encode("utf-8")).digest()
    assert value != hashlib.sha256(CANARY.encode("utf-8")).digest()
    assert key_text.encode("utf-8") not in value


def test_the_digest_is_the_documented_hmac():
    key = secrets.token_bytes(32)
    message = (
        b"sujuvast-alias-lookup\x00alias-unique-v1\x00"
        + ORGANIZATION_A.to_bytes(8, "big")
        + b"\x00hilma"
    )
    expected = hmac.new(key, message, hashlib.sha256).digest()
    assert digest_of(digester(ORGANIZATION_A, key), "Hilma") == expected


@pytest.mark.parametrize(
    ("rule_version", "key_text"),
    [
        ("alias-unique-v0", "hilma"),
        ("alias-unique-v2", "hilma"),
        (None, "hilma"),
        (VERSION, ""),
        (VERSION, None),
        (VERSION, b"hilma"),
        (VERSION, "\ud800"),
    ],
)
def test_unknown_versions_and_bad_text_are_refused(rule_version, key_text):
    with pytest.raises((TypeError, ValueError)) as caught:
        digester().digest(rule_version=rule_version, key_text=key_text)
    assert caught.value.__cause__ is None


@pytest.mark.parametrize(
    ("key", "organization_id"),
    [
        (b"", ORGANIZATION_A),
        (b"k" * 31, ORGANIZATION_A),
        (b"k" * 33, ORGANIZATION_A),
        (bytes(32), ORGANIZATION_A),
        ("k" * 32, ORGANIZATION_A),
        (b"k" * 32, 0),
        (b"k" * 32, True),
        (b"k" * 32, 2**63),
    ],
)
def test_unusable_keys_and_organizations_are_refused(key, organization_id):
    with pytest.raises(ValueError) as caught:
        lookup.AliasLookupDigester(key=key, organization_id=organization_id)
    assert str(caught.value) == lookup.KEY_ERROR


def test_the_digester_cannot_be_changed_copied_or_shown():
    target = digester()
    with pytest.raises(AttributeError):
        target._key = b"k" * 32
    with pytest.raises(AttributeError):
        target._organization_id = ORGANIZATION_B
    with pytest.raises(TypeError):
        pickle.dumps(target)
    with pytest.raises(TypeError):
        copy.copy(target)
    assert repr(target) == "AliasLookupDigester()"


# The stored key


def test_a_provider_for_another_purpose_cannot_create_a_lookup_key():
    provider = dev_provider(km.KEY_PURPOSE_BUSINESS_FIELD)
    with pytest.raises((TypeError, ValueError, KeyUnavailableError)):
        lookup.create_alias_lookup_key(provider, scope_id=SCOPE_ID, organization_id=ORGANIZATION_A)
    assert lookup.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST in km.APPROVED_KEY_PURPOSES


def test_an_activated_lookup_purpose_requires_an_organization(activated):
    with pytest.raises(ValueError) as caught:
        km.KeyContext(
            scope_id=SCOPE_ID,
            key_purpose=lookup.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST,
        )
    assert str(caught.value) == km.ORGANIZATION_ID_VALUE_ERROR


def test_a_stored_key_gives_the_same_digests_with_one_unwrap(activated):
    provider = dev_provider(lookup.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST)
    wrapped = lookup.create_alias_lookup_key(provider, scope_id=SCOPE_ID, organization_id=ORGANIZATION_A)
    row = stored_row(wrapped, ORGANIZATION_A)

    first = lookup.load_alias_lookup_digester(
        provider, row, scope_id=SCOPE_ID, organization_id=ORGANIZATION_A
    )
    second = lookup.load_alias_lookup_digester(
        provider, row, scope_id=SCOPE_ID, organization_id=ORGANIZATION_A
    )

    assert digest_of(first, "Hilma") == digest_of(second, "hilma")
    # KMS cost: one GenerateDataKey per organization, one Decrypt per load,
    # and no call per digest.
    for nickname in ("A", "B", "C", "D"):
        digest_of(first, nickname)
    assert provider.creates == 1
    assert provider.unwraps == 2


def test_real_envelope_protects_a_nickname_and_refuses_a_moved_record(monkeypatch):
    keys = (
        DevKey(
            key_purpose=lookup.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST,
            kek_id="alias-lookup-kek",
            kek_version=1,
            key_bytes=secrets.token_bytes(32),
        ),
        DevKey(
            key_purpose=km.KEY_PURPOSE_BUSINESS_FIELD,
            kek_id="business-kek",
            kek_version=1,
            key_bytes=secrets.token_bytes(32),
        ),
    )
    provider = DevKeyProvider(keyring=DevKeyring(environment="test", keys=keys))
    wrapped = lookup.create_alias_lookup_key(
        provider, scope_id=SCOPE_ID, organization_id=ORGANIZATION_A
    )
    stored = stored_row(wrapped, ORGANIZATION_A)
    def load_stored_key(organization_id):
        return stored

    protector = lookup.EnvelopeNicknameProtector(
        provider, SCOPE_ID, load_stored_key
    )
    monkeypatch.setattr(envelope, "ORGANIZATION_SEALING_ENABLED", True)

    protected = protector.protect(
        organization_id=ORGANIZATION_A,
        client_id=17,
        revision=1,
        nickname="Hilma",
        key_text=uniqueness_key("Hilma"),
    )
    assert b"Hilma" not in protected.payload
    assert protector.reveal(
        organization_id=ORGANIZATION_A, client_id=17, revision=1,
        protected=protected,
    ) == "Hilma"
    with pytest.raises(EncryptedDataError):
        protector.reveal(
            organization_id=ORGANIZATION_B, client_id=17, revision=1,
            protected=protected,
        )
    with pytest.raises(EncryptedDataError):
        protector.reveal(
            organization_id=ORGANIZATION_A, client_id=18, revision=1,
            protected=protected,
        )


def test_real_protector_refuses_a_missing_key_and_the_closed_write_gate():
    keys = (
        DevKey(
            key_purpose=lookup.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST,
            kek_id="alias-lookup-kek",
            kek_version=1,
            key_bytes=secrets.token_bytes(32),
        ),
        DevKey(
            key_purpose=km.KEY_PURPOSE_BUSINESS_FIELD,
            kek_id="business-kek",
            kek_version=1,
            key_bytes=secrets.token_bytes(32),
        ),
    )
    provider = DevKeyProvider(keyring=DevKeyring(environment="test", keys=keys))

    def missing_key(organization_id):
        return None

    missing = lookup.EnvelopeNicknameProtector(provider, SCOPE_ID, missing_key)
    with pytest.raises(KeyUnavailableError):
        missing.protect(
            organization_id=ORGANIZATION_A, client_id=17, revision=1,
            nickname="Hilma", key_text=uniqueness_key("Hilma"),
        )

    wrapped = lookup.create_alias_lookup_key(
        provider, scope_id=SCOPE_ID, organization_id=ORGANIZATION_A
    )

    def present_key(organization_id):
        return stored_row(wrapped, organization_id)

    present = lookup.EnvelopeNicknameProtector(provider, SCOPE_ID, present_key)
    with pytest.raises(KeyUnavailableError) as caught:
        present.protect(
            organization_id=ORGANIZATION_A, client_id=17, revision=1,
            nickname="Hilma", key_text=uniqueness_key("Hilma"),
        )
    assert str(caught.value) == envelope.ORGANIZATION_SEALING_CLOSED_ERROR


def test_real_protector_refuses_a_lookup_key_text_that_does_not_match_the_nickname():
    def missing_key(organization_id):
        raise AssertionError("key loader must not run")

    protector = lookup.EnvelopeNicknameProtector(object(), SCOPE_ID, missing_key)
    with pytest.raises(ValueError) as caught:
        protector.protect(
            organization_id=ORGANIZATION_A, client_id=17, revision=1,
            nickname="Hilma", key_text="other",
        )
    assert str(caught.value) == lookup.ARGUMENT_ERROR


def test_a_key_row_of_another_organization_is_refused(activated):
    provider = dev_provider(lookup.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST)
    wrapped = lookup.create_alias_lookup_key(provider, scope_id=SCOPE_ID, organization_id=ORGANIZATION_A)

    with pytest.raises(KeyUnavailableError) as caught:
        lookup.load_alias_lookup_digester(
            provider,
            stored_row(wrapped, ORGANIZATION_A),
            scope_id=SCOPE_ID,
            organization_id=ORGANIZATION_B,
        )
    assert str(caught.value) == lookup.UNAVAILABLE_ERROR
    assert provider.unwraps == 0


def test_a_moved_key_row_cannot_unwrap_under_another_organization(activated):
    provider = dev_provider(lookup.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST)
    wrapped = lookup.create_alias_lookup_key(
        provider, scope_id=SCOPE_ID, organization_id=ORGANIZATION_A
    )
    moved = stored_row(wrapped, ORGANIZATION_B)

    with pytest.raises(KeyUnavailableError) as caught:
        lookup.load_alias_lookup_digester(
            provider, moved, scope_id=SCOPE_ID, organization_id=ORGANIZATION_B
        )
    assert str(caught.value) == lookup.UNAVAILABLE_ERROR
    assert caught.value.__cause__ is None


def test_a_key_of_another_purpose_or_scope_does_not_unwrap(activated):
    provider = dev_provider(lookup.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST)
    wrapped = lookup.create_alias_lookup_key(provider, scope_id=SCOPE_ID, organization_id=ORGANIZATION_A)
    row = stored_row(wrapped, ORGANIZATION_A)

    with pytest.raises(KeyUnavailableError):
        lookup.load_alias_lookup_digester(
            provider, row, scope_id=bytes(range(17, 33)), organization_id=ORGANIZATION_A
        )


@pytest.mark.parametrize(
    "change",
    [
        {"wrapped_key": b"x" * 40},
        {"wrapped_key": b""},
        {"kek_version": 0},
        {"kek_id": "other-kek"},
        {"provider_id": ""},
        {"organization_id": None},
    ],
)
def test_damaged_rows_give_one_fixed_error(activated, change):
    provider = dev_provider(lookup.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST)
    wrapped = lookup.create_alias_lookup_key(provider, scope_id=SCOPE_ID, organization_id=ORGANIZATION_A)
    row = stored_row(wrapped, ORGANIZATION_A)
    row.update(change)

    with pytest.raises(KeyUnavailableError) as caught:
        lookup.load_alias_lookup_digester(
            provider, row, scope_id=SCOPE_ID, organization_id=ORGANIZATION_A
        )
    assert str(caught.value) == lookup.UNAVAILABLE_ERROR
    assert caught.value.__cause__ is None


@pytest.mark.parametrize("row", [None, [], {"organization_id": ORGANIZATION_A}])
def test_missing_rows_are_refused(activated, row):
    provider = dev_provider(lookup.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST)
    with pytest.raises(KeyUnavailableError):
        lookup.load_alias_lookup_digester(
            provider, row, scope_id=SCOPE_ID, organization_id=ORGANIZATION_A
        )
    assert provider.unwraps == 0


def test_a_failing_key_service_gives_the_fixed_error(activated):
    provider = dev_provider(lookup.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST)
    wrapped = lookup.create_alias_lookup_key(provider, scope_id=SCOPE_ID, organization_id=ORGANIZATION_A)
    provider.fail = KeyUnavailableError("provider detail " + CANARY)

    with pytest.raises(KeyUnavailableError) as caught:
        lookup.load_alias_lookup_digester(
            provider,
            stored_row(wrapped, ORGANIZATION_A),
            scope_id=SCOPE_ID,
            organization_id=ORGANIZATION_A,
        )
    assert CANARY not in str(caught.value)
    assert caught.value.__cause__ is None


def test_a_kek_rewrap_keeps_every_digest(activated):
    # Rotation is a rewrap of the key encryption key with the existing
    # maintenance path: the plaintext key does not change, so the digests of
    # old and new rows stay comparable and the UNIQUE constraint keeps working.
    old_kek = secrets.token_bytes(32)
    old = DevKey(
        key_purpose=lookup.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST,
        kek_id="alias-lookup-kek",
        kek_version=1,
        key_bytes=old_kek,
    )
    old_after = DevKey(
        key_purpose=lookup.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST,
        kek_id="alias-lookup-kek",
        kek_version=1,
        key_bytes=old_kek,
        key_state=KEY_STATE_DECRYPT_ONLY,
    )
    new = DevKey(
        key_purpose=lookup.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST,
        kek_id="alias-lookup-kek",
        kek_version=2,
        key_bytes=secrets.token_bytes(32),
    )
    before_ring = DevKeyring(environment="test", keys=(old,))
    after_ring = DevKeyring(environment="test", keys=(old_after, new))
    provider = DevKeyProvider(keyring=before_ring)
    context = lookup.lookup_key_context(SCOPE_ID, ORGANIZATION_A)
    wrapped = lookup.create_alias_lookup_key(provider, scope_id=SCOPE_ID, organization_id=ORGANIZATION_A)
    before = lookup.load_alias_lookup_digester(
        provider,
        stored_row(wrapped, ORGANIZATION_A),
        scope_id=SCOPE_ID,
        organization_id=ORGANIZATION_A,
    )

    maintenance = DevMaintenanceKeyProvider(keyring=after_ring)
    rewrapped = maintenance.rewrap_data_key(wrapped, context=context)
    assert rewrapped.kek_version == 2
    assert rewrapped.wrapped_key != wrapped.wrapped_key
    after = lookup.load_alias_lookup_digester(
        DevKeyProvider(keyring=after_ring),
        stored_row(rewrapped, ORGANIZATION_A),
        scope_id=SCOPE_ID,
        organization_id=ORGANIZATION_A,
    )

    assert digest_of(before, "Hilma") == digest_of(after, " hilma ")


def test_the_module_uses_no_development_key_module():
    source = (PROJECT_ROOT / "carelog" / "security" / "alias_nickname_protection.py").read_text(
        encoding="utf-8"
    )
    assert "dev_key" not in source
    assert "random" not in source.split('"""', 2)[2]
