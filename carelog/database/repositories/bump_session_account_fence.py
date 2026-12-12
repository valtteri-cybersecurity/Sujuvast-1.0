from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def bump_session_account_fence(cursor: Cursor, token_digest: bytes) -> bool:

    # Used by the "auth" database capability when one session is revoked
    # (SEC-V1-04): the same as bump_account_fence, for the user of the
    # session with this digest. The account fence comes before the fences of
    # the memberships (global order of the design, section 5.1), so a
    # revocation never overtakes a change of the security state that is still
    # running. Returns False for an unknown digest and for an account that
    # has no fence row: the caller tells the two apart with
    # select_session_state and fails closed for the second one.
    execute_auth_statement(
        cursor,
        """
        UPDATE account_fences
        SET fence_version = fence_version + 1
        WHERE user_id = (
            SELECT s.user_id
            FROM sessions AS s
            WHERE s.token_digest = %s
        )
        """,
        (token_digest,)
    )

    return cursor.rowcount == 1
