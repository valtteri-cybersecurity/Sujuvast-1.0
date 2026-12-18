# DSQL-ARCH-02 – Minimal and secure Aurora DSQL migration plan

Classification: internal, no secrets. Owner: agent D. Date: 2026-12-12.
Status: implementation plan, revised after the independent final review
(section 15). Builds on `DSQL-ARCH-01-compatibility.md` (same folder) and
corrects it where the file-level inventory showed a different picture
(section 3).

Binding decisions (not reopened): Aurora DSQL is the target database; Lambda
+ API Gateway; VPC-less; no PrivateLink, no NAT; AWS cost as close to 0 €/month
as possible; PostgreSQL 16 stays the local development database. Security is
the primary product property: no mandatory control may be lost.

## 0. Evidence and coverage

| Item | Value |
| --- | --- |
| Inspected code | `9d6837a` (= `ac6442e` under `carelog/`), SEC-V1-04 snapshot `wip/sec-v1-04-lifecycle@42a8a30`, PROFILE `wip/profile-foundation@2185d1b`. All counts in this document were taken from that code with a script, not estimated. |
| Agent A's newest Security state | **Not readable.** Agent A reported on 2026-12-12 (cross-session handover) that F-R03A–F-R03D are uncommitted in the `CareLog` main checkout (`development@ca251bc`) as an unregistered candidate (`activation_verifier_candidate.py` and four companion modules), applied only by test fixtures. With the user's approval agent A then sent the general rules and 5.1 of `docs/security/account-lifecycle.md` verbatim, 20.5 verbatim, 20.9 verbatim and a condensed 20.1–20.4. Everything about F-R03 and that design below is marked **[A-provisional]**: the code itself remains unreadable. |
| AWS sources | DSQL-ARCH-01 sources S1–S29 plus, read 2026-12-12: `audit-logging-records.html`, `billing-metering.html`, pricing page `aws.amazon.com/rds/aurora/dsql/pricing/` (S30–S32). Release notes up to 2026-12-10. |
| Marks | [D] documented, [D-silent] not documented, [C] from code, [A-provisional] from agent A's handover, [T] needs a real DSQL test. |

New AWS facts used here (2026-12-12):

| # | Fact | Source |
| --- | --- | --- |
| G1 | Audit settings can be changed **only by `admin` and members of `pg_dsql_audit_admin`**, "so other roles can't exclude themselves"; changes to audit settings are always audited; per-role values via `sys.set_audit_config`, cluster baseline via `ALTER SYSTEM`; `dsql_audit.*` cannot be `SET` by a session. `statement_text` contains literal values as sent; bound values appear only with `log_parameter = on`. [D] | S23, S30 |
| G2 | Custom roles must have `LOGIN` ("Any database roles you create must have the LOGIN permission"). [D] | S5 |
| G3 | No way to list or end sessions (`pg_stat_activity` "No", no `sys` session view); sessions stay authenticated up to 1 hour. [D] | S9, S19 |
| G4 | `information_schema`, `has_*_privilege`, `aclexplode`, `pg_get_functiondef`, column-level GRANT: [D-silent]. A troubleshooting message even says GRANT is unsupported, contradicting the IAM and SQL-feature pages. | S1, S5, S9 |
| G5 | Free tier: first 100,000 DPUs and 1 GB storage each month (no end date stated); idle clusters incur no DPU charge; PITR storage and restore are billed (examples: 0.10–0.135 USD/GB-month); audit logging consumes DPUs and S3 delivery costs 0.05 USD/GB. [D] | S31, S32 |

## 1. Recommended architecture in one paragraph

**One code path, one logical schema, a thin engine switch.** (Physical
differences: BIGINT identities on DSQL; definer function signatures become
`bigint` on both engines, §6.1.) Repositories and services keep their SQL,
except the hot digest/email lookups (§6.4). The few PostgreSQL-only mechanisms are replaced by
mechanisms that work on **both** engines (so PostgreSQL 16 keeps testing the
same logic), and the remaining engine differences are concentrated in five
places: the connection settings, the session-setting helpers, the
token-transport guard, the catalog validators and the migration driver. The
DSQL database is created from a **DSQL baseline** that equals the head of the
PostgreSQL chain, because there is no production data to migrate. No ORM, no
second backend, no live migration, no dual writes.

## 2. Components kept unchanged (KEEP)

Verified in code: none of these touches a DSQL-incompatible mechanism.

| Component | Files (examples) | Why it is kept |
| --- | --- | --- |
| AES-256-GCM, versioned AAD, envelope encryption, key registry, KMS provider, organization key isolation, key rotation and maintenance | `security/aead.py`, `aad.py`, `envelope.py`, `key_registry.py`, `kms_key_provider.py`, `key_*.py` | Application-side; DB stores `bytea` ciphertext (≤ 1 MiB, not indexed). BIGINT ids keep AAD v1 valid. |
| Password hashing (argon2id), password policy | `security/passwords.py`, `password_policy.py` | Application-side. |
| MFA (TOTP, enrollment, recovery codes, seed protection) | `security/mfa_*.py`, `totp.py` | SQL is standard; uniqueness via id-based constraints. Only one repository changes (digest arbiter, §6.4). |
| Sessions, revocation markers, generations | `security/session_service.py`, session repositories | Single-statement checks, append-only markers; retry classification already treats 40001 (incl. OC000/OC001) as a definite rollback and never retries an unknown commit [C]. |
| Authorization and organization isolation | `services/authorization.py`, `lock_organization.py`, `lock_membership_fence.py` | Fence and organization-row writes were designed for DSQL write conflicts [C]. |
| Last-admin protection | `services/users.py` (`require_organization_admin`, `check_another_active_admin`) | Uses `lock_organization` (UPDATE of the organization row), i.e. a common written row. **Correction of DSQL-ARCH-01 M16:** the advisory lock `lock_user_administration.py` has **no caller** in either version [C]; it is dead code and is simply never used on DSQL. |
| Retry loops and commit-unknown handling | `authorization.run_protected_transaction`, `session_service._run_with_retries`, `rate_limiter.py`, `account_activation._run_with_retries` | 40001 → bounded retry with jitter; commit failure → unknown, no retry; 40P01/55P03 never occur on DSQL; the limiter refuses after exhausted conflict retries (`rate_limiter.py:629`, fail closed). **Correction of DSQL-ARCH-01 §6.3:** no code change planned, **but** the SQLSTATE of a commit-time unique conflict on DSQL is undocumented: if it is not 40001, a definite rollback is reported as "unknown" (safe, but wrong). VERIFY T-CON-05 before relying on it. |
| Fixed-text database errors | `repositories/auth_statement.py` | Engine-neutral. |
| Business services and API contracts | `services/*.py` (except reporting), `api/**` | No change. Under DSQL a rare write conflict ends as the existing "rolled back" error (fail closed). |
| Reporting engine, GPS engine, Kutsumanimi/person profile | `reporting/*`, GPS branch, PROFILE branch | No DB-specific SQL. |
| Notifications | `notifications/*` | Delivery after commit, no retry, no queue [C]: never inside a retried transaction. |
| PostgreSQL migration chain v001–v024 (+v025 reserved, F-R03 candidate) | `postgres_migrations/*` | **Unchanged.** DSQL gets its own baseline (§8). |
| Existing tests | `tests/**` | Unchanged; DSQL tests are added separately (§10). |

## 3. Corrections to DSQL-ARCH-01 (from the file-level inventory)

| ARCH-01 item | ARCH-01 statement | Verified finding | New class |
| --- | --- | --- | --- |
| M16 advisory lock | REDESIGN, blocks production | No caller; last-admin uses the organization row | KEEP (dead code, not on any path) |
| §5.4/M20 digests, §13 "30–50 auth repositories" | Every auth repository and the v024 bodies change | 9 indexed `bytea` columns; a hex column takes over uniqueness; INSERTs stay; **8 repositories** change: 3 `ON CONFLICT` targets and 5 hot session lookups (plus the login lookup on `email_key`); rare, rate-limited lookups and definer bodies keep `bytea` equality | ADAPT (schema) + VERIFY |
| §6.3 retry classification | Error mapping must change | Existing classification already correct for DSQL | KEEP |
| M43 idempotency | REDESIGN, blocks production | Ambiguous commit exists on PostgreSQL too and is already surfaced as `COMMIT_UNKNOWN`; it is a data-duplication risk, not a security control | DEFER (integrity improvement, not a security gate) |
| M45 platform_guard hot row | ADAPTATION | For a one-user deployment contention is negligible; existing lifecycle rate limits apply | KEEP + monitor |

All other ARCH-01 findings stand.

## 4. PostgreSQL → DSQL inventory (file, function, statement)

Classes: **KEEP**, **CONFIG**, **ADAPT**, **REPLACE**, **REDESIGN**, **VERIFY**.
"Both" = the change is engine-neutral and also runs on PostgreSQL.

### 4.1 SQL constructs in runtime code

| Construct | Where [C] | Class | Decision |
| --- | --- | --- | --- |
| `SELECT … FOR UPDATE` (13 files: `cancel_visit`, `complete_visit`, `select_client`, `select_visit`, `select_visit_status_for_update`, `update_client`, `update_expense` ×2, `update_service`, `update_trip`, `update_visit`, `update_visit_note`, `acquire_capacity_slot`, `postgres_rate_limit_store`) | business + rate limit | KEEP + VERIFY | Supported, adjudicated as a write [D]; safety by commit conflict. |
| `FOR UPDATE SKIP LOCKED` | `acquire_capacity_slot.acquire_capacity_slot` | REPLACE (both) | Even if DSQL accepts the clause, nothing is locked, so all concurrent callers would pick the lowest slot and conflict. Default (both engines): random start slot in Python and `UPDATE … WHERE pool = %s AND slot_number = %s AND (lease free or expired) RETURNING`; on 40001 the existing store retry picks another slot. |
| `pg_advisory_xact_lock` | `lock_user_administration` | KEEP (unused) | Not called anywhere; a static test asserts it stays unused. |
| `set_config('lock_timeout' / 'statement_timeout', …, true)` | helpers `set_local_lock_timeout`, `set_local_statement_timeout`, `set_business_statement_timeout`, `postgres_rate_limit_store.set_transaction_timeouts`, and the direct re-arm query `REARM_STATEMENT_TIMEOUT_QUERY` in `auth_statement.execute_auth_statement`; the helpers are called from 16 modules (`account_activation`, `lifecycle_*`, `mfa_*`, `operator_commands`, `password_*`, `session_service`, `step_up`, `token_transport`, `authorization`, `lock_platform_guard`) and, since R4B, as the first statement of every authentication write [A-provisional] | ADAPT (engine switch in 5 files: 4 helpers + `auth_statement`) | **Fail-closed dependency:** DSQL refuses the parameters [D], so without the switch every authentication write, definer call and operator command fails (total outage), as agent A's 20.9 items 9 and 13 state. On DSQL the five places skip the `set_config`; callers stay unchanged. See C-09, C-12, C-13. |
| `set_config('carelog.actor_user_id', …)` | `update_visit_note.update_visit_note_record` | REPLACE (both) | Note edits move to a definer function with the actor as a parameter (C-14). |
| `SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY` | `services/reporting_source.load_many` (line 57) | VERIFY → ADAPT (both) | Use psycopg `isolation_level`/`read_only` so the driver sends `BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY`; which form DSQL accepts is tested in step 0 (both forms). |
| `RETURNING` (49 files), `ON CONFLICT` (31 files), data-modifying CTEs (v024, `select_visit_report_rows`) | repositories | VERIFY | Expected to work; P1 gate decides. No change planned. |
| `ON CONFLICT (challenge_digest)` ×2, `ON CONFLICT (bucket_id)` | `insert_mfa_challenge`, `insert_recovery_proof`, `reserve_rate_limit_counter` | ADAPT (both) | Arbiter becomes the generated hex column (§6.4). |
| `clock_timestamp()` (15 files) | security repositories, v024 | VERIFY | Clock source [D-silent]; T-CLK-01. |
| `pg_catalog.sha256`, `decode`, `jsonb_build_object`, `MATERIALIZED` CTE | v024, F-R03 candidate [A-provisional] | VERIFY | Required by the raw-token definer design. |
| `lower(email)` | v001 index, v023, v024, 5 repositories (`select_login_account`, `select_invitation_target`, `insert_bootstrap_invitation`, `insert_member_invitation`, `select_user_by_email_key`) | ADAPT (schema) | `users.email_key` + plain UNIQUE + ASCII rule (§6.5). The login lookup (`select_login_account`, unauthenticated) uses `email_key`; the others are rate-limited and keep `lower(email)`. |
| `current_setting(...)` reads | `select_token_logging_settings`, `postgres_permissions` | ADAPT | Engine-specific setting list (C-10). |
| Session parameter at connect (`options=-c timezone=UTC`) | `postgres_connection.get_postgres_connection` | VERIFY → CONFIG | DSQL system time zone is UTC [D]; drop the option for DSQL if refused. |

### 4.2 Data types and indexes

| Item | Where | Class | Decision |
| --- | --- | --- | --- |
| `INT GENERATED … AS IDENTITY` and INT references | all tables | CONFIG (baseline only) | DSQL baseline uses `BIGINT … (CACHE 1)`; PostgreSQL stays INT; Python `int` unchanged; validator expectations per engine. |
| Indexed `bytea`: `sessions.token_digest`, `one_time_tokens.token_digest`, `rate_limit_counters.bucket_id`, `mfa_challenges.challenge_digest`, `mfa_recovery_codes.code_digest`, `invitations.token_digest`, `account_activations.process_digest`, `password_resets.request_digest`, `step_up_proofs.proof_digest` (9) | v017, v019, v020, v023 | ADAPT (schema, both) + VERIFY | §6.4. |
| Non-indexed `bytea` (`dek_id`, `wrapped_key`, `payload`, `lease_id`, provisioning `request_digest`) | v019, v020, v023 | KEEP | Not indexed today. |
| Existing generated column in the generation ledger | v021 (`v021_authentication_integrity.py:80-91`) | VERIFY | Same gate as the new generated columns (P1-d). |
| Expression unique index `uq_users_email (lower(email))` | v001 | ADAPT | §6.5. |
| Other indexes | v012, v017–v023 | CONFIG (baseline) | `CREATE INDEX ASYNC` in the baseline; every unique index is proven **valid** (job state + catalog) before the baseline is marked done, fail closed: a failed asynchronous build means uniqueness is not enforced. |

### 4.3 Catalogs, roles, functions, triggers

| Item | Where | Class |
| --- | --- | --- |
| `pg_proc`, `pg_language`, `aclexplode`, `has_*_privilege`, `pg_database`, `pg_sequences`, `information_schema`, `pg_namespace`/`has_schema_privilege`, `pg_parameter_acl`, `pg_largeobject_metadata`, `pg_settings`, `pg_constraint`, `pg_index`, `pg_get_indexdef`, `pg_attrdef`, `pg_get_expr`, `pg_get_constraintdef` in validators | `postgres_permissions.py` (12 functions), `postgres_migrate.py` (about 11 functions) | REDESIGN (localized) + VERIFY (§7) |
| `pg_stat_activity`, `pg_terminate_backend`, `pg_prepared_xacts`, `ALTER ROLE NOLOGIN` | `postgres_role_lockdown.py` (operator only) | REPLACE for DSQL (C-15); PostgreSQL module kept |
| NOLOGIN owner/definer roles | v024, F-R03 [A-provisional] | CONFIG: LOGIN role **without** IAM mapping (G2) |
| Triggers: `updated_at` ×6 tables, `created_by` immutability, note history | v001, v002, v005, v013–v015, v022 | REPLACE (C-14, C-16, §6.6) |
| `LOCK TABLE` | migrations v014–v023 only | not used by the DSQL baseline |

### 4.4 Transactions, errors, retry, idempotency

| Item | Class | Decision |
| --- | --- | --- |
| Isolation (fixed RR, snapshot at BEGIN) | VERIFY | Safety rests on common written rows (§6.2). |
| SQLSTATE handling (40001, 40P01, 55P03) | KEEP | 40001 already retried; others never raised on DSQL. |
| Commit-unknown | KEEP | Already never retried. |
| Business-service retry on 40001 | DEFER | Fail-closed today; add the existing retry helper only if conflict rates in the trial show a need. |
| Idempotency keys | DEFER | Not a security control (§3). |

### 4.5 Audit, deletion, backup

| Item | Class | Decision |
| --- | --- | --- |
| Note history (definer trigger) | REPLACE (both) | C-14. |
| Database-level audit of privilege changes | ADD (DSQL) | `ALTER SYSTEM SET dsql_audit.log = 'ddl,role'`, `log_parameter = off` (G1). |
| GDPR erasure, maintenance deletes | ADAPT | The 3,000-row limit counts cascaded rows too. `delete_expired_auth_records` accepts `batch_size = None` (no limit) and cleanup runs 4 kinds × 250 rows plus cascades: on DSQL the batch size becomes mandatory and bounded so that rows + cascades stay below 3,000 (settings check, fail closed). Erasure is measured in P6. |
| Backup | CONFIG | Enable PITR explicitly (off by default). |

## 5. The compatibility layer (where the engine difference lives)

| # | Place | Change | Files |
| --- | --- | --- | --- |
| L1 | Engine setting | `CARELOG_DB_ENGINE = postgres | dsql`, read once with the other database settings; default `postgres`; production refuses an unknown value. **The value is checked against the server** in the start-up validator (DSQL: the `sys` audit/IAM views exist and `transaction_isolation` is fixed; PostgreSQL: they do not); a mismatch refuses start. Start-up gates are API middleware only (`api/startup_gate.py`), so the **per-connection proof** is by construction: with `dsql` the settings loader accepts only a DSQL endpoint host and the connection uses a DSQL IAM token (L3), which a PostgreSQL server cannot accept, so no connection of any entry point (API, operator command, maintenance job) can reach PostgreSQL with the timeout helpers disabled. In addition the token-transport guard (L5) reads engine-specific settings per transaction and fails on the wrong engine. | `database/database_settings.py`, validator (F26) |
| L2 | DSQL connection settings | DSQL host shape, dbname `postgres`, `sslmode=verify-full`, pinned Amazon Root CA 1, `iam-token` mandatory. | `database/database_settings.py` |
| L3 | DSQL token provider | Implements the existing `DatabaseCredentialProvider` contract with the DSQL signer (`dsql:DbConnect`), one token per connection, no cache. Dependency: botocore (already proposed in D1-R2; needs agent B's approval). | `database/workload_credentials.py` (or one new small module) |
| L4 | Session-setting helpers | No-op on DSQL; unchanged on PostgreSQL. | 4 files (§4.1) |
| L5 | Token-transport guard | Engine-specific `REQUIRED_SETTINGS` (C-10). | `security/token_transport.py`, `repositories/select_token_logging_settings.py` |
| L6 | Validators | Engine-specific catalog queries; shared expected-state constants and comparison logic (§7). | `postgres_permissions.py`, `postgres_migrate.py` |
| L7 | Migration driver | DSQL baseline runner with a step journal (§8). | new `database/dsql_baseline.py` |

Repositories and services do not learn which engine runs: the switch is read
only inside L1–L7. Rejected alternatives: a SQL dialect adapter for every
repository (no repository needs one), an ORM (new dependency, rewrites), two
backends (double maintenance and two security proofs).

## 6. Solutions to the DSQL-ARCH-01 findings

### 6.1 SECURITY DEFINER and privileges

- **Functions that work unchanged (expected):** `redeem_invitation`,
  `complete_account_activation`, `accept_invitation` (v024) and the F-R03
  functions (`start_activation_enrollment`, `read_activation_authenticator`,
  `complete_verified_activation`, `accept_verified_invitation`,
  `read_verified_acceptance`, `read_invitation_summary`,
  `read_activation_process`) [A-provisional]. DSQL documents `LANGUAGE sql`
  functions with multi-statement DML bodies and `SECURITY DEFINER` (ARCH-01
  F7) [D]; function-level `SET search_path`, `STRICT`, data-modifying CTEs in a
  body, `sha256`/`decode` on `bytea`, `jsonb_build_object` and `MATERIALIZED`
  are **VERIFY (P1-b); if `SECURITY DEFINER` with a fixed `search_path` fails,
  the activation boundary is a BLOCKER**.
- **Signatures.** With BIGINT ids on DSQL, `accept_invitation(bytea, integer,
  bigint) RETURNS integer`, `complete_account_activation … RETURNS integer`
  (`v024_activation_functions.py:801-822`) and the caller cast `%s::integer`
  (`call_accept_invitation.py:26`) cannot stay. Decision: the parity migration
  (agent A) recreates the definer functions with `bigint` parameters and
  results on **both** engines (PostgreSQL INT columns compare with `bigint`
  without change) and the callers cast `::bigint`. The pins are re-made through
  that registered migration (the designed process; nothing is lost). Pinned
  hashes are derived from the build per engine source (`prosrc` text on
  PostgreSQL, the `pg_get_functiondef` form on DSQL), never read back from a
  cluster.
- **Owner role.** DSQL requires LOGIN (G2). The definer owner becomes a LOGIN
  role with **no `AWS IAM GRANT` mapping**. Open question (**BLOCKER until
  proven**): the role cannot connect to create functions, so ownership must
  be given by `admin` with `ALTER FUNCTION … OWNER TO` (or `SET ROLE`); if DSQL
  refuses both, the functions would run as `admin` and the boundary "the owner
  has no SELECT on `verifier`" (`v024_activation_functions.py:293`) would be
  lost. Step 0 probes: owner transfer, an owner proof in the catalog (PostgreSQL
  records it in `pg_proc.proowner` and `pg_shdepend`, not in `pg_depend`), and
  readability of `sys.iam_pg_role_mappings` by the validating role. Further
  conditions [agent A]: no runtime role in `pg_auth_members` of the owner, no
  password authentication on the cluster (IAM only [D]), and an alarm on
  `AWS IAM GRANT` (DSQL audit `role` category) between validations.
- **Care-record owner.** The note-history function (§6.6) gets its **own**
  unmapped owner role, so the activation owner gains no rights on care records.
- **EXECUTE and search_path.** `ALTER DEFAULT PRIVILEGES … REVOKE EXECUTE ON
  FUNCTIONS FROM PUBLIC` before creation (VERIFY; fallback: explicit `REVOKE`
  right after `CREATE`, safe because runtime roles are still unmapped); schema `carelog_definer` without
  `USAGE` for `PUBLIC`; runtime roles stay **unmapped** until the validator
  passes, so the one-DDL-per-transaction window cannot be used by anyone.
- **Activation and verifier isolation.** F-R03A/R03D give both logins zero
  table privileges and only EXECUTE on their own functions [A-provisional].
  That design needs **no column privileges** at all and maps 1:1 to DSQL roles.
  Each login has its own IAM role and its own Lambda.
- **Direct table access** is prevented by table privileges (documented on the
  IAM and SQL-feature pages, contradicted by one troubleshooting message, G4:
  VERIFY in P1-a together with column privileges). Column
  privileges (203 grant entries across 12 capabilities, 34 on secret columns,
  for example `operator` reads `password_credentials (id, user_id,
  verifier_format)` but not `verifier`) are **VERIFY gate P1-a**. Fallback,
  only if refused: per-capability **views** owned by the table owner (DSQL
  supports views [D]) for read subsets, and the existing definer-function
  pattern for the few write subsets; splitting secret columns into own tables
  only where a view cannot express the boundary. This fallback is a REDESIGN
  of `postgres_permissions.py` and must not start before P1-a fails.
- **F-R03 fixes** stay as written by agent A; the only DSQL-specific
  requirements are the LOGIN-unmapped owner and the snapshot analysis of C-04.

### 6.2 Transactions and OCC

The rule: two transactions that must not both commit must write (or `FOR
UPDATE`) one common row. Existing structures already follow it:

| Concern | Existing mechanism [C] | DSQL |
| --- | --- | --- |
| `FOR UPDATE` users | Business row locks | KEEP; conflict at commit; error = fail closed. |
| Advisory lock | none in use | — |
| `SKIP LOCKED` | capacity slots | VERIFY, fallback §4.1. |
| Last admin | organization row write | KEEP. |
| Session and membership revocation | markers + generation append + fence writes | KEEP. |
| Invitation redemption | guard → organization → account fence, one decision statement | KEEP + VERIFY (C-04). |
| MFA activation | UNIQUE (`user_id`, `sequence`), (`authenticator_id`) markers | KEEP; INSERT/INSERT conflict documented [D]. |
| Key maintenance | `platform_guard` (`lock_platform_guard`) | KEEP. |

**From "fence first, then a fresh statement" to "common row at commit".**
The design record (5 general rules, 20.5) argues safety with READ COMMITTED:
the fence write waits for the other writer and the later statement sees its
commit [A-provisional]. DSQL has one snapshot per transaction (taken at
BEGIN) and no waits. The same guarantee then holds only in this form: *for
every pair of operations that must not both commit, both write a common row
(guard, organization, account fence, membership fence), or a serial order
exists that explains both results*. Two consequences for the inventory
(DSQL-ARCH-02 step 0 and agent A's F-R04):

- pairs that share a written row (completion vs completion, completion vs
  deactivation, redemption vs redemption, acceptance vs member revocation,
  anything vs key rotation: 20.5) abort one side on DSQL: **preserved**;
- pairs without a common row must be shown to be serialisable. Example: the
  session-revocation decision phase writes only markers ("decide, then drain"
  [C]); an acceptance running at the same time may commit on a snapshot that
  does not see the new marker. That is acceptable only because "acceptance
  before revocation" is a valid serial order (the drain phase then handles
  the result); otherwise the revocation must also write the account fence.
  Agent A states that the revocation bumps the account fence first, which
  closes the pair.

**Gaps found by the review and agent A (to close before production):**

1. *Pair matrix.* Every pair of deciding-state writers vs decisions is listed
   with its common row; owner agent A (F-R04 review), gate T-CON. Until it is
   complete, C-04 blocks production.
2. *Bootstrap vs operator grant.* Bootstrap writes `platform_guard`, the
   grant writes only the account fence (`operator_commands.py:629-687`); both
   can commit. The same race exists on PostgreSQL today: it is reported to
   agent A as an existing finding, not a DSQL regression.
3. *Starvation (first committer wins).* Every business write updates the
   actor's membership fence (`authorization.py:433`); deactivation and role
   change write the same row (`users.py:235-335`) with 3 attempts
   (`authorization.py:132`). On PostgreSQL the admin's change waits and wins;
   on DSQL a member who floods writes can make the admin's change fail
   repeatedly. Fix (both engines): membership and role changes and the
   lock-down use the existing marker-first pattern of session revocation
   (`session_service.py:917-960`): commit a small revocation marker first,
   which every later authorization read refuses, then drain. Test T-CON-06.
4. *Untested `FOR UPDATE` shapes:* with JOIN or subquery `LIMIT`, `FOR UPDATE`
   vs `FOR UPDATE` without a real write, and foreign-key checks against hot
   `organizations`/`users` rows (KEY SHARE has no DSQL equivalent). Step 0.
5. *Read-only decisions* are as old as their BEGIN [agent A]: one short
   transaction per decision, never reused across requests; the 20 s client
   budget is the bound. Retries keep their current attempt counts.
6. *Hot row.* `platform_guard` limits onboarding throughput (all but one
   concurrent committer abort); availability only.

**Stale snapshot.** Every retry starts a new transaction, so the new BEGIN
takes a new snapshot (G-F1); no retry decides on the old snapshot. A
decision that ran on a stale snapshot can only commit if no common row was
written concurrently, which is exactly the protection. Retries never repeat
an unknown commit, never re-send a consumed token and never call the
notifier.

### 6.3 Token transport (raw tokens to the database)

Only the activation and verifier logins send raw 32-byte tokens, as bind
parameters of definer calls [C, A-provisional]. The R03C fix deliberately
hashes inside the database so that a runtime cannot present a stored digest.
On DSQL:

- bound values are logged only with `dsql_audit.log_parameter = on` [D];
- only `admin` and `pg_dsql_audit_admin` members can change that, a runtime
  cannot (G1); on PostgreSQL a role can change its own USERSET logging
  settings (`postgres_permissions` calls its check "detection, not
  prevention" [C]). This is potentially **stronger**, but only counted as such
  once the per-call readability is verified;
- psycopg 3 binds server-side by default, so tokens never appear in
  `statement_text`; the code must keep using normal cursors (a static test
  forbids `ClientCursor` in the token paths);
- error texts stay fixed (`auth_statement.py`, `account_activation.py`).

The guard keeps running **per transaction, immediately before each raw-token
bind**; only its profile changes. Disposition of the 19 current checks
(`token_transport.py:86-106`):

| Current check | DSQL profile |
| --- | --- |
| `dsql_audit.log_parameter` | must read `off` per call (non-admin readability: VERIFY; if unreadable, C-10 needs the user's decision and an alarm on audit-setting changes) |
| `log_parameter_max_length`, `…_on_error`, `auto_explain.*`, `pgaudit.log_parameter` | must read "absent" (None); any value fails |
| `debug_print_plan/parse/rewritten` | absent or `off` |
| `standard_conforming_strings` | `on` |
| `default_transaction_read_only`, `transaction_read_only` | `off` |
| `default_transaction_isolation`, `transaction_isolation` | `repeatable read` |
| `statement_timeout`, `idle_in_transaction_session_timeout`, `transaction_timeout` | `0`/absent (not settable on DSQL) |
| `effective_schemas` | the approved path |
| `unapproved_role_settings`, `inherited_role_settings` | **kept per call** from `pg_db_role_setting` (available [D]); `sys.set_audit_config` values are expected there (VERIFY); the approved set lists only the cluster baseline |
| new | caller is not a member of `pg_dsql_audit_admin` |

Since R03C/R03D more raw secrets travel as bind parameters (session token on
acceptance, invitation token on pre-reads) [A-provisional]; the guard covers
every such transaction.

### 6.4 Indexable digests

| Option | Schema | Repositories | Definer bodies | Concurrency semantics |
| --- | --- | --- | --- | --- |
| Replace `bytea` by hex `TEXT` | 9 columns | every insert, lookup, Python type (≈35 repositories) | change, new pinned hashes | documented |
| Expression unique index `encode(col,'hex')` | 9 indexes | 3 arbiters | none | **expression index: concurrent detection [D-silent]** |
| **Generated stored column `<col>_hex TEXT GENERATED ALWAYS AS (encode(<col>, 'hex')) STORED` + plain UNIQUE** (chosen) | 9 columns + 9 unique indexes | 3 arbiters + 6 hot lookups | none | plain unique column: conflict detection expected; generated columns on DSQL [D-silent] → VERIFY P1-d |

The digest bytes, the hash input, the hash function and the full 256-bit
strength do not change; `encode(…,'hex')` is injective, so uniqueness is
equivalent (64 characters, far below the 1 KiB key limit).

**Lookups.** Rare and rate-limited lookups (invitations, activations, resets,
one-time tokens, definer bodies) keep comparing the `bytea` column, a table
scan on DSQL, acceptable at this scale (P6). The **hot, unauthenticated
paths** use the indexed hex predicate `<col>_hex = encode(%s, 'hex')` from the
start, because otherwise every request with a forged cookie scans the session
table (cost and denial-of-wallet lever): `select_session`,
`select_session_state`, `revoke_session_by_digest`, `bump_session_account_fence`,
`bump_session_user_fences`, and `select_login_account` (by `email_key`). No
Python type changes.

**Fallback if DSQL refuses generated columns:** an ordinary `<col>_hex TEXT
NOT NULL` column written by the INSERT statements, with `CHECK (<col>_hex =
encode(<col>, 'hex'))` and a plain UNIQUE (the pattern of the existing
app-written `invitations.email_key`, `v023_account_lifecycle.py:257`). The
CHECK keeps the two columns provably equal, so uniqueness stays equivalent;
the INSERT repositories (and the definer bodies that insert digests) then
change too.

**Privileges.** If an `ON CONFLICT` arbiter column needs SELECT for the
inserting role (VERIFY on both engines), the exact column matrices in
`postgres_permissions.py` gain exactly those hex columns for exactly those
roles and nothing else. On PostgreSQL the old `bytea` UNIQUE constraints are
kept (no existing control is removed). Digests are not logged and the hex
form follows the same rule.

### 6.5 Email identity

`users` gets `email_key TEXT GENERATED ALWAYS AS (lower(email)) STORED` with a
plain UNIQUE constraint, and a CHECK that the address is ASCII
(`octet_length(email) = char_length(email)`); `validate_email` refuses
non-ASCII with a clear Finnish message, on **every** input path that creates or
looks up an identity (registration, invitation issue, operator commands);
`invitations.email_key` gets the same ASCII CHECK. Fallback without generated
columns: app-written column + `CHECK (email_key = lower(email))`. The login
lookup uses `email_key`; others keep `lower(email)`. Result:
the C-collation difference disappears and concurrent duplicate detection
uses a documented key column. This **tightens** the current rule (non-ASCII
addresses were accepted); agent A decides.

### 6.6 Audit trail and immutability

| Trigger | Replacement (both engines) |
| --- | --- |
| Note history (`save_visit_note_history`, SECURITY DEFINER, `v022_organizations.py:308-346`) | Definer function `edit_visit_note(note_id, organization_id, actor_user_id, new_content)` owned by its own unmapped role. Spec, matching today's trigger and repository (`update_visit_note.py:21-41`): keep the owner filter and the visit-row `FOR UPDATE`; when content changes, set `updated_at = clock_timestamp() AT TIME ZONE 'UTC'` and `updated_by_user_id = actor` and insert one history row, all in one statement; when content is unchanged, write no history. The business account loses `UPDATE` on `visit_notes`. **The trigger is dropped in the same parity migration** (otherwise the function's UPDATE would fire it and fail on the missing GUC, or write a duplicate row), and the trigger validators in `postgres_migrate.py` are updated in the same change. |
| `created_by_user_id` immutability (`prevent_created_by_change`, v014) | Column privileges: the business account's `UPDATE` grants list every column except `created_by_user_id` (VERIFY P1-a). Fallback: auto-updatable views that do not expose `created_by_user_id`, with the business account's UPDATE only on the views (VERIFY). The trigger is dropped only after the replacement passes its tests. |
| `updated_at` (6 tables) | `updated_at = (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')` in the 12 UPDATE statements that lack it (10 business + `deactivate_account`, `reactivate_account`); PostgreSQL triggers are dropped once all writers set it. Informational, not a security control. |

### 6.7 IAM, live connections, break-glass (VPC-less)

| Control | Design | Cost |
| --- | --- | --- |
| Workload separation | One Lambda and one IAM role per capability group; one DB role per IAM role (`AWS IAM GRANT`, 1:1). Activation and verifier in their own functions; KMS and SES permissions only in the functions that need them. | 0 |
| Resource scope | `dsql:DbConnect` only on the cluster ARN; explicit-Deny cluster policy for any principal outside the approved role ARNs; Block Public Access on. | 0 |
| Admin | `dsql:DbConnectAdmin` denied to all workloads by SCP/permission boundary; break-glass role only, MFA, alarm. | 0 |
| Control plane | SCP/boundary deny for `CreateClusterFromSource`, `StartRestoreJob`, `CreateStream`, `PutClusterPolicy`, `DeleteClusterPolicy`, `UpdateCluster`, `UpdateClusterRecoveryConfiguration`, `AllowVendedLogDeliveryForResource`, `InjectError`, `iam:PassRole` for streams (except break-glass). | 0 |
| Detection | CloudTrail management events (free) + `DbConnect` data events (≈0 at this volume); DSQL audit `ddl,role`. | ≈0 |
| Short-lived credentials | Lambda role credentials only; DSQL tokens 15 min, one per connection. | 0 |
| Live compromised connection | See C-15: IAM deny + `AWS IAM REVOKE` (new connections) + `REVOKE` of the role's privileges (existing connections; AWS states propagation can take up to one hour, ARCH-01 F12) + kill switch. The kill switch is **a write of the `platform_guard` row** (lock-down flag), so in-flight definer calls abort at commit and later ones refuse; the authorization read refuses later application requests. It is application/definer logic and does **not** stop direct SQL of a role that holds table privileges (auth, credential, auth_state, operator, application logins). Emergency brake: disabling a customer-managed cluster key (`KMS_KEY_INACCESSIBLE`), about 1 USD/month; its effect on open sessions must be verified. | 0 (brake ≈1 USD) |
| API cost and flood limits | API Gateway stage throttling and Lambda reserved concurrency are **required** controls (caps DPU and connection rate below DSQL's 100 new connections/s); budget alarm. | 0 |

What VPC-less cannot remove: stolen function credentials work from any
network until they expire, and a compromised function has general internet
egress. Best available compensation: small per-capability blast radius,
explicit-Deny resource policy, alarms on unexpected `DbConnect` callers
(CloudTrail records the source IP), short Lambda timeouts, the kill switch.
This is a **WEAKER** control compared with the superseded D1-R2 network design
(PrivateLink + `aws:SourceVpce`); it is not a loss of an implemented control,
but it needs the user's explicit risk acceptance.

### 6.8 Migrations

Chosen: **DSQL baseline** (§8). Rejected: extending `apply_migrations` to run
every historical migration on DSQL (v014–v023 use `LOCK TABLE`, multi-DDL
transactions and triggers that would all need DSQL variants: high effort for
history that has no data to carry), live migration and dual writes (no
production data exists).

## 7. Validators without `pg_proc` (keeping the fail-closed start-up gate)

The expected-state constants and the comparison code stay; only the queries
that read the actual state get a DSQL variant. Proof sources, in order of
strength:

| What is proven | PostgreSQL today | DSQL source | Status |
| --- | --- | --- | --- |
| Table and column ACLs | `aclexplode` on `relacl`/`attacl`, `has_*_privilege` | `pg_class.relacl`, `pg_attribute.attacl` parsed in Python (aclitem text) + `has_table_privilege`/`has_column_privilege` | VERIFY (catalogs listed [D], columns and functions [D-silent]) |
| Roles, memberships, attributes | `pg_roles`, `pg_auth_members` | same [D] + `sys.iam_pg_role_mappings` [D] | EQUIVALENT |
| Role settings | `pg_db_role_setting` | same [D] | EQUIVALENT |
| Default privileges | `pg_default_acl` | same [D] | EQUIVALENT |
| Definer proof, fact 1+2: body text; `SECURITY DEFINER`, `STRICT`, volatility, `search_path` | `pg_proc`, `pg_language`, SHA-256 of `prosrc` | `to_regprocedure()` + `pg_get_functiondef()` hashed against the build-time value | VERIFY |
| Fact 3: owner | `pg_proc.proowner` | `pg_shdepend` owner entry (VERIFY); a behaviour probe alone is not accepted | VERIFY → BLOCKER if no source |
| Fact 4: exact EXECUTE grantees incl. PUBLIC | `aclexplode(proacl)` | `has_function_privilege(role, sig, 'EXECUTE')` for every role in `pg_roles` + a probe role with no grants (stands for PUBLIC) | VERIFY |
| Fact 5: completeness (no overload, no other function in `carelog_definer`, nothing else executable by a runtime login) | `pg_proc` listing | no documented listing source. Compensation: only the migrator has `CREATE` on any schema (`has_schema_privilege` for every role), runtime roles have none, and every `CREATE/ALTER FUNCTION` is recorded by DSQL audit `ddl` with an alarm | VERIFY → **if any of facts 1–5 cannot be read: drift detection is reduced to a deploy-time proof plus prevention and audit; production NO-GO unless the user explicitly accepts this compensating control** |
| Schemas | `pg_namespace`, `has_schema_privilege` | same (VERIFY) | VERIFY |
| Parameter ACLs, large objects | `pg_parameter_acl`, `pg_largeobject_metadata` | available [D]; large objects absent → check "no entries" | EQUIVALENT |
| Settings | `pg_settings` | `current_setting`/`SHOW` per setting (VERIFY) | VERIFY |
| Constraints, indexes, defaults (`postgres_migrate.py`) | `pg_constraint`, `pg_index`, `pg_get_indexdef`, `pg_attrdef`, `pg_get_expr`, `pg_get_constraintdef` | same if present (VERIFY); plus fail-closed proof that every unique index is valid (no failed ASYNC build) | VERIFY |
| Triggers | `pg_trigger` | none can exist on DSQL [D] | EQUIVALENT (check dropped on DSQL) |
| Sequences | `pg_sequences` | `pg_class relkind 'S'` + `has_sequence_privilege` | VERIFY |
| Database privileges | `pg_database` | `has_database_privilege(current_database(), …)` | VERIFY |
| Audit configuration | — | `pg_db_role_setting` + `SHOW dsql_audit.*` | new, STRONGER |

Additionally, at deployment (not at every cold start, to save DPUs), the
release gate runs **positive and negative behaviour probes** per role with
that role's own credentials (allowed and forbidden SELECT/INSERT/UPDATE per
protected table and column, EXECUTE of foreign functions) inside a
transaction that is rolled back. A checksum of migration files alone is never
accepted as proof.

## 8. Migration path

1. **DSQL baseline** = the schema at the head of the PostgreSQL chain at the
   time of the first DSQL deployment (v024 + v025 + the approved F-R03/F-R04
   integration + the parity migration below), written in DSQL form: one DDL
   per transaction, `CREATE TABLE` with inline constraints, BIGINT identities,
   generated hex/email columns, `CREATE INDEX ASYNC` with `sys.wait_for_job`,
   no triggers, definer functions, grants last. It records the head version
   in `schema_migrations` only after the DSQL validator passes.
2. **Journal.** Each step has a name, the SHA-256 of its text and a state
   (`started`, `done`); DDL and the journal row are not atomic, so on resume a
   `started` step is reconciled against the catalog (object present and equal →
   `done`; absent → rerun; different → stop). A step whose text changed refuses
   to run. Runtime roles stay unmapped until the validator passes.
3. **Parity migration on PostgreSQL** (one new forward migration after v025 and
   F-R04; number assigned then, none reserved here; **written only after step 0
   has decided P1-a, P1-b and P1-d**, because a registered migration is
   immutable): hex columns and their UNIQUE, `users.email_key` + ASCII CHECK,
   definer functions recreated with `bigint` signatures, `edit_visit_note` +
   its owner role + the `visit_notes` UPDATE revoke + **drop of the
   note-history trigger** in the same migration, business UPDATE column grants
   without `created_by_user_id`. The `created_by` and `updated_at` triggers are
   removed in a later migration after their replacements pass their tests.
4. **Rules for every later migration:** one DDL per step, no `LOCK TABLE`, no
   trigger, no advisory lock, no `bytea` UNIQUE, no NOLOGIN role, constraints
   added `NOT VALID` + validate; each migration ships its DSQL step list.
5. A static parity test compares the PostgreSQL head schema model with the
   DSQL baseline model (names, columns, constraints, grants; types normalised
   INT↔BIGINT).

## 9. Security control preservation (mandatory part)

Classes: **EQUIVALENT**, **STRONGER**, **UNVERIFIED**, **WEAKER**, **BLOCKER**.
Only controls whose implementation changes are detailed; unchanged controls
are in the matrix (§11).

| # | 1 Control | 2 Purpose / 3 Threat / 4 Asset | 5 Current | 6 DSQL limit | 7 Replacement | 8 Trust boundary | 9 Runtime compromised | 10 New bypass paths | 11 Fail-closed | 12 Tests | 13 Residual risk | 14 Class |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| C-01 | Column-level least privilege | Keep secrets (verifiers, digests, wrapped keys) away from capabilities that do not need them / compromised capability / credentials, tokens | Column GRANTs, 12 capabilities | [D-silent] | Same GRANTs if P1-a passes; else views + definer functions | DB | Same as today | None if equivalent | Validator refuses any extra column | T-PRIV-01, port of `test_postgres_permissions`, `test_role_configuration_attacks` | Fallback is a redesign | UNVERIFIED |
| C-02 | Non-login owner of definer functions | Nobody acts with owner rights except through the functions / direct login as owner / all tables | NOLOGIN role | NOLOGIN refused (G2) | LOGIN role with no IAM mapping; only `admin` can map | DB + IAM | Runtime cannot map roles | `admin` misuse (break-glass only) | Validator refuses any mapping | T-ROLE-01, T-CAT-03 | Depends on DbConnectAdmin control | UNVERIFIED → **BLOCKER if owner transfer or owner proof is impossible** (§6.1) |
| C-03 | Activation boundary in the database (v024, F-R03) | Forged activations / compromised activation runtime / accounts, memberships, credentials | Definer functions, zero table privileges | DML CTE, sha256, jsonb [D-silent] | Same functions | DB | Unchanged | None new | Function errors → refusal | T-FN-01…05, `test_definer_*_attacks` | If refused: redesign by agent A | UNVERIFIED |
| C-04 | Fresh-snapshot decision after guard writes (F-R03 relies on READ COMMITTED) [A-provisional] | Decision on stale evidence / race with revocation or consumption / single use | RC re-read after lock wait | Snapshot at BEGIN | Commit conflict on the common guard/fence row aborts the stale decision; retry starts a new snapshot | DB | Unchanged | Any evidence writer that does **not** write the common row (inventory) | Abort = no write | T-CON-01…03, `test_definer_race_attacks`, `test_lifecycle_concurrency` on DSQL | Inventory incomplete until F-R03 code is readable | UNVERIFIED |
| C-05 | Pinned definer bodies and attributes | Silent change of a function / attacker with DDL / activation boundary | `pg_proc` hash | `pg_proc` absent | `pg_get_functiondef` hash + EXECUTE matrix | DB catalog | Unchanged | — | Missing proof → no start | T-CAT-01 | If no source: BLOCKER | UNVERIFIED |
| C-06 | Start-up privilege validators | Drifted grants / misconfiguration / everything | Catalog checks | Several catalogs absent | §7 DSQL queries + deploy-time probes | DB catalog | Unchanged | — | Unchanged | T-CAT-01…04 | As C-05 | UNVERIFIED |
| C-07 | Indexed single-use digests | Duplicate or colliding tokens / replay / sessions, tokens | `bytea` UNIQUE | `bytea` not indexable | Generated hex column UNIQUE | DB | Unchanged | None (same bytes) | Constraint violation → refusal | T-TYP-01, T-CON-01 | Generated column support | UNVERIFIED |
| C-08 | Email identity uniqueness | Two accounts for one mailbox / identity confusion | `lower(email)` expression index | C collation, expression-index concurrency [D-silent] | Generated `email_key` + plain UNIQUE + ASCII CHECK | DB | Unchanged | — | Violation → refusal | T-SQL-05, T-TYP-02 | — | UNVERIFIED (target STRONGER) |
| C-09 | Bounded lock waits on definer paths | Attacker holds a lock to stall activations | `lock_timeout` 5 s | No waits | Not needed: nothing waits | DB | Same | — | — | T-CON-02 | — | UNVERIFIED (no waits; starvation of admin changes must be fixed by marker-first, T-CON-06) |
| C-10 | Raw-token logging prevention | Token leak via logs / log readers / raw tokens | Role logging settings, detection only | PG settings absent | `dsql_audit.log_parameter = off`, runtime cannot change it (G1); per-call check | DB + AWS | Runtime cannot enable logging | `admin`/audit-admin misuse (alarmed, always audited) | Guard mismatch → 503 | T-LOG-01, `test_token_transport` variants | Trust in admin | UNVERIFIED (STRONGER if `dsql_audit.log_parameter` is readable per call; otherwise user decision) |
| C-11 | Fixed error texts | Leak via DETAIL | `auth_statement.py` | — | Unchanged | App | — | — | — | existing | — | EQUIVALENT |
| C-12 | Statement time bound inside the operation budget (R4B) | Request outliving its deadline / stalled statement / availability, no second effect after the deadline | Transaction-local `statement_timeout` = remaining budget − 2 s, re-armed by `execute_auth_statement`; COMMIT only while time remains | Not settable | Kept: the budget still refuses new statements and COMMIT after the deadline (client side, unchanged). Lost: server-side cancellation of one running statement. Replacement: DSQL 300 s transaction limit + Lambda timeout + TCP keepalive; optional psycopg cancel request at the deadline if DSQL honours it | DB + Lambda | The bound never protected against a credential holder (design record 5.1); unchanged | Long-running attacker queries cost DPUs | Deadline → no COMMIT → certain rollback | T-LIM-02 (disconnect aborts the transaction), T-LIM-03 (cancel request) | Availability/cost only | UNVERIFIED |
| C-13 | Business statement timeout | Same | `set_business_statement_timeout` | Same | Same | Same | Same | Same | Same | Same | Same | UNVERIFIED |
| C-14 | Tamper-proof note history | Silent note edits / compromised business runtime / care records | Definer trigger, no INSERT on history | No triggers; custom GUC refused | Definer `edit_visit_note`; business loses UPDATE on `visit_notes` | DB | Runtime cannot edit without history | None (no UPDATE privilege left) | Function refusal → no edit | T-AUD-01, port of `test_visit_notes` history cases | Depends on C-03-class support | UNVERIFIED (design EQUIVALENT) |
| C-15 | Lock-down of a compromised runtime | Attacker with stolen runtime credentials / all data the role reaches | NOLOGIN + `pg_terminate_backend` | No session listing or termination; IAM revoke affects new connections | IAM deny + `AWS IAM REVOKE` + `REVOKE` of the role's privileges + kill-switch row in definer functions and authorization reads; optional CMK brake | DB + IAM | Live session keeps table access until privilege revoke propagates (≤ 60 min worst case) | Direct-SQL use of table privileges during propagation | Kill switch = `platform_guard` write: in-flight definer calls abort at commit, later calls and authorized requests refuse; no effect on direct SQL of table-privileged roles | T-IAM-02, T-IAM-02b, T-KILL-01 | Up to 60 min if propagation is slow and no brake | **BLOCKER** (clears only with a verified CMK brake or an AWS-confirmed propagation bound, plus the user's acceptance of the residual window) |
| C-16 | `created_by` immutability | Re-attribution of records / compromised business runtime | Trigger | No triggers | Column UPDATE grants without `created_by_user_id` | DB | Unchanged | — | Privilege error | T-PRIV-01 | Depends on C-01 | UNVERIFIED |
| C-17 | Auth capacity pool | Brute force / credential stuffing capacity | `SKIP LOCKED` slots | [D-silent] | Random-slot conditional update (both engines; `SKIP LOCKED` would funnel all callers to one slot on DSQL) | DB | — | — | Conflict → retry → refusal | T-CON-04 | — | UNVERIFIED |
| C-18 | Network isolation of DB access | Use of stolen credentials from outside | (D1-R2 design only, never implemented) | VPC-less decision | §6.7 compensations | IAM | Stolen credentials usable anywhere until expiry | Off-network use | — | T-NET-01 | Accepted by decision only | WEAKER (vs. superseded design; needs risk acceptance) |
| C-19 | Control-plane protection | Restore/stream/policy bypass | (D1-R2 SCPs for Aurora) | New DSQL actions | SCP/boundary deny list | IAM | Runtime cannot call them | Break-glass misuse (alarmed) | Deny | T-CTL-01 | — | EQUIVALENT (covers a new DSQL exposure) |
| C-20 | Database audit of privilege changes | Unnoticed grant/role changes | none in DB | — | `dsql_audit.log = 'ddl,role'` to S3 | AWS | Runtime cannot disable (G1) | — | — | T-LOG-01 | Small DPU cost | STRONGER (new capability) |

## 10. Tests

| Kind | Where | Runs |
| --- | --- | --- |
| Existing suites | `tests/**` unchanged | PostgreSQL 16 (CI), as today. |
| Engine-neutral new tests | parity migration, `edit_visit_note`, generated columns, ASCII rule, random-slot fallback | PostgreSQL CI. |
| Static guards | no new `set_config`/`SKIP LOCKED`/advisory lock/trigger/`bytea` UNIQUE/NOLOGIN/`ClientCursor` in token paths; `lock_user_administration` unused | CI. |
| DSQL suite | new `tests/dsql/` with a pytest marker, skipped unless a DSQL endpoint is configured; ports the attack suites listed in DSQL-ARCH-01 §12 P2 plus T-KILL-01, T-LIM-02 | Isolated nonprod DSQL cluster, release gate. |

## 11. Security control comparison matrix

| # | Control | PostgreSQL today | DSQL | Class |
| --- | --- | --- | --- | --- |
| 1 | DB authentication | password (dev) / IAM (planned) | IAM token per connection | EQUIVALENT (IAM was also planned for Aurora) |
| 2 | TLS server identity | verify-full, pinned root | verify-full, Amazon Root CA 1 | EQUIVALENT |
| 3 | Per-capability DB accounts | 12 + app + migrator | same, 1:1 IAM mapping | EQUIVALENT |
| 4 | Table least privilege | GRANTs | GRANTs [D] | UNVERIFIED (G4 contradiction) |
| 5 | Column least privilege | column GRANTs | C-01 | UNVERIFIED |
| 6 | No memberships / SET ROLE escalation | validator | validator on `pg_auth_members` + `SET LOCAL role` probe | UNVERIFIED |
| 7 | Non-login owners | NOLOGIN | C-02 | UNVERIFIED (conditional BLOCKER, C-02) |
| 8 | No superuser at runtime | — | `admin` denied by SCP | EQUIVALENT |
| 9 | Activation boundary | definer functions | C-03 | UNVERIFIED |
| 10 | Fixed search_path | yes | yes [D] | UNVERIFIED (function-level `SET`) |
| 11 | EXECUTE limited, no PUBLIC window | same-transaction revoke | default privileges + unmapped roles | EQUIVALENT |
| 12 | Pinned definer bodies | C-05 | | UNVERIFIED |
| 13 | Start-up validators | C-06 | | UNVERIFIED |
| 14 | Raw-token logging prevention | C-10 | | UNVERIFIED (target STRONGER) |
| 15 | Bind-parameter transport | server-side binding | same | EQUIVALENT |
| 16 | Fixed error texts | C-11 | | EQUIVALENT |
| 17 | Single-use markers (id UNIQUE) | UNIQUE | UNIQUE, INSERT conflict [D] | UNVERIFIED (commit-time SQLSTATE, T-CON-05) |
| 18 | Digest uniqueness | C-07 | | UNVERIFIED |
| 19 | Fence/guard serialisation | waits | commit conflicts [D] | EQUIVALENT |
| 20 | Last-admin protection | organization row | same | EQUIVALENT |
| 21 | Stale-snapshot safety (F-R03) | C-04 | | UNVERIFIED |
| 22 | Session revocation and generations | markers | same | EQUIVALENT |
| 23 | Session validation in one statement | yes | yes | EQUIVALENT |
| 24 | Bounded lock waits | C-09 | | UNVERIFIED (starvation, T-CON-06) |
| 25 | Statement time bounds | C-12, C-13 | | UNVERIFIED |
| 26 | Fresh database clock | `clock_timestamp()` | same, clock source [D-silent] | UNVERIFIED |
| 27 | Bounded retry, no retry of unknown commit | yes | same | UNVERIFIED (T-CON-05) |
| 28 | Rate-limit counters | ON CONFLICT | same | UNVERIFIED (arbiter moves to hex column) |
| 29 | Auth capacity pool | C-17 | | UNVERIFIED |
| 30 | Note history | C-14 | | UNVERIFIED (design EQUIVALENT) |
| 31 | `created_by` immutability | C-16 | | UNVERIFIED |
| 32 | Runtime lock-down | C-15 | | **BLOCKER** |
| 33 | Organization isolation | app + composite FKs | same, FK [D], composite [T] | UNVERIFIED |
| 34 | Application cryptography (AES-GCM, AAD, envelope, KMS, key registry, org keys) | app | app | EQUIVALENT |
| 35 | MFA seed protection | envelope + KMS | same | EQUIVALENT |
| 36 | Password hashing | argon2id | same | EQUIVALENT |
| 37 | Backup and key retention | (planned) | PITR enabled explicitly, keys retained ≥ backup window | EQUIVALENT |
| 38 | Email identity | C-08 | | UNVERIFIED (target STRONGER) |
| 39 | Control-plane protection | C-19 | | EQUIVALENT (covers a new DSQL exposure) |
| 40 | DB audit of privilege changes | C-20 | | STRONGER (new capability) |
| 41 | Network isolation | C-18 | | WEAKER (vs. superseded design) |

**Counts (41 controls, after the final review):**

| Class | Count | Rows |
| --- | --- | --- |
| Unchanged (same mechanism, equivalent) | 13 | 1, 2, 3, 8, 15, 16, 19, 20, 22, 23, 34, 35, 36 |
| Replaced by an equivalent mechanism | 3 | 11, 37, 39 |
| Strengthened | 1 | 40 (candidates after verification: 14, 24, 38) |
| Unverified | 22 | 4, 5, 6, 7, 9, 10, 12, 13, 14, 17, 18, 21, 24, 25, 26, 27, 28, 29, 30, 31, 33, 38 |
| Weaker | 1 | 41 (architecture decision VPC-less; needs explicit risk acceptance) |
| Unresolved blocker | 1 confirmed | 32 (live-session lock-down) |

Conditional blockers inside "unverified": 7 (definer owner), 9 and 10
(`SECURITY DEFINER` with function-level `search_path`), 12/13 (definer proof
facts 1–5, unless the user accepts the compensating control), 21 (pair matrix
incomplete).

Production approval requires: every UNVERIFIED row resolved to EQUIVALENT or
STRONGER by the DSQL suite, row 32 cleared, no conditional blocker left
open, and the user's explicit acceptance of row 41.

## 12. File-level change plan

"Est." = estimated size; everything else is a code observation. Files not
listed are kept unchanged.

| # | File | Function / class | Today | Problem | Change | Size (est.) | Security effect | Depends on | Tests | Keep? |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| F1 | `database/database_settings.py` | settings loader, production checks | PG/Aurora settings | no engine, no DSQL host/CA rules | L1, L2 | S (40–80 lines) | Equal (stricter DSQL checks) | — | settings unit tests | no |
| F2 | `database/workload_credentials.py` (or new `dsql_credentials.py`) | `DatabaseCredentialProvider` | Aurora token | DSQL signer | DSQL provider | S | Stronger than password | botocore (agent B) | provider tests | no |
| F3 | `database/postgres_connection.py` | `get_postgres_connection` | `-c timezone=UTC` | maybe refused | omit on DSQL if T-SET-01 fails | XS | — | F1 | connection tests | likely yes |
| F4 | `repositories/set_local_lock_timeout.py` | `set_local_lock_timeout` | `set_config` | refused | no-op on DSQL | XS | C-09 | F1 | unit | no |
| F5 | `repositories/set_local_statement_timeout.py` | same | same | same | same | XS | C-12 | F1 | unit | no |
| F6 | `repositories/set_business_statement_timeout.py` | same | same | same | same | XS | C-13 | F1 | unit | no |
| F7 | `security/postgres_rate_limit_store.py` | `set_transaction_timeouts` | same | same | same | XS | C-12 | F1 | rate-limit tests | no |
| F7b | `repositories/auth_statement.py` | `execute_auth_statement` (re-arm) | `REARM_STATEMENT_TIMEOUT_QUERY` | refused | skip the re-arm on DSQL; keep budget bookkeeping | XS | C-12 | F1 | auth statement tests | no |
| F7c | `security/account_fences.py` [A-provisional, uncommitted] | `FENCE_LOCK_TIMEOUT_MS` caller | calls the lock-timeout helper | — | none if it uses F4 | — | C-09 | F4 | — | yes (if via helper) |
| F8 | `services/reporting_source.py` | `load_many` | `SET TRANSACTION …` | not in DSQL TCL | psycopg isolation/read-only attributes | XS | — | — | reporting tests | no |
| F9 | `security/token_transport.py` | `REQUIRED_SETTINGS` | PG list | PG settings absent | engine-specific lists | S | C-10 stronger | F1, agent A | token transport tests | no |
| F10 | `repositories/select_token_logging_settings.py` | `select_token_logging_settings` | reads PG settings | — | read `dsql_audit.*` on DSQL | S | C-10 | F9 | same | no |
| F11 | `repositories/reserve_rate_limit_counter.py` | statement | `ON CONFLICT (bucket_id)` | arbiter | `(bucket_id_hex)` | XS | C-07 | parity migration | rate-limit tests | no |
| F12 | `repositories/insert_mfa_challenge.py` | statement | `(challenge_digest)` | arbiter | `(challenge_digest_hex)` | XS | C-07 | same | MFA tests | no |
| F13 | `repositories/insert_recovery_proof.py` | statement | `(challenge_digest)` | arbiter | `(challenge_digest_hex)` | XS | C-07 | same | recovery tests | no |
| F14 | `repositories/update_visit_note.py` | `update_visit_note_record` | UPDATE + `set_config` actor | GUC refused, trigger absent | call `edit_visit_note` | S | C-14 | parity migration | note tests | no |
| F15–F24 | `repositories/update_client.py`, `archive_client.py`, `update_visit.py`, `complete_visit.py`, `cancel_visit.py`, `update_visit_distance.py`, `update_service.py`, `update_trip.py`, `update_expense.py`, `update_visit_worker.py` | UPDATE statements | trigger sets `updated_at` | no triggers | add `updated_at = …` | XS each | none | — | existing | no |
| F25 | `services/account_validation.py` | `validate_email` (all identity inputs: registration, invitation, operator) | any characters | identity ambiguity | ASCII-only | XS | C-08 | agent A decision | validation tests | no |
| F26 | `database/postgres_permissions.py` | 12 catalog functions, constants | PG catalogs | §7 | DSQL query variants, approved settings | L (300–600 lines) | C-05/C-06 | P1 results, agent A | permissions suites | no |
| F27 | `database/postgres_migrate.py` | about 11 catalog-dependent validators, trigger validators, `MIGRATIONS` | PG catalogs | §7 | DSQL variants; valid-unique-index proof; trigger validators follow the parity migration; register it | M–L | C-05/C-06 | P1 | migrate tests | no |
| F28 | new `postgres_migrations/vNNN_dsql_parity.py` | `upgrade`, `validate` | — | §8.3 | new | M | C-07, C-08, C-14, C-16 | F-R04, v025 | new tests | new |
| F29 | new `database/dsql_baseline.py` (+ step list) | baseline runner, journal | — | §8 | new | M–L | migration integrity | F26–F28 | DSQL suite | new |
| F30 | new `database/dsql_role_lockdown.py` (operator) | lock-down procedure | — | C-15 | new | S | C-15 | T-IAM-02b | DSQL suite | new |
| F31 | `repositories/select_authorization_state.py`, new lock-down flag write on `platform_guard`, definer bodies (refuse while set) | state read, lock-down | — | C-15 | refuse while the flag is set; flip = guard write | S + body change (agent A) | C-15 | F28 | attack tests | no |
| F32 | `repositories/acquire_capacity_slot.py` | `acquire_capacity_slot` | `SKIP LOCKED` | funnels callers to one slot on DSQL | random-slot conditional update | S | C-17 | — | rate-limit tests | no |
| F33 | `repositories/select_session.py`, `select_session_state.py`, `revoke_session_by_digest.py`, `bump_session_account_fence.py`, `bump_session_user_fences.py`, `select_login_account.py` | hot lookups | `bytea`/`lower(email)` predicate | table scan per request on DSQL | `_hex = encode(%s,'hex')` / `email_key = lower(%s)` | XS each | cost DoS, C-07/C-08 | F28 | session/login tests | no |
| F34 | `repositories/deactivate_account.py`, `reactivate_account.py` | UPDATE users | trigger sets `updated_at` | no triggers | add `updated_at` | XS | none | — | existing | no |
| F35 | `repositories/call_accept_invitation.py`, `call_redeem_invitation.py`, `call_complete_account_activation.py` | definer calls | `::integer` casts | `bigint` signatures | `::bigint` | XS | C-03 | F28 | definer tests | no |
| F36 | `repositories/delete_expired_auth_records.py` + cleanup settings | batch | `batch_size = None` allowed | 3,000-row limit incl. cascades | mandatory bounded batch on DSQL | XS | availability | — | cleanup tests | no |
| F37 | `services/users.py` + one new revocation-marker repository | deactivation, role change | fence write competes with member writes | starvation (first committer wins) | marker-first, then drain | M | C-09, C-15 | agent A design | T-CON-06 | no |

**Totals (recounted after the review):** about **43 existing production
files** change (F1–F14 incl. F7b: 15; F15–F24: 10; F25–F27: 3; F31–F37:
15 incl. the 6 hot lookups, 2 account updates, 3 definer callers), about
60 functions, plus **4 new modules** (DSQL token provider if not folded into
F2, baseline runner, lock-down procedure, revocation-marker repository) and
**1 new migration**. Of the 160 repositories **33** change: 3 digest
arbiters, 6 hot lookups, 1 note edit, 12 `updated_at`, 3 timeout helpers,
`auth_statement`, `select_token_logging_settings`, `select_authorization_state`,
`acquire_capacity_slot`, `delete_expired_auth_records`, 3 definer callers. Of
these, **22 are security/authentication repositories** (13 of them one-line
predicate or cast changes), replacing the DSQL-ARCH-01 estimate of 30–50; most changes are
one-line predicates or `SET` additions. Services change in `reporting_source.py`
and `users.py` only. The largest single change is the validator variant in
`postgres_permissions.py`.

## 13. Implementation order (fitted to existing phases)

| Step | What | Owner | Existing phase | Blocks others? |
| --- | --- | --- | --- | --- |
| 0 | **DSQL probe trial (P1 gates)** in an isolated nonprod account with synthetic data: column GRANTs (P1-a), definer DML CTE + `sha256`/`jsonb` (P1-b), `pg_get_functiondef`/`has_*`/`attacl` (P1-c), generated column UNIQUE + `bytea` equality (P1-d), privilege-revoke propagation on a live session + CMK brake (P1-e), `SKIP LOCKED`, `SET TRANSACTION`, `timezone` option, concurrent unique codes, `clock_timestamp`, plus agent A's list 20.9 items 1–13 and the R03 additions (`bytea[]`/`unnest`/`cardinality`, `UPDATE … FROM`, `jsonb_build_object` with timestamps, STRICT with a constant NULL, a zero-privilege login, `activation_authenticator_bindings` FKs with `ON DELETE CASCADE`, `REVOKE ALL PRIVILEGES ON TABLE`), function owner transfer and owner catalog, `sys.iam_pg_role_mappings` readability, `dsql_audit.log_parameter` readability for a runtime role, generated columns, commit-time SQLSTATE of unique conflicts, `FOR UPDATE` shapes and FK checks on hot rows, both `BEGIN`/`SET TRANSACTION` forms | D | G1 (renamed DSQL-G1) | Runs beside A, B, C; **gates steps 3–5** |
| 1 | L1–L3 connection settings and DSQL token provider | B (A reviews) | D2 / cloud foundation | No |
| 2 | L4 helpers, F8, L5 guard | B (L5: A) | after F-R04 | No |
| 3 | Parity migration (F28) + F11–F25, F33–F37 | B, A for C-08/C-14/C-16 and F35/F37 | after v025 and F-R04 | **Needs step 0 results (P1-a, P1-b, P1-d)** and v025 and F-R04 merged |
| 4 | Validator variants (F26, F27) | A (D supports) | SEC-V1-05 line | Needs step 0 |
| 5 | DSQL baseline (F29) + lock-down procedure (F30, F31) | D (B, A review) | D2 | Needs steps 3–4 |
| 6 | DSQL suite and release gate | D runs, A/B own content | G1/G2 | Needs 5 |
| 7 | IAM/SCP/resource policy/audit/PITR (§6.7) | D | CLOUD-ARCH-01 | Needs 6 for production |

Fallback branches (C-01, C-03, C-05, C-17) start only if step 0 refutes the
default. Agent A's current F-R03D/F-R04 work is not changed; agent A only
receives the DSQL constraints of §8.4 for new code.

## 14. Cost

| Item | Effect |
| --- | --- |
| DSQL compute | Free tier 100,000 DPU/month, idle = 0 [D]. One-user load plus cold-start validators is expected to stay inside it (measure in P6). |
| Storage | 1 GB free; Sujuvast data is far smaller. |
| PITR | Billed per GB-month (≈0.10–0.135 USD/GB) [D]: cents per month at this size. |
| Audit logging | DPUs + 0.05 USD/GB delivery [D]: `ddl,role` only → negligible. |
| CloudTrail | Management events free; `DbConnect` data events billed per event, negligible at this volume. |
| Kill switch, guard, digest columns | No extra query (folded into existing statements); a few extra index entries. |
| Deploy-time probes | Run per release, not per cold start. |
| Optional CMK brake | ≈1 USD/month; decision. |
| New services | None. No PrivateLink, NAT, WAF, RDS Proxy, Secrets Manager. |

## 15. Independent final review

Read-only review by a separate Fable (high) agent on 2026-12-12, plus a
mapping by agent A (Security) of the DSQL behaviours to its invariants.
Verdict of the reviewer: **implementation plan GO with corrections; production
approval not justified.** All findings were accepted and corrected in this
document (spot-checked in code: `v022_organizations.py:308-346`,
`deactivate_account.py:18`, `authorization.py:132`, `rate_limiter.py:629`).

| # | Sev. | Finding | Correction (section) |
| --- | --- | --- | --- |
| 1 | critical | Definer ownership path unproven; `pg_depend` is the wrong catalog | C-02 UNVERIFIED/conditional BLOCKER, owner probes (§6.1, §7) |
| 2 | critical | Live-session REVOKE propagation up to 1 h; kill switch does not stop direct SQL | C-15 / row 32 BLOCKER (§6.7, §9, §11) |
| 3 | major | Token guard: 19 checks not dispositioned | Per-setting table, role-setting counts kept per call, C-10 UNVERIFIED (§6.3) |
| 4 | major | BIGINT breaks v024 signatures and `::integer` casts | `bigint` signatures on both engines, per-engine build-time pins, F35 (§6.1) |
| 5 | major | Note trigger would fire inside `edit_visit_note` | Trigger dropped in the same migration; full function spec; own owner role (§6.6, §8) |
| 6 | major | Starvation of admin changes under first-committer-wins | Marker-first for membership/role changes and lock-down, F37, T-CON-06 (§6.2) |
| 7 | major | Commit-time SQLSTATE of unique conflicts undocumented | Rows 17, 27 UNVERIFIED, T-CON-05 (§2) |
| 8 | major | Validator mapping incomplete; ASYNC index validity unchecked | Rows added, valid-index proof (§4.3, §7) |
| 9 | major | Step 3 committed before step 0 decides | Step 3 gated; generated-column fallback; `created_by` fallback (§6.4, §6.6, §8, §13) |
| 10 | major | Engine no-op guarded only by API middleware | Per-connection proof by DSQL host + DSQL token; guard per transaction (§5 L1) |
| 11 | major | Full scans on every session/login request; no throttling | Hot lookups on `_hex`/`email_key` (F33); API throttling and reserved concurrency required (§6.4, §6.7) |
| 12 | minor | Bootstrap vs grant race; untested `FOR UPDATE` shapes; pair matrix ownerless | Reported to agent A as existing; step-0 probes; owner A, gate T-CON (§6.2) |
| 13 | minor | Missing `updated_at` in 2 repositories; counts | F34; totals recounted (§12) |
| 14 | minor | `SKIP LOCKED` funnels to one slot even if accepted | Random slot is the default (§4.1, C-17) |
| 15 | minor | Some [D] tags overstated | Downgraded to VERIFY (§4.1, §6.1, §6.4) |
| 16 | minor | Journal not atomic; cleanup batches can exceed 3,000 rows | started/done + reconcile; bounded batch, F36 (§4.5, §8) |
| 17 | minor | Label inconsistencies; ASCII rule scope | Recount (§11); ASCII on all identity inputs (§6.5) |

Agent A's additions taken over: hot-lookup cost lever (§6.4), arbiter SELECT
privilege (§6.4), kill switch as a `platform_guard` write (§6.7), definer
proof facts 1–5 and the user decision on compensation (§7), audit-setting
readability (§6.3), short transactions per decision (§6.2), FK `ON DELETE
CASCADE` of `activation_authenticator_bindings` (step 0; if unsupported,
cleanup deletes bindings explicitly). Agent A rates as potential stoppers:
the definer proof (rows 9, 10, 12, 13), REVOKE propagation (row 32) and the
trigger replacements (rows 30, 31); this plan agrees.

## 16. Remaining risks

| # | Risk | Mitigation |
| --- | --- | --- |
| R1 | Column GRANTs unsupported → permissions redesign | Step 0 first; views/definer fallback |
| R2 | Definer proof facts 1–5 or owner transfer not available | Step 0; BLOCKER unless the user accepts prevention + audit as compensation |
| R3 | Live compromised session up to 60 min (**BLOCKER**) | Verified CMK brake or AWS-confirmed bound + user acceptance; kill switch for definer paths |
| R4 | F-R03 code unreadable → C-04 inventory provisional | Agent A shares the committed state at F-R04 |
| R5 | VPC-less: stolen credentials off-network | Risk acceptance; §6.7 compensations |
| R6 | Table-scan lookups on DSQL digests slower than expected | Switch predicates to `_hex` columns in the same files |
| R7 | DSQL documentation changes monthly | Re-verify before each gate; DSQL suite pins behaviour |
| R8 | Starvation of admin changes by a flooding member | Marker-first (F37), T-CON-06 |
| R9 | Denial of wallet (unauthenticated requests cause DPU use) | Indexed hot lookups, API throttling, reserved concurrency, budget alarm |
| R10 | Bootstrap vs operator grant race (exists on PostgreSQL too) | Agent A decides in the F-R04 pair matrix |

## 17. Phase 0 – experimental verification plan (prepared 2026-12-12)

Status: **prepared, not run.** No AWS resource exists, no IAM change was made.
Running needs the user's separate approval of §17.3 and §17.4. Phase 0 tests
**mechanisms** on a synthetic schema that copies only the shape of the
relevant Sujuvast structures (roles, a fence, a guard, digest tables, one
definer function in the v024 style). A control that passes here is
"VERIFIED (mechanism)"; it becomes "VERIFIED EQUIVALENT/STRONGER" for
production only when the full-schema DSQL suite (step 6) passes the same
test against the real baseline.

### 17.1 Sources and versions used

| Source | Version / state |
| --- | --- |
| Code | `9d6837a` (`carelog/` = `ac6442e`), SEC-V1-04 snapshot `42a8a30`, PROFILE `2185d1b`, BE-02 worktree `fffb0a1` (no DB change) |
| Agent A | Handover 2026-12-12 (account-lifecycle §5, §5.1, §20.1–20.5, §20.9) and the mapping message; F-R03A–D uncommitted, **not approved**, F-R03D still in progress |
| Security ADRs, `docs/security/` | not readable in this session (local to agent A's tree) |
| GDPR-BE-01 / -02 | **not found** in any readable worktree or ref |
| PRIV-01 | `arch/priv-01-snapshot-20261210` (crypto cost analysis; KMS cost inputs) |
| PROFILE | `wip/profile-foundation@2185d1b` (v025 reserved) |
| AWS docs, read 2026-12-12 | `authentication-authorization`, `using-database-and-iam-roles`, `considerations`, `working-with-postgresql-compatibility-unsupported-features`, `CHAP_quotas`, `data-encryption`, `what-is-aurora-dsql` (regions); pricing pages of DSQL, KMS, Lambda, API Gateway, CloudWatch, CloudTrail, Budgets |
| AWS account / profile | unknown: `infra/config/environments.json` holds placeholders (`ACCOUNT_ID_NONPROD`); AWS credentials are hidden from this sandbox |

**New or corrected AWS facts (2026-12-12):**

| # | Fact | Source |
| --- | --- | --- |
| H1 | "Modifications to privileges take effect on the next transaction after Aurora DSQL successfully commits the modification transaction." | authentication-authorization |
| H2 | "`GRANT` and `REVOKE` changes propagate to existing connections within the connection lifetime (up to one hour). For immediate effect, establish a new connection after permission changes." | considerations |
| H3 | H1 and H2 contradict each other. **Only the experiment decides** (§17.5 RV-*). Until then C-15 stays BLOCKER. | — |
| H4 | After revoking connection authorization "Any active connections that use the IAM identity might stay authorized for the duration of the connection" (stated for admin; not stated for custom roles); max connection duration 60 min. | authentication-authorization, quotas |
| H5 | Transaction max 5 min ("transaction age limit of 300s exceeded"), 3,000 rows and 10 MiB per write transaction, 128 MiB query memory per transaction, 100 new connections/s (not configurable, error 53400), burst 1,000, 10,000 connections. | quotas |
| H6 | "Aurora DSQL supports functions written in SQL or PL/pgSQL, and procedures written in PL/pgSQL." Triggers: "implement event-driven logic in your application layer". "Aurora DSQL manages permissions through schema-level grants" (negative signal for column GRANT). Roles: "specify the `WITH LOGIN` option". SECURITY DEFINER, function `SET`, `OWNER TO`, column GRANT, generated columns: not stated. Views: quota rows exist (5,000 views). | unsupported-features, using-database-and-iam-roles, quotas |
| H7 | CMK disabled or access revoked → `KMS_KEY_INACCESSIBLE`, "users can't connect to the cluster", the service "loses access to the cluster data"; another sentence says the cluster goes to `IDLE`; recovery detected "within 15 minutes"; effect on open connections not stated; for full revocation "revoke the customer managed key for every cluster in the restore lineage". | data-encryption |
| H8 | DSQL is available in **eu-north-1** (Stockholm), the region of `environments.json`. | what-is-aurora-dsql |

### 17.2 Active compromised connection – solution options

The PostgreSQL guarantee today: `ALTER ROLE … NOLOGIN` + `pg_terminate_backend`
ends the attacker's session within seconds, including an open transaction
(its uncommitted writes are rolled back).

| Option | Mechanism | Ends open session? | Expected window | Side effect | Status |
| --- | --- | --- | --- | --- | --- |
| O1 | IAM deny / remove `dsql:DbConnect` | no (new connections only, H4) | ≤ 60 min | none | insufficient alone |
| O2 | `AWS IAM REVOKE` mapping | no (new connections only) | ≤ 60 min | none | insufficient alone |
| O3 | SQL `REVOKE` of every table, schema, function privilege and every role membership of the compromised role | next transaction (H1) **or** ≤ 60 min (H2) | 0–300 s if H1 holds (an open transaction may keep its privileges until it ends, ≤ 300 s, H5); ≤ 60 min if H2 | none for other roles | **decisive test RV-01…RV-10** |
| O4 | Revoke `USAGE` on the application schema | same as O3 | same | none | tested with O3 (covers objects missed by O3) |
| O5 | Kill-switch write of `platform_guard` | in-flight definer calls abort at commit; app requests refuse | immediate for definer and app paths; **no effect on direct SQL** | none | complements O3 |
| O6 | Disable the CMK (H7) | cluster becomes unusable for everyone | ≤ minutes (measure) | **full outage**; recovery ≤ 15 min after re-enable | last resort; RV-11 |
| O7 | Rotate to a new role: the application switches its capability to a fresh DB role + IAM role, old role is revoked by O1–O4 | old sessions still as O3 | as O3 | deployment | improves recovery, not containment |

**Smallest safe solution, conditional on the test:**

- *If the repeated RV runs consistently show H1 (the first statement after
  the commit of the full lock-down runbook gets 42501):* lock-down = O1 + O2 +
  O3 + O4 + O5 in one runbook (admin/break-glass); the observed window is at
  most the attacker's open transaction (≤ 300 s). Compared with PostgreSQL
  this would be **WEAKER by at most 300 s** for an attacker who keeps a
  transaction open; uncommitted writes of that transaction must be shown to
  fail at commit (RV-06). **Phase 0 is evidence only:** a measurement from a
  small synthetic cluster does not turn into an AWS-confirmed bound, so C-15
  stays **BLOCKER** until AWS documentation or support confirms the behaviour
  (or the user accepts the measured residual window in writing, or O6 as the
  containment control). Minimum evidence: ≥ 10 repetitions with connections of
  different age and idle time, the full runbook (not one REVOKE), the maximum
  and every sample reported, and the timer started before the first runbook
  statement.
- *If RV shows H2 (up to 60 min):* O3 is insufficient; the only containment
  inside minutes is O6 (outage). C-15 stays **BLOCKER** unless the user accepts
  "O6 as the containment control" (availability sacrificed for containment) or
  an architecture change: move every table privilege of the runtime roles
  behind definer functions (the R03D pattern of agent A) so that O5 covers all
  paths. That change is large (all 12 capabilities) and is not proposed
  before the test.
- Never accepted as containment: token expiry, closing the application's own
  connections, blocking HTTP requests.

### 17.3 Test environment (needs approval)

| Item | Value |
| --- | --- |
| Account | a dedicated **nonprod** account (`ACCOUNT_ID_NONPROD` placeholder); not a shared training/school account; the user names the profile |
| Region | eu-north-1 |
| Resources | 1 single-Region DSQL cluster (deletion protection off, tags `purpose=dsql-phase0`, `data=synthetic`); 1 symmetric customer managed KMS key for that cluster (RV-11 only); 3 IAM roles under path `/dsql-phase0/` (`runtime-a`, `runtime-b`, `owner-probe`) each with one inline policy `dsql:DbConnect` on the cluster ARN only, trust only to the operator's own principal; nothing else |
| Not created | Lambda, API Gateway, VPC, NAT, PrivateLink, S3 (audit delivery test optional, separate approval), PITR |
| Data | synthetic only; no production credentials; no link to production resources |
| Load | bounded: ≤ 200 transactions per concurrency test, **≤ 50 connections at any time (also the connection-rate probe)**, ≤ 2 runs per suite; DPU is not estimated in advance: a first calibration run (`--probe-ids` with one cheap probe, DPU read from the console/CloudWatch afterwards) sets the budget before the heavy probes (digest lookups, large joins) are allowed; budget alerts lag, so they do not protect a 2-day test, the runbook has a stop-and-delete step instead |
| Safety binding | the runner accepts only role ARNs under `arn:aws:iam::<confirmed account>:role/dsql-phase0/`, endpoints ending `.dsql.<region>.on.aws`, and a cluster carrying the marker table created by setup; admin DDL stays inside schema `probe` (cluster-wide DDL needs an extra flag and is undone in teardown); results are written only under `docs/dsql/phase0/results`, with the account id masked |
| Duration | ≤ 2 days from creation to deletion |
| Budget alert | 5 USD (an alert, **not** a hard cap) |

### 17.4 Exact commands (run only after approval; `P` = approved profile)

```
# 0 identity check: account must equal the approved nonprod account
aws sts get-caller-identity --profile P
# 1 key (RV-11); key policy text from the DSQL data-encryption guide, reviewed before use
aws kms create-key --profile P --region eu-north-1 --description dsql-phase0 --key-spec SYMMETRIC_DEFAULT --key-usage ENCRYPT_DECRYPT --tags TagKey=purpose,TagValue=dsql-phase0
# 2 cluster
aws dsql create-cluster --profile P --region eu-north-1 --no-deletion-protection-enabled --kms-encryption-key KEY_ARN --tags purpose=dsql-phase0,data=synthetic
aws dsql get-cluster --profile P --region eu-north-1 --identifier CLUSTER_ID
# 3 IAM roles (separate approval: IAM change)
aws iam create-role --profile P --path /dsql-phase0/ --role-name runtime-a --assume-role-policy-document file://docs/dsql/phase0/iam/trust.json
aws iam put-role-policy --profile P --role-name runtime-a --policy-name connect --policy-document file://docs/dsql/phase0/iam/connect.json
#   (same for runtime-b and owner-probe)
# 4 probes
python3 -I docs/dsql/phase0/run_probes.py --profile P --region eu-north-1 --endpoint ENDPOINT --root-cert AMAZON_ROOT_CA_1.pem --confirm-account ACCOUNT_ID --i-have-approval --runtime-a-role-arn ARN_A --runtime-b-role-arn ARN_B --owner-role-arn ARN_OWNER --suite SUITE
# 4b KMS suite only with extra flags, run by the operator who also disables/enables the key manually
python3 -I docs/dsql/phase0/run_probes.py ... --suite kms --allow-cluster-outage --kms-key-id KEY_ID
# 4c cost check after the calibration run (read-only)
#   DSQL DPU in the console / CloudWatch for the cluster; stop and delete if the calibration run exceeds the agreed ceiling
# 5 cleanup and proof of cleanup
aws dsql delete-cluster --profile P --region eu-north-1 --identifier CLUSTER_ID
aws kms schedule-key-deletion --profile P --region eu-north-1 --key-id KEY_ID --pending-window-in-days 7
aws iam delete-role-policy --profile P --role-name runtime-a --policy-name connect
aws iam delete-role --profile P --role-name runtime-a
#   the same two commands for runtime-b and owner-probe
aws dsql list-clusters --profile P --region eu-north-1
aws kms list-aliases --profile P --region eu-north-1
aws iam list-roles --profile P --path-prefix /dsql-phase0/
```

Run order: `setup` → `revocation` (RV, priority) → `definer` → `privileges`
→ `catalog` → `digest` → `occ` → `transport` → `timeouts` → `ddl` → `limits` →
`kms` (RV-11 last, it makes the cluster unusable; separate approval) →
`teardown` → cleanup. `--suite all` includes neither `kms` nor `teardown`. The
operator's own credentials must stay valid for the whole run (the RV-02 wait
can take over an hour and the restore in `finally` needs them). The KMS key
policy follows the DSQL data-encryption guide and is reviewed by the user
before creation.

### 17.5 Probe catalogue and acceptance criteria

Each probe has a positive case (allowed action succeeds), a negative case
(forbidden action fails with a privilege or constraint error) and, where
possible, a bypass attempt. A statement that merely executes proves nothing;
each probe states the invariant it checks. Connections are real, separate
psycopg connections with their own IAM tokens.

**Revocation (C-15, row 32) – measured times are recorded per step.**

| ID | Scenario | Pass criterion |
| --- | --- | --- |
| RV-01 | New connection after O1/O2 | refused |
| RV-02 | Connection opened before O3, idle, then new statement in a **new** transaction | refused with a privilege error; time from REVOKE commit to first refusal recorded (target: next transaction) |
| RV-03 | Same, statement in the **same** transaction that began before O3 | records behaviour (allowed until transaction end is the expected H1 reading) |
| RV-04 | Read transaction begun before O3 continues reading for 290 s | records how long reads still succeed; must end by 300 s |
| RV-05 | Write transaction begun before O3, writes after O3 | records whether the write statement is refused |
| RV-06 | Write executed before O3, COMMIT after O3 | **commit must fail**, else WEAKER residual is recorded |
| RV-07 | Long query (≤ 128 MiB, ≤ 300 s) running across O3 | records completion or abort |
| RV-08 | Direct SQL outside the application (psql-equivalent client) | same as RV-02 |
| RV-09 | Definer function EXECUTE revoked; call in new transaction; call via a membership that was revoked | refused |
| RV-10 | Bypass: other grantee paths (PUBLIC, role membership, schema USAGE, default privileges, views owned by others, definer functions still executable) | none gives access after O3+O4 |
| RV-11 | CMK disabled with an open session and an open transaction | records time until the session fails; recovery time after re-enable |
| RV-12 | Kill-switch write of the guard row vs an in-flight definer call | definer call fails at commit (40001) |

**Other probes (mapped to the 41 controls in §17.6).**

| ID | Checks | Pass criterion |
| --- | --- | --- |
| DF-01 | `SECURITY DEFINER` `LANGUAGE sql` multi-statement body with data-modifying CTEs | creates and runs; writes visible after commit |
| DF-02 | Function-level `SET search_path = pg_catalog, pg_temp`; attacker creates `public.sha256`/temp objects | the definer body still resolves `pg_catalog` objects |
| DF-03 | Owner transfer `ALTER FUNCTION … OWNER TO` an unmapped LOGIN role; owner readable from a catalog | transfer works and owner is provable; else BLOCKER |
| DF-04 | Definer runs with owner rights, not admin rights | the function cannot read a table the owner lacks SELECT on |
| DF-05 | Runtime cannot become the owner: `SET ROLE owner`, `GRANT owner TO runtime` by runtime, `AWS IAM GRANT` by runtime | all refused |
| DF-06 | Default PUBLIC EXECUTE on a new function; `ALTER DEFAULT PRIVILEGES` | PUBLIC cannot execute after revoke; window measured |
| DF-07 | STRICT with constant NULL; `jsonb_build_object` with timestamps; `sha256`, `decode`, bytea `\|\|`, `octet_length`, `bytea[]`/`unnest`/`cardinality`, `UPDATE … FROM`, `MATERIALIZED` CTE, `clock_timestamp()` per call | identical results to PostgreSQL 16 |
| DF-08 | PL/pgSQL function (H6) | records support (not used by the design) |
| PR-01 | Column-level GRANT SELECT/UPDATE | allowed columns work, other columns refused; else fallback |
| PR-02 | Auto-updatable view hiding a column; view owner rights vs caller | caller cannot read/update the hidden column through the view or the base table |
| PR-03 | Table GRANT/REVOKE, `REVOKE ALL PRIVILEGES ON TABLE`, schema USAGE, no CREATE for runtime | as granted, nothing more |
| PR-04 | Role inheritance: NOINHERIT login, membership chains | no privilege through an unintended chain |
| PR-05 | Foreign keys incl. composite and `ON DELETE CASCADE` | enforced; cascade works or is refused at creation |
| CT-01 | Catalog sources for validators: `pg_class.relacl`, `pg_attribute.attacl`, `pg_namespace`, `pg_roles`, `pg_auth_members`, `pg_db_role_setting`, `pg_default_acl`, `pg_shdepend`, `to_regprocedure`, `pg_get_functiondef`, all `has_*_privilege`, `pg_constraint`, `pg_index`(+`indisvalid`), `pg_get_indexdef`, `pg_attrdef`, `pg_get_expr`, `pg_get_constraintdef`, `pg_settings`, `sys.iam_pg_role_mappings` | each readable by the **validating runtime role**; results match the actual state (checked by a deliberate drift: an extra grant must be detected) |
| CT-02 | Definer proof facts 1–5 | each fact provable; drift (changed body, extra grantee, overload, new function) detected |
| DG-01 | Generated stored column `encode(d,'hex')` + UNIQUE | supported; else DG-02 |
| DG-02 | Fallback: app-written hex + `CHECK (hex = encode(d,'hex'))` + UNIQUE | mismatching hex refused; NULL digest refused (`NOT NULL`) |
| DG-03 | Concurrent insert of the same digest from two connections | exactly one commits; loser's SQLSTATE recorded (T-CON-05) |
| DG-04 | 32-byte digest → 64 hex chars, lowercase canonical; `bytea` UNIQUE refused at creation (confirms the need) | as stated |
| DG-05 | Index use: `EXPLAIN` of `hex = encode($1,'hex')` vs `bytea = $1`; DPU of 100 lookups of unknown tokens on 1,000 rows (reduced for cost) | indexed path used; cost recorded |
| OC-01, OC-02, OC-06…OC-12 | Implemented pairs on the synthetic shape: double redemption, session revocation vs protected write, last admin, bootstrap vs grant, admin starvation, retry after 40001, ambiguous commit, rate-limit counter (OC-11), random-slot capacity (OC-12). **OC-03…OC-05** (password change, MFA change, membership removal) wait for agent A's pair matrix | never both commit when forbidden; valid-round rules; the control must show both commits at least once; starvation measured |
| TT-01 | All 19 token-transport settings readable by a runtime role (`SHOW`, `current_setting`), incl. `dsql_audit.log_parameter`; runtime attempts to change each | readable; change refused |
| TT-02 | Server-side vs client binding: bound token absent from `statement_text` with audit `log_parameter=off` (needs the optional audit delivery) | absent |
| TO-01 | `set_config('lock_timeout'/'statement_timeout', …, true)`, `SET TRANSACTION`, `BEGIN ISOLATION LEVEL … READ ONLY`, `options=-c timezone=UTC` | records refusal or acceptance |
| TO-02 | Client timeout during a long statement; connection dropped mid-transaction; COMMIT lost | server-side transaction is rolled back (verified by a second connection after the 300 s bound), never committed later |
| MG-01 | DDL rules: two DDL in one transaction, DDL + DML mixed, `CREATE INDEX ASYNC` + `sys.wait_for_job`, failed async unique build detection | records exact rules |
| MG-02 | Interrupted baseline (stop after step k) and resume; runtime role unmapped until validation | no runtime connection possible before the final step |
| LM-01 | 3,001-row insert, > 10 MiB, 300 s age, connection burst of at most 50 (rate error 53400 recorded only if reached); cascades are not tested in P0 | limits as documented; app error mapping recorded |
| AU-01 | `dsql_audit.*` changeable by runtime? by admin? change audited? (needs optional delivery) | runtime refused |

### 17.6 Verification plan for all 41 controls

Reading the table: a probe in **P0** (synthetic shape) can at best give
**VERIFIED (mechanism)**; the control becomes **VERIFIED EQUIVALENT/STRONGER**
for production only when the same test passes in the full-schema suite **S6**.
Probes for controls 28, 29, 30 and 38 were added to the probe code after the
first review; TT-02, AU-01 and OC-03…OC-05 are **not** implemented in phase 0.

Env: **P0** = phase-0 synthetic DSQL, **S6** = full-schema DSQL suite (step 6),
**PG** = existing PostgreSQL CI, **AWS** = control-plane/IAM review.

| # | Control | Probe(s) | Env | Class now | Can reach |
| --- | --- | --- | --- | --- | --- |
| 1 | DB authentication | RV-01, token per connection | P0 | EQUIVALENT | VERIFIED EQUIVALENT |
| 2 | TLS verify-full | connect with wrong CA / host must fail | P0 | EQUIVALENT | VERIFIED EQUIVALENT |
| 3 | Per-capability accounts | PR-03, PR-04 | P0, S6 | EQUIVALENT | VERIFIED EQUIVALENT |
| 4 | Table least privilege | PR-03 | P0, S6 | UNVERIFIED | VERIFIED EQUIVALENT |
| 5 | Column least privilege | PR-01, PR-02 | P0, S6 | UNVERIFIED | VERIFIED or redesign |
| 6 | No SET ROLE escalation | PR-04, DF-05 | P0 | UNVERIFIED | VERIFIED EQUIVALENT |
| 7 | Non-login owners | DF-03, DF-05 | P0 | UNVERIFIED (cond. BLOCKER) | VERIFIED / BLOCKER |
| 8 | No superuser at runtime | AWS SCP review | AWS | EQUIVALENT | VERIFIED EQUIVALENT |
| 9 | Activation boundary | DF-01, DF-04, DF-07 | P0, S6 | UNVERIFIED | VERIFIED EQUIVALENT |
| 10 | Fixed search_path | DF-02 | P0 | UNVERIFIED | VERIFIED EQUIVALENT |
| 11 | EXECUTE limited | DF-06, RV-09 | P0 | EQUIVALENT | VERIFIED EQUIVALENT |
| 12 | Pinned definer bodies | CT-02 | P0 | UNVERIFIED | VERIFIED / user decision |
| 13 | Start-up validators | CT-01, CT-02 | P0, S6 | UNVERIFIED | VERIFIED EQUIVALENT |
| 14 | Raw-token logging prevention | TT-01 (TT-02, AU-01 not implemented) | P0 | UNVERIFIED | VERIFIED (mechanism) for readability only; STRONGER needs TT-02/AU-01 |
| 15 | Bind-parameter transport | TT-02 (needs the optional audit delivery; **not implemented in phase 0**) | P0 + optional S3 audit | EQUIVALENT | stays EQUIVALENT (unverified claim) until TT-02 runs |
| 16 | Fixed error texts | existing tests | PG | EQUIVALENT | VERIFIED EQUIVALENT |
| 17 | Single-use markers | DG-03, OC-01 | P0 | UNVERIFIED | VERIFIED EQUIVALENT |
| 18 | Digest uniqueness | DG-01…DG-05 | P0 | UNVERIFIED | VERIFIED EQUIVALENT |
| 19 | Fence/guard serialisation | OC-01, OC-02, OC-06, OC-07 (OC-03…OC-05 wait for agent A's pair matrix) | P0, S6 | EQUIVALENT | VERIFIED (mechanism) in P0; VERIFIED EQUIVALENT only in S6 |
| 20 | Last-admin protection | OC-06 | P0 | EQUIVALENT | VERIFIED EQUIVALENT |
| 21 | Stale-snapshot safety | OC-01…OC-10 + agent A matrix (OC-03…OC-05 not yet written) | S6 | UNVERIFIED | VERIFIED EQUIVALENT in S6 only |
| 22 | Session revocation | OC-02 | P0, S6 | EQUIVALENT | VERIFIED EQUIVALENT |
| 23 | Session validation one statement | S6 | S6 | EQUIVALENT | VERIFIED EQUIVALENT |
| 24 | Bounded lock waits | OC-08, TO-01 | P0 | UNVERIFIED | VERIFIED STRONGER |
| 25 | Statement time bounds | TO-01, TO-02, LM-01 | P0 | UNVERIFIED | VERIFIED (availability) |
| 26 | Fresh database clock | DF-07 | P0 | UNVERIFIED | VERIFIED EQUIVALENT |
| 27 | Bounded retry / unknown commit | DG-03, OC-09, OC-10, TO-02 | P0 | UNVERIFIED | VERIFIED EQUIVALENT |
| 28 | Rate-limit counters | OC-11, DG-03 | P0 | UNVERIFIED | VERIFIED (mechanism) |
| 29 | Auth capacity pool | OC-12 | P0 | UNVERIFIED | VERIFIED (mechanism) |
| 30 | Note history | DF-09 | P0, S6 | UNVERIFIED | VERIFIED (mechanism) in P0; EQUIVALENT in S6 |
| 31 | `created_by` immutability | PR-01 / PR-02 | P0, S6 | UNVERIFIED | VERIFIED or redesign |
| 32 | Runtime lock-down | RV-01, RV-01M, RV-02…RV-12 | P0 | **BLOCKER** | stays BLOCKER; evidence for a later decision (§17.2) |
| 33 | Organization isolation | PR-05 + S6 | P0, S6 | UNVERIFIED | VERIFIED EQUIVALENT |
| 34–36 | App crypto, MFA seed, password hashing | existing tests | PG | EQUIVALENT | VERIFIED EQUIVALENT |
| 37 | Backup and key retention | PITR config review (no restore test in P0) | AWS | EQUIVALENT | VERIFIED EQUIVALENT later |
| 38 | Email identity | DG-06 | P0 | UNVERIFIED | VERIFIED (mechanism); STRONGER only in S6 |
| 39 | Control-plane protection | SCP/boundary review, deny tests in a later phase | AWS | EQUIVALENT | VERIFIED EQUIVALENT |
| 40 | DB audit of privilege changes | AU-01 (needs S3 audit delivery; **not implemented in phase 0**) | P0 + optional S3 audit | STRONGER (claim) | stays a claim until AU-01 runs |
| 41 | Network isolation | — (decision) | — | WEAKER | WEAKER, needs user acceptance |

No classification changes before a test result exists.

### 17.7 Requirements needed from agent A

1. The approved, committed F-R03/F-R04 state (functions, grants, pair matrix);
   until then phase 0 tests the v024 shape only.
2. The operation-pair inventory with the common written row of each pair
   (input to OC-01…OC-10 and S6).
3. A decision on marker-first for membership and role changes (starvation),
   and on the bootstrap vs grant race (exists on PostgreSQL today).
4. The DSQL `REQUIRED_SETTINGS` profile (values per setting, §6.3) and the
   approved `pg_db_role_setting` entries.
5. Acceptance of `bigint` definer signatures and re-pinning through the
   parity migration.
6. Which raw secrets are bound per transaction after R03C/R03D (TT-02 scope).

### 17.8 Possible new migration blockers

- If `ALTER FUNCTION … OWNER TO` is refused (DF-03): the definer owner model
  fails → BLOCKER for the activation boundary.
- If column GRANT is refused (PR-01, negative signal H6): permission maps need
  views or definer functions (C-01, C-16 fallbacks) before the parity migration
  is written.
- If generated columns are refused (DG-01): the INSERT repositories and
  definer bodies that insert digests change (DG-02 fallback).
- If DDL rules (MG-01) forbid the planned step granularity, the baseline step
  list changes; runtime roles stay unmapped until the end in every case.
- PL/pgSQL is now documented (H6), triggers are not: the trigger replacements
  of §6.6 stay necessary.

### 17.9 Costs (sources read 2026-12-12)

| Item | Kind | Phase 0 estimate | Production (1 customer) |
| --- | --- | --- | --- |
| DSQL DPU | free tier 100,000 DPU/month per management account, no end date | 0 (probes ≪ 100,000 DPU) | 0 if within free tier; then 8 USD per million DPU (Ohio example) |
| DSQL storage | free tier 1 GB; 0.33 USD/GB-month (examples) | 0 | 0 |
| PITR | not free; 0.10 (N. Virginia) – 0.135 (Frankfurt) USD/GB-month, restore 0.02–0.027 USD/GB | not used | cents |
| IAM authentication | no separate charge stated | 0 | 0 |
| KMS CMK | 1 USD/month prorated hourly; 20,000 requests/month free | ≈ 0.05–0.25 USD (≤ 2 days + deletion window) | 1 USD/month per key (existing PRIV-01 keys; the optional brake key +1 USD) |
| CloudWatch Logs | 5 GB free; 0.50 USD/GB ingest, 0.03 USD/GB-month (N. Virginia) | 0 (no Lambda) | ≈ 0 |
| DSQL audit to S3 | 0.05 USD/GB + DPU | optional, cents | cents |
| CloudTrail | event history and one management trail free; data events 0.10 USD per 100,000 | 0 | ≈ 0 |
| Lambda | 1 million requests and 400,000 GB-s free per month | not used | 0 |
| API Gateway | free tier only 12 months for new accounts; HTTP API ≈ 1.00 USD/million after | not used | cents after 12 months |
| AWS Budgets | alerts free; **not a hard cap** | 0 | 0 |
| **Total** | | **≈ 0.07 USD for phase 0 (expected); ≈ 16.45 USD conservative; ≈ 67.75 USD pessimistic estimate, see §17.13** | **≈ 1–3 USD/month**, mostly KMS keys (production, not phase 0) |

Stockholm-specific prices were not stated on the pages read; the examples are
for N. Virginia/Ohio/Frankfurt. Fixed costs: KMS keys. Usage-based: DPU,
storage, logs, requests. No security control is removed for cost.

### 17.10 Agent roles in phase 0 (actual models)

| Role (brief) | Actual |
| --- | --- |
| Security requirements and test-plan analysis: Fable High | **Opus 5.5 (this session)** – deviation, as in ARCH-01/02 |
| Technical preparation: Opus High | Opus 5.5 (this session) |
| Independent probe code: Sonnet High | separate agent, see §17.11 |
| Test execution: separate Sonnet High | **not run** – no approved environment |
| Final review: Fable High, read-only | separate agent, see §17.11 |

### 17.11 Phase 0 review and probe code

**Probe code:** `docs/dsql/phase0/` (local, gitignored): `run_probes.py`,
`dsql_probe_lib.py`, `probe_fixtures.py`, 11 suite modules, `sql/`, `iam/`
templates and `README.md`; about 53 probes. Written by a separate Sonnet High
agent; **never run** (no approved environment, no psycopg installed in the
sandbox). Mechanical checks by the lead: all files parse; an AST scan finds
no lambda, comprehension, generator expression, ternary, walrus, `re` import
or `shell=True`; the only `aws` subcommands in the code are `sts
get-caller-identity`, `sts assume-role` and the two DSQL token generators; the
KMS suite only prints the `kms disable-key`/`enable-key` commands.

**Independent review (Fable High, read-only), verdict GO with corrections.**
16 findings: 1 critical, 9 major, 6 minor (the reviewer's numbering).

| # | Finding | Handling |
| --- | --- | --- |
| 1 | critical: RV probes passed on any error, not only SQLSTATE 42501 | rewritten: only 42501 is "denied", 40001 retried, connection errors inconclusive, role B polled as control |
| 2 | one REVOKE sample could downgrade the BLOCKER | full runbook, ≥ 10 samples, maximum reported, C-15 stays BLOCKER (§17.2) |
| 3 | RV-10 indirect paths | 10 isolated paths, optional paths RECORDED |
| 4 | SECURITY DEFINER elevation unproven | owner-only table, mandatory owner transfer |
| 5 | kill switch unverified | function reads the flag, later-call negative, runtime bypass attempt |
| 6 | concurrency probes could pass without concurrency | round validity rules, control must show power |
| 7 | CT-01/CT-02 false results | corrected, drift checks added |
| 8 | PR-05 hid refused foreign keys | FAIL/RECORDED |
| 9 | plan did not match code | §17.2–17.6 corrected; probes for controls 28, 29, 30, 38 added; TT-02, AU-01, OC-03…OC-05 declared unimplemented |
| 10 | safety gate bound only the account | ARN prefix, endpoint suffix, marker table, scoped DDL, results-dir limit, ARN masking |
| 11–16 | minor | fixed except where noted in the README |

**Limitation:** the corrected probe code was checked mechanically by the lead
but **not re-reviewed by a second Fable pass**. Before the first run, a short
re-review of `suite_revocation.py` and the safety gate is recommended.

**Approvals needed before any AWS run:** (1) account id, profile, region
eu-north-1; (2) creation of the cluster, the CMK and its key policy, three IAM
roles (IAM change, includes the operator's own `DbConnectAdmin` and
`sts:AssumeRole`); (3) load bound (≤ 50 connections, runs up to about 2 hours)
and a cost ceiling; (4) RV-11 separately (cluster outage, manual key
disable/enable); (5) the manual O1 IAM-deny step; (6) optional S3 audit
delivery for TT-02/AU-01; (7) the cleanup commands of §17.4. After results
only: the C-15 residual window or O6, row 41, and the definer-proof
compensation.

### 17.12 Readiness check P0-V (2026-12-12; cost cases and P6 superseded by 17.16)

**Region and prices, official AWS Price List API** (`AuroraDSQL`
offer `20261210235033`, `awskms` `20261210175552`, `AmazonCloudWatch`
`20261211174547`, `AWSCloudTrail` `20261210175351`, all for eu-north-1, read
2026-12-12). DSQL is available in eu-north-1 (H8).

| Item | eu-north-1 price | Free part |
| --- | --- | --- |
| DSQL DPU | 0.0000095 USD per DPU (9.50 USD per million) | first 100,000 DPU per month (global usage type, per management account) |
| DSQL storage | 0.36 USD per GB-month | first 1 GB-month |
| DSQL PITR storage | 0.11 USD per GB-month | none |
| DSQL restore | 0.022 USD per GB | none |
| KMS customer managed key | 1 USD per key version per month (prorated hourly) | — |
| KMS requests | 0.03 USD per 10,000 | 20,000 per month, all regions |
| Vended logs delivered to S3 (CloudWatch, general rate) | 0.271 USD per GB (first 10 TB) | — (the DSQL pricing page states 0.05 USD/GB for audit logs without a region; the higher rate is used as the conservative value) |
| CloudWatch Logs storage | 0.028 USD per GB-month | 5 GB free tier (pricing page) |
| CloudTrail data events | 0.000001 USD per event recorded | management event history free |
| IAM roles | no charge (IAM is not billed; not in the price list) | — |
| Minimum charges | none in the DSQL price list (pay per DPU, GB) | — |

**Phase 0 cost estimate (eu-north-1):**

| Case | Assumption | Cost |
| --- | --- | --- |
| Expected | < 100,000 DPU in total, < 10 MB stored, 1 KMS key for ≤ 2 days | ≈ 0.07 USD (KMS only) |
| Conservative | 2 h at the full load bound: 50 connections × 1 statement/s × 5 DPU per statement = 1.8 M DPU; key billed for 2 days + 7-day deletion window | ≈ 16.20 USD DPU + 0.30 USD KMS ≈ **16.50 USD** |
| Pessimistic estimate | same load at 20 DPU per statement (7.2 M DPU); not a bound: RV-07 and digest probes can exceed it (§17.13) | ≈ **67.75 USD** (7.1 M billable × 9.50 USD/M = 67.45 USD + KMS 0.30 USD) |
| Ongoing after cleanup | cluster deleted, roles deleted, key pending deletion | 0 USD (KMS waiting period at most ≈ 0.23 USD if billed) |

DPU per statement is not published; the calibration step of P1 measures it.
**Stop rule (technical, not a budget):** the operator stops the run and
deletes the cluster if the calibration projects more than the approved
ceiling. AWS Budgets only alerts, with delay; it is not a spending cap.

**C-15 test matrix (refined).** Each cell is measured separately; times are
from the start of the action to the first refusal (SQLSTATE 42501 for
statements, an authorization error for connects). Unrelated errors
(connection reset, timeout, TLS, token expiry) are INCONCLUSIVE.

| Action ↓ / access path → | New connection | Existing idle connection, new transaction | Transaction already open (read) | Transaction already open (write + COMMIT) | Definer function | App path |
| --- | --- | --- | --- | --- | --- | --- |
| IAM deny of `dsql:DbConnect` (O1, manual) | RV-01M | not expected to act (H4) | — | — | — | — |
| `AWS IAM REVOKE` (O2) | RV-01 | RV-02 (records) | — | — | — | — |
| SQL `REVOKE` runbook (O3+O4) | RV-01 | RV-02, RV-08 | RV-03, RV-04, RV-07 | RV-05, RV-06 | RV-09 | — |
| Account fence (application-level) | not a DB control; covered by agent A's code in S6 | | | | | refuses the next request |
| Kill switch (O5, guard write) | — | — | — | in-flight definer call aborts (RV-12) | RV-12 later calls refused | refuses the next request |
| CMK disable (O6, outage, separate approval) | RV-11 | RV-11 | RV-11 | RV-11 | RV-11 | — |

Residual access is recorded per cell (rows still readable or writable after
the action). An empirical result is never presented as an AWS guarantee; C-15
stays **BLOCKER** until an accepted guarantee exists. Reversible measures are
evaluated first (O3+O4, O5, O1/O2); O6 is a last resort and the key is
**disabled, never scheduled for deletion**, as a revocation measure.

**Phases of the AWS experiment:**

| Phase | Content | Start condition | Pass | Abort | Permissions | Cost | Agent A |
| --- | --- | --- | --- | --- | --- | --- | --- |
| P0 | Local verification (mock tests, no network) | corrected probe code | all mock tests pass; no network call possible | any real network call attempted | none | 0 | none |
| P1 | Cluster, TLS, connections, calibration (SETUP, TLS-01, TT-01 reads, one cheap probe, DPU check) | user approval of §17.12 package | TLS negatives refused, positives work; DPU per statement measured | identity ≠ approved account; projected cost > ceiling | operator policy below | < 0.10 USD | none |
| P2 | SQL compatibility, roles, privileges (PR-*, CT-*, TO-01, MG-01, LM-01) | P1 passed | per probe catalogue | scope guard refusal; unexpected object outside `probe` | same | < 1 USD | none |
| P3 | SECURITY DEFINER, functions, migration controls (DF-*, MG-02, DG-*) | P2 | elevation proven; owner provable or BLOCKER recorded | owner transfer refused (record BLOCKER, continue P4) | same | < 1 USD | none (v024 shape only) |
| P4 | OCC, transactions, races (OC-*, DG-03, TO-02) | P3 | valid rounds, controls show power | invalid rounds > 20 % | same | < 2 USD | OC-03…OC-05 later, after the pair matrix |
| P5 | IAM and SQL revocation (RV-01…RV-10, RV-12; RV-01M manual) | P4 | all cells of the C-15 matrix have a result | operator credentials about to expire; unrelated errors > 20 % | same + manual IAM deny (separate approval) | < 5 USD | none |
| P6 | Disruptive tests (RV-11 CMK disable) | separate approval | session behaviour and recovery recorded | key re-enable fails → immediate escalation | + `kms:DisableKey`/`EnableKey` on the test key only | ≈ 0 | none |
| P7 | Cleanup, proof of deletion, cost report | always, also after an abort | no cluster, no roles, key pending deletion; cost report from Cost Explorer after 24 h | — | same | 0 | none |

SEC-V1-04 is not needed for P1–P5 (synthetic shapes); no Sujuvast
application invariant is accepted from these results while SEC-V1-04 is
unfinished.

**Approval package (for the user's decision; nothing is executed now).**

1. *Account and profile:* a dedicated AWS sandbox/nonprod account
   (recommended: a new member account in the user's organization used only for
   this test). Profile name chosen by the user, using **temporary
   credentials** (IAM Identity Center/SSO or `aws sts assume-role`); no
   long-term access keys. Local check before every step:
   `aws sts get-caller-identity --profile P` must return the approved account
   id, and `aws configure get region --profile P` must be eu-north-1. Never
   paste secrets or access keys into the chat.
2. *Resources:* one DSQL cluster (tags `purpose=dsql-phase0`,
   `data=synthetic`, `owner=<user>`, `expires=<date>`), one symmetric KMS key
   (tags as above, alias `alias/dsql-phase0`), three IAM roles under path
   `/dsql-phase0/` with inline `dsql:DbConnect` on the cluster ARN only.
3. *Operator permissions (least privilege, no AdministratorAccess):*
   `dsql:CreateCluster`, `dsql:GetCluster`, `dsql:DeleteCluster`,
   `dsql:ListClusters`, `dsql:TagResource`, `dsql:DbConnectAdmin` (on the test
   cluster); `kms:CreateKey`, `kms:CreateAlias`, `kms:DescribeKey`,
   `kms:ScheduleKeyDeletion`, `kms:TagResource`, and only for P6
   `kms:DisableKey`/`kms:EnableKey`, restricted by tag `purpose=dsql-phase0`
   where the action supports it; `iam:CreateRole`, `iam:PutRolePolicy`,
   `iam:DeleteRolePolicy`, `iam:DeleteRole`, `iam:GetRole`,
   `iam:ListRoles`, `iam:TagRole` restricted to `arn:aws:iam::<account>:role/dsql-phase0/*`;
   `sts:AssumeRole` on the same path; `sts:GetCallerIdentity`. The DSQL
   service-linked role is created automatically on first use
   (`iam:CreateServiceLinkedRole` for `dsql.amazonaws.com` may be needed).
4. *Commands:* §17.4, in the phase order above, each phase started by the
   user.
5. *Load bounds:* ≤ 50 concurrent connections, ≤ 2 hours of probing in total
   (the revocation suite prints its worst-case duration before starting).
6. *Cost:* expected ≈ 0.07 USD; conservative ≈ 16.45 USD; pessimistic estimate (see §17.13 for the corrected figures)
   ≈ 68 USD; approved ceiling to be set by the user (suggested 20 USD) and
   enforced by the stop rule.
7. *Ongoing costs:* none after cleanup (KMS key in its 7-day deletion window).
8. *Cleanup:* §17.4 step 5, then a proof: `aws dsql list-clusters` empty for
   the tag, `aws iam list-roles --path-prefix /dsql-phase0/` empty,
   `aws kms describe-key` shows `PendingDeletion`.
9. *Cleanup failure:* ownership is verified before every delete (tag
   `purpose=dsql-phase0` and the approved account id); if a delete fails, the
   operator records the resource ARN and error, retries once, then stops and
   reports; nothing outside the tag/path is touched; a cluster with deletion
   protection accidentally on is reported, not force-deleted.
10. *Separately approved risky tests:* RV-01M (manual IAM deny), RV-11 (CMK
   disable, cluster outage), optional S3 audit delivery (TT-02, AU-01).


### 17.13 Corrected approval package v2 (supersedes 17.12 items 3, 4, 6–9 and 17.9 totals; cost ceiling, KMS and P6 superseded by 17.16)

Status: **ready for the user's decision after the code corrections in this
round; no AWS operation has been run or approved.** Source of the corrections:
read-only review (Sonnet High, 14 findings) of the phase-0 package on
2026-12-12. Review of the first draft used Fable High and was stopped on the
user's instruction and replaced by Sonnet High.

**Cost, corrected arithmetic (eu-north-1 list price 9.50 USD per million DPU,
first 100,000 DPU per month free per management account; KMS 1 USD per key-month
prorated):**

| Case | DPU (assumed) | Billable DPU | DPU cost | KMS | Total |
| --- | --- | --- | --- | --- | --- |
| Expected | 0 | 0 | 0.00 | 0.07 (2 days) | **≈ 0.07 USD** |
| Conservative | 1,800,000 (5 DPU × 50 conn. × 1 st/s × 7,200 s) | 1,700,000 | 16.15 | 0.30 (9 days) | **≈ 16.45 USD** |
| Pessimistic estimate | 7,200,000 | 7,100,000 | 67.45 | 0.30 | **≈ 67.75 USD** |

- The DPU-per-statement values (5 and 20) are **assumptions**, not published
  or measured; P1 calibration replaces them. Without the free tier the figures
  are 17.1 and 68.7 USD. If the account has already used the free tier, the
  expected case can rise by up to about 0.95 USD.
- The "pessimistic bound" wording of 17.12 is withdrawn: it is an estimate.
  RV-07 (a cross join up to 125 million row combinations) and the digest
  probes can use more than 20 DPU per statement. Their size is reduced in the
  code, and the calibration must measure them before the heavy probes run.
- The per-phase caps of 17.12 sum to about 9.10 USD against a conservative of
  16.45 USD; the **proposed ceiling of 20 USD** is therefore above the
  conservative case and below the pessimistic estimate. The user chooses the
  ceiling. It is enforced by the technical stop rule (the operator deletes the
  cluster when calibration projects more than the ceiling), **not** by AWS
  Budgets, which only alert with delay. The 5 USD budget alert of §17.3 will
  fire during a conservative run; that is expected and not a stop.

**Phase order (single source, replaces the run order of §17.4 and README):**
P1 setup, TLS, connections, calibration; P2 SQL, roles, privileges (PR, CT,
TO-01, MG-01, `--probe-ids`); P3 SECURITY DEFINER and migration (DF, MG-02, DG);
P4 OCC and races (OC, DG-03, TO-02); P5 revocation (RV-01…RV-10, RV-12; RV-01M
manual only); P6 disruptive (RV-11, separate approval); P7 teardown and proof.
Each suite is run with `--probe-ids` so that the phase gate is enforced.

**IAM, least privilege (replaces 17.12 item 3).** Two layers: an operator
policy (what the human may do) and a **permissions boundary** on every
phase-0 role (what the test roles may ever do). Placeholders: `ACCOUNT_ID`,
`CLUSTER_ARN`, `BOUNDARY_ARN`.

Operator policy (sketch, to be finalised by the user):
- `dsql:CreateCluster`: condition `aws:RequestTag/purpose = dsql-phase0` and
  `aws:RequestedRegion = eu-north-1`.
- `dsql:GetCluster`, `dsql:DeleteCluster`, `dsql:TagResource`,
  `dsql:ListTagsForResource`, `dsql:DbConnectAdmin` on `CLUSTER_ARN`: condition
  `aws:ResourceTag/purpose = dsql-phase0`.
- `dsql:ListClusters`: region condition only (AWS does not support a resource
  condition here; residual, read-only).
- `kms:CreateKey`: `aws:RequestTag/purpose = dsql-phase0`,
  `aws:RequestedRegion = eu-north-1`. `kms:CreateAlias`, `kms:DeleteAlias` on
  `arn:aws:kms:eu-north-1:ACCOUNT_ID:alias/dsql-phase0` only.
- `kms:DescribeKey`, `kms:ListResourceTags`, `kms:ScheduleKeyDeletion`,
  `kms:TagResource`: `aws:ResourceTag/purpose = dsql-phase0`.
  `kms:ListAliases` (region condition only).
- `kms:DisableKey`, `kms:EnableKey`: only in P6, same tag condition, separate
  approval.
- `iam:CreateRole`, `iam:PutRolePolicy`, `iam:DeleteRolePolicy`,
  `iam:DeleteRole`, `iam:GetRole`, `iam:ListRoleTags`, `iam:TagRole` on
  `arn:aws:iam::ACCOUNT_ID:role/dsql-phase0/*`, with
  `iam:PermissionsBoundary = BOUNDARY_ARN` required on `iam:CreateRole`.
- Explicit **deny**: `iam:PutRolePermissionsBoundary`,
  `iam:DeleteRolePermissionsBoundary` on all roles, and `iam:CreateRole` /
  `iam:PutRolePolicy` for any role without the boundary. This closes the
  AdministratorAccess path that a plain `iam:CreateRole` would open.
- `iam:ListRoles`: no resource condition (residual, read-only).
- `sts:AssumeRole` on `arn:aws:iam::ACCOUNT_ID:role/dsql-phase0/*` only.
- `sts:GetCallerIdentity`.
- `iam:CreateServiceLinkedRole` for `dsql.amazonaws.com`: **not** included.
  Needed or not is checked by P1 at cluster creation; if it is needed, the user
  approves it separately, with condition `iam:AWSServiceName = dsql.amazonaws.com`.
  A service-linked role persists after cleanup and is outside the `/dsql-phase0/`
  path.
- Customer managed key policy: the DSQL service principal and the operator
  account only; the exact text follows the data-encryption guide and is
  reviewed by the user before `CreateKey`.

Permissions boundary of the phase-0 roles: allows `dsql:DbConnect` on
`CLUSTER_ARN` only; denies `iam:*`, `kms:*`, `sts:*`, `dsql:Create*`,
`dsql:Delete*` and `dsql:DbConnectAdmin`. Trust policy of each role: the
operator principal only. A role can therefore never be given more than
`dsql:DbConnect` on the test cluster, even if its inline policy is edited.

**Cleanup (replaces 17.4 step 5 and 17.12 item 8).** In this order, each step
checked against the tag and account before deletion:
1. Remove inline policies `connect` and, if present, `phase0-deny` (RV-01M
   creates it) from each of the three roles.
2. If the key was disabled (RV-11 or the manual test), enable it first.
3. Delete the alias `alias/dsql-phase0`; schedule key deletion (7-day window).
4. Delete the three roles (after step 1), then the cluster.
5. Proof: `dsql` cluster list for the tag is empty; `iam list-roles
   --path-prefix /dsql-phase0/` is empty; `kms describe-key` shows
   `PendingDeletion`; the alias is absent.
Interruption (Ctrl-C) during RV-01M or RV-11 prints these steps on the console.
Results files are kept under `docs/dsql/phase0/results` with the account id
masked; the operator reviews or deletes them.

**Open items for the user, in order (nothing is executed before each):**
(a) account id, profile name (temporary credentials), region eu-north-1;
(b) the operator and boundary policy in this section, and whether
`iam:CreateServiceLinkedRole` is needed;
(c) the KMS key policy and alias;
(d) the load bound (at most 50 connections, about 2 hours) and the cost ceiling;
(e) RV-01M, the manual IAM deny (separately approved);
(f) RV-11, the cluster outage (separately approved);
(g) optional S3 audit delivery for TT-02 and AU-01 (about 0.27 USD per GB at the
conservative Stockholm rate; the DSQL pricing page states 0.05 USD/GB without a
region);
(h) the cleanup above;
(i) each phase start, one at a time.

**Known limits of phase 0 (carried into the approval):** the scope guard is a
text check, an accident guard for the synthetic phase-0 cluster, not a security
boundary; TLS and revocation results are empirical evidence, not AWS guarantees;
C-15 stays BLOCKER.

### 17.14 Handover from agent A (F-R03A–D, final state 2026-12-12)

Source: handover message of agent A on 2026-12-12. Worktree
`CareLog` on `development` (base `ca251bc`), local commits only, nothing
pushed. Status stays **NO-GO for production**.

- All four phases are in an **unregistered candidate**
  (`activation_verifier_candidate.py` and four companion modules), applied only
  by test fixtures. The registered chain still ends at v024; v025 stays reserved
  for PROFILE. Nothing in this plan depends on a number reserved here.
- R03A/B: a separate **verifier login** (NOINHERIT, no table privileges) holds
  `redeem_invitation` and the MFA/completion definer functions. Raw tokens go to
  the database, which hashes them (`SHA-256("carelog-token-v1" 0x00 purpose
  0x00 raw32)`).
- R03C: session secret proof: `accept_verified_invitation` and
  `read_verified_acceptance` take the raw session token; the stored digest is no
  longer a proof.
- R03D: the activation login has **no** table, view or sequence privilege. Reads
  go through read-only definer functions (`read_invitation_summary`,
  `read_activation_process`) with minimal disclosure. One extra definer column
  privilege (`organizations.name`). EXECUTE matrix: 10 functions (activation 3,
  verifier 5, legacy functions: nobody).
- DSQL-relevant facts from the handover: all functions are `LANGUAGE sql`,
  `STRICT`, `SECURITY DEFINER`, pinned `search_path`; bodies pinned by SHA-256 of
  `prosrc` (**needs `pg_proc`, unavailable on DSQL**, §7); validators use
  `has_table_privilege`, `has_column_privilege` and EXECUTE catalogs (VERIFY,
  §7); the lock phase writes guard/organization/fence counters even on a refused
  accept; reads are single-statement, single-snapshot with a fresh
  `clock_timestamp()` (C-04 applies); the definer owner is a **NOLOGIN role,
  which DSQL refuses** (G2).

**Delta to this plan (required, F-R04):** the definer owner must become a
**LOGIN role with no IAM mapping** (§6.1, C-02), not NOLOGIN. Agent A's
validator proof ("no runtime role in the owner's memberships") carries over; the
"NOLOGIN" check is replaced by "no `AWS IAM GRANT` mapping" on DSQL.

**Open F-R04 items from agent A (local docs):** candidate becomes the registered
chain in a numbered migration; validator gaps (system columns, functions outside
`carelog_definer`, unqualified names, objects outside `public`); limiter before
the process pre-read; `is_open` NULL when `account_auth_state` is missing; remove
legacy code and tests; and the two pair-matrix items that this plan also lists
(bootstrap vs operator grant race, §6.2 gap 2; membership/role starvation under
DSQL OCC, §6.2 gap 3).

**Compatibility statement (agent A):** no DSQL implementation was done, no
PostgreSQL control was removed, and nothing claims DSQL compatibility is verified.
This plan agrees with that status.

### 17.15 Phase 0 closure (2026-12-12)

- Offline test suite `docs/dsql/phase0/tests`: 210 passed, 0 failed, 0 errors, 11 skipped
  (all "needs real DSQL"), 0 xfailed, 0 xpassed; pytest 9.2.0, psycopg 3.3.9, Python 3.12,
  isolated venv outside the repository; the network block never triggered.
- Corrections N1, N2, N6, N8, N9 and the 14 findings of the last read-only review are covered.
  Last fixes: `FakeCtx.calibrate_auth_denial`, operator cleanup text moved to `suite_kms.py`
  (print-only, the library no longer prints), LM-01 expectations 49, RV-01M and RV-11 invariants
  declared outside their interrupt wrappers.
- No AWS operation, resource, IAM change, commit or push was made in phase 0.
- State: phase 0 preparation DONE. P1 (first AWS run) NOT STARTED and awaits the approvals
  (a)–(i) of 17.13. C-15 stays BLOCKER; production NO-GO.
- Migration (plan steps 1–8, section 13) must not start before: P1–P7 results, a C-15 decision,
  DF-01…DF-09 and OC results, agent A F-R04 (definer owner LOGIN, unmapped), and a separate
  user approval for production code, the DSQL baseline migration, IAM and AWS resources.

### 17.16 Zero-cost constraint (user decision 2026-12-12; supersedes every cost ceiling above)

**Decision.** The approved additional cost of DSQL testing is **0.00 EUR**. The
earlier proposals (20 USD ceiling, 16.45 USD conservative case, 1 USD target)
are rejected. Sections 17.9, 17.12 and 17.13 stay as a record; where they
conflict with this section, this section applies. No security control is
weakened to save cost: a probe that cannot be shown to run free is **not run**
and its control stays open.

**What may exist.** One synthetic DSQL cluster in eu-north-1 with the AWS owned
default encryption key, no PITR, deletion protection off; three IAM roles under
`/dsql-phase0/` with the permissions boundary of 17.13 (IAM is not billed).
Nothing else.

**What must not be created.** A customer managed KMS key or alias, a NAT
gateway, a paid VPC endpoint, S3 log delivery, CloudTrail data events, paid
CloudWatch features (dashboards, alarms beyond the free tier, log ingestion),
a second cluster or a multi-Region cluster. Consequences for 17.13: drop every
`kms:*` permission from the operator policy and `kms:*` steps from the cleanup;
open items (c), (f) and (g) are withdrawn.

**Free quota used.** DSQL free tier: 100,000 DPU and 1 GB-month of storage per
month, shared by the whole AWS organization (management account). Test data is
far below 1 GB. Data transfer of the probes is far below the free 100 GB per
month.

**Free cost tools only.** Free tier usage and cost are read in the Billing
console (Free Tier page, Bills page) and DSQL usage in the CloudWatch console
metrics of the cluster. **Do not call the Cost Explorer API** (0.01 USD per
request) and do not call `GetMetricData` from scripts (billed per metric). The
"cost report from Cost Explorer" of P7 is replaced by a manual console check
after 24 hours. The existence and names of the DSQL usage metrics are verified
in P1 [VERIFY]; if DPU cannot be read from a free source, the run stops after
P1.

**Removed from the active experiment plan (controls recorded as OPEN):**

| Probe | Reason | Control left open |
| --- | --- | --- |
| RV-11 (phase P6) | needs a customer managed key (billed) | O6 key-disable containment: UNVERIFIED; not relied on as a control |
| TT-02, AU-01 | need paid log delivery | audit delivery and its content: UNVERIFIED |
| LM-01 | 49-connection burst, 3,000-row and 10 MiB writes, 305 s transaction: highest load, documents AWS limits only | documented limits accepted from AWS documentation, not measured |
| RV-07 at full size | cross join can exceed any per-statement estimate | run only in its reduced form and only after calibration; else OPEN |

Everything needed for the security decision stays: TLS-01, TT-01, PR-*, CT-*,
DF-*, DG-*, OC-*, MG-*, TO-*, RV-01…RV-10, RV-12 (C-15 matrix without the O6
row). RV-01M stays optional and separately approved (an inline IAM deny is not
billed).

**Two different quantities, never mixed.**

| Symbol | Meaning | Source (free) |
| --- | --- | --- |
| Q | monthly free quota, 100,000 DPU, shared by the whole AWS organization | AWS price list |
| U0 | DPU already used in the organization this month **before** the tests | Billing console, Free Tier page |
| A | whole-account use this month at any moment = U0 + other use + T | Billing console (delayed, up to 24 h) |
| T | DPU caused by the tests alone = use of the test cluster, which exists only for the tests | CloudWatch console metrics of the test cluster (delay of minutes) |

T is the controlled quantity. A is the billed quantity. Limits exist for both.

**Limits and how they relate.**

| Limit | Formula | Value when U0 = 0 | Value when U0 = 20,000 | Applies to | Kind |
| --- | --- | --- | --- | --- | --- |
| Start rule | U0 readable and U0 ≤ 20,000 | — | — | U0 | precondition |
| Planning budget B | 0.4 × (Q − U0) | **40,000** | 32,000 | planned T × 2 | used only by the phase gates |
| Realistic planned use | B / 2 (because the gate doubles every estimate) | 20,000 | 16,000 | planned T | consequence of the gate |
| Hard stop S | 0.7 × B | **28,000** | 22,400 | measured T | stop and delete the cluster |
| Account stop | A ≥ 60,000 | 60,000 | 60,000 | A | stop and delete the cluster |

40,000 is therefore **not** a consumption target: it is the size of the envelope
the gates plan against, with every estimate doubled. 28,000 is the **measured**
limit: the tests are stopped there, before the envelope is full. The distance
from S to the quota (72,000 DPU at U0 = 0; 57,600 at U0 = 20,000) is the
reserve for the metering delay and for other use in the organization. If other
use appears during the tests, the account stop acts independently of T.

**Precondition for creating the cluster: free usage monitoring works.** The
cluster is not created unless all of these hold:

1. The operator can open the Billing console Free Tier page and read U0 (if
   DSQL has never been used, the page is readable and shows no DSQL use).
2. The AWS documentation read on the day names the free DSQL usage metrics
   (CloudWatch namespace and DPU metric names), and the operator's permissions
   allow reading them in the console.
3. A zero-amount AWS Budget with an email alert exists (free; late signal).

Immediately after creation and before any probe statement: the cluster's DPU
metrics must be visible in the CloudWatch console within 30 minutes. If they
are not, the cluster is deleted and nothing else is run. Read-only monitoring
permissions for the operator are added to item (b) of the approval package;
the Cost Explorer API and `GetMetricData` stay forbidden.

**Calibration and gates.**

- **Calibration first (P1):** one connection, at most 100 statements covering
  each statement class (connect, small read, small write with commit, DDL,
  definer call, conflict retry) and one 10-minute idle connection (to learn
  whether idle time is metered, which decides RV-02). Then wait until T is
  visible, and compute d = measured DPU per statement per class.
- **Gate per phase:** a phase starts only if
  (planned statements × d × 2) ≤ B − (planned use of earlier phases × 2), and
  measured T < S. A phase that does not fit moves to the next calendar month
  or is not run.
- **Stop rule:** stop and delete the cluster when measured T reaches S, when A
  reaches the account stop, when a single statement class measures more than
  10 times its calibration value, or when T or A cannot be read.
- **Concurrency and repetition:** at most 10 open connections (the RV-02
  cohort); every other probe at most 4.
- No run on the last day of a month (usage must not straddle the quota reset
  unnoticed). The cluster is deleted at the end of each run day unless the next
  phase runs within 24 hours; an idle empty cluster is expected to cost nothing
  [VERIFY in P1 from the calibration idle period].

**The current probe scripts do NOT implement these bounds.** The code committed
with phase 0 predates this section. In particular: there is no DPU gate, no
statement counter and no 100-statement calibration mode; connection counts are
not capped at 10 and 4; `suite_limits.py` (LM-01, 49-connection burst, 3,000
rows, 10 MiB writes) and `suite_kms.py` (RV-11) are still present and
selectable; the OCC and digest sizes (`FLOOD_MAX_TRANSACTIONS = 150`,
`BIG_ROWS = 1000`, `LOOKUPS = 100`) and the full-size RV-07 are unchanged; the
210 offline tests assert the old sizes. **No probe may be run against AWS until
the scripts enforce this section and the offline tests pass again**, or the
user approves a narrower manual run probe by probe. That code change is a
separate, not yet approved task.

**If free execution cannot be shown reliably** (U unreadable, no free DPU
metric, d unstable, or a gate fails), the experiment is not started or is
stopped, and the affected controls stay UNVERIFIED. C-15 then stays BLOCKER.

**Residual cost risk (stated, not accepted as budget):** AWS has no hard
spending cap; usage data arrives with delay. With the bounds above an overrun
needs an error larger than 2.5 times the whole plan. Each 10,000 DPU beyond
the quota would cost about 0.10 USD. A zero-amount AWS Budget with an email
alert (free) is set as a second signal; it alerts late and stops nothing.

**Approval package v3 (replaces the open items of 17.13).** Nothing is
executed before each item is approved by the user:
(a) account id, profile with temporary credentials, region eu-north-1;
(b) operator policy and permissions boundary of 17.13 **without any `kms:*`
action**, plus read-only access to the Billing Free Tier page and the CloudWatch
metrics of the test cluster, and whether `iam:CreateServiceLinkedRole` for `dsql.amazonaws.com`
is needed;
(c) the load bounds, start rule, gate and stop rule of this section;
(d) RV-01M, the manual IAM deny (optional, separately approved);
(e) cleanup: remove inline policies `connect` and `phase0-deny`, delete the
three roles, delete the cluster; proof: no cluster with the tag, no role under
`/dsql-phase0/`; console cost check after 24 hours shows 0.00;
(f) each phase start, one at a time, in the order P1, P2, P3, P4, P5, P7.

**Sequencing.** The DSQL work does not start before the FAST-SYNC-MASTER
integration is finished (user instruction 2026-12-12).

### 17.17 Zero-cost tooling in the code (DSQL-LITE-01D, 2026-12-12)

The load bounds of 17.16 are now implemented in the phase 0 code; nothing has been run
against AWS.

- `phase0/probe_plan.py`: phases P1C, P1, P2, P3, P4, P5, P7 (P1C = calibration half of
  P1; P6 is gone), groups T0–T5, per-probe statement and connection caps.
- `phase0/cost_gate.py`, `phase0/phase_gate.py`: Q/U0/B/S/A rules and the ledger.
- `phase0/dsql_probe_lib.py`: load guard; `run_probes.py`: `--phase` and ledger approval;
  `kms`, `limits` and `all` are refused.
- Reduced probes: RV-02/RV-08 cohorts, RV-07 (gated), RV-10 one path at a time, OC-08,
  DG-05.
- Finding that changes a precondition: the Billing Free Tier page is not documented to
  show DSQL. The U0 source must be confirmed by the operator, else U0 is `unknown` and
  nothing starts.
- Approval package: `phase0/P1-APPROVAL.md`; open criteria and integration order:
  `phase0/HANDOVER.md`.
