from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement

INVALID_LOCK_TIMEOUT = "Invalid lock timeout"


def set_local_lock_timeout(cursor: Cursor, milliseconds: int) -> None:

    # Used by the "activation" and "operator" database capabilities
    # (SEC-V1-04D-R1, finding F-04D-5) and by the "auth_state" capability
    # before the platform guard of a new set of recovery codes
    # (SEC-V1-04D-R1B). Also the first statement of every retried auth
    # write transaction (password change and reset, MFA enrollment,
    # challenge, step-up and recovery, session issue and revocation) and of
    # the lifecycle cleanup and MFA purge rounds (SEC-V1-04D-R4B). Bounds
    # every later lock wait of the current transaction: a statement that
    # waits longer than this for a lock
    # ends with SQLSTATE 55P03, which the caller treats as a temporary
    # failure (rollback, generic 503). The setting is transaction-local
    # (set_config with is_local true), so it ends with the commit or the
    # rollback and never stays on a pooled connection. lock_timeout is a
    # user setting: it bounds the waits of legitimate callers and is no
    # protection against a holder of a stolen database credential.
    # A value of 0 would turn the bound off, so only a positive int is
    # accepted (a bool is not an int here).
    if type(milliseconds) is not int:
        raise TypeError(INVALID_LOCK_TIMEOUT)

    if milliseconds <= 0:
        raise ValueError(INVALID_LOCK_TIMEOUT)

    execute_auth_statement(
        cursor,
        "SELECT set_config('lock_timeout', %s, true)",
        (str(milliseconds) + "ms",)
    )
