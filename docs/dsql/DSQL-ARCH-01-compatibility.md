# DSQL-ARCH-01 – Aurora DSQL compatibility analysis

Classification: internal, no secrets. Owner: agent D (Principal Cloud & Database
Architect). Date: 2026-12-11. Status: analysis, revised after the independent
review (section 14).

> **Update 2026-12-12 (DSQL-ARCH-02):** the implementation plan is
> `DSQL-ARCH-02-minimal-migration-plan.md` in this folder. Its section 3
> corrects this document: M16 (the advisory lock has no caller, so it is KEEP),
> M20 and the "30–50 auth repositories" estimate (about 22 security
> repositories change, 13 of them one-line),
> section 6.3 (the retry classification already fits DSQL, KEEP), M43
> (idempotency is deferred as an integrity improvement, not a security gate)
> and M45. Where the two documents differ, ARCH-02 applies.

This document supersedes `docs/aurora_dsql_compatibility.md` (2026-11-23) and
re-opens the DSQL part of `infra/design/database.md` (D1-R2, "Aurora DSQL is
NO-GO for 1.0"). That earlier decision (ADR-06) is not changed here: changing
an accepted ADR is the user's decision (section 13).

## 0. Evidence model

Every conclusion carries one of these evidence marks:

| Mark | Meaning |
| --- | --- |
| **[D]** | Confirmed by the official AWS documentation, read on 2026-12-11. |
| **[D-silent]** | The AWS documentation does not mention it. Never read as "supported". |
| **[C]** | Inferred from the CareLog source code. |
| **[P]** | PostgreSQL 16 behaviour from the official PostgreSQL documentation (from knowledge, not re-fetched in this phase). |
| **[T]** | Can only be settled by a test on a real Aurora DSQL cluster (section 12). |

No AWS page that was read shows a "last updated" date. The release notes
(S12) are the only dated source; where a reference page and the release notes
disagree, both are recorded and the item is marked [T].

Classes (section 10): **COMPATIBLE**, **ADAPTATION REQUIRED**, **REDESIGN
REQUIRED**, **BLOCKER**, **UNVERIFIED**. A class is never given from SQL syntax
alone: behaviour, security and concurrency semantics must match too.

## 1. Inspected source and coverage

| Item | Value |
| --- | --- |
| Own worktree | `CareLog-Cloud`, branch `feature/cloud-release-v1` |
| HEAD | `9d6837a` (D1-R foundation, local, not pushed). Working tree has uncommitted `infra/` changes of agent D's earlier phases; not touched. |
| Latest available development | `origin/development` = `ac6442e` (last fetched copy). `git fetch` failed in this sandbox (no GitHub credentials), so a newer remote state cannot be excluded. Local `development` = `ca251bc` (behind 2). |
| Business code, migrations v001–v022, SEC-V1-01–03 | `ac6442e` / `9d6837a` (identical under `carelog/`) [C] |
| SEC-V1-04 (account lifecycle, v023, v024) | `wip/sec-v1-04-lifecycle` = `42a8a30`, 2026-12-10, "not approved for merge"; read with `git show` [C] |
| PROFILE (v025) | `wip/profile-foundation` = `2185d1b`, 2026-12-10, v025 unregistered candidate [C] |
| BE-02 | `feature/be-02-unified-search` = `fffb0a1`: no database or migration change [C] |
| REP-01, GPS-02 | `5c86e0f`, `2979f8f`: no migration change [C] |

**Coverage limits (must be read before relying on this analysis):**

1. **F-R03A–F-R03D were not found.** No commit message, no file in any local or
   remote branch, no stash and no readable document mentions them. Their
   latest state is unknown to this analysis.
2. **Uncommitted work of the other agents is not readable.** The worktrees
   `CareLog-AUTH`, `CareLog-SEC-V1-05A`, `.claude/worktrees/privacy` and the
   main checkout are outside this sandbox. The SEC-V1-04 state analysed is the
   committed WIP snapshot `42a8a30`; agent A's local state may be newer. This
   analysis does **not** assume that any GitHub version matches the latest
   local Security layer.
3. `docs/security/*` of the other agents (account-lifecycle design, PRIV-01,
   PROFILE designs) is gitignored and not readable. Design section numbers
   quoted in the code (for example "design 5.1") were read only through code
   comments.
4. Nothing was run against Aurora DSQL. No AWS resource was created.

## 2. Target and current architecture (database part only)

| Layer | Current implementation [C] |
| --- | --- |
| Engine | PostgreSQL 16 (Docker in development and CI). |
| Migrations | `postgres_migrate.py`: 22 registered migrations (+v023, v024 on SEC-V1-04, +v025 candidate). Each migration, its `schema_migrations` row and a full schema validation run in ONE transaction. No content checksums: integrity comes from `validate_schema`, which compares the catalog with pinned expectations (columns, keys, indexes, constraints, triggers, definer function bodies by SHA-256). |
| Repositories | 160 modules (SEC-V1-04), parameterised psycopg 3 SQL. 50 files use `RETURNING`, 35 use `ON CONFLICT`, 15 use `FOR UPDATE`. |
| Services | Authorization (`services/authorization.py`) with membership fences, bounded retry on 40001/40P01 in `run_protected_transaction`; business services run one transaction without retry. |
| Connections | One connection per service call, no pool, no cache (`postgres_connection.py`). TLS `verify-full`, TLS ≥ 1.2, TCP keepalive and user timeout, `-c timezone=UTC`. IAM token mode already exists (`workload_credentials.py`, `database_settings.py`), built for Aurora PostgreSQL (`rds_iam`). |
| Roles | Migration owner `carelog_migrator`; business account; 12 runtime capability accounts on SEC-V1-04 (`auth`, `auth_state`, `credential`, `identity`, `auth_maintenance`, `rate_limit`, `rate_limit_maintenance`, `mfa`, `mfa_maintenance`, `activation`, `recovery`, `operator`); NOLOGIN definer role `carelog_activation_definer`. Exact table and **column** privileges per account, checked at start-up. |
| Database functions and triggers | 6 triggers (`updated_at`, `created_by` immutability, visit note history), PL/pgSQL; SECURITY DEFINER trigger functions (v013–v015, v022); three SECURITY DEFINER `LANGUAGE sql` activation functions (v024). |
| Database invariants | Single-use markers by UNIQUE constraints, append-only state tables, fence and guard rows (`account_fences`, `admin_guard`, `platform_guard`, membership `fence_version`), composite organization foreign keys (v022), CHECK constraints. |
| Backup | Not implemented in code; the cloud plan (D1-R2) used Aurora automated backups and PITR. |

The Security layer was already written with Aurora DSQL portability in mind:
v017, v018, v020 and v021 avoid triggers, advisory locks and SECURITY DEFINER
on purpose, and `authorization.py`, `lock_organization.py`,
`lock_membership_fence.py` and `session_service.py` describe the DSQL commit
conflict explicitly [C]. The later SEC-V1-04 work (v023, v024, role lockdown,
token-logging guard) reintroduces PostgreSQL-only mechanisms.

## 3. Aurora DSQL facts used (official sources, read 2026-12-11)

| # | Fact | Source |
| --- | --- | --- |
| F1 | Isolation is fixed at Repeatable Read (snapshot isolation). The snapshot is taken **when BEGIN is processed** (PostgreSQL: at the first statement). `BEGIN`/`START TRANSACTION` accept `ISOLATION LEVEL REPEATABLE READ` and `READ ONLY`. `SET TRANSACTION` is not in the supported TCL list. [D] | S2, S1, S3, S19 |
| F2 | Optimistic concurrency: no lock waits, conflicts are evaluated at COMMIT, the earliest commit wins. OC000 = two transactions modified the same row; OC001 = stale schema catalog. Both reach the client as SQLSTATE 40001. [D] | S3, S6 |
| F3 | `SELECT … FOR UPDATE` is adjudicated "as if the transaction writes" the selected rows; `FOR KEY SHARE` supported; `FOR SHARE` and `FOR NO KEY UPDATE` unsupported. [D] Only same-row write/lock conflicts are described; plain reads do not conflict, so **write skew is possible** (inference from the conflict model; AWS states only "snapshot isolation"). | S3, S25 |
| F4 | Advisory locks, `LOCK TABLE`, `SKIP LOCKED`, `NOWAIT`: [D-silent]; the engine is described as lock-free. | S3 |
| F5 | The conflict matrix marks INSERT vs INSERT of the same row as a conflict, so only one commits [D]. The loser's SQLSTATE (23505 or 40001) is [D-silent]. "Key columns" are members of a **unique, non-partial, non-expression** index; conflict detection through an expression unique index such as `lower(email)` is [D-silent]. | S3 |
| F6 | Triggers: not supported (application logic is recommended instead). [D] | S2 |
| F7 | `CREATE FUNCTION` supports `SECURITY DEFINER`, `SECURITY INVOKER`, `SET search_path`, `STRICT`, volatility; `PARALLEL` is a no-op. The CREATE FUNCTION reference says "only `LANGUAGE sql`", the PL/pgSQL page and the 2026-11-19 release note add PL/pgSQL, procedures and `DO`: **contradiction**. A SQL function "wraps one or more SQL statements" (also `BEGIN ATOMIC`), and functions that "read or modify data" follow the normal transaction and concurrency rules [D]: multi-statement DML bodies are documented. Chained data-modifying CTEs with `RETURNING` inside a body remain [D-silent]. | S10, S11, S12 |
| F8 | `ALTER FUNCTION … OWNER TO`, `GRANT`/`REVOKE` on `ROUTINE`, `ALTER DEFAULT PRIVILEGES` (TABLE, SEQUENCE, FUNCTION, TYPE): supported since 2026-04-24. The `EXECUTE` privilege is not named. [D] | S1, S12, S27 |
| F9 | `RETURNING` and data-modifying CTEs (`WITH x AS (INSERT … RETURNING …)`): [D-silent]. `INSERT … ON CONFLICT`: supported. `MERGE`: [D-silent]. | S1 |
| F10 | Column-level privileges (`GRANT SELECT (col) ON t`): [D-silent]. Grants are described as "schema-level". Views supported; RLS [D-silent]. | S1, S2, S16 |
| F11 | Roles: predefined `admin` cannot be modified, can grant itself any other role; `CREATE ROLE … WITH LOGIN` is the only documented form, and troubleshooting says "Any database roles you create must have the LOGIN permission" (so NOLOGIN may be refused). Role membership (`GRANT role TO role`), `ALTER ROLE … SET`: [D-silent]. `role` can be set only with `SET LOCAL` inside a transaction. Members of the built-in `pg_dsql_audit_admin` can change audit settings. | S15, S16, S19, S25, S5, S23 |
| F12 | IAM mapping `AWS IAM GRANT <pg_role> TO '<IAM role ARN>'`; `dsql:DbConnect` for custom roles, `dsql:DbConnectAdmin` for admin; mapping visible in `sys.iam_pg_role_mappings`. One IAM role → several database roles, or the reverse: [D-silent]. `dsql:DbConnect` has no condition key for the database role; only `aws:ResourceTag`. **Revocation does not end live sessions:** after an IAM revocation "Aurora DSQL rejects all new connection attempts… active connections… might stay authorized for the duration of the connection" (≤ 60 min); GRANT/REVOKE changes "propagate to existing connections within the connection lifetime (up to one hour)" (considerations), while another sentence says privilege changes apply "on the next transaction": **contradiction → [T]**. No session termination function exists (F16). | S15, S16, S25, S26 |
| F13 | Auth token: signed locally, 15 min default (max 1 week), checked only at connect; connection lifetime at most 60 min. [D] | S17, S4 |
| F14 | TLS 1.2 required, 1.3 recommended, PFS suites; the root is **Amazon Root CA 1** and `verify-full` is recommended for production; SNI is required; `verify-full` is **not supported** with PrivateLink endpoint hostnames. [D] | S18, S19, S21, S28, S5 |
| F15 | Session parameters: a fixed list (`search_path`, `timezone`, planner switches, `role` by `SET LOCAL`, …). Others fail with "setting configuration parameter … not supported". `statement_timeout`, `lock_timeout`, `idle_in_transaction_session_timeout`, `log_*` are not settable. `ALTER SYSTEM` supports an unlisted subset. [D] | S19, S27 |
| F16 | System catalogs: available `pg_class`, `pg_attribute`, `pg_namespace`, `pg_constraint`, `pg_index`, `pg_attrdef`, `pg_auth_members`, `pg_roles`, `pg_settings`, `pg_depend`, `pg_type`, `pg_db_role_setting`, `pg_default_acl`, `pg_parameter_acl`, `pg_largeobject_metadata`, `pg_stat_ssl`; **not available** `pg_proc`, `pg_trigger`, `pg_language`, `pg_authid`, `pg_database`, `pg_locks`, `pg_stat_activity`, `pg_sequence(s)`. `has_*_privilege`, `aclexplode`, `pg_get_constraintdef`, `information_schema`: [D-silent]. | S9 |
| F17 | Data types: `bytea` max 1 MiB and **not indexable**; `bigint` only for identity/sequences, `CACHE` 1 or ≥ 65536; C collation only; system time zone UTC. [D] | S13, S14, S2 |
| F18 | DDL: one DDL statement per transaction, DDL and DML never mixed; `CREATE [UNIQUE] INDEX ASYNC` required on tables with rows (synchronous build on empty tables [T]), expression and partial indexes supported, failed unique build leaves an invalid index; `ALTER TABLE ADD CONSTRAINT` only CHECK/FK `NOT VALID` + `ALTER TABLE ASYNC … VALIDATE CONSTRAINT`; `SET NOT NULL` and `ALTER COLUMN TYPE` not listed; GRANT/REVOKE change the catalog (OC001 for others). [D] | S6, S7, S14 |
| F19 | Foreign keys (2026-08-26): CASCADE/RESTRICT/SET NULL, `KEY SHARE` taken implicitly on referenced rows. [D] Whether cascaded rows count toward the row limit is [D-silent] (S8 and S12 re-read 2026-12-13): assume they count until probed. | S8, S12 |
| F20 | Limits: 3,000 modified rows, 10 MiB, 5 min per transaction; 128 MiB query memory; 10,000 connections; 100 new connections/s (burst 1,000, not configurable); 10 schemas, 1,000 tables, 24 indexes per table; key size 1 KiB. [D] | S4 |
| F21 | Ambiguous commit: an error during COMMIT (for example XX000 "server unavailable") may hide a committed transaction; XX000 outside COMMIT leaves the connection usable and the whole transaction may be retried; retry with exponential backoff and jitter; make transactions idempotent or confirm the outcome first. [D] | S5 |
| F22 | Network: endpoints public by default with IAM as the primary control; PrivateLink connection and management endpoints exist; resource-based policies (conditions `aws:SourceVpc`, `aws:SourceVpce`, `aws:PrincipalArn`, …); Block Public Access; the account root user is never restricted by the resource policy; cross-account access not supported. Without a policy any IAM principal with DSQL permissions can connect, so an allow-only policy restricts nothing: an **explicit Deny** (for example `aws:PrincipalArn` not in the approved list) is required; changes are eventually consistent (about one minute). [D] | S20, S21 |
| F23 | Encryption at rest: AWS owned key by default, symmetric customer managed key optional; an inaccessible key makes the cluster unusable (`KMS_KEY_INACCESSIBLE`). [D] | S22 |
| F24 | Logging: CloudTrail data events for `DbConnect`/`DbConnectAdmin` (off by default); SQL audit logging to the customer's S3 via `dsql_audit.*`; `dsql_audit.log_parameter` off by default (bound values). [D] | S23 |
| F25 | Backup: PITR up to 35 days but **off by default** (release note 2026-12-10, which also adds restore of deleted clusters); AWS Backup with cross-Region and cross-account copies; restore always to a new cluster. [D] | S24, S12, S29 |
| F26 | Clock source of `now()`/`clock_timestamp()` and cross-node clock bounds: [D-silent]. | S2 |
| F27 | Control plane: `dsql:CreateClusterFromSource`/`StartRestoreJob` (restore → new cluster with a new `admin`), `dsql:CreateStream` (+ `iam:PassRole`, CDC of all rows to Kinesis), `PutClusterPolicy`/`DeleteClusterPolicy`, `UpdateCluster`, `UpdateClusterRecoveryConfiguration`, `AllowVendedLogDeliveryForResource`, `InjectError` exist and bypass every database privilege. [D] | S26, S12 |

## 4. Database architecture assessment

| Area | Assessment | Class |
| --- | --- | --- |
| Schema and relations | Tables, PK, CHECK, UNIQUE, composite FKs map to DSQL when created in `CREATE TABLE` [D]. Two systemic type changes: INT identity → BIGINT (F17), and every UNIQUE/indexed `bytea` digest → an indexable type (F17, section 5.4). | ADAPTATION / REDESIGN (digests) |
| Migration engine and history | Atomic "migration + version + validation" per transaction is impossible (F18). Needs a separate DSQL driver (section 7). | REDESIGN |
| Repository layer | Mostly standard SQL. Blocking unknowns: `RETURNING` (50 files) and data-modifying CTEs (F9). Known changes: `set_config` (7 files), advisory lock (1), `SKIP LOCKED` (1), `SET TRANSACTION` (1). | UNVERIFIED → ADAPTATION |
| Service layer | Business services rely on PostgreSQL waits (`FOR UPDATE`, fences) and do not retry; under DSQL they get 40001 and must retry (section 6). | ADAPTATION |
| Connection factory and lifecycle | Fits: new IAM token and connection per service call, never cached, connection life ≪ 60 min [D, C]. Token signer must change from `rds-db:connect` to the DSQL signer; database name is `postgres`. | ADAPTATION |
| Transaction management | Fixed snapshot isolation; fences already designed for it; retry classification must add DSQL codes. | ADAPTATION |
| Roles and privileges | Table privileges documented; column privileges, role membership and the ACL catalog functions [D-silent]. | UNVERIFIED (critical) |
| Functions and triggers | Triggers unsupported; SECURITY DEFINER documented, DML bodies not. | REDESIGN (triggers) / UNVERIFIED (definer) |
| Database security invariants | Fence/guard model transfers (section 6.2); validators that prove the invariants at start-up do not (section 5.2). | BLOCKER as is |
| Backup and restore | PITR 35 d + AWS Backup cross-Region copies [D]; restore drill [T]. | COMPATIBLE (D) |

## 5. Security layer compatibility (highest priority)

### 5.1 Authentication, roles and IAM binding

- **IAM ↔ database role binding.** DSQL binds a database role to an IAM role
  ARN (F12). This replaces Aurora's `rds_iam` membership, so the bounded
  `rds_iam` exception requested from agent A in D1-R2 is **not needed** on DSQL
  [D]. Capability isolation equals today's model only if each capability
  account is mapped to exactly one IAM role used by exactly one function [C].
  Because `dsql:DbConnect` has no database-role condition key, the
  `AWS IAM GRANT` mapping is the only control that keeps function X from
  connecting as capability Y. Mapping cardinality is [D-silent] → [T]
  (T-ROLE-03). ADAPTATION + UNVERIFIED.
- **The `admin` role** can grant itself any role and cannot be restricted
  inside the database (F11). It is the DSQL equivalent of a superuser.
  `dsql:DbConnectAdmin` must be denied to every workload by SCP and permission
  boundary, and allowed only to break-glass. Its use must alarm (CloudTrail
  data events, F24). ADAPTATION.
- **Unconnectable owner roles.** A DSQL role without an `AWS IAM GRANT` mapping
  cannot connect at all [D, F12]. DSQL may refuse NOLOGIN roles (F11), so
  "no IAM mapping" becomes the **primary** design for the definer role and
  the table owner; the validator proves it through `sys.iam_pg_role_mappings`
  instead of `rolcanlogin` [T]. Because `admin` can re-map any role at any
  time, the proof is only as strong as the control over `DbConnectAdmin`.
- **Audit administration.** Membership of `pg_dsql_audit_admin` lets a role
  change `dsql_audit.*` settings, including parameter logging (F11, F24). The
  validator must forbid it for every runtime and owner role.
- **GRANT, REVOKE, PUBLIC.** Table and schema grants [D]; `PUBLIC` revokes and
  `WITH GRANT OPTION` [D-silent] → [T]. ADAPTATION + UNVERIFIED.
- **Column privileges.** Used for every capability account (for example no
  `SELECT` of `password_credentials.verifier` outside the credential
  capability; the definer owner has no `SELECT` on `verifier`;
  `created_by_user_id` without UPDATE) [C]. [D-silent] (F10). If unsupported,
  the replacement is either views with restricted owners (views are supported;
  view owner semantics [T]) or definer functions; both need a new proof. **UNVERIFIED,
  becomes BLOCKER if T-PRIV-01 fails and no replacement is proven.**
- **SET ROLE / escalation.** DSQL allows `SET LOCAL role` (F11). A runtime
  account that is a member of any role could switch to it. Today's validators
  refuse every membership [C]; on DSQL this check must stay and run on
  `pg_auth_members` (available, F16). The SEC-V1-04 design makes the migration
  account a member of the definer role (INHERIT, SET) to transfer function
  ownership [C]; on DSQL the ownership transfer should be done by `admin`
  (which can grant itself the role) so that no login role keeps a membership.
  ADAPTATION + [T] (T-ROLE-04).
- **SECURITY DEFINER / INVOKER, ownership, search_path, EXECUTE.** See 5.3.
- **Start-up privilege validators.** See 5.2.
- **Activation vs activation-verifier separation.** The activation capability
  has reads and EXECUTE only; the envelope verifiers have no database account
  [C]. Both carry over unchanged if 5.3 holds. ADAPTATION.

### 5.2 Start-up validators and evidence strength — BLOCKER as is

`postgres_permissions.check_*`, `postgres_migrate.validate_schema` and
`validate_definer_functions` prove the security state before the application
serves requests (fail closed) [C]. They read `pg_proc` (definer owner,
`prosecdef`, `proconfig`, ACL and SHA-256 of `prosrc`), `pg_language`
(`postgres_migrate.py:2175` on SEC-V1-04), `pg_trigger`, `pg_database`,
`pg_sequences` (`postgres_permissions.py:592`, `:3025`),
`pg_db_role_setting`, `pg_default_acl`, `pg_parameter_acl`,
`pg_largeobject_metadata`, `aclexplode` and the `has_*_privilege` family.
On DSQL `pg_proc`, `pg_language`, `pg_trigger`, `pg_database` and
`pg_sequences` are unavailable; `pg_db_role_setting`, `pg_default_acl`,
`pg_parameter_acl` and `pg_largeobject_metadata` are available;
`aclexplode` and `has_*_privilege` are [D-silent] (F16).

Consequence: on DSQL the application **cannot prove** that the definer
functions have the pinned bodies, owner, `SECURITY DEFINER`, fixed
`search_path` and an EXECUTE ACL limited to the activation account. Running
without that proof would weaken the current evidence. Running with the
current validators fails closed (the service does not start).

Required: a DSQL validator built only on catalogs that DSQL supports, plus a
supported source for function definition, owner, security attribute and ACL
(candidates: `information_schema.routines`, `pg_get_functiondef`,
`has_function_privilege` — all [T]). If no supported source exists, the
definer boundary must be proven by behaviour tests at every deployment
(weaker) or the definer design must be replaced. **BLOCKER until T-CAT-01…04
pass.**

### 5.3 SECURITY DEFINER architecture (v013–v015, v022, v024)

| Function group | DSQL status |
| --- | --- |
| Trigger functions (note history, `updated_at` clock, `created_by`) | Cannot exist: no triggers (F6). REDESIGN (5.6). |
| v024 activation functions (`redeem_invitation`, `complete_account_activation`, `accept_invitation`) | `LANGUAGE sql`, `SECURITY DEFINER`, `SET search_path = pg_catalog, pg_temp`, `STRICT`, `VOLATILE` and multi-statement DML bodies are documented (F7). The final statement of each body is **chained data-modifying CTEs with `RETURNING`** — [D-silent] (F7, F9). |

v024-specific findings:

1. **Digest type.** The bodies compute `pg_catalog.sha256(bytea)` and look up
   `UNIQUE` `bytea` digests. `bytea` is not indexable on DSQL (F17), so the
   tables need another digest type (5.4), the bodies change and the pinned
   SHA-256 hashes change. A body change needs agent A's approval.
2. **`pg_temp` in `search_path`.** DSQL has no temporary tables [D, S2]; the
   setting is harmless but its acceptance is [T].
3. **Creation window.** v024 creates each function and revokes `PUBLIC`
   EXECUTE in the same transaction. On DSQL these are two DDL transactions
   (F18), so a window exists in which `PUBLIC` holds EXECUTE. Mitigations: run
   `ALTER DEFAULT PRIVILEGES … REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC` first
   (F8), keep `carelog_definer` without `USAGE` for `PUBLIC`, and keep every
   runtime account **unmapped** (no `AWS IAM GRANT` at all, so no live
   session can exist) until the validator passes. Relying on revocation
   instead is unsound, because privilege changes may reach live sessions only
   within up to an hour (F12). **UNVERIFIED** (T-FN-04).
4. **Lock ordering and the fresh clock.** The bodies take "locks" by UPDATE of
   the guard, organization and fence rows, then read `clock_timestamp()` once.
   On DSQL these UPDATEs do not wait; they make the transaction conflict at
   COMMIT with any concurrent writer of the same rows (F2). The materialised
   conflict pattern is preserved [C+D] **only under a precondition**: the
   decision runs on the BEGIN-time snapshot (F1), and a conditional UPDATE
   that matches zero rows in that snapshot creates no conflict (for example
   step 4, the fence of a pending identity that a concurrent transaction is
   creating). Correctness therefore rests entirely on "every writer that can
   change the evidence writes the platform guard, the organization row or the
   account fence that this call also writes", plus the uniqueness of
   `users.lower(email)` (F5: expression index, detection [D-silent]). Both are
   explicit inventory items for DSQL-ARCH-02. The reason for the fresh clock
   (an attacker inserting a lock wait between the clock reading and the
   writes) disappears because nothing waits; the **decision time** is the
   clock reading while the **visibility** is the BEGIN snapshot, and the gap
   from reading to COMMIT is bounded by the 5-minute transaction limit
   (PostgreSQL today: `idle_in_transaction_session_timeout = 0`). The
   remaining question is the DSQL clock source and skew (F26, T-CLK-01).
5. **Owner privileges.** The functions rely on the owner having exactly the
   needed column privileges (for example INSERT of `verifier` without SELECT).
   Depends on column privileges (5.1).

6. **Token transport guard.** `token_transport.REQUIRED_SETTINGS` (SEC-V1-04)
   demands `default_transaction_isolation` and `transaction_isolation` =
   `read committed`, `log_parameter_max_length` = `0`,
   `effective_schemas` = `{pg_catalog,public}` and zero unapproved entries in
   `pg_db_role_setting` [C]. On DSQL the isolation is fixed RR, the
   `log_parameter_*` settings do not exist, the schema should not be `public`
   (M41) and DSQL stores per-role `dsql_audit.*` settings in
   `pg_db_role_setting` (S23). **Every activation call fails closed on DSQL.**
   The guard must be redesigned with agent A: require
   `dsql_audit.log_parameter = off`, a safe `dsql_audit.log_parameter_max_size`
   (0 means "any size" when parameter logging is on), no `function` class
   logging of the definer calls, and no `pg_dsql_audit_admin` membership.
   REDESIGN.

Verdict: **UNVERIFIED (critical)**. If T-FN-01…05 pass, the v024 design is the
strongest available fit for DSQL, because it already keeps the decision and
every write in one statement. If DML bodies are not supported, the activation
boundary must be redesigned; moving it into the application is **not
accepted** (it would let a compromised activation runtime forge activations,
the exact threat v024 removes).

### 5.4 Single-use tokens, digests and atomic redemption

- `UNIQUE` on `bytea`: `sessions.token_digest`, `one_time_tokens.token_digest`,
  `mfa_challenges.challenge_digest`, `rate_limit_counters.bucket_id`,
  `invitations.token_digest`, `account_activations.process_digest` and further
  SEC-V1-04 tables [C]. Not possible on DSQL (F17). **REDESIGN REQUIRED**:
  store each digest as an indexable fixed-length value, for example lowercase
  hex `TEXT` with `CHECK (char_length(x) = 64 AND x ~ '^[0-9a-f]+$')`
  (regular expressions in SQL CHECKs are a project-level question; a plain
  length + `decode` round-trip CHECK is the alternative). The token format and
  the hash input do not change; only the storage encoding does. The change
  touches every authentication repository and the v024 bodies.
- **Concurrent single-use.** Single use is enforced by UNIQUE consumption
  markers plus fence/guard writes. On DSQL two concurrent inserts of the same
  marker conflict and only one commits [D, F5]; whether the loser sees 23505
  or 40001 is [D-silent]. The services must treat both as "refused, nothing
  written". Paths that use `ON CONFLICT DO NOTHING` without a retry turn
  "already consumed" into a 40001 at COMMIT. **UNVERIFIED (critical)**,
  T-CON-01.
- Protected replay answer, session proof check, credential version and session
  generation: all are conditional single statements guarded by UNIQUE
  constraints and append-only rows [C]; they transfer if F5 and F9 hold.

### 5.5 Account lifecycle

| Item | Current mechanism [C] | DSQL |
| --- | --- | --- |
| Atomic invitation redemption | Definer function, guard + fence writes, one decision statement, UNIQUE consumption | Preserved if 5.3/5.4 hold. [T] |
| Protected replay answer | Same request after commit returns the same organization, no second write | Same. [T] |
| Session proof check | One statement reads session, revocation, active flag, generation | Snapshot read, COMPATIBLE [C]. |
| Account activation | `complete_account_activation` definer function | As redemption. [T] |
| Password change and reset | Credential version bump + generation append in one transaction (SEC-V1-04) | Conflicts at commit instead of waits; retry. ADAPTATION. |
| MFA activation and recovery | Sequence UNIQUE + conditional inserts; recovery code consumption markers | ADAPTATION (digests 5.4) + [T]. |
| Session revocation | Phase 1 markers commit, phase 2 drains | COMPATIBLE [C]; revocation markers are new rows, validation reads them in one snapshot. |
| Credential version / session generation | Append-only `account_auth_state` with UNIQUE (user, generation) | Concurrent appends → one commits (F5 [T]). |
| Account fence architecture | Per-account and per-membership fence rows written by every state change | **Designed for snapshot isolation**; preserved under OCC [C+D]. Precondition: every writer that can falsify the evidence writes the same fence row — this is a code invariant to inventory in DSQL-ARCH-02. |
| Organization memberships | Composite FKs + membership fences | COMPATIBLE (FK [D], composite [T]). |
| Last-admin protection | `lock_user_administration` = `pg_advisory_xact_lock` + `count_other_active_*`; guard rows in SEC-V1-04 | Advisory lock unavailable (F4): replace by a guard-row UPDATE (the `admin_guard` pattern exists). Without it, two concurrent demotions can both commit (write skew, F3). **REDESIGN (small), blocks production until done.** |
| Concurrent activation and redemption attempts | Guard first, waits bounded by `lock_timeout` | No waits; losers get 40001 at commit; `lock_timeout` cannot be set (F15) and is not needed. |
| Role lockdown of a compromised runtime (`postgres_role_lockdown.py`) | `ALTER ROLE NOLOGIN`, `pg_terminate_backend`, `pg_stat_activity`, `pg_prepared_xacts` | None available (F15, F16). IAM deny of `dsql:DbConnect` + `AWS IAM REVOKE` stop **new** connections only; a live session of the attacker may stay authorized up to 60 min (F12) and cannot be listed or terminated. DSQL has no passwords a runtime could change (narrower F-04D-8), but the loss of session termination is a **net weakening**. Compensations to design: an in-database kill switch (a per-capability or global "lockdown" row that every protected transaction reads and that the lockdown procedure writes, so live sessions conflict or refuse), short Lambda timeouts. **REDESIGN, negative security effect, blocks production** [T: T-IAM-02, T-IAM-02b]. |

### 5.6 Audit trail and data immutability (triggers)

The note history (v013/v015/v022) is written by a SECURITY DEFINER trigger;
the business account has no INSERT on `visit_note_history`, so a compromised
business runtime cannot edit a note without leaving history [C]. The actor
comes from the custom setting `carelog.actor_user_id`, which DSQL would refuse
(F15). `created_by_user_id` immutability and `updated_at` also use triggers.

DSQL replacement that keeps the threat model: note edits only through a
SECURITY DEFINER write function that updates the note and inserts history in
one statement, with the actor as a parameter; the business account loses
UPDATE on `visit_notes.content`; `created_by_user_id` loses UPDATE by column
privilege or by the same function pattern; `updated_at` is set in the UPDATE
statements. Writing the history in application code is **not** an acceptable
replacement (a compromised runtime could skip it). **REDESIGN REQUIRED**,
depends on 5.1 (column privileges) and 5.3 (definer DML).

### 5.7 Cryptography

| Item | Assessment |
| --- | --- |
| AES-256-GCM, versioned AAD (61-byte v1), envelope encryption, organization key isolation, key registry, rotation and maintenance | Entirely application-side with KMS [C]; the database stores `bytea` ciphertext (≤ 1 MiB [D]) without indexes. **COMPATIBLE.** |
| AAD binding | AAD v1 binds `record_id` as a 64-bit integer and the organization id [C]. BIGINT ids are compatible. **Any data migration must preserve every id and organization id exactly**, otherwise ciphertexts fail authentication. [T: T-CRY-01] |
| KMS workload permissions | Unchanged by the database choice. The D1-R2 key policies use `aws:SourceVpce`; in a VPC-less design those conditions must be rewritten (CLOUD-ARCH scope). |
| Cluster encryption | AWS owned key or CMK (F23). A CMK couples availability to key state. Decision for CLOUD-ARCH; no security weakening either way. |
| Recoverability | PITR/backups up to 35 days + copies (F25): retired keys must stay usable (disabled, not deleted) for at least the longest backup retention, or restored data cannot be decrypted. ADAPTATION of the key retirement policy. |

Conclusion: the move does not weaken application-level encryption.

## 6. Transactions and concurrency

### 6.1 Mechanism support

| Mechanism | PostgreSQL today [C] | DSQL | Class |
| --- | --- | --- | --- |
| Isolation | READ COMMITTED default; RR READ ONLY for reports; validators and `token_transport` demand `read committed`; comments in v024, `lifecycle_support.py` ("each statement has its own snapshot") and the linearization text of `authorization.py` assume READ COMMITTED visibility | Fixed RR, snapshot at BEGIN (F1) | UNVERIFIED until the invariant inventory (6.2) |
| `FOR UPDATE` | Pessimistic, waits | Conflict at commit, treated as a write (F3) | ADAPTATION |
| Advisory lock | 1 use | Unavailable (F4) | REDESIGN (small) |
| `SKIP LOCKED` (auth capacity slots) | Concurrent callers take different slots | [D-silent]; nothing is locked, so all callers may pick the same slot and all but one fail at commit | REDESIGN |
| Rate-limit counters (`ON CONFLICT DO UPDATE` on hot rows) | Waits | Hot-row conflicts → 40001 under attack; fail closed → DoS amplification | ADAPTATION + [T] |
| OCC / serialization failures | 40001/40P01 retried in authorization and session services | 40001 carries OC000/OC001; 40P01 cannot occur | ADAPTATION |
| Savepoints | Not used [C] | [D-silent] | COMPATIBLE (not needed) |
| Multi-table atomic changes | One transaction | Atomic within 3,000 rows / 10 MiB / 5 min (F20) | COMPATIBLE for online paths; ADAPTATION for maintenance, GDPR erasure, imports |
| `statement_timeout`, `lock_timeout` | `set_config(…, true)` in 4 timeout repositories and the rate-limit store (7 files use `set_config` in total, also role lockdown and `update_visit_note.py`) | Not settable (F15) → error | ADAPTATION |
| Ambiguous commit | `SessionCommitUnknownError`, `COMMIT_UNKNOWN`, no automatic retry | Confirmed real (F21) | COMPATIBLE (design), ADAPTATION (error mapping) |
| Clock-based decisions | `clock_timestamp()` read once after the guard writes; application clock checked too | Clock source [D-silent] (F26) | UNVERIFIED |

### 6.2 Keeping lock-based security invariants under OCC

The rule that carries every invariant to DSQL: **two transactions that must not
both commit must write (or `FOR UPDATE`) at least one common row.** Snapshot
isolation then aborts one of them at commit (F2, F3). Under PostgreSQL READ
COMMITTED the same pairs are serialised by waits; on DSQL they are serialised by
aborts. Differences that matter:

1. Reads after a "lock" no longer see the other transaction's changes (the
   snapshot is fixed at BEGIN, F1). Safety is kept only by the commit
   conflict, so a check such as "another active admin exists" is safe only if
   both writers touch the guard row. The advisory-lock path breaks this (5.5).
   The statement in `authorization.py` that a committed change "is visible to
   the state read that follows it" is false on DSQL; only the commit conflict
   protects that path.
2. Phantoms are not protected by `FOR UPDATE` in either engine; existing
   designs use guard rows for set conditions [C].
3. Read-only transactions never conflict. `authorize_read` is ordered before a
   concurrent revocation, which is the documented contract today [C].
4. Business services that today rely on waits will see 40001 and must retry.

DSQL-ARCH-02 must inventory every invariant and name its common row.

### 6.3 Retry architecture

| Rule | Design |
| --- | --- |
| Unit of retry | The whole transaction, from authorization onwards, on a new connection (OC001 may retry on the same session). Every attempt re-reads state and the clock. `session_service` creates a new token per attempt; `account_activation._redeem` reuses its process token across attempts, which is harmless after a definite rollback but must be stated in the design [C]. |
| Retryable | SQLSTATE 40001 (incl. OC000, OC001) raised by any statement or by COMMIT: a definite rollback. XX000 raised **before** COMMIT (F21). 53400 (connection rate) only before any statement ran. |
| Not retryable | Any error or connection loss **during COMMIT** other than 40001 (e.g. XX000): outcome unknown → `COMMIT_UNKNOWN`, no automatic retry, no secret returned. 54000 (row/size/age limit) is deterministic: fail. Integrity violations: refuse. |
| Budget | 3–5 attempts, exponential backoff with full jitter, bounded by the existing operation budget (`operation_budget.py`); never longer than the Lambda timeout. Exhaustion fails closed. |
| Idempotency | **Does not exist today** (`git grep -i idempotency` finds no business mechanism) [C]. Business writes (visits, expenses, notes, trips) are not idempotent and will meet ambiguous commits on DSQL (F21). Required: a client idempotency key stored with a UNIQUE constraint per organization and actor, and an API contract to replay the stored result. **REDESIGN (schema + API), blocks production** (M43). Single-use tokens are their own idempotency key. |
| Replay | Retries never reuse a consumed token; the UNIQUE marker refuses it (5.4). |
| External side effects | The real design [C]: the notifier is called **after** the commit, with "no retry and no queue" (`notifications/delivery.py`), so a token is never delivered twice; `notifications/outbox.py` is a local file outbox for development and test only and is refused in production. Rule for DSQL: the retry wrapper must never enclose `deliver()` or any other external call. |
| Abuse | An attacker who forces conflicts on hot rows can only make requests fail closed, but the effect can be platform-wide: `platform_guard` is one row written by every redemption, activation and acceptance (v024), by recovery-set creation and by key rotation [C]; under "earliest commit wins" a user who repeatedly triggers guard writes aborts concurrent activations of everybody. Rate-limit counters must be sharded, and the guard needs per-user rate limits or a sharded design (T-CON-05, T-CON-06). |

The existing timeouts and fail-closed behaviour are not weakened: server-side
lock waits disappear, and client-side bounds (operation budget, TCP user
timeout, Lambda timeout) plus the DSQL 5-minute transaction limit remain.
Whether a client cancel request is honoured is [T].

## 7. Migration architecture

| Topic | Finding |
| --- | --- |
| Current engine | One transaction per migration with version row and full validation; `LOCK TABLE` in v014, v017, v018, v021, v022, v023; data-modifying steps inside migrations [C]. Not usable on DSQL (F18). |
| Atomicity | Lost: one DDL per transaction, DDL and DML separate, async indexes and constraint validation. A migration becomes a sequence of steps. |
| FK and CHECK | In `CREATE TABLE`: supported. Added later: `NOT VALID` + async `VALIDATE` (F18). |
| Indexes | `CREATE [UNIQUE] INDEX ASYNC` on tables with rows (synchronous on empty baseline tables [T]), wait with `sys.wait_for_job`, check `indisvalid`; a failed unique build leaves an invalid index to drop (F18). |
| Data load | Loading PostgreSQL data with preserved ids (AAD, 5.7) needs `OVERRIDING SYSTEM VALUE` for identity columns and a sequence restart above the maximum id, in batches under 3,000 rows [T: T-MIG-05]. |
| Interrupted migrations | Must resume: each step idempotent (`IF NOT EXISTS`, catalog check before act), step state in a journal table. |
| History and checksums | Today: version set + schema validation, no content checksum. DSQL: a step journal (version, step, SHA-256 of the step text, state, timestamps) plus the DSQL schema validator; a changed step text refuses to run. |
| Locking during migration | No `LOCK TABLE`, and revoking IAM does **not** end live sessions (F12), so revocation alone is not an exclusion. Options: deny `DbConnect` and wait out a drain of at least 60 minutes (the maximum connection lifetime), or an in-database maintenance fence row that every protected transaction reads and the migration writes, so a live session conflicts or refuses. Neither gives proof that no session remains (no `pg_stat_activity`). |
| Permissions application | GRANT/REVOKE are separate catalog transactions (F18) whose effect on live sessions may lag up to an hour (F12). Order them so every intermediate state is less privileged (revoke first, grant last), and keep runtime roles **unmapped** (no `AWS IAM GRANT`) until the DSQL validator passes. |
| Recommendation | **A separate DSQL migration driver and a separate DSQL baseline series** that creates the final schema directly (BIGINT ids, text digests, constraints inline, no triggers), followed by forward-only steps. Do not port v001–v025 one by one. Numbering of the DSQL series is a DSQL-ARCH-02 decision; no number is reserved here. |
| PROFILE v025 | `ADD COLUMN … NOT NULL DEFAULT … CHECK` on an existing table: inline constraint and NOT NULL on `ADD COLUMN` are [T]; in the DSQL baseline the column belongs in `CREATE TABLE`. v025 reservation unchanged. |
| SEC-V1-04 integration | v023/v024 are unapproved WIP. The DSQL baseline must include their final approved form; any body change (5.3, 5.4) needs agent A's approval and new pinned hashes. |
| Recovery from failure | Forward-fix by default; catastrophic failure → PITR to a new cluster (F25) and endpoint switch. |

## 8. Backend and privacy impact

| Area | Impact |
| --- | --- |
| Clients and services | `FOR UPDATE` + no retry today → retries needed. C collation changes the Finnish sort order of name lists (ä, ö): sort in the application. ADAPTATION. |
| Visits, weekly plan | Same as above; `MAX_INT_VALUE` checks re-checked for BIGINT. ADAPTATION. |
| Routes and GPS trips | GPS-02 engine is pure Python [C]; trip writes small. COMPATIBLE. |
| Reporting and statistics | Read-only RR transactions; `SET TRANSACTION` → `BEGIN … READ ONLY`; 128 MiB query memory and 5 min per transaction (F20) bound large reports [T]. ADAPTATION. |
| Receipt store (future) | Binary content must not go into `bytea` beyond 1 MiB; S3 objects with DB metadata. Design constraint. |
| Alias / Kutsumanimi model, person profile (later) | No special SQL features [C]. COMPATIBLE. |
| Organization isolation | Application checks + composite FKs; RLS not used [C]. The known gap (shared business account can read every organization with direct SQL) remains on both engines. On DSQL isolation is **UNVERIFIED** until composite FKs (T-SQL-04) and column privileges (T-PRIV-01) are proven, and it is additionally exposed to control-plane bypasses (F27: restore to a new cluster with a new `admin`, CDC streams of all rows) that need an SCP and permission-boundary deny list (M44). |
| GDPR erasure and access requests | Erasure with cascades can exceed 3,000 rows (F20, F19): resumable batched erasure with a tombstone so that the subject is never half-visible. Deleted data stays in PITR/backups up to their retention (F25): the privacy notice must state it (as with Aurora). ADAPTATION. |
| Audit | 5.6 + CloudTrail data events + SQL audit without parameters (F24). |
| Email identity (`lower(email)`) | Under the C collation `lower()` changes ASCII letters only [P]; Python normalisation is Unicode-aware. Non-ASCII addresses could then differ in case and create two identities for one mailbox or miss a pending identity in v024 (`lower(u.email) = i.email_key`). `validate_email` allows non-ASCII [C]. In addition, the only expression unique index (`uq_users_email ON users (lower(email))`, v001:41) is outside the documented conflict-key rule (F5), while `account_activation.py` relies on it ("a concurrent redemption of the same address… won"). **UNVERIFIED (critical: duplicate identities).** Preferred: a stored canonical `email_key` column with a plain UNIQUE constraint, ASCII-only addresses (IDN domains as punycode). Decision for agent A. |
| Disaster recovery | PITR up to 35 d **but off by default**: enable it explicitly and deny `UpdateClusterRecoveryConfiguration` to workloads; cross-Region/cross-account AWS Backup copies (F25); multi-Region clusters exist (synchronous commit across two active Regions + witness) but are not needed for 1.0. |
| Multi-tenant future | Single database `postgres`, max 10 schemas, 1,000 tables (F20): schema-per-tenant is not viable; the current shared-schema `organization_id` model is the right one. No blocker. |

## 9. VPC-less serverless (database part)

| Topic | Assessment |
| --- | --- |
| Lambda → DSQL | Public endpoint over TLS with an IAM token (F13, F14, F22). No VPC, ENI or NAT needed. |
| Token lifecycle | New token per connection, 15 min, signed locally; connection ≤ 60 min [D]. Matches the existing provider contract. |
| TLS and server identity | `verify-full` against the public endpoint name with Amazon Root CA 1 pinned (F14); SNI requires libpq ≥ 14 in the bundled psycopg (check). With PrivateLink `verify-full` is impossible (F14), which favours the public endpoint for server identity. |
| Runtime role separation | One IAM role per function, one database role per IAM role (5.1). |
| Connection reuse | Per service call today. Reuse inside a warm Lambda is possible only with a max age < 60 min and is not needed for 1.0. |
| Concurrency and quotas | 100 new connections/s, burst 1,000, 10,000 connections (F20). Fine for 1.0 with reserved concurrency; one connection per service call means multiple connects per request [T load]. |
| Audit and sensitive parameters | `dsql_audit.log_parameter` must stay off for every role that sends raw tokens; the token-logging guard on SEC-V1-04 already reads `dsql_audit.log_parameter` [C] but also demands PostgreSQL `log_parameter_*` role settings that DSQL does not have → adapt to the DSQL settings and alarm on audit configuration changes. |
| Network attacks on the database | The endpoint is reachable from the internet. Unauthenticated callers cannot connect without a valid SigV4 token for a mapped role [D]. Whether failed attempts consume the shared 100/s connection-rate quota is [D-silent] → T-NET-02 (availability attack). |

**Is there a security gap without VPC/PrivateLink?** Yes, one that IAM and TLS do
not fully close: **stolen temporary credentials of a function role are usable
from anywhere** until they expire, whereas the D1-R2 design (PrivateLink +
`aws:SourceVpce`) made them useless outside the VPC. Lambda outside a VPC has
no stable source address, so `aws:SourceIp` cannot replace it. Further parts
of the residual risk:

- A session opened with stolen credentials survives revocation for up to
  60 minutes and cannot be terminated (F12, 5.5).
- Without a resource policy any principal with DSQL permissions can connect;
  an allow-only policy restricts nothing. An **explicit Deny** for every
  principal outside the approved role ARNs is required, and policy changes
  are eventually consistent (F22).
- A compromised VPC-less Lambda has general internet egress, not only DNS:
  data can leave directly.
- Control-plane exfiltration (F27): restore to a new cluster, CDC streams,
  removal of the cluster policy.

Controls that remain: per-capability roles (small blast radius), no
long-term keys, explicit-Deny resource policy with Block Public Access, SCP
and permission-boundary denial of `DbConnectAdmin` and of the F27 actions,
CloudTrail `DbConnect` data events and control-plane alarms, an in-database
kill switch (5.5), short function timeouts. The gap is **not a
database-compatibility blocker** but a **risk acceptance decision for agent A
and the user**. Option for CLOUD-ARCH: a VPC with a DSQL
PrivateLink connection endpoint only for the highest-risk functions
(`activation`, `credential`), at the cost of interface endpoints and of
`verify-full` (F14). The DNS-exfiltration controls of D1-R2 also disappear
without a VPC (outside database scope).

## 10. Compatibility matrix

Column abbreviations: **Ref** = source code reference, **AWS** = source id
(section 15), **Prod?** = blocks production use until resolved.

| # | Feature / component | Current PostgreSQL implementation | DSQL documented support | Ref | AWS | Class | Security impact | Required change | Verification | Prod? |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| M01 | IAM authentication | Aurora `rds_iam` token mode, new token per connection | DSQL token, 15 min, connect-time only [D] | `database/workload_credentials.py`, `postgres_connection.py` | S15, S17 | ADAPTATION | Positive (no stored secret) | DSQL signer, db `postgres` | T-IAM-01 | No |
| M02 | TLS server identity | `verify-full`, pinned root fingerprints, TLS ≥ 1.2 | TLS ≥ 1.2 required; Amazon Root CA 1, verify-full recommended, SNI required; no verify-full via PrivateLink [D] | `database_settings.py` | S18, S19, S21, S28 | ADAPTATION | High | Pin Amazon Root CA 1, libpq ≥ 14 | T-TLS-01 | No |
| M03 | IAM ↔ DB role isolation | 1 account per capability | `AWS IAM GRANT`, cardinality [D-silent], no role condition key | `postgres_permissions.RUNTIME_CAPABILITIES` | S16, S26 | ADAPTATION + UNVERIFIED | Critical | 1 IAM role ↔ 1 DB role | T-ROLE-03 | Yes |
| M04 | Administrative role | Superuser only in tests; Aurora `rds_superuser` | `admin` unrestricted, self-grant of any role | — | S15, S25 | ADAPTATION | Critical | Break-glass only, SCP deny, alarm | IAM policy test | No |
| M05 | NOLOGIN roles, role membership, `SET ROLE` | Definer role NOLOGIN; migrator member (INHERIT, SET); validators forbid memberships | [D-silent]; `SET LOCAL role` exists | `postgres_permissions.DEFINER_ROLE`, `postgres_role_lockdown.py` | S1, S19, S25 | UNVERIFIED | Critical (escalation) | Ownership by admin, no login-role memberships | T-ROLE-01, 02, 04 | Yes |
| M06 | Table/schema GRANT, REVOKE, PUBLIC, default privileges | Exact per account | Schema/table grants, default privileges [D]; PUBLIC [D-silent] | `postgres_permissions.py` | S16, S1, S12 | ADAPTATION + UNVERIFIED | Critical | — | T-PRIV-02, 03 | Yes |
| M07 | Column privileges | Every capability account | [D-silent] | `APP_COLUMN_PRIVILEGES`, capability maps | S1 | UNVERIFIED (→ BLOCKER if absent) | Critical (verifier secrecy) | Views or definer functions if absent | T-PRIV-01 | Yes |
| M08 | SECURITY DEFINER with DML bodies | v024, three functions | Definer, search_path, multi-statement DML bodies [D]; chained DML CTE with RETURNING [D-silent]; language contradiction | `v024_activation_functions.py` | S10, S11, S12 | UNVERIFIED (critical) | Critical (activation forgery) | Body rewrite for digests | T-FN-01…05 | Yes |
| M09 | Function owner, EXECUTE, PUBLIC revoke in creation txn | Same transaction | OWNER TO, ROUTINE grants [D]; 1 DDL/txn | v024 `upgrade` | S27, S1, S6, S25 | UNVERIFIED | High (window; privilege changes may lag up to 1 h) | Default privileges first, runtime roles unmapped until validated | T-FN-04 | Yes |
| M10 | Start-up catalog validators | `pg_proc`, `pg_language`, `pg_trigger`, `pg_database`, `pg_sequences`, `aclexplode`, `has_*` | `pg_proc`, `pg_language`, `pg_trigger`, `pg_database`, `pg_sequences` absent; `pg_db_role_setting`, `pg_default_acl` present; `aclexplode`, `has_*` [D-silent] | `postgres_permissions.check_*`, `postgres_migrate.validate_*` | S9 | **BLOCKER** | Critical (no proof) | DSQL validator | T-CAT-01…04 | Yes |
| M11 | Triggers (6) and audit history | Definer trigger writes history | Unsupported [D] | v001, v002, v005, v013–v015, v022 | S2 | REDESIGN | High (audit trail) | Definer write functions, column privileges | T-AUD-01 | Yes |
| M12 | Custom/session settings | `set_config` of timeouts and `carelog.actor_user_id` | Fixed list; others error [D] | 7 files (4 timeout repositories, rate-limit store, role lockdown, `update_visit_note.py`) | S19 | ADAPTATION | Neutral | Remove under DSQL; parameters instead | T-SET-01 | No |
| M13 | Raw-token logging and transport guard | `REQUIRED_SETTINGS` demands RC, `log_parameter_*` = 0, `{pg_catalog,public}`, no role settings | No PG logs; `dsql_audit.*` stored in `pg_db_role_setting` [D]; isolation RR | `token_transport.py`, `select_token_logging_settings.py`, `postgres_permissions.APPROVED_*` | S23, S2 | REDESIGN (agent A approval) | Critical (token leak; today every activation fails closed) | Guard on `dsql_audit.log_parameter`, `log_parameter_max_size`, `function` class, `pg_dsql_audit_admin` | T-LOG-01 | Yes |
| M14 | Isolation level and visibility assumptions | READ COMMITTED; comments and contracts assume per-statement snapshots | Fixed RR, snapshot at BEGIN [D] | `reporting_source.py`, `authorization.py`, `lifecycle_support.py`, v024 | S2, S1, S3 | UNVERIFIED (invariant inventory) | High (write skew) | Common-row inventory, adjust checks and BEGIN | T-ISO-01 | Yes |
| M15 | `FOR UPDATE` | 15 files, waits | Optimistic, conflict at commit [D] | business and auth repositories | S3 | ADAPTATION | Kept if common rows | Retries | T-CON-02 | No |
| M16 | Advisory lock | `lock_user_administration` | Not available [D-silent/lock-free] | `lock_user_administration.py` | S3 | REDESIGN (small) | High (last admin) | Guard row | T-CON-03 | Yes |
| M17 | `SKIP LOCKED` capacity slots | Auth capacity pool | [D-silent], no locks | `acquire_capacity_slot.py` | S3 | REDESIGN | High (anti-abuse) | New slot algorithm | T-CON-04 | Yes |
| M18 | Rate-limit counters | `ON CONFLICT DO UPDATE`, hot rows | ON CONFLICT [D]; hot-row conflicts | `reserve_rate_limit_counter.py` | S1, S3 | ADAPTATION + UNVERIFIED | Medium (DoS amplification) | Sharding, bounded retry | T-CON-05 | No |
| M19 | Concurrent UNIQUE inserts | Single-use markers | Error code [D-silent] | consumption repositories | S3 | UNVERIFIED (critical) | Critical (single use) | Map 23505 and 40001 | T-CON-01 | Yes |
| M20 | `bytea` UNIQUE digests | ≥ 7 tables | `bytea` not indexable [D] | v017–v020, v023 | S13 | REDESIGN | Critical | Text digests | T-TYP-01 | Yes |
| M21 | Identity keys | `INT GENERATED … IDENTITY` | BIGINT only, CACHE 1/≥65536 [D] | all tables | S14 | ADAPTATION | AAD id preservation | BIGINT, CACHE 1 | T-CRY-01 | No |
| M22 | `RETURNING`, data-modifying CTEs | 50 files; v024 | [D-silent] | repositories, v024 | S1 | UNVERIFIED (critical) | Indirect | None if supported | T-SQL-01, 02 | Yes |
| M23 | `ON CONFLICT` | 36 files | Syntax supported [D]; under OCC `DO NOTHING` can end in 40001 at COMMIT | repositories | S1, S12, S3 | ADAPTATION + [T] | Medium (refusal semantics) | Retry or map to "refused" | T-SQL-03, T-CON-01 | No |
| M24 | FKs incl. composite organization FKs | v022 | Supported 2026-08-26 [D]; composite [D-silent] | v022 | S8 | ADAPTATION + UNVERIFIED | High (organization integrity) | — | T-SQL-04 | Yes |
| M25 | CHECK, NOT VALID, async validate | Inline and `ALTER` | Inline; ALTER only NOT VALID [D] | v008, v010, v025 | S14 | ADAPTATION | — | Inline in baseline | T-MIG-02 | No |
| M26 | Email uniqueness `lower(email)` | Unique expression index, `email_key` | Expression unique index ASYNC [D]; C collation; concurrent detection via expression index [D-silent] | v001:41, v023, v024, `account_validation.py`, `account_activation.py` | S7, S2, S3 | UNVERIFIED (critical) | High (duplicate identities) | Stored canonical `email_key` + plain UNIQUE, ASCII-only | T-TYP-02, T-SQL-05 | Yes |
| M27 | Expression indexes | One (`uq_users_email`, v001:41); no partial index found | Supported [D] | v001 | S7, S12 | COMPATIBLE (D) for definition; concurrency see M26 | — | ASYNC | T-MIG-01 | No |
| M28 | Migration engine | Atomic per migration | 1 DDL/txn, no LOCK TABLE [D] | `postgres_migrate.apply_migrations` | S6 | REDESIGN | High (intermediate states) | DSQL driver + journal | T-MIG-01…04 | Yes |
| M29 | Temp tables, TRUNCATE | Not used (only `pg_temp` in search_path) | Unsupported [D] | — | S2 | COMPATIBLE (C) | — | — | — | No |
| M30 | Compromised-runtime lockdown | NOLOGIN + terminate | IAM revoke stops new connections only; live sessions up to 60 min; no terminate [D] | `postgres_role_lockdown.py` | S15, S16, S25, S9 | REDESIGN | **Negative** (attacker session survives) | IAM runbook + in-database kill switch | T-IAM-02, T-IAM-02b | Yes |
| M31 | Transaction size limits | No limit | 3,000 rows, 10 MiB, 5 min [D] | maintenance deletes, GDPR | S4 | ADAPTATION | Medium | Batching | T-LIM-01 | No |
| M32 | Connection model and quotas | Per service call | 100/s, 10,000 [D] | `postgres_connection.py` | S4 | ADAPTATION + UNVERIFIED | Medium (availability) | Load test | T-NET-02, T-LOAD-01 | No |
| M33 | Commit outcome and retry codes | 40001/40P01 retried, commit unknown | OC000/OC001→40001, XX000 ambiguous [D] | `authorization.py`, `session_service.py` | S3, S5 | ADAPTATION | High (double effect) | Error mapping | T-RTY-01 | No |
| M34 | Database clock | `clock_timestamp()` fresh clock | [D-silent] | v024, session checks | S2 | UNVERIFIED | Medium (expiry) | — | T-CLK-01 | No |
| M35 | Application crypto | AES-GCM, AAD v1, KMS envelopes | `bytea` ≤ 1 MiB [D] | `security/aead.py`, `aad.py`, `envelope.py` | S13 | COMPATIBLE (C) | None | — | T-CRY-01 | No |
| M36 | Encryption at rest | (Aurora: storage encryption) | AWS key or CMK [D] | — | S22 | COMPATIBLE (D) | — | Decision | — | No |
| M37 | Backup, PITR, DR | Planned Aurora PITR | PITR ≤ 35 d **off by default**, AWS Backup copies [D] | — | S24, S12, S29 | ADAPTATION | Key retention; recovery config tampering | Enable PITR, deny `UpdateClusterRecoveryConfiguration` | T-DR-01 | No |
| M38 | Audit logging | — | CloudTrail data events, SQL audit [D] | — | S23 | COMPATIBLE (D) | Detection | Enable, no parameters | T-LOG-01 | No |
| M39 | Network exposure (VPC-less) | D1-R2: PrivateLink-only VPC | Public endpoint + IAM, RBP, BPA [D] | `infra/design/architecture.md` | S20, S21 | ADAPTATION + risk decision | High (stolen credentials) | RBP, SCP, alarms | T-NET-01 | Decision |
| M40 | Collation | Docker default en_US.utf8 | C only [D] | list queries | S2 | ADAPTATION | None | Sort in application | T-TYP-02 | No |
| M41 | Database and schema layout | db `carelog`, `public` | One db `postgres`, ≤ 10 schemas, admin owns `public` [D] | `CARELOG_PG_DATABASE`, `check_schema` | S2, S4 | ADAPTATION | Ownership | Own schema owned by migrator | T-MIG-01 | No |
| M42 | Reporting reads | RR READ ONLY | 128 MiB, 5 min [D] | `reporting_source.py` | S4 | ADAPTATION | — | Bounded periods | T-LOAD-01 | No |
| M43 | Idempotency of business writes | None [C] | Ambiguous commits are real (F21) [D] | business services and API | S5 | REDESIGN (schema + API) | High (duplicate records) | Idempotency key + stored result | T-RTY-01 | Yes |
| M44 | Control-plane bypass | Not applicable (Aurora had equivalents under D1-R2 SCPs) | Restore, CDC streams, cluster policy, recovery config actions (F27) [D] | `infra/iam/*` (CLOUD-ARCH) | S26, S12 | ADAPTATION | Critical (all organizations' data) | SCP + permission-boundary deny, alarms | T-CTL-01 | Yes |
| M45 | `platform_guard` hot row | One row written by all activation paths and key rotation | Earliest commit wins [D] | v024, `insert_recovery_set`, `lifecycle_support.py` | S3 | ADAPTATION + [T] | Medium (platform-wide DoS) | Per-user rate limits or sharding | T-CON-06 | No |
| M46 | Organization isolation (overall) | Application + composite FKs | Depends on M07, M24, M44 | `services/authorization.py`, v022 | — | UNVERIFIED | Critical | — | T-SQL-04, T-PRIV-01, T-CTL-01 | Yes |

## 11. Risk analysis

| # | Risk | Type | Rating | Mitigation |
| --- | --- | --- | --- | --- |
| R1 | Definer functions with DML bodies unsupported (M08, M22) | Security blocker | High | Test first (P1); fallback redesign keeps the boundary in the database |
| R2 | No catalog proof of definer functions (M10) | Security blocker | High | DSQL validator; behaviour tests at deployment as interim, weaker |
| R3 | Column privileges unsupported (M07) | Security blocker | High | Views/definer functions; re-proof |
| R4 | Write skew where a code path lacks a common row (6.2) | Integrity | Medium | DSQL-ARCH-02 invariant inventory; concurrency test suite on DSQL |
| R5 | Digest re-encoding error (M20) | Integrity / security | Medium | Single conversion function, tests on both engines |
| R6 | Data migration changes ids (M21) | Crypto / integrity | High | Preserve ids; decrypt-all verification after load |
| R7 | Stolen function credentials usable off-network; general internet egress from a compromised function (M39) | Security | Medium–high | Risk decision; explicit-Deny RBP, alarms, optional PrivateLink for high-risk functions |
| R8 | Hot-row conflicts under attack (M17, M18) | Availability | Medium | Sharding, bounded retries |
| R9 | Connection-rate quota exhausted by unauthenticated attempts (M32) | Availability | Unknown | T-NET-02; CloudTrail alarms |
| R10 | Non-atomic migrations leave partial state (M28) | Migration | Medium | Journal, idempotent steps, maintenance window, PITR |
| R11 | Documentation drift: DSQL changes monthly; contradictions (F7) | Dependency | Medium | Re-verify before each gate; pin tested behaviour in tests |
| R12 | Single vendor, DSQL-specific SQL (ASYNC, IAM mapping) | Lock-in | Low–medium | Keep PostgreSQL 16 as development and fallback; dialect isolated in the migration driver |
| R13 | Cost: retries and per-call connections raise DPU usage; CloudTrail data events are billed | Cost | Low | Measure in P6; pricing not verified in this phase |
| R14 | GDPR: backups keep erased data up to retention (F25) | Privacy | Low | Retention statement; shortest retention that meets DR |
| R15 | Attacker session survives revocation up to 60 min, cannot be terminated (M30) | Security | High | In-database kill switch, short timeouts; T-IAM-02b |
| R16 | Control-plane bypass: restore with new `admin`, CDC streams, policy removal (M44) | Security / privacy | High | SCP and permission-boundary deny list, CloudTrail alarms |
| R17 | `platform_guard` hot row used for platform-wide denial of activations (M45) | Availability | Medium | Per-user rate limits, sharding; T-CON-06 |
| R18 | Ambiguous commits duplicate non-idempotent business writes (M43) | Integrity | Medium | Idempotency keys |
| R19 | Token-transport guard fails closed on DSQL → no activation possible until redesigned (M13) | Availability / security | High | Redesign with agent A before any trial of activation |

## 12. Verification plan (later, isolated, synthetic data)

Preconditions: a separate nonprod AWS account, single-Region cluster,
synthetic data only, budget alarm, no production data, no shared credentials,
cluster deleted after the trial. **Not executed in this phase.**

| Phase | Tests | Pass criterion |
| --- | --- | --- |
| P0 Setup | IAM roles per capability, IAM mappings, RBP + BPA, CloudTrail data events, SQL audit to S3 without parameters | Setup reproducible from code |
| P1 SQL semantics | T-SQL-01 `RETURNING` on INSERT/UPDATE/DELETE; T-SQL-02 chained data-modifying CTEs; T-SQL-03 `ON CONFLICT DO UPDATE` with `EXCLUDED`; T-SQL-04 composite FKs with CASCADE/RESTRICT; T-TYP-01 UNIQUE on `bytea` refused, text digest UNIQUE works; T-TYP-02 `lower()` on non-ASCII under C; T-SQL-05 concurrent duplicates through the `lower(email)` expression unique index; T-SET-01 `set_config` of each used setting | Exact PostgreSQL-equivalent results or a documented replacement |
| P1 Functions | T-FN-01 `LANGUAGE sql` SECURITY DEFINER with multiple statements and DML CTE; T-FN-02 owner rights used, caller rights not; T-FN-03 fixed `search_path` (incl. `pg_temp`); T-FN-04 EXECUTE window after CREATE, default-privilege revoke; T-FN-05 STRICT/NULL handling | Activation definer behaves as on PostgreSQL |
| P1 Catalog | T-CAT-01 function definition/owner/`prosecdef` source; T-CAT-02 `has_*_privilege`, `aclexplode`; T-CAT-03 `pg_auth_members`, `sys.iam_pg_role_mappings`; T-CAT-04 index/constraint definitions | A complete DSQL validator is possible |
| P2 Privileges | T-PRIV-01 column GRANT/REVOKE enforced for SELECT/INSERT/UPDATE; T-PRIV-02 PUBLIC revokes; T-PRIV-03 default privileges; T-ROLE-01 NOLOGIN; T-ROLE-02 role membership + `SET LOCAL role` refused without membership; T-ROLE-03 IAM mapping cardinality and cross-role connect refused; T-ROLE-04 ownership transfer by admin | Every current capability matrix holds; no escalation path |
| P2 Security invariants | Port the existing attack suites to DSQL: `test_definer_boundary_attacks`, `test_definer_race_attacks`, `test_definer_owner_attacks`, `test_credential_compromise_attacks`, `test_session_revocation_attacks`, `test_redemption_adoption_attacks`, `test_organization_isolation`, `test_parallel_isolation`, `test_role_configuration_attacks`, `test_auth_generation_integrity`, `test_lifecycle_concurrency` (SEC-V1-04 branch) | All pass unchanged in intent |
| P3 Concurrency | T-CON-01 concurrent duplicate marker insert (one commit, code recorded); T-CON-02 `FOR UPDATE` pairs; T-CON-03 concurrent last-admin demotions; T-CON-04 capacity slots; T-CON-05 hot counters under load; T-CON-06 repeated guard writes vs concurrent activations; T-ISO-01 write-skew probes; T-RTY-01 fault injection at COMMIT (connection cut) → unknown outcome, no duplicate | Every invariant holds; no double effect |
| P3 Clock | T-CLK-01 `clock_timestamp()` vs Time Sync over many connections; monotonicity within a transaction | Skew below the policy tolerance |
| P4 Migrations | T-MIG-01 baseline on empty cluster; T-MIG-02 NOT VALID + validate; T-MIG-03 interruption at every step and resume; T-MIG-04 changed step text refused; T-MIG-05 id-preserving load (`OVERRIDING SYSTEM VALUE`, sequence restart) | Resumable, idempotent, validated |
| P5 Operations | T-IAM-01 token expiry/connection lifetime; T-IAM-02 `AWS IAM REVOKE` and IAM deny refuse new connections; T-IAM-02b the same on an **open** connection: measure how long the live session keeps access, and the effect of a GRANT/REVOKE change on it; T-CTL-01 SCP/permission boundary refuse the F27 actions to workloads; T-TLS-01 CA and `verify-full`; T-LOG-01 no bound values in audit logs, `DbConnect` events present; T-AUD-01 note history via definer write function; T-DR-01 PITR to new cluster + decrypt-all; T-CRY-01 data load with id preservation + decrypt-all; T-NET-01 RBP/BPA refuse a foreign principal; T-NET-02 failed connection flood vs quota | All pass |
| P6 Load and cost | T-LOAD-01 1.0 peak with retries; T-LIM-01 erasure and maintenance batches | Latency, conflict rate and DPU cost recorded |

## 13. Decisions

| Decision | Result |
| --- | --- |
| **A. DSQL-ARCH-01 analysis** | GO after the review corrections (applied in this version), with the coverage limits of section 1. |
| **B. Conditional architectural suitability of Aurora DSQL** | **CONDITIONAL.** Suitable for Sujuvast 1.0 only if (1) P1 and P2 pass for M05, M07, M08, M09, M10, M14, M19, M22, M24, M26; (2) the redesigns M11, M13, M16, M17, M20, M28, M30 and M43 are completed without moving any security boundary into the application; (3) a session-termination/drain strategy (in-database kill switch) replaces `pg_terminate_backend`; (4) the control-plane deny set (M44) is in place; (5) agent A and the user accept the VPC-less residual risk (section 9). If M08 or M10 cannot be proven, DSQL is NOT suitable without a new activation design approved by agent A. |
| **C. Production approval of Aurora DSQL** | **NO-GO.** Not possible from documentation and source analysis. Requires P0–P6 and gates A, B, D. |
| ADR-06 conflict | ADR-06 (accepted: Aurora PostgreSQL Serverless v2; DSQL NO-GO for 1.0) and ADR-07 (full PrivateLink) conflict with the new target. They are not changed in this phase; the user decides. |

## 14. Independent review

Reviewer: separate read-only agent (Opus 5.5, high effort), 2026-12-11. It
re-read the AWS pages and the SEC-V1-04 code. Verdict: "not acceptable as is";
decision C justified and reinforced; decision B can stand with extended
conditions; no new definitive BLOCKER beyond M10. Agent D re-checked the code
claims of findings 3, 9, 14 and 15 before correcting.

| # | Severity | Finding | Correction in this version |
| --- | --- | --- | --- |
| 1 | CRITICAL | IAM revocation does not end live sessions; GRANT/REVOKE may lag up to an hour; no session termination | F12, 5.3(3), 5.5, §7, §9, M09, M30, R15, T-IAM-02b |
| 2 | MAJOR | Multi-statement DML function bodies are documented | F7, 5.3, M08 |
| 3 | MAJOR | Catalog list wrong (4 available, `pg_language`/`pg_sequences` missing) | F16, 5.2, M10 |
| 4 | MINOR | CA (Amazon Root CA 1), verify-full and SNI documented | F14, §9, M02 |
| 5 | MAJOR | PITR off by default (release note 2026-12-10) | F25, §8, M37, S12, S29 |
| 6 | MINOR | Snapshot at BEGIN; INSERT/INSERT conflict documented; key-column rule | F1, F5, 5.4 |
| 7 | MINOR | Created roles must have LOGIN | F11, 5.1 |
| 8 | MINOR | XX000 before COMMIT retryable | F21, 6.3 |
| 9 | MAJOR | `token_transport.REQUIRED_SETTINGS` fails closed on DSQL; RC assumptions in comments and contracts | 5.3(6), 6.1, 6.2, M13, M14, R19 |
| 10 | MAJOR | M23, M24 too optimistic | M23, M24 |
| 11 | MAJOR | M09 mitigation relies on immediate propagation | M09 |
| 12 | MAJOR | Expression unique index outside the conflict-key rule; wrong M27 references | §8, M26, M27, T-SQL-05 |
| 13 | MINOR | Counts | §4, 6.1, M12, M23 |
| 14 | MAJOR | Outbox claim wrong | 6.3 |
| 15 | MAJOR | Idempotency does not exist | 6.3, M43, R18 |
| 16 | MAJOR | Control-plane bypasses, `pg_dsql_audit_admin` | F27, 5.1, §8, §9, M44, R16, T-CTL-01 |
| 17 | MAJOR | `platform_guard` hot row | 6.3, M45, R17, T-CON-06 |
| 18 | MINOR | Process token reused across retries | 6.3 |
| 19 | MAJOR | Definer conflict preservation needs an explicit precondition | 5.3(4) |
| 20 | MAJOR | Organization isolation not "unchanged" | §8, M46 |
| 21 | MAJOR | Migration exclusion unsound; ASYNC overstated; id-preserving load | F18, §7, T-MIG-05 |
| 22 | MAJOR | VPC-less residual risk incomplete | F22, §9, R7 |
| 23 | MAJOR | Source freshness and [C] accuracy | §1 limit 5, sources S28, S29 |

Coverage limit 5 (added after the review): pages linked from the read pages
can still change monthly; `point-in-time-recovery.html` and
`configure-root-certificates.html` were read by the reviewer only, and the
dedicated GRANT, SELECT and CREATE ROLE syntax pages were not found.

## 15. Sources

AWS Aurora DSQL user guide, base
`https://docs.aws.amazon.com/aurora-dsql/latest/userguide/`, all read
2026-12-11, no page shows a last-updated date:

- S1 `working-with-postgresql-compatibility-supported-sql-features.html`, `working-with-postgresql-compatibility-supported-sql-subsets.html`
- S2 `working-with-postgresql-compatibility-migration-guide.html` (also served at `working-with-postgresql-compatibility-unsupported-features.html`), `working-with-postgresql-compatibility.html`
- S3 `working-with-concurrency-control.html`
- S4 `CHAP_quotas.html`
- S5 `troubleshooting.html`
- S6 `working-with-ddl.html`
- S7 `working-with-create-index-async.html`, `create-index-syntax-support.html`
- S8 `working-with-foreign-key-constraints.html`
- S9 `working-with-systems-tables.html`
- S10 `create-function-syntax-support.html`
- S11 `working-with-plpgsql.html`
- S12 `release-notes.html` (dated entries 2026-02-13 … 2026-12-10)
- S13 `working-with-postgresql-compatibility-supported-data-types.html`
- S14 `create-table-syntax-support.html`, `alter-table-syntax-support.html`, `create-sequence-syntax-support.html`
- S15 `authentication-authorization.html`
- S16 `using-database-and-iam-roles.html`
- S17 `SECTION_authentication-token.html`
- S18 `data-protection.html`
- S19 `accessing.html`
- S20 `resource-based-policies.html`, `rbp-block-public-access.html`
- S21 `privatelink-managing-clusters.html`
- S22 `data-encryption.html`
- S23 `logging-using-cloudtrail.html`, `audit-logging.html`, `audit-logging-configure.html`
- S24 `backup-aurora-dsql.html`
- S25 `considerations.html`, `what-is-aurora-dsql.html`
- S26 `https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazonauroradsql.html`
- S27 `alter-system-syntax-support.html`, `alter-function-syntax-support.html`
- S28 `configure-root-certificates.html` (read by the reviewer)
- S29 `point-in-time-recovery.html` (linked from the 2026-12-10 release note; read by the reviewer)

PostgreSQL 16 documentation (not re-fetched; [P]): transaction isolation
(`/docs/16/transaction-iso.html`), explicit locking (`/docs/16/explicit-locking.html`),
CREATE FUNCTION security (`/docs/16/sql-createfunction.html`), collation and
`lower()` (`/docs/16/collation.html`, `/docs/16/functions-string.html`).

Not read: dedicated GRANT, SELECT and CREATE ROLE syntax-support pages (not
linked from the pages read), `using-iam-condition-keys.html`, the DSQL pricing
page.

## 16. Starting point for DSQL-ARCH-02

| Item | Value |
| --- | --- |
| Base | `feature/cloud-release-v1` at `9d6837a`; business code = `ac6442e`; SEC-V1-04 = `42a8a30` (re-check agent A's latest local state first); PROFILE = `2185d1b`; v025 reservation unchanged. |
| Inputs needed | F-R03A–F-R03D documents or commits; agent A's latest SEC-V1-04 state and `docs/security/account-lifecycle.md`; decision on ADR-06/ADR-07; decision on the email ASCII rule (M26). |
| Scope | Per-migration, per-statement and per-repository inventory for M08, M12–M24, M26, M28, M43, M45; the invariant → common-row table (6.2), including v024 step 4 and the `users` email insert; every READ COMMITTED visibility assumption in code and comments; the full list of `bytea` digest columns; the DSQL catalog query set for the validator (M10); the kill-switch design input for M30. |
| Not in scope | Implementation, AWS resources, CLOUD-ARCH-01. |
| Prerequisite for any AWS trial | Approval of the verification plan (section 12) and an isolated nonprod account. |
