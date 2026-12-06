from psycopg import Cursor


def count_other_active_organization_admins(
    cursor: Cursor,
    organization_id: int,
    user_id: int
) -> int:

    # Active admins of ONE organization other than user_id. An admin whose
    # account is deactivated does not count. The caller holds the
    # organization lock (lock_organization).
    cursor.execute(
        """
        SELECT COUNT(*)
        FROM organization_memberships AS m
        JOIN users AS u
          ON u.id = m.user_id
        WHERE m.organization_id = %s
          AND m.user_id <> %s
          AND m.role = 'admin'
          AND m.is_active
          AND u.is_active
        """,
        (organization_id, user_id)
    )

    return cursor.fetchone()[0]
