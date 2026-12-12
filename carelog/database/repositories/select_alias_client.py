from psycopg import Cursor

# The person columns are read too, so that the adapter can refuse a row that
# holds any of them; the row check of the table already forbids it.
ALIAS_CLIENT_COLUMNS = (
    "id",
    "archived_at",
    "nickname_revision",
    "nickname_aad_version",
    "nickname_dek_id",
    "nickname_provider_id",
    "nickname_kek_id",
    "nickname_kek_version",
    "nickname_wrapped_key",
    "nickname_payload",
    "alias_lookup_digest",
    "first_name",
    "last_name",
    "phone",
    "email",
    "street_address",
    "postal_code",
    "city",
    "distance_from_home_km",
)


def row_to_dict(cursor: Cursor, result: tuple) -> dict:
    row = {}
    for index, column in enumerate(cursor.description):
        row[column[0]] = result[index]
    return row


def select_alias_client(
    cursor: Cursor,
    organization_id: int,
    client_id: int,
    for_update: bool = False,
) -> dict | None:
    sql = (
        "SELECT " + ", ".join(ALIAS_CLIENT_COLUMNS) + " FROM clients"
        " WHERE id = %s AND organization_id = %s AND profile_type = 'alias'"
    )

    # FOR UPDATE locks the row, so two changes cannot take the same revision.
    if for_update:
        sql += " FOR UPDATE"

    cursor.execute(sql, (client_id, organization_id))

    result = cursor.fetchone()

    if result is None:
        return None

    return row_to_dict(cursor, result)
