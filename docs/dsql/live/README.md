# DSQL-LIVE-01: Sujuvast Aurora DSQL development environment

Owner: agent A (AWS configuration, network, IAM, TLS, cost). Agent B owns the
database layer and backend integration, agent C the security layer.
Base commit: `development` 9053102 (PR #92 merged). Branch:
`feature/dsql-live-integration`. Written 2026-12-13.

**Status: prepared, not yet run against AWS.** The agent sandbox hides the AWS
credentials and has no route to TCP 5432, so every AWS step below is run by the
owner on the workstation. Production stays NO-GO.

## 1. Architecture (development only)

```
workstation (aws login, profile sujuvast-dev = AccountFullAccessRole)
  |-- sts:AssumeRole --> sujuvast-dev-dsql-runtime  (1 h) --DbConnect--> carelog_app
  |-- sts:AssumeRole --> sujuvast-dev-dsql-migrator (1 h) --DbConnect--> carelog_migrator
  |-- DbConnectAdmin (owner only, bootstrap) ----------------------------> admin
                     TLS verify-full, Amazon Root CA 1, port 5432
                     cluster sujuvast-dev, eu-north-1, single-Region,
                     AWS owned key, deletion protection on, PITR off
```

No VPC, NAT gateway, PrivateLink, EC2, KMS key or second cluster: DSQL is used
over its public endpoint. Every IAM change is under the path `/sujuvast-dev/`
and scoped to the one cluster ARN. `AccountFullAccessRole` is not changed and is
never the runtime identity (`devtools/dsql_live_smoke.py` refuses it).

## 2. IAM roles

| Name | Purpose | Permissions |
| --- | --- | --- |
| `sujuvast-dev-dsql-boundary` (managed policy) | permissions boundary of both roles | allows only `dsql:DbConnect` on the cluster ARN; denies every other action and `dsql:DbConnectAdmin` |
| `sujuvast-dev-dsql-runtime` | backend runtime, smoke tests | inline `dsql-connect`: `dsql:DbConnect` on the cluster ARN; maps to `carelog_app` |
| `sujuvast-dev-dsql-migrator` | schema changes of the synthetic schema | same inline policy; maps to `carelog_migrator` |

Trust: only the owner's role ARN (resolved from `sts get-caller-identity`; the
root user is refused), with `aws:PrincipalAccount`. Session length 1 h (role
chaining limit). No access key is created anywhere. Templates: `iam/*.json`.

CLI profiles written by `bootstrap-iam` (no secret, `~/.aws/config`):
`sujuvast-dev-runtime` and `sujuvast-dev-migrator` with `role_arn`,
`source_profile = sujuvast-dev`, `region = eu-north-1`.

## 3. Database roles

| Role | Attributes | Privileges |
| --- | --- | --- |
| `admin` | DSQL built-in | used only by `dsql_dev.sh` bootstrap, access checks and rollback |
| `carelog_migrator` | LOGIN only | `USAGE, CREATE` on schema `live_smoke`; owns `live_smoke.smoke_items` |
| `carelog_app` | LOGIN only | `USAGE` on `live_smoke`; `SELECT, INSERT, UPDATE, DELETE` on `smoke_items`; no CREATE anywhere, no membership |

`live_smoke` is synthetic smoke-test space only (agent B: not part of the
business baseline). The real baseline follows C9, one database role per
capability; it waits for B's parity migration and the phase 0 P3 results.

## 4. Authentication lifecycle

1. `aws login --remote` gives the owner's console-session credentials, renewed by
   the CLI while its refresh token is valid.
2. The runtime credentials come from `aws configure export-credentials --profile
   sujuvast-dev-runtime --format process` (the CLI assumes the role); the smoke
   tool keeps them in memory and fetches new ones 5 minutes before they expire.
3. `DsqlCredentialProvider` (botocore 1.44.23, `generate_db_connect_auth_token`,
   local signing, no own algorithm) signs a new 15 minute token for every new
   connection. A token is never stored, logged or put on a command line.
4. TLS: `sslmode=verify-full`, `sslrootcert` = Amazon Root CA 1 (SHA-256
   `8E:CD:E6:88:…:19:6E`, checked by `root-cert`), TLS 1.2 minimum, no GSS.
5. An open connection stays valid after its token expires (AWS documentation;
   TOKEN-02 records it). Revocation therefore affects new connections at once;
   open connections are phase 0 evidence (RV probes) and **C-15 stays a BLOCKER**.

botocore and `aws login`: the backend provider reads only the three temporary
credential variables and never a profile, so it does not depend on botocore's
support for the login provider. `inventory` prints `BOTO-LOGIN` to show
whether botocore itself can read the login session.

## 5. Network problem: diagnosis

Symptom: TCP to port 5432 times out from both home machines; DNS and 443 work;
the Query Editor works (it connects from inside AWS).

`dsql_dev.sh diagnose-network` separates the causes with controls:

| EP-443 | EP-5432 | CTRL-5432 (portquiz.net) | Root cause |
| --- | --- | --- | --- |
| OPEN | CLOSED | CLOSED (443 OPEN) | outgoing TCP 5432 blocked on the home network path (router firewall or "security" feature, ISP); not AWS |
| OPEN | CLOSED | OPEN | endpoint-specific: check `CLUSTER-POLICY` of `inventory` (public access block) and the route |
| OPEN | OPEN | any | fixed; TLS-01 and TLS-HOST then verify the certificate and the host name |

Both machines failing the same way points to the shared path (router or ISP)
until the control says otherwise. Use `--no-third-party` to skip portquiz.net.
Never fix it by opening inbound 5432 or disabling the firewall: only an
outgoing rule is needed. If the ISP blocks the port, test from a phone hotspot
or CloudShell (`timeout 5 bash -c '</dev/tcp/ENDPOINT/5432' && echo open`).

**Root cause: not yet confirmed** (needs the owner's run).

## 6. Procedure (owner, from the repository root)

```
S=docs/dsql/live/dsql_dev.sh; C=<cluster id>
$S diagnose-network --cluster-id $C            # 1. network
$S root-cert                                   # 2. TLS root (~/.config/sujuvast/dsql/)
$S diagnose-network --cluster-id $C            #    again: TLS-01 / TLS-HOST
$S inventory --cluster-id $C                   # 3. read-only AWS state
$S bootstrap-iam --cluster-id $C               #    dry run, then:
$S bootstrap-iam --cluster-id $C --apply       # 4. IAM roles and profiles
$S bootstrap-db  --cluster-id $C --apply       # 5. DB roles, mappings, smoke schema
$S access-checks --cluster-id $C --apply       # 6. IAM and revoke negative tests
CARELOG_ENV=development CARELOG_DSQL_LIVE_APPROVED_CLUSTER=$C \
  .venv/bin/python -m devtools.dsql_live_smoke --cluster-id $C \
  --root-cert ~/.config/sujuvast/dsql/AmazonRootCA1.pem --i-have-approval
                                               # 7. backend path: CRUD, org, PRIV, OCC, TOKEN
$S dpu --cluster-id $C --hours 3               # 8. DPU, 10-15 min after the run
```

Every step is idempotent; steps 4–6 change nothing without `--apply`.

## 7. Testing rules

- The local suite never reaches the cloud: `tests/database_safety.py` refuses
  `*.on.aws` and `*.amazonaws.com` as the test server, `psycopg.connect` is
  guarded in `tests/conftest.py`, and the smoke tool refuses to run under pytest.
- Cloud tests need `--i-have-approval`, `CARELOG_ENV=development` and the same
  cluster id in `CARELOG_DSQL_LIVE_APPROVED_CLUSTER` and `--cluster-id`; the
  identity must be the runtime role.
- Test data: random `run_id` and organization ids; the tool deletes its rows.
- The full 13,015-test suite never runs against DSQL. The deeper phase 0 probes
  (`../phase0`) stay behind their own approvals.

## 8. Cost

Prices read 2026-12-13 (aws.amazon.com/rds/aurora/dsql/pricing): first
100,000 DPU and 1 GB storage per month free (per management account of the
organization); after that $8 per 1M DPU and $0.33 per GB-month (US East; eu-north-1
not listed). An idle cluster uses 0 DPU. PITR is billed and stays off. IAM,
the boundary policy and `GetMetricStatistics` are free; `GetMetricData`, CloudWatch
alarms, dashboards and S3 audit delivery are not used.

Expected use: the smoke run opens about 12 connections and runs about 60
statements; bootstrap about 30 statements. Both are expected to be far below 1,000
DPU, which `dpu` must confirm after the first run before any larger run. Budget
alerts are notifications only, not a spending cap; the owner's limit is 15 USD a month.

## 9. Rollback

`$S rollback --cluster-id $C --apply` drops `live_smoke`, revokes both IAM
mappings, drops both database roles, deletes both IAM roles and the boundary
policy. The cluster is not touched (deletion protection stays on). Then remove the
two profile sections from `~/.aws/config`.

Before any business baseline is installed on the cluster, `rollback` must run
first: `live_smoke`, `carelog_app` and `carelog_migrator` are smoke-test
objects only and must not collide with the capability roles of the baseline (C9).

The cluster `sujuvast-dev` is persistent. The cluster creation and deletion steps of
`../phase0/P1-APPROVAL.md` (sections 4 and 8) do not apply to it: phase 0 teardown
(P7) removes only its probe objects, and this cluster is never deleted.

## 10. Emergency revocation order (C-15 runbook, agent C contract chapter 4)

For a compromised runtime identity, in this order, writing down the UTC time of
each step (evidence for the RV probes):

1. IAM deny: put an explicit `Deny dsql:DbConnect` inline policy on the IAM role.
2. `AWS IAM REVOKE <db role> FROM '<role arn>'` (admin).
3. `REVOKE` the table privileges and role memberships of the database role.
4. `REVOKE USAGE` on its schemas.
5. Application kill switch.

New connections stop at step 1; already open connections may continue until a
later step takes effect (C-15 stays a BLOCKER). Business mappings follow the
rule of one IAM role per database capability and are created only after the
baseline validator passes.

## 11. Remaining blockers

- Network root cause not confirmed (section 5).
- Full business schema on DSQL: waits for B's parity migration and baseline
  runner and for the phase 0 P3 probes (definer, digest, DDL); the PostgreSQL
  migrations are never run on DSQL.
- `DSQL_RUNTIME_PROVIDER_ENABLED` and `DSQL_PRODUCTION_ENABLED` stay False; the
  security layer's engine guard refuses protected writes on DSQL (agent C).
- C-15 (revocation of open connections), AAD v2 write gate and alias activation
  stay closed.
- Long-running backend on DSQL: the env-variable credentials of
  `DsqlCredentialProvider` are not renewed inside a running process; a renewing
  credential source is a design item for B and C.
