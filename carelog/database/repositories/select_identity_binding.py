from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def select_identity_binding(
    cursor: Cursor,
    issuer: str,
    subject: str
) -> dict | None:

    # Used by the "identity" database capability.
    # Reads, in ONE statement, the binding of an external identity (issuer and
    # subject) to an internal user, the active flag of that user and the number
    # of LINKED identities that the user has at the same issuer. The lookup is
    # an exact match on issuer and subject: no email, name or other attribute
    # of the provider is read or compared.
    # Returns None if the issuer and subject are bound to no user.
    execute_auth_statement(
        cursor,
        """
        SELECT e.id,
               e.user_id,
               e.state,
               e.version,
               e.verified_at,
               u.is_active,
               (
                   SELECT COUNT(*)
                   FROM external_identities AS other
                   WHERE other.user_id = e.user_id
                     AND other.issuer = e.issuer
                     AND other.state = 'linked'
               )
        FROM external_identities AS e
        JOIN users AS u
          ON u.id = e.user_id
        WHERE e.issuer = %s
          AND e.subject = %s
        """,
        (issuer, subject)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return {
        "id": result[0],
        "user_id": result[1],
        "state": result[2],
        "version": result[3],
        "verified_at": result[4],
        "user_is_active": result[5],
        "linked_at_issuer": result[6],
    }
