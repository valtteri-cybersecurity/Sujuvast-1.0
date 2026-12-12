"""The load guard: statement and connection caps of the zero-cost plan (section 17.16).

A probe that tries to run more than its caps is stopped, the bounded restore still runs and
nothing connects at all when no guard is installed.
"""

import threading

import pytest

import dsql_probe_lib as lib
import probe_plan
import suite_transport
from probe_test_fakes import FAKE_TOKEN
from probe_test_fakes import ScriptConn
from probe_test_fakes import error_item
from probe_test_fakes import make_config
from probe_test_fakes import ok_item

SMALL_CAPS = {"connect": 5, "read": 3, "write": 2, "ddl": 1, "other": 0}


def make_guard(caps=None, max_connections=4, probe_id="X-01"):
    guard = lib.LoadGuard()
    if caps is None:
        caps = SMALL_CAPS
    guard.start_probe(probe_id, caps, max_connections)
    lib.install_load_guard(guard)
    return guard


class ConnectionFactory:
    """Stands in for lib.open_connection and records what was opened."""

    def __init__(self):
        self.opened = []

    def open(self, endpoint, root_cert, user, token, autocommit=True, options=None, hostaddr=None, sslmode="verify-full"):
        conn = ScriptConn([ok_item()])
        self.opened.append(conn)
        return conn


def fake_get_token(self, db_role):
    return FAKE_TOKEN


@pytest.fixture
def real_ctx(monkeypatch):
    """A real ProbeContext whose connections are ScriptConn objects (the fixture value is (ctx, factory))."""
    factory = ConnectionFactory()
    monkeypatch.setattr(lib, "open_connection", factory.open)
    monkeypatch.setattr(lib.ProbeContext, "get_token", fake_get_token)
    ctx = lib.ProbeContext(make_config())
    return ctx, factory


# ---------------------------------------------------------------------------
# Statement classes
# ---------------------------------------------------------------------------


def test_classify_statement():
    cases = (
        ("SELECT 1", "read"),
        ("  select id from probe.t", "read"),
        ("-- a comment\nSELECT 1", "read"),
        ("BEGIN", "read"),
        ("ROLLBACK", "read"),
        ("SET LOCAL statement_timeout = 5", "read"),
        ("EXPLAIN ANALYZE SELECT 1", "read"),
        ("WITH x AS (SELECT 1) SELECT * FROM x", "read"),
        ("WITH x AS (INSERT INTO probe.t VALUES (1) RETURNING id) SELECT * FROM x", "write"),
        ("SELECT probe.redeem_invitation(%s)", "write"),
        ("SELECT probe_cal.f(%s)", "write"),
        ("INSERT INTO probe.t VALUES (1)", "write"),
        ("update probe.t set a = 1", "write"),
        ("DELETE FROM probe.t", "write"),
        ("COMMIT", "write"),
        ("CREATE TABLE probe.t (id int)", "ddl"),
        ("DROP SCHEMA IF EXISTS probe_cal CASCADE", "ddl"),
        ("GRANT SELECT ON probe.t TO probe_runtime_a", "ddl"),
        ("REVOKE ALL ON SCHEMA probe FROM probe_runtime_a", "ddl"),
        ("AWS IAM GRANT probe_runtime_a TO 'arn'", "ddl"),
        ("VACUUM", "other"),
        ("", "other"),
        ("COPY probe.t FROM STDIN", "other"),
    )
    for sql, expected in cases:
        assert lib.classify_statement(sql) == expected, sql


def test_a_table_named_like_a_probe_schema_is_not_a_function_call():
    assert lib.has_probe_function_call("SELECT a FROM probe.t WHERE id IN (1, 2)") is False
    assert lib.has_probe_function_call("SELECT probe.f(1)") is True
    assert lib.has_probe_function_call("SELECT count(*) FROM probe_rv10_p3.rows") is False


# ---------------------------------------------------------------------------
# Statement caps
# ---------------------------------------------------------------------------


def test_the_guard_stops_at_the_first_statement_over_a_cap():
    guard = make_guard()
    for index in range(3):
        guard.note("read")
    with pytest.raises(lib.LoadLimitStop) as excinfo:
        guard.note("read")
    assert "load cap reached in X-01: more than 3 statements of class read" in str(excinfo.value)
    assert guard.counts["read"] == 3
    assert guard.tripped != ""


def test_a_tripped_guard_refuses_every_later_statement_of_every_class():
    guard = make_guard()
    with pytest.raises(lib.LoadLimitStop):
        guard.note("other")
    for name in ("connect", "read", "write", "ddl", "other"):
        with pytest.raises(lib.LoadLimitStop):
            guard.note(name)
    # A new probe does not clear the stop.
    guard.start_probe("X-02", SMALL_CAPS, 4)
    with pytest.raises(lib.LoadLimitStop):
        guard.note("read")


def test_a_guard_without_caps_lets_nothing_run():
    guard = lib.LoadGuard()
    lib.install_load_guard(guard)
    with pytest.raises(lib.LoadLimitStop) as excinfo:
        lib.note_statement("SELECT 1")
    assert "no load caps are set" in str(excinfo.value)


def test_an_unknown_class_counts_as_other():
    guard = make_guard({"connect": 0, "read": 0, "write": 0, "ddl": 0, "other": 1})
    guard.note("something-new")
    with pytest.raises(lib.LoadLimitStop):
        guard.note("something-else")


def test_run_statement_counts_before_it_sends_anything():
    guard = make_guard()
    conn = ScriptConn([ok_item()])
    for index in range(3):
        assert lib.run_statement(conn, "SELECT 1").ok is True
    with pytest.raises(lib.LoadLimitStop):
        lib.run_statement(conn, "SELECT 1")
    assert len(conn.calls) == 3, "the statement over the cap must not reach the connection"
    assert guard.totals()["read"] == 3


def test_commit_helpers_and_rollbacks_are_counted():
    guard = make_guard({"connect": 0, "read": 5, "write": 1, "ddl": 0, "other": 0})
    conn = ScriptConn([ok_item()])
    lib.rollback_quietly(conn)
    assert guard.counts["read"] == 1
    lib.note_statement("COMMIT")
    with pytest.raises(lib.LoadLimitStop):
        lib.note_statement("COMMIT")


def test_totals_and_report_cover_every_probe_of_the_run():
    guard = make_guard()
    guard.note("read")
    guard.start_probe("X-02", SMALL_CAPS, 4)
    guard.note("read")
    guard.note("write")
    assert guard.totals() == {"connect": 0, "read": 2, "write": 1, "ddl": 0, "other": 0}
    report = guard.report()
    assert report["per_probe"]["X-01"]["read"] == 1
    assert report["per_probe"]["X-02"]["write"] == 1
    assert report["stopped"] == ""


# ---------------------------------------------------------------------------
# The bounded restore after a stop
# ---------------------------------------------------------------------------


def test_the_restore_reserve_is_bounded():
    guard = make_guard()
    with pytest.raises(lib.LoadLimitStop):
        guard.note("other")
    guard.enter_cleanup()
    for index in range(lib.CLEANUP_RESERVE_STATEMENTS):
        guard.note("ddl")
    with pytest.raises(lib.LoadLimitStop) as excinfo:
        guard.note("ddl")
    assert "restore reserve" in str(excinfo.value)
    assert guard.report()["restore_statements_after_stop"] == lib.CLEANUP_RESERVE_STATEMENTS
    assert probe_plan.CLEANUP_RESERVE_STATEMENTS == lib.CLEANUP_RESERVE_STATEMENTS


def test_run_probe_keeps_the_partial_result_restores_and_stops_the_run(real_ctx):
    ctx, factory = real_ctx
    make_guard()
    restored = []

    def greedy_probe(ctx_arg, result):
        result.set_invariant("a probe that runs more statements than its caps allow")
        result.step("before the stop")
        for index in range(100):
            ctx_arg.admin_run("SELECT 1")
        result.passed("must never be reached")

    def hook(ctx_arg, result):
        restored.append(ctx_arg.admin_run("GRANT USAGE ON SCHEMA probe TO probe_runtime_a").ok)

    ctx.shared["restore_hook"] = hook
    with pytest.raises(lib.LoadLimitStop):
        lib.run_probe(ctx, "X-01", greedy_probe)
    result = ctx.shared["stopped_result"]
    assert result.outcome == "ERROR"
    assert result.note.startswith("stopped by the load guard: load cap reached in X-01")
    assert result.steps[0]["name"] == "before the stop"
    assert restored == [True], "the restore hook must be able to run its statements after the stop"
    assert result.finished_at != ""
    # The statements that reached the connection: three reads, the ROLLBACK that closes a possibly
    # open transaction and the one restore statement.
    assert len(factory.opened) == 1
    assert len(factory.opened[0].calls) == 5
    assert factory.opened[0].calls[3][0] == "ROLLBACK"


def test_a_restore_that_needs_more_than_the_reserve_is_reported(real_ctx):
    ctx, factory = real_ctx
    make_guard()

    def greedy_probe(ctx_arg, result):
        result.set_invariant("a probe that runs more statements than its caps allow")
        for index in range(100):
            ctx_arg.admin_run("SELECT 1")

    def endless_hook(ctx_arg, result):
        for index in range(10000):
            ctx_arg.admin_run("GRANT USAGE ON SCHEMA probe TO probe_runtime_a")

    ctx.shared["restore_hook"] = endless_hook
    with pytest.raises(lib.LoadLimitStop):
        lib.run_probe(ctx, "X-01", greedy_probe)
    result = ctx.shared["stopped_result"]
    assert result.problems == ["the restore failed: LoadLimitStop"]
    assert len(factory.opened[0].calls) == 3 + 1 + lib.CLEANUP_RESERVE_STATEMENTS


def test_a_probe_that_swallows_the_stop_cannot_pass(real_ctx):
    ctx, factory = real_ctx
    make_guard()
    restored = []

    def swallowing_probe(ctx_arg, result):
        result.set_invariant("a probe whose worker thread hit the cap and that went on anyway")
        try:
            for index in range(100):
                ctx_arg.admin_run("SELECT 1")
        except lib.LoadLimitStop:
            pass
        result.passed("looks fine")

    def hook(ctx_arg, result):
        restored.append(1)

    ctx.shared["restore_hook"] = hook
    result = lib.run_probe(ctx, "X-01", swallowing_probe)
    assert result.outcome == "ERROR"
    assert result.note.startswith("PASS withdrawn: the load guard stopped a statement of this probe")
    assert restored == [1]


# ---------------------------------------------------------------------------
# Connections
# ---------------------------------------------------------------------------


def test_nothing_connects_without_an_installed_guard(monkeypatch):
    calls = []

    def must_not_connect(**settings):
        calls.append(settings)
        raise AssertionError("psycopg.connect was called without a load guard")

    monkeypatch.setattr(lib.psycopg, "connect", must_not_connect)
    monkeypatch.setattr(lib.ProbeContext, "get_token", fake_get_token)
    lib.install_load_guard(None)
    ctx = lib.ProbeContext(make_config())
    with pytest.raises(lib.ProbeToolError) as excinfo:
        ctx.open_admin()
    assert "no load guard is installed" in str(excinfo.value)
    with pytest.raises(lib.ProbeToolError):
        ctx.open_role("probe_runtime_a")
    with pytest.raises(lib.ProbeToolError):
        lib.open_connection("e", "/root.pem", "u", "t")
    with pytest.raises(lib.ProbeToolError):
        lib.note_connect()
    assert calls == []


def test_the_connection_cap_counts_open_connections_only(real_ctx):
    ctx, factory = real_ctx
    guard = make_guard({"connect": 50, "read": 0, "write": 0, "ddl": 0, "other": 0}, max_connections=4)
    connections = []
    for index in range(4):
        connections.append(ctx.open_admin())
    # A closed connection frees its place.
    connections[0].close()
    connections.append(ctx.open_role("probe_runtime_a"))
    with pytest.raises(lib.LoadLimitStop) as excinfo:
        ctx.open_admin()
    assert "connection cap reached in X-01: 4 connections are open and the cap is 4" in str(excinfo.value)
    assert len(factory.opened) == 5, "the connection over the cap must not be opened"
    assert guard.counts["connect"] == 5
    # The stop is sticky even after every connection is closed.
    ctx.close_all()
    with pytest.raises(lib.LoadLimitStop):
        ctx.open_admin()


def test_the_connect_count_has_its_own_cap(real_ctx):
    ctx, factory = real_ctx
    make_guard({"connect": 2, "read": 0, "write": 0, "ddl": 0, "other": 0}, max_connections=4)
    for index in range(2):
        conn = ctx.open_admin()
        conn.close()
    with pytest.raises(lib.LoadLimitStop) as excinfo:
        ctx.open_admin()
    assert "more than 2 statements of class connect" in str(excinfo.value)
    assert len(factory.opened) == 2


def test_a_refused_connection_does_not_leak_a_pending_place(monkeypatch, real_ctx):
    ctx, factory = real_ctx

    def refuse(endpoint, root_cert, user, token, autocommit=True, options=None, hostaddr=None, sslmode="verify-full"):
        raise lib.psycopg.OperationalError("connection refused")

    monkeypatch.setattr(lib, "open_connection", refuse)
    make_guard({"connect": 50, "read": 0, "write": 0, "ddl": 0, "other": 0}, max_connections=2)
    for index in range(10):
        conn, outcome = ctx.try_open_role("probe_runtime_a")
        assert conn is None
    assert ctx._pending_connects == 0


def test_the_wrong_tls_connection_of_the_transport_suite_is_counted(monkeypatch, real_ctx):
    ctx, factory = real_ctx
    guard = make_guard({"connect": 1, "read": 5, "write": 0, "ddl": 0, "other": 0})
    outcome = suite_transport.try_connect(ctx, None, "/other.pem", "host", None)
    assert outcome.ok is True
    assert guard.counts["connect"] == 1
    with pytest.raises(lib.LoadLimitStop):
        suite_transport.try_connect(ctx, None, "/other.pem", "host", None)
    assert len(factory.opened) == 1


# ---------------------------------------------------------------------------
# The caps of the plan
# ---------------------------------------------------------------------------


def test_every_planned_probe_has_caps_for_every_class_and_a_connection_cap():
    for row in probe_plan.PLAN_ROWS:
        probe_id = row[0]
        caps = probe_plan.probe_caps(probe_id)
        assert sorted(caps.keys()) == sorted(lib.STATEMENT_CLASSES)
        for name in caps:
            assert caps[name] >= 0
        if probe_id == "RV-02":
            assert probe_plan.max_connections(probe_id) == 10
        elif probe_id == "CAL-01":
            assert probe_plan.max_connections(probe_id) == 1
        else:
            assert probe_plan.max_connections(probe_id) == 4


# ---------------------------------------------------------------------------
# Stops inside transactions, worker threads and interrupts
# ---------------------------------------------------------------------------


def test_a_stop_inside_a_transaction_rolls_it_back():
    make_guard({"connect": 0, "read": 2, "write": 1, "ddl": 0, "other": 0})
    conn = ScriptConn([ok_item()])
    statements = [("INSERT INTO probe.t VALUES (1)", None), ("INSERT INTO probe.t VALUES (2)", None)]
    with pytest.raises(lib.LoadLimitStop):
        lib.run_transaction(conn, statements)
    assert conn.calls[0][0] == "BEGIN"
    assert conn.calls[len(conn.calls) - 1][0] == "ROLLBACK"


def test_a_ctrl_c_inside_a_transaction_rolls_it_back():
    class InterruptingConn(ScriptConn):
        def execute(self, sql, params=None):
            if sql.startswith("INSERT"):
                self.calls.append((sql, params))
                raise KeyboardInterrupt()
            return super().execute(sql, params)

    conn = InterruptingConn([ok_item()])
    with pytest.raises(KeyboardInterrupt):
        lib.run_transaction(conn, [("INSERT INTO probe.t VALUES (1)", None)])
    assert conn.calls[len(conn.calls) - 1][0] == "ROLLBACK"


def test_only_the_cleaning_thread_may_use_the_restore_reserve():
    guard = make_guard()
    with pytest.raises(lib.LoadLimitStop):
        guard.note("other")
    guard.enter_cleanup()
    refused = []

    def worker():
        for index in range(200):
            try:
                guard.note("write")
            except lib.LoadLimitStop:
                refused.append(index)

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join(10)
    assert len(refused) == 200
    assert guard.report()["restore_statements_after_stop"] == 0
    guard.note("ddl")


def test_an_interrupted_probe_restores_with_the_reserve_not_with_its_own_caps(real_ctx):
    ctx, factory = real_ctx
    make_guard({"connect": 5, "read": 1, "write": 0, "ddl": 0, "other": 0})
    restored = []

    def interrupted(ctx_arg, result):
        ctx_arg.admin_run("SELECT 1")
        raise KeyboardInterrupt()

    def hook(ctx_arg, result):
        restored.append(ctx_arg.admin_run("GRANT USAGE ON SCHEMA probe TO probe_runtime_a").ok)

    ctx.shared["restore_hook"] = hook
    with pytest.raises(KeyboardInterrupt):
        lib.run_probe(ctx, "X-01", interrupted)
    assert restored == [True]


def test_a_tool_error_after_a_worker_trip_still_restores(real_ctx):
    ctx, factory = real_ctx
    make_guard()
    restored = []

    def failing(ctx_arg, result):
        try:
            for index in range(100):
                ctx_arg.admin_run("SELECT 1")
        except lib.LoadLimitStop:
            pass
        raise lib.ProbeToolError("the worker did not finish")

    def hook(ctx_arg, result):
        restored.append(1)

    ctx.shared["restore_hook"] = hook
    result = lib.run_probe(ctx, "X-01", failing)
    assert result.outcome == "ERROR"
    assert restored == [1]


def test_the_audit_admin_membership_verdicts():
    cases = (
        (ok_item([]), "pass"),
        (ok_item([(False,)]), "pass"),
        (ok_item([(True,)]), "fail"),
        (ok_item([(None,)]), "fail"),
        (error_item("42501", "permission denied"), "recorded"),
    )
    for item, expected in cases:
        verdict, detail = suite_transport.check_audit_admin_membership(ScriptConn([item]))
        assert verdict == expected, detail
