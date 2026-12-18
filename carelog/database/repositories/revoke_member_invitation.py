from psycopg import Cursor


def revoke_member_invitation(
    cursor: Cursor,
    organization_id: int,
    invitation_id: int,
    revoked_by_user_id: int
) -> bool:

    # Used by the application account, in the transaction of an invitation
    # revocation (after the organization row is locked and the admin is
    # authorized). ONE statement adds the revocation marker of a member
    # invitation of THIS organization if all of these hold: it is not revoked
    # yet, it was not accepted by an existing account, and no activation of it
    # was completed. A revoked invitation can never be accepted or completed,
    # and an accepted or completed one can never be revoked, so the two
    # outcomes never both happen (the organization lock serializes this with
    # the acceptance, which locks the same row).
    # Returns False if the invitation does not exist in this organization or
    # a guard failed. The caller answers the same way in every case.
    cursor.execute(
        """
        INSERT INTO invitation_revocations (
            invitation_id, reason, revoked_by_user_id
        )
        SELECT i.id, 'revoked', %s
        FROM invitations AS i
        WHERE i.id = %s
          AND i.kind = 'member'
          AND i.organization_id = %s
          AND NOT EXISTS (
              SELECT 1
              FROM invitation_revocations AS r
              WHERE r.invitation_id = i.id
          )
          AND NOT EXISTS (
              SELECT 1
              FROM invitation_consumptions AS c
              WHERE c.invitation_id = i.id
                AND c.mode = 'acceptance'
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
        (revoked_by_user_id, invitation_id, organization_id)
    )

    return cursor.fetchone() is not None
