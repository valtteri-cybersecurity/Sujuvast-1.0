# DSQL phase 0 probe suite (prepared, not run)

> **Do not run against AWS without an approval.** P1C and P1 are described in
> `P1-APPROVAL.md`; open criteria, the probe order and the integration plan are in
> `HANDOVER.md`. The approved additional cost is 0.00 EUR (plan section 17.16). The
> gates lower the risk of a charge; they cannot guarantee zero cost.

Independent experimental probes for the plan in
`../DSQL-ARCH-02-minimal-migration-plan.md`, section 17 (17.4 commands, 17.5
probe catalogue, 17.6 control map). This folder is local, git-ignored
documentation space. Nothing here has been run against AWS.

## What a PASS means

A PASS means: **the mechanism was verified on a synthetic schema** (`probe`),
with synthetic data and small tables shaped like the Sujuvast structures.
It is **not production verification**. A control becomes "VERIFIED
EQUIVALENT/STRONGER" only when the full-schema suite (step 6) passes the same
test against the real baseline.

The revocation probes (RV-*) are **evidence only**: whatever they show, **C-15
stays a BLOCKER** until the user decides.

Outcomes: `PASS` / `FAIL` (decided from the security invariant, not from "the
statement ran") / `RECORDED` (the spec says "records": facts are in the JSON) /
`ERROR` (the probe could not run, for example missing preparation).

## Prerequisites

- An approval of the phase (`P1-APPROVAL.md`). A dedicated nonprod account, one
  single-Region cluster in eu-north-1 with the AWS owned key, three IAM roles
  `runtime-a`, `runtime-b`, `owner-probe` with the permissions boundary
  (`iam/boundary.json`, `iam/trust.json`, `iam/connect.json`; operator policy
  `iam/operator-policy.json`). No customer managed KMS key.
- Python 3 with `psycopg` 3 (binary or libpq) in a virtual environment. No
  other package. The AWS CLI v2 is used for tokens only.
- The Amazon Root CA 1 file (`--root-cert`).
- Run with `python3 -I docs/dsql/phase0/run_probes.py ...` from the repository
  root (the script adds its own folder to `sys.path`).

## Zero-cost gate

- `phase_gate.py` keeps a ledger (`state/budget-ledger.json`, owner-only, no secret):
  U0, calibration prices, approvals per phase, statement counts, stops. It makes no
  AWS call; the operator types console readings, `unknown` refuses or stops.
- `run_probes.py` needs `--phase` and an approval of that phase from the same day.
  Each probe runs once per approval. The phase order P1C, P1, P2, P3, P4, P5, P7 is
  enforced. No run on the last day of a month or after a stop.
- A load guard in `dsql_probe_lib.py` counts connects and statements per probe and
  refuses the one over a cap (`probe_plan.py`); without a guard nothing connects. A
  stop exits with code 3, runs the bounded restore and blocks every later probe.
- The teardown (P7) is never blocked.
- `--suite kms`, `--suite limits` and `--suite all` are refused.

## Safety rules

- `run_probes.py` does nothing unless `--i-have-approval` is given **and**
  `--confirm-account` equals the `Account` of
  `aws sts get-caller-identity --profile P`.
- Every role ARN must start with `arn:aws:iam::<confirmed account>:role/dsql-phase0/`
  followed directly by the role name (no nested path, no `..`); the runtime-a, runtime-b
  and owner ARNs must all differ. The endpoint must end with `.dsql.eu-north-1.on.aws`;
  `--region` must be `eu-north-1`.
- `setup` runs only on an empty `probe` schema or one that already holds the marker
  table `probe.phase0_marker`. Every other suite refuses without the marker. The
  teardown is the exception: it also runs when the marker is gone, as long as the schema
  `probe` is either absent or present with the marker, so a partial teardown can always
  be started again from the command line. A schema `probe` without the marker is
  foreign and is never touched.
- DDL outside `probe` objects (for example the global `ALTER DEFAULT PRIVILEGES` of
  DF-06) is refused by a scope guard and only RECORDED. `--allow-cluster-wide-ddl`
  permits it; the teardown undoes it. The scope guard checks the object references of
  EVERY statement (schema `probe` and its helper schemas only). It is an **accident
  guard, not a security boundary**: the real boundary is the least-privilege IAM role
  and the dedicated nonprod account.
- `--results-dir` must be below `docs/dsql/phase0/results` (realpath check). Role
  ARNs are written as `[role-arn]` and the account id as `[account]`.
- `--manual-o1` enables RV-01M, an operator-run IAM deny step (flagged "manual").
- Tokens and temporary credentials exist only in memory and in the environment
  of the AWS CLI child process. They are never printed or written; every
  result text is scrubbed against them.
- All connections use `sslmode=verify-full`, `connect_timeout=10`,
  `dbname=postgres`, one real connection each.
- Load is bounded per probe (`probe_plan.py`); at most 4 connections per probe,
  10 for RV-02, 1 for CAL-01. Probes only touch the schema `probe` and the roles
  `probe_*`, plus helper schemas (`probe_cal` for the calibration) that the
  teardown removes.

## Run order

`P1-APPROVAL.md` has the exact commands of P1C, P1 and the cleanup. Every phase is
approved in the ledger and run suite by suite; a suite only runs its probes of the
given phase:

```
G="python3 -I docs/dsql/phase0/phase_gate.py"
R="python3 -I docs/dsql/phase0/run_probes.py $COMMON"
$G approve --phase P2 --t-dpu T --account-dpu A
$R --phase P2 --suite privileges      # then catalog, timeouts, ddl
$G close-phase --phase P2 --t-dpu T --account-dpu A
```

| Phase | Suites |
| --- | --- |
| P1C | calibration |
| P1 | setup, transport |
| P2 | privileges, catalog, timeouts (TO-01), ddl (MG-01) |
| P3 | definer, ddl (MG-02), digest (DG-01/02/04/05/06) |
| P4 | occ, digest (DG-03), timeouts (TO-02) |
| P5 | revocation (`--rv07-reduced` and `--manual-o1` need their own approval: `--approve-optional`) |
| P7 | teardown |

The operator's credentials must stay valid for at least 2 hours.

## Probes

| Suite | Probes |
| --- | --- |
| setup / teardown | SETUP, TEARDOWN (`sql/setup_synthetic.sql`, `sql/teardown_synthetic.sql`, one DDL per `-- step`) |
| revocation | RV-01 to RV-10, RV-12, RV-01M (manual, optional; RV-07 reduced, gated). RV-01/RV-01M: a fresh token before every attempt (a token older than 600 s is INCONCLUSIVE), a role B control connect in the same iteration, PASS only for an authentication denial (SQLSTATE class 28, or the exact message that a calibration step captured with a deliberately invalid token; an OS "Permission denied" or a timeout never counts). RV-02/RV-08: each round pre-opens four (RV-02) or one (RV-08) role A connections with role B controls, runs ONE full lock-down (O3 + O4, timer started before its first statement) and polls all of them in parallel; only 42501 counts as denied, 40001 is retried, a connection error is inconclusive; "H1" only if the first statement after the commit is refused; if the first poll still worked, H1 is refuted (FAIL for H1). Quick rounds (120 s each, at most 10 rounds) follow only if every connection was refused at once, until 10 valid samples exist; the worst-case duration is printed first and must stay below 7,000 s. RV-06 retries 40001 in a new transaction with a role B control. RV-10: nine bypass paths plus a P7 second IAM mapping, each with its own schema, table, pre-opened connection and role B control; only 42501 (or an authentication denial with a working control) closes a path; an ended pre-opened connection is RECORDED. RV-12: the runtime baseline grants only UPDATE (guard_version) on the guard table, so clearing `locked` must give 42501 without a probe-local REVOKE (RECORDED "design decision needed" if column grants are refused) |
| calibration | CAL-01 (DPU calibration, at most 100 statements) |
| definer | DF-01 to DF-09 (DF-09: note history through a definer function with its own owner role, control 30). Definer probes prove elevation: a table readable only by the owner, a 42501 on the direct read and data through the function |
| privileges | PR-01 to PR-05 |
| catalog | CT-01, CT-02 (with deliberate drift) |
| digest | DG-01 to DG-06 (DG-01 may fail: DG-02 is the fallback; DG-06 is the `email_key` UNIQUE with an ASCII CHECK, control 38) |
| occ | OC-01, OC-02, OC-06 to OC-12 (OC-11: ON CONFLICT rate-limit counter, control 28; OC-12: random-slot capacity, control 29). A round is valid only if both workers connected, reached the barrier and ran successfully; every round must be valid and exact; no-common-row controls (10 rounds) must show both commits, otherwise the PASS is withdrawn |
| transport | TT-01, TLS-01 (control 2) |
| timeouts | TO-01, TO-02 |
| ddl | MG-01, MG-02 |
| kms, limits | RV-11, LM-01: refused (billed or too heavy); the controls stay open |

Not implemented: OC-03, OC-04, OC-05 (need agent A's final pair matrix, spec
17.7), TT-02 and AU-01 (need the optional audit delivery to S3, a separate
approval), the automatic O1 IAM deny step of RV-01 (only the operator-run RV-01M
exists), KMS and SCP reviews (controls 8, 37, 39, 41, AWS-side only).

## Cost and DPU risk notes

- Statement caps are estimates from the code; tighten them after CAL-01.
- RV-02, RV-08: polls every second for 30 s, then every 5 s, after 300 s every 30 s.
- RV-07 (only `--rv07-reduced`): 100 or 150 rows. OC-08: at most 60 flood
  transactions. DG-05: 500 rows, 10 lookups per predicate.
- The guard counts statements, not DPU: background jobs of the cluster are not counted.

## Interpreting the key results

- RV-02 and RV-08 are evidence for C-15: "H1" only if the first statement after
  the last commit of the full lock-down is refused in every sample; any later
  refusal (or none) is H2 evidence. C-15 stays a BLOCKER either way.
- RV-06 FAIL records the weaker residual (a write transaction may still commit
  after the lock-down, at most 300 s).
- DF-03 FAIL (owner transfer refused or not provable from `pg_shdepend`) is a
  BLOCKER for the activation boundary; PR-01 FAIL means the view or definer
  fallback of 6.1 is needed; DG-01 FAIL means DG-02 is the design.

## Teardown, interruption and testability

- The teardown is idempotent: it runs when the schema `probe` is absent or carries the
  marker. `DROP SCHEMA probe CASCADE` is the last schema step, so the marker disappears
  together with the schema in one statement. Extra IAM mappings (`probe_alias`,
  `probe_definer_owner`) and `public.rt_made` (an explicit allow-list entry of the scope
  guard) are removed too.
- On Ctrl-C the running probe writes a partial result, runs the restore hook
  (`probe_fixtures.restore_everything`: grants, IAM mappings, guard flag) and re-raises.
  A failed restore is a problem in the result and withdraws a PASS.
- Network entry points for tests to patch: `dsql_probe_lib.run_aws` (AWS CLI),
  `dsql_probe_lib.open_connection` (the only connect), `dsql_probe_lib.resolve_host`
  (the only name lookup) and `dsql_probe_lib.cancel_connection`.

## Manual cleanup (IAM deny policy)

The tool never changes IAM. RV-01M (manual deny) prints the step when interrupted:
delete the inline policy `phase0-deny` on `runtime-a` and `runtime-b`
(`aws iam delete-role-policy --role-name runtime-a --policy-name phase0-deny`), run the
teardown, then delete the cluster (`P1-APPROVAL.md` section 8).
