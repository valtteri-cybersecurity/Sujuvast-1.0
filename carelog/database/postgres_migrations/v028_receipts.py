# RECEIPT-02: receipt storage (Kuittivarasto), with the data model of the
# receipt encryption architecture RECEIPT-SEC-01 (A).
#
# A receipt is an expense row with a few new columns. Each stored file
# version is one row of expense_attachments; the file bytes are encrypted
# by the application and kept in object storage, never in the database.
#
# NOT REGISTERED. This is a migration proposal for review (A and B).
# postgres_migrate.py does not run it. The migration history must have no
# gaps, so this file can be registered only after v026 (customer profile
# type) and v027 (alias storage). Registration also needs the new columns,
# constraints, indexes and foreign keys in the validator's expectations and
# the privileges below in postgres_permissions.py. Never apply this file by
# hand to a real database.
#
# Rules kept by the schema:
#   - Amount, date, category, cost class, client and visit references,
#     the idempotency key and the timestamps stay plaintext: reports, sums,
#     sorting and the month filter need them.
#   - The merchant ("Ostopaikka") and the notes are sealed together as one
#     envelope (field EXPENSE_RECEIPT_DETAILS, one data key). There is no
#     plaintext merchant column. The envelope columns are all NULL or all
#     set. revision is the AAD revision of the envelope and grows on every
#     write of the details.
#   - The client of a receipt has one source. A receipt linked to a visit
#     has no own client_id (the client comes from the visit); a receipt
#     without a visit may name a client. Both together are refused.
#   - client_id points to a client of the same organization (composite
#     foreign key, PostgreSQL only; clients are archived, never deleted).
#   - A create with the same idempotency key by the same user in the same
#     organization stores one row only.
#   - A deleted receipt keeps its row (deleted_at); retention is decided
#     by the owner.
#   - A file is never overwritten. A replacement is a new attachment row;
#     expenses.current_attachment_id names the valid version, which must be
#     an attachment of the same receipt and organization.
#   - An attachment has a server-made random storage key, a type code that
#     the server decided from the file content, bounded sizes and the
#     envelope of its data key. The row is inserted pending with its
#     IDENTITY id and no envelope (the id is the AAD revision, so the file
#     is sealed after the insert and no sequence privilege is needed); the
#     envelope is written when the row becomes stored. No file name or
#     other user metadata.
#
# Existing rows get NULL in the new nullable columns and revision 1 from a
# constant default, so no UPDATE runs on them: no trigger fires and
# updated_at does not change. The existing description column is kept as it
# is; its classification is handled separately (no data is moved here).
#
# Aurora DSQL: these statements never run there. The DSQL baseline gets the
# same columns inside the CREATE TABLE expenses step and its own steps for
# expense_attachments (dsql_receipt_steps.py). Foreign keys are PostgreSQL
# only; on DSQL the service keeps the same rules.

from carelog.database.postgres_migrate import normalize_check_condition


# Allowed values of the optional cost class ("Kululuokka"). A proposal:
# the owner decides the final list (RECEIPT-01, open question 5).
COST_CLASSES = ("fuel", "groceries", "supplies", "parking", "other")

# Type codes of a stored file, decided by the server from the file content.
CONTENT_TYPE_JPEG = 1
CONTENT_TYPE_PNG = 2
CONTENT_TYPE_PDF = 3

# Largest plaintext file: 10 MiB (RECEIPT-01, open question 6).
MAX_ATTACHMENT_BYTES = 10485760

# Largest plaintext chunk of the chunked AEAD (aead.MAX_PLAINTEXT_BYTE_LENGTH).
MAX_CHUNK_BYTES = 65535

# Size of a stored object of the chunked AEAD (payload format 2): a format
# byte and a 7-byte nonce prefix, then every chunk with its 16-byte tag.
# The CHECK below requires exactly this size (RECEIPT-SEC-01, N2).
OBJECT_HEADER_BYTES = 8
CHUNK_TAG_BYTES = 16

ATTACHMENT_STATES = ("pending", "stored", "deleting")

# The only AAD version of these envelopes (organization binding, AAD v2).
ENVELOPE_AAD_VERSION = 2

UTC_NOW = "(CURRENT_TIMESTAMP AT TIME ZONE 'UTC'::text)"

# Columns added to the end of expenses, as the validator reads them:
# name, type, nullable, default.
EXPENSE_COLUMNS = [
    ("client_id", "integer", "YES", None),
    ("cost_class", "character varying(30)", "YES", None),
    ("idempotency_key", "uuid", "YES", None),
    ("deleted_at", "timestamp without time zone", "YES", None),
    ("current_attachment_id", "integer", "YES", None),
    ("revision", "bigint", "NO", "1"),
    ("details_aad_version", "integer", "YES", None),
    ("details_dek_id", "bytea", "YES", None),
    ("details_provider_id", "character varying(64)", "YES", None),
    ("details_kek_id", "character varying(64)", "YES", None),
    ("details_kek_version", "integer", "YES", None),
    ("details_wrapped_key", "bytea", "YES", None),
    ("details_payload", "bytea", "YES", None),
]

ATTACHMENT_COLUMNS = [
    ("id", "integer", "NO", None),
    ("organization_id", "integer", "NO", None),
    ("expense_id", "integer", "NO", None),
    ("created_by_user_id", "integer", "NO", None),
    ("storage_key", "character(64)", "NO", None),
    ("content_type_code", "smallint", "NO", None),
    ("plaintext_size", "integer", "NO", None),
    ("ciphertext_size", "integer", "YES", None),
    ("ciphertext_sha256", "bytea", "YES", None),
    ("chunk_size", "integer", "YES", None),
    ("aad_version", "integer", "YES", None),
    ("dek_id", "bytea", "YES", None),
    ("provider_id", "character varying(64)", "YES", None),
    ("kek_id", "character varying(64)", "YES", None),
    ("kek_version", "integer", "YES", None),
    ("wrapped_key", "bytea", "YES", None),
    ("state", "character varying(10)", "NO", None),
    ("created_at", "timestamp without time zone", "NO", UTC_NOW),
    ("stored_at", "timestamp without time zone", "YES", None),
]

# CHECK constraints: (table, name) -> condition in the form that
# postgres_migrate.normalize_check_condition compares.
CHECK_CONSTRAINTS = {
    ("expenses", "chk_expenses_single_client"): (
        "visit_id IS NULL OR client_id IS NULL"
    ),
    ("expenses", "chk_expenses_cost_class"): (
        "cost_class = ANY (ARRAY['fuel', 'groceries', 'supplies', 'parking', 'other'])"
    ),
    ("expenses", "chk_expenses_revision"): "revision >= 1",
    ("expenses", "chk_expenses_details_envelope"): (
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
    ),
    ("expense_attachments", "chk_expense_attachments_storage_key"): (
        "char_length(storage_key) = 64 "
        "AND ltrim(storage_key, '0123456789abcdef') = ''"
    ),
    ("expense_attachments", "chk_expense_attachments_content_type"): (
        "content_type_code = ANY (ARRAY[1, 2, 3])"
    ),
    ("expense_attachments", "chk_expense_attachments_plaintext_size"): (
        "plaintext_size >= 1 AND plaintext_size <= 10485760"
    ),
    ("expense_attachments", "chk_expense_attachments_ciphertext_size"): (
        "CASE WHEN chunk_size IS NULL OR ciphertext_size IS NULL THEN true "
        "WHEN chunk_size >= 1 THEN ciphertext_size = 8 + plaintext_size "
        "+ 16 * ((plaintext_size + chunk_size - 1) / chunk_size) ELSE false END"
    ),
    ("expense_attachments", "chk_expense_attachments_ciphertext_sha256"): (
        "octet_length(ciphertext_sha256) = 32"
    ),
    ("expense_attachments", "chk_expense_attachments_chunk_size"): (
        "chunk_size >= 1 AND chunk_size <= 65535"
    ),
    # The envelope and ciphertext values are written when the file is
    # sealed, after the pending row has its id (the AAD revision). NULL only
    # in pending and deleting rows (an unfinished upload may be removed);
    # a stored row always has all of them. Deleting rows are never opened.
    ("expense_attachments", "chk_expense_attachments_envelope"): (
        "(state = ANY (ARRAY['pending', 'deleting']) AND ciphertext_size IS NULL "
        "AND ciphertext_sha256 IS NULL "
        "AND chunk_size IS NULL AND aad_version IS NULL AND dek_id IS NULL "
        "AND provider_id IS NULL AND kek_id IS NULL AND kek_version IS NULL "
        "AND wrapped_key IS NULL) "
        "OR (ciphertext_size IS NOT NULL AND ciphertext_sha256 IS NOT NULL "
        "AND chunk_size IS NOT NULL AND aad_version IS NOT NULL AND dek_id IS NOT NULL "
        "AND provider_id IS NOT NULL AND kek_id IS NOT NULL AND kek_version IS NOT NULL "
        "AND wrapped_key IS NOT NULL AND aad_version = 2 AND octet_length(dek_id) = 16 "
        "AND char_length(provider_id) > 0 AND char_length(kek_id) > 0 "
        "AND kek_version >= 1 AND octet_length(wrapped_key) >= 1 "
        "AND octet_length(wrapped_key) <= 4096)"
    ),
    ("expense_attachments", "chk_expense_attachments_state"): (
        "state = ANY (ARRAY['pending', 'stored', 'deleting'])"
    ),
    ("expense_attachments", "chk_expense_attachments_stored_at"): (
        "state <> 'stored' OR stored_at IS NOT NULL"
    ),
}

# Indexes: (table, name, unique, columns)
INDEXES = [
    ("expenses", "uq_expenses_organization_id", True, ["organization_id", "id"]),
    ("expenses", "uq_expenses_idempotency", True,
     ["organization_id", "created_by_user_id", "idempotency_key"]),
    ("expenses", "idx_expenses_organization_client", False, ["organization_id", "client_id"]),
    ("expenses", "idx_expenses_organization_user_date", False,
     ["organization_id", "user_id", "expense_date", "id"]),
    ("expenses", "idx_expenses_current_attachment", False,
     ["organization_id", "id", "current_attachment_id"]),
    ("expense_attachments", "expense_attachments_pkey", True, ["id"]),
    ("expense_attachments", "uq_expense_attachments_storage_key", True, ["storage_key"]),
    ("expense_attachments", "uq_expense_attachments_organization_expense_id", True,
     ["organization_id", "expense_id", "id"]),
    ("expense_attachments", "idx_expense_attachments_state_created", False,
     ["state", "created_at"]),
]

# Foreign keys: (table, name, columns, target, target columns). Every one
# is ON UPDATE RESTRICT ON DELETE RESTRICT.
FOREIGN_KEYS = [
    ("expenses", "fk_expenses_organization_client",
     ["organization_id", "client_id"], "clients", ["organization_id", "id"]),
    ("expenses", "fk_expenses_current_attachment",
     ["organization_id", "id", "current_attachment_id"], "expense_attachments",
     ["organization_id", "expense_id", "id"]),
    ("expense_attachments", "fk_expense_attachments_organization",
     ["organization_id"], "organizations", ["id"]),
    ("expense_attachments", "fk_expense_attachments_organization_expense",
     ["organization_id", "expense_id"], "expenses", ["organization_id", "id"]),
    ("expense_attachments", "fk_expense_attachments_organization_member",
     ["organization_id", "created_by_user_id"], "organization_memberships",
     ["organization_id", "user_id"]),
]

# Privileges of the application account after registration: table ->
# privileges. A receipt row is never deleted (soft delete). DELETE on
# expense_attachments is provisional (B4, A decides): the service deletes
# only rows in state pending or deleting, after their object is gone, and
# never a stored row. The least-privilege alternative moves DELETE to a
# separate maintenance role and path (AWS/IAM: A and the owner).
APPLICATION_PRIVILEGES = {
    "expense_attachments": ("SELECT", "INSERT", "UPDATE", "DELETE"),
}

COLUMN_ERROR = "Invalid columns: "
CONSTRAINT_ERROR = "Invalid constraint: "
INDEX_ERROR = "Invalid index: "
FOREIGN_KEY_ERROR = "Invalid foreign key: "


def upgrade(cursor):
    cursor.execute("""
        ALTER TABLE expenses
            ADD COLUMN client_id INT NULL,
            ADD COLUMN cost_class VARCHAR(30) NULL,
            ADD COLUMN idempotency_key UUID NULL,
            ADD COLUMN deleted_at TIMESTAMP NULL,
            ADD COLUMN current_attachment_id INT NULL,
            ADD COLUMN revision BIGINT NOT NULL DEFAULT 1,
            ADD COLUMN details_aad_version INT NULL,
            ADD COLUMN details_dek_id BYTEA NULL,
            ADD COLUMN details_provider_id VARCHAR(64) NULL,
            ADD COLUMN details_kek_id VARCHAR(64) NULL,
            ADD COLUMN details_kek_version INT NULL,
            ADD COLUMN details_wrapped_key BYTEA NULL,
            ADD COLUMN details_payload BYTEA NULL,
            ADD CONSTRAINT chk_expenses_single_client
                CHECK (visit_id IS NULL OR client_id IS NULL),
            ADD CONSTRAINT chk_expenses_cost_class
                CHECK (cost_class IN ('fuel', 'groceries', 'supplies', 'parking', 'other')),
            ADD CONSTRAINT chk_expenses_revision
                CHECK (revision >= 1),
            ADD CONSTRAINT chk_expenses_details_envelope
                CHECK (
                    (details_aad_version IS NULL
                     AND details_dek_id IS NULL
                     AND details_provider_id IS NULL
                     AND details_kek_id IS NULL
                     AND details_kek_version IS NULL
                     AND details_wrapped_key IS NULL
                     AND details_payload IS NULL)
                    OR
                    -- Every column is named with IS NOT NULL: without it a NULL
                    -- makes this branch NULL, and a CHECK accepts NULL.
                    (details_aad_version IS NOT NULL
                     AND details_dek_id IS NOT NULL
                     AND details_provider_id IS NOT NULL
                     AND details_kek_id IS NOT NULL
                     AND details_kek_version IS NOT NULL
                     AND details_wrapped_key IS NOT NULL
                     AND details_payload IS NOT NULL
                     AND details_aad_version = 2
                     AND octet_length(details_dek_id) = 16
                     AND char_length(details_provider_id) > 0
                     AND char_length(details_kek_id) > 0
                     AND details_kek_version >= 1
                     AND octet_length(details_wrapped_key) >= 1
                     AND octet_length(details_wrapped_key) <= 4096
                     AND octet_length(details_payload) >= 1)
                )
    """)

    # Target of the attachment's composite foreign key, and the
    # organization filter of every receipt query.
    cursor.execute("""
        ALTER TABLE expenses
            ADD CONSTRAINT uq_expenses_organization_id UNIQUE (organization_id, id)
    """)

    # NULL keys (expenses saved without a key) never collide.
    cursor.execute("""
        ALTER TABLE expenses
            ADD CONSTRAINT uq_expenses_idempotency
                UNIQUE (organization_id, created_by_user_id, idempotency_key)
    """)

    cursor.execute("""
        ALTER TABLE expenses
            ADD CONSTRAINT fk_expenses_organization_client
                FOREIGN KEY (organization_id, client_id)
                REFERENCES clients (organization_id, id)
                ON UPDATE RESTRICT ON DELETE RESTRICT
    """)

    cursor.execute("""
        CREATE INDEX idx_expenses_organization_client
        ON expenses (organization_id, client_id)
    """)

    # Keyset paging of the receipt list: (expense_date, id) of one owner.
    cursor.execute("""
        CREATE INDEX idx_expenses_organization_user_date
        ON expenses (organization_id, user_id, expense_date, id)
    """)

    cursor.execute("""
        CREATE TABLE expense_attachments (
            id INT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            organization_id INT NOT NULL,
            expense_id INT NOT NULL,
            created_by_user_id INT NOT NULL,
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

            CONSTRAINT uq_expense_attachments_storage_key UNIQUE (storage_key),
            CONSTRAINT uq_expense_attachments_organization_expense_id
                UNIQUE (organization_id, expense_id, id),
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
                CHECK (state <> 'stored' OR stored_at IS NOT NULL),

            CONSTRAINT fk_expense_attachments_organization
                FOREIGN KEY (organization_id)
                REFERENCES organizations (id)
                ON UPDATE RESTRICT ON DELETE RESTRICT,
            CONSTRAINT fk_expense_attachments_organization_expense
                FOREIGN KEY (organization_id, expense_id)
                REFERENCES expenses (organization_id, id)
                ON UPDATE RESTRICT ON DELETE RESTRICT,
            CONSTRAINT fk_expense_attachments_organization_member
                FOREIGN KEY (organization_id, created_by_user_id)
                REFERENCES organization_memberships (organization_id, user_id)
                ON UPDATE RESTRICT ON DELETE RESTRICT
        )
    """)

    # The sweeper reads pending and deleting rows in bounded batches.
    cursor.execute("""
        CREATE INDEX idx_expense_attachments_state_created
        ON expense_attachments (state, created_at)
    """)

    # The current version must be an attachment of the same receipt. A
    # current attachment row cannot be deleted.
    cursor.execute("""
        ALTER TABLE expenses
            ADD CONSTRAINT fk_expenses_current_attachment
                FOREIGN KEY (organization_id, id, current_attachment_id)
                REFERENCES expense_attachments (organization_id, expense_id, id)
                ON UPDATE RESTRICT ON DELETE RESTRICT
    """)
    cursor.execute("""
        CREATE INDEX idx_expenses_current_attachment
        ON expenses (organization_id, id, current_attachment_id)
    """)


def validate(cursor):
    # Raises RuntimeError unless the columns, constraints, indexes and
    # foreign keys are exactly the ones that upgrade() creates.
    _validate_columns(cursor, "expenses", EXPENSE_COLUMNS, True)
    _validate_columns(cursor, "expense_attachments", ATTACHMENT_COLUMNS, False)
    _validate_checks(cursor)
    _validate_indexes(cursor)
    _validate_foreign_keys(cursor)


def _validate_columns(cursor, table, expected, at_end):
    # The expected columns must be the last columns of an existing table
    # (at_end) or all of its columns, in this order.
    cursor.execute(
        """
        SELECT a.attname::text,
               format_type(a.atttypid, a.atttypmod),
               CASE WHEN a.attnotnull THEN 'NO' ELSE 'YES' END,
               pg_get_expr(d.adbin, d.adrelid)
        FROM pg_attribute AS a
        JOIN pg_class AS t ON t.oid = a.attrelid
        JOIN pg_namespace AS n ON n.oid = t.relnamespace
        LEFT JOIN pg_attrdef AS d
          ON d.adrelid = a.attrelid AND d.adnum = a.attnum
        WHERE n.nspname = current_schema()
          AND t.relname = %s
          AND t.relkind = 'r'
          AND a.attnum > 0
          AND NOT a.attisdropped
        ORDER BY a.attnum
        """,
        (table,),
    )
    found = []
    for row in cursor.fetchall():
        found.append((row[0], row[1], row[2], row[3]))

    if at_end:
        start = len(found) - len(expected)
        if start < 0:
            raise RuntimeError(COLUMN_ERROR + table)
        found = found[start:]

    if found != expected:
        raise RuntimeError(COLUMN_ERROR + table)


def printed_check_condition(definition):
    """Return a CHECK as pg_get_constraintdef prints it, on one line.

    pg_get_constraintdef indents some expressions (a CASE is printed over
    several lines). Line breaks and tabs are white space like the spaces that
    normalize_check_condition removes; no condition of this migration has one
    inside a string literal.
    """
    return definition.replace("\r", " ").replace("\n", " ").replace("\t", " ")


def _validate_checks(cursor):
    # Every expected CHECK exists and is validated. The attachment table
    # has no other CHECK; on expenses the older ones are checked by
    # postgres_migrate.
    cursor.execute("""
        SELECT t.relname::text, c.conname::text, pg_get_constraintdef(c.oid), c.convalidated
        FROM pg_constraint AS c
        JOIN pg_class AS t ON t.oid = c.conrelid
        JOIN pg_namespace AS n ON n.oid = t.relnamespace
        WHERE n.nspname = current_schema()
          AND t.relname IN ('expenses', 'expense_attachments')
          AND c.contype = 'c'
    """)
    found = {}
    for table, name, definition, validated in cursor.fetchall():
        key = (table, name)
        if key not in CHECK_CONSTRAINTS:
            if table == "expense_attachments":
                raise RuntimeError(CONSTRAINT_ERROR + name)
            continue
        if validated is not True:
            raise RuntimeError(CONSTRAINT_ERROR + name)
        found[key] = normalize_check_condition(printed_check_condition(definition))

    for key in CHECK_CONSTRAINTS:
        if key not in found:
            raise RuntimeError(CONSTRAINT_ERROR + key[1])
        if found[key] != normalize_check_condition(CHECK_CONSTRAINTS[key]):
            raise RuntimeError(CONSTRAINT_ERROR + key[1])


def _validate_indexes(cursor):
    for table, name, unique, columns in INDEXES:
        cursor.execute(
            """
            SELECT i.indisunique, i.indisvalid,
                   ARRAY(
                       SELECT a.attname::text
                       FROM unnest(i.indkey) WITH ORDINALITY AS k(attnum, position)
                       JOIN pg_attribute AS a
                         ON a.attrelid = i.indrelid AND a.attnum = k.attnum
                       ORDER BY k.position
                   )
            FROM pg_index AS i
            JOIN pg_class AS c ON c.oid = i.indexrelid
            JOIN pg_class AS t ON t.oid = i.indrelid
            JOIN pg_namespace AS n ON n.oid = c.relnamespace
            WHERE n.nspname = current_schema()
              AND c.relname = %s
              AND t.relname = %s
              AND i.indpred IS NULL
              AND i.indexprs IS NULL
            """,
            (name, table),
        )
        if cursor.fetchall() != [(unique, True, columns)]:
            raise RuntimeError(INDEX_ERROR + name)


def _validate_foreign_keys(cursor):
    for table, name, columns, target, target_columns in FOREIGN_KEYS:
        cursor.execute(
            """
            SELECT
                ARRAY(
                    SELECT a.attname::text
                    FROM unnest(c.conkey) WITH ORDINALITY AS k(attnum, position)
                    JOIN pg_attribute AS a
                      ON a.attrelid = c.conrelid AND a.attnum = k.attnum
                    ORDER BY k.position
                ),
                r.relname::text,
                ARRAY(
                    SELECT a.attname::text
                    FROM unnest(c.confkey) WITH ORDINALITY AS k(attnum, position)
                    JOIN pg_attribute AS a
                      ON a.attrelid = c.confrelid AND a.attnum = k.attnum
                    ORDER BY k.position
                ),
                c.confdeltype::text, c.confupdtype::text, c.convalidated
            FROM pg_constraint AS c
            JOIN pg_class AS t ON t.oid = c.conrelid
            JOIN pg_class AS r ON r.oid = c.confrelid
            JOIN pg_namespace AS n ON n.oid = t.relnamespace
            WHERE n.nspname = current_schema()
              AND t.relname = %s
              AND c.conname = %s
              AND c.contype = 'f'
            """,
            (table, name),
        )
        # 'r' is RESTRICT in confdeltype and confupdtype
        expected = [(columns, target, target_columns, "r", "r", True)]
        if cursor.fetchall() != expected:
            raise RuntimeError(FOREIGN_KEY_ERROR + name)
