# Why this migration exists (SEC-V1-04, docs/security/account-lifecycle.md,
# section 20): the "activation" runtime capability could write the evidence
# of an activation itself (a process row, a completion marker, a credential,
# a factor, a membership, a platform permission) and move any pending
# account to active with a plain UPDATE. A compromised activation runtime
# could therefore forge an activation without a valid invitation token.
#
# This migration adds three SECURITY DEFINER functions in their own schema
# carelog_definer. Each function takes the RAW token (32 bytes) as a bind
# parameter, computes its purpose-bound digest inside the database (the same
# bytes as carelog.security.tokens.hash_token), and makes the decision and
# every write in ONE statement and one snapshot, after the locks of design
# 5.1 were taken in their order. The activation capability keeps only reads
# and EXECUTE on these functions (postgres_permissions.py). Its former INSERT
# of an inert pending users row was revoked in SEC-V1-04D-R1B; the adoption
# below still handles an inert row left by an older installation.
#
# Guard first (SEC-V1-04D-R1, findings F-04D-1 and F-04D-2): all three
# functions write the platform guard as their FIRST statement, redeem for
# both kinds of invitation, accept for a member invitation and complete for
# every process. Every change that can turn their evidence false writes a
# row that the call also writes before its decision (the guard, the
# organization row or the account fence). In READ COMMITTED the two run one
# after the other; under REPEATABLE READ or SERIALIZABLE a snapshot older
# than the change ends with 40001 at the UPDATE of that row. Every
# writer of the guard takes it first, so the order cannot deadlock. The
# caller bounds the lock waits with a transaction-local lock_timeout
# (carelog/security/account_activation.py).
#
# Fresh clock (SEC-V1-04D-R2, findings F-04D-3 and F-04D-6): CURRENT_TIMESTAMP
# is the start of the transaction, and statement_timestamp() the start of a
# statement that may then wait for a lock. Every expiry and the TOTP window
# are therefore compared with ONE clock_timestamp() reading, a MATERIALIZED
# CTE of the decision statement, taken after all locks of the steps above.
# Every write is rooted in the evidence rows, so the reading precedes every
# write. The writes of the decision can only wait for a row that a runtime
# writer locks after the guard or a fence this call already holds, and the
# activation account can lock no row, so an attacker cannot put a wait
# between the reading and the writes. The adoption of an inert row is part of
# the decision statement, so a refused call never adopts. updated_at and
# changed_at stay on the transaction clock: audit only, not a security check.
#
# 1. The functions are LANGUAGE sql (no PL/pgSQL, no trigger, no exception
#    block), VOLATILE, STRICT and PARALLEL UNSAFE, with a fixed search_path
#    of pg_catalog and pg_temp. Every table is written as public.<name> and
#    every function as pg_catalog.<name>, so a temporary table or function
#    of the caller can never replace one. pg_temp is never searched for
#    functions or operators.
# 2. After this migration the functions are owned by the migration account
#    and nobody can execute them (the PUBLIC grant is revoked in the same
#    transaction): an INERT state. The ownership change to the NOLOGIN role
#    carelog_activation_definer and the EXECUTE grant are permission work
#    with role names, so they live in postgres_permissions.py. EXECUTE is
#    never granted while a function is owned by the table owner.
# 3. postgres_migrate.validate_definer_functions checks the schema, the
#    attributes, the owner shape, the ACL and a pinned SHA-256 of every body,
#    so a changed body needs a new migration.
# 4. The schema carelog_definer is created by the administrator for the
#    migration account in an installation (the migration account has no
#    CREATE on the database). A test server superuser can create it here.
# 5. This migration creates no table, no trigger and no sequence.

DEFINER_SCHEMA = "carelog_definer"

# The bodies are the exact prosrc of the functions. Keep them unchanged: the
# schema check compares their SHA-256 with the hashes pinned in
# postgres_migrate.EXPECTED_DEFINER_FUNCTIONS.
#
# The hex constants are the prefixes of the token digest:
# "carelog-token-v1" 0x00 <purpose> 0x00 (see carelog/security/tokens.py).
# 636172656c6f672d746f6b656e2d763100696e7669746174696f6e00 = "invitation"
# 636172656c6f672d746f6b656e2d76310061637469766174696f6e00 = "activation"

REDEEM_INVITATION_BODY = """
    -- 5.1 step 1: the platform guard, for both kinds of invitation.
    UPDATE public.platform_guard AS g
    SET guard_version = g.guard_version + 1
    WHERE g.id = 1
      AND EXISTS (
          SELECT 1
          FROM public.invitations AS i
          WHERE i.token_digest = pg_catalog.sha256(
                    pg_catalog.decode('636172656c6f672d746f6b656e2d763100696e7669746174696f6e00', 'hex')
                    || p_invitation_token)
      );

    -- 5.1 step 2: the organization row, for a member invitation.
    UPDATE public.organizations AS o
    SET security_version = o.security_version + 1,
        updated_at = (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
    WHERE o.id = (
          SELECT i.organization_id
          FROM public.invitations AS i
          WHERE i.token_digest = pg_catalog.sha256(
                    pg_catalog.decode('636172656c6f672d746f6b656e2d763100696e7669746174696f6e00', 'hex')
                    || p_invitation_token)
            AND i.kind = 'member'
      );

    -- 5.1 step 4: the account fence of a pending identity of the address.
    UPDATE public.account_fences AS f
    SET fence_version = f.fence_version + 1
    WHERE f.user_id = (
          SELECT u.id
          FROM public.invitations AS i
          JOIN public.users AS u
            ON pg_catalog.lower(u.email) = i.email_key
          WHERE i.token_digest = pg_catalog.sha256(
                    pg_catalog.decode('636172656c6f672d746f6b656e2d763100696e7669746174696f6e00', 'hex')
                    || p_invitation_token)
            AND u.lifecycle_state = 'pending'
      );

    -- 5.1 step 5: the membership fences of that identity.
    UPDATE public.organization_memberships AS m
    SET fence_version = m.fence_version + 1
    WHERE m.user_id = (
          SELECT u.id
          FROM public.invitations AS i
          JOIN public.users AS u
            ON pg_catalog.lower(u.email) = i.email_key
          WHERE i.token_digest = pg_catalog.sha256(
                    pg_catalog.decode('636172656c6f672d746f6b656e2d763100696e7669746174696f6e00', 'hex')
                    || p_invitation_token)
            AND u.lifecycle_state = 'pending'
      );

    -- The decision and every write, in one statement and one snapshot.
    -- The clock is read once, here, after every lock above was taken
    -- (SEC-V1-04D-R2, F-04D-3): never the transaction or statement start.
    WITH clock AS MATERIALIZED (
        SELECT pg_catalog.clock_timestamp() AS now_tz
    ),
    evidence AS (
        SELECT i.id AS invitation_id,
               i.email_key,
               u.id AS user_id,
               (
                   SELECT MAX(s.auth_generation)
                   FROM public.account_auth_state AS s
                   WHERE s.user_id = u.id
               ) AS generation,
               EXISTS (
                   SELECT 1
                   FROM public.account_fences AS f
                   WHERE f.user_id = u.id
               ) AS has_fence,
               (clk.now_tz AT TIME ZONE 'UTC') AS decided_at
        FROM public.invitations AS i
        CROSS JOIN clock AS clk
        LEFT JOIN public.users AS u
          ON pg_catalog.lower(u.email) = i.email_key
        WHERE i.token_digest = pg_catalog.sha256(
                  pg_catalog.decode('636172656c6f672d746f6b656e2d763100696e7669746174696f6e00', 'hex')
                  || p_invitation_token)
          -- Shape of the caller values (data, not evidence). 7200 seconds is
          -- MAX_PROCESS_LIFETIME of carelog/security/lifecycle_policy.py.
          AND pg_catalog.octet_length(p_invitation_token) = 32
          AND pg_catalog.octet_length(p_process_digest) = 32
          AND p_lifetime_seconds >= 1
          AND p_lifetime_seconds <= 7200
          AND pg_catalog.left(p_verifier, 10) = '$argon2id$'
          AND pg_catalog.char_length(p_verifier) <= 512
          AND pg_catalog.char_length(pg_catalog.btrim(p_display_name)) >= 1
          -- The invitation is open, on the fresh database clock.
          AND i.expires_at > (clk.now_tz AT TIME ZONE 'UTC')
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
              OR (
                  i.kind = 'member'
                  AND EXISTS (
                      SELECT 1
                      FROM public.organizations AS o
                      WHERE o.id = i.organization_id
                        AND o.is_active
                  )
                  AND EXISTS (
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
          )
          -- No identity yet, or a pending one that never had a factor. A
          -- pending row without a fence or a generation (an inert row of an
          -- older installation) is adopted below, in this statement.
          AND (
              u.id IS NULL
              OR (
                  u.lifecycle_state = 'pending'
                  AND NOT u.is_active
                  -- 4611686018427387902 is MAX_SAFE_GENERATION - 2
                  AND COALESCE(
                      (
                          SELECT MAX(s.auth_generation)
                          FROM public.account_auth_state AS s
                          WHERE s.user_id = u.id
                      ),
                      1
                  ) <= 4611686018427387902
                  AND NOT EXISTS (
                      SELECT 1
                      FROM public.mfa_authenticator_activations AS act
                      WHERE act.user_id = u.id
                        AND NOT EXISTS (
                            SELECT 1
                            FROM public.mfa_authenticator_revocations AS rv
                            WHERE rv.authenticator_id = act.authenticator_id
                        )
                  )
              )
          )
    ),
    new_user AS (
        INSERT INTO public.users (email, display_name, role)
        SELECT e.email_key, p_display_name, 'worker'
        FROM evidence AS e
        WHERE e.user_id IS NULL
        RETURNING id
    ),
    restarted AS (
        -- A restart or the adoption of an inert row. Also the root of the
        -- writes of a restart: no row, no write. Every field that a plain
        -- INSERT could have chosen is reset.
        UPDATE public.users AS u
        SET display_name = p_display_name,
            role = 'worker',
            email = e.email_key
        FROM evidence AS e
        WHERE u.id = e.user_id
          AND u.lifecycle_state = 'pending'
        RETURNING u.id
    ),
    -- Adoption of an inert row (finding F-04B): only in this statement, so
    -- only for a call that the decision accepts, on the same clock reading.
    adopted_fence AS (
        INSERT INTO public.account_fences (user_id)
        SELECT r.id
        FROM restarted AS r
        CROSS JOIN evidence AS e
        WHERE NOT e.has_fence
    ),
    adopted_generation AS (
        INSERT INTO public.account_auth_state (user_id, auth_generation)
        SELECT r.id, 1
        FROM restarted AS r
        CROSS JOIN evidence AS e
        WHERE e.generation IS NULL
    ),
    identity AS (
        SELECT n.id AS user_id, 1::bigint AS next_generation
        FROM new_user AS n
        UNION ALL
        SELECT r.id, COALESCE(e.generation, 1) + 1
        FROM restarted AS r
        CROSS JOIN evidence AS e
    ),
    new_fence AS (
        INSERT INTO public.account_fences (user_id)
        SELECT n.id
        FROM new_user AS n
    ),
    generation AS (
        INSERT INTO public.account_auth_state (user_id, auth_generation)
        SELECT d.user_id, d.next_generation
        FROM identity AS d
        RETURNING user_id, auth_generation
    ),
    consumption AS (
        INSERT INTO public.invitation_consumptions (invitation_id, user_id, mode)
        SELECT e.invitation_id, d.user_id, 'redemption'
        FROM identity AS d
        CROSS JOIN evidence AS e
        RETURNING invitation_id
    ),
    credential AS (
        -- p_verifier, not EXCLUDED.verifier: the owner has no SELECT on verifier.
        INSERT INTO public.password_credentials AS pc (user_id, verifier, verifier_format)
        SELECT d.user_id, p_verifier, 'argon2id'
        FROM identity AS d
        ON CONFLICT (user_id) DO UPDATE
        SET verifier = p_verifier,
            verifier_format = 'argon2id',
            version = pc.version + 1,
            changed_at = (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
        RETURNING pc.id, pc.version
    ),
    process AS (
        INSERT INTO public.account_activations (
            user_id, invitation_id, process_digest, auth_generation,
            credential_id, credential_version, expires_at
        )
        -- The lifetime starts at the decision, never at an older clock.
        -- issued_at keeps its default (an audit value).
        SELECT g.user_id, c.invitation_id, p_process_digest, g.auth_generation,
               k.id, k.version,
               e.decided_at + p_lifetime_seconds * INTERVAL '1 second'
        FROM generation AS g
        CROSS JOIN consumption AS c
        CROSS JOIN credential AS k
        CROSS JOIN evidence AS e
        RETURNING id
    )
    SELECT p.id
    FROM process AS p;
"""

COMPLETE_ACCOUNT_ACTIVATION_BODY = """
    -- 5.1 step 1: the platform guard (both kinds: a set of recovery codes is stored).
    UPDATE public.platform_guard AS g
    SET guard_version = g.guard_version + 1
    WHERE g.id = 1
      AND EXISTS (
          SELECT 1
          FROM public.account_activations AS a
          WHERE a.process_digest = pg_catalog.sha256(
                    pg_catalog.decode('636172656c6f672d746f6b656e2d76310061637469766174696f6e00', 'hex')
                    || p_process_token)
      );

    -- 5.1 step 2: the organization row, for a member invitation.
    UPDATE public.organizations AS o
    SET security_version = o.security_version + 1,
        updated_at = (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
    WHERE o.id = (
          SELECT i.organization_id
          FROM public.account_activations AS a
          JOIN public.invitations AS i
            ON i.id = a.invitation_id
          WHERE a.process_digest = pg_catalog.sha256(
                    pg_catalog.decode('636172656c6f672d746f6b656e2d76310061637469766174696f6e00', 'hex')
                    || p_process_token)
            AND i.kind = 'member'
      );

    -- 5.1 step 4: the account fence.
    UPDATE public.account_fences AS f
    SET fence_version = f.fence_version + 1
    WHERE f.user_id = (
          SELECT a.user_id
          FROM public.account_activations AS a
          WHERE a.process_digest = pg_catalog.sha256(
                    pg_catalog.decode('636172656c6f672d746f6b656e2d76310061637469766174696f6e00', 'hex')
                    || p_process_token)
      );

    -- 5.1 step 5: the membership fences.
    UPDATE public.organization_memberships AS m
    SET fence_version = m.fence_version + 1
    WHERE m.user_id = (
          SELECT a.user_id
          FROM public.account_activations AS a
          WHERE a.process_digest = pg_catalog.sha256(
                    pg_catalog.decode('636172656c6f672d746f6b656e2d76310061637469766174696f6e00', 'hex')
                    || p_process_token)
      );

    -- The decision and every write, in one statement and one snapshot.
    -- The clock is read once, here, after every lock above was taken
    -- (SEC-V1-04D-R2, F-04D-3): never the transaction or statement start.
    WITH clock AS MATERIALIZED (
        SELECT pg_catalog.clock_timestamp() AS now_tz
    ),
    evidence AS (
        SELECT a.id AS activation_id,
               a.user_id,
               a.auth_generation,
               i.kind,
               i.organization_id,
               i.role,
               i.operator_reference
        FROM public.account_activations AS a
        CROSS JOIN clock AS clk
        JOIN public.invitations AS i
          ON i.id = a.invitation_id
        JOIN public.users AS u
          ON u.id = a.user_id
        -- The activation process: digest binding of the raw token.
        WHERE a.process_digest = pg_catalog.sha256(
                  pg_catalog.decode('636172656c6f672d746f6b656e2d76310061637469766174696f6e00', 'hex')
                  || p_process_token)
          AND pg_catalog.octet_length(p_process_token) = 32
          -- Validity on the fresh database clock.
          AND a.expires_at > (clk.now_tz AT TIME ZONE 'UTC')
          -- Single use.
          AND NOT EXISTS (
              SELECT 1
              FROM public.account_activation_completions AS done
              WHERE done.activation_id = a.id
          )
          -- Only pending -> active. A deactivated identity never matches.
          AND u.lifecycle_state = 'pending'
          AND NOT u.is_active
          AND pg_catalog.lower(u.email) = i.email_key
          -- The fence exists (the statement above wrote it).
          AND EXISTS (
              SELECT 1
              FROM public.account_fences AS f
              WHERE f.user_id = a.user_id
          )
          -- auth_generation: still the current one, and the next one is safe.
          AND a.auth_generation = (
              SELECT MAX(s.auth_generation)
              FROM public.account_auth_state AS s
              WHERE s.user_id = a.user_id
          )
          AND a.auth_generation <= 4611686018427387902
          -- Credential state: the bound id and version, an Argon2id verifier.
          AND EXISTS (
              SELECT 1
              FROM public.password_credentials AS c
              WHERE c.id = a.credential_id
                AND c.user_id = a.user_id
                AND c.version = a.credential_version
                AND c.verifier_format = 'argon2id'
          )
          -- The invitation: redeemed by exactly this identity, not revoked.
          AND EXISTS (
              SELECT 1
              FROM public.invitation_consumptions AS ic
              WHERE ic.invitation_id = a.invitation_id
                AND ic.user_id = a.user_id
                AND ic.mode = 'redemption'
          )
          AND NOT EXISTS (
              SELECT 1
              FROM public.invitation_revocations AS r
              WHERE r.invitation_id = a.invitation_id
          )
          AND (
              (
                  i.kind = 'member'
                  AND EXISTS (
                      SELECT 1
                      FROM public.organizations AS o
                      WHERE o.id = i.organization_id
                        AND o.is_active
                  )
                  AND EXISTS (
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
              OR (
                  i.kind = 'bootstrap'
                  AND NOT EXISTS (
                      SELECT 1
                      FROM public.platform_permissions AS own
                      WHERE own.user_id = a.user_id
                        AND own.permission = 'organization-provisioning'
                  )
                  AND NOT EXISTS (
                      SELECT 1
                      FROM public.platform_permissions AS other
                      WHERE other.permission = 'organization-provisioning'
                        AND NOT EXISTS (
                            SELECT 1
                            FROM public.platform_permission_revocations AS pr
                            WHERE pr.permission_id = other.id
                        )
                  )
              )
          )
          -- MFA: a pending authenticator of this identity, enrollment open on
          -- the fresh database clock, the step not used and not older than a
          -- used one.
          AND EXISTS (
              SELECT 1
              FROM public.mfa_authenticators AS mf
              WHERE mf.id = p_authenticator_id
                AND mf.user_id = a.user_id
                AND mf.kind = 'totp'
                AND mf.enrollment_expires_at > (clk.now_tz AT TIME ZONE 'UTC')
                AND NOT EXISTS (
                    SELECT 1
                    FROM public.mfa_authenticator_activations AS act
                    WHERE act.authenticator_id = mf.id
                )
                AND NOT EXISTS (
                    SELECT 1
                    FROM public.mfa_authenticator_revocations AS rv
                    WHERE rv.authenticator_id = mf.id
                )
                AND NOT EXISTS (
                    SELECT 1
                    FROM public.mfa_totp_steps AS st
                    WHERE st.authenticator_id = mf.id
                      AND st.time_step >= p_time_step
                )
          )
          -- No other active authenticator of this identity.
          AND NOT EXISTS (
              SELECT 1
              FROM public.mfa_authenticator_activations AS other_act
              WHERE other_act.user_id = a.user_id
                AND NOT EXISTS (
                    SELECT 1
                    FROM public.mfa_authenticator_revocations AS other_rv
                    WHERE other_rv.authenticator_id = other_act.authenticator_id
                )
          )
          -- The step is near the fresh database clock (the same reading):
          -- 30 second steps, one step of code window plus one step of clock
          -- difference between the application and the database.
          AND p_time_step >= pg_catalog.floor(EXTRACT(EPOCH FROM clk.now_tz) / 30)::bigint - 2
          AND p_time_step <= pg_catalog.floor(EXTRACT(EPOCH FROM clk.now_tz) / 30)::bigint + 2
          -- The recovery digest key of the caller is the current one (read
          -- after the guard row was written, section 8).
          AND p_material_version = (
              SELECT MAX(k.material_version)
              FROM public.recovery_digest_keys AS k
          )
          AND pg_catalog.array_ndims(p_code_digests) = 1
          AND pg_catalog.cardinality(p_code_digests) >= 1
          AND pg_catalog.cardinality(p_code_digests) <= 20
    ),
    activated AS (
        -- The ONLY statement of the runtime that makes a pending identity
        -- active, and the root of every write below: no row, no write.
        UPDATE public.users AS u
        SET lifecycle_state = 'active',
            is_active = TRUE
        FROM evidence AS e
        WHERE u.id = e.user_id
          AND u.lifecycle_state = 'pending'
        RETURNING u.id AS user_id
    ),
    marker AS (
        INSERT INTO public.account_activation_completions (activation_id)
        SELECT e.activation_id
        FROM evidence AS e
        JOIN activated AS v
          ON v.user_id = e.user_id
    ),
    step AS (
        INSERT INTO public.mfa_totp_steps (authenticator_id, time_step)
        SELECT p_authenticator_id, p_time_step
        FROM activated AS v
    ),
    factor AS (
        INSERT INTO public.mfa_authenticator_activations (
            authenticator_id, user_id, sequence
        )
        SELECT p_authenticator_id, v.user_id, (
            SELECT COALESCE(MAX(x.sequence), 0) + 1
            FROM public.mfa_authenticator_activations AS x
            WHERE x.user_id = v.user_id
        )
        FROM activated AS v
    ),
    new_set AS (
        INSERT INTO public.mfa_recovery_sets (
            user_id, sequence, code_count, material_version
        )
        SELECT v.user_id, (
            SELECT COALESCE(MAX(x.sequence), 0) + 1
            FROM public.mfa_recovery_sets AS x
            WHERE x.user_id = v.user_id
        ), pg_catalog.cardinality(p_code_digests), p_material_version
        FROM activated AS v
        RETURNING id, user_id
    ),
    codes AS (
        INSERT INTO public.mfa_recovery_codes (set_id, user_id, code_digest)
        SELECT ns.id, ns.user_id, d.code_digest
        FROM new_set AS ns
        CROSS JOIN pg_catalog.unnest(p_code_digests) AS d(code_digest)
    ),
    membership AS (
        INSERT INTO public.organization_memberships AS om (
            organization_id, user_id, role, is_active
        )
        SELECT e.organization_id, v.user_id, e.role, TRUE
        FROM evidence AS e
        JOIN activated AS v
          ON v.user_id = e.user_id
        WHERE e.kind = 'member'
        -- Design 5.5 step 8: insert, or reactivate an INACTIVE membership.
        ON CONFLICT (organization_id, user_id) DO UPDATE
        SET role = EXCLUDED.role,
            is_active = TRUE,
            security_version = om.security_version + 1,
            fence_version = om.fence_version + 1,
            updated_at = (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
        WHERE NOT om.is_active
    ),
    permission AS (
        INSERT INTO public.platform_permissions (
            user_id, permission, sequence, operator_reference
        )
        SELECT v.user_id, 'organization-provisioning', 1, e.operator_reference
        FROM evidence AS e
        JOIN activated AS v
          ON v.user_id = e.user_id
        WHERE e.kind = 'bootstrap'
    ),
    generation AS (
        INSERT INTO public.account_auth_state (user_id, auth_generation)
        SELECT v.user_id, e.auth_generation + 1
        FROM evidence AS e
        JOIN activated AS v
          ON v.user_id = e.user_id
        RETURNING user_id
    )
    SELECT g.user_id
    FROM generation AS g;
"""

ACCEPT_INVITATION_BODY = """
    -- 5.1 step 1: the platform guard.
    UPDATE public.platform_guard AS g
    SET guard_version = g.guard_version + 1
    WHERE g.id = 1
      AND EXISTS (
          SELECT 1
          FROM public.invitations AS i
          WHERE i.token_digest = pg_catalog.sha256(
                    pg_catalog.decode('636172656c6f672d746f6b656e2d763100696e7669746174696f6e00', 'hex')
                    || p_invitation_token)
            AND i.kind = 'member'
      );

    -- 5.1 step 2: the organization row.
    UPDATE public.organizations AS o
    SET security_version = o.security_version + 1,
        updated_at = (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
    WHERE o.id = (
          SELECT i.organization_id
          FROM public.invitations AS i
          WHERE i.token_digest = pg_catalog.sha256(
                    pg_catalog.decode('636172656c6f672d746f6b656e2d763100696e7669746174696f6e00', 'hex')
                    || p_invitation_token)
            AND i.kind = 'member'
      );

    -- 5.1 step 4: the account fence, only of the identity the invitation names.
    UPDATE public.account_fences AS f
    SET fence_version = f.fence_version + 1
    WHERE f.user_id = (
          SELECT u.id
          FROM public.invitations AS i
          JOIN public.users AS u
            ON pg_catalog.lower(u.email) = i.email_key
          WHERE i.token_digest = pg_catalog.sha256(
                    pg_catalog.decode('636172656c6f672d746f6b656e2d763100696e7669746174696f6e00', 'hex')
                    || p_invitation_token)
            AND i.kind = 'member'
            AND u.id = p_user_id
      );

    -- The decision and every write, in one statement and one snapshot.
    -- The clock is read once, here, after every lock above was taken
    -- (SEC-V1-04D-R2, F-04D-6): never the transaction or statement start.
    WITH clock AS MATERIALIZED (
        SELECT pg_catalog.clock_timestamp() AS now_tz
    ),
    evidence AS (
        SELECT i.id AS invitation_id,
               i.organization_id,
               i.role,
               u.id AS user_id
        FROM public.invitations AS i
        CROSS JOIN clock AS clk
        JOIN public.users AS u
          ON u.id = p_user_id
        WHERE i.token_digest = pg_catalog.sha256(
                  pg_catalog.decode('636172656c6f672d746f6b656e2d763100696e7669746174696f6e00', 'hex')
                  || p_invitation_token)
          AND pg_catalog.octet_length(p_invitation_token) = 32
          AND i.kind = 'member'
          AND i.expires_at > (clk.now_tz AT TIME ZONE 'UTC')
          AND u.is_active
          AND u.lifecycle_state = 'active'
          AND pg_catalog.lower(u.email) = i.email_key
          AND EXISTS (
              SELECT 1
              FROM public.account_fences AS f
              WHERE f.user_id = u.id
          )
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
          AND EXISTS (
              SELECT 1
              FROM public.organizations AS o
              WHERE o.id = i.organization_id
                AND o.is_active
          )
          AND EXISTS (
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
          AND EXISTS (
              SELECT 1
              FROM public.sessions AS s
              -- The session is proven by the purpose-bound digest of its
              -- token, which only the authenticated request can compute
              -- (SEC-V1-04F, F-03), never by its numeric id. Assurance aal2
              -- is the floor of every issued session (MINIMUM_ISSUE_ASSURANCE).
              WHERE s.token_digest = p_session_digest
                AND pg_catalog.octet_length(p_session_digest) = 32
                AND s.user_id = u.id
                AND s.assurance_level IN ('aal2', 'aal3')
                AND s.expires_at > (clk.now_tz AT TIME ZONE 'UTC')
                AND NOT EXISTS (
                    SELECT 1
                    FROM public.session_revocations AS sr
                    WHERE sr.session_id = s.id
                )
                AND s.auth_generation = (
                    SELECT MAX(g.auth_generation)
                    FROM public.account_auth_state AS g
                    WHERE g.user_id = s.user_id
                )
          )
          -- Not an active member yet: an acceptance never changes the role
          -- of an active membership.
          AND NOT EXISTS (
              SELECT 1
              FROM public.organization_memberships AS am
              WHERE am.organization_id = i.organization_id
                AND am.user_id = u.id
                AND am.is_active
          )
    ),
    consumption AS (
        INSERT INTO public.invitation_consumptions (invitation_id, user_id, mode)
        SELECT e.invitation_id, e.user_id, 'acceptance'
        FROM evidence AS e
        RETURNING invitation_id
    ),
    membership AS (
        INSERT INTO public.organization_memberships AS om (
            organization_id, user_id, role, is_active
        )
        SELECT e.organization_id, e.user_id, e.role, TRUE
        FROM evidence AS e
        JOIN consumption AS c
          ON c.invitation_id = e.invitation_id
        -- Design 5.6 step 5: insert, or reactivate an INACTIVE membership.
        ON CONFLICT (organization_id, user_id) DO UPDATE
        SET role = EXCLUDED.role,
            is_active = TRUE,
            security_version = om.security_version + 1,
            fence_version = om.fence_version + 1,
            updated_at = (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
        WHERE NOT om.is_active
        RETURNING om.organization_id
    )
    SELECT m.organization_id
    FROM membership AS m;
"""

# name, parameters (name and type), identity argument types as PostgreSQL
# shows them (oidvectortypes), return type and body
DEFINER_FUNCTIONS = (
    (
        "redeem_invitation",
        (
            ("p_invitation_token", "bytea"),
            ("p_display_name", "text"),
            ("p_verifier", "text"),
            ("p_process_digest", "bytea"),
            ("p_lifetime_seconds", "integer"),
        ),
        "bytea, text, text, bytea, integer",
        "bigint",
        REDEEM_INVITATION_BODY,
    ),
    (
        "complete_account_activation",
        (
            ("p_process_token", "bytea"),
            ("p_authenticator_id", "bigint"),
            ("p_time_step", "bigint"),
            ("p_material_version", "integer"),
            ("p_code_digests", "bytea[]"),
        ),
        "bytea, bigint, bigint, integer, bytea[]",
        "integer",
        COMPLETE_ACCOUNT_ACTIVATION_BODY,
    ),
    (
        "accept_invitation",
        (
            ("p_invitation_token", "bytea"),
            ("p_user_id", "integer"),
            ("p_session_digest", "bytea"),
        ),
        "bytea, integer, bytea",
        "integer",
        ACCEPT_INVITATION_BODY,
    ),
)

BODY_DELIMITER = "$carelog$"


def build_create_function(name, parameters, return_type, body):
    # The statement text comes only from the constants of this module. The
    # body is put between dollar quotes unchanged, so prosrc is exactly the
    # body and its pinned hash stays valid.
    if BODY_DELIMITER in body:
        raise RuntimeError("A function body must not contain its delimiter")

    parameter_texts = []

    for parameter_name, parameter_type in parameters:
        parameter_texts.append(parameter_name + " " + parameter_type)

    return (
        "CREATE FUNCTION " + DEFINER_SCHEMA + "." + name + "("
        + ", ".join(parameter_texts) + ")\n"
        + "RETURNS " + return_type + "\n"
        + "LANGUAGE sql\n"
        + "VOLATILE\n"
        + "STRICT\n"
        + "PARALLEL UNSAFE\n"
        + "SECURITY DEFINER\n"
        + "SET search_path = pg_catalog, pg_temp\n"
        + "AS " + BODY_DELIMITER + body + BODY_DELIMITER
    )


def upgrade(cursor):
    # 1. The schema. In an installation the administrator created it for the
    # migration account. It must never belong to another account, because
    # the owner of a schema can drop and replace the objects in it.
    cursor.execute("""
        SELECT n.nspowner = (SELECT oid FROM pg_roles WHERE rolname = current_user)
        FROM pg_namespace AS n
        WHERE n.nspname = %s
    """, (DEFINER_SCHEMA,))

    result = cursor.fetchone()

    if result is None:
        cursor.execute(
            "SELECT has_database_privilege(current_user, current_database(), 'CREATE')"
        )

        if not cursor.fetchone()[0]:
            raise RuntimeError(
                "Schema carelog_definer is missing. An administrator must run "
                "CREATE SCHEMA carelog_definer AUTHORIZATION carelog_migrator"
            )

        cursor.execute("CREATE SCHEMA " + DEFINER_SCHEMA)

    elif result[0] is not True:
        raise RuntimeError(
            "Schema carelog_definer belongs to another account. "
            "Manual review required"
        )

    # 2. Nobody but the owner may use or create objects in the schema.
    cursor.execute("REVOKE ALL ON SCHEMA " + DEFINER_SCHEMA + " FROM PUBLIC")

    # 3. and 4. The functions. A new function can be executed by PUBLIC, so
    # the grant is revoked in the same transaction: there is no moment in
    # which anybody but the owner can execute it.
    for name, parameters, argument_types, return_type, body in DEFINER_FUNCTIONS:
        cursor.execute(build_create_function(name, parameters, return_type, body))
        cursor.execute(
            "REVOKE ALL ON FUNCTION " + DEFINER_SCHEMA + "." + name
            + "(" + argument_types + ") FROM PUBLIC"
        )
