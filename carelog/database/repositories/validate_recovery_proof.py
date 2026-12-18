from datetime import datetime

from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def validate_recovery_proof(
    cursor: Cursor,
    proof_digest: bytes,
    now: datetime,
    max_age_seconds: int
) -> int | None:

    # Used by the "auth" database capability. Reads, WITHOUT consuming it,
    # whether a recovery proof can be used now, and to whom it belongs: the
    # same predicate as consume_recovery_proof (purpose 'recovery-proof',
    # unexpired and younger than max_age_seconds, the generation of the
    # account is still the one of the proof, the account is active), and in
    # addition the proof is not consumed yet. The consumption in the
    # transaction of the recovery completion is authoritative; this read only
    # tells the service which account the proof is for, so it can start the
    # enrollment of a new authenticator for exactly that account.
    # Returns the user id, or None for every other case.
    execute_auth_statement(
        cursor,
        """
        SELECT c.user_id
        FROM mfa_challenges AS c
        WHERE c.challenge_digest = %s
          AND c.purpose = 'recovery-proof'
          AND c.issued_at <= %s
          AND c.expires_at > %s
          AND c.issued_at + (%s::integer) * INTERVAL '1 second' > %s
          AND NOT EXISTS (
              SELECT 1
              FROM mfa_challenge_consumptions AS used
              WHERE used.challenge_id = c.id
          )
          AND (
              SELECT MAX(a.auth_generation)
              FROM account_auth_state AS a
              WHERE a.user_id = c.user_id
          ) = c.auth_generation
          AND EXISTS (
              SELECT 1
              FROM users AS u
              WHERE u.id = c.user_id
                AND u.is_active
          )
        """,
        (proof_digest, now, now, max_age_seconds, now)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return result[0]
