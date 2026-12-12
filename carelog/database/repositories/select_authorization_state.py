from psycopg import Cursor


def select_authorization_state(
    cursor: Cursor,
    organization_id: int,
    user_id: int,
    session_id: int | None
) -> dict | None:

    # Used by the application account. Reads, in ONE statement and so from
    # one snapshot, everything that decides whether the user may act in the
    # organization: the account, the membership, the organization, the
    # current generation and, for a session, its state. Never a token digest,
    # an email or a name.
    # The session expiry is judged on a fresh reading of the database clock
    # (clock_timestamp(), SEC-V1-04D-R2B), taken after the fence lock of the
    # caller, not on the transaction start.
    # Returns None if the user does not exist.
    cursor.execute(
        """
        SELECT u.is_active,
               m.id,
               m.role,
               m.is_active,
               o.is_active,
               (
                   SELECT MAX(a.auth_generation)
                   FROM account_auth_state AS a
                   WHERE a.user_id = u.id
               ),
               s.id,
               s.auth_generation,
               s.expires_at > (pg_catalog.clock_timestamp() AT TIME ZONE 'UTC'),
               EXISTS (
                   SELECT 1
                   FROM session_revocations AS r
                   WHERE r.session_id = s.id
               )
        FROM users AS u
        LEFT JOIN organization_memberships AS m
          ON m.user_id = u.id
         AND m.organization_id = %s
        LEFT JOIN organizations AS o
          ON o.id = m.organization_id
        LEFT JOIN sessions AS s
          ON s.id = %s
         AND s.user_id = u.id
        WHERE u.id = %s
        """,
        (organization_id, session_id, user_id)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return {
        "user_is_active": result[0],
        "membership_id": result[1],
        "role": result[2],
        "membership_is_active": result[3],
        "organization_is_active": result[4],
        "current_generation": result[5],
        "session_id": result[6],
        "session_generation": result[7],
        "session_not_expired": result[8],
        "session_revoked": result[9],
    }
