"""Load limits: LM-01 burst, RV-02 planner and the connection count of the revocation round."""

import threading

import dsql_probe_lib as lib
import probe_fixtures as fx
import suite_limits as lm
import suite_revocation as rv
from probe_test_fakes import FakeCtx
from probe_test_fakes import ScriptConn
from probe_test_fakes import error_item
from probe_test_fakes import failed_outcome
from probe_test_fakes import ok_item
from probe_test_fakes import ok_outcome

MAX_CONNECTIONS = 50


# ---------------------------------------------------------------------------
# LM-01
# ---------------------------------------------------------------------------


def test_lm01_constants_stay_inside_the_approved_load():
    assert lm.CONNECTION_ATTEMPTS <= MAX_CONNECTIONS
    assert lm.CONNECTION_ATTEMPTS > 0
    assert lm.ROW_LIMIT == 3000
    assert lm.AGE_SECONDS == 305
    assert lm.RATE_LIMIT_STATE == "53400"
    big_rows_ok = lm.OK_BIG_ROWS * lm.BIG_ROW_BYTES
    big_rows_over = lm.TOO_MANY_BIG_ROWS * lm.BIG_ROW_BYTES
    assert big_rows_ok < 10 * 1024 * 1024
    assert big_rows_over > 10 * 1024 * 1024


def run_burst(handler):
    ctx = FakeCtx()
    ctx.role_handler = handler
    result = lib.ProbeResult("LM-01")
    succeeded, failed, other_failures = lm.connection_burst(ctx, result)
    return ctx, result, succeeded, failed, other_failures


def test_connection_burst_opens_at_most_fifty_connections_and_closes_them_all():
    ctx, result, succeeded, failed, other = run_burst(None)
    assert len(ctx.role_calls) == lm.CONNECTION_ATTEMPTS
    assert len(ctx.role_calls) == 49
    assert len(ctx.role_calls) + 1 <= MAX_CONNECTIONS  # plus the persistent admin connection
    assert succeeded == lm.CONNECTION_ATTEMPTS
    assert failed == 0
    assert other == 0
    assert len(ctx.opened) == lm.CONNECTION_ATTEMPTS
    for conn in ctx.opened:
        assert conn.closed is True
    assert ctx.token_requests == [fx.ROLE_A]
    assert result.facts["burst_attempts"] == lm.CONNECTION_ATTEMPTS
    assert result.facts["burst_failures_other_than_53400"] == 0


def test_connection_burst_counts_rate_limit_failures_separately():
    counter = {"calls": 0}
    lock = threading.Lock()

    def handler(ctx, db_role, user, options):
        with lock:
            counter["calls"] = counter["calls"] + 1
            number = counter["calls"]
        if number % 5 == 0:
            return None, failed_outcome("53400", "configured limit exceeded", connection_lost=True)
        conn = ScriptConn([ok_item()])
        ctx.opened.append(conn)
        return conn, ok_outcome()

    ctx, result, succeeded, failed, other = run_burst(handler)
    assert succeeded == 40
    assert failed == 9
    assert other == 0
    kinds = result.facts["burst_failure_kinds"]
    assert len(kinds) == 1
    for key in kinds:
        assert key.startswith("53400: ")
        assert kinds[key] == 9
    assert result.facts["burst_start_window_ms"] >= 0


def test_connection_burst_reports_other_failures():
    def handler(ctx, db_role, user, options):
        return None, failed_outcome("NONE", "connection timeout", connection_lost=True)

    ctx, result, succeeded, failed, other = run_burst(handler)
    assert succeeded == 0
    assert failed == lm.CONNECTION_ATTEMPTS
    assert other == lm.CONNECTION_ATTEMPTS
    assert result.facts["burst_failures_other_than_53400"] == lm.CONNECTION_ATTEMPTS


# ---------------------------------------------------------------------------
# LM-01 as a whole, with scripted connections
# ---------------------------------------------------------------------------


def transaction_script(insert_error=None):
    """Scripts for BEGIN, the insert and COMMIT of one limit transaction."""
    if insert_error is None:
        return ScriptConn([ok_item(None), ok_item(None), ok_item(None)])
    return ScriptConn([ok_item(None), error_item(insert_error, "limit"), ok_item(None)])


def make_lm01_ctx(over_rows_error, over_bytes_error):
    ctx = FakeCtx()
    # Admin connections in the order of the probe: 3000 rows, 3001 rows, 9.5 MiB, 11 MiB, age test.
    first = transaction_script()
    if over_rows_error is None:
        second = transaction_script()
    else:
        second = transaction_script(over_rows_error)
    third = transaction_script()
    if over_bytes_error is None:
        fourth = transaction_script()
    else:
        fourth = transaction_script(over_bytes_error)
    age = ScriptConn([ok_item(None), ok_item(None), error_item("XX000", "too old"), error_item("25P02", "aborted")])
    ctx.admin_connection_queue = [first, second, third, fourth, age]
    return ctx


def run_lm01(ctx):
    return lib.run_probe(ctx, "LM-01", lm.probe_lm01)


def test_lm01_passes_when_the_limits_hold():
    ctx = make_lm01_ctx("54000", "54000")
    result = run_lm01(ctx)
    assert result.outcome == "PASS", result.note
    assert result.facts["rows_3000_committed"] is True
    assert result.facts["rows_3001_committed"] is False
    assert result.facts["bytes_9_5_mib_committed"] is True
    assert result.facts["bytes_11_mib_committed"] is False
    assert result.facts["burst_attempts"] == 49
    assert ctx.open_admin_calls == 5
    for conn in ctx.opened:
        assert conn.closed is True


def test_lm01_fails_when_3001_rows_are_accepted():
    ctx = make_lm01_ctx(None, "54000")
    result = run_lm01(ctx)
    assert result.outcome == "FAIL"
    assert "3,001 rows were accepted" in result.note


def test_lm01_fails_when_11_mib_is_accepted():
    ctx = make_lm01_ctx("54000", None)
    result = run_lm01(ctx)
    assert result.outcome == "FAIL"
    assert "11 MiB was accepted" in result.note


def test_lm01_a_refusal_that_is_not_a_limit_error_is_inconclusive_not_a_pass():
    ctx = make_lm01_ctx("XX000", "54000")
    result = run_lm01(ctx)
    assert result.outcome == "RECORDED"
    assert "INCONCLUSIVE" in result.note
    assert result.outcome != "PASS"


def test_lm01_waits_the_age_limit_through_the_sleep_recorder(sleep_calls):
    ctx = make_lm01_ctx("54000", "54000")
    run_lm01(ctx)
    assert lm.AGE_SECONDS in sleep_calls


# ---------------------------------------------------------------------------
# RV-02 planner
# ---------------------------------------------------------------------------


def test_worst_case_seconds_formula():
    assert rv.worst_case_seconds(590, 3900, 20) == 590 + 3900 + 180
    # A very small round bound: the nine quick rounds dominate.
    quick_round = 20 + rv.QUICK_ROUND_SECONDS + 90
    assert rv.worst_case_seconds(590, 10, 20) == 590 + 300 + 9 * quick_round


def make_planner_ctx(rv02_max_seconds):
    ctx = FakeCtx()
    ctx.config.rv02_max_seconds = rv02_max_seconds
    return ctx


def test_planner_refuses_above_the_maximum_duration_and_prints_the_worst_case(monkeypatch, capsys):
    ctx = make_planner_ctx(6300)
    result = lib.ProbeResult("RV-02")

    def must_not_run(ctx_arg, result_arg, ages, protocol, bound):
        raise AssertionError("a round was started although the plan is over the limit")

    monkeypatch.setattr(rv, "run_cohort_round", must_not_run)
    samples = rv.run_timing_rounds(ctx, result, rv.PROFILES_LONG, "extended", "RV-02")
    out = capsys.readouterr().out
    assert samples is None
    assert result.outcome == "ERROR"
    assert "over the limit" in result.note
    assert "--rv02-max-seconds" in result.note
    assert "RV-02: worst-case duration" in out
    assert "7070 s" in out
    assert result.facts["worst_case_seconds"] == 7070
    assert ctx.admin_sql == []
    assert ctx.role_calls == []


def test_planner_boundary_is_exactly_the_wall_time_limit(monkeypatch, capsys):
    rounds = []

    def fake_round(ctx_arg, result_arg, ages, protocol, bound):
        rounds.append(len(ages))
        return []

    monkeypatch.setattr(rv, "run_cohort_round", fake_round)
    allowed = rv.WALL_TIME_LIMIT_SECONDS - 590 - 180
    ctx = make_planner_ctx(allowed)
    result = lib.ProbeResult("RV-02")
    samples = rv.run_timing_rounds(ctx, result, rv.PROFILES_LONG, "extended", "RV-02")
    capsys.readouterr()
    assert samples == []
    assert result.facts["worst_case_seconds"] == rv.WALL_TIME_LIMIT_SECONDS
    # The connection cap of RV-02 (10) allows four pre-opened pairs per round.
    assert rounds == [4]
    assert result.facts["connections_per_round"] == 4
    over = make_planner_ctx(allowed + 1)
    result_over = lib.ProbeResult("RV-02")
    assert rv.run_timing_rounds(over, result_over, rv.PROFILES_LONG, "extended", "RV-02") is None
    capsys.readouterr()
    assert result_over.outcome == "ERROR"


def test_default_settings_are_inside_the_limit_for_rv02_and_rv08():
    for ages in (rv.PROFILES_LONG, rv.PROFILES_SHORT):
        longest = 0
        for age in ages:
            if age > longest:
                longest = age
        worst = rv.worst_case_seconds(longest, 3900, rv.QUICK_AGES[len(rv.QUICK_AGES) - 1])
        assert worst <= rv.WALL_TIME_LIMIT_SECONDS


def test_quick_rounds_follow_only_when_every_sample_was_refused_at_once(monkeypatch, capsys):
    calls = []

    def sample(first_kind):
        return {"valid": True, "first_poll_kind": first_kind}

    def fake_round(ctx_arg, result_arg, ages, protocol, bound):
        calls.append(len(ages))
        samples = []
        for age in ages:
            samples.append(sample("privilege"))
        return samples

    monkeypatch.setattr(rv, "run_cohort_round", fake_round)
    ctx = make_planner_ctx(3900)
    result = lib.ProbeResult("RV-02")
    samples = rv.run_timing_rounds(ctx, result, rv.PROFILES_LONG, "extended", "RV-02")
    capsys.readouterr()
    # Four samples per round; the quick rounds stop as soon as ten valid samples exist.
    assert calls == [4, 4, 4]
    assert len(samples) == 12
    assert result.facts["rounds_run"] == 3


def test_no_quick_round_after_a_slow_first_round(monkeypatch, capsys):
    calls = []

    def fake_round(ctx_arg, result_arg, ages, protocol, bound):
        calls.append(len(ages))
        samples = []
        for age in ages:
            samples.append({"valid": True, "first_poll_kind": "ok"})
        return samples

    monkeypatch.setattr(rv, "run_cohort_round", fake_round)
    ctx = make_planner_ctx(3900)
    result = lib.ProbeResult("RV-02")
    rv.run_timing_rounds(ctx, result, rv.PROFILES_LONG, "extended", "RV-02")
    capsys.readouterr()
    assert calls == [4]
    assert result.facts["rounds_run"] == 1


def test_cohort_size_follows_the_connection_cap():
    import probe_plan

    assert rv.cohort_size(probe_plan.max_connections("RV-02")) == 4
    assert rv.cohort_size(probe_plan.max_connections("RV-08")) == 1
    assert rv.cohort_size(2) == 1
    # Pre-opened pairs, the admin connection and one fresh check stay inside the cap.
    for probe_id in ("RV-02", "RV-08"):
        cap = probe_plan.max_connections(probe_id)
        assert 2 * rv.cohort_size(cap) + 2 <= cap


def test_pick_ages_keeps_the_longest_age_and_varies_a_single_pick():
    assert rv.pick_ages(rv.PROFILES_LONG, 4) == (0, 3, 60, 590)
    assert rv.pick_ages(rv.QUICK_AGES, 4) == (0, 1, 5, 20)
    assert rv.pick_ages(rv.QUICK_AGES, 9) == (0, 1, 5, 20)
    assert rv.pick_ages(rv.PROFILES_SHORT, 1) == (45,)
    seen = []
    for offset in range(4):
        picked = rv.pick_ages(rv.QUICK_AGES, 1, offset)
        assert len(picked) == 1
        seen.append(picked[0])
    assert sorted(seen) == [0, 1, 5, 20]


def test_a_one_pair_probe_stops_after_ten_rounds(monkeypatch, capsys):
    """RV-08 has a connection cap of 4: one pair per round, at most MAX_ROUNDS rounds."""
    calls = []

    def fake_round(ctx_arg, result_arg, ages, protocol, bound):
        calls.append(len(ages))
        return [{"valid": True, "first_poll_kind": "privilege"}]

    monkeypatch.setattr(rv, "run_cohort_round", fake_round)
    ctx = make_planner_ctx(3900)
    result = lib.ProbeResult("RV-08")
    samples = rv.run_timing_rounds(ctx, result, rv.PROFILES_SHORT, "simple", "RV-08")
    capsys.readouterr()
    assert calls == [1] * rv.MAX_ROUNDS
    assert len(samples) == rv.MAX_ROUNDS
    assert result.facts["rounds_run"] == rv.MAX_ROUNDS


def test_poll_interval_thins_out():
    assert rv.poll_interval_seconds(0) == 1.0
    assert rv.poll_interval_seconds(29.9) == 1.0
    assert rv.poll_interval_seconds(30) == 5.0
    assert rv.poll_interval_seconds(299) == 5.0
    assert rv.poll_interval_seconds(300) == 30.0
    # A connection that is never refused in a 3900 s round is polled about 204 times, not 3900.
    elapsed = 0.0
    polls = 0
    while elapsed < 3900:
        polls = polls + 1
        elapsed = elapsed + rv.poll_interval_seconds(elapsed)
    assert polls == 30 + 54 + 120


# ---------------------------------------------------------------------------
# Connection count of one revocation round
# ---------------------------------------------------------------------------


def round_handler(ctx, db_role, user, options):
    """Role A: the positive read works, then every poll is refused. Role B always works."""
    if db_role == fx.ROLE_A:
        conn = ScriptConn([ok_item(), error_item("42501", "permission denied")])
    else:
        conn = ScriptConn([ok_item()])
    ctx.opened.append(conn)
    return conn, ok_outcome()


def fresh_denied(ctx, db_role, sql, user):
    return failed_outcome("42501", "permission denied")


def test_planned_connections_per_round_are_at_most_fifty():
    for ages in (rv.PROFILES_LONG, rv.PROFILES_SHORT, rv.QUICK_AGES):
        planned = 2 * len(ages) + 1
        assert planned <= MAX_CONNECTIONS


def test_one_cohort_round_opens_two_connections_per_age_and_closes_them_all():
    ctx = FakeCtx()
    ctx.role_handler = round_handler
    ctx.run_as_handler = fresh_denied
    result = lib.ProbeResult("RV-02")
    samples = rv.run_cohort_round(ctx, result, rv.PROFILES_LONG, "extended", 30)
    opened_by_pool = len(ctx.role_calls)
    fresh_connections = len(ctx.run_as_calls)
    assert opened_by_pool == 2 * len(rv.PROFILES_LONG)
    assert opened_by_pool + fresh_connections <= MAX_CONNECTIONS
    for conn in ctx.opened:
        assert conn.closed is True
    assert len(samples) == len(rv.PROFILES_LONG)
    for sample in samples:
        assert sample["valid"] is True
        assert sample["first_poll_kind"] == "privilege"
        assert sample["denied"] is True
        assert sample["fresh_connection_denied"] is True
    assert rv.all_refused_at_once(samples) is True
    # One single runbook for the whole cohort.
    first_statement = fx.revoke_statements(fx.ROLE_A)[0]
    assert ctx.admin_sql.count(first_statement) == 1
    # The ages are opened from the longest to the shortest through the sleep recorder, never in real time.


def test_a_cohort_round_closes_the_connections_that_were_opened_even_when_one_open_failed():
    state = {"calls": 0}

    def handler(ctx, db_role, user, options):
        state["calls"] = state["calls"] + 1
        if state["calls"] == 1:
            return None, failed_outcome("NONE", "cannot connect", connection_lost=True)
        return round_handler(ctx, db_role, user, options)

    ctx = FakeCtx()
    ctx.role_handler = handler
    ctx.run_as_handler = fresh_denied
    result = lib.ProbeResult("RV-02")
    samples = rv.run_cohort_round(ctx, result, rv.QUICK_AGES, "extended", 30)
    assert len(samples) == len(rv.QUICK_AGES)
    for conn in ctx.opened:
        assert conn.closed is True
    invalid = 0
    for sample in samples:
        if not sample["valid"]:
            invalid = invalid + 1
    assert invalid == 1
    status, text, summary = rv.judge_samples(samples)
    assert status == "RECORDED"


def test_an_invalid_sample_ends_the_quick_rounds(monkeypatch, capsys):
    calls = []

    def fake_round(ctx_arg, result_arg, ages, protocol, bound):
        calls.append(len(ages))
        return [{"valid": False, "first_poll_kind": "privilege"}]

    monkeypatch.setattr(rv, "run_cohort_round", fake_round)
    rv.run_timing_rounds(make_planner_ctx(3900), lib.ProbeResult("RV-08"), rv.PROFILES_SHORT, "simple", "RV-08")
    capsys.readouterr()
    assert calls == [1]


def test_later_rounds_sample_every_idle_age_of_the_profile(monkeypatch, capsys):
    """Round 1 takes four ages; the quick rounds must take the ages it left out."""
    for probe_name, profile in (("RV-02", rv.PROFILES_LONG), ("RV-08", rv.PROFILES_SHORT)):
        sampled = []

        def fake_round(ctx_arg, result_arg, ages, protocol, bound):
            samples = []
            for age in ages:
                sampled.append(age)
                samples.append({"valid": True, "first_poll_kind": "privilege"})
            return samples

        monkeypatch.setattr(rv, "run_cohort_round", fake_round)
        rv.run_timing_rounds(make_planner_ctx(3900), lib.ProbeResult(probe_name), profile, "extended", probe_name)
        capsys.readouterr()
        assert len(sampled) >= rv.MINIMUM_SAMPLES
        for age in profile:
            assert age in sampled, probe_name + " never sampled idle age " + str(age)


def test_the_rotation_is_part_of_the_worst_case():
    assert rv.rotation_extra_seconds(rv.PROFILES_LONG, (0, 3, 60, 590), 4) == 2 * 290
    assert rv.rotation_extra_seconds((0, 1), (0, 1), 4) == 0
    plain = rv.worst_case_seconds(590, 10, 20)
    assert rv.worst_case_seconds(590, 10, 20, 580) == plain + 580
