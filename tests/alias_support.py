"""Test doubles of the alias protection and storage. Test code only.

The protector encrypts with real AES-GCM under a key per organization that
lives only in the test process. It is not the SEC-V1-05 implementation.
"""

import secrets

from carelog.profiles.alias.alias_adapter import AliasAdapter
from carelog.profiles.alias.alias_rules import NICKNAME_UNIQUENESS_VERSION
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
from carelog.security.alias_nickname_protection import AliasLookupDigester
from carelog.services.alias_clients import AliasComponents
from carelog.services.alias_clients import _postgres_engine
from carelog.services.alias_protection import ProtectedNickname
from carelog.services.exceptions import AliasNicknameTakenError


def build_protected_nickname(**changes):
    """A stored envelope with synthetic key data; changes replace values."""
    values = {
        "aad_version": 2,
        "dek_id": b"d" * 16,
        "provider_id": "test",
        "kek_id": "test-key",
        "kek_version": 1,
        "wrapped_key": b"w" * 64,
        "payload": b"p" * 80,
        "lookup_digest": b"t" * 32,
    }
    values.update(changes)
    return ProtectedNickname(**values)


class FakeProtector:
    """Real AES-GCM with a test key in place of the coming AAD v2 sealing, and
    the real lookup digester of the security package."""

    def __init__(self):
        self.keys = {}
        self.lookup_keys = {}

    def _key(self, keys, organization_id):
        if organization_id not in keys:
            keys[organization_id] = secrets.token_bytes(32)
        return keys[organization_id]

    def _aad(self, organization_id, client_id, revision):
        text = str(organization_id) + ":" + str(client_id) + ":" + str(revision)
        return text.encode("ascii").ljust(AAD_BYTE_LENGTH, b" ")

    def protect(self, *, organization_id, client_id, revision, nickname, key_text):
        payload = encrypt_bytes(
            self._key(self.keys, organization_id),
            nickname.encode("utf-8"),
            self._aad(organization_id, client_id, revision),
        )
        digester = AliasLookupDigester(
            key=self._key(self.lookup_keys, organization_id),
            organization_id=organization_id,
        )
        digest = digester.digest(
            rule_version=NICKNAME_UNIQUENESS_VERSION, key_text=key_text
        )
        return build_protected_nickname(payload=payload, lookup_digest=digest)

    def reveal(self, *, organization_id, client_id, revision, protected):
        plaintext = decrypt_bytes(
            self._key(self.keys, organization_id),
            protected.payload,
            self._aad(organization_id, client_id, revision),
        )
        return plaintext.decode("utf-8")


class FakeStore:
    """Rows by (organization id, client id). Records what it was given.

    It refuses a second row with the same (organization id, lookup digest),
    archived rows included, as UNIQUE (organization_id, alias_lookup_digest_hex)
    of the candidate migration does.
    """

    def __init__(self):
        self.rows = {}
        self.written = []
        self.next_id = 100

    def reserve_client_id(self, cursor):
        self.next_id = self.next_id + 1
        return self.next_id

    def _refuse_taken(self, organization_id, client_id, protected):
        for key, row in self.rows.items():
            if key[0] != organization_id or key[1] == client_id:
                continue
            if row["protected_nickname"].lookup_digest == protected.lookup_digest:
                raise AliasNicknameTakenError("Nickname in use")

    def insert(
        self, cursor, *, organization_id, actor_id, client_id, revision, protected
    ):
        self._refuse_taken(organization_id, client_id, protected)
        self.written.append(protected)
        self.rows[(organization_id, client_id)] = {
            "id": client_id,
            "revision": revision,
            "archived_at": None,
            "protected_nickname": protected,
        }

    def select(self, cursor, *, organization_id, client_id, for_update=False):
        return self.rows.get((organization_id, client_id))

    def select_active(self, cursor, *, organization_id, after_id, limit):
        found = []
        for key in sorted(self.rows):
            row = self.rows[key]
            if key[0] != organization_id or row["archived_at"] is not None:
                continue
            if row["id"] > after_id and len(found) < limit:
                found.append(row)
        return found

    def update(
        self, cursor, *, organization_id, actor_id, client_id, revision, protected
    ):
        row = self.rows.get((organization_id, client_id))
        if row is None:
            return False
        # As update_alias_nickname: an archived client is not changed.
        if row["archived_at"] is not None:
            return False
        self._refuse_taken(organization_id, client_id, protected)
        self.written.append(protected)
        row["revision"] = revision
        row["protected_nickname"] = protected
        return True

    def archive(self, cursor, *, organization_id, actor_id, client_id):
        row = self.rows.get((organization_id, client_id))
        if row is None:
            return False
        row["archived_at"] = "archived"
        return True

    def restore(self, cursor, *, organization_id, actor_id, client_id):
        row = self.rows.get((organization_id, client_id))
        if row is None:
            return False
        row["archived_at"] = None
        return True


def available_alias_resolver():
    """A resolver as it will be when the alias storage is approved."""
    definition = ProfileDefinition(
        profile_type=ProfileType.ALIAS,
        availability=ProfileAvailability.AVAILABLE,
        supported_operations=ALIAS_OPERATIONS,
        adapter=AliasAdapter(),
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
        database_engine=_postgres_engine,
    )
