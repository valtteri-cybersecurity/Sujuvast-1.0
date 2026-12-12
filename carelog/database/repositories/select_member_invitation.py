from psycopg import Cursor


def select_member_invitation(
    cursor: Cursor,
    organization_id: int,
    invitation_id: int
) -> dict | None:

    # Used by the application account. Reads ONE member invitation of ONE
    # organization with its derived status (see select_organization_invitations
    # for the meaning of the status values). An invitation of another
    # organization is not found.
    # Returns None if the invitation does not exist in this organization.
    cursor.execute(
        """
        SELECT i.id, i.email, i.role, i.issued_at, i.expires_at,
               CASE
                   WHEN EXISTS (
                       SELECT 1
                       FROM invitation_consumptions AS c
                       WHERE c.invitation_id = i.id
                         AND c.mode = 'acceptance'
                   ) OR EXISTS (
                       SELECT 1
                       FROM account_activations AS a
                       JOIN account_activation_completions AS done
                         ON done.activation_id = a.id
                       WHERE a.invitation_id = i.id
                   ) THEN 'accepted'
                   WHEN EXISTS (
                       SELECT 1
                       FROM invitation_revocations AS r
                       WHERE r.invitation_id = i.id
                   ) THEN 'revoked'
                   WHEN EXISTS (
                       SELECT 1
                       FROM invitation_consumptions AS c
                       WHERE c.invitation_id = i.id
                   ) THEN 'redeemed'
                   WHEN i.expires_at <= (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
                       THEN 'expired'
                   ELSE 'pending'
               END
        FROM invitations AS i
        WHERE i.id = %s
          AND i.organization_id = %s
          AND i.kind = 'member'
        """,
        (invitation_id, organization_id)
    )

    row = cursor.fetchone()

    if row is None:
        return None

    return {
        "id": row[0],
        "email": row[1],
        "role": row[2],
        "issued_at": row[3],
        "expires_at": row[4],
        "status": row[5],
    }
