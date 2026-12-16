# RECEIPT-02: offline checks of the additive DSQL baseline steps of the
# receipt storage (A's decision B1). Nothing runs against a database here;
# the reconcilers get a fake cursor.

import pytest

from carelog.database import dsql_receipt_steps
from carelog.database.dsql_baseline import (
    RECONCILE_ABSENT,
    RECONCILE_DIFFERENT,
    RECONCILE_PRESENT,
    BaselineStep,
    check_steps,
)
from carelog.database.postgres_migrate import normalize_check_condition
from carelog.database.postgres_migrations import v028_receipts


# PostgreSQL types of v028 that DSQL-ARCH-02 widens on DSQL
WIDENED_COLUMNS = (
    "id", "organization_id", "expense_id", "created_by_user_id",
    "client_id", "current_attachment_id",
)


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows
        self.executed = []

    def execute(self, statement, parameters):
        self.executed.append(parameters)

    def fetchall(self):
        return self.rows


def dsql_type(name, postgres_type):
    if name in WIDENED_COLUMNS and postgres_type == "integer":
        return "bigint"
    return postgres_type


def steps_by_name():
    found = {}
    for step in dsql_receipt_steps.receipt_steps():
        found[step.name] = step
    return found


def test_steps_are_valid_for_the_runner():
    steps = dsql_receipt_steps.receipt_steps()
    check_steps(steps)
    for step in steps:
        assert isinstance(step, BaselineStep)
        assert step.name.startswith("receipt_")


def test_one_ddl_statement_per_step():
    for step in dsql_receipt_steps.receipt_steps():
        assert step.statement.count(";") == 0
        first_word = step.statement.strip().split(" ")[0]
        assert first_word in ("CREATE", "ALTER")


def test_expenses_step_of_the_head_baseline_is_not_changed():
    # B1: no CREATE TABLE expenses here; only additive steps
    for step in dsql_receipt_steps.receipt_steps():
        assert "CREATE TABLE EXPENSES " not in step.statement.upper() + " "


def test_added_columns_are_nullable_without_default_or_check():
    for step in dsql_receipt_steps.receipt_steps():
        if " ADD COLUMN " not in step.statement:
            continue
        upper = step.statement.upper()
        assert "NOT NULL" not in upper
        assert "DEFAULT" not in upper
        assert "CHECK" not in upper
        assert "CONSTRAINT" not in upper


def test_every_expenses_check_is_added_not_valid_then_validated():
    steps = dsql_receipt_steps.receipt_steps()
    names = []
    for step in steps:
        names.append(step.name)

    for name, condition, printed in dsql_receipt_steps.EXPENSES_RECEIPT_CHECKS:
        add_index = names.index("receipt_add_" + name)
        validate_index = names.index("receipt_validate_" + name)
        assert validate_index == add_index + 1
        assert steps[add_index].statement.endswith(" NOT VALID")
        assert steps[add_index].async_index is False
        assert steps[validate_index].statement == (
            "ALTER TABLE ASYNC expenses VALIDATE CONSTRAINT " + name
        )
        assert steps[validate_index].async_index is True


def test_columns_come_before_their_checks_and_indexes():
    names = []
    for step in dsql_receipt_steps.receipt_steps():
        names.append(step.name)
    last_column = names.index("receipt_add_expenses_details_payload")
    first_check = names.index("receipt_add_chk_expenses_single_client")
    first_index = names.index("receipt_uq_expenses_organization_id")
    assert names[0] == "receipt_create_expense_attachments"
    assert last_column < first_check < first_index


def test_index_steps_are_asynchronous():
    for step in dsql_receipt_steps.receipt_steps():
        if " INDEX " in step.statement:
            assert step.async_index is True
            assert " INDEX ASYNC " in step.statement


def test_no_foreign_keys_on_dsql():
    for step in dsql_receipt_steps.receipt_steps():
        assert "REFERENCES" not in step.statement.upper()
        assert "FOREIGN KEY" not in step.statement.upper()


def test_columns_match_the_postgres_migration():
    expected = []
    for name, column_type, nullable, default in v028_receipts.ATTACHMENT_COLUMNS:
        expected.append((name, dsql_type(name, column_type), nullable == "NO"))
    assert dsql_receipt_steps.ATTACHMENT_COLUMNS == tuple(expected)

    # Same names, order and types; every expenses column is nullable on DSQL
    expected = []
    for name, column_type, nullable, default in v028_receipts.EXPENSE_COLUMNS:
        expected.append((name, dsql_type(name, column_type)))
    found = []
    for name, column_type, ddl_type in dsql_receipt_steps.EXPENSES_RECEIPT_COLUMNS:
        found.append((name, column_type))
    assert found == expected


def test_checks_match_the_postgres_migration():
    # The same conditions as v028, except revision, which allows NULL here
    for name, condition, printed in dsql_receipt_steps.EXPENSES_RECEIPT_CHECKS:
        postgres = v028_receipts.CHECK_CONSTRAINTS[("expenses", name)]
        if name == "chk_expenses_revision":
            assert printed == "revision IS NULL OR revision >= 1"
            continue
        assert normalize_check_condition(printed) == normalize_check_condition(postgres)

    postgres_names = set()
    for table, name in v028_receipts.CHECK_CONSTRAINTS:
        postgres_names.add(name)
    text = dsql_receipt_steps.CREATE_ATTACHMENTS_STATEMENT
    for name, condition, printed in dsql_receipt_steps.EXPENSES_RECEIPT_CHECKS:
        text = text + " CONSTRAINT " + name + " "
    for name in postgres_names:
        assert "CONSTRAINT " + name + "\n" in text or "CONSTRAINT " + name + " " in text


def test_every_postgres_index_has_a_dsql_step():
    dsql_indexes = set()
    for step_name, index, table, unique, statement in dsql_receipt_steps.INDEX_STEPS:
        dsql_indexes.add((table, index, unique))

    for table, name, unique, columns in v028_receipts.INDEXES:
        if name in dsql_receipt_steps.POSTGRES_ONLY_INDEXES:
            continue
        assert (table, name, unique) in dsql_indexes


@pytest.mark.parametrize(
    "rows, expected",
    [
        ([], RECONCILE_ABSENT),
        ([("bigint", False)], RECONCILE_PRESENT),
        ([("bigint", True)], RECONCILE_DIFFERENT),
        ([("integer", False)], RECONCILE_DIFFERENT),
    ],
)
def test_column_reconcile(rows, expected):
    reconcile = steps_by_name()["receipt_add_expenses_client_id"].reconcile
    cursor = FakeCursor(rows)
    assert reconcile(cursor) == expected
    assert cursor.executed == [("expenses", "client_id")]


# pg_get_constraintdef as PostgreSQL prints it after ADD CONSTRAINT ...
# NOT VALID, and after VALIDATE CONSTRAINT (B's R1)
CHECK_PRINTED = "CHECK (((revision IS NULL) OR (revision >= 1)))"
CHECK_PRINTED_NOT_VALID = CHECK_PRINTED + " NOT VALID"


@pytest.mark.parametrize(
    "step_name, rows, expected",
    [
        ("receipt_add_chk_expenses_revision", [], RECONCILE_ABSENT),
        # Right after its own DDL the add step matches
        ("receipt_add_chk_expenses_revision",
         [("c", CHECK_PRINTED_NOT_VALID, False)], RECONCILE_PRESENT),
        ("receipt_add_chk_expenses_revision", [("c", CHECK_PRINTED, True)], RECONCILE_PRESENT),
        ("receipt_add_chk_expenses_revision",
         [("c", "CHECK ((revision >= 1)) NOT VALID", False)], RECONCILE_DIFFERENT),
        ("receipt_add_chk_expenses_revision",
         [("f", CHECK_PRINTED_NOT_VALID, False)], RECONCILE_DIFFERENT),
        # The suffix must agree with convalidated
        ("receipt_add_chk_expenses_revision",
         [("c", CHECK_PRINTED_NOT_VALID, True)], RECONCILE_DIFFERENT),
        ("receipt_add_chk_expenses_revision", [("c", CHECK_PRINTED, False)], RECONCILE_DIFFERENT),
        ("receipt_validate_chk_expenses_revision", [], RECONCILE_DIFFERENT),
        # Before VALIDATE (also a rerun after an interrupted validate): absent
        ("receipt_validate_chk_expenses_revision",
         [("c", CHECK_PRINTED_NOT_VALID, False)], RECONCILE_ABSENT),
        ("receipt_validate_chk_expenses_revision",
         [("c", CHECK_PRINTED, True)], RECONCILE_PRESENT),
    ],
)
def test_check_reconcile(step_name, rows, expected):
    reconcile = steps_by_name()[step_name].reconcile
    assert reconcile(FakeCursor(rows)) == expected


def test_cost_class_reconcile_accepts_the_printed_form():
    printed = (
        "CHECK (((cost_class)::text = ANY ((ARRAY['fuel'::character varying, "
        "'groceries'::character varying, 'supplies'::character varying, "
        "'parking'::character varying, 'other'::character varying])::text[])))"
    )
    reconcile = steps_by_name()["receipt_validate_chk_expenses_cost_class"].reconcile
    assert reconcile(FakeCursor([("c", printed, True)])) == RECONCILE_PRESENT


# RECEIPT-BE-FIX-01: pg_get_constraintdef prints a CASE over several lines

PRINTED_SIZE_CHECK = (
    "CHECK (\n"
    "CASE\n"
    "    WHEN ((chunk_size IS NULL) OR (ciphertext_size IS NULL)) THEN true\n"
    "    WHEN (chunk_size >= 1) THEN (ciphertext_size = ((8 + plaintext_size) + "
    "(16 * (((plaintext_size + chunk_size) - 1) / chunk_size))))\n"
    "    ELSE false\n"
    "END)"
)


def test_a_multi_line_case_matches_the_expected_size_check():
    from carelog.database.postgres_migrations.v028_receipts import printed_check_condition

    expected = v028_receipts.CHECK_CONSTRAINTS[("expense_attachments", "chk_expense_attachments_ciphertext_size")]
    found = normalize_check_condition(printed_check_condition(PRINTED_SIZE_CHECK))
    assert found == normalize_check_condition(expected)
    # Without the line breaks handled, the same text never matched
    assert normalize_check_condition(PRINTED_SIZE_CHECK) != normalize_check_condition(expected)


@pytest.mark.parametrize(
    "changed",
    [
        PRINTED_SIZE_CHECK.replace("ELSE false", "ELSE true"),
        PRINTED_SIZE_CHECK.replace("(ciphertext_size = ", "(ciphertext_size >= "),
        PRINTED_SIZE_CHECK.replace("(16 * ", "(15 * "),
        PRINTED_SIZE_CHECK.replace("THEN true\n", "THEN false\n"),
    ],
)
def test_a_changed_size_check_never_matches(changed):
    from carelog.database.postgres_migrations.v028_receipts import printed_check_condition

    expected = v028_receipts.CHECK_CONSTRAINTS[("expense_attachments", "chk_expense_attachments_ciphertext_size")]
    assert normalize_check_condition(printed_check_condition(changed)) != normalize_check_condition(expected)


def test_the_details_check_names_every_column_with_is_not_null():
    # Three-valued logic: a branch without these guards is NULL for a partial
    # envelope, and a CHECK accepts NULL
    for condition in (
        v028_receipts.CHECK_CONSTRAINTS[("expenses", "chk_expenses_details_envelope")],
        dsql_receipt_steps.DETAILS_ENVELOPE_CONDITION,
    ):
        second_branch = condition.split(" OR ", 1)[1]
        for column in ("details_aad_version", "details_dek_id", "details_provider_id",
                       "details_kek_id", "details_kek_version", "details_wrapped_key",
                       "details_payload"):
            assert column + " IS NOT NULL" in second_branch
    attachment = v028_receipts.CHECK_CONSTRAINTS[("expense_attachments", "chk_expense_attachments_envelope")]
    second_branch = attachment.split(" OR ", 1)[1]
    for column in ("ciphertext_size", "ciphertext_sha256", "chunk_size", "aad_version", "dek_id",
                   "provider_id", "kek_id", "kek_version", "wrapped_key"):
        assert column + " IS NOT NULL" in second_branch
