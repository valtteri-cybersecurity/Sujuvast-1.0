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
from carelog.config.errors import DatabaseConnectionError
from carelog.config.operation_budget import BUSINESS_STATEMENT_TIMEOUT_MS
from carelog.config.operation_budget import DEFAULT_OPERATION_BUDGET_SECONDS
from carelog.config.operation_budget import MINIMUM_ATTEMPT_MS
from carelog.config.operation_budget import OperationBudget
from carelog.config.operation_budget import OperationBudgetExceededError
from carelog.config.operation_budget import get_current_budget
from carelog.config.operation_budget import install_budget
from carelog.config.operation_budget import remove_budget
from carelog.config.runtime_mode import MODE_DEVELOPMENT
from carelog.config.runtime_mode import get_runtime_mode
from carelog.database.database_settings import ENGINE_POSTGRES
from carelog.database.database_settings import ENGINE_DSQL
from carelog.database.postgres_connection import get_database_engine
from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.database.repositories.lock_membership_fence import lock_membership_fence
from carelog.database.repositories.select_authorization_state import (
    select_authorization_state,
)
from carelog.database.repositories.set_business_statement_timeout import (
    set_business_statement_timeout,
)
from carelog.security.security_context import SecurityContext
from carelog.services.exceptions import InactiveUserError
from carelog.services.exceptions import InvalidUserRoleError
from carelog.services.exceptions import OrganizationAccessDeniedError
from carelog.services.exceptions import TransactionRolledBackError
from carelog.services.exceptions import UserNotFoundError

ROLE_ADMIN = "admin"
ROLE_WORKER = "worker"
ALLOWED_ROLES = (ROLE_ADMIN, ROLE_WORKER)

ACCESS_DENIED = "Organization access denied"
ACCESS_ERROR = "invalid organization access"
PRINCIPAL_ERROR = "a development principal needs development mode"
CHANGE_ERROR = "an access value cannot be changed or copied"
COMMIT_UNKNOWN = "The outcome of the operation is unknown"
TRANSACTION_ROLLED_BACK = "The operation was rolled back"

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


def require_security_context(context: object) -> SecurityContext:
    """Return the context if it is a real SecurityContext, else raise ValueError.

    For the platform operations that have no organization (organization
    provisioning, the list of the own memberships): the user and the session
    come from the context of an accepted session validation, never from a
    request. A DevelopmentPrincipal is NOT accepted: these operations exist
    only for an authenticated session. The context is a trusted principal, not
    an authorization: the service still checks the state in its transaction.
    """
    if type(context) is not SecurityContext:
        raise ValueError(ACCESS_ERROR)
    return context


def context_has_expired(context: SecurityContext) -> bool:
    """Tell whether the policy end of a security context has passed.

    The server clock is used, as in the session check of authorize_read. The
    database checks the session expiry too; this is the end of the policy that
    only the context knows.
    """
    return context.expires_at <= _now()


def authorize_read(cursor: object, access: object) -> dict:
    """Authorize a protected read in the caller's transaction."""
    return _authorize(cursor, access, False)


def authorize_write(cursor: object, access: object) -> dict:
    """Authorize a protected write in the caller's transaction.

    Call it before any business write of the transaction. See the module
    text for the fence and the linearization point.
    """
    return _authorize(cursor, access, True)


# The fixed text of a protected write that the database engine does not allow.
ENGINE_UNAVAILABLE_ERROR = "Database is unavailable"


def _is_postgres_engine() -> bool:
    # C6 (adapter security contract v1.1): the engine of the checked settings,
    # read before any connection. Aurora DSQL has no approved compensation
    # for C-09, C-12 and C-13 yet, and a setting that cannot be read is never
    # taken as PostgreSQL: a missing settings file (OSError) or an invalid or
    # missing setting (ValueError, also ConfigurationError) is refused.
    try:
        engine = get_database_engine()
    except (ValueError, OSError):
        return False
    return engine == ENGINE_POSTGRES


def run_protected_transaction(
    connect: object,
    work: object,
    attempts: int = DEFAULT_ATTEMPTS,
    sleep: object = time.sleep,
    random_fraction: object = random.random,
    *,
    authorize: object = None,
    dsql_safe: bool = False,
) -> object:
    """Run work(cursor) in a new transaction, with bounded retries.

    work must authorize with authorize_write() or authorize_read() at its
    start, so every attempt checks the whole security state again. Only a
    definite rollback (40001, 40P01) is retried, with exponential backoff
    and jitter: an error of a statement, or a serialization failure that the
    server reports at commit (the normal Aurora DSQL conflict). Any other
    failure of the commit raises CommitUnknownError and is never retried,
    because the transaction may have been saved.

    This runner commits once, so a failure before or in the commit that is a
    certain rollback raises TransactionRolledBackError (SEC-V1-04D-R4B, H3):
    a psycopg.OperationalError of work (also 40001, 40P01, 57014 and 55P03
    when no retry is left), an AuthStatementError of work with any SQLSTATE
    (a fence write of an authentication repository; retried like a driver
    error while 40001 or 40P01 and a retry is left), and a 40001 or 40P01 of
    the commit after the last attempt. It is raised outside the except block,
    so no driver detail is chained to it. Every other error of work
    (IntegrityError and the other psycopg errors, and every business
    exception) is raised unchanged after the rollback.

    Contract: work must never commit on its own, neither through
    cursor.connection nor on a second connection whose raw driver error could
    escape, because a driver error of work is reported as a certain rollback
    (TransactionRolledBackError).

    Time budget (SEC-V1-04D-R4B). Every attempt, also the first, starts only
    while MINIMUM_ATTEMPT_MS of the budget of the operation is left (a
    default budget is installed for the call when there is none), a retry
    never resets the budget, and the pause before a retry is skipped when it
    would leave less than that: OperationBudgetExceededError is raised
    without a new connection. The first statement of every attempt sets the
    business statement timeout. The COMMIT is sent only while time is left;
    otherwise the transaction is rolled back and OperationBudgetExceededError
    is raised (a certain rollback, never CommitUnknownError).

    A database engine other than PostgreSQL, or one that cannot be read,
    raises DatabaseConnectionError(ENGINE_UNAVAILABLE_ERROR) before any
    connection (C6).
    """
    try:
        engine = get_database_engine()
    except (ValueError, OSError):
        engine = None
    if engine == ENGINE_DSQL:
        from carelog.database.dsql_transaction import run_transaction

        if not dsql_safe or authorize is None:
            raise DatabaseConnectionError(ENGINE_UNAVAILABLE_ERROR)
        return run_transaction(connect, authorize, work)
    if engine != ENGINE_POSTGRES:
        raise DatabaseConnectionError(ENGINE_UNAVAILABLE_ERROR)
    if authorize is not None:
        original_work = work

        def postgres_work(cursor):
            context = authorize(cursor)
            return original_work(cursor, context)

        work = postgres_work

    budget_token = None
    if get_current_budget() is None:
        budget_token = install_budget(OperationBudget(DEFAULT_OPERATION_BUDGET_SECONDS))

    try:
        budget = get_current_budget()
        attempt = 0
        while True:
            attempt = attempt + 1
            if not budget.allows_new_attempt():
                raise OperationBudgetExceededError()
            connection = connect()
            retry = False
            try:
                cursor = connection.cursor()
                rolled_back = False
                try:
                    _limit_business_statements(cursor)
                    result = work(cursor)
                except Exception as error:
                    _rollback_quietly(connection)
                    if _is_retryable(error) and attempt < attempts:
                        retry = True
                    elif isinstance(error, psycopg.OperationalError):
                        # No COMMIT was sent: nothing of this transaction
                        # was saved.
                        rolled_back = True
                    elif isinstance(error, AuthStatementError):
                        # A failed statement of an authentication repository
                        # (any SQLSTATE) before the COMMIT: also nothing saved.
                        rolled_back = True
                    else:
                        raise
                if rolled_back:
                    raise TransactionRolledBackError(TRANSACTION_ROLLED_BACK)
                if not retry:
                    # The COMMIT is sent only while time is left. Otherwise
                    # the transaction is rolled back: nothing was committed,
                    # so the result is certain, never unknown.
                    budget_exceeded = False
                    try:
                        budget.require_time_for_commit()
                    except OperationBudgetExceededError:
                        budget_exceeded = True
                    if budget_exceeded:
                        _rollback_quietly(connection)
                        raise OperationBudgetExceededError()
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
                        # A 40001 or 40P01 of the commit is a certain
                        # rollback, but no retry is left.
                        raise TransactionRolledBackError(TRANSACTION_ROLLED_BACK)
                    retry = True
            finally:
                connection.close()

            delay = BASE_DELAY_SECONDS * (2 ** (attempt - 1))
            if delay > MAX_DELAY_SECONDS:
                delay = MAX_DELAY_SECONDS
            pause = delay * (0.5 + random_fraction() / 2)
            # The pause is slept only if the next attempt still fits.
            if budget.remaining_ms() - pause * 1000 < MINIMUM_ATTEMPT_MS:
                raise OperationBudgetExceededError()
            sleep(pause)
    finally:
        if budget_token is not None:
            remove_budget(budget_token)


def _rollback_quietly(connection: object) -> None:
    # No COMMIT was sent, and the connection is closed by the caller, so
    # nothing of the transaction is saved even when the rollback fails (for
    # example on a lost connection).
    try:
        connection.rollback()
    except psycopg.Error:
        return


def _limit_business_statements(cursor: object) -> None:
    # SEC-V1-04D-R4B (H1): a transaction-local statement timeout of
    # BUSINESS_STATEMENT_TIMEOUT_MS, or less when the budget of the operation
    # has less time left. The cap bounds a single business statement: a single
    # business statement that holds a fence ends (57014) before a revocation
    # gives up waiting for it. A transaction with several statements that
    # holds a fence is bounded only by the operation budget. Raises
    # OperationBudgetExceededError when the budget is used up.
    milliseconds = BUSINESS_STATEMENT_TIMEOUT_MS
    budget = get_current_budget()
    if budget is not None:
        budget_milliseconds = budget.get_statement_timeout_ms()
        if budget_milliseconds < milliseconds:
            milliseconds = budget_milliseconds
    set_business_statement_timeout(cursor, milliseconds)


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
        # The fence is held until the transaction ends, so every statement
        # of the transaction from here on is bounded (SEC-V1-04D-R4B).
        _limit_business_statements(cursor)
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
