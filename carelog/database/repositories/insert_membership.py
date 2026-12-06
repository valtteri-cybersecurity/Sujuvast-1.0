from psycopg import Cursor


def insert_membership(
    cursor: Cursor,
    organization_id: int,
    user_id: int,
    role: str
) -> int:

    # Used by the application account. The unique constraint allows one
    # membership per user and organization.
    cursor.execute(
        """
        INSERT INTO organization_memberships (organization_id, user_id, role)
        VALUES (%s, %s, %s)
        RETURNING id
        """,
        (organization_id, user_id, role)
    )

    return cursor.fetchone()[0]
