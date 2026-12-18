"""Suite `ddl`: MG-01 and MG-02 (migrations, spec 6.8 and 8).

MG-01 records the exact DDL rules of DSQL. MG-02 simulates a baseline that is
interrupted and resumed and shows that the runtime role stays unmapped (cannot
connect) until the last step and its validation are done.
"""

import time

import dsql_probe_lib as lib
import probe_fixtures as fx

MAP_WAIT_SECONDS = 120


def run_case(ctx, result, name, statements):
    """Run (sql, params) pairs in one explicit transaction; record and return the result."""
    committed, outcomes = lib.run_guarded_transaction(ctx, ctx.admin_conn(), statements)
    last = outcomes[len(outcomes) - 1]
    result.step(name, last, "committed=" + str(committed))
    return committed, last


def probe_mg01(ctx, result):
    result.set_invariant(
        "Records the exact DDL rules (several DDL in one transaction, DDL mixed with DML, "
        "CREATE INDEX ASYNC with a job wait). A failed asynchronous UNIQUE build must be "
        "detectable, otherwise a missing unique index could pass for a real one."
    )
    for name in ("mg_a", "mg_b", "mg_c", "mg_d", "mg_async", "mg_dup"):
        ctx.admin_run("DROP TABLE IF EXISTS probe." + name)
    base = ctx.admin_run("CREATE TABLE probe.mg_a (id bigint PRIMARY KEY, v integer)")
    result.step("single DDL in its own transaction", base)
    if not base.ok:
        result.error("the basic DDL failed", base.sqlstate)
        return

    two_ddl, two_ddl_last = run_case(
        ctx, result, "two DDL statements in one transaction",
        [
            ("CREATE TABLE probe.mg_b (id bigint PRIMARY KEY)", None),
            ("CREATE TABLE probe.mg_c (id bigint PRIMARY KEY)", None),
        ],
    )
    ddl_then_dml, ddl_then_dml_last = run_case(
        ctx, result, "DDL followed by DML in one transaction",
        [
            ("CREATE TABLE probe.mg_d (id bigint PRIMARY KEY)", None),
            ("INSERT INTO probe.mg_d (id) VALUES (1)", None),
        ],
    )
    dml_then_ddl, dml_then_ddl_last = run_case(
        ctx, result, "DML followed by DDL in one transaction",
        [
            ("INSERT INTO probe.mg_a (id, v) VALUES (1, 1)", None),
            ("CREATE TABLE probe.mg_b2 (id bigint PRIMARY KEY)", None),
        ],
    )
    ctx.admin_run("DROP TABLE IF EXISTS probe.mg_b2")
    result.fact("two_ddl_in_one_transaction", {"allowed": two_ddl, "sqlstate": two_ddl_last.sqlstate})
    result.fact("ddl_then_dml", {"allowed": ddl_then_dml, "sqlstate": ddl_then_dml_last.sqlstate})
    result.fact("dml_then_ddl", {"allowed": dml_then_ddl, "sqlstate": dml_then_ddl_last.sqlstate})

    # Asynchronous index with a successful build.
    ctx.admin_run("CREATE TABLE probe.mg_async (id bigint PRIMARY KEY, v integer)")
    ctx.admin_run("INSERT INTO probe.mg_async (id, v) VALUES (1, 1)")
    ctx.admin_run("INSERT INTO probe.mg_async (id, v) VALUES (2, 2)")
    ok, status, state = fx.create_async_index(
        ctx, ctx.admin_conn(), result, "async index (valid data)",
        "CREATE UNIQUE INDEX ASYNC mg_async_v_uq ON probe.mg_async (v)",
    )
    result.fact("async_index_status", status)

    # Failed asynchronous UNIQUE build: duplicates in the data.
    ctx.admin_run("CREATE TABLE probe.mg_dup (id bigint PRIMARY KEY, v integer)")
    ctx.admin_run("INSERT INTO probe.mg_dup (id, v) VALUES (1, 7)")
    ctx.admin_run("INSERT INTO probe.mg_dup (id, v) VALUES (2, 7)")
    created, failed_status, failed_state = fx.create_async_index(
        ctx, ctx.admin_conn(), result, "async UNIQUE index on duplicate data",
        "CREATE UNIQUE INDEX ASYNC mg_dup_v_uq ON probe.mg_dup (v)",
    )
    result.fact("failed_build_job_status", failed_status)
    lowered = failed_status.lower()
    job_says_failed = lowered.find("fail") >= 0 or lowered.find("error") >= 0
    index_state = ctx.admin_run(
        "SELECT i.indisvalid FROM pg_catalog.pg_index AS i JOIN pg_catalog.pg_class AS c "
        "ON c.oid = i.indexrelid WHERE c.relname = 'mg_dup_v_uq'"
    )
    result.step("catalog state of the failed unique index", index_state)
    index_missing = index_state.ok and len(index_state.rows) == 0
    index_invalid = index_state.ok and len(index_state.rows) > 0 and index_state.rows[0][0] is False
    duplicate_after = ctx.admin_run("INSERT INTO probe.mg_dup (id, v) VALUES (3, 7)")
    result.step("a third duplicate row after the failed build", duplicate_after)
    result.fact("failed_build_index_missing", index_missing)
    result.fact("failed_build_index_invalid", index_invalid)
    result.fact("duplicate_insert_accepted_after_failed_build", duplicate_after.ok)
    detectable = job_says_failed or index_missing or index_invalid or (not created)
    result.fact("failed_build_detectable", detectable)
    if not detectable and duplicate_after.ok:
        result.failed("a failed UNIQUE build cannot be told from a valid index (no uniqueness, no signal)")
        return
    result.recorded(
        "two DDL ok=" + str(two_ddl) + "; DDL+DML ok=" + str(ddl_then_dml)
        + "; DML+DDL ok=" + str(dml_then_ddl) + "; failed build detectable=" + str(detectable)
    )


BASELINE_STEPS = (
    ("mg_s1", "CREATE TABLE probe.mg_s1 (id bigint PRIMARY KEY)"),
    ("mg_s2", "CREATE TABLE probe.mg_s2 (id bigint PRIMARY KEY)"),
    ("mg_s3", "CREATE TABLE probe.mg_s3 (id bigint PRIMARY KEY)"),
    ("mg_s4", "CREATE TABLE probe.mg_s4 (id bigint PRIMARY KEY)"),
    ("mg_s5", "CREATE TABLE probe.mg_s5 (id bigint PRIMARY KEY)"),
    ("mg_s6", "CREATE TABLE probe.mg_s6 (id bigint PRIMARY KEY)"),
)


def run_baseline_steps(ctx, result, first, last):
    """Run baseline steps first..last (1-based) that are not yet recorded as done."""
    number = first
    while number <= last:
        step = BASELINE_STEPS[number - 1]
        done = fx.count_rows(ctx, "SELECT count(*) FROM probe.mg_state WHERE step = %s", (number,))
        if done == 0:
            create = ctx.admin_run(step[1])
            result.step("baseline step " + str(number) + " DDL", create)
            if create.ok or create.sqlstate in lib.ALREADY_EXISTS_STATES:
                mark = ctx.admin_run("INSERT INTO probe.mg_state (step) VALUES (%s)", (number,))
                result.step("baseline step " + str(number) + " recorded", mark)
        else:
            result.step("baseline step " + str(number) + " skipped (already done)", None)
        number = number + 1


def connect_state(ctx):
    """Try one runtime connection. Returns "connected", "refused" (authentication or
    authorization denial) or "other" (any other failure: inconclusive)."""
    conn, outcome = ctx.try_open_role(fx.ROLE_B)
    if conn is not None:
        lib.close_quietly(conn)
        return "connected", outcome
    if outcome.is_authentication_denied():
        return "refused", outcome
    return "other", outcome


def wait_until_refused(ctx, result, seconds):
    """Wait until a new runtime connection is refused. Returns the last state."""
    clock = lib.Stopwatch()
    state = "connected"
    while clock.elapsed_seconds() <= seconds:
        state, outcome = connect_state(ctx)
        if state != "connected":
            if state == "other":
                result.step("connect failed for another reason", outcome)
            return state
        time.sleep(1)
    return state


def probe_mg02(ctx, result):
    result.set_invariant(
        "While the baseline is interrupted (after step 3) and while it is resumed, the runtime "
        "role cannot connect; it can connect only after the last step and its validation. "
        "The resume does not repeat finished steps."
    )
    arn = lib.validate_role_arn(ctx.role_arn(fx.ROLE_B))
    for name in ("mg_state", "mg_s1", "mg_s2", "mg_s3", "mg_s4", "mg_s5", "mg_s6"):
        ctx.admin_run("DROP TABLE IF EXISTS probe." + name)
    state = ctx.admin_run("CREATE TABLE probe.mg_state (step integer PRIMARY KEY)")
    result.step("create the step ledger", state)
    if not state.ok:
        result.error("ledger creation failed", state.sqlstate)
        return
    fx.apply_baseline_grants(ctx, result)
    before_state, before_outcome = connect_state(ctx)
    result.step("positive control: role B connects before the unmap", before_outcome)
    if before_state != "connected":
        result.error("the positive control failed: role B cannot connect before the unmap")
        return
    unmap = ctx.admin_run("AWS IAM REVOKE " + fx.ROLE_B + " FROM '" + arn + "'")
    result.step("unmap the runtime role before the baseline", unmap)
    mapped_again = False
    connected = False
    refused_interrupted = False
    refused_resumed = False
    validated = False
    try:
        if (not unmap.ok) or wait_until_refused(ctx, result, 60) != "refused":
            result.error("could not reach the unmapped starting state (refusal with an authentication denial)")
            return
        run_baseline_steps(ctx, result, 1, 3)
        interrupted_state = wait_until_refused(ctx, result, 1)
        refused_interrupted = interrupted_state == "refused"
        result.step("interrupted after step 3: runtime connection refused", None, interrupted_state)
        run_baseline_steps(ctx, result, 1, 5)
        resumed_state = wait_until_refused(ctx, result, 1)
        refused_resumed = resumed_state == "refused"
        result.step("resumed up to step 5: runtime connection refused", None, resumed_state)
        if interrupted_state == "other" or resumed_state == "other":
            result.recorded("INCONCLUSIVE: a connect failed for a reason that is not an authentication denial")
            return
        run_baseline_steps(ctx, result, 1, 6)
        done = fx.count_rows(ctx, "SELECT count(*) FROM probe.mg_state")
        distinct = fx.count_rows(ctx, "SELECT count(DISTINCT step) FROM probe.mg_state")
        validated = done == 6 and distinct == 6
        result.fact("ledger_rows", done)
        grant = ctx.admin_run("AWS IAM GRANT " + fx.ROLE_B + " TO '" + arn + "'")
        result.step("map the runtime role after validation", grant)
        mapped_again = grant.ok
        clock = lib.Stopwatch()
        while clock.elapsed_seconds() <= MAP_WAIT_SECONDS and not connected:
            conn, outcome = ctx.try_open_role(fx.ROLE_B)
            if conn is not None:
                connected = True
                lib.close_quietly(conn)
            else:
                time.sleep(2)
        result.fact("connect_after_mapping_ms", clock.elapsed_ms())
    finally:
        if not mapped_again:
            restore = ctx.admin_run("AWS IAM GRANT " + fx.ROLE_B + " TO '" + arn + "'")
            result.step("restore the mapping", restore)
            if not restore.ok:
                result.flag_problem("the IAM mapping of role B could not be restored")
    result.decide(
        refused_interrupted and refused_resumed and validated and connected,
        "the runtime role was refused until the baseline was complete and validated",
        "interrupted_refused=" + str(refused_interrupted) + " resumed_refused=" + str(refused_resumed)
        + " validated=" + str(validated) + " connected_after_mapping=" + str(connected),
    )


PROBES = (
    ("MG-01", probe_mg01),
    ("MG-02", probe_mg02),
)
