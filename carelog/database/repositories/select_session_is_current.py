from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def select_session_is_current(
    cursor: Cursor,
    user_id: int,
    session_id: int
) -> bool:

    # Used by the application account, in a read of a platform operation that
    # has no organization (the list of the own memberships). ONE statement
    # reads from one snapshot whether the account is active and the session
    # belongs to it, has not expired, is not revoked and has the current
    # generation of the account. The user and the session come from the
    # validated security context, never from the request. The expiry is
    # judged on a fresh reading of the database clock (SEC-V1-04D-R2B).
    # Returns True only if all of this holds.
    execute_auth_statement(
        cursor,
        """
        SELECT EXISTS (
            SELECT 1
            FROM users AS u
            JOIN sessions AS s
              ON s.user_id = u.id
            WHERE u.id = %s
              AND u.is_active
              AND s.id = %s
              AND s.expires_at > (pg_catalog.clock_timestamp() AT TIME ZONE 'UTC')
              AND NOT EXISTS (
                  SELECT 1
                  FROM session_revocations AS sr
                  WHERE sr.session_id = s.id
              )
              AND s.auth_generation = (
                  SELECT MAX(a.auth_generation)
                  FROM account_auth_state AS a
                  WHERE a.user_id = u.id
              )
        )
        """,
        (user_id, session_id)
    )

    return cursor.fetchone()[0]
