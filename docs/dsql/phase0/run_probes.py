"""Entry point of the Aurora DSQL phase 0 probe suite.

Run only after the user approved spec 17.3 and 17.4, for example:

  python3 -I docs/dsql/phase0/run_probes.py --profile P --region eu-north-1 \
      --endpoint CLUSTER_ID.dsql.eu-north-1.on.aws --root-cert /path/AmazonRootCA1.pem \
      --confirm-account 123456789012 --i-have-approval \
      --runtime-a-role-arn ARN --runtime-b-role-arn ARN --owner-role-arn ARN \
      --suite setup

Safety gate: nothing happens unless --i-have-approval is given AND
--confirm-account equals the Account of `aws sts get-caller-identity --profile P`.
Every role ARN must be under arn:aws:iam::<confirmed account>:role/dsql-phase0/ and the
endpoint must end with .dsql.<region>.on.aws. The suite `kms` additionally needs
--allow-cluster-outage and is never part of `--suite all` (which also leaves out
`teardown`). Every suite except `setup` refuses to run unless the marker table
probe.phase0_marker exists (created by `setup`). DDL outside the `probe` objects is
refused unless --allow-cluster-wide-ddl is given. Results are written only below
docs/dsql/phase0/results, with role ARNs and the account id masked.
"""

import argparse
import json
import os
import sys

# python3 -I does not put the script directory on sys.path.
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import dsql_probe_lib as lib  # noqa: E402
import probe_fixtures  # noqa: E402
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

SUITE_PROBES = {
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

# The run order of the plan (spec 17.4). `all` stops before kms and teardown.
SUITE_ORDER = (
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
ALL_EXCLUDES = ("kms", "teardown")

ENDPOINT_CHARACTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-"
PROFILE_CHARACTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
REGION_CHARACTERS = "abcdefghijklmnopqrstuvwxyz0123456789-"
APPROVED_REGION = "eu-north-1"
RESULTS_ROOT = os.path.realpath(os.path.join(HERE, "results"))


def build_parser():
    parser = argparse.ArgumentParser(description="Aurora DSQL phase 0 probes (synthetic data only)")
    parser.add_argument("--profile", required=True, help="the approved AWS CLI profile")
    parser.add_argument("--region", required=True, help="must be " + APPROVED_REGION)
    parser.add_argument("--confirm-cluster-id", default="", help="cluster id; required for the suites setup and all")
    parser.add_argument("--endpoint", required=True, help="cluster endpoint host name")
    parser.add_argument("--root-cert", required=True, help="path of the Amazon Root CA 1 file")
    parser.add_argument("--confirm-account", required=True, help="must equal the caller account")
    parser.add_argument("--i-have-approval", action="store_true")
    suite_choices = list(SUITE_ORDER)
    suite_choices.append("all")
    parser.add_argument("--suite", required=True, choices=suite_choices)
    parser.add_argument("--allow-cluster-outage", action="store_true")
    parser.add_argument("--results-dir", default=os.path.join(HERE, "results"), help="must be below docs/dsql/phase0/results")
    parser.add_argument("--allow-cluster-wide-ddl", action="store_true", help="allow DDL outside the probe objects (undone in teardown)")
    parser.add_argument("--manual-o1", action="store_true", help="enable the operator-run O1 step RV-01M")
    parser.add_argument("--runtime-a-role-arn", default="")
    parser.add_argument("--runtime-b-role-arn", default="")
    parser.add_argument("--owner-role-arn", default="")
    parser.add_argument("--wrong-root-cert", default="", help="another CA file for TLS-01")
    parser.add_argument("--probe-ids", default="", help="comma separated probe ids to run")
    parser.add_argument("--tx-bound-seconds", type=int, default=300)
    parser.add_argument("--rv02-max-seconds", type=int, default=3900)
    parser.add_argument("--kms-key-id", default="")
    parser.add_argument("--kms-wait-seconds", type=int, default=900)
    return parser


def refuse(message):
    print("REFUSED: " + lib.scrub_text(message))
    sys.exit(2)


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


def safety_gate(args):
    """Refuse everything unless the approval flag and the account match."""
    if not args.i_have_approval:
        refuse("--i-have-approval is required")
    if args.suite == "kms" and not args.allow_cluster_outage:
        refuse("the kms suite makes the cluster unusable: --allow-cluster-outage is required")
    account_text = args.confirm_account
    if len(account_text) != 12:
        refuse("--confirm-account must be a 12 digit account id")
    for character in account_text:
        if character not in "0123456789":
            refuse("--confirm-account must be a 12 digit account id")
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
    if args.suite == "setup" or args.suite == "all":
        if args.confirm_cluster_id == "":
            refuse("--confirm-cluster-id is required for the suites setup and all")
    if args.confirm_cluster_id != "":
        check_characters(args.confirm_cluster_id, PROFILE_CHARACTERS, "--confirm-cluster-id")
        if args.confirm_cluster_id != endpoint_cluster_id:
            refuse("--confirm-cluster-id does not equal the cluster id of --endpoint")
    check_results_dir(args.results_dir)
    if not os.path.isfile(args.root_cert):
        refuse("--root-cert is not a file")
    try:
        caller = lib.get_caller_account(args.profile)
    except lib.ProbeToolError as exc:
        refuse("could not read the caller identity: " + str(exc))
    if caller != account_text:
        refuse("--confirm-account does not equal the account of the profile")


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
    config.tx_bound_seconds = args.tx_bound_seconds
    config.rv02_max_seconds = args.rv02_max_seconds
    config.kms_key_id = args.kms_key_id
    config.kms_wait_seconds = args.kms_wait_seconds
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


def selected_suites(suite_name):
    if suite_name != "all":
        return [suite_name]
    names = []
    for name in SUITE_ORDER:
        if name not in ALL_EXCLUDES:
            names.append(name)
    return names


def parse_probe_ids(text):
    ids = []
    if text == "":
        return ids
    for part in text.split(","):
        cleaned = part.strip()
        if cleaned != "":
            ids.append(cleaned)
    return ids


def write_results(config, suite_name, entries):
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


def main():
    parser = build_parser()
    args = parser.parse_args()
    safety_gate(args)
    try:
        config = build_config(args)
    except lib.ProbeToolError as exc:
        refuse(str(exc))
    wanted_ids = parse_probe_ids(args.probe_ids)
    ctx = lib.ProbeContext(config)
    # After an interruption the probe runner calls this to undo grants, mappings and flags.
    ctx.shared["restore_hook"] = probe_fixtures.restore_everything
    entries = []
    exit_code = 0
    try:
        for suite_name in selected_suites(args.suite):
            if suite_name != "setup" and not suite_allowed(ctx, suite_name):
                print("REFUSED: suite " + suite_name + " needs probe.phase0_marker (run the setup suite first)")
                exit_code = 2
                break
            for probe in SUITE_PROBES[suite_name]:
                probe_id = probe[0]
                if len(wanted_ids) > 0 and probe_id not in wanted_ids:
                    continue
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
                    exit_code = 1
    except KeyboardInterrupt:
        print("interrupted: writing the results collected so far")
        interrupted = ctx.shared.get("interrupted_result")
        if interrupted is not None:
            entry = interrupted.to_dict()
            entry["suite"] = "interrupted"
            entries.append(entry)
        exit_code = 130
    finally:
        ctx.close_all()
        path = write_results(config, args.suite, entries)
        print("results written to " + path)
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
