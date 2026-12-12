from psycopg import Cursor


def select_user_memberships(cursor: Cursor, user_id: int) -> list[dict]:

    # Used by the application account. Lists the ACTIVE memberships of ONE
    # user in ACTIVE organizations: the organization id (the value that a
    # request selects an organization with), its name, its industry and the
    # role of the user in it. The user id comes from the validated security
    # context, never from the request, so a person sees only their own
    # memberships. Inactive memberships and inactive organizations are not
    # listed, and nothing about other members is returned.
    cursor.execute(
        """
        SELECT o.id, o.name, o.industry, m.role
        FROM organization_memberships AS m
        JOIN organizations AS o
          ON o.id = m.organization_id
        WHERE m.user_id = %s
          AND m.is_active
          AND o.is_active
        ORDER BY o.name, o.id
        """,
        (user_id,)
    )

    memberships = []

    for row in cursor.fetchall():
        memberships.append({
            "id": row[0],
            "name": row[1],
            "industry": row[2],
            "role": row[3],
        })

    return memberships
