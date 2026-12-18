from psycopg import Cursor


def set_alias_client_archived(
    cursor: Cursor,
    organization_id: int,
    updated_by_user_id: int,
    client_id: int,
    archived: bool,
) -> bool:
    # Archives or restores one alias client. The lookup digest stays, so an
    # archived nickname stays reserved and a restore can never collide.
    if archived:
        sql = """
            UPDATE clients
            SET archived_at = CURRENT_TIMESTAMP AT TIME ZONE 'UTC',
                updated_by_user_id = %s
            WHERE id = %s AND organization_id = %s
            AND profile_type = 'alias' AND archived_at IS NULL
        """
    else:
        sql = """
            UPDATE clients
            SET archived_at = NULL,
                updated_by_user_id = %s
            WHERE id = %s AND organization_id = %s
            AND profile_type = 'alias' AND archived_at IS NOT NULL
        """

    cursor.execute(sql, (updated_by_user_id, client_id, organization_id))

    return cursor.rowcount == 1
