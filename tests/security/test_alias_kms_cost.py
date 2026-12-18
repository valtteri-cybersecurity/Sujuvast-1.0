"""KMS call counts of the alias nickname operations (PROFILE-ALIAS-02, P9).

Synthetic data and a counting development provider; no KMS is called. The
nickname field and AAD v2 do not exist yet, so an approved field of the same
envelope (CLIENT_FIRST_NAME) stands in for the sealing: one value costs the
same whatever its field. GenerateDataKey and Decrypt are the KMS operations
behind create_data_key and unwrap_data_key.
"""

import secrets

import pytest

from carelog.profiles.alias.alias_rules import NICKNAME_UNIQUENESS_VERSION
from carelog.profiles.alias.alias_rules import uniqueness_key
from carelog.security import aad
from carelog.security import alias_nickname_protection as lookup
from carelog.security import envelope
from carelog.security import key_management as km
from carelog.security.dev_key_provider import DevKeyProvider
from carelog.security.dev_keyring import DevKey
from carelog.security.dev_keyring import DevKeyring

SCOPE_ID = bytes(range(1, 17))
ORGANIZATION_ID = 11
STAND_IN_FIELD = aad.CLIENT_FIRST_NAME
LIST_SIZE = 25


class CountingProvider:
    def __init__(self, inner):
        self.inner = inner
        self.generate = 0
        self.decrypt = 0

    @property
    def provider_id(self):
        return self.inner.provider_id

    def create_data_key(self, *, context):
        self.generate = self.generate + 1
        return self.inner.create_data_key(context=context)

    def unwrap_data_key(self, wrapped, *, context):
        self.decrypt = self.decrypt + 1
        return self.inner.unwrap_data_key(wrapped, context=context)

    def take(self):
        counts = (self.generate, self.decrypt)
        self.generate = 0
        self.decrypt = 0
        return counts


@pytest.fixture
def provider(monkeypatch):
    approved = set(km.APPROVED_KEY_PURPOSES)
    approved.add(lookup.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST)
    monkeypatch.setattr(km, "APPROVED_KEY_PURPOSES", frozenset(approved))
    keys = []
    for purpose, kek_id in (
        (km.KEY_PURPOSE_BUSINESS_FIELD, "business-kek"),
        (lookup.KEY_PURPOSE_ALIAS_LOOKUP_DIGEST, "alias-lookup-kek"),
    ):
        keys.append(
            DevKey(
                key_purpose=purpose,
                kek_id=kek_id,
                kek_version=1,
                key_bytes=secrets.token_bytes(32),
            )
        )
    keyring = DevKeyring(environment="test", keys=tuple(keys))
    return CountingProvider(DevKeyProvider(keyring=keyring))


def stored_lookup_key(provider):
    wrapped = lookup.create_alias_lookup_key(provider, scope_id=SCOPE_ID, organization_id=ORGANIZATION_ID)
    return {
        "organization_id": ORGANIZATION_ID,
        "provider_id": wrapped.provider_id,
        "kek_id": wrapped.kek_id,
        "kek_version": wrapped.kek_version,
        "wrapped_key": wrapped.wrapped_key,
    }


def protect(provider, row, client_id, revision, nickname):
    # What a create or a rename does: seal the value, load the lookup key of
    # the organization once and take the digest locally.
    sealed = envelope.seal_field(
        provider,
        scope_id=SCOPE_ID,
        field=STAND_IN_FIELD,
        record_id=client_id,
        revision=revision,
        plaintext=nickname.encode("utf-8"),
    )
    digester = lookup.load_alias_lookup_digester(
        provider, row, scope_id=SCOPE_ID, organization_id=ORGANIZATION_ID
    )
    digester.digest(rule_version=NICKNAME_UNIQUENESS_VERSION, key_text=uniqueness_key(nickname))
    return sealed


def reveal(provider, sealed, client_id, revision):
    return envelope.open_field(
        provider,
        sealed,
        scope_id=SCOPE_ID,
        field=STAND_IN_FIELD,
        record_id=client_id,
        revision=revision,
    )


def test_measured_kms_calls_per_operation(provider):
    row = stored_lookup_key(provider)
    # Provisioning of an organization: one GenerateDataKey, once.
    assert provider.take() == (1, 0)

    first = protect(provider, row, 1, 1, "Hilma")
    # Create: GenerateDataKey for the value, Decrypt for the lookup key.
    assert provider.take() == (1, 1)

    renamed = protect(provider, row, 1, 2, "Hilma Toinen")
    assert provider.take() == (1, 1)

    assert reveal(provider, renamed, 1, 2) == "Hilma Toinen".encode("utf-8")
    # Reading one client: one Decrypt; no lookup key is needed to read.
    assert provider.take() == (0, 1)

    values = []
    for client_id in range(1, LIST_SIZE + 1):
        values.append(protect(provider, row, client_id, 1, "Asiakas " + str(client_id)))
    provider.take()
    for index in range(LIST_SIZE):
        reveal(provider, values[index], index + 1, 1)
    # A page of N clients (also a calendar, home page or report that shows N
    # different clients): N Decrypt calls, bounded by the page limit of 200.
    assert provider.take() == (0, LIST_SIZE)

    for nickname in ("A", "B", "C"):
        lookup.AliasLookupDigester(
            key=secrets.token_bytes(32), organization_id=ORGANIZATION_ID
        ).digest(rule_version=NICKNAME_UNIQUENESS_VERSION, key_text=uniqueness_key(nickname))
    # The digest itself is local HMAC: no KMS call.
    assert provider.take() == (0, 0)
    assert first is not None
