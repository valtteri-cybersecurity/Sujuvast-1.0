# The DSQL business baseline, checked against the PostgreSQL head schema.
# Both run on the disposable PostgreSQL test server; nothing runs on DSQL.

import pytest

from carelog.database import dsql_baseline
from carelog.database import dsql_business_baseline as business

COLUMNS_QUERY = """
    SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod),
           a.attnotnull, a.attidentity::text, pg_get_expr(d.adbin, d.adrelid)
    FROM pg_class AS c
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    JOIN pg_attribute AS a ON a.attrelid = c.oid
    LEFT JOIN pg_attrdef AS d ON d.adrelid = c.oid AND d.adnum = a.attnum
    WHERE n.nspname = 'public' AND c.relname = ANY(%s)
      AND a.attnum > 0 AND NOT a.attisdropped
    ORDER BY c.relname, a.attnum
"""
CONSTRAINTS_QUERY = """
    SELECT c.relname, k.conname, pg_get_constraintdef(k.oid)
    FROM pg_constraint AS k
    JOIN pg_class AS c ON c.oid = k.conrelid
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relname = ANY(%s) AND k.contype <> 'n'
    ORDER BY c.relname, k.conname
"""
INDEXES_QUERY = """
    SELECT t.relname, pg_get_indexdef(i.indexrelid)
    FROM pg_index AS i
    JOIN pg_class AS t ON t.oid = i.indrelid
    JOIN pg_namespace AS n ON n.oid = t.relnamespace
    WHERE n.nspname = 'public' AND t.relname = ANY(%s)
    ORDER BY 1, 2
"""
# The one PostgreSQL index that is knowingly missing from the baseline.
BLOCKED_INDEX = "uq_users_email"

# Profile support is not registered in the DSQL business baseline.
# These exact PostgreSQL-only objects remain pending DSQL integration.
POSTGRES_ONLY_PROFILE_COLUMN = (
    "clients", "profile_type", "text", True, "", "'person'::text",
)
POSTGRES_ONLY_PROFILE_CHECK = (
    "clients", "chk_clients_profile_type",
    "CHECK ((profile_type = 'person'::text))",
)


def table_names():
    names = []
    for table in business.TABLES:
        names.append(table[0])
    return names


def read_schema(cursor, query):
    cursor.execute(query, (table_names(),))
    rows = []
    for row in cursor.fetchall():
        rows.append(tuple(row))
    return rows


def apply_on_postgresql(cursor, steps):
    # PostgreSQL has no ASYNC index; everything else runs as written
    for step in steps:
        cursor.execute(step.statement.replace(" INDEX ASYNC ", " INDEX "))
    cursor.connection.commit()


def owner_of(cursor):
    cursor.execute("SELECT current_user")
    return cursor.fetchone()[0]


@pytest.fixture
def both_schemas(migrated_cursor, postgres_cursor):
    steps = business.build_business_baseline_steps(owner_of(postgres_cursor))
    apply_on_postgresql(postgres_cursor, steps)
    return migrated_cursor, postgres_cursor, steps


def test_columns_equal_postgresql_except_identity_width_and_pending_profile(both_schemas):
    head, baseline, _ = both_schemas
    expected = []
    for row in read_schema(head, COLUMNS_QUERY):
        row = list(row)
        if row[2] == "integer":
            row[2] = "bigint"
        expected.append(tuple(row))

    assert expected.count(POSTGRES_ONLY_PROFILE_COLUMN) == 1
    expected.remove(POSTGRES_ONLY_PROFILE_COLUMN)
    assert read_schema(baseline, COLUMNS_QUERY) == expected


def test_no_unexpected_constraint_is_missing_added_or_weakened(both_schemas):
    head, baseline, _ = both_schemas

    expected = read_schema(head, CONSTRAINTS_QUERY)
    assert expected.count(POSTGRES_ONLY_PROFILE_CHECK) == 1
    expected.remove(POSTGRES_ONLY_PROFILE_CHECK)
    assert read_schema(baseline, CONSTRAINTS_QUERY) == expected


def test_only_the_documented_index_is_missing(both_schemas):
    head, baseline, _ = both_schemas
    expected = []
    for row in read_schema(head, INDEXES_QUERY):
        if BLOCKED_INDEX not in row[1]:
            expected.append(row)

    assert read_schema(baseline, INDEXES_QUERY) == expected
    assert business.BLOCKED_OBJECTS[0][0] == BLOCKED_INDEX


def test_every_step_is_found_present_by_its_reconcile(both_schemas):
    _, baseline, steps = both_schemas

    for step in steps:
        assert step.reconcile(baseline) == dsql_baseline.RECONCILE_PRESENT, step.name


def test_every_step_is_found_absent_before_it_runs(postgres_cursor):
    steps = business.build_business_baseline_steps(owner_of(postgres_cursor))

    for step in steps:
        assert step.reconcile(postgres_cursor) == dsql_baseline.RECONCILE_ABSENT, step.name


def test_the_runner_accepts_the_list_and_default_privileges_come_first():
    steps = business.build_business_baseline_steps("carelog_owner")

    dsql_baseline.check_steps(steps)
    assert steps[0].statement.startswith("ALTER DEFAULT PRIVILEGES REVOKE EXECUTE")


def test_no_step_grants_a_privilege_or_uses_a_refused_construct():
    steps = business.build_business_baseline_steps("carelog_owner")

    for step in steps:
        words = step.statement.upper().split()
        assert "GRANT" not in words
        assert "TRIGGER" not in words
        assert step.statement.count(";") == 0


@pytest.mark.parametrize("name", ["", "Owner", "a;b", "x" * 64, None])
def test_an_invalid_owner_role_is_refused(name):
    with pytest.raises(ValueError):
        business.build_business_baseline_steps(name)
