"""Operator tool of the zero-cost gate (plan section 17.16). It keeps the budget ledger.

This tool makes NO AWS call and opens no connection. Every DPU number is read by the
operator from a free AWS console page (Billing, CloudWatch metrics of the test cluster) and
typed in. A number that cannot be read is given as `unknown`: the tool then refuses or stops.

  python3 -I docs/dsql/phase0/phase_gate.py init --cluster-id CID --u0-dpu 0
  python3 -I docs/dsql/phase0/phase_gate.py approve --phase P1C --t-dpu 0 --account-dpu 0
  python3 -I docs/dsql/phase0/phase_gate.py record-calibration --t-dpu 3 --account-dpu 0 \
      --connect-dpu 0.2 --read-dpu 0.5 --write-dpu 1.5 --ddl-dpu 0.8 --idle-dpu 0
  python3 -I docs/dsql/phase0/phase_gate.py approve --phase P1 --t-dpu 3 --account-dpu 0
  python3 -I docs/dsql/phase0/phase_gate.py close-phase --phase P1 --t-dpu 9 --account-dpu 0
  python3 -I docs/dsql/phase0/phase_gate.py stop --reason "DPU metrics not visible in 30 minutes"
  python3 -I docs/dsql/phase0/phase_gate.py record-cleanup --cluster-deleted
  python3 -I docs/dsql/phase0/phase_gate.py status

`approve` records that the USER approved the phase. Run it only after the user said so:
every phase needs its own approval, in the order P1C, P1, P2, P3, P4, P5, P7.
Exit code 0: done. Exit code 2: refused. Exit code 3: the run is stopped.
"""

import argparse
import os
import sys

# python3 -I does not put the script directory on sys.path.
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import cost_gate  # noqa: E402
import probe_plan  # noqa: E402

CLUSTER_ID_CHARACTERS = "abcdefghijklmnopqrstuvwxyz0123456789"
REASON_CHARACTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 .,:-_()"

EXIT_DONE = 0
EXIT_REFUSED = 2
EXIT_STOPPED = 3


def build_parser():
    parser = argparse.ArgumentParser(description="Budget ledger of the DSQL phase 0 probes (no AWS call)")
    commands = parser.add_subparsers(dest="command", required=True)

    init = commands.add_parser("init", help="start the ledger of this month with the U0 reading")
    init.add_argument("--cluster-id", required=True)
    init.add_argument("--u0-dpu", required=True, help="organization DPU use this month before the tests, or unknown")

    approve = commands.add_parser("approve", help="record the user's approval of one phase")
    approve.add_argument("--phase", required=True, choices=list(probe_plan.PHASE_ORDER))
    approve.add_argument("--t-dpu", required=True, help="DPU of the test cluster so far, or unknown")
    approve.add_argument("--account-dpu", required=True, help="DPU of the whole organization this month, or unknown")
    approve.add_argument("--probe-ids", default="", help="comma separated subset of the phase")
    approve.add_argument("--approve-optional", default="", help="comma separated OPTIONAL or GATED probe ids the user approved")

    calibration = commands.add_parser("record-calibration", help="record the DPU readings of the calibration windows")
    calibration.add_argument("--t-dpu", required=True)
    calibration.add_argument("--account-dpu", required=True)
    calibration.add_argument("--connect-dpu", required=True)
    calibration.add_argument("--read-dpu", required=True)
    calibration.add_argument("--write-dpu", required=True)
    calibration.add_argument("--ddl-dpu", required=True)
    calibration.add_argument("--idle-dpu", required=True)

    close = commands.add_parser("close-phase", help="close a phase with the readings taken after it")
    close.add_argument("--phase", required=True, choices=list(probe_plan.PHASE_ORDER))
    close.add_argument("--t-dpu", required=True)
    close.add_argument("--account-dpu", required=True)

    stop = commands.add_parser("stop", help="stop the run: only the teardown may follow")
    stop.add_argument("--reason", required=True)

    cleanup = commands.add_parser("record-cleanup", help="record that the operator deleted the cluster")
    cleanup.add_argument("--cluster-deleted", action="store_true", required=True)

    commands.add_parser("status", help="print the ledger summary")
    return parser


def say(lines):
    for line in lines:
        print(line)


def refused(reasons):
    for reason in reasons:
        print("REFUSED: " + reason)
    return EXIT_REFUSED


def parse_id_list(text):
    ids = []
    for part in str(text).split(","):
        cleaned = part.strip()
        if cleaned != "" and cleaned not in ids:
            ids.append(cleaned)
    return ids


def check_text(value, allowed, name):
    """Return a reason when the text has a character that is not allowed, else an empty text."""
    if len(value) == 0:
        return name + " is empty"
    for character in value:
        if character not in allowed:
            return name + " has a character that is not allowed"
    return ""


def command_init(args, today):
    reason = check_text(args.cluster_id, CLUSTER_ID_CHARACTERS, "--cluster-id")
    if reason != "":
        return refused([reason])
    path = cost_gate.ledger_path()
    if os.path.exists(path):
        try:
            existing = cost_gate.load_ledger(path)
        except cost_gate.GateError as exc:
            return refused([str(exc) + ": move the damaged file away by hand"])
        if existing["month"] == cost_gate.month_text(today):
            return refused(["a ledger for " + existing["month"] + " already exists: it is never overwritten"])
        if not existing["cleanup"]["cluster_deleted"]:
            return refused(["the ledger of " + existing["month"] + " has no recorded cluster deletion: run record-cleanup first"])
        os.replace(path, path + "." + existing["month"])
    u0 = cost_gate.parse_dpu(args.u0_dpu)
    reasons = cost_gate.start_reasons(u0, today)
    if len(reasons) > 0:
        return refused(reasons)
    ledger = cost_gate.new_ledger(u0, today, args.cluster_id)
    cost_gate.save_ledger(ledger, path)
    say(cost_gate.summary_lines(ledger, today))
    return EXIT_DONE


def select_probes(phase, wanted_ids, optional_ids, idle_metered=False):
    """Return (probe ids, reasons). OPTIONAL and GATED probes need --approve-optional.

    When the calibration showed that idle connections are metered, the probes with long idle
    waits are approved separately with --approve-optional too.
    """
    reasons = []
    always = probe_plan.phase_probe_ids(phase, (probe_plan.STATE_ACTIVE,))
    extra = probe_plan.phase_probe_ids(phase, (probe_plan.STATE_OPTIONAL, probe_plan.STATE_GATED))
    for probe_id in optional_ids:
        idle_heavy = idle_metered and probe_id in probe_plan.IDLE_HEAVY_PROBES and probe_id in always
        if probe_id not in extra and not idle_heavy:
            reasons.append(probe_id + " is not an OPTIONAL or GATED probe of phase " + phase)
    selected = []
    if len(wanted_ids) == 0:
        for probe_id in always:
            selected.append(probe_id)
        for probe_id in extra:
            if probe_id in optional_ids:
                selected.append(probe_id)
        return selected, reasons
    for probe_id in wanted_ids:
        state = probe_plan.probe_state(probe_id)
        if state == "":
            reasons.append("unknown probe " + probe_id)
        elif state == probe_plan.STATE_REMOVED:
            reasons.append(probe_id + " is removed from the active plan: " + probe_plan.probe_note(probe_id))
        elif probe_plan.probe_phase(probe_id) != phase:
            reasons.append(probe_id + " belongs to phase " + probe_plan.probe_phase(probe_id) + ", not " + phase)
        elif probe_id in extra and probe_id not in optional_ids:
            reasons.append(probe_id + " needs a separate approval: name it in --approve-optional")
        else:
            selected.append(probe_id)
    return selected, reasons


def command_approve(args, today):
    try:
        ledger = cost_gate.load_ledger()
    except cost_gate.GateError as exc:
        return refused([str(exc)])
    optional_ids = parse_id_list(args.approve_optional)
    idle_metered = bool(ledger["calibration"].get("idle_metered"))
    probe_ids, reasons = select_probes(args.phase, parse_id_list(args.probe_ids), optional_ids, idle_metered)
    if len(reasons) > 0:
        return refused(reasons)
    caps = probe_plan.approval_caps(probe_ids)
    idle_heavy = []
    for probe_id in probe_ids:
        if probe_id in probe_plan.IDLE_HEAVY_PROBES:
            idle_heavy.append(probe_id)
    test_dpu = cost_gate.parse_dpu(args.t_dpu)
    account_dpu = cost_gate.parse_dpu(args.account_dpu)
    reasons = cost_gate.approval_reasons(
        ledger, args.phase, probe_ids, optional_ids, idle_heavy, caps, test_dpu, account_dpu, today
    )
    if len(reasons) > 0:
        return refused(reasons)
    approval = cost_gate.add_approval(ledger, args.phase, probe_ids, optional_ids, caps, test_dpu, account_dpu, today)
    cost_gate.save_ledger(ledger)
    print("approved phase " + args.phase + " for " + today.isoformat() + ": " + ",".join(probe_ids))
    print("planned " + str(round(approval["planned_dpu"], 1)) + " DPU (doubled against the budget)")
    say(cost_gate.summary_lines(ledger, today))
    return EXIT_DONE


def command_record_calibration(args, today):
    try:
        ledger = cost_gate.load_ledger()
    except cost_gate.GateError as exc:
        return refused([str(exc)])
    class_dpu = {
        "connect": cost_gate.parse_dpu(args.connect_dpu),
        "read": cost_gate.parse_dpu(args.read_dpu),
        "write": cost_gate.parse_dpu(args.write_dpu),
        "ddl": cost_gate.parse_dpu(args.ddl_dpu),
    }
    if ledger["calibration"]["state"] != cost_gate.CALIBRATION_RUN:
        return refused(["the calibration probe has not run successfully (state " + ledger["calibration"]["state"] + ")"])
    reasons = cost_gate.record_calibration_readings(
        ledger,
        class_dpu,
        cost_gate.parse_dpu(args.idle_dpu),
        cost_gate.parse_dpu(args.t_dpu),
        cost_gate.parse_dpu(args.account_dpu),
    )
    cost_gate.save_ledger(ledger)
    if len(reasons) > 0:
        for reason in reasons:
            print("STOPPED: " + reason)
        print("Run the teardown (P7) if the schema exists, then delete the cluster.")
        return EXIT_STOPPED
    say(cost_gate.summary_lines(ledger, today))
    return EXIT_DONE


def command_close_phase(args, today):
    try:
        ledger = cost_gate.load_ledger()
    except cost_gate.GateError as exc:
        return refused([str(exc)])
    status, reasons = cost_gate.close_phase(
        ledger, args.phase, cost_gate.parse_dpu(args.t_dpu), cost_gate.parse_dpu(args.account_dpu)
    )
    if status == cost_gate.CLOSE_REFUSED:
        return refused(reasons)
    cost_gate.save_ledger(ledger)
    if status == cost_gate.CLOSE_STOPPED:
        for reason in reasons:
            print("STOPPED: " + reason)
        print("Run the teardown (P7), then delete the cluster.")
        return EXIT_STOPPED
    say(cost_gate.summary_lines(ledger, today))
    return EXIT_DONE


def command_stop(args, today):
    reason = check_text(args.reason, REASON_CHARACTERS, "--reason")
    if reason != "":
        return refused([reason])
    try:
        ledger = cost_gate.load_ledger()
    except cost_gate.GateError as exc:
        return refused([str(exc)])
    cost_gate.set_stopped(ledger, "operator: " + args.reason)
    cost_gate.save_ledger(ledger)
    print("STOPPED: " + ledger["stopped"]["reason"])
    print("Run the teardown (P7) if the schema exists, then delete the cluster.")
    return EXIT_DONE


def command_record_cleanup(args, today):
    try:
        ledger = cost_gate.load_ledger()
    except cost_gate.GateError as exc:
        return refused([str(exc)])
    ledger["cleanup"]["cluster_deleted"] = True
    ledger["cleanup"]["cluster_deleted_at"] = cost_gate.utc_now_text()
    cost_gate.save_ledger(ledger)
    say(cost_gate.summary_lines(ledger, today))
    return EXIT_DONE


def command_status(args, today):
    try:
        ledger = cost_gate.load_ledger()
    except cost_gate.GateError as exc:
        return refused([str(exc)])
    say(cost_gate.summary_lines(ledger, today))
    return EXIT_DONE


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    today = cost_gate.utc_today()
    # Every command reads, changes and saves the ledger under the same lock as the runner.
    with cost_gate.ledger_lock():
        return run_command(args, today)


def run_command(args, today):
    if args.command == "init":
        return command_init(args, today)
    if args.command == "approve":
        return command_approve(args, today)
    if args.command == "record-calibration":
        return command_record_calibration(args, today)
    if args.command == "close-phase":
        return command_close_phase(args, today)
    if args.command == "stop":
        return command_stop(args, today)
    if args.command == "record-cleanup":
        return command_record_cleanup(args, today)
    return command_status(args, today)


if __name__ == "__main__":
    sys.exit(main())
