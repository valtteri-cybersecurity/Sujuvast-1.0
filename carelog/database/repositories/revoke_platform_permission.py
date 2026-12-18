from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def revoke_platform_permission(
    cursor: Cursor,
    user_id: int,
    permission: str,
    operator_reference: str
) -> bool:

    # Used by the "operator" database capability, after the account fence of
    # the identity was written. Adds the revocation marker of the unrevoked
    # grant of the permission. A marker can never be removed, and a
    # revoked grant is never used again (a re-grant is a new row).
    # Returns False if the identity holds no unrevoked grant of the
    # permission.
    execute_auth_statement(
        cursor,
        """
        INSERT INTO platform_permission_revocations (
            permission_id, operator_reference
        )
        SELECT p.id, %s
        FROM platform_permissions AS p
        WHERE p.user_id = %s
          AND p.permission = %s
          AND NOT EXISTS (
              SELECT 1
              FROM platform_permission_revocations AS r
              WHERE r.permission_id = p.id
          )
        ON CONFLICT DO NOTHING
        RETURNING permission_id
        """,
        (operator_reference, user_id, permission)
    )

    return cursor.fetchone() is not None
