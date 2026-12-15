# Sujuvast 1.0 cost model (CLOUD-COST-01, D1-R2)

Classification: public. Owner: agent D. Updated 2026-12-11.
Model: `infra/cost/cost_model.py`. It runs without network access, and every
formula and assumption is in the code.

## 1. Price source

Prices come from the **AWS Price List API** for region **eu-north-1**. The offer
files were published between 2026-11-04 and 2026-12-11 and read on 2026-12-11.
All amounts are USD **without VAT**. Finnish VAT is 25.5 %.

| Item | eu-north-1 | Price list usage type |
| --- | --- | --- |
| Aurora Serverless v2 (PostgreSQL, Standard) | 0.14 per ACU-hour | EUN1-Aurora:ServerlessV2Usage |
| Aurora storage / I/O / extra backup | 0.11 per GB-month / 0.21 per million / 0.02 per GB-month | EUN1-Aurora:StorageUsage, StorageIOUsage, BackupUsage |
| RDS Proxy (Serverless v2), rejected | 0.018 per ACU-hour | EUN1-RDS:Proxy-ASv2-Usage |
| Interface endpoint (PrivateLink) | 0.0105 per hour and AZ + 0.01 per GB | EUN1-VpcEndpoint-Hours, -Bytes |
| DNS Firewall | 0.60 per million queries + 0.0005 per domain-month | EUN1-DNS-FirewallQueries, DNS-FirewallDomainName |
| Lambda arm64 | 0.0000133334 per GB-s + 0.20 per million | EUN1-Lambda-GB-Second-ARM, Request-ARM |
| HTTP API | 1.06 per million (first 300 million) | EUN1-ApiGatewayHttpRequest |
| KMS | 1 per key version-month, 0.03 per 10,000 requests, 20,000 free | eu-north-1-KMS-Keys, -Requests |
| SES | 0.10 per 1,000 recipients | EUN1-Recipients |
| CloudWatch Logs | 0.54 per GB ingested, 0.028 per GB-month | EUN1-DataProcessing-Bytes, TimedStorage-ByteHrs |
| CloudWatch alarm | 0.10 per month (10 free) | EUN1-CW:AlarmMonitorUsage |
| Secrets Manager | 0.40 per secret-month | EUN1-AWSSecretsManager-Secrets |
| Route 53 hosted zone | 0.50 per month (global) | HostedZone |
| Internet egress | 0.09 per GB (100 GB a month free, global) | EUN1-DataTransfer-Out-Bytes |

**Open:**
- No price was read for S3 Standard (first 50 TB), CloudFront or Step Functions state transitions. Usage stays inside the always-free allowances. us-east-1 prices are not presented as Stockholm prices.
- The domain registration fee depends on the registrar.

**Not counted:**
- the existing hosted zone `sujuvast.fi` (0.50, already paid)
- the SST state bucket and parameters (below one cent)
- KMS rotations: +1 per key and rotation; AWS bills the first two rotations, to be verified

## 2. Usage assumptions per active user and month

- 2,000 API requests, Lambda 0.2 s at 1 GB, 30 Aurora I/Os per request, 3 DNS queries per request
- 100 KMS calls (today the MFA seed only: about 60 sign-ins)
- 2 KB of log per request, 5 emails, 50 KB of egress per request, 20 MB of data
- 10 names on the DNS allowlist
- Aurora active hours:
  - 1 user: 44 sessions × (10 min + 5 min pause delay) = 11 h at 0.5 ACU
  - 10 users: 176 h at 0.5 ACU
  - 100 users: 360 h at 0.75 ACU

## 3. Comparison (USD a month, without VAT)

| Option | 0 users | 1 | 10 | 100 | Status |
| --- | --- | --- | --- | --- | --- |
| **A** Aurora + PrivateLink, 1 endpoint AZ | 17.85 | 18.63 | 30.35 | 57.65 | **production (ADR-07)** |
| **B** Aurora + PrivateLink, 2 endpoint AZs | 33.18 | 33.96 | 45.68 | 72.98 | later option (`architecture.md` 4.1) |
| C Aurora + dual-stack IPv6 + egress-only gateway | 2.51 | 3.30 | 15.02 | 42.32 | **rejected** (ADR-R1) |
| **D** AWS development stage on demand (60 h a month) | 3.30 | 4.09 | 7.69 | 11.50 | development, full-stack tests |
| **E** local PostgreSQL + AWS integration tests 4 × 2 h a month | 2.73 | 2.73 | 2.73 | 2.73 | **development default** |

Fixed part of A: endpoints 15.33, keys 2.00, master secret 0.40, storage 0.11,
DNS Firewall below 0.01. For D and E the user count means the developer and test
load.

**With VAT:**
- Production A: 22.40 with 0 users, 23.39 with 1 user, 38.09 with 10 users, 72.35 with 100 users.
- Development E: 3.43. Development D: 5.13.

## 4. Estimate, budget alert and technical limit

| Concept | Implementation | Does it stop spending? |
| --- | --- | --- |
| Cost estimate | `cost_model.py` | No |
| Budget alert | AWS Budgets: development 15 USD, production 30 USD; alerts at 80 % actual and 100 % forecast; data delayed by hours | **No.** A budget action can attach a deny policy to the CI roles, but existing resources keep billing. |
| Technical limit | API throttling, reserved concurrency, Aurora max ACU, log retention, scheduler frequency, SES quota (`environments.json`, enforced by the checker) | Bounds the **variable** costs only. Fixed costs end only when resources are removed. |

Two endpoint AZs (option B) cost 41.64 USD with VAT at 0 users, above the 30 USD production budget; moving to two AZs needs a budget decision. An always-on development stage (option A pricing) exceeds 15 USD; use D or E.

**Budget check:**
- Production: 1 user costs 23.39 USD with VAT, which is 78 % of 30 USD, just below the 80 % alert. 10 users (38.09) exceed the budget; raising it needs a separate decision.
- Development: E and D fit 15 USD with a wide margin.

**Worst case:** throttled traffic of 10 requests per second keeps Aurora awake at up to 2 ACU. That is about 204 USD a month, and the budget alert does not prevent it. Mitigations: refuse unauthenticated requests before any database call where possible, and alarm on ACU-hours and invocations (D2).
