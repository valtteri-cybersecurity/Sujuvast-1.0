# Handover from agent A (Security), 2026-12-13

For agent D (integration), with notes for B and C. No session of agent D could
be identified, so this file is the handover. Nothing was pushed or merged.
Production stays NO-GO.

## Commits on dsql/security (local, in order)

| Commit | Content |
| --- | --- |
| 38a10a2 | production application imports no development key module |
| af97ed9 | F-R04: v025 activation verifier registered |
| 80bb1c7 | verifier login must be NOINHERIT |
| 3e58c38 | F34: operator writes users.updated_at only |
| 4208fec | SEC-V1-05: AAD version 2 |
| d943f5f | F36: cleanup batch size required |
| f28f7fe | tripwire entries for the F34 clock writes |
| 2d3de2c | CORS test fixture restores the original application |

## Migration numbering

v025 activation verifier (registered), v026 profile type (PROFILE,
unregistered), v027 reserved for alias storage (not written, not registered).
`feature/profile-alias-01` still has the old file names
(`v025_customer_profile_type.py`, `v026_activation_verifier.py`): it must take
the renames. A textual merge of that branch is clean.

## Before deploying this code

1. `ALTER ROLE carelog_activation_verifier NOINHERIT` where it was created with
   the default.
2. Run install.sh (new operator grant) **before** the new code, or account
   deactivation and reactivation fail with 42501.

## Test results

Run in the sandbox of agent A, without a usable test server. The server on
127.0.0.1:5434 first refused connections and later rejected the test password.

| Run | Result |
| --- | --- |
| Complete suite on 2d3de2c content | 6849 passed, 0 failed, 5328 errors (all database authentication), 1 deselected |
| Export of the merge with sync/03-integration (3c7df37), textual merge clean | 7003 passed, 0 failed, 5333 database setup errors, 1 module not loaded (`tests/test_dsql_credentials.py`: botocore not installed in this virtualenv) |
| Database tests of F-R04, F34, F36 | **not run** |
| F-R04 targeted run | 85 passed, including the 8 new database-free NOINHERIT tests |
| Leftover test role audit | **not run**, nothing removed |

To run on the host:

```
.venv/bin/python -m pytest
.venv/bin/python -m pytest tests/test_parallel_isolation.py --audit-test-server-leftovers
```

## Open DSQL blockers

- C-15 live-session revocation: BLOCKER.
- F36: cleanup can exceed 3,000 rows through cascades.
- F32: SKIP LOCKED replacement designed, not implemented.
- Client id sequence privilege: not granted; the catalog validator needs a DSQL
  source.
- Definer owner model (DF probes), NOINHERIT support and `updated_at` parity of
  other writers are unconfirmed or open.
- No real DSQL probe has been run.

Details: `DSQL-DB-02-A-preparation.md`.

## For D: uvicorn access log (privacy)

The access log writes the request path and query string: client, visit, note
and other record ids, report dates and the free-text expense `category`, next to
the client address. These are personal data. The launch configuration is D's:
start uvicorn with `--no-access-log`, or log a path template without ids and
query string. Keep `--no-proxy-headers` and `--no-server-header`.

## Independent review (Opus, 2026-12-13)

No blocker. Integration: GO after the database tests pass on the host.
Production: NO-GO.

| Id | Finding | Gate |
| --- | --- | --- |
| M1 | disaster recovery cannot verify AAD v2 values (`StoredLocation` has no binding); fails closed | before any v2 writer |
| m1 | no per-field required AAD version: a future writer could still seal an organization field as v1 | before v2 activation |
| m3 | rotation raises `EncryptedDataError` for a version mismatch, other stored-record refusals raise `KeyUnavailableError` | before a batch runner exists |

## For D: KMS policy

The version 2 encryption context adds the key `organization` under the profile
name `kms-context-v1`. An IAM or key policy that lists
`kms:EncryptionContextKeys` must allow it, otherwise version 2 fails closed.

## For C: alias nickname protector

- protect: digest with `load_alias_lookup_digester(...).digest(...)`; build
  `aad.OrganizationBinding(organization_id, client_id,
  aad.PROFILE_TYPE_ALIAS_CUSTOMER, blind_index=digest)`; call
  `envelope.seal_organization_field(..., field=aad.CLIENT_NICKNAME,
  record_id=client_id, revision=..., binding=...)`.
- reveal: `encrypted_envelope_from_storage`, the same binding with the stored
  digest, `open_organization_field`.
- Change in C's code: pass `organization_id` in `lookup_key_context` and
  `create_alias_lookup_key`; import the purpose constant from `key_management`;
  require AAD version exactly 2; hold the deployment scope in the protector.
- The lookup purpose is not registered, so the nickname cannot be activated yet.

## For B

The business repositories need the `profile_type = 'person'` filter together
with v027, and the alias list needs its own rate limit.
