from psycopg import Cursor


def count_recent_provisioning_requests(
    cursor: Cursor,
    requested_by_user_id: int,
    window_seconds: int
) -> int:

    # Used by the application account, in the transaction that provisions an
    # organization (after the account fence of the founder was written, so
    # concurrent requests of one founder run one after the other). Counts the
    # requests of the founder in the last window_seconds, counted from the
    # database clock. The quota is checked against this number.
    cursor.execute(
        """
        SELECT COUNT(*)
        FROM organization_provisioning_requests
        WHERE requested_by_user_id = %s
          AND created_at > (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
                           - (%s::integer) * INTERVAL '1 second'
        """,
        (requested_by_user_id, window_seconds)
    )

    return cursor.fetchone()[0]
