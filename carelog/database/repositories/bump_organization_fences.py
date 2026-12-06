from psycopg import Cursor


def bump_organization_fences(cursor: Cursor, organization_id: int) -> int:

    # Writes the fence of every membership of the organization, in the same
    # transaction as a change of the organization itself (SEC-18). Returns
    # the number of memberships.
    cursor.execute(
        """
        UPDATE organization_memberships
        SET fence_version = fence_version + 1
        WHERE organization_id = %s
        """,
        (organization_id,)
    )

    return cursor.rowcount
