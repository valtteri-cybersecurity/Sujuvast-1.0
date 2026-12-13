from psycopg import Cursor


# The columns of the client list: exactly the fields of the list response.
# Named, never SELECT *, so a column added later (for example an encrypted
# field) is never read, or decrypted, by the list without a review (OPT-02).
CLIENT_LIST_COLUMNS = (
    "id, first_name, last_name, phone, email, street_address, postal_code, city"
)


def select_clients(cursor: Cursor, organization_id: int) -> list[dict]:
    # The whole list, ordered by name. Kept for the current API callers;
    # it must be replaced by select_client_page before the name fields are
    # encrypted, because the database cannot order encrypted values.
    sql = (
        "SELECT " + CLIENT_LIST_COLUMNS + " "
        "FROM clients "
        "WHERE organization_id = %s "
        "AND archived_at IS NULL "
        "ORDER BY last_name, first_name, id"
    )

    cursor.execute(sql, (organization_id,))

    return _rows_as_dicts(cursor)


def select_client_page(
    cursor: Cursor, organization_id: int, after_id: int, limit: int
) -> list[dict]:
    # One page of the list: the clients after after_id in id order. The id
    # is the only sort key, so no name or other personal field is ordered
    # or compared in the database. The caller bounds limit.
    sql = (
        "SELECT " + CLIENT_LIST_COLUMNS + " "
        "FROM clients "
        "WHERE organization_id = %s "
        "AND archived_at IS NULL "
        "AND id > %s "
        "ORDER BY id "
        "LIMIT %s"
    )

    cursor.execute(sql, (organization_id, after_id, limit))

    return _rows_as_dicts(cursor)


def _rows_as_dicts(cursor: Cursor) -> list[dict]:
    results = cursor.fetchall()
    clients = []

    for result in results:
        client = {}

        for index, column in enumerate(cursor.description):
            column_name = column[0]
            client[column_name] = result[index]

        clients.append(client)

    return clients
