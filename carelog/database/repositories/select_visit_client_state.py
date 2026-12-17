from psycopg import Cursor

from carelog.profiles.profile_types import parse_profile_type


def select_visit_client_state(
    cursor: Cursor,
    organization_id: int,
    client_id: int,
    for_update: bool = False,
) -> dict | None:
    """Read minimal client state from a profile-enabled schema."""
    sql = """
        SELECT profile_type, archived_at
        FROM clients
        WHERE id = %s AND organization_id = %s
    """

    if for_update:
        sql += " FOR UPDATE"

    cursor.execute(sql, (client_id, organization_id))
    row = cursor.fetchone()

    if row is None:
        return None

    return {
        "profile_type": parse_profile_type(row[0]),
        "archived_at": row[1],
    }
