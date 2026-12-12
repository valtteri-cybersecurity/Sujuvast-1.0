"""SQLSTATE classification: StatementOutcome, run_statement and the connect helpers."""

import psycopg
import pytest

import dsql_probe_lib as lib
from probe_test_fakes import FAKE_TOKEN
from probe_test_fakes import ScriptConn
from probe_test_fakes import error_item
from probe_test_fakes import failed_outcome
from probe_test_fakes import make_db_error
from probe_test_fakes import ok_item
from probe_test_fakes import ok_outcome


def run_with_error(sqlstate, message="boom", closes=False):
    conn = ScriptConn([error_item(sqlstate, message, closes)])
    return lib.run_statement(conn, "SELECT 1")


def test_privilege_denied_42501():
    outcome = run_with_error("42501", "permission denied for table records")
    assert outcome.ok is False
    assert outcome.sqlstate == "42501"
    assert outcome.is_privilege_denied() is True
    assert outcome.kind() == "privilege"
    assert outcome.connection_lost is False


def test_serialization_failure_40001_means_retry():
    outcome = run_with_error("40001", "could not serialize access")
    assert outcome.sqlstate == lib.SQLSTATE_SERIALIZATION
    assert outcome.kind() == "serialization"
    assert outcome.is_privilege_denied() is False


def test_unique_violation_23505_is_other():
    outcome = run_with_error("23505", "duplicate key value violates unique constraint")
    assert outcome.sqlstate == lib.SQLSTATE_UNIQUE
    assert outcome.kind() == "other"
    assert outcome.is_privilege_denied() is False
    assert outcome.is_authentication_denied() is False


def test_configured_limit_53400_is_other_and_not_privilege():
    outcome = run_with_error("53400", "configured limit exceeded")
    assert outcome.kind() == "other"
    assert outcome.is_privilege_denied() is False


def test_authentication_sqlstates_28xxx_are_authentication_denials():
    for state in ("28000", "28P01"):
        outcome = failed_outcome(state, "")
        assert outcome.is_authentication_denied() is True, state
        assert outcome.is_privilege_denied() is False, state


def test_loose_message_words_are_not_an_authentication_denial():
    for message in (
        "password authentication failed for user",
        "IAM role is not authorized",
        "access denied",
        "Permission denied",
        "role does not exist",
        "no IAM mapping",
        "mapping",
    ):
        outcome = failed_outcome("NONE", message)
        assert outcome.is_authentication_denied() is False, message


def test_only_class_28_or_the_calibrated_message_is_an_authentication_denial(monkeypatch):
    monkeypatch.setattr(lib, "_calibrated_denials", [])
    exact = "FATAL: access denied for the calibration token"
    assert failed_outcome("NONE", exact).is_authentication_denied() is False
    lib.register_denial_message(exact)
    assert failed_outcome("NONE", exact).is_authentication_denied() is True
    assert failed_outcome("NONE", exact + " and more").is_authentication_denied() is False
    assert failed_outcome("28000", "anything").is_authentication_denied() is True
    assert failed_outcome("28P01", "").is_authentication_denied() is True


def test_network_errors_are_not_authentication_denials():
    for message in ("connection reset by peer", "timeout expired", "Connection refused", "server closed the connection unexpectedly", ""):
        outcome = failed_outcome("NONE", message, connection_lost=True)
        assert outcome.is_authentication_denied() is False, message


def test_successful_outcome_is_never_a_denial():
    outcome = ok_outcome([(1,)])
    assert outcome.is_privilege_denied() is False
    assert outcome.is_authentication_denied() is False
    assert outcome.kind() == "ok"
    assert outcome.first_value() == 1


def test_no_sqlstate_is_a_connection_problem_not_a_privilege_denial():
    outcome = run_with_error(None, "server closed the connection unexpectedly", closes=True)
    assert outcome.sqlstate == "NONE"
    assert outcome.connection_lost is True
    assert outcome.is_privilege_denied() is False
    assert outcome.kind() == "connection"


def test_none_sqlstate_without_closed_connection_is_still_connection_kind():
    outcome = run_with_error(None, "something odd")
    assert outcome.sqlstate == "NONE"
    assert outcome.connection_lost is False
    assert outcome.kind() == "connection"
    assert outcome.is_privilege_denied() is False


def test_class_08_and_57p_states_are_connection_kind():
    for state in ("08006", "08003", "57P01", "57P03"):
        outcome = run_with_error(state, "gone")
        assert outcome.kind() == "connection", state
        assert outcome.is_privilege_denied() is False, state


def test_query_canceled_57014_is_other():
    outcome = run_with_error("57014", "canceling statement due to statement timeout")
    assert outcome.kind() == "other"


def test_privilege_error_on_a_lost_connection_is_not_a_privilege_denial():
    outcome = failed_outcome("42501", "permission denied", connection_lost=True)
    assert outcome.is_privilege_denied() is False


def test_operational_error_and_interface_error_have_no_sqlstate():
    for error_class in (psycopg.OperationalError, psycopg.InterfaceError):
        error = error_class("the connection is closed")
        assert lib.get_sqlstate(error) == "NONE"


def test_get_sqlstate_reads_the_attribute():
    assert lib.get_sqlstate(make_db_error("x", "42501")) == "42501"
    assert lib.get_sqlstate(make_db_error("x", None)) == "NONE"
    assert lib.get_sqlstate(RuntimeError("no attribute at all")) == "NONE"


def test_connection_closed_flag_marks_the_outcome_lost():
    conn = ScriptConn([error_item(None, "connection is closed", True)])
    outcome = lib.run_statement(conn, "SELECT 1")
    assert conn.closed is True
    assert outcome.connection_lost is True


def test_broken_connection_flag_marks_the_outcome_lost():
    conn = ScriptConn([error_item("57P01", "terminating connection")])
    conn.broken = True
    outcome = lib.run_statement(conn, "SELECT 1")
    assert outcome.connection_lost is True
    assert outcome.kind() == "connection"


def test_empty_error_message_does_not_crash():
    outcome = run_with_error("XX000", "")
    assert outcome.message == ""
    assert outcome.kind() == "other"
    assert outcome.is_authentication_denied() is False
    assert lib.short_message(Exception("")) == ""
    assert lib.short_message(Exception("\n\n")) == ""
    assert lib.short_message(Exception()) == ""


def test_short_message_keeps_first_line_only_and_shortens():
    text = "first line " + ("x" * 500) + "\nsecond line"
    message = lib.short_message(Exception(text))
    assert message.startswith("first line")
    assert "second line" not in message
    assert len(message) == 240


def test_run_statement_returns_rows_and_rowcount():
    conn = ScriptConn([ok_item([(7,), (8,)])])
    outcome = lib.run_statement(conn, "SELECT x")
    assert outcome.ok is True
    assert outcome.rows == [(7,), (8,)]
    assert outcome.rowcount == 2
    assert outcome.first_value() == 7
    assert outcome.kind() == "ok"


def test_run_statement_does_not_catch_non_database_errors():
    class BrokenConn:
        closed = False
        broken = False

        def execute(self, sql, params=None):
            raise KeyError("programming error must surface")

    with pytest.raises(KeyError):
        lib.run_statement(BrokenConn(), "SELECT 1")


def test_run_statement_error_message_is_scrubbed():
    lib.register_secret(FAKE_TOKEN)
    outcome = run_with_error("28000", "bad token " + FAKE_TOKEN + " given")
    assert FAKE_TOKEN not in outcome.message
    assert "[removed]" in outcome.message


def test_quiet_helpers_swallow_database_errors():
    class AngryConn:
        def execute(self, sql, params=None):
            raise make_db_error("no", "08006")

        def close(self):
            raise make_db_error("no", "08006")

    lib.rollback_quietly(AngryConn())
    lib.close_quietly(AngryConn())


def test_try_open_with_token_classifies_a_denied_connect(monkeypatch):
    def refuse(*args, **kwargs):
        raise make_db_error("FATAL: password authentication failed", "28P01")

    monkeypatch.setattr(lib, "open_connection", refuse)
    config = lib.ProbeConfig()
    config.endpoint = "e"
    config.root_cert = "r"
    ctx = lib.ProbeContext(config)
    conn, outcome, age = ctx.try_open_with_token("probe_runtime_a", "tok-not-secret", lib.time.monotonic() - 5)
    assert conn is None
    assert outcome.ok is False
    assert outcome.is_authentication_denied() is True
    assert outcome.is_privilege_denied() is False
    assert age >= 5


def test_try_open_with_token_classifies_a_network_failure(monkeypatch):
    def fail(*args, **kwargs):
        raise psycopg.OperationalError("connection timeout expired")

    monkeypatch.setattr(lib, "open_connection", fail)
    config = lib.ProbeConfig()
    ctx = lib.ProbeContext(config)
    conn, outcome, age = ctx.try_open_with_token("probe_runtime_a", "tok", lib.time.monotonic())
    assert conn is None
    assert outcome.sqlstate == "NONE"
    assert outcome.is_authentication_denied() is False
    assert outcome.is_privilege_denied() is False
    assert outcome.kind() == "connection"


def test_run_probe_maps_errors_to_an_error_outcome():
    config = lib.ProbeConfig()
    ctx = lib.ProbeContext(config)

    def raises_tool_error(ctx, result):
        raise lib.ProbeToolError("tool problem")

    def raises_db_error(ctx, result):
        raise make_db_error("db problem", "42501")

    def raises_other(ctx, result):
        raise ValueError("")

    def sets_nothing(ctx, result):
        return None

    first = lib.run_probe(ctx, "T-1", raises_tool_error)
    assert first.outcome == "ERROR"
    assert "tool problem" in first.note
    second = lib.run_probe(ctx, "T-2", raises_db_error)
    assert second.outcome == "ERROR"
    assert second.sqlstate == "42501"
    third = lib.run_probe(ctx, "T-3", raises_other)
    assert third.outcome == "ERROR"
    assert "ValueError" in third.note
    fourth = lib.run_probe(ctx, "T-4", sets_nothing)
    assert fourth.outcome == "ERROR"
    assert "did not set an outcome" in fourth.note
