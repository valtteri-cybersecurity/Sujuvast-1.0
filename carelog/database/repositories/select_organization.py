from psycopg import Cursor


def select_organization(cursor: Cursor, organization_id: int) -> dict | None:

    # Returns None if the organization does not exist.
    cursor.execute(
        """
        SELECT id, name, industry, is_active
        FROM organizations
        WHERE id = %s
        """,
        (organization_id,)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return {
        "id": result[0],
        "name": result[1],
        "industry": result[2],
        "is_active": result[3],
    }
