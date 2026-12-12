from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def insert_platform_permission(
    cursor: Cursor,
    user_id: int,
    permission: str,
    operator_reference: str
) -> int | None:

    # Used by the "operator" database capability, after the account fence of
    # the identity was written. ONE statement grants a platform permission: the
    # identity is active, and it holds no unrevoked grant of this permission
    # now. The new row gets the next sequence number of (user, permission), so
    # a re-grant after a revocation is a new row. Two concurrent statements
    # compute the same number, so the unique constraint lets only one of them
    # insert. The permission gives no right inside any organization.
    # Returns the id of the grant, or None if a guard failed.
    execute_auth_statement(
        cursor,
        """
        INSERT INTO platform_permissions (
            user_id, permission, sequence, operator_reference
        )
        SELECT u.id, %s, n.next_sequence, %s
        FROM users AS u
        CROSS JOIN (
            SELECT COALESCE(MAX(x.sequence), 0) + 1 AS next_sequence
            FROM platform_permissions AS x
            WHERE x.user_id = %s
              AND x.permission = %s
        ) AS n
        WHERE u.id = %s
          AND u.lifecycle_state = 'active'
          AND NOT EXISTS (
              SELECT 1
              FROM platform_permissions AS p
              WHERE p.user_id = u.id
                AND p.permission = %s
                AND NOT EXISTS (
                    SELECT 1
                    FROM platform_permission_revocations AS r
                    WHERE r.permission_id = p.id
                )
          )
        ON CONFLICT DO NOTHING
        RETURNING id
        """,
        (permission, operator_reference, user_id, permission, user_id, permission)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return result[0]
