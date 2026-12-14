# RECEIPT-02: tests of the receipt service. The first part runs without a
# database (checks before any database work); the second part runs on the
# PostgreSQL test server with the unregistered v028 applied by hand. Only
# synthetic data; the write gate is opened only inside tests that need it.

import os
import struct
import zlib
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from carelog.database.postgres_migrations import v028_receipts
from carelog.security import envelope as env
from carelog.services import receipts
from carelog.services.exceptions import (
    ClientNotFoundError,
    InputValidationError,
    ReceiptConflictError,
    ReceiptFileUnavailableError,
    ReceiptNotFoundError,
    ReceiptProtectionUnavailableError,
    VisitNotFoundError,
)
from carelog.services.receipt_files import ReceiptFileError
from carelog.services.receipt_storage import LocalReceiptStorage
from tests.postgres_helpers import (
    insert_client,
    insert_membership,
    insert_organization,
    insert_test_users,
    insert_user,
    insert_visit,
    make_access,
)
from tests.security.test_receipt_file_envelope import RecordingProvider


SCOPE_ID = bytes(range(1, 17))
TODAY = date(2026, 12, 1)


def png_bytes():
    def chunk(chunk_type, body):
        return (struct.pack(">I", len(body)) + chunk_type + body
                + struct.pack(">I", zlib.crc32(chunk_type + body)))
    header = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
    rows = b"\x00" + bytes(6) + b"\x00" + bytes(6)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"tEXt", b"Author\x00Matti Meikalainen")
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


class NoStorage:
    def put_new(self, key, data):
        raise AssertionError("storage must not be used")

    def read(self, key):
        raise AssertionError("storage must not be used")

    def delete(self, key):
        raise AssertionError("storage must not be used")


def offline_protection():
    return receipts.ReceiptProtection(RecordingProvider(), SCOPE_ID, NoStorage())


@pytest.fixture
def block_database(monkeypatch):
    def connection_not_allowed():
        raise RuntimeError("Unexpected database connection in a unit test")
    monkeypatch.setattr("carelog.services.receipts.get_postgres_connection", connection_not_allowed)


def create_values(**overrides):
    values = {
        "idempotency_key": uuid4(),
        "expense_date": TODAY,
        "amount": Decimal("12.50"),
        "category": "company",
    }
    for name in overrides:
        values[name] = overrides[name]
    return values


# Checks before any database work


@pytest.mark.parametrize(
    "overrides",
    [
        {"idempotency_key": "not-a-uuid"},
        {"idempotency_key": None},
        {"amount": Decimal("0")},
        {"amount": Decimal("1.005")},
        {"category": "other"},
        {"cost_class": "Fuel"},
        {"visit_id": 1, "client_id": 2},
        {"category": "customer"},
        {"client_id": 0},
        {"client_id": True},
        {"merchant": "x" * 121},
        {"notes": "a\x00b"},
    ],
)
def test_invalid_create_is_refused_before_the_database(block_database, overrides):
    access = make_access(1, 1)
    with pytest.raises(InputValidationError):
        receipts.create_receipt(access, offline_protection(), **create_values(**overrides))


def test_details_with_closed_gate_are_refused_before_the_database(block_database):
    provider = RecordingProvider()
    protection = receipts.ReceiptProtection(provider, SCOPE_ID, NoStorage())
    with pytest.raises(ReceiptProtectionUnavailableError):
        receipts.create_receipt(
            make_access(1, 1), protection, **create_values(merchant="Apteekki")
        )
    assert provider.create_contexts == []


def test_file_with_closed_gate_is_refused_before_the_database(block_database):
    with pytest.raises(ReceiptProtectionUnavailableError):
        receipts.put_receipt_file(make_access(1, 1), offline_protection(), 5, png_bytes())


def test_wrong_file_is_refused_before_the_database(block_database, monkeypatch):
    monkeypatch.setattr(env, "ORGANIZATION_SEALING_ENABLED", True)
    with pytest.raises(ReceiptFileError):
        receipts.put_receipt_file(make_access(1, 1), offline_protection(), 5, b"<svg></svg>")


@pytest.mark.parametrize("limit", [0, 21, "5"])
def test_list_page_size_is_bounded(block_database, limit):
    with pytest.raises(InputValidationError):
        receipts.list_receipts(make_access(1, 1), offline_protection(), limit=limit)


class FakeSweepCursor:
    def __init__(self):
        self.statements = []

    def execute(self, statement, parameters=None):
        self.statements.append(statement)

    def fetchall(self):
        return []

    def __enter__(self):
        return self

    def __exit__(self, *arguments):
        return False


class FakeSweepConnection:
    def __init__(self):
        self.cursors = []
        self.closed = False

    def cursor(self):
        cursor = FakeSweepCursor()
        self.cursors.append(cursor)
        return cursor

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        self.closed = True


def test_sweep_runs_on_the_application_runtime_connection(monkeypatch):
    # A's P2: the sweep uses the application connection of the service
    # module (the application role, interim DELETE of B4 a), not an
    # administrator or migration connection.
    connections = []

    def application_connection():
        connection = FakeSweepConnection()
        connections.append(connection)
        return connection

    monkeypatch.setattr("carelog.services.receipts.get_postgres_connection", application_connection)
    assert receipts.sweep_receipt_files(NoStorage()) == 0
    assert len(connections) == 1
    assert connections[0].closed is True
    source = open(receipts.__file__, encoding="utf-8").read()
    for word in ("dsql_admin_connection", "run_postgres_migrations", "migration_password"):
        assert word not in source


# PostgreSQL


class ReceiptWorld:
    pass


@pytest.fixture
def world(migrated_cursor, connect_to_test_postgres, monkeypatch, tmp_path):
    cursor = migrated_cursor
    v028_receipts.upgrade(cursor)
    users = insert_test_users(cursor)
    cursor.execute("SELECT current_database()")
    database = cursor.fetchone()[0]

    def get_test_connection():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr("carelog.services.receipts.get_postgres_connection", get_test_connection)

    root = tmp_path / "receipt-objects"
    root.mkdir(mode=0o700)
    os.chmod(root, 0o700)

    result = ReceiptWorld()
    result.cursor = cursor
    result.users = users
    result.root = root
    result.provider = RecordingProvider()
    result.storage = LocalReceiptStorage(root, {"CARELOG_ENV": "test"})
    result.protection = receipts.ReceiptProtection(result.provider, SCOPE_ID, result.storage)
    result.worker = users.access("worker")
    result.other_worker = users.access("other_worker")
    result.admin = users.access("admin")
    return result


@pytest.fixture
def open_gate(monkeypatch):
    monkeypatch.setattr(env, "ORGANIZATION_SEALING_ENABLED", True)


def create(world, access=None, **overrides):
    if access is None:
        access = world.worker
    return receipts.create_receipt(access, world.protection, **create_values(**overrides))["id"]


def count_expenses(cursor):
    cursor.execute("SELECT count(*) FROM expenses")
    return cursor.fetchone()[0]


def test_create_without_details_needs_no_key(world):
    result = receipts.create_receipt(world.worker, world.protection, **create_values())
    assert result["created"] is True
    world.cursor.execute(
        "SELECT user_id, created_by_user_id, revision, details_payload FROM expenses WHERE id = %s",
        (result["id"],),
    )
    assert world.cursor.fetchone() == (world.users["worker"], world.users["worker"], 1, None)
    assert world.provider.create_contexts == []


def test_create_is_idempotent(world):
    values = create_values()
    first = receipts.create_receipt(world.worker, world.protection, **values)
    second = receipts.create_receipt(world.worker, world.protection, **values)
    assert second == {"id": first["id"], "created": False}
    assert count_expenses(world.cursor) == 1


def test_revision_is_written_on_the_dsql_form(world):
    # R3: on DSQL the column is nullable without a default
    world.cursor.execute("ALTER TABLE expenses ALTER COLUMN revision DROP DEFAULT")
    world.cursor.execute("ALTER TABLE expenses ALTER COLUMN revision DROP NOT NULL")
    expense_id = create(world)
    world.cursor.execute("SELECT revision FROM expenses WHERE id = %s", (expense_id,))
    assert world.cursor.fetchone()[0] == 1


def test_details_are_sealed_and_opened(world, open_gate):
    expense_id = create(world, merchant="Apteekki Ääkkönen", notes="Reseptilääke")
    assert len(world.provider.create_contexts) == 1

    world.cursor.execute(
        "SELECT revision, details_payload FROM expenses WHERE id = %s", (expense_id,)
    )
    revision, payload = world.cursor.fetchone()
    assert revision == 2
    assert "Apteekki".encode("utf-8") not in bytes(payload)

    receipt = receipts.get_receipt(world.worker, world.protection, expense_id)
    assert receipt["merchant"] == "Apteekki Ääkkönen"
    assert receipt["notes"] == "Reseptilääke"
    assert len(world.provider.unwrap_contexts) == 1


def test_update_of_one_detail_keeps_the_other(world, open_gate):
    expense_id = create(world, merchant="K-Market", notes="Maito")
    receipts.update_receipt(world.worker, world.protection, expense_id, {"merchant": "S-Market"})
    receipt = receipts.get_receipt(world.worker, world.protection, expense_id)
    assert (receipt["merchant"], receipt["notes"]) == ("S-Market", "Maito")
    world.cursor.execute("SELECT revision FROM expenses WHERE id = %s", (expense_id,))
    assert world.cursor.fetchone()[0] == 3


def test_other_workers_and_organizations_cannot_reach_a_receipt(world):
    expense_id = create(world)
    other_organization = insert_organization(world.cursor, "Toinen org")
    stranger = insert_user(world.cursor, "stranger@example.com", "admin")
    insert_membership(world.cursor, other_organization, stranger, "admin")
    stranger_access = make_access(stranger, other_organization)

    for access in (world.other_worker, world.admin, stranger_access):
        with pytest.raises(ReceiptNotFoundError):
            receipts.get_receipt(access, world.protection, expense_id)
        with pytest.raises(ReceiptNotFoundError):
            receipts.delete_receipt(access, expense_id)
        listed = receipts.list_receipts(access, world.protection)
        assert listed["items"] == []
        assert listed["totals"]["count"] == 0


def test_visit_of_another_worker_cannot_be_linked(world):
    other_visit = insert_visit(world.cursor, world.users["other_worker"])
    with pytest.raises(VisitNotFoundError):
        create(world, category="customer", visit_id=other_visit)
    expense_id = create(world)
    with pytest.raises(VisitNotFoundError):
        receipts.link_receipt_visit(world.worker, expense_id, other_visit)


def test_client_of_another_organization_is_refused(world):
    other_organization = insert_organization(world.cursor, "Toinen org 2")
    stranger = insert_user(world.cursor, "stranger2@example.com", "worker")
    insert_membership(world.cursor, other_organization, stranger)
    foreign_client = insert_client(world.cursor, stranger, other_organization)
    with pytest.raises(ClientNotFoundError):
        create(world, category="customer", client_id=foreign_client)


def test_unlink_keeps_the_client_and_needs_no_key(world):
    visit_id = insert_visit(world.cursor, world.users["worker"])
    world.cursor.execute("SELECT client_id FROM visits WHERE id = %s", (visit_id,))
    client_id = world.cursor.fetchone()[0]
    expense_id = create(world, category="customer", visit_id=visit_id)

    receipts.unlink_receipt_visit(world.worker, expense_id)
    receipt = receipts.get_receipt(world.worker, world.protection, expense_id)
    assert receipt["visit_id"] is None
    assert receipt["client_id"] == client_id

    receipts.link_receipt_visit(world.worker, expense_id, visit_id)
    receipt = receipts.get_receipt(world.worker, world.protection, expense_id)
    assert receipt["visit_id"] == visit_id
    assert receipt["client_id"] == client_id
    assert world.provider.create_contexts == []
    assert world.provider.unwrap_contexts == []


def test_list_totals_paging_and_deleted_receipts(world):
    visit_id = insert_visit(world.cursor, world.users["worker"])
    world.cursor.execute("SELECT client_id FROM visits WHERE id = %s", (visit_id,))
    client_id = world.cursor.fetchone()[0]

    create(world, amount=Decimal("10.10"), category="customer", visit_id=visit_id)
    create(world, amount=Decimal("5.05"), category="company")
    create(world, amount=Decimal("1.00"), category="customer", client_id=client_id,
           expense_date=TODAY - timedelta(days=1))
    deleted = create(world, amount=Decimal("100.00"))
    receipts.delete_receipt(world.worker, deleted)

    first = receipts.list_receipts(world.worker, world.protection, limit=2)
    assert len(first["items"]) == 2
    assert first["totals"] == {
        "count": 3,
        "sum": Decimal("16.15"),
        "customer_sum": Decimal("11.10"),
        "company_sum": Decimal("5.05"),
    }
    second = receipts.list_receipts(world.worker, world.protection, after=first["next_after"], limit=2)
    assert len(second["items"]) == 1
    assert second["next_after"] is None
    all_ids = set()
    for item in first["items"] + second["items"]:
        all_ids.add(item["id"])
    assert deleted not in all_ids

    by_client = receipts.list_receipts(world.worker, world.protection, {"client_id": client_id})
    assert by_client["totals"]["count"] == 2
    without_client = receipts.list_receipts(world.worker, world.protection, {"no_client": True})
    assert without_client["totals"]["count"] == 1


def test_list_opens_no_file(world, open_gate):
    expense_id = create(world, merchant="Kauppa")
    receipts.put_receipt_file(world.worker, world.protection, expense_id, png_bytes())
    unwraps_before = len(world.provider.unwrap_contexts)
    page = receipts.list_receipts(world.worker, world.protection)
    assert page["items"][0]["has_file"] is True
    # One details value, no file
    assert len(world.provider.unwrap_contexts) == unwraps_before + 1


def test_file_store_open_replace_delete_and_sweep(world, open_gate):
    expense_id = create(world)
    first = receipts.put_receipt_file(world.worker, world.protection, expense_id, png_bytes())
    opened = receipts.open_receipt_file(world.worker, world.protection, expense_id)
    content = b""
    for chunk in opened["chunks"]:
        content = content + chunk
    assert opened["media_type"] == "image/png"
    assert content.startswith(b"\x89PNG")
    assert b"Matti" not in content

    second = receipts.put_receipt_file(world.worker, world.protection, expense_id, png_bytes())
    world.cursor.execute(
        "SELECT id, state FROM expense_attachments ORDER BY id"
    )
    assert world.cursor.fetchall() == [(first, "deleting"), (second, "stored")]
    assert len(world.storage.list_keys(limit=10)) == 2

    # The sweeper removes the old version, never the current one (B4)
    assert receipts.sweep_receipt_files(world.storage) == 1
    world.cursor.execute("SELECT id, state FROM expense_attachments")
    assert world.cursor.fetchall() == [(second, "stored")]
    assert len(world.storage.list_keys(limit=10)) == 1

    receipts.delete_receipt_file(world.worker, expense_id)
    with pytest.raises(ReceiptFileUnavailableError):
        receipts.open_receipt_file(world.worker, world.protection, expense_id)
    assert receipts.sweep_receipt_files(world.storage) == 1
    assert world.storage.list_keys(limit=10) == []


def test_sweeper_never_deletes_a_stored_row(world, open_gate):
    expense_id = create(world)
    attachment_id = receipts.put_receipt_file(world.worker, world.protection, expense_id, png_bytes())
    world.cursor.execute(
        "UPDATE expense_attachments SET created_at = created_at - interval '2 hours'"
    )
    later = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=1)
    assert receipts.sweep_receipt_files(world.storage, now=later) == 0
    world.cursor.execute("SELECT state FROM expense_attachments WHERE id = %s", (attachment_id,))
    assert world.cursor.fetchone()[0] == "stored"


def test_old_pending_upload_is_swept(world, open_gate):
    # B's finding: an unfinished upload row has a NULL envelope and can never
    # become deleting; the sweeper deletes it directly, then its object.
    expense_id = create(world)
    world.cursor.execute(
        "INSERT INTO expense_attachments (organization_id, expense_id, created_by_user_id, "
        "storage_key, content_type_code, plaintext_size, state, created_at) "
        "VALUES (%s, %s, %s, %s, 2, 10, 'pending', "
        "(CURRENT_TIMESTAMP AT TIME ZONE 'UTC') - interval '2 hours') RETURNING storage_key",
        (world.users.organization_id, expense_id, world.users["worker"], "ab" * 32),
    )
    storage_key = world.cursor.fetchone()[0]
    world.storage.put_new(storage_key, b"sealed bytes")

    # A young pending row stays
    world.cursor.execute(
        "INSERT INTO expense_attachments (organization_id, expense_id, created_by_user_id, "
        "storage_key, content_type_code, plaintext_size, state) "
        "VALUES (%s, %s, %s, %s, 2, 10, 'pending')",
        (world.users.organization_id, expense_id, world.users["worker"], "cd" * 32),
    )

    assert receipts.sweep_receipt_files(world.storage) == 1
    assert world.storage.list_keys(limit=10) == []
    world.cursor.execute("SELECT storage_key FROM expense_attachments")
    assert world.cursor.fetchall() == [("cd" * 32,)]


def test_late_upload_after_sweep_fails_and_removes_its_object(world, open_gate, monkeypatch):
    expense_id = create(world)
    original = receipts.receipt_records.complete_attachment

    def sweep_first(cursor, organization_id, receipt_id, attachment_id, sealed):
        # The sweeper removed the pending row before the upload finished
        cursor.execute("DELETE FROM expense_attachments WHERE id = %s", (attachment_id,))
        return original(cursor, organization_id, receipt_id, attachment_id, sealed)

    monkeypatch.setattr(receipts.receipt_records, "complete_attachment", sweep_first)
    with pytest.raises(ReceiptConflictError):
        receipts.put_receipt_file(world.worker, world.protection, expense_id, png_bytes())
    assert world.storage.list_keys(limit=10) == []


def test_inconsistent_attachment_row_fails_closed(world, open_gate):
    # N1/N3 without foreign keys (the DSQL form): a current version that is
    # not stored, or that belongs to another receipt, is never opened.
    world.cursor.execute("ALTER TABLE expenses DROP CONSTRAINT fk_expenses_current_attachment")
    first = create(world)
    second = create(world)
    attachment_id = receipts.put_receipt_file(world.worker, world.protection, first, png_bytes())

    world.cursor.execute(
        "UPDATE expenses SET current_attachment_id = %s WHERE id = %s", (attachment_id, second)
    )
    unwraps_before = len(world.provider.unwrap_contexts)
    with pytest.raises(ReceiptFileUnavailableError):
        receipts.open_receipt_file(world.worker, world.protection, second)

    world.cursor.execute(
        "UPDATE expense_attachments SET state = 'deleting' WHERE id = %s", (attachment_id,)
    )
    with pytest.raises(ReceiptFileUnavailableError):
        receipts.open_receipt_file(world.worker, world.protection, first)
    # Refused before any key call
    assert len(world.provider.unwrap_contexts) == unwraps_before


def test_deleting_row_is_never_opened(world, open_gate, monkeypatch):
    # A's P3: a deleting row is refused before any storage or key call
    expense_id = create(world)
    attachment_id = receipts.put_receipt_file(world.worker, world.protection, expense_id, png_bytes())
    world.cursor.execute(
        "UPDATE expense_attachments SET state = 'deleting' WHERE id = %s", (attachment_id,)
    )

    def no_read(key):
        raise AssertionError("storage must not be read")

    monkeypatch.setattr(world.storage, "read", no_read)
    unwraps_before = len(world.provider.unwrap_contexts)
    with pytest.raises(ReceiptFileUnavailableError):
        receipts.open_receipt_file(world.worker, world.protection, expense_id)
    assert len(world.provider.unwrap_contexts) == unwraps_before


def test_damaged_object_gives_no_content(world, open_gate):
    expense_id = create(world)
    receipts.put_receipt_file(world.worker, world.protection, expense_id, png_bytes())
    key = world.storage.list_keys(limit=1)[0]
    path = world.root / key[0:2] / key
    data = bytearray(path.read_bytes())
    data[-1] = data[-1] ^ 1
    os.chmod(path, 0o600)
    path.write_bytes(bytes(data))
    with pytest.raises(ReceiptFileUnavailableError):
        receipts.open_receipt_file(world.worker, world.protection, expense_id)


def test_files_of_other_workers_cannot_be_reached(world, open_gate):
    expense_id = create(world)
    receipts.put_receipt_file(world.worker, world.protection, expense_id, png_bytes())
    for access in (world.other_worker, world.admin):
        with pytest.raises(ReceiptNotFoundError):
            receipts.open_receipt_file(access, world.protection, expense_id)
        with pytest.raises(ReceiptNotFoundError):
            receipts.put_receipt_file(access, world.protection, expense_id, png_bytes())
        with pytest.raises(ReceiptNotFoundError):
            receipts.delete_receipt_file(access, expense_id)


class KnownKeysCursor(FakeSweepCursor):
    def __init__(self, known):
        super().__init__()
        self.known = known
        self.parameters = None

    def execute(self, statement, parameters=None):
        self.statements.append(statement)
        self.parameters = parameters

    def fetchall(self):
        rows = []
        for key in self.parameters:
            if key in self.known:
                rows.append((key,))
        return rows


class KnownKeysConnection(FakeSweepConnection):
    def __init__(self, known):
        super().__init__()
        self.known = known

    def cursor(self):
        cursor = KnownKeysCursor(self.known)
        self.cursors.append(cursor)
        return cursor


def test_orphan_objects_are_removed_after_their_age(tmp_path, monkeypatch):
    # A's L3: an object that no row names, older than the cut, is removed
    root = tmp_path / "objects"
    root.mkdir(mode=0o700)
    os.chmod(root, 0o700)
    storage = LocalReceiptStorage(root, {"CARELOG_ENV": "test"})

    keys = []
    index = 0
    while index < 4:
        key = ("%02x" % index) * 32
        storage.put_new(key, b"sealed")
        keys.append(key)
        index = index + 1
    old_time = datetime.now(timezone.utc).timestamp() - 48 * 3600
    for key in keys[0:3]:
        os.utime(root / key[0:2] / key, (old_time, old_time))

    known = {keys[1]}
    connection = KnownKeysConnection(known)

    def application_connection():
        return connection

    monkeypatch.setattr("carelog.services.receipts.get_postgres_connection", application_connection)
    result = receipts.sweep_orphan_objects(storage, limit=10)

    # keys[0] and keys[2]: old orphans; keys[1]: has a row; keys[3]: young
    assert result == {"removed": 2, "next_after": None}
    assert storage.list_keys(limit=10) == [keys[1], keys[3]]
    assert connection.closed is True


def test_orphan_sweep_goes_page_by_page(tmp_path, monkeypatch):
    root = tmp_path / "objects"
    root.mkdir(mode=0o700)
    os.chmod(root, 0o700)
    storage = LocalReceiptStorage(root, {"CARELOG_ENV": "test"})
    keys = []
    index = 0
    while index < 3:
        key = ("%02x" % (index + 16)) * 32
        storage.put_new(key, b"sealed")
        keys.append(key)
        index = index + 1

    def application_connection():
        return KnownKeysConnection(set(keys))

    monkeypatch.setattr("carelog.services.receipts.get_postgres_connection", application_connection)
    first = receipts.sweep_orphan_objects(storage, limit=2)
    assert first == {"removed": 0, "next_after": keys[1]}
    second = receipts.sweep_orphan_objects(storage, after=first["next_after"], limit=2)
    assert second == {"removed": 0, "next_after": None}
    assert receipts.sweep_orphan_objects(storage, after=keys[2], limit=2) == {
        "removed": 0, "next_after": None,
    }


@pytest.mark.parametrize(
    "changes",
    [
        {"amount": Decimal("12.51")},
        {"expense_date": TODAY.replace(day=2)},
        {"category": "customer", "client_id": None},
        {"cost_class": "fuel"},
    ],
)
def test_replay_with_other_values_is_a_conflict(world, changes):
    # A's L4: a used key never returns or changes another receipt
    values = create_values()
    first = receipts.create_receipt(world.worker, world.protection, **values)
    changed = dict(values)
    for name in changes:
        changed[name] = changes[name]
    if changed.get("category") == "customer":
        client_id = insert_client(world.cursor, world.users["worker"])
        changed["client_id"] = client_id
    with pytest.raises(ReceiptConflictError):
        receipts.create_receipt(world.worker, world.protection, **changed)
    assert count_expenses(world.cursor) == 1
    world.cursor.execute("SELECT amount, revision FROM expenses WHERE id = %s", (first["id"],))
    assert world.cursor.fetchone() == (Decimal("12.50"), 1)


def test_replay_never_adds_details_to_another_receipt(world, open_gate):
    values = create_values()
    receipts.create_receipt(world.worker, world.protection, **values)
    changed = dict(values)
    changed["amount"] = Decimal("99.00")
    changed["merchant"] = "Apteekki"
    with pytest.raises(ReceiptConflictError):
        receipts.create_receipt(world.worker, world.protection, **changed)
    world.cursor.execute("SELECT details_payload, revision FROM expenses")
    assert world.cursor.fetchall() == [(None, 1)]
    assert world.provider.create_contexts == []


def test_replay_of_a_deleted_receipt_is_a_conflict(world):
    values = create_values()
    first = receipts.create_receipt(world.worker, world.protection, **values)
    receipts.delete_receipt(world.worker, first["id"])
    with pytest.raises(ReceiptConflictError):
        receipts.create_receipt(world.worker, world.protection, **values)
    assert count_expenses(world.cursor) == 1


def test_same_replay_completes_missing_details(world, open_gate):
    values = create_values(merchant="K-Market")
    # The first call stopped after the receipt and before its details
    plain = dict(values)
    del plain["merchant"]
    first = receipts.create_receipt(world.worker, world.protection, **plain)
    again = receipts.create_receipt(world.worker, world.protection, **values)
    assert again == {"id": first["id"], "created": False}
    receipt = receipts.get_receipt(world.worker, world.protection, first["id"])
    assert receipt["merchant"] == "K-Market"
