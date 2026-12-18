from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def revoke_standalone_invitation(
    cursor: Cursor, invitation_id: int, operator_reference: str
) -> bool:
    """Revoke one standalone invitation before activation completion."""
    execute_auth_statement(
        cursor,
        """
        INSERT INTO invitation_revocations (
            invitation_id, reason, operator_reference
        )
        SELECT i.id, 'revoked', %s
        FROM invitations AS i
        WHERE i.id = %s
          AND i.kind = 'standalone'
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
        (operator_reference, invitation_id),
    )
    return cursor.fetchone() is not None
