from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def revoke_all_open_invitations(
    cursor: Cursor,
    operator_reference: str
) -> int:

    # Used by the "operator" database capability, after a database restore
    # (the quarantine command). Every open invitation of every kind gets a
    # revocation marker with the reason 'restored', so no invitation issued
    # before the restore point can be used. An invitation that was consumed
    # already is not touched.
    # Returns the number of invitations that were revoked.
    execute_auth_statement(
        cursor,
        """
        INSERT INTO invitation_revocations (
            invitation_id, reason, operator_reference
        )
        SELECT i.id, 'restored', %s
        FROM invitations AS i
        WHERE i.expires_at > (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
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
        (operator_reference,)
    )

    return cursor.rowcount
