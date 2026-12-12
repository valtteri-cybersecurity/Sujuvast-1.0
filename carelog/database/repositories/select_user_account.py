from psycopg import Cursor


def select_user_account(cursor: Cursor, user_id: int) -> dict | None:

    # One user account with the columns the API may show, or None. It takes no
    # row lock: the application account has no UPDATE privilege on users, which
    # every row lock needs. A caller that must keep the state of an account
    # stable writes the account fence first (bump_account_fence).
    cursor.execute(
        """
        SELECT id, email, display_name, role, is_active
        FROM users
        WHERE id = %s
        """,
        (user_id,)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return {
        "id": result[0],
        "email": result[1],
        "display_name": result[2],
        "role": result[3],
        "is_active": result[4],
    }
