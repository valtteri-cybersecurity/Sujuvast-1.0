from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement

# A fixed message: the refused value never appears in it.
BATCH_SIZE_ERROR = "batch_size must be an int of at least 1"


def delete_expired_auth_records(cursor: Cursor, batch_size: int) -> dict:

    # Used by the "auth_maintenance" database capability.
    # Removes the sessions and one-time tokens whose expiry time has
    # passed according to the database clock, at most batch_size rows of
    # each kind (the oldest ids first), so every run works in a bounded
    # transaction (F36). batch_size is required: there is no unbounded run.
    # A value that is not an int of at least 1 is refused before any
    # statement is sent.
    # Compare the exact type, because True would otherwise be equal to 1.
    if type(batch_size) is not int:
        raise ValueError(BATCH_SIZE_ERROR)
    if batch_size < 1:
        raise ValueError(BATCH_SIZE_ERROR)

    execute_auth_statement(
        cursor,
        """
        DELETE FROM sessions
        WHERE id IN (
            SELECT id
            FROM sessions
            WHERE expires_at <= (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
            ORDER BY id
            LIMIT %s
        )
        """,
        (batch_size,)
    )

    deleted_sessions = cursor.rowcount

    execute_auth_statement(
        cursor,
        """
        DELETE FROM one_time_tokens
        WHERE id IN (
            SELECT id
            FROM one_time_tokens
            WHERE expires_at <= (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
            ORDER BY id
            LIMIT %s
        )
        """,
        (batch_size,)
    )

    deleted_tokens = cursor.rowcount

    return {
        "sessions": deleted_sessions,
        "one_time_tokens": deleted_tokens,
    }
