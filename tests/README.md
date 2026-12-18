# Running the backend tests

Every worktree has its own disposable PostgreSQL test server. The table
lives in `devtools/carelog_test.py`, an operator tool outside the tests:

| Environment | Worktree directory | Container | Port |
|---|---|---|---|
| alias | CareLog-ALIAS-01 | carelog-postgres-alias | 5434 |
| security | CareLog-DSQL-A | carelog-postgres-security | 5435 |
| app-int | CareLog-APP-INT | carelog-postgres-app-int | 5439 |

Port 5433 is the real CareLog database and is never used by the tests.

## Running tests (any agent or a terminal)

From the worktree root, with the project's virtualenv python (for
example `.venv/bin/python` instead of `python`):

```
python -m devtools.carelog_test run
python -m devtools.carelog_test run -- tests/test_clients.py -q -x
```

The environment comes from the worktree directory name. `--env NAME` is
optional and must match it. The runner removes every `CARELOG_TEST_PG_*`
and `PG*` variable from its environment, sets the test server address
and `CARELOG_TEST_PG_PASSWORD_FILE`, checks the server and then runs
pytest. The exit code is pytest's.

Allowed pytest arguments: test paths under `tests/` (with `::` node ids),
`-q -v -x -rs -rf -rfE`, `--tb=short|no` (default `--tb=short`),
`-k EXPR`, `-n N`, `--collect-only` and `--audit-test-server-leftovers`.

When the check fails, the runner prints the problem and the owner
command that fixes it. It never prints the password.

CI still sets `CARELOG_TEST_PG_PASSWORD` and runs plain `pytest`.

## Server commands (owner only, need docker)

```
python -m devtools.carelog_test server start|stop|rotate|status [NAME ... | all]
```

- `start` creates the server with a new password, or keeps a healthy one.
- `rotate` replaces the server and its password.
- `stop` stops the server and deletes its secret file.
- `status` shows absent, healthy, password mismatch, marker missing,
  unreachable or unlabelled.

Server commands refuse to run as root and when docker does not answer.
Only containers with the label `carelog.disposable-test-server=true` are
touched. An unlabelled container with the same name must be removed by
hand.

The password is in `~/.config/carelog/test-secrets/<environment>.password`
(directory 0700, file 0600). No command takes it as an argument.

After a reboot the server is gone (its database lives in RAM): run
`server start`.

## Leftovers

```
python -m devtools.carelog_test run -- tests/test_parallel_isolation.py --audit-test-server-leftovers
```

If the audit finds leftovers, run `server rotate` for a clean server.

## Security limits

- pytest executes repository code. Neither excluding the runner command
  from a sandbox nor the argument allow list is a strong security
  boundary.
- Agents get no docker or sudo rights; the server commands are for the
  owner.
- This is test tooling only and unrelated to the production Security
  Layer.
