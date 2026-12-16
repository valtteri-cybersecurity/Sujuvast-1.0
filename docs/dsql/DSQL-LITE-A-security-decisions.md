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

Migration: F-R04 is v025, registered (numbering option B approved by the
owner); PROFILE moved to the unregistered v026. No registered or applied
history used 25 before (no ref registered it; the PROFILE file recorded no
version). PostgreSQL keeps the NOLOGIN definer owner; the DSQL
LOGIN-owner-without-IAM-mapping model waits for DF-03/DF-05.

Matrix (closes F-03 and F-05): `activation` holds no table privilege and
executes accept_verified_invitation, read_verified_acceptance and
read_invitation_summary; the new `activation_verifier` login (NOINHERIT,
token logging settings 0) executes redeem_invitation, the three MFA functions
and read_activation_process. The legacy accept_invitation and
complete_account_activation of v024 stay in the schema, owned by the definer
role, executable by no runtime role.

### v025 failure and recovery

- The migration runs in its own transaction. It stops before any change on a
  missing v024 function, a definer owner that can log in or has an attribute,
  or an existing activation_authenticator_bindings table; any later error
  rolls back the table, the functions and the grants together. No version is
  recorded, so the next run starts v025 again. Fix the cause (usually a
  wrong definer role) and run install.sh again.
- install.sh applies the matrix after the migrations: it revokes everything
  of each runtime login, then grants the matrix, then runs the exact checks.
  A missing `carelog_activation_verifier` login is skipped by install.sh and
  activation stays 503 (production refuses it anyway). The local development
  runtime instead refuses to start without it and without
  `CARELOG_ACTIVATION_VERIFIER_DB_PASSWORD` (fail closed); create it (LOGIN NOINHERIT, no attributes, both
  log_parameter settings 0) and run install.sh again. A failed check stops
  install.sh; nothing is granted beyond the matrix.
- There is no automatic downgrade. v025 only adds objects, so a rollback of
  the application keeps the database as it is: the old code calls the
  legacy functions or tables, gets 42501, and activation answers 503
  (fail closed). Removing v025 by hand is not supported.

### F-R04 final (2026-12-13)

The registered check now requires `carelog_activation_verifier` to be NOINHERIT
(the candidate required it; the registered matrix had lost it). An existing
installation with an inheriting verifier stops in install.sh until an
administrator runs `ALTER ROLE carelog_activation_verifier NOINHERIT`. Every
membership of a runtime account is refused anyway, so this is a second layer.
Whether Aurora DSQL accepts NOINHERIT is not confirmed.

## 2a. SEC-V1-05: AAD version 2

- 111 bytes: the version 1 context plus organization id, client id, profile
  type, blind index version and blind index (`carelog/security/aad.py`).
- `seal_organization_field` / `open_organization_field` are version 2 only;
  `seal_field` / `open_field` are version 1 only and unchanged. The caller's
  trusted context chooses the version, never the stored value.
- Client rule per resource: client = the record; visit, note revision, trip leg
  and saved trip = its client; expense = none (its visit can change).
- The KMS context gets `organization` only when the key context has one. One KEK
  and one application role serve every organization: IAM does not isolate
  organizations, the application authorization and this binding do. The
  organization id appears in KMS audit logs.
- No extra KMS call: version 2 costs the same as version 1.
- Not supported yet: disaster recovery verification of version 2 values (they
  are reported unreadable, fail closed) and replacing a bound blind index.
- The application account can still update `visits.client_id` and
  `trips.client_id` (table-wide UPDATE). A changed link makes the value
  unreadable; restricting the privilege needs approval.

### Activation status (owner decision 2026-12-13: passive code only)

No real version 2 write is approved before disaster recovery can verify
version 2 and the other conditions are met.
`envelope.ORGANIZATION_SEALING_ENABLED = False`: sealing and the reseal of a
version 2 value are refused. Only a reviewed code change opens it. Rewrap stays
allowed: it creates no version 2 value.

| Item | Implemented | Tested (without a database) | Not enforced at run time |
| --- | --- | --- | --- |
| Required AAD version per field | partly: nickname is version 2 only, user-global fields version 1 only | yes | the 14 business fields approved in both can still be sealed as version 1; only the `seal_field` tripwire limits callers |
| Organization, client, field binding | yes | yes | that a caller passes the real organization and client (no repository builds a binding yet) |
| Blind index binding | yes | yes | that the digest is the HMAC of the nickname |
| Downgrade protection | yes | yes | an existing version 1 value of a shared field still opens as version 1 |
| KMS context has the organization | yes | fake KMS client only | no real key or IAM policy exists |
| Disaster recovery for version 2 | **no** | the fail-closed result is pinned | |
| `alias-lookup-digest` unregistered | yes | yes | |

Activation needs, together: disaster recovery for version 2, a required version
per field, the lookup key purpose and its KEK, v027 with its grants and client
id privilege, real KMS policy checks, then opening the gate.

`users.updated_at` (F34): no runtime, application or definer role can SELECT
it, so no security decision can use it, and it is never a trusted audit time.

### Blind index: no recalculation on read

The stored digest is authenticated, so a changed or moved digest makes the
nickname fail to open. Not detected: a writer that sealed a digest that does not
match its nickname (a bug or a compromised writer), which would get around
uniqueness. Recalculating on read would detect it and costs one more KMS Decrypt
per request (the organization's lookup key): a single read goes from 1 to 2, a
page of N from N to N+1. Decision for 1.0: do not recalculate on read; an
offline consistency check can do it when needed.

### Alias lookup purpose registered in code; runtime activation pending

The purpose is in `APPROVED_KEY_PURPOSES` and requires its own active registry
entry. The `alias-runtime` capability can decrypt its wrapped key but cannot
create a new one. No production key or runtime credential was created. The
organization sealing gate remains closed.

Earlier activation
preparation now binds the lookup key's `KeyContext` to the authorized
organization id at creation, unwrap and rewrap. Moving a wrapped key row and
changing its stored organization id cannot make it usable for another
organization; a missing or wrong key still fails closed. This change does not
register the purpose or open the organization sealing gate.

Production activation still needs an approved KEK and active entry in every
registry, real IAM/key policies, rotation targets, v027, its grants and the
client id privilege. A KMS key costs money and requires owner approval.

## 3. Runtime

`carelog/security/local_runtime.py` (489c3cd): opt-in local runtime for
development and test (`CARELOG_LOCAL_RUNTIME=enabled`, accounts
`carelog_<capability>`, passwords `CARELOG_<CAPABILITY>_DB_PASSWORD`), every
account checked on its own connection at start. Production and staging never
build it; their runtime routes stay 503. Since v025 the local runtime also
checks and wires the verifier login (`carelog_activation_verifier`). The
production runtime still refuses the activation factories (no workload
isolation yet), so production activation stays 503.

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
