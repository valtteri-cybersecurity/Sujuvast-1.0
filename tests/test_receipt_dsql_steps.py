# RECEIPT-02: offline checks of the DSQL baseline steps of the receipt
# storage. Nothing runs against a database here.

from carelog.database import dsql_receipt_steps
from carelog.database.dsql_baseline import BaselineStep, check_steps
from carelog.database.postgres_migrations import v028_receipts


# PostgreSQL types of v028 that DSQL-ARCH-02 widens on DSQL
DSQL_TYPE_CHANGES = {"integer": "bigint"}
WIDENED_COLUMNS = (
    "id", "organization_id", "expense_id", "created_by_user_id",
    "client_id", "current_attachment_id",
)


def dsql_type(name, postgres_type):
    if name in WIDENED_COLUMNS and postgres_type in DSQL_TYPE_CHANGES:
        return DSQL_TYPE_CHANGES[postgres_type]
    return postgres_type


def expected_dsql_columns(postgres_columns):
    expected = []
    for name, column_type, nullable, default in postgres_columns:
        expected.append((name, dsql_type(name, column_type), nullable == "NO"))
    return tuple(expected)


def test_steps_are_valid_for_the_runner():
    steps = dsql_receipt_steps.receipt_steps()
    check_steps(steps)
    for step in steps:
        assert isinstance(step, BaselineStep)
        assert step.name.startswith("receipt_")


def test_one_ddl_statement_per_step():
    for step in dsql_receipt_steps.receipt_steps():
        assert step.statement.count(";") == 0
        assert step.statement.strip().upper().startswith("CREATE ")


def test_index_steps_are_asynchronous():
    steps = dsql_receipt_steps.receipt_steps()
    for step in steps[1:]:
        assert step.async_index is True
        assert " INDEX ASYNC " in step.statement


def test_no_foreign_keys_on_dsql():
    for step in dsql_receipt_steps.receipt_steps():
        assert "REFERENCES" not in step.statement.upper()
        assert "FOREIGN KEY" not in step.statement.upper()


def test_columns_match_the_postgres_migration():
    assert dsql_receipt_steps.ATTACHMENT_COLUMNS == expected_dsql_columns(
        v028_receipts.ATTACHMENT_COLUMNS
    )
    assert dsql_receipt_steps.EXPENSES_RECEIPT_COLUMNS == expected_dsql_columns(
        v028_receipts.EXPENSE_COLUMNS
    )


def test_column_definitions_follow_the_column_list():
    columns = dsql_receipt_steps.EXPENSES_RECEIPT_COLUMNS
    definitions = dsql_receipt_steps.EXPENSES_RECEIPT_COLUMN_DEFINITIONS
    assert len(columns) == len(definitions)
    index = 0
    while index < len(columns):
        assert definitions[index].startswith(columns[index][0] + " ")
        assert ("NOT NULL" in definitions[index]) == columns[index][2]
        index = index + 1


def test_every_postgres_index_has_a_dsql_step():
    dsql_indexes = set()
    for step_name, index, table, unique, statement in dsql_receipt_steps.INDEX_STEPS:
        dsql_indexes.add((table, index, unique))

    for table, name, unique, columns in v028_receipts.INDEXES:
        if name in dsql_receipt_steps.POSTGRES_ONLY_INDEXES:
            continue
        assert (table, name, unique) in dsql_indexes


def test_every_postgres_check_has_a_dsql_check():
    texts = dsql_receipt_steps.CREATE_ATTACHMENTS_STATEMENT
    for check in dsql_receipt_steps.EXPENSES_RECEIPT_CHECKS:
        texts = texts + check
    for table, name in v028_receipts.CHECK_CONSTRAINTS:
        assert "CONSTRAINT " + name + "\n" in texts or "CONSTRAINT " + name + " " in texts
