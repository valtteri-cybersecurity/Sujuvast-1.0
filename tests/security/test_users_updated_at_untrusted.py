"""users.updated_at is not trusted (F34, SEC-INTEGRATION-FINAL).

Since F34 the operator capability writes users.updated_at (Aurora DSQL has no
trigger), so on Aurora DSQL an operator credential can store any value there.
The owner requires that such a value affects no security decision and is never
treated as a trusted audit time. These database-free tests show it from both
sides:

- the privilege matrices: no runtime capability, not the application account
  and not the definer role may read users.updated_at, so no statement that
  runs as one of them (every repository, every definer function) can read it.
  The exact privilege checks of install.sh enforce these matrices on the
  database (tests/test_account_lifecycle_grants.py);
- a static scan of the SQL of every repository: users.updated_at is only
  written, with the database clock, by the deactivation and the reactivation.

Database behaviour tests are not added: a role without the column privilege
cannot read the column at all, which the exact privilege checks already prove
on PostgreSQL.
"""

import ast
from pathlib import Path

from carelog.database import postgres_permissions
from tests.test_auth_time_safety_tripwire import split_identifiers

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REPOSITORY_DIRECTORY = PROJECT_ROOT / "carelog" / "database" / "repositories"

# The tables whose own updated_at a repository may read together with a join
# of users (qualified by the table name)
OTHER_TABLE_QUALIFIERS = ("visits",)
# The only repositories that write users.updated_at, with the database clock
EXPECTED_STAMP_WRITERS = ("deactivate_account.py", "reactivate_account.py")
STAMP_TAIL = ("current_timestamp", "at", "time", "zone")


def users_matrix_problems(label, privileges_by_table):
    # The problems of one matrix: a read of users.updated_at of any kind
    problems = []
    users = privileges_by_table.get("users", {})
    for privilege in ("SELECT", "REFERENCES"):
        if "updated_at" in users.get(privilege, ()):
            problems.append(label + " " + privilege)
    return problems


def test_no_runtime_capability_may_read_users_updated_at():
    problems = []
    for capability in postgres_permissions.RUNTIME_CAPABILITIES:
        privileges = postgres_permissions.get_runtime_privileges(capability)
        problems.extend(users_matrix_problems(capability, privileges))

    assert problems == []
    # The operator writes it without being able to read it back
    operator_users = postgres_permissions.get_runtime_privileges("operator")["users"]
    assert "updated_at" in operator_users["UPDATE"]
    assert "updated_at" not in operator_users["SELECT"]


def test_the_application_account_may_not_read_or_write_users_updated_at():
    app_users = postgres_permissions.APP_COLUMN_PRIVILEGES["users"]

    assert users_matrix_problems("application", postgres_permissions.APP_COLUMN_PRIVILEGES) == []
    assert "updated_at" not in app_users.get("UPDATE", ())
    assert "updated_at" not in postgres_permissions.APP_USERS_COLUMNS


def test_the_definer_role_may_not_read_or_write_users_updated_at():
    # The definer functions run as the definer role, so none of them can read
    # the column, in the matrix of v024 and in the current one
    for label, privileges in (
        ("definer", postgres_permissions.DEFINER_PRIVILEGES),
        ("definer-v024", postgres_permissions.V024_DEFINER_PRIVILEGES),
    ):
        assert users_matrix_problems(label, privileges) == []
        assert "updated_at" not in privileges.get("users", {}).get("UPDATE", ())


def docstring_ids(tree):
    # The ids of the docstring nodes of a module, its classes and functions
    found = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if len(node.body) > 0:
                first = node.body[0]
                if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                    found.append(id(first.value))
    return found


def users_updated_at_uses(text):
    # (problems, is_stamp) of one SQL text. A text that does not name users
    # is not judged. An updated_at qualified by another table is allowed; an
    # unqualified one only as the stamp "UPDATE users SET ... updated_at =
    # CURRENT_TIMESTAMP AT TIME ZONE ...". Everything else is a problem.
    identifiers = split_identifiers(text)
    names = []
    for name, following in identifiers:
        names.append(name)
    if "users" not in names:
        return ([], False)

    problems = []
    is_stamp = False
    for index in range(len(identifiers)):
        name, following = identifiers[index]
        if name != "updated_at":
            continue
        if index > 0 and identifiers[index - 1][1] == ".":
            qualifier = identifiers[index - 1][0]
            if qualifier not in OTHER_TABLE_QUALIFIERS:
                problems.append(qualifier + ".updated_at")
            continue
        tail = []
        for name_after, following_after in identifiers[index + 1:index + 1 + len(STAMP_TAIL)]:
            tail.append(name_after)
        starts_as_update = names[0:2] == ["update", "users"]
        if following == "=" and tuple(tail) == STAMP_TAIL and starts_as_update:
            is_stamp = True
            continue
        problems.append("updated_at")
    return (problems, is_stamp)


def scan_repositories():
    problems = []
    stamp_writers = []
    for path in sorted(REPOSITORY_DIRECTORY.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        skipped = docstring_ids(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or type(node.value) is not str:
                continue
            if id(node) in skipped:
                continue
            found, is_stamp = users_updated_at_uses(node.value)
            for problem in found:
                problems.append(path.name + ": " + problem)
            if is_stamp and path.name not in stamp_writers:
                stamp_writers.append(path.name)
    return problems, stamp_writers


def test_no_repository_reads_users_updated_at_and_only_two_stamp_it():
    problems, stamp_writers = scan_repositories()

    assert problems == []
    assert stamp_writers == list(EXPECTED_STAMP_WRITERS)


def test_the_scan_finds_a_planted_read():
    assert users_updated_at_uses("SELECT u.updated_at FROM users AS u") == (["u.updated_at"], False)
    assert users_updated_at_uses("SELECT updated_at FROM users WHERE id = %s") == (["updated_at"], False)
    assert users_updated_at_uses("SELECT users.updated_at FROM users") == (["users.updated_at"], False)
    assert users_updated_at_uses(
        "UPDATE users SET is_active = FALSE WHERE updated_at < %s"
    ) == (["updated_at"], False)
    assert users_updated_at_uses(
        "UPDATE users SET is_active = FALSE, updated_at = (CURRENT_TIMESTAMP AT TIME ZONE 'UTC') "
        "WHERE id = %s"
    ) == ([], True)
    assert users_updated_at_uses("SELECT visits.updated_at FROM visits JOIN users ON users.id = visits.user_id") == (
        [],
        False,
    )
    # A text without users is not judged here
    assert users_updated_at_uses("SELECT updated_at FROM clients") == ([], False)
