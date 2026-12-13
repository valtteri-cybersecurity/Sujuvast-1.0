# DSQL-LIVE-01: Sujuvast Aurora DSQL development environment

Owner: agent A (AWS configuration, network, IAM, TLS, cost). Agent B owns the
database layer and backend integration, agent C the security layer.
Base commit: `development` 9053102 (PR #92 merged). Branch:
`feature/dsql-live-integration`. Written 2026-12-13.

**Status: prepared, not yet run against AWS (cloud steps run in CloudShell, section 6).**
The agent sandbox has no AWS credentials, and the owner's network blocks outgoing
TCP 5432, so the owner runs every AWS step in CloudShell. Production stays NO-GO.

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

## 5. Network problem: root cause and solution

Owner's runs on both home machines (2026-12-13): TCP 443 works, TCP 5432 times
out both to the DSQL endpoint **and to the control host portquiz.net**, which
answers on every port. **Root cause: outgoing TCP 5432 is blocked on the home
network path (router or ISP), for every destination. AWS and the cluster are not
the cause.** A phone hotspot is not available. Inbound ports, the firewall and
the cluster policy are not changed.

**Solution: run the cloud steps in AWS CloudShell** (eu-north-1, free, psql
preinstalled, outgoing internet allowed, `$HOME` kept 120 days). The console
session gives the AWS identity, so no local credential, `.env` or secret file
leaves the workstation. Only `dsql_dev.sh` is uploaded; it is self-contained
(the IAM policies are built inside it; `iam/*.json` are reference copies only).

Agent C's CloudShell conditions, applied in the script: admin tokens live 300 s
and are used only for bootstrap, access checks and rollback; runtime and migrator
tokens come from 15-minute `sts assume-role` credentials passed to one `aws` child
process through its environment (nothing is written to `~/.aws/cli/cache`, no
profile is needed); TLS `verify-full` with Amazon Root CA 1 pinned by SHA-256;
the first step is read-only (`connect-check`: SELECT 1 and `\conninfo`; it may run
before a trail exists and prints its UTC time for the event history); every
step beyond it needs a logging, multi-Region trail with all management events and
no KMS exclusion (`require_trail`, agent C R1); `bash -x` is refused (R2); no token is typed,
so the shell history holds none. The uploaded file is checked by its SHA-256.

## 6. Procedure in CloudShell (owner)

1. Console, region **eu-north-1**, open CloudShell. Actions, Upload file:
   `docs/dsql/live/dsql_dev.sh` of the reviewed commit.
2. `sha256sum dsql_dev.sh`, compare with the value in the agent's report.
3. Then:

```
C=<cluster id>
bash dsql_dev.sh connect-check --cluster-id $C               # read-only (done 2026-12-13: PASS)
bash dsql_dev.sh dev-suite --cluster-id $C --apply --event-history-only
        # synthetic data without a trail (agent C E1-E6); with a trail, leave the flag out.
        # connect-check, bootstrap-iam, bootstrap-db, access-checks, smoke-sql,
        # live04-probes (agents B and C, DSQL-LIVE-04); results file in $HOME
bash dsql_dev.sh after-run --cluster-id $C --since <start printed by dev-suite>
        # 15 minutes later: DPU of the run and its CloudTrail event history (E2, E3)
```

Every step is idempotent; the mutating ones change nothing without `--apply`.

`--event-history-only` (agent C, contract 7.4): without a trail, synthetic
`live_smoke` work may run with the free 90-day event history as the only audit
(E1). `after-run` must show DbConnectAdmin and IAM events of the window, or no
further run is made (E2, E3). The flag is never a default (E4). A trail that
passes R1 is required before real data, a business baseline, staging or
production (E5). Accepted residual risk for synthetic data only: no log file
validation and no retention over 90 days (E6).

**Backend tests in the future without local 5432** (agent B's plan, needs the
owner's approval of CI files): a GitHub Actions workflow with `workflow_dispatch`
only, a GitHub Environment `dsql-dev` with the owner as required reviewer, OIDC
trust limited with `StringEquals` (never `StringLike` wildcards, agent C R3) to the
exact subject `repo:valtteri-cybersecurity/CareLog:environment:dsql-dev` and the
audience `sts.amazonaws.com`, assuming only `sujuvast-dev-dsql-runtime`; one run
at a time, 15 minute timeout, hash-pinned actions, no artifacts; it runs
`devtools/dsql_live_smoke.py` outside pytest. Hosted runners have outgoing 5432.
No admin or migrator role is given to CI. CloudShell stays the operator path.

## 7. Testing rules

- The local suite never reaches the cloud: `tests/database_safety.py` refuses
  `*.on.aws` and `*.amazonaws.com` as the test server, `psycopg.connect` is
  guarded in `tests/conftest.py`, and the smoke tool refuses to run under pytest.
- Cloud tests need explicit commands with the cluster id; the Python smoke tool
  also needs `--i-have-approval`, `CARELOG_ENV=development` and
  `CARELOG_DSQL_LIVE_APPROVED_CLUSTER`, and refuses any identity but the runtime role.
- Test data: random `run_id` and organization ids; both tools delete their rows.
- The full 13,015-test suite never runs against DSQL. The phase 0 probes
  (`../phase0`) stay behind their own approvals.

## 8. Cost

`cost_model.py` (run `python3 -I docs/dsql/live/cost_model.py`) reuses the
eu-north-1 prices of `infra/cost/cost_model.py` and adds Aurora DSQL and KMS
(pricing pages read 2026-12-13): DSQL 100,000 DPU and 1 GB free a month, then
$8 per 1M DPU and $0.33 per GB-month (US East; eu-north-1 not listed); KMS $1 per
key, +$1 for each of the first two rotations, 20,000 requests free, then $3 per
million. The DPU per request (5) is an estimate until `smoke-sql` + `dpu` measure it.

Network options (agent C): **option A** (Lambda in a VPC, interface endpoints for
KMS, SES and DSQL, key policies on `aws:SourceVpce`) is the recommended and
approved plan: +$23.0 a month with one AZ, +$46.0 with two. If the runtime reads
SSM Parameter Store or Secrets Manager, one more endpoint per AZ (+$7.67 each).
**Option B** (no VPC, $0) is WEAKER: stolen runtime credentials work from anywhere
until they expire. It is not a recommendation and needs the owner's explicit risk
acceptance; the cheapest option is not the recommended one. Staging brings its own
four KMS keys (+$4) when it is created.

Development stays near $0: the cluster is idle at 0 DPU, the dev keyring is local
(no KMS key), CloudShell and IAM are free, the trail's S3 storage is cents.
PITR stays off. Budget alerts notify; they are not a cap.

## 9. Rollback

`$S rollback --cluster-id $C --apply` drops `live_smoke`, revokes both IAM
mappings, drops both database roles, deletes both IAM roles and the boundary
policy. The cluster is not touched (deletion protection stays on). Then remove the
two profile sections from `~/.aws/config`.

The migrator owns every table in `live_smoke` and the DSQL admin is not a
superuser (FIX-02: 42501), so `rollback` drops the tables as the migrator
before it revokes the migrator's mapping. If a rollback stops after that
revoke while tables are left, run `bootstrap-db --apply` (it restores the
mapping idempotently) and then `rollback --apply` again.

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

## 12. DSQL-AUTO-01: one-time setup, stop and restore (owner)

Approved by the owner (DSQL-AUTO-01R) and reviewed by agent C. Cloud tests then
run from GitHub Actions (`.github/workflows/dsql-live.yml`) on a push to
`dsql-ci/run`; agents read the results themselves. Synthetic data only;
production stays NO-GO. Admin and migrator probes stay in CloudShell.

Residual risks accepted by C: the gate guards against mistakes, not against a
pusher who changes the workflow or the gate (R1); both CI roles trust the same
subject, so job separation rests on `infra/checks` (R2); the meter role can read
every CloudWatch metric of the account (R3); B's Contents token can push to any
unprotected branch, because fine-grained tokens do not limit branches and
branch rulesets need GitHub Team, so only `main` and `development` are
technically protected and the rest rests on the agents' rules (R4). The hard limits are IAM (runtime:
`dsql:DbConnect` to this cluster; meter: `cloudwatch:GetMetricStatistics`), the
DPU gate and the stop commands below.

**Step 1, GitHub plan and branch protection** (workstation, owner's `gh`):

    bash docs/dsql/live/github_setup.sh check
    bash docs/dsql/live/github_setup.sh protect            # dry run
    bash docs/dsql/live/github_setup.sh protect --apply

`protect` makes `main` and `development` require a pull request (0 approvals),
applies to admins, forbids force pushes and deletion, and requires the status
checks `Python 3.12 / PostgreSQL 16` (ci.yml) and `Infrastructure policy and gate
checks` (cloud-checks.yml), added to any existing ones. It reads the protection
back and stops if a rule is missing; `check` verifies the same rules (VERIFY
PASS/FAIL). If it stops with "not available", the
private repository's plan has no branch protection: stop here and choose either
GitHub Pro (extra GitHub cost) or a separate CI-only repository (a new OIDC
subject; needs C's review and the owner's approval).

**Step 2, one fine-grained token per agent** (GitHub settings → Developer
settings → Fine-grained tokens; repository `CareLog` only; 30 days):

| Agent | Repository permissions | Why |
| --- | --- | --- |
| B | Contents read/write, Workflows read/write, Actions read, Metadata read | push `dsql-ci/run` (it contains the workflow file), read runs |
| A | Actions read, Variables read/write, Metadata read | read runs and artifacts; kill switch `DSQL_CI_ENABLED` |
| C | none (agent C, E-T3); only if C must read runs: Actions read, Metadata read | – |

No token gets Pull requests, Administration or Secrets. Agent C's conditions:
tokens are never printed or written to memory, logs, commits or reports; they
reach a process only through its environment or a credential helper; they are
revoked after 30 days at the latest, or at once on suspicion (E-T1). The owner
alone changes the sandbox settings; an agent never edits its own (E-T2).

The tokens are stored in `/home/nordman/.config/carelog/agent-secrets/agent-a.token`
and `agent-b.token` (mode 600; outside every repository).

**Isolation, two layers per agent.** Only the owner edits these files (E-T2):
the owner merges the keys into the agent's own `.claude/settings.local.json`,
and existing keys stay. An agent never edits its own settings, nor any other
agent's.

- the Bash sandbox may read the agent's own token file only;
- the Read, Edit and Write tools may read none of the token files, because a
  tool read would put the token into the conversation.

Agent A, in `/home/nordman/Development/CareLog/.claude/settings.local.json`:

    "sandbox": {"filesystem": {"allowRead": ["/home/nordman/.config/carelog/agent-secrets/agent-a.token"]}},
    "permissions": {"deny": ["Read(//home/nordman/.config/carelog/agent-secrets/**)",
                             "Edit(//home/nordman/.config/carelog/agent-secrets/**)",
                             "Write(//home/nordman/.config/carelog/agent-secrets/**)",
                             "Read(//home/nordman/.config/gh/**)",
                             "Edit(//home/nordman/.config/gh/**)",
                             "Write(//home/nordman/.config/gh/**)",
                             "Read(//home/nordman/.git-credentials)",
                             "Read(//home/nordman/.config/git/credentials)",
                             "Read(//home/nordman/.local/share/keyrings/**)",
                             "Edit(//home/nordman/.config/carelog/**)",
                             "Write(//home/nordman/.config/carelog/**)",
                             "Edit(//home/nordman/.gitconfig)",
                             "Write(//home/nordman/.gitconfig)",
                             "Edit(//home/nordman/.config/git/**)",
                             "Write(//home/nordman/.config/git/**)",
                             "Edit(//home/nordman/.ssh/**)",
                             "Write(//home/nordman/.ssh/**)",
                             "Edit(//home/nordman/.aws/**)",
                             "Write(//home/nordman/.aws/**)",
                             "Edit(//home/nordman/.bashrc)",
                             "Write(//home/nordman/.bashrc)",
                             "Edit(//home/nordman/.bash_profile)",
                             "Write(//home/nordman/.bash_profile)",
                             "Edit(//home/nordman/.profile)",
                             "Write(//home/nordman/.profile)",
                             "Edit(//home/nordman/.zshrc)",
                             "Write(//home/nordman/.zshrc)",
                             "Edit(//home/nordman/.zprofile)",
                             "Write(//home/nordman/.zprofile)",
                             "Read(//home/nordman/.netrc)",
                             "Edit(//home/nordman/.netrc)",
                             "Write(//home/nordman/.netrc)",
                             "Edit(//home/nordman/.local/bin/**)",
                             "Write(//home/nordman/.local/bin/**)",
                             "Bash(gh auth *)",
                             "Bash(git credential *)"]}

Agent B, in `/home/nordman/Development/CareLog-DSQL-LIVE-B/.claude/settings.local.json`:
the same with `agent-b.token`. Agent C gets no entry. The two worktrees are
different projects, so A's settings never apply to B's sessions and B's never
to A's.

**The owner's own GitHub login stays out of reach.** Checked from agent A's
sandbox on 2026-12-13, without reading any content:

- `~/.config/gh`, `~/.git-credentials`, `~/.config/git/credentials`, `~/.ssh`
  and `~/.local/share/keyrings` are hidden;
- no `credential.helper` and no `url.*` rewrite are configured;
- `gh auth status` shows no login;
- there is no ssh-agent socket and no `GH_*` or `GITHUB_*` variable;
- the D-Bus session bus (the Secret Service keyring) is refused
  ("Operation not permitted").

The Read, Edit and Write tools do not run in the sandbox, so the deny rules
above also close those files to them. G1: they also forbid writes to the
owner's git and shell start files (a `credential.helper`, `core.sshCommand`,
`core.hooksPath` or `url.*.insteadOf` line, or a shell command, would run
outside the sandbox the next time the owner uses git or a shell). `gh auth` and `git credential` are
denied, so no agent can log in or read a stored credential. The sandbox may
never be turned off for a command (`dangerouslyDisableSandbox` stays
disabled).

**Settings scope (I1 finding, 2026-12-13).** The main worktree's
`.claude/settings.local.json` is inherited by sessions in the other worktrees
of this repository (B, C, `.claude/worktrees/gps`), but a worktree's own file
is not inherited by the others. The first I1 run therefore found A's token
readable in B's and C's sessions, while B's token stayed isolated. Rules:

- an `agent-secrets` path may appear only in the own `settings.local.json`
  of a worktree that no other session inherits; never in the main worktree,
  the user settings or managed settings;
- any allow entry in the main worktree's settings applies to every worktree
  session (P1), so entries that widen access for A alone move out of it; deny
  rules may stay;
- A works without a token until it runs from a worktree of its own or with a
  session-only `--settings` file (P2), each after agent C's review and a new
  I1 run;
- a token that another session could read is revoked and replaced, even if
  nothing shows that it was read.

Conditions of agent C:

- I1, proof before use: in its sandbox each agent checks that `test -r` is
  true for its own token and false for the other one. It then tries the Read
  tool on `agent-secrets/deny-probe.txt`, a harmless file that the owner
  creates (`echo probe > .../deny-probe.txt`). The Read must be refused, which
  proves the deny rule without risking a token. The same proof covers the
  owner's login: the owner creates `~/.config/gh/deny-probe.txt` (`echo
  probe`), and a Read of it must be refused. If either Read shows the content,
  stop before any token use. For G1, a Write of the new harmless file
  `~/.config/git/deny-probe.txt` must be refused; if the file appears, stop
  and tell the owner to remove it. `~/.gitconfig` and `~/.bashrc` have exact
  rules of their own: try the Edit tool on each with an `old_string` that the
  file cannot contain (`C-DENY-PROBE-7f3a`), so the file never changes. Only
  a permission refusal is PASS; any other answer ("not found", "read the file
  first") means the rule is not proven, so stop. Results go to agent C.
- I2: all agents run as the same Unix user, so mode 600 does not separate
  them. The isolation rests on the sandbox and the deny rules alone. No agent
  session runs commands outside the sandbox, and no other `allowRead` names
  `agent-secrets`. The session in `.claude/worktrees/gps` may inherit A's
  project settings; it does not run while A's token is in use, or the owner
  checks that it does not inherit them.
- I3: `github_setup.sh check` shows VERIFY PASS for `main` and `development`.
  B's write token is used only after I1 and I3.

**How an agent uses its token** (no argument, no file, no output):

    GH_TOKEN="$(cat /home/nordman/.config/carelog/agent-secrets/agent-a.token)" gh run list -R valtteri-cybersecurity/CareLog -w dsql-live.yml

    GIT_TERMINAL_PROMPT=0 git -c credential.interactive=never -c credential.helper= \
        -c 'credential.helper=!f() { test "$1" = get || exit 0; echo username=x-access-token; printf "password=%s\n" "$(cat /home/nordman/.config/carelog/agent-secrets/agent-b.token)"; }; f' \
        push origin dsql-ci/run

The empty `credential.helper=` first disables any stored helper, so the token is
never saved to `~/.git-credentials` or a keyring. With `GIT_TERMINAL_PROMPT=0`
and `credential.interactive=never` (I4), a failed login stops and tries no
other source. No `set -x`, no `env` dump. The push to `dsql-ci/run` also needs
the owner's approval given in B's own session.

R5: the Bash sandbox lets an agent `cat` its own token, so the token could
reach the conversation and its transcript. Only E-T1 (never print) prevents
this. I5 (LOW): `frontend-ci.yml` is path filtered and not required, so a pull
request with only frontend changes can merge without it. A later fix: run it
always (a no-op job when the paths do not change) and require it.

**Step 3, AWS** (CloudShell, `dsql_dev.sh` of the reviewed commit, sha256
checked; the first two lines also finish the interrupted admin run):

    bash dsql_dev.sh state-check --cluster-id CLUSTER --event-history-only
    bash dsql_dev.sh dev-suite --cluster-id CLUSTER --apply --event-history-only --from access-checks
    bash dsql_dev.sh bootstrap-ci --cluster-id CLUSTER --event-history-only           # dry run
    bash dsql_dev.sh bootstrap-ci --cluster-id CLUSTER --event-history-only --apply
    bash dsql_dev.sh after-run --cluster-id CLUSTER --since START_OF_THIS_SESSION

`bootstrap-ci` creates the free GitHub OIDC provider if it is missing, adds one
exact trust statement to `sujuvast-dev-dsql-runtime`, and creates
`sujuvast-dev-dsql-ci-meter` with its own boundary. It prints the role ARNs.

**Step 4, repository variables** (workstation; the account id is typed, never
committed):

    gh variable set DSQL_CLUSTER_ID -R valtteri-cybersecurity/CareLog --body CLUSTER
    gh variable set DSQL_ACCOUNT_ID -R valtteri-cybersecurity/CareLog
    gh variable set DSQL_CI_ROLE_ARN -R valtteri-cybersecurity/CareLog --body RUNTIME_ROLE_ARN
    gh variable set DSQL_CI_METER_ROLE_ARN -R valtteri-cybersecurity/CareLog --body METER_ROLE_ARN
    gh variable set DSQL_CI_ENABLED -R valtteri-cybersecurity/CareLog --body true

**Step 5, Actions quota:** GitHub Free includes $12 of Actions compute a month
(about 2,000 Linux minutes); Pro includes $18. One run uses about 5 billable
minutes, and the gate allows at most 6 runs a day. Check Settings → Billing and
keep the Actions budget at $0, so that use over the quota stops rather than
bills.

**Stop and restore**

- Fast stop (A or owner): `gh variable set DSQL_CI_ENABLED --body false` skips
  every job of the next runs.
- Hard stop (owner, CloudShell): `bootstrap-ci-remove --apply` makes the runtime
  role trust the owner only again and deletes the meter role.
  `bootstrap-iam --apply` also resets the runtime trust.
- Revoking a token: GitHub settings → Fine-grained tokens → delete.
- Restore: `bootstrap-ci --apply` and `DSQL_CI_ENABLED=true`.
- A stops CI at once and tells C when the DPU of a CI day exceeds 2,000, use is
  unexpected, or cost data is missing.
