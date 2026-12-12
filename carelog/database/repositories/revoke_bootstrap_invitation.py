from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def revoke_bootstrap_invitation(
    cursor: Cursor,
    invitation_id: int,
    operator_reference: str
) -> bool:

    # Used by the "operator" database capability, after the platform guard row
    # was written (it serializes this with the completion of a bootstrap
    # activation, which writes the same row). ONE statement adds the
    # revocation marker of a bootstrap invitation if it is not revoked yet and
    # no activation of it was completed. A completed invitation can never be
    # revoked.
    # Returns False if the invitation does not exist, is not a bootstrap
    # invitation, or a guard failed.
    execute_auth_statement(
        cursor,
        """
        INSERT INTO invitation_revocations (
            invitation_id, reason, operator_reference
        )
        SELECT i.id, 'revoked', %s
        FROM invitations AS i
        WHERE i.id = %s
          AND i.kind = 'bootstrap'
          AND NOT EXISTS (
              SELECT 1
              FROM invitation_revocations AS r
              WHERE r.invitation_id = i.id
          )
          AND NOT EXISTS (
              SELECT 1
              FROM account_activations AS a
              JOIN account_activation_completions AS done
                ON done.activation_id = a.id
              WHERE a.invitation_id = i.id
          )
        ON CONFLICT DO NOTHING
        RETURNING invitation_id
        """,
        (operator_reference, invitation_id)
    )

    return cursor.fetchone() is not None
