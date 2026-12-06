from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def bump_session_user_fences(cursor: Cursor, token_digest: bytes) -> int:

    # Used by the "auth" database capability when one session is revoked:
    # the same as bump_user_authorization_fences, for the user of the
    # session with this digest. Returns the number of memberships; 0 also
    # for an unknown digest.
    execute_auth_statement(
        cursor,
        """
        UPDATE organization_memberships
        SET fence_version = fence_version + 1
        WHERE user_id = (
            SELECT s.user_id
            FROM sessions AS s
            WHERE s.token_digest = %s
        )
        """,
        (token_digest,)
    )

    return cursor.rowcount
