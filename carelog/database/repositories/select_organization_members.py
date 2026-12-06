from psycopg import Cursor


def select_organization_members(
    cursor: Cursor,
    organization_id: int,
    role: str | None = None,
    is_active: bool | None = None
) -> list[dict]:

    # The accounts of the members of ONE organization, with the role of the
    # membership. A member is active only if both the membership and the
    # account are active. Users of other organizations are never returned.
    sql = """
        SELECT u.id, u.email, u.display_name, m.role,
               (m.is_active AND u.is_active)
        FROM organization_memberships AS m
        JOIN users AS u
          ON u.id = m.user_id
        WHERE m.organization_id = %s
    """

    values = [organization_id]

    if role is not None:
        sql += " AND m.role = %s"
        values.append(role)

    if is_active is not None:
        sql += " AND (m.is_active AND u.is_active) = %s"
        values.append(is_active)

    sql += " ORDER BY u.id"

    cursor.execute(sql, tuple(values))

    members = []

    for result in cursor.fetchall():
        members.append({
            "id": result[0],
            "email": result[1],
            "display_name": result[2],
            "role": result[3],
            "is_active": result[4],
        })

    return members
