"""Test doubles of the alias protection and storage. Test code only.

The protector encrypts with real AES-GCM under a key per organization that
lives only in the test process. It is not the SEC-V1-05 implementation.
"""

import hashlib
import hmac
import secrets

from carelog.profiles.alias.adapter import AliasProfileAdapter
from carelog.profiles.alias.alias_rules import AliasValidationRules
from carelog.profiles.definitions import ALIAS_OPERATIONS
from carelog.profiles.definitions import ProfileDefinition
from carelog.profiles.policies import PRODUCTION_V1_DEPLOYMENT_POLICY
from carelog.profiles.policies import OrganizationProfilePolicy
from carelog.profiles.profile_types import ProfileAvailability
from carelog.profiles.profile_types import ProfileType
from carelog.profiles.registry import ProfileRegistry
from carelog.profiles.resolver import ProfileResolver
from carelog.security.aead import AAD_BYTE_LENGTH
from carelog.security.aead import decrypt_bytes
from carelog.security.aead import encrypt_bytes
from carelog.services.alias_clients import AliasComponents
from carelog.services.alias_protection import ProtectedNickname


class FakeProtector:
    def __init__(self):
        self.keys = {}
        self.lookup_keys = {}

    def _key(self, keys, organization_id):
        if organization_id not in keys:
            keys[organization_id] = secrets.token_bytes(32)
        return keys[organization_id]

    def _aad(self, organization_id, client_id):
        text = str(organization_id) + ":" + str(client_id)
        return text.encode("ascii").ljust(AAD_BYTE_LENGTH, b" ")

    def protect(self, *, organization_id, client_id, nickname):
        payload = encrypt_bytes(
            self._key(self.keys, organization_id),
            nickname.encode("utf-8"),
            self._aad(organization_id, client_id),
        )
        tag = hmac.new(
            self._key(self.lookup_keys, organization_id),
            nickname.encode("utf-8"),
            hashlib.sha256,
        ).digest()
        return ProtectedNickname(sealed_value=payload, lookup_tag=tag)

    def reveal(self, *, organization_id, client_id, protected):
        plaintext = decrypt_bytes(
            self._key(self.keys, organization_id),
            protected.sealed_value,
            self._aad(organization_id, client_id),
        )
        return plaintext.decode("utf-8")


class FakeStore:
    """Rows by (organization id, client id). Records what it was given."""

    def __init__(self):
        self.rows = {}
        self.written = []
        self.next_id = 100

    def reserve_client_id(self, cursor):
        self.next_id = self.next_id + 1
        return self.next_id

    def insert(self, cursor, *, organization_id, actor_id, client_id, protected):
        self.written.append(protected)
        self.rows[(organization_id, client_id)] = {
            "id": client_id,
            "archived_at": None,
            "protected_nickname": protected,
        }

    def select(self, cursor, *, organization_id, client_id):
        return self.rows.get((organization_id, client_id))

    def select_active(self, cursor, *, organization_id):
        found = []
        for key, row in self.rows.items():
            if key[0] == organization_id and row["archived_at"] is None:
                found.append(row)
        return found

    def update(self, cursor, *, organization_id, actor_id, client_id, protected):
        row = self.rows.get((organization_id, client_id))
        if row is None:
            return False
        self.written.append(protected)
        row["protected_nickname"] = protected
        return True

    def archive(self, cursor, *, organization_id, actor_id, client_id):
        row = self.rows.get((organization_id, client_id))
        if row is None:
            return False
        row["archived_at"] = "archived"
        return True


def available_alias_resolver():
    """A resolver as it will be when the alias storage is approved."""
    definition = ProfileDefinition(
        profile_type=ProfileType.ALIAS,
        availability=ProfileAvailability.AVAILABLE,
        supported_operations=ALIAS_OPERATIONS,
        adapter=AliasProfileAdapter(),
        validation_rules=AliasValidationRules(),
    )
    return ProfileResolver(
        registry=ProfileRegistry((definition,)),
        deployment_policy=PRODUCTION_V1_DEPLOYMENT_POLICY,
    )


def alias_grant(organization_id):
    return OrganizationProfilePolicy(
        organization_id=organization_id,
        allowed_profiles=frozenset({ProfileType.ALIAS}),
    )


def build_test_components(protector=None, store=None, resolver=None, grant=None):
    if protector is None:
        protector = FakeProtector()
    if store is None:
        store = FakeStore()
    if resolver is None:
        resolver = available_alias_resolver()
    if grant is None:
        grant = alias_grant
    return AliasComponents(
        resolver=resolver,
        organization_policy=grant,
        protector=protector,
        store=store,
    )
