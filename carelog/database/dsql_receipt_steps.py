"""Aurora DSQL baseline steps of the receipt storage (v028 proposal).

Additive steps for the end of B's step list (decision B1 of A, 2026-12-14):
the receipt schedule must never change a journaled step of the head
baseline, so B's CREATE TABLE expenses step stays as it is and the receipt
columns are added after it. One DDL statement per step, a reconcile per
step, indexes and constraint validations as asynchronous jobs.

Differences from postgres_migrations/v028_receipts.py (DSQL-ARCH-02 and B1):

    - ids and references are BIGINT, identities use (CACHE 1);
    - ALTER TABLE expenses ADD COLUMN only adds nullable columns without a
      default or a CHECK. expenses.revision is therefore nullable here
      (NOT NULL DEFAULT 1 on PostgreSQL), its CHECK allows NULL, and the
      receipt service always writes it;
    - each CHECK of expenses is added NOT VALID in one step and validated
      with ALTER TABLE ASYNC ... VALIDATE CONSTRAINT in the next one;
    - no foreign keys. This is a choice until probe PR-05, not a DSQL
      limit (DSQL documents foreign keys, F19). The service keeps the
      organization, client and current-version rules (RECEIPT-SEC-01 N1):
      the attachment state, expenses.current_attachment_id and the
      organization and receipt checks are written in one transaction, so
      the expenses row is the common OCC target.

Not wired: no step list of the runner imports this module yet, and nothing
here runs against a cluster. Cloud probes (A's CloudShell package): IDENTITY
CACHE 1 (SEQ-01), uuid, CHAR(n), ltrim and char_length and CASE inside
CHECK (valid key, 63 characters, non-hex and a trailing space -> 23514),
and the job id of ALTER TABLE ASYNC ... VALIDATE CONSTRAINT.

The grants are not steps here; they stay in B's grant section, last in the
step list (APPLICATION_PRIVILEGES of v028).
"""

from carelog.database.dsql_baseline import (
    RECONCILE_ABSENT,
    RECONCILE_DIFFERENT,
    RECONCILE_PRESENT,
    BaselineStep,
    make_index_reconciler,
    make_table_reconciler,
)
from carelog.database.postgres_migrate import normalize_check_condition
from carelog.database.postgres_migrations.v028_receipts import printed_check_condition


# Columns added to expenses: (name, type as format_type prints it, DDL type).
# All of them are nullable on DSQL.
EXPENSES_RECEIPT_COLUMNS = (
    ("client_id", "bigint", "BIGINT"),
    ("cost_class", "character varying(30)", "VARCHAR(30)"),
    ("idempotency_key", "uuid", "UUID"),
    ("deleted_at", "timestamp without time zone", "TIMESTAMP"),
    ("current_attachment_id", "bigint", "BIGINT"),
    ("revision", "bigint", "BIGINT"),
    ("details_aad_version", "integer", "INT"),
    ("details_dek_id", "bytea", "BYTEA"),
    ("details_provider_id", "character varying(64)", "VARCHAR(64)"),
    ("details_kek_id", "character varying(64)", "VARCHAR(64)"),
    ("details_kek_version", "integer", "INT"),
    ("details_wrapped_key", "bytea", "BYTEA"),
    ("details_payload", "bytea", "BYTEA"),
)

DETAILS_ENVELOPE_CONDITION = (
    "(details_aad_version IS NULL AND details_dek_id IS NULL "
    "AND details_provider_id IS NULL AND details_kek_id IS NULL "
    "AND details_kek_version IS NULL AND details_wrapped_key IS NULL "
    "AND details_payload IS NULL) "
    "OR (details_aad_version IS NOT NULL AND details_dek_id IS NOT NULL "
    "AND details_provider_id IS NOT NULL AND details_kek_id IS NOT NULL "
    "AND details_kek_version IS NOT NULL AND details_wrapped_key IS NOT NULL "
    "AND details_payload IS NOT NULL "
    "AND details_aad_version = 2 AND octet_length(details_dek_id) = 16 "
    "AND char_length(details_provider_id) > 0 AND char_length(details_kek_id) > 0 "
    "AND details_kek_version >= 1 AND octet_length(details_wrapped_key) >= 1 "
    "AND octet_length(details_wrapped_key) <= 4096 "
    "AND octet_length(details_payload) >= 1)"
)

# CHECK constraints of expenses: (name, condition in the DDL, condition as
# pg_get_constraintdef prints it, which writes IN as = ANY (ARRAY[...])).
# revision differs from PostgreSQL: NULL is allowed because the column is
# nullable here.
EXPENSES_RECEIPT_CHECKS = (
    ("chk_expenses_single_client",
     "visit_id IS NULL OR client_id IS NULL",
     "visit_id IS NULL OR client_id IS NULL"),
    ("chk_expenses_cost_class",
     "cost_class IN ('fuel', 'groceries', 'supplies', 'parking', 'other')",
     "cost_class = ANY (ARRAY['fuel', 'groceries', 'supplies', 'parking', 'other'])"),
    ("chk_expenses_revision",
     "revision IS NULL OR revision >= 1",
     "revision IS NULL OR revision >= 1"),
    ("chk_expenses_details_envelope",
     DETAILS_ENVELOPE_CONDITION,
     DETAILS_ENVELOPE_CONDITION),
)

ATTACHMENT_COLUMNS = (
    ("id", "bigint", True),
    ("organization_id", "bigint", True),
    ("expense_id", "bigint", True),
    ("created_by_user_id", "bigint", True),
    ("storage_key", "character(64)", True),
    ("content_type_code", "smallint", True),
    ("plaintext_size", "integer", True),
    ("ciphertext_size", "integer", False),
    ("ciphertext_sha256", "bytea", False),
    ("chunk_size", "integer", False),
    ("aad_version", "integer", False),
    ("dek_id", "bytea", False),
    ("provider_id", "character varying(64)", False),
    ("kek_id", "character varying(64)", False),
    ("kek_version", "integer", False),
    ("wrapped_key", "bytea", False),
    ("state", "character varying(10)", True),
    ("created_at", "timestamp without time zone", True),
    ("stored_at", "timestamp without time zone", False),
)

# A new table may have its CHECKs inline.
CREATE_ATTACHMENTS_STATEMENT = """
    CREATE TABLE expense_attachments (
        id BIGINT GENERATED BY DEFAULT AS IDENTITY (CACHE 1) PRIMARY KEY,
        organization_id BIGINT NOT NULL,
        expense_id BIGINT NOT NULL,
        created_by_user_id BIGINT NOT NULL,
        storage_key CHAR(64) NOT NULL,
        content_type_code SMALLINT NOT NULL,
        plaintext_size INT NOT NULL,
        ciphertext_size INT NULL,
        ciphertext_sha256 BYTEA NULL,
        chunk_size INT NULL,
        aad_version INT NULL,
        dek_id BYTEA NULL,
        provider_id VARCHAR(64) NULL,
        kek_id VARCHAR(64) NULL,
        kek_version INT NULL,
        wrapped_key BYTEA NULL,
        state VARCHAR(10) NOT NULL,
        created_at TIMESTAMP NOT NULL
            DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
        stored_at TIMESTAMP NULL,

        CONSTRAINT chk_expense_attachments_storage_key
            CHECK (char_length(storage_key) = 64
                   AND ltrim(storage_key, '0123456789abcdef') = ''),
        CONSTRAINT chk_expense_attachments_content_type
            CHECK (content_type_code IN (1, 2, 3)),
        CONSTRAINT chk_expense_attachments_plaintext_size
            CHECK (plaintext_size >= 1 AND plaintext_size <= 10485760),
        CONSTRAINT chk_expense_attachments_ciphertext_size
            CHECK (CASE WHEN chunk_size IS NULL OR ciphertext_size IS NULL THEN true
                   WHEN chunk_size >= 1
                       THEN ciphertext_size = 8 + plaintext_size
                            + 16 * ((plaintext_size + chunk_size - 1) / chunk_size)
                       ELSE false END),
        CONSTRAINT chk_expense_attachments_ciphertext_sha256
            CHECK (octet_length(ciphertext_sha256) = 32),
        CONSTRAINT chk_expense_attachments_chunk_size
            CHECK (chunk_size >= 1 AND chunk_size <= 65535),
        CONSTRAINT chk_expense_attachments_envelope
            CHECK (
                (state IN ('pending', 'deleting')
                 AND ciphertext_size IS NULL AND ciphertext_sha256 IS NULL
                 AND chunk_size IS NULL AND aad_version IS NULL
                 AND dek_id IS NULL AND provider_id IS NULL
                 AND kek_id IS NULL AND kek_version IS NULL
                 AND wrapped_key IS NULL)
                OR
                (ciphertext_size IS NOT NULL AND ciphertext_sha256 IS NOT NULL
                 AND chunk_size IS NOT NULL AND aad_version IS NOT NULL
                 AND dek_id IS NOT NULL AND provider_id IS NOT NULL
                 AND kek_id IS NOT NULL AND kek_version IS NOT NULL
                 AND wrapped_key IS NOT NULL
                 AND aad_version = 2
                 AND octet_length(dek_id) = 16
                 AND char_length(provider_id) > 0
                 AND char_length(kek_id) > 0
                 AND kek_version >= 1
                 AND octet_length(wrapped_key) >= 1
                 AND octet_length(wrapped_key) <= 4096)
            ),
        CONSTRAINT chk_expense_attachments_state
            CHECK (state IN ('pending', 'stored', 'deleting')),
        CONSTRAINT chk_expense_attachments_stored_at
            CHECK (state <> 'stored' OR stored_at IS NOT NULL)
    )
"""

# Indexes of v028 that serve only a PostgreSQL foreign key and have no
# DSQL step.
POSTGRES_ONLY_INDEXES = ("expense_attachments_pkey", "idx_expenses_current_attachment")

# (step name, index, table, unique, statement)
INDEX_STEPS = (
    ("receipt_uq_expenses_organization_id", "uq_expenses_organization_id", "expenses", True,
     "CREATE UNIQUE INDEX ASYNC uq_expenses_organization_id "
     "ON expenses (organization_id, id)"),
    ("receipt_uq_expenses_idempotency", "uq_expenses_idempotency", "expenses", True,
     "CREATE UNIQUE INDEX ASYNC uq_expenses_idempotency "
     "ON expenses (organization_id, created_by_user_id, idempotency_key)"),
    ("receipt_idx_expenses_organization_client", "idx_expenses_organization_client",
     "expenses", False,
     "CREATE INDEX ASYNC idx_expenses_organization_client "
     "ON expenses (organization_id, client_id)"),
    ("receipt_idx_expenses_organization_user_date", "idx_expenses_organization_user_date",
     "expenses", False,
     "CREATE INDEX ASYNC idx_expenses_organization_user_date "
     "ON expenses (organization_id, user_id, expense_date, id)"),
    ("receipt_uq_expense_attachments_storage_key", "uq_expense_attachments_storage_key",
     "expense_attachments", True,
     "CREATE UNIQUE INDEX ASYNC uq_expense_attachments_storage_key "
     "ON expense_attachments (storage_key)"),
    ("receipt_uq_expense_attachments_organization_expense_id",
     "uq_expense_attachments_organization_expense_id", "expense_attachments", True,
     "CREATE UNIQUE INDEX ASYNC uq_expense_attachments_organization_expense_id "
     "ON expense_attachments (organization_id, expense_id, id)"),
    ("receipt_idx_expense_attachments_state_created", "idx_expense_attachments_state_created",
     "expense_attachments", False,
     "CREATE INDEX ASYNC idx_expense_attachments_state_created "
     "ON expense_attachments (state, created_at)"),
)

COLUMN_QUERY = """
    SELECT format_type(a.atttypid, a.atttypmod), a.attnotnull
    FROM pg_class AS c
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    JOIN pg_attribute AS a ON a.attrelid = c.oid
    WHERE n.nspname = 'public'
      AND c.relname = %s
      AND c.relkind = 'r'
      AND a.attname = %s
      AND a.attnum > 0
      AND NOT a.attisdropped
"""

NOT_VALID_SUFFIX = " NOT VALID"

CHECK_QUERY = """
    SELECT c.contype::text, pg_get_constraintdef(c.oid), c.convalidated
    FROM pg_constraint AS c
    JOIN pg_class AS t ON t.oid = c.conrelid
    JOIN pg_namespace AS n ON n.oid = t.relnamespace
    WHERE n.nspname = 'public'
      AND t.relname = %s
      AND c.conname = %s
"""


def make_column_reconciler(table, column, column_type):
    """Reconcile an ADD COLUMN step: a nullable column of the given type."""
    def reconcile(cursor):
        cursor.execute(COLUMN_QUERY, (table, column))
        rows = cursor.fetchall()
        if len(rows) == 0:
            return RECONCILE_ABSENT
        if rows != [(column_type, False)]:
            return RECONCILE_DIFFERENT
        return RECONCILE_PRESENT

    return reconcile


def make_check_reconciler(table, name, printed_condition, require_validated):
    """Reconcile an ADD CONSTRAINT ... NOT VALID step or its VALIDATE step.

    For the add step a constraint with the expected condition is present,
    validated or not. For the validate step a constraint that is not yet
    validated is absent (validating again is safe), and a missing one is
    different: the add step before it should have made it.
    """
    expected = normalize_check_condition(printed_condition)

    def reconcile(cursor):
        cursor.execute(CHECK_QUERY, (table, name))
        rows = cursor.fetchall()
        if len(rows) == 0:
            if require_validated:
                return RECONCILE_DIFFERENT
            return RECONCILE_ABSENT
        if len(rows) != 1:
            return RECONCILE_DIFFERENT
        row = rows[0]
        if row[0] != "c" or type(row[1]) is not str or type(row[2]) is not bool:
            return RECONCILE_DIFFERENT
        definition = row[1]
        validated = row[2]
        # pg_get_constraintdef ends the text of a constraint that is not yet
        # validated with " NOT VALID". The state comes from convalidated;
        # the suffix must agree with it and is not part of the condition.
        if definition.endswith(NOT_VALID_SUFFIX):
            if validated:
                return RECONCILE_DIFFERENT
            definition = definition[:len(definition) - len(NOT_VALID_SUFFIX)]
        elif not validated:
            return RECONCILE_DIFFERENT
        if normalize_check_condition(printed_check_condition(definition)) != expected:
            return RECONCILE_DIFFERENT
        if require_validated and not validated:
            return RECONCILE_ABSENT
        return RECONCILE_PRESENT

    return reconcile


def receipt_steps():
    """Return the receipt steps, in order, for the end of B's step list."""
    steps = [
        BaselineStep(
            name="receipt_create_expense_attachments",
            statement=CREATE_ATTACHMENTS_STATEMENT,
            reconcile=make_table_reconciler("expense_attachments", ATTACHMENT_COLUMNS),
        ),
    ]

    for name, column_type, ddl_type in EXPENSES_RECEIPT_COLUMNS:
        steps.append(
            BaselineStep(
                name="receipt_add_expenses_" + name,
                statement="ALTER TABLE expenses ADD COLUMN " + name + " " + ddl_type,
                reconcile=make_column_reconciler("expenses", name, column_type),
            )
        )

    for name, condition, printed_condition in EXPENSES_RECEIPT_CHECKS:
        steps.append(
            BaselineStep(
                name="receipt_add_" + name,
                statement=(
                    "ALTER TABLE expenses ADD CONSTRAINT " + name
                    + " CHECK (" + condition + ") NOT VALID"
                ),
                reconcile=make_check_reconciler("expenses", name, printed_condition, False),
            )
        )
        steps.append(
            BaselineStep(
                name="receipt_validate_" + name,
                statement="ALTER TABLE ASYNC expenses VALIDATE CONSTRAINT " + name,
                reconcile=make_check_reconciler("expenses", name, printed_condition, True),
                async_index=True,
            )
        )

    for step_name, index, table, unique, statement in INDEX_STEPS:
        steps.append(
            BaselineStep(
                name=step_name,
                statement=statement,
                reconcile=make_index_reconciler(index, table, unique),
                async_index=True,
            )
        )
    return steps
