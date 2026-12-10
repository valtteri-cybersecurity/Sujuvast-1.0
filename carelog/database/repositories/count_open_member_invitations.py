from psycopg import Cursor


def count_open_member_invitations(cursor: Cursor, organization_id: int) -> int:

    # Used by the application account, in the transaction of an invitation
    # issue (after the organization row is locked), to enforce the cap of open
    # invitations of one organization. An invitation is open if it is
    # unexpired (database clock), not revoked and not consumed. The
    # organization lock makes the count and the insert one serial step.
    cursor.execute(
        """
        SELECT COUNT(*)
        FROM invitations AS i
        WHERE i.organization_id = %s
          AND i.kind = 'member'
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
        """,
        (organization_id,)
    )

    return cursor.fetchone()[0]
