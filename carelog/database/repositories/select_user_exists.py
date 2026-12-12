from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def select_user_exists(cursor: Cursor, user_id: int) -> bool:

    # Used by the "auth_state" database capability (it may read users.id and
    # users.is_active only). Tells an unknown user from an existing identity
    # that has no account fence row. Nothing but the answer is returned.
    execute_auth_statement(
        cursor,
        """
        SELECT id
        FROM users
        WHERE id = %s
        """,
        (user_id,)
    )

    return cursor.fetchone() is not None
