"""Setup and teardown logic against a fake admin connection, and the DDL scope guard."""

import pytest

import dsql_probe_lib as lib
import probe_fixtures as fx
import suite_setup as setup
from probe_test_fakes import ACCOUNT
from probe_test_fakes import ARN_A
from probe_test_fakes import FakeCursor
from probe_test_fakes import ScriptConn
from probe_test_fakes import make_config
from probe_test_fakes import make_db_error
from probe_test_fakes import ok_item


# ---------------------------------------------------------------------------
# A fake admin connection that remembers every statement and models a tiny catalog
# ---------------------------------------------------------------------------


def code_words(sql):
    """The words of a statement without its comment lines."""
    lines = []
    for line in sql.splitlines():
        if not line.strip().startswith("--"):
            lines.append(line)
    return " ".join(lines).split()


class FakeAdminConn:
    def __init__(self, schema_exists=True, marker_exists=True, extra_schemas=None, roles=5, mappings=2):
        self.schema_exists = schema_exists
        self.marker_exists = marker_exists
        self.extra_schemas = set()
        if extra_schemas is not None:
            for name in extra_schemas:
                self.extra_schemas.add(name)
        self.roles = roles
        self.mappings = mappings
        self.statements = []
        self.closed = False
        self.broken = False
        self.fail_everything = False

    def schema_count(self):
        count = len(self.extra_schemas)
        if self.schema_exists:
            count = count + 1
        return count

    def execute(self, sql, params=None):
        self.statements.append(sql)
        if self.fail_everything:
            raise make_db_error("catalog is down", "XX000")
        text = sql.strip()
        if text == "SELECT count(*) FROM pg_catalog.pg_namespace WHERE nspname = 'probe'":
            if self.schema_exists:
                return FakeCursor([(1,)])
            return FakeCursor([(0,)])
        if "to_regclass('probe.phase0_marker')" in text:
            return FakeCursor([(self.schema_exists and self.marker_exists,)])
        if "nspname LIKE 'probe%'" in text:
            return FakeCursor([(self.schema_count(),)])
        if "pg_catalog.pg_roles" in text:
            return FakeCursor([(self.roles,)])
        if "sys.iam_pg_role_mappings" in text:
            return FakeCursor([(self.mappings,)])
        words = code_words(text)
        if len(words) >= 5 and words[0] == "DROP" and words[1] == "SCHEMA" and words[2] == "IF":
            name = words[4]
            if name == "probe":
                self.schema_exists = False
                self.marker_exists = False
            else:
                self.extra_schemas.discard(name)
        if len(words) >= 5 and words[0] == "DROP" and words[1] == "ROLE":
            if self.roles > 0:
                self.roles = self.roles - 1
        if len(words) >= 5 and words[:3] == ["AWS", "IAM", "REVOKE"]:
            if words[3] in ("probe_runtime_a", "probe_runtime_b"):
                if self.mappings > 0:
                    self.mappings = self.mappings - 1
        return FakeCursor(None)

    def close(self):
        self.closed = True


def make_real_ctx(conn, allow_wide=False):
    """A real ProbeContext whose admin connection is the fake one (the scope guard is real)."""
    config = make_config()
    config.allow_cluster_wide_ddl = allow_wide
    ctx = lib.ProbeContext(config)

    def admin_conn():
        return conn

    ctx.admin_conn = admin_conn
    return ctx


def run_teardown(ctx):
    return lib.run_probe(ctx, "TEARDOWN", setup.probe_teardown)


def is_mutating(sql):
    words = code_words(sql)
    if len(words) == 0:
        return False
    return words[0].upper() in ("DROP", "CREATE", "ALTER", "GRANT", "REVOKE", "AWS", "INSERT", "UPDATE", "DELETE")


def index_of(statements, needle):
    position = 0
    for sql in statements:
        if needle in sql:
            return position
        position = position + 1
    return -1


# ---------------------------------------------------------------------------
# Teardown
# ---------------------------------------------------------------------------


def test_teardown_removes_everything_and_ends_with_pass():
    conn = FakeAdminConn(extra_schemas=["probe_rv10_p3", "probe_attack"])
    ctx = make_real_ctx(conn)
    result = run_teardown(ctx)
    assert result.outcome == "PASS", result.note
    assert result.facts["schema_state_before_teardown"] == "marked"
    assert result.facts["schemas_remaining"] == 0
    assert result.facts["probe_roles_remaining"] == 0
    assert result.facts["probe_iam_mappings_remaining"] == 0
    assert result.facts["failed_optional_steps"] == 0
    assert conn.schema_exists is False


def test_teardown_order_mappings_first_schema_before_roles():
    conn = FakeAdminConn()
    ctx = make_real_ctx(conn)
    run_teardown(ctx)
    revoke_a = index_of(conn.statements, "AWS IAM REVOKE probe_runtime_a FROM")
    schema_drop = index_of(conn.statements, "DROP SCHEMA IF EXISTS probe CASCADE")
    first_role_drop = index_of(conn.statements, "DROP ROLE IF EXISTS")
    assert revoke_a >= 0
    assert revoke_a < schema_drop
    assert schema_drop < first_role_drop
    drops = 0
    for sql in conn.statements:
        if "DROP SCHEMA IF EXISTS probe CASCADE" in sql:
            drops = drops + 1
    assert drops == 1


def test_teardown_is_idempotent_and_the_second_run_on_an_absent_schema_is_allowed():
    conn = FakeAdminConn(extra_schemas=["probe_rv10_p1"])
    ctx = make_real_ctx(conn)
    first = run_teardown(ctx)
    assert first.outcome == "PASS", first.note
    first_count = len(conn.statements)
    second = run_teardown(ctx)
    assert second.outcome == "PASS", second.note
    assert second.facts["schema_state_before_teardown"] == "empty"
    assert second.facts["failed_optional_steps"] == 0
    second_statements = conn.statements[first_count:]
    assert len(second_statements) > 50
    for sql in second_statements:
        if is_mutating(sql):
            assert "IF EXISTS" in sql or "AWS IAM REVOKE" in sql, sql
    # The same cleanup statements run again (nothing depends on the first run).
    first_mutating = []
    for sql in conn.statements[:first_count]:
        if is_mutating(sql):
            first_mutating.append(sql)
    second_mutating = []
    for sql in second_statements:
        if is_mutating(sql):
            second_mutating.append(sql)
    assert first_mutating == second_mutating


def test_every_teardown_statement_is_inside_the_scope_guard():
    conn = FakeAdminConn()
    ctx = make_real_ctx(conn)
    result = run_teardown(ctx)
    for step in result.steps:
        assert step.get("sqlstate") != "SCOPE", step["name"]
    assert ctx.shared.get("cluster_wide_ddl_log") is None


def test_teardown_refuses_when_the_marker_is_missing_but_the_schema_exists():
    conn = FakeAdminConn(schema_exists=True, marker_exists=False)
    ctx = make_real_ctx(conn)
    result = run_teardown(ctx)
    assert result.outcome == "ERROR"
    assert "refused" in result.note
    assert result.facts["schema_state_before_teardown"] == "foreign"
    for sql in conn.statements:
        assert not is_mutating(sql), sql
    assert conn.schema_exists is True


def test_teardown_refuses_when_the_catalog_cannot_be_read():
    conn = FakeAdminConn()
    conn.fail_everything = True
    ctx = make_real_ctx(conn)
    result = run_teardown(ctx)
    assert result.outcome == "ERROR"
    assert result.facts["schema_state_before_teardown"] == "unknown"
    assert len(conn.statements) >= 1
    assert conn.schema_exists is True


def test_teardown_leftovers_make_it_fail_not_pass():
    conn = FakeAdminConn(roles=5)
    original_execute = conn.execute

    def stubborn_execute(sql, params=None):
        words = code_words(sql)
        if len(words) >= 2 and words[0] == "DROP" and words[1] == "ROLE":
            conn.statements.append(sql)
            return FakeCursor(None)
        return original_execute(sql, params)

    conn.execute = stubborn_execute
    ctx = make_real_ctx(conn)
    result = run_teardown(ctx)
    assert result.outcome == "FAIL"
    assert "roles=5" in result.note


def test_cluster_wide_default_privilege_undo_runs_only_when_it_was_allowed():
    plain = FakeAdminConn()
    run_teardown(make_real_ctx(plain, allow_wide=False))
    assert index_of(plain.statements, "ALTER DEFAULT PRIVILEGES") == -1
    wide = FakeAdminConn()
    result = run_teardown(make_real_ctx(wide, allow_wide=True))
    assert result.outcome == "PASS", result.note
    assert index_of(wide.statements, "ALTER DEFAULT PRIVILEGES GRANT EXECUTE ON FUNCTIONS TO PUBLIC") >= 0


def test_teardown_sql_file_is_all_optional_and_inside_the_guard():
    steps = lib.parse_sql_steps(lib.read_text_file(setup.TEARDOWN_FILE))
    assert len(steps) > 50
    replacements = {"__RUNTIME_A_ARN__": ARN_A, "__RUNTIME_B_ARN__": ARN_A}
    for step in steps:
        assert step[1] is True, step[0]
        sql = lib.apply_replacements(step[0], replacements)
        assert "__" not in sql
        assert lib.ddl_scope_reason(sql) == "", sql
    first_words = code_words(steps[0][0])
    assert first_words[:3] == ["AWS", "IAM", "REVOKE"]


def test_setup_sql_file_is_inside_the_guard_and_maps_the_iam_roles_last():
    steps = lib.parse_sql_steps(lib.read_text_file(setup.SETUP_FILE))
    assert len(steps) > 25
    replacements = {"__RUNTIME_A_ARN__": ARN_A, "__RUNTIME_B_ARN__": ARN_A}
    mapping_positions = []
    position = 0
    for step in steps:
        sql = lib.apply_replacements(step[0], replacements)
        assert "__" not in sql
        assert lib.ddl_scope_reason(sql) == "", sql
        if "AWS IAM GRANT" in sql:
            mapping_positions.append(position)
        position = position + 1
    assert mapping_positions == [len(steps) - 2, len(steps) - 1]
    marker_step = index_of_step(steps, "CREATE TABLE probe.phase0_marker")
    assert marker_step >= 0


def index_of_step(steps, needle):
    position = 0
    for step in steps:
        if needle in step[0]:
            return position
        position = position + 1
    return -1


# ---------------------------------------------------------------------------
# Setup refusal and schema state
# ---------------------------------------------------------------------------


def test_schema_state_values():
    assert setup.schema_state(make_real_ctx(FakeAdminConn(schema_exists=False))) == "empty"
    assert setup.schema_state(make_real_ctx(FakeAdminConn(schema_exists=True, marker_exists=True))) == "marked"
    assert setup.schema_state(make_real_ctx(FakeAdminConn(schema_exists=True, marker_exists=False))) == "foreign"
    broken = FakeAdminConn()
    broken.fail_everything = True
    assert setup.schema_state(make_real_ctx(broken)) == "unknown"


def test_setup_refuses_a_foreign_schema_probe_before_any_change():
    conn = FakeAdminConn(schema_exists=True, marker_exists=False)
    ctx = make_real_ctx(conn)
    result = lib.run_probe(ctx, "SETUP", setup.probe_setup)
    assert result.outcome == "ERROR"
    assert "without the phase 0 marker" in result.note
    for sql in conn.statements:
        assert not is_mutating(sql), sql


def test_build_replacements_validates_the_arns():
    ctx = make_real_ctx(FakeAdminConn())
    replacements = setup.build_replacements(ctx)
    assert replacements["__RUNTIME_A_ARN__"] == ARN_A
    ctx.config.role_arns[fx.ROLE_B] = "arn:aws:iam::" + ACCOUNT + ":role/elsewhere/runtime-b"
    with pytest.raises(lib.ProbeToolError):
        setup.build_replacements(ctx)
    ctx.config.role_arns[fx.ROLE_B] = "arn:aws:iam::210987654321:role/dsql-phase0/runtime-b"
    with pytest.raises(lib.ProbeToolError):
        setup.build_replacements(ctx)
    del ctx.config.role_arns[fx.ROLE_B]
    with pytest.raises(lib.ProbeToolError):
        setup.build_replacements(ctx)


# ---------------------------------------------------------------------------
# The scope guard
# ---------------------------------------------------------------------------

ALLOWED_STATEMENTS = (
    "SELECT 1",
    "INSERT INTO probe.t VALUES (1)",
    "CREATE TABLE probe.t (id bigint PRIMARY KEY)",
    "DROP TABLE IF EXISTS probe.t",
    "CREATE ROLE probe_alias WITH LOGIN",
    "DROP SCHEMA IF EXISTS probe_rv10_p3 CASCADE",
    "GRANT SELECT ON TABLE probe.records TO probe_runtime_a",
    "REVOKE ALL ON SCHEMA probe FROM probe_runtime_a",
    "AWS IAM GRANT probe_alias TO 'arn:aws:iam::123456789012:role/dsql-phase0/runtime-a'",
    "ALTER DEFAULT PRIVILEGES IN SCHEMA probe_rv10_p4 GRANT SELECT ON TABLES TO probe_runtime_a",
    "DROP TABLE IF EXISTS public.rt_made",
    "-- a comment about public.stuff\nCREATE TABLE probe.t2 (id bigint)",
    "drop table if exists probe.lowercase",
)

REFUSED_STATEMENTS = (
    ("CREATE TABLE public.t (id bigint)", "no probe object in the statement"),
    ("DROP SCHEMA public CASCADE", "no probe object in the statement"),
    ("CREATE SCHEMA other", "no probe object in the statement"),
    ("CREATE ROLE rogue WITH LOGIN", "no probe object in the statement"),
    ("DROP TABLE IF EXISTS public.rt_made2", "no probe object in the statement"),
    ("GRANT SELECT ON ALL TABLES IN SCHEMA public TO probe_runtime_a", "touches the public schema"),
    ("ALTER DEFAULT PRIVILEGES GRANT EXECUTE ON FUNCTIONS TO PUBLIC", "no probe object in the statement"),
    ("ALTER DEFAULT PRIVILEGES FOR ROLE probe_x GRANT SELECT ON TABLES TO probe_runtime_a", "cluster-wide default privileges"),
    ("-- probe is only a comment\nCREATE TABLE other.t (id bigint)", "no probe object in the statement"),
    ("-- probe\nDROP TABLE public.probe_t", "touches the public schema"),
    ("create extension foo", "no probe object in the statement"),
    ("AWS IAM GRANT somebody TO 'arn:aws:iam::123456789012:role/x'", "no probe object in the statement"),
)


def test_scope_guard_allows_the_probe_objects():
    for sql in ALLOWED_STATEMENTS:
        assert lib.ddl_scope_reason(sql) == "", sql


def test_scope_guard_gives_a_reason_for_everything_outside():
    for entry in REFUSED_STATEMENTS:
        assert lib.ddl_scope_reason(entry[0]) == entry[1], entry[0]


def test_scope_guard_checks_the_object_references_of_every_statement():
    for sql in ("INSERT INTO app.t VALUES (1)", "DELETE FROM app.t", "UPDATE other SET x = 1", "SELECT * FROM app.users"):
        assert lib.ddl_scope_reason(sql) != "", sql
    for sql in ("SELECT 1", "INSERT INTO probe.t VALUES (1)", "SELECT count(*) FROM pg_catalog.pg_roles"):
        assert lib.ddl_scope_reason(sql) == "", sql


def test_empty_and_comment_only_statements_are_not_ddl():
    assert lib.ddl_scope_reason("") == ""
    assert lib.ddl_scope_reason("-- only a comment") == ""


def test_admin_run_refuses_ddl_outside_the_probe_scope_without_the_flag():
    conn = FakeAdminConn()
    ctx = make_real_ctx(conn)
    outcome = ctx.admin_run("CREATE TABLE public.probe_leak (id bigint)")
    assert outcome.ok is False
    assert outcome.sqlstate == "SCOPE"
    assert outcome.message.startswith("refused by the scope guard: ")
    assert "public" in outcome.message
    assert conn.statements == []
    assert ctx.shared.get("cluster_wide_ddl_log") is None
    inside = ctx.admin_run("CREATE TABLE probe.fine (id bigint)")
    assert inside.ok is True
    assert len(conn.statements) == 1


def test_admin_run_allows_and_logs_cluster_wide_ddl_with_the_flag():
    conn = FakeAdminConn()
    ctx = make_real_ctx(conn, allow_wide=True)
    sql = "ALTER DEFAULT PRIVILEGES GRANT EXECUTE ON FUNCTIONS TO PUBLIC"
    outcome = ctx.admin_run(sql)
    assert outcome.ok is True
    assert conn.statements == [sql]
    assert ctx.shared["cluster_wide_ddl_log"] == [sql]
    long_sql = "CREATE TABLE public.x (" + ("c" * 200) + " bigint)"
    ctx.admin_run(long_sql)
    assert len(ctx.shared["cluster_wide_ddl_log"][1]) == 120


def test_run_guarded_statement_and_transaction_use_the_same_guard():
    conn = ScriptConn([ok_item(None)])
    ctx = lib.ProbeContext(make_config())
    refused = lib.run_guarded_statement(ctx, conn, "CREATE TABLE public.x (id bigint)")
    assert refused.sqlstate == "SCOPE"
    assert conn.calls == []
    committed, outcomes = lib.run_guarded_transaction(
        ctx, conn, [("INSERT INTO probe.t VALUES (1)", None), ("DROP SCHEMA public CASCADE", None)]
    )
    assert committed is False
    assert len(outcomes) == 1
    assert outcomes[0].sqlstate == "SCOPE"
    assert conn.calls == [], "not even BEGIN may run when one statement is out of scope"
    allowed, allowed_outcomes = lib.run_guarded_transaction(ctx, conn, [("INSERT INTO probe.t VALUES (1)", None)])
    assert allowed is True
    assert conn.calls[0][0] == "BEGIN"
    assert conn.calls[-1][0] == "COMMIT"
    wide = lib.ProbeContext(make_config())
    wide.config.allow_cluster_wide_ddl = True
    done = lib.run_guarded_statement(wide, ScriptConn([ok_item(None)]), "CREATE TABLE public.x (id bigint)")
    assert done.ok is True
    assert wide.shared["cluster_wide_ddl_log"] == ["CREATE TABLE public.x (id bigint)"]


@pytest.mark.parametrize(
    "sql",
    (
        "CREATE TABLE app.probe_x (id bigint)",
        "DROP SCHEMA prod_probe CASCADE",
        "DROP TABLE tenant.probe_users",
        "DROP TABLE app.users -- probe",
        "CREATE TABLE probe.t (id bigint); DROP TABLE app.users",
    ),
)
def test_scope_guard_should_refuse_statements_that_only_mention_probe_in_a_name_or_comment(sql):
    assert lib.ddl_scope_reason(sql) != ""
