from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def select_mfa_challenge_by_digest(
    cursor: Cursor,
    challenge_digest: bytes
) -> dict | None:

    # Used by the "auth" database capability (SELECT on the columns of
    # mfa_challenges, no wider privilege). Reads the stored row of ONE
    # challenge by the digest of its opaque token. The API layer builds the
    # password step result from this row, never from the request. The digest
    # and the row are never put into logs or responses.
    # Returns None if no challenge has this digest.
    execute_auth_statement(
        cursor,
        """
        SELECT id, user_id, purpose, challenge_digest, credential_id,
               credential_version, auth_generation, issued_at, expires_at
        FROM mfa_challenges
        WHERE challenge_digest = %s
        """,
        (challenge_digest,)
    )

    row = cursor.fetchone()

    if row is None:
        return None

    return {
        "id": row[0],
        "user_id": row[1],
        "purpose": row[2],
        "challenge_digest": bytes(row[3]),
        "credential_id": row[4],
        "credential_version": row[5],
        "auth_generation": row[6],
        "issued_at": row[7],
        "expires_at": row[8],
    }
