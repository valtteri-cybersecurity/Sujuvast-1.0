from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def delete_expired_auth_records(cursor: Cursor, batch_size: int | None = None) -> dict:

    # Used by the "auth_maintenance" database capability.
    # Removes the sessions and one-time tokens whose expiry time has
    # passed according to the database clock. Without batch_size every expired
    # row is removed. With batch_size at most that many rows of each kind are
    # removed (the oldest ids first), so a scheduled job can work in bounded
    # transactions (LIMIT NULL means no limit).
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
