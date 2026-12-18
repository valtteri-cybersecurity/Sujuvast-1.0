"""The zero-cost gate of plan section 17.16: budget arithmetic, the ledger and the operator tool.

Nothing here reads a clock or a network: the day is passed in, and the ledger lives in the
temporary folder that conftest sets up.
"""

import datetime
import os
import stat

import pytest

import cost_gate
import phase_gate
import probe_plan
from probe_test_fakes import TEST_PRICES
from probe_test_fakes import TEST_TODAY
from probe_test_fakes import make_calibrated_ledger

CLUSTER = "abcdefghijklmnop"
YESTERDAY = TEST_TODAY - datetime.timedelta(days=1)
SMALL_CAPS = {"connect": 10, "read": 100, "write": 50, "ddl": 20, "other": 0}


def approve(ledger, phase, caps=None, day=TEST_TODAY, test_dpu=0.0, account_dpu=0.0):
    """Approve a phase the way phase_gate does: reasons first, then the record."""
    if caps is None:
        caps = SMALL_CAPS
    probe_ids = probe_plan.phase_probe_ids(phase, (probe_plan.STATE_ACTIVE,))
    reasons = cost_gate.approval_reasons(ledger, phase, probe_ids, [], [], caps, test_dpu, account_dpu, day)
    if len(reasons) > 0:
        return reasons
    cost_gate.add_approval(ledger, phase, probe_ids, [], caps, test_dpu, account_dpu, day)
    return []


def has_reason(reasons, text):
    for reason in reasons:
        if text in reason:
            return True
    return False


# ---------------------------------------------------------------------------
# Readings and dates
# ---------------------------------------------------------------------------


def test_parse_dpu_accepts_plain_numbers_only():
    assert cost_gate.parse_dpu("0") == 0.0
    assert cost_gate.parse_dpu("12") == 12.0
    assert cost_gate.parse_dpu(" 0.5 ") == 0.5
    for bad in ("unknown", "", " ", None, "-1", "1e3", "1.2.3", ".", "12 DPU", "1,5", "nan", "inf", "+3"):
        assert cost_gate.parse_dpu(bad) is None, bad


def test_last_day_of_month():
    assert cost_gate.is_last_day_of_month(datetime.date(2026, 12, 31)) is True
    assert cost_gate.is_last_day_of_month(datetime.date(2026, 12, 30)) is False
    assert cost_gate.is_last_day_of_month(datetime.date(2027, 2, 28)) is True
    assert cost_gate.is_last_day_of_month(datetime.date(2028, 2, 28)) is False
    assert cost_gate.is_last_day_of_month(datetime.date(2028, 2, 29)) is True
    assert cost_gate.is_last_day_of_month(TEST_TODAY) is False


# ---------------------------------------------------------------------------
# The limits Q, U0, B, S and the account stop
# ---------------------------------------------------------------------------


def test_budget_formulas():
    assert cost_gate.FREE_QUOTA_DPU == 100000
    assert cost_gate.planning_budget(0) == 40000
    assert cost_gate.hard_stop(0) == 28000
    assert cost_gate.planning_budget(20000) == 32000
    assert cost_gate.hard_stop(20000) == 22400


def test_start_needs_a_readable_u0_of_at_most_20000():
    assert cost_gate.start_reasons(0.0, TEST_TODAY) == []
    assert cost_gate.start_reasons(20000.0, TEST_TODAY) == []
    assert has_reason(cost_gate.start_reasons(None, TEST_TODAY), "could not be read")
    assert has_reason(cost_gate.start_reasons(20000.5, TEST_TODAY), "over 20000")
    assert has_reason(cost_gate.start_reasons(0.0, datetime.date(2026, 12, 31)), "last day of a month")


def test_stop_reasons_for_missing_and_exceeded_readings():
    assert cost_gate.stop_reasons(0.0, 100.0, 100.0) == []
    assert has_reason(cost_gate.stop_reasons(0.0, None, 0.0), "T (DPU of the test cluster) could not be read")
    assert has_reason(cost_gate.stop_reasons(0.0, 0.0, None), "A (DPU of the whole organization) could not be read")
    # T reaches S exactly: stop. One DPU less: go on.
    assert has_reason(cost_gate.stop_reasons(0.0, 28000.0, 0.0), "hard stop")
    assert cost_gate.stop_reasons(0.0, 27999.0, 0.0) == []
    assert has_reason(cost_gate.stop_reasons(0.0, 0.0, 60000.0), "account stop")
    assert cost_gate.stop_reasons(0.0, 0.0, 59999.0) == []
    # S follows U0.
    assert has_reason(cost_gate.stop_reasons(20000.0, 22400.0, 0.0), "hard stop")


def test_planned_dpu_prices_the_other_class_like_the_most_expensive_one():
    prices = cost_gate.class_prices(TEST_PRICES)
    assert prices["other"] == 2.0
    caps = {"connect": 2, "read": 4, "write": 3, "ddl": 1, "other": 5}
    assert cost_gate.planned_dpu(caps, TEST_PRICES) == 2 * 0.5 + 4 * 0.5 + 3 * 1.0 + 1 * 2.0 + 5 * 2.0


# ---------------------------------------------------------------------------
# Approving a phase
# ---------------------------------------------------------------------------


def test_phases_are_approved_in_order_only():
    ledger = make_calibrated_ledger(CLUSTER)
    reasons = approve(ledger, "P2")
    assert has_reason(reasons, "phase P1 is not closed")
    reasons = approve(ledger, "P5")
    for name in ("P1", "P2", "P3", "P4"):
        assert has_reason(reasons, "phase " + name + " is not closed")
    assert approve(ledger, "P1") == []
    assert ledger["approvals"][0]["phase"] == "P1"


def test_no_phase_is_approved_before_the_calibration_is_recorded():
    for state in (cost_gate.CALIBRATION_NONE, cost_gate.CALIBRATION_RUN, cost_gate.CALIBRATION_FAILED):
        ledger = make_calibrated_ledger(CLUSTER)
        ledger["calibration"]["state"] = state
        reasons = approve(ledger, "P1")
        assert has_reason(reasons, "the calibration is not recorded"), state
        assert ledger["approvals"] == []


def test_a_phase_that_does_not_fit_the_doubled_budget_is_refused():
    ledger = make_calibrated_ledger(CLUSTER)
    # 20,000 writes at 1 DPU are 20,000 DPU; doubled they are exactly B = 40,000: allowed.
    fits = {"connect": 0, "read": 0, "write": 20000, "ddl": 0, "other": 0}
    assert approve(ledger, "P1", caps=fits) == []
    ledger = make_calibrated_ledger(CLUSTER)
    too_big = {"connect": 0, "read": 0, "write": 20001, "ddl": 0, "other": 0}
    reasons = approve(ledger, "P1", caps=too_big)
    assert has_reason(reasons, "does not fit the planning budget")
    assert ledger["approvals"] == []


def test_the_budget_is_shared_by_all_phases_and_follows_u0():
    ledger = make_calibrated_ledger(CLUSTER, u0=20000.0)
    # B is 32,000 now. P1 plans 10,000 (doubled 20,000), so 12,000 are left.
    first = {"connect": 0, "read": 0, "write": 10000, "ddl": 0, "other": 0}
    assert approve(ledger, "P1", caps=first) == []
    assert cost_gate.planned_so_far(ledger) == 10000
    ledger["closed_phases"]["P1"] = {"closed_at": "test"}
    second = {"connect": 0, "read": 0, "write": 6001, "ddl": 0, "other": 0}
    assert has_reason(approve(ledger, "P2", caps=second), "does not fit the planning budget")
    second["write"] = 6000
    assert approve(ledger, "P2", caps=second) == []


def test_an_approval_needs_both_readings_and_respects_the_stops():
    ledger = make_calibrated_ledger(CLUSTER)
    assert has_reason(approve(ledger, "P1", test_dpu=None), "T (DPU of the test cluster) could not be read")
    assert has_reason(approve(ledger, "P1", account_dpu=None), "A (DPU of the whole organization) could not be read")
    assert has_reason(approve(ledger, "P1", test_dpu=28000.0), "hard stop")
    assert has_reason(approve(ledger, "P1", account_dpu=60000.0), "account stop")
    assert ledger["approvals"] == []


def test_a_stopped_or_outdated_ledger_approves_nothing_but_the_teardown():
    ledger = make_calibrated_ledger(CLUSTER)
    cost_gate.set_stopped(ledger, "test stop")
    assert has_reason(approve(ledger, "P1"), "the run is stopped")
    assert approve(ledger, "P7") == []
    ledger = make_calibrated_ledger(CLUSTER)
    next_month = datetime.date(2027, 1, 5)
    assert has_reason(approve(ledger, "P1", day=next_month), "a new month needs a new ledger")
    assert has_reason(approve(ledger, "P1", day=datetime.date(2026, 12, 31)), "last day of a month")
    ledger = make_calibrated_ledger(CLUSTER, u0=20001.0)
    assert has_reason(approve(ledger, "P1"), "U0 is over")


def test_one_open_approval_per_phase_and_day():
    ledger = make_calibrated_ledger(CLUSTER)
    assert approve(ledger, "P1") == []
    assert has_reason(approve(ledger, "P1"), "already has an open approval for today")
    ledger["closed_phases"]["P1"] = {"closed_at": "test"}
    assert has_reason(approve(ledger, "P1"), "already closed")


def test_an_approval_of_an_earlier_day_expires_and_its_plan_stays_counted():
    ledger = make_calibrated_ledger(CLUSTER)
    assert approve(ledger, "P1", day=YESTERDAY) == []
    planned_once = cost_gate.planned_so_far(ledger)
    assert planned_once > 0
    assert has_reason(cost_gate.run_reasons(ledger, "P1", ["SETUP"], TEST_TODAY), "approve it again today")
    assert approve(ledger, "P1") == []
    assert ledger["approvals"][0]["state"] == cost_gate.APPROVAL_EXPIRED
    assert cost_gate.planned_so_far(ledger) == 2 * planned_once
    assert cost_gate.run_reasons(ledger, "P1", ["SETUP"], TEST_TODAY) == []


def test_a_metered_idle_connection_needs_a_separate_approval_for_the_long_waits():
    ledger = make_calibrated_ledger(CLUSTER)
    for name in cost_gate.earlier_phases("P5"):
        ledger["closed_phases"][name] = {"closed_at": "test"}
    ledger["calibration"]["idle_metered"] = True
    probe_ids = probe_plan.phase_probe_ids("P5", (probe_plan.STATE_ACTIVE,))
    idle_heavy = list(probe_plan.IDLE_HEAVY_PROBES)
    reasons = cost_gate.approval_reasons(ledger, "P5", probe_ids, [], idle_heavy, SMALL_CAPS, 0.0, 0.0, TEST_TODAY)
    for probe_id in probe_plan.IDLE_HEAVY_PROBES:
        assert has_reason(reasons, probe_id + " needs a separate approval")
    reasons = cost_gate.approval_reasons(ledger, "P5", probe_ids, idle_heavy, idle_heavy, SMALL_CAPS, 0.0, 0.0, TEST_TODAY)
    assert reasons == []


# ---------------------------------------------------------------------------
# What the runner asks
# ---------------------------------------------------------------------------


def test_a_run_needs_an_open_approval_of_today_that_covers_every_probe_once():
    ledger = make_calibrated_ledger(CLUSTER)
    assert has_reason(cost_gate.run_reasons(ledger, "P1", ["SETUP"], TEST_TODAY), "has no open approval")
    assert approve(ledger, "P1") == []
    assert cost_gate.run_reasons(ledger, "P1", ["SETUP", "TLS-01"], TEST_TODAY) == []
    assert has_reason(cost_gate.run_reasons(ledger, "P1", ["RV-02"], TEST_TODAY), "is not part of the approval")
    cost_gate.record_run(ledger, "P1", ["SETUP"], {"ddl": 30}, "")
    assert has_reason(cost_gate.run_reasons(ledger, "P1", ["SETUP"], TEST_TODAY), "already ran under this approval")
    assert cost_gate.run_reasons(ledger, "P1", ["TLS-01"], TEST_TODAY) == []
    assert ledger["approvals"][0]["counts"]["ddl"] == 30


def test_a_load_stop_recorded_by_the_runner_blocks_every_later_run():
    ledger = make_calibrated_ledger(CLUSTER)
    assert approve(ledger, "P1") == []
    cost_gate.record_run(ledger, "P1", ["SETUP"], {"ddl": 100}, "load cap reached in SETUP")
    assert cost_gate.is_stopped(ledger) is True
    assert ledger["approvals"][0]["state"] == cost_gate.APPROVAL_STOPPED
    assert has_reason(cost_gate.run_reasons(ledger, "P1", ["TLS-01"], TEST_TODAY), "the run is stopped")
    assert has_reason(approve(ledger, "P1"), "the run is stopped")


# ---------------------------------------------------------------------------
# Calibration
# ---------------------------------------------------------------------------


def calibration_ledger():
    ledger = cost_gate.new_ledger(0.0, TEST_TODAY, CLUSTER)
    probe_ids = ["CAL-01"]
    caps = probe_plan.approval_caps(probe_ids)
    assert cost_gate.approval_reasons(ledger, "P1C", probe_ids, [], [], caps, 0.0, 0.0, TEST_TODAY) == []
    cost_gate.add_approval(ledger, "P1C", probe_ids, [], caps, 0.0, 0.0, TEST_TODAY)
    cost_gate.record_calibration_run(ledger, {"connect": 6, "read": 30, "write": 30, "ddl": 11}, True)
    return ledger


GOOD_READINGS = {"connect": 3.0, "read": 6.0, "write": 60.0, "ddl": 22.0}


def test_calibration_readings_become_prices_and_close_the_calibration_phase():
    ledger = calibration_ledger()
    reasons = cost_gate.record_calibration_readings(ledger, GOOD_READINGS, 0.0, 91.0, 91.0)
    assert reasons == []
    calibration = ledger["calibration"]
    assert calibration["state"] == cost_gate.CALIBRATION_RECORDED
    average = 91.0 / 77
    # Classes that cost less than the average statement are priced at the average, never lower.
    assert calibration["d"]["connect"] == average
    assert calibration["d"]["read"] == average
    assert calibration["d"]["write"] == 2.0
    assert calibration["d"]["ddl"] == 2.0
    assert calibration["idle_metered"] is False
    assert "P1C" in ledger["closed_phases"]
    assert ledger["approvals"][0]["planned_dpu"] == 91.0
    assert cost_gate.is_stopped(ledger) is False


def test_an_idle_reading_above_zero_marks_idle_as_metered():
    ledger = calibration_ledger()
    assert cost_gate.record_calibration_readings(ledger, GOOD_READINGS, 0.4, 91.4, 91.4) == []
    assert ledger["calibration"]["idle_metered"] is True
    assert ledger["approvals"][0]["planned_dpu"] == 91.4


def test_a_missing_calibration_reading_fails_the_calibration_and_stops_the_run():
    for missing in ("connect", "read", "write", "ddl"):
        ledger = calibration_ledger()
        readings = dict(GOOD_READINGS)
        readings[missing] = None
        reasons = cost_gate.record_calibration_readings(ledger, readings, 0.0, 91.0, 91.0)
        assert has_reason(reasons, "the DPU reading of class " + missing + " is missing")
        assert ledger["calibration"]["state"] == cost_gate.CALIBRATION_FAILED
        assert cost_gate.is_stopped(ledger) is True
        assert "P1C" not in ledger["closed_phases"]
        assert has_reason(approve(ledger, "P1"), "the run is stopped")
    ledger = calibration_ledger()
    reasons = cost_gate.record_calibration_readings(ledger, GOOD_READINGS, None, 91.0, 91.0)
    assert has_reason(reasons, "idle window is missing")
    assert ledger["calibration"]["state"] == cost_gate.CALIBRATION_FAILED
    ledger = calibration_ledger()
    reasons = cost_gate.record_calibration_readings(ledger, GOOD_READINGS, 0.0, None, 91.0)
    assert has_reason(reasons, "T (DPU of the test cluster) could not be read")
    assert cost_gate.is_stopped(ledger) is True


def test_invisible_dpu_metrics_fail_the_calibration():
    ledger = calibration_ledger()
    zero = {"connect": 0.0, "read": 0.0, "write": 0.0, "ddl": 0.0}
    reasons = cost_gate.record_calibration_readings(ledger, zero, 0.0, 0.0, 0.0)
    assert has_reason(reasons, "cannot be metered for free")
    assert ledger["calibration"]["state"] == cost_gate.CALIBRATION_FAILED
    assert cost_gate.is_stopped(ledger) is True
    assert ledger["calibration"]["d"] == {}


def test_readings_are_refused_when_the_calibration_probe_did_not_succeed():
    ledger = cost_gate.new_ledger(0.0, TEST_TODAY, CLUSTER)
    reasons = cost_gate.record_calibration_readings(ledger, GOOD_READINGS, 0.0, 91.0, 91.0)
    assert has_reason(reasons, "has not run successfully")
    assert ledger["calibration"]["state"] == cost_gate.CALIBRATION_NONE
    cost_gate.record_calibration_run(ledger, {"connect": 6}, False)
    assert ledger["calibration"]["state"] == cost_gate.CALIBRATION_FAILED
    reasons = cost_gate.record_calibration_readings(ledger, GOOD_READINGS, 0.0, 91.0, 91.0)
    assert has_reason(reasons, "has not run successfully")
    assert ledger["calibration"]["d"] == {}


def test_the_calibration_cannot_be_approved_twice():
    ledger = calibration_ledger()
    reasons = cost_gate.approval_reasons(ledger, "P1C", ["CAL-01"], [], [], {}, 0.0, 0.0, YESTERDAY)
    assert has_reason(reasons, "the calibration has already run")


# ---------------------------------------------------------------------------
# Closing a phase
# ---------------------------------------------------------------------------


def started_p1_ledger(counts):
    ledger = make_calibrated_ledger(CLUSTER)
    assert approve(ledger, "P1", test_dpu=10.0) == []
    cost_gate.record_run(ledger, "P1", ["SETUP"], counts, "")
    return ledger


def test_close_phase_records_measured_and_expected_use():
    ledger = started_p1_ledger({"write": 100})
    status, reasons = cost_gate.close_phase(ledger, "P1", 60.0, 60.0)
    assert status == cost_gate.CLOSE_DONE
    assert reasons == []
    closed = ledger["closed_phases"]["P1"]
    assert closed["measured_dpu"] == 50.0
    assert closed["expected_dpu"] == 100.0
    assert cost_gate.is_stopped(ledger) is False


def test_close_phase_stops_on_a_spike_over_ten_times_the_expected_use():
    ledger = started_p1_ledger({"write": 100})
    status, reasons = cost_gate.close_phase(ledger, "P1", 1010.0, 1010.0)
    assert status == cost_gate.CLOSE_DONE, "exactly ten times is not over ten times"
    ledger = started_p1_ledger({"write": 100})
    status, reasons = cost_gate.close_phase(ledger, "P1", 1011.0, 1011.0)
    assert status == cost_gate.CLOSE_STOPPED
    assert has_reason(reasons, "more than 10 times the expected")
    assert cost_gate.is_stopped(ledger) is True


def test_close_phase_stops_on_a_missing_reading_or_a_reached_limit():
    cases = (
        (None, 0.0, "T (DPU of the test cluster) could not be read"),
        (20.0, None, "A (DPU of the whole organization) could not be read"),
        (28000.0, 0.0, "hard stop"),
        (20.0, 60000.0, "account stop"),
        (5.0, 0.0, "lower than T before"),
    )
    for test_dpu, account_dpu, text in cases:
        ledger = started_p1_ledger({"write": 100000})
        status, reasons = cost_gate.close_phase(ledger, "P1", test_dpu, account_dpu)
        assert status == cost_gate.CLOSE_STOPPED, text
        assert has_reason(reasons, text)
        assert cost_gate.is_stopped(ledger) is True
        assert has_reason(approve(ledger, "P2"), "the run is stopped")


def test_close_phase_refuses_what_was_never_approved():
    ledger = make_calibrated_ledger(CLUSTER)
    status, reasons = cost_gate.close_phase(ledger, "P1", 0.0, 0.0)
    assert status == cost_gate.CLOSE_REFUSED
    assert "P1" not in ledger["closed_phases"]
    status, reasons = cost_gate.close_phase(ledger, "P1C", 0.0, 0.0)
    assert status == cost_gate.CLOSE_REFUSED
    status, reasons = cost_gate.close_phase(ledger, "P6", 0.0, 0.0)
    assert status == cost_gate.CLOSE_REFUSED


# ---------------------------------------------------------------------------
# Cleanup
# ---------------------------------------------------------------------------


def test_a_failed_teardown_blocks_every_probe_until_it_passes():
    ledger = make_calibrated_ledger(CLUSTER)
    assert approve(ledger, "P1") == []
    cost_gate.record_teardown(ledger, False)
    assert has_reason(cost_gate.run_reasons(ledger, "P1", ["SETUP"], TEST_TODAY), "the teardown failed")
    ledger["closed_phases"]["P1"] = {"closed_at": "test"}
    assert has_reason(approve(ledger, "P2"), "the teardown failed")
    # The teardown itself is never blocked.
    assert approve(ledger, "P7") == []
    cost_gate.record_teardown(ledger, True)
    assert approve(ledger, "P2") == []


def test_a_deleted_cluster_runs_nothing():
    ledger = make_calibrated_ledger(CLUSTER)
    ledger["cleanup"]["cluster_deleted"] = True
    assert has_reason(approve(ledger, "P1"), "recorded as deleted")


# ---------------------------------------------------------------------------
# Ledger file
# ---------------------------------------------------------------------------


def test_the_ledger_file_is_owner_only_and_round_trips():
    ledger = make_calibrated_ledger(CLUSTER)
    path = cost_gate.save_ledger(ledger)
    assert path == cost_gate.ledger_path()
    mode = stat.S_IMODE(os.stat(path).st_mode)
    assert mode == 0o600
    assert cost_gate.load_ledger() == ledger
    assert not os.path.exists(path + ".tmp")


def test_a_missing_or_damaged_ledger_is_an_error():
    with pytest.raises(cost_gate.GateError):
        cost_gate.load_ledger()
    path = cost_gate.ledger_path()
    os.makedirs(os.path.dirname(path))
    for text in ("", "not json", "[]", '{"version": 99}', '{"version": 1, "month": "2026-12"}'):
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        with pytest.raises(cost_gate.GateError):
            cost_gate.load_ledger()


# ---------------------------------------------------------------------------
# The operator tool
# ---------------------------------------------------------------------------


def gate(arguments):
    return phase_gate.main(arguments)


def test_init_refuses_an_unreadable_or_too_high_u0_and_writes_nothing(capsys):
    for value in ("unknown", "", "-5", "20000.1", "1e9"):
        assert gate(["init", "--cluster-id", CLUSTER, "--u0-dpu", value]) == 2, value
        assert not os.path.exists(cost_gate.ledger_path())
    out = capsys.readouterr().out
    assert "REFUSED: U0 (organization DPU use before the tests) could not be read" in out
    assert "REFUSED: U0 is over 20000 DPU" in out


def test_init_refuses_on_the_last_day_of_a_month(monkeypatch, capsys):
    def last_day():
        return datetime.date(2026, 12, 31)

    monkeypatch.setattr(cost_gate, "utc_today", last_day)
    assert gate(["init", "--cluster-id", CLUSTER, "--u0-dpu", "0"]) == 2
    assert "last day of a month" in capsys.readouterr().out
    assert not os.path.exists(cost_gate.ledger_path())


def test_init_never_overwrites_the_ledger_of_this_month(capsys):
    assert gate(["init", "--cluster-id", CLUSTER, "--u0-dpu", "1500"]) == 0
    assert gate(["init", "--cluster-id", CLUSTER, "--u0-dpu", "0"]) == 2
    assert "never overwritten" in capsys.readouterr().out
    assert cost_gate.load_ledger()["u0_dpu"] == 1500.0


def test_init_refuses_a_cluster_id_with_other_characters(capsys):
    for value in ("ABC", "a b", "a;b", "../x", ""):
        assert gate(["init", "--cluster-id", value, "--u0-dpu", "0"]) == 2, value
    capsys.readouterr()
    assert not os.path.exists(cost_gate.ledger_path())


def test_the_whole_flow_of_the_operator_tool(capsys):
    assert gate(["init", "--cluster-id", CLUSTER, "--u0-dpu", "0"]) == 0
    # P1 cannot be approved before the calibration.
    assert gate(["approve", "--phase", "P1", "--t-dpu", "0", "--account-dpu", "0"]) == 2
    assert gate(["approve", "--phase", "P1C", "--t-dpu", "0", "--account-dpu", "0"]) == 0
    # The readings cannot be recorded before the calibration probe ran.
    arguments = [
        "record-calibration", "--t-dpu", "91", "--account-dpu", "91", "--connect-dpu", "3",
        "--read-dpu", "6", "--write-dpu", "60", "--ddl-dpu", "22", "--idle-dpu", "0",
    ]
    assert gate(arguments) == 2
    ledger = cost_gate.load_ledger()
    cost_gate.record_calibration_run(ledger, {"connect": 6, "read": 30, "write": 30, "ddl": 11}, True)
    cost_gate.save_ledger(ledger)
    assert gate(arguments) == 0
    assert gate(["approve", "--phase", "P2", "--t-dpu", "91", "--account-dpu", "91"]) == 2
    assert gate(["approve", "--phase", "P1", "--t-dpu", "91", "--account-dpu", "91"]) == 0
    ledger = cost_gate.load_ledger()
    approval = cost_gate.find_open_approval(ledger, "P1")
    assert approval["probe_ids"] == ["SETUP", "TLS-01", "TT-01"]
    assert approval["caps"] == probe_plan.approval_caps(["SETUP", "TLS-01", "TT-01"])
    assert approval["planned_dpu"] > 0
    assert gate(["close-phase", "--phase", "P1", "--t-dpu", "120", "--account-dpu", "120"]) == 0
    assert gate(["status"]) == 0
    out = capsys.readouterr().out
    assert "closed phases: P1C, P1" in out


def test_approve_refuses_removed_and_unapproved_optional_probes(capsys):
    ledger = make_calibrated_ledger(CLUSTER)
    for name in cost_gate.earlier_phases("P5"):
        ledger["closed_phases"][name] = {"closed_at": "test"}
    cost_gate.save_ledger(ledger)
    base = ["approve", "--phase", "P5", "--t-dpu", "0", "--account-dpu", "0"]
    for probe_id in ("RV-11", "LM-01", "TT-02", "AU-01"):
        assert gate(base + ["--probe-ids", probe_id]) == 2, probe_id
    out = capsys.readouterr().out
    assert "RV-11 is removed from the active plan" in out
    assert gate(base + ["--probe-ids", "RV-07"]) == 2
    assert gate(base + ["--probe-ids", "RV-01M"]) == 2
    assert gate(base + ["--probe-ids", "DF-01"]) == 2
    assert gate(base + ["--approve-optional", "RV-02"]) == 2
    assert cost_gate.load_ledger()["approvals"] == []
    capsys.readouterr()
    # The default selection leaves the OPTIONAL and GATED probes out.
    assert gate(base) == 0
    approval = cost_gate.find_open_approval(cost_gate.load_ledger(), "P5")
    assert "RV-07" not in approval["probe_ids"]
    assert "RV-01M" not in approval["probe_ids"]
    assert "RV-02" in approval["probe_ids"]


def test_approve_records_a_separately_approved_optional_probe(capsys):
    ledger = make_calibrated_ledger(CLUSTER)
    for name in cost_gate.earlier_phases("P5"):
        ledger["closed_phases"][name] = {"closed_at": "test"}
    cost_gate.save_ledger(ledger)
    code = gate(["approve", "--phase", "P5", "--t-dpu", "0", "--account-dpu", "0", "--approve-optional", "RV-07"])
    assert code == 0
    approval = cost_gate.find_open_approval(cost_gate.load_ledger(), "P5")
    assert approval["optional_ids"] == ["RV-07"]
    assert "RV-07" in approval["probe_ids"]
    assert "RV-01M" not in approval["probe_ids"]


def test_unknown_readings_refuse_an_approval_and_stop_a_closing(capsys):
    ledger = make_calibrated_ledger(CLUSTER)
    cost_gate.save_ledger(ledger)
    assert gate(["approve", "--phase", "P1", "--t-dpu", "unknown", "--account-dpu", "0"]) == 2
    assert gate(["approve", "--phase", "P1", "--t-dpu", "0", "--account-dpu", "unknown"]) == 2
    assert cost_gate.load_ledger()["approvals"] == []
    assert gate(["approve", "--phase", "P1", "--t-dpu", "0", "--account-dpu", "0"]) == 0
    assert gate(["close-phase", "--phase", "P1", "--t-dpu", "unknown", "--account-dpu", "0"]) == 3
    out = capsys.readouterr().out
    assert "STOPPED: T (DPU of the test cluster) could not be read" in out
    assert cost_gate.is_stopped(cost_gate.load_ledger()) is True
    assert gate(["approve", "--phase", "P2", "--t-dpu", "0", "--account-dpu", "0"]) == 2
    assert gate(["approve", "--phase", "P7", "--t-dpu", "unknown", "--account-dpu", "unknown"]) == 0


def test_a_failed_calibration_stops_the_run_in_the_operator_tool(capsys):
    assert gate(["init", "--cluster-id", CLUSTER, "--u0-dpu", "0"]) == 0
    assert gate(["approve", "--phase", "P1C", "--t-dpu", "0", "--account-dpu", "0"]) == 0
    ledger = cost_gate.load_ledger()
    cost_gate.record_calibration_run(ledger, {"connect": 6, "read": 30, "write": 30, "ddl": 11}, True)
    cost_gate.save_ledger(ledger)
    arguments = [
        "record-calibration", "--t-dpu", "0", "--account-dpu", "0", "--connect-dpu", "unknown",
        "--read-dpu", "0", "--write-dpu", "0", "--ddl-dpu", "0", "--idle-dpu", "0",
    ]
    assert gate(arguments) == 3
    out = capsys.readouterr().out
    assert "STOPPED: the DPU reading of class connect is missing" in out
    assert "delete the cluster" in out
    ledger = cost_gate.load_ledger()
    assert ledger["calibration"]["state"] == cost_gate.CALIBRATION_FAILED
    assert gate(["approve", "--phase", "P1", "--t-dpu", "0", "--account-dpu", "0"]) == 2


def test_the_operator_stop_and_the_cleanup_record(capsys):
    cost_gate.save_ledger(make_calibrated_ledger(CLUSTER))
    assert gate(["stop", "--reason", "bad; rm -rf $HOME"]) == 2
    assert cost_gate.is_stopped(cost_gate.load_ledger()) is False
    assert gate(["stop", "--reason", "DPU metrics not visible in 30 minutes"]) == 0
    ledger = cost_gate.load_ledger()
    assert ledger["stopped"]["reason"] == "operator: DPU metrics not visible in 30 minutes"
    assert gate(["approve", "--phase", "P1", "--t-dpu", "0", "--account-dpu", "0"]) == 2
    assert gate(["record-cleanup", "--cluster-deleted"]) == 0
    assert cost_gate.load_ledger()["cleanup"]["cluster_deleted"] is True
    capsys.readouterr()


def test_every_command_except_init_needs_a_ledger(capsys):
    assert gate(["status"]) == 2
    assert gate(["approve", "--phase", "P1C", "--t-dpu", "0", "--account-dpu", "0"]) == 2
    assert gate(["close-phase", "--phase", "P1", "--t-dpu", "0", "--account-dpu", "0"]) == 2
    assert gate(["stop", "--reason", "x"]) == 2
    assert "run phase_gate.py init first" in capsys.readouterr().out


def test_a_dead_run_is_priced_at_its_caps_when_the_phase_is_closed():
    ledger = make_calibrated_ledger(CLUSTER)
    assert approve(ledger, "P1", test_dpu=0.0) == []
    caps = probe_plan.probe_caps("SETUP")
    cost_gate.record_probe_start(ledger, "P1", "SETUP", caps)
    status, reasons = cost_gate.close_phase(ledger, "P1", 50.0, 50.0)
    assert status == cost_gate.CLOSE_DONE, reasons
    assert ledger["closed_phases"]["P1"]["expected_dpu"] == cost_gate.planned_dpu(caps, TEST_PRICES)


def test_a_failed_calibration_run_stops_everything():
    ledger = cost_gate.new_ledger(0.0, TEST_TODAY, CLUSTER)
    cost_gate.record_calibration_run(ledger, {"connect": 1}, False)
    assert cost_gate.is_stopped(ledger) is True
