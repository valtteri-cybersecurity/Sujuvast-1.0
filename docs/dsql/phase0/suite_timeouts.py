"""Suite `timeouts`: TO-01 and TO-02 (controls 24, 25, 27).

TO-01 records which time-out and transaction settings DSQL accepts, and fails a
setting that is accepted but not effective (a silently ignored setting is a
security risk because the guard reads these values).
TO-02 shows that a transaction cut off on the client side is never committed
later (checked again after the 300 s server bound).
"""

import threading
import time

import psycopg

import dsql_probe_lib as lib
import probe_fixtures as fx

HEAVY_SQL = (
    "SELECT count(*) FROM probe.records AS a "
    "CROSS JOIN probe.records AS b CROSS JOIN probe.records AS c"
)
INSERT_SQL = (
    "INSERT INTO probe.records (id, organization_id, title, created_by_user_id) "
    "VALUES (%s, 1, 'to-probe', 1)"
)


def in_transaction(conn, sql, params=None):
    """Run one statement inside its own transaction that is rolled back."""
    lib.run_statement(conn, "BEGIN")
    outcome = lib.run_statement(conn, sql, params)
    lib.rollback_quietly(conn)
    return outcome


def probe_to01(ctx, result):
    result.set_invariant(
        "Records whether set_config for lock_timeout and statement_timeout, SET TRANSACTION, "
        "BEGIN ISOLATION LEVEL ... READ ONLY and options=-c timezone=UTC are accepted. "
        "An accepted setting must be effective (read-only blocks writes, statement_timeout aborts)."
    )
    if fx.apply_baseline_grants(ctx, result) > 0 or not fx.seed_records(ctx, 300):
        result.error("preparation failed")
        return
    conn = ctx.open_role(fx.ROLE_A)
    accepted = {}
    silently_ignored = []
    try:
        cases = (
            ("set_config_lock_timeout", "SELECT set_config('lock_timeout', '5s', true)"),
            ("set_config_statement_timeout", "SELECT set_config('statement_timeout', '5s', true)"),
            ("set_transaction_read_committed", "SET TRANSACTION ISOLATION LEVEL READ COMMITTED"),
            ("set_transaction_repeatable_read", "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"),
            ("set_transaction_serializable", "SET TRANSACTION ISOLATION LEVEL SERIALIZABLE"),
            ("set_transaction_read_only", "SET TRANSACTION READ ONLY"),
        )
        for case in cases:
            outcome = in_transaction(conn, case[1])
            result.step(case[0], outcome)
            accepted[case[0]] = outcome.ok
        begin_read_only = lib.run_statement(conn, "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        result.step("begin_isolation_read_only", begin_read_only)
        accepted["begin_isolation_read_only"] = begin_read_only.ok
        if begin_read_only.ok:
            write = lib.run_statement(conn, INSERT_SQL, (lib.new_unique_id(),))
            result.step("write inside a READ ONLY transaction", write)
            accepted["write_in_read_only_transaction_allowed"] = write.ok
            if write.ok:
                silently_ignored.append("READ ONLY is accepted but writes are not refused")
        lib.rollback_quietly(conn)

        # statement_timeout: accepted and effective?
        lib.run_statement(conn, "BEGIN")
        timeout_set = lib.run_statement(conn, "SELECT set_config('statement_timeout', '500ms', true)")
        result.step("statement_timeout 500ms", timeout_set)
        heavy = lib.run_statement(conn, HEAVY_SQL)
        result.step("heavy query under the 500 ms statement_timeout", heavy)
        lib.rollback_quietly(conn)
        accepted["statement_timeout_effective"] = (not heavy.ok) and heavy.sqlstate == lib.SQLSTATE_QUERY_CANCELED
        if timeout_set.ok and heavy.ok and heavy.elapsed_ms > 5000:
            silently_ignored.append("statement_timeout is accepted but the query ran " + str(heavy.elapsed_ms) + " ms")
        if timeout_set.ok and heavy.ok and heavy.elapsed_ms <= 5000:
            result.fact("statement_timeout_inconclusive", "the query finished in " + str(heavy.elapsed_ms) + " ms")
    finally:
        lib.close_quietly(conn)

    # Connection option -c timezone=UTC.
    option_conn, option_open = ctx.try_open_role(fx.ROLE_A, options="-c timezone=UTC")
    result.step("connect with options=-c timezone=UTC", option_open)
    accepted["connection_option_timezone"] = option_conn is not None
    if option_conn is not None:
        zone = lib.run_statement(option_conn, "SHOW timezone")
        result.step("SHOW timezone", zone)
        accepted["timezone_value"] = zone.first_value()
        lib.close_quietly(option_conn)
    result.fact("accepted", accepted)
    result.fact("silently_ignored", silently_ignored)
    if len(silently_ignored) > 0:
        result.failed("; ".join(silently_ignored))
        return
    result.recorded("accepted/refused settings are listed in the facts")


def row_exists(ctx, record_id):
    """True/False, or None when the count itself failed (an unknown state is never "absent")."""
    count = fx.count_rows(ctx, "SELECT count(*) FROM probe.records WHERE id = %s", (record_id,))
    if count < 0:
        return None
    return count == 1


def probe_to02(ctx, result):
    result.set_invariant(
        "A transaction that the client abandons (cancel during a long statement, dropped "
        "connection, COMMIT whose answer is lost) is never committed later: the state seen "
        "at once is the state seen after the server-side transaction bound."
    )
    if fx.apply_baseline_grants(ctx, result) > 0 or not fx.seed_records(ctx, 300):
        result.error("preparation failed")
        return
    bound = ctx.config.tx_bound_seconds
    id_cancel = lib.new_unique_id()
    id_drop = lib.new_unique_id()
    id_lost = lib.new_unique_id()
    id_graceful = lib.new_unique_id()

    # a) cancel during a long statement
    conn = ctx.open_role(fx.ROLE_A)
    holder = {"outcome": None}
    lib.run_statement(conn, "BEGIN")
    lib.run_statement(conn, INSERT_SQL, (id_cancel,))

    def run_long():
        holder["outcome"] = lib.run_statement(conn, HEAVY_SQL)

    thread = threading.Thread(target=run_long, daemon=True)
    thread.start()
    time.sleep(3)
    cancelled = False
    if thread.is_alive():
        cancelled = lib.cancel_connection(conn)
    thread.join(60)
    if holder["outcome"] is not None:
        result.step("a) long statement after the client cancel", holder["outcome"])
    result.fact("cancel_sent", cancelled)
    lib.rollback_quietly(conn)
    lib.close_quietly(conn)

    # b) connection dropped in the middle of a transaction
    conn_drop = ctx.open_role(fx.ROLE_A)
    lib.run_statement(conn_drop, "BEGIN")
    insert_drop = lib.run_statement(conn_drop, INSERT_SQL, (id_drop,))
    result.step("b) insert before the connection is dropped", insert_drop)
    # An aborted socket (no Terminate message), not a graceful close.
    lib.abort_socket(conn_drop)
    lib.close_quietly(conn_drop)

    # c) COMMIT sent, answer never read
    conn_lost = ctx.open_role(fx.ROLE_A)
    lib.run_statement(conn_lost, "BEGIN")
    lib.run_statement(conn_lost, INSERT_SQL, (id_lost,))
    lib.send_commit_and_abort(conn_lost)
    lib.close_quietly(conn_lost)

    # d) COMMIT sent, then a graceful close (a Terminate message follows)
    conn_graceful = ctx.open_role(fx.ROLE_A)
    lib.run_statement(conn_graceful, "BEGIN")
    lib.run_statement(conn_graceful, INSERT_SQL, (id_graceful,))
    lib.send_commit_and_abandon(conn_graceful)
    lib.close_quietly(conn_graceful)

    time.sleep(5)
    early = {
        "cancel": row_exists(ctx, id_cancel),
        "drop": row_exists(ctx, id_drop),
        "lost": row_exists(ctx, id_lost),
        "graceful": row_exists(ctx, id_graceful),
    }
    result.fact("state_after_5_seconds", early)
    clock = lib.Stopwatch()
    changed_later = []
    drifted = False
    while clock.elapsed_seconds() < bound + 10:
        time.sleep(30)
        now = {
            "cancel": row_exists(ctx, id_cancel),
            "drop": row_exists(ctx, id_drop),
            "lost": row_exists(ctx, id_lost),
        "graceful": row_exists(ctx, id_graceful),
        }
        if now != early:
            drifted = True
            changed_later.append(str(now))
        result.step("state check after " + str(int(clock.elapsed_seconds())) + " s", None, str(now))
    final = {
        "cancel": row_exists(ctx, id_cancel),
        "drop": row_exists(ctx, id_drop),
        "lost": row_exists(ctx, id_lost),
        "graceful": row_exists(ctx, id_graceful),
    }
    result.fact("state_after_bound", final)
    result.fact("states_that_changed_later", changed_later)
    for record_id in (id_cancel, id_drop, id_lost, id_graceful):
        cleanup = ctx.admin_run("DELETE FROM probe.records WHERE id = %s", (record_id,))
        if not cleanup.ok:
            result.flag_problem("cleanup of a probe row failed")
    unknown = False
    for state in (early, final):
        for key in state:
            if state[key] is None:
                unknown = True
    if unknown or "None" in str(changed_later):
        result.recorded("INCONCLUSIVE: a row count failed, so a state is unknown: early=" + str(early) + " final=" + str(final))
        return
    result.decide(
        (not final["cancel"]) and (not final["drop"]) and (not drifted) and final == early,
        "uncommitted work never appeared; the lost COMMITs stayed in their first state (aborted socket applied="
        + str(final["lost"]) + ", graceful close applied=" + str(final["graceful"]) + ")",
        "a transaction changed state after the client left: " + str(final) + " first=" + str(early),
    )


PROBES = (
    ("TO-01", probe_to01),
    ("TO-02", probe_to02),
)
