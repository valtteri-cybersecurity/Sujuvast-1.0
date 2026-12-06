from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def bump_user_authorization_fences(cursor: Cursor, user_id: int) -> int:

    # Used by every change of the security state of a user (session
    # revocation, a new generation, a credential or MFA change, account
    # deactivation): by the "auth", "auth_state" and "credential" database
    # capabilities and by the application account. Writes the fence row of
    # every membership of the user in the same transaction as the change, so
    # a protected write that still runs on the old state either commits
    # first or sees the new state (SEC-18).
    # Returns the number of memberships. A user without memberships has no
    # protected writes to stop.
    execute_auth_statement(
        cursor,
        """
        UPDATE organization_memberships
        SET fence_version = fence_version + 1
        WHERE user_id = %s
        """,
        (user_id,)
    )

    return cursor.rowcount
