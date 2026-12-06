from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def insert_account_auth_state(cursor: Cursor, user_id: int) -> int:

    # Used by the owner account (tests and setup). No runtime capability can
    # read account_auth_state.id, which RETURNING needs.
    # The generation starts from its default value 1.
    execute_auth_statement(
        cursor,
        """
        INSERT INTO account_auth_state (user_id)
        VALUES (%s)
        RETURNING id
        """,
        (user_id,)
    )

    return cursor.fetchone()[0]
