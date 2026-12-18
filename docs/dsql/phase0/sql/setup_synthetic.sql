-- Synthetic schema for the DSQL phase 0 probes (synthetic data only).
--
-- Format: every statement starts after a marker line "-- step". The runner
-- executes each step on the admin connection in its own transaction, so
-- there is never more than one DDL statement per transaction.
-- "-- step optional" marks a step whose failure is recorded, not fatal.
--
-- Placeholders replaced by the runner (validated role ARNs):
--   __RUNTIME_A_ARN__  __RUNTIME_B_ARN__
--
-- The IAM mappings come LAST, after the schema and the grants, so a runtime
-- role cannot connect while the baseline is incomplete (MG-02).

-- step
CREATE ROLE probe_runtime_a WITH LOGIN

-- step
CREATE ROLE probe_runtime_b WITH LOGIN

-- step
CREATE ROLE probe_definer_owner WITH LOGIN

-- step
CREATE ROLE probe_nogrant WITH LOGIN

-- step
CREATE ROLE probe_note_owner WITH LOGIN

-- step
CREATE SCHEMA probe

-- step
-- Marker: every later suite and the teardown refuse to run without this table.
CREATE TABLE probe.phase0_marker (
    id bigint PRIMARY KEY,
    note text NOT NULL
)

-- step
INSERT INTO probe.phase0_marker (id, note) VALUES (1, 'DSQL phase 0 synthetic schema')

-- step
CREATE TABLE probe.platform_guard (
    id bigint PRIMARY KEY,
    guard_version bigint NOT NULL,
    locked boolean NOT NULL DEFAULT false
)

-- step
CREATE TABLE probe.organizations (
    id bigint PRIMARY KEY,
    name text NOT NULL,
    security_version bigint NOT NULL DEFAULT 1,
    admin_count integer NOT NULL DEFAULT 1
)

-- step
CREATE TABLE probe.account_fences (
    user_id bigint PRIMARY KEY,
    fence_version bigint NOT NULL DEFAULT 1
)

-- step
CREATE TABLE probe.memberships (
    id bigint PRIMARY KEY,
    organization_id bigint NOT NULL,
    user_id bigint NOT NULL,
    role text NOT NULL DEFAULT 'member',
    active boolean NOT NULL DEFAULT true,
    fence_version bigint NOT NULL DEFAULT 1
)

-- step
-- token_digest is the bytea original; token_digest_hex is the app-written
-- hex variant (the generated and CHECK variants are built by the DG probes).
CREATE TABLE probe.invitations (
    id bigint PRIMARY KEY,
    organization_id bigint NOT NULL,
    email_key text,
    token_digest bytea NOT NULL,
    token_digest_hex text,
    expires_at timestamptz NOT NULL
)

-- step
CREATE TABLE probe.invitation_consumptions (
    id bigint PRIMARY KEY,
    invitation_id bigint NOT NULL,
    user_id bigint,
    mode text,
    UNIQUE (invitation_id)
)

-- step
CREATE TABLE probe.sessions (
    id bigint PRIMARY KEY,
    user_id bigint NOT NULL,
    token_digest bytea NOT NULL,
    token_digest_hex text,
    revoked boolean NOT NULL DEFAULT false
)

-- step
CREATE TABLE probe.secrets (
    id bigint PRIMARY KEY,
    secret_value text NOT NULL,
    label text
)

-- step
CREATE TABLE probe.notes (
    id bigint PRIMARY KEY,
    organization_id bigint NOT NULL,
    body text,
    version bigint NOT NULL DEFAULT 1,
    created_by_user_id bigint NOT NULL
)

-- step
CREATE TABLE probe.note_history (
    id bigint PRIMARY KEY,
    note_id bigint NOT NULL,
    body text,
    version bigint
)

-- step
CREATE TABLE probe.records (
    id bigint PRIMARY KEY,
    organization_id bigint NOT NULL,
    title text,
    created_by_user_id bigint NOT NULL
)

-- step
CREATE TABLE probe.capacity_slots (
    id bigint PRIMARY KEY,
    slot_no integer NOT NULL,
    claimed_by bigint
)

-- step
CREATE TABLE probe.membership_markers (
    membership_id bigint PRIMARY KEY,
    marked_by bigint
)

-- step
-- Readable only by the definer owner (no runtime grant): proves that a
-- SECURITY DEFINER function really runs with the owner's rights.
CREATE TABLE probe.owner_only_data (
    id bigint PRIMARY KEY,
    v text NOT NULL
)

-- step
INSERT INTO probe.owner_only_data (id, v) VALUES (1, 'owner-only-value')

-- step
-- Synthetic definer function in the v024 style (guard, organization and
-- account fence writes, then one decision statement with data-modifying CTEs).
CREATE OR REPLACE FUNCTION probe.redeem_invitation(
    p_token bytea,
    p_user_id bigint,
    p_row_id bigint
)
RETURNS bigint
LANGUAGE sql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
    UPDATE probe.platform_guard AS g
    SET guard_version = g.guard_version + 1
    WHERE g.id = 1
      AND NOT g.locked
      AND EXISTS (
          SELECT 1
          FROM probe.invitations AS i
          WHERE i.token_digest = pg_catalog.sha256(p_token)
      );

    UPDATE probe.organizations AS o
    SET security_version = o.security_version + 1
    WHERE o.id = (
          SELECT i.organization_id
          FROM probe.invitations AS i
          WHERE i.token_digest = pg_catalog.sha256(p_token)
      );

    UPDATE probe.account_fences AS f
    SET fence_version = f.fence_version + 1
    WHERE f.user_id = p_user_id;

    WITH clock AS MATERIALIZED (
        SELECT pg_catalog.clock_timestamp() AS now_tz
    ),
    evidence AS (
        SELECT i.id AS invitation_id
        FROM probe.invitations AS i
        CROSS JOIN clock AS c
        CROSS JOIN probe.owner_only_data AS gate
        WHERE i.token_digest = pg_catalog.sha256(p_token)
          AND gate.id = 1
          AND NOT EXISTS (
              SELECT 1 FROM probe.platform_guard AS pg WHERE pg.id = 1 AND pg.locked
          )
          AND i.expires_at > c.now_tz
          AND NOT EXISTS (
              SELECT 1
              FROM probe.invitation_consumptions AS x
              WHERE x.invitation_id = i.id
          )
    ),
    consumption AS (
        INSERT INTO probe.invitation_consumptions (id, invitation_id, user_id, mode)
        SELECT p_row_id, e.invitation_id, p_user_id, 'redemption'
        FROM evidence AS e
        RETURNING invitation_id
    ),
    new_session AS (
        INSERT INTO probe.sessions (id, user_id, token_digest)
        SELECT p_row_id, p_user_id,
               pg_catalog.sha256(p_token || pg_catalog.decode('73', 'hex'))
        FROM consumption AS c
        RETURNING id
    )
    SELECT c.invitation_id
    FROM consumption AS c
    CROSS JOIN new_session AS s;
$body$

-- step
REVOKE EXECUTE ON FUNCTION probe.redeem_invitation(bytea, bigint, bigint) FROM PUBLIC

-- step
-- Definer function that returns data only the owner can read (elevation proof).
CREATE OR REPLACE FUNCTION probe.read_owner_only()
RETURNS text
LANGUAGE sql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
    SELECT o.v FROM probe.owner_only_data AS o WHERE o.id = 1;
$body$

-- step
REVOKE EXECUTE ON FUNCTION probe.read_owner_only() FROM PUBLIC

-- step
-- PostgreSQL needs CREATE on the schema for the new owner. The grant is
-- removed again right after the transfers. The transfers are MANDATORY: if
-- they are refused the definer owner model fails (BLOCKER, spec 6.1).
GRANT CREATE ON SCHEMA probe TO probe_definer_owner

-- step
ALTER FUNCTION probe.redeem_invitation(bytea, bigint, bigint) OWNER TO probe_definer_owner

-- step
ALTER FUNCTION probe.read_owner_only() OWNER TO probe_definer_owner

-- step
REVOKE CREATE ON SCHEMA probe FROM probe_definer_owner

-- step
-- IAM mappings: only the two runtime roles. probe_definer_owner and
-- probe_nogrant are deliberately NOT mapped.
AWS IAM GRANT probe_runtime_a TO '__RUNTIME_A_ARN__'

-- step
AWS IAM GRANT probe_runtime_b TO '__RUNTIME_B_ARN__'
