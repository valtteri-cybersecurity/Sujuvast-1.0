from psycopg import Cursor


def update_organization_active(
    cursor: Cursor,
    organization_id: int,
    is_active: bool
) -> bool:

    # Returns False if the organization does not exist.
    cursor.execute(
        """
        UPDATE organizations
        SET is_active = %s,
            security_version = security_version + 1,
            updated_at = (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
        WHERE id = %s
        """,
        (is_active, organization_id)
    )

    return cursor.rowcount == 1
