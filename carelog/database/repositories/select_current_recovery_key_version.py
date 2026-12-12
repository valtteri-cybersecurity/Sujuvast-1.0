from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def select_current_recovery_key_version(cursor: Cursor) -> int | None:

    # Used by the "auth_state" database capability, inside the write
    # transaction that stores a new set of recovery codes, and by the
    # "activation" capability as a non-authoritative check before the
    # definer function call (which compares the version again). Reads the
    # highest material version of the recovery digest key and nothing else
    # (never a wrapped key). The caller wrote the platform guard row first, so
    # a rotation of the key (which writes the same row before it inserts the
    # new key row) either committed before this statement, and then this
    # statement sees the new version, or waits until this transaction ends and
    # then revokes the set that this transaction wrote.
    # Returns None if no key is provisioned.
    execute_auth_statement(
        cursor,
        """
        SELECT MAX(material_version)
        FROM recovery_digest_keys
        """,
        ()
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return result[0]
