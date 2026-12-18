# DSQL-LITE-01D handover: probe order, open criteria, baseline model, integration

Written 2026-12-12 by agent D (`dsql/cloud`). Branch facts were read on that day.

## 1. Critical probes: minimal order

The five logical groups do not merge AWS phases. Each phase needs its own approval.

| Phase | Probes | Groups | Decides |
| --- | --- | --- | --- |
| P1C | CAL-01 | T0 | DPU prices; free metering works at all |
| P1 | SETUP, TLS-01, TT-01 | T0, T5 | TLS verification, server settings |
| P2 | PR-01..05, CT-01/02, TO-01, MG-01 | T2, T4, T5 | privileges, catalog validation, DDL rules |
| P3 | DF-01..09, MG-02, DG-01/02/04/05/06 | T2, T4 | activation boundary, digest and email key design (blocks B's migration) |
| P4 | OC-01/02/06..12, DG-03, TO-02 | T3 | OCC and races (blocks activating DSQL writes) |
| P5 | RV-01..06, RV-08..10, RV-12 (RV-07 reduced, RV-01M optional) | T1 | C-15 evidence; C-15 stays a BLOCKER |
| P7 | TEARDOWN | T0 | cleanup |

If the budget or the schedule allows only part of it: P1C, P1, then P3 (blocks the
baseline), P2, P4, P5. **The tool enforces P1C → P7 in order**, so this priority needs a
user decision and a code change; it is not the current behaviour.

## 2. Open controls (not run, never reported as passed)

| Removed or gated | Control left open |
| --- | --- |
| RV-11 (P6) | O6 key-disable containment: UNVERIFIED |
| TT-02, AU-01 | audit delivery and content, bind parameter transport: UNVERIFIED |
| LM-01 | AWS limits accepted from documentation, not measured |
| OC-03, OC-04, OC-05 | not implemented: waits for the pair matrix |
| RV-07 | only the reduced form, only after calibration and separate approval |

Controls without an active probe: 8, 15, 16, 23, 34–37, 39–41
(`probe_plan.CONTROLS_WITHOUT_ACTIVE_PROBE`). All 41 controls are traced by
`probe_plan.py` plus that table.

## 3. Criteria of agent A (received; **not implemented** unless said so)

- DF-03 (before P3): PASS also needs no IAM mapping for the owner
  (`sys.iam_pg_role_mappings`) and a refused owner `DbConnect` token; on PostgreSQL the
  owner stays NOLOGIN. An owner that cannot be proven from the catalog is a BLOCKER.
- DF-05 (before P3): runtime has no membership in the owner role and cannot get one.
- TT-01 (before P1): the 19 required settings must be readable or absent (record
  which); a runtime change of `dsql_audit.log_parameter` must be refused; runtime is not
  a member of `pg_dsql_audit_admin` (**added to the probe**); `pg_db_role_setting` is
  readable (an unreadable query already prevents a PASS); whether other settings can be
  changed is recorded as data, not pass/fail. **Not applied:** the probe still fails
  when any of the eight guarded settings can be changed, which is stricter. Relaxing it
  needs the user's decision.
- OC-03, OC-04, OC-05: password change vs login, MFA revocation vs login and step-up,
  membership removal vs protected write (account and membership fences).
- F-R04 pair: provisioning grant writes `platform_guard` before the account fence, so
  bootstrap-vs-grant expects exactly one definite rollback (40001 / OC000).
- Control 32: RV sampling is acceptable if every sampled connection committed before the
  revoke, each sample is a new transaction on the old connection, at least one covers a
  transaction open at revoke (RV-03..06), ≥ 10 valid samples for H1 PASS, and any one
  success after revoke is H2/FAIL.

Known gaps of the zero-cost code: the more-than-ten-times stop is applied to the
phase total, not per statement class (the operator reads only the cluster total), and
CAL-01 has no conflict-retry statement (it would need a second connection).

## 4. Criteria of agent B (received; **not implemented**)

Full list: `docs/dsql/DSQL-LITE-01B-handover.md` section 8 on `dsql/backend`.

- T3 (before P4): concurrent `fence_version + 1` gives exactly one 40001 (record where,
  SQLSTATE, message class); a read-only transaction commits without 40001; isolation
  and read-only settings through psycopg; TO-01 (P2) has three outcomes per setting
  (refused / effective / silently ignored); `options`, keepalives, `tcp_user_timeout`.
- T4 (before P2/P3): generated `_hex` column with UNIQUE and `ON CONFLICT`; the same for
  `users.email_key`; `updated_at = now()` in `UPDATE ... RETURNING`; PR-05 with
  composite FKs, `ON DELETE CASCADE` and the 3,000-row limit including cascades; MG with
  generated columns, `NOT VALID` + `VALIDATE`, `CREATE UNIQUE INDEX ASYNC` +
  `sys.wait_for_job`, dropping triggers and functions.
- T4, added 2026-12-12 (visit search query of `development` `501d2e0`):
  `COALESCE`/`CASE` with `AT TIME ZONE 'UTC' AT TIME ZONE 'Europe/Helsinki'` and `::date`,
  date arithmetic (`planned_week + 6`) and `ORDER BY ... NULLS LAST`. The named time
  zone conversion is the one to confirm first.
- Blocking B's parity migration: DG-01..06, DF-01..09, PR-05, MG-01/02, F-R04.

Every added criterion needs its probe change, new caps in `probe_plan.py` and offline
tests before its phase is approved.

## 5. Baseline execution model (preliminary; nothing implemented)

Module reserved by B's static test: `carelog/database/dsql_baseline.py` (with its own
admin connection; `get_postgres_connection` refuses overrides on dsql by design).

1. Preconditions: empty database (no user table), marker of the target environment,
   explicit operator confirmation of the cluster id. Never on a non-empty database
   without the journal.
2. Journal table first: `(step_name, sha256, state, started_at, finished_at)`.
3. One DDL statement per transaction. Before it: journal `started`; after it: `done`.
4. `CREATE INDEX ASYNC`: wait for the job and prove every unique index is valid before
   `done` (fail closed).
5. Restart after a failure: a `started` step is reconciled against the catalog (object
   present and matching → `done`; absent → run again; anything else → stop, manual
   decision). A changed SHA-256 of a `done` step stops the run.
6. Order: schema, identities (BIGINT), constraints and indexes, approved validators
   (A), grants last; runtime roles stay unmapped to IAM until the validator passes.
7. Lockdown (D): IAM role mapping only after validation; verify privileges and role
   isolation from the catalog; revoke runbook ready.
8. A lost admin connection: discard it, read the journal and the catalog, then continue.

Waits for: B's parity migration (next number after A's v026) and A's validators.

## 6. Integration order

| Branch | Head (2026-12-12) | State |
| --- | --- | --- |
| `development`, `main`, `integration/dsql-lite` | `501d2e0` | common base |
| `dsql/backend` (B) | `60061c0` | B reports it integration-ready: engine setting, DSQL connection rules, security contract v1.1, token provider behind a closed gate, N1; 629 targeted PostgreSQL tests passed on the user's host (B's report, not re-run by D). Push by the user pending |
| `dsql/security` (A) | `5004809` | F-R04 fixes; v026 reserved, not registered |
| `dsql/cloud` (D) | this work | probe tooling and plans, `docs/dsql/phase0` only |
| `dsql/qa` | no such branch | — |

Order, each step only after tests, review and the user's approval:

1. **Approved by the user on 2026-12-12:** `a892801` + `ec89286` fast-forward
   `integration/dsql-lite` to `ec8928651cff1e4ae261a87cb7044b41a5ee3724`. It contains
   `development` `501d2e0` (last fetched 2026-12-12 18:37; check again when merging).
2. B's `b479cf8` (token provider, gate closed). It adds hash-pinned dependencies
   (botocore and four others), which needs the user's approval.
3. A's engine guard (C6) in `run_protected_transaction`,
   `session_service._run_transaction` and `postgres_rate_limit_store`, with a test
   that on `dsql` every protected write fails before a connection opens. It must be
   separable from A's other `dsql/security` commits, or those need approval first.
4. B's `a65fb49` (N1) + `60061c0`. **Never before step 3**: all 19 writes go through
   `run_protected_transaction` (no other `commit()` in `carelog/services` at
   `a65fb49`), so the guard there covers them. N1 is not reopened.
5. A's F-R04 and other commits when approved.
6. D's Phase 0 tooling (independent; no application code).
7. B's parity migration (after P3 results), then D's baseline runner; B then narrows
   `tests/test_dsql_runtime_imports.py` (it reserves `dsql_admin_connection`,
   `dsql_baseline` and `dsql_role_lockdown`).
8. C's work only after the backend interfaces it uses are integrated.

DSQL gates stay closed in every step (`DSQL_PRODUCTION_ENABLED`,
`DSQL_RUNTIME_PROVIDER_ENABLED` = False). Nothing is merged to `development`.

Migration numbers: v024 registered, v025 PROFILE reserved (unregistered), v026 F-R04
(A), parity migration = next free number, agreed by A, B and D.

File ownership: A security layer and auth migrations; B database adapter, repositories,
parity schema; D `docs/dsql/phase0/`, infrastructure and IAM plans, baseline runner,
integration process. Each worktree uses its own test database; no shared port, no
shared `.env`.

CI: `ci.yml` and `cloud-checks.yml` run on push and pull request to `main` and
`development` (and by hand, `workflow_dispatch`). **No workflow runs for
`integration/dsql-lite` or `dsql/*`**, and none runs the phase 0 tests. No workflow file
was changed. Minimal integration test per step, by a testing agent in the integration
worktree with an isolated PostgreSQL 16:

```
python -m pytest -q -rs
python -m pytest docs/dsql/phase0/tests -q -rs -p no:cacheprovider
```

The phase 0 tests are local files (`docs/` is git-ignored; already tracked files are
committed with `git add -f`).
