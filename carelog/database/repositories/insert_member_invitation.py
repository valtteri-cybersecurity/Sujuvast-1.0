from psycopg import Cursor


def insert_member_invitation(
    cursor: Cursor,
    organization_id: int,
    email: str,
    role: str,
    invited_by_user_id: int,
    token_digest: bytes,
    lifetime_seconds: int
) -> int:

    # Used by the application account, in the transaction of an invitation
    # issue (after the organization row is locked and the admin is
    # authorized). The invitation is an offer of a membership: it is not an
    # identity. Only the digest of the token is stored. email_key is always
    # lower(email), the same function as the unique index of users, and the
    # CHECK constraints of v023 refuse any other combination. The expiry is
    # the database clock plus the lifetime, so the clock of the application
    # cannot make an invitation live longer. A token digest that exists
    # already is a database error and the whole transaction is rolled back.
    # Returns the id of the invitation.
    cursor.execute(
        """
        INSERT INTO invitations (
            kind, organization_id, email, email_key, role,
            invited_by_user_id, token_digest, expires_at
        )
        VALUES (
            'member', %s, %s, lower(%s), %s, %s, %s,
            (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
                + (%s::integer) * INTERVAL '1 second'
        )
        RETURNING id
        """,
        (
            organization_id,
            email,
            email,
            role,
            invited_by_user_id,
            token_digest,
            lifetime_seconds
        )
    )

    return cursor.fetchone()[0]
