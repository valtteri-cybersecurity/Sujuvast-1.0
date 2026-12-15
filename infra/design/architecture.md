# Sujuvast 1.0 cloud architecture (D1-R2)

Classification: **internal design, publishable after review** (see section 12).
Owner: agent D (Cloud & Release). Branch `feature/cloud-release-v1`, based on
commit `9d6837a`. Updated 2026-12-11.

Status: **plan only.** No AWS resource exists. `infra/sst.config.ts` refuses
every stage in `app()` and `run()` (`infra/src/stages.ts`), and
`infra/checks/infra_checks.py` enforces the gate, the policy drafts and the
network rules.

## 1. Architecture decisions

| ID | Decision | Status |
| --- | --- | --- |
| ADR-01 | Region `eu-north-1`. CloudFront certificates in `us-east-1`. | Accepted |
| ADR-02 | Four AWS accounts: management (billing and break-glass user only), nonprod (development and test), demo and prod. People sign in through IAM Identity Center with MFA. | Accepted |
| ADR-03 | Two stacks. The human-run **foundation** stack owns keys, key policies, IAM roles, the permissions boundary, VPC, Aurora, the parameter group, interface endpoints, DNS Firewall, ACM, DNS, the HTTP API with its invoke permissions, the key rotation state machine and the SST bootstrap. CI owns only the **application** stack: code and configuration of four application functions, API routes and stage settings, the static site. | Accepted |
| ADR-04 | Lambda python3.12 on arm64, zip built in CI (`--platform manylinux2014_aarch64 --only-binary=:all:`), defined with `aws.lambda.Function`. | Accepted |
| ADR-05 | Three API functions with separate roles: `api-business`, `api-identity`, `api-activation` (section 5). | Accepted, waiting for agent A's function–capability matrix |
| ADR-06 | Database: Aurora PostgreSQL Serverless v2, minimum 0 ACU. Aurora DSQL is NO-GO for 1.0 (`database.md`). | Accepted |
| ADR-07 | **Full PrivateLink.** KMS and SES (`email` API) interface endpoints, private DNS, one endpoint AZ to start, two AZs possible later. Private Lambda and database subnets in two AZs. No internet gateway, no NAT gateway, no IPv6 egress route. | **Accepted by the user** |
| ADR-08 | Every Lambda function runs in the VPC, including the envelope verifiers. A function outside a VPC has unrestricted internet egress. | Accepted |
| ADR-09 | Key rotation is orchestrated by Step Functions (outside the VPC): key-maintenance and the verifiers are separate steps. No Lambda interface endpoint is needed (it would cost 7.67 USD a month). | Accepted |
| ADR-10 | KMS and SES use is bound to the stage VPC with `aws:SourceVpc` in the key policies and the runtime policies. The VPC is permanent and free, so on-demand stages and endpoint replacement do not break key policies. The endpoint-specific restriction stays in the endpoint policies. | Accepted |
| ADR-11 | Route 53 Resolver DNS Firewall in every workload VPC: allowlist of the names the functions need, every other name blocked (NXDOMAIN). | Accepted |
| ADR-12 | Key administration: key-admin role (Identity Center permission set only), independent break-glass role (sealed management-account user with hardware MFA), foundation operator with read-only key access. No administrator can use a key (section 7). | Accepted, proven in G1 |
| ADR-13 | Database master password managed by RDS in Secrets Manager (0.40 USD a month). Never in SST state, never readable by CI. | Accepted |
| ADR-14 | Development: local PostgreSQL and bounded AWS integration tests (option E), an on-demand AWS development stage (option D) for full-stack tests. Budget 15 USD a month. Production budget 30 USD a month. | Accepted |
| ADR-R1 | **Rejected:** dual-stack IPv6 with an egress-only internet gateway. It opens an egress route to the whole IPv6 internet and removes the endpoint policy layer. | Rejected 2026-12-11 |
| ADR-R2 | **Rejected:** hybrid models (endpoints for KMS only, internet egress for SES, or NAT for a subset). Any internet route defeats the egress control. | Rejected 2026-12-11 |
| ADR-15 | CI cannot run functions outside the VPC: deploy roles deny `CreateFunction` and `UpdateFunctionConfiguration` unless VPC, private subnets and the Lambda security group match; the baseline SCP denies Lambda without a VPC and the creation of internet gateways, NAT, egress-only gateways, peering and transit attachments. | Accepted |
| ADR-16 | Operator path (open, decide before G1): the database has no ingress and Data API is off. Bootstrap (roles, `rds_iam`, `carelog_definer`), migrations, restore tests and Aurora integration tests run from a bootstrap/test-runner Lambda in the VPC, invoked by a person; Data API may be enabled only for the bootstrap window. | Proposed |
| ADR-R3 | **Rejected:** RDS Proxy. It keeps a connection open and prevents the Aurora auto-pause. | Rejected |

## 2. Architecture

```
browser -HTTPS-> CloudFront (sujuvast.fi) -OAC-> S3 (React build, private, versioned)
browser -HTTPS-> HTTP API (api.sujuvast.fi, route throttling, execute-api endpoint disabled)
                  |- authentication, MFA, lifecycle and invitation routes -> api-identity
                  |- activation routes                                     -> api-activation
                  `- every other route                                     -> api-business
EventBridge Scheduler (daily)       -> scheduled-cleanup
Step Functions key-rotation (human) -> key-maintenance -> envelope-verifier-{business-field,authenticator-seed}
Human-run foundation gate            -> migrator

VPC (2 AZ, private subnets only; no IGW, no NAT, no IPv6 route)
  Lambda ENIs -> Aurora (5432)
  Lambda ENIs -> KMS endpoint, SES endpoint (443, one AZ, private DNS)
  Route 53 Resolver -> DNS Firewall (allowlist, block everything else)
```

Usage limits: `config/environments.json` (`apiThrottle`, `functionConcurrency`,
`auroraMaxAcu`, `network`), enforced by the checker. Lambda timeout 29 s, memory
1024 MB, no provisioned concurrency and no keep-alive calls.

### 2.1 FastAPI on Lambda

The lifespan check runs on every cold start. The ASGI adapter is a change request
to agents A and B: a handler that takes the client address from
`requestContext.http.sourceIp`, sets the `https` scheme for the API Gateway v2
payload only and drops incoming `X-Forwarded-*` headers. A connection is opened per
service call with a new IAM token, which fits the Aurora auto-pause. Resume takes
up to 15 s, so the connect timeout is 20 s. Development and test run with
`CARELOG_ENV=staging`, because Lambda refuses `development` and `test`.

## 3. Environments

| | Local | Development | Test | Demo | Production |
| --- | --- | --- | --- | --- | --- |
| Account | – | nonprod | nonprod | demo | prod |
| CARELOG_ENV | development | staging | staging | – | production |
| Database | Docker PostgreSQL 16 | own cluster, on demand | short-lived | none | own cluster, deletion protection |
| KMS | development keyring | 2 CMKs | 2 own CMKs (stage-bound key policies) | none | 2 CMKs |
| Network | – | PrivateLink, 1 endpoint AZ | same | none (static) | same |
| Logs | – | 7 days | 3 days | no log groups | 30 days |
| Throttle rate/burst | – | 5/10 | 5/10 | – | 10/20 |
| Aurora max ACU | – | 1 | 1 | – | 2 |
| Budget alert / month | – | 15 USD | 10 USD | 2 USD | 30 USD |
| Deploy | – | `workflow_dispatch`, environment nonprod, branch `development` | same | `workflow_dispatch`, demo, `main` | `workflow_dispatch`, production, `main`, manual approval |

Layers that stop the credentials of one environment from changing another: separate
accounts; the `app()` gate with placeholder accounts in D1; the provider
`allowedAccountIds` (which does not cover the SST bootstrap, so the bootstrap is a
human step); OIDC trust bound to owner and repository ids, environment, workflow
file and branch; the application's own production start gate; the baseline SCP.

The demo is static and in its own account. Requirement for agent C: the demo build
uses its own mode (`vite build --mode demo`), and the production build test for demo
markers (`productionBuild.test.ts`) stays a required CI gate.

## 4. Network and DNS isolation

| Control | Design |
| --- | --- |
| Subnets | Private subnets in two AZs for Lambda and Aurora. No public subnet, no internet gateway, no NAT gateway, no egress-only gateway, no IPv6 CIDR. |
| Security groups | Lambda SG: egress TCP 5432 to the Aurora SG and TCP 443 to the endpoint SG only. Aurora SG: ingress 5432 from the Lambda SG only, no egress. Endpoint SG: ingress 443 from the Lambda SG only. |
| Interface endpoints | `com.amazonaws.eu-north-1.kms` and the SES API endpoint (`email`; the exact service name in eu-north-1 is checked in G1), private DNS on. Endpoint policies `iam/endpoint-kms.json` and `iam/endpoint-ses.json` allow only the named roles of this account, the two keys and the SES identity with the fixed sender. |
| KMS binding | Key policies allow use only with `aws:SourceVpc` = the stage VPC and deny every crypto call from elsewhere. Runtime policies repeat the condition; endpoint policies restrict roles, keys and the SES identity and configuration set. |
| Aurora | No public address, `rds.force_ssl=1`, storage encryption, Data API off, IAM authentication, parameter group from section 8. |
| DNS exfiltration | Without an internet route, DNS is the remaining covert channel: the VPC resolver resolves public names recursively, so a compromised function can encode data in queries to a domain the attacker controls. Control: Route 53 Resolver DNS Firewall associated with every workload VPC, rule group with one ALLOW list (exact FQDNs only: the KMS and SES endpoint names, the Aurora cluster and instance endpoint names and the names the SDK needs; fail-closed mode, CNAME chains and rule group association protection verified in G1) and a final BLOCK rule for `*` that answers NXDOMAIN. Query logging to CloudWatch with 30-day retention for production, alarms on blocked queries. |
| Residual DNS risk | Names on the allowlist under AWS domains cannot be controlled by an attacker. The firewall does not inspect the query content of allowed names; this is accepted. |
| What PrivateLink does not solve | Malicious application code can still misuse the keys, database accounts and the SES identity of its own role within the allowed calls (for example sending data by email to an attacker address, or exfiltrating through an allowed API response to the browser). Controls: role separation, SES recipient rate limits in the application (agent A), SES sending quota and alarms, code review and the release gates. |

### 4.1 One-AZ endpoints: availability risk and move to two AZs

- **Risk.** The endpoint ENIs of KMS and SES live in one AZ. If that AZ fails, functions in the other AZ cannot reach KMS or SES. Sign-in with MFA (seed decryption), MFA enrolment and every account email stop. Business routes that do not decrypt fields keep working, as long as Aurora is reachable. The single Aurora Serverless v2 writer is also one AZ: Aurora replaces a failed instance in another AZ, which takes minutes.
- **Acceptance for 1.0.** A personal-use release with one user accepts an AZ outage of up to a few hours (RTO 4 h). Cost of the second AZ: +15.33 USD a month.
- **Move to two AZs.** Add the second private subnet to each endpoint (`ModifyVpcEndpoint` with an added subnet). The endpoint id stays the same, so the `aws:SourceVpce` bindings, endpoint policies and security groups do not change. Private DNS then returns ENIs in both AZs. The change is non-disruptive and is made by the foundation stack (`endpointAzCount: 2`).
- **Triggers.** A paying customer or a second user who depends on sign-in, an AZ incident that affected sign-in, or an availability target above 99.5 %.

## 5. Workload identities

Drafts in `infra/iam/` (25 files). Every file is pinned by the SHA-256 of its
canonical JSON in the checker, so any change needs a reviewed change of the pin.
Semantic rules and 124 self-tests cover the drafts. The checker is a tripwire: IAM
Access Analyzer (`validate-policy`, `check-no-new-access`) and the policy simulator
confirm the AWS behaviour in G1.

| Identity | Database accounts | KMS (through the endpoint only) | Other |
| --- | --- | --- | --- |
| `api-business` | `carelog_app` | business-field: GenerateDataKey, Decrypt | – |
| `api-identity` | `carelog_auth`, `_auth_state`, `_credential`, `_identity`, `_rate_limit`, `_mfa` | authenticator-seed: GenerateDataKey, Decrypt | `ses:SendEmail` through the SES endpoint, sender `no-reply@` only |
| `api-activation` | `carelog_activation` | – | – |
| `envelope-verifier-business-field` | – | business-field: Decrypt | in the VPC, no database |
| `envelope-verifier-authenticator-seed` | – | authenticator-seed: Decrypt | in the VPC, no database |
| `key-maintenance` | `carelog_mfa_maintenance` | ReEncrypt on the same key and purpose | – |
| `migrator` | `carelog_migrator` | – | – |
| `scheduled-cleanup` | `carelog_auth_maintenance`, `_rate_limit_maintenance`, `_mfa_maintenance` | – | – |
| `key-rotation-orchestrator` (Step Functions) | – | – | invokes only key-maintenance and the two verifiers |
| `github-deploy-{nonprod,production}` | – | none (explicit deny) | code and configuration of the four application functions and their log groups, `PassRole` to Lambda only for the four pre-created roles, no `AddPermission`, no deletion in production |
| `sujuvast-key-admin` | – | none | creates and manages keys (section 7) |
| `sujuvast-key-breakglass` | – | none | key policy repair, disable and deletion |
| Foundation operator (person) | master (Secrets Manager) | read only | runs the foundation stack, the migrator and the key rotation |

The permissions boundary binds the migrator account to the migrator role,
ReEncrypt to key-maintenance, email to api-identity and Lambda invocation to the
rotation orchestrator. It denies every ReEncrypt to another key, KMS use without
the `app=CareLog` context, DSQL, and network interface calls from function code.

**Residual risk.** CI can update the code and configuration of the four
application functions and switch between their four roles. Malicious code can then
use at run time the seed key and the identity accounts, the business-field key and
`carelog_app`, the activation account, the web bucket, API routes, throttling and
reserved concurrency. Mitigations: production deploys only from `main`, OIDC bound
to workflow and environment, manual approval, CODEOWNERS for `infra/` (proposed,
section 10), and the migrator, key maintenance and verifiers stay behind the
foundation gate.

## 6. Activation and envelope verification

- **Agent A's `activation` capability** (migration v024): a database account with reads and EXECUTE on three SECURITY DEFINER functions. Raw tokens travel as bind parameters. Infrastructure: own function `api-activation` and role, only `rds-db:connect` as `carelog_activation`, no KMS and no SES, database logging per section 8.
- **SEC-11 envelope verifiers**: one function per key purpose, Decrypt only, in the VPC, no database, invoked only by the key rotation state machine. The verifier result (pass or fail) is the only output.

## 7. Key administration and break-glass (N-02)

| Element | Design |
| --- | --- |
| Key creation | The foundation operator assumes `sujuvast-key-admin` (trust: only the `AWSReservedSSO_SujuvastKeyAdmin_*` permission set role of the same account) and creates the keys with the reviewed key policy. The policy grants `kms:PutKeyPolicy` to the creator, so the lockout safety check passes without the bypass flag. `CreateKey` and `TagResource` require both the `sujuvast:stage` and `sujuvast:purpose` tags. |
| MFA | Enforced by Identity Center for the permission set session. `aws:MultiFactorAuthPresent` is not used for federated sessions. |
| Key admin rights | Describe, get and put the key policy, enable rotation, tags, cancel deletion, enable a key. No crypto operation (identity policy deny and key policy deny). |
| Break-glass | `sujuvast-key-breakglass` in each workload account, trusted only by the IAM user `sujuvast-breakglass` in the management account (console only, no access keys, hardware MFA, credentials sealed offline, MFA age under 15 minutes). It works when Identity Center is unavailable or misconfigured. It has the key admin rights and, alone, may disable a key or schedule its deletion. No crypto. Every assume triggers an EventBridge alarm on the CloudTrail `AssumeRole` event. |
| Detection | EventBridge alarms on `PutKeyPolicy`, `CreateGrant`, role trust changes, privileged function updates and every break-glass `AssumeRole`. The management user's policy (`admin-breakglass-user.json`) allows only `sts:AssumeRole` on the break-glass roles with MFA and denies access keys; two hardware keys are registered. `OrganizationAccountAccessRole` is removed or restricted in G0. The claim "no administrator can use a key" holds for direct calls; an administrator can still rewrite a key policy, which the alarms and the two-role separation cover. |
| Foundation read | The foundation operator's permission set role reads key metadata and policy only (`${FoundationOperatorRoleArn}` placeholder, set in G1). |
| SCP | Two pinned files. `scp-workload-baseline.json` (G0): approved regions, no IAM users or access keys, audit trail protected, no internet paths (IGW, NAT, egress-only, peering, transit), no Lambda without a VPC, role deletion and trust changes of the key roles only by break-glass, key and database deletion only by break-glass. `scp-key-administration.json` (phase 2, attached after the G1 bootstrap): protects the role policies. Repair after phase 2 means detaching this SCP from the management account. |
| Lockout | If both roles are lost, AWS Support is the only recovery. The SCP protection and the two independent paths make this unlikely. A yearly break-glass drill in the nonprod account is part of G4. |
| Proof | G1 proves in the nonprod account: key creation by the key admin, policy repair by break-glass with Identity Center access removed, the SCP effect, and that no administrator can call Decrypt. |

## 8. Logging, privacy and recovery

- Aurora parameter group: `log_parameter_max_length=0`, `log_parameter_max_length_on_error=0`, `log_statement=none`, `log_min_duration_statement=-1`, no `auto_explain`, no pgaudit, no Performance Insights in 1.0. Log export at error level only.
- API Gateway access log: `requestId`, `routeKey`, `status`, `latency`; no path, query string or headers. CloudFront logging off.
- CloudWatch retention above 0 on every stage that has log groups. DNS Firewall query logs 30 days in production.
- Recovery: RPO 5 min (PITR), RTO 4 h. Automated backups 7 days in production, final snapshot, deletion protection. Keys are single-region: their loss means data loss, so deletion is break-glass only, the window is 30 days and key disable or deletion events raise alarms. Web and state buckets versioned. Restore tested in the nonprod account before production. CloudTrail management events (first trail free), IAM Access Analyzer (free); GuardDuty decided later for cost.

## 9. Email (R-26)

All email-sending endpoints run in `api-identity`, the only role with `ses:SendEmail`:
the authentication and lifecycle routes and the invitation-creating routes
(`POST /api/v1/organization/invitations` and the platform invitation route of
agent A's branch). Route keys are fixed in the HTTP API (foundation). Controls: SES
sandbox in nonprod (verified recipients only), production access with a low daily
quota, a configuration set that sends bounce and complaint events to CloudWatch
alarms, the sender fixed by policy, and per-recipient and per-account rate limits
in the application (agent A). Agent A confirms the routing.

## 10. CI/CD and supply chain

Current state: `cloud-checks.yml` runs the local checks only. It has no path filter
(so it can be a required check), reads only `contents`, has no AWS credentials, no
OIDC token and no environment, and installs its single dependency (PyYAML 6.0.2)
with `--require-hashes --only-binary=:all:`. The checkout action is pinned to
`3d3c42e5aac5ba805825da76410c181273ba90b1`, verified on 2026-12-11 as tag v7.0.1.

Checker rules for every workflow and local composite action (N-08): no direct
deployment tool in `run` steps (sst, pulumi, terraform, tofu, terragrunt, cdk,
cdktf, aws, awscli, sam, serverless, cloudformation, deploy), an action allowlist
(`actions/checkout`, `setup-python`, `setup-node`, `cache`, `upload-artifact`,
`download-artifact`), no reusable workflows, no `secrets: inherit`, no secret other
than `GITHUB_TOKEN`, no `id-token`, no `environment`, no AWS credential variable,
SHA pins for the workflows owned by agent D. Indirect paths (npm scripts, shell
scripts) are not visible to the checker; in D1 the effective control is that no
workflow can obtain AWS credentials and no AWS account exists.

Gate integrity (N-07): SHA-256 pins of `src/stages.ts` and `sst.config.ts`, no
second `src/stages.*`, and no `prototype`, `eval(`, `Function(`, `globalThis`,
`Reflect.`, `Object.defineProperty` or `__proto__` in the infrastructure sources.

Proposed (shared files, needs coordination): `.github/CODEOWNERS` with
`/infra/ @valtteri-cybersecurity` and `/.github/workflows/ @valtteri-cybersecurity`,
branch protection with `Cloud checks` as a required check. The shared workflows
`ci.yml` use unpinned `@v7` tags (information for their owner).

D2 target pipeline:

| Stage | Trigger | AWS |
| --- | --- | --- |
| Python unit and PostgreSQL integration tests (`ci.yml`) | PR, push | No |
| Frontend tests, build, demo marker test (`frontend-ci.yml`) | PR, push | No |
| IaC: `tsc` (modules and full config), `infra_checks.py`, Access Analyzer `validate-policy` | PR, push | No |
| Dependencies: `pip-audit`, `npm audit` | PR, push | No |
| Release candidate: Lambda zip and frontend build, SHA-256, artefacts | `workflow_dispatch` | No |
| Nonprod application deploy (`cloud-deploy.yml`) | `workflow_dispatch`, environment nonprod, branch `development` | OIDC, `github-deploy-nonprod` |
| Production application deploy | `workflow_dispatch`, environment production, `main`, manual approval | OIDC, `github-deploy-production` |
| Foundation | never in CI; a person with Identity Center MFA from a reviewed commit | Identity Center |
| Rollback | the previous release candidate (same SHA) again; database PITR to a new cluster | as deploy |

The OIDC subject is customised to `repository_owner_id`, `repository_id`,
`environment` and `job_workflow_ref` (set in D2 by the user). The single-user
approval model is open: required reviewers do not allow self-approval, so a wait
timer or a second GitHub account is needed (R-19).

## 11. Approval gates for cloud resources

| Gate | Conditions | Approvers |
| --- | --- | --- |
| G0 – accounts | Organizations, Identity Center, baseline SCP (without the role protection statement), budget alerts, break-glass user with hardware MFA in the management account | user |
| G1 – nonprod foundation | Agent A: `rds_iam` exception, key policies, network and DNS allowlist approved; SES API endpoint confirmed in eu-north-1; Access Analyzer clean; key admin and break-glass proven; synthetic data only | A + D + user |
| G2 – nonprod application | ASGI handler (A/B), migrator (B), checks green, `development` added to `DEPLOY_ALLOWED_STAGES` with a reviewed commit and a new gate pin | A + B + D |
| G3 – demo | Agent C: demo build separated; demo deploy policy drafted | C + D |
| G4 – production foundation | Restore test in nonprod, recovery alarms, break-glass drill, all four agent gates | A + B + C + D + user |
| G5 – production application | Manual approval in the GitHub environment, release candidate SHA-256 | user |

D2 order: (1) decisions of agents A and B; (2) G0; (3) Node.js available: `npm ci`,
lockfile, `npm run typecheck:modules`, then the foundation stack draft and its
checks; (4) G1; (5) G2; (6) G3; (7) G4 and G5.

## 12. Document classification and publication (R-10)

Repository visibility is unverified and treated as public.

| Document | Content | Classification | Publish |
| --- | --- | --- | --- |
| `architecture.md` | decisions, controls, role names, repository slug, open items in general terms | internal, no secrets | yes, after the user's approval |
| `cost.md` | prices and model | public | yes |
| `database.md` | compatibility analysis | internal, no secrets | yes, after the user's approval |
| `threat-model.md` | threats, open risks and their status: a roadmap for an attacker while risks are open | **confidential** | **no**: keep local (like `docs/security/`) until every High risk is closed or the repository is confirmed private |
| `handover-agent-a.md`, `handover-agent-b.md` | work requests with open security gaps | **confidential** | **no**: keep local, deliver directly |

None of the documents contains secrets, account ids or credentials (checked by the
secret scan of the checker).
