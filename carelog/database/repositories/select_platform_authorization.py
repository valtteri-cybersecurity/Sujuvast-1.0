from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def select_platform_authorization(
    cursor: Cursor,
    user_id: int,
    session_id: int,
    permission: str
) -> bool:

    # Used by the application account, in a transaction that wrote the account
    # fence of the user first. ONE statement reads from one snapshot whether
    # the identity may use a platform permission now: the account is active,
    # the session belongs to it, is not revoked, has not expired and has the
    # current generation, and an unrevoked grant of the permission exists. The
    # user and the session come from the validated security context, never
    # from the request. A platform permission gives no right inside any
    # organization. The session expiry is judged on a fresh reading of the
    # database clock (clock_timestamp(), SEC-V1-04D-R2B), taken after the
    # fence lock, not on the transaction start.
    # Returns True only if all of this holds.
    execute_auth_statement(
        cursor,
        """
        SELECT EXISTS (
            SELECT 1
            FROM users AS u
            JOIN sessions AS s
              ON s.user_id = u.id
            JOIN platform_permissions AS p
              ON p.user_id = u.id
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
              AND p.permission = %s
              AND NOT EXISTS (
                  SELECT 1
                  FROM platform_permission_revocations AS pr
                  WHERE pr.permission_id = p.id
              )
        )
        """,
        (user_id, session_id, permission)
    )

    return cursor.fetchone()[0]
