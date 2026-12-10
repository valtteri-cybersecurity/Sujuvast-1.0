from psycopg import Cursor


def select_organization_invitations(
    cursor: Cursor,
    organization_id: int
) -> list[dict]:

    # Used by the application account. Lists the member invitations of ONE
    # organization, newest first, with the status that the database clock
    # gives now. The status is derived, never stored: accepted (accepted by an
    # existing account or the activation was completed), revoked (including
    # superseded), redeemed (consumed, activation not completed), expired,
    # or pending. It returns no token digest and nothing about the identity
    # behind the email address.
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
        WHERE i.organization_id = %s
          AND i.kind = 'member'
        ORDER BY i.id DESC
        """,
        (organization_id,)
    )

    invitations = []

    for row in cursor.fetchall():
        invitations.append({
            "id": row[0],
            "email": row[1],
            "role": row[2],
            "issued_at": row[3],
            "expires_at": row[4],
            "status": row[5],
        })

    return invitations
