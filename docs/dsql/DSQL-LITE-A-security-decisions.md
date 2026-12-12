# DSQL-LITE Security decisions (agent A, dsql/security)

Durable security decisions for the DSQL-LITE work. Base: development 501d2e0.
Owners: A = Security, B = Backend (dsql/backend), D = Cloud (dsql/cloud).
No secrets here. Details of each change are in its commit message.

## 1. Adapter security contract v1.1 (A -> B, implemented by B)

- C1 Engine: `CARELOG_DB_ENGINE = postgres | dsql`, default postgres, any other
  value refused. `get_database_engine()` reads the same checked settings as
  `get_postgres_connection`; no cache, no override, no default.
- C2 TLS: on dsql or auth mode iam-token, in every runtime mode: verify-full,
  pinned root file, TLS 1.2+, gssencmode=disable; no fallback.
- C3 Credentials: one token per connection attempt, never kept; dsql lifetime
  <= 15 min; the token only as the password keyword; fixed error texts.
- C4 Runtime signs DbConnect only. The admin signer and admin/baseline modules
  are outside the import closure of the runtime entry points (static test).
- C5 Retry only a certain rollback (40001 incl. OC000/OC001, 40P01) from BEGIN
  on a new connection; an uncertain COMMIT is "unknown", never retried; side
  effects only after a confirmed commit. Applies to run_protected_transaction,
  session_service._run_transaction and postgres_rate_limit_store (its COMMIT
  outside the budget is a recorded exception).
- C6 Engine guard (A): at the entry of the three runners, an explicit check of
  the verified engine; dsql without an approved compensation for C-09/C-12/C-13
  (after TO-01/TO-02), or an unreadable engine, is the fixed unavailable error.
  Waits for the common base with B's helper. `DSQL_RUNTIME_PROVIDER_ENABLED`
  stays False until this guard is in.
- C7 Server-side binding only. C8 no driver/query/parameter text in logs or
  errors. C9 one DB role per capability, 1:1 IAM role, no SET ROLE at runtime.
  C10 A owns the token-transport profile (L5) and the validators (L6).
- Token provider: botocore signer, hash-pinned (user approved). Reviewed GO
  (b479cf8).
- N1: business writes on run_protected_transaction; section 8 of
  test_http_outcome_model_attacks.py rewritten to that contract (A option B).

## 2. F-R04 (offline, dsql/security)

Done: system-column privilege checks (15c03be); provisioning grant takes the
platform guard before the account fence (5004809); F3 key check before the
code judgement and lifecycle-token limiter before the process read at
enrollment start and completion (6eaf722); no account may EXECUTE a SECURITY
DEFINER function outside carelog_definer.

Migration: v026 reserved for F-R04 (v025 = PROFILE). Prepared offline only,
unregistered until targeted tests, independent review and the user's
registration approval. PostgreSQL keeps the NOLOGIN definer owner; the DSQL
LOGIN-owner-without-IAM-mapping model waits for DF-03/DF-05.

Behind an approval gate: registration, RUNTIME matrix switch, legacy removal,
install.sh changes.

## 3. Runtime

`carelog/security/local_runtime.py` (489c3cd): opt-in local runtime for
development and test (`CARELOG_LOCAL_RUNTIME=enabled`, accounts
`carelog_<capability>`, passwords `CARELOG_<CAPABILITY>_DB_PASSWORD`), every
account checked on its own connection at start. Production and staging never
build it; their runtime routes stay 503. Activation steps stay 503 on the
registered chain until F-R04 is registered.

## 4. C-15

BLOCKER. Primary path if RV-01..RV-10 show H1: one runbook of IAM deny,
AWS IAM REVOKE, SQL REVOKE of all privileges and memberships, REVOKE schema
USAGE, platform_guard kill switch. Window bound is a hypothesis until RV-*.
No customer managed KMS key in zero-cost testing. Token expiry, closing
application connections or blocking HTTP never stop an open SQL connection.

## 5. Probe criteria (A -> D)

DF-03 also proves no IAM mapping for the owner and a refused DbConnect token;
DF-05 no membership of runtime in the owner. TT-01 PASS: all 19 settings
readable or absent, dsql_audit.log_parameter change refused for runtime, no
pg_dsql_audit_admin membership; other changeability recorded as data. RV
sampling: connections opened and used before the revoke, new transactions
after it, one already-open transaction, >= 10 valid samples, any success
after revoke is not H1. OC-03..OC-05 common rows: auth state + account fence;
account fence; membership fence. Bootstrap vs grant: one definite rollback.
