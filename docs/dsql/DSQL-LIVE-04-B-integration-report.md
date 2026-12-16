# DSQL-LIVE-04 – Agent B: local joint integration report

Date: 2026-12-13 (night). Owner GO "DSQL-LIVE-04" given directly in agent B's
session. Branch `dsql-ci/run` in the worktree `CareLog-DSQL-LIVE-B`, local
only: nothing was pushed, nothing was merged into `development` or `main`, no
GitHub token was used, no AWS or IAM change was made. C's STOP on the tokens
(I1 FAIL) stays in force.

## 1. Branch and commits

Base: `9053102` (development, PR #92).

| Commit | Content |
| --- | --- |
| `d99ab14` | merge of B `b8ec62724d65c29d4d22f381dcc50e52c161dd25` (feature/dsql-live-database) |
| `baea26f` | merge of C `9e4ceabac6fa29c842455dd211dd08bfd4ad17d7` (feature/dsql-live-security) |
| `b13fc2a` | merge of A `0c1ab374fb8f36fc87cec1cf35d93755e9108de7` (feature/dsql-live-integration) |
| `1c94f96` | S11: the stale reporting_source exception removed (evidence in the message) |
| `17452b8` | smoke tool CI mode and its step in `.github/workflows/dsql-live.yml` |
| this file | the report |

The final commit id is the commit that adds this file (`git log -1` on
`dsql-ci/run`); the owner passes it to `pg_joint_run.sh --expect`.

## 2. Merge conflicts and their resolution

| Merge | File | Resolution |
| --- | --- | --- |
| C | `devtools/carelog_test.py` | both ENVIRONMENTS rows kept: `live-b` 5437 (B), `dsql-live-c` 5438 (C) |
| C | `tests/test_carelog_test.py` | both test blocks kept (B's uniqueness and live-b tests, C's dsql-live-c test) |
| A | `tests/database_safety.py` line 51 | B's wording "create and remove databases" kept; A's "drop databases" matches the DROP DATABASE scan of `test_parallel_isolation.py` (scan unchanged) |

No other file conflicted; `postgres_connection.py` and the time-safety
tripwire merged automatically.

## 3. Follow-up changes on the combined tree

- **S11 stale exception (done, 1c94f96).** `git grep -i 'SET TRANSACTION' --
  carelog/` finds only a comment in `reporting_source.py`; the S11 scan of
  that file finds no construct; before the change S11 failed on purpose.
- **`lock_user_administration.py` removal: NOT done.** The verification on
  the combined tree passed: no reference outside the file and its S11
  exception row (`git grep` without docs), no `importlib`/`__import__` in
  `carelog/`, the test helper `hold_user_administration_lock` uses the
  organizations row lock, and `lock_organization` (DSQL-compatible) does the
  job. The `git rm` was refused by the session's permission check (no
  approval surface overnight); it was not worked around. The file and its
  S11 exception row stay; S11 is green with them.
- **Smoke tool CI mode (done, 17452b8).** `--ci` takes exactly the three
  credential variables of the workflow step once (temporary key, expiration
  more than 5 minutes ahead, hidden), runs only with `GITHUB_ACTIONS=true`
  and without `AWS_PROFILE`, and accepts only the identity
  `assumed-role/sujuvast-dev-dsql-runtime/gh-dsql-<run_id>`. In the workflow,
  Python 3.12 and the hash-locked `devtools/requirements-dsql-live.txt` are
  installed in steps without credentials; the runtime step exports the
  credentials inside a subshell only, runs the tool there and writes its
  output only to `results/`, which the existing scan step checks before any
  upload. Deviation from C's wording, for C's review: the credential
  variables are not `unset` by name, because the infrastructure checks forbid
  their names in the workflow; the subshell gives the same effect (they never
  exist outside it).

## 4. Tests on the combined tree (agent B's session, no database)

| Run | Result |
| --- | --- |
| full suite `pytest -n 4` without a test server | 7938 passed, 5382 skipped (database tests), 0 failed |
| `tests/test_dsql_live_smoke.py` | 55 passed |
| `tests/test_dsql_runtime_sql_constructs.py` (S11) | 4 passed |
| `tests/test_carelog_test.py` | 69 passed |
| `infra/checks/infra_checks.py` and its selftest (hash-locked pyyaml) | OK, 151 selftests |

The PostgreSQL tests did not run here: the sandbox reaches no test server.

## 5. Readiness of the joint PostgreSQL run

- J1: all eight required B and C commits are ancestors of HEAD (checked).
- J2: all eleven test files that C requires exist (checked).
- The tracked tree is clean after the last commit.
- Run by the owner on the host, in this worktree with `dsql-ci/run` checked
  out (test server `live-b`, port 5437):
  `bash docs/dsql/live/pg_joint_run.sh --expect <final 40-character SHA>`

## 6. Needed tomorrow

| Who | What |
| --- | --- |
| C | review of the combined tree: the three merges, 1c94f96, 17452b8 (the subshell instead of `unset`) |
| Owner | the joint PostgreSQL run (command above) after C's review |
| Owner | the removal of `lock_user_administration.py` and its S11 row, which agent B could not run: in this worktree, `git rm carelog/database/repositories/lock_user_administration.py`, delete the two exception lines in `tests/test_dsql_runtime_sql_constructs.py`, commit; or allow `git rm` in agent B's session |
| Owner | fix of the token isolation (I1 FAIL: agent-a.token readable from B's and C's sessions), rotation of A's token, new I1 for A, B and C |
| A | coordination of the above; push only after the owner's approval |

## 7. Open security blockers (unchanged)

I1 FAIL (C's STOP), C-15, the DSQL timeout decision (TO-01/TO-02), the DSQL
validator (L6), the parity migration, the cloud probe results (B-CAT,
B-DG-01, OCC). Production stays NO-GO.
