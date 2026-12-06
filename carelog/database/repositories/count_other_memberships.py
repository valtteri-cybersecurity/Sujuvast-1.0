from psycopg import Cursor


def count_other_memberships(
    cursor: Cursor,
    user_id: int,
    organization_id: int,
    active_only: bool
) -> int:

    # Memberships of the user in organizations other than organization_id.
    cursor.execute(
        """
        SELECT COUNT(*)
        FROM organization_memberships
        WHERE user_id = %s
          AND organization_id <> %s
          AND (is_active OR NOT %s)
        """,
        (user_id, organization_id, active_only)
    )

    return cursor.fetchone()[0]
