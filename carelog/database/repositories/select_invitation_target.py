from psycopg import Cursor


def select_invitation_target(
    cursor: Cursor,
    organization_id: int,
    email_key: str
) -> dict | None:

    # Used by the application account, in the transaction of an invitation
    # issue, after the organization row is locked. Finds the identity of an
    # email address (compared without letter case like the unique index of
    # users) and its membership in THIS organization. It returns ids and
    # flags only: no name, no email and no data of another organization. The
    # caller keeps "an identity exists" in a local variable only, so that the
    # response to the inviter is the same in every case.
    # Returns None if no identity has the address.
    cursor.execute(
        """
        SELECT u.id, u.is_active, m.id, m.is_active
        FROM users AS u
        LEFT JOIN organization_memberships AS m
          ON m.user_id = u.id
         AND m.organization_id = %s
        WHERE lower(u.email) = lower(%s)
        """,
        (organization_id, email_key)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return {
        "user_id": result[0],
        "user_is_active": result[1],
        "membership_id": result[2],
        "membership_is_active": result[3],
    }
