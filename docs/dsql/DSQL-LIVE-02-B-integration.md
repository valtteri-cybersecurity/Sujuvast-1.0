# DSQL-LIVE-02 – Agent B: database layer and integration readiness

Date: 2026-12-13. Branch `feature/dsql-live-database`, base `9053102`
(development after PR #92). Owner of this file: agent B (database layer,
integration). Nothing here was run against AWS; no merge or push was made.

## 1. Approval gate: the unpaged client list (owner decision DSQL-LIVE-02R)

`GET /clients` without `after_id`/`limit` still returns the whole list,
ordered by name in the database (`select_clients`), so the current GUI keeps
working.

**Gate (mandatory):** before any client field is encrypted, the unpaged
client list must be removed or replaced by a bounded page. The database
cannot order encrypted names, and an unbounded list costs one KMS Decrypt
per row and field.

Enforced by `tests/test_client_list_queries.py::
test_the_unpaged_client_list_is_gone_before_client_fields_are_encrypted`:
the test fails as soon as the client code uses field encryption while the
unpaged list exists.

Already in place:

- `GET /clients?after_id=<id>&limit=<1..50>`: one page in id order, no name
  ordered in the database, named columns only (`346fa68`).
- The alias list is paged the same way (at most 50, id order). The nickname
  uniqueness is a database UNIQUE constraint and does not depend on paging
  (`tests/test_alias_clients.py`).

## 2. GUI migration plan (no frontend work in this phase)

1. The GUI client list calls `GET /clients?limit=50` and loads the next page
   with `after_id` = the last id of the page while the page is full.
2. Sorting and search by name move to the GUI over the loaded pages (the
   values are decrypted only for the rows shown).
3. When the GUI no longer calls `GET /clients` without `limit`, the unpaged
   mode and `select_clients` are removed in one backend change; the gate
   test then passes without the guard branch.
4. The alias list (`/alias-clients`) already has this contract and needs no
   change.

## 3. Branch integration map (A, B, C)

Checked with `git merge-tree` against tips `1c0e252` (B),
`feature/dsql-live-integration` (A) and `feature/dsql-live-security` (C).

| Pair | Conflict | Resolution |
| --- | --- | --- |
| B ↔ A | `tests/database_safety.py`: the same 61181e7 block on both sides, with the comment on line 51 reworded in B (`e877a61`) | take B's wording ("create and remove databases"), which keeps the DROP DATABASE scan of `test_parallel_isolation` green |
| B ↔ C | `devtools/carelog_test.py`, `tests/test_carelog_test.py`: both add a row after `security` | keep both rows (`live-b` 5437, `dsql-live-c` 5438) and both tests; B's uniqueness test covers both |
| A ↔ C | none | — |

No other overlap: `postgres_connection.py` merges automatically.

## 4. Status of the database layer

| Area | State |
| --- | --- |
| Connection (settings, TLS verify-full, IAM token, opener S1/S2, PG* refusal) | done, reviewed GO by C |
| Admin connection (operator only) | done, reviewed GO by C |
| Baseline runner, journal, ACL reconcilers (table, column, default, function) | done offline, reviewed GO by C; step content waits for probes and the parity migration |
| Baseline `validate()` (DSQL validator, L6) | security layer; must fail closed where the catalogs give no proof |
| PostgreSQL migrations on DSQL | refused by host |
| Explicit `updated_at`, F8 | done |
| KMS cost tests (budgets, no key call in units of work, also indirect) | done |
| PostgreSQL regression run | pending the owner's run on port 5437 |
| CloudShell dependency file | contents fixed, hashes pending |

Runtime gates stay closed: `DSQL_RUNTIME_PROVIDER_ENABLED = False`,
`DSQL_PRODUCTION_ENABLED = False`, C6 engine guard, AAD v2 and alias gates.
