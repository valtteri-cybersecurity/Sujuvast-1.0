from psycopg import Cursor


def supersede_open_invitations(
    cursor: Cursor,
    organization_id: int,
    email_key: str,
    revoked_by_user_id: int
) -> int:

    # Used by the application account, in the transaction of an invitation
    # issue (after the organization row is locked). Every open invitation of
    # the same organization and email key gets a revocation marker with the
    # reason 'superseded', so at most one invitation per (organization, email
    # key) is open. An invitation that was consumed already is not touched. A
    # marker can never be removed.
    # Returns the number of invitations that were superseded.
    cursor.execute(
        """
        INSERT INTO invitation_revocations (
            invitation_id, reason, revoked_by_user_id
        )
        SELECT i.id, 'superseded', %s
        FROM invitations AS i
        WHERE i.organization_id = %s
          AND i.kind = 'member'
          AND i.email_key = %s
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
        (revoked_by_user_id, organization_id, email_key)
    )

    return cursor.rowcount
