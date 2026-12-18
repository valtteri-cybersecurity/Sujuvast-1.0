"""The PostgreSQL store of the alias clients (AliasClientStore).

It runs the alias repositories in the caller's transaction and turns their
rows into ProtectedNickname values and back. It never sees a clear nickname.
The UNIQUE constraint of the lookup digest is the uniqueness check; its
refusal becomes AliasNicknameTakenError, and nothing else of the database
error is kept.

The trusted Alias runtime builder uses this store. The schema remains an
unregistered candidate until the migration numbering is resolved.
"""

from psycopg.errors import UniqueViolation

from carelog.database.repositories.insert_alias_client import insert_alias_client
from carelog.database.repositories.profile_grants import load_profile_policy
from carelog.database.repositories.profile_grants import lock_profile_guard
from carelog.database.repositories.select_alias_lookup_key import select_alias_lookup_key
from carelog.database.repositories.reserve_client_id import reserve_client_id
from carelog.database.repositories.select_alias_client import select_alias_client
from carelog.database.repositories.select_alias_clients import select_alias_clients
from carelog.database.repositories.set_alias_client_archived import (
    set_alias_client_archived,
)
from carelog.database.repositories.update_alias_nickname import update_alias_nickname
from carelog.services.alias_protection import ProtectedNickname
from carelog.services.exceptions import AliasNicknameTakenError

NICKNAME_TAKEN_ERROR = "Nickname in use"

# The name of the unique index of the lookup digest. The migration must create
# exactly this name; tests/test_alias_storage_candidate.py checks it.
NICKNAME_UNIQUE_INDEX = "uq_clients_alias_lookup"

# The stored columns of a protected nickname, by the name of its field.
ENVELOPE_COLUMNS = (
    ("aad_version", "nickname_aad_version"),
    ("dek_id", "nickname_dek_id"),
    ("provider_id", "nickname_provider_id"),
    ("kek_id", "nickname_kek_id"),
    ("kek_version", "nickname_kek_version"),
    ("wrapped_key", "nickname_wrapped_key"),
    ("payload", "nickname_payload"),
    ("lookup_digest", "alias_lookup_digest"),
)


def _sealed_values(protected: ProtectedNickname) -> dict:
    if type(protected) is not ProtectedNickname:
        raise TypeError("protected must be ProtectedNickname")
    return {
        "aad_version": protected.aad_version,
        "dek_id": protected.dek_id,
        "provider_id": protected.provider_id,
        "kek_id": protected.kek_id,
        "kek_version": protected.kek_version,
        "wrapped_key": protected.wrapped_key,
        "payload": protected.payload,
        "lookup_digest": protected.lookup_digest,
    }


def _protected_from_row(row: dict) -> ProtectedNickname | None:
    # A damaged envelope gives None, which the service refuses to show.
    values = {}
    for field, column in ENVELOPE_COLUMNS:
        value = row[column]
        # PostgreSQL returns BYTEA as bytes; anything else is refused.
        values[field] = value
    protected = None
    try:
        protected = ProtectedNickname(**values)
    except (TypeError, ValueError):
        protected = None
    return protected


def _to_service_row(row: dict) -> dict:
    service_row = {}
    for name, value in row.items():
        service_row[name] = value
    service_row["revision"] = row["nickname_revision"]
    service_row["protected_nickname"] = _protected_from_row(row)
    for field, column in ENVELOPE_COLUMNS:
        del service_row[column]
    del service_row["nickname_revision"]
    return service_row


def _is_nickname_taken(error: UniqueViolation) -> bool:
    return error.diag.constraint_name == NICKNAME_UNIQUE_INDEX


class PostgresAliasClientStore:
    """AliasClientStore on the clients table of PostgreSQL. Stateless."""

    __slots__ = ()

    def lock_profile_guard(self, cursor: object, organization_id: int) -> bool:
        return lock_profile_guard(cursor, organization_id)

    def load_profile_policy(self, cursor: object, organization_id: int):
        return load_profile_policy(cursor, organization_id)

    def reserve_client_id(self, cursor: object) -> int:
        return reserve_client_id(cursor)

    def insert(
        self,
        cursor: object,
        *,
        organization_id: int,
        actor_id: int,
        client_id: int,
        revision: int,
        protected: ProtectedNickname,
    ) -> None:
        sealed = _sealed_values(protected)
        taken = False
        try:
            insert_alias_client(
                cursor, organization_id, actor_id, client_id, revision, sealed
            )
        except UniqueViolation as error:
            if not _is_nickname_taken(error):
                raise
            taken = True
        # Raised outside of the except block: no database detail is chained.
        if taken:
            raise AliasNicknameTakenError(NICKNAME_TAKEN_ERROR)

    def select(
        self,
        cursor: object,
        *,
        organization_id: int,
        client_id: int,
        for_update: bool = False,
    ) -> dict | None:
        row = select_alias_client(cursor, organization_id, client_id, for_update)
        if row is None:
            return None
        return _to_service_row(row)

    def select_active(
        self, cursor: object, *, organization_id: int, after_id: int, limit: int
    ) -> list[dict]:
        rows = []
        for row in select_alias_clients(cursor, organization_id, after_id, limit):
            rows.append(_to_service_row(row))
        return rows

    def update(
        self,
        cursor: object,
        *,
        organization_id: int,
        actor_id: int,
        client_id: int,
        revision: int,
        protected: ProtectedNickname,
    ) -> bool:
        sealed = _sealed_values(protected)
        taken = False
        updated = False
        try:
            updated = update_alias_nickname(
                cursor, organization_id, actor_id, client_id, revision, sealed
            )
        except UniqueViolation as error:
            if not _is_nickname_taken(error):
                raise
            taken = True
        if taken:
            raise AliasNicknameTakenError(NICKNAME_TAKEN_ERROR)
        return updated

    def archive(
        self, cursor: object, *, organization_id: int, actor_id: int, client_id: int
    ) -> bool:
        return set_alias_client_archived(
            cursor, organization_id, actor_id, client_id, True
        )

    def restore(
        self, cursor: object, *, organization_id: int, actor_id: int, client_id: int
    ) -> bool:
        return set_alias_client_archived(
            cursor, organization_id, actor_id, client_id, False
        )
