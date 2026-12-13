"""S11 of the DSQL security contract v2: no runtime SQL that Aurora DSQL lacks.

SKIP LOCKED, NOWAIT, advisory locks and SET TRANSACTION do not exist on Aurora
DSQL, or behave differently there; a runtime statement that uses one of them
either fails on DSQL or silently loses its guarantee. Only string constants
of the runtime package are checked, never comments or docstrings, and the
PostgreSQL migrations (which never run on DSQL) are left out.

KNOWN_EXCEPTIONS lists the places that still use a construct on this branch
and are removed elsewhere: each entry must still match, so the list shrinks
as soon as a fix arrives (an entry without a match fails the test).
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "carelog"

FORBIDDEN = ("SKIP LOCKED", "NOWAIT", "PG_ADVISORY", "SET TRANSACTION")

# (file relative to the repository, construct)
KNOWN_EXCEPTIONS = (
    # Removed by agent B's F8 (f408d7e): psycopg sets the isolation level.
    ("carelog/services/reporting_source.py", "SET TRANSACTION"),
    # Dead code: no caller (DSQL-LIVE-03 finding, LOW); to be removed.
    ("carelog/database/repositories/lock_user_administration.py", "PG_ADVISORY"),
)


def docstring_nodes(tree):
    # The string constants that are docstrings of a module, class or function
    nodes = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if len(body) > 0 and isinstance(body[0], ast.Expr):
                value = body[0].value
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    nodes.add(id(value))
    return nodes


def constructs_in(source):
    # The forbidden constructs found in the non-docstring string constants
    tree = ast.parse(source)
    docstrings = docstring_nodes(tree)
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) in docstrings:
                continue
            text = node.value.upper()
            for construct in FORBIDDEN:
                if construct in text:
                    found.add(construct)
    return found


def runtime_findings(package, root=ROOT):
    migrations = package / "database" / "postgres_migrations"
    findings = set()
    for path in sorted(package.rglob("*.py")):
        if migrations in path.parents:
            continue
        relative = path.relative_to(root).as_posix()
        for construct in constructs_in(path.read_text(encoding="utf-8")):
            findings.add((relative, construct))
    return findings


def test_no_runtime_sql_uses_a_construct_that_aurora_dsql_lacks():
    findings = runtime_findings(PACKAGE)
    unexpected = []
    for finding in sorted(findings):
        if finding not in KNOWN_EXCEPTIONS:
            unexpected.append(finding)
    assert unexpected == []


def test_every_known_exception_still_exists():
    # A fixed place must leave the list, so the exceptions never hide a new use
    findings = runtime_findings(PACKAGE)
    stale = []
    for exception in KNOWN_EXCEPTIONS:
        if exception not in findings:
            stale.append(exception)
    assert stale == []


def test_the_scan_finds_a_planted_construct_and_ignores_comments_and_docstrings():
    planted = (
        '"""Module text that mentions SKIP LOCKED."""\n'
        "# a comment with NOWAIT\n"
        "def f(cursor):\n"
        '    """Function text with SET TRANSACTION."""\n'
        '    cursor.execute("SELECT id FROM t FOR UPDATE SKIP LOCKED")\n'
        '    cursor.execute("select pg_advisory_xact_lock(1)")\n'
    )
    assert constructs_in(planted) == {"SKIP LOCKED", "PG_ADVISORY"}


def test_the_migrations_are_left_out_and_runtime_code_is_not(tmp_path):
    package = tmp_path / "carelog"
    migrations = package / "database" / "postgres_migrations"
    migrations.mkdir(parents=True)
    (migrations / "v001.py").write_text('SQL = "LOCK TABLE t IN EXCLUSIVE MODE NOWAIT"\n', encoding="utf-8")
    repositories = package / "database" / "repositories"
    repositories.mkdir(parents=True)
    (repositories / "take.py").write_text('SQL = "SELECT 1 FOR UPDATE NOWAIT"\n', encoding="utf-8")
    assert runtime_findings(package, tmp_path) == {("carelog/database/repositories/take.py", "NOWAIT")}
