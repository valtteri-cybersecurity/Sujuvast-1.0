from uuid import UUID

from psycopg import Cursor


def insert_provisioning_request(
    cursor: Cursor,
    requested_by_user_id: int,
    request_key: UUID,
    request_digest: bytes,
    organization_id: int
) -> int:

    # Used by the application account, in the transaction that provisions an
    # organization (after the organization and the founder's membership were
    # inserted). The row is the replay key of the founder: the unique
    # constraint on (user, request key) lets one request key be used once per
    # founder. The founder is the user of the validated security context,
    # never a value from the request. Only the digest of the request (name and
    # industry) is stored.
    # Returns the id of the request row.
    cursor.execute(
        """
        INSERT INTO organization_provisioning_requests (
            requested_by_user_id, request_key, request_digest, organization_id
        )
        VALUES (%s, %s, %s, %s)
        RETURNING id
        """,
        (requested_by_user_id, request_key, request_digest, organization_id)
    )

    return cursor.fetchone()[0]
