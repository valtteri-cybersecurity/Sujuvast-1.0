from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def count_open_bootstrap_invitations(cursor: Cursor) -> int:

    # Used by the "operator" database capability, after the platform guard row
    # was written. Counts the bootstrap invitations that are still OPEN in the
    # wide sense of the bootstrap command: the bootstrap is not finished and
    # the invitation can still lead to the first platform permission. A new
    # bootstrap invitation is issued only if this is zero.
    #
    # An invitation is open if it is not revoked and one of these is true:
    #
    # 1. It is waiting: unexpired (database clock) and not consumed.
    # 2. It was redeemed and its activation process is still alive. A redeemed
    #    invitation is consumed, so a count of only the waiting invitations
    #    cannot see it, and a second bootstrap would be issued while the first
    #    person is still activating. The process is alive if it is unexpired
    #    (database clock), has no completion, the identity is still pending
    #    and the generation of the process is still the current one of the
    #    identity (a restart or a deactivation ends the process). The check of
    #    the credential version of select_account_activation is left out on
    #    purpose: the operator cannot read the version, and the version of a
    #    pending identity changes only together with its generation (the
    #    restart writes both in one transaction). Leaving a check out can only
    #    count MORE invitations (fail closed), and the process ends at its
    #    expiry or when the operator revokes the invitation.
    #
    # A completed activation is not counted here: it has granted the platform
    # permission, which the command checks separately.
    execute_auth_statement(
        cursor,
        """
        SELECT COUNT(*)
        FROM invitations AS i
        WHERE i.kind = 'bootstrap'
          AND NOT EXISTS (
              SELECT 1
              FROM invitation_revocations AS r
              WHERE r.invitation_id = i.id
          )
          AND (
              (
                  i.expires_at > (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
                  AND NOT EXISTS (
                      SELECT 1
                      FROM invitation_consumptions AS c
                      WHERE c.invitation_id = i.id
                  )
              )
              OR EXISTS (
                  SELECT 1
                  FROM account_activations AS a
                  JOIN users AS u
                    ON u.id = a.user_id
                  WHERE a.invitation_id = i.id
                    AND a.expires_at > (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
                    AND u.lifecycle_state = 'pending'
                    AND NOT EXISTS (
                        SELECT 1
                        FROM account_activation_completions AS done
                        WHERE done.activation_id = a.id
                    )
                    AND a.auth_generation = (
                        SELECT MAX(g.auth_generation)
                        FROM account_auth_state AS g
                        WHERE g.user_id = a.user_id
                    )
              )
          )
        """,
        ()
    )

    return cursor.fetchone()[0]
