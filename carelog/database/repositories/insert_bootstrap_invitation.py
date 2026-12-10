from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def insert_bootstrap_invitation(
    cursor: Cursor,
    email: str,
    operator_reference: str,
    token_digest: bytes,
    lifetime_seconds: int
) -> int:

    # Used by the "operator" database capability, after the platform guard row
    # was written and the checks of the bootstrap were made. A bootstrap
    # invitation has no organization, no role and no inviting user: the
    # INSERT privilege of the operator covers only the columns below, and the
    # CHECK constraints of v023 refuse any other combination. The operator
    # reference is stored in the row. Only the digest of the token is stored.
    # The expiry is the database clock plus the lifetime.
    # Returns the id of the invitation.
    execute_auth_statement(
        cursor,
        """
        INSERT INTO invitations (
            kind, email, email_key, operator_reference, token_digest, expires_at
        )
        VALUES (
            'bootstrap', %s, lower(%s), %s, %s,
            (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
                + (%s::integer) * INTERVAL '1 second'
        )
        RETURNING id
        """,
        (email, email, operator_reference, token_digest, lifetime_seconds)
    )

    return cursor.fetchone()[0]
