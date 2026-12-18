from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement

INVALID_STATEMENT_TIMEOUT = "Invalid statement timeout"


def set_local_statement_timeout(cursor: Cursor, milliseconds: int) -> None:

    # Used by every database capability of the authentication runners
    # (SEC-V1-04D-R4B, H2). The first statement of a runner transaction, and
    # in the three definer transactions of the account activation the
    # statement right after require_safe_token_transport. Bounds every later
    # statement of the current transaction by the time budget of the
    # operation: a statement that runs longer ends with SQLSTATE 57014, which
    # the caller treats as a temporary failure (rollback, generic 503). The
    # setting is transaction-local (set_config with is_local true), so it
    # ends with the commit or the rollback. A value of 0 would turn the bound
    # off, so only a positive int is accepted (a bool is not an int here).
    if type(milliseconds) is not int:
        raise TypeError(INVALID_STATEMENT_TIMEOUT)

    if milliseconds <= 0:
        raise ValueError(INVALID_STATEMENT_TIMEOUT)

    execute_auth_statement(
        cursor,
        "SELECT set_config('statement_timeout', %s, true)",
        (str(milliseconds) + "ms",)
    )
