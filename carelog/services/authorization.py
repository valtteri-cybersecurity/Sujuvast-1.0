"""Centralized organization authorization (SEC-V1-02, SEC-18 / SR-18).

Every protected business operation calls authorize_read() or
authorize_write() with the cursor of its OWN transaction, before it reads or
writes any business data. The answer is the actor of that transaction:
{"id", "role", "is_active", "organization_id", "membership_id"}. The role is
the role of the user IN THE ORGANIZATION (admin or worker), read from the
database, never a global role and never a value of the request. Every
business query of the operation must then be limited to
actor["organization_id"].

Input. A caller gives an OrganizationAccess: a trusted principal and the
organization that the request selects. The selected organization is only a
choice, never a proof: access is granted only after the database shows an
active membership of the user in that active organization. The principal is

- a SecurityContext (the security_context module of the security package),
  which only an accepted session validation can make, or
- a DevelopmentPrincipal, which can be made and used only while the process
  runs in development mode (the development API). It is refused in every
  other runtime mode.

Deny by default. Access is refused (OrganizationAccessDeniedError, or the
existing account errors) unless ALL of these hold in the transaction: the
account exists and is active, the organization is active, the membership
exists and is active, the role is allowed, and, for a session: the session row
exists, belongs to the user, is not revoked, has not expired (database clock,
and the policy end in the context, server clock), and its generation is the
generation of the context and the current generation of the account.

Transactional authorization (SEC-18). Checking the state before a write, or in
the same snapshot as the write, is not enough: a revocation can commit between
the check and the commit of the write (write skew). authorize_write() first
WRITES the fence row of the membership (organization_memberships.fence_version)
and only then reads the state, in a new statement. Every change of the
security state writes the same fence rows in its own transaction:

- session revocation (session_service.revoke_session) and "revoke all"
  (session_service.revoke_all_sessions),
- credential changes (they append a generation; the "credential" capability
  must call bump_user_authorization_fences in the same transaction),
- MFA security changes (mfa_enrollment: replacement and revocation),
- account deactivation and the user administration (services/users.py),
- membership and role changes, and organization activation
  (services/organizations.py).

Linearization point. A protected write takes effect at the moment its fence
write gets the row (PostgreSQL row lock, held until commit; Aurora DSQL: the
optimistic write conflict at commit). A security change that has committed
before that moment is visible to the state read that follows it, so the write
is refused. A security change that starts later waits for the fence row (or
fails with a conflict at commit), so it commits only after the write. After a
security change has committed, no write that was authorized on the older
state can commit. If authorization fails, the caller raises and its
transaction, including the fence write and every business change, is rolled
back.

Contention. Only operations of the same membership share a fence row: there is
no global lock and no lock across organizations. A change of the user's whole
security state writes the fences of the user's memberships; an organization
change writes the fences of its members.

Reads. authorize_read() checks the same state in the read transaction without
a fence write: a read that runs at the same time as a revocation is ordered
before it.

Retries. run_protected_transaction() retries a definite rollback (SQLSTATE
40001 or 40P01, also a serialization failure reported at commit) a bounded
number of times with backoff and jitter, and every attempt authorizes again
from the start. Any other failure of the commit is not retried (the write may
have been committed). The user administration and the operator functions use
it; the business services run one transaction, where a PostgreSQL fence waits
instead of failing, and a rare deadlock fails closed (the request is refused
and nothing is saved).

Trust boundary. These checks run in the application. The database account of
the application can read and write the rows of every organization with direct
SQL: the composite foreign keys of migration 22 keep references inside one
organization, but they do not stop that account. Organization isolation
against direct SQL with the shared application account is NOT provided.

The module keeps no state between calls: no cache, lock or connection.
"""

import random
import time
from datetime import datetime
from datetime import timezone
from typing import NoReturn

import psycopg

from carelog.config.errors import ConfigurationError
from carelog.config.runtime_mode import MODE_DEVELOPMENT
from carelog.config.runtime_mode import get_runtime_mode
from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.database.repositories.lock_membership_fence import lock_membership_fence
from carelog.database.repositories.select_authorization_state import (
    select_authorization_state,
)
from carelog.security.security_context import SecurityContext
from carelog.services.exceptions import InactiveUserError
from carelog.services.exceptions import InvalidUserRoleError
from carelog.services.exceptions import OrganizationAccessDeniedError
from carelog.services.exceptions import UserNotFoundError

ROLE_ADMIN = "admin"
ROLE_WORKER = "worker"
ALLOWED_ROLES = (ROLE_ADMIN, ROLE_WORKER)

ACCESS_DENIED = "Organization access denied"
ACCESS_ERROR = "invalid organization access"
PRINCIPAL_ERROR = "a development principal needs development mode"
CHANGE_ERROR = "an access value cannot be changed or copied"
COMMIT_UNKNOWN = "The outcome of the operation is unknown"

# SQLSTATEs of a definite rollback that may be retried
RETRYABLE_SQLSTATES = ("40001", "40P01")
DEFAULT_ATTEMPTS = 3
BASE_DELAY_SECONDS = 0.02
MAX_DELAY_SECONDS = 0.5


class CommitUnknownError(Exception):
    """The commit failed: the operation may or may not have been saved."""


class DevelopmentPrincipal:
    """The user of the development API. Refused outside development mode."""

    __slots__ = ("_user_id",)

    def __init__(self, user_id: int) -> None:
        if not _is_development_mode():
            raise PermissionError(PRINCIPAL_ERROR)
        if not _is_positive_int(user_id):
            raise ValueError(ACCESS_ERROR)
        object.__setattr__(self, "_user_id", user_id)

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(CHANGE_ERROR)

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(CHANGE_ERROR)

    def __reduce__(self) -> NoReturn:
        raise TypeError(CHANGE_ERROR)

    def __repr__(self) -> str:
        return "DevelopmentPrincipal(<hidden>)"

    @property
    def user_id(self) -> int:
        return self._user_id


class OrganizationAccess:
    """A trusted principal and the organization that a request selects."""

    __slots__ = ("_principal", "_organization_id")

    def __init__(self, principal: object, organization_id: int) -> None:
        valid = True
        if type(principal) is not SecurityContext:
            if type(principal) is not DevelopmentPrincipal:
                valid = False
        if not _is_positive_int(organization_id):
            valid = False
        if not valid:
            raise ValueError(ACCESS_ERROR)
        object.__setattr__(self, "_principal", principal)
        object.__setattr__(self, "_organization_id", organization_id)

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(CHANGE_ERROR)

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(CHANGE_ERROR)

    def __reduce__(self) -> NoReturn:
        raise TypeError(CHANGE_ERROR)

    def __repr__(self) -> str:
        return "OrganizationAccess(<hidden>)"

    @property
    def principal(self) -> object:
        return self._principal

    @property
    def organization_id(self) -> int:
        return self._organization_id

    @property
    def user_id(self) -> int:
        return self._principal.user_id


def validate_access(access: object) -> None:
    """Refuse anything but an OrganizationAccess before any database work."""
    if type(access) is not OrganizationAccess:
        raise ValueError(ACCESS_ERROR)


def authorize_read(cursor: object, access: object) -> dict:
    """Authorize a protected read in the caller's transaction."""
    return _authorize(cursor, access, False)


def authorize_write(cursor: object, access: object) -> dict:
    """Authorize a protected write in the caller's transaction.

    Call it before any business write of the transaction. See the module
    text for the fence and the linearization point.
    """
    return _authorize(cursor, access, True)


def run_protected_transaction(
    connect: object,
    work: object,
    attempts: int = DEFAULT_ATTEMPTS,
    sleep: object = time.sleep,
    random_fraction: object = random.random,
) -> object:
    """Run work(cursor) in a new transaction, with bounded retries.

    work must authorize with authorize_write() or authorize_read() at its
    start, so every attempt checks the whole security state again. Only a
    definite rollback (40001, 40P01) is retried, with exponential backoff
    and jitter: an error of a statement, or a serialization failure that the
    server reports at commit (the normal Aurora DSQL conflict). Any other
    failure of the commit raises CommitUnknownError and is never retried,
    because the transaction may have been saved. Every other error is raised
    unchanged after the rollback.
    """
    attempt = 0
    while True:
        attempt = attempt + 1
        connection = connect()
        retry = False
        try:
            cursor = connection.cursor()
            try:
                result = work(cursor)
            except Exception as error:
                connection.rollback()
                if _is_retryable(error) and attempt < attempts:
                    retry = True
                else:
                    raise
            if not retry:
                commit_error = None
                try:
                    connection.commit()
                except psycopg.Error as error:
                    commit_error = error
                if commit_error is None:
                    return result
                if not _is_retryable(commit_error):
                    raise CommitUnknownError(COMMIT_UNKNOWN)
                if attempt >= attempts:
                    raise commit_error
                retry = True
        finally:
            connection.close()

        delay = BASE_DELAY_SECONDS * (2 ** (attempt - 1))
        if delay > MAX_DELAY_SECONDS:
            delay = MAX_DELAY_SECONDS
        sleep(delay * (0.5 + random_fraction() / 2))


def _is_retryable(error: Exception) -> bool:
    # A database error, or the error of an authentication repository that
    # keeps only the SQLSTATE (AuthStatementError).
    sqlstate = None
    if isinstance(error, psycopg.Error):
        sqlstate = error.sqlstate
    elif isinstance(error, AuthStatementError):
        sqlstate = error.sqlstate
    return sqlstate in RETRYABLE_SQLSTATES


def _authorize(cursor: object, access: object, fence: bool) -> dict:
    validate_access(access)
    principal = access.principal
    organization_id = access.organization_id
    user_id = principal.user_id

    session_id = None
    if type(principal) is SecurityContext:
        session_id = principal.session_id
    elif not _is_development_mode():
        raise OrganizationAccessDeniedError(ACCESS_DENIED)

    if fence:
        # The linearization point: the fence is written BEFORE the state is
        # read, and the state is read in a new statement.
        if not lock_membership_fence(cursor, organization_id, user_id):
            _raise_for_missing_membership(cursor, organization_id, user_id)

    state = select_authorization_state(cursor, organization_id, user_id, session_id)
    if state is None:
        raise UserNotFoundError("User not found")
    if state["user_is_active"] is not True:
        raise InactiveUserError("User is not active")
    if state["membership_id"] is None:
        raise OrganizationAccessDeniedError(ACCESS_DENIED)
    if state["membership_is_active"] is not True:
        raise OrganizationAccessDeniedError(ACCESS_DENIED)
    if state["organization_is_active"] is not True:
        raise OrganizationAccessDeniedError(ACCESS_DENIED)
    if state["role"] not in ALLOWED_ROLES:
        raise InvalidUserRoleError("User role is not allowed")

    if type(principal) is SecurityContext:
        if not _session_is_current(principal, state):
            raise OrganizationAccessDeniedError(ACCESS_DENIED)

    return {
        "id": user_id,
        "role": state["role"],
        "is_active": True,
        "organization_id": organization_id,
        "membership_id": state["membership_id"],
    }


def _raise_for_missing_membership(
    cursor: object, organization_id: int, user_id: int
) -> NoReturn:
    # The same answers as the state check below, so a missing membership
    # cannot be told apart from an inactive one.
    state = select_authorization_state(cursor, organization_id, user_id, None)
    if state is None:
        raise UserNotFoundError("User not found")
    if state["user_is_active"] is not True:
        raise InactiveUserError("User is not active")
    raise OrganizationAccessDeniedError(ACCESS_DENIED)


def _session_is_current(context: SecurityContext, state: dict) -> bool:
    if state["session_id"] != context.session_id:
        return False
    if state["session_revoked"] is not False:
        return False
    if state["session_not_expired"] is not True:
        return False
    if state["session_generation"] != context.auth_generation:
        return False
    if state["current_generation"] != context.auth_generation:
        return False
    if context.expires_at <= _now():
        return False
    return True


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _is_development_mode() -> bool:
    mode = None
    try:
        mode = get_runtime_mode()
    except ConfigurationError:
        mode = None
    return mode == MODE_DEVELOPMENT


def _is_positive_int(value: object) -> bool:
    if type(value) is not int:
        return False
    return value >= 1
