from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def consume_step_up_proof(
    cursor: Cursor,
    proof_digest: bytes,
    purpose: str,
    user_id: int,
    session_id: int
) -> int | None:

    # Used by the "auth_state" and "credential" database capabilities and by
    # the application account, in the transaction of the protected write (after
    # the fences were written).
    # ONE statement checks a step-up proof and inserts its consumption marker:
    # the digest, the purpose, the identity and the session match, the proof
    # and the session are unexpired (database clock), the session is not
    # revoked, the generation is still the one of the proof, the password
    # credential still has the bound id and version, and the account is
    # active. The unique constraint on the marker makes the proof single use:
    # of two concurrent statements, the second waits for the first and then
    # inserts nothing. The user and the session come from the validated
    # security context, never from the request.
    # Returns the id of the proof, or None if any check failed or the proof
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
        INSERT INTO step_up_proof_consumptions (proof_id)
        SELECT p.id
        FROM step_up_proofs AS p
        CROSS JOIN clock AS clk
        JOIN sessions AS s
          ON s.id = p.session_id
        WHERE p.proof_digest = %s
          AND p.purpose = %s
          AND p.user_id = %s
          AND p.session_id = %s
          AND p.expires_at > (clk.now_tz AT TIME ZONE 'UTC')
          AND s.expires_at > (clk.now_tz AT TIME ZONE 'UTC')
          AND NOT EXISTS (
              SELECT 1
              FROM session_revocations AS r
              WHERE r.session_id = s.id
          )
          AND p.auth_generation = (
              SELECT MAX(a.auth_generation)
              FROM account_auth_state AS a
              WHERE a.user_id = p.user_id
          )
          AND EXISTS (
              SELECT 1
              FROM password_credentials AS c
              WHERE c.id = p.credential_id
                AND c.version = p.credential_version
          )
          AND EXISTS (
              SELECT 1
              FROM users AS u
              WHERE u.id = p.user_id
                AND u.is_active
          )
        ON CONFLICT DO NOTHING
        RETURNING proof_id
        """,
        (proof_digest, purpose, user_id, session_id)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return result[0]
