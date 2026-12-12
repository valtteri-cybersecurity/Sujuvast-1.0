# DSQL phase 0 probe suite (prepared, not run)

> **Do not run against AWS yet.** These scripts predate the zero-cost decision
> (plan section 17.16) and do not enforce its load bounds; LM-01 and RV-11 are
> removed from the active plan but are still present in the code.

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

- The user approved spec 17.3 (environment) and 17.4 (commands). A dedicated
  nonprod account, one single-Region cluster in eu-north-1, one CMK (RV-11
  only), three IAM roles `runtime-a`, `runtime-b`, `owner-probe` created from
  `iam/trust.json` and `iam/connect.json` (replace `OPERATOR_PRINCIPAL_ARN` and
  `CLUSTER_ARN`; `connect.json` allows only `dsql:DbConnect` on the cluster).
- Python 3 with `psycopg` 3 (binary or libpq) in a virtual environment. No
  other package. The AWS CLI v2 is used for tokens only.
- The Amazon Root CA 1 file (`--root-cert`).
- Run with `python3 -I docs/dsql/phase0/run_probes.py ...` from the repository
  root (the script adds its own folder to `sys.path`).

## Safety rules

- `run_probes.py` does nothing unless `--i-have-approval` is given **and**
  `--confirm-account` equals the `Account` of
  `aws sts get-caller-identity --profile P`.
- `--suite kms` (RV-11) additionally needs `--allow-cluster-outage`, is never
  part of `--suite all`, and never runs `aws kms` itself: it prints the exact
  `disable-key` / `enable-key` commands for the operator.
- `--suite all` runs setup to limits only (not kms, not teardown).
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
- Load is bounded (spec 17.3). Probes only touch the schema `probe` and the
  roles `probe_*`, plus short-lived helper objects listed in the teardown.

## Exact run order

Placeholders: `P` profile, `A` account id, `E` endpoint, `C` root CA file, `CID`
cluster id (the first label of `E`), `RA`/`RB`/`RO` role ARNs of runtime-a,
runtime-b, owner-probe. The order follows the phases P1 to P7 of the plan; a phase
starts only when the previous one is done. The suites `ddl` (MG-01 in P2, MG-02 in P3),
`timeouts` (TO-01 in P2, TO-02 in P4) and `digest` (DG-03 in P4, the rest in P3) mix
phases, so they are run with `--probe-ids`.

```
COMMON="--profile P --region eu-north-1 --endpoint E --root-cert C \
  --confirm-account A --confirm-cluster-id CID --i-have-approval \
  --runtime-a-role-arn RA --runtime-b-role-arn RB --owner-role-arn RO"
R="python3 -I docs/dsql/phase0/run_probes.py $COMMON"
# P1 setup, TLS, connections
$R --suite setup
$R --suite transport
# P2 SQL, roles, privileges (PR, CT, TO-01, MG-01, LM-01)
$R --suite privileges
$R --suite catalog
$R --suite timeouts --probe-ids TO-01
$R --suite ddl --probe-ids MG-01
$R --suite limits
# P3 SECURITY DEFINER, functions, migration controls (DF, MG-02, DG except DG-03)
$R --suite definer
$R --suite ddl --probe-ids MG-02
$R --suite digest --probe-ids DG-01,DG-02,DG-04,DG-05,DG-06
# P4 OCC, transactions, races (OC, DG-03, TO-02)
$R --suite occ
$R --suite digest --probe-ids DG-03
$R --suite timeouts --probe-ids TO-02
# P5 IAM and SQL revocation (RV-01 to RV-10, RV-12; RV-01M only with --manual-o1)
$R --suite revocation
# P6 disruptive, separate approval
$R --suite kms --allow-cluster-outage --kms-key-id KEY_ID
# P7 teardown (always, also after an abort)
$R --suite teardown
```

`--suite all` runs the suites in the older suite order (setup to limits, not kms, not
teardown) and does not follow the phases; use the commands above for a real run.
`--confirm-cluster-id` is required for `setup` (and `all`) and must equal the first
label of `--endpoint`; `--region` must be `eu-north-1`.

The operator's credentials must stay valid for **at least 2 hours** (RV-02 alone
runs up to about 80 minutes in its worst case; kms and the limits suite add more). Refresh
the profile before a long suite; the tool never stores credentials.

Then the cleanup of spec 17.4 step 5 (delete cluster, schedule key deletion,
delete roles) by the operator. Use `--probe-ids RV-02,RV-03` to run single
probes. Expected long runs: RV-02 and RV-08 (10 samples each, up to 1 hour for the
longest idle times), RV-04 about 5 min, TO-02 and LM-01 about 5 min each (`--tx-bound-seconds` shortens TO-02 for a dry check,
not for the real verdict). Results: one JSON file per run in `results/`.

## Probes

| Suite | Probes |
| --- | --- |
| setup / teardown | SETUP, TEARDOWN (`sql/setup_synthetic.sql`, `sql/teardown_synthetic.sql`, one DDL per `-- step`) |
| revocation | RV-01 to RV-10, RV-12, RV-01M (manual). RV-01/RV-01M: a fresh token before every attempt (a token older than 600 s is INCONCLUSIVE), a role B control connect in the same iteration, PASS only for an authentication denial (SQLSTATE class 28, or the exact message that a calibration step captured with a deliberately invalid token; an OS "Permission denied" or a timeout never counts). RV-02/RV-08: round 1 pre-opens ten role A connections (ages 0 to 590 s) with role B controls, runs ONE full lock-down (O3 + O4, timer started before its first statement) and polls all of them in parallel; only 42501 counts as denied, 40001 is retried, a connection error is inconclusive; "H1" only if the first statement after the commit is refused; if the first poll still worked, H1 is refuted (FAIL for H1). Up to 9 quick rounds (120 s each) follow only if every connection was refused at once; the worst-case duration is printed first and must stay below 7,000 s. RV-06 retries 40001 in a new transaction with a role B control. RV-10: nine bypass paths plus a P7 second IAM mapping, each with its own schema, table, pre-opened connection and role B control; only 42501 (or an authentication denial with a working control) closes a path; an ended pre-opened connection is RECORDED. RV-12: the runtime baseline grants only UPDATE (guard_version) on the guard table, so clearing `locked` must give 42501 without a probe-local REVOKE (RECORDED "design decision needed" if column grants are refused) |
| kms | RV-11 (operator runs the KMS commands by hand) |
| definer | DF-01 to DF-09 (DF-09: note history through a definer function with its own owner role, control 30). Definer probes prove elevation: a table readable only by the owner, a 42501 on the direct read and data through the function |
| privileges | PR-01 to PR-05 |
| catalog | CT-01, CT-02 (with deliberate drift) |
| digest | DG-01 to DG-06 (DG-01 may fail: DG-02 is the fallback; DG-06 is the `email_key` UNIQUE with an ASCII CHECK, control 38) |
| occ | OC-01, OC-02, OC-06 to OC-12 (OC-11: ON CONFLICT rate-limit counter, control 28; OC-12: random-slot capacity, control 29). A round is valid only if both workers connected, reached the barrier and ran successfully; every round must be valid and exact; no-common-row controls (10 rounds) must show both commits, otherwise the PASS is withdrawn |
| transport | TT-01, TLS-01 (control 2) |
| timeouts | TO-01, TO-02 |
| ddl | MG-01, MG-02 |
| limits | LM-01 |

Not implemented: OC-03, OC-04, OC-05 (need agent A's final pair matrix, spec
17.7), TT-02 and AU-01 (need the optional audit delivery to S3, a separate
approval), the automatic O1 IAM deny step of RV-01 (only the operator-run RV-01M
exists), KMS and SCP reviews (controls 8, 37, 39, 41, AWS-side only).

## Cost and DPU risk notes

- RV-02, RV-08, RV-09: ten parallel connections with one cheap read per second each for
  up to the poll bound; the idle waits dominate the time, not the cost.
- RV-07: a 3-way cross join of 300, 400 or 500 rows (27 to 125 million row
  combinations) is the heaviest query; it is adaptive and stops at the first size
  that is still running when the lock-down commits. Watch the DPU of that run.
- DG-05: 1,000 rows and 100 lookups per predicate only.
- LM-01: a burst of 49 connection attempts (plus the admin connection: 50 in total); the large-row and 11 MiB
  statements are bounded as in spec 17.3.
- OC-08: a flood of at most 150 small transactions.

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

## Manual cleanup (IAM deny policy, alias, key)

The tool never changes IAM or KMS. RV-01M (manual deny) and RV-11 (key disable) print
these steps when interrupted with Ctrl-C (RV-11 also prints them after a normal run). Run them yourself after an
interrupted or aborted run:

1. Delete the inline policy `phase0-deny` on the IAM roles runtime-a and runtime-b if it
   is present (`aws iam delete-role-policy --role-name runtime-a --policy-name phase0-deny`,
   the same for runtime-b).
2. Delete the KMS alias: `aws kms delete-alias --alias-name alias/dsql-phase0`.
3. If RV-11 disabled the key, enable it again (`aws kms enable-key --key-id KEY_ID`)
   BEFORE scheduling the key deletion (`aws kms schedule-key-deletion`).
4. Run the `teardown` suite again if it was only partly done, then delete the cluster.
