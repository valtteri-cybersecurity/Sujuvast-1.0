from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def count_open_standalone_invitations_of_email(
    cursor: Cursor, email_key: str
) -> int:
    """Count open or active standalone invitations of one address."""
    execute_auth_statement(
        cursor,
        """
        SELECT COUNT(*)
        FROM invitations AS i
        WHERE i.kind = 'standalone'
          AND i.email_key = %s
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
                  JOIN users AS u ON u.id = a.user_id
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
        (email_key,),
    )
    return cursor.fetchone()[0]
