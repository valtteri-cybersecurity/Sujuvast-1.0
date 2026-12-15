"""Read the wrapped lookup key of exactly one organization."""


def select_alias_lookup_key(cursor, organization_id: int) -> dict | None:
    cursor.execute(
        """
        SELECT organization_id, provider_id, kek_id, kek_version, wrapped_key
        FROM alias_lookup_keys
        WHERE organization_id = %s
        """,
        (organization_id,),
    )
    row = cursor.fetchone()
    if row is None:
        return None
    return {
        "organization_id": row[0],
        "provider_id": row[1],
        "kek_id": row[2],
        "kek_version": row[3],
        "wrapped_key": bytes(row[4]),
    }
