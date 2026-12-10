"""SEC-COST-01 local measurement harness.

Counts the KMS operations that the real CareLog key provider adapters make
through an instrumented, in-memory KMS test client. Nothing here talks to AWS,
to a database or to a network. All keys, ARNs and data are synthetic.

Run from the repository root (read only):

    PYTHONPATH=<worktree> python3 measure.py <output.json>
"""

import json
import os
import statistics
import sys
import threading
import time
import types
from concurrent.futures import ThreadPoolExecutor

from carelog.security import aad
from carelog.security import aead
from carelog.security import envelope as env
from carelog.security import envelope_reseal as reseal
from carelog.security import envelope_verifier as verifier_module
from carelog.security import key_maintenance_policy as privileged
from carelog.security import key_management as km
from carelog.security import key_registry as kr
from carelog.security import key_rotation as rot
from carelog.security import kms_key_provider as kms
from carelog.security import mfa_seed_protection as seed_protection
from carelog.security import totp
from carelog.security.dev_key_provider import DevKeyProvider
from carelog.security.errors import EncryptedDataError
from carelog.security.errors import KeyUnavailableError

PROVIDER_ID = "fake-kms"
PROFILE = "kms-context-v1"
BUSINESS = km.KEY_PURPOSE_BUSINESS_FIELD
MFA = km.KEY_PURPOSE_AUTHENTICATOR_SEED
ARN_BUSINESS_V1 = "arn:aws:kms:eu-north-1:000000000000:key/FAKE-business-1"
ARN_BUSINESS_V2 = "arn:aws:kms:eu-north-1:000000000000:key/FAKE-business-2"
ARN_BUSINESS_NEW = "arn:aws:kms:eu-north-1:000000000000:key/FAKE-business-new"
ARN_MFA_V1 = "arn:aws:kms:eu-north-1:000000000000:key/FAKE-mfa-1"
SCOPE_ID = bytes(range(0xA0, 0xB0))

OP_GENERATE = "GenerateDataKey"
OP_DECRYPT = "Decrypt"
OP_REENCRYPT = "ReEncrypt"
KNOWN_OPERATIONS = (OP_GENERATE, OP_DECRYPT, OP_REENCRYPT)

# The size of a real KMS CiphertextBlob of an AES-256 data key under a
# symmetric key. An assumption for the storage estimate only.
SIMULATED_BLOB_BYTES = 184

SCALE_SIZES = (1, 10, 50, 100, 500, 1000, 10000)

CLIENT_NAME_FIELDS = (aad.CLIENT_FIRST_NAME, aad.CLIENT_LAST_NAME)
CLIENT_ALL_FIELDS = (
    aad.CLIENT_FIRST_NAME,
    aad.CLIENT_LAST_NAME,
    aad.CLIENT_PHONE,
    aad.CLIENT_EMAIL,
    aad.CLIENT_STREET_ADDRESS,
    aad.CLIENT_POSTAL_CODE,
    aad.CLIENT_CITY,
)


class FakeServiceError(Exception):
    def __init__(self, response):
        super().__init__("fake service error")
        self.response = response


class FakeTransportError(Exception):
    pass


class FakeBackendError(Exception):
    pass


ERROR_TYPES = kms.KmsErrorTypes(
    service_error=FakeServiceError,
    transient_errors=(FakeTransportError,),
    backend_error=FakeBackendError,
)


def service_error(code):
    return FakeServiceError({"Error": {"Code": code}})


class FakeConfig:
    def __init__(self):
        self.connect_timeout = 1.0
        self.read_timeout = 2.0
        self.retries = {"total_max_attempts": 1, "mode": "standard"}


class FakeMeta:
    def __init__(self):
        self.config = FakeConfig()


class CountingKmsClient:
    """An in-memory KMS that counts every attempt of every operation.

    A scripted outcome (an exception) is used first, in order. Any method that
    the adapters call and that is not one of the three known operations is
    recorded in other_operations, so an unexpected KMS call cannot be missed.
    """

    def __init__(self):
        self.meta = FakeMeta()
        self.lock = threading.Lock()
        self.attempts = {}
        self.successes = {}
        self.failures = {}
        self.other_operations = {}
        self.scripts = {}
        self.store = {}
        for name in KNOWN_OPERATIONS:
            self.attempts[name] = 0
            self.successes[name] = 0
            self.failures[name] = 0
            self.scripts[name] = []

    def __getattr__(self, name):
        # Only reached for attributes that do not exist: an unknown KMS call.
        if name.startswith("_"):
            raise AttributeError(name)
        others = self.__dict__.get("other_operations")
        if others is not None:
            others[name] = others.get(name, 0) + 1
        raise AttributeError(name)

    def script(self, operation, *outcomes):
        for outcome in outcomes:
            self.scripts[operation].append(outcome)

    def reset_counts(self):
        with self.lock:
            for name in KNOWN_OPERATIONS:
                self.attempts[name] = 0
                self.successes[name] = 0
                self.failures[name] = 0
            self.other_operations.clear()

    def snapshot(self):
        with self.lock:
            return {
                "attempts": dict(self.attempts),
                "successes": dict(self.successes),
                "failures": dict(self.failures),
                "other_operations": dict(self.other_operations),
            }

    def _begin(self, operation):
        with self.lock:
            self.attempts[operation] = self.attempts[operation] + 1
            outcome = None
            if len(self.scripts[operation]) > 0:
                outcome = self.scripts[operation].pop(0)
            if outcome is not None:
                self.failures[operation] = self.failures[operation] + 1
        if outcome is not None:
            raise outcome

    def _succeed(self, operation, fields):
        with self.lock:
            self.successes[operation] = self.successes[operation] + 1
        response = dict(fields)
        response["ResponseMetadata"] = {"HTTPStatusCode": 200, "RetryAttempts": 0}
        return response

    def _fail(self, operation, code):
        with self.lock:
            self.failures[operation] = self.failures[operation] + 1
        raise service_error(code)

    def generate_data_key(self, **request):
        self._begin(OP_GENERATE)
        plaintext = os.urandom(32)
        blob = os.urandom(SIMULATED_BLOB_BYTES)
        context = dict(request["EncryptionContext"])
        with self.lock:
            self.store[blob] = (request["KeyId"], context, plaintext)
        return self._succeed(
            OP_GENERATE,
            {"KeyId": request["KeyId"], "Plaintext": plaintext, "CiphertextBlob": blob},
        )

    def decrypt(self, **request):
        self._begin(OP_DECRYPT)
        with self.lock:
            stored = self.store.get(request["CiphertextBlob"])
        if stored is None:
            self._fail(OP_DECRYPT, "InvalidCiphertextException")
        key_id, context, plaintext = stored
        if key_id != request["KeyId"] or context != request["EncryptionContext"]:
            self._fail(OP_DECRYPT, "IncorrectKeyException")
        return self._succeed(
            OP_DECRYPT,
            {
                "KeyId": key_id,
                "Plaintext": plaintext,
                "EncryptionAlgorithm": request["EncryptionAlgorithm"],
            },
        )

    def re_encrypt(self, **request):
        self._begin(OP_REENCRYPT)
        with self.lock:
            stored = self.store.get(request["CiphertextBlob"])
        if stored is None:
            self._fail(OP_REENCRYPT, "InvalidCiphertextException")
        key_id, context, plaintext = stored
        if key_id != request["SourceKeyId"]:
            self._fail(OP_REENCRYPT, "IncorrectKeyException")
        if context != request["SourceEncryptionContext"]:
            self._fail(OP_REENCRYPT, "IncorrectKeyException")
        blob = os.urandom(SIMULATED_BLOB_BYTES)
        destination_context = dict(request["DestinationEncryptionContext"])
        with self.lock:
            self.store[blob] = (request["DestinationKeyId"], destination_context, plaintext)
        return self._succeed(
            OP_REENCRYPT,
            {
                "CiphertextBlob": blob,
                "SourceKeyId": request["SourceKeyId"],
                "KeyId": request["DestinationKeyId"],
                "SourceEncryptionAlgorithm": request["SourceEncryptionAlgorithm"],
                "DestinationEncryptionAlgorithm": request["DestinationEncryptionAlgorithm"],
            },
        )


class RecordingSleep:
    """Records the requested waits and does not wait."""

    def __init__(self):
        self.requested = []

    def __call__(self, seconds):
        self.requested.append(seconds)


def make_entry(key_purpose, kek_id, kek_version, key_state, backend_reference):
    return kr.KeyEntry(
        provider_id=PROVIDER_ID,
        kek_id=kek_id,
        kek_version=kek_version,
        key_purpose=key_purpose,
        backend_reference=backend_reference,
        context_profile=PROFILE,
        key_state=key_state,
        owner_role="security-operations",
        backup_dependency="database-backups",
    )


def make_old_registry():
    entries = [
        make_entry(BUSINESS, "business-kek", 1, "active", ARN_BUSINESS_V1),
        make_entry(MFA, "mfa-kek", 1, "active", ARN_MFA_V1),
    ]
    return kr.KeyRegistry(environment="test", entries=entries)


def make_rotated_registry():
    entries = [
        make_entry(BUSINESS, "business-kek", 1, "decrypt-only", ARN_BUSINESS_V1),
        make_entry(BUSINESS, "business-kek", 2, "active", ARN_BUSINESS_V2),
        make_entry(MFA, "mfa-kek", 1, "active", ARN_MFA_V1),
    ]
    return kr.KeyRegistry(environment="test", entries=entries)


def make_replaced_registry():
    entries = [
        make_entry(BUSINESS, "business-kek", 1, "decrypt-only", ARN_BUSINESS_V1),
        make_entry(BUSINESS, "business-new", 1, "active", ARN_BUSINESS_NEW),
        make_entry(MFA, "mfa-kek", 1, "active", ARN_MFA_V1),
    ]
    return kr.KeyRegistry(environment="test", entries=entries)


def find_entry(registry, kek_id, kek_version):
    for entry in registry.entries:
        if entry.kek_id == kek_id and entry.kek_version == kek_version:
            return entry
    raise AssertionError("missing entry")


def make_runtime(client, registry, capability, sleep=None):
    if sleep is None:
        sleep = RecordingSleep()
    return kms.KmsKeyProvider(
        client=client,
        registry=registry,
        provider_id=PROVIDER_ID,
        capability=capability,
        error_types=ERROR_TYPES,
        sleep=sleep,
    )


def make_maintenance(client, policy):
    return kms.KmsMaintenanceKeyProvider(
        client=client,
        policy=policy,
        provider_id=PROVIDER_ID,
        error_types=ERROR_TYPES,
        sleep=RecordingSleep(),
    )


def seal_fields(provider, fields, record_id, revision, value):
    envelopes = []
    for field in fields:
        sealed = env.seal_field(
            provider,
            scope_id=SCOPE_ID,
            field=field,
            record_id=record_id,
            revision=revision,
            plaintext=value,
        )
        envelopes.append((field, sealed))
    return envelopes


def open_fields(provider, envelopes, record_id, revision):
    for field, sealed in envelopes:
        env.open_field(
            provider,
            sealed,
            scope_id=SCOPE_ID,
            field=field,
            record_id=record_id,
            revision=revision,
        )


def counted(client, action):
    """Run action with fresh counters. Return the counts and the wall time."""
    client.reset_counts()
    started = time.perf_counter()
    action()
    elapsed = time.perf_counter() - started
    result = client.snapshot()
    result["local_seconds"] = round(elapsed, 6)
    return result


# 1. Per operation counts of the envelope API with the KMS adapter


def measure_envelope_primitives(results):
    client = CountingKmsClient()
    provider = make_runtime(client, make_old_registry(), kr.CAPABILITY_BUSINESS_RUNTIME)
    holder = {}

    def seal_one():
        holder["one"] = seal_fields(provider, (aad.VISIT_DESCRIPTION,), 1, 1, b"x" * 40)

    def open_one():
        open_fields(provider, holder["one"], 1, 1)

    def open_one_three_times():
        open_fields(provider, holder["one"], 1, 1)
        open_fields(provider, holder["one"], 1, 1)
        open_fields(provider, holder["one"], 1, 1)

    def seal_client_all():
        holder["client"] = seal_fields(provider, CLIENT_ALL_FIELDS, 7, 1, b"Synthetic")

    def open_client_all():
        open_fields(provider, holder["client"], 7, 1)

    def open_client_names():
        open_fields(provider, holder["client"][:2], 7, 1)

    results["primitive_seal_one_field"] = counted(client, seal_one)
    results["primitive_open_one_field"] = counted(client, open_one)
    results["primitive_open_same_field_three_times"] = counted(client, open_one_three_times)
    results["client_seal_7_fields"] = counted(client, seal_client_all)
    results["client_open_7_fields"] = counted(client, open_client_all)
    results["client_open_2_name_fields"] = counted(client, open_client_names)

    # Input errors are rejected before any KMS call.
    def rejected_before_kms():
        try:
            env.seal_field(
                provider,
                scope_id=SCOPE_ID,
                field=(1, 99, 1),
                record_id=1,
                revision=1,
                plaintext=b"x",
            )
        except ValueError:
            pass

    results["invalid_field_rejected_before_kms"] = counted(client, rejected_before_kms)

    # A wrong context reaches KMS (one Decrypt attempt) and is rejected there.
    def wrong_record():
        try:
            field, sealed = holder["one"][0]
            env.open_field(
                provider, sealed, scope_id=SCOPE_ID, field=field, record_id=2, revision=1
            )
        except EncryptedDataError:
            pass

    results["open_with_wrong_record_id"] = counted(client, wrong_record)


# 2. Scaling of list reads


def measure_scaling(results):
    scaling = {}
    profiles = (
        ("nimimalli_all_7_fields", CLIENT_ALL_FIELDS),
        ("nimimalli_names_2_fields", CLIENT_NAME_FIELDS),
        ("one_field_per_record", (aad.CLIENT_FIRST_NAME,)),
    )
    for name, fields in profiles:
        rows = []
        for size in SCALE_SIZES:
            client = CountingKmsClient()
            provider = make_runtime(
                client, make_old_registry(), kr.CAPABILITY_BUSINESS_RUNTIME
            )
            records = []
            for record_id in range(1, size + 1):
                records.append(seal_fields(provider, fields, record_id, 1, b"Synthetic"))
            write_counts = client.snapshot()

            def read_all():
                record_id = 0
                for envelopes in records:
                    record_id = record_id + 1
                    open_fields(provider, envelopes, record_id, 1)

            read_counts = counted(client, read_all)
            rows.append(
                {
                    "records": size,
                    "write_generate_data_key": write_counts["attempts"][OP_GENERATE],
                    "read_decrypt": read_counts["attempts"][OP_DECRYPT],
                    "read_local_seconds": read_counts["local_seconds"],
                }
            )
        scaling[name] = rows
    results["scaling"] = scaling


# 3. Failures, retries, timeouts and concurrency


def measure_failures(results):
    failures = {}
    cases = (
        ("throttled_once_then_ok", OP_DECRYPT, (service_error("ThrottlingException"),)),
        (
            "throttled_twice",
            OP_DECRYPT,
            (service_error("ThrottlingException"), service_error("ThrottlingException")),
        ),
        ("transport_timeout_once_then_ok", OP_DECRYPT, (FakeTransportError(),)),
        ("internal_error_once_then_ok", OP_DECRYPT, (service_error("KMSInternalException"),)),
        ("access_denied", OP_DECRYPT, (service_error("AccessDeniedException"),)),
        ("disabled_key", OP_DECRYPT, (service_error("DisabledException"),)),
        ("invalid_ciphertext", OP_DECRYPT, (service_error("InvalidCiphertextException"),)),
        ("backend_error", OP_DECRYPT, (FakeBackendError(),)),
        ("generate_throttled_once_then_ok", OP_GENERATE, (service_error("ThrottlingException"),)),
        (
            "generate_throttled_twice",
            OP_GENERATE,
            (service_error("ThrottlingException"), service_error("ThrottlingException")),
        ),
    )
    for name, operation, outcomes in cases:
        client = CountingKmsClient()
        sleep = RecordingSleep()
        provider = make_runtime(
            client, make_old_registry(), kr.CAPABILITY_BUSINESS_RUNTIME, sleep=sleep
        )
        sealed = seal_fields(provider, (aad.VISIT_DESCRIPTION,), 1, 1, b"x")
        client.reset_counts()
        client.script(operation, *outcomes)
        outcome = "ok"
        try:
            if operation == OP_DECRYPT:
                open_fields(provider, sealed, 1, 1)
            else:
                seal_fields(provider, (aad.VISIT_DESCRIPTION,), 2, 1, b"x")
        except KeyUnavailableError:
            outcome = "KeyUnavailableError"
        except EncryptedDataError:
            outcome = "EncryptedDataError"
        counts = client.snapshot()
        failures[name] = {
            "outcome": outcome,
            "attempts": counts["attempts"][operation],
            "successes": counts["successes"][operation],
            "failures": counts["failures"][operation],
            "retry_waits": list(sleep.requested),
        }
    results["failures_and_retries"] = failures

    # Concurrency: many threads open different and identical envelopes.
    client = CountingKmsClient()
    provider = make_runtime(client, make_old_registry(), kr.CAPABILITY_BUSINESS_RUNTIME)
    records = []
    for record_id in range(1, 201):
        records.append((record_id, seal_fields(provider, CLIENT_NAME_FIELDS, record_id, 1, b"n")))

    def open_record(item):
        open_fields(provider, item[1], item[0], 1)

    def run_parallel():
        with ThreadPoolExecutor(max_workers=16) as pool:
            # Every record is opened five times, in parallel.
            work = []
            for _round in range(5):
                for item in records:
                    work.append(item)
            for _done in pool.map(open_record, work):
                pass

    results["concurrent_200_records_x5_opens_2_fields"] = counted(client, run_parallel)


# 4. Key maintenance: rewrap, replacement (rekey of the KEK) and reseal


class MemoryStore:
    def __init__(self):
        self.rows = {}

    def put(self, location, stored):
        self.rows[(location.field, location.record_id)] = stored

    def read_envelope(self, location):
        return self.rows.get((location.field, location.record_id))

    def replace_envelope(
        self, location, *, expected_generation, expected_wrapped, new_envelope
    ):
        key = (location.field, location.record_id)
        current = self.rows.get(key)
        if current is None:
            return False
        if current.generation != expected_generation:
            return False
        if current.envelope.wrapped != expected_wrapped:
            return False
        self.rows[key] = rot.StoredEnvelope(
            generation=current.generation + 1,
            revision=current.revision,
            envelope=new_envelope,
        )
        return True


def build_store(client, count):
    provider = make_runtime(client, make_old_registry(), kr.CAPABILITY_BUSINESS_RUNTIME)
    store = MemoryStore()
    locations = []
    for record_id in range(1, count + 1):
        location = rot.FieldLocation(
            scope_id=SCOPE_ID, field=aad.VISIT_NOTE_CONTENT, record_id=record_id
        )
        sealed = env.seal_field(
            provider,
            scope_id=SCOPE_ID,
            field=aad.VISIT_NOTE_CONTENT,
            record_id=record_id,
            revision=1,
            plaintext=b"note",
        )
        store.put(location, rot.StoredEnvelope(generation=1, revision=1, envelope=sealed))
        locations.append(location)
    return store, locations


def measure_maintenance(results):
    count = 100
    maintenance_results = {}

    # KEK rewrap to a newer epoch of the same kek_id.
    client = CountingKmsClient()
    store, locations = build_store(client, count)
    registry = make_rotated_registry()
    policy = privileged.PrivilegedKeyPolicy(
        registry=registry,
        reencrypt_approved_entries=[
            find_entry(registry, "business-kek", 1),
            find_entry(registry, "business-kek", 2),
        ],
    )
    maintenance = make_maintenance(client, policy)
    verifier = verifier_module.EnvelopeVerifier(
        provider=make_runtime(client, registry, kr.CAPABILITY_BUSINESS_RUNTIME)
    )
    outcomes = {}

    def rewrap_all():
        for location in locations:
            stored = store.read_envelope(location)
            task = rot.RewrapTask(
                location=location,
                revision=1,
                expected_generation=stored.generation,
                expected_wrapped=stored.envelope.wrapped,
                destination_kek_id="business-kek",
                destination_kek_version=2,
            )
            outcome = rot.rewrap_stored_envelope(store, maintenance, verifier, task)
            outcomes[outcome] = outcomes.get(outcome, 0) + 1

    counts = counted(client, rewrap_all)
    counts["records"] = count
    counts["outcomes"] = dict(outcomes)
    maintenance_results["kek_rewrap_same_kek_id"] = counts

    # A repeated delivery of the same tasks: already applied, no KMS call.
    outcomes.clear()

    def rewrap_again():
        for location in locations:
            stored = store.read_envelope(location)
            task = rot.RewrapTask(
                location=location,
                revision=1,
                expected_generation=stored.generation,
                expected_wrapped=stored.envelope.wrapped,
                destination_kek_id="business-kek",
                destination_kek_version=2,
            )
            outcome = rot.rewrap_stored_envelope(store, maintenance, verifier, task)
            outcomes[outcome] = outcomes.get(outcome, 0) + 1

    counts = counted(client, rewrap_again)
    counts["records"] = count
    counts["outcomes"] = dict(outcomes)
    maintenance_results["kek_rewrap_repeated_delivery"] = counts

    # Replacement: move to another kek_id (a new KMS key).
    client = CountingKmsClient()
    store, locations = build_store(client, count)
    registry = make_replaced_registry()
    source = find_entry(registry, "business-kek", 1)
    destination = find_entry(registry, "business-new", 1)
    policy = privileged.PrivilegedKeyPolicy(
        registry=registry,
        reencrypt_approved_entries=[source, destination],
        approved_replacements=[
            privileged.KeyReplacement(source=source, destination=destination)
        ],
    )
    maintenance = make_maintenance(client, policy)
    verifier = verifier_module.EnvelopeVerifier(
        provider=make_runtime(client, registry, kr.CAPABILITY_BUSINESS_RUNTIME)
    )
    outcomes = {}

    def replace_all():
        for location in locations:
            stored = store.read_envelope(location)
            task = rot.RewrapTask(
                location=location,
                revision=1,
                expected_generation=stored.generation,
                expected_wrapped=stored.envelope.wrapped,
                destination_kek_id="business-new",
                destination_kek_version=1,
            )
            outcome = rot.rewrap_stored_envelope(store, maintenance, verifier, task)
            outcomes[outcome] = outcomes.get(outcome, 0) + 1

    counts = counted(client, replace_all)
    counts["records"] = count
    counts["outcomes"] = dict(outcomes)
    maintenance_results["kek_replacement_other_kek_id"] = counts

    # DEK reseal: new data key for every value.
    client = CountingKmsClient()
    store, locations = build_store(client, count)
    registry = make_old_registry()
    reader = make_runtime(client, registry, kr.CAPABILITY_BUSINESS_RUNTIME)
    sealer = make_runtime(client, registry, kr.CAPABILITY_BUSINESS_RUNTIME)
    verifier = verifier_module.EnvelopeVerifier(
        provider=make_runtime(client, registry, kr.CAPABILITY_BUSINESS_RUNTIME)
    )
    outcomes = {}

    def reseal_all():
        for location in locations:
            stored = store.read_envelope(location)
            task = reseal.ResealTask(
                location=location,
                revision=1,
                expected_generation=stored.generation,
                expected_wrapped=stored.envelope.wrapped,
                expected_dek_id=stored.envelope.dek_id,
            )
            outcome = reseal.reseal_stored_envelope(
                store, reader=reader, sealer=sealer, verifier=verifier, task=task
            )
            outcomes[outcome] = outcomes.get(outcome, 0) + 1

    counts = counted(client, reseal_all)
    counts["records"] = count
    counts["outcomes"] = dict(outcomes)
    maintenance_results["dek_reseal"] = counts

    # Verification of every envelope (one pass of the disaster recovery
    # integrity step uses the same open_field call per stored value).
    def verify_all():
        for location in locations:
            stored = store.read_envelope(location)
            verifier.verify_envelope(
                stored.envelope,
                scope_id=SCOPE_ID,
                field=location.field,
                record_id=location.record_id,
                revision=stored.revision,
            )

    counts = counted(client, verify_all)
    counts["records"] = count
    maintenance_results["verify_every_envelope_one_pass"] = counts

    results["maintenance"] = maintenance_results


# 5. The implemented runtime chain: MFA seed protection


def measure_mfa_seed_protection(results):
    client = CountingKmsClient()
    provider = make_runtime(client, make_old_registry(), kr.CAPABILITY_MFA_RUNTIME)
    seed = totp.generate_totp_secret()
    holder = {}

    def seal_seed():
        holder["sealed"] = seed_protection.seal_totp_seed(
            provider, scope_id=SCOPE_ID, authenticator_id=4242, seed=seed
        )

    def open_seed():
        sealed = holder["sealed"]
        stored = {
            "id": 4242,
            "version": 1,
            "aad_version": sealed.aad_version,
            "dek_id": sealed.dek_id,
            "provider_id": sealed.wrapped.provider_id,
            "kek_id": sealed.wrapped.kek_id,
            "kek_version": sealed.wrapped.kek_version,
            "wrapped_key": sealed.wrapped.wrapped_key,
            "payload": sealed.payload,
        }
        holder["opened"] = seed_protection.open_totp_seed(provider, stored, scope_id=SCOPE_ID)

    results["mfa_seal_totp_seed"] = counted(client, seal_seed)
    results["mfa_open_totp_seed"] = counted(client, open_seed)
    results["mfa_seed_roundtrip_ok"] = holder["opened"] == seed

    # The MFA workload cannot use the business key and the other way round:
    # the adapter refuses before any KMS call.
    business = make_runtime(client, make_old_registry(), kr.CAPABILITY_BUSINESS_RUNTIME)

    def cross_purpose():
        try:
            seed_protection.seal_totp_seed(
                business, scope_id=SCOPE_ID, authenticator_id=1, seed=seed
            )
        except KeyUnavailableError:
            pass

    results["mfa_seed_with_business_capability_refused"] = counted(client, cross_purpose)


def install_import_stubs():
    """Let the MFA service modules import without psycopg and argon2.

    Only the names that are imported at module level are provided. No stub is
    ever called: the database steps are replaced below, and no password is
    hashed.
    """

    class StubError(Exception):
        pass

    psycopg = types.ModuleType("psycopg")
    psycopg.Cursor = object
    psycopg.Connection = object
    psycopg.Error = StubError
    psycopg.OperationalError = StubError
    psycopg.InterfaceError = StubError
    psycopg.DatabaseError = StubError
    errors = types.ModuleType("psycopg.errors")

    def errors_getattr(name):
        return StubError

    errors.__getattr__ = errors_getattr
    psycopg.errors = errors
    psycopg.pq = types.ModuleType("psycopg.pq")
    psycopg.sql = types.ModuleType("psycopg.sql")
    sys.modules["psycopg"] = psycopg
    sys.modules["psycopg.errors"] = errors
    sys.modules["psycopg.pq"] = psycopg.pq
    sys.modules["psycopg.sql"] = psycopg.sql

    argon2 = types.ModuleType("argon2")
    exceptions = types.ModuleType("argon2.exceptions")
    exceptions.Argon2Error = StubError
    exceptions.InvalidHashError = StubError
    exceptions.VerifyMismatchError = StubError
    low_level = types.ModuleType("argon2.low_level")

    class StubType:
        ID = 2

    def refuse(*arguments, **named):
        raise AssertionError("the argon2 stub must not be called")

    low_level.Type = StubType
    low_level.hash_secret = refuse
    low_level.verify_secret = refuse
    argon2.exceptions = exceptions
    argon2.low_level = low_level
    sys.modules["argon2"] = argon2
    sys.modules["argon2.exceptions"] = exceptions
    sys.modules["argon2.low_level"] = low_level


def measure_mfa_service_chain(results):
    """Drive the real MFA service functions with the database steps replaced."""
    chain = {}
    try:
        install_import_stubs()
        from carelog.security import mfa_enrollment
        from carelog.security import mfa_service
    except Exception as error:
        chain["status"] = "not-measured: " + type(error).__name__
        results["mfa_service_chain"] = chain
        return

    rows = {}

    def run_work(connect, work, attempts):
        return work(None)[0]

    def fake_insert(
        cursor,
        authenticator_id,
        user_id,
        aad_version,
        dek_id,
        provider_id,
        kek_id,
        kek_version,
        wrapped_key,
        payload,
        created_at,
        expires_at,
        max_pending,
    ):
        rows[user_id] = {
            "id": authenticator_id,
            "version": 1,
            "aad_version": aad_version,
            "dek_id": dek_id,
            "provider_id": provider_id,
            "kek_id": kek_id,
            "kek_version": kek_version,
            "wrapped_key": wrapped_key,
            "payload": payload,
        }
        return authenticator_id

    def fake_select_active(cursor, user_id):
        return rows.get(user_id)

    def fake_select_pending(cursor, user_id, authenticator_id, now):
        return rows.get(user_id)

    mfa_enrollment._run_with_retries = run_work
    mfa_enrollment.insert_mfa_authenticator = fake_insert
    mfa_enrollment.select_pending_mfa_authenticator_secret = fake_select_pending
    mfa_service._run_with_retries = run_work
    mfa_service.select_active_mfa_authenticator_secret = fake_select_active

    client = CountingKmsClient()
    provider = make_runtime(client, make_old_registry(), kr.CAPABILITY_MFA_RUNTIME)
    policy = mfa_service.DEVELOPMENT_POLICY
    clock = mfa_service.system_clock
    holder = {}

    def begin_enrollment():
        holder["start"] = mfa_enrollment._create_pending(
            17, None, provider, SCOPE_ID, policy, clock
        )

    def confirm_wrong_code():
        holder["confirm"] = mfa_enrollment._confirm(
            17,
            False,
            None,
            rows[17]["id"],
            "000000",
            None,
            None,
            provider,
            SCOPE_ID,
            policy,
            clock,
        )

    def login_read_seed():
        holder["seed"] = mfa_service._read_seed(17, None, provider, SCOPE_ID, policy)

    def login_no_authenticator():
        holder["none"] = mfa_service._read_seed(18, None, provider, SCOPE_ID, policy)

    chain["enrollment_begin_create_pending"] = counted(client, begin_enrollment)
    chain["enrollment_confirm_open_pending_seed"] = counted(client, confirm_wrong_code)
    chain["login_mfa_read_seed"] = counted(client, login_read_seed)
    chain["login_mfa_account_without_authenticator"] = counted(client, login_no_authenticator)
    chain["enrollment_reason"] = holder["start"].reason
    chain["confirm_reason_with_wrong_code"] = holder["confirm"].reason
    chain["status"] = "measured"
    results["mfa_service_chain"] = chain


# 6. Local AES-256-GCM cost and storage overhead


def time_calls(action, repeats):
    samples = []
    for _round in range(5):
        started = time.perf_counter()
        for _index in range(repeats):
            action()
        samples.append((time.perf_counter() - started) / repeats)
    return round(statistics.median(samples) * 1000000, 2)


def measure_local_crypto(results):
    local = {}
    key = os.urandom(32)
    aad_bytes = aad.build_field_aad(
        scope_id=SCOPE_ID,
        purpose_id=1,
        resource_id=3,
        field_id=1,
        record_id=1,
        revision=1,
        dek_id=os.urandom(16),
    )
    for size in (16, 64, 1024, 65535):
        plaintext = os.urandom(size)
        payload = aead.encrypt_bytes(key, plaintext, aad_bytes)

        def encrypt():
            aead.encrypt_bytes(key, plaintext, aad_bytes)

        def decrypt():
            aead.decrypt_bytes(key, payload, aad_bytes)

        local["aes_gcm_encrypt_microseconds_" + str(size) + "_bytes"] = time_calls(encrypt, 2000)
        local["aes_gcm_decrypt_microseconds_" + str(size) + "_bytes"] = time_calls(decrypt, 2000)

    # The whole envelope path with a zero latency KMS client.
    client = CountingKmsClient()
    provider = make_runtime(client, make_old_registry(), kr.CAPABILITY_BUSINESS_RUNTIME)
    holder = {}

    def seal():
        holder["sealed"] = seal_fields(provider, (aad.VISIT_DESCRIPTION,), 1, 1, b"x" * 64)

    seal()

    def open_again():
        open_fields(provider, holder["sealed"], 1, 1)

    local["seal_field_microseconds_zero_latency_kms"] = time_calls(seal, 1000)
    local["open_field_microseconds_zero_latency_kms"] = time_calls(open_again, 1000)

    sealed = holder["sealed"][0][1]
    local["payload_overhead_bytes"] = len(sealed.payload) - 64
    local["dek_id_bytes"] = len(sealed.dek_id)
    local["simulated_wrapped_key_bytes"] = len(sealed.wrapped.wrapped_key)
    local["metadata_text_bytes"] = (
        len(sealed.wrapped.provider_id) + len(sealed.wrapped.kek_id) + 4 + 2
    )
    results["local_crypto"] = local


def main():
    results = {}
    measure_envelope_primitives(results)
    measure_scaling(results)
    measure_failures(results)
    measure_maintenance(results)
    measure_mfa_seed_protection(results)
    measure_local_crypto(results)
    # Last, because it installs import stubs for psycopg and argon2.
    measure_mfa_service_chain(results)

    output = json.dumps(results, indent=2, sort_keys=True)
    if len(sys.argv) > 1:
        with open(sys.argv[1], "w", encoding="ascii") as handle:
            handle.write(output + "\n")
    print(output)


if __name__ == "__main__":
    main()
