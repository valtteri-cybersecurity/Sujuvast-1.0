from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def insert_recovery_digest_key(
    cursor: Cursor,
    material_version: int,
    provider_id: str,
    kek_id: str,
    kek_version: int,
    dek_id: bytes,
    wrapped_key: bytes,
    operator_reference: str
) -> int:

    # Used by the "operator" database capability. Stores the WRAPPED key of the
    # recovery code digester and the data needed to unwrap it. The key itself
    # is never stored. A row with the same (material version, KEK id, KEK
    # version) is a database error (unique constraint) and the transaction is
    # rolled back.
    # Returns the id of the row.
    execute_auth_statement(
        cursor,
        """
        INSERT INTO recovery_digest_keys (
            material_version, provider_id, kek_id, kek_version,
            dek_id, wrapped_key, operator_reference
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        RETURNING id
        """,
        (
            material_version,
            provider_id,
            kek_id,
            kek_version,
            dek_id,
            wrapped_key,
            operator_reference
        )
    )

    return cursor.fetchone()[0]
