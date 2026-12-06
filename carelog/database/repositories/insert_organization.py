from psycopg import Cursor


def insert_organization(cursor: Cursor, name: str, industry: str) -> int:

    # Used by the application account (bootstrap of an organization).
    cursor.execute(
        """
        INSERT INTO organizations (name, industry)
        VALUES (%s, %s)
        RETURNING id
        """,
        (name, industry)
    )

    return cursor.fetchone()[0]
