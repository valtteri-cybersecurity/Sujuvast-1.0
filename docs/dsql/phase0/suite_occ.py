"""Suite `occ`: OC-01, OC-02, OC-06 ... OC-12 (controls 17, 19-22, 24, 27, 28, 29).

DSQL uses optimistic concurrency control with one snapshot per transaction. The
rule under test: two transactions that must not both commit have to write one
common row. Each pair is run with the common row (every round must be VALID and
EXACT: both workers connected, reached the barrier and ran their statements; exactly
one commits; the loser gets 40001 or 23505) and, where useful, without it. The
no-common-row control must show both commits at least once, otherwise the probe
has no power and its PASS is withdrawn.

Not implemented here: "password change vs old session", "MFA change vs challenge" and
"membership removal vs organization write" of the agent A inventory (OC-03, OC-04,
OC-05). They have the same shape as OC-02 and OC-06 and need the final pair matrix
of agent A (spec 17.7, item 2).
"""

import os
import threading
import time

import psycopg

import dsql_probe_lib as lib
import probe_fixtures as fx

ROUNDS = 5
CONTROL_ROUNDS = 10
# Zero-cost bound (plan section 17.16): at most 60 flood transactions per variant. The pause
# makes 60 transactions last at least 6 s, longer than the administrator's window, so the
# flood cannot run out before the administrator has finished (run_flood_variant checks it).
FLOOD_MAX_TRANSACTIONS = 60
FLOOD_PAUSE_SECONDS = 0.1
ADMIN_WINDOW_SECONDS = 0.3
ADMIN_ATTEMPTS = 3
OCC_LOSER_STATES = (lib.SQLSTATE_SERIALIZATION, lib.SQLSTATE_UNIQUE)

CALL_REDEEM = "SELECT probe.redeem_invitation(%s::bytea, %s::bigint, %s::bigint)"


class TransactionWorker(threading.Thread):
    """One transaction on its own connection, synchronised by a barrier.

    The worker runs BEGIN and its statements, waits at the barrier (so both
    workers hold their snapshot and their writes), then commits.
    """

    def __init__(self, ctx, role, statements, barrier):
        threading.Thread.__init__(self)
        self.ctx = ctx
        self.role = role
        self.statements = statements
        self.barrier = barrier
        self.connected = False
        self.reached_barrier = False
        self.barrier_broken = False
        self.statements_ok = False
        self.statement_state = ""
        self.committed = False
        self.commit_state = ""
        self.rowcounts = []

    def wait_at_barrier(self, seconds):
        try:
            self.barrier.wait(timeout=seconds)
            self.reached_barrier = True
        except threading.BrokenBarrierError:
            self.barrier_broken = True

    def run(self):
        conn = None
        try:
            conn = self.ctx.open_role(self.role)
            self.connected = True
            begin = lib.run_statement(conn, "BEGIN")
            failed = not begin.ok
            if failed:
                self.statement_state = begin.sqlstate
            for statement in self.statements:
                if failed:
                    break
                outcome = lib.run_statement(conn, statement[0], statement[1])
                self.rowcounts.append(outcome.rowcount)
                if not outcome.ok:
                    failed = True
                    self.statement_state = outcome.sqlstate
            self.statements_ok = not failed
            self.wait_at_barrier(60)
            if failed:
                lib.rollback_quietly(conn)
            else:
                commit = lib.run_statement(conn, "COMMIT")
                self.committed = commit.ok
                self.commit_state = commit.sqlstate
                if not commit.ok:
                    lib.rollback_quietly(conn)
        except psycopg.Error as exc:
            self.statement_state = lib.get_sqlstate(exc)
            self.wait_at_barrier(1)
        finally:
            if conn is not None:
                lib.close_quietly(conn)


def run_pair(ctx, role_a, statements_a, role_b, statements_b):
    barrier = threading.Barrier(2)
    worker_a = TransactionWorker(ctx, role_a, statements_a, barrier)
    worker_b = TransactionWorker(ctx, role_b, statements_b, barrier)
    worker_a.start()
    worker_b.start()
    worker_a.join(150)
    worker_b.join(150)
    return worker_a, worker_b


def judge_round(worker_a, worker_b):
    """Classify one round. Returns a dict (valid, committed, loser_state, reason)."""
    info = {"valid": False, "committed": 0, "loser_state": "", "reason": ""}
    workers = (worker_a, worker_b)
    for worker in workers:
        if not worker.connected:
            info["reason"] = "a worker could not connect (" + worker.statement_state + ")"
            return info
        if worker.barrier_broken or not worker.reached_barrier:
            info["reason"] = "the barrier broke: a worker did not reach it"
            return info
    for worker in workers:
        if not worker.statements_ok:
            if worker.statement_state != lib.SQLSTATE_SERIALIZATION:
                info["reason"] = "a statement failed with " + worker.statement_state
                return info
    info["valid"] = True
    for worker in workers:
        if worker.committed:
            info["committed"] = info["committed"] + 1
        else:
            if worker.statements_ok:
                info["loser_state"] = worker.commit_state
            else:
                info["loser_state"] = worker.statement_state
    return info


def new_stats():
    return {"rounds": 0, "invalid": 0, "exact": 0, "both": 0, "none": 0, "bad_loser": 0, "reasons": [], "loser_states": []}


def add_round(stats, info):
    """Count one judged round. EXACT means one commit and an OCC loser."""
    stats["rounds"] = stats["rounds"] + 1
    if not info["valid"]:
        stats["invalid"] = stats["invalid"] + 1
        stats["reasons"].append(info["reason"])
        return
    if info["committed"] == 2:
        stats["both"] = stats["both"] + 1
    elif info["committed"] == 0:
        stats["none"] = stats["none"] + 1
        stats["loser_states"].append(info["loser_state"])
    else:
        if info["loser_state"] in OCC_LOSER_STATES:
            stats["exact"] = stats["exact"] + 1
            stats["loser_states"].append(info["loser_state"])
        else:
            stats["bad_loser"] = stats["bad_loser"] + 1
            stats["loser_states"].append(info["loser_state"])


def all_exact(stats):
    return stats["rounds"] > 0 and stats["invalid"] == 0 and stats["exact"] == stats["rounds"]


def require_control_power(result, stats, label):
    """The no-common-row control must show both commits at least once."""
    if stats["both"] < 1:
        result.flag_problem(label + ": the control never showed both commits, so the test has no power")


def prepare(ctx, result):
    if fx.apply_baseline_grants(ctx, result) > 0:
        return False
    return fx.reset_core_rows(ctx)


def probe_oc01(ctx, result):
    result.set_invariant(
        "Double redemption: two connections redeem the same invitation token at the same time; "
        "exactly one commits, the loser gets 40001 or 23505, and exactly one consumption row exists."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    token, digest = fx.new_token_pair()
    single_id = lib.new_unique_id()
    fx.seed_invitation(ctx, single_id, 1, digest)
    conn = ctx.open_role(fx.ROLE_A)
    committed, outcomes = lib.run_transaction(conn, [(CALL_REDEEM, (token, 5, lib.new_unique_id()))])
    lib.close_quietly(conn)
    result.step("positive: a single redemption", outcomes[len(outcomes) - 1])
    stats = new_stats()
    extra_rows = 0
    round_number = 0
    while round_number < ROUNDS:
        round_number = round_number + 1
        token, digest = fx.new_token_pair()
        invitation_id = lib.new_unique_id()
        fx.seed_invitation(ctx, invitation_id, 1, digest)
        call_a = [(CALL_REDEEM, (token, 6, lib.new_unique_id()))]
        call_b = [(CALL_REDEEM, (token, 7, lib.new_unique_id()))]
        worker_a, worker_b = run_pair(ctx, fx.ROLE_A, call_a, fx.ROLE_B, call_b)
        info = judge_round(worker_a, worker_b)
        add_round(stats, info)
        rows = fx.count_rows(
            ctx, "SELECT count(*) FROM probe.invitation_consumptions WHERE invitation_id = %s", (invitation_id,)
        )
        if rows != 1:
            extra_rows = extra_rows + 1
    result.fact("stats", stats)
    result.fact("rounds_with_consumption_rows_not_one", extra_rows)
    result.decide(
        committed and all_exact(stats) and extra_rows == 0,
        "every round: one commit, an OCC loser and exactly one consumption row",
        "positive=" + str(committed) + " stats=" + str(stats) + " bad_row_counts=" + str(extra_rows),
    )


def probe_oc02(ctx, result):
    result.set_invariant(
        "Session revocation against a protected write: when both write the account fence, exactly one "
        "commits in every round. Without the common row both may commit (the control must show it)."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    variants = (("with_common_fence_row", True, ROUNDS), ("without_common_row_control", False, CONTROL_ROUNDS))
    stats_by_variant = {}
    for variant in variants:
        stats = new_stats()
        round_number = 0
        while round_number < variant[2]:
            round_number = round_number + 1
            session_id = lib.new_unique_id()
            user_id = 5
            ctx.admin_run(
                "INSERT INTO probe.sessions (id, user_id, token_digest, revoked) VALUES (%s, %s, %s, false)",
                (session_id, user_id, b"\x01" * 32),
            )
            record_id = lib.new_unique_id()
            revoke_statements = [("UPDATE probe.sessions SET revoked = true WHERE id = %s", (session_id,))]
            write_statements = [
                (
                    "INSERT INTO probe.records (id, organization_id, title, created_by_user_id) "
                    "SELECT %s, 1, 'protected', %s WHERE EXISTS "
                    "(SELECT 1 FROM probe.sessions AS s WHERE s.id = %s AND NOT s.revoked)",
                    (record_id, user_id, session_id),
                ),
            ]
            if variant[1]:
                fence = ("UPDATE probe.account_fences SET fence_version = fence_version + 1 WHERE user_id = %s", (user_id,))
                revoke_statements.append(fence)
                write_statements.append(fence)
            worker_a, worker_b = run_pair(ctx, fx.ROLE_A, revoke_statements, fx.ROLE_B, write_statements)
            add_round(stats, judge_round(worker_a, worker_b))
            ctx.admin_run("DELETE FROM probe.records WHERE id = %s", (record_id,))
            ctx.admin_run("DELETE FROM probe.sessions WHERE id = %s", (session_id,))
        stats_by_variant[variant[0]] = stats
        result.fact(variant[0], stats)
    require_control_power(result, stats_by_variant["without_common_row_control"], "OC-02")
    result.decide(
        all_exact(stats_by_variant["with_common_fence_row"]),
        "with the account-fence row every round had exactly one commit and an OCC loser",
        "a round with the common row was invalid or not exact: " + str(stats_by_variant["with_common_fence_row"]),
    )


def reset_admin_memberships(ctx, first_id):
    """Create two active admins in organization 1 (ids first_id, first_id + 1)."""
    ctx.admin_run("DELETE FROM probe.memberships WHERE organization_id = 1")
    index = 0
    while index < 2:
        ctx.admin_run(
            "INSERT INTO probe.memberships (id, organization_id, user_id, role, active, fence_version) "
            "VALUES (%s, 1, %s, 'admin', true, 1)",
            (first_id + index, 11 + index),
        )
        index = index + 1


def probe_oc06(ctx, result):
    result.set_invariant(
        "Last admin: two admins deactivate each other at the same time. With the organization row as "
        "common row exactly one commits and an admin always remains. Without it a write skew may remove "
        "both (the control must show both commits at least once)."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    variants = (("with_organization_row", True, ROUNDS), ("without_common_row_control", False, CONTROL_ROUNDS))
    stats_by_variant = {}
    zero_with_row = 0
    for variant in variants:
        stats = new_stats()
        zero_admins = 0
        round_number = 0
        while round_number < variant[2]:
            round_number = round_number + 1
            first_id = lib.new_unique_id()
            reset_admin_memberships(ctx, first_id)
            sets = []
            index = 0
            while index < 2:
                own_id = first_id + index
                statements = [
                    (
                        "UPDATE probe.memberships SET active = false, fence_version = fence_version + 1 "
                        "WHERE id = %s AND (SELECT count(*) FROM probe.memberships AS o "
                        "WHERE o.organization_id = 1 AND o.role = 'admin' AND o.active AND o.id <> %s) >= 1",
                        (own_id, own_id),
                    ),
                ]
                if variant[1]:
                    statements.append(
                        ("UPDATE probe.organizations SET security_version = security_version + 1 WHERE id = 1", None)
                    )
                sets.append(statements)
                index = index + 1
            worker_a, worker_b = run_pair(ctx, fx.ROLE_A, sets[0], fx.ROLE_B, sets[1])
            add_round(stats, judge_round(worker_a, worker_b))
            remaining = fx.count_rows(
                ctx, "SELECT count(*) FROM probe.memberships WHERE organization_id = 1 AND role = 'admin' AND active"
            )
            if remaining < 1:
                zero_admins = zero_admins + 1
        stats_by_variant[variant[0]] = stats
        result.fact(variant[0], stats)
        result.fact(variant[0] + "_rounds_without_admin", zero_admins)
        if variant[1]:
            zero_with_row = zero_admins
    ctx.admin_run("DELETE FROM probe.memberships WHERE organization_id = 1")
    require_control_power(result, stats_by_variant["without_common_row_control"], "OC-06")
    result.decide(
        zero_with_row == 0 and all_exact(stats_by_variant["with_organization_row"]),
        "with the organization row an admin always remained and every round had exactly one commit",
        "admins lost in " + str(zero_with_row) + " round(s); stats=" + str(stats_by_variant["with_organization_row"]),
    )


def probe_oc07(ctx, result):
    result.set_invariant(
        "Bootstrap against operator grant: a grant that also writes the platform guard never commits "
        "together with the bootstrap (exactly one commits). The current shape (grant writes only the "
        "account fence) must show the existing race at least once, otherwise the probe has no power."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    variants = (
        ("current_shape_grant_writes_fence_only", False, CONTROL_ROUNDS),
        ("fixed_grant_also_writes_guard", True, ROUNDS),
    )
    stats_by_variant = {}
    for variant in variants:
        stats = new_stats()
        double_admins = 0
        round_number = 0
        while round_number < variant[2]:
            round_number = round_number + 1
            ctx.admin_run("DELETE FROM probe.memberships WHERE organization_id = 2")
            insert = (
                "INSERT INTO probe.memberships (id, organization_id, user_id, role, active) "
                "SELECT %s, 2, %s, 'admin', true WHERE NOT EXISTS "
                "(SELECT 1 FROM probe.memberships AS m WHERE m.organization_id = 2 AND m.role = 'admin' AND m.active)"
            )
            guard_write = ("UPDATE probe.platform_guard SET guard_version = guard_version + 1 WHERE id = 1", None)
            bootstrap = [guard_write, (insert, (lib.new_unique_id(), 21))]
            grant = [
                ("UPDATE probe.account_fences SET fence_version = fence_version + 1 WHERE user_id = 22", None),
                (insert, (lib.new_unique_id(), 22)),
            ]
            if variant[1]:
                grant.insert(0, guard_write)
            worker_a, worker_b = run_pair(ctx, fx.ROLE_A, bootstrap, fx.ROLE_B, grant)
            add_round(stats, judge_round(worker_a, worker_b))
            admins = fx.count_rows(
                ctx, "SELECT count(*) FROM probe.memberships WHERE organization_id = 2 AND role = 'admin' AND active"
            )
            if admins > 1:
                double_admins = double_admins + 1
        stats_by_variant[variant[0]] = stats
        result.fact(variant[0], stats)
        result.fact(variant[0] + "_rounds_with_two_first_admins", double_admins)
    ctx.admin_run("DELETE FROM probe.memberships WHERE organization_id = 2")
    require_control_power(result, stats_by_variant["current_shape_grant_writes_fence_only"], "OC-07")
    result.decide(
        all_exact(stats_by_variant["fixed_grant_also_writes_guard"]),
        "the fixed shape had exactly one commit in every round (the current-shape race is in the facts)",
        "the fixed shape was invalid or not exact: " + str(stats_by_variant["fixed_grant_also_writes_guard"]),
    )


def flood_writer(ctx, stop_event, counters, marker_clock):
    """A member that writes its own membership fence in a tight loop (bounded)."""
    conn = ctx.open_role(fx.ROLE_A)
    try:
        while (not stop_event.is_set()) and counters["transactions"] < FLOOD_MAX_TRANSACTIONS:
            counters["transactions"] = counters["transactions"] + 1
            started_after_marker = marker_clock["at"] is not None
            lib.run_statement(conn, "BEGIN")
            write = lib.run_statement(
                conn,
                "UPDATE probe.memberships SET fence_version = fence_version + 1 WHERE id = 1 AND NOT EXISTS "
                "(SELECT 1 FROM probe.membership_markers AS m WHERE m.membership_id = 1)",
            )
            commit = lib.run_statement(conn, "COMMIT")
            if commit.ok and write.ok and write.rowcount == 1:
                if started_after_marker:
                    counters["writes_after_marker"] = counters["writes_after_marker"] + 1
                else:
                    counters["writes_before_marker"] = counters["writes_before_marker"] + 1
            if not commit.ok:
                counters["conflicts"] = counters["conflicts"] + 1
                lib.rollback_quietly(conn)
            time.sleep(FLOOD_PAUSE_SECONDS)
        if not stop_event.is_set():
            # The transaction bound ended the flood, not the administrator.
            counters["exhausted"] = True
    finally:
        lib.close_quietly(conn)


def admin_attempts(ctx, result, label):
    """The administrator's deactivation: up to 3 attempts, each on a new snapshot."""
    conn = ctx.open_role(fx.ROLE_B)
    succeeded_at = 0
    try:
        attempt = 0
        while attempt < ADMIN_ATTEMPTS and succeeded_at == 0:
            attempt = attempt + 1
            lib.run_statement(conn, "BEGIN")
            update = lib.run_statement(
                conn, "UPDATE probe.memberships SET active = false, fence_version = fence_version + 1 WHERE id = 1"
            )
            time.sleep(ADMIN_WINDOW_SECONDS)
            commit = lib.run_statement(conn, "COMMIT")
            result.step(label + " admin attempt " + str(attempt), commit, "update_ok=" + str(update.ok))
            if commit.ok and update.ok:
                succeeded_at = attempt
            else:
                lib.rollback_quietly(conn)
    finally:
        lib.close_quietly(conn)
    return succeeded_at


def run_flood_variant(ctx, result, label, with_marker):
    ctx.admin_run("DELETE FROM probe.membership_markers WHERE membership_id = 1")
    ctx.admin_run("DELETE FROM probe.memberships WHERE id = 1")
    ctx.admin_run(
        "INSERT INTO probe.memberships (id, organization_id, user_id, role, active, fence_version) "
        "VALUES (1, 1, 5, 'member', true, 1)"
    )
    counters = {"transactions": 0, "writes_before_marker": 0, "writes_after_marker": 0, "conflicts": 0, "exhausted": False}
    marker_clock = {"at": None}
    stop_event = threading.Event()
    thread = threading.Thread(target=flood_writer, args=(ctx, stop_event, counters, marker_clock))
    thread.start()
    marker_committed = True
    marker_conn = None
    try:
        time.sleep(1.0)
        if with_marker:
            marker_conn = ctx.open_role(fx.ROLE_B)
            marker = lib.run_statement(
                marker_conn, "INSERT INTO probe.membership_markers (membership_id, marked_by) VALUES (1, 99)"
            )
            result.step(label + " marker commit (first, before the change)", marker)
            marker_committed = marker.ok
            if marker.ok:
                marker_clock["at"] = time.monotonic()
        succeeded_at = admin_attempts(ctx, result, label)
        time.sleep(1.0)
    finally:
        # The flood must never outlive the probe, also after a load stop or Ctrl-C.
        stop_event.set()
        thread.join(60)
        if marker_conn is not None:
            lib.close_quietly(marker_conn)
    if counters["exhausted"]:
        result.flag_problem(label + ": the flood ended before the administrator had finished, so it proves nothing")
    result.fact(label + "_admin_succeeded_at_attempt", succeeded_at)
    result.fact(label + "_flood", counters)
    return succeeded_at, counters, marker_committed


def probe_oc08(ctx, result):
    result.set_invariant(
        "Starvation: a member who floods writes to its own membership fence must not be able to block "
        "the administrator's deactivation. The direct change (3 attempts) is measured; the marker-first "
        "pattern must succeed at once, the flood must have written before the marker, and no flooder "
        "transaction that starts after the marker may write."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    base_attempt, base_counters, ignored = run_flood_variant(ctx, result, "direct_change", False)
    result.fact("direct_change_starved", base_attempt == 0)
    marker_attempt, marker_counters, marker_committed = run_flood_variant(ctx, result, "marker_first", True)
    ctx.admin_run("DELETE FROM probe.membership_markers WHERE membership_id = 1")
    ctx.admin_run("DELETE FROM probe.memberships WHERE id = 1")
    if marker_counters["writes_before_marker"] < 1:
        result.flag_problem("the flooder wrote nothing before the marker: the flood was not effective")
    result.decide(
        marker_committed
        and marker_attempt == 1
        and marker_counters["writes_before_marker"] > 0
        and marker_counters["writes_after_marker"] == 0,
        "marker-first succeeded at once and no later flooder transaction could write (direct change: attempt "
        + str(base_attempt) + ", 0 means starved)",
        "marker_committed=" + str(marker_committed) + " attempt=" + str(marker_attempt)
        + " flood=" + str(marker_counters),
    )


def probe_oc09(ctx, result):
    result.set_invariant(
        "Retry after 40001 decides on a NEW snapshot: the conflicting first attempt fails, the retry "
        "reads the other writer's committed value, and no update is lost."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    initial = fx.count_rows(ctx, "SELECT security_version FROM probe.organizations WHERE id = 1")
    conn_a = ctx.open_role(fx.ROLE_A)
    conn_b = ctx.open_role(fx.ROLE_B)
    try:
        lib.require_ok(lib.run_statement(conn_a, "BEGIN"), "BEGIN")
        read = lib.require_ok(
            lib.run_statement(conn_a, "SELECT security_version FROM probe.organizations WHERE id = 1"), "A snapshot read"
        )
        seen = int(read.first_value())
        other = lib.run_statement(
            conn_b, "UPDATE probe.organizations SET security_version = security_version + 1 WHERE id = 1"
        )
        result.step("B: concurrent committed update", other)
        lib.require_ok(other, "B update")
        write = lib.run_statement(
            conn_a, "UPDATE probe.organizations SET security_version = %s WHERE id = 1", (seen + 1,)
        )
        result.step("A: update based on the stale value", write)
        commit = lib.run_statement(conn_a, "COMMIT")
        result.step("A: COMMIT", commit)
        conflict_state = write.sqlstate
        if write.ok:
            conflict_state = commit.sqlstate
        first_conflicted = (not write.ok) or (not commit.ok)
        if not commit.ok:
            lib.rollback_quietly(conn_a)
        result.fact("first_attempt_sqlstate", conflict_state)

        lib.require_ok(lib.run_statement(conn_a, "BEGIN"), "retry BEGIN")
        read_two = lib.require_ok(
            lib.run_statement(conn_a, "SELECT security_version FROM probe.organizations WHERE id = 1"), "retry read"
        )
        seen_two = int(read_two.first_value())
        lib.run_statement(
            conn_a, "UPDATE probe.organizations SET security_version = %s WHERE id = 1", (seen_two + 1,)
        )
        commit_two = lib.run_statement(conn_a, "COMMIT")
        result.step("A retry: COMMIT", commit_two)
    finally:
        lib.close_quietly(conn_a)
        lib.close_quietly(conn_b)
    final = fx.count_rows(ctx, "SELECT security_version FROM probe.organizations WHERE id = 1")
    result.fact("initial", initial)
    result.fact("final", final)
    result.decide(
        first_conflicted
        and conflict_state == lib.SQLSTATE_SERIALIZATION
        and seen_two == initial + 1
        and commit_two.ok
        and final == initial + 2,
        "the stale attempt failed with 40001, the retry saw the new value, no update lost",
        "first_conflicted=" + str(first_conflicted) + " sqlstate=" + conflict_state
        + " retry_saw=" + str(seen_two) + " final=" + str(final) + " initial=" + str(initial),
    )


def ambiguous_insert(ctx, key, marker, mode):
    """Insert one row and leave the connection in an ambiguous state. Returns whether it was applied.

    Modes: commit_then_close (COMMIT sent, graceful close), commit_then_abort (COMMIT sent, socket
    aborted), never_sent_abort (the socket is aborted BEFORE COMMIT: forced "not applied").
    """
    insert_sql = "INSERT INTO probe.records (id, organization_id, title, created_by_user_id) VALUES (%s, 1, %s, 1)"
    conn = ctx.open_role(fx.ROLE_A)
    lib.run_statement(conn, "BEGIN")
    first = lib.run_statement(conn, insert_sql, (key, marker))
    if not first.ok:
        lib.close_quietly(conn)
        raise lib.ProbeToolError("the insert of the ambiguous transaction failed (" + first.sqlstate + ")")
    if mode == "commit_then_close":
        lib.send_commit_and_abandon(conn)
    elif mode == "commit_then_abort":
        lib.send_commit_and_abort(conn)
    else:
        lib.abort_socket(conn)
    lib.close_quietly(conn)
    time.sleep(3)
    rows = fx.count_rows(ctx, "SELECT count(*) FROM probe.records WHERE id = %s", (key,))
    if rows < 0:
        raise lib.ProbeToolError("the state after the ambiguous commit could not be read")
    return rows == 1


def probe_oc10(ctx, result):
    result.set_invariant(
        "Ambiguous commit: COMMIT is sent and the connection is dropped before the answer is read "
        "(graceful close and socket abort), and, as a forced not-applied branch, dropped BEFORE COMMIT. "
        "A retry with the SAME key leaves exactly one row; a blind retry with a new key duplicates the "
        "work exactly when the first commit was applied."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    insert_sql = "INSERT INTO probe.records (id, organization_id, title, created_by_user_id) VALUES (%s, 1, %s, 1)"
    modes = ("commit_then_close", "commit_then_abort", "never_sent_abort")
    bad = 0
    applied_counts = {}
    blind_duplicates = 0
    for mode in modes:
        applied_counts[mode] = 0
        round_number = 0
        while round_number < 3:
            round_number = round_number + 1
            key = lib.new_unique_id()
            marker = "oc10-" + str(key)
            applied = ambiguous_insert(ctx, key, marker, mode)
            if applied:
                applied_counts[mode] = applied_counts[mode] + 1
            if mode == "never_sent_abort" and applied:
                bad = bad + 1
                result.step(mode, None, "uncommitted work appeared")
            retry = ctx.run_as(fx.ROLE_A, insert_sql, (key, marker))
            result.step(mode + " retry with the same key", retry, "applied_before=" + str(applied))
            if applied:
                if retry.sqlstate != lib.SQLSTATE_UNIQUE:
                    bad = bad + 1
            elif not retry.ok:
                bad = bad + 1
            rows = fx.count_rows(ctx, "SELECT count(*) FROM probe.records WHERE title = %s", (marker,))
            if rows != 1:
                bad = bad + 1
            ctx.admin_run("DELETE FROM probe.records WHERE title = %s", (marker,))

            # Control: a blind retry with a NEW key after another ambiguous transaction.
            blind_key = lib.new_unique_id()
            blind_marker = "oc10b-" + str(blind_key)
            blind_applied = ambiguous_insert(ctx, blind_key, blind_marker, mode)
            ctx.run_as(fx.ROLE_A, insert_sql, (lib.new_unique_id(), blind_marker))
            blind_rows = fx.count_rows(ctx, "SELECT count(*) FROM probe.records WHERE title = %s", (blind_marker,))
            expected = 1
            if blind_applied:
                expected = 2
                blind_duplicates = blind_duplicates + 1
            if blind_rows != expected:
                bad = bad + 1
            ctx.admin_run("DELETE FROM probe.records WHERE title = %s", (blind_marker,))
    result.fact("rounds_applied_by_mode", applied_counts)
    result.fact("blind_retry_duplicated_rounds", blind_duplicates)
    result.fact("note", "commit_then_close sends a Terminate message; commit_then_abort shuts the socket down")
    result.decide(
        bad == 0,
        "the idempotent retry always left exactly one row; the not-applied branch stayed not applied",
        str(bad) + " inconsistent round(s)",
    )


def probe_oc11(ctx, result):
    result.set_invariant(
        "Rate-limit counter (control 28): INSERT ... ON CONFLICT (bucket_id_hex) DO UPDATE from two "
        "connections on one bucket: exactly one commits, the loser retries in a new transaction, and no "
        "hit is lost (new bucket: 2 hits, existing bucket: 3 hits)."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    for sql in (
        "DROP TABLE IF EXISTS probe.rate_buckets",
        "CREATE TABLE probe.rate_buckets (bucket_id_hex text PRIMARY KEY, hits bigint NOT NULL)",
    ):
        lib.require_ok(ctx.admin_run(sql), "rate_buckets setup")
    for role in fx.RUNTIME_ROLES:
        ctx.admin_run("GRANT INSERT, UPDATE ON TABLE probe.rate_buckets TO " + role)
    upsert = (
        "INSERT INTO probe.rate_buckets AS rb (bucket_id_hex, hits) VALUES (%s, 1) "
        "ON CONFLICT (bucket_id_hex) DO UPDATE SET hits = rb.hits + 1"
    )
    probe_bucket = os.urandom(32).hex()
    serial = ctx.run_as(fx.ROLE_A, upsert, (probe_bucket,))
    result.step("positive: ON CONFLICT upsert by a role without SELECT on the table", serial)
    result.fact("on_conflict_without_select_ok", serial.ok)
    if not serial.ok:
        result.fact("select_needed_for_on_conflict", "granting SELECT on the arbiter column")
        for role in fx.RUNTIME_ROLES:
            ctx.admin_run("GRANT SELECT ON TABLE probe.rate_buckets TO " + role)
    wrong = []
    variants = (("new_bucket", False, 2), ("existing_bucket", True, 3))
    all_stats = {}
    for variant in variants:
        stats = new_stats()
        round_number = 0
        while round_number < ROUNDS:
            round_number = round_number + 1
            bucket = os.urandom(32).hex()
            if variant[1]:
                ctx.admin_run("INSERT INTO probe.rate_buckets (bucket_id_hex, hits) VALUES (%s, 1)", (bucket,))
            worker_a, worker_b = run_pair(
                ctx, fx.ROLE_A, [(upsert, (bucket,))], fx.ROLE_B, [(upsert, (bucket,))]
            )
            info = judge_round(worker_a, worker_b)
            add_round(stats, info)
            if info["valid"] and info["committed"] == 1:
                retry = ctx.run_as(fx.ROLE_B, upsert, (bucket,))
                if not retry.ok:
                    wrong.append("retry failed " + retry.sqlstate)
            hits = fx.count_rows(ctx, "SELECT hits FROM probe.rate_buckets WHERE bucket_id_hex = %s", (bucket,))
            if hits != variant[2]:
                wrong.append(variant[0] + " hits=" + str(hits) + " expected " + str(variant[2]))
        all_stats[variant[0]] = stats
        result.fact(variant[0], stats)
    result.fact("wrong_results", wrong)
    result.decide(
        all_exact(all_stats["new_bucket"]) and all_exact(all_stats["existing_bucket"]) and len(wrong) == 0 and serial.ok,
        "one commit per round, the retry succeeded and no hit was lost",
        "stats=" + str(all_stats) + " wrong=" + str(wrong) + " serial_ok=" + str(serial.ok),
    )


CLAIM_SQL = (
    "UPDATE probe.capacity_slots SET claimed_by = %s WHERE id = ("
    "SELECT s.id FROM probe.capacity_slots AS s WHERE s.claimed_by IS NULL ORDER BY random() LIMIT 1) "
    "AND claimed_by IS NULL"
)


def probe_oc12(ctx, result):
    result.set_invariant(
        "Random-slot capacity (control 29): with one free slot two concurrent claimers cannot both get "
        "it (exactly one commits, an OCC loser); with four free slots five sequential claims give four "
        "distinct slots and the fifth claim gets nothing."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    stats = new_stats()
    wrong = []
    round_number = 0
    while round_number < ROUNDS:
        round_number = round_number + 1
        ctx.admin_run("DELETE FROM probe.capacity_slots WHERE id > 0")
        index = 1
        while index <= 3:
            ctx.admin_run("INSERT INTO probe.capacity_slots (id, slot_no, claimed_by) VALUES (%s, %s, 99)", (index, index))
            index = index + 1
        ctx.admin_run("INSERT INTO probe.capacity_slots (id, slot_no, claimed_by) VALUES (4, 4, NULL)")
        worker_a, worker_b = run_pair(ctx, fx.ROLE_A, [(CLAIM_SQL, (1001,))], fx.ROLE_B, [(CLAIM_SQL, (1002,))])
        add_round(stats, judge_round(worker_a, worker_b))
        claimed = fx.count_rows(ctx, "SELECT count(*) FROM probe.capacity_slots WHERE claimed_by IN (1001, 1002)")
        if claimed != 1:
            wrong.append("slot claimed by " + str(claimed) + " claimers")
    result.fact("pair_stats", stats)
    # Sequential capacity check.
    ctx.admin_run("DELETE FROM probe.capacity_slots WHERE id > 0")
    index = 1
    while index <= 4:
        ctx.admin_run("INSERT INTO probe.capacity_slots (id, slot_no, claimed_by) VALUES (%s, %s, NULL)", (index, index))
        index = index + 1
    conn = ctx.open_role(fx.ROLE_A)
    rowcounts = []
    try:
        claim_number = 0
        while claim_number < 5:
            claim_number = claim_number + 1
            outcome = lib.run_statement(conn, CLAIM_SQL, (2000 + claim_number,))
            rowcounts.append(outcome.rowcount)
            if not outcome.ok:
                wrong.append("claim " + str(claim_number) + " failed " + outcome.sqlstate)
    finally:
        lib.close_quietly(conn)
    result.fact("sequential_rowcounts", rowcounts)
    distinct = fx.count_rows(ctx, "SELECT count(DISTINCT claimed_by) FROM probe.capacity_slots WHERE claimed_by IS NOT NULL")
    if rowcounts != [1, 1, 1, 1, 0] or distinct != 4:
        wrong.append("capacity not enforced: rowcounts=" + str(rowcounts) + " distinct=" + str(distinct))
    ctx.admin_run("DELETE FROM probe.capacity_slots WHERE id > 0")
    result.fact("wrong_results", wrong)
    result.decide(
        all_exact(stats) and len(wrong) == 0,
        "a slot was never claimed twice and the capacity was enforced",
        "stats=" + str(stats) + " wrong=" + str(wrong),
    )


PROBES = (
    ("OC-01", probe_oc01),
    ("OC-02", probe_oc02),
    ("OC-06", probe_oc06),
    ("OC-07", probe_oc07),
    ("OC-08", probe_oc08),
    ("OC-09", probe_oc09),
    ("OC-10", probe_oc10),
    ("OC-11", probe_oc11),
    ("OC-12", probe_oc12),
)
