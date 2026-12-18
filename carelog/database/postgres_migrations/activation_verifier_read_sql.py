"""Pinned SQL contract for the bounded reads of the activation verifier candidate.

SEC-V1-04F-R03D, finding F-05: the activation login held direct SELECT
privileges on users, invitations, memberships and the activation processes of
every organization, only for three NON-AUTHORITATIVE pre-reads of
carelog/security/account_activation.py. Those pre-reads move behind the two
SECURITY DEFINER functions below. Each one requires the RAW 32-byte token,
computes its purpose-bound digest inside the database (a stored digest never
works as an argument), returns only what the service needs and returns NULL
for every unknown token. Both are reads: one SELECT, no lock and no write, on
one fresh clock_timestamp() reading. The deciding functions judge again.

Minimal disclosure (SEC-V1-04F-R03D, R03D-R1 and R03D-R2): the summary always
returns kind and is_open. organization_is_active is NULL unless the invitation
is open. organization_name, role, expires_at and account_is_active are NULL
unless the invitation is open and it is a bootstrap invitation or its
organization is active. The process read always returns is_open; user_id is
NULL unless the process is open. All seven and both keys are always present.
"""

# The hex constants are the prefixes of the token digest:
# "carelog-token-v1" 0x00 <purpose> 0x00 (see carelog/security/tokens.py).
# 636172656c6f672d746f6b656e2d763100696e7669746174696f6e00 = "invitation"
# 636172656c6f672d746f6b656e2d76310061637469766174696f6e00 = "activation"

INVITATION_SUMMARY_BODY = """
    -- What the holder of a RAW invitation token may see (SEC-V1-04F-R03D).
    -- Not authoritative: no lock, no write, one statement and one snapshot
    -- on one fresh clock_timestamp() reading. No id, no address, no
    -- operator reference, no inviter and no digest leaves this function.
    -- Minimal disclosure: kind and is_open always; organization_is_active
    -- only for an open invitation; organization_name, role, expires_at and
    -- account_is_active only for an open invitation that is usable (a
    -- bootstrap invitation, or a member invitation of an active
    -- organization). Every other value is NULL.
    WITH clock AS MATERIALIZED (
        SELECT pg_catalog.clock_timestamp() AS now_tz
    ),
    found AS MATERIALIZED (
        SELECT
            i.kind,
            i.role,
            i.expires_at,
            i.email_key,
            o.is_active AS organization_is_active,
            o.name AS organization_name,
            -- Unexpired, not revoked, not consumed and, for a member
            -- invitation, the inviter is still an active admin member with
            -- an active account.
            (
                i.expires_at > (clk.now_tz AT TIME ZONE 'UTC')
                AND NOT EXISTS (
                    SELECT 1
                    FROM public.invitation_revocations AS r
                    WHERE r.invitation_id = i.id
                )
                AND NOT EXISTS (
                    SELECT 1
                    FROM public.invitation_consumptions AS c
                    WHERE c.invitation_id = i.id
                )
                AND (
                    i.kind = 'bootstrap'
                    OR EXISTS (
                        SELECT 1
                        FROM public.organization_memberships AS m
                        JOIN public.users AS inviter
                          ON inviter.id = m.user_id
                        WHERE m.organization_id = i.organization_id
                          AND m.user_id = i.invited_by_user_id
                          AND m.role = 'admin'
                          AND m.is_active
                          AND inviter.is_active
                    )
                )
            ) AS is_open
        FROM public.invitations AS i
        CROSS JOIN clock AS clk
        LEFT JOIN public.organizations AS o
          ON o.id = i.organization_id
        WHERE i.token_digest = pg_catalog.sha256(
                  pg_catalog.decode('636172656c6f672d746f6b656e2d763100696e7669746174696f6e00', 'hex')
                  || p_invitation_token)
          AND pg_catalog.octet_length(p_invitation_token) = 32
    ),
    judged AS MATERIALIZED (
        SELECT
            f.kind,
            f.role,
            f.expires_at,
            f.email_key,
            f.organization_is_active,
            f.organization_name,
            f.is_open,
            -- Usable: open and a bootstrap invitation or a member invitation
            -- of an active organization.
            (
                f.is_open
                AND (f.kind = 'bootstrap' OR f.organization_is_active IS TRUE)
            ) AS is_usable
        FROM found AS f
    )
    SELECT pg_catalog.jsonb_build_object(
        'kind', j.kind,
        'is_open', j.is_open,
        'organization_is_active', CASE WHEN j.is_open THEN j.organization_is_active END,
        'organization_name', CASE WHEN j.is_usable THEN j.organization_name END,
        'role', CASE WHEN j.is_usable THEN j.role END,
        'expires_at', CASE WHEN j.is_usable THEN j.expires_at END,
        -- Only whether the invited address has an ACTIVE identity.
        'account_is_active', CASE WHEN j.is_usable THEN EXISTS (
            SELECT 1
            FROM public.users AS u
            WHERE pg_catalog.lower(u.email) = pg_catalog.lower(j.email_key)
              AND u.lifecycle_state = 'active'
        ) END
    )
    FROM judged AS j;
"""

ACTIVATION_PROCESS_BODY = """
    -- The identity and the state of the process of a RAW activation token
    -- (SEC-V1-04F-R03D). Not authoritative: no lock, no write, one statement
    -- and one snapshot on one fresh clock_timestamp() reading.
    -- Minimal disclosure: is_open always; user_id only for an open process,
    -- NULL otherwise.
    WITH clock AS MATERIALIZED (
        SELECT pg_catalog.clock_timestamp() AS now_tz
    ),
    found AS MATERIALIZED (
        SELECT
            a.user_id,
            -- Unexpired, not completed, the current generation and
            -- credential version, a pending identity, the invitation not
            -- revoked and, for a member invitation, the inviter still an
            -- active admin member with an active account.
            (
                a.expires_at > (clk.now_tz AT TIME ZONE 'UTC')
                AND NOT EXISTS (
                    SELECT 1
                    FROM public.account_activation_completions AS done
                    WHERE done.activation_id = a.id
                )
                AND a.auth_generation = (
                    SELECT MAX(g.auth_generation)
                    FROM public.account_auth_state AS g
                    WHERE g.user_id = a.user_id
                )
                AND EXISTS (
                    SELECT 1
                    FROM public.password_credentials AS c
                    WHERE c.id = a.credential_id
                      AND c.user_id = a.user_id
                      AND c.version = a.credential_version
                )
                AND EXISTS (
                    SELECT 1
                    FROM public.users AS u
                    WHERE u.id = a.user_id
                      AND u.lifecycle_state = 'pending'
                )
                AND NOT EXISTS (
                    SELECT 1
                    FROM public.invitation_revocations AS r
                    WHERE r.invitation_id = a.invitation_id
                )
                AND (
                    i.kind = 'bootstrap'
                    OR EXISTS (
                        SELECT 1
                        FROM public.organization_memberships AS m
                        JOIN public.users AS inviter
                          ON inviter.id = m.user_id
                        WHERE m.organization_id = i.organization_id
                          AND m.user_id = i.invited_by_user_id
                          AND m.role = 'admin'
                          AND m.is_active
                          AND inviter.is_active
                    )
                )
            ) AS is_open
        FROM public.account_activations AS a
        CROSS JOIN clock AS clk
        JOIN public.invitations AS i
          ON i.id = a.invitation_id
        WHERE a.process_digest = pg_catalog.sha256(
                  pg_catalog.decode('636172656c6f672d746f6b656e2d76310061637469766174696f6e00', 'hex')
                  || p_process_token)
          AND pg_catalog.octet_length(p_process_token) = 32
    )
    SELECT pg_catalog.jsonb_build_object(
        'user_id', CASE WHEN f.is_open THEN f.user_id END,
        'is_open', f.is_open
    )
    FROM found AS f;
"""

DEFINITIONS = (
    (
        "read_invitation_summary",
        (("p_invitation_token", "bytea"),),
        "bytea",
        "jsonb",
        INVITATION_SUMMARY_BODY,
    ),
    (
        "read_activation_process",
        (("p_process_token", "bytea"),),
        "bytea",
        "jsonb",
        ACTIVATION_PROCESS_BODY,
    ),
)

FUNCTIONS = ()
for _name, _parameters, _arguments, _result, _definition_body in DEFINITIONS:
    FUNCTIONS += ((_name, _arguments),)

EXPECTED_FUNCTIONS = {
    "read_invitation_summary": (
        "bytea", "jsonb",
        "9e100da5f1f80aa2b04f4a549e4f2962e207f36e9050000bf8328bfc9fa1b309",
    ),
    "read_activation_process": (
        "bytea", "jsonb",
        "19b7af7db105c74f438ad596a4054f5f7bfc84cee79f2cb9355e5573a02290cf",
    ),
}

# The organization name is part of the summary. No other definer function
# read it before, so DEFINER_PRIVILEGES does not grant it. Every other column
# of both bodies is already in DEFINER_PRIVILEGES.
ADDITIONAL_PRIVILEGES = {
    "organizations": {
        "SELECT": ("name",),
    },
}
