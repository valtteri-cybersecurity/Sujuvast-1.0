from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def select_invitation_by_digest(cursor: Cursor, token_digest: bytes) -> dict | None:

    # LEGACY (SEC-V1-04F-R03D): no production caller. The service reads the
    # invitation through the bounded definer function read_invitation_summary
    # (activation_bounded_reads.py), which requires the raw token; the
    # candidate removes every table privilege of the activation login
    # (finding F-05). Kept only for the existing repository tests until
    # F-R04. The original description:
    #
    # Used by the "activation" database capability. A NON-AUTHORITATIVE read:
    # it tells the service which kind of invitation and which organization a
    # token belongs to, and lets it refuse early without sending the raw
    # token. The decision is made later inside a definer function of
    # carelog_definer (v024), after its locks, in one snapshot.
    # is_open is true if the invitation is unexpired (database clock), not
    # revoked, not consumed and, for a member invitation, its inviter is still
    # an active admin member of the organization with an active account. It
    # returns the id, the kind, the organization
    # (with its name and active flag), the email key, the role and the
    # operator reference, never the token digest.
    # Returns None for an unknown digest.
    execute_auth_statement(
        cursor,
        """
        SELECT i.id, i.kind, i.organization_id, o.name, o.is_active,
               i.email_key, i.role, i.operator_reference, i.expires_at,
               (
                   i.expires_at > (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
                   AND NOT EXISTS (
                       SELECT 1
                       FROM invitation_revocations AS r
                       WHERE r.invitation_id = i.id
                   )
                   AND NOT EXISTS (
                       SELECT 1
                       FROM invitation_consumptions AS c
                       WHERE c.invitation_id = i.id
                   )
                   AND (
                       i.kind IN ('bootstrap', 'standalone')
                       OR EXISTS (
                           SELECT 1
                           FROM organization_memberships AS m
                           JOIN users AS inviter
                             ON inviter.id = m.user_id
                           WHERE m.organization_id = i.organization_id
                             AND m.user_id = i.invited_by_user_id
                             AND m.role = 'admin'
                             AND m.is_active
                             AND inviter.is_active
                       )
                   )
               )
        FROM invitations AS i
        LEFT JOIN organizations AS o
          ON o.id = i.organization_id
        WHERE i.token_digest = %s
        """,
        (token_digest,)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return {
        "id": result[0],
        "kind": result[1],
        "organization_id": result[2],
        "organization_name": result[3],
        "organization_is_active": result[4],
        "email_key": result[5],
        "role": result[6],
        "operator_reference": result[7],
        "expires_at": result[8],
        "is_open": result[9],
    }
