from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def call_accept_invitation(
    cursor: Cursor,
    invitation_token: bytes,
    user_id: int,
    session_digest: bytes,
) -> int | None:

    # LEGACY (SEC-V1-04F-R03C): no production caller. The v024 function below
    # accepts the STORED session digest as the proof (finding F-03); the
    # service uses activation_session_proof.py instead, and the candidate
    # revokes this function from every runtime role. Kept only for the tests
    # of the unchanged v024 body until F-R04. The original description:
    #
    # Used by the "activation" database capability (design 20.2.3). Calls the
    # SECURITY DEFINER function that verifies the RAW invitation token inside
    # the database and, in one statement after the locks, consumes the member
    # invitation for this active identity and its current session and writes
    # the membership. The user and the session digest come from the
    # SecurityContext of the request, never from the request body. The session
    # digest is the purpose-bound digest of the validated session token: the
    # proof of the session (SEC-V1-04F, F-03), never logged. The token and the
    # digest are bind parameters and never part of the SQL text; the caller
    # checked the transport first. The explicit casts choose the one function
    # signature. Returns the id of the organization, or None if refused.
    execute_auth_statement(
        cursor,
        """
        SELECT carelog_definer.accept_invitation(
            %s::bytea, %s::integer, %s::bytea
        )
        """,
        (invitation_token, user_id, session_digest)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return result[0]
