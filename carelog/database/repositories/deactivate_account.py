from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def deactivate_account(cursor: Cursor, user_id: int) -> bool:

    # Used by the "operator" database capability (L5 of the life cycle).
    # Moves a pending or active account to 'deactivated', and both columns
    # change together because the CHECK constraint of v023 ties is_active to
    # lifecycle_state. A deactivated account stays as it is. The caller
    # writes the fences first, appends a generation and revokes the sessions
    # in the same transaction. Memberships are not changed.
    # updated_at is set from the database clock in the statement, never from
    # a parameter (F34): Aurora DSQL has no trigger. On PostgreSQL the
    # trigger trg_users_updated_at writes the same clock value.
    # Returns False if the account does not exist or was deactivated before.
    execute_auth_statement(
        cursor,
        """
        UPDATE users
        SET lifecycle_state = 'deactivated',
            is_active = FALSE,
            updated_at = (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
        WHERE id = %s
          AND lifecycle_state IN ('pending', 'active')
        """,
        (user_id,)
    )

    return cursor.rowcount == 1
