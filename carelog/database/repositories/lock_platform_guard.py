from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def lock_platform_guard(cursor: Cursor) -> bool:

    # Used by the "operator" and "auth_state" database capabilities. Writes
    # the single platform guard row (see v023), so the operator commands
    # (the bootstrap of the first platform user, a deactivation, the
    # revocation of a bootstrap invitation, the quarantine after a restore,
    # a new recovery digest key), a new set of recovery codes, and the three
    # definer functions of v024 (a redemption of either kind, an acceptance
    # and the completion of an activation, each of which writes the same row
    # as its first statement, SEC-V1-04D-R1) run one after the other. Every
    # writer takes the guard before any organization row or fence, so the
    # order cannot deadlock. A normal row update takes the lock, so no
    # advisory lock is needed. The caller reads the state only after this
    # statement, and the operator commands bound the wait first
    # (set_local_lock_timeout).
    # Returns False if the guard row is missing. The caller must then refuse
    # and roll back (fail closed).
    execute_auth_statement(
        cursor,
        """
        UPDATE platform_guard
        SET guard_version = guard_version + 1
        WHERE id = 1
        """,
        ()
    )

    return cursor.rowcount == 1
