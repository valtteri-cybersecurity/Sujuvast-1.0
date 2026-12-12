import psycopg
from psycopg import Cursor

from carelog.config.operation_budget import COMMIT_RESERVE_MS
from carelog.config.operation_budget import OperationBudgetExceededError
from carelog.config.operation_budget import get_current_budget
from carelog.config.operation_budget import get_rearm_timeout_ms
from carelog.config.operation_budget import note_statement_timeout_armed

# The statement that arms the statement timeout of the transaction again
# (SEC-V1-04D-R4B). Transaction-local, as in set_local_statement_timeout.
REARM_STATEMENT_TIMEOUT_QUERY = "SELECT set_config('statement_timeout', %s, true)"


class AuthStatementError(Exception):
    # A fixed message with the SQLSTATE code only. The message of a
    # psycopg error can contain a DETAIL line such as "Failing row contains
    # (...)", which would show password verifiers or token digests.

    def __init__(self, sqlstate: str | None):
        super().__init__("Authentication record operation failed")
        self.sqlstate = sqlstate


def execute_auth_statement(cursor: Cursor, query: str, params: tuple) -> None:

    # Runs one statement of an authentication repository. Only the SQLSTATE
    # is kept. The new error is raised outside the except block, so it has
    # no __context__ or __cause__ that could still hold the DETAIL text of
    # the database error, whatever tool inspects the exception chain.

    # The time budget of the operation (SEC-V1-04D-R4B): nothing is sent
    # when only the commit reserve is left.
    budget = get_current_budget()
    if budget is not None:
        if budget.remaining_ms() <= COMMIT_RESERVE_MS:
            raise OperationBudgetExceededError()

    # A statement timeout that the runner armed on this cursor is armed
    # again when it is older than the re-arm limit, so this statement too
    # ends before the deadline. The cursor is marked as armed BEFORE the
    # set_config is sent, so the arming never arms itself again.
    rearm_ms = get_rearm_timeout_ms(cursor)
    if rearm_ms is not None:
        note_statement_timeout_armed(cursor)

    failed = False
    sqlstate = None

    try:
        if rearm_ms is not None:
            cursor.execute(REARM_STATEMENT_TIMEOUT_QUERY, (str(rearm_ms) + "ms",))
        cursor.execute(query, params)

    except psycopg.Error as error:
        failed = True
        sqlstate = error.sqlstate

    if failed:
        raise AuthStatementError(sqlstate)
