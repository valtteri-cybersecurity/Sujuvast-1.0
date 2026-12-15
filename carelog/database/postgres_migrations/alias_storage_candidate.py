# PROFILE-ALIAS-02: the storage of the alias clients (Kutsumanimi).
#
# NOT REGISTERED AND WITHOUT A NUMBER. Branches disagree on v025/v026, so
# postgres_migrate.py never runs this file. Apply it only in a disposable
# database with profile_grants_candidate and the candidate permission matrix.
#
# Order: after the profile migration (v026, clients.profile_type, today the
# file v026_customer_profile_type.py), which it changes.
#
# What it adds to clients, in the columns of the existing envelope (the same
# shape as mfa_authenticators of v020):
#     nickname_revision      the revision that the AAD binds; +1 per change
#     nickname_aad_version   >= 2: a nickname is never sealed under AAD v1,
#                            which does not bind the organization
#     nickname_dek_id, nickname_provider_id, nickname_kek_id,
#     nickname_kek_version, nickname_wrapped_key, nickname_payload
#     alias_lookup_digest    32 bytes, HMAC-SHA-256 under the lookup key of
#                            the organization (alias_nickname_protection.py)
#
# One row CHECK ties every column to the profile:
#     person  names set, no alias column
#     alias   no person column, every alias column set and well formed
# Every alias column has its own IS NOT NULL: a comparison with NULL is NULL,
# and a CHECK that is NULL passes.
#
# Uniqueness: UNIQUE (organization_id, alias_lookup_digest_hex), where the hex
# column is generated from the digest. It is the indexable digest pattern that
# DSQL-ARCH-02 section 6.4 chose for every digest (bytea is not indexable on
# Aurora DSQL): encode(..., 'hex') is injective, so uniqueness is the same as
# on the bytes, and the same schema serves both engines. Person rows have NULL
# there, and NULLs never collide, so no partial index is needed. Alias rows
# cannot have NULL (the CHECK). An archived row keeps its digest, so its
# nickname stays reserved. The constraint decides also for concurrent writers.
#
# The lookup key of every organization: table alias_lookup_keys, one row per
# organization, the wrapped key only (written by the organization key hook).
#
# The default 'person' of profile_type stays, so the business inserts keep
# working; the alias store always writes 'alias'. Whether the default is
# dropped is the decision of the final migration (agent A).
#
# Aurora DSQL (AWS documentation read 2026-12-13; nothing run on DSQL):
#     - documented: bytea is not indexable, so the unique index is on the
#       generated hex column; generated STORED columns, CHECK and UNIQUE in
#       CREATE TABLE, foreign keys and SELECT ... FOR UPDATE are supported;
#       sequences are BIGINT and nextval() needs USAGE or UPDATE on them
#     - on DSQL the columns and the CHECK go into CREATE TABLE of the baseline
#       and the unique index is CREATE UNIQUE INDEX ASYNC (agent A, B, D)
#     - not stated by the documentation, so P1 probes: the multi-column row
#       CHECK, a generated column in a unique index, pg_get_serial_sequence
#     - reserving a client id before encryption needs a limited USAGE grant on
#       clients_id_seq (profile_alias_permissions_candidate, PostgreSQL only)

PERSON_COLUMNS = (
    "first_name",
    "last_name",
    "phone",
    "email",
    "street_address",
    "postal_code",
    "city",
    "distance_from_home_km",
)
ALIAS_COLUMNS = (
    "nickname_revision",
    "nickname_aad_version",
    "nickname_dek_id",
    "nickname_provider_id",
    "nickname_kek_id",
    "nickname_kek_version",
    "nickname_wrapped_key",
    "nickname_payload",
    "alias_lookup_digest",
)

UNIQUE_INDEX = "uq_clients_alias_lookup"
FIELDS_CHECK = "chk_clients_profile_fields"
TYPE_CHECK = "chk_clients_profile_type"

INDEX_ERROR = "Invalid index: uq_clients_alias_lookup"
CHECK_ERROR = "Invalid constraint: chk_clients_profile_fields"
KEY_TABLE_ERROR = "Invalid table: alias_lookup_keys"
HEX_COLUMN_ERROR = "Invalid column: clients.alias_lookup_digest_hex"

# The generation expression of the hex column as PostgreSQL prints it
# (pg_get_expr). It is compared exactly: a longer expression that only
# contains it, for example one that appends the revision, would give every
# revision its own value and defeat the uniqueness.
HEX_COLUMN_EXPRESSION = "encode(alias_lookup_digest, 'hex'::text)"


def _all_null(columns):
    parts = []
    for column in columns:
        parts.append(column + " IS NULL")
    return " AND ".join(parts)


def _all_set(columns):
    parts = []
    for column in columns:
        parts.append(column + " IS NOT NULL")
    return " AND ".join(parts)


def fields_check_sql():
    # Built from the fixed column names above, never from input.
    person = (
        "profile_type = 'person'"
        " AND first_name IS NOT NULL AND last_name IS NOT NULL"
        " AND " + _all_null(ALIAS_COLUMNS)
    )
    alias = (
        "profile_type = 'alias'"
        " AND " + _all_null(PERSON_COLUMNS)
        + " AND " + _all_set(ALIAS_COLUMNS)
        + " AND nickname_revision >= 1"
        " AND nickname_aad_version >= 2"
        " AND octet_length(nickname_dek_id) = 16"
        " AND char_length(nickname_provider_id) > 0"
        " AND char_length(nickname_kek_id) > 0"
        " AND nickname_kek_version >= 1"
        " AND octet_length(nickname_wrapped_key) BETWEEN 1 AND 4096"
        " AND octet_length(nickname_payload) > 34"
        " AND octet_length(alias_lookup_digest) = 32"
    )
    return "(" + person + ") OR (" + alias + ")"


def upgrade(cursor):
    cursor.execute("""
        ALTER TABLE clients
            ALTER COLUMN first_name DROP NOT NULL,
            ALTER COLUMN last_name DROP NOT NULL,
            ADD COLUMN nickname_revision BIGINT NULL,
            ADD COLUMN nickname_aad_version INT NULL,
            ADD COLUMN nickname_dek_id BYTEA NULL,
            ADD COLUMN nickname_provider_id VARCHAR(64) NULL,
            ADD COLUMN nickname_kek_id VARCHAR(64) NULL,
            ADD COLUMN nickname_kek_version INT NULL,
            ADD COLUMN nickname_wrapped_key BYTEA NULL,
            ADD COLUMN nickname_payload BYTEA NULL,
            ADD COLUMN alias_lookup_digest BYTEA NULL,
            ADD COLUMN alias_lookup_digest_hex TEXT
                GENERATED ALWAYS AS (encode(alias_lookup_digest, 'hex')) STORED
    """)

    cursor.execute("ALTER TABLE clients DROP CONSTRAINT " + TYPE_CHECK)
    cursor.execute(
        "ALTER TABLE clients ADD CONSTRAINT " + TYPE_CHECK
        + " CHECK (profile_type IN ('person', 'alias'))"
    )
    cursor.execute(
        "ALTER TABLE clients ADD CONSTRAINT " + FIELDS_CHECK
        + " CHECK (" + fields_check_sql() + ")"
    )
    cursor.execute(
        "CREATE UNIQUE INDEX " + UNIQUE_INDEX
        + " ON clients (organization_id, alias_lookup_digest_hex)"
    )

    cursor.execute("""
        CREATE TABLE alias_lookup_keys (
            organization_id INT PRIMARY KEY
                REFERENCES organizations (id),
            provider_id VARCHAR(64) NOT NULL,
            kek_id VARCHAR(64) NOT NULL,
            kek_version INT NOT NULL,
            wrapped_key BYTEA NOT NULL,
            operator_reference VARCHAR(64) NOT NULL,
            created_at TIMESTAMP NOT NULL
                DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
            CONSTRAINT chk_alias_lookup_keys_provider_id
                CHECK (char_length(provider_id) > 0),
            CONSTRAINT chk_alias_lookup_keys_kek_id
                CHECK (char_length(kek_id) > 0),
            CONSTRAINT chk_alias_lookup_keys_kek_version
                CHECK (kek_version >= 1),
            CONSTRAINT chk_alias_lookup_keys_wrapped_key
                CHECK (
                    octet_length(wrapped_key) >= 1
                    AND octet_length(wrapped_key) <= 4096
                ),
            CONSTRAINT chk_alias_lookup_keys_operator_reference
                CHECK (char_length(operator_reference) > 0)
        )
    """)


def required_check_parts():
    # Parts that the row check must contain, as pg_get_constraintdef prints
    # them. A check without one of them could let a broken alias row in.
    parts = []
    for column in ALIAS_COLUMNS:
        parts.append(column + " IS NOT NULL")
    for column in PERSON_COLUMNS:
        parts.append(column + " IS NULL")
    parts.append("nickname_aad_version >= 2")
    parts.append("octet_length(alias_lookup_digest) = 32")
    return parts


def validate(cursor):
    # Raises RuntimeError unless the unique index, the row check and the key
    # table are exactly what upgrade() creates.
    cursor.execute(
        """
        SELECT i.indisunique, i.indisvalid, i.indpred IS NULL,
               pg_get_indexdef(i.indexrelid)
        FROM pg_index AS i
        JOIN pg_class AS c ON c.oid = i.indexrelid
        WHERE i.indrelid = 'clients'::regclass
          AND c.relname = %s
        """,
        (UNIQUE_INDEX,),
    )
    rows = cursor.fetchall()
    if len(rows) != 1:
        raise RuntimeError(INDEX_ERROR)
    unique, valid, not_partial, definition = rows[0]
    # A partial index (for example only active rows) would free the
    # nickname of an archived client; an invalid one checks nothing.
    if unique is not True or valid is not True or not_partial is not True:
        raise RuntimeError(INDEX_ERROR)
    if not definition.endswith("USING btree (organization_id, alias_lookup_digest_hex)"):
        raise RuntimeError(INDEX_ERROR)

    cursor.execute(
        """
        SELECT pg_get_constraintdef(oid), convalidated
        FROM pg_constraint
        WHERE conrelid = 'clients'::regclass
          AND conname = %s
        """,
        (FIELDS_CHECK,),
    )
    rows = cursor.fetchall()
    if len(rows) != 1 or rows[0][1] is not True:
        raise RuntimeError(CHECK_ERROR)
    for part in required_check_parts():
        if part not in rows[0][0]:
            raise RuntimeError(CHECK_ERROR)

    # The unique index must tie to the digest: the hex column is generated
    # from it and stored, never a column that a writer fills.
    cursor.execute(
        """
        SELECT a.attgenerated, pg_get_expr(d.adbin, d.adrelid)
        FROM pg_attribute AS a
        LEFT JOIN pg_attrdef AS d
          ON d.adrelid = a.attrelid AND d.adnum = a.attnum
        WHERE a.attrelid = 'clients'::regclass
          AND a.attname = 'alias_lookup_digest_hex'
          AND NOT a.attisdropped
        """
    )
    rows = cursor.fetchall()
    if len(rows) != 1 or rows[0][0] != "s" or rows[0][1] is None:
        raise RuntimeError(HEX_COLUMN_ERROR)
    if rows[0][1] != HEX_COLUMN_EXPRESSION:
        raise RuntimeError(HEX_COLUMN_ERROR)

    cursor.execute(
        """
        SELECT count(*)
        FROM pg_constraint
        WHERE conrelid = to_regclass('alias_lookup_keys')
          AND contype = 'p'
        """
    )
    if cursor.fetchone()[0] != 1:
        raise RuntimeError(KEY_TABLE_ERROR)

    cursor.execute("""
        SELECT column_name, is_nullable
        FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'alias_lookup_keys'
    """)
    columns = {}
    for name, nullable in cursor.fetchall():
        columns[name] = nullable
    for name in (
        "organization_id", "provider_id", "kek_id", "kek_version",
        "wrapped_key", "operator_reference"
    ):
        if columns.get(name) != "NO":
            raise RuntimeError(KEY_TABLE_ERROR)
