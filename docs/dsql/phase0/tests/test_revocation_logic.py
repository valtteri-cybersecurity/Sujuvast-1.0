"""Decision logic of the revocation suite, tested with fake connections (no database).

Polling facts come from suite_revocation.poll_until_denied, the per-sample class from
classify_sample and the verdict from judge_samples. RV-01, RV-01M and the RV-10 fresh
check are run through a fake probe context.
"""

import sys
import threading
import time

import pytest
from psycopg import pq

import dsql_probe_lib as lib
import probe_fixtures as fx
import suite_revocation as rv
from probe_test_fakes import FakeCtx
from probe_test_fakes import FakeStopwatch
from probe_test_fakes import ScriptConn
from probe_test_fakes import admin_sql_starting_with
from probe_test_fakes import error_item
from probe_test_fakes import failed_outcome
from probe_test_fakes import ok_item
from probe_test_fakes import ok_outcome

POLL_SQL = rv.POLL_SQL


def poll(conn_script, control_script=None, max_seconds=5, protocol="extended"):
    if control_script is None:
        control_script = [ok_item()]
    conn = ScriptConn(conn_script)
    control = ScriptConn(control_script)
    info = rv.poll_until_denied(conn, control, POLL_SQL, max_seconds, protocol, FakeStopwatch())
    return info, conn, control


def sample_from(info, valid=True):
    sample = {"valid": valid}
    rv.copy_poll_info(sample, info)
    return sample


def make_sample(first_poll_kind, denied=False, denied_ms=-1, ended=False, control_ended=False, valid=True):
    return {
        "valid": valid,
        "first_poll_kind": first_poll_kind,
        "denied": denied,
        "denied_ms": denied_ms,
        "ended": ended,
        "control_ended": control_ended,
    }


def ten_samples(factory):
    samples = []
    index = 0
    while index < 10:
        samples.append(factory())
        index = index + 1
    return samples


def h1_sample():
    return make_sample("privilege", denied=True, denied_ms=5)


# ---------------------------------------------------------------------------
# poll_until_denied
# ---------------------------------------------------------------------------


def test_first_statement_after_commit_denied_is_labelled_h1():
    info, conn, control = poll([error_item("42501", "permission denied for table records")])
    assert info["denied"] is True
    assert info["first_poll_kind"] == "privilege"
    assert info["polls"] == 1
    assert info["ended"] is False
    assert info["control_failures"] == 0
    assert rv.classify_sample(sample_from(info)) == "h1"
    assert len(control.calls) == 1


def test_first_poll_succeeds_then_denied_refutes_h1():
    info, conn, control = poll([ok_item(), ok_item(), error_item("42501")])
    assert info["denied"] is True
    assert info["first_poll_kind"] == "ok"
    assert info["polls"] == 3
    assert info["last_success_ms"] >= 0
    assert rv.classify_sample(sample_from(info)) == "late_denial"


def test_serialization_failures_are_retried_and_do_not_set_the_first_poll_kind():
    info, conn, control = poll([error_item("40001"), error_item("40001"), error_item("42501")])
    assert info["occ_retries"] == 2
    assert info["denied"] is True
    assert info["first_poll_kind"] == "privilege"
    assert info["polls"] == 3


def test_connection_reset_ends_the_polling_as_inconclusive():
    info, conn, control = poll([error_item(None, "server closed the connection unexpectedly", closes=True)])
    assert info["denied"] is False
    assert info["ended"] is True
    assert info["end_kind"] == "connection"
    assert info["end_sqlstate"] == "NONE"
    assert info["first_poll_kind"] == "connection"
    assert rv.classify_sample(sample_from(info)) == "inconclusive_first_poll"


def test_connection_reset_after_working_polls_is_not_a_denial():
    info, conn, control = poll([ok_item(), error_item(None, "reset", closes=True)])
    assert info["denied"] is False
    assert info["ended"] is True
    assert info["end_kind"] == "connection"
    assert rv.classify_sample(sample_from(info)) == "ended_without_denial"


def test_other_database_error_ends_the_polling_as_inconclusive():
    info, conn, control = poll([error_item("57014", "canceling statement due to statement timeout")])
    assert info["denied"] is False
    assert info["ended"] is True
    assert info["end_kind"] == "other"
    assert info["end_sqlstate"] == "57014"
    assert rv.classify_sample(sample_from(info)) == "inconclusive_first_poll"


def test_bound_reached_without_denial_is_never_denied_and_polls_are_bounded():
    info, conn, control = poll([ok_item()], max_seconds=3)
    assert info["denied"] is False
    assert info["ended"] is False
    assert info["polls"] == 4
    assert rv.classify_sample(sample_from(info)) == "never_denied"


def test_control_connection_end_is_recorded_and_the_control_is_not_polled_again():
    control_script = [ok_item(), error_item(None, "control reset", closes=True)]
    info, conn, control = poll([ok_item()], control_script, max_seconds=4)
    assert info["control_ended"] is True
    assert info["control_ended_ms"] >= 0
    assert len(control.calls) == 2


def test_control_failure_with_a_database_error_is_counted():
    control_script = [error_item("42501", "control lost its privilege")]
    info, conn, control = poll([error_item("42501")], control_script)
    assert info["control_failures"] == 1
    assert info["control_ended"] is False


def test_polling_waits_for_the_start_event():
    event = threading.Event()
    event.set()
    conn = ScriptConn([error_item("42501")])
    info = rv.poll_until_denied(conn, None, POLL_SQL, 5, "extended", FakeStopwatch(), event)
    assert info["denied"] is True


def test_simple_protocol_reads_the_sqlstate_of_the_answer():
    class FakeAnswer:
        def __init__(self, status, state, message):
            self.status = status
            self.ntuples = 1
            self.state = state
            self.error_message = message

        def error_field(self, field):
            return self.state

    class FakePgConn:
        def __init__(self, answers):
            self.answers = answers
            self.queries = []

        def exec_(self, query):
            self.queries.append(query)
            return self.answers.pop(0)

    class FakeSimpleConn:
        def __init__(self, answers):
            self.pgconn = FakePgConn(answers)

    denied = FakeAnswer(pq.ExecStatus.FATAL_ERROR, b"42501", b"permission denied for table records\nDETAIL")
    conn = FakeSimpleConn([denied])
    outcome = lib.run_simple_query(conn, POLL_SQL)
    assert outcome.ok is False
    assert outcome.sqlstate == "42501"
    assert outcome.is_privilege_denied() is True
    assert outcome.message == "permission denied for table records"
    assert conn.pgconn.queries == [POLL_SQL.encode("utf-8")]

    working = FakeAnswer(pq.ExecStatus.TUPLES_OK, None, b"")
    ok = lib.run_simple_query(FakeSimpleConn([working]), POLL_SQL)
    assert ok.ok is True

    no_state = FakeAnswer(pq.ExecStatus.FATAL_ERROR, None, b"")
    unknown = lib.run_simple_query(FakeSimpleConn([no_state]), POLL_SQL)
    assert unknown.ok is False
    assert unknown.sqlstate == "NONE"
    assert unknown.message == ""
    assert unknown.is_privilege_denied() is False


# ---------------------------------------------------------------------------
# classify_sample and judge_samples
# ---------------------------------------------------------------------------


def test_classify_sample_words():
    assert rv.classify_sample(make_sample("privilege", denied=True)) == "h1"
    assert rv.classify_sample(make_sample("ok", denied=True)) == "late_denial"
    assert rv.classify_sample(make_sample("ok")) == "never_denied"
    assert rv.classify_sample(make_sample("ok", ended=True)) == "ended_without_denial"
    both = make_sample("ok", ended=True, control_ended=True)
    assert rv.classify_sample(both) == "never_refused_before_connection_end"
    assert rv.classify_sample(make_sample("connection", ended=True)) == "inconclusive_first_poll"
    assert rv.classify_sample(make_sample("")) == "inconclusive_first_poll"


def test_ten_h1_samples_are_a_pass():
    samples = ten_samples(h1_sample)
    status, text, summary = rv.judge_samples(samples)
    assert status == "PASS"
    assert summary["h1_samples"] == 10
    assert summary["valid"] == 10
    assert summary["max_denied_ms"] == 5
    assert "H1 observed in all 10" in text


def test_fewer_than_ten_valid_samples_cannot_pass():
    samples = []
    index = 0
    while index < 9:
        samples.append(h1_sample())
        index = index + 1
    status, text, summary = rv.judge_samples(samples)
    assert status == "RECORDED"
    assert "inconclusive" in text


def test_an_invalid_sample_withdraws_the_pass():
    samples = ten_samples(h1_sample)
    samples.append(make_sample("privilege", denied=True, denied_ms=3, valid=False))
    status, text, summary = rv.judge_samples(samples)
    assert status == "RECORDED"
    assert summary["invalid"] == 1


def test_connection_reset_samples_are_inconclusive_and_never_a_pass():
    def reset_sample():
        return make_sample("connection", ended=True)

    status, text, summary = rv.judge_samples(ten_samples(reset_sample))
    assert status == "RECORDED"
    assert status != "PASS"
    assert summary["inconclusive_first_poll"] == 10
    assert "inconclusive" in text


def test_one_reset_among_ten_h1_samples_is_still_not_a_pass():
    samples = []
    index = 0
    while index < 9:
        samples.append(h1_sample())
        index = index + 1
    samples.append(make_sample("connection", ended=True))
    status, text, summary = rv.judge_samples(samples)
    assert status == "RECORDED"
    assert summary["h1_samples"] == 9


def test_statement_timeout_samples_are_inconclusive():
    def timeout_sample():
        return make_sample("other", ended=True)

    status, text, summary = rv.judge_samples(ten_samples(timeout_sample))
    assert status == "RECORDED"


def test_h1_refuted_when_the_first_poll_still_worked_and_nothing_was_denied():
    def never_denied_sample():
        return make_sample("ok")

    status, text, summary = rv.judge_samples(ten_samples(never_denied_sample))
    assert status == "FAIL"
    assert summary["h1_refuted"] == 10
    assert summary["never_denied"] == 10
    assert "H1 refuted" in text


def test_h1_refuted_when_the_connection_ended_without_a_denial():
    def ended_sample():
        return make_sample("ok", ended=True)

    status, text, summary = rv.judge_samples(ten_samples(ended_sample))
    assert status == "FAIL"
    assert summary["ended_without_denial"] == 10


def test_h1_refuted_when_the_first_poll_worked_and_a_late_denial_followed():
    """The most likely H2 outcome: a refusal that comes after the first statement."""

    def late_sample():
        return make_sample("ok", denied=True, denied_ms=45000)

    status, text, summary = rv.judge_samples(ten_samples(late_sample))
    assert status == "FAIL"
    assert summary["late_denials"] == 10
    assert summary["max_denied_ms"] == 45000
    assert "H1 refuted" in text


def test_one_late_denial_among_h1_samples_fails_the_whole_judgement():
    samples = ten_samples(h1_sample)
    samples.append(make_sample("ok", denied=True, denied_ms=100))
    status, text, summary = rv.judge_samples(samples)
    assert status == "FAIL"


def test_finish_samples_writes_the_verdict_and_the_evidence_note():
    result = lib.ProbeResult("RV-02")
    rv.finish_samples(result, ten_samples(h1_sample))
    assert result.outcome == "PASS"
    assert "C-15 stays BLOCKER" in result.note
    assert result.facts["max_denied_ms"] == 5
    other = lib.ProbeResult("RV-02")

    def reset_sample():
        return make_sample("connection", ended=True)

    rv.finish_samples(other, ten_samples(reset_sample))
    assert other.outcome == "RECORDED"


def test_all_refused_at_once():
    assert rv.all_refused_at_once([]) is False
    assert rv.all_refused_at_once(ten_samples(h1_sample)) is True
    mixed = ten_samples(h1_sample)
    mixed.append(make_sample("ok", denied=True))
    assert rv.all_refused_at_once(mixed) is False
    mixed_two = ten_samples(h1_sample)
    mixed_two.append(make_sample("privilege", valid=False))
    assert rv.all_refused_at_once(mixed_two) is False


# ---------------------------------------------------------------------------
# RV-01 (new connection after the mapping is removed)
# ---------------------------------------------------------------------------


def has_admin_prefix(ctx, prefix):
    return len(admin_sql_starting_with(ctx, prefix)) > 0


def make_fresh_handler(denied_age=1.0, control_always_works=True, denied_outcome=None, accept_after_revoke=False):
    """Role A: connects before O2 and after the restore, is denied in between."""
    if denied_outcome is None:
        denied_outcome = failed_outcome("28000", "authentication failed: no IAM mapping", connection_lost=True)
    state = {"control_calls": 0}

    def handler(ctx, role, user):
        if role == fx.ROLE_B:
            state["control_calls"] = state["control_calls"] + 1
            if control_always_works or state["control_calls"] == 1:
                return ScriptConn([ok_item()]), ok_outcome(), 1.0
            return None, failed_outcome("NONE", "control cannot connect", connection_lost=True), 1.0
        revoked = has_admin_prefix(ctx, "AWS IAM REVOKE")
        granted = has_admin_prefix(ctx, "AWS IAM GRANT")
        if (not revoked) or granted or accept_after_revoke:
            return ScriptConn([ok_item()]), ok_outcome(), 1.0
        return None, denied_outcome, denied_age

    return handler


@pytest.fixture
def fake_clock(monkeypatch):
    monkeypatch.setattr(lib, "Stopwatch", FakeStopwatch)


def run_rv01(handler):
    """Run RV-01 through the library runner, so an unexpected exception becomes an ERROR result."""
    ctx = FakeCtx()
    ctx.fresh_handler = handler
    result = lib.run_probe(ctx, "RV-01", rv.probe_rv01)
    return ctx, result


def test_rv01_auth_denial_with_working_role_b_control_is_a_pass(fake_clock):
    ctx, result = run_rv01(make_fresh_handler())
    assert result.outcome == "PASS"
    assert result.facts["new_connection_refused_ms"] >= 0
    assert result.facts["refusal_sqlstate"] == "28000"
    assert result.facts["mapping_restored"] is True
    assert has_admin_prefix(ctx, "AWS IAM REVOKE probe_runtime_a")
    assert has_admin_prefix(ctx, "AWS IAM GRANT probe_runtime_a")


def test_rv01_auth_denial_without_a_working_control_is_not_a_pass(fake_clock):
    ctx, result = run_rv01(make_fresh_handler(control_always_works=False))
    assert result.outcome != "PASS"
    assert result.outcome == "RECORDED", result.note
    assert "INCONCLUSIVE" in result.note
    assert result.facts["new_connection_refused_ms"] == -1
    assert result.facts["mapping_restored"] is True


def test_rv01_token_older_than_600_seconds_is_inconclusive(fake_clock):
    ctx, result = run_rv01(make_fresh_handler(denied_age=700.0))
    assert result.outcome == "RECORDED"
    assert "INCONCLUSIVE" in result.note
    assert result.facts["new_connection_refused_ms"] == -1
    inconclusive = result.facts["inconclusive_attempts"]
    assert len(inconclusive) > 0
    assert inconclusive[0] == "token older than 600 s"


def test_rv01_a_token_exactly_600_seconds_old_still_counts(fake_clock):
    ctx, result = run_rv01(make_fresh_handler(denied_age=600.0))
    assert result.outcome == "PASS"


def test_rv01_network_error_instead_of_denial_is_inconclusive(fake_clock):
    network = failed_outcome("NONE", "connection reset by peer", connection_lost=True)
    ctx, result = run_rv01(make_fresh_handler(denied_outcome=network))
    assert result.outcome == "RECORDED"
    assert "INCONCLUSIVE" in result.note


def test_rv01_connection_still_accepted_after_the_mapping_removal_fails(fake_clock):
    ctx, result = run_rv01(make_fresh_handler(accept_after_revoke=True))
    assert result.outcome == "FAIL"
    assert "still accepted" in result.note
    assert result.facts["mapping_restored"] is True


def test_rv01_stops_when_the_revoke_statement_fails(fake_clock):
    ctx = FakeCtx()
    ctx.fresh_handler = make_fresh_handler()
    ctx.fail_rules = [("AWS IAM REVOKE", "XX000")]
    result = lib.run_probe(ctx, "RV-01", rv.probe_rv01)
    assert result.outcome == "ERROR"
    assert "REVOKE failed" in result.note
    assert has_admin_prefix(ctx, "AWS IAM GRANT probe_runtime_a")


def test_rv01_failed_restore_withdraws_a_pass(fake_clock):
    inner = make_fresh_handler()

    def handler(ctx, role, user):
        if role == fx.ROLE_A and has_admin_prefix(ctx, "AWS IAM GRANT"):
            return None, failed_outcome("28000", "authentication failed"), 1.0
        return inner(ctx, role, user)

    ctx, result = run_rv01(handler)
    assert result.facts["mapping_restored"] is False
    assert result.outcome == "ERROR"
    assert "PASS withdrawn" in result.note
    assert "could not be restored" in result.problems[0]


# ---------------------------------------------------------------------------
# RV-01M (operator-run O1)
# ---------------------------------------------------------------------------


class FakeStdin:
    def isatty(self):
        return True


@pytest.fixture
def manual_terminal(monkeypatch):
    import builtins

    prompts = []

    def fake_input(prompt=""):
        prompts.append(prompt)
        return ""

    monkeypatch.setattr(sys, "stdin", FakeStdin())
    monkeypatch.setattr(builtins, "input", fake_input)
    return prompts


def run_rv01m(token_handler, manual=True):
    ctx = FakeCtx()
    ctx.config.manual_o1 = manual

    def fresh(ctx_arg, role, user):
        return ScriptConn([ok_item()]), ok_outcome(), 1.0

    ctx.fresh_handler = fresh
    ctx.with_token_handler = token_handler
    result = lib.run_probe(ctx, "RV-01M", rv.probe_rv01m)
    return ctx, result


def make_token_handler(denied_age, denied_outcome=None):
    if denied_outcome is None:
        denied_outcome = failed_outcome("28000", "authentication failed: access denied", connection_lost=True)
    state = {"calls": 0}

    def handler(ctx, user, token, minted_at):
        state["calls"] = state["calls"] + 1
        if state["calls"] == 1:
            return ScriptConn([ok_item()]), ok_outcome(), 1.0
        return None, denied_outcome, denied_age

    return handler


def test_rv01m_is_skipped_without_the_manual_flag(manual_terminal, fake_clock):
    ctx, result = run_rv01m(make_token_handler(1.0), manual=False)
    assert result.outcome == "RECORDED"
    assert "skipped" in result.note
    assert ctx.mint_calls == []
    assert manual_terminal == []


def test_rv01m_refusal_with_a_fresh_token_and_working_control_passes(manual_terminal, fake_clock):
    ctx, result = run_rv01m(make_token_handler(5.0))
    assert result.outcome == "PASS"
    assert result.facts["manual"] is True
    assert len(manual_terminal) == 2


def test_rv01m_token_older_than_600_seconds_is_inconclusive(manual_terminal, fake_clock):
    ctx, result = run_rv01m(make_token_handler(601.0))
    assert result.outcome == "RECORDED", result.note
    assert "INCONCLUSIVE" in result.note
    assert result.facts["pre_minted_token_refused_ms"] == -1


def test_rv01m_a_non_denial_error_is_inconclusive(manual_terminal, fake_clock):
    network = failed_outcome("NONE", "timeout expired", connection_lost=True)
    ctx, result = run_rv01m(make_token_handler(5.0, network))
    assert result.outcome == "RECORDED"
    assert result.outcome != "PASS"


def test_close_quietly_accepts_a_missing_connection():
    """The revocation probes call lib.close_quietly(None) when a connect failed."""
    lib.close_quietly(None)


# ---------------------------------------------------------------------------
# RV-10 fresh-state check
# ---------------------------------------------------------------------------


def test_rv10_fresh_state_for_a_statement_path():
    ctx = FakeCtx()
    path = {"query": "SELECT 1"}

    def answer(outcome):
        def handler(ctx_arg, role, sql, user):
            return outcome

        return handler

    ctx.run_as_handler = answer(ok_outcome([(1,)]))
    assert rv.fresh_state(ctx, path)[0] == "open"
    ctx.run_as_handler = answer(failed_outcome("42501", "permission denied"))
    assert rv.fresh_state(ctx, path)[0] == "closed"
    ctx.run_as_handler = answer(failed_outcome("NONE", "reset", connection_lost=True))
    assert rv.fresh_state(ctx, path)[0] == "inconclusive"
    ctx.run_as_handler = answer(failed_outcome("57014", "canceled"))
    assert rv.fresh_state(ctx, path)[0] == "inconclusive"
    ctx.run_as_handler = answer(failed_outcome("40001", "serialization"))
    assert rv.fresh_state(ctx, path)[0] == "inconclusive"


def test_rv10_connect_path_closed_only_with_denial_and_a_working_control():
    path = {"kind": "connect", "connect_as": "probe_alias", "query": "SELECT 1"}
    denial = failed_outcome("28000", "authentication failed", connection_lost=True)
    network = failed_outcome("NONE", "connection reset", connection_lost=True)

    def make_handler(role_a_outcome, control_works):
        def handler(ctx, role, user):
            if role == fx.ROLE_B:
                if control_works:
                    return ScriptConn([ok_item()]), ok_outcome(), 1.0
                return None, failed_outcome("NONE", "control down", connection_lost=True), 1.0
            if role_a_outcome is None:
                return ScriptConn([ok_item()]), ok_outcome(), 1.0
            return None, role_a_outcome, 1.0

        return handler

    ctx = FakeCtx()
    ctx.fresh_handler = make_handler(denial, True)
    assert rv.fresh_state(ctx, path)[0] == "closed"
    ctx = FakeCtx()
    ctx.fresh_handler = make_handler(denial, False)
    assert rv.fresh_state(ctx, path)[0] == "inconclusive"
    ctx = FakeCtx()
    ctx.fresh_handler = make_handler(network, True)
    assert rv.fresh_state(ctx, path)[0] == "inconclusive"
    ctx = FakeCtx()
    ctx.fresh_handler = make_handler(None, True)
    assert rv.fresh_state(ctx, path)[0] == "open"


def test_the_last_poll_is_at_the_bound_not_after_it(monkeypatch):
    """With 5 s and 30 s pauses the loop must not sleep past its bound."""
    clock = {"now": 1000.0}
    poll_times = []

    def fake_monotonic():
        return clock["now"]

    def fake_sleep(seconds):
        clock["now"] = clock["now"] + seconds

    class TimedConn(ScriptConn):
        def execute(self, sql, params=None):
            poll_times.append(clock["now"] - 1000.0)
            return super().execute(sql, params)

    monkeypatch.setattr(time, "monotonic", fake_monotonic)
    monkeypatch.setattr(time, "sleep", fake_sleep)
    info = rv.poll_until_denied(TimedConn([ok_item()]), None, POLL_SQL, 310, "extended", lib.Stopwatch())
    assert poll_times[len(poll_times) - 1] == 310.0
    assert clock["now"] - 1000.0 == 310.0, "no pause after the poll at the bound"
    assert info["last_success_ms"] == 310000
    # 30 polls a second apart, 54 polls 5 s apart, then the clamped last one.
    assert len(poll_times) == 30 + 54 + 2


def test_no_long_pause_after_the_bound_when_the_connection_has_latency(monkeypatch):
    clock = {"now": 1000.0}
    latency = 0.05

    def fake_monotonic():
        return clock["now"]

    def fake_sleep(seconds):
        clock["now"] = clock["now"] + seconds

    class SlowConn(ScriptConn):
        def execute(self, sql, params=None):
            clock["now"] = clock["now"] + latency
            return super().execute(sql, params)

    monkeypatch.setattr(time, "monotonic", fake_monotonic)
    monkeypatch.setattr(time, "sleep", fake_sleep)
    for bound in (20, 60, 308, 310):
        clock["now"] = 1000.0
        rv.poll_until_denied(SlowConn([ok_item()]), None, POLL_SQL, bound, "extended", lib.Stopwatch())
        returned_at = clock["now"] - 1000.0
        assert returned_at <= bound + 2 * latency + 0.01, "bound " + str(bound) + " returned at " + str(returned_at)
