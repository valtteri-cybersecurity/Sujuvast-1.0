from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def select_user_by_email_key(cursor: Cursor, email_key: str) -> dict | None:

    # Used by the "activation" and "operator" database capabilities. Finds the
    # account of an email address, compared without letter case like the
    # unique index uq_users_email, and returns only the id and the life cycle
    # state: never the name or any credential.
    # Returns None if no account has the address.
    execute_auth_statement(
        cursor,
        """
        SELECT id, lifecycle_state
        FROM users
        WHERE lower(email) = lower(%s)
        """,
        (email_key,)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return {
        "id": result[0],
        "lifecycle_state": result[1],
    }
