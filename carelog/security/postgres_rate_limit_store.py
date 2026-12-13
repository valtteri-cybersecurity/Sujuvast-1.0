"""PostgreSQL provider of the rate limiter, for local development (SEC-19).

It implements the RateLimitStore contract of carelog.security.rate_limiter on
the tables of migration 19. It is NOT a verified Aurora DSQL design and not a
production decision (see the migration text).

Atomicity. reserve runs in ONE transaction of ONE short connection that the
connection factory opens and this module closes. The counters are counted in
the order of the request (by bucket id), so concurrent transactions lock their
rows in the same order and cannot deadlock each other. Every counter is a
conditional single statement, so two concurrent transactions cannot take a
counter above its limit even when they start at the same moment. If a counter
is full, or no slot is free, the transaction is rolled back and nothing stays
counted. The slot is taken with a conditional UPDATE of a randomly chosen
free slot that checks again that the slot is free (F32, no SKIP LOCKED), so two
transactions never take the same slot: on PostgreSQL the second waits for the
first (bounded by the lock timeout) and then finds the slot taken, on Aurora
DSQL one of them gets a certain rollback at commit (40001). At most one counter
row exists per bucket (a unique bucket id) and the slots are fixed rows, so the
state is bounded.

Failures. A definite rollback (SQLSTATE 40001 serialization failure or 40P01
deadlock) is a StoreConflictError: nothing was written and the limiter may
retry. A failure DURING the commit is StoreCommitUnknownError: the result is
not known, and the limiter refuses the attempt and does not retry. Every other
failure is StoreUnavailableError. The errors are raised outside the except
block, so no driver error that can hold SQL detail is chained to them.

Load control. The transaction sets a lock timeout and a statement timeout
(set_config with is_local), so a blocked or slow database call ends in a
bounded time and is a failure, never a wait without end. The connection
factory should open a new short-lived connection for each call, as in
the other authentication services.

Roles. The connection of this provider belongs to the "rate_limit" database
capability, the cleanup class to "rate_limit_maintenance". Neither can read
accounts, credentials, sessions or business tables.
"""

import math
from collections.abc import Callable
from datetime import datetime
from datetime import timedelta

import psycopg

from carelog.config.errors import ConfigurationError
from carelog.config.errors import DatabaseConnectionError
from carelog.database.database_settings import ENGINE_POSTGRES
from carelog.database.postgres_connection import get_database_engine
from carelog.config.operation_budget import OperationBudget
from carelog.config.operation_budget import OperationBudgetExceededError
from carelog.config.operation_budget import get_current_budget
from carelog.config.operation_budget import install_budget
from carelog.config.operation_budget import remove_budget
from carelog.database.repositories.acquire_capacity_slot import acquire_capacity_slot
from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.database.repositories.delete_expired_rate_limit_counters import (
    delete_expired_rate_limit_counters,
)
from carelog.database.repositories.release_capacity_slot import release_capacity_slot
from carelog.database.repositories.reserve_rate_limit_counter import (
    reserve_rate_limit_counter,
)
from carelog.security.rate_limit_policy import BUSINESS_PURPOSES
from carelog.security.rate_limit_policy import MAX_RETENTION_GRACE_SECONDS
from carelog.security.rate_limit_policy import MIN_RETENTION_GRACE_SECONDS
from carelog.security.rate_limiter import STORE_ALLOWED
from carelog.security.rate_limiter import STORE_CAPACITY_FULL
from carelog.security.rate_limiter import STORE_LIMITED
from carelog.security.rate_limiter import StoreCommitUnknownError
from carelog.security.rate_limiter import StoreConflictError
from carelog.security.rate_limiter import StoreDecision
from carelog.security.rate_limiter import StoreUnavailableError
from carelog.security.rate_limiter import CounterRequest
from carelog.security.rate_limiter import ReservationRequest
from carelog.security.session_policy import read_clock
from carelog.security.session_policy import system_clock
from carelog.security.session_policy import to_database_time

# SQLSTATE codes of a rollback that is certain.
SQLSTATE_SERIALIZATION_FAILURE = "40001"
SQLSTATE_DEADLOCK = "40P01"

# Bounds of the time a database call may take, in milliseconds.
DEFAULT_LOCK_TIMEOUT_MS = 2000
DEFAULT_STATEMENT_TIMEOUT_MS = 3000
MAX_TIMEOUT_MS = 30000

# The own time budget of one release, in seconds (SEC-V1-04D-R4B). A release
# never uses the budget of the request, which may already be used up, so a
# slot is given back also at the end of a slow request. The budget covers the
# bounds of the release: the 2 s connect floor plus 1 s of connect work
# (CONNECT_WORK_MS), the 3 s statement timeout (DEFAULT_STATEMENT_TIMEOUT_MS,
# which also ends the 2 s lock wait) and the 2 s commit reserve, 8 s in all,
# with 2 s of slack. It is installed only for the release transaction.
RELEASE_OPERATION_BUDGET_SECONDS = 10

# The largest number of counters that one cleanup call may remove.
MAX_PURGE_BATCH = 1000

DATABASE_ERRORS = (
    psycopg.Error,
    AuthStatementError,
    DatabaseConnectionError,
    ConfigurationError,
    OSError,
    # The time budget of the operation is used up (SEC-V1-04D-R4B): no
    # statement was sent.
    OperationBudgetExceededError,
)

SETTINGS_ERROR = "invalid rate limit store settings"
UNAVAILABLE_ERROR = "rate limit store is unavailable"
CONFLICT_ERROR = "rate limit store conflict"
COMMIT_UNKNOWN_ERROR = "rate limit store commit result is unknown"


def set_transaction_timeouts(
    cursor: object, lock_timeout_ms: int, statement_timeout_ms: int
) -> None:
    cursor.execute(
        "SELECT set_config('lock_timeout', %s, true), "
        "set_config('statement_timeout', %s, true)",
        (str(lock_timeout_ms) + "ms", str(statement_timeout_ms) + "ms"),
    )


def _is_valid_timeout(value: object) -> bool:
    if type(value) is not int:
        return False
    if value < 1:
        return False
    if value > MAX_TIMEOUT_MS:
        return False
    return True


class PostgresRateLimitStore:
    """The PostgreSQL provider of reserve and release."""

    __slots__ = ("_connect", "_lock_timeout_ms", "_statement_timeout_ms")

    def __init__(
        self,
        connect: Callable,
        *,
        lock_timeout_ms: int = DEFAULT_LOCK_TIMEOUT_MS,
        statement_timeout_ms: int = DEFAULT_STATEMENT_TIMEOUT_MS,
    ) -> None:
        valid = True
        if not callable(connect):
            valid = False
        elif not _is_valid_timeout(lock_timeout_ms):
            valid = False
        elif not _is_valid_timeout(statement_timeout_ms):
            valid = False

        if not valid:
            raise ValueError(SETTINGS_ERROR)

        self._connect = connect
        self._lock_timeout_ms = lock_timeout_ms
        self._statement_timeout_ms = statement_timeout_ms

    def reserve(self, request: ReservationRequest) -> StoreDecision:
        """Count the attempt and lease a slot, all or nothing."""
        if type(request) is not ReservationRequest:
            raise TypeError(SETTINGS_ERROR)

        def work(cursor: object) -> tuple:
            return self._reserve_in_transaction(cursor, request)

        return _run_transaction(self._connect, work)

    def reserve_counters(self, request: CounterRequest) -> StoreDecision:
        """Count a business request, all or nothing. No slot, no lease.

        Only a CounterRequest of a business purpose is accepted; anything
        else raises before a connection is opened.
        """
        if type(request) is not CounterRequest:
            raise TypeError(SETTINGS_ERROR)
        if request.purpose not in BUSINESS_PURPOSES:
            raise TypeError(SETTINGS_ERROR)

        def work(cursor: object) -> tuple:
            return self._reserve_counters_in_transaction(cursor, request)

        return _run_transaction(self._connect, work)

    def _reserve_counters_in_transaction(
        self, cursor: object, request: CounterRequest
    ) -> tuple:
        self._set_timeouts(cursor)
        for counter in request.counters:
            count = reserve_rate_limit_counter(
                cursor,
                counter.bucket_id,
                to_database_time(counter.window_end),
                counter.max_attempts,
            )
            if count is None:
                retry_after = _get_retry_after(request.now, counter.window_end)
                decision = StoreDecision(
                    STORE_LIMITED,
                    dimension=counter.dimension,
                    retry_after_seconds=retry_after,
                )
                # Nothing stays counted.
                return (decision, False)
        return (StoreDecision(STORE_ALLOWED), True)

    def release(self, pool: str, lease_id: bytes) -> None:
        """Give back the slot of this lease. Only that slot is touched."""

        def work(cursor: object) -> tuple:
            self._set_timeouts(cursor)
            release_capacity_slot(cursor, pool, lease_id)
            return (None, True)

        # Exempt from the admission check, and run under its own budget
        # (RELEASE_OPERATION_BUDGET_SECONDS) instead of the budget of the
        # request: giving back only frees capacity, and a refused release
        # would keep the slot leased until the lease ends. The release is
        # bounded by its own budget and its own lock and statement timeouts
        # (by default 2 s and 3 s).
        _run_transaction(self._connect, work, admit=False)

    def _set_timeouts(self, cursor: object) -> None:
        # Limits of the time of the transaction. set_config takes values as
        # parameters, so nothing is built into the SQL text.
        set_transaction_timeouts(
            cursor, self._lock_timeout_ms, self._statement_timeout_ms
        )

    def _reserve_in_transaction(
        self, cursor: object, request: ReservationRequest
    ) -> tuple:
        self._set_timeouts(cursor)

        now = to_database_time(request.now)

        for counter in request.counters:
            count = reserve_rate_limit_counter(
                cursor,
                counter.bucket_id,
                to_database_time(counter.window_end),
                counter.max_attempts,
            )
            if count is None:
                retry_after = _get_retry_after(request.now, counter.window_end)
                decision = StoreDecision(
                    STORE_LIMITED,
                    dimension=counter.dimension,
                    retry_after_seconds=retry_after,
                )
                # Nothing stays counted.
                return (decision, False)

        slot = acquire_capacity_slot(
            cursor,
            request.pool,
            request.slots,
            request.lease_id,
            now,
            to_database_time(request.lease_expires_at),
        )
        if slot is None:
            return (StoreDecision(STORE_CAPACITY_FULL), False)

        return (StoreDecision(STORE_ALLOWED), True)


class PostgresRateLimitMaintenance:
    """Removes counters of ended windows, with the maintenance account.

    The limiter never depends on this cleanup. A row is removed only after
    its window ended plus a grace time, so an instance whose clock is a little
    behind does not find its counter gone.
    """

    __slots__ = ("_connect", "_clock", "_grace_seconds")

    def __init__(
        self,
        connect: Callable,
        *,
        grace_seconds: int,
        clock: Callable = system_clock,
    ) -> None:
        valid = True
        if not callable(connect):
            valid = False
        elif not callable(clock):
            valid = False
        elif type(grace_seconds) is not int:
            valid = False
        elif grace_seconds < MIN_RETENTION_GRACE_SECONDS:
            valid = False
        elif grace_seconds > MAX_RETENTION_GRACE_SECONDS:
            valid = False

        if not valid:
            raise ValueError(SETTINGS_ERROR)

        self._connect = connect
        self._clock = clock
        self._grace_seconds = grace_seconds

    def purge_expired(self, batch_size: int) -> int:
        """Remove at most batch_size expired counters. Return how many."""
        valid = True
        if type(batch_size) is not int:
            valid = False
        elif batch_size < 1:
            valid = False
        elif batch_size > MAX_PURGE_BATCH:
            valid = False
        if not valid:
            raise ValueError(SETTINGS_ERROR)

        now = read_clock(self._clock)
        cutoff = to_database_time(now) - timedelta(seconds=self._grace_seconds)

        def work(cursor: object) -> tuple:
            set_transaction_timeouts(
                cursor, DEFAULT_LOCK_TIMEOUT_MS, DEFAULT_STATEMENT_TIMEOUT_MS
            )
            removed = delete_expired_rate_limit_counters(cursor, cutoff, batch_size)
            return (removed, True)

        return _run_transaction(self._connect, work)


def _get_retry_after(now: datetime, window_end: datetime) -> int:
    seconds = (window_end - now).total_seconds()
    whole = int(math.ceil(seconds))
    if whole < 1:
        return 1
    return whole


def _get_sqlstate(error: BaseException) -> str | None:
    sqlstate = getattr(error, "sqlstate", None)
    if type(sqlstate) is str:
        return sqlstate
    return None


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


def _run_transaction(connect: Callable, work: Callable, admit: bool = True) -> object:
    """Run work in one transaction with its own connection, then close it.

    work(cursor) returns (value, commit). A failed commit is unknown, a
    certain rollback is a conflict, anything else is unavailable. The errors
    are raised outside of the except block.

    When the operation has a time budget (SEC-V1-04D-R4B) and admit is True,
    the transaction starts only while MINIMUM_ATTEMPT_MS of it is left;
    otherwise StoreUnavailableError is raised without a connection (fail
    closed). admit=False is only for release, which frees capacity: it skips
    the admission and runs under a new budget of
    RELEASE_OPERATION_BUDGET_SECONDS, installed for this call only. The budget
    of the operation is not changed; it is only hidden for this call, and it
    is in place again when the call returns.

    A database engine other than PostgreSQL, or one that cannot be read,
    raises StoreUnavailableError before any connection (C6). The rate
    limiter fails closed on it.
    """
    if not _is_postgres_engine():
        raise StoreUnavailableError(UNAVAILABLE_ERROR)

    conflict = False
    unknown = False
    failed = False
    in_commit = False
    value = None
    connection = None

    release_budget_token = None
    if not admit:
        release_budget_token = install_budget(
            OperationBudget(RELEASE_OPERATION_BUDGET_SECONDS)
        )

    try:
        try:
            # The admission of session_service._run_with_retries, only when a
            # budget is installed: no default budget is installed here.
            budget = get_current_budget()
            if admit and budget is not None:
                if not budget.allows_new_attempt():
                    raise OperationBudgetExceededError()
            connection = connect()
            with connection.cursor() as cursor:
                value, should_commit = work(cursor)
            if should_commit:
                # The COMMIT is not gated by the budget (SEC-V1-04D-R4B, m3).
                # The transaction is bounded by its own statement timeout
                # (DEFAULT_STATEMENT_TIMEOUT_MS, 3 s), which may overrun the
                # budget by up to about 1 s. That stays inside the 10 s margin
                # of the HTTP deadline, and only counters are written.
                in_commit = True
                connection.commit()
            else:
                connection.rollback()
        except DATABASE_ERRORS as error:
            value = None
            sqlstate = _get_sqlstate(error)
            if sqlstate == SQLSTATE_SERIALIZATION_FAILURE:
                conflict = True
            elif sqlstate == SQLSTATE_DEADLOCK:
                conflict = True
            elif in_commit:
                unknown = True
            else:
                failed = True
    finally:
        # Also an unexpected error closes the connection.
        _close_quietly(connection)
        if release_budget_token is not None:
            remove_budget(release_budget_token)

    if unknown:
        raise StoreCommitUnknownError(COMMIT_UNKNOWN_ERROR)
    if conflict:
        raise StoreConflictError(CONFLICT_ERROR)
    if failed:
        raise StoreUnavailableError(UNAVAILABLE_ERROR)
    return value


def _close_quietly(connection: object) -> None:
    if connection is None:
        return
    try:
        connection.close()
    except DATABASE_ERRORS:
        return
