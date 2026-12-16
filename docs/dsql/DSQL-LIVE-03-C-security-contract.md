# DSQL-LIVE-03 – Security layer: DSQL compatibility status and contract (agent C)

Date 2026-12-13. Branch `feature/dsql-live-security`, base `development`
`9053102`. Roles in this round: **A** = AWS, IAM, TLS, network, cost
(`feature/dsql-live-integration`); **B** = database layer, migration driver,
adapter, integration (`feature/dsql-live-database`); **C** = security layer.
Earlier documents use A for the security agent: their "A" decisions are now C's.
Nothing here was run against AWS. No migration, grant or AWS resource was
changed. All gates stay closed.

Evidence marks: **[IMPL]** in the code, **[PG]** shown on PostgreSQL by tests
(CI or owner's host; not re-run in this sandbox), **[OFF]** offline tests in
this sandbox, **[DSQL]** must be shown on the Aurora DSQL development cluster.

## 1. Status of the security controls on DSQL

| Control | Implemented | PostgreSQL | DSQL | Real DSQL blocker? |
| --- | --- | --- | --- | --- |
| C6 engine guard: protected writes, session transactions, rate-limit store refuse `dsql` before a connection | yes | [OFF] `test_engine_guard.py` | n/a (refusal) | no: it is the fail-closed gate |
| C6 login read (`password_authentication._read_step`) | **this work** (aa901fb) | [OFF] | n/a | no |
| C-09/C-12/C-13 timeout compensation (`set_config` of `statement_timeout`/`lock_timeout`) | no: refused on DSQL | [PG] | TO-01, TO-02 | **yes**: until a compensation is approved every authentication write, session and rate-limit call is 503 on DSQL |
| F32 / C-17 capacity slot without `SKIP LOCKED` | **this work** (3f9b7a9) | race tests need a run | T-CON-04 | no longer in code; DSQL behaviour to verify |
| F34 `users.updated_at` by column privilege | yes (3e58c38) | [PG] | T-PRIV-01 (column privileges) | yes if column privileges are absent (no table-wide UPDATE fallback) |
| F36 bounded cleanup | batch size required (d943f5f) | [PG] | T-LIM-01 (do cascades count to 3,000?) | **yes** for MFA purge and session cleanup (fan-out); DSQL path refused by C6 today |
| Activation verifier, SECURITY DEFINER, v025 matrix | yes (af97ed9) | [PG] | DF-01…DF-09, CT-01/02 | **yes**: validators read `pg_proc` etc., unavailable on DSQL |
| NOINHERIT verifier login | yes (80bb1c7) | [PG] | PR-* (is NOINHERIT accepted and readable?) | unknown; every runtime membership is refused anyway (second layer) |
| Column privileges (verifier, `created_by_user_id`, F34) | yes | [PG] | T-PRIV-01 | yes if absent |
| Organization isolation (authorization, fences, AAD binding) | yes | [PG] | OC-03…OC-05, OC-08…OC-12 | no new mechanism; relies on "two writers that must not both commit write one common row" |
| User and organization fences under OCC | yes | [PG] | OC-* | verification only |
| Optimistic concurrency, retry, commit unknown (C5) | yes | [PG] | OC-01/02 (40001 incl. OC000/OC001) | no |
| Session revocation (application sessions) | yes | [PG] | snapshot read, OC-* | no |
| C-15 lock-down of an open compromised DB connection | runbook only | [PG] NOLOGIN + terminate | RV-01…RV-10, RV-12 | **BLOCKER** (production) |
| Token transport (C-10, raw tokens to definer functions) | PG settings only | [PG] | TT-01 | yes: refused on DSQL (settings differ); needs the DSQL profile (L5) |
| Digest lookups and UNIQUE (`bytea` not indexable) | PG only | [PG] | DG-01…DG-06 | yes: parity migration of B (hex columns) |
| Email key (C-08) | PG expression index | [PG] | DG-04/05 | yes: B's parity migration |
| Note history, `created_by` immutability (triggers) | PG triggers | [PG] | T-AUD-01 | yes: definer `edit_visit_note` and column grants (B parity migration, C body review) |
| Last-admin advisory lock | dead code (`lock_user_administration.py`, no caller) | — | — | no |
| Runtime roles vs IAM identities (C9, C4) | C4 static import test | [OFF] | T-ROLE-03 | mapping is A's work |
| Key management, AAD v2, KMS context | yes, v2 write gate closed | [OFF] | real KMS (costs money, approval) | no: DB-independent |

## 2. Changes in this work

1. **3f9b7a9 F32.** `acquire_capacity_slot` reads the free slots (at most
   `max_slots`) and tries them in an order from `secrets`, each with one
   conditional `UPDATE … WHERE pool, slot_number, slot_number <= max_slots,
   (lease_id IS NULL OR expires_at <= now) RETURNING`. No `FOR UPDATE`,
   `SKIP LOCKED` or `NOWAIT`. At most `max_slots + 1` statements. PostgreSQL:
   a concurrent taker waits within the store's lock timeout (2 s) and then
   matches no row; DSQL: the second committer gets 40001 (certain rollback,
   `StoreConflictError`). Behaviour change on PostgreSQL: a reservation during
   an open release waits at most its lock timeout and is refused as
   unavailable (was: capacity full). Both refuse and write nothing.
   `test_reservation_during_an_open_release…` asserts the new refusal; all
   other race tests are unchanged.
2. **aa901fb C6.** The login read opened its own connection and armed
   `statement_timeout` outside the three guarded runners. It now refuses a
   non-PostgreSQL or unreadable engine before any connection. All four
   runners are covered by `tests/test_engine_guard.py`.

Direct reads of the business services (`get_postgres_connection()` +
`authorize_read`) arm no timeout and are not gated; they are snapshot reads and
safe on DSQL once the schema exists. `local_runtime`, the operator CLI and
lifecycle maintenance connect with a password user override, which
`get_postgres_connection` refuses on DSQL (fail closed).

## 3. DSQL Security Contract v2 (C → B)

Supersedes contract v1.1 where they differ. Each item has an acceptance test
that B adds or keeps green.

### 3.1 Connection

| # | Requirement | Acceptance |
| --- | --- | --- |
| S1 | `get_postgres_connection()` stays the only runtime way to connect. `open_database_connection(settings, …)` (61181e7) may be called only by `postgres_connection` and `devtools/dsql_live_smoke.py`. | static test: no other module under `carelog/` or `devtools/` calls it |
| S2 | C2 unchanged: `verify-full`, pinned root file, TLS ≥ 1.2, `gssencmode=disable`, no fallback; `open_database_connection` re-checks host form and root file for a hand-built settings object, or S1 holds. | existing TLS tests + a hand-built settings test |
| S3 | C3 unchanged: one token per connection, ≤ 15 min, password keyword only, never logged. A long-running process renews **credentials** (role session) but never caches a **token**; the renewing source must be the runtime role and nothing else (STS identity check as in the smoke tool). | provider tests; no token in repr/log |
| S4 | Connection lifetime ≤ the DSQL limit (60 min); no pool reuses a connection across organizations or capabilities. Lambda: one connection per unit of work, as today. | design review |
| S5 | `-c timezone=UTC`: if DSQL refuses it the connection fails closed; never drop it silently. | P1 connect result |

### 3.2 Transactions, retry and commit

| # | Requirement | Acceptance |
| --- | --- | --- |
| S6 | One unit of work per transaction, non-autocommit, `authorize_write`/`authorize_read` first in every attempt (N1 kept). | existing N1 tests |
| S7 | Retry only a certain rollback (40001 incl. OC000/OC001, 40P01; XX000 only before COMMIT) from BEGIN on a new connection; bounded attempts within the operation budget. | 40001 injected at a statement and at COMMIT |
| S8 | Any other COMMIT failure (also class 08, missing SQLSTATE) is "outcome unknown": never retried, no secret returned, no side effect. | existing outcome tests |
| S9 | 54000 (3,000 rows / 10 MiB / 300 s) is deterministic: fail, never retry. | unit test of the classifier |
| S10 | Invariant rule under OCC: two transactions that must not both commit write at least one common row (guard, organization, account or membership fence). Any new writer of evidence rows names its common row in review. | OC-03…OC-05, OC-08…OC-12 |
| S11 | No `SKIP LOCKED`, `NOWAIT`, advisory lock or `SET TRANSACTION` in runtime SQL (F8 via psycopg attributes). | static scan test (C will add it with B's F8) |

### 3.3 Timeouts (C-09, C-12, C-13) – decision tree, after TO-01/TO-02

The C6 guard stays until one of these is approved by C and the owner:

| TO-01 result for `set_config(…, true)` | Compensation | Gate |
| --- | --- | --- |
| accepted **with** effect (a 57014 is raised) | helpers unchanged on both engines | C opens C6 for `dsql` in development only |
| refused (error) | on `dsql` the helpers send nothing and raise nothing; the runner keeps the budget checks before every statement and COMMIT, and closes the connection at the deadline (client-side bound); DSQL 300 s transaction limit as the server bound; `lock_timeout` not needed (no waits) | needs T-LIM-02 (disconnect aborts the transaction) |
| accepted **without** effect | treated as "refused": the helper must not send it, so no false assurance | same as above |

Never: a helper that silently turns into a no-op without this decision; a
guard that relies on the server refusing `set_config`.

### 3.4 IAM and database roles

| # | Requirement |
| --- | --- |
| S12 | One database role per capability, mapped 1:1 to one IAM role used by one workload; no `SET ROLE`, no membership of any runtime role; `admin` only for bootstrap and break-glass. |
| S13 | Definer and table owner roles have **no** IAM mapping (cannot connect); proven from `sys.iam_pg_role_mappings` (DF-03). |
| S14 | No runtime role is a member of `pg_dsql_audit_admin`; `dsql_audit.log_parameter` off and not changeable by runtime (TT-01). |
| S15 | Runtime roles stay **unmapped** until the DSQL validator has passed on that cluster (no PUBLIC EXECUTE window, ARCH-01 5.3 item 3). |
| S16 | The development smoke roles (`carelog_app`, `carelog_migrator` on `live_smoke`) must be removed, or `live_smoke` dropped, before the business baseline is applied to the same cluster; otherwise the exact privilege check fails (fail closed, but noisy). Preferred: name them `carelog_smoke_*`. |

### 3.5 Migrations and baseline

| # | Requirement |
| --- | --- |
| S17 | PostgreSQL migrations never run on DSQL. The DSQL baseline is generated from the PostgreSQL head after the parity migration, one DDL per transaction, grants last. |
| S18 | v026 (profile type) and v027 (alias storage) stay unregistered; AAD v2 write gate and alias activation stay closed. Any registration, grant or body change of a definer function needs C's review and the owner's approval. |
| S19 | Parity migration: hex digest columns with plain UNIQUE; `users.email_key`; `bigint` definer signatures; `edit_visit_note` definer with the business UPDATE revoked in the same migration; column grants without `created_by_user_id`; no table-wide UPDATE on `users` as a fallback for column privileges. |
| S20 | Every new sequence privilege is an explicit matrix entry (USAGE only, one sequence, one login); never UPDATE or ALL SEQUENCES. |

### 3.6 Fail-closed gates (must stay closed until the named evidence)

| Gate | Opens only after |
| --- | --- |
| `DSQL_PRODUCTION_ENABLED = False` | release gate; C-15 decision |
| `DSQL_RUNTIME_PROVIDER_ENABLED = False` | C6 compensation (3.3) approved |
| C6 engine guard (4 runners) | TO-01/TO-02 + 3.3 decision |
| Token transport on DSQL | TT-01 + C's DSQL profile (L5) |
| Startup validators on DSQL | CT-01/02, DF-* + C's DSQL validator (L6) |
| `envelope.ORGANIZATION_SEALING_ENABLED = False` | DR v2 and the conditions of the AAD v2 decision |
| `PRODUCTION_APPROVED_ROOT_FINGERPRINTS = frozenset()` | release gate |

### 3.7 Testable invariants (B keeps them green; C reviews)

1. No protected write, session transaction, rate-limit call or login read
   opens a connection on `dsql` while C6 is closed.
2. No runtime role holds a privilege outside its matrix; exact checks refuse
   additions.
3. Two concurrent capacity reservations never hold one slot (F32), on both
   engines.
4. A retried unit reruns authorization; an unknown commit is never retried.
5. A consumed single-use token can never be consumed again (UNIQUE marker),
   with 23505 or 40001 both meaning "refused, nothing written".
6. No token, SQL text, parameter or driver message in logs or API errors.
7. No transaction of cleanup changes more than 3,000 rows including
   cascades (F36), once T-LIM-01 is known.

## 4. Requirements for A (IAM and AWS)

1. Runtime and migrator IAM roles: permissions boundary allowing only
   `dsql:DbConnect` on the one cluster ARN, explicit deny of
   `dsql:DbConnectAdmin` (as in `docs/dsql/live/iam/boundary.json`). Keep it.
2. `DbConnectAdmin` only for the owner's bootstrap/break-glass identity; never
   for a workload. No access keys; role sessions ≤ 1 h.
3. One IAM role per database capability before any business capability is
   mapped (C9); `AWS IAM GRANT` mappings only after the validator passes (S15).
4. Revocation runbook for C-15 (in this order): IAM explicit deny on the role,
   `AWS IAM REVOKE`, `REVOKE` of all privileges and memberships, `REVOKE USAGE`
   on the schema, application kill switch (once implemented). Record the time of
   each step for the RV probes.
5. No customer managed KMS key, CloudTrail data events, paid log delivery or
   second cluster without the owner's approval (zero-cost rule 17.16 / A's
   15 USD limit).
6. Network: fix outbound TCP 5432 only; never open inbound ports or disable a
   firewall.
7. KMS (DSQL-COST-01): see section 7.

## 5. Phase 0 probes on the persistent development cluster

The phase 0 tools (`docs/dsql/phase0`) were written for a cluster that exists
only for the tests. On the persistent cluster `sujuvast-dev`:

| Item | Finding | Required |
| --- | --- | --- |
| P7 teardown | `probe_teardown` removes probe objects only, but the ledger and the plan end with "the operator deletes the cluster" | **never delete `sujuvast-dev`** (deletion protection on); P7 = probe objects and probe IAM mappings only |
| Cluster-wide DDL | some probes change `ALTER DEFAULT PRIVILEGES` (`allow_cluster_wide_ddl`) | run with it off, or only before any non-probe schema exists; record and undo |
| Cost gate | T = whole cluster use assumes a probe-only cluster | no smoke runs or other use during a probe phase, else T is overstated (safe direction) |
| IAM roles | probes expect `/dsql-phase0/` roles (runtime-a, runtime-b, owner-probe) | A creates them under the same boundary, or the probe config maps them to `/sujuvast-dev/` roles; never to `carelog_app` |
| Data | synthetic only | unchanged |

Minimum coordinated cloud set for the security decisions (not the full suite;
each phase approved separately): TT-01, TO-01, TO-02, PR-01…05, CT-01/02,
DF-01…09, DG-01/02/04/05/06, OC-01/02/08…12, T-CON-04 (F32),
T-LIM-01 (cascade count, reduced size), RV-01…06, RV-08…10, RV-12.
Precondition today: outbound 5432 from the owner's network (A section 5).

## 6. Preliminary review of A's commits (61181e7, eb592bf)

| Sev. | Finding | Fix |
| --- | --- | --- |
| MEDIUM | `open_database_connection(settings)` is a new public entry that accepts a hand-built settings object; the host and root file are not re-checked for such an object | S1 static test, or re-check in the function |
| LOW | smoke DB roles reuse the capability name `carelog_app` with privileges on `live_smoke` | S16 |
| LOW | long-running backend: env credentials are not renewed | S3 renewing source, runtime role only |
| INFO | gates (approval flag, development mode, approved cluster id, runtime identity, not under pytest), tests refuse `*.on.aws` hosts, no token on a command line | good |

A followed up: S16 is met by f5b44af (rollback drops `live_smoke`, both smoke
roles and their mappings, then proves zero rows in `pg_roles`,
`sys.iam_pg_role_mappings` and `pg_namespace`, else STOP before IAM roles are
deleted). Reviewed: GO; the view's column names are verified on the first run
(a wrong name stops, never passes).

### 6.1 Review of B's commits (`feature/dsql-live-database`, base 9053102)

| Commit | Verdict | Conditions |
| --- | --- | --- |
| c70bf5a F15–F24 explicit `updated_at` | GO | on DSQL the application login can write any `updated_at` (table-wide UPDATE, no trigger): it must never feed a security, audit, sync or conflict decision; none does today |
| f408d7e F8 snapshot via psycopg attributes | GO | the S11 static test is added on the integration base (needs f408d7e and the removal or exclusion of the dead `lock_user_administration.py`) |
| f203628 L7 baseline runner | GO with conditions | B1 (MEDIUM): `make_table_reconciler` compares columns only, so reconcile is not security evidence; C's DSQL validator checks constraints, indexes, owners and ACLs exactly. B2: GRANT/REVOKE/default-privilege steps need ACL reconcilers; the first step revokes default EXECUTE from PUBLIC, grants come last. B3: no runtime IAM mapping before the run succeeded (S15). B4: no runtime privilege on `dsql_baseline_journal` |

| 01ba2cc B1–B4 | GO | exact ACL reconcilers (table, sequence, schema, default ACL, `has_function_privilege`); the role that stands for PUBLIC must have no membership |
| 619bd4c admin connection | GO with LOW conditions | L1: also check the account id of the caller ARN against an approved account; L2: clear the connection arguments in `finally` (a failed connect keeps the token in a local dict); L3: pin the Amazon Root CA 1 SHA-256 for the admin connection (as `dsql_dev.sh` does). Note: credentials come only from the three variables, so in CloudShell they are exported for the run (`aws configure export-credentials --format env`), never typed. Integration: 619bd4c and 61181e7 both change `get_postgres_connection`; S1/S2 still apply |

daf1061 closes L1–L3 and the probe-role condition: GO (account id must equal
`CARELOG_DSQL_ADMIN_APPROVED_ACCOUNT`; arguments cleared in `finally`; root
file must be exactly Amazon Root CA 1, DER SHA-256 `8ecde688…98196e`; the
PUBLIC probe role is refused when it has any membership).

Merged connection layer (B, `feature/dsql-live-database`: f76d03a = A's
61181e7, e877a61, 153784b): **GO**. `get_postgres_connection` → loader →
`open_database_connection` → `build_connection_arguments`; on `dsql` the
token mode, verify-full with a root file, no override and the endpoint host
are checked again before any token; every token connection re-reads and
checks the root file (the production fingerprint stays with the loader); the
password path of PostgreSQL is unchanged; `_connect_with_fixed_error` is
unchanged; `DSQL_RUNTIME_PROVIDER_ENABLED = False`; the admin connection keeps
its own gates and shares only the argument builder; an AST test allows the
opener only in `postgres_connection.py` and `devtools/dsql_live_smoke.py`
(S1/S2 closed). LOW (before the runtime provider gate opens): the PG*
environment check of the loader is not repeated for a hand-built settings
object; add `contains_libpq_variables(os.environ)` for token connections in
`open_database_connection` (closed by B's 675228c: refused before any token,
with a fixed text, PostgreSQL password path unchanged). Clearing Python references shortens their
lifetime only; it is no memory wipe (as B states).

B's 1c0e252 (indirect KMS call scan of units of work) and 8259e11 (gate:
no client field encryption while the unpaged list exists): GO, test-only.
LOW: replace the name-based exclusion of `protect`/`reveal` by an explicit
allow list of known false-positive call sites; let the gate find client
field AAD identifiers in the whole package, not only in a fixed file list.

B's b8ec627 closes both LOW items (exact allow list of two
`DatabaseSecret.reveal` call sites; the gate scans the whole package for the
client person-field AAD ids). B's cda9456 (`devtools/requirements-dsql-live.txt`,
test-only, cp312 x86_64, one hash per line): GO; the botocore set matches
`requirements-hashes.txt`; the psycopg, psycopg-binary, typing-extensions and
python-dotenv hashes rest on B's `--require-hashes` install (C's own download
check was blocked in this session).

OPT-11 ADR (B technical part, C security part, sent as messages, no file):
**DEFERRED**, if reopened option C (names group + contact group), canonical
length-prefixed encoding with a fixed field order and a group id in the AAD.
Before field encryption in 1.0 in any case: OPT-02 (no `SELECT *`),
pagination and no server-side sort on encrypted columns
(`select_clients.py`), OPT-03, cost regression tests.

### 6.2 Admin connection module (`carelog/database/dsql_admin_connection.py`), rules for B

1. Operator entry point only; never in the runtime import closure (C4 test).
2. `generate_db_connect_admin_auth_token`, `ExpiresIn` ≤ 300 s, one token per
   connection; never stored, logged, passed as an argument or in `PGPASSWORD`;
   no PG* variable set.
3. `sts get-caller-identity`: refuse the runtime and migrator roles and root;
   only the owner-approved operator profile; print the ARN only.
4. The runtime's TLS argument builder (verify-full, pinned root, TLS ≥ 1.2,
   `gssencmode=disable`), no copy and no fallback.
5. Gates as in the smoke tool (approval flag, development mode, same approved
   cluster id, not under pytest); production and staging refused until the
   release gate and a separate approval.
6. Used only for the baseline, role and grant bootstrap and the C-15 lock-down;
   no business DML; autocommit off, one connection, closed in `finally`.
7. Definer functions owned by an unmapped role; admin drops its own membership
   after the ownership transfer; the validator proves it.
8. Tests: C4 import, identity refusals, production refusal, gate refusals, TLS
   arguments equal to the runtime's, no token in repr or errors.

## 7. DSQL-COST-01: security review of key cost optimizations

KEK count (one KMS key per purpose, purposes never merged for cost):

| Purpose | KEK | When |
| --- | --- | --- |
| `business-field` | 1 | 1.0 |
| `authenticator-seed` | 1 | 1.0 |
| `recovery-code-digest` (HMAC key, wrapped) | 1 | 1.0 |
| `alias-lookup-digest` | 1 | only when alias encryption is activated (owner approval) |

Minimum safe in production: **3**, later 4. Development and staging use their
own registries; never production keys.

| Optimization | Verdict | Conditions / reason |
| --- | --- | --- |
| Decrypt only the fields a view needs; pagination; numeric reports (OPT-02/04/05) | allowed | less plaintext in memory |
| Open one envelope once per request (OPT-03) | allowed with conditions | lifetime = the request; keyed by the full AAD identity (organization, purpose, field, record, revision, version); never across organizations or requests; same fail-closed result as KMS |
| Batch decrypt within a request | allowed with conditions | KMS has no batch Decrypt: it means fewer calls through OPT-02/03/05; parallelism bounded (Denial of Wallet, OPT-10) |
| Grouped envelope for fields always read together (OPT-11) | allowed with conditions | one DEK still seals one message; new AAD field ids; ADR and owner approval |
| DEK cache across requests (OPT-08) | **forbidden** in 1.0 | keys of many organizations in one process, revocation delay, no reliable wipe in Python |
| Per-organization branch key, hierarchical keyring (OPT-07) | allowed with conditions, 2.0 | ADR first; organization-specific; business purposes only (never authenticator-seed or recovery-code-digest); TTL ≤ 5 min, ≤ 1,000 uses per entry, ≤ 64 entries per process; invalidated on key state change, rotation and process restart; KMS unavailable = refuse |
| One DEK for many values or records | **forbidden** | one DEK, one message (`aead.py`) |
| One DEK or KEK shared by organizations | **forbidden** | removes the organization binding |
| Merging purposes into fewer KEKs | **forbidden** | purpose separation |
| Local DEK generation + KMS Encrypt instead of GenerateDataKey | allowed, no saving | CSPRNG (`secrets`); still one KMS call |
| Application epoch rotation instead of KMS automatic rotation (OPT-12) | allowed with conditions | rotation requirement unchanged; rewrap verified by an independent Decrypt |
| Alias in plaintext to save calls | not a cost decision | privacy decision only |
| Recalculating the blind index on read | not done (1.0 decision) | offline consistency check instead |

Cache model approved for 1.0: **no cross-request cache** (TTL 0); reuse only
inside one request under the OPT-03 conditions.

### 7.1 Approval of A's cost model (2026-12-13)

A's model (KMS 1 USD per key and month, 20,000 free requests per month,
3 USD per million; B's call counts per user and month: now 22, naive 16,190,
OPT-02…05 4,166, plus OPT-11 2,106) was checked by sampling and is approved.
The counts are B's estimates, not measurements.

| A's item | Verdict |
| --- | --- |
| 1. OPT-02/04/05 as design rules, OPT-03 when field encryption is wired | allowed; OPT-03 with the conditions above, and no opened key shared across threads or tasks after the request |
| 2. OPT-11 before the first encrypted business value | allowed with conditions: ADR and owner decision first; only fields always read together **and** with the same access level; one DEK per group as one message; new AAD field ids, revision binding kept |
| 3. Application epoch rotation instead of KMS automatic rotation | **superseded by 7.2 item 2** (owner has not approved a rotation policy; the mechanisms are not substitutes). Security conditions if chosen: interval in the ADR; rewrap checked by an independent Decrypt; old KEK disabled, not deleted, for at least the longest backup retention; tested immediate rotation on compromise |
| 4. DSQL encryption at rest with the AWS owned key | allowed; consequence: no customer-managed key brake (O6/RV-11), so C-15 stays a production BLOCKER until RV evidence or the owner's risk acceptance |
| 5. No KMS VPC endpoint, no CloudTrail data events, staging keys only with staging | **superseded by 7.2 item 4** (owner has not approved removing PrivateLink or reducing audit). Conditions for the parts that stay: no `aws:SourceVpce` dependence, IAM role and encryption context (organization, purpose) limit use; a management-event trail (first copy free) records KMS and `DbConnectAdmin`; staging never uses production keys |
| 6. OPT-08 and shared DEKs | forbidden (also merged purposes and one DEK for many values) |
| Added | OPT-10: per-user and per-organization rate limits on decrypt-heavy paths (Excel export, reports) and a zero-amount budget alert |

### 7.2 DSQL-COST-01 round 2 (owner's new brief, 2026-12-13)

Assessment only. No Security Layer change and no change of the key rotation
policy is made or proposed for implementation here.

**1. Alias in 1.0: purposes and KEKs.** With the nickname encrypted (AAD v2,
`CLIENT_NICKNAME` under `business-field`) and unique per organization, the
lookup needs the organization-bound HMAC key `alias-lookup-digest`. It is an
HMAC key, not an encryption key, so it gets its own KEK like
`recovery-code-digest`. **Minimum safe in 1.0: 4 KEKs** (business-field,
authenticator-seed, recovery-code-digest, alias-lookup-digest) per KMS-backed
environment. Development uses the local development keyring (no KMS cost).
Alias in 1.0 does not open the AAD v2 write gate: DR for v2, the required
version per field, v027 with its grants and real KMS policy checks remain
preconditions, each with its own approval.

**2. Rotation and recovery: separate mechanisms, none replaces another.**

| Mechanism | What changes | Protects against | Does not protect against | KMS keys | KMS calls per stored value | Code |
| --- | --- | --- | --- | --- | --- | --- |
| KMS automatic rotation | backing material of the same key ARN; KMS keeps old material | long-term use of one key material; compliance | anyone who can still call Decrypt with the key (old wrapped DEKs stay decryptable); exposed DEKs | same keys; price per key rises with the first two rotations (A to confirm) | 0 | nothing (`key_lifecycle.py`) |
| Application KEK rotation (rewrap) | new KMS key (new epoch); old key decrypt-only, then disabled after rewrap | a KEK whose access may have been misused; lets an old key be switched off completely | an exposed DEK (same DEK is kept) | +1 key per purpose during the overlap; old key kept disabled at least as long as the longest backup | ~2 (ReEncrypt or Decrypt+Encrypt by maintenance, 1 independent verifier Decrypt) | `key_rotation.py` |
| DEK rotation | already per value: every seal uses a new single-use DEK | — | — | 0 | 0 beyond normal writes | `aead.py` rule |
| Reseal | new DEK, same content, same revision | an exposed DEK or plaintext key of specific values | copies already disclosed, history, exports, backups | 0 | ~3 (Decrypt, GenerateDataKey, verifier Decrypt); isolated plaintext workload | `envelope_reseal.py` |
| Rekey | rewrap to a new KEK **and** reseal | a KEK whose Decrypt was misused (any DEK may have been unwrapped) | already disclosed copies | +1 key per affected purpose | ~3 | rewrap + reseal |
| Long-lived HMAC keys (`recovery-code-digest`, `alias-lookup-digest`) | new HMAC key | offline guessing of digests after exposure | — | 0 (data key under its KEK) | recovery: no recompute possible, all recovery sets are reissued by users; alias: every nickname opened and its digest recomputed (~2 per value) | alias: "replacing a bound blind index" not supported yet |

Recovery after a compromise (in this order): contain (IAM explicit deny,
quarantine state, revoke credentials); bound the exposure from the CloudTrail
KMS events (management events, so the trail must exist beforehand); then
rekey every purpose whose Decrypt may have been used (rewrap alone is not
enough), reseal values with exposed DEKs, reissue recovery codes or recompute
alias digests for an exposed HMAC key; breach assessment. Backups and exports
made before the response stay exposed and are handled by retention.

A computes costs from the key and call columns. Choosing the policy is the
owner's decision; C's minimum: automatic rotation alone is never a compromise
response, and the rekey path must be tested before production.

**3. Grouped envelope (OPT-11), security half of the B+C ADR.** Security
cost: a read of one field opens the whole group (more plaintext in memory,
against OPT-02), and fields with different access levels can never share a
group. Not a rebuild if done inside the current envelope format (new AAD
field ids, one DEK per group), but it changes the data model of every
encrypted record. A later migration is possible with the existing reseal
protocol (~3 calls per value), so 1.0 is not the last chance.
**C's recommendation: not in 1.0**; ADR status "deferred", revisit when the
measured monthly KMS request cost passes a threshold set by the owner.

**4. Network and audit.**

| Option | Security | Verdict |
| --- | --- | --- |
| A: Lambda in a VPC, interface endpoints for KMS, SES and DSQL; key policies with `aws:SourceVpce`; cluster reachable only through its endpoint | stolen runtime credentials cannot call KMS Decrypt or open a DB connection from outside; narrows C-18 and the new-connection part of C-15 | **preferred**; the current approved design |
| B: no VPC, public KMS and DSQL endpoints over TLS, IAM only | stolen credentials usable from anywhere until they expire; no network condition can be added later without moving to A | **WEAKER** (C-18); only with the owner's explicit risk acceptance; acceptable for development with synthetic data |

Both: one CloudTrail trail with management events (first copy free), KMS
events not excluded, log file validation on; DSQL `DbConnect` and
`DbConnectAdmin` visibility to be verified in CloudTrail [DSQL]; no IAM or
resource policy loosened. A VPC needs no NAT if every AWS API used has an
endpoint (KMS, SES, DSQL; Lambda logs go through the Lambda service; the
DSQL token is signed locally, no STS call).

**5. DSQL at rest with the AWS owned key.** Compatible with the threat model:
it protects media and AWS-internal storage; the sensitive fields are
protected by the application envelope (KMS KEKs, AAD v2) against database
reads, backups and a compromised database role. Conditions: every field
classified sensitive is encrypted by the application; C-15 does not rely on
a key brake (BLOCKER stays); unencrypted columns (ids, organization ids,
times, digests, metadata) are protected by IAM and database privileges only;
retired KEKs are kept for the backup retention. A customer-managed cluster key
would add a cluster-wide kill switch and audit, not organization isolation.

**6. Cloud tests from AWS CloudShell: security conditions.**

1. CloudShell runs with the owner's `AccountFullAccessRole`: use it only to
   assume the runtime and migrator roles; admin tokens only for bootstrap,
   `--expires-in 300`.
2. Get the code at a reviewed commit (`git clone` + `git checkout <hash>`, or
   an upload whose SHA-256 is checked); never upload local credentials,
   `.env` files or secret files.
3. `$HOME` persists between sessions: no token or password in files,
   `~/.pgpass` or shell history (`HISTFILE=/dev/null` for the session);
   delete `~/.aws/cli/cache` (cached assumed-role credentials) at the end.
4. TLS unchanged: `verify-full`, Amazon Root CA 1 downloaded in CloudShell and
   its SHA-256 compared with the pin before use.
5. Trust of the runtime and migrator roles names the exact role ARN of the
   owner's role (not the account root) with `aws:PrincipalAccount`; boundary
   unchanged.
6. First step: `SELECT 1` and `\conninfo` as admin, checking TLS 1.2+ and the
   endpoint host; no DDL in that step.
7. Python tools in a venv installed with `--require-hashes`; synthetic data
   only; the full test suite never runs against DSQL.
8. The management-event trail exists before the first run.

**7.** C does the independent final review of the joint report when A sends it.

### 7.3 Independent final review of A's operator path and cost model (f674b63)

`docs/dsql/live/dsql_dev.sh` SHA-256 `5d1c78ea…724cd2` matches the commit.

| Item | Verdict |
| --- | --- |
| CloudShell path | **GO with conditions** R1–R3 |
| R1 (MEDIUM) | `require_trail` counts trails only; it must require a trail with `IsLogging` true, multi-Region, management events read and write, KMS events not excluded |
| R2 (LOW) | refuse to run with xtrace on (`case $- in *x*) fail …`), not only a comment |
| R3 (LOW) | CI plan (needs owner approval): OIDC trust with `StringEquals` on the exact `sub` and `aud`, never `StringLike` wildcards |
| Token and credential handling | GO: admin token 300 s; runtime and migrator credentials from a 900 s `assume-role` only in the child's environment; no profile, so no `~/.aws/cli/cache`; `umask 077`, `set -euo pipefail`; PG* refused; TLS-01 and TLS-HOST before any token |
| IAM | GO: boundary allows only `DbConnect` on the cluster, denies everything else and `DbConnectAdmin`; trust is the owner's role ARN with `aws:PrincipalAccount`; attached managed policies refused |
| Trail creation | GO: private bucket, TLS-only policy, SSE-S3, 365 days, multi-Region management events, log file validation |
| (c) connect-check before a trail | allowed: read-only (`SELECT 1`, `\conninfo`), admin token 300 s, no DDL or data; the 90-day event history records it; record the time; nothing else before the trail (enforced by R1) |
| Cost model (b) | no error found in the checked figures (4 KEKs, +8 USD for automatic rotation, 3 endpoints × AZ). Required in the joint report: option B labelled WEAKER and needing the owner's risk acceptance (not a recommendation); option A needs one more endpoint per AZ if the runtime reads SSM Parameter Store or Secrets Manager; staging adds its own 4 KEKs when it exists; DPU per request unmeasured |
| Production | NO-GO (unchanged) |

4969976 (`dsql_dev.sh` SHA-256 `a328a37c…87d31c1a`) closes R1–R3: a trail must
be multi-Region, logging, with all management events and no KMS exclusion
(basic or unnarrowed advanced selector); xtrace stops the script; the CI plan
uses `StringEquals`. Accepted; every error path fails closed.

### 7.4 Trail interim and the DSQL-LIVE-04 cloud test list

**Interim audit (owner forbids new billed resources).** For the synthetic
development phase only, the CloudTrail event history (90 days, free) may
replace the trail of R1, with these conditions: synthetic `live_smoke` data
only; no business baseline, no business capability mapping, no phase 0 RV
probes; the first run proves that `DbConnectAdmin` and the IAM changes appear
in the event history (else stop); the operator records UTC start and end of
every run and saves a `lookup-events` summary of the run (free API, no secret
in it); the script states "event history only" in its output and needs an
explicit flag for it. A trail per R1 is mandatory before any non-synthetic
data, business baseline, staging or production. Event history has no log file
validation and no retention beyond 90 days: accepted for synthetic data only.

**Cloud tests for DSQL-LIVE-04** (synthetic `live_smoke` only; admin only in A's
bootstrap and access phases; one DDL per transaction; expected result =
record, unless a PASS condition is given).

| Id | Role | SQL (summary) | PASS / record | Stmts |
| --- | --- | --- | --- | --- |
| CT-01 | runtime | `pg_class` row and `relacl::text[]` of `live_smoke.smoke_items`; `has_table_privilege` for SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES; `pg_roles` attributes of `current_user`; `count(*)` of `pg_auth_members`; `count(*)` of `pg_proc`; `information_schema.routines`; `pg_get_functiondef` availability | catalog sources the L6 validator can use (record each: readable / refused / absent) | 9 |
| CT-02 | admin (A access phase) + runtime | columns of `sys.iam_pg_role_mappings` (information_schema); runtime `SELECT count(*)` of it | record columns; runtime readable or refused | 2 |
| NI-01 | admin (A bootstrap phase) | `CREATE ROLE c_probe_ni WITH LOGIN NOINHERIT`; read `rolinherit`; `DROP ROLE` | accepted and `rolinherit = f`, else record (F-R04 second layer) | 3 |
| CP-01 | migrator + runtime | migrator: table `live_smoke.c_colpriv(id, a, b)`, one row, `GRANT SELECT, UPDATE (a)` to runtime; runtime: `UPDATE … SET a` ok, `UPDATE … SET b` 42501, `has_column_privilege(…, 'b', 'UPDATE') = f`; migrator: drop | PASS only if the column limit holds (F34, C-16, T-PRIV-01) | 8 |
| TT-01 | runtime | `current_setting(…, true)` of `dsql_audit.log_parameter`, `dsql_audit.log_parameter_max_size`, `log_parameter_max_length`, `transaction_isolation`, `default_transaction_isolation`, `statement_timeout`, `lock_timeout`; `SET dsql_audit.log_parameter = on`; `pg_has_role(current_user, 'pg_dsql_audit_admin', 'MEMBER')`; `count(*)` of `pg_db_role_setting` | PASS: the SET is refused and no audit-admin membership; the rest recorded | 5 |
| TO-01 | runtime | `BEGIN; SELECT set_config('statement_timeout', '100ms', true); SELECT pg_sleep(1); ROLLBACK`; the same `set_config` for `lock_timeout` | record: refused / 57014 (effective) / sleeps (ignored) — decides contract 3.3 | 6 |
| SQL-F | runtime | `BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY` + SELECT (B's F8 path); `SET TRANSACTION …`; `SELECT … FOR UPDATE SKIP LOCKED`; connection with `options=-c timezone=UTC` | F8 path PASS; others recorded (S11, S5) | 5 |
| T-CON-04 | migrator + runtime ×2 | migrator: `live_smoke.c_slots` with 2 free slots, grant SELECT, UPDATE to runtime; two runtime connections run the F32 read + conditional UPDATE on the same slot, commit both | PASS: exactly one commit, the other 40001 (record OC code) and no double lease | 10 |
| T-LIM-01 | migrator | parent and child with `ON DELETE CASCADE` (record if FKs are refused); 1 parent and 2,999 children by `generate_series`; `DELETE` the parent | record: 54000 (cascade rows count) or success (they do not) — decides F36 | 6 |
| PRIV-X | runtime | `TRUNCATE live_smoke.smoke_items`; `SELECT set_config('role', 'carelog_migrator', false)`; `SET SESSION AUTHORIZATION carelog_migrator` | PASS: all refused | 3 |

A's c42bab4 (`dsql_dev.sh` SHA-256 `a5f98526…cb18a16a`, `dev-suite` and
OCC-01/02): GO. The token stays in the `PGPASSWORD` of the psql child only, the
temporary file holds psql output only, and the results file holds identifiers,
not secrets. `dev-suite` stops at `bootstrap-iam` until a trail exists or the
event-history flag (E4 above) is implemented and given explicitly.

A's d9ec9ac (`dsql_dev.sh` SHA-256 `662653da…6c91d8d49c`): GO for the owner's
run. E4 flag reset in argument parsing (no environment switch), `after-run`
stops when `DbConnectAdmin` or IAM events are missing (E2) and is run about
15 minutes after the run (E3); admin parts (CT-02a, NI-01) only in
`bootstrap-db`; the probes run without admin and drop their tables in a trap
and in `rollback`. T-CON-04 approximates F32 (lock-free read, conditional
UPDATE) and is accepted.

About 57 statements and about 3,000 rows in T-LIM-01 (the only larger one; run
it last and read `dpu` after it). Everything is dropped by the probe itself,
and `rollback` proves nothing is left. RV-* (C-15) stay with phase 0 approval.

## 7.5 DSQL-LIVE-03R work (2026-12-13)

### 7.5.1 PostgreSQL regression run (owner, on the host)

Test server of this worktree: `dsql-live-c`, port 5438 (6c606bb; B uses
`live-b`, 5437). One command pair, run from `CareLog-DSQL-LIVE-C` with the
project's virtual environment, outside the agent sandbox:

```
python -m devtools.carelog_test server start dsql-live-c
python -m devtools.carelog_test run -- -q -rfE tests/test_rate_limit_store.py tests/test_engine_guard.py tests/test_capacity_slot_occ.py tests/test_mfa_flow.py tests/test_account_lifecycle_repositories.py tests/test_lifecycle_privileges.py tests/test_postgres_permissions.py tests/test_auth_fresh_clock_attacks.py tests/test_auth_time_safety_tripwire.py tests/test_cleanup_row_budget.py tests/test_validator_catalog_sources.py
```

It covers F32 (races, capacity, the bounded lock wait of order 2, the
larger-pool race), C6 (four runners), F36 (bounded drains, caps, negative
privilege probes) and the validator changes. Offline in the sandbox:
7,689 passed, 0 failed; 5,381 errors are database connections only.

### 7.5.2 C-15: what each step does to a hijacked connection

| Step | New connections | Existing connection | Open transaction | Evidence |
| --- | --- | --- | --- | --- |
| IAM credential expiry (role session ≤ 1 h, token ≤ 15 min) | stop at expiry | **no effect**: a token is checked only at connect | no effect | AWS docs; TOKEN-02 smoke |
| IAM explicit deny / remove `dsql:DbConnect` (O1) | refused (IAM propagation, seconds) | no effect | no effect | RV-01, RV-01M |
| `AWS IAM REVOKE` mapping (O2) | refused | no effect | no effect | RV-01 |
| SQL `REVOKE` of every table, column, function privilege and membership + `REVOKE USAGE` on the schema (O3+O4) | refused by privilege | H1: next statement/transaction refused; H2: up to 60 min | may keep its snapshot privileges until it ends (≤ 300 s); its COMMIT must fail if it wrote after the revoke | RV-02…RV-06, RV-08, RV-09, RV-10 |
| Kill switch row (O5, `platform_guard` lock-down flag) | application and definer paths refuse | application and definer paths refuse; **direct SQL unaffected** | in-flight definer call aborts at commit (40001) | RV-12; needs a migration (F31), not implemented |
| DSQL maximum connection duration | — | ends after at most 60 min | ends | AWS docs |

Unusable for the attacker = O1+O2 stop reconnects, O3+O4 remove what the
open connection can reach. Confidentiality is already narrowed: the sensitive
fields are application-encrypted and KMS Decrypt needs IAM, which O1 denies
for new KMS calls; a hijacked database connection reads ciphertext plus the
unencrypted columns and can still write.

**Simplest safe solution (decision rule).** One runbook, in this order, with a
timestamp per step: O1, O2, O3 (every table, column and function privilege
and every membership of the role), O4, then O5 once it exists. Then:

- RV shows H1 in ≥ 10 samples (fresh and aged connections, idle and busy),
  RV-06 shows that a COMMIT of writes made before the revoke fails, RV-10
  finds no bypass: the residual window is the attacker's open transaction,
  at most 300 s. C-15 becomes **GO for production only with the owner's
  written acceptance of that ≤ 300 s window** (or AWS confirmation).
- RV shows H2 (any success after the revoke): O3 is insufficient; C-15 stays
  **BLOCKER**. The remaining option is the architecture change of ARCH-02
  17.2 (every table privilege of the runtime roles behind definer functions,
  so O5 covers all paths). No customer-managed key brake exists (AWS owned
  key, 7.2 item 5).
- Never a solution: shorter token or credential lifetimes, closing the
  application's own connections, blocking HTTP.

RV probes run from CloudShell with A, under their own phase 0 approval
(P5: RV-01…06, RV-08…10, RV-12; RV-01M manual; RV-07 reduced only; no RV-11).

**Running the RV probes on `sujuvast-dev` (A's assessment, C's position).**
P1C calibration must run before P5: RV-02 keeps connections idle and only
P1C measures whether idle time is metered (cost gate, never skipped). Other
phase 0 items may be closed by equivalent evidence only item by item, with
the probe id recorded in the ledger and the owner's approval of that gate
change:

| Phase 0 item | Equivalent evidence | Accepted |
| --- | --- | --- |
| P1 TLS-01, connect | connect-check (TLS-01, TLS-HOST, SELECT 1) | yes |
| P1 TT-01 | live04 TT-01 | yes |
| P2 TO-01 | live04 TO-01 | yes |
| P2 PR-01…04 (privileges) | live04 CP-01, PRIV-X, CT-01, smoke PRIV-01…09 | yes |
| P2 PR-05 (foreign keys, cascade) | live04 T-LIM-01 | yes |
| P2 CT-01/02 | live04 CT-01, CT-02 | yes, as records |
| P4 OC-01/02 | smoke OCC-01/02, live04 T-CON-04 | yes |
| P3 DF-01…09 (definer) | none | **no**: RV-09 and RV-12 need it; run DF first or leave RV-09/RV-12 open |
| P3 DG, MG; P4 OC-03…12, TO-02 | none | not needed for RV; stay open |

Round 1 of P5: RV-01…06, RV-08, RV-10. The H1 verdict needs only the first
statement after the revoke commit, so idle ages and polling can stay within
15 minutes per round (CloudShell idle limit); the 60-minute tail is measured
only if H1 is refuted, where C-15 stays BLOCKER anyway. An interrupted round
leaves the probe roles revoked (a safe state); P7 is then run again.
Conditions: profileless CloudShell mode like `dsql_dev.sh` (credentials only
in the child's environment, no profile or CLI cache, verify-full, admin token
≤ 300 s); the three `/dsql-phase0/` roles with the same boundary and trust as
the dev roles, owner-approved, removed in P7; E1–E6 apply.

A's 769ac26 (FIX-01;
script `b385f53194388957…0cf0d367`, test `0fc94d13…a65cbab868`): GO. The EXIT
traps of `bootstrap-iam` and `create-trail` named a local variable that no
longer existed when the trap ran (`set -u` stopped it); the global
`WORK_DIR` with `remove_work_dir` fixes it without removing any check. Every
other trap uses globals set before it. Residual LOW: the OCC and race
directories have no trap (psql output only, no token; CloudShell `/tmp` is not
kept). The offline regression test reproduces the fault on d9ec9ac and passes
on 769ac26.

15-minute rounds in P5 do not weaken the H1 evidence for connections up to
15 minutes old. They do not sample older connections: before C-15 can become
GO for production, one more round with a connection at least 45 minutes old
(owner present against the CloudShell idle limit) is required.

A's c7b6145 (phase 0 profileless CloudShell mode): GO for P1C once B's test
run of `docs/dsql/phase0/tests` passes. An empty profile only with
`--cloudshell` and `AWS_EXECUTION_ENV=CloudShell`; role credentials only in
the child's environment; admin tokens 300 s, cached at most 240 s in memory;
`--confirm-account` and the `/dsql-phase0/` ARN gate unchanged.

A's bcae3c1 (`phase0-iam`, `phase0-iam-remove`; `dsql_dev.sh` SHA-256
`101021dc…b33bcd`): GO. The three `/dsql-phase0/` roles reuse the checked
boundary (STOP if it differs), the owner-role trust and the inline
`dsql-connect`; managed policies stop the run; each role is assume-checked.
Removal proves zero phase 0 mappings, probe roles and probe schemas from the
catalog before deleting the roles, then zero roles under the path. LOW: an
inline policy other than `dsql-connect` (for example RV-01M's `phase0-deny`)
makes `delete-role` fail and keeps the role (fail closed); remove known
names explicitly when RV-01M is used.

E1 amended (2026-12-13): with the event history only, the approved phase 0
steps P1C, P5 round 1 and P7 may run on probe roles and probe schemas with
synthetic data, provided `after-run` (E2, E3) covers each run window. The
RV evidence comes from the probe results, not from CloudTrail. Everything
else in E1 stays.

A's CloudShell bundle (cfe5746, 1128946): GO for P1C after M1. M1 (MEDIUM):
`phase0-run` must call `require_trail` (trail or `--event-history-only`, E1/E4).
L1 (LOW): options after `--` can override the ones `phase0-run` sets (argparse
keeps the last); allow only `--phase`, `--suite`, `--probe-ids`,
`--results-dir` and the ledger options. The owner compares the SHA-256 of the
uploaded bundle with the published value before extracting it (C could not
rebuild it in this session).

A's 43d2615 (FIX-02) and 96fc0c3 (M1, L1): GO; `dsql_dev.sh` SHA-256
`4b95aa1a…3329c6`, bundle `5bfdb34d…ca3ce99`. M1 and L1 are closed; the
access checks grant and revoke as the table owner, after a read-only state
proof, and the restore runs once and is proven (no silent `|| true`).

A's 311fbad adds the read-only STATE-SCHEMA check (CREATE on `live_smoke`:
migrator yes, runtime no) and a rollback recovery note: GO; script SHA-256
`4eda1a35…c1d282`, bundle `eae9d5bb…39b4b567` (replaces `5bfdb34d…`).

A's a3c45ad (FIX-03, `bool_list` for `t`/`true` and `f`/`false`, malformed
input invalid): GO after M2. M2 (MEDIUM, present since d9ec9ac, missed in
C's earlier review): the TT-01 `case` joins the refusal text (which holds a
colon) and the membership answer, so `*:*42704*` matches a refusal of the SET
itself and passes a runtime role that is an audit-admin member. The two
conditions must be evaluated separately, with a test for SET 42704 and
member true giving FAIL.

A's 18fd3c5 (wait_for_job return type, read-only) and 5149671 (M2 closed:
`tt01_verdict` judges the refused SET and the membership apart, `dg01_verdict`
judges each insert on its own field): GO; script SHA-256 `074f811e…96db20`,
bundle `f644f13c…22dac4`.

**DSQL-AUTO-01 (CI with OIDC), C's position before the review.** P1: an
exact `StringEquals` subject on `refs/heads/dsql-ci/run` and audience,
push-only trigger, `id-token: write` and `contents: read` only, no secrets,
one concurrency group, timeout ≤ 15 min, every action pinned to a full SHA:
acceptable for synthetic data. P2: artifacts only of result lines, masked,
after a fail-closed scan for token and credential markers, 7 days, upload
action pinned to a full SHA. P3: the IAM containment (runtime role, one
cluster, boundary) is enough for synthetic development data, with a DPU check
after each run; the residual is that any push to the branch runs. A real
approval proof would be a customized OIDC subject with `job_workflow_ref`
pinned to a reviewed reusable workflow that verifies the owner's commit
signature before it asks for credentials [VERIFY plan support].

A's 31d4e5a (DSQL-AUTO-01: `.github/workflows/dsql-live.yml`, `bootstrap-ci`):
GO. LOW-a: the OIDC request token is a curl argument (read the header from
stdin). LOW-b: the CLI credential cache on an ephemeral runner, accepted.
DPU limit: option (b), a daily `dpu-window` check by A with a recorded
threshold and CI switched off by `bootstrap-iam` on excess; no CloudWatch
permission for the runtime role (its only permission stays `DbConnect`).
942b205 closes LOW-a (the request token reaches curl on stdin through the
`printf` builtin); DPU threshold 2,000 DPU per CI run day, accepted.
The `infra_checks` exception is acceptable only as a file-specific rule that
enforces the workflow's shape, with negative tests; owner decision via A.

A's 26c01cf (DSQL-AUTO-01R: gate job, meter role, `infra_checks` exception):
GO. Residuals: R1 the workflow and `ci_gate.py` come from the pushed commit,
so the gate guards against accidents, not against a pusher who changes them
(hard limits: IAM, A's daily DPU check, switching CI off); R2 runtime and
meter roles share one OIDC subject, so job separation rests on the text check
of `infra_checks`; R3 the meter role reads every CloudWatch metric of the
account (read only). Missing TotalDPU data points after runs must stop the
gate, not count as zero.

A's 1b555af and 99cb296 (owner set-up package): GO with conditions: tokens
never printed or stored outside their file, revoked within 30 days; sandbox
read permissions changed only by the owner; no GitHub token for C unless
needed (then Actions read only); A's Variables write accepted. R4: B's
Contents write token can push to any unprotected branch; only `main` and
`development` are protected, so other branch limits rest on instructions.

A's 4766476 (token isolation, use and merge protection): GO with I1–I5.
C checked that it cannot read either agent token file (`test -r` false, no
content read). I1 each agent proves its own file readable and the other not,
and that the Read tool is denied on its own file; I2 all agents run as one
Unix user, so isolation rests on the sandbox and the deny rules only; I3 the
owner's `protect --apply` and `check` (VERIFY PASS for `main` and
`development`) before B's write token is used; I4 `GIT_TERMINAL_PROMPT=0` and
`credential.interactive=never` for pushes; I5 (LOW) path-filtered
frontend checks are not required yet. R5: an agent could print its own token
in Bash; this rests on E-T1.

A's 2cb4fdc (agents kept away from the owner's GitHub credentials): GO with
G1 and G2. G1 (MEDIUM): Edit and Write run outside the sandbox and could put
a credential helper, `core.sshCommand`, `core.hooksPath`, a `url.*.insteadOf`
rewrite or a shell start-up command into the owner's configuration, which
runs outside the sandbox later; the owner adds Edit/Write deny rules for
`~/.gitconfig`, `~/.config/git/**`, `~/.ssh/**`, `~/.aws/**`, the shell
start-up files and `~/.config/carelog/**`, proven by a refused edit. G2: the
owner, never the agent, edits each agent's `settings.local.json`. 1f5582f
records G1 and G2: GO. Proofs without risk: a Write to the new file
`~/.config/git/deny-probe.txt`, and for `~/.gitconfig` and `~/.bashrc` an Edit
whose old string cannot occur in the file (a permission refusal is PASS;
"old string not found" means the rule is missing and stops the work; the file
is unchanged either way).

Joint PostgreSQL run (owner's decision, replaces C's own 5438 run): A's
`pg_joint_run.sh` (e18741d) GO after J1 (every C commit an ancestor of HEAD:
3f9b7a9, aa901fb, 6c606bb, c97a202, 5126822, 1a0b589; the presence of the
test files alone proves nothing, they exist in the base), J2 (collect-only of
C's 11 files, each at least one test) and J3 (no skipped, deselected, xfailed
or error in the summary). A's settings merge helper: NO-GO until M3 (the new
file keeps at most mode 0600, created exclusively), M4 (an allowRead entry
that contains the agent-secrets directory, such as `~/.config` or the home
directory, stops the merge) and L5 (`~/.netrc` read/edit/write denied).
e09ffe5 closes J1–J3: GO. The revised helper closes M3 and L5; M4 still needs
N1 (`realpath` keeps a leading `//`, so normalise leading slashes first) and N2
(cut a glob entry at its first `*`, `?` or `[` and check the prefix). Helper
`67ef0499…` closes N1 and N2: GO for the owner's run, followed by I1 proofs
from both agents and I3 before B's token is used. A's I1 (2026-12-13): PASS
(own token readable, B's not; probe files, `gh/hosts.yml` and `.netrc`
unreadable; `.gitconfig` and `.bashrc` refused for Edit; Read/Write/Edit denied;
`gh auth` denied). `test -w` on hidden directories is not evidence; the
sandbox write allow-list is the control. A combined write attempt that
included the agent's own token was blocked by the auto-mode check before
anything was written; probes write only to dedicated harmless files.
**STOP (2026-12-13, later):** C's own session configuration then showed A's
token file in the sandbox read allow-list; `test -r` (no content read): A's
token readable, B's not. The isolation is broken for C (E-T3). I1 and the use
of B's token are withdrawn until the owner moves the entry to a file only A's
session reads, rotates A's token and all three agents repeat I1.
Root cause (A, B, C observations): the main worktree's
`CareLog/.claude/settings.local.json` is inherited by the sessions of the
repository's other worktrees; a worktree's own file is not. Agreed fix: remove
A's allowRead from the main tree, rotate A's token, A works without a token
for now, repeat I1. P1: the owner also moves every other A-only allowance out
of the main tree file; P2: A's session later runs from its own worktree (or a
session `--settings` file proven by I1), reviewed by C.

**Joint merge review (2026-12-14):** `dsql-ci/run` 163c817 (B d99ab14, C
baea26f = 9e4ceab, A b13fc2a = 0c1ab37, then 1c94f96, 17452b8, 163c817): GO
for `pg_joint_run.sh --expect 163c817e…` in B's worktree (live-b, 5437). All
J1 commits are ancestors; C's security files are byte-identical to 9e4ceab;
`ENVIRONMENTS` keeps live-b and dsql-live-c; the cloud host guard of
`database_safety.py` stays; the stale `reporting_source` exception is gone,
the `lock_user_administration` one stays until the owner removes the dead
file; smoke `--ci` (credentials only in a subshell that `exec`s the tool,
output only to the scanned `results/`, identity `gh-dsql-<run_id>`) accepted.
Operator account deactivation ignores the organization's last-admin rule by
design (platform override, reversible): INFO.

**C-15 runbook correction (from FIX-02).** The Aurora DSQL `admin` is not a
superuser: a `REVOKE` on a table that another role owns fails with 42501.
O3 and O4 must therefore run as the owner of the objects. In the phase 0
probes `admin` creates and owns the probe objects, so the RV results stand.
For the business baseline the lock-down needs one of: the baseline objects
owned by the role that runs the break-glass runbook, or `admin` able to take
the owner role for the runbook (`GRANT owner TO admin`, `SET ROLE`, the
revokes, `RESET ROLE`, `REVOKE owner FROM admin`), proven by a probe
(BG-01) before C-15 can become GO. Without one of them O3 cannot run at all.

### 7.5.3 Digest constraints (security requirements for B's parity migration)

| Requirement | Rule |
| --- | --- |
| Representation | lowercase hexadecimal `text`, written in the same statement as the `bytea` value (`encode(%s, 'hex')` in SQL, B's refinement); never a value from the client |
| Length and canonical form | `CHECK (char_length(x) = 64 AND encode(decode(x, 'hex'), 'hex') = x)`: exactly 32 bytes, lowercase only (no regular expression needed; invalid hex makes `decode` fail and the row is refused) |
| Both engines | keep the `bytea` column where it is used and add the hex column with `CHECK (x = encode(<bytea column>, 'hex'))`, so the two can never differ; UNIQUE on the hex column only (DSQL cannot index `bytea`) |
| Index | `CREATE UNIQUE INDEX ASYNC` on DSQL; the baseline runner proves `indisunique`, `indisvalid`, `indisready` before any grant |
| Lookup | `WHERE x = %s` with the hex the application computed; the lookup never decodes on the server |
| Organization isolation | alias nickname: `UNIQUE (organization_id, nickname_digest_hex)`; the HMAC key is organization-bound (`alias-lookup-digest`), so equal nicknames of two organizations give different digests anyway |
| Refusals | 23514 (CHECK), 22023 (invalid hex in `decode`, raised before the CHECK), 23505 (duplicate), 40001 (DSQL concurrent insert): all mean refused, nothing written; `ON CONFLICT DO NOTHING` on DSQL only after DG-03; whether DSQL accepts `encode`/`decode` in a CHECK is probe B-DG-01 |
| Gates | alias activation and the AAD v2 write gate stay closed; v026/v027 stay unregistered |

Columns: the nine `bytea` UNIQUE digests of ARCH-01 5.4 (sessions,
one-time tokens, MFA challenges, rate-limit buckets, invitations, activation
processes, step-up proofs, password resets, recovery codes) and the alias
nickname digest.

B's review of 6c606bb…bc69da1 (2026-12-13): no database or integration
blocker; only the test environment table conflicts textually (keep both rows).
The pg_proc canary of 1a0b589 belongs to the PostgreSQL validator; on DSQL it
fails closed (no pg_proc). The DSQL validator (L6) proves the definer
functions through `to_regprocedure`, `has_function_privilege` and, if CT-01
shows it, `pg_get_functiondef`. Where no catalog can list every SECURITY
DEFINER function, "no other definer function" is replaced by a privilege
posture that must be proven: default EXECUTE revoked from PUBLIC, no runtime
role with CREATE on any schema, no runtime role owning a function; without a
proof the validator fails. Column grants are reconciled through
`pg_attribute.attacl` (B adds the column ACL reconciler; probe B-CAT-01h).

### 7.5.4 Timeouts and token transport (prepared, waiting for TO-01/02, TT-01)

| Result | Change (by C, then review by B) |
| --- | --- |
| TO-01 effective (57014) | no code change; open C6 for `dsql` in development only, then TO-02 under load |
| TO-01 refused or ignored | contract 3.3: on `dsql` the helpers send nothing; the runners keep the budget gate and close the connection at the deadline; needs T-LIM-02 before C6 opens |
| TT-01: `dsql_audit.log_parameter` readable and refused for runtime, no audit-admin membership | DSQL profile of `token_transport.REQUIRED_SETTINGS`: `dsql_audit.log_parameter = off` per call, isolation `repeatable read` accepted only on `dsql`, role setting rows counted per call; activation stays 503 until DF-* pass |
| TT-01 unreadable | token transport stays refused on DSQL (fail closed); owner decision needed |

## 8. Findings

| Sev. | Id | Finding | State |
| --- | --- | --- | --- |
| CRITICAL | C-15 | an open compromised DB connection cannot be terminated; IAM revoke affects new connections; window ≤ 60 min (connection and propagation limit) | BLOCKER for production; RV probes + kill switch (F31, migration, approval) |
| HIGH | C-12/13 | no timeout compensation on DSQL; C6 refuses all authentication writes there | open; decision tree 3.3 after TO-01/02 |
| HIGH | L6 | startup validators read `pg_proc`, `pg_trigger`, `pg_sequences`; no DSQL validator | open; CT-01/02, DF-* |
| HIGH | F36 | MFA purge and session cleanup can exceed 3,000 rows through cascades; child-first deletion needs DELETE on child tables for maintenance logins (approval) | open; refused on DSQL by C6 today |
| HIGH | DG | `bytea` UNIQUE digests not indexable on DSQL | B parity migration |
| MEDIUM | C-10 | token transport has no DSQL profile | refused on DSQL; TT-01 |
| MEDIUM | F34/C-16 | column privileges on DSQL unverified | T-PRIV-01 |
| MEDIUM | S1 | `open_database_connection` public entry | B/A |
| MEDIUM | — | `visits.client_id`/`trips.client_id` table-wide UPDATE (AAD v2 note) | restricting needs approval |
| LOW | F32 | PostgreSQL: reservation waits ≤ lock timeout for a locked slot | accepted (bounded, fail closed) |
| LOW | S16 | smoke roles named like capabilities | A/B |
| LOW | — | `lock_user_administration.py` (advisory lock) is dead code | remove later |

## 9. Verdict

- **DSQL development use: CONDITIONAL GO** for the smoke tool and the approved
  phase 0 probes with synthetic data on `sujuvast-dev`. **NO-GO** for running the
  application's authentication, session, rate-limit or protected-write paths on
  DSQL: they fail closed (C6) until section 3.3 is decided.
- **DSQL production readiness: NO-GO** (C-15, C-12/13, L6, F36, DG, C-10).
