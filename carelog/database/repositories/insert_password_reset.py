from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def insert_password_reset(
    cursor: Cursor,
    user_id: int,
    request_digest: bytes,
    lifetime_seconds: int,
    max_open_resets: int
) -> int | None:

    # Used by the "recovery" database capability. ONE statement starts a
    # password reset: the identity is active, it has a password credential and
    # an active (activated, not revoked) authenticator, and it has fewer than
    # max_open_resets open resets (unexpired, not consumed, of the current
    # generation). The generation and the id and version of the credential are
    # read from the tables here and never chosen by the caller. The expiry is
    # the database clock plus the lifetime. Only the digest of the token is
    # stored.
    # Returns the id of the reset, or None if nothing was inserted. The caller
    # answers the same way in every case.
    execute_auth_statement(
        cursor,
        """
        INSERT INTO password_resets (
            user_id, request_digest, auth_generation,
            credential_id, credential_version, expires_at
        )
        SELECT u.id, %s, g.auth_generation, cred.id, cred.version,
               (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
                   + (%s::integer) * INTERVAL '1 second'
        FROM users AS u
        JOIN password_credentials AS cred
          ON cred.user_id = u.id
        CROSS JOIN (
            SELECT MAX(a.auth_generation) AS auth_generation
            FROM account_auth_state AS a
            WHERE a.user_id = %s
        ) AS g
        WHERE u.id = %s
          AND u.is_active
          AND EXISTS (
              SELECT 1
              FROM mfa_authenticator_activations AS act
              WHERE act.user_id = u.id
                AND NOT EXISTS (
                    SELECT 1
                    FROM mfa_authenticator_revocations AS rev
                    WHERE rev.authenticator_id = act.authenticator_id
                )
          )
          AND (
              SELECT COUNT(*)
              FROM password_resets AS r
              WHERE r.user_id = u.id
                AND r.auth_generation = g.auth_generation
                AND r.expires_at > (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
                AND NOT EXISTS (
                    SELECT 1
                    FROM password_reset_consumptions AS used
                    WHERE used.reset_id = r.id
                )
          ) < %s
        ON CONFLICT DO NOTHING
        RETURNING id
        """,
        (request_digest, lifetime_seconds, user_id, user_id, max_open_resets)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return result[0]
