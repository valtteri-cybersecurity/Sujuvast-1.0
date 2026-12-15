from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def select_account_activation(cursor: Cursor, process_digest: bytes) -> dict | None:

    # LEGACY (SEC-V1-04F-R03D): no production caller. The service reads the
    # process through the bounded definer function read_activation_process
    # (activation_bounded_reads.py) on the verifier connection, which
    # requires the raw token; the candidate removes every table privilege of
    # the activation login (finding F-05). Kept only for the existing
    # repository tests until F-R04. The original description:
    #
    # Used by the "activation" database capability. A NON-AUTHORITATIVE read of
    # an activation process by the digest of its token: it tells the service
    # which identity, invitation and organization the process belongs to, so
    # the service can take the right locks first, and whether the process is
    # still usable now. is_open is true if the process is unexpired (a fresh
    # reading of the database clock, SEC-V1-04D-R2B, as in v024), has no
    # completion, the generation and the credential version are the current
    # ones, the identity is pending, the invitation is not
    # revoked and, for a member invitation, its inviter is still an active
    # admin member of the organization with an active account. The decision is
    # made again by carelog_definer.complete_account_activation (v024) in
    # one snapshot. It returns no token digest and no verifier.
    # Returns None for an unknown digest.
    execute_auth_statement(
        cursor,
        """
        SELECT a.id, a.user_id, a.invitation_id, a.auth_generation,
               a.credential_id, a.credential_version, a.expires_at,
               i.kind, i.organization_id, i.operator_reference, i.role,
               (
                   a.expires_at > (pg_catalog.clock_timestamp() AT TIME ZONE 'UTC')
                   AND NOT EXISTS (
                       SELECT 1
                       FROM account_activation_completions AS done
                       WHERE done.activation_id = a.id
                   )
                   AND a.auth_generation = (
                       SELECT MAX(g.auth_generation)
                       FROM account_auth_state AS g
                       WHERE g.user_id = a.user_id
                   )
                   AND EXISTS (
                       SELECT 1
                       FROM password_credentials AS c
                       WHERE c.id = a.credential_id
                         AND c.user_id = a.user_id
                         AND c.version = a.credential_version
                   )
                   AND EXISTS (
                       SELECT 1
                       FROM users AS u
                       WHERE u.id = a.user_id
                         AND u.lifecycle_state = 'pending'
                   )
                   AND NOT EXISTS (
                       SELECT 1
                       FROM invitation_revocations AS r
                       WHERE r.invitation_id = a.invitation_id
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
        FROM account_activations AS a
        JOIN invitations AS i
          ON i.id = a.invitation_id
        WHERE a.process_digest = %s
        """,
        (process_digest,)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return {
        "id": result[0],
        "user_id": result[1],
        "invitation_id": result[2],
        "auth_generation": result[3],
        "credential_id": result[4],
        "credential_version": result[5],
        "expires_at": result[6],
        "kind": result[7],
        "organization_id": result[8],
        "operator_reference": result[9],
        "role": result[10],
        "is_open": result[11],
    }
