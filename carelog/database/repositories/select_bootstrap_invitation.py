from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def select_bootstrap_invitation(
    cursor: Cursor,
    invitation_id: int
) -> dict | None:

    # Used by the "operator" database capability. Reads ONE bootstrap
    # invitation: its expiry (database clock value) and whether it was revoked
    # or its activation was completed. It never reads the token digest. The
    # operator command that issues the invitation uses the expiry for the text
    # of the notification, and the command that revokes it uses the flags to
    # tell an unknown id and a completed invitation from one that was revoked
    # before.
    # Returns None if the invitation does not exist or is not a bootstrap
    # invitation.
    execute_auth_statement(
        cursor,
        """
        SELECT i.id,
               i.email,
               i.expires_at,
               i.expires_at <= (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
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
          AND i.kind = 'bootstrap'
        """,
        (invitation_id,)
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
