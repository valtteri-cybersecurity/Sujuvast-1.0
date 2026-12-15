from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def select_standalone_invitation(
    cursor: Cursor, invitation_id: int
) -> dict | None:
    """Read operator-safe status data of one standalone invitation."""
    execute_auth_statement(
        cursor,
        """
        SELECT i.id,
               i.email,
               i.expires_at,
               i.expires_at <= (clock_timestamp() AT TIME ZONE 'UTC'),
               EXISTS (
                   SELECT 1
                   FROM invitation_revocations AS r
                   WHERE r.invitation_id = i.id
               ),
               EXISTS (
                   SELECT 1
                   FROM account_activations AS a
                   JOIN account_activation_completions AS done
                     ON done.activation_id = a.id
                   WHERE a.invitation_id = i.id
               )
        FROM invitations AS i
        WHERE i.id = %s
          AND i.kind = 'standalone'
        """,
        (invitation_id,),
    )
    result = cursor.fetchone()
    if result is None:
        return None
    return {
        "id": result[0],
        "email": result[1],
        "expires_at": result[2],
        "is_expired": result[3],
        "is_revoked": result[4],
        "is_completed": result[5],
    }
