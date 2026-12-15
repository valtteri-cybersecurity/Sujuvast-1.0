# RECEIPT-02: tests of the unregistered migration v028 that adds the receipt
# columns to expenses and the expense_attachments table (data model of
# RECEIPT-SEC-01). The migration is applied by hand here, because
# postgres_migrate.py does not run it yet. Only synthetic test data is used;
# the envelope values are placeholders, nothing is encrypted here.

from datetime import date
from secrets import token_bytes, token_hex
from uuid import uuid4

import psycopg
import pytest

from carelog.database import postgres_migrate
from carelog.database.postgres_migrations import v028_receipts
from tests.postgres_helpers import (
    assert_postgres_error,
    insert_client,
    insert_membership,
    insert_organization,
    insert_test_users,
    insert_user,
    insert_visit,
)


def insert_receipt(cursor, users, user_name="worker", visit_id=None, client_id=None,
                   idempotency_key=None, cost_class=None):
    user_id = users[user_name]
    cursor.execute(
        "INSERT INTO expenses (organization_id, visit_id, client_id, expense_date, amount, "
        "category, cost_class, idempotency_key, user_id, created_by_user_id) "
        "VALUES (%s, %s, %s, %s, 12.50, 'customer', %s, %s, %s, %s) RETURNING id",
        (users.organization_id, visit_id, client_id, date(2026, 12, 1), cost_class,
         idempotency_key, user_id, user_id),
    )
    return cursor.fetchone()[0]


def attachment_values(**changes):
    values = {
        "storage_key": token_hex(32),
        "content_type_code": 1,
        "plaintext_size": 1000,
        "ciphertext_size": 1024,
        "ciphertext_sha256": token_bytes(32),
        "chunk_size": 65535,
        "aad_version": 2,
        "dek_id": token_bytes(16),
        "provider_id": "test-provider",
        "kek_id": "test-kek",
        "kek_version": 1,
        "wrapped_key": token_bytes(64),
        "state": "pending",
        "stored_at": None,
    }
    for key in changes:
        values[key] = changes[key]
    return values


ATTACHMENT_INSERT = (
    "INSERT INTO expense_attachments (organization_id, expense_id, created_by_user_id, "
    "storage_key, content_type_code, plaintext_size, ciphertext_size, ciphertext_sha256, "
    "chunk_size, aad_version, dek_id, provider_id, kek_id, kek_version, wrapped_key, "
    "state, stored_at) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
    "RETURNING id"
)


def insert_attachment(cursor, organization_id, expense_id, user_id, **changes):
    values = attachment_values(**changes)
    cursor.execute(
        ATTACHMENT_INSERT,
        (organization_id, expense_id, user_id, values["storage_key"],
         values["content_type_code"], values["plaintext_size"], values["ciphertext_size"],
         values["ciphertext_sha256"], values["chunk_size"], values["aad_version"],
         values["dek_id"], values["provider_id"], values["kek_id"], values["kek_version"],
         values["wrapped_key"], values["state"], values["stored_at"]),
    )
    return cursor.fetchone()[0]


def insert_other_organization(cursor, email):
    organization_id = insert_organization(cursor, "Toinen " + token_hex(4))
    user_id = insert_user(cursor, email, "worker")
    insert_membership(cursor, organization_id, user_id)
    return organization_id, user_id


def get_expense_column_names(cursor):
    cursor.execute("""
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = current_schema() AND table_name = 'expenses'
        ORDER BY ordinal_position
    """)
    names = []
    for row in cursor.fetchall():
        names.append(row[0])
    return names


@pytest.fixture
def receipt_cursor(migrated_cursor):
    v028_receipts.upgrade(migrated_cursor)
    return migrated_cursor


@pytest.fixture
def receipt_users(receipt_cursor):
    return insert_test_users(receipt_cursor)


def test_receipt_migration_is_not_registered():
    # Version 28 belongs to documented invitations in the registered
    # migration sequence. Receipt migration remains an unregistered
    # candidate until its final version and rollout are approved.
    from carelog.database.postgres_migrations import v028_documented_invitations

    migrations = postgres_migrate.MIGRATIONS
    versions = [version for version, _, _ in migrations]
    upgrades = [upgrade for _, _, upgrade in migrations]

    assert len(versions) == len(set(versions))
    assert versions.count(28) == 1
    assert (28, v028_documented_invitations.TABLES,
            v028_documented_invitations.upgrade) in migrations
    assert v028_receipts.upgrade not in upgrades


def test_registered_schema_has_no_receipt_columns(migrated_cursor):
    names = get_expense_column_names(migrated_cursor)
    for column in v028_receipts.EXPENSE_COLUMNS:
        assert column[0] not in names


def test_no_plaintext_merchant_column(receipt_cursor):
    # RECEIPT-SEC-01 C4: the merchant exists only inside the details envelope
    names = get_expense_column_names(receipt_cursor)
    assert "merchant" not in names


def test_validate_raises_before_upgrade(migrated_cursor):
    with pytest.raises(RuntimeError):
        v028_receipts.validate(migrated_cursor)


def test_upgrade_on_migrated_schema_validates(receipt_cursor):
    v028_receipts.validate(receipt_cursor)


def test_upgrade_keeps_existing_expenses(migrated_cursor):
    cursor = migrated_cursor
    users = insert_test_users(cursor)
    visit_id = insert_visit(cursor, users["worker"])
    cursor.execute(
        "INSERT INTO expenses (organization_id, visit_id, expense_date, amount, category, "
        "description, user_id, created_by_user_id) "
        "VALUES (%s, %s, %s, 3.20, 'company', 'vanha', %s, %s) RETURNING id, updated_at",
        (users.organization_id, visit_id, date(2026, 11, 2), users["worker"], users["worker"]),
    )
    expense_id, updated_at = cursor.fetchone()

    v028_receipts.upgrade(cursor)

    cursor.execute(
        "SELECT client_id, cost_class, idempotency_key, deleted_at, current_attachment_id, "
        "revision, details_payload, description, updated_at FROM expenses WHERE id = %s",
        (expense_id,),
    )
    assert cursor.fetchone() == (None, None, None, None, None, 1, None, "vanha", updated_at)


def test_receipt_with_visit_cannot_have_own_client(receipt_cursor, receipt_users):
    cursor = receipt_cursor
    users = receipt_users
    visit_id = insert_visit(cursor, users["worker"])
    client_id = insert_client(cursor, users["worker"])

    with pytest.raises(psycopg.errors.CheckViolation):
        insert_receipt(cursor, users, visit_id=visit_id, client_id=client_id)

    insert_receipt(cursor, users, visit_id=visit_id)
    insert_receipt(cursor, users, client_id=client_id)
    insert_receipt(cursor, users)


def test_client_of_another_organization_is_refused(receipt_cursor, receipt_users):
    cursor = receipt_cursor
    other_organization, other_user = insert_other_organization(cursor, "other.org@example.com")
    foreign_client = insert_client(cursor, other_user, other_organization)

    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        insert_receipt(cursor, receipt_users, client_id=foreign_client)


@pytest.mark.parametrize("cost_class", ["", "Fuel", "food", "x" * 30])
def test_unknown_cost_class_is_refused(receipt_cursor, receipt_users, cost_class):
    with pytest.raises(psycopg.errors.CheckViolation):
        insert_receipt(receipt_cursor, receipt_users, cost_class=cost_class)


def test_known_cost_classes_are_accepted(receipt_cursor, receipt_users):
    for cost_class in v028_receipts.COST_CLASSES:
        insert_receipt(receipt_cursor, receipt_users, cost_class=cost_class)


def test_idempotency_key_is_unique_per_user(receipt_cursor, receipt_users):
    cursor = receipt_cursor
    users = receipt_users
    key = uuid4()

    insert_receipt(cursor, users, idempotency_key=key)
    with pytest.raises(psycopg.errors.UniqueViolation):
        insert_receipt(cursor, users, idempotency_key=key)

    # Another user may use the same key; rows without a key never collide.
    insert_receipt(cursor, users, user_name="other_worker", idempotency_key=key)
    insert_receipt(cursor, users)
    insert_receipt(cursor, users)


def test_revision_must_be_positive(receipt_cursor, receipt_users):
    expense_id = insert_receipt(receipt_cursor, receipt_users)
    assert_postgres_error(
        receipt_cursor, psycopg.errors.CheckViolation,
        "UPDATE expenses SET revision = 0 WHERE id = %s", (expense_id,),
    )


def test_details_envelope_is_all_or_nothing(receipt_cursor, receipt_users):
    cursor = receipt_cursor
    expense_id = insert_receipt(cursor, receipt_users)

    # A partial envelope is refused
    assert_postgres_error(
        cursor, psycopg.errors.CheckViolation,
        "UPDATE expenses SET details_payload = %s WHERE id = %s",
        (token_bytes(40), expense_id),
    )

    complete = (2, token_bytes(16), "test-provider", "test-kek", 1, token_bytes(64),
                token_bytes(40), expense_id)
    statement = (
        "UPDATE expenses SET details_aad_version = %s, details_dek_id = %s, "
        "details_provider_id = %s, details_kek_id = %s, details_kek_version = %s, "
        "details_wrapped_key = %s, details_payload = %s, revision = revision + 1 "
        "WHERE id = %s"
    )
    cursor.execute(statement, complete)

    # Version 1 envelopes and a wrong data key id length are refused
    wrong_version = (1,) + complete[1:]
    assert_postgres_error(cursor, psycopg.errors.CheckViolation, statement, wrong_version)
    wrong_dek_id = (2, token_bytes(15)) + complete[2:]
    assert_postgres_error(cursor, psycopg.errors.CheckViolation, statement, wrong_dek_id)


def test_largest_file_has_exact_ciphertext_size(receipt_cursor, receipt_users):
    # 10 MiB in chunks of 65535 bytes is 161 chunks
    expense_id = insert_receipt(receipt_cursor, receipt_users)
    insert_attachment(
        receipt_cursor, receipt_users.organization_id, expense_id, receipt_users["worker"],
        plaintext_size=10485760, ciphertext_size=8 + 10485760 + 16 * 161,
    )


def test_attachment_versions_and_current_version(receipt_cursor, receipt_users):
    cursor = receipt_cursor
    users = receipt_users
    organization_id = users.organization_id
    worker = users["worker"]
    expense_id = insert_receipt(cursor, users)

    first = insert_attachment(cursor, organization_id, expense_id, worker)
    second = insert_attachment(cursor, organization_id, expense_id, worker)
    cursor.execute(
        "UPDATE expense_attachments SET state = 'stored', stored_at = now() WHERE id = %s",
        (second,),
    )
    cursor.execute(
        "UPDATE expenses SET current_attachment_id = %s WHERE id = %s", (second, expense_id)
    )

    # The current version cannot be deleted; an old one can.
    assert_postgres_error(
        cursor, psycopg.errors.ForeignKeyViolation,
        "DELETE FROM expense_attachments WHERE id = %s", (second,),
    )
    cursor.execute("DELETE FROM expense_attachments WHERE id = %s", (first,))


def test_current_attachment_of_another_receipt_is_refused(receipt_cursor, receipt_users):
    cursor = receipt_cursor
    users = receipt_users
    first = insert_receipt(cursor, users)
    second = insert_receipt(cursor, users)
    attachment_id = insert_attachment(cursor, users.organization_id, first, users["worker"])

    assert_postgres_error(
        cursor, psycopg.errors.ForeignKeyViolation,
        "UPDATE expenses SET current_attachment_id = %s WHERE id = %s",
        (attachment_id, second),
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"content_type_code": 0},
        {"content_type_code": 4},
        {"plaintext_size": 0},
        {"plaintext_size": 10485761, "ciphertext_size": 8 + 10485761 + 16 * 161},
        {"ciphertext_size": 1000},
        {"ciphertext_size": 1023},
        {"ciphertext_size": 1025},
        {"plaintext_size": 65536, "ciphertext_size": 65536 + 8 + 16},
        {"ciphertext_sha256": token_bytes(31)},
        {"chunk_size": 0},
        {"chunk_size": 65536},
        {"aad_version": 1},
        {"dek_id": token_bytes(15)},
        {"provider_id": ""},
        {"kek_id": ""},
        {"kek_version": 0},
        {"wrapped_key": b""},
        {"wrapped_key": token_bytes(4097)},
        {"state": "done"},
        {"state": "stored", "stored_at": None},
        {"storage_key": "../" + "a" * 61},
        {"storage_key": "A" * 64},
        {"storage_key": "a" * 63},
    ],
)
def test_invalid_attachment_is_refused(receipt_cursor, receipt_users, changes):
    with pytest.raises(psycopg.errors.CheckViolation):
        insert_attachment(
            receipt_cursor, receipt_users.organization_id,
            insert_receipt(receipt_cursor, receipt_users), receipt_users["worker"], **changes,
        )


def test_attachment_of_another_organization_is_refused(receipt_cursor, receipt_users):
    cursor = receipt_cursor
    expense_id = insert_receipt(cursor, receipt_users)
    other_organization, other_user = insert_other_organization(
        cursor, "other.attachment@example.com"
    )

    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        insert_attachment(cursor, other_organization, expense_id, other_user)


def test_storage_key_is_unique(receipt_cursor, receipt_users):
    cursor = receipt_cursor
    users = receipt_users
    first = insert_receipt(cursor, users)
    second = insert_receipt(cursor, users)
    key = token_hex(32)
    insert_attachment(cursor, users.organization_id, first, users["worker"], storage_key=key)

    with pytest.raises(psycopg.errors.UniqueViolation):
        insert_attachment(cursor, users.organization_id, second, users["worker"], storage_key=key)


@pytest.mark.parametrize(
    "statement",
    [
        "ALTER TABLE expenses DROP CONSTRAINT chk_expenses_single_client",
        "ALTER TABLE expenses DROP CONSTRAINT chk_expenses_details_envelope",
        "ALTER TABLE expenses DROP CONSTRAINT uq_expenses_idempotency",
        "ALTER TABLE expenses DROP CONSTRAINT fk_expenses_organization_client",
        "ALTER TABLE expenses DROP CONSTRAINT fk_expenses_current_attachment",
        "ALTER TABLE expenses ADD COLUMN merchant VARCHAR(120) NULL",
        "ALTER TABLE expense_attachments DROP CONSTRAINT chk_expense_attachments_envelope",
        "ALTER TABLE expense_attachments ADD COLUMN file_name TEXT NULL",
        "ALTER TABLE expense_attachments ADD CONSTRAINT chk_extra CHECK (id > 0)",
        "DROP INDEX idx_expenses_organization_user_date",
    ],
)
def test_validate_raises_when_schema_is_changed(receipt_cursor, statement):
    receipt_cursor.execute(statement)

    with pytest.raises(RuntimeError):
        v028_receipts.validate(receipt_cursor)


def test_dsql_check_reconcile_with_postgres_catalog(migrated_cursor):
    # B's R1: the reconcile of the DSQL CHECK steps against the text that
    # PostgreSQL really prints (" NOT VALID" before VALIDATE). The DSQL
    # statements run here without ASYNC, which PostgreSQL does not know.
    from carelog.database import dsql_receipt_steps
    from carelog.database.dsql_baseline import (
        RECONCILE_ABSENT,
        RECONCILE_PRESENT,
    )

    cursor = migrated_cursor
    steps = {}
    for step in dsql_receipt_steps.receipt_steps():
        steps[step.name] = step

    add_column = steps["receipt_add_expenses_revision"]
    add_check = steps["receipt_add_chk_expenses_revision"]
    validate_check = steps["receipt_validate_chk_expenses_revision"]

    assert add_column.reconcile(cursor) == RECONCILE_ABSENT
    cursor.execute(add_column.statement)
    assert add_column.reconcile(cursor) == RECONCILE_PRESENT

    assert add_check.reconcile(cursor) == RECONCILE_ABSENT
    cursor.execute(add_check.statement)
    assert add_check.reconcile(cursor) == RECONCILE_PRESENT
    assert validate_check.reconcile(cursor) == RECONCILE_ABSENT

    cursor.execute(validate_check.statement.replace("ALTER TABLE ASYNC ", "ALTER TABLE "))
    assert add_check.reconcile(cursor) == RECONCILE_PRESENT
    assert validate_check.reconcile(cursor) == RECONCILE_PRESENT


ENVELOPE_COLUMNS = (
    "ciphertext_size", "ciphertext_sha256", "chunk_size", "aad_version", "dek_id",
    "provider_id", "kek_id", "kek_version", "wrapped_key",
)


def insert_bare_attachment(cursor, organization_id, expense_id, user_id, state="pending",
                           stored_at=None):
    # A row as the first upload transaction inserts it: IDENTITY id, no envelope
    cursor.execute(
        "INSERT INTO expense_attachments (organization_id, expense_id, created_by_user_id, "
        "storage_key, content_type_code, plaintext_size, state, stored_at) "
        "VALUES (%s, %s, %s, %s, 1, 1000, %s, %s) RETURNING id",
        (organization_id, expense_id, user_id, token_hex(32), state, stored_at),
    )
    return cursor.fetchone()[0]


def test_pending_row_without_envelope_is_accepted(receipt_cursor, receipt_users):
    # A's P1: the id comes from IDENTITY, no sequence privilege is needed
    expense_id = insert_receipt(receipt_cursor, receipt_users)
    attachment_id = insert_bare_attachment(
        receipt_cursor, receipt_users.organization_id, expense_id, receipt_users["worker"]
    )
    assert attachment_id >= 1


def test_stored_row_needs_the_envelope(receipt_cursor, receipt_users):
    expense_id = insert_receipt(receipt_cursor, receipt_users)
    with pytest.raises(psycopg.errors.CheckViolation):
        insert_bare_attachment(
            receipt_cursor, receipt_users.organization_id, expense_id, receipt_users["worker"],
            state="stored", stored_at=date(2026, 12, 1),
        )


def test_unfinished_upload_may_become_deleting(receipt_cursor, receipt_users):
    # A's P3: a pending row without envelope can be moved to deleting
    expense_id = insert_receipt(receipt_cursor, receipt_users)
    attachment_id = insert_bare_attachment(
        receipt_cursor, receipt_users.organization_id, expense_id, receipt_users["worker"]
    )
    receipt_cursor.execute(
        "UPDATE expense_attachments SET state = 'deleting' WHERE id = %s", (attachment_id,)
    )
    assert_postgres_error(
        receipt_cursor, psycopg.errors.CheckViolation,
        "UPDATE expense_attachments SET state = 'stored', stored_at = now() WHERE id = %s",
        (attachment_id,),
    )


@pytest.mark.parametrize("column", ENVELOPE_COLUMNS)
def test_partial_envelope_is_refused(receipt_cursor, receipt_users, column):
    expense_id = insert_receipt(receipt_cursor, receipt_users)
    attachment_id = insert_attachment(
        receipt_cursor, receipt_users.organization_id, expense_id, receipt_users["worker"]
    )
    assert_postgres_error(
        receipt_cursor, psycopg.errors.CheckViolation,
        "UPDATE expense_attachments SET " + column + " = NULL WHERE id = %s",
        (attachment_id,),
    )


def test_pending_row_becomes_stored_with_its_envelope(receipt_cursor, receipt_users):
    cursor = receipt_cursor
    expense_id = insert_receipt(cursor, receipt_users)
    attachment_id = insert_bare_attachment(
        cursor, receipt_users.organization_id, expense_id, receipt_users["worker"]
    )
    values = attachment_values()
    cursor.execute(
        "UPDATE expense_attachments SET ciphertext_size = %s, ciphertext_sha256 = %s, "
        "chunk_size = %s, aad_version = 2, dek_id = %s, provider_id = 'p', kek_id = 'k', "
        "kek_version = 1, wrapped_key = %s, state = 'stored', stored_at = now() WHERE id = %s",
        (values["ciphertext_size"], values["ciphertext_sha256"], values["chunk_size"],
         values["dek_id"], values["wrapped_key"], attachment_id),
    )
    cursor.execute("SELECT state FROM expense_attachments WHERE id = %s", (attachment_id,))
    assert cursor.fetchone()[0] == "stored"


# RECEIPT-BE-FIX-01: three-valued logic of the envelope CHECKs and the size CHECK

DETAILS_COLUMNS = (
    "details_aad_version", "details_dek_id", "details_provider_id", "details_kek_id",
    "details_kek_version", "details_wrapped_key", "details_payload",
)


def full_details():
    return {
        "details_aad_version": 2,
        "details_dek_id": token_bytes(16),
        "details_provider_id": "test-provider",
        "details_kek_id": "test-kek",
        "details_kek_version": 1,
        "details_wrapped_key": token_bytes(64),
        "details_payload": token_bytes(40),
    }


def write_details(cursor, expense_id, values):
    assignments = []
    parameters = []
    for column in DETAILS_COLUMNS:
        assignments.append(column + " = %s")
        parameters.append(values[column])
    parameters.append(expense_id)
    cursor.execute(
        "UPDATE expenses SET " + ", ".join(assignments) + " WHERE id = %s", parameters
    )


@pytest.mark.parametrize("column", DETAILS_COLUMNS)
def test_one_details_column_alone_is_refused(receipt_cursor, receipt_users, column):
    expense_id = insert_receipt(receipt_cursor, receipt_users)
    values = {}
    for name in DETAILS_COLUMNS:
        values[name] = None
    values[column] = full_details()[column]
    with pytest.raises(psycopg.errors.CheckViolation):
        write_details(receipt_cursor, expense_id, values)


@pytest.mark.parametrize("column", DETAILS_COLUMNS)
def test_full_details_without_one_column_is_refused(receipt_cursor, receipt_users, column):
    expense_id = insert_receipt(receipt_cursor, receipt_users)
    values = full_details()
    values[column] = None
    with pytest.raises(psycopg.errors.CheckViolation):
        write_details(receipt_cursor, expense_id, values)


@pytest.mark.parametrize(
    "column, value",
    [
        ("details_aad_version", 1),
        ("details_aad_version", 3),
        ("details_dek_id", b"\x01" * 15),
        ("details_dek_id", b"\x01" * 17),
        ("details_provider_id", ""),
        ("details_kek_id", ""),
        ("details_kek_version", 0),
        ("details_wrapped_key", b""),
        ("details_wrapped_key", b"\x01" * 4097),
        ("details_payload", b""),
    ],
)
def test_invalid_details_value_is_refused(receipt_cursor, receipt_users, column, value):
    expense_id = insert_receipt(receipt_cursor, receipt_users)
    values = full_details()
    values[column] = value
    with pytest.raises(psycopg.errors.CheckViolation):
        write_details(receipt_cursor, expense_id, values)


def test_no_details_and_full_details_are_accepted(receipt_cursor, receipt_users):
    expense_id = insert_receipt(receipt_cursor, receipt_users)
    write_details(receipt_cursor, expense_id, full_details())
    empty = {}
    for name in DETAILS_COLUMNS:
        empty[name] = None
    write_details(receipt_cursor, expense_id, empty)
    values = full_details()
    values["details_wrapped_key"] = token_bytes(4096)
    values["details_payload"] = b"x"
    write_details(receipt_cursor, expense_id, values)


@pytest.mark.parametrize(
    "plaintext_size, chunk_size, ciphertext_size",
    [
        (1, 1, 8 + 1 + 16),
        (10, 1, 8 + 10 + 16 * 10),
        (65535, 65535, 8 + 65535 + 16),
        (65536, 65535, 8 + 65536 + 32),
        (10485760, 65535, 8 + 10485760 + 16 * 161),
    ],
)
def test_exact_ciphertext_size_is_accepted(receipt_cursor, receipt_users, plaintext_size,
                                           chunk_size, ciphertext_size):
    expense_id = insert_receipt(receipt_cursor, receipt_users)
    insert_attachment(
        receipt_cursor, receipt_users.organization_id, expense_id, receipt_users["worker"],
        plaintext_size=plaintext_size, chunk_size=chunk_size, ciphertext_size=ciphertext_size,
    )


@pytest.mark.parametrize(
    "plaintext_size, chunk_size, ciphertext_size",
    [
        (1, 1, 8 + 1 + 16 - 1),
        (1, 1, 8 + 1 + 16 + 1),
        (10, 1, 8 + 10 + 16 * 9),
        (65535, 65535, 8 + 65535 + 32),
        (65536, 65535, 8 + 65536 + 16),
        (10485760, 65535, 8 + 10485760 + 16 * 160),
        (100, 100, 0),
        (100, 100, -1),
    ],
)
def test_wrong_ciphertext_size_is_refused(receipt_cursor, receipt_users, plaintext_size,
                                          chunk_size, ciphertext_size):
    expense_id = insert_receipt(receipt_cursor, receipt_users)
    with pytest.raises(psycopg.errors.CheckViolation):
        insert_attachment(
            receipt_cursor, receipt_users.organization_id, expense_id, receipt_users["worker"],
            plaintext_size=plaintext_size, chunk_size=chunk_size, ciphertext_size=ciphertext_size,
        )


@pytest.mark.parametrize("state", ["stored", "deleting", "pending"])
def test_missing_ciphertext_size_needs_an_unsealed_row(receipt_cursor, receipt_users, state):
    # A NULL size is allowed only together with the whole NULL envelope of a
    # pending or deleting row, never in a sealed row of any state
    expense_id = insert_receipt(receipt_cursor, receipt_users)
    stored_at = None
    if state == "stored":
        stored_at = date(2026, 12, 1)
    with pytest.raises(psycopg.errors.CheckViolation):
        insert_attachment(
            receipt_cursor, receipt_users.organization_id, expense_id, receipt_users["worker"],
            ciphertext_size=None, state=state, stored_at=stored_at,
        )


@pytest.mark.parametrize(
    "weaker",
    [
        "CASE WHEN chunk_size IS NULL OR ciphertext_size IS NULL THEN true "
        "WHEN chunk_size >= 1 THEN ciphertext_size >= plaintext_size ELSE false END",
        "CASE WHEN chunk_size IS NULL OR ciphertext_size IS NULL THEN true "
        "WHEN chunk_size >= 1 THEN ciphertext_size = 8 + plaintext_size "
        "+ 16 * ((plaintext_size + chunk_size - 1) / chunk_size) ELSE true END",
    ],
)
def test_validate_raises_for_a_weaker_size_check(receipt_cursor, weaker):
    receipt_cursor.execute(
        "ALTER TABLE expense_attachments DROP CONSTRAINT chk_expense_attachments_ciphertext_size"
    )
    receipt_cursor.execute(
        "ALTER TABLE expense_attachments ADD CONSTRAINT chk_expense_attachments_ciphertext_size "
        "CHECK (" + weaker + ")"
    )
    with pytest.raises(RuntimeError):
        v028_receipts.validate(receipt_cursor)


def test_validate_raises_for_a_details_check_without_not_null_guards(receipt_cursor):
    # The CHECK of the old draft: a NULL column made it pass a partial envelope
    receipt_cursor.execute("ALTER TABLE expenses DROP CONSTRAINT chk_expenses_details_envelope")
    receipt_cursor.execute(
        "ALTER TABLE expenses ADD CONSTRAINT chk_expenses_details_envelope CHECK ("
        "(details_aad_version IS NULL AND details_dek_id IS NULL "
        "AND details_provider_id IS NULL AND details_kek_id IS NULL "
        "AND details_kek_version IS NULL AND details_wrapped_key IS NULL "
        "AND details_payload IS NULL) "
        "OR (details_aad_version = 2 AND octet_length(details_dek_id) = 16 "
        "AND char_length(details_provider_id) > 0 AND char_length(details_kek_id) > 0 "
        "AND details_kek_version >= 1 AND octet_length(details_wrapped_key) >= 1 "
        "AND octet_length(details_wrapped_key) <= 4096 "
        "AND octet_length(details_payload) >= 1))"
    )
    with pytest.raises(RuntimeError):
        v028_receipts.validate(receipt_cursor)
