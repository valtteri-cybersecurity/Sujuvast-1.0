from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def insert_step_up_proof(
    cursor: Cursor,
    user_id: int,
    session_id: int,
    purpose: str,
    proof_digest: bytes,
    credential_id: int,
    credential_version: int,
    lifetime_seconds: int,
    max_open_proofs: int
) -> int | None:

    # Used by the "auth" database capability, after the password and a second
    # factor were verified again and the TOTP step was recorded. ONE statement
    # issues the proof: the session belongs to the user, is not revoked, has
    # not expired and has the current generation, the account is active, the
    # password credential still has the verified id and version, and the
    # session has fewer than max_open_proofs open proofs (unexpired, not
    # consumed). The generation is read from the tables here and never chosen
    # by the caller. The expiry is the fresh database clock plus the lifetime. Only
    # the digest of the proof is stored.
    # Returns the id of the proof, or None if any check failed.
    # SEC-V1-04D-R2B: one fresh reading of the database clock, taken by
    # this statement, decides the session expiry and the open proofs and
    # starts the lifetime of the new proof (issued_at keeps its default).
    execute_auth_statement(
        cursor,
        """
        WITH clock AS MATERIALIZED (
            SELECT pg_catalog.clock_timestamp() AS now_tz
        )
        INSERT INTO step_up_proofs (
            user_id, session_id, purpose, proof_digest, auth_generation,
            credential_id, credential_version, expires_at
        )
        SELECT s.user_id, s.id, %s, %s, s.auth_generation, cred.id, cred.version,
               (clk.now_tz AT TIME ZONE 'UTC')
                   + (%s::integer) * INTERVAL '1 second'
        FROM sessions AS s
        CROSS JOIN clock AS clk
        JOIN password_credentials AS cred
          ON cred.user_id = s.user_id
        WHERE s.id = %s
          AND s.user_id = %s
          AND s.expires_at > (clk.now_tz AT TIME ZONE 'UTC')
          AND NOT EXISTS (
              SELECT 1
              FROM session_revocations AS r
              WHERE r.session_id = s.id
          )
          AND s.auth_generation = (
              SELECT MAX(a.auth_generation)
              FROM account_auth_state AS a
              WHERE a.user_id = s.user_id
          )
          AND cred.id = %s
          AND cred.version = %s
          AND EXISTS (
              SELECT 1
              FROM users AS u
              WHERE u.id = s.user_id
                AND u.is_active
          )
          AND (
              SELECT COUNT(*)
              FROM step_up_proofs AS p
              WHERE p.session_id = s.id
                AND p.expires_at > (clk.now_tz AT TIME ZONE 'UTC')
                AND NOT EXISTS (
                    SELECT 1
                    FROM step_up_proof_consumptions AS used
                    WHERE used.proof_id = p.id
                )
          ) < %s
        ON CONFLICT DO NOTHING
        RETURNING id
        """,
        (
            purpose,
            proof_digest,
            lifetime_seconds,
            session_id,
            user_id,
            credential_id,
            credential_version,
            max_open_proofs
        )
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return result[0]
