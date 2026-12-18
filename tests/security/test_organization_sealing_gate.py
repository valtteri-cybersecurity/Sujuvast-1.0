"""The closed write gate of AAD version 2 (SEC-INTEGRATION-FINAL).

AAD version 2 is accepted as passive code only: no value may be sealed under
it before disaster recovery and the other activation conditions are met.
envelope.ORGANIZATION_SEALING_ENABLED is shipped False, like
database_settings.DSQL_PRODUCTION_ENABLED, and only a reviewed code change can
open it. These tests run with the shipped value, except where one opens the
gate for a single step with monkeypatch to build a version 2 value. No
database, network or cloud service is used. All values are synthetic.
"""

import ast
import secrets
from pathlib import Path

import pytest

from carelog.security import aad
from carelog.security import envelope as env
from carelog.security import envelope_reseal as reseal
from carelog.security import key_management as km
from carelog.security import key_rotation as rot
from carelog.security import mfa_seed_protection as seeds
from carelog.security.dev_key_maintenance import DevMaintenanceKeyProvider
from carelog.security.dev_key_provider import DevKeyProvider
from carelog.security.dev_keyring import DevKey
from carelog.security.dev_keyring import DevKeyring
from carelog.security.envelope_verifier import EnvelopeVerifier
from carelog.security.errors import KeyUnavailableError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PACKAGE_ROOT = PROJECT_ROOT / "carelog"
ENVELOPE_PATH = PACKAGE_ROOT / "security" / "envelope.py"

# Read when this module is imported, before any test can change it
SHIPPED_ORGANIZATION_SEALING_ENABLED = env.ORGANIZATION_SEALING_ENABLED

CLOSED_MESSAGE = "organization field sealing is not enabled"
SCOPE_ID = bytes(range(1, 17))
FIELD = aad.SAVED_TRIP_START_LOCATION
RECORD_ID = 10
REVISION = 3
PLAINTEXT = b"synthetic start location"
BINDING = aad.OrganizationBinding(organization_id=7, client_id=5, profile_type=0)
OLD_KEY_BYTES = bytes(range(1, 33))
NEW_KEY_BYTES = bytes(range(33, 65))
SEED_KEY_BYTES = bytes(range(65, 97))


def keyring(rotated=False):
    seed_key = DevKey(
        key_purpose=km.KEY_PURPOSE_AUTHENTICATOR_SEED,
        kek_id="gate-seed-kek",
        kek_version=1,
        key_bytes=SEED_KEY_BYTES,
    )
    if not rotated:
        old_key = DevKey(
            key_purpose=km.KEY_PURPOSE_BUSINESS_FIELD,
            kek_id="gate-kek",
            kek_version=1,
            key_bytes=OLD_KEY_BYTES,
        )
        return DevKeyring(environment="test", keys=(old_key, seed_key))
    old_key = DevKey(
        key_purpose=km.KEY_PURPOSE_BUSINESS_FIELD,
        kek_id="gate-kek",
        kek_version=1,
        key_bytes=OLD_KEY_BYTES,
        key_state="decrypt-only",
    )
    new_key = DevKey(
        key_purpose=km.KEY_PURPOSE_BUSINESS_FIELD,
        kek_id="gate-kek",
        kek_version=2,
        key_bytes=NEW_KEY_BYTES,
    )
    return DevKeyring(environment="test", keys=(old_key, new_key, seed_key))


class CountingProvider:
    """Passes calls to a development provider and counts them."""

    def __init__(self, inner):
        self.inner = inner
        self.creates = 0
        self.unwraps = 0

    @property
    def provider_id(self):
        return self.inner.provider_id

    def create_data_key(self, *, context):
        self.creates = self.creates + 1
        return self.inner.create_data_key(context=context)

    def unwrap_data_key(self, wrapped, *, context):
        self.unwraps = self.unwraps + 1
        return self.inner.unwrap_data_key(wrapped, context=context)


class Forbidden:
    """Fails the test when it is called."""

    def __init__(self):
        self.calls = 0

    def __call__(self, *args, **kwargs):
        self.calls = self.calls + 1
        raise AssertionError("must not be called while the gate is closed")


class CountingStore:
    """One stored value in memory; counts every read and write."""

    def __init__(self, stored):
        self.current = stored
        self.reads = 0
        self.writes = 0

    def read_envelope(self, location):
        self.reads = self.reads + 1
        return self.current

    def replace_envelope(self, location, *, expected_generation, expected_wrapped, new_envelope):
        if self.current.generation != expected_generation:
            return False
        if self.current.envelope.wrapped != expected_wrapped:
            return False
        self.current = rot.StoredEnvelope(
            generation=self.current.generation + 1,
            revision=self.current.revision,
            envelope=new_envelope,
        )
        self.writes = self.writes + 1
        return True


def seal_values(**overrides):
    values = {
        "scope_id": SCOPE_ID,
        "field": FIELD,
        "record_id": RECORD_ID,
        "revision": REVISION,
        "binding": BINDING,
        "plaintext": PLAINTEXT,
    }
    for name in overrides:
        values[name] = overrides[name]
    return values


def open_values():
    return {
        "scope_id": SCOPE_ID,
        "field": FIELD,
        "record_id": RECORD_ID,
        "revision": REVISION,
        "binding": BINDING,
    }


def sealed_with_the_gate_opened_once(monkeypatch, provider):
    # A version 2 value made for a test: the gate is open for this one call
    with monkeypatch.context() as patch:
        patch.setattr(env, "ORGANIZATION_SEALING_ENABLED", True)
        sealed = env.seal_organization_field(provider, **seal_values())
    assert env.ORGANIZATION_SEALING_ENABLED is False
    return sealed


# The shipped value


def test_the_gate_is_shipped_closed():
    assert SHIPPED_ORGANIZATION_SEALING_ENABLED is False
    assert env.ORGANIZATION_SEALING_ENABLED is False


def test_the_gate_is_false_in_the_source_and_assigned_nowhere_else():
    # Exactly one assignment, a literal False, in envelope.py; no module of
    # the package assigns it or reads it from the environment
    tree = ast.parse(ENVELOPE_PATH.read_text(encoding="utf-8"))
    values = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id == "ORGANIZATION_SEALING_ENABLED":
                values.append(node.value)
    assert len(values) == 1
    assert isinstance(values[0], ast.Constant)
    assert values[0].value is False
    # envelope.py reads no environment variable and no setting at all
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            assert node.attr not in ("environ", "getenv")
        if isinstance(node, ast.Name):
            assert node.id not in ("os", "environ", "getenv")
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name != "os"

    # The rest of the repository: test_no_other_module_writes_or_names_the_gate.
    # Honest limit of that scan: a name built at run time (concatenated or
    # encoded) or reached through getattr chains is not seen; it is a review
    # tripwire, not a proof.


# Every non-test Python file of the repository: hidden directories (.venv,
# .git, ...), every "tests" directory and installed packages are skipped
SKIPPED_PARTS = ("tests", "node_modules", "site-packages", "__pycache__")
GATE_NAME = "ORGANIZATION_SEALING_ENABLED"
GATE_MODULE = "carelog/security/envelope.py"


def non_test_python_files():
    found = []
    for path in sorted(PROJECT_ROOT.rglob("*.py")):
        relative_parts = path.relative_to(PROJECT_ROOT).parts
        skipped = False
        for part in relative_parts:
            if part.startswith(".") or part in SKIPPED_PARTS:
                skipped = True
        if not skipped:
            found.append(path)
    return found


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


def gate_uses(tree):
    # Every use of the gate other than a plain read: an assignment, an
    # augmented or annotated assignment or a deletion by name or attribute, a
    # "global" of it, a keyword argument named like it (mock.patch.multiple)
    # and every string constant that holds the name (setattr and
    # monkeypatch.setattr with the name, a dotted mock.patch target,
    # vars(module)[...] and a variable that holds the name for setattr). A
    # docstring that only mentions the name is not a use.
    found = []
    docstrings = docstring_ids(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == GATE_NAME:
            if not isinstance(node.ctx, ast.Load):
                found.append("name " + type(node.ctx).__name__)
        if isinstance(node, ast.Attribute) and node.attr == GATE_NAME:
            if not isinstance(node.ctx, ast.Load):
                found.append("attribute " + type(node.ctx).__name__)
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            if GATE_NAME in node.names:
                found.append("global")
        if isinstance(node, ast.keyword) and node.arg == GATE_NAME:
            found.append("keyword")
        if isinstance(node, ast.Constant) and type(node.value) is str:
            if GATE_NAME in node.value and id(node) not in docstrings:
                found.append("string")
    return found


def gate_writes(tree):
    # The number of uses of the gate other than a plain read
    return len(gate_uses(tree))


def test_no_other_module_writes_or_names_the_gate():
    files = non_test_python_files()
    relatives = []
    problems = []
    for path in files:
        relative = path.relative_to(PROJECT_ROOT).as_posix()
        relatives.append(relative)
        if relative == GATE_MODULE:
            continue
        for use in gate_uses(ast.parse(path.read_text(encoding="utf-8"))):
            problems.append(relative + ": " + use)

    assert problems == []
    # The scan reaches beyond the package, and the tests are not scanned
    assert GATE_MODULE in relatives
    assert "devtools/local_app.py" in relatives
    for relative in relatives:
        assert relative.startswith("tests/") is False


PLANTED_GATE_WRITES = [
    ("assignment-by-attribute", "envelope.ORGANIZATION_SEALING_ENABLED = True"),
    ("assignment-by-name", "ORGANIZATION_SEALING_ENABLED = 1"),
    ("augmented-assignment", "envelope.ORGANIZATION_SEALING_ENABLED |= True"),
    ("annotated-assignment", "ORGANIZATION_SEALING_ENABLED: bool = True"),
    ("deletion", "del envelope.ORGANIZATION_SEALING_ENABLED"),
    ("global", "def opener():\n    global ORGANIZATION_SEALING_ENABLED\n"),
    ("setattr", "setattr(envelope, 'ORGANIZATION_SEALING_ENABLED', True)"),
    ("monkeypatch-setattr", "monkeypatch.setattr(envelope, 'ORGANIZATION_SEALING_ENABLED', True)"),
    (
        "monkeypatch-dotted",
        "monkeypatch.setattr('carelog.security.envelope.ORGANIZATION_SEALING_ENABLED', True)",
    ),
    ("mock-patch-dotted", "mock.patch('carelog.security.envelope.ORGANIZATION_SEALING_ENABLED', True)"),
    ("mock-patch-multiple", "mock.patch.multiple(envelope, ORGANIZATION_SEALING_ENABLED=True)"),
    ("vars-item", "vars(envelope)['ORGANIZATION_SEALING_ENABLED'] = True"),
    (
        "setattr-with-variable",
        "NAME = 'ORGANIZATION_SEALING_ENABLED'\nsetattr(envelope, NAME, True)\n",
    ),
]


def planted_ids(cases):
    ids = []
    for case in cases:
        ids.append(case[0])
    return ids


@pytest.mark.parametrize(("label", "source"), PLANTED_GATE_WRITES, ids=planted_ids(PLANTED_GATE_WRITES))
def test_the_gate_detector_finds_each_planted_write(label, source):
    assert gate_writes(ast.parse(source)) >= 1


def test_the_gate_detector_accepts_a_plain_read_and_a_docstring():
    plain_read = "value = envelope.ORGANIZATION_SEALING_ENABLED\nif ORGANIZATION_SEALING_ENABLED:\n    pass\n"
    docstring = (
        '"""The reseal is refused while ORGANIZATION_SEALING_ENABLED is closed."""\n'
        "def reseal():\n"
        '    """Refused while envelope.ORGANIZATION_SEALING_ENABLED is False."""\n'
        "    return None\n"
    )

    assert gate_writes(ast.parse(plain_read)) == 0
    assert gate_writes(ast.parse(docstring)) == 0


def test_the_gate_writer_detector_finds_a_planted_write():
    assert gate_writes(ast.parse("envelope.ORGANIZATION_SEALING_ENABLED = True")) == 1
    assert gate_writes(ast.parse("ORGANIZATION_SEALING_ENABLED = 1")) == 1
    assert gate_writes(ast.parse("setattr(envelope, 'ORGANIZATION_SEALING_ENABLED', True)")) == 1
    assert gate_writes(ast.parse("value = envelope.ORGANIZATION_SEALING_ENABLED")) == 0


# The closed gate refuses


def test_a_closed_gate_refuses_before_any_random_value_aad_or_key_call(monkeypatch):
    provider = CountingProvider(DevKeyProvider(keyring=keyring()))
    random_source = Forbidden()
    aad_builder = Forbidden()
    monkeypatch.setattr(secrets, "token_bytes", random_source)
    monkeypatch.setattr(env, "build_organization_field_aad", aad_builder)

    with pytest.raises(KeyUnavailableError) as raised:
        env.seal_organization_field(provider, **seal_values())

    assert str(raised.value) == CLOSED_MESSAGE
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None
    assert provider.creates == 0
    assert provider.unwraps == 0
    assert random_source.calls == 0
    assert aad_builder.calls == 0


def test_a_closed_gate_is_the_first_check_even_for_invalid_input():
    provider = CountingProvider(DevKeyProvider(keyring=keyring()))

    with pytest.raises(KeyUnavailableError) as raised:
        env.seal_organization_field(provider, **seal_values(binding=None, plaintext="text"))

    assert str(raised.value) == CLOSED_MESSAGE
    assert provider.creates == 0


@pytest.mark.parametrize(
    "value",
    [1, "True", "yes", [True], (True,), 1.0],
    ids=["one", "text-true", "text-yes", "list", "tuple", "float"],
)
def test_a_truthy_value_that_is_not_true_does_not_open_the_gate(monkeypatch, value):
    provider = CountingProvider(DevKeyProvider(keyring=keyring()))
    monkeypatch.setattr(env, "ORGANIZATION_SEALING_ENABLED", value)

    with pytest.raises(KeyUnavailableError) as raised:
        env.seal_organization_field(provider, **seal_values())

    assert str(raised.value) == CLOSED_MESSAGE
    assert provider.creates == 0


def test_only_the_exact_value_true_opens_the_gate(monkeypatch):
    provider = CountingProvider(DevKeyProvider(keyring=keyring()))
    monkeypatch.setattr(env, "ORGANIZATION_SEALING_ENABLED", True)

    assert env.require_organization_sealing() is None
    sealed = env.seal_organization_field(provider, **seal_values())

    assert sealed.aad_version == 2
    assert provider.creates == 1


# Opening and the maintenance operations


def test_opening_a_version_2_value_is_not_gated(monkeypatch):
    provider = CountingProvider(DevKeyProvider(keyring=keyring()))
    sealed = sealed_with_the_gate_opened_once(monkeypatch, provider)

    assert env.open_organization_field(provider, sealed, **open_values()) == PLAINTEXT


def test_the_reseal_of_a_version_2_value_is_refused_and_changes_nothing(monkeypatch):
    sealed = sealed_with_the_gate_opened_once(
        monkeypatch, DevKeyProvider(keyring=keyring())
    )
    stored = rot.StoredEnvelope(generation=1, revision=REVISION, envelope=sealed)
    store = CountingStore(stored)
    reader = CountingProvider(DevKeyProvider(keyring=keyring(rotated=True)))
    sealer = CountingProvider(DevKeyProvider(keyring=keyring(rotated=True)))
    location = rot.FieldLocation(scope_id=SCOPE_ID, field=FIELD, record_id=RECORD_ID, binding=BINDING)
    task = reseal.ResealTask(
        location=location,
        revision=REVISION,
        expected_generation=1,
        expected_wrapped=sealed.wrapped,
        expected_dek_id=sealed.dek_id,
    )

    with pytest.raises(KeyUnavailableError) as raised:
        reseal.reseal_stored_envelope(
            store,
            reader=reader,
            sealer=sealer,
            verifier=EnvelopeVerifier(provider=reader),
            task=task,
        )

    assert str(raised.value) == CLOSED_MESSAGE
    assert store.current is stored
    assert store.reads == 0
    assert store.writes == 0
    assert reader.unwraps == 0
    assert sealer.creates == 0


def test_the_rewrap_of_an_existing_version_2_value_still_works_with_the_gate_closed(monkeypatch):
    # A rewrap writes no new data: only the wrapper of the same data key
    # changes, so an existing value stays readable during a KEK rotation
    sealed = sealed_with_the_gate_opened_once(
        monkeypatch, DevKeyProvider(keyring=keyring())
    )
    store = CountingStore(rot.StoredEnvelope(generation=1, revision=REVISION, envelope=sealed))
    runtime = DevKeyProvider(keyring=keyring(rotated=True))
    location = rot.FieldLocation(scope_id=SCOPE_ID, field=FIELD, record_id=RECORD_ID, binding=BINDING)
    task = rot.RewrapTask(
        location=location,
        revision=REVISION,
        expected_generation=1,
        expected_wrapped=sealed.wrapped,
        destination_kek_id="gate-kek",
        destination_kek_version=2,
    )

    outcome = rot.rewrap_stored_envelope(
        store,
        DevMaintenanceKeyProvider(keyring=keyring(rotated=True)),
        EnvelopeVerifier(provider=runtime),
        task,
    )

    after = store.current.envelope
    assert outcome == rot.OUTCOME_COMMITTED
    assert after.aad_version == 2
    assert after.dek_id == sealed.dek_id
    assert after.payload == sealed.payload
    assert after.wrapped.kek_version == 2
    assert env.open_organization_field(runtime, after, **open_values()) == PLAINTEXT


# Version 1 and the authenticator seed are not affected


def test_version_1_seal_open_and_reseal_work_with_the_gate_closed():
    provider = DevKeyProvider(keyring=keyring(rotated=True))
    sealed = env.seal_field(
        provider,
        scope_id=SCOPE_ID,
        field=FIELD,
        record_id=RECORD_ID,
        revision=REVISION,
        plaintext=PLAINTEXT,
    )
    assert sealed.aad_version == 1
    assert env.open_field(
        provider, sealed, scope_id=SCOPE_ID, field=FIELD, record_id=RECORD_ID, revision=REVISION
    ) == PLAINTEXT

    store = CountingStore(rot.StoredEnvelope(generation=1, revision=REVISION, envelope=sealed))
    task = reseal.ResealTask(
        location=rot.FieldLocation(scope_id=SCOPE_ID, field=FIELD, record_id=RECORD_ID),
        revision=REVISION,
        expected_generation=1,
        expected_wrapped=sealed.wrapped,
        expected_dek_id=sealed.dek_id,
    )
    outcome = reseal.reseal_stored_envelope(
        store, reader=provider, sealer=provider, verifier=EnvelopeVerifier(provider=provider), task=task
    )

    assert outcome == rot.OUTCOME_COMMITTED
    assert store.current.envelope.aad_version == 1


def test_the_authenticator_seed_works_with_the_gate_closed():
    provider = DevKeyProvider(keyring=keyring())
    seed = bytes(range(1, seeds.SECRET_BYTE_LENGTH + 1))

    sealed = seeds.seal_totp_seed(provider, scope_id=SCOPE_ID, authenticator_id=4, seed=seed)
    stored = {
        "id": 4,
        "version": 1,
        "aad_version": sealed.aad_version,
        "dek_id": sealed.dek_id,
        "provider_id": sealed.wrapped.provider_id,
        "kek_id": sealed.wrapped.kek_id,
        "kek_version": sealed.wrapped.kek_version,
        "wrapped_key": sealed.wrapped.wrapped_key,
        "payload": sealed.payload,
    }

    assert sealed.aad_version == 1
    assert seeds.open_totp_seed(provider, stored, scope_id=SCOPE_ID) == seed
