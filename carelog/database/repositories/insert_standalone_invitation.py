from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def insert_standalone_invitation(
    cursor: Cursor,
    email: str,
    operator_reference: str,
    token_digest: bytes,
    lifetime_seconds: int,
) -> int:
    """Insert an operator-issued standalone invitation."""
    execute_auth_statement(
        cursor,
        """
        INSERT INTO invitations (
            kind, email, email_key, operator_reference, token_digest, expires_at
        )
        VALUES (
            'standalone', %s, lower(%s), %s, %s,
            (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
                + (%s::integer) * INTERVAL '1 second'
        )
        RETURNING id
        """,
        (email, email, operator_reference, token_digest, lifetime_seconds),
    )
    return cursor.fetchone()[0]
