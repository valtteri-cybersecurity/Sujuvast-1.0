from uuid import UUID

from psycopg import Cursor


def select_provisioning_request(
    cursor: Cursor,
    requested_by_user_id: int,
    request_key: UUID
) -> dict | None:

    # Used by the application account, in the transaction that provisions an
    # organization (after the account fence was written), for the replay
    # check: the same founder and request key with the same digest return the
    # stored organization id, a different digest is refused. A request key of
    # another founder is never found.
    # Returns None if the founder has no request with this key.
    cursor.execute(
        """
        SELECT id, request_digest, organization_id, created_at
        FROM organization_provisioning_requests
        WHERE requested_by_user_id = %s
          AND request_key = %s
        """,
        (requested_by_user_id, request_key)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return {
        "id": result[0],
        "request_digest": bytes(result[1]),
        "organization_id": result[2],
        "created_at": result[3],
    }
