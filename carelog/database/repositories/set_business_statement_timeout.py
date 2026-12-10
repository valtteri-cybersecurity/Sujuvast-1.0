from psycopg import Cursor

INVALID_STATEMENT_TIMEOUT = "Invalid statement timeout"


def set_business_statement_timeout(cursor: Cursor, milliseconds: int) -> None:

    # Used by the application account in a protected write (SEC-V1-04D-R4B,
    # H1): the statement before the fence of the membership is written, and
    # the first statement of a run_protected_transaction attempt. The bound
    # applies to each single statement: a single business statement that
    # holds a fence and runs longer ends with SQLSTATE 57014, so it ends
    # before a revocation gives up waiting for it. A transaction with several
    # statements that holds a fence is bounded only by the operation budget.
    # The setting is transaction-local (set_config with is_local true), so
    # it ends with the commit or the rollback. A value of 0 would turn the
    # bound off, so only a positive int is accepted (a bool is not an int
    # here).
    if type(milliseconds) is not int:
        raise TypeError(INVALID_STATEMENT_TIMEOUT)

    if milliseconds <= 0:
        raise ValueError(INVALID_STATEMENT_TIMEOUT)

    cursor.execute(
        "SELECT set_config('statement_timeout', %s, true)",
        (str(milliseconds) + "ms",)
    )
