"""KMS cost regression tests (DSQL-COST-01).

Every KMS call costs money. These tests count the calls of the key service
per operation with a recording development provider and fail when an
operation makes more calls than its budget. Raising a budget needs the
security layer's review.

They also pin the rule that keeps retries free: no unit of work that a
transaction runner may run again (a "work" function) calls the key
service, so an OCC retry (40001) repeats database statements only.

No AWS and no database.
"""

import ast
from pathlib import Path

import pytest

from carelog.security import envelope as env
from carelog.security import mfa_seed_protection as seeds
from tests.security.test_envelope import RecordingProvider
from tests.security.test_envelope import trusted

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Budget per operation: (GenerateDataKey calls, Decrypt calls).
KMS_CALL_BUDGET = {
    "authenticator_seed_seal": (1, 0),
    "authenticator_seed_open": (0, 1),
    "business_field_seal": (1, 0),
    "business_field_open": (0, 1),
}

# Functions that call the key service. A work function of a transaction
# runner must call none of them.
KEY_SERVICE_FUNCTIONS = (
    "create_checked_data_key",
    "unwrap_checked_data_key",
    "create_data_key",
    "unwrap_data_key",
    "rewrap_data_key",
    "seal_field",
    "open_field",
    "seal_organization_field",
    "open_organization_field",
    "seal_totp_seed",
    "open_totp_seed",
    "load_recovery_digester",
    "load_alias_lookup_digester",
    "create_alias_lookup_key",
    "protect",
    "reveal",
)

# The packages whose units of work run under the transaction runners.
WORK_PACKAGES = ("carelog/services", "carelog/security")
WORK_FUNCTION_NAMES = ("work",)

SEED = bytes(range(1, seeds.SECRET_BYTE_LENGTH + 1))
SCOPE_ID = trusted()["scope_id"]


def calls_of(provider):
    return (len(provider.create_contexts), len(provider.unwrap_contexts))


def stored_seed(sealed, authenticator_id):
    return {
        "id": authenticator_id,
        "version": 1,
        "aad_version": sealed.aad_version,
        "dek_id": sealed.dek_id,
        "provider_id": sealed.wrapped.provider_id,
        "kek_id": sealed.wrapped.kek_id,
        "kek_version": sealed.wrapped.kek_version,
        "wrapped_key": sealed.wrapped.wrapped_key,
        "payload": sealed.payload,
    }


def test_sealing_an_authenticator_seed_stays_in_budget():
    provider = RecordingProvider()

    seeds.seal_totp_seed(provider, scope_id=SCOPE_ID, authenticator_id=4, seed=SEED)

    assert calls_of(provider) == KMS_CALL_BUDGET["authenticator_seed_seal"]


def test_a_login_with_totp_opens_the_seed_with_one_decrypt():
    sealing = RecordingProvider()
    sealed = seeds.seal_totp_seed(sealing, scope_id=SCOPE_ID, authenticator_id=4, seed=SEED)
    provider = RecordingProvider()

    assert seeds.open_totp_seed(provider, stored_seed(sealed, 4), scope_id=SCOPE_ID) == SEED

    assert calls_of(provider) == KMS_CALL_BUDGET["authenticator_seed_open"]


def test_one_business_field_costs_one_call_each_way():
    sealing = RecordingProvider()
    sealed = env.seal_field(sealing, plaintext=b"synthetic street 7", **trusted())
    assert calls_of(sealing) == KMS_CALL_BUDGET["business_field_seal"]

    opening = RecordingProvider()
    assert env.open_field(opening, sealed, **trusted()) == b"synthetic street 7"
    assert calls_of(opening) == KMS_CALL_BUDGET["business_field_open"]


def test_a_failed_open_is_never_retried_against_the_key_service():
    # A refused key answer is final for the request: one call, no loop.
    sealing = RecordingProvider()
    sealed = env.seal_field(sealing, plaintext=b"synthetic street 7", **trusted())
    provider = RecordingProvider()
    provider.unwrap_error = RuntimeError("key service unavailable")

    with pytest.raises(Exception):
        env.open_field(provider, sealed, **trusted())

    assert calls_of(provider) == (0, 1)


def called_names(function_node):
    names = []
    for node in ast.walk(function_node):
        if not isinstance(node, ast.Call):
            continue
        target = node.func
        if isinstance(target, ast.Name):
            names.append(target.id)
        elif isinstance(target, ast.Attribute):
            names.append(target.attr)
    return names


def key_service_calls_in_work_functions(root, packages):
    found = []
    for package in packages:
        for path in sorted((root / package).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef):
                    continue
                if node.name not in WORK_FUNCTION_NAMES:
                    continue
                for name in called_names(node):
                    if name in KEY_SERVICE_FUNCTIONS:
                        relative = str(path.relative_to(root))
                        found.append(relative + ":" + str(node.lineno) + " " + name)
    return found


def test_no_unit_of_work_calls_the_key_service():
    # The key service is called before or after the transaction, so a
    # retry of the unit of work (40001, 40P01) makes no new KMS call.
    assert key_service_calls_in_work_functions(PROJECT_ROOT, WORK_PACKAGES) == []


def test_the_scan_finds_a_planted_key_service_call(tmp_path):
    package = tmp_path / "carelog" / "services"
    package.mkdir(parents=True)
    (package / "planted.py").write_text(
        "def add(access):\n"
        "    def work(cursor):\n"
        "        return protector.protect(nickname='x')\n"
        "    return work\n",
        encoding="utf-8",
    )

    found = key_service_calls_in_work_functions(tmp_path, ("carelog/services",))

    assert found == ["carelog/services/planted.py:2 protect"]


def test_the_scan_sees_the_real_units_of_work():
    # Not trivially empty: the services define many units of work.
    count = 0
    for package in WORK_PACKAGES:
        for path in sorted((PROJECT_ROOT / package).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and node.name in WORK_FUNCTION_NAMES:
                    count = count + 1

    assert count >= 20


# Indirect calls: a unit of work must not reach the key service through
# any chain of the package's own functions either. The call graph is built
# by name over every function of the package, so it over-approximates: a
# name shared by many functions follows all of them. A false alarm is
# therefore possible; a missed path through the package's own code is not
# (calls through a variable that holds a function are covered by the
# dynamic tests).

PACKAGE_DIRECTORY = "carelog"

# protect and reveal are also the names of unrelated methods. Instead of
# leaving the names out, the exact call sites that are known not to reach
# the key service are allowed here, as (file, calling function, name). Any
# other protect or reveal on a path from a unit of work is reported; a new
# false alarm is added to this list visibly, in review (security layer,
# review of 1c0e252).
KNOWN_NON_KEY_CALLS = (
    # DatabaseSecret.reveal: the password of a PostgreSQL connection
    ("carelog/database/postgres_connection.py", "open_database_connection", "reveal"),
    ("carelog/database/database_settings.py", "_check_production_settings", "reveal"),
)


def index_functions(root):
    functions = {}
    for path in sorted((root / PACKAGE_DIRECTORY).rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name not in functions:
                    functions[node.name] = []
                functions[node.name].append((str(path.relative_to(root)), node))
    return functions


def key_service_paths_from_work_functions(root):
    functions = index_functions(root)
    found = []
    for name in WORK_FUNCTION_NAMES:
        for path, work in functions.get(name, []):
            if not path.startswith(WORK_PACKAGES):
                continue
            reached = reach_key_service(work, functions, path)
            if reached is not None:
                found.append(path + ":" + str(work.lineno) + " " + " -> ".join(reached))
    return found


def reach_key_service(start, functions, start_path):
    # Breadth-first over called names; returns the first chain that ends in
    # a key service function, or None. A call that is a known non-key call
    # of KNOWN_NON_KEY_CALLS is not reported.
    queue = [(start, start_path, [])]
    seen = set()
    while queue:
        node, path, chain = queue.pop(0)
        for name in called_names(node):
            if name in KEY_SERVICE_FUNCTIONS:
                if (path, node.name, name) not in KNOWN_NON_KEY_CALLS:
                    return chain + [name]
                continue
            if name in seen or name in WORK_FUNCTION_NAMES:
                continue
            seen.add(name)
            for definition_path, definition in functions.get(name, []):
                queue.append((definition, definition_path, chain + [name]))
    return None


def test_no_unit_of_work_reaches_the_key_service_through_other_functions():
    assert key_service_paths_from_work_functions(PROJECT_ROOT) == []


def test_the_indirect_scan_follows_a_planted_chain(tmp_path):
    package = tmp_path / "carelog" / "services"
    package.mkdir(parents=True)
    (package / "planted.py").write_text(
        "def store_value(cursor, value):\n"
        "    return prepare(value)\n"
        "def prepare(value):\n"
        "    return seal_field(provider, plaintext=value)\n"
        "def add(access):\n"
        "    def work(cursor):\n"
        "        return store_value(cursor, 'x')\n"
        "    return work\n",
        encoding="utf-8",
    )

    found = key_service_paths_from_work_functions(tmp_path)

    assert found == ["carelog/services/planted.py:6 store_value -> prepare -> seal_field"]


def test_the_indirect_scan_reaches_deep_into_the_package():
    # Not vacuous: from the units of work the scan reaches the connection
    # code, the authorization and the repositories.
    functions = index_functions(PROJECT_ROOT)
    reached = set()
    for path, work in functions["work"]:
        queue = [work]
        while queue:
            node = queue.pop(0)
            for name in called_names(node):
                if name in reached or name in WORK_FUNCTION_NAMES:
                    continue
                reached.add(name)
                for definition_path, definition in functions.get(name, []):
                    queue.append(definition)

    assert "authorize_write" in reached
    assert "get_postgres_connection" in reached
    assert len(reached) > 100


def test_a_planted_protect_call_of_a_helper_is_reported(tmp_path):
    # The method names protect and reveal are followed too: only the exact
    # known call sites are allowed.
    package = tmp_path / "carelog" / "services"
    package.mkdir(parents=True)
    (package / "planted.py").write_text(
        "def store_nickname(cursor, components, value):\n"
        "    return components.protector.protect(nickname=value)\n"
        "def add(access):\n"
        "    def work(cursor):\n"
        "        return store_nickname(cursor, None, 'x')\n"
        "    return work\n",
        encoding="utf-8",
    )

    found = key_service_paths_from_work_functions(tmp_path)

    assert found == ["carelog/services/planted.py:4 store_nickname -> protect"]


def test_every_known_non_key_call_still_exists():
    # A stale entry would hide nothing today but could hide a later call.
    functions = index_functions(PROJECT_ROOT)
    for path, function_name, called in KNOWN_NON_KEY_CALLS:
        found = False
        for definition_path, definition in functions.get(function_name, []):
            if definition_path == path and called in called_names(definition):
                found = True
        assert found, (path, function_name, called)
