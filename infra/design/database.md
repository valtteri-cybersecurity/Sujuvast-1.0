# Sujuvast 1.0 database architecture (DEPLOY-04, D1-R2)

Classification: internal, no secrets. Owner: agent D. Updated 2026-12-11.

Sources:
- source code at `ac6442e` (migrations v001–v022)
- agent A's branch `wip/sec-v1-04-lifecycle` (v023, v024; read with `git show`)
- branch `wip/profile-foundation` (v025)
- AWS documentation, checked on 2026-12-11

**Nothing has been tested on Aurora or DSQL.** Every "compatible" mark is based on
the documentation and on Aurora PostgreSQL running the PostgreSQL engine.

Decisions:
- Aurora PostgreSQL Serverless v2 (PostgreSQL 16.x, at least 16.3) is the database of 1.0.
- Aurora DSQL is NO-GO for 1.0.
- The PostgreSQL security architecture is not changed for cost reasons.

## 1. Compatibility matrix

Marks: ✅D compatible by documentation, ✅T tested in practice (none yet),
🟡 needs changes, ❌ not compatible, 🔍 to be verified in practice.

| Feature | Use | Aurora PostgreSQL Serverless v2 | Aurora DSQL |
| --- | --- | --- | --- |
| Migrations v001–v022 | DDL and version mark in one transaction, `LOCK TABLE` (v014, v017, v021) | ✅D, 🔍 run from the migrator function | ❌ one DDL per transaction, no `LOCK TABLE` |
| v023 account lifecycle | 6 indexes, `LOCK TABLE` | ✅D | ❌ |
| v024 activation functions | schema `carelog_definer`, 2 SECURITY DEFINER `LANGUAGE sql` functions, `clock_timestamp()`, REPEATABLE READ and SERIALIZABLE assumptions | ✅D; schema created by the master user 🔍 | 🔍/❌ |
| v025 customer profile | no special features | ✅D | 🟡 |
| Future migrations | same pattern | ✅D | ❌ without a separate series |
| SECURITY DEFINER | v013–v015, v018–v020, v022, v024 | ✅D (owner a NOLOGIN role; `rds_superuser` can create it) | 🔍 |
| Column privileges | `postgres_permissions.py`, every capability account | ✅D | 🔍 not documented |
| PostgreSQL roles | 2 + 9 login accounts (+2 in A's branch), NOLOGIN definer | ✅D; 🟡 `rds_iam` membership (section 2) | 🟡 `AWS IAM GRANT`, administrator `admin` |
| Triggers | 6 (note history, user tracking, `updated_at`) | ✅D | ❌ |
| Advisory locks | `pg_advisory_xact_lock` (`lock_user_administration`) | ✅D | ❌ |
| `FOR UPDATE` | 18 places | ✅D (pessimistic) | 🟡 optimistic, 40001 at commit |
| `LOCK TABLE` | migrations | ✅D | ❌ |
| Transaction isolation | READ COMMITTED; snapshot and 40001 logic (`session_service.py`, v024) | ✅D | 🟡 always Repeatable Read |
| Activation (agent A) | raw token as a bind parameter, `log_parameter_max_length=0` | 🟡 role-level setting may need superuser → cluster parameter group 🔍 | ❌ |
| Session proof check | session tables and digests | ✅D | 🟡 |
| Auth generation and account fences | append-only tables, fence versions, lock order | ✅D | 🟡/❌ lock order relies on waiting locks |
| Key management | KMS in the application, not in the database | ✅D | ✅D |
| Backup and restore | – | ✅D automated 1–35 days and PITR, free up to the cluster size; 🔍 restore test | ✅D AWS Backup, PITR billed |
| Collation | default | ✅D | 🟡 `C` only |
| Driver | psycopg 3 / libpq, `verify-full` | ✅D | ✅D |
| Network | private subnets, PrivateLink-only VPC | ✅D | not applicable (public IAM endpoint) |

## 2. Aurora IAM authentication

| Topic | Assessment |
| --- | --- |
| `rds_iam` membership | IAM sign-in needs `GRANT rds_iam TO <account>` for each of the 11–13 login accounts. |
| Conflict | `check_app_permissions` and the equivalent checks of agent A's branch refuse any role membership. Agent A decides on a strictly bounded exception: `handover-agent-a.md` section 1. Agent D does not implement it. |
| Alternative | Passwords in Secrets Manager: about 13 × 0.40 USD = 5.20 USD a month plus rotation. Not recommended. |
| Token lifecycle | SigV4-signed token created locally without a network call, valid for 15 minutes and checked only when the connection opens. `workload_credentials.py` needs more than 60 s left and at most 60 minutes of life. A new token per connection. |
| Lambda connection reuse | The code opens a connection per service call and does not keep it, which fits the auto-pause (open connections prevent it). The IAM connection rate stays low with reserved concurrency (10/5/2). |
| TLS | `verify-full` with the RDS eu-north-1 root bundle packaged in the function; its fingerprint is added to `PRODUCTION_APPROVED_ROOT_FINGERPRINTS` (agent A). File ownership in Lambda 🔍. |
| Pause and resume | Minimum 0 ACU, pause after 5 idle minutes, resume in up to 15 s. Lambda timeout 29 s, connect timeout 20 s. The first request after a pause is slow. |
| RDS Proxy | 0.018 USD per ACU-hour in eu-north-1; a possible minimum charge is unverified. It **prevents the auto-pause** (AWS documentation). Rejected. |
| Master user limits | The master user has `rds_superuser`, not superuser. It can create roles, the `carelog_definer` schema and the grants. Superuser-level role settings (`ALTER ROLE … SET log_parameter_max_length`) 🔍; the cluster parameter group is the fallback. The superuser assumptions of the test suite apply only to the disposable CI server. |
| Network | The cluster is reachable only from the Lambda security group, inside the PrivateLink-only VPC. The DNS Firewall allowlist contains the cluster endpoint name. |

## 3. Aurora DSQL: blockers (NO-GO for 1.0)

- Triggers (audit trail) are not supported.
- Advisory locks and table-level locks are not supported.
- SECURITY DEFINER and column privileges are unverified.
- Only one DDL statement is allowed per transaction.
- Concurrency control is optimistic.

Moving to DSQL needs a redesign of the security layer, which is not allowed for
cost reasons.

Transition plan (2.0 candidate):
1. Agent A redesigns the audit trail and the locks without triggers and advisory locks.
2. Agent B writes a separate DSQL migration series with 40001 retries.
3. Agent D runs a trial in the nonprod account with synthetic data.
4. Data is transferred.
5. Gates A, B and D approve the move.

## 4. Database dependencies of agent B

See `handover-agent-b.md`.
