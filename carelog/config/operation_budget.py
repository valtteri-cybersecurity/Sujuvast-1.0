"""The time budget of one operation (SEC-V1-04D-R4B, H2 and H3).

An operation (one HTTP request, one operator command, or one call of a
transaction runner without either of them) gets ONE deadline on the
monotonic clock. Every database step of the operation reads the same budget:

- the connect timeout of a new connection (get_connect_timeout_seconds),
- the admission of a new transaction attempt (allows_new_attempt) and of the
  pause before it,
- the transaction-local statement_timeout that the runner arms as the first
  statement of a transaction (get_statement_timeout_ms), and that
  execute_auth_statement arms again when it is older than
  STATEMENT_REARM_AFTER_MS (get_rearm_timeout_ms),
- the commit, which is sent only while time is left (require_time_for_commit).

A retry never starts a new budget. The HTTP middleware ends the budget when
the request timeout is reached (expire), so the worker thread that still runs
sends no new statement and no commit.

The budget is kept in a contextvars.ContextVar. The HTTP middleware installs
it in the request task; anyio copies the context into the worker thread of a
synchronous dependency or endpoint, so the same budget object is visible
there. Every install has a matching remove in a finally block.

Only time.monotonic() is used, and only for budgets. The validity of evidence
(sessions, proofs, challenges, tokens) stays on the wall clock and the
database clock. Nothing here is stored or logged, and the error message is
fixed.
"""

import math
import time
from collections.abc import Callable
from contextvars import ContextVar
from contextvars import Token

# The budget of one user operation (one HTTP request): a connect, one 5 s
# lock wait, one deadlock retry (deadlock_timeout 1 s plus the backoff), a
# second 5 s wait, and the time of Argon2id, the key service and the rate
# limiter.
USER_OPERATION_BUDGET_SECONDS = 20

# The time between the end of the budget and the HTTP deadline: the commit
# reserve, about 5 s to detect a dead connection (keepalive) and the slack of
# the response.
HTTP_RESPONSE_MARGIN_SECONDS = 10

# The budget of one transaction runner call when no budget is installed
# (cleanup rounds, the MFA purge, direct calls and tests).
DEFAULT_OPERATION_BUDGET_SECONDS = 20

# The budget of one operator command: the 10 s operator lock bound, a connect
# and one retry.
OPERATOR_OPERATION_BUDGET_SECONDS = 30

# The time kept for COMMIT or ROLLBACK and the close of the connection.
COMMIT_RESERVE_MS = 2000

# The least time a new transaction attempt needs: the 2 s connect floor of
# libpq and the commit reserve. An attempt admitted with exactly this much may
# get no statement time; it then ends as a certain rollback.
MINIMUM_ATTEMPT_MS = 4000

# The smallest budget a request gets: MINIMUM_ATTEMPT_MS plus 1 s for the work
# before its last transaction. A smaller result becomes 0, so the request is
# refused before any connection, independent of elapsed time.
MINIMUM_REQUEST_BUDGET_SECONDS = 5

# The largest age of the armed statement timeout before it is armed again.
STATEMENT_REARM_AFTER_MS = 250

# The statement timeout of a single business statement. It is below the 5 s
# lock bound of the authentication transactions, so a single business
# statement that holds a fence ends (57014) before a revocation gives up
# waiting for it. A transaction with several statements that holds a fence is
# bounded only by the operation budget.
BUSINESS_STATEMENT_TIMEOUT_MS = 4000

# The time that a connect needs besides the commit reserve, and the lowest
# connect timeout that libpq honours (it raises a smaller value to 2 s).
CONNECT_WORK_MS = 1000
MINIMUM_CONNECT_TIMEOUT_SECONDS = 2

BUDGET_EXCEEDED_ERROR = "operation time budget exceeded"
BUDGET_ARGUMENT_ERROR = "invalid operation budget"


class OperationBudgetExceededError(Exception):
    """The time budget of the operation is used up. Nothing more is sent.

    The message is fixed. Before a commit was sent it is a certain rollback:
    the API answers with the generic temporary failure.
    """

    def __init__(self) -> None:
        super().__init__(BUDGET_EXCEEDED_ERROR)

    def __reduce__(self) -> tuple[type, tuple]:
        return (OperationBudgetExceededError, ())


class OperationBudget:
    """One deadline on the monotonic clock.

    seconds is the length of the budget from now. monotonic is the clock; a
    test may inject its own. The budget can only shrink: expire() ends it at
    once, and nothing makes it longer again.
    """

    __slots__ = ("_deadline", "_monotonic", "_expired")

    def __init__(self, seconds: object, monotonic: Callable = time.monotonic) -> None:
        valid = True
        if type(seconds) is not int and type(seconds) is not float:
            valid = False
        elif not math.isfinite(seconds):
            valid = False
        elif seconds < 0:
            valid = False
        elif not callable(monotonic):
            valid = False

        # Raise here, outside of any except block.
        if not valid:
            raise ValueError(BUDGET_ARGUMENT_ERROR)

        self._monotonic = monotonic
        self._deadline = monotonic() + seconds
        self._expired = False

    def remaining_ms(self) -> int:
        """Return the whole milliseconds that are left, at least 0."""
        if self._expired:
            return 0
        remaining = (self._deadline - self._monotonic()) * 1000
        if remaining <= 0:
            return 0
        return int(remaining)

    def expire(self) -> None:
        """End the budget now. Used when the HTTP deadline is reached."""
        self._expired = True

    def allows_new_attempt(self) -> bool:
        """Tell whether a new transaction attempt may start."""
        return self.remaining_ms() >= MINIMUM_ATTEMPT_MS

    def get_connect_timeout_seconds(self, configured: int) -> int:
        """Return the connect timeout for a new connection, in whole seconds.

        The time left minus the commit reserve and the work of the attempt,
        at least the libpq minimum of 2 s, and never more than the
        configured timeout.
        """
        seconds = (self.remaining_ms() - COMMIT_RESERVE_MS - CONNECT_WORK_MS) // 1000
        if seconds < MINIMUM_CONNECT_TIMEOUT_SECONDS:
            seconds = MINIMUM_CONNECT_TIMEOUT_SECONDS
        if seconds > configured:
            seconds = configured
        return seconds

    def get_statement_timeout_ms(self) -> int:
        """Return the statement timeout: the time left minus the commit reserve.

        Raises OperationBudgetExceededError when nothing is left for a
        statement.
        """
        milliseconds = self.remaining_ms() - COMMIT_RESERVE_MS
        if milliseconds <= 0:
            raise OperationBudgetExceededError()
        return milliseconds

    def require_time_for_commit(self) -> None:
        """Raise OperationBudgetExceededError when no COMMIT may be sent."""
        if self.remaining_ms() <= 0:
            raise OperationBudgetExceededError()


class _StatementGuard:
    """The armed statement timeout of the current transaction.

    cursor is the cursor whose transaction has the timeout armed (None until
    it is armed), armed_remaining_ms the time that was left when it was armed.
    """

    __slots__ = ("cursor", "armed_remaining_ms")

    def __init__(self) -> None:
        self.cursor = None
        self.armed_remaining_ms = 0


_CURRENT_BUDGET: ContextVar = ContextVar("carelog_operation_budget", default=None)
_STATEMENT_GUARD: ContextVar = ContextVar("carelog_statement_guard", default=None)


def get_current_budget() -> OperationBudget | None:
    """Return the budget of the current operation, or None."""
    return _CURRENT_BUDGET.get()


def install_budget(budget: OperationBudget) -> Token:
    """Make budget the budget of the current context.

    Returns the token for remove_budget, which the caller calls in a finally
    block.
    """
    if type(budget) is not OperationBudget:
        raise TypeError(BUDGET_ARGUMENT_ERROR)
    return _CURRENT_BUDGET.set(budget)


def remove_budget(token: Token) -> None:
    """Restore the budget that was in place before install_budget."""
    _CURRENT_BUDGET.reset(token)


def get_request_budget_seconds(http_timeout_seconds: int) -> int:
    """Return the budget of one HTTP request.

    The HTTP timeout minus the response margin, at most the user operation
    budget. A result below MINIMUM_REQUEST_BUDGET_SECONDS is 0: with a request
    timeout below 15 s every database endpoint fails closed before any
    connection. At exactly 15 s the budget is 5 s and all transactions of the
    request must be admitted within its first second; 20 s or more is
    recommended, the default is 30 s.
    """
    seconds = http_timeout_seconds - HTTP_RESPONSE_MARGIN_SECONDS
    if seconds > USER_OPERATION_BUDGET_SECONDS:
        seconds = USER_OPERATION_BUDGET_SECONDS
    if seconds < MINIMUM_REQUEST_BUDGET_SECONDS:
        seconds = 0
    return seconds


def install_statement_guard() -> Token:
    """Start the statement guard of one transaction.

    The transaction runner calls it before it opens the connection and calls
    remove_statement_guard in a finally block.
    """
    return _STATEMENT_GUARD.set(_StatementGuard())


def remove_statement_guard(token: Token) -> None:
    """End the statement guard that install_statement_guard started."""
    _STATEMENT_GUARD.reset(token)


def note_statement_timeout_armed(cursor: object) -> None:
    """Record that the statement timeout was armed on this cursor now.

    Does nothing without a budget or without a statement guard.
    """
    budget = _CURRENT_BUDGET.get()
    guard = _STATEMENT_GUARD.get()
    if budget is None:
        return
    if guard is None:
        return
    guard.cursor = cursor
    guard.armed_remaining_ms = budget.remaining_ms()


def get_rearm_timeout_ms(cursor: object) -> int | None:
    """Return the statement timeout to arm again on this cursor, or None.

    None means that no new arming is needed: there is no budget, the cursor
    was not armed, or the arming is younger than STATEMENT_REARM_AFTER_MS.
    Raises OperationBudgetExceededError when the budget is used up.
    """
    budget = _CURRENT_BUDGET.get()
    guard = _STATEMENT_GUARD.get()
    if budget is None:
        return None
    if guard is None:
        return None
    if guard.cursor is None:
        return None
    if guard.cursor is not cursor:
        return None

    remaining = budget.remaining_ms()
    if guard.armed_remaining_ms - remaining <= STATEMENT_REARM_AFTER_MS:
        return None
    return budget.get_statement_timeout_ms()
