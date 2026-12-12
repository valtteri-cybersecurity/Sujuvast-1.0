from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def select_password_reset(cursor: Cursor, request_digest: bytes) -> dict | None:

    # Used by the "recovery" database capability. A NON-AUTHORITATIVE read of
    # a password reset by the digest of its token: it tells the service which
    # identity the reset belongs to, so the service can rate limit and verify
    # the second factor for that identity before the transaction. is_open is
    # true if the reset is unexpired (a fresh reading of the database clock,
    # SEC-V1-04D-R2B) and not consumed. The
    # decision is made again by consume_password_reset in one snapshot.
    # Returns None for an unknown digest.
    execute_auth_statement(
        cursor,
        """
        SELECT r.id, r.user_id, r.auth_generation, r.credential_id,
               r.credential_version, r.expires_at,
               (
                   r.expires_at > (pg_catalog.clock_timestamp() AT TIME ZONE 'UTC')
                   AND NOT EXISTS (
                       SELECT 1
                       FROM password_reset_consumptions AS used
                       WHERE used.reset_id = r.id
                   )
               )
        FROM password_resets AS r
        WHERE r.request_digest = %s
        """,
        (request_digest,)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return {
        "id": result[0],
        "user_id": result[1],
        "auth_generation": result[2],
        "credential_id": result[3],
        "credential_version": result[4],
        "expires_at": result[5],
        "is_open": result[6],
    }
