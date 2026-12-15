"""Static rule: the runtime can never reach an administrator database path.

No database and no network. The test reads the source with ast and imports
nothing of the application, so no import side effect can hide a module.

The rule (security contract C4): starting from the runtime entry points, the
transitive closure of the imports inside the carelog package must not hold

    - a module of the administrator or lock-down database path, and
    - any code that names the Aurora DSQL administrator token signer.

The Aurora DSQL token provider of the runtime must be in the closure, which
also shows that imports inside functions are followed.

Limits of a static check, stated on purpose: it reads import statements, so
the package must not import by a computed name (a test below refuses
importlib and __import__ in the package), and it cannot see a method name that
is built at run time, such as getattr(client, "a" + "b"). The second limit is
covered by review of the one module that holds the signing client.
"""

import ast
import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_NAME = "carelog"

# The modules that start the runtime. An AWS Lambda handler module must be
# added here in the change that creates it.
RUNTIME_ENTRY_POINTS = ("carelog.api.main",)

# Modules that only an operator or a release job may load. The three dsql
# names are reserved for the administrator connection, the baseline runner and
# the lock-down procedure of Aurora DSQL, so that the rule already holds when
# they are created.
FORBIDDEN_RUNTIME_MODULES = (
    "carelog.database.postgres_role_lockdown",
    "carelog.database.dsql_admin_connection",
    "carelog.database.dsql_baseline",
    "carelog.database.dsql_business_baseline",
    "carelog.database.dsql_security_baseline",
    "carelog.database.dsql_application_baseline",
    "carelog.database.dsql_profile_alias_candidate",
    "carelog.database.dsql_profile_alias_validation",
    "carelog.database.dsql_security_matrix",
    "carelog.database.dsql_role_lockdown",
    # RECEIPT-02: the receipt baseline steps (operator path only)
    "carelog.database.dsql_receipt_steps",
)

# The administrator signer of botocore and its IAM action. The runtime signs
# only the non-admin token.
FORBIDDEN_SIGNER_WORDS = (
    "generate_db_connect_admin_auth_token",
    "DbConnectAdmin",
)

RUNTIME_TOKEN_PROVIDER_MODULE = "carelog.database.dsql_credentials"
RUNTIME_SIGNER_WORD = "generate_db_connect_auth_token"

# Ways to import a module by a computed name. The closure above cannot follow
# them, so the package must not use them.
DYNAMIC_IMPORT_WORDS = ("importlib", "__import__")


def find_module_file(root, module_name):
    """Return the source file of a module below root, or None."""
    parts = module_name.split(".")
    base = Path(root)
    for part in parts:
        base = base / part
    module_file = base.with_suffix(".py")
    if module_file.is_file():
        return module_file
    package_file = base / "__init__.py"
    if package_file.is_file():
        return package_file
    return None


def is_package_file(path):
    return path.name == "__init__.py"


def add_with_parents(names, module_name):
    """Add a module and every package above it, as an import loads them all."""
    parts = module_name.split(".")
    for count in range(1, len(parts) + 1):
        names.append(".".join(parts[:count]))


def resolve_relative_base(module_name, path, level):
    """Return the package that a relative import of this level starts from."""
    parts = module_name.split(".")
    if not is_package_file(path):
        parts = parts[:-1]
    for _ in range(level - 1):
        parts = parts[:-1]
    return ".".join(parts)


def imported_names(module_name, path, package_name):
    """Return the names inside the package that one source file imports.

    Every import statement of the file is read, also one inside a function, a
    class or a condition. A name can be a module or an attribute of a module:
    the caller keeps only the names that are modules.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.append(alias.name)
        if isinstance(node, ast.ImportFrom):
            base = node.module
            if node.level > 0:
                start = resolve_relative_base(module_name, path, node.level)
                if node.module is None:
                    base = start
                else:
                    base = start + "." + node.module
            if base is None:
                continue
            names.append(base)
            for alias in node.names:
                names.append(base + "." + alias.name)

    inside = []
    for name in names:
        if name == package_name or name.startswith(package_name + "."):
            inside.append(name)
    return inside


def collect_import_closure(root, package_name, entry_points):
    """Return {module name: source file} of everything the entry points load."""
    closure = {}
    waiting = []
    for entry_point in entry_points:
        add_with_parents(waiting, entry_point)

    while len(waiting) > 0:
        module_name = waiting.pop()
        if module_name in closure:
            continue
        path = find_module_file(root, module_name)
        if path is None:
            # An attribute of a module, such as an imported function.
            continue
        closure[module_name] = path
        for name in imported_names(module_name, path, package_name):
            add_with_parents(waiting, name)
    return closure


def find_forbidden_modules(closure, forbidden_modules):
    found = []
    for module_name in sorted(closure):
        if module_name in forbidden_modules:
            found.append(module_name)
    return found


def find_forbidden_words(closure, forbidden_words):
    """Return the modules whose source holds one of the words anywhere."""
    found = []
    for module_name in sorted(closure):
        source = closure[module_name].read_text(encoding="utf-8")
        for word in forbidden_words:
            if word in source:
                found.append(module_name)
                break
    return found


def runtime_closure():
    return collect_import_closure(PROJECT_ROOT, PACKAGE_NAME, RUNTIME_ENTRY_POINTS)


def write_module(root, relative_path, text):
    path = Path(root) / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------------------
# The real runtime
# ---------------------------------------------------------------------------


def test_runtime_entry_points_exist():
    for entry_point in RUNTIME_ENTRY_POINTS:
        assert find_module_file(PROJECT_ROOT, entry_point) is not None, entry_point


def test_runtime_closure_is_not_trivially_small():
    # A closure that misses most of the application would make the rules below
    # pass for the wrong reason.
    closure = runtime_closure()

    assert len(closure) > 100
    assert "carelog.database.postgres_connection" in closure
    assert "carelog.services.authorization" in closure
    assert "carelog.security.session_service" in closure


def test_runtime_never_imports_an_administrator_database_module():
    closure = runtime_closure()

    assert find_forbidden_modules(closure, FORBIDDEN_RUNTIME_MODULES) == []


def test_runtime_never_names_the_administrator_token_signer():
    closure = runtime_closure()

    assert find_forbidden_words(closure, FORBIDDEN_SIGNER_WORDS) == []


ADMIN_SIGNER_FILE = "carelog/database/dsql_admin_connection.py"


def test_no_module_of_the_package_names_the_administrator_token_signer():
    # Wider than the closure: only the administrator connection of Aurora
    # DSQL, an operator module outside the runtime closure (see
    # FORBIDDEN_RUNTIME_MODULES), may name the administrator signer.
    found = []
    for path in sorted((PROJECT_ROOT / PACKAGE_NAME).rglob("*.py")):
        if str(path.relative_to(PROJECT_ROOT)) == ADMIN_SIGNER_FILE:
            continue
        source = path.read_text(encoding="utf-8")
        for word in FORBIDDEN_SIGNER_WORDS:
            if word in source:
                found.append(str(path.relative_to(PROJECT_ROOT)))
                break

    assert found == []


def test_runtime_token_provider_is_reached_through_a_function_level_import():
    closure = runtime_closure()

    assert RUNTIME_TOKEN_PROVIDER_MODULE in closure
    source = closure[RUNTIME_TOKEN_PROVIDER_MODULE].read_text(encoding="utf-8")
    assert RUNTIME_SIGNER_WORD in source


def test_package_never_imports_by_a_computed_name():
    found = []
    for path in sorted((PROJECT_ROOT / PACKAGE_NAME).rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        for word in DYNAMIC_IMPORT_WORDS:
            if word in source:
                found.append(str(path.relative_to(PROJECT_ROOT)))
                break

    assert found == []


def test_starting_the_api_does_not_load_botocore():
    # The PostgreSQL path must not pay for or depend on botocore. A new
    # interpreter is used, because other tests load botocore into this one.
    code = (
        "import sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import carelog.api.main\n"
        "import carelog.database.postgres_connection\n"
        "loaded = []\n"
        "for name in sys.modules:\n"
        "    if name == 'botocore' or name.startswith('botocore.'):\n"
        "        loaded.append(name)\n"
        "print('botocore-modules=' + str(len(loaded)))\n"
    )
    environment = {"CARELOG_ENV": "development", "PATH": os.environ.get("PATH", "")}

    result = subprocess.run(
        [sys.executable, "-B", "-c", code, str(PROJECT_ROOT)],
        capture_output=True,
        text=True,
        timeout=120,
        env=environment,
        cwd=str(PROJECT_ROOT),
        check=False,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert "botocore-modules=0" in result.stdout


# ---------------------------------------------------------------------------
# The check itself: planted imports must be caught
# ---------------------------------------------------------------------------


def make_planted_package(tmp_path):
    write_module(tmp_path, "planted/__init__.py", "")
    write_module(tmp_path, "planted/entry.py", "from planted import middle\n")
    write_module(tmp_path, "planted/clean.py", "VALUE = 1\n")
    return tmp_path


def test_closure_follows_a_plain_import(tmp_path):
    root = make_planted_package(tmp_path)
    write_module(root, "planted/middle.py", "import planted.tools.admin_path\n")
    write_module(root, "planted/tools/__init__.py", "")
    write_module(root, "planted/tools/admin_path.py", "VALUE = 2\n")

    closure = collect_import_closure(root, "planted", ("planted.entry",))

    assert "planted.tools.admin_path" in closure
    assert "planted.tools" in closure
    assert "planted.clean" not in closure
    assert find_forbidden_modules(closure, ("planted.tools.admin_path",)) == [
        "planted.tools.admin_path"
    ]


def test_closure_follows_an_import_inside_a_function(tmp_path):
    root = make_planted_package(tmp_path)
    write_module(
        root,
        "planted/middle.py",
        "def connect():\n"
        "    from planted.admin_path import run\n"
        "    return run\n",
    )
    write_module(root, "planted/admin_path.py", "def run():\n    return None\n")

    closure = collect_import_closure(root, "planted", ("planted.entry",))

    assert "planted.admin_path" in closure


def test_closure_follows_a_relative_import(tmp_path):
    root = make_planted_package(tmp_path)
    write_module(root, "planted/middle.py", "from .deep import admin_path\n")
    write_module(root, "planted/deep/__init__.py", "from . import other\n")
    write_module(root, "planted/deep/other.py", "from .. import clean\n")
    write_module(root, "planted/deep/admin_path.py", "VALUE = 3\n")

    closure = collect_import_closure(root, "planted", ("planted.entry",))

    assert "planted.deep.admin_path" in closure
    assert "planted.deep.other" in closure
    assert "planted.clean" in closure


def test_closure_follows_an_import_under_a_condition(tmp_path):
    root = make_planted_package(tmp_path)
    write_module(
        root,
        "planted/middle.py",
        "FLAG = False\n"
        "if FLAG:\n"
        "    import planted.admin_path\n",
    )
    write_module(root, "planted/admin_path.py", "VALUE = 4\n")

    closure = collect_import_closure(root, "planted", ("planted.entry",))

    assert "planted.admin_path" in closure


def test_planted_administrator_signer_is_caught(tmp_path):
    root = make_planted_package(tmp_path)
    write_module(root, "planted/middle.py", "from planted import signer\n")
    write_module(
        root,
        "planted/signer.py",
        "def sign(client, host):\n"
        "    return client.generate_db_connect_admin_auth_token(Hostname=host)\n",
    )

    closure = collect_import_closure(root, "planted", ("planted.entry",))

    assert find_forbidden_words(closure, FORBIDDEN_SIGNER_WORDS) == ["planted.signer"]


def test_module_outside_the_closure_is_not_reported(tmp_path):
    root = make_planted_package(tmp_path)
    write_module(root, "planted/middle.py", "VALUE = 5\n")
    write_module(
        root,
        "planted/operator_only.py",
        "NAME = 'generate_db_connect_admin_auth_token'\n",
    )

    closure = collect_import_closure(root, "planted", ("planted.entry",))

    assert "planted.operator_only" not in closure
    assert find_forbidden_words(closure, FORBIDDEN_SIGNER_WORDS) == []


def test_only_the_administrator_connection_signs_the_admin_token():
    # The exception above is exactly one file, and that file is one of the
    # administrator modules the runtime may never import.
    source = (PROJECT_ROOT / ADMIN_SIGNER_FILE).read_text(encoding="utf-8")

    assert "generate_db_connect_admin_auth_token" in source
    assert "carelog.database.dsql_admin_connection" in FORBIDDEN_RUNTIME_MODULES
