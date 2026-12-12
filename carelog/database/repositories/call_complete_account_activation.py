from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def call_complete_account_activation(
    cursor: Cursor,
    process_token: bytes,
    authenticator_id: int,
    time_step: int,
    material_version: int,
    code_digests: list[bytes],
) -> int | None:

    # Used by the "activation" database capability (design 20.2.2). Calls the
    # SECURITY DEFINER function that verifies the RAW activation process token
    # inside the database and, in one statement after the locks, completes
    # the process once, makes the pending identity active, records the TOTP
    # step, activates the authenticator, stores the recovery codes, writes
    # the membership or the first platform permission and appends a
    # generation. The service verified the TOTP code and made the keyed code
    # digests before. The token is a bind parameter and never part of the SQL
    # text; the caller checked the transport first. The explicit casts choose
    # the one function signature.
    # Returns the id of the activated user, or None if anything gave no
    # evidence (refused: the function does not say why).
    execute_auth_statement(
        cursor,
        """
        SELECT carelog_definer.complete_account_activation(
            %s::bytea, %s::bigint, %s::bigint, %s::integer, %s::bytea[]
        )
        """,
        (process_token, authenticator_id, time_step, material_version, code_digests)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return result[0]
