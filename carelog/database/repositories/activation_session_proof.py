"""Parameterized calls to the candidate's session-proof acceptance functions."""

from psycopg import Cursor

from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.database.repositories.auth_statement import execute_auth_statement


def call_accept_verified_invitation(
    cursor: Cursor,
    invitation_token: bytes,
    user_id: int,
    session_token: bytes,
    documents: tuple[str, str, str, str],
) -> int | None:
    # Used by the "activation" database capability (SEC-V1-04F-R03C, F-03).
    # The SECURITY DEFINER function verifies the RAW invitation token AND the
    # RAW session token inside the database, takes the locks of design 5.1,
    # consumes the member invitation for this identity and writes the
    # membership. The raw tokens are bind parameters, never part of the SQL
    # text and never logged; the caller checked the transport first. The user
    # comes from the SecurityContext of the request. The explicit casts choose
    # the one function signature. Returns the organization id, or None.
    execute_auth_statement(
        cursor,
        """
        SELECT carelog_definer.accept_documented_invitation(
            %s::bytea, %s::integer, %s::bytea, %s::text, %s::text, %s::text, %s::text
        )
        """,
        (invitation_token, user_id, session_token, *documents),
    )

    result = cursor.fetchone()

    if result is None or len(result) != 1:
        raise AuthStatementError(None)
    if result[0] is not None and (type(result[0]) is not int or result[0] < 1):
        raise AuthStatementError(None)

    return result[0]


def call_read_verified_acceptance(
    cursor: Cursor,
    invitation_token: bytes,
    user_id: int,
    session_token: bytes,
) -> int | None:
    # Used by the "activation" database capability (SEC-V1-04F-R03C, F-03).
    # The replay check of an acceptance: the SECURITY DEFINER function only
    # reads. It verifies the RAW invitation token and the RAW session token
    # inside the database with the same session conditions as the acceptance,
    # and nothing is written. The raw tokens are bind parameters, never part
    # of the SQL text and never logged; the caller checked the transport
    # first. Returns the organization id, or None for every other case.
    execute_auth_statement(
        cursor,
        """
        SELECT carelog_definer.read_verified_acceptance(
            %s::bytea, %s::integer, %s::bytea
        )
        """,
        (invitation_token, user_id, session_token)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return result[0]
