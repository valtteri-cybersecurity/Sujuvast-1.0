from psycopg import Cursor


def update_membership(
    cursor: Cursor,
    organization_id: int,
    user_id: int,
    role: str,
    is_active: bool
) -> bool:

    # Changes the role and the active flag of one membership. The security
    # version and the fence change with every change, so a protected write
    # of this member that is still running commits first or sees the change
    # (SEC-18). Returns False if the membership does not exist.
    cursor.execute(
        """
        UPDATE organization_memberships
        SET role = %s,
            is_active = %s,
            security_version = security_version + 1,
            fence_version = fence_version + 1,
            updated_at = (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
        WHERE organization_id = %s
          AND user_id = %s
        """,
        (role, is_active, organization_id, user_id)
    )

    return cursor.rowcount == 1
