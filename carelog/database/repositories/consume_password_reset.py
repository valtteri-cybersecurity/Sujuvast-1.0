from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def consume_password_reset(
    cursor: Cursor,
    request_digest: bytes,
    user_id: int
) -> int | None:

    # Used by the "recovery" database capability, in the transaction that
    # completes a password reset (after the fences were written).
    # ONE statement checks the reset and inserts its consumption marker: the
    # digest and the identity match, the reset is unexpired (database clock),
    # the generation is still the one of the reset, the password credential
    # still has the bound id and version, and the identity is active. The
    # unique constraint on the marker makes the reset single use: of two
    # concurrent statements, the second waits for the first and then inserts
    # nothing.
    # Returns the id of the reset, or None if any check failed or the reset
    # was consumed before. The caller must then refuse and roll back.
    # SEC-V1-04D-R2B: the expiry is judged on one fresh reading of the
    # database clock taken by this statement (clock_timestamp(), not the
    # transaction start), so a transaction that waited for a lock, or was
    # opened before the expiry, cannot use an expired proof.
    execute_auth_statement(
        cursor,
        """
        WITH clock AS MATERIALIZED (
            SELECT pg_catalog.clock_timestamp() AS now_tz
        )
        INSERT INTO password_reset_consumptions (reset_id)
        SELECT r.id
        FROM password_resets AS r
        CROSS JOIN clock AS clk
        WHERE r.request_digest = %s
          AND r.user_id = %s
          AND r.expires_at > (clk.now_tz AT TIME ZONE 'UTC')
          AND r.auth_generation = (
              SELECT MAX(g.auth_generation)
              FROM account_auth_state AS g
              WHERE g.user_id = r.user_id
          )
          AND EXISTS (
              SELECT 1
              FROM password_credentials AS c
              WHERE c.id = r.credential_id
                AND c.user_id = r.user_id
                AND c.version = r.credential_version
          )
          AND EXISTS (
              SELECT 1
              FROM users AS u
              WHERE u.id = r.user_id
                AND u.is_active
          )
        ON CONFLICT DO NOTHING
        RETURNING reset_id
        """,
        (request_digest, user_id)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return result[0]
