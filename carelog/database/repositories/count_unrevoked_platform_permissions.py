from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def count_unrevoked_platform_permissions(cursor: Cursor, permission: str) -> int:

    # Used by the "operator" database capability, after the platform guard row
    # was written. Counts the unrevoked grants of the permission, whoever holds
    # them. The holder may be inactive: a deactivated identity can be
    # reactivated by the operator, and it would then hold the permission again,
    # so it still counts. The bootstrap of the first platform user is allowed
    # only while this is zero. The completion of a bootstrap activation checks
    # the same rule inside carelog_definer.complete_account_activation (v024),
    # so the command and the completion never disagree.
    execute_auth_statement(
        cursor,
        """
        SELECT COUNT(*)
        FROM platform_permissions AS p
        WHERE p.permission = %s
          AND NOT EXISTS (
              SELECT 1
              FROM platform_permission_revocations AS r
              WHERE r.permission_id = p.id
          )
        """,
        (permission,)
    )

    return cursor.fetchone()[0]
