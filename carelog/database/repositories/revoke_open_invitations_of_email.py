from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def revoke_open_invitations_of_email(
    cursor: Cursor,
    email_key: str,
    operator_reference: str
) -> int:

    # Used by the "operator" database capability when an account is
    # deactivated (L5). Every open invitation to the email address, of any
    # organization and of any kind, gets a revocation marker with the reason
    # 'revoked', so the address cannot be used to come back. An invitation
    # that was consumed already is not touched: its account is not pending
    # any more, or the activation refuses it. The caller wrote the platform
    # guard row first (the invitations without an organization are
    # serialized on it).
    # Returns the number of invitations that were revoked.
    execute_auth_statement(
        cursor,
        """
        INSERT INTO invitation_revocations (
            invitation_id, reason, operator_reference
        )
        SELECT i.id, 'revoked', %s
        FROM invitations AS i
        WHERE i.email_key = %s
          AND i.expires_at > (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
          AND NOT EXISTS (
              SELECT 1
              FROM invitation_revocations AS r
              WHERE r.invitation_id = i.id
          )
          AND NOT EXISTS (
              SELECT 1
              FROM invitation_consumptions AS c
              WHERE c.invitation_id = i.id
          )
        ON CONFLICT DO NOTHING
        """,
        (operator_reference, email_key)
    )

    return cursor.rowcount
