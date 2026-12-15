"""The service of alias (Kutsumanimi) clients, the profile of Sujuvast 1.0.

Each operation authorizes the actor, resolves the alias profile for the
organization and validates the fields in one transaction, and gives the store
only a protected nickname (carelog/services/alias_protection.py).

The default runtime keeps Alias unavailable. Trusted startup code may install
a resolver, grant loader, key provider and key loader for the real protector
and PostgreSQL store. This installation does not bypass the organization
sealing gate or the database grant and schema checks.

Roles follow the business client service: an admin adds, changes, archives
and restores, and every active member reads.

Uniqueness: two clients of one organization never have the same nickname
(rule alias-unique-v1 of uniqueness_key). The database decides it with the
UNIQUE constraint of the lookup digest, also for concurrent requests and
retried transactions; an archived client keeps its nickname reserved, so
restoring it can never collide. A refusal is AliasNicknameTakenError.
"""

from collections.abc import Callable
from dataclasses import dataclass

from carelog.database.postgres_connection import get_postgres_connection
from carelog.database.database_settings import ENGINE_DSQL
from carelog.database.postgres_connection import get_database_engine
from carelog.security.alias_nickname_protection import EnvelopeNicknameProtector
from carelog.profiles.alias.alias_rules import uniqueness_key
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
from carelog.services.alias_store import PostgresAliasClientStore
from carelog.services.alias_store import select_alias_lookup_key
from carelog.services.authorization import authorize_read
from carelog.services.authorization import authorize_write
from carelog.services.authorization import run_protected_transaction
from carelog.services.authorization import validate_access
from carelog.services.exceptions import AdminRequiredError
from carelog.services.exceptions import AliasStorageUnavailableError
from carelog.services.exceptions import CustomerProfileRefusedError
from carelog.services.exceptions import InputValidationError
from carelog.services.exceptions import TransactionRolledBackError
from carelog.services.profile_gate import load_organization_profile_policy
from carelog.services.profile_gate import load_database_organization_profile_policy
from carelog.services.profile_gate import resolve_profile
from carelog.services.profile_runtime import build_profile_resolver
from carelog.services.profile_runtime import build_available_alias_profile_resolver
from carelog.services.user_validation import is_admin

# The revision of a new nickname. Every change adds one.
FIRST_REVISION = 1

# A list is bounded, so a list costs at most this many nickname decryptions
# (agent A: at most 50).
DEFAULT_LIST_LIMIT = 50
MAX_LIST_LIMIT = 50
MAX_CLIENT_ID = 2147483647
REVISION_CONFLICT_ERROR = "Transaction rolled back"


def _postgres_engine() -> str:
    return get_database_engine()


@dataclass(frozen=True, kw_only=True)
class AliasComponents:
    """What the service is built from. Trusted server code creates it."""

    resolver: ProfileResolver
    organization_policy: Callable[[int], OrganizationProfilePolicy]
    protector: NicknameProtector
    store: AliasClientStore
    database_engine: Callable[[], str] = get_database_engine


@dataclass(frozen=True, kw_only=True)
class AliasRuntimeConfiguration:
    """Trusted startup dependencies; never populated from a request."""

    resolver: ProfileResolver
    organization_policy: Callable[[int], OrganizationProfilePolicy]
    key_provider: object
    scope_id: bytes
    load_stored_key: Callable[[int], object]


def load_database_alias_lookup_key(organization_id: int) -> dict | None:
    """Fetch only wrapped key material; the protector validates and unwraps."""
    if type(organization_id) is not int or organization_id < 1:
        raise ValueError("Invalid organization ID")
    connection = get_postgres_connection()
    try:
        with connection.cursor() as cursor:
            return select_alias_lookup_key(cursor, organization_id)
    finally:
        connection.close()


def build_database_alias_runtime_configuration(
    key_provider: object, scope_id: bytes
) -> AliasRuntimeConfiguration:
    """Build trusted database dependencies for a server startup installer."""
    return AliasRuntimeConfiguration(
        resolver=build_available_alias_profile_resolver(),
        organization_policy=load_database_organization_profile_policy,
        key_provider=key_provider,
        scope_id=scope_id,
        load_stored_key=load_database_alias_lookup_key,
    )


def build_alias_components(
    configuration: AliasRuntimeConfiguration | None = None,
) -> AliasComponents:
    """Build real components only from a complete trusted configuration."""
    if configuration is not None:
        if type(configuration) is not AliasRuntimeConfiguration:
            raise TypeError("Invalid alias runtime configuration")
        if type(configuration.resolver) is not ProfileResolver:
            raise TypeError("Invalid alias runtime configuration")
        if not callable(configuration.organization_policy):
            raise TypeError("Invalid alias runtime configuration")
        return AliasComponents(
            resolver=configuration.resolver,
            organization_policy=configuration.organization_policy,
            protector=EnvelopeNicknameProtector(
                configuration.key_provider,
                configuration.scope_id,
                configuration.load_stored_key,
            ),
            store=PostgresAliasClientStore(),
            database_engine=get_database_engine,
        )
    return AliasComponents(
        resolver=build_profile_resolver(),
        organization_policy=load_organization_profile_policy,
        protector=UnavailableNicknameProtector(),
        store=UnavailableAliasClientStore(),
        database_engine=_postgres_engine,
    )


def _check_client_id(client_id: object) -> None:
    if type(client_id) is not int:
        raise ValueError("Client ID must be an integer")

    if client_id <= 0:
        raise ValueError("Client ID must be positive")


def _requires_guard(components: AliasComponents) -> bool:
    database_policy = components.organization_policy is load_database_organization_profile_policy
    if isinstance(components.store, PostgresAliasClientStore) and not database_policy:
        raise AliasStorageUnavailableError(STORAGE_UNAVAILABLE_ERROR)
    return database_policy


def _resolve(
    cursor,
    components: AliasComponents,
    organization_id: int,
    operation: CustomerOperation,
) -> ProfileDefinition:
    if _requires_guard(components):
        if type(components.store) is not PostgresAliasClientStore:
            raise AliasStorageUnavailableError(STORAGE_UNAVAILABLE_ERROR)
        # Serialize the write decision against an operator revocation. The
        # operator increments this guard before inserting the revocation.
        if not components.store.lock_profile_guard(cursor, organization_id):
            raise CustomerProfileRefusedError("Customer profile is not available")
        policy = components.store.load_profile_policy(cursor, organization_id)
    else:
        policy = components.organization_policy(organization_id)
    return resolve_profile(
        components.resolver,
        policy,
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
    # The only normalization of uniqueness; computed once, never stored.
    key_text = uniqueness_key(nickname)
    try:
        protected = components.protector.protect(
            organization_id=organization_id,
            client_id=client_id,
            revision=revision,
            nickname=nickname,
            key_text=key_text,
        )
    except Exception:
        # Every failure of the protector refuses the operation. The error is
        # not chained: it may hold key or nickname data.
        raise AliasStorageUnavailableError(STORAGE_UNAVAILABLE_ERROR) from None

    # Anything else than the protected form never reaches the store.
    if not is_safe_to_store(protected, nickname, key_text):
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


def _read_alias(components, work):
    # A database policy takes an OCC fence. Do not release even a read
    # result to the key service until the server adjudicates the commit.
    if _requires_guard(components):
        return run_protected_transaction(get_postgres_connection, work)

    connection = get_postgres_connection()
    try:
        cursor = connection.cursor()
        try:
            return work(cursor)
        finally:
            cursor.close()
    finally:
        connection.close()


def _prepare(
    access,
    components: AliasComponents,
    operation: CustomerOperation,
    fields: dict,
    client_id: int | None,
) -> dict:
    """The short read transaction before a nickname is protected.

    Authorizes the actor (an admin), resolves the profile, validates the
    fields and reads what the AAD needs: a new client id, or the current
    revision of the client. The connection is closed
    before any key service is called, so a slow key service never holds a
    connection, a transaction or a row lock. The write transaction checks
    everything again.
    """
    def work(cursor):
        actor = authorize_read(cursor, access)

        if not is_admin(actor):
            raise AdminRequiredError("Only an admin can change clients")

        organization_id = actor["organization_id"]
        definition = _resolve(cursor, components, organization_id, operation)
        accepted = _validate(definition, operation, fields)

        if client_id is None:
            reserved_id = components.store.reserve_client_id(cursor)
            revision = FIRST_REVISION
        else:
            reserved_id = client_id
            row = components.store.select(
                cursor, organization_id=organization_id, client_id=client_id
            )
            if row is None:
                return {"found": False}
            # An archived client cannot be renamed, as in update_client: it
            # is not found, and no key service is called for it.
            if row["archived_at"] is not None:
                return {"found": False}
            revision = row["revision"] + 1

        return {
            "found": True,
            "organization_id": organization_id,
            "client_id": reserved_id,
            "revision": revision,
            "nickname": accepted["nickname"],
        }

    return _read_alias(components, work)


def _check_same_organization(actor: dict, prepared: dict) -> None:
    # The write transaction authorizes again; the organization of the access
    # value is the same, so a difference means the state changed meanwhile.
    if actor["organization_id"] != prepared["organization_id"]:
        raise TransactionRolledBackError(REVISION_CONFLICT_ERROR)


def add_alias_client(
    access, fields: dict, components: AliasComponents | None = None
) -> int:

    validate_access(access)

    # Keep DSQL disabled before ID reservation, protection or any DB work.
    if components is None:
        engine = _postgres_engine()
    else:
        engine = components.database_engine()
    if engine == ENGINE_DSQL:
        raise AliasStorageUnavailableError(STORAGE_UNAVAILABLE_ERROR)

    if components is None:
        components = build_alias_components()

    if type(components.store) is UnavailableAliasClientStore:
        raise AliasStorageUnavailableError(STORAGE_UNAVAILABLE_ERROR)

    prepared = _prepare(access, components, CustomerOperation.CREATE, fields, None)

    # The key service is called here, with no connection open. A retry of
    # the write below stores this finished envelope again unchanged, which
    # the envelope contract allows.
    protected = _protect(
        components,
        prepared["organization_id"],
        prepared["client_id"],
        prepared["revision"],
        prepared["nickname"],
    )

    # One unit of work (N1): the authorization, the profile and the
    # uniqueness (the UNIQUE constraint) are decided again in it.
    def work(cursor):
        actor = authorize_write(cursor, access)

        if not is_admin(actor):
            raise AdminRequiredError("Only an admin can add clients")

        _check_same_organization(actor, prepared)
        _resolve(cursor, components, actor["organization_id"], CustomerOperation.CREATE)

        components.store.insert(
            cursor,
            organization_id=actor["organization_id"],
            actor_id=actor["id"],
            client_id=prepared["client_id"],
            revision=prepared["revision"],
            protected=protected,
        )
        return prepared["client_id"]

    return run_protected_transaction(get_postgres_connection, work)


def get_alias_client(
    access, client_id: int, components: AliasComponents | None = None
) -> dict | None:

    validate_access(access)
    _check_client_id(client_id)

    if components is None:
        components = build_alias_components()

    def work(cursor):
        actor = authorize_read(cursor, access)
        organization_id = actor["organization_id"]
        definition = _resolve(cursor, components, organization_id, CustomerOperation.READ)

        row = components.store.select(
            cursor, organization_id=organization_id, client_id=client_id
        )
        return definition, organization_id, row

    definition, organization_id, row = _read_alias(components, work)

    if row is None:
        return None

    # Opened after the connection is closed, as the MFA seed is: a slow key
    # service never holds a database connection or a transaction.
    return _to_alias_client(components, definition, organization_id, row)


def _check_page(after_id: object, limit: object) -> None:
    if type(after_id) is not int or type(limit) is not int:
        raise InputValidationError("Invalid page")
    if after_id < 0 or after_id > MAX_CLIENT_ID:
        raise InputValidationError("Invalid page")
    if limit < 1 or limit > MAX_LIST_LIMIT:
        raise InputValidationError("Invalid page")


def get_alias_clients(
    access,
    components: AliasComponents | None = None,
    after_id: int = 0,
    limit: int = DEFAULT_LIST_LIMIT,
) -> list[dict]:

    validate_access(access)
    _check_page(after_id, limit)

    if components is None:
        components = build_alias_components()

    def work(cursor):
        actor = authorize_read(cursor, access)
        organization_id = actor["organization_id"]
        definition = _resolve(cursor, components, organization_id, CustomerOperation.READ)

        rows = components.store.select_active(
            cursor, organization_id=organization_id, after_id=after_id, limit=limit
        )
        if len(rows) > limit:
            raise AliasStorageUnavailableError(STORAGE_UNAVAILABLE_ERROR)
        return definition, organization_id, rows

    definition, organization_id, rows = _read_alias(components, work)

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

    prepared = _prepare(access, components, CustomerOperation.UPDATE, fields, client_id)
    if not prepared["found"]:
        return False

    # Protected for the next revision, with no connection open.
    protected = _protect(
        components,
        prepared["organization_id"],
        client_id,
        prepared["revision"],
        prepared["nickname"],
    )

    def work(cursor):
        actor = authorize_write(cursor, access)

        if not is_admin(actor):
            raise AdminRequiredError("Only an admin can update clients")

        _check_same_organization(actor, prepared)
        _resolve(cursor, components, actor["organization_id"], CustomerOperation.UPDATE)

        # The row is locked, so two changes cannot take the same revision.
        row = components.store.select(
            cursor,
            organization_id=actor["organization_id"],
            client_id=client_id,
            for_update=True,
        )
        if row is None:
            return False
        # Archived between the read and this write: not found either.
        if row["archived_at"] is not None:
            return False

        # Another change came between the read and this write: the envelope
        # binds the old next revision, so nothing is saved and the client
        # may repeat the request.
        if row["revision"] + 1 != prepared["revision"]:
            raise TransactionRolledBackError(REVISION_CONFLICT_ERROR)

        updated = components.store.update(
            cursor,
            organization_id=actor["organization_id"],
            actor_id=actor["id"],
            client_id=client_id,
            revision=prepared["revision"],
            protected=protected,
        )
        if not updated:
            raise TransactionRolledBackError(REVISION_CONFLICT_ERROR)
        return True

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
        _resolve(cursor, components, organization_id, CustomerOperation.ARCHIVE)

        return components.store.archive(
            cursor,
            organization_id=organization_id,
            actor_id=actor["id"],
            client_id=client_id,
        )

    return run_protected_transaction(get_postgres_connection, work)


def restore_alias_client(
    access, client_id: int, components: AliasComponents | None = None
) -> bool:

    validate_access(access)
    _check_client_id(client_id)

    if components is None:
        components = build_alias_components()

    def work(cursor):
        actor = authorize_write(cursor, access)

        if not is_admin(actor):
            raise AdminRequiredError("Only an admin can restore clients")

        organization_id = actor["organization_id"]
        # Restoring changes the same state as archiving.
        _resolve(cursor, components, organization_id, CustomerOperation.ARCHIVE)

        return components.store.restore(
            cursor,
            organization_id=organization_id,
            actor_id=actor["id"],
            client_id=client_id,
        )

    return run_protected_transaction(get_postgres_connection, work)
