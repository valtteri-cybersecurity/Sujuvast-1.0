from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def select_invitation_acceptance(
    cursor: Cursor,
    token_digest: bytes,
    user_id: int
) -> int | None:

    # LEGACY (SEC-V1-04F-R03C): no production caller. This read checks no
    # session, so the service answers a replay through
    # call_read_verified_acceptance instead (finding F-03). Kept only for
    # the existing repository tests until F-R04. The original description:
    #
    # Used by the "activation" database capability. The replay check of an
    # invitation acceptance (design section 5.6): the invitation with this
    # digest was accepted by exactly this account, and the account still has
    # an active membership in its organization. Nothing is written.
    # Returns the id of the organization, or None for every other case.
    execute_auth_statement(
        cursor,
        """
        SELECT i.organization_id
        FROM invitations AS i
        JOIN invitation_consumptions AS c
          ON c.invitation_id = i.id
        JOIN organization_memberships AS m
          ON m.organization_id = i.organization_id
         AND m.user_id = c.user_id
        WHERE i.token_digest = %s
          AND c.mode = 'acceptance'
          AND c.user_id = %s
          AND m.is_active
        """,
        (token_digest, user_id)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return result[0]
