from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def validate_step_up_proof(
    cursor: Cursor,
    proof_digest: bytes,
    purpose: str,
    user_id: int,
    session_id: int
) -> bool:

    # Used by the "auth_state" database capability (the start of an
    # authenticator replacement). Reads, WITHOUT consuming it, whether a
    # step-up proof can be used now: the same predicate as
    # consume_step_up_proof, and in addition the proof is not consumed yet.
    # The consumption at the confirmation is authoritative; this read only
    # lets the service refuse early. The user and the session come from the
    # validated security context, never from the request.
    # Returns True only if all of this holds.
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
        SELECT EXISTS (
            SELECT 1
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
              AND NOT EXISTS (
                  SELECT 1
                  FROM step_up_proof_consumptions AS used
                  WHERE used.proof_id = p.id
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
        )
        """,
        (proof_digest, purpose, user_id, session_id)
    )

    return cursor.fetchone()[0]
