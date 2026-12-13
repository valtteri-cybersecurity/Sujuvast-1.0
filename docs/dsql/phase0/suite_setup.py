"""Suites `setup` and `teardown`: build and remove the synthetic schema.

The SQL files hold one statement per `-- step`; every step runs as admin in
its own transaction. The two runtime IAM mappings are the last steps, so no
runtime role can connect before the schema and the grants exist.

Marker rule: setup creates probe.phase0_marker. Setup runs only if the schema
`probe` does not exist or already carries the marker; every other suite and the
teardown refuse to run without it, so a foreign schema named `probe` is never
touched.
"""

import os
import time

import dsql_probe_lib as lib
import probe_fixtures as fx

HERE = os.path.dirname(os.path.abspath(__file__))
SETUP_FILE = os.path.join(HERE, "sql", "setup_synthetic.sql")
TEARDOWN_FILE = os.path.join(HERE, "sql", "teardown_synthetic.sql")

EXTRA_SCHEMAS = (
    "probe_attack",
    "probe_cal",
    "probe_pr03s",
    "probe_rt_schema",
    "probe_rv10_p0",
    "probe_rv10_p1",
    "probe_rv10_p2",
    "probe_rv10_p3",
    "probe_rv10_p4",
    "probe_rv10_p5",
    "probe_rv10_p6",
    "probe_rv10_p7",
    "probe_rv10_p8",
    "probe_rv10_p9",
)
PROBE_ROLE_PREFIX = "probe_"


def build_replacements(ctx):
    """Return the validated ARN placeholders for the SQL files."""
    prefix = "arn:aws:iam::" + ctx.config.account_id + ":role/dsql-phase0/"
    replacements = {}
    replacements["__RUNTIME_A_ARN__"] = lib.validate_role_arn(ctx.role_arn(fx.ROLE_A), prefix)
    replacements["__RUNTIME_B_ARN__"] = lib.validate_role_arn(ctx.role_arn(fx.ROLE_B), prefix)
    return replacements


def schema_state(ctx):
    """Return "empty", "marked" or "foreign" for the schema probe."""
    exists = ctx.admin_run("SELECT count(*) FROM pg_catalog.pg_namespace WHERE nspname = 'probe'")
    if not exists.ok:
        return "unknown"
    if int(exists.first_value()) == 0:
        return "empty"
    if lib.marker_present(ctx):
        return "marked"
    return "foreign"


def probe_setup(ctx, result):
    result.set_invariant(
        "The synthetic schema, roles, function and grants exist, the definer owner transfer "
        "worked, and the runtime roles become connectable only after everything else is in place."
    )
    state = schema_state(ctx)
    result.fact("schema_state_before_setup", state)
    if state != "empty" and state != "marked":
        result.error("refused: the schema probe exists without the phase 0 marker (state=" + state + ")")
        return
    replacements = build_replacements(ctx)
    steps = lib.parse_sql_steps(lib.read_text_file(SETUP_FILE))
    result.fact("step_count", len(steps))
    grants_done = False
    required_failures = 0
    owner_transfer_failed = False
    number = 0
    for step in steps:
        number = number + 1
        sql = lib.apply_replacements(step[0], replacements)
        # The grants are applied once, right before the first IAM mapping.
        if (not grants_done) and "AWS IAM GRANT" in sql:
            failures = fx.apply_baseline_grants(ctx, result)
            required_failures = required_failures + failures
            grants_done = True
        fine = lib.run_one_sql_step(ctx, result, number, sql, step[1])
        if not fine:
            required_failures = required_failures + 1
            if "OWNER TO" in sql:
                owner_transfer_failed = True
    if owner_transfer_failed:
        result.fact("blocker", "ALTER FUNCTION OWNER TO refused: the definer owner model fails (spec 6.1)")
    seeded = fx.reset_core_rows(ctx)
    result.step("seed guard, organizations and account fences", None, "committed=" + str(seeded))
    if not seeded:
        required_failures = required_failures + 1

    # Positive check: a runtime role can connect and use the schema.
    connected = False
    waited = 0
    last_outcome = None
    while waited <= 60 and not connected:
        last_outcome = ctx.run_as(fx.ROLE_A, "SELECT count(*) FROM probe.records")
        if last_outcome.ok:
            connected = True
        else:
            time.sleep(2)
            waited = waited + 2
    result.step("runtime role A can read probe.records", last_outcome)
    result.fact("runtime_a_connect_wait_seconds", waited)

    # Negative check: the definer owner is not connectable.
    owner_outcome = ctx.run_as(fx.ROLE_A, "SELECT 1", user=fx.ROLE_OWNER)
    result.step("connect as owner with the runtime A token is refused", owner_outcome)
    owner_refused = owner_outcome.is_authentication_denied()
    result.fact("owner_refusal_sqlstate", owner_outcome.sqlstate)

    result.decide(
        required_failures == 0 and connected and owner_refused,
        "schema built; runtime A connects; owner is not connectable",
        "setup incomplete: required_failures=" + str(required_failures)
        + " connected=" + str(connected) + " owner_refused=" + str(owner_refused)
        + " owner_transfer_failed=" + str(owner_transfer_failed),
    )


def count_probe_roles(ctx):
    outcome = ctx.admin_run(
        "SELECT count(*) FROM pg_catalog.pg_roles WHERE rolname LIKE 'probe\\_%'"
    )
    if not outcome.ok:
        return -1
    return int(outcome.first_value())


def count_probe_mappings(ctx):
    outcome = ctx.admin_run(
        "SELECT count(*) FROM sys.iam_pg_role_mappings WHERE pg_role_name LIKE 'probe\\_%'"
    )
    if not outcome.ok:
        return -1
    return int(outcome.first_value())


def probe_teardown(ctx, result):
    result.set_invariant(
        "All synthetic objects, probe roles and IAM mappings are removed, so only the "
        "cluster itself is left for the operator to delete."
    )
    # Idempotent: allowed when the schema is absent (a half finished earlier teardown) or marked.
    state = schema_state(ctx)
    result.fact("schema_state_before_teardown", state)
    if state != "empty" and state != "marked":
        result.error("refused: the schema probe is not the phase 0 schema (state=" + state + ")")
        return
    replacements = build_replacements(ctx)
    # IAM mappings that probes may have created besides the two runtime mappings.
    extra_pairs = []
    arn_a = ctx.config.role_arns.get(fx.ROLE_A)
    arn_b = ctx.config.role_arns.get(fx.ROLE_B)
    arn_owner = ctx.config.role_arns.get(fx.ROLE_OWNER)
    for arn in (arn_a, arn_b, arn_owner):
        if arn is None:
            continue
        for role in ("probe_alias", fx.ROLE_OWNER):
            extra_pairs.append((role, arn))
    for pair in extra_pairs:
        outcome = ctx.admin_run("AWS IAM REVOKE " + pair[0] + " FROM '" + pair[1] + "'")
        result.step("revoke extra mapping of " + pair[0], outcome, "failure is fine when it was never mapped")
    dummy_arn = "arn:aws:iam::" + ctx.config.account_id + ":role/dsql-phase0/ct01-dummy-never-used"
    ctx.admin_run("AWS IAM REVOKE probe_ct01_dummy FROM '" + dummy_arn + "'")
    ctx.admin_run("DROP TABLE IF EXISTS public.rt_made")
    # Leftover helper schemas of interrupted probes (CASCADE inside probe_* only).
    for schema in EXTRA_SCHEMAS:
        outcome = ctx.admin_run("DROP SCHEMA IF EXISTS " + schema + " CASCADE")
        result.step("drop helper schema " + schema, outcome)
    # Cluster-wide changes of earlier probes are undone only when they were allowed.
    log = ctx.shared.get("cluster_wide_ddl_log", [])
    result.fact("cluster_wide_statements_this_run", len(log))
    if ctx.config.allow_cluster_wide_ddl:
        undo = ctx.admin_run("ALTER DEFAULT PRIVILEGES GRANT EXECUTE ON FUNCTIONS TO PUBLIC")
        result.step("undo: default EXECUTE for PUBLIC restored", undo)
    steps = lib.parse_sql_steps(lib.read_text_file(TEARDOWN_FILE))
    number = 0
    failed_steps = 0
    for step in steps:
        number = number + 1
        sql = lib.apply_replacements(step[0], replacements)
        outcome = ctx.admin_run(sql)
        first_line = lib.label(sql.strip().splitlines()[0], 80)
        note = ""
        if not outcome.ok:
            note = "failed (recorded)"
            failed_steps = failed_steps + 1
        result.step("step " + str(number) + ": " + first_line, outcome, note)
    schema_check = ctx.admin_run(
        "SELECT count(*) FROM pg_catalog.pg_namespace WHERE nspname LIKE 'probe%'"
    )
    result.step("schemas probe* are gone", schema_check)
    schemas_left = -1
    if schema_check.ok:
        schemas_left = int(schema_check.first_value())
    roles_left = count_probe_roles(ctx)
    mappings_left = count_probe_mappings(ctx)
    result.step("roles and mappings left", None, "roles=" + str(roles_left) + " mappings=" + str(mappings_left))
    result.fact("schemas_remaining", schemas_left)
    result.fact("probe_roles_remaining", roles_left)
    result.fact("probe_iam_mappings_remaining", mappings_left)
    result.fact("failed_optional_steps", failed_steps)
    result.decide(
        schemas_left == 0 and roles_left == 0 and mappings_left == 0,
        "schemas, probe roles and IAM mappings are gone; failed optional steps: " + str(failed_steps),
        "left behind: schemas=" + str(schemas_left) + " roles=" + str(roles_left)
        + " mappings=" + str(mappings_left) + " (-1 means the check was not possible)",
    )


PROBES_SETUP = (("SETUP", probe_setup),)
PROBES_TEARDOWN = (("TEARDOWN", probe_teardown),)
