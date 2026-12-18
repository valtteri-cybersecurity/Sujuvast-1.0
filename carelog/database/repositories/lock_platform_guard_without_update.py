from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def lock_platform_guard_without_update(cursor: Cursor) -> bool:
    """Lock the platform guard without changing bootstrap history."""
    execute_auth_statement(
        cursor,
        """
        SELECT guard_version
        FROM platform_guard
        WHERE id = 1
        FOR UPDATE
        """,
        (),
    )
    return cursor.fetchone() is not None
