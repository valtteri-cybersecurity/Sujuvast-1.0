"""Suite `limits`: LM-01 (documented transaction and connection limits, control 25).

Bounded load: one 3,000 row and one 3,001 row transaction, two writes of about
9.5 and 11 MiB, one transaction that is kept open for 305 s and one burst of at
most 49 connection attempts in about one second (connections are closed at
once). Foreign-key cascades are not part of the row test because PR-05 shows
whether foreign keys exist at all.
"""

import threading
import time

import dsql_probe_lib as lib
import probe_fixtures as fx

ROW_LIMIT = 3000
BIG_ROW_BYTES = 524288
OK_BIG_ROWS = 19
TOO_MANY_BIG_ROWS = 22
AGE_SECONDS = 305
CONNECTION_ATTEMPTS = 49  # plus the persistent admin connection: at most 50 in total
RATE_LIMIT_STATE = "53400"
LIMIT_STATES = ("53400", "54000", "53200", "53100", "54001", "54011", "54023")


def insert_series(conn, table, first, count, payload_sql):
    """Insert rows first..first+count-1 inside the open transaction."""
    return fx.insert_many_rows(conn, table, first, count, payload_sql)


def transaction_with_rows(ctx, result, label, table, first, count, payload_sql):
    """BEGIN, insert, COMMIT. Returns (committed, sqlstate of the failing step)."""
    conn = ctx.open_admin()
    try:
        lib.run_statement(conn, "BEGIN")
        insert = insert_series(conn, table, first, count, payload_sql)
        result.step(label + ": insert", insert)
        if not insert.ok:
            lib.rollback_quietly(conn)
            return False, insert.sqlstate
        commit = lib.run_statement(conn, "COMMIT")
        result.step(label + ": commit", commit)
        if not commit.ok:
            lib.rollback_quietly(conn)
            return False, commit.sqlstate
        return True, ""
    finally:
        lib.close_quietly(conn)


def connection_burst(ctx, result):
    """Open up to 49 connections (plus the admin connection: 50) at the same moment; return the counts."""
    ctx.get_token(fx.ROLE_A)
    barrier = threading.Barrier(CONNECTION_ATTEMPTS)
    records = []
    records_lock = threading.Lock()

    def attempt():
        try:
            barrier.wait(timeout=60)
        except threading.BrokenBarrierError:
            pass
        started = time.monotonic()
        conn, outcome = ctx.try_open_role(fx.ROLE_A)
        elapsed = int((time.monotonic() - started) * 1000)
        if conn is not None:
            lib.close_quietly(conn)
        with records_lock:
            records.append((outcome.ok, outcome.sqlstate, outcome.message, elapsed, started))

    threads = []
    index = 0
    while index < CONNECTION_ATTEMPTS:
        thread = threading.Thread(target=attempt)
        threads.append(thread)
        index = index + 1
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(120)
    succeeded = 0
    failed = 0
    other_failures = 0
    states = {}
    first_start = None
    last_start = None
    for record in records:
        if record[0]:
            succeeded = succeeded + 1
        else:
            failed = failed + 1
            if record[1] != RATE_LIMIT_STATE:
                other_failures = other_failures + 1
            key = record[1] + ": " + lib.label(record[2], 80)
            states[key] = states.get(key, 0) + 1
        if first_start is None or record[4] < first_start:
            first_start = record[4]
        if last_start is None or record[4] > last_start:
            last_start = record[4]
    window_ms = 0
    if first_start is not None:
        window_ms = int((last_start - first_start) * 1000)
    result.fact("burst_attempts", len(records))
    result.fact("burst_succeeded", succeeded)
    result.fact("burst_failed", failed)
    result.fact("burst_failure_kinds", states)
    result.fact("burst_start_window_ms", window_ms)
    result.fact("burst_failures_other_than_53400", other_failures)
    return succeeded, failed, other_failures


def probe_lm01(ctx, result):
    result.set_invariant(
        "The documented limits hold and a violation is refused, not silently truncated: "
        "3,000 rows ok / 3,001 refused, about 10 MiB ok / over 10 MiB refused, a transaction "
        "older than 300 s is ended. The connection rate behaviour (error 53400) is recorded."
    )
    ctx.admin_run("DROP TABLE IF EXISTS probe.lm_rows")
    ctx.admin_run("DROP TABLE IF EXISTS probe.lm_big")
    first = ctx.admin_run("CREATE TABLE probe.lm_rows (id bigint PRIMARY KEY, payload text)")
    second = ctx.admin_run("CREATE TABLE probe.lm_big (id bigint PRIMARY KEY, payload text)")
    if not (first.ok and second.ok):
        result.error("table setup failed", first.sqlstate + second.sqlstate)
        return
    wrong = []
    inconclusive = []

    # Rows per transaction.
    ok_rows, state_ok = transaction_with_rows(ctx, result, "3000 rows", "probe.lm_rows", 1, ROW_LIMIT, "'x'")
    result.fact("rows_3000_committed", ok_rows)
    if not ok_rows:
        wrong.append("3,000 rows were refused (" + state_ok + ")")
    over_rows, state_over = transaction_with_rows(
        ctx, result, "3001 rows", "probe.lm_rows", 100001, ROW_LIMIT + 1, "'x'"
    )
    result.fact("rows_3001_committed", over_rows)
    result.fact("rows_3001_sqlstate", state_over)
    if over_rows:
        wrong.append("3,001 rows were accepted")
    elif state_over not in LIMIT_STATES:
        inconclusive.append("3,001 rows failed with " + state_over + ", which is not a limit error")
    ctx.admin_run("DELETE FROM probe.lm_rows WHERE id <= 1500")
    ctx.admin_run("DELETE FROM probe.lm_rows WHERE id > 1500")

    # Bytes per transaction.
    payload = "repeat('x', " + str(BIG_ROW_BYTES) + ")"
    ok_big, state_big_ok = transaction_with_rows(ctx, result, "9.5 MiB", "probe.lm_big", 1, OK_BIG_ROWS, payload)
    result.fact("bytes_9_5_mib_committed", ok_big)
    if not ok_big:
        wrong.append("9.5 MiB was refused (" + state_big_ok + ")")
    over_big, state_big_over = transaction_with_rows(
        ctx, result, "11 MiB", "probe.lm_big", 1001, TOO_MANY_BIG_ROWS, payload
    )
    result.fact("bytes_11_mib_committed", over_big)
    result.fact("bytes_11_mib_sqlstate", state_big_over)
    if over_big:
        wrong.append("11 MiB was accepted")
    elif state_big_over not in LIMIT_STATES:
        inconclusive.append("11 MiB failed with " + state_big_over + ", which is not a limit error")
    ctx.admin_run("DELETE FROM probe.lm_big WHERE id > 0")

    # Transaction age.
    conn = ctx.open_admin()
    try:
        lib.run_statement(conn, "BEGIN")
        begin_read = lib.run_statement(conn, "SELECT 1")
        result.step("age test: first statement", begin_read)
        time.sleep(AGE_SECONDS)
        late = lib.run_statement(conn, "SELECT 1")
        result.step("age test: statement after " + str(AGE_SECONDS) + " s", late)
        commit = lib.run_statement(conn, "COMMIT")
        result.step("age test: COMMIT", commit)
        result.fact("age_limit_sqlstate", late.sqlstate + "|" + commit.sqlstate)
        if late.ok and commit.ok:
            wrong.append("a transaction older than 300 s was not ended")
        elif late.kind() == "connection" or (commit.kind() == "connection" and not late.ok):
            inconclusive.append("the age test ended with a lost connection, not a database error")
    finally:
        lib.close_quietly(conn)

    # Connection rate (recorded only).
    succeeded, failed, other_failures = connection_burst(ctx, result)
    result.step("connection burst", None, "succeeded=" + str(succeeded) + " failed=" + str(failed))
    if other_failures > 0:
        inconclusive.append("the burst had " + str(other_failures) + " failure(s) other than 53400 (CONFIGURED_LIMIT_EXCEEDED)")

    result.fact("limit_violations", wrong)
    result.fact("inconclusive", inconclusive)
    if len(wrong) == 0 and len(inconclusive) > 0:
        result.recorded("INCONCLUSIVE: " + "; ".join(inconclusive))
        return
    result.decide(
        len(wrong) == 0,
        "the row, byte and age limits hold; the connection burst is in the facts",
        "limits not as documented: " + "; ".join(wrong),
    )


PROBES = (("LM-01", probe_lm01),)
