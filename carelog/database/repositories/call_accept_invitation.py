from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def call_accept_invitation(
    cursor: Cursor,
    invitation_token: bytes,
    user_id: int,
    session_id: int,
) -> int | None:

    # Used by the "activation" database capability (design 20.2.3). Calls the
    # SECURITY DEFINER function that verifies the RAW invitation token inside
    # the database and, in one statement after the locks, consumes the member
    # invitation for this active identity and its current session and writes
    # the membership. The user and the session come from the SecurityContext
    # of the request, never from the request body. The token is a bind
    # parameter and never part of the SQL text; the caller checked the
    # transport first. The explicit casts choose the one function signature.
    # Returns the id of the organization, or None if refused.
    execute_auth_statement(
        cursor,
        """
        SELECT carelog_definer.accept_invitation(
            %s::bytea, %s::integer, %s::bigint
        )
        """,
        (invitation_token, user_id, session_id)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return result[0]
