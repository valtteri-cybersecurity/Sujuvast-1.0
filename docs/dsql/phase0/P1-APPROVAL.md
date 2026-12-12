# P1 approval package (Aurora DSQL phase 0, zero-cost)

Status: **prepared, not approved, nothing run against AWS.** Approving this package
approves P1C (calibration) and P1 only. P2, P3, P4, P5 and P7 each need their own
approval (P7, the teardown, is never blocked by the tool).

**No zero cost is guaranteed.** AWS has no hard spending cap, usage data arrives late
and the statement caps are estimates until the calibration. The approved additional
cost is 0.00 EUR; the gates lower the risk of a charge.

## 1. What is approved

| # | Item |
| --- | --- |
| A | Read-only checks of section 3 |
| B | Creating one synthetic single-Region DSQL cluster in eu-north-1 (AWS owned key, no PITR, deletion protection off, tags `purpose=dsql-phase0`, `data=synthetic`) |
| C | IAM: the boundary policy and three roles `runtime-a`, `runtime-b`, `owner-probe` under `/dsql-phase0/`, and the operator policy (`iam/operator-policy.json`). An account admin (not the operator) attaches the operator policy, creates the boundary and the budget, and removes them afterwards |
| D | P1C: calibration probe CAL-01 |
| E | P1: probes SETUP, TLS-01, TT-01 |
| F | Deleting the cluster, roles and policies (also on any stop) |

Not allowed, in any phase: customer managed KMS key or alias, NAT gateway, VPC
endpoint, S3 log delivery, CloudTrail data events, paid CloudWatch features, a second
or multi-Region cluster, Cost Explorer API calls, `GetMetricData` calls from scripts.

## 2. Open preconditions (all must be true before item B)

1. **U0 has a source that would show DSQL use.** The AWS documentation read on
   2026-12-12 does not list DSQL on the Billing Free Tier page. Use the Bills page of
   the organization's management account (service "Aurora DSQL") and confirm on the
   day that it is the right place. If the operator cannot show a source that would
   display DSQL use, U0 is `unknown`: the tool refuses and nothing is created.
2. U0 ≤ 20,000 DPU and today is not the last day of a month.
3. The free tier is **shared by the whole organization**: nobody else starts DSQL work
   during the test window.
4. CloudWatch console shows the namespace `AWS/AuroraDSQL` (metric `TotalDPU`,
   statistic Sum). An idle cluster publishes no DPU metric, so this is proven only
   after CAL-01 (section 6).
5. The user accepts the TT-01 rule in the code: it includes agent A's new membership
   check but still fails when a guarded setting can be changed, which is stricter than
   agent A's newest criterion (see `HANDOVER.md`, "Criteria of agent A").

## 3. Account, profile and credentials

```
aws sts get-caller-identity --profile P
aws dsql list-clusters --profile P --region eu-north-1
```

- The account must be the approved dedicated **nonprod** account, not a shared one,
  and `list-clusters` must return no cluster.
- Temporary credentials (SSO or STS) valid for at least 2 hours. No new long-lived
  access key. Credentials are never put into the repository, a chat or an agent.
- Zero-spend budget (console: Budgets, template "Zero spend budget"): free, e-mail
  alert only, data delayed by hours. It is not a cap.

## 4. Creating the environment (run by the operator, after approval)

Check option names with `aws dsql create-cluster help` first.

IAM does not accept the literal `CLUSTER_ARN` placeholder. The admin therefore attaches
the operator policy **without** the statement `UseAndDeleteTheOneCluster` first and adds
it, with the real ARN, after the cluster exists.

```
aws dsql create-cluster --profile P --region eu-north-1 --no-deletion-protection-enabled --tags purpose=dsql-phase0,data=synthetic
```

Fill `ACCOUNT_ID`, `CLUSTER_ARN`, `BOUNDARY_ARN`
(`arn:aws:iam::ACCOUNT_ID:policy/dsql-phase0/phase0-boundary`) and
`OPERATOR_PRINCIPAL_ARN` into copies of the files **outside the repository**, check
them with IAM Access Analyzer policy validation, then:

**Before going on**, the account admin puts `CLUSTER_ARN` into the attached operator
policy (statement `UseAndDeleteTheOneCluster`): without it the operator can neither connect
as admin **nor delete the cluster**. Then check:

```
aws dsql get-cluster --profile P --region eu-north-1 --identifier CID
```

The first command is run by the account admin, the others by the operator:

```
aws iam create-policy --profile ADMIN --path /dsql-phase0/ --policy-name phase0-boundary --policy-document file://boundary.json
aws iam create-role --profile P --path /dsql-phase0/ --role-name runtime-a --assume-role-policy-document file://trust.json --permissions-boundary BOUNDARY_ARN
aws iam put-role-policy --profile P --role-name runtime-a --policy-name connect --policy-document file://connect.json
```

(the same two commands for `runtime-b` and `owner-probe`). The first DSQL cluster of
an account also creates the service-linked role `AWSServiceRoleForAuroraDsql`.
Download the Amazon Root CA 1 file from `https://www.amazontrust.com/repository/AmazonRootCA1.pem`.

The IAM policies are plans: their conditions (tag and region keys on DSQL actions,
the console actions for billing) were **not** tested against AWS.

## 5. Ledger and calibration (P1C)

`A` is the organization total: take the larger of the billing console figure and
`U0 + T`, because billing data lags up to 24 hours. A value that cannot be read is
typed as `unknown`; the tool then refuses or stops.

```
G="python3 -I docs/dsql/phase0/phase_gate.py"
COMMON="--profile P --region eu-north-1 --endpoint CID.dsql.eu-north-1.on.aws --root-cert AmazonRootCA1.pem --confirm-account ACCOUNT_ID --confirm-cluster-id CID --i-have-approval --runtime-a-role-arn ARN_A --runtime-b-role-arn ARN_B --owner-role-arn ARN_O"
R="python3 -I docs/dsql/phase0/run_probes.py $COMMON"

$G init --cluster-id CID --u0-dpu U0
$G approve --phase P1C --t-dpu 0 --account-dpu U0
$R --phase P1C --suite calibration
```

CAL-01 takes about 25 minutes: one connection at a time, fewer than 100 statements
(connect, DDL, write, read windows with pauses) and a ten minute idle window with one
open connection. It prints the UTC time window of each class. It reads no metric.

In the CloudWatch console read `TotalDPU` (Sum, one-minute period) of the cluster
for each window, then:

```
$G record-calibration --t-dpu T --account-dpu A --connect-dpu X --read-dpu X --write-dpu X --ddl-dpu X --idle-dpu X
```

A missing reading, no visible DPU at all, or a CAL-01 run that errors or dies **fails
the calibration and stops the run**. If the idle window shows DPU, the probes with long
waits (RV-02, RV-04, RV-08) later need `--approve-optional` in P5.

## 6. Stop rule: 30 minutes

If no DPU metric of the cluster is visible 30 minutes after CAL-01 ended:

```
$G stop --reason "DPU metrics not visible in 30 minutes"
```

then section 8. Nothing else is run and no paid API is used to look for the numbers.

## 7. P1

```
$G approve --phase P1 --t-dpu T --account-dpu A
$R --phase P1 --suite setup
$R --phase P1 --suite transport --wrong-root-cert OTHER_CA.pem
$G close-phase --phase P1 --t-dpu T --account-dpu A
```

Wait until the metrics of the last probe are visible before `close-phase`. The tool
stops the run when T ≥ S (0.7 × B), A ≥ 60,000, a reading is missing, or the phase
used more than ten times its expected DPU. Exit code 3 of the runner or of the tool
means: stop, clean up.

Only one probe run can be active at a time, and a probe counts as used once it has
started, also if the run dies.

Limits for reference (U0 = 0 / 20,000): B = 40,000 / 32,000 planned (doubled
estimates); S = 28,000 / 22,400 measured; account stop 60,000. At most 4 connections
per probe (10 for RV-02, 1 for CAL-01).

## 8. Cleanup (also after every stop)

```
$R --phase P7 --suite teardown
aws dsql delete-cluster --profile P --region eu-north-1 --identifier CID
aws iam delete-role-policy --profile P --role-name runtime-a --policy-name connect
aws iam delete-role --profile P --role-name runtime-a
   (same for runtime-b and owner-probe)
aws iam delete-policy --profile ADMIN --policy-arn BOUNDARY_ARN   (account admin)
aws dsql list-clusters --profile P --region eu-north-1
aws iam list-roles --profile P --path-prefix /dsql-phase0/
$G record-cleanup --cluster-deleted
```

Deleting the cluster is enough even if the teardown failed (it holds synthetic data
only). Check the Bills page again after 24 and 48 hours.

## 9. Residual cost risks

- No hard cap; metering, billing and budget alerts are delayed.
- U0 and other organization use may be read wrong or change during the test.
- DPU per statement is unknown before CAL-01; the CAL-01 cost itself is not bounded by
  a price, only by its statement count.
- Background work of the cluster (ASYNC index builds, analyze) is metered but not
  counted by the load guard.
- Opening CloudWatch metric graphs may issue billed `GetMetricData` requests; this was
  not verified. Keep console views few and short.
- A cluster that is forgotten after the test can keep storage and usage counting;
  section 8 is mandatory.
