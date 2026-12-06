from psycopg import Cursor


def select_organization_member(
    cursor: Cursor,
    organization_id: int,
    user_id: int
) -> dict | None:

    # One member of ONE organization: the account, the membership role and
    # both active flags. Returns None if the user is not a member of the
    # organization, so an account of another organization cannot be read.
    cursor.execute(
        """
        SELECT u.id, u.email, u.display_name, m.role,
               (m.is_active AND u.is_active), m.is_active, u.is_active
        FROM organization_memberships AS m
        JOIN users AS u
          ON u.id = m.user_id
        WHERE m.organization_id = %s
          AND m.user_id = %s
        """,
        (organization_id, user_id)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return {
        "id": result[0],
        "email": result[1],
        "display_name": result[2],
        "role": result[3],
        "is_active": result[4],
        "membership_is_active": result[5],
        "account_is_active": result[6],
    }
