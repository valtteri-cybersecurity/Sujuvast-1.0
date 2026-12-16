"""Insert a wrapped organization lookup key through the operator role."""


def insert_alias_lookup_key(cursor, organization_id: int, wrapped, reference: str) -> bool:
    cursor.execute(
        """
        INSERT INTO alias_lookup_keys
            (organization_id, provider_id, kek_id, kek_version, wrapped_key,
             operator_reference)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT DO NOTHING
        RETURNING organization_id
        """,
        (
            organization_id,
            wrapped.provider_id,
            wrapped.kek_id,
            wrapped.kek_version,
            wrapped.wrapped_key,
            reference,
        ),
    )
    return cursor.fetchone() is not None
