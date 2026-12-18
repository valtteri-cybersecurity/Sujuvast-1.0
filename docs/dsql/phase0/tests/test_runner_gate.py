"""run_probes.main() under the zero-cost gate: phase order, approvals, the load stop, the
calibration and the teardown.

The runner and the real ProbeContext are used. Only the AWS CLI call, the token and the
database connection are fakes, so no network is touched.
"""

import json
import os
import sys

import pytest

import cost_gate
import dsql_probe_lib as lib
import phase_gate
import probe_plan
import run_probes
from probe_test_fakes import FAKE_TOKEN
from probe_test_fakes import TEST_TODAY
from probe_test_fakes import ScriptConn
from probe_test_fakes import make_calibrated_ledger
from probe_test_fakes import ok_item
from probe_test_fakes import write_approved_ledger

CLUSTER_ID = "abcdefghijklmnop"
ENDPOINT = CLUSTER_ID + ".dsql.eu-north-1.on.aws"
ACCOUNT_ID = "123456789012"


class Runner:
    """Fakes for the three network entry points plus a helper that calls main()."""

    def __init__(self, tmp_path):
        self.aws_calls = []
        self.connections = []
        self.results_root = os.path.realpath(os.path.join(str(tmp_path), "results"))
        self.cert = os.path.join(str(tmp_path), "root.pem")
        with open(self.cert, "w", encoding="utf-8") as handle:
            handle.write("not a real certificate")

    def run_aws(self, arguments, extra_env=None, label="aws"):
        self.aws_calls.append(list(arguments))
        return json.dumps({"Account": ACCOUNT_ID})

    def open_connection(self, endpoint, root_cert, user, token, autocommit=True, options=None, hostaddr=None, sslmode="verify-full"):
        conn = ScriptConn([ok_item([(1,)])])
        self.connections.append(conn)
        return conn

    def main(self, monkeypatch, phase, suite, extra=()):
        argv = [
            "run_probes.py", "--profile", "p", "--region", "eu-north-1",
            "--confirm-cluster-id", CLUSTER_ID, "--endpoint", ENDPOINT, "--root-cert", self.cert,
            "--confirm-account", ACCOUNT_ID, "--i-have-approval", "--phase", phase, "--suite", suite,
            "--results-dir", os.path.join(self.results_root, "run"),
        ]
        for value in extra:
            argv.append(value)
        monkeypatch.setattr(sys, "argv", argv)
        with pytest.raises(SystemExit) as excinfo:
            run_probes.main()
        return excinfo.value.code

    def results(self):
        folder = os.path.join(self.results_root, "run")
        documents = []
        for name in sorted(os.listdir(folder)):
            with open(os.path.join(folder, name), "r", encoding="utf-8") as handle:
                documents.append(json.load(handle))
        return documents

    def statements(self):
        sent = []
        for conn in self.connections:
            for call in conn.calls:
                sent.append(call[0])
        return sent


def fake_get_token(self, db_role):
    return FAKE_TOKEN


def marker_is_there(ctx):
    return True


@pytest.fixture
def runner(monkeypatch, tmp_path):
    item = Runner(tmp_path)
    monkeypatch.setattr(run_probes, "RESULTS_ROOT", item.results_root)
    monkeypatch.setattr(lib, "run_aws", item.run_aws)
    monkeypatch.setattr(lib, "open_connection", item.open_connection)
    monkeypatch.setattr(lib.ProbeContext, "get_token", fake_get_token)
    monkeypatch.setattr(lib, "marker_present", marker_is_there)
    return item


def passing_probe(ctx, result):
    result.set_invariant("a dummy probe that runs one statement and passes")
    ctx.admin_run("SELECT 1")
    result.passed("ok")


def greedy_probe(ctx, result):
    result.set_invariant("a dummy probe that runs more statements than any cap allows")
    for index in range(100000):
        ctx.admin_run("SELECT 1")
    result.passed("must never be reached")


def assert_nothing_happened(runner, code, out, text):
    assert code == 2
    assert out.startswith("REFUSED: ")
    assert text in out
    assert runner.aws_calls == [], "a refused phase makes no AWS call"
    assert runner.connections == []
    assert not os.path.exists(runner.results_root)


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------


def test_without_a_ledger_nothing_runs(monkeypatch, runner, capsys):
    code = runner.main(monkeypatch, "P1", "setup")
    assert_nothing_happened(runner, code, capsys.readouterr().out, "run phase_gate.py init first")


def test_without_an_approval_of_the_phase_nothing_runs(monkeypatch, runner, capsys):
    cost_gate.save_ledger(make_calibrated_ledger(CLUSTER_ID))
    code = runner.main(monkeypatch, "P1", "setup")
    assert_nothing_happened(runner, code, capsys.readouterr().out, "phase P1 has no open approval")


def test_an_approval_of_one_phase_does_not_run_a_later_phase(monkeypatch, runner, capsys):
    write_approved_ledger(CLUSTER_ID, "P2")
    code = runner.main(monkeypatch, "P5", "revocation")
    assert_nothing_happened(runner, code, capsys.readouterr().out, "phase P5 has no open approval")


def test_a_probe_of_another_phase_is_refused(monkeypatch, runner, capsys):
    write_approved_ledger(CLUSTER_ID, "P2")
    code = runner.main(monkeypatch, "P2", "catalog", ("--probe-ids", "DG-01"))
    assert_nothing_happened(runner, code, capsys.readouterr().out, "is not in suite catalog of phase P2")
    code = runner.main(monkeypatch, "P2", "revocation")
    assert_nothing_happened(runner, code, capsys.readouterr().out, "has no probe in phase P2")


def test_the_removed_heavy_probes_cannot_be_named(monkeypatch, runner, capsys):
    write_approved_ledger(CLUSTER_ID, "P4")
    for probe_id in ("OC-03", "OC-04", "OC-05"):
        code = runner.main(monkeypatch, "P4", "occ", ("--probe-ids", probe_id))
        assert_nothing_happened(runner, code, capsys.readouterr().out, "is removed from the active plan")


def test_an_approval_from_yesterday_is_not_enough(monkeypatch, runner, capsys):
    ledger = write_approved_ledger(CLUSTER_ID, "P1")
    ledger["approvals"][0]["approved_on"] = "2026-12-11"
    cost_gate.save_ledger(ledger)
    code = runner.main(monkeypatch, "P1", "setup")
    assert_nothing_happened(runner, code, capsys.readouterr().out, "approve it again today")


def test_a_ledger_of_another_cluster_is_refused(monkeypatch, runner, capsys):
    write_approved_ledger("zzzzzzzzzzzzzzzz", "P1")
    code = runner.main(monkeypatch, "P1", "setup")
    assert_nothing_happened(runner, code, capsys.readouterr().out, "belongs to another cluster")


def test_no_probe_runs_after_a_stop_or_on_the_last_day_of_a_month(monkeypatch, runner, capsys):
    ledger = write_approved_ledger(CLUSTER_ID, "P1")
    cost_gate.set_stopped(ledger, "test stop")
    cost_gate.save_ledger(ledger)
    code = runner.main(monkeypatch, "P1", "setup")
    assert_nothing_happened(runner, code, capsys.readouterr().out, "the run is stopped (test stop)")

    write_approved_ledger(CLUSTER_ID, "P1")

    def last_day():
        return TEST_TODAY.replace(day=31)

    monkeypatch.setattr(cost_gate, "utc_today", last_day)
    code = runner.main(monkeypatch, "P1", "setup")
    assert_nothing_happened(runner, code, capsys.readouterr().out, "no run on the last day of a month")


def test_the_optional_probes_need_a_flag_and_their_own_approval(monkeypatch, runner, capsys):
    write_approved_ledger(CLUSTER_ID, "P5")
    code = runner.main(monkeypatch, "P5", "revocation", ("--probe-ids", "RV-07"))
    assert_nothing_happened(runner, code, capsys.readouterr().out, "needs its own flag")
    code = runner.main(monkeypatch, "P5", "revocation", ("--probe-ids", "RV-07", "--rv07-reduced"))
    assert_nothing_happened(runner, code, capsys.readouterr().out, "needs a separate approval")
    code = runner.main(monkeypatch, "P5", "revocation", ("--probe-ids", "RV-01M", "--manual-o1"))
    assert_nothing_happened(runner, code, capsys.readouterr().out, "needs a separate approval")


def test_an_optional_probe_without_its_approval_is_left_out(monkeypatch, runner):
    write_approved_ledger(CLUSTER_ID, "P5")
    ledger = cost_gate.load_ledger()
    args = run_probes.build_parser().parse_args(
        [
            "--profile", "p", "--region", "eu-north-1", "--endpoint", ENDPOINT, "--root-cert", runner.cert,
            "--confirm-account", ACCOUNT_ID, "--phase", "P5", "--suite", "revocation", "--rv07-reduced", "--manual-o1",
        ]
    )
    selection = run_probes.select_probes(args, ledger)
    assert "RV-07" not in selection
    assert "RV-01M" not in selection
    assert "RV-02" in selection


# ---------------------------------------------------------------------------
# Running, stopping and recording
# ---------------------------------------------------------------------------


def test_a_run_records_its_statements_and_each_probe_runs_once(monkeypatch, runner, capsys):
    write_approved_ledger(CLUSTER_ID, "P2")
    monkeypatch.setitem(run_probes.SUITE_PROBES, "catalog", (("CT-01", passing_probe), ("CT-02", passing_probe)))
    assert runner.main(monkeypatch, "P2", "catalog") == 0
    approval = cost_gate.find_open_approval(cost_gate.load_ledger(), "P2")
    assert approval["executed"] == ["CT-01", "CT-02"]
    assert approval["counts"]["read"] == 2
    assert approval["counts"]["connect"] == 1
    document = runner.results()[0]
    assert document["phase"] == "P2"
    assert document["load"]["totals"]["read"] == 2
    capsys.readouterr()
    assert runner.main(monkeypatch, "P2", "catalog") == 2
    assert "already ran under the approval" in capsys.readouterr().out


def test_a_load_stop_exits_3_writes_the_result_and_blocks_every_later_run(monkeypatch, runner, capsys):
    write_approved_ledger(CLUSTER_ID, "P2")
    later = []

    def later_probe(ctx, result):
        later.append(1)

    monkeypatch.setitem(run_probes.SUITE_PROBES, "catalog", (("CT-01", greedy_probe), ("CT-02", later_probe)))
    code = runner.main(monkeypatch, "P2", "catalog")
    out = capsys.readouterr().out
    assert code == 3
    assert "STOPPED by the load guard" in out
    assert later == []
    cap = probe_plan.probe_caps("CT-01")["read"]
    reads = 0
    for sql in runner.statements():
        if sql == "SELECT 1":
            reads = reads + 1
    assert reads == cap, "no statement over the cap reaches the database"
    document = runner.results()[0]
    assert document["probes"][0]["outcome"] == "ERROR"
    assert document["load"]["stopped"] != ""
    ledger = cost_gate.load_ledger()
    assert cost_gate.is_stopped(ledger) is True
    assert runner.main(monkeypatch, "P2", "catalog") == 2
    assert "only the teardown P7 may run" in capsys.readouterr().out


def test_the_teardown_runs_after_a_stop_and_records_a_failure(monkeypatch, runner, capsys):
    ledger = write_approved_ledger(CLUSTER_ID, "P2")
    cost_gate.set_stopped(ledger, "test stop")
    cost_gate.save_ledger(ledger)

    def failing_teardown(ctx, result):
        result.set_invariant("a teardown that cannot remove everything")
        result.failed("leftovers")

    monkeypatch.setitem(run_probes.SUITE_PROBES, "teardown", (("TEARDOWN", failing_teardown),))
    # No P7 approval exists: cleaning up never needs one.
    assert runner.main(monkeypatch, "P7", "teardown") == 1
    assert cost_gate.load_ledger()["cleanup"]["teardown"] == "failed"
    capsys.readouterr()

    def working_teardown(ctx, result):
        result.set_invariant("a teardown that removes everything")
        result.passed("clean")

    monkeypatch.setitem(run_probes.SUITE_PROBES, "teardown", (("TEARDOWN", working_teardown),))
    assert runner.main(monkeypatch, "P7", "teardown") == 0
    assert cost_gate.load_ledger()["cleanup"]["teardown"] == "pass"


def test_the_teardown_runs_without_any_ledger(monkeypatch, runner, capsys):
    monkeypatch.setitem(run_probes.SUITE_PROBES, "teardown", (("TEARDOWN", passing_probe),))
    assert runner.main(monkeypatch, "P7", "teardown") == 0
    assert "without a budget ledger" in capsys.readouterr().out


def test_an_unsaveable_ledger_starts_no_probe(monkeypatch, runner, capsys):
    write_approved_ledger(CLUSTER_ID, "P2")
    ran = []

    def recording_probe(ctx, result):
        ran.append(1)
        passing_probe(ctx, result)

    monkeypatch.setitem(run_probes.SUITE_PROBES, "catalog", (("CT-01", recording_probe),))

    def cannot_save(ledger, path=None):
        raise OSError("disk full")

    monkeypatch.setattr(cost_gate, "save_ledger", cannot_save)
    assert runner.main(monkeypatch, "P2", "catalog") == 2
    assert ran == []
    assert "NOT STARTED CT-01: the budget ledger could not be updated" in capsys.readouterr().out


def test_a_ledger_that_cannot_be_saved_after_the_run_is_reported(monkeypatch, runner, capsys):
    write_approved_ledger(CLUSTER_ID, "P2")
    monkeypatch.setitem(run_probes.SUITE_PROBES, "catalog", (("CT-01", passing_probe),))
    real_save = cost_gate.save_ledger
    saves = []

    def fails_after_the_start_record(ledger, path=None):
        saves.append(1)
        if len(saves) > 1:
            raise OSError("disk full")
        return real_save(ledger, path)

    monkeypatch.setattr(cost_gate, "save_ledger", fails_after_the_start_record)
    assert runner.main(monkeypatch, "P2", "catalog") == 1
    assert "do not start another run" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# The calibration
# ---------------------------------------------------------------------------


def test_the_calibration_stays_under_100_statements_on_one_connection(monkeypatch, runner, sleep_calls, capsys):
    write_approved_ledger(CLUSTER_ID, "P1C")
    assert runner.main(monkeypatch, "P1C", "calibration") == 0
    out = capsys.readouterr().out
    assert "CAL-01: read the DPU" in out
    document = runner.results()[0]
    probe = document["probes"][0]
    assert probe["outcome"] == "RECORDED", probe["note"]
    totals = document["load"]["totals"]
    all_statements = totals["connect"] + totals["read"] + totals["write"] + totals["ddl"] + totals["other"]
    assert all_statements <= probe_plan.CALIBRATION_MAX_STATEMENTS
    assert totals["connect"] == 6
    assert totals["read"] == 30
    assert totals["write"] == 30
    assert document["load"]["stopped"] == ""
    still_open = 0
    for conn in runner.connections:
        if not conn.closed:
            still_open = still_open + 1
    assert still_open == 0
    windows = probe["facts"]["windows"]
    names = []
    for window in windows:
        names.append(window["class"])
    assert names == ["connect", "ddl", "write", "read", "idle"]
    assert 600 in sleep_calls
    ledger = cost_gate.load_ledger()
    assert ledger["calibration"]["state"] == cost_gate.CALIBRATION_RUN
    assert ledger["calibration"]["counts"]["write"] == 30


def test_a_failed_calibration_is_recorded_as_failed(monkeypatch, runner, capsys):
    write_approved_ledger(CLUSTER_ID, "P1C")

    def broken_open(endpoint, root_cert, user, token, autocommit=True, options=None, hostaddr=None, sslmode="verify-full"):
        conn = ScriptConn([("error", "XX000", "scripted failure", False)])
        runner.connections.append(conn)
        return conn

    monkeypatch.setattr(lib, "open_connection", broken_open)
    assert runner.main(monkeypatch, "P1C", "calibration") == 1
    capsys.readouterr()
    ledger = cost_gate.load_ledger()
    assert ledger["calibration"]["state"] == cost_gate.CALIBRATION_FAILED
    reasons = cost_gate.approval_reasons(ledger, "P1", ["SETUP"], [], [], {}, 0.0, 0.0, TEST_TODAY)
    assert len(reasons) > 0


# ---------------------------------------------------------------------------
# The ledger is shared with the operator tool and with other runs
# ---------------------------------------------------------------------------


def test_an_operator_stop_during_a_run_is_kept_and_stops_the_run(monkeypatch, runner, capsys):
    write_approved_ledger(CLUSTER_ID, "P2")
    later = []

    def probe_with_operator_stop(ctx, result):
        passing_probe(ctx, result)
        assert phase_gate.main(["stop", "--reason", "operator pressed stop"]) == 0

    def later_probe(ctx, result):
        later.append(1)

    monkeypatch.setitem(run_probes.SUITE_PROBES, "catalog", (("CT-01", probe_with_operator_stop), ("CT-02", later_probe)))
    assert runner.main(monkeypatch, "P2", "catalog") == 2
    assert later == []
    assert "NOT STARTED CT-02" in capsys.readouterr().out
    ledger = cost_gate.load_ledger()
    assert ledger["stopped"]["reason"] == "operator: operator pressed stop"
    assert ledger["approvals"][0]["executed"] == ["CT-01"]


def test_a_second_runner_is_refused_while_one_is_active(monkeypatch, runner, capsys):
    write_approved_ledger(CLUSTER_ID, "P2")
    held = cost_gate.try_run_lock()
    assert held is not None
    try:
        code = runner.main(monkeypatch, "P2", "catalog")
    finally:
        cost_gate.release_run_lock(held)
    assert_nothing_happened(runner, code, capsys.readouterr().out, "another probe run is active")
    again = cost_gate.try_run_lock()
    assert again is not None
    cost_gate.release_run_lock(again)


def test_a_run_that_dies_still_counts(monkeypatch, runner, capsys):
    write_approved_ledger(CLUSTER_ID, "P2")
    monkeypatch.setitem(run_probes.SUITE_PROBES, "catalog", (("CT-01", passing_probe),))

    def disk_full(config, suite_name, entries, extra=None):
        raise OSError("disk full")

    monkeypatch.setattr(run_probes, "write_results", disk_full)
    with pytest.raises(OSError):
        runner.main(monkeypatch, "P2", "catalog")
    ledger = cost_gate.load_ledger()
    approval = ledger["approvals"][0]
    assert approval["executed"] == ["CT-01"]
    assert approval["pending"]["CT-01"] == probe_plan.probe_caps("CT-01")
    assert len(cost_gate.run_reasons(ledger, "P2", ["CT-01"], TEST_TODAY)) > 0


def test_a_calibration_that_dies_cannot_be_started_again(monkeypatch, runner, capsys):
    ledger = write_approved_ledger(CLUSTER_ID, "P1C")
    cost_gate.record_probe_start(ledger, "P1C", "CAL-01", probe_plan.probe_caps("CAL-01"))
    cost_gate.save_ledger(ledger)
    assert ledger["calibration"]["state"] == cost_gate.CALIBRATION_FAILED
    reasons = cost_gate.approval_reasons(ledger, "P1C", ["CAL-01"], [], [], {}, 0.0, 0.0, TEST_TODAY)
    assert "the calibration failed or did not finish: only the teardown may follow" in reasons


def test_the_long_wait_probes_can_be_approved_when_idle_is_metered(monkeypatch, runner, capsys):
    ledger = make_calibrated_ledger(CLUSTER_ID)
    ledger["calibration"]["idle_metered"] = True
    for name in cost_gate.earlier_phases("P5"):
        ledger["closed_phases"][name] = {"closed_at": "test"}
    cost_gate.save_ledger(ledger)
    base = ["approve", "--phase", "P5", "--t-dpu", "0", "--account-dpu", "0"]
    assert phase_gate.main(base) == 2
    assert phase_gate.main(base + ["--approve-optional", "RV-02,RV-04,RV-08"]) == 0
    approval = cost_gate.find_open_approval(cost_gate.load_ledger(), "P5")
    assert "RV-02" in approval["probe_ids"]
    assert approval["probe_ids"].count("RV-02") == 1
    capsys.readouterr()


def test_a_phase_closed_during_a_run_stops_the_next_probe(monkeypatch, runner, capsys):
    write_approved_ledger(CLUSTER_ID, "P2")
    later = []

    def probe_then_close(ctx, result):
        passing_probe(ctx, result)
        assert phase_gate.main(["close-phase", "--phase", "P2", "--t-dpu", "1", "--account-dpu", "1"]) == 0

    def later_probe(ctx, result):
        later.append(1)

    monkeypatch.setitem(run_probes.SUITE_PROBES, "catalog", (("CT-01", probe_then_close), ("CT-02", later_probe)))
    assert runner.main(monkeypatch, "P2", "catalog") == 2
    assert later == []
    assert "NOT STARTED CT-02" in capsys.readouterr().out
