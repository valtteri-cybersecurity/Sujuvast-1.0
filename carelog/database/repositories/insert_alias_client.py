from psycopg import Cursor


def insert_alias_client(
    cursor: Cursor,
    organization_id: int,
    created_by_user_id: int,
    client_id: int,
    revision: int,
    sealed: dict,
) -> None:
    # Only the alias columns: every person column stays NULL, which the row
    # check of the table also requires. sealed holds the stored envelope and
    # the lookup digest, never a clear nickname. A second client with the same
    # digest in the organization raises UniqueViolation.
    cursor.execute(
        """
        INSERT INTO clients (
            id, organization_id, profile_type, created_by_user_id,
            nickname_revision, nickname_aad_version, nickname_dek_id,
            nickname_provider_id, nickname_kek_id, nickname_kek_version,
            nickname_wrapped_key, nickname_payload, alias_lookup_digest
        )
        VALUES (%s, %s, 'alias', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            client_id,
            organization_id,
            created_by_user_id,
            revision,
            sealed["aad_version"],
            sealed["dek_id"],
            sealed["provider_id"],
            sealed["kek_id"],
            sealed["kek_version"],
            sealed["wrapped_key"],
            sealed["payload"],
            sealed["lookup_digest"],
        ),
    )
