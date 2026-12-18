"""Suite `calibration`: CAL-01, the DPU calibration of plan section 17.16 (phase P1C).

One connection at a time, at most 100 statements, in separate time windows per statement
class: connect, ddl, write (plain inserts and definer calls), read. A pause between the
windows keeps the per-minute CloudWatch usage metrics of the classes apart. A ten minute
idle window with one open connection shows whether idle time is metered.

The probe never reads a metric itself (no GetMetricData, no Cost Explorer). It prints the UTC
time window of every class. The operator reads the DPU of each window in the CloudWatch
console and types the numbers into phase_gate.py record-calibration. If no DPU metric of the
cluster is visible 30 minutes after this probe ended, the cluster is deleted.

The helper schema probe_cal is dropped at the end; the teardown drops it too.
"""

import time

import dsql_probe_lib as lib

SCHEMA = "probe_cal"
CONNECT_COUNT = 5
DDL_PAIRS = 3
INSERT_COUNT = 15
CALL_COUNT = 15
READ_COUNT = 30
WINDOW_GAP_SECONDS = 150
IDLE_SECONDS = 600

CREATE_FUNCTION_SQL = (
    "CREATE FUNCTION probe_cal.f(bigint) RETURNS bigint LANGUAGE sql SECURITY DEFINER "
    "SET search_path = pg_catalog, pg_temp AS $$ INSERT INTO probe_cal.t (id, payload) "
    "VALUES ($1, 'call') RETURNING id $$"
)


def open_window(result, windows, name):
    """Start a time window and return its record."""
    window = {"class": name, "from": lib.utc_now_text(), "to": "", "statements": 0, "failed": 0}
    windows.append(window)
    result.step("window " + name + " starts")
    return window


def close_window(result, window):
    window["to"] = lib.utc_now_text()
    result.step(
        "window " + window["class"] + " ends", None,
        "statements=" + str(window["statements"]) + " failed=" + str(window["failed"]),
    )


def count_outcome(window, outcome):
    window["statements"] = window["statements"] + 1
    if not outcome.ok:
        window["failed"] = window["failed"] + 1


def pause_between_windows():
    time.sleep(WINDOW_GAP_SECONDS)


def print_windows(windows):
    """Print the windows for the operator (times and counts only, no secret)."""
    print("")
    print("CAL-01: read the DPU (statistic Sum) of the test cluster for each window in the CloudWatch console:")
    for window in windows:
        print(
            "  " + window["class"] + ": " + window["from"] + " to " + window["to"]
            + " (" + str(window["statements"]) + " statements)",
            flush=True,
        )
    print("Wait until the metrics are visible. If none is visible after 30 minutes, delete the cluster.")


def probe_cal01(ctx, result):
    result.set_invariant(
        "Calibration only, no security claim: at most 100 statements on one connection at a time, "
        "one time window per statement class and a ten minute idle window, so that the operator "
        "can read the DPU per class from the free console metrics before any other probe runs."
    )
    windows = []
    failures = 0

    # Connect window: sequential connections, each closed before the next one opens.
    window = open_window(result, windows, "connect")
    index = 0
    while index < CONNECT_COUNT:
        conn = ctx.open_admin()
        lib.close_quietly(conn)
        window["statements"] = window["statements"] + 1
        index = index + 1
    # The one connection that every later statement uses is opened inside this window too.
    ctx.admin_conn()
    window["statements"] = window["statements"] + 1
    close_window(result, window)
    pause_between_windows()

    # DDL window: the helper schema, its table and function, and create/drop pairs.
    window = open_window(result, windows, "ddl")
    function_available = True
    setup_statements = (
        "DROP SCHEMA IF EXISTS probe_cal CASCADE",
        "CREATE SCHEMA probe_cal",
        "CREATE TABLE probe_cal.t (id bigint PRIMARY KEY, payload text)",
    )
    for sql in setup_statements:
        outcome = ctx.admin_run(sql)
        result.step("ddl: " + lib.label(sql, 70), outcome)
        count_outcome(window, outcome)
        if not outcome.ok:
            failures = failures + 1
    created = ctx.admin_run(CREATE_FUNCTION_SQL)
    result.step("ddl: create the definer function", created)
    count_outcome(window, created)
    if not created.ok:
        # Recorded, not fatal: the write window then uses plain inserts only.
        function_available = False
        window["failed"] = window["failed"] - 1
    pair = 0
    while pair < DDL_PAIRS:
        made = ctx.admin_run("CREATE TABLE probe_cal.scratch (id bigint PRIMARY KEY)")
        count_outcome(window, made)
        dropped = ctx.admin_run("DROP TABLE probe_cal.scratch")
        count_outcome(window, dropped)
        if not (made.ok and dropped.ok):
            failures = failures + 1
        pair = pair + 1
    close_window(result, window)
    result.fact("definer_function_available", function_available)
    pause_between_windows()

    # Write window: autocommit inserts and definer calls (each call inserts one row).
    window = open_window(result, windows, "write")
    number = 1
    plain_inserts = INSERT_COUNT
    if not function_available:
        plain_inserts = INSERT_COUNT + CALL_COUNT
    while number <= plain_inserts:
        outcome = ctx.admin_run("INSERT INTO probe_cal.t (id, payload) VALUES (%s, 'insert')", (number,))
        count_outcome(window, outcome)
        if not outcome.ok:
            failures = failures + 1
        number = number + 1
    if function_available:
        call = 0
        while call < CALL_COUNT:
            outcome = ctx.admin_run("SELECT probe_cal.f(%s)", (1000 + call,))
            count_outcome(window, outcome)
            if not outcome.ok:
                failures = failures + 1
            call = call + 1
    close_window(result, window)
    pause_between_windows()

    # Read window: small primary key reads.
    window = open_window(result, windows, "read")
    read = 0
    while read < READ_COUNT:
        outcome = ctx.admin_run("SELECT payload FROM probe_cal.t WHERE id = %s", (1 + (read % INSERT_COUNT),))
        count_outcome(window, outcome)
        if not outcome.ok:
            failures = failures + 1
        read = read + 1
    close_window(result, window)
    pause_between_windows()

    # Idle window: the one connection stays open and runs nothing.
    window = open_window(result, windows, "idle")
    time.sleep(IDLE_SECONDS)
    close_window(result, window)
    pause_between_windows()

    cleanup = ctx.admin_run("DROP SCHEMA IF EXISTS probe_cal CASCADE")
    result.step("cleanup: drop the helper schema (outside every window)", cleanup)
    if not cleanup.ok:
        result.flag_problem("the helper schema probe_cal could not be dropped")

    result.fact("windows", windows)
    print_windows(windows)
    if failures > 0:
        result.error("calibration failed: " + str(failures) + " statement(s) did not run; no DPU price may be derived")
        return
    result.recorded("calibration statements ran; the DPU readings of the windows are still needed")


PROBES = (("CAL-01", probe_cal01),)
