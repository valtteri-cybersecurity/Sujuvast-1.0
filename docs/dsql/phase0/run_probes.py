"""Entry point of the Aurora DSQL phase 0 probe suite.

Run only after the user approved the phase, for example:

  python3 -I docs/dsql/phase0/run_probes.py --profile P --region eu-north-1 \
      --endpoint CLUSTER_ID.dsql.eu-north-1.on.aws --root-cert /path/AmazonRootCA1.pem \
      --confirm-account 123456789012 --confirm-cluster-id CLUSTER_ID --i-have-approval \
      --runtime-a-role-arn ARN --runtime-b-role-arn ARN --owner-role-arn ARN \
      --phase P1 --suite setup

Safety gate: nothing happens unless --i-have-approval is given AND --confirm-account equals
the Account of `aws sts get-caller-identity --profile P`. Every role ARN must be under
arn:aws:iam::<confirmed account>:role/dsql-phase0/ and the endpoint must end with
.dsql.<region>.on.aws.

Zero-cost gate (plan section 17.16): one phase per run (--phase), in the order P1C, P1, P2,
P3, P4, P5, P7. A phase runs only when the budget ledger (phase_gate.py) holds an approval of
that phase from today for the same cluster. Only the probes of probe_plan.py that belong to
the phase run; each probe has statement and connection caps that the load guard enforces.
The suites `kms` (RV-11) and `limits` (LM-01) and `--suite all` are refused: they are not
part of the zero-cost plan and their controls stay OPEN. The teardown (P7) is never blocked
by the ledger.

Every suite except `calibration` and `setup` refuses to run unless the marker table
probe.phase0_marker exists (created by `setup`). DDL outside the `probe` objects is refused
unless --allow-cluster-wide-ddl is given. Results are written only below
docs/dsql/phase0/results, with role ARNs and the account id masked.

Exit codes: 0 fine, 1 a probe failed, 2 refused, 3 stopped by the load guard, 130 interrupted.
"""

import argparse
import json
import os
import sys

# python3 -I does not put the script directory on sys.path.
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import cost_gate  # noqa: E402
import dsql_probe_lib as lib  # noqa: E402
import probe_fixtures  # noqa: E402
import probe_plan  # noqa: E402
import suite_calibration  # noqa: E402
import suite_catalog  # noqa: E402
import suite_ddl  # noqa: E402
import suite_definer  # noqa: E402
import suite_digest  # noqa: E402
import suite_kms  # noqa: E402
import suite_limits  # noqa: E402
import suite_occ  # noqa: E402
import suite_privileges  # noqa: E402
import suite_revocation  # noqa: E402
import suite_setup  # noqa: E402
import suite_timeouts  # noqa: E402
import suite_transport  # noqa: E402

# `kms` and `limits` stay registered so that their code and tests are kept as a record, but
# the safety gate refuses them (probe_plan.REFUSED_SUITES).
SUITE_PROBES = {
    "calibration": suite_calibration.PROBES,
    "setup": suite_setup.PROBES_SETUP,
    "revocation": suite_revocation.PROBES,
    "definer": suite_definer.PROBES,
    "privileges": suite_privileges.PROBES,
    "catalog": suite_catalog.PROBES,
    "digest": suite_digest.PROBES,
    "occ": suite_occ.PROBES,
    "transport": suite_transport.PROBES,
    "timeouts": suite_timeouts.PROBES,
    "ddl": suite_ddl.PROBES,
    "limits": suite_limits.PROBES,
    "kms": suite_kms.PROBES,
    "teardown": suite_setup.PROBES_TEARDOWN,
}

SUITE_ORDER = (
    "calibration",
    "setup",
    "revocation",
    "definer",
    "privileges",
    "catalog",
    "digest",
    "occ",
    "transport",
    "timeouts",
    "ddl",
    "limits",
    "kms",
    "teardown",
)
# Suites that run before the marker table exists.
MARKER_FREE_SUITES = ("calibration", "setup")

ENDPOINT_CHARACTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-"
PROFILE_CHARACTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
REGION_CHARACTERS = "abcdefghijklmnopqrstuvwxyz0123456789-"
APPROVED_REGION = "eu-north-1"
RESULTS_ROOT = os.path.realpath(os.path.join(HERE, "results"))

EXIT_PROBE_FAILED = 1
EXIT_REFUSED = 2
EXIT_LOAD_STOP = 3
EXIT_INTERRUPTED = 130


def build_parser():
    parser = argparse.ArgumentParser(description="Aurora DSQL phase 0 probes (synthetic data only)")
    parser.add_argument("--profile", default="", help="the approved AWS CLI profile (not with --cloudshell)")
    parser.add_argument(
        "--cloudshell",
        action="store_true",
        help="AWS CloudShell: the console session is the identity, no profile",
    )
    parser.add_argument("--region", required=True, help="must be " + APPROVED_REGION)
    parser.add_argument("--confirm-cluster-id", default="", help="cluster id; must equal the first label of --endpoint")
    parser.add_argument("--endpoint", required=True, help="cluster endpoint host name")
    parser.add_argument("--root-cert", required=True, help="path of the Amazon Root CA 1 file")
    parser.add_argument("--confirm-account", required=True, help="must equal the caller account")
    parser.add_argument("--i-have-approval", action="store_true")
    parser.add_argument("--phase", required=True, choices=list(probe_plan.PHASE_ORDER), help="the approved phase of this run")
    suite_choices = list(SUITE_ORDER)
    suite_choices.append("all")
    parser.add_argument("--suite", required=True, choices=suite_choices)
    parser.add_argument("--results-dir", default=os.path.join(HERE, "results"), help="must be below docs/dsql/phase0/results")
    parser.add_argument("--allow-cluster-wide-ddl", action="store_true", help="allow DDL outside the probe objects (undone in teardown)")
    parser.add_argument("--manual-o1", action="store_true", help="enable the operator-run O1 step RV-01M (needs its own approval)")
    parser.add_argument("--rv07-reduced", action="store_true", help="enable the reduced RV-07 (needs its own approval)")
    parser.add_argument("--runtime-a-role-arn", default="")
    parser.add_argument("--runtime-b-role-arn", default="")
    parser.add_argument("--owner-role-arn", default="")
    parser.add_argument("--wrong-root-cert", default="", help="another CA file for TLS-01")
    parser.add_argument("--probe-ids", default="", help="comma separated probe ids to run")
    parser.add_argument("--tx-bound-seconds", type=int, default=300)
    parser.add_argument("--rv02-max-seconds", type=int, default=3900)
    return parser


def refuse(message):
    print("REFUSED: " + lib.scrub_text(message))
    sys.exit(EXIT_REFUSED)


def check_characters(value, allowed, name):
    if len(value) == 0:
        refuse(name + " is empty")
    for character in value:
        if character not in allowed:
            refuse(name + " has a character that is not allowed")


def check_results_dir(path):
    """The results directory must be RESULTS_ROOT or a folder below it (realpath check)."""
    real = os.path.realpath(path)
    if real == RESULTS_ROOT:
        return
    if not real.startswith(RESULTS_ROOT + os.sep):
        refuse("--results-dir must be below " + RESULTS_ROOT)


def parse_probe_ids(text):
    ids = []
    if text == "":
        return ids
    for part in text.split(","):
        cleaned = part.strip()
        if cleaned != "":
            ids.append(cleaned)
    return ids


def flag_given(args, probe_id):
    """True when the command line flag of an OPTIONAL or GATED probe was given."""
    if probe_id == "RV-01M":
        return args.manual_o1
    if probe_id == "RV-07":
        return args.rv07_reduced
    return False


def select_probes(args, ledger):
    """Return the probe ids of this run, or refuse.

    Only probes of the suite that the plan puts into the phase can run. A REMOVED probe is
    always refused. An OPTIONAL or GATED probe needs its flag and a separate approval in the
    ledger; without them it is skipped, or refused when it was named in --probe-ids.
    """
    phase = args.phase
    suite_name = args.suite
    in_phase = probe_plan.suite_phase_probe_ids(suite_name, phase)
    if len(in_phase) == 0:
        refuse("suite " + suite_name + " has no probe in phase " + phase)
    approved_optional = []
    executed = []
    if ledger is not None:
        approval = cost_gate.find_open_approval(ledger, phase)
        if approval is not None:
            approved_optional = approval["optional_ids"]
            executed = approval["executed"]
    wanted = parse_probe_ids(args.probe_ids)
    selection = []
    if len(wanted) > 0:
        for probe_id in wanted:
            state = probe_plan.probe_state(probe_id)
            if state == "":
                refuse("unknown probe id in --probe-ids")
            if state == probe_plan.STATE_REMOVED:
                refuse("probe " + probe_id + " is removed from the active plan: " + probe_plan.probe_note(probe_id))
            if probe_id not in in_phase:
                refuse("probe " + probe_id + " is not in suite " + suite_name + " of phase " + phase)
            if state != probe_plan.STATE_ACTIVE:
                if not flag_given(args, probe_id):
                    refuse("probe " + probe_id + " needs its own flag: " + probe_plan.probe_note(probe_id))
                if phase != cost_gate.TEARDOWN_PHASE and probe_id not in approved_optional:
                    refuse("probe " + probe_id + " needs a separate approval in the budget ledger")
            if probe_id not in selection:
                selection.append(probe_id)
        return selection
    for probe_id in in_phase:
        state = probe_plan.probe_state(probe_id)
        if state != probe_plan.STATE_ACTIVE:
            if not flag_given(args, probe_id) or probe_id not in approved_optional:
                continue
        if probe_id in executed and phase != cost_gate.TEARDOWN_PHASE:
            # The teardown may always run again.
            continue
        selection.append(probe_id)
    if len(selection) == 0:
        refuse("every probe of suite " + suite_name + " in phase " + phase + " already ran under the approval")
    return selection


def phase_gate(args, endpoint_cluster_id):
    """The zero-cost gate. Returns (ledger or None, probe ids of this run), or refuses."""
    phase = args.phase
    ledger = None
    try:
        ledger = cost_gate.load_ledger()
    except cost_gate.GateError as exc:
        if phase != cost_gate.TEARDOWN_PHASE:
            refuse(str(exc))
        # The teardown is never blocked: cleaning up must always be possible.
        print("note: the teardown runs without a budget ledger (" + str(exc) + ")")
    if ledger is not None and ledger.get("cluster_id", "") != endpoint_cluster_id:
        if phase != cost_gate.TEARDOWN_PHASE:
            refuse("the budget ledger belongs to another cluster than --endpoint")
        print("note: the budget ledger belongs to another cluster; the teardown is not recorded in it")
        ledger = None
    selection = select_probes(args, ledger)
    if phase != cost_gate.TEARDOWN_PHASE:
        reasons = cost_gate.run_reasons(ledger, phase, selection, cost_gate.utc_today())
        if len(reasons) > 0:
            refuse("; ".join(reasons))
    return ledger, selection


def safety_gate(args):
    """Refuse everything unless the approval flag, the plan, the budget ledger and the account match.

    Returns (ledger or None, probe ids of this run). The identity call is the last check, so
    a refused run makes no AWS call at all.
    """
    if not args.i_have_approval:
        refuse("--i-have-approval is required")
    if args.suite in probe_plan.REFUSED_SUITES:
        refuse(probe_plan.REFUSED_SUITES[args.suite])
    account_text = args.confirm_account
    if len(account_text) != 12:
        refuse("--confirm-account must be a 12 digit account id")
    for character in account_text:
        if character not in "0123456789":
            refuse("--confirm-account must be a 12 digit account id")
    if args.cloudshell:
        # The default credentials are used only where AWS says this is CloudShell,
        # never by accident on a workstation.
        if args.profile != "":
            refuse("--profile and --cloudshell cannot be used together")
        if os.environ.get("AWS_EXECUTION_ENV", "") != "CloudShell":
            refuse("--cloudshell works only in AWS CloudShell")
    else:
        check_characters(args.profile, PROFILE_CHARACTERS, "--profile")
    check_characters(args.endpoint, ENDPOINT_CHARACTERS, "--endpoint")
    check_characters(args.region, REGION_CHARACTERS, "--region")
    if args.region != APPROVED_REGION:
        refuse("--region must be " + APPROVED_REGION)
    required_suffix = ".dsql." + args.region + ".on.aws"
    if not args.endpoint.endswith(required_suffix):
        refuse("--endpoint must end with " + required_suffix)
    if len(args.endpoint) == len(required_suffix):
        refuse("--endpoint has no cluster id")
    endpoint_cluster_id = args.endpoint.split(".")[0]
    if args.confirm_cluster_id == "":
        refuse("--confirm-cluster-id is required")
    check_characters(args.confirm_cluster_id, PROFILE_CHARACTERS, "--confirm-cluster-id")
    if args.confirm_cluster_id != endpoint_cluster_id:
        refuse("--confirm-cluster-id does not equal the cluster id of --endpoint")
    check_results_dir(args.results_dir)
    if not os.path.isfile(args.root_cert):
        refuse("--root-cert is not a file")
    ledger, selection = phase_gate(args, endpoint_cluster_id)
    try:
        caller = lib.get_caller_account(args.profile)
    except lib.ProbeToolError as exc:
        refuse("could not read the caller identity: " + str(exc))
    if caller != account_text:
        refuse("--confirm-account does not equal the account of the profile")
    return ledger, selection


def build_config(args):
    config = lib.ProbeConfig()
    config.profile = args.profile
    config.region = args.region
    config.endpoint = args.endpoint
    config.root_cert = args.root_cert
    config.wrong_root_cert = args.wrong_root_cert
    config.results_dir = os.path.realpath(args.results_dir)
    config.account_id = args.confirm_account
    config.allow_cluster_wide_ddl = args.allow_cluster_wide_ddl
    config.manual_o1 = args.manual_o1
    config.rv07_reduced = args.rv07_reduced
    config.tx_bound_seconds = args.tx_bound_seconds
    config.rv02_max_seconds = args.rv02_max_seconds
    prefix = "arn:aws:iam::" + args.confirm_account + ":role/dsql-phase0/"
    if args.runtime_a_role_arn != "":
        config.role_arns["probe_runtime_a"] = lib.validate_role_arn(args.runtime_a_role_arn, prefix)
    if args.runtime_b_role_arn != "":
        config.role_arns["probe_runtime_b"] = lib.validate_role_arn(args.runtime_b_role_arn, prefix)
    if args.owner_role_arn != "":
        config.role_arns["probe_definer_owner"] = lib.validate_role_arn(args.owner_role_arn, prefix)
    given_names = list(config.role_arns.keys())
    first_index = 0
    while first_index < len(given_names):
        second_index = first_index + 1
        while second_index < len(given_names):
            if config.role_arns[given_names[first_index]] == config.role_arns[given_names[second_index]]:
                raise lib.ProbeToolError("the runtime-a, runtime-b and owner role ARNs must all be different")
            second_index = second_index + 1
        first_index = first_index + 1
    # Mask the ARNs first (they contain the account id), then the account id itself.
    for name in config.role_arns:
        lib.register_secret(config.role_arns[name], "[role-arn]")
    lib.register_secret(args.confirm_account, "[account]")
    return config


def write_results(config, suite_name, entries, extra=None):
    """Write one JSON file for the run. Secrets are scrubbed from the text."""
    check_results_dir(config.results_dir)
    os.makedirs(config.results_dir, exist_ok=True)
    stamp = lib.utc_now_text().replace(":", "").replace(".", "")
    path = os.path.join(config.results_dir, "probe-run-" + suite_name + "-" + stamp + ".json")
    document = {
        "suite": suite_name,
        "region": config.region,
        "written_at": lib.utc_now_text(),
        "note": "mechanism verified on a synthetic schema, not production verification",
        "probes": entries,
    }
    if extra is not None:
        for key in extra:
            document[key] = extra[key]
    text = lib.scrub_text(json.dumps(lib.to_jsonable(document), indent=2))
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.write("\n")
    return path


def suite_allowed(ctx, suite_name):
    """Every suite except setup needs the marker; teardown also runs when schema probe is absent.

    A partial teardown (marker already dropped) can be run again. A schema probe without the
    marker is foreign and is never touched.
    """
    if lib.marker_present(ctx):
        return True
    if suite_name == "teardown":
        state = suite_setup.schema_state(ctx)
        if state == "empty" or state == "marked":
            return True
    return False


def outcome_of(entries, probe_id):
    """Return the outcome text of a probe in the collected entries, or an empty text."""
    for entry in entries:
        if entry.get("probe_id") == probe_id:
            return entry.get("outcome", "")
    return ""


def start_probe_in_ledger(ledger, phase, probe_id):
    """Record the start of a probe in the ledger as it is now. Returns why it may not start.

    The file is read again under the lock and every run condition is checked again, so a stop,
    a closed phase, a deleted cluster or a new day that happened during a long run is seen and
    never overwritten. An empty text means that the probe may run.
    """
    if ledger is None or phase == cost_gate.TEARDOWN_PHASE:
        return ""
    try:
        with cost_gate.ledger_lock():
            fresh = cost_gate.load_ledger()
            reasons = cost_gate.run_reasons(fresh, phase, [probe_id], cost_gate.utc_today())
            if len(reasons) > 0:
                return "; ".join(reasons)
            cost_gate.record_probe_start(fresh, phase, probe_id, probe_plan.probe_caps(probe_id))
            cost_gate.save_ledger(fresh)
    except (OSError, cost_gate.GateError):
        return "the budget ledger could not be updated"
    return ""


def calibration_counts(entries):
    """Return the statements per class inside the time windows of CAL-01 (the price divisors)."""
    counts = {}
    for entry in entries:
        if entry.get("probe_id") != "CAL-01":
            continue
        for window in entry.get("facts", {}).get("windows", []):
            counts[window["class"]] = window["statements"]
    return counts


def apply_run(ledger, phase, started_ids, entries, guard, stop_reason):
    """Write what this run did into the ledger dictionary."""
    if phase == cost_gate.TEARDOWN_PHASE:
        cost_gate.record_teardown(ledger, outcome_of(entries, "TEARDOWN") == lib.STATUS_PASS)
    else:
        cost_gate.record_run(ledger, phase, started_ids, guard.totals(), stop_reason)
    if phase == cost_gate.CALIBRATION_PHASE and "CAL-01" in started_ids:
        succeeded = outcome_of(entries, "CAL-01") == lib.STATUS_RECORDED and stop_reason == ""
        cost_gate.record_calibration_run(ledger, calibration_counts(entries), succeeded)


def update_ledger(ledger, phase, started_ids, entries, guard, stop_reason):
    """Merge this run into the ledger as it is now. Returns False when it could not be saved."""
    if ledger is None:
        return True
    try:
        with cost_gate.ledger_lock():
            fresh = cost_gate.load_ledger()
            apply_run(fresh, phase, started_ids, entries, guard, stop_reason)
            cost_gate.save_ledger(fresh)
    except (OSError, cost_gate.GateError):
        return False
    return True


def main():
    parser = build_parser()
    args = parser.parse_args()
    run_lock = cost_gate.try_run_lock()
    if run_lock is None:
        refuse("another probe run is active: only one run at a time")
    try:
        run(args)
    finally:
        cost_gate.release_run_lock(run_lock)


def run(args):
    ledger, selection = safety_gate(args)
    try:
        config = build_config(args)
    except lib.ProbeToolError as exc:
        refuse(str(exc))
    guard = lib.LoadGuard()
    lib.install_load_guard(guard)
    ctx = lib.ProbeContext(config)
    # After an interruption or a load stop the probe runner calls this to undo grants, mappings and flags.
    ctx.shared["restore_hook"] = probe_fixtures.restore_everything
    suite_name = args.suite
    entries = []
    started_ids = []
    stop_reason = ""
    exit_code = 0
    try:
        may_run = True
        if suite_name not in MARKER_FREE_SUITES:
            guard.start_probe("RUNNER", probe_plan.RUNNER_CAPS, probe_plan.MAX_CONNECTIONS_DEFAULT)
            if not suite_allowed(ctx, suite_name):
                print("REFUSED: suite " + suite_name + " needs probe.phase0_marker (run the setup suite first)")
                exit_code = EXIT_REFUSED
                may_run = False
        if may_run:
            for probe in SUITE_PROBES[suite_name]:
                probe_id = probe[0]
                if probe_id not in selection:
                    continue
                blocked = start_probe_in_ledger(ledger, args.phase, probe_id)
                if blocked != "":
                    print("NOT STARTED " + probe_id + ": " + blocked)
                    exit_code = EXIT_REFUSED
                    break
                guard.start_probe(probe_id, probe_plan.probe_caps(probe_id), probe_plan.max_connections(probe_id))
                started_ids.append(probe_id)
                print("running " + probe_id + " ...", flush=True)
                result = lib.run_probe(ctx, probe_id, probe[1])
                entry = result.to_dict()
                entry["suite"] = suite_name
                entries.append(entry)
                print(
                    "  " + probe_id + ": " + result.outcome + " " + result.sqlstate
                    + " (" + str(result.elapsed_ms) + " ms) " + lib.scrub_text(result.note)[:160],
                    flush=True,
                )
                if result.outcome == lib.STATUS_FAIL or result.outcome == lib.STATUS_ERROR:
                    exit_code = EXIT_PROBE_FAILED
                if guard.tripped != "":
                    # A worker thread hit a cap and the probe ended anyway: stop the run here.
                    break
    except lib.LoadLimitStop as exc:
        stop_reason = lib.scrub_text(str(exc))
        stopped = ctx.shared.get("stopped_result")
        if stopped is not None:
            entry = stopped.to_dict()
            entry["suite"] = suite_name
            entries.append(entry)
    except KeyboardInterrupt:
        print("interrupted: writing the results collected so far")
        interrupted = ctx.shared.get("interrupted_result")
        if interrupted is not None:
            entry = interrupted.to_dict()
            entry["suite"] = "interrupted"
            entries.append(entry)
        exit_code = EXIT_INTERRUPTED
    finally:
        ctx.close_all()
        if stop_reason == "":
            # A worker thread may have hit a cap without the exception reaching this loop.
            stop_reason = guard.tripped
        if stop_reason != "":
            exit_code = EXIT_LOAD_STOP
            print("STOPPED by the load guard: " + stop_reason)
            print("No further phase may run. Run the teardown (P7), then delete the cluster.")
        extra = {"phase": args.phase, "load": guard.report()}
        path = write_results(config, suite_name, entries, extra)
        print("results written to " + path)
        if not update_ledger(ledger, args.phase, started_ids, entries, guard, stop_reason):
            print("ERROR: the budget ledger could not be saved; do not start another run")
            if exit_code == 0:
                exit_code = EXIT_PROBE_FAILED
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
