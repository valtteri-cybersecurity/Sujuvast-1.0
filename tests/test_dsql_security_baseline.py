"""Offline head-schema checks. These are not DSQL execution evidence."""

import ast
from pathlib import Path

import pytest

from carelog.database import dsql_application_baseline as application
from carelog.database import dsql_security_baseline as security
from carelog.database.dsql_baseline import RECONCILE_DIFFERENT
from carelog.database.dsql_baseline import RECONCILE_ABSENT
from carelog.database.dsql_baseline import RECONCILE_PRESENT
from carelog.database.dsql_baseline import make_index_reconciler


def definitions(statement):
    """Split our static CREATE TABLE items, respecting strings/parentheses."""
    body = statement[statement.index("(") + 1:statement.rindex(")")]
    items = []
    start = 0
    depth = 0
    quoted = False
    for position, character in enumerate(body):
        if character == "'":
            quoted = not quoted
        elif not quoted:
            if character == "(":
                depth += 1
            elif character == ")":
                depth -= 1
                assert depth >= 0
            elif character == "," and depth == 0:
                items.append(body[start:position].strip())
                start = position + 1
    assert not quoted
    assert depth == 0
    items.append(body[start:].strip())
    return items


def assert_columns(statement, expected):
    found = []
    for item in definitions(statement):
        words = item.split()
        if words[0].upper() in ("CONSTRAINT", "FOREIGN", "PRIMARY", "UNIQUE", "CHECK"):
            continue
        kind = words[1].lower()
        if kind == "int":
            kind = "integer"
        elif kind == "timestamp":
            kind = "timestamp without time zone"
        elif kind.startswith("varchar("):
            kind = "character varying" + kind[len("varchar"):]
        required = "NOT NULL" in item.upper() or "PRIMARY KEY" in item.upper()
        found.append((words[0], kind, required))
    assert tuple(found) == expected


@pytest.mark.parametrize("table", tuple(security.TABLE_SQL))
def test_security_column_contract_matches_ddl(table):
    assert_columns(security.TABLE_SQL[table], security.table_columns(table))


def test_every_foreign_key_parent_precedes_its_child():
    tables = set()
    indexes_started = False
    for step in application.build_application_baseline_steps("carelog_owner"):
        words = step.statement.replace("(", " ( ").split()
        if words[:2] == ["CREATE", "TABLE"]:
            assert not indexes_started
            table = words[2]
            assert table not in tables
            tables.add(table)
            for position, word in enumerate(words):
                if word.upper() == "REFERENCES":
                    assert words[position + 1].removeprefix("public.") in tables
        if step.async_index:
            indexes_started = True
            assert words[words.index("ON") + 1] in tables
    assert len(tables) == 54


def test_head_ledger_has_no_rollbackable_flags_or_missing_generation_links():
    assert "revoked_at" not in security.TABLE_SQL["sessions"]
    assert "consumed_at" not in security.TABLE_SQL["one_time_tokens"]
    assert "NULLIF(auth_generation - 1, 0)" in security.TABLE_SQL["account_auth_state"]
    assert "previous_generation)" in security.TABLE_SQL["account_auth_state"]
    for table in ("sessions", "mfa_challenges", "account_activations", "password_resets", "step_up_proofs"):
        assert "REFERENCES account_auth_state(user_id, auth_generation)" in security.TABLE_SQL[table]
    assert "material_version INT NOT NULL," in security.TABLE_SQL["mfa_recovery_sets"]


def test_every_digest_key_is_generated_and_unique_without_binary_index():
    for table, digest in security.DIGEST_COLUMNS.items():
        statement = security.TABLE_SQL[table]
        assert "encode(" + digest + ", 'hex')" in statement
        assert "UNIQUE (" + digest + "_hex)" in statement
        assert "UNIQUE (" + digest + ")" not in statement
        assert "octet_length(" + digest + ") = 32" in statement


def test_every_identity_uses_bigint_and_explicit_cache():
    for step in application.build_application_baseline_steps("carelog_owner"):
        if not step.statement.strip().startswith("CREATE TABLE"):
            continue
        for item in definitions(step.statement):
            if "AS IDENTITY" in item:
                assert "bigint" in item.lower().split()
                assert "CACHE 1" in item


def test_user_and_invitation_email_keys_preserve_case_insensitive_identity():
    columns, statement = application.user_definition()
    assert ("email_key", "text", False) in columns
    assert "GENERATED ALWAYS AS (lower(email)) STORED" in statement
    assert "octet_length(email) = char_length(email)" in statement
    assert "octet_length(email) = char_length(email)" in security.TABLE_SQL["invitations"]


class SeedCursor:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, query):
        assert query.startswith("SELECT ")

    def fetchall(self):
        return self.rows


def test_seed_steps_resume_only_from_absent_or_exact_state():
    steps = security.build_seed_steps()
    for step in steps:
        assert step.statement.startswith("INSERT INTO ")
        assert "CREATE " not in step.statement
        assert step.reconcile(SeedCursor([])) == RECONCILE_ABSENT
        assert step.reconcile(SeedCursor([(99,)])) == RECONCILE_DIFFERENT
    assert steps[0].reconcile(SeedCursor([(1, 1)])) == RECONCILE_PRESENT
    assert steps[1].reconcile(SeedCursor([(1, 0)])) == RECONCILE_PRESENT
    slots = []
    for pool in ("argon2id_standard", "argon2id_strong"):
        for number in range(1, 33):
            slots.append((pool, number, None, None, None))
    assert steps[2].reconcile(SeedCursor(slots)) == RECONCILE_PRESENT
    slots.pop()
    assert steps[2].reconcile(SeedCursor(slots)) == RECONCILE_DIFFERENT


def test_client_sequence_has_a_pinned_name_and_reservation_fails_closed():
    from carelog.database.repositories.reserve_client_id import reserve_client_id

    class Cursor:
        def __init__(self, row):
            self.row = row

        def execute(self, query):
            assert query == "SELECT nextval('public.clients_id_seq'::regclass)"

        def fetchone(self):
            return self.row

    columns, statement = application.client_definition()
    assert "SEQUENCE NAME public.clients_id_seq" in statement
    assert reserve_client_id(Cursor((2147483647,))) == 2147483647
    for row in (None, (0,), (-1,), (2147483648,), (True,), ("1",)):
        with pytest.raises(RuntimeError, match="Invalid reserved client identity"):
            reserve_client_id(Cursor(row))


class IndexCursor:
    def __init__(self, keys):
        self.keys = keys
        self.rows = []

    def execute(self, query, parameters):
        assert parameters == ("uq_clients_alias_lookup",)
        if "unnest" in query:
            self.rows = self.keys
        else:
            self.rows = [("clients", True, True, True)]

    def fetchall(self):
        return self.rows


@pytest.mark.parametrize("keys", [
    [("organization_id", True), ("alias_lookup_digest_hex", True)],
    [("alias_lookup_digest_hex", True), ("organization_id", True)],
    [("organization_id", True), ("id", True)],
    [("organization_id", False), ("alias_lookup_digest_hex", False)],
    [(None, True), ("alias_lookup_digest_hex", True)],
    [],
])
def test_index_reconciliation_checks_keys_order_and_predicate(keys):
    expected = RECONCILE_DIFFERENT
    if keys == [("organization_id", True), ("alias_lookup_digest_hex", True)]:
        expected = RECONCILE_PRESENT
    reconcile = make_index_reconciler(
        "uq_clients_alias_lookup", "clients", True,
        columns=("organization_id", "alias_lookup_digest_hex"),
    )
    assert reconcile(IndexCursor(keys)) == expected


@pytest.mark.parametrize("module,arbiter", [
    ("insert_mfa_challenge", "challenge_digest_hex"),
    ("insert_recovery_proof", "challenge_digest_hex"),
    ("reserve_rate_limit_counter", "bucket_id_hex"),
])
@pytest.mark.parametrize("engine", ["postgres", "dsql"])
def test_conflict_arbiters_use_the_dsql_generated_digest_key(module, arbiter, engine, monkeypatch):
    import importlib
    import inspect

    from carelog.database import postgres_connection
    from carelog.database.postgres_migrations import v019_rate_limiting
    from carelog.database.postgres_migrations import v020_multi_factor_authentication

    repository = importlib.import_module("carelog.database.repositories." + module)

    def refuse_config_reload():
        pytest.fail("A repository reloaded configuration after connecting")

    class Cursor:
        query = None

        def execute(self, query, parameters):
            self.query = query

        def fetchone(self):
            return None

    monkeypatch.setattr(postgres_connection, "load_database_settings", refuse_config_reload)
    function = getattr(repository, module)
    cursor = Cursor()
    arguments = [cursor]
    for parameter in tuple(inspect.signature(function).parameters)[1:]:
        arguments.append(None)
    function(*arguments)
    table = "mfa_challenges"
    migration = v020_multi_factor_authentication
    if module == "reserve_rate_limit_counter":
        table = "rate_limit_counters"
        migration = v019_rate_limiting
    constraint = "uq_" + table + "_" + arbiter.removesuffix("_hex")
    ddl = security.TABLE_SQL[table]
    if engine == "postgres":
        arbiter = arbiter.removesuffix("_hex")
        ddl = inspect.getsource(migration.create_tables)
    assert "CONSTRAINT " + constraint + " UNIQUE (" + arbiter + ")" in " ".join(ddl.split())
    assert "ON CONFLICT ON CONSTRAINT " + constraint + " DO " in " ".join(cursor.query.split())
