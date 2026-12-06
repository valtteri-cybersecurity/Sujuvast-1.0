from psycopg import Cursor


def lock_membership_fence(cursor: Cursor, organization_id: int, user_id: int) -> bool:

    # Used by the application account in every protected write (SEC-18).
    # Writes the fence row of one membership. PostgreSQL holds the row lock
    # until the transaction ends, so a change of the security state that
    # writes the same row waits for this write, and this write waits for a
    # change that is already running. Aurora DSQL reports the same write
    # conflict at commit (SQLSTATE 40001). The state is read only AFTER this
    # statement (see carelog/services/authorization.py).
    # Returns False if the user has no membership in the organization.
    cursor.execute(
        """
        UPDATE organization_memberships
        SET fence_version = fence_version + 1
        WHERE organization_id = %s
          AND user_id = %s
        """,
        (organization_id, user_id)
    )

    return cursor.rowcount == 1
