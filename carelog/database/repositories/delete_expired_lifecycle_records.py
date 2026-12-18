from datetime import datetime

from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement

# F36 (Aurora DSQL): at most 3,000 changed rows per transaction, cascaded
# rows included until probe T-LIM-01 shows otherwise. Worst case rows per
# removed row with its cascaded markers:
#   activation process   6 (process, completion, up to 4 authenticator
#                          bindings: one active factor and at most
#                          MAX_PENDING_ENROLLMENTS = 3 pending ones once the
#                          MFA purge has removed the expired ones)
#   invitation           3 (invitation, consumption, revocation)
#   password reset       2 (reset, consumption)
#   step-up proof        2 (proof, consumption)
# The batch size can only lower these caps. One call: 300 + 300 + 300 + 300
# rows; with delete_expired_auth_records one cleanup round stays at 2,300.
ACTIVATION_LIMIT = 50
INVITATION_LIMIT = 100
PASSWORD_RESET_LIMIT = 150
STEP_UP_PROOF_LIMIT = 150


def capped(batch_size: int, cap: int) -> int:
    # The limit of one statement: the batch size, never above the cap.
    if batch_size < cap:
        return batch_size
    return cap


def delete_expired_lifecycle_records(
    cursor: Cursor,
    cutoff: datetime,
    batch_size: int
) -> dict:

    # Used by the "auth_maintenance" database capability.
    # Removes the account lifecycle records that expired before the cutoff, at
    # most batch_size rows of each kind: activation processes, invitations,
    # password resets and step-up proofs. The marker rows of a removed row go
    # with it (ON DELETE CASCADE). The activations are removed first, because
    # an invitation that an activation still refers to is not removed (the
    # foreign key is RESTRICT, and the statement skips it). A removed record
    # can never be used again: it was expired, and a restored backup is handled
    # by the restore procedure (every open invitation is revoked before
    # traffic is opened).
    # Returns the number of removed rows of each kind.
    counts = {}

    execute_auth_statement(
        cursor,
        """
        DELETE FROM account_activations
        WHERE id IN (
            SELECT id
            FROM account_activations
            WHERE expires_at < %s
            ORDER BY id
            LIMIT %s
        )
        """,
        (cutoff, capped(batch_size, ACTIVATION_LIMIT))
    )
    counts["account_activations"] = cursor.rowcount

    execute_auth_statement(
        cursor,
        """
        DELETE FROM invitations
        WHERE id IN (
            SELECT i.id
            FROM invitations AS i
            WHERE i.expires_at < %s
              AND NOT EXISTS (
                  SELECT 1
                  FROM account_activations AS a
                  WHERE a.invitation_id = i.id
              )
            ORDER BY i.id
            LIMIT %s
        )
        """,
        (cutoff, capped(batch_size, INVITATION_LIMIT))
    )
    counts["invitations"] = cursor.rowcount

    execute_auth_statement(
        cursor,
        """
        DELETE FROM password_resets
        WHERE id IN (
            SELECT id
            FROM password_resets
            WHERE expires_at < %s
            ORDER BY id
            LIMIT %s
        )
        """,
        (cutoff, capped(batch_size, PASSWORD_RESET_LIMIT))
    )
    counts["password_resets"] = cursor.rowcount

    execute_auth_statement(
        cursor,
        """
        DELETE FROM step_up_proofs
        WHERE id IN (
            SELECT id
            FROM step_up_proofs
            WHERE expires_at < %s
            ORDER BY id
            LIMIT %s
        )
        """,
        (cutoff, capped(batch_size, STEP_UP_PROOF_LIMIT))
    )
    counts["step_up_proofs"] = cursor.rowcount

    return counts
