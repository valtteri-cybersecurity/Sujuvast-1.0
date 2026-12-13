from psycopg import Cursor


def update_alias_nickname(
    cursor: Cursor,
    organization_id: int,
    updated_by_user_id: int,
    client_id: int,
    revision: int,
    sealed: dict,
) -> bool:
    # The new envelope and digest replace the old ones only if the stored
    # revision is the one before the new one (optimistic check). An archived
    # client is not changed, as in update_client. A taken digest raises
    # UniqueViolation.
    cursor.execute(
        """
        UPDATE clients
        SET nickname_revision = %s,
            nickname_aad_version = %s,
            nickname_dek_id = %s,
            nickname_provider_id = %s,
            nickname_kek_id = %s,
            nickname_kek_version = %s,
            nickname_wrapped_key = %s,
            nickname_payload = %s,
            alias_lookup_digest = %s,
            updated_by_user_id = %s
        WHERE id = %s
        AND organization_id = %s
        AND profile_type = 'alias'
        AND archived_at IS NULL
        AND nickname_revision = %s
        """,
        (
            revision,
            sealed["aad_version"],
            sealed["dek_id"],
            sealed["provider_id"],
            sealed["kek_id"],
            sealed["kek_version"],
            sealed["wrapped_key"],
            sealed["payload"],
            sealed["lookup_digest"],
            updated_by_user_id,
            client_id,
            organization_id,
            revision - 1,
        ),
    )

    return cursor.rowcount == 1
