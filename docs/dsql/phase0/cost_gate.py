"""Zero-cost gate of the DSQL phase 0 probes (plan section 17.16).

Arithmetic and a small JSON ledger. No AWS call, no network, no database: every usage
number is read by the operator from a free AWS console page and typed in.

Four quantities are kept apart and never mixed:

- A        DPU used by the whole AWS organization this month (the billed quantity).
- T        DPU used by the test cluster alone (the controlled quantity).
- planned  what the gate has priced: statement caps x calibrated DPU per statement.
- measured what the operator read after a phase.

Limits (Q = 100,000 DPU free per month, shared by the whole organization):

- start rule     U0 is readable and U0 <= 20,000
- B              0.4 x (Q - U0), the planning budget; every estimate is doubled against it
- S              0.7 x B, the hard stop for measured T
- account stop   A >= 60,000

AWS has no hard spending cap and usage data arrives late. These gates lower the risk of a
charge; they cannot guarantee zero cost.
"""

import contextlib
import datetime
import fcntl
import json
import os

FREE_QUOTA_DPU = 100000
U0_MAX_DPU = 20000
ACCOUNT_STOP_DPU = 60000
ESTIMATE_FACTOR = 2
SPIKE_FACTOR = 10
METRIC_WAIT_MINUTES = 30

PHASE_ORDER = ("P1C", "P1", "P2", "P3", "P4", "P5", "P7")
CALIBRATION_PHASE = "P1C"
TEARDOWN_PHASE = "P7"
CALIBRATED_CLASSES = ("connect", "read", "write", "ddl")
STATEMENT_CLASSES = ("connect", "read", "write", "ddl", "other")

LEDGER_VERSION = 1
LEDGER_NAME = "budget-ledger.json"
LEDGER_LOCK_NAME = "ledger.lock"
RUN_LOCK_NAME = "run.lock"
HERE = os.path.dirname(os.path.abspath(__file__))
# The ledger lives beside the results, in a folder that git ignores. Tests replace this path.
STATE_ROOT = os.path.realpath(os.path.join(HERE, "state"))

CALIBRATION_NONE = "none"
CALIBRATION_RUN = "run"
CALIBRATION_RECORDED = "recorded"
CALIBRATION_FAILED = "failed"

APPROVAL_APPROVED = "approved"
APPROVAL_STARTED = "started"
APPROVAL_FINISHED = "finished"
APPROVAL_STOPPED = "stopped"
APPROVAL_EXPIRED = "expired"

CLOSE_DONE = "closed"
CLOSE_REFUSED = "refused"
CLOSE_STOPPED = "stopped"

NUMBER_CHARACTERS = "0123456789."


class GateError(Exception):
    """The ledger cannot be used (missing, damaged, wrong version). The text has no secret."""


# ---------------------------------------------------------------------------
# Numbers and dates
# ---------------------------------------------------------------------------


def parse_dpu(text):
    """Return a DPU reading as a number, or None when the text is not a plain reading.

    Only digits with at most one decimal point count. "unknown", an empty text, a negative
    number or an exponent is not a reading: a value that cannot be read must stop the run.
    """
    if text is None:
        return None
    cleaned = str(text).strip()
    if cleaned == "":
        return None
    dots = 0
    digits = 0
    for character in cleaned:
        if character not in NUMBER_CHARACTERS:
            return None
        if character == ".":
            dots = dots + 1
        else:
            digits = digits + 1
    if dots > 1 or digits == 0:
        return None
    return float(cleaned)


def month_text(day):
    """Return YYYY-MM of a date."""
    return "%04d-%02d" % (day.year, day.month)


def is_last_day_of_month(day):
    """True on the last calendar day of a month (no run may straddle the quota reset)."""
    next_day = day + datetime.timedelta(days=1)
    return next_day.month != day.month


def utc_today():
    return datetime.datetime.now(datetime.timezone.utc).date()


def utc_now_text():
    now = datetime.datetime.now(datetime.timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# The limits of section 17.16
# ---------------------------------------------------------------------------


def planning_budget(u0):
    """B = 0.4 x (Q - U0)."""
    return (FREE_QUOTA_DPU - u0) * 4 / 10.0


def hard_stop(u0):
    """S = 0.7 x B, the limit for the measured DPU of the test cluster."""
    return planning_budget(u0) * 7 / 10.0


def start_reasons(u0, day):
    """Return why the tests may not start at all (an empty list means they may)."""
    reasons = []
    if u0 is None:
        reasons.append("U0 (organization DPU use before the tests) could not be read")
    elif u0 > U0_MAX_DPU:
        reasons.append("U0 is over " + str(U0_MAX_DPU) + " DPU: the tests do not start this month")
    if is_last_day_of_month(day):
        reasons.append("no run on the last day of a month")
    return reasons


def stop_reasons(u0, test_dpu, account_dpu):
    """Return why the run must stop and the cluster be deleted (an empty list means go on)."""
    reasons = []
    if test_dpu is None:
        reasons.append("T (DPU of the test cluster) could not be read")
    elif test_dpu >= hard_stop(u0):
        reasons.append("measured T has reached the hard stop S = " + str(hard_stop(u0)) + " DPU")
    if account_dpu is None:
        reasons.append("A (DPU of the whole organization) could not be read")
    elif account_dpu >= ACCOUNT_STOP_DPU:
        reasons.append("A has reached the account stop of " + str(ACCOUNT_STOP_DPU) + " DPU")
    return reasons


def class_prices(d):
    """Return the DPU price per statement for every statement class.

    `d` holds the calibrated classes. A statement of class "other" is priced like the most
    expensive calibrated class.
    """
    prices = {}
    highest = 0.0
    for name in CALIBRATED_CLASSES:
        value = float(d[name])
        prices[name] = value
        if value > highest:
            highest = value
    prices["other"] = highest
    return prices


def planned_dpu(caps, d):
    """Return the planned DPU of a run: statement caps times the calibrated price (not doubled)."""
    prices = class_prices(d)
    total = 0.0
    for name in STATEMENT_CLASSES:
        total = total + float(caps.get(name, 0)) * prices[name]
    return total


def expected_dpu(counts, d):
    """Return the DPU that the counted statements should have cost."""
    return planned_dpu(counts, d)


# ---------------------------------------------------------------------------
# Ledger file
# ---------------------------------------------------------------------------


def ledger_path():
    return os.path.join(STATE_ROOT, LEDGER_NAME)


def new_ledger(u0, day, cluster_id):
    return {
        "version": LEDGER_VERSION,
        "month": month_text(day),
        "cluster_id": cluster_id,
        "u0_dpu": float(u0),
        "u0_read_at": utc_now_text(),
        "calibration": {"state": CALIBRATION_NONE, "counts": {}, "d": {}, "idle_metered": False},
        "approvals": [],
        "closed_phases": {},
        "stopped": {"reason": "", "at": ""},
        "cleanup": {"teardown": "none", "cluster_deleted": False},
    }


def load_ledger(path=None):
    """Read the ledger. Raises GateError when it is missing or cannot be trusted."""
    if path is None:
        path = ledger_path()
    if not os.path.isfile(path):
        raise GateError("the budget ledger does not exist: run phase_gate.py init first")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            ledger = json.load(handle)
    except (OSError, ValueError):
        raise GateError("the budget ledger cannot be read") from None
    if not isinstance(ledger, dict) or ledger.get("version") != LEDGER_VERSION:
        raise GateError("the budget ledger has an unknown format")
    for key in ("month", "u0_dpu", "calibration", "approvals", "closed_phases", "stopped", "cleanup"):
        if key not in ledger:
            raise GateError("the budget ledger is incomplete: " + key + " is missing")
    return ledger


def save_ledger(ledger, path=None):
    """Write the ledger with owner-only rights, through a temporary file."""
    if path is None:
        path = ledger_path()
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    temporary = path + ".tmp"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(ledger, indent=2, sort_keys=True))
        handle.write("\n")
    os.replace(temporary, path)
    return path


# ---------------------------------------------------------------------------
# Locks: one probe run at a time, and no ledger change may overwrite another one
# ---------------------------------------------------------------------------


def open_lock_file(name):
    os.makedirs(STATE_ROOT, exist_ok=True)
    return os.open(os.path.join(STATE_ROOT, name), os.O_RDWR | os.O_CREAT, 0o600)


@contextlib.contextmanager
def ledger_lock():
    """Hold this while the ledger is read, changed and saved."""
    descriptor = open_lock_file(LEDGER_LOCK_NAME)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def try_run_lock():
    """Return the descriptor of the run lock, or None when another run holds it.

    The operating system releases the lock when the process ends, so it never goes stale.
    """
    descriptor = open_lock_file(RUN_LOCK_NAME)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(descriptor)
        return None
    return descriptor


def release_run_lock(descriptor):
    os.close(descriptor)


# ---------------------------------------------------------------------------
# Ledger questions
# ---------------------------------------------------------------------------


def is_stopped(ledger):
    return ledger["stopped"]["reason"] != ""


def set_stopped(ledger, reason):
    """Record a stop. The first reason is kept."""
    if ledger["stopped"]["reason"] == "":
        ledger["stopped"]["reason"] = reason
        ledger["stopped"]["at"] = utc_now_text()


def planned_so_far(ledger):
    """Return the summed planned DPU of every approval of this ledger (not doubled)."""
    total = 0.0
    for approval in ledger["approvals"]:
        total = total + float(approval.get("planned_dpu", 0.0))
    return total


def find_open_approval(ledger, phase):
    """Return the newest approval of a phase that has not finished, or None."""
    found = None
    for approval in ledger["approvals"]:
        if approval["phase"] != phase:
            continue
        if approval["state"] == APPROVAL_APPROVED or approval["state"] == APPROVAL_STARTED:
            found = approval
    return found


def unfinished_approvals(ledger):
    """Return the phases that have an approval which was not closed."""
    phases = []
    for approval in ledger["approvals"]:
        if approval["phase"] in ledger["closed_phases"]:
            continue
        if approval["phase"] not in phases:
            phases.append(approval["phase"])
    return phases


def earlier_phases(phase):
    names = []
    for name in PHASE_ORDER:
        if name == phase:
            break
        names.append(name)
    return names


def common_reasons(ledger, day):
    """Reasons that block every phase except the teardown."""
    reasons = []
    if is_stopped(ledger):
        reasons.append("the run is stopped (" + ledger["stopped"]["reason"] + "): only the teardown P7 may run")
    if ledger["month"] != month_text(day):
        reasons.append("the ledger is for " + ledger["month"] + ": a new month needs a new ledger with a fresh U0")
    for reason in start_reasons(ledger["u0_dpu"], day):
        reasons.append(reason)
    if ledger["cleanup"]["cluster_deleted"]:
        reasons.append("the cluster of this ledger is recorded as deleted: nothing may run against it")
    elif ledger["cleanup"]["teardown"] == "failed":
        reasons.append("the teardown failed: run it again or delete the cluster; no probe may run")
    return reasons


def approval_reasons(ledger, phase, probe_ids, optional_ids, idle_heavy_ids, caps, test_dpu, account_dpu, day):
    """Return why a phase may NOT be approved now (an empty list means it may).

    probe_ids: the probes the approval would cover. optional_ids: the OPTIONAL or GATED
    probes that the user approved separately. idle_heavy_ids: probes of the selection with
    long idle waits. caps: the summed statement caps of probe_ids. test_dpu, account_dpu:
    the readings T and A (None when a reading is missing).
    """
    reasons = []
    if phase not in PHASE_ORDER:
        return ["unknown phase " + str(phase)]
    if phase == TEARDOWN_PHASE:
        # The teardown is never blocked by a budget: cleaning up must always be possible.
        return reasons
    for reason in common_reasons(ledger, day):
        reasons.append(reason)
    for reason in stop_reasons(ledger["u0_dpu"], test_dpu, account_dpu):
        reasons.append(reason)
    if len(probe_ids) == 0:
        reasons.append("no probe is selected")
    for name in earlier_phases(phase):
        if name not in ledger["closed_phases"]:
            reasons.append("phase " + name + " is not closed: the order is " + ", ".join(PHASE_ORDER))
    if phase in ledger["closed_phases"]:
        reasons.append("phase " + phase + " is already closed")
    open_approval = find_open_approval(ledger, phase)
    if open_approval is not None and open_approval["approved_on"] == day.isoformat():
        reasons.append("phase " + phase + " already has an open approval for today")
    calibration = ledger["calibration"]
    if phase == CALIBRATION_PHASE:
        if calibration["state"] == CALIBRATION_RUN or calibration["state"] == CALIBRATION_RECORDED:
            reasons.append("the calibration has already run: record its DPU readings")
        elif calibration["state"] == CALIBRATION_FAILED:
            reasons.append("the calibration failed or did not finish: only the teardown may follow")
        return reasons
    if calibration["state"] != CALIBRATION_RECORDED:
        reasons.append("the calibration is not recorded (state " + calibration["state"] + "): no DPU price is known")
        return reasons
    if calibration.get("idle_metered"):
        for probe_id in idle_heavy_ids:
            if probe_id not in optional_ids:
                reasons.append("an idle connection is metered: " + probe_id + " needs a separate approval")
    budget = planning_budget(ledger["u0_dpu"])
    wanted = planned_dpu(caps, calibration["d"]) * ESTIMATE_FACTOR
    left = budget - planned_so_far(ledger) * ESTIMATE_FACTOR
    if wanted > left:
        reasons.append(
            "the phase does not fit the planning budget: it needs " + str(round(wanted, 1))
            + " DPU (doubled estimate) and " + str(round(left, 1)) + " DPU are left of B = " + str(budget)
        )
    return reasons


def add_approval(ledger, phase, probe_ids, optional_ids, caps, test_dpu, account_dpu, day):
    """Append an approval record. Call only after approval_reasons returned nothing.

    An open approval of an earlier day expires. Its planned DPU stays in the sum, so the
    budget is never counted too low.
    """
    for older in ledger["approvals"]:
        if older["phase"] == phase:
            if older["state"] == APPROVAL_APPROVED or older["state"] == APPROVAL_STARTED:
                older["state"] = APPROVAL_EXPIRED
    planned = 0.0
    if phase != CALIBRATION_PHASE and phase != TEARDOWN_PHASE:
        planned = planned_dpu(caps, ledger["calibration"]["d"])
    approval = {
        "phase": phase,
        "probe_ids": list(probe_ids),
        "optional_ids": list(optional_ids),
        "caps": dict(caps),
        "planned_dpu": planned,
        "approved_on": day.isoformat(),
        "approved_at": utc_now_text(),
        "t_dpu_before": test_dpu,
        "a_dpu_before": account_dpu,
        "state": APPROVAL_APPROVED,
        "executed": [],
        "counts": {},
        "stop": "",
    }
    ledger["approvals"].append(approval)
    return approval


def run_reasons(ledger, phase, probe_ids, day):
    """Return why the runner may NOT run these probes now (an empty list means it may)."""
    reasons = []
    if phase not in PHASE_ORDER:
        return ["unknown phase " + str(phase)]
    if phase != TEARDOWN_PHASE:
        for reason in common_reasons(ledger, day):
            reasons.append(reason)
    approval = find_open_approval(ledger, phase)
    if approval is None:
        reasons.append("phase " + phase + " has no open approval: run phase_gate.py approve --phase " + phase)
        return reasons
    if approval["approved_on"] != day.isoformat():
        reasons.append("the approval of phase " + phase + " is from " + approval["approved_on"] + ": approve it again today")
    for probe_id in probe_ids:
        if probe_id not in approval["probe_ids"]:
            reasons.append("probe " + probe_id + " is not part of the approval of phase " + phase)
        elif probe_id in approval["executed"]:
            reasons.append("probe " + probe_id + " already ran under this approval: a new run needs a new approval")
    return reasons


def record_probe_start(ledger, phase, probe_id, caps):
    """Write down that a probe is about to run, before it runs.

    A run that dies (kill, crash, full disk) then still counts: the probe cannot be repeated
    under the same approval and close_phase prices it at its caps.
    """
    approval = find_open_approval(ledger, phase)
    if approval is None:
        return
    if probe_id not in approval["executed"]:
        approval["executed"].append(probe_id)
    approval.setdefault("pending", {})[probe_id] = dict(caps)
    approval["state"] = APPROVAL_STARTED
    if phase == CALIBRATION_PHASE:
        # Until record_calibration_run says otherwise, the calibration did not finish.
        ledger["calibration"]["state"] = CALIBRATION_FAILED


def record_run(ledger, phase, executed_ids, counts, stop_reason):
    """Write what a run did into the open approval of the phase."""
    approval = find_open_approval(ledger, phase)
    if approval is None:
        return
    for probe_id in executed_ids:
        if probe_id not in approval["executed"]:
            approval["executed"].append(probe_id)
        approval.get("pending", {}).pop(probe_id, None)
    for name in STATEMENT_CLASSES:
        approval["counts"][name] = approval["counts"].get(name, 0) + int(counts.get(name, 0))
    approval["state"] = APPROVAL_STARTED
    if stop_reason != "":
        approval["state"] = APPROVAL_STOPPED
        approval["stop"] = stop_reason
        set_stopped(ledger, stop_reason)


def record_calibration_run(ledger, counts, succeeded):
    """The runner calls this after CAL-01: the statement counts are the divisor of the prices."""
    calibration = ledger["calibration"]
    calibration["counts"] = {}
    for name in STATEMENT_CLASSES:
        calibration["counts"][name] = int(counts.get(name, 0))
    calibration["ran_at"] = utc_now_text()
    if succeeded:
        calibration["state"] = CALIBRATION_RUN
    else:
        calibration["state"] = CALIBRATION_FAILED
        set_stopped(ledger, "the calibration probe did not succeed")


def record_calibration_readings(ledger, class_dpu, idle_dpu, test_dpu, account_dpu):
    """Turn the operator's DPU readings per statement class into prices.

    class_dpu maps every calibrated class to the DPU read for its time window (None when a
    reading is missing). Returns the list of reasons why the calibration failed; an empty
    list means the prices are recorded and phase P1C is closed.
    """
    calibration = ledger["calibration"]
    reasons = []
    if calibration["state"] != CALIBRATION_RUN:
        return ["the calibration probe has not run successfully (state " + calibration["state"] + ")"]
    total_dpu = 0.0
    total_statements = 0
    for name in CALIBRATED_CLASSES:
        reading = class_dpu.get(name)
        count = int(calibration["counts"].get(name, 0))
        if reading is None:
            reasons.append("the DPU reading of class " + name + " is missing")
            continue
        if count <= 0:
            reasons.append("the calibration ran no statement of class " + name)
            continue
        total_dpu = total_dpu + reading
        total_statements = total_statements + count
    if idle_dpu is None:
        reasons.append("the DPU reading of the idle window is missing")
    for reason in stop_reasons(ledger["u0_dpu"], test_dpu, account_dpu):
        reasons.append(reason)
    if len(reasons) == 0 and total_dpu <= 0:
        reasons.append("no DPU was visible for the calibration statements: the usage cannot be metered for free")
    if len(reasons) > 0:
        calibration["state"] = CALIBRATION_FAILED
        calibration["failure"] = list(reasons)
        set_stopped(ledger, "calibration failed: " + reasons[0])
        return reasons
    average = total_dpu / total_statements
    prices = {}
    for name in CALIBRATED_CLASSES:
        price = class_dpu[name] / int(calibration["counts"][name])
        # A class that read as zero is priced like the average statement, never as free.
        if price < average:
            price = average
        prices[name] = price
    calibration["d"] = prices
    calibration["class_dpu"] = dict(class_dpu)
    calibration["idle_dpu"] = idle_dpu
    calibration["idle_metered"] = idle_dpu > 0
    calibration["state"] = CALIBRATION_RECORDED
    calibration["recorded_at"] = utc_now_text()
    for approval in ledger["approvals"]:
        if approval["phase"] == CALIBRATION_PHASE and approval["state"] != APPROVAL_FINISHED:
            approval["state"] = APPROVAL_FINISHED
            # The calibration is priced by what it really used, plus the idle window.
            approval["planned_dpu"] = total_dpu + idle_dpu
    ledger["closed_phases"][CALIBRATION_PHASE] = {
        "closed_at": utc_now_text(),
        "t_dpu_after": test_dpu,
        "a_dpu_after": account_dpu,
        "measured_dpu": total_dpu + idle_dpu,
    }
    return reasons


def close_phase(ledger, phase, test_dpu, account_dpu):
    """Close a phase with the readings taken after it. Returns (status, reasons).

    status is "closed", "refused" (nothing changed) or "stopped".

    A missing reading, T at the hard stop, A at the account stop or a phase that used more
    than ten times its expected DPU stops the whole run: only the teardown may follow.
    """
    reasons = []
    if phase not in PHASE_ORDER:
        return CLOSE_REFUSED, ["unknown phase " + str(phase)]
    if phase == CALIBRATION_PHASE:
        return CLOSE_REFUSED, ["the calibration phase is closed by record-calibration"]
    if phase in ledger["closed_phases"]:
        return CLOSE_REFUSED, ["phase " + phase + " is already closed"]
    approval = find_open_approval(ledger, phase)
    if approval is None:
        for candidate in ledger["approvals"]:
            if candidate["phase"] == phase:
                approval = candidate
    if approval is None:
        return CLOSE_REFUSED, ["phase " + phase + " was never approved"]
    if phase == TEARDOWN_PHASE:
        approval["state"] = APPROVAL_FINISHED
        ledger["closed_phases"][phase] = {"closed_at": utc_now_text(), "t_dpu_after": test_dpu, "a_dpu_after": account_dpu}
        return CLOSE_DONE, reasons
    for reason in stop_reasons(ledger["u0_dpu"], test_dpu, account_dpu):
        reasons.append(reason)
    measured = None
    expected = expected_dpu(approval["counts"], ledger["calibration"]["d"])
    # A probe whose run died left no counts: expect at most what its caps allow.
    for probe_id in approval.get("pending", {}):
        expected = expected + planned_dpu(approval["pending"][probe_id], ledger["calibration"]["d"])
    if test_dpu is not None and approval.get("t_dpu_before") is not None:
        measured = test_dpu - approval["t_dpu_before"]
        if measured < 0:
            reasons.append("T after the phase is lower than T before it: the readings cannot be trusted")
        elif expected > 0 and measured > SPIKE_FACTOR * expected:
            reasons.append(
                "the phase used " + str(round(measured, 1)) + " DPU, more than " + str(SPIKE_FACTOR)
                + " times the expected " + str(round(expected, 1)) + " DPU"
            )
    approval["state"] = APPROVAL_FINISHED
    ledger["closed_phases"][phase] = {
        "closed_at": utc_now_text(),
        "t_dpu_after": test_dpu,
        "a_dpu_after": account_dpu,
        "measured_dpu": measured,
        "expected_dpu": expected,
        "planned_dpu": approval["planned_dpu"],
    }
    if len(reasons) > 0:
        set_stopped(ledger, reasons[0])
        return CLOSE_STOPPED, reasons
    return CLOSE_DONE, reasons


def record_teardown(ledger, passed):
    """The runner calls this after the teardown probe."""
    if passed:
        ledger["cleanup"]["teardown"] = "pass"
    else:
        ledger["cleanup"]["teardown"] = "failed"


def summary_lines(ledger, day):
    """Return a short human-readable status of the ledger."""
    u0 = ledger["u0_dpu"]
    lines = []
    lines.append("month " + ledger["month"] + ", cluster " + str(ledger.get("cluster_id", "")))
    lines.append("U0 = " + str(u0) + " DPU; B = " + str(planning_budget(u0)) + "; S = " + str(hard_stop(u0))
                 + "; account stop = " + str(ACCOUNT_STOP_DPU))
    planned = planned_so_far(ledger)
    lines.append("planned so far = " + str(round(planned, 1)) + " DPU (doubled: " + str(round(planned * ESTIMATE_FACTOR, 1)) + ")")
    lines.append("calibration: " + ledger["calibration"]["state"] + " " + json.dumps(ledger["calibration"].get("d", {}), sort_keys=True))
    closed = []
    for name in PHASE_ORDER:
        if name in ledger["closed_phases"]:
            closed.append(name)
    lines.append("closed phases: " + ", ".join(closed))
    if is_stopped(ledger):
        lines.append("STOPPED: " + ledger["stopped"]["reason"])
    lines.append("teardown: " + ledger["cleanup"]["teardown"] + "; cluster deleted: " + str(ledger["cleanup"]["cluster_deleted"]))
    for reason in start_reasons(u0, day):
        lines.append("blocked today: " + reason)
    return lines
