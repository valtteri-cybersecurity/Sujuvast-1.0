"""The service of alias (Kutsumanimi) clients, the profile of Sujuvast 1.0.

Each operation authorizes the actor, resolves the alias profile for the
organization and validates the fields in one transaction, and gives the store
only a protected nickname (carelog/services/alias_protection.py).

The alias profile is NOT_IMPLEMENTED in the runtime registry and no
organization is granted it, so today every operation is refused. The
components are a parameter so that the logic is complete and tested before the
encryption and the migration exist.

Roles follow the business client service: an admin adds, changes and archives,
and every active member reads.
"""

from collections.abc import Callable
from dataclasses import dataclass

from carelog.database.postgres_connection import get_postgres_connection
from carelog.profiles.definitions import ProfileDefinition
from carelog.profiles.errors import ProfileFieldError
from carelog.profiles.policies import OrganizationProfilePolicy
from carelog.profiles.profile_types import CustomerOperation
from carelog.profiles.profile_types import ProfileType
from carelog.profiles.resolver import ProfileResolver
from carelog.services.alias_protection import STORAGE_UNAVAILABLE_ERROR
from carelog.services.alias_protection import AliasClientStore
from carelog.services.alias_protection import NicknameProtector
from carelog.services.alias_protection import ProtectedNickname
from carelog.services.alias_protection import UnavailableAliasClientStore
from carelog.services.alias_protection import UnavailableNicknameProtector
from carelog.services.alias_protection import is_safe_to_store
from carelog.services.authorization import authorize_read
from carelog.services.authorization import authorize_write
from carelog.services.authorization import run_protected_transaction
from carelog.services.authorization import validate_access
from carelog.services.exceptions import AdminRequiredError
from carelog.services.exceptions import AliasStorageUnavailableError
from carelog.services.exceptions import InputValidationError
from carelog.services.profile_gate import load_organization_profile_policy
from carelog.services.profile_gate import resolve_profile
from carelog.services.profile_runtime import build_profile_resolver
from carelog.services.user_validation import is_admin

# The revision of a new nickname. Every change adds one.
FIRST_REVISION = 1


@dataclass(frozen=True, kw_only=True)
class AliasComponents:
    """What the service is built from. Trusted server code creates it."""

    resolver: ProfileResolver
    organization_policy: Callable[[int], OrganizationProfilePolicy]
    protector: NicknameProtector
    store: AliasClientStore


def build_alias_components() -> AliasComponents:
    """Return the components of this build: nothing can be saved or read."""
    return AliasComponents(
        resolver=build_profile_resolver(),
        organization_policy=load_organization_profile_policy,
        protector=UnavailableNicknameProtector(),
        store=UnavailableAliasClientStore(),
    )


def _check_client_id(client_id: object) -> None:
    if type(client_id) is not int:
        raise ValueError("Client ID must be an integer")

    if client_id <= 0:
        raise ValueError("Client ID must be positive")


def _resolve(
    components: AliasComponents,
    organization_id: int,
    operation: CustomerOperation,
) -> ProfileDefinition:
    return resolve_profile(
        components.resolver,
        components.organization_policy(organization_id),
        ProfileType.ALIAS,
        organization_id,
        operation,
    )


def _validate(
    definition: ProfileDefinition,
    operation: CustomerOperation,
    fields: dict,
) -> dict:
    try:
        return dict(definition.validation_rules.validate(operation, fields))
    except ProfileFieldError as error:
        # The messages of the rules are fixed and hold no input value.
        raise InputValidationError(str(error)) from None


def _protect(
    components: AliasComponents,
    organization_id: int,
    client_id: int,
    revision: int,
    nickname: str,
) -> ProtectedNickname:
    try:
        protected = components.protector.protect(
            organization_id=organization_id,
            client_id=client_id,
            revision=revision,
            nickname=nickname,
        )
    except Exception:
        # Every failure of the protector refuses the operation. The error is
        # not chained: it may hold key or nickname data.
        raise AliasStorageUnavailableError(STORAGE_UNAVAILABLE_ERROR) from None

    # Anything else than the protected form never reaches the store.
    if not is_safe_to_store(protected, nickname):
        raise AliasStorageUnavailableError(STORAGE_UNAVAILABLE_ERROR)

    return protected


def _to_alias_client(
    components: AliasComponents,
    definition: ProfileDefinition,
    organization_id: int,
    row: dict,
) -> dict:
    protected = row.get("protected_nickname")
    if type(protected) is not ProtectedNickname:
        raise AliasStorageUnavailableError(STORAGE_UNAVAILABLE_ERROR)

    try:
        nickname = components.protector.reveal(
            organization_id=organization_id,
            client_id=row["id"],
            revision=row["revision"],
            protected=protected,
        )
        fields = dict(row)
        fields["nickname"] = nickname
        display_name = definition.adapter.resolve_display_name(fields)
    except Exception:
        # A damaged row, a row with person data or a missing key. One fixed
        # answer, and the first error is not chained to it.
        raise AliasStorageUnavailableError(STORAGE_UNAVAILABLE_ERROR) from None

    return {
        "id": row["id"],
        "nickname": display_name,
        "archived": row["archived_at"] is not None,
    }


def add_alias_client(
    access, fields: dict, components: AliasComponents | None = None
) -> int:

    validate_access(access)

    if components is None:
        components = build_alias_components()

    # One unit of work (N1). A retry protects the nickname again, with a new
    # data key, as the envelope contract requires.
    def work(cursor):
        actor = authorize_write(cursor, access)

        if not is_admin(actor):
            raise AdminRequiredError("Only an admin can add clients")

        organization_id = actor["organization_id"]
        definition = _resolve(components, organization_id, CustomerOperation.CREATE)
        accepted = _validate(definition, CustomerOperation.CREATE, fields)

        client_id = components.store.reserve_client_id(cursor)
        protected = _protect(
            components,
            organization_id,
            client_id,
            FIRST_REVISION,
            accepted["nickname"],
        )
        components.store.insert(
            cursor,
            organization_id=organization_id,
            actor_id=actor["id"],
            client_id=client_id,
            revision=FIRST_REVISION,
            protected=protected,
        )
        return client_id

    return run_protected_transaction(get_postgres_connection, work)


def get_alias_client(
    access, client_id: int, components: AliasComponents | None = None
) -> dict | None:

    validate_access(access)
    _check_client_id(client_id)

    if components is None:
        components = build_alias_components()

    connection = None
    cursor = None

    try:
        connection = get_postgres_connection()
        cursor = connection.cursor()

        actor = authorize_read(cursor, access)
        organization_id = actor["organization_id"]
        definition = _resolve(components, organization_id, CustomerOperation.READ)

        row = components.store.select(
            cursor, organization_id=organization_id, client_id=client_id
        )

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()

    if row is None:
        return None

    # Opened after the connection is closed, as the MFA seed is: a slow key
    # service never holds a database connection or a transaction.
    return _to_alias_client(components, definition, organization_id, row)


def get_alias_clients(
    access, components: AliasComponents | None = None
) -> list[dict]:

    validate_access(access)

    if components is None:
        components = build_alias_components()

    connection = None
    cursor = None

    try:
        connection = get_postgres_connection()
        cursor = connection.cursor()

        actor = authorize_read(cursor, access)
        organization_id = actor["organization_id"]
        definition = _resolve(components, organization_id, CustomerOperation.READ)

        rows = components.store.select_active(cursor, organization_id=organization_id)

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()

    clients = []
    for row in rows:
        clients.append(
            _to_alias_client(components, definition, organization_id, row)
        )

    return clients


def update_alias_client(
    access, client_id: int, fields: dict, components: AliasComponents | None = None
) -> bool:

    validate_access(access)
    _check_client_id(client_id)

    if components is None:
        components = build_alias_components()

    def work(cursor):
        actor = authorize_write(cursor, access)

        if not is_admin(actor):
            raise AdminRequiredError("Only an admin can update clients")

        organization_id = actor["organization_id"]
        definition = _resolve(components, organization_id, CustomerOperation.UPDATE)
        accepted = _validate(definition, CustomerOperation.UPDATE, fields)
        # The row is locked, so two changes cannot take the same revision.
        row = components.store.select(
            cursor,
            organization_id=organization_id,
            client_id=client_id,
            for_update=True,
        )
        if row is None:
            return False

        revision = row["revision"] + 1
        protected = _protect(
            components,
            organization_id,
            client_id,
            revision,
            accepted["nickname"],
        )

        return components.store.update(
            cursor,
            organization_id=organization_id,
            actor_id=actor["id"],
            client_id=client_id,
            revision=revision,
            protected=protected,
        )

    return run_protected_transaction(get_postgres_connection, work)


def archive_alias_client(
    access, client_id: int, components: AliasComponents | None = None
) -> bool:

    validate_access(access)
    _check_client_id(client_id)

    if components is None:
        components = build_alias_components()

    def work(cursor):
        actor = authorize_write(cursor, access)

        if not is_admin(actor):
            raise AdminRequiredError("Only an admin can archive clients")

        organization_id = actor["organization_id"]
        _resolve(components, organization_id, CustomerOperation.ARCHIVE)

        return components.store.archive(
            cursor,
            organization_id=organization_id,
            actor_id=actor["id"],
            client_id=client_id,
        )

    return run_protected_transaction(get_postgres_connection, work)
