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
