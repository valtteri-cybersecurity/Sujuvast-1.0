# DSQL-LITE-01B – adapter foundation, inventory and handovers (agent B)

Date: 2026-12-12. Branch `dsql/backend`, base `501d2e0` (the common
`development` commit after PR #90). Source plan:
`DSQL-ARCH-02-minimal-migration-plan.md` (sections 5, 6, 8, 12, 13, 17.16).
This file updates that plan for the integrated code base; it does not replace
it. Nothing here was run against AWS.

## 1. Result in short

- The engine difference stays in the database layer. There is **no new adapter
  module**: the existing interfaces are enough.
  `Backend → get_postgres_connection() → DatabaseSettings.engine → psycopg`.
- Implemented now (offline, PostgreSQL path unchanged, DSQL off by default):
  the engine setting and the DSQL settings rules (plan L1, L2) and the DSQL
  connection rules.
- Not implemented, on purpose: the DSQL token provider (L3, needs a dependency
  decision), the timeout helpers on DSQL (L4, blocked on agent A and probe
  TO-01), everything that needs a real DSQL result.
- A DSQL connection cannot be opened today: no credential provider is wired,
  so the call fails closed with `CredentialError`.

## 2. Adapter interface (what the rest of the code may rely on)

| Item | Contract |
| --- | --- |
| Engine setting | `CARELOG_DB_ENGINE` = `postgres` (default) or `dsql`. Exact match. Any other value refuses to start in every runtime mode. Read only in `database/database_settings.py`. |
| Engine value | `DatabaseSettings.engine`. Services, repositories and the API never read it. Only the database layer (connection, later the timeout helpers, validators, migration driver) may. |
| DSQL settings, every runtime mode | host `<cluster id>.dsql.<region>.on.aws`, region in `DSQL_APPROVED_REGIONS` (`eu-north-1`); port `5432`; database `postgres`; auth mode `iam-token` only; `sslmode=verify-full`; a root certificate file that passes the existing file checks (`system` refused); user `admin` and the migration user refused. |
| Production gate | `DSQL_PRODUCTION_ENABLED = False` (code constant) refuses `dsql` in production and staging. The empty `PRODUCTION_APPROVED_ROOT_FINGERPRINTS` is a second gate. Both are changed only after the release gate. |
| Connection | `get_postgres_connection()` is still the only way to connect. An engine value outside the two known ones is refused there too. With `dsql`: token mode and `verify-full` are checked again, no PG* environment variable may exist (also in development), no `database`/`user`/`password` override in any mode, one fresh token per connection through `get_checked_credential`, `gssencmode=disable`, TLS 1.2 minimum, driver errors replaced by the fixed text. No fallback to a password or to weaker TLS. |
| Transactions | Unchanged: psycopg non-autocommit, one transaction per unit of work, `run_protected_transaction` for retried writes. |
| Errors | Unchanged: retry only SQLSTATE 40001 and 40P01 (already read by SQLSTATE in `authorization.py`, `session_service.py`, `postgres_rate_limit_store.py`); a commit failure that is not one of these is unknown and never retried. DSQL reports its conflicts as 40001, so no new error module is needed. |

Rejected as unnecessary for now: a connection-provider class, a capability
table, a separate PostgreSQL adapter class, an SQL dialect layer. Each would be
an unused interface today.

## 3. Security contract from agent A (v1, received 2026-12-12)

Agent A accepted section 2 as drafted and set these requirements. Status is
for agent B's side.

| # | Requirement | Status |
| --- | --- | --- |
| C1 | B exposes only `DatabaseSettings.engine`; A adds the server-side engine proof to the start-up validators. No engine checks elsewhere. | done (B part) |
| C2 | verify-full, pinned root, TLS 1.2 minimum, `gssencmode=disable`, no weaker fallback; connection attributes stay readable for `token_transport`. | done |
| C3 | One token per connection attempt, never cached; at most 15 minutes; token only in the password parameter; never in errors, repr or logs. | done for the connection; provider open |
| C4 | Runtime may call only the non-admin signer (`DbConnect`); the admin signer must not be importable from `api`, `services`, `security`, `config` (static test). | open, with L3 |
| C5 | Non-autocommit, one transaction per unit of work, no connection or snapshot reuse across retries; retry only a certain rollback from BEGIN on a new connection; unknown commit never retried. | kept (existing code) |
| C6 | Connect timeout stays budget-derived on both engines. The timeout helpers stay as they are; on DSQL they must **fail closed, never become silent no-ops**, until A approves a compensation (C-09, C-12, C-13) after TO-01. | kept; L4 blocked |
| C7 | Server-side binding only; no `ClientCursor`, no client-side interpolation. | kept |
| C8 | No driver text, SQL or parameters in logs or API errors; the adapter adds no statement logging. | kept |
| C9 | One database role per capability, mapped 1:1 to one IAM role; no `SET ROLE` in runtime code. | kept; mapping is D/A work |
| C10 | A owns the engine-specific validator queries (L6) and the token-transport profile (L5). | not touched by B |

Answers from A: all overrides refused on DSQL (the baseline/admin path is a
separate module of agent D, never imported by runtime packages); the token
provider must use the botocore signer, not hand-written SigV4, hash-pinned,
after the user's approval of the dependency; the 19 business commit sites move
onto `run_protected_transaction` as a separate step (section 4, item N1).

### 3.1 Contract v1.1 (corrections from agent A's review, 2026-12-12)

| # | Correction | Status on B's side |
| --- | --- | --- |
| 1 | C2: verify-full, a root file, TLS 1.2 minimum and `gssencmode=disable` apply to engine `dsql` **or auth mode `iam-token`**, in every runtime mode. | **done**: the connection function refuses a token connection without `verify-full` and a root file, and keys the strict TLS arguments on "uses a token". |
| 2 | C3: DSQL-specific maximum token lifetime of 15 minutes; the general limit stays 60 minutes. The token goes only into the `password` argument. | **done**: `DSQL_MAX_CREDENTIAL_LIFETIME`, passed as `max_lifetime`; a limit can only shorten the general one. |
| 3 | C5/C6 cover three runners: `run_protected_transaction`, `session_service._run_transaction`, `postgres_rate_limit_store`. A missing SQLSTATE or a class 08 error at COMMIT is unknown. The rate-limit store's COMMIT is a recorded exception to the budget gate. | recorded; code unchanged |
| 4 | C6 guard: an explicit check of the verified engine at the entry of each of the three runners; on `dsql` without an approved compensation, raise the existing fixed "unavailable" error. Never rely on the server refusing `set_config`. No protected write path runs on DSQL, N1 included, before A approves a compensation after TO-01/TO-02. | B part **done**: `postgres_connection.get_database_engine()` returns the checked engine. The three runners are in files A owns; A adds the call sites. |
| 5 | New settings must be in `PRODUCTION_ALLOWED_NAMES`; no new name may contain ADMIN, MIGRAT, OWNER or MAINTENANCE. | done (`CARELOG_DB_ENGINE`) |
| 6 | C4 static test covers the transitive import closure of the runtime entry points. | with the token provider (B) |
| 7 | Token transport stays refused on DSQL until A delivers the DSQL profile (L5); the adapter must not relax it. | kept; not touched |

## 4. Updated minimal inventory (against `501d2e0`)

All 39 existing files named in plan section 12 exist in the integrated code.
Changes to the plan's assumptions:

- `security/account_fences.py` is now committed (the plan marked it
  provisional).
- `v025` is taken by `v025_customer_profile_type.py`. The parity migration gets
  a later number, agreed with A and D; none is reserved here.
- **N1 (new).** Seven business services (`clients`, `visits`, `trips`,
  `expenses`, `services`, `visit_notes`, `visit_trips`) commit directly at 19
  sites and do not use `run_protected_transaction`. On DSQL a conflict there is
  a `psycopg.OperationalError`, and `api/errors.py` answers "outcome unknown"
  for an unsafe method. That is fail closed but wrong for a definite rollback,
  and every concurrent write of one member conflicts on the fence row.
- **N2 (new).** `DatabaseSettings` had no engine; the DSQL rules of L1 and L2
  are now code (this task).

Classification. KEEP = works as it is; ADAPT = small engine-specific change;
REPLACE = the mechanism needs a new implementation; BLOCKED = waits for a
security decision or AWS evidence.

**Group 1 – engine-independent work (can be done now)**

| Item | Files | Class | State |
| --- | --- | --- | --- |
| Engine setting, DSQL settings rules (F1, L1, L2) | `database_settings.py` | ADAPT | **done** |
| DSQL connection rules (F3 part) | `postgres_connection.py` | ADAPT | **done** |
| Retry classification, commit-unknown handling | `authorization.py`, `session_service.py`, `postgres_rate_limit_store.py` | KEEP | — |
| Credential contract | `workload_credentials.py` | KEEP | — |

**Group 2 – safe to implement and test on PostgreSQL**

| Item | Files | Class | Owner | Note |
| --- | --- | --- | --- | --- |
| N1 business writes onto `run_protected_transaction` | 7 services, 19 commit sites | ADAPT | B, A reviews | Each attempt reruns `authorize_write` and the whole unit on a new connection; no outside side effect in the unit; tests inject 40001 at a statement and at commit. |
| F8 `SET TRANSACTION` → psycopg `isolation_level`/`read_only` | `services/reporting_source.py` | ADAPT | B | One statement; needs the reporting tests (PostgreSQL). |
| F15–F24 explicit `updated_at` in UPDATE statements | 10 business repositories | ADAPT | B | Trigger `set_updated_at()` stays on PostgreSQL; both agree. Dropped triggers are a later migration. |
| F34 same for accounts | `deactivate_account.py`, `reactivate_account.py` | ADAPT | A | Security repositories. |
| F36 bounded cleanup batch | `delete_expired_auth_records.py` | ADAPT | A | 3,000-row limit incl. cascades. |
| F32 `SKIP LOCKED` → random-slot conditional update | `acquire_capacity_slot.py` | REPLACE | A (rate limiting) | Works on both engines; C-17. |

**Group 3 – DSQL-specific, preparable offline**

| Item | Files | Class | Owner | Waits for |
| --- | --- | --- | --- | --- |
| L3 DSQL token provider | one small module behind `DatabaseCredentialProvider` | REPLACE | B | user approval of botocore (hash-pinned); C3, C4 |
| Provider wiring | `postgres_connection.py` (one place, by engine) | ADAPT | B | L3 |
| L5 token-transport profile | `token_transport.py`, `select_token_logging_settings.py` | ADAPT | A | TT-01 |
| L6 validator variants | `postgres_permissions.py`, `postgres_migrate.py` | ADAPT | A | CT-01, CT-02 |
| L7 baseline runner, journal | new, agent D | REPLACE | D | approved schema |

**Group 4 – needs a real DSQL result (BLOCKED)**

| Item | Files | Probe | Why blocked |
| --- | --- | --- | --- |
| L4 timeout helpers on DSQL (F4–F7b) | 3 helpers, rate-limit store, `auth_statement.py` | TO-01, TO-02 | C6: no silent no-op; A decides the compensation for C-09, C-12, C-13. |
| `-c timezone=UTC` connection option (F3) | `postgres_connection.py` | P1 connect | Kept as it is; if DSQL refuses it the connection fails closed and the option is revisited. |
| Digest arbiters and hot lookups (F11–F13, F33) | 9 repositories | DG-01…DG-06 | Generated hex column + UNIQUE must be proven first. |
| Note history definer, `bigint` signatures (F14, F35) | 4 repositories | DF-01…DF-09 | Definer owner model (F-R04). |
| Email key (F25, C-08) | `account_validation.py` | DG-04/05 | A's decision on the ASCII rule. |
| Marker-first membership changes (F37) | `services/users.py` | OC-* | A's pair matrix. |
| FOR UPDATE shapes in 12 repositories | business + auth repositories | OC-08…OC-12 | Kept; DSQL treats them as writes. Verified by the probes, then N1 covers the conflicts. |

Not needed (unchanged from the plan): an ORM, a dialect layer, a second
backend, advisory-lock replacement (dead code), a new error-classification
module.

## 5. Parity migration scope (not written, not registered)

Smallest content, per plan section 8.3, to be written only after probes DG and
DF and after F-R04:

1. `<col>_hex` generated columns with plain UNIQUE for the 9 indexed digest
   columns; the `bytea` UNIQUE stays on PostgreSQL.
2. `users.email_key` generated column + UNIQUE + ASCII CHECK (A's decision).
3. Definer functions recreated with `bigint` signatures.
4. `edit_visit_note` definer + its owner role + `visit_notes` UPDATE revoke +
   drop of `trg_visit_notes_history`, all in one migration.
5. Business UPDATE column grants without `created_by_user_id`.
6. Later, separate migration: drop the `set_updated_at` and
   `prevent_created_by_change` triggers after group 2 has passed its tests.

Validator effects (A): trigger validators, unique-index proofs and grants.
Number: after v025, agreed with A and D. The DSQL baseline (D) is generated
from the PostgreSQL head after this migration.

## 6. Handover to agent A (Security)

- Contract v1 recorded in section 3. B implemented C1–C3 (connection part),
  kept C5–C8.
- Decisions needed from A: (1) the compensation for C-09, C-12, C-13 on DSQL
  and the shape of the explicit fail-closed guard for the timeout helpers;
  (2) the ASCII email rule; (3) the pair matrix for OC-03…OC-05; (4) review of
  step N1 before it is merged.
- A owns and B did not touch: `token_transport.py`, validators, definer
  functions, auth repositories, account fences, F32, F34, F36.

## 7. Handover to agent C (QA)

- New tests: `tests/test_dsql_engine_settings.py` (pure unit, no database, no
  network). Owner: B, for B's own modules.
- Existing tests that guard the changed files and must stay green:
  `tests/test_production_config.py`, `tests/test_postgres_tls.py`,
  `tests/test_postgres_connection.py`.
- Contract tests C should own:
  1. Static test: no module outside `carelog/database/` reads
     `CARELOG_DB_ENGINE` or `DatabaseSettings.engine`.
  2. Static test for C4 when L3 exists: the admin signer is not importable from
     `carelog/api`, `services`, `security`, `config`.
  3. For N1: every business write, with 40001 injected at a statement and at
     COMMIT, reruns `authorize_write` on a new connection, stays inside the
     operation budget, and an unknown commit is still "outcome unknown".
- DSQL regression risks to cover: concurrent writes of one member (fence row
  conflicts), `updated_at` without triggers, 3,000-row transaction limit in
  cleanup, connection lifetime of 60 minutes, token refusal after expiry.
- Acceptance for transactions: atomic unit, no retry of an unknown commit, no
  outside side effect repeated by a retry, authorization rechecked per attempt.

## 8. Handover to agent D (Cloud)

- Smallest SQL compatibility probe list for B's work: P1 connect with
  `options=-c timezone=UTC`, `keepalives*` and `tcp_user_timeout`; TO-01
  (`set_config` of `lock_timeout` and `statement_timeout`: refused, accepted
  with effect, or accepted without effect); DG-01…DG-06; MG-01, MG-02;
  OC-08…OC-12 (FOR UPDATE shapes); `SET TRANSACTION` versus psycopg
  attributes; explicit `updated_at`; PR-05 (foreign keys incl. composite and
  `ON DELETE CASCADE`).
- AWS interfaces the provider needs: the DSQL `DbConnect` signer of botocore
  (`generate_db_connect_auth_token`), with the Lambda execution role's
  temporary credentials; region `eu-north-1`; token lifetime at most 15
  minutes. No admin signer in the runtime package.
- Baseline requirements so far: BIGINT identities, one DDL per transaction,
  `CREATE INDEX ASYNC` with proof of validity, no triggers, no NOLOGIN role,
  grants last; the admin/baseline connection is D's own module and must not
  use `get_postgres_connection()` (overrides are refused on DSQL by design).
- Unverified assumptions: cluster id is lower-case letters and digits (the
  settings accept 1–63 such characters); the endpoint form
  `<id>.dsql.eu-north-1.on.aws`; `-c timezone=UTC` is accepted; DSQL reports
  every OCC conflict as SQLSTATE 40001.
- Needed from the test environment: the exact endpoint host form, the
  SHA-256 of the Amazon Root CA 1 file as deployed (for the fingerprint
  allowlist, to be approved by A), the TO-01 result.

## 9. Tests and independent review

**Tests (2026-12-12, separate runner agent, isolated virtual environment,
Python 3.12.3, pytest 9.2.0, psycopg 3.3.9; no database, no network):**

| File | Result |
| --- | --- |
| `tests/test_dsql_engine_settings.py` (new) | 172 passed (after contract v1.1) |
| `tests/test_production_config.py` | 236 passed |
| `tests/test_postgres_tls.py` | 11 passed |
| `tests/test_postgres_connection.py` | 4 passed |

Not run: the PostgreSQL-backed suites and the full regression. No test
database is reachable from this worktree's sandbox. The change touches only
settings building and connection arguments, which the four files above cover;
the full suite must run in CI or by agent C before integration.

**Independent review (read-only, Sonnet High): GO WITH CORRECTIONS, no
blocker.** Confirmed: PostgreSQL behaviour unchanged; no way found to reach
DSQL with a password, as `admin`, with an override, without `verify-full` or in
production while the gate is closed; no secret or setting value in any new
error. Corrections, all applied and covered by tests:

1. The connection function now refuses an engine value outside the two known
   ones, and checks the token mode and `verify-full` again for a settings
   object that did not come from the loader.
2. PG* environment variables are refused with the `dsql` engine also in
   development and test.
3. A duplicated error text was replaced by the existing constant.
4. The override test asserts the exact error; tests were added for an unknown
   engine in a settings object and for the production connection path.
5. This document: the count of direct commit sites is 19, not 18.

Known limit kept: for a hand-built settings object the connection function
does not check the host or read the root file again; both are checked by the
settings loader, which is the only producer of settings in the application.

## 10. DSQL-LITE-02B (2026-12-12)

### 10.1 Token provider (L3) – commit `b479cf8`

- `carelog/database/dsql_credentials.py`: `DsqlCredentialProvider` signs the
  non-admin token (`DbConnect`) with botocore's
  `generate_db_connect_auth_token(Hostname, Region, ExpiresIn=900)`. Signing
  is local (AWS documentation, "Generating an authentication token"). Only
  the three variables of temporary credentials are used, passed explicitly
  (no credential search); a key id that does not start with `ASIA` is
  refused; the client is rebuilt when a SHA-256 digest of the three values
  changes; the `botocore` and `botocore.auth` loggers are kept at WARNING.
- Runtime gate: `postgres_connection.DSQL_RUNTIME_PROVIDER_ENABLED = False`.
  While False, a DSQL connection without a given provider fails with
  `CredentialError`. It is flipped only together with, or after, agent A's
  engine guard in the three transaction runners (C6).
- Dependencies (`requirements-hashes.txt`, `--require-hashes --no-deps`):
  botocore 1.44.23, jmespath 1.1.0, python-dateutil 2.9.0.post0, six 1.17.0,
  urllib3 2.8.0. No boto3.
- C4 static test `tests/test_dsql_runtime_imports.py`: ast-only import
  closure of `carelog.api.main`; refuses administrator database modules and
  the admin signer; refuses `importlib`/`__import__` in the package; a
  subprocess proves the API start loads no botocore. A Lambda handler must be
  added to `RUNTIME_ENTRY_POINTS` when it is created.
- Agent A review: GO, no findings to change.

### 10.2 N1 – business writes on `run_protected_transaction`

All 19 direct commit sites of the seven services now run as one unit of work:
`run_protected_transaction(get_postgres_connection, work)`. Checked per
function (static check over the converted code):

| Property | How it holds |
| --- | --- |
| Transaction boundary | one unit per function, unchanged content; the runner commits once |
| Authorization | `authorize_write` is the first call of every unit and runs again in every attempt |
| Atomicity | unchanged: all writes of the unit in one transaction |
| Values of a failed attempt | none kept: three places that wrote outer variables now use locals per attempt (`visit_price` in both add-visit functions, `visit_completed_date` in `complete_visit`, a copy `attempt_changes` in `update_visit`) |
| Bounded retry | runner limits: 3 attempts, operation budget, backoff with jitter |
| Certain rollback vs unknown commit | 40001/40P01 at a statement or COMMIT → retry; other COMMIT failure → `CommitUnknownError` (outcome unknown), never retried |
| Outside side effects | none in the seven services (checked: no notification, outbox, HTTP or file call) |
| Operation budget | the runner's budget gate before every attempt and before COMMIT |

Behaviour changes, intended:
- A driver error before COMMIT is now reported as a certain rollback (503)
  instead of "outcome unknown"; nothing was committed.
- An early "not found" return (`expenses.py` update, `visit_trips.py` save,
  `visits.py` update, complete and change worker) now commits its unit, so
  the actor's membership fence counter (`fence_version`) rises; before, that
  transaction ended without COMMIT. A `False` from a record function already
  committed before. This matches the existing users of the runner
  (organizations, users, invitations); no test counts these fence versions.
- Sixteen unit tests with a fake connection were adapted: the fake cursor
  accepts the runner's statement-timeout statement, and the assertion "the
  cursor was closed" was dropped, because the runner closes the connection
  (which closes its cursors) and not the cursor. Where a test had no rollback
  assertion, one was added (5 tests); in the other 11 the existing rollback
  and close assertions remain.
- `tests/test_auth_time_safety_tripwire.py`: the `datetime.now` of
  `complete_visit` is now classified under `complete_visit.work`.
- `tests/test_http_outcome_model_attacks.py` section 8 and the comment in
  `carelog/api/errors.py`: contract updated to `run_protected_transaction`
  (security A approved option B). Every M1 case keeps a test with the new
  outcome: a statement error is 503 "Service unavailable" with nothing
  written; 40001/40P01 at a statement or COMMIT are retried (two connections,
  one effect); a conflict on every attempt is 503 with nothing written; any
  other COMMIT failure, also an InterfaceError, is "Outcome unknown" with no
  retry, logged as `CommitUnknownError`; an InterfaceError at a statement
  stays "Outcome unknown". All leak assertions are kept. These tests need
  PostgreSQL and have not run yet.

On DSQL: not active. No DSQL connection can open (gate above), and agent A's
engine guard will refuse every protected write on DSQL until A approves the
timeout compensation (TO-01/TO-02).

## 11. DSQL-LITE-03B closure (2026-12-12)

**Tests.** The user ran the targeted PostgreSQL suite of DSQL-LITE-02B on the
host: 629 passed, 0 failed, 525.22 s, four workers, no timeout changes, no
skips. Approved by the user. The full backend regression and the remaining
API tests run on the common integration base, not here.

**Integration-ready commits on `dsql/backend`** (base `501d2e0`, in order):

| Commit | Content |
| --- | --- |
| `a892801b2c9adbab6ed7fe46b38c97270261f01f` | engine setting `CARELOG_DB_ENGINE`, DSQL settings and connection rules |
| `ec8928651cff1e4ae261a87cb7044b41a5ee3724` | security contract v1.1; `get_database_engine()` |
| `b479cf8d14f6b321f99a957754b41c9f5179f3e5` | botocore token provider behind a closed gate; hash-pinned dependencies; C4 import test |
| `a65fb4920e6469a7a02722d724f0c16c04043968` | N1: 19 business writes on `run_protected_transaction`; outcome tests section 8 (security A option B) |

**Gates, all closed and pinned by tests:**
`database_settings.DSQL_PRODUCTION_ENABLED = False`
(`test_dsql_production_gate_is_shipped_closed`),
`postgres_connection.DSQL_RUNTIME_PROVIDER_ENABLED = False`
(`test_runtime_provider_gate_is_shipped_closed`),
`PRODUCTION_APPROVED_ROOT_FINGERPRINTS = frozenset()`. The runtime gate is
opened only together with, or after, agent A's engine guard in the three
transaction runners; the production gate only after the release gate.

**Parity migration, additional inputs:**
- *Alias adapter* (PROFILE line, `carelog/profiles`, Kutsumanimimalli): the
  DSQL baseline must carry `clients.profile_type` (v025) and every alias
  column the PROFILE line adds before the baseline is cut. An alias column
  that needs a UNIQUE or an index must not be `bytea` on DSQL (use the hex
  pattern of §5 of this handover); encrypted values without an index can stay
  `bytea`. The person adapter's columns stay as they are.
- *Business adapter*: no module, table or design document with this name was
  found in the code base at `501d2e0` or in `docs/`. Its schema effects are
  OPEN; the owner of the business adapter must list its tables, columns,
  unique keys and triggers before the parity migration is written.
- The parity migration is written only after the DG, DF, PR-05 and MG probe
  results of agent D and after F-R04 (agent A, v026); its number follows v026.

**Not started, by instruction:** no speculative DSQL implementation before
agent D's AWS results; no AWS operation; no merge.
