from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def select_recovery_digest_key(cursor: Cursor) -> dict | None:

    # Used by the "auth" and "operator" database capabilities. Reads the
    # newest wrapped key of the highest material version: the runtime loads it
    # at start, and the operator checks it before it provisions a new one. It
    # returns the wrapped key and the data to unwrap it, never a key.
    # Returns None if no key is provisioned.
    execute_auth_statement(
        cursor,
        """
        SELECT id, material_version, provider_id, kek_id, kek_version,
               dek_id, wrapped_key
        FROM recovery_digest_keys
        ORDER BY material_version DESC, id DESC
        LIMIT 1
        """,
        ()
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return {
        "id": result[0],
        "material_version": result[1],
        "provider_id": result[2],
        "kek_id": result[3],
        "kek_version": result[4],
        "dek_id": bytes(result[5]),
        "wrapped_key": bytes(result[6]),
    }
