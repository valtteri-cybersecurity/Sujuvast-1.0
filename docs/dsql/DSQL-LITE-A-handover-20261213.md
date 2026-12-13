# Handover from agent A (Security) for SYNC-04, 2026-12-13

For agent D (integration), with notes for B and C. Nothing was pushed or
merged, no migration was run and nothing was activated.

## Verdict

- **Development integration: CONDITIONAL GO.** The condition is one green run of
  the database tests against a real PostgreSQL server. It has not happened.
- **Independent review (Opus, 2 rounds):** no blocker or major. "No unfinished
  function can be activated or used by accident": **YES**.
- **Production: NO-GO.**

## What to take

Branch `dsql/security`; `git log origin/sync/03-integration..dsql/security` is
the exact list. HEAD is the commit that contains this file.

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
| d1f2d17 | decisions, DSQL preparation, first handover |
| f6e6163 | AAD version 2 write gate closed, limits pinned |
| later | stricter activation tripwires and this handover |

`dabad6d` is already in `sync/03-integration` (3c7df37, the newest on origin).

**Merge:** `git merge-tree` against 3c7df37 reports no conflict. Both sides
changed `tests/test_auth_time_safety_tripwire.py` and
`tests/test_role_configuration_attacks.py`; both merge cleanly.

**Dependencies:** `sync/03-integration` needs its hash-pinned packages
(`pip install --require-hashes --no-deps -r requirements-hashes.txt`); without
botocore `tests/test_dsql_credentials.py` does not load. This branch declares no
new dependency.

## Migrations

v025 activation verifier: registered. v026 profile type: present, not
registered. v027 alias storage: reserved, no file. `feature/profile-alias-01`
still uses the old names and must take the renames; its textual merge is clean.
`docs/dsql/DSQL-LITE-01B-handover.md:82` (B's document) still says v025 is the
profile type: B should update it.

## Before deploying

1. `ALTER ROLE carelog_activation_verifier NOINHERIT` where it was created with
   the default.
2. Run install.sh (new operator grant) **before** the new code, or account
   deactivation and reactivation fail with 42501.

## Test results

All runs without a usable database server.

| Run | Result |
| --- | --- |
| This branch, complete suite | 6895 passed, 0 failed, 5328 database authentication errors, 1 deselected |
| Merge of f6e6163 with 3c7df37 | 7080 passed, 0 failed, 5333 database setup errors; `test_dsql_credentials.py` 52/52 |
| Tests that need PostgreSQL | **not run** |
| Leftover test database and role audit | **not run**, nothing removed |

**Test server:** agent A's session still points at 127.0.0.1:5434, which is the
alias worktree's server. The shared runner of agent C (DEV-INFRA-01, 190a162,
port 5435 for this worktree) is not on this branch: picking it needs an approval
this session could not get. It also stops inside the sandbox because the secret
file is not readable there. **Do not exclude `devtools.carelog_test run` from a
sandbox with 190a162 alone:** agent C reported that an argument starting with
`@` lets it read and delete files outside the repository; a fix commit is to
follow.

## Open findings and blockers

Activation blockers (the code stays passive until they close):

| Item | State |
| --- | --- |
| Disaster recovery v2 | cannot verify v2 values, fails closed (pinned by a test) |
| Required AAD version per field | only the nickname and user-global fields are fixed |
| `alias-lookup-digest` registration and KEK | not registered; costs money, needs approval |
| v027 registration, clients sequence USAGE, person filter, list rate limit | not done; sequence USAGE accepted conditionally, not granted |
| uvicorn access log | writes record ids, dates and expense `category`: D's launch needs `--no-access-log` or a path template |

DSQL production blockers: F32 (designed only), F36 (cascades can exceed 3,000
rows), C-15 (BLOCKER), no real Aurora DSQL test (column privileges, NOINHERIT,
sequences, definer model), `updated_at` parity of other writers.

Minor, open: rotation raises `EncryptedDataError` for a version mismatch while
its other stored-record refusals raise `KeyUnavailableError`; the SQL scan for
`updated_at` judges each string constant on its own (the privilege matrices are
the real control).

## For D: KMS policy

The version 2 context adds the key `organization` under the profile name
`kms-context-v1`. A policy that lists `kms:EncryptionContextKeys` must allow it.

## For C: alias nickname protector

- protect: digest with `load_alias_lookup_digester(...).digest(...)`; build
  `aad.OrganizationBinding(organization_id, client_id,
  aad.PROFILE_TYPE_ALIAS_CUSTOMER, blind_index=digest)`; call
  `envelope.seal_organization_field(..., field=aad.CLIENT_NICKNAME,
  record_id=client_id, revision=..., binding=...)`. It refuses while the write
  gate is closed.
- reveal: `encrypted_envelope_from_storage`, the same binding with the stored
  digest, `open_organization_field`.
- Change in C's code: pass `organization_id` in `lookup_key_context` and
  `create_alias_lookup_key`; import the purpose constant from `key_management`;
  require AAD version exactly 2; hold the deployment scope in the protector.

## Note for the owner

`docs/` is gitignored. d1f2d17 added two files under `docs/dsql/` by name
(`git add -f`), like earlier DSQL documents. Confirm they may be pushed.

Details: `DSQL-LITE-A-security-decisions.md`, `DSQL-DB-02-A-preparation.md`.
