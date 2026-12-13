from datetime import datetime

from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement

# F36 (Aurora DSQL): a transaction may change at most 3,000 rows, and rows
# removed by ON DELETE CASCADE are taken to count until probe T-LIM-01 shows
# otherwise. Each kind therefore has a cap, and the caller's batch_size can
# only lower it. Worst case rows per removed parent, with its cascaded
# markers:
#   TOTP step                1 (removed first and explicitly: an
#                              authenticator can have one row per accepted
#                              code, which no cap could bound)
#   challenge                2 (challenge, consumption)
#   authenticator            4 (authenticator, activation, revocation,
#                              activation binding; its TOTP steps are gone)
#   recovery set            42 (set, revocation, MAX_RECOVERY_CODE_COUNT = 20
#                              codes and their consumptions)
# One call: 1,000 + 150 * 2 + 2 * 100 * 4 + 10 * 42 = 2,520 rows.
TOTP_STEP_LIMIT = 1000
CHALLENGE_LIMIT = 150
AUTHENTICATOR_LIMIT = 100
RECOVERY_SET_LIMIT = 10
MAX_ROWS_PER_CALL = 2520


def capped(batch_size: int, cap: int) -> int:
    # The limit of one statement: the batch size, never above the cap.
    if batch_size < cap:
        return batch_size
    return cap


def delete_expired_mfa_records(
    cursor: Cursor,
    cutoff: datetime,
    batch_size: int
) -> dict:

    # Used by the "mfa_maintenance" database capability.
    # Removes records that ended before the cutoff, at most batch_size rows
    # of each kind: challenges that expired, pending enrollments that expired
    # and were never activated, authenticators that were revoked, and recovery
    # sets that were revoked. The marker rows of a removed row go with it
    # (ON DELETE CASCADE). A record that is still needed is never matched: an
    # active authenticator, an active recovery set and an open challenge have
    # no end time before the cutoff. A removed record can never be used
    # again, and a restored backup is handled by the restore procedure (every
    # account gets a new generation before traffic is opened).
    # Returns the number of removed rows of each kind.
    #
    # F36: the TOTP steps of the authenticators that this call may remove
    # (the same two conditions as their DELETE below) are removed first, in a
    # bounded batch, and an authenticator is removed only when none of its
    # steps is left. A step of an authenticator that is still usable is never
    # matched, so the replay protection of an active factor stays whole.
    counts = {}

    execute_auth_statement(
        cursor,
        """
        DELETE FROM mfa_totp_steps
        WHERE id IN (
            SELECT s.id
            FROM mfa_totp_steps AS s
            JOIN mfa_authenticators AS a
              ON a.id = s.authenticator_id
            WHERE (
                a.enrollment_expires_at < %s
                AND NOT EXISTS (
                    SELECT 1
                    FROM mfa_authenticator_activations AS act
                    WHERE act.authenticator_id = a.id
                )
            )
            OR EXISTS (
                SELECT 1
                FROM mfa_authenticator_revocations AS r
                WHERE r.authenticator_id = a.id
                  AND r.revoked_at < %s
            )
            ORDER BY s.id
            LIMIT %s
        )
        """,
        (cutoff, cutoff, capped(batch_size, TOTP_STEP_LIMIT))
    )
    counts["totp_steps"] = cursor.rowcount

    execute_auth_statement(
        cursor,
        """
        DELETE FROM mfa_challenges
        WHERE id IN (
            SELECT id
            FROM mfa_challenges
            WHERE expires_at < %s
            ORDER BY id
            LIMIT %s
        )
        """,
        (cutoff, capped(batch_size, CHALLENGE_LIMIT))
    )
    counts["challenges"] = cursor.rowcount

    execute_auth_statement(
        cursor,
        """
        DELETE FROM mfa_authenticators
        WHERE id IN (
            SELECT a.id
            FROM mfa_authenticators AS a
            WHERE a.enrollment_expires_at < %s
              AND NOT EXISTS (
                  SELECT 1
                  FROM mfa_authenticator_activations AS act
                  WHERE act.authenticator_id = a.id
              )
              AND NOT EXISTS (
                  SELECT 1
                  FROM mfa_totp_steps AS s
                  WHERE s.authenticator_id = a.id
              )
            ORDER BY a.id
            LIMIT %s
        )
        """,
        (cutoff, capped(batch_size, AUTHENTICATOR_LIMIT))
    )
    counts["pending_authenticators"] = cursor.rowcount

    execute_auth_statement(
        cursor,
        """
        DELETE FROM mfa_authenticators
        WHERE id IN (
            SELECT a.id
            FROM mfa_authenticators AS a
            JOIN mfa_authenticator_revocations AS r
              ON r.authenticator_id = a.id
            WHERE r.revoked_at < %s
              AND NOT EXISTS (
                  SELECT 1
                  FROM mfa_totp_steps AS s
                  WHERE s.authenticator_id = a.id
              )
            ORDER BY a.id
            LIMIT %s
        )
        """,
        (cutoff, capped(batch_size, AUTHENTICATOR_LIMIT))
    )
    counts["revoked_authenticators"] = cursor.rowcount

    execute_auth_statement(
        cursor,
        """
        DELETE FROM mfa_recovery_sets
        WHERE id IN (
            SELECT s.id
            FROM mfa_recovery_sets AS s
            JOIN mfa_recovery_set_revocations AS r
              ON r.set_id = s.id
            WHERE r.revoked_at < %s
            ORDER BY s.id
            LIMIT %s
        )
        """,
        (cutoff, capped(batch_size, RECOVERY_SET_LIMIT))
    )
    counts["revoked_recovery_sets"] = cursor.rowcount

    return counts
