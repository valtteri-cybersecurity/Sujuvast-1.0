from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def bump_account_fence(cursor: Cursor, user_id: int) -> bool:

    # Used by every change of the security state of an identity: by the
    # "auth_state", "credential", "recovery" and "operator" database
    # capabilities and by the application account (SEC-V1-04). The
    # activation steps write the same row inside the definer functions of
    # v024.
    # Writes the account fence row, the account level conflict point (see
    # v023). PostgreSQL holds the row lock until the transaction ends, so two
    # changes of the same identity run one after the other, and the state is
    # read only AFTER this statement, in a new statement. Aurora DSQL reports
    # the same write conflict at commit (SQLSTATE 40001). An account without
    # memberships has no membership fence, so this row is its conflict point.
    # Returns False if the identity has no fence row. The caller must then
    # refuse and roll back: a missing row fails closed. A value above the
    # safe limit is refused by the CHECK constraint of the table.
    execute_auth_statement(
        cursor,
        """
        UPDATE account_fences
        SET fence_version = fence_version + 1
        WHERE user_id = %s
        """,
        (user_id,)
    )

    return cursor.rowcount == 1
