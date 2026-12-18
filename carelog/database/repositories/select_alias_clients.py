from psycopg import Cursor

from carelog.database.repositories.select_alias_client import ALIAS_CLIENT_COLUMNS
from carelog.database.repositories.select_alias_client import row_to_dict


def select_alias_clients(
    cursor: Cursor,
    organization_id: int,
    after_id: int,
    limit: int,
) -> list[dict]:
    # One bounded page of the active alias clients, by id. The order is by id
    # because the nickname is encrypted; the user interface sorts the page.
    cursor.execute(
        "SELECT " + ", ".join(ALIAS_CLIENT_COLUMNS) + " FROM clients"
        " WHERE organization_id = %s AND profile_type = 'alias'"
        " AND archived_at IS NULL AND id > %s"
        " ORDER BY id LIMIT %s",
        (organization_id, after_id, limit),
    )

    rows = []
    for result in cursor.fetchall():
        rows.append(row_to_dict(cursor, result))

    return rows
