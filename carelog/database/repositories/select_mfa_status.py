from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def select_mfa_status(cursor: Cursor, user_id: int) -> dict:

    # Used by the "auth" database capability. A read only summary of the
    # second factor of ONE account for the account owner: whether an active
    # authenticator exists (activated and not revoked) and how many recovery
    # codes are still unused in the one current set (a set without a
    # revocation marker and made with the current recovery digest key, a code
    # without a consumption marker). A set of an older key counts for nothing,
    # like a revoked one: its codes can no longer be redeemed. It reads only
    # ids and markers: no seed envelope, no digest and no code leaves the
    # database. The user id comes from the validated security context, never
    # from the request.
    execute_auth_statement(
        cursor,
        """
        SELECT
            EXISTS (
                SELECT 1
                FROM mfa_authenticators AS a
                JOIN mfa_authenticator_activations AS act
                  ON act.authenticator_id = a.id
                WHERE a.user_id = %s
                  AND NOT EXISTS (
                      SELECT 1
                      FROM mfa_authenticator_revocations AS r
                      WHERE r.authenticator_id = a.id
                  )
            ),
            (
                SELECT COUNT(*)
                FROM mfa_recovery_codes AS c
                JOIN mfa_recovery_sets AS rs
                  ON rs.id = c.set_id
                WHERE c.user_id = %s
                  AND rs.material_version = (
                      SELECT MAX(k.material_version)
                      FROM recovery_digest_keys AS k
                  )
                  AND NOT EXISTS (
                      SELECT 1
                      FROM mfa_recovery_set_revocations AS s
                      WHERE s.set_id = c.set_id
                  )
                  AND NOT EXISTS (
                      SELECT 1
                      FROM mfa_recovery_code_consumptions AS u
                      WHERE u.code_id = c.id
                  )
            )
        """,
        (user_id, user_id)
    )

    row = cursor.fetchone()

    return {
        "authenticator_active": row[0] is True,
        "recovery_codes_remaining": int(row[1]),
    }
