from psycopg import Cursor

from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.database.repositories.auth_statement import execute_auth_statement


def call_redeem_invitation(
    cursor: Cursor,
    invitation_token: bytes,
    display_name: str,
    verifier: str,
    process_digest: bytes,
    lifetime_seconds: int,
    documents: tuple[str, str, str, str],
) -> int | None:

    # Used by the activation verifier (design 20.2.1). Calls the
    # SECURITY DEFINER function that verifies the RAW invitation token inside
    # the database, creates or restarts the pending identity, consumes the
    # invitation, records both acknowledgements, writes the credential and inserts the activation process,
    # all in one statement after the locks. The token is a bind parameter and
    # never part of the SQL text; the caller checked the transport first
    # (carelog/security/token_transport.py). The explicit casts choose the one
    # function signature, so the overload resolution never guesses.
    # Returns the id of the activation process, or None if the invitation or
    # the identity gave no evidence (refused). A lost race raises
    # AuthStatementError with SQLSTATE 23505.
    execute_auth_statement(
        cursor,
        """
        SELECT carelog_definer.redeem_documented_invitation(
            %s::bytea, %s::text, %s::text, %s::bytea, %s::integer,
            %s::text, %s::text, %s::text, %s::text
        )
        """,
        (invitation_token, display_name, verifier, process_digest, lifetime_seconds, *documents),
    )

    result = cursor.fetchone()

    if result is None or len(result) != 1:
        raise AuthStatementError(None)
    if result[0] is not None and (type(result[0]) is not int or result[0] < 1):
        # A mismatched deployment pin (-1) must roll back, never issue a cookie.
        raise AuthStatementError(None)

    return result[0]
