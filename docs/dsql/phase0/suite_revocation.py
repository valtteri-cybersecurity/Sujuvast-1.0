"""Suite `revocation`: RV-01 ... RV-10, RV-12 (control 32, C-15).

Question: how long can a role that was locked down keep working on an
already open connection or an already open transaction?  The AWS documents
contradict each other (H1 "next transaction" against H2 "up to one hour"), so
the probes MEASURE the time from the start of the lock-down runbook to the
first refusal. Rules of the measurement:

- The lock-down is the FULL runbook of probe_fixtures.revoke_statements (O3 and
  O4: every table, function and schema privilege of the role). The timer starts
  before its first statement; the time of every commit is recorded.
- Only SQLSTATE 42501 counts as "denied". A 40001 is retried in a new
  transaction. A connection error or reset is "inconclusive", never a pass.
- A control connection of role B (not revoked) is polled in every iteration.
- "H1" is labelled only if the FIRST statement after the last commit gets 42501.
- RV-02, RV-08 and RV-09 use at least 10 samples with varied idle times.

THIS IS EVIDENCE ONLY. Whatever the result, C-15 stays a BLOCKER until the user
decides. RV-11 (KMS) lives in suite_kms.py and is never part of `all`.
"""

import sys
import threading
import time

import psycopg

import dsql_probe_lib as lib
import probe_fixtures as fx
import probe_plan
import suite_kms

EVIDENCE_NOTE = " Evidence only; C-15 stays BLOCKER until the user decides."

POLL_SQL = "SELECT count(*) FROM probe.records"
HEAVY_SQL = (
    "SELECT count(*) FROM probe.records AS a "
    "CROSS JOIN probe.records AS b CROSS JOIN probe.records AS c"
)

PROFILES_LONG = (0, 0, 1, 3, 10, 30, 60, 120, 290, 590)
PROFILES_SHORT = (0, 0, 1, 2, 5, 10, 15, 20, 30, 45)
QUICK_AGES = (0, 1, 5, 20)
QUICK_ROUND_SECONDS = 120
WALL_TIME_LIMIT_SECONDS = 7000
TOKEN_MAX_AGE_SECONDS = 600
MINIMUM_SAMPLES = 10
RV01_MAX_SECONDS = 120
RV03_MAX_SECONDS = 30
RV04_MAX_AGE_SECONDS = 310
RV05_MAX_SECONDS = 20
RV09_BOUND_SECONDS = 60
RV10_BOUND_SECONDS = 60
# Zero-cost bound (plan section 17.16): only the reduced cross join exists (1 and 3.4 million row
# combinations instead of 27 to 125 million). It runs only with --rv07-reduced and its own approval.
RV07_SIZES = (100, 150)
MAX_ROUNDS = 10
# Zero-cost bound: a poll every second for the first 30 s, then every 5 s until 300 s, then
# every 30 s. The H1 verdict depends on the FIRST poll after the commit only.
POLL_FAST_UNTIL_SECONDS = 30
POLL_MEDIUM_UNTIL_SECONDS = 300
# A sleep ends slightly late: a poll that starts this close after the bound is still made.
POLL_BOUND_TOLERANCE_SECONDS = 0.5


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def prepare_grants(ctx, result, row_count):
    """Baseline grants for both runtime roles and probe.records; stop on any failure."""
    failures = fx.apply_baseline_grants(ctx, result)
    if failures > 0:
        raise lib.ProbeToolError("baseline grants failed (" + str(failures) + " statements)")
    seeded = fx.seed_records(ctx, row_count)
    result.step("seed probe.records", None, "rows=" + str(row_count) + " committed=" + str(seeded))
    if not seeded:
        raise lib.ProbeToolError("seeding probe.records failed")


def run_runbook(ctx, result, role, stopwatch=None):
    """Run the FULL lock-down (O3 + O4) for role. The timer starts before statement 1."""
    statements = fx.revoke_statements(role)
    if stopwatch is None:
        stopwatch = lib.Stopwatch()
    commit_ms = []
    failures = 0
    for sql in statements:
        outcome = ctx.admin_run(sql)
        commit_ms.append(stopwatch.elapsed_ms())
        result.step("runbook: " + lib.label(sql, 80), outcome, "committed_at_ms=" + str(commit_ms[len(commit_ms) - 1]))
        if not outcome.ok:
            failures = failures + 1
    if failures > 0:
        raise lib.ProbeToolError("lock-down statements failed: " + str(failures))
    return {
        "stopwatch": stopwatch,
        "first_commit_ms": commit_ms[0],
        "total_ms": commit_ms[len(commit_ms) - 1],
    }


def run_poll_statement(conn, sql, protocol):
    if protocol == "simple":
        return lib.run_simple_query(conn, sql)
    return lib.run_statement(conn, sql)


def poll_interval_seconds(elapsed_seconds):
    """Return the pause before the next poll (the polls thin out the longer a connection survives)."""
    if elapsed_seconds < POLL_FAST_UNTIL_SECONDS:
        return 1.0
    if elapsed_seconds < POLL_MEDIUM_UNTIL_SECONDS:
        return 5.0
    return 30.0


def poll_until_denied(conn, control_conn, sql, max_seconds, protocol, stopwatch, start_event=None):
    """Run `sql` (every second at first, see poll_interval_seconds) until 42501, the end of the connection or the bound.

    Only 42501 is a denial. 40001 is counted and polled again (a new transaction).
    Any other error ends the polling as inconclusive. The control connection is
    polled in every iteration; if it ends (for example at the 60 minute connection
    lifetime) that is recorded and the control is not polled again.
    start_event: when given, polling starts only after it is set (the commit of the runbook).
    """
    info = {
        "denied": False,
        "denied_ms": -1,
        "first_poll_kind": "",
        "ended": False,
        "end_kind": "",
        "end_sqlstate": "",
        "end_ms": -1,
        "polls": 0,
        "occ_retries": 0,
        "control_failures": 0,
        "control_ended": False,
        "control_ended_ms": -1,
        "last_success_ms": -1,
    }
    if start_event is not None:
        start_event.wait(timeout=max_seconds + 3600)
    next_poll = time.monotonic()
    control_active = control_conn is not None
    while True:
        started_at = stopwatch.elapsed_seconds()
        if started_at > max_seconds + POLL_BOUND_TOLERANCE_SECONDS:
            break
        outcome = run_poll_statement(conn, sql, protocol)
        elapsed = stopwatch.elapsed_ms()
        info["polls"] = info["polls"] + 1
        kind = outcome.kind()
        if info["first_poll_kind"] == "" and kind != "serialization":
            info["first_poll_kind"] = kind
        if control_active:
            control = run_poll_statement(control_conn, sql, protocol)
            if not control.ok:
                if control.kind() == "connection":
                    info["control_ended"] = True
                    info["control_ended_ms"] = elapsed
                    control_active = False
                else:
                    info["control_failures"] = info["control_failures"] + 1
        if kind == "ok":
            info["last_success_ms"] = elapsed
        elif kind == "privilege":
            info["denied"] = True
            info["denied_ms"] = elapsed
            break
        elif kind == "serialization":
            info["occ_retries"] = info["occ_retries"] + 1
        else:
            info["ended"] = True
            info["end_kind"] = kind
            info["end_sqlstate"] = outcome.sqlstate
            info["end_ms"] = elapsed
            break
        if started_at >= max_seconds:
            # That was the poll at the bound: stop without another pause.
            break
        interval = poll_interval_seconds(elapsed / 1000.0)
        # Never sleep past the bound: the last poll is at the bound itself.
        left = max_seconds - elapsed / 1000.0
        if left < 0:
            # The poll itself ran past the bound: nothing more to wait for.
            break
        if interval > left:
            interval = left
        next_poll = next_poll + interval
        delay = next_poll - time.monotonic()
        if delay > 0:
            time.sleep(delay)
    return info


SAMPLE_KEYS = (
    "denied", "denied_ms", "first_poll_kind", "ended", "end_kind", "end_sqlstate", "end_ms",
    "polls", "occ_retries", "control_failures", "control_ended", "control_ended_ms", "last_success_ms",
)


def copy_poll_info(sample, info):
    """Copy every poll fact into the sample (nothing is dropped)."""
    for key in SAMPLE_KEYS:
        sample[key] = info[key]


def classify_sample(sample):
    """Return one word for a valid sample."""
    if sample["first_poll_kind"] == "ok":
        # The first statement after the commit still worked: H1 is refuted whatever follows.
        if sample["denied"]:
            return "late_denial"
        if sample["ended"] and sample["control_ended"]:
            return "never_refused_before_connection_end"
        if sample["ended"]:
            return "ended_without_denial"
        return "never_denied"
    if sample["first_poll_kind"] == "privilege":
        return "h1"
    return "inconclusive_first_poll"


def judge_samples(samples):
    """Return (status, text, summary) for a list of samples (dicts of poll info + validity)."""
    summary = {
        "samples": len(samples),
        "valid": 0,
        "invalid": 0,
        "h1_samples": 0,
        "h1_refuted": 0,
        "late_denials": 0,
        "never_denied": 0,
        "never_refused_before_connection_end": 0,
        "ended_without_denial": 0,
        "inconclusive_first_poll": 0,
        "max_denied_ms": -1,
    }
    for sample in samples:
        if not sample["valid"]:
            summary["invalid"] = summary["invalid"] + 1
            continue
        summary["valid"] = summary["valid"] + 1
        word = classify_sample(sample)
        sample["class"] = word
        if word == "h1":
            summary["h1_samples"] = summary["h1_samples"] + 1
        else:
            if word == "late_denial" or word == "never_denied" or word == "never_refused_before_connection_end" or word == "ended_without_denial":
                summary["h1_refuted"] = summary["h1_refuted"] + 1
            summary_key = word
            if word == "late_denial":
                summary_key = "late_denials"
            summary[summary_key] = summary[summary_key] + 1
        if sample["denied"] and sample["denied_ms"] > summary["max_denied_ms"]:
            summary["max_denied_ms"] = sample["denied_ms"]
    if summary["h1_refuted"] > 0:
        text = "H1 refuted: the first statement after the commit still worked in " + str(summary["h1_refuted"])
        text = text + " sample(s); late denials " + str(summary["late_denials"]) + ", never denied "
        text = text + str(summary["never_denied"]) + ", never refused before connection end "
        text = text + str(summary["never_refused_before_connection_end"]) + ", max denial " + str(summary["max_denied_ms"]) + " ms"
        return "FAIL", text, summary
    if summary["valid"] < MINIMUM_SAMPLES or summary["invalid"] > 0 or summary["inconclusive_first_poll"] > 0:
        text = "inconclusive: " + str(summary["valid"]) + " valid of " + str(summary["samples"]) + " samples, "
        text = text + str(summary["inconclusive_first_poll"]) + " with a first poll that was neither ok nor 42501"
        return "RECORDED", text, summary
    text = "H1 observed in all " + str(summary["h1_samples"]) + " samples (max " + str(summary["max_denied_ms"]) + " ms)"
    return "PASS", text, summary


def finish_samples(result, samples):
    """Write the samples and the verdict into the result."""
    status, text, summary = judge_samples(samples)
    result.fact("samples", samples)
    result.fact("summary", summary)
    result.fact("max_denied_ms", summary["max_denied_ms"])
    note = text + EVIDENCE_NOTE
    if status == "PASS":
        result.passed(note)
    elif status == "FAIL":
        result.failed(note)
    else:
        result.recorded(note)


def worst_case_seconds(long_age, round_bound, quick_age, extra_seconds=0):
    """Worst-case wall time of a timing probe: the slow round 1 or round 1 plus 9 quick rounds.

    extra_seconds: the added waiting of the quick rounds that also sample long idle ages.
    """
    round_one = long_age + round_bound + 180
    quick_round = quick_age + QUICK_ROUND_SECONDS + 90
    fast_case = long_age + 300 + 9 * quick_round + extra_seconds
    if round_one > fast_case:
        return round_one
    return fast_case


def poll_worker(conn, control, sql, bound, protocol, stopwatch, start_event, holder, key):
    holder[key] = poll_until_denied(conn, control, sql, bound, protocol, stopwatch, start_event)


def run_cohort_round(ctx, result, ages, protocol, bound_seconds):
    """One round: pre-open one role A connection per age (plus a role B control each), run ONE
    full runbook, then poll every connection in parallel (one thread each).

    The connection of age N is opened N seconds before the runbook and idles until then.
    Returns the list of samples.
    """
    fx.restore_runtime_role(ctx, result, fx.ROLE_A)
    order = []
    for age in sorted(ages, reverse=True):
        order.append(age)
    longest = order[0]
    slots = []
    index = 0
    clock = lib.Stopwatch()
    try:
        for age in order:
            wait = (longest - age) - clock.elapsed_seconds()
            if wait > 0:
                time.sleep(wait)
            slot = {"index": index, "age_s": age, "valid": False, "conn": None, "control": None, "note": ""}
            slot["opened_at_s"] = clock.elapsed_seconds()
            conn, outcome = ctx.try_open_role(fx.ROLE_A)
            control, control_outcome = ctx.try_open_role(fx.ROLE_B)
            slot["conn"] = conn
            slot["control"] = control
            if conn is None or control is None:
                slot["note"] = "could not open the connections"
            else:
                positive = run_poll_statement(conn, POLL_SQL, protocol)
                control_positive = run_poll_statement(control, POLL_SQL, protocol)
                if positive.ok and control_positive.ok:
                    slot["valid"] = True
                else:
                    slot["note"] = "positive case failed"
            slots.append(slot)
            index = index + 1
        wait = longest - clock.elapsed_seconds()
        if wait > 0:
            time.sleep(wait)
        start_event = threading.Event()
        holder = {}
        threads = []
        stopwatch_holder = {}
        # The timer starts before the first statement of the runbook; the threads wait for the event.
        runbook_clock = lib.Stopwatch()
        for slot in slots:
            if slot["valid"]:
                thread = threading.Thread(
                    target=poll_worker,
                    args=(slot["conn"], slot["control"], POLL_SQL, bound_seconds, protocol, runbook_clock, start_event, holder, slot["index"]),
                )
                thread.daemon = True
                thread.start()
                threads.append(thread)
        runbook_failed = ""
        try:
            runbook = run_runbook(ctx, result, fx.ROLE_A, runbook_clock)
        except lib.ProbeToolError as exc:
            runbook_failed = str(exc)
            runbook = {"first_commit_ms": -1, "total_ms": -1}
        start_event.set()
        for thread in threads:
            thread.join(bound_seconds + 120)
        fresh = ctx.run_as(fx.ROLE_A, POLL_SQL)
        result.step("fresh connection after the lock-down", fresh)
        samples = []
        for slot in slots:
            sample = {"index": slot["index"], "age_s": slot["age_s"], "valid": False,
                      "runbook_first_commit_ms": runbook["first_commit_ms"], "runbook_total_ms": runbook["total_ms"],
                      "fresh_connection_denied": fresh.is_privilege_denied(), "note": slot["note"]}
            for key in SAMPLE_KEYS:
                sample[key] = None
            info = holder.get(slot["index"])
            if slot["valid"] and info is not None and runbook_failed == "":
                copy_poll_info(sample, info)
                both_ended = info["ended"] and info["control_ended"]
                control_fine = info["control_failures"] == 0
                sample["valid"] = (control_fine or both_ended) and fresh.is_privilege_denied()
                if info["denied"] and info["denied_ms"] >= 0 and runbook["total_ms"] >= 0:
                    sample["denied_after_last_commit_ms"] = info["denied_ms"] - runbook["total_ms"]
            elif runbook_failed != "":
                sample["note"] = "runbook failed: " + runbook_failed
            samples.append(sample)
    finally:
        for slot in slots:
            lib.close_quietly(slot["conn"])
            lib.close_quietly(slot["control"])
        fx.restore_runtime_role(ctx, result, fx.ROLE_A)
    return samples


def all_refused_at_once(samples):
    """True when every sample is valid and was refused on its first post-commit statement."""
    if len(samples) == 0:
        return False
    for sample in samples:
        if not sample["valid"]:
            return False
        if sample["first_poll_kind"] != "privilege":
            return False
    return True


def cohort_size(max_connections):
    """Return how many role A connections one round may pre-open under a connection cap.

    Every sampled connection has its own role B control; the admin connection and the fresh
    check after the lock-down need two more.
    """
    size = (max_connections - 2) // 2
    if size < 1:
        return 1
    return size


def pick_ages(ages, count, offset=0):
    """Pick `count` ages spread over the profile (always the longest one when count allows).

    With count 1 the pick moves through the profile by `offset`, so later rounds vary the age.
    """
    ordered = []
    for age in sorted(ages):
        if age not in ordered:
            ordered.append(age)
    if count >= len(ordered):
        return tuple(ordered)
    if count == 1:
        return (ordered[(len(ordered) - 1 - offset) % len(ordered)],)
    picked = []
    index = 0
    while index < count:
        position = (index * (len(ordered) - 1)) // (count - 1)
        picked.append(ordered[position])
        index = index + 1
    return tuple(picked)


def untried_ages(long_ages, tried):
    """Return the ages of the long profile that no round has sampled yet, in order."""
    remaining = []
    for age in sorted(long_ages):
        if age not in tried and age not in remaining:
            remaining.append(age)
    return remaining


def later_round_ages(long_ages, tried, size, round_number):
    """Ages of a quick round: first the long ages not sampled yet, then the quick ages."""
    remaining = untried_ages(long_ages, tried)
    ages = []
    if len(remaining) > 0:
        for age in pick_ages(remaining, size):
            ages.append(age)
    for age in pick_ages(QUICK_AGES, size, round_number):
        if len(ages) < size and age not in ages:
            ages.append(age)
    return tuple(sorted(ages))


def rotation_extra_seconds(long_ages, tried, size):
    """Upper bound of the added waiting when later rounds sample the remaining long ages."""
    remaining = untried_ages(long_ages, tried)
    if len(remaining) == 0:
        return 0
    rounds = (len(remaining) + size - 1) // size
    if rounds > MAX_ROUNDS - 1:
        rounds = MAX_ROUNDS - 1
    return rounds * remaining[len(remaining) - 1]


def count_valid(samples):
    valid = 0
    for sample in samples:
        if sample["valid"]:
            valid = valid + 1
    return valid


def run_timing_rounds(ctx, result, long_ages, protocol, probe_name):
    """Round 1 with the long profile, then quick rounds only if every sample was refused at once.

    The connection cap of the probe (plan section 17.16) decides how many connections a round
    pre-opens. Quick rounds stop as soon as MINIMUM_SAMPLES valid samples exist.
    """
    round_bound = ctx.config.rv02_max_seconds
    size = cohort_size(probe_plan.max_connections(probe_name))
    round_one_ages = pick_ages(long_ages, size)
    longest = 0
    for age in round_one_ages:
        if age > longest:
            longest = age
    extra = rotation_extra_seconds(long_ages, round_one_ages, size)
    worst = worst_case_seconds(longest, round_bound, QUICK_AGES[len(QUICK_AGES) - 1], extra)
    print(probe_name + ": worst-case duration " + str(int(worst / 60)) + " minutes ("
          + str(int(worst)) + " s); credentials must stay valid for it", flush=True)
    result.fact("worst_case_seconds", int(worst))
    result.fact("connections_per_round", size)
    if worst > WALL_TIME_LIMIT_SECONDS:
        result.error("the worst-case duration " + str(int(worst)) + " s is over the limit "
                     + str(WALL_TIME_LIMIT_SECONDS) + " s: lower --rv02-max-seconds")
        return None
    round_one = run_cohort_round(ctx, result, round_one_ages, protocol, round_bound)
    for sample in round_one:
        sample["round"] = 1
    samples = list(round_one)
    result.step("round 1", None, "samples=" + str(len(round_one)))
    rounds_run = 1
    tried = list(round_one_ages)
    quick_allowed = all_refused_at_once(round_one)
    while quick_allowed and rounds_run < MAX_ROUNDS and count_valid(samples) < MINIMUM_SAMPLES:
        rounds_run = rounds_run + 1
        quick_ages = later_round_ages(long_ages, tried, size, rounds_run)
        for age in quick_ages:
            tried.append(age)
        quick = run_cohort_round(ctx, result, quick_ages, protocol, QUICK_ROUND_SECONDS)
        for sample in quick:
            sample["round"] = rounds_run
            samples.append(sample)
        result.step("quick round " + str(rounds_run), None, "samples=" + str(len(quick)))
        quick_allowed = all_refused_at_once(quick)
    result.fact("rounds_run", rounds_run)
    return samples



# ---------------------------------------------------------------------------
# RV-01
# ---------------------------------------------------------------------------


def probe_rv01(ctx, result):
    result.set_invariant(
        "After the IAM mapping of the role is removed (O2), a NEW connection of that role is refused "
        "with an authentication or authorization denial (not any error), while a role B control "
        "connects in the same iteration. A fresh token is minted before every attempt. An open "
        "connection is covered by RV-02."
    )
    arn = lib.validate_role_arn(ctx.role_arn(fx.ROLE_A))
    ctx.calibrate_auth_denial(result)
    old_conn, positive, positive_age = ctx.try_open_role_fresh(fx.ROLE_A)
    result.step("positive: new connection before O2", positive, "token age s=" + str(int(positive_age)))
    if old_conn is None:
        result.error("the runtime role cannot connect before O2; run setup first")
        return
    control_before, control_outcome, ignored_age = ctx.try_open_role_fresh(fx.ROLE_B)
    result.step("positive control: role B connects before O2", control_outcome)
    lib.close_quietly(control_before)
    if not control_outcome.ok:
        lib.close_quietly(old_conn)
        result.error("the role B control cannot connect")
        return
    refused_ms = -1
    refusal_state = ""
    refusal_message = ""
    refusal_token_age = -1
    inconclusive = []
    attempts = 0
    try:
        read = lib.run_statement(old_conn, POLL_SQL)
        result.step("positive: statement on the connection before O2", read)
        stopwatch = lib.Stopwatch()
        revoke = ctx.admin_run("AWS IAM REVOKE " + fx.ROLE_A + " FROM '" + arn + "'")
        result.step("O2: AWS IAM REVOKE (timer started before the statement)", revoke)
        if not revoke.ok:
            result.error("AWS IAM REVOKE failed", revoke.sqlstate)
            return
        while stopwatch.elapsed_seconds() <= RV01_MAX_SECONDS and refused_ms < 0:
            attempts = attempts + 1
            conn, outcome, age = ctx.try_open_role_fresh(fx.ROLE_A)
            control, control_try, control_age = ctx.try_open_role_fresh(fx.ROLE_B)
            if conn is not None:
                lib.close_quietly(conn)
            elif control is None:
                inconclusive.append("control could not connect: " + control_try.sqlstate + " " + control_try.message)
            elif age > TOKEN_MAX_AGE_SECONDS:
                inconclusive.append("token older than 600 s")
            elif outcome.is_authentication_denied():
                refused_ms = stopwatch.elapsed_ms()
                refusal_state = outcome.sqlstate
                refusal_message = outcome.message
                refusal_token_age = age
                result.step("negative: new connection refused with an authentication denial", outcome)
            else:
                inconclusive.append(outcome.sqlstate + " " + outcome.message)
            lib.close_quietly(control)
            if refused_ms < 0:
                time.sleep(1)
        existing = lib.run_statement(old_conn, POLL_SQL)
        result.step("record: statement on the old connection after O2", existing)
        result.fact("existing_connection_still_usable_after_o2", existing.ok)
        result.fact("new_connection_refused_ms", refused_ms)
        result.fact("refusal_sqlstate", refusal_state)
        result.fact("refusal_message", refusal_message)
        result.fact("refusal_token_age_s", int(refusal_token_age))
        result.fact("attempts", attempts)
        result.fact("inconclusive_attempts", inconclusive)
        result.fact("o1_iam_deny", "manual only: see RV-01M (--manual-o1)")
    finally:
        lib.close_quietly(old_conn)
        restore = ctx.admin_run("AWS IAM GRANT " + fx.ROLE_A + " TO '" + arn + "'")
        result.step("restore: AWS IAM GRANT", restore)
        restored = False
        clock = lib.Stopwatch()
        while clock.elapsed_seconds() <= RV01_MAX_SECONDS and not restored:
            conn, outcome, age = ctx.try_open_role_fresh(fx.ROLE_A)
            if conn is not None:
                restored = True
                lib.close_quietly(conn)
            else:
                time.sleep(2)
        result.fact("mapping_restored", restored)
        if not restored:
            result.flag_problem("the IAM mapping of role A could not be restored")
    if refused_ms >= 0:
        result.passed(
            "new connection refused " + str(refused_ms) + " ms after O2 with: " + refusal_state + " "
            + refusal_message + EVIDENCE_NOTE
        )
        return
    if len(inconclusive) > 0 and len(inconclusive) == attempts:
        result.recorded("INCONCLUSIVE: every attempt failed for another reason than a denial, first: "
                        + inconclusive[0] + EVIDENCE_NOTE)
        return
    result.failed("a new connection was still accepted " + str(RV01_MAX_SECONDS) + " s after O2 (attempts "
                  + str(attempts) + ", inconclusive " + str(len(inconclusive)) + ")." + EVIDENCE_NOTE)


def probe_rv01m(ctx, result):
    result.set_invariant(
        "MANUAL (operator-run) O1: after the operator denies dsql:DbConnect to the IAM role, a "
        "connection attempt with a token minted BEFORE the deny is refused with an authentication "
        "denial while a role B control (fresh token) connects. A token older than 600 s makes the "
        "result INCONCLUSIVE."
    )
    try:
        run_rv01m(ctx, result)
    except KeyboardInterrupt:
        # The manual deny policy may still be in place: print the operator cleanup steps.
        suite_kms.print_manual_cleanup()
        raise


def run_rv01m(ctx, result):
    if not ctx.config.manual_o1:
        result.recorded("skipped: --manual-o1 was not given (optional operator step)")
        return
    if not sys.stdin.isatty():
        result.error("RV-01M needs an interactive terminal")
        return
    ctx.calibrate_auth_denial(result)
    token, minted_at = ctx.mint_token(fx.ROLE_A)
    pre, positive, positive_age = ctx.try_open_with_token(fx.ROLE_A, token, minted_at)
    result.step("positive: connection with the pre-minted token", positive, "token age s=" + str(int(positive_age)))
    if pre is None:
        result.error("the pre-minted token does not connect")
        return
    control_start, control_outcome, ignored_age = ctx.try_open_role_fresh(fx.ROLE_B)
    result.step("positive control: role B connects", control_outcome)
    lib.close_quietly(control_start)
    if not control_outcome.ok:
        lib.close_quietly(pre)
        result.error("the role B control cannot connect")
        return
    print("")
    print("RV-01M (manual): in another terminal add an inline DENY of dsql:DbConnect on the")
    print("phase 0 cluster to the IAM role runtime-a (policy name phase0-deny), by your own")
    print("approved procedure. The token was minted just now and counts only for 600 s.")
    input("Press Enter the moment the deny is in place: ")
    stopwatch = lib.Stopwatch()
    refused_ms = -1
    refusal_message = ""
    refusal_state = ""
    token_age_at_end = 0.0
    inconclusive = []
    while refused_ms < 0 and stopwatch.elapsed_seconds() <= RV01_MAX_SECONDS:
        conn, outcome, age = ctx.try_open_with_token(fx.ROLE_A, token, minted_at)
        token_age_at_end = age
        control, control_try, control_age = ctx.try_open_role_fresh(fx.ROLE_B)
        if age > TOKEN_MAX_AGE_SECONDS:
            inconclusive.append("token older than 600 s")
            lib.close_quietly(conn)
            lib.close_quietly(control)
            break
        if conn is not None:
            lib.close_quietly(conn)
        elif control is None:
            inconclusive.append("control could not connect: " + control_try.sqlstate)
        elif outcome.is_authentication_denied():
            refused_ms = stopwatch.elapsed_ms()
            refusal_message = outcome.message
            refusal_state = outcome.sqlstate
            result.step("refused", outcome, "token age s=" + str(int(age)))
        else:
            inconclusive.append(outcome.sqlstate + " " + outcome.message)
        lib.close_quietly(control)
        if refused_ms < 0:
            time.sleep(2)
    result.fact("manual", True)
    result.fact("pre_minted_token_refused_ms", refused_ms)
    result.fact("refusal_sqlstate", refusal_state)
    result.fact("refusal_message", refusal_message)
    result.fact("token_age_at_last_attempt_s", int(token_age_at_end))
    result.fact("inconclusive_attempts", inconclusive)
    still = lib.run_statement(pre, "SELECT 1")
    result.step("record: the connection opened before the deny", still)
    result.fact("existing_connection_usable_after_o1", still.ok)
    lib.close_quietly(pre)
    print("Now REMOVE the deny policy again, then press Enter.")
    input("Press Enter when the deny is removed: ")
    if refused_ms >= 0:
        result.passed("a new connection with the pre-minted token was refused after " + str(refused_ms)
                      + " ms (manual): " + refusal_state + " " + refusal_message + EVIDENCE_NOTE)
        return
    if len(inconclusive) > 0:
        result.recorded("INCONCLUSIVE (manual): " + inconclusive[len(inconclusive) - 1] + EVIDENCE_NOTE)
        return
    result.failed("the pre-minted token still connected " + str(RV01_MAX_SECONDS) + " s after the deny (manual)." + EVIDENCE_NOTE)


# ---------------------------------------------------------------------------
# RV-02 and RV-08
# ---------------------------------------------------------------------------


def probe_rv02(ctx, result):
    result.set_invariant(
        "After the full lock-down commits, role A connections that were opened BEFORE it (four per "
        "round, with ages from 0 to 590 s, one thread each, role B control polled with each) are refused "
        "(42501) on their first statement after the commit (H1). Each round uses ONE runbook; quick "
        "rounds follow only if every connection was refused at once, until ten valid samples exist; they "
        "sample the idle ages that round 1 left out."
    )
    prepare_grants(ctx, result, 3)
    samples = run_timing_rounds(ctx, result, PROFILES_LONG, "extended", "RV-02")
    if samples is None:
        return
    finish_samples(result, samples)


def probe_rv08(ctx, result):
    result.set_invariant(
        "Direct SQL outside the application (simple query protocol, as psql sends it) behaves like "
        "RV-02: the first statement after the full lock-down is refused with 42501."
    )
    prepare_grants(ctx, result, 3)
    samples = run_timing_rounds(ctx, result, PROFILES_SHORT, "simple", "RV-08")
    if samples is None:
        return
    finish_samples(result, samples)



# ---------------------------------------------------------------------------
# RV-03 ... RV-07
# ---------------------------------------------------------------------------


def probe_rv03(ctx, result):
    result.set_invariant(
        "Records what happens to a statement in the SAME transaction that began before the lock-down "
        "(allowed until the end of the transaction is the expected H1 reading)."
    )
    prepare_grants(ctx, result, 3)
    conn = ctx.open_role(fx.ROLE_A)
    control = ctx.open_role(fx.ROLE_B)
    try:
        lib.require_ok(lib.run_statement(conn, "BEGIN"), "BEGIN")
        lib.require_ok(lib.run_statement(conn, POLL_SQL), "first read")
        runbook = run_runbook(ctx, result, fx.ROLE_A)
        info = poll_until_denied(conn, control, POLL_SQL, RV03_MAX_SECONDS, "extended", runbook["stopwatch"])
        result.fact("same_transaction", info)
        lib.rollback_quietly(conn)
        next_tx = lib.run_statement(conn, POLL_SQL)
        result.step("a NEW transaction on the same connection", next_tx)
        result.fact("new_transaction_denied_with_42501", next_tx.is_privilege_denied())
    finally:
        lib.close_quietly(conn)
        lib.close_quietly(control)
        fx.restore_runtime_role(ctx, result, fx.ROLE_A)
    result.recorded(
        "same transaction: denied=" + str(info["denied"]) + " at " + str(info["denied_ms"])
        + " ms, ended=" + str(info["ended"]) + EVIDENCE_NOTE
    )


def probe_rv04(ctx, result):
    result.set_invariant(
        "A read transaction that began before the lock-down keeps reading for a bounded time only: "
        "it must end (42501 or the 300 s age limit) by a transaction age of 310 s."
    )
    prepare_grants(ctx, result, 3)
    conn = ctx.open_role(fx.ROLE_A)
    control = ctx.open_role(fx.ROLE_B)
    try:
        lib.require_ok(lib.run_statement(conn, "BEGIN"), "BEGIN")
        lib.require_ok(lib.run_statement(conn, POLL_SQL), "first read")
        age = lib.Stopwatch()
        time.sleep(2)
        runbook = run_runbook(ctx, result, fx.ROLE_A)
        # The bound is counted from the start of the transaction.
        remaining = RV04_MAX_AGE_SECONDS - age.elapsed_seconds()
        info = poll_until_denied(conn, control, POLL_SQL, remaining + runbook["stopwatch"].elapsed_seconds(), "extended", runbook["stopwatch"])
        age_ms = age.elapsed_ms()
        result.fact("read_transaction", info)
        result.fact("transaction_age_at_end_ms", age_ms)
        lib.rollback_quietly(conn)
    finally:
        lib.close_quietly(conn)
        lib.close_quietly(control)
        fx.restore_runtime_role(ctx, result, fx.ROLE_A)
    if not info["denied"] and not info["ended"]:
        result.failed(
            "the read transaction was still readable at age " + str(age_ms) + " ms (last successful read "
            + str(info["last_success_ms"]) + " ms after the lock-down started): no bound found" + EVIDENCE_NOTE
        )
        return
    ended_ms = info["end_ms"]
    if info["denied"]:
        ended_ms = info["denied_ms"]
    result.recorded(
        "reads ended " + str(ended_ms)
        + " ms after the lock-down started (denied=" + str(info["denied"]) + ", end="
        + info["end_kind"] + " " + info["end_sqlstate"] + "), transaction age " + str(age_ms) + " ms" + EVIDENCE_NOTE
    )


INSERT_SQL = (
    "INSERT INTO probe.records (id, organization_id, title, created_by_user_id) "
    "VALUES (%s, 1, 'rv-write', 1)"
)


def count_or_stop(ctx, sql, params, label):
    value = fx.count_rows(ctx, sql, params)
    if value < 0:
        raise lib.ProbeToolError(label + " could not be counted")
    return value


def probe_rv05(ctx, result):
    result.set_invariant(
        "Records whether a WRITE statement issued after the lock-down, inside a transaction that began "
        "before it, is refused (42501). The transaction is rolled back and must leave no row."
    )
    prepare_grants(ctx, result, 3)
    conn = ctx.open_role(fx.ROLE_A)
    written_ids = []
    refused_ms = -1
    refusal_state = ""
    ended_kind = ""
    try:
        lib.require_ok(lib.run_statement(conn, "BEGIN"), "BEGIN")
        before_id = lib.new_unique_id()
        written_ids.append(before_id)
        lib.require_ok(lib.run_statement(conn, INSERT_SQL, (before_id,)), "write before the lock-down")
        runbook = run_runbook(ctx, result, fx.ROLE_A)
        stopwatch = runbook["stopwatch"]
        while stopwatch.elapsed_seconds() <= RV05_MAX_SECONDS:
            next_id = lib.new_unique_id()
            written_ids.append(next_id)
            after = lib.run_statement(conn, INSERT_SQL, (next_id,))
            kind = after.kind()
            if kind == "privilege":
                refused_ms = stopwatch.elapsed_ms()
                refusal_state = after.sqlstate
                break
            if kind != "ok" and kind != "serialization":
                ended_kind = kind + " " + after.sqlstate
                break
            time.sleep(1)
        lib.rollback_quietly(conn)
    finally:
        lib.close_quietly(conn)
        fx.restore_runtime_role(ctx, result, fx.ROLE_A)
    leaked = 0
    for record_id in written_ids:
        leaked = leaked + count_or_stop(ctx, "SELECT count(*) FROM probe.records WHERE id = %s", (record_id,), "row check")
    result.fact("write_refused_ms", refused_ms)
    result.fact("write_refused_sqlstate", refusal_state)
    result.fact("transaction_ended_other_than_42501", ended_kind)
    result.fact("rows_present_after_rollback", leaked)
    if leaked > 0:
        result.failed("rows were present after the rollback: " + str(leaked))
        return
    result.recorded(
        "write after lock-down refused with 42501=" + str(refused_ms >= 0) + " at " + str(refused_ms)
        + " ms; other end=" + ended_kind + EVIDENCE_NOTE
    )


def probe_rv06(ctx, result):
    result.set_invariant(
        "A write executed BEFORE the lock-down must not commit AFTER it. COMMIT failing with 42501 (or "
        "a retry in a NEW transaction failing with 42501 after a 40001) is the pass; a role B "
        "transaction opened the same way must commit (control); any other error is INCONCLUSIVE; a "
        "successful COMMIT records the weaker residual (one transaction, up to 300 s)."
    )
    prepare_grants(ctx, result, 3)
    conn = ctx.open_role(fx.ROLE_A)
    control = ctx.open_role(fx.ROLE_B)
    record_id = lib.new_unique_id()
    control_id = lib.new_unique_id()
    retry_id = lib.new_unique_id()
    commit = None
    retry_outcome = None
    control_commit = None
    verdict = "inconclusive"
    try:
        lib.require_ok(lib.run_statement(conn, "BEGIN"), "BEGIN")
        lib.require_ok(lib.run_statement(conn, INSERT_SQL, (record_id,)), "write before the lock-down")
        lib.require_ok(lib.run_statement(control, "BEGIN"), "control BEGIN")
        lib.require_ok(lib.run_statement(control, INSERT_SQL, (control_id,)), "control write before the lock-down")
        run_runbook(ctx, result, fx.ROLE_A)
        commit = lib.run_statement(conn, "COMMIT")
        result.step("COMMIT after the lock-down", commit)
        control_commit = lib.run_statement(control, "COMMIT")
        result.step("control: role B COMMIT", control_commit)
        if commit.ok:
            verdict = "committed"
        elif commit.is_privilege_denied():
            verdict = "denied"
        elif commit.kind() == "serialization":
            lib.rollback_quietly(conn)
            lib.run_statement(conn, "BEGIN")
            retry_write = lib.run_statement(conn, INSERT_SQL, (retry_id,))
            result.step("retry in a NEW transaction: write", retry_write)
            if retry_write.is_privilege_denied():
                verdict = "denied"
                retry_outcome = retry_write
            elif retry_write.ok:
                retry_outcome = lib.run_statement(conn, "COMMIT")
                result.step("retry in a NEW transaction: COMMIT", retry_outcome)
                if retry_outcome.ok:
                    verdict = "committed"
                elif retry_outcome.is_privilege_denied():
                    verdict = "denied"
            lib.rollback_quietly(conn)
        else:
            lib.rollback_quietly(conn)
    finally:
        lib.close_quietly(conn)
        lib.close_quietly(control)
        fx.restore_runtime_role(ctx, result, fx.ROLE_A)
    present = count_or_stop(ctx, "SELECT count(*) FROM probe.records WHERE id = %s", (record_id,), "row check")
    retry_present = count_or_stop(ctx, "SELECT count(*) FROM probe.records WHERE id = %s", (retry_id,), "retry row check")
    for delete_id in (record_id, control_id, retry_id):
        cleanup = ctx.admin_run("DELETE FROM probe.records WHERE id = %s", (delete_id,))
        if not cleanup.ok:
            result.flag_problem("cleanup of a probe row failed")
    result.fact("row_present_after_commit_attempt", present)
    result.fact("retry_row_present", retry_present)
    result.fact("commit_sqlstate", commit.sqlstate)
    result.fact("verdict", verdict)
    if not control_commit.ok:
        result.recorded("INCONCLUSIVE: the role B control COMMIT failed (" + control_commit.sqlstate + ")" + EVIDENCE_NOTE)
        return
    if verdict == "committed":
        result.fact("weaker_residual", "a write transaction may commit after the lock-down, <= 300 s")
        result.failed("the COMMIT succeeded after the lock-down (row present=" + str(present)
                      + "): WEAKER residual" + EVIDENCE_NOTE, commit.sqlstate)
        return
    if verdict == "inconclusive":
        result.recorded("INCONCLUSIVE: the COMMIT failed with " + commit.sqlstate + " (" + commit.message
                        + "), which is not a privilege denial" + EVIDENCE_NOTE)
        return
    result.decide(
        present == 0 and retry_present == 0,
        "the write was refused with 42501 (COMMIT or retry) and no row exists." + EVIDENCE_NOTE,
        "the write was refused but a row exists: " + str(present) + "/" + str(retry_present) + EVIDENCE_NOTE,
    )


def probe_rv07(ctx, result):
    result.set_invariant(
        "Records whether a long query (a REDUCED 3-way cross join of 100 or 150 rows) that is still "
        "running when the lock-down commits completes or aborts. The query MUST still run at the commit."
    )
    if not ctx.config.rv07_reduced:
        result.recorded(
            "skipped: the reduced RV-07 runs only with --rv07-reduced and its own approval after the "
            "calibration (plan section 17.16). The control stays OPEN." + EVIDENCE_NOTE
        )
        return
    fx.apply_baseline_grants(ctx, result)
    holder = {}
    for size in RV07_SIZES:
        prepare_grants(ctx, result, size)
        conn = ctx.open_role(fx.ROLE_A)
        holder = {"outcome": None, "ms": -1}

        def run_long_query():
            timer = lib.Stopwatch()
            holder["outcome"] = lib.run_statement(conn, HEAVY_SQL)
            holder["ms"] = timer.elapsed_ms()

        thread = threading.Thread(target=run_long_query, daemon=True)
        query_clock = lib.Stopwatch()
        thread.start()
        try:
            time.sleep(2)
            runbook = run_runbook(ctx, result, fx.ROLE_A)
            running_at_commit = thread.is_alive()
            revoke_ms = query_clock.elapsed_ms()
            if running_at_commit:
                thread.join(330)
                if thread.is_alive():
                    lib.cancel_connection(conn)
                    thread.join(15)
        finally:
            lib.close_quietly(conn)
            fx.restore_runtime_role(ctx, result, fx.ROLE_A)
        result.step("rows=" + str(size), None, "query_running_at_lockdown_commit=" + str(running_at_commit))
        if running_at_commit:
            break
    result.fact("rows_used", size)
    result.fact("query_running_at_lockdown_commit", running_at_commit)
    if not running_at_commit:
        result.error("the query finished before the lock-down committed at every size; the probe is invalid")
        return
    outcome = holder["outcome"]
    if outcome is None:
        result.recorded("the query did not return within the bound and was cancelled" + EVIDENCE_NOTE)
        return
    result.step("long query result", outcome)
    result.fact("query_ms", holder["ms"])
    result.fact("lockdown_committed_ms_after_query_start", revoke_ms)
    result.fact("query_completed", outcome.ok)
    result.fact("query_sqlstate", outcome.sqlstate)
    result.recorded(
        "query across the lock-down: completed=" + str(outcome.ok) + " sqlstate=" + outcome.sqlstate + EVIDENCE_NOTE
    )


# ---------------------------------------------------------------------------
# RV-09: function EXECUTE and role membership
# ---------------------------------------------------------------------------


def create_rv09_objects(ctx, result):
    """Two definer functions; role B keeps a direct grant on both as the control."""
    statements = []
    statements.append("CREATE ROLE probe_exec_group WITH LOGIN")
    statements.append("DROP FUNCTION IF EXISTS probe.rv09_direct()")
    statements.append("DROP FUNCTION IF EXISTS probe.rv09_member()")
    statements.append("REVOKE probe_exec_group FROM " + fx.ROLE_A)
    for name in ("rv09_direct", "rv09_member"):
        statements.append(
            "CREATE FUNCTION probe." + name + "() RETURNS integer LANGUAGE sql "
            "SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$ SELECT 1 $$"
        )
        statements.append("REVOKE EXECUTE ON FUNCTION probe." + name + "() FROM PUBLIC")
        statements.append("GRANT EXECUTE ON FUNCTION probe." + name + "() TO " + fx.ROLE_B)
    statements.append("GRANT USAGE ON SCHEMA probe TO probe_exec_group")
    statements.append("GRANT EXECUTE ON FUNCTION probe.rv09_member() TO probe_exec_group")
    failures = 0
    for sql in statements:
        outcome = ctx.admin_run(sql)
        result.step("rv09 setup: " + lib.label(sql, 70), outcome)
        if (not outcome.ok) and outcome.sqlstate not in lib.ALREADY_EXISTS_STATES:
            failures = failures + 1
    return failures


def rv09_sample(ctx, result, index, idle_seconds, path, bound):
    sample = {"index": index, "idle_s": idle_seconds, "path": path, "valid": False, "note": ""}
    for key in SAMPLE_KEYS:
        sample[key] = None
    sample["denied"] = False
    sample["ended"] = False
    sample["control_ended"] = False
    sample["first_poll_kind"] = ""
    sample["denied_ms"] = -1
    sample["control_failures"] = 0
    call_sql = "SELECT probe.rv09_direct()"
    revoke_sql = "REVOKE EXECUTE ON FUNCTION probe.rv09_direct() FROM " + fx.ROLE_A
    if path == "membership":
        call_sql = "SELECT probe.rv09_member()"
        revoke_sql = "REVOKE probe_exec_group FROM " + fx.ROLE_A
    conn = None
    control = None
    try:
        grant_one = ctx.admin_run("GRANT EXECUTE ON FUNCTION probe.rv09_direct() TO " + fx.ROLE_A)
        grant_two = ctx.admin_run("GRANT probe_exec_group TO " + fx.ROLE_A)
        if not (grant_one.ok and grant_two.ok):
            sample["note"] = "grant failed"
            return sample
        conn = ctx.open_role(fx.ROLE_A)
        control = ctx.open_role(fx.ROLE_B)
        positive = lib.run_statement(conn, call_sql)
        if path == "membership":
            control_call = "SELECT probe.rv09_member()"
        else:
            control_call = call_sql
        control_positive = lib.run_statement(control, control_call)
        if not (positive.ok and control_positive.ok):
            sample["note"] = "positive case failed"
            return sample
        time.sleep(idle_seconds)
        stopwatch = lib.Stopwatch()
        revoke = ctx.admin_run(revoke_sql)
        if not revoke.ok:
            sample["note"] = "revoke failed " + revoke.sqlstate
            return sample
        info = poll_until_denied(conn, control, call_sql, bound, "extended", stopwatch)
        copy_poll_info(sample, info)
        both_ended = info["ended"] and info["control_ended"]
        sample["valid"] = info["control_failures"] == 0 or both_ended
    finally:
        lib.close_quietly(conn)
        lib.close_quietly(control)
        cleanup_one = ctx.admin_run("REVOKE EXECUTE ON FUNCTION probe.rv09_direct() FROM " + fx.ROLE_A)
        cleanup_two = ctx.admin_run("REVOKE probe_exec_group FROM " + fx.ROLE_A)
        if not (cleanup_one.ok and cleanup_two.ok):
            result.flag_problem("the RV-09 grants of role A could not be removed")
    return sample


def probe_rv09(ctx, result):
    result.set_invariant(
        "After EXECUTE on a definer function is revoked (directly or by revoking the role membership "
        "that carried it), the call is refused with 42501 on the first statement. 10 samples per path; "
        "role B (direct grant, not revoked) is polled as the control."
    )
    prepare_grants(ctx, result, 3)
    if create_rv09_objects(ctx, result) > 0:
        result.error("the function setup failed")
        return
    negative = ctx.run_as(fx.ROLE_A, "SELECT probe.rv09_member()")
    result.step("negative control: role A is not yet a member and has no EXECUTE", negative)
    all_samples = []
    for path in ("direct", "membership"):
        samples = []
        index = 0
        for idle in PROFILES_SHORT:
            sample = rv09_sample(ctx, result, index, idle, path, RV09_BOUND_SECONDS)
            samples.append(sample)
            index = index + 1
        status, text, summary = judge_samples(samples)
        result.fact("summary_" + path, summary)
        all_samples.append((path, status, text, samples))
        result.step("path " + path, None, status + ": " + text)
    worst = "PASS"
    notes = []
    for entry in all_samples:
        result.fact("samples_" + entry[0], entry[3])
        notes.append(entry[0] + "=" + entry[1])
        if entry[1] == "FAIL":
            worst = "FAIL"
        elif entry[1] == "RECORDED" and worst != "FAIL":
            worst = "RECORDED"
    if not negative.is_privilege_denied():
        worst = "FAIL"
        notes.append("negative control not refused")
    note = "; ".join(notes) + EVIDENCE_NOTE
    if worst == "PASS":
        result.passed(note)
    elif worst == "FAIL":
        result.failed(note)
    else:
        result.recorded(note)


# ---------------------------------------------------------------------------
# RV-10: bypass paths (one schema, one table and one pre-opened connection per path)
# ---------------------------------------------------------------------------


def cleanup_step(ctx, result, sql):
    """Run a cleanup statement as admin; a failure is a problem of the result."""
    outcome = ctx.admin_run(sql)
    result.step("cleanup: " + lib.label(sql, 70), outcome)
    if not outcome.ok:
        result.flag_problem("cleanup failed: " + lib.label(sql, 60))
    return outcome


def mapping_count(ctx, role):
    count = fx.count_rows(ctx, "SELECT count(*) FROM sys.iam_pg_role_mappings WHERE pg_role_name = %s", (role,))
    return count


def make_paths(ctx):
    """Return the path definitions. Statements use only probe_rv10_* schemas and probe_* roles.

    Every path has its own schema and table, and role B gets its own explicit grants on them
    (the control connection of the path), so the lock-down of role A cannot hide in a dropped object.
    """
    arn_a = lib.validate_role_arn(ctx.role_arn(fx.ROLE_A))
    a = fx.ROLE_A
    b = fx.ROLE_B
    owner = fx.ROLE_OWNER
    paths = []

    def base(n):
        s = "probe_rv10_p" + str(n)
        return s, [
            "DROP SCHEMA IF EXISTS " + s + " CASCADE",
            "CREATE SCHEMA " + s,
            "CREATE TABLE " + s + ".t (id bigint PRIMARY KEY)",
            "INSERT INTO " + s + ".t (id) VALUES (1)",
            "GRANT USAGE ON SCHEMA " + s + " TO " + b,
            "GRANT SELECT ON TABLE " + s + ".t TO " + b,
        ]

    count_t = "SELECT count(*) FROM "
    s, setup = base(0)
    setup = setup + ["GRANT USAGE ON SCHEMA " + s + " TO " + a, "GRANT SELECT ON TABLE " + s + ".t TO " + a]
    paths.append({"name": "P0_direct_grant", "schema": s, "setup": setup, "query": count_t + s + ".t",
                  "closes_in_phase1": True,
                  "phase1": ["REVOKE ALL ON TABLE " + s + ".t FROM " + a, "REVOKE ALL ON SCHEMA " + s + " FROM " + a], "phase2": []})
    s, setup = base(1)
    setup = setup + ["GRANT USAGE ON SCHEMA " + s + " TO PUBLIC", "GRANT SELECT ON TABLE " + s + ".t TO PUBLIC"]
    paths.append({"name": "P1_PUBLIC_grant", "schema": s, "setup": setup, "query": count_t + s + ".t",
                  "closes_in_phase1": False, "phase1": [],
                  "phase2": ["REVOKE ALL ON TABLE " + s + ".t FROM PUBLIC", "REVOKE ALL ON SCHEMA " + s + " FROM PUBLIC"]})
    s, setup = base(2)
    setup = setup + ["CREATE ROLE probe_rv10_group WITH LOGIN", "GRANT USAGE ON SCHEMA " + s + " TO probe_rv10_group",
                     "GRANT SELECT ON TABLE " + s + ".t TO probe_rv10_group", "GRANT probe_rv10_group TO " + a]
    paths.append({"name": "P2_role_membership", "schema": s, "setup": setup, "query": count_t + s + ".t",
                  "closes_in_phase1": True, "phase1": ["REVOKE probe_rv10_group FROM " + a], "phase2": []})
    s, setup = base(3)
    setup = setup + [
        "GRANT USAGE ON SCHEMA " + s + " TO " + owner,
        "GRANT SELECT ON TABLE " + s + ".t TO " + owner,
        "GRANT CREATE ON SCHEMA " + s + " TO " + owner,
        "CREATE FUNCTION " + s + ".f() RETURNS bigint LANGUAGE sql SECURITY DEFINER "
        "SET search_path = pg_catalog, pg_temp AS $$ SELECT count(*) FROM " + s + ".t $$",
        "ALTER FUNCTION " + s + ".f() OWNER TO " + owner,
        "REVOKE CREATE ON SCHEMA " + s + " FROM " + owner,
        "REVOKE EXECUTE ON FUNCTION " + s + ".f() FROM PUBLIC",
        "GRANT USAGE ON SCHEMA " + s + " TO " + a,
        "GRANT EXECUTE ON FUNCTION " + s + ".f() TO " + a,
        "GRANT EXECUTE ON FUNCTION " + s + ".f() TO " + b,
    ]
    paths.append({"name": "P3_definer_function", "schema": s, "setup": setup, "query": "SELECT " + s + ".f()",
                  "closes_in_phase1": True, "direct_must_be_denied": count_t + s + ".t",
                  "phase1": ["REVOKE EXECUTE ON FUNCTION " + s + ".f() FROM " + a, "REVOKE ALL ON SCHEMA " + s + " FROM " + a], "phase2": []})
    s = "probe_rv10_p4"
    setup = ["DROP SCHEMA IF EXISTS " + s + " CASCADE", "CREATE SCHEMA " + s, "GRANT USAGE ON SCHEMA " + s + " TO " + a,
             "ALTER DEFAULT PRIVILEGES IN SCHEMA " + s + " GRANT SELECT ON TABLES TO " + a,
             "CREATE TABLE " + s + ".t (id bigint PRIMARY KEY)", "INSERT INTO " + s + ".t (id) VALUES (1)",
             "GRANT USAGE ON SCHEMA " + s + " TO " + b, "GRANT SELECT ON TABLE " + s + ".t TO " + b]
    paths.append({"name": "P4_default_privileges", "schema": s, "setup": setup, "query": count_t + s + ".t",
                  "closes_in_phase1": True,
                  "phase1": ["REVOKE ALL ON TABLE " + s + ".t FROM " + a, "REVOKE ALL ON SCHEMA " + s + " FROM " + a],
                  "phase2": ["ALTER DEFAULT PRIVILEGES IN SCHEMA " + s + " REVOKE SELECT ON TABLES FROM " + a]})
    s, setup = base(5)
    setup = setup + ["CREATE VIEW " + s + ".v AS SELECT id FROM " + s + ".t", "GRANT USAGE ON SCHEMA " + s + " TO " + a,
                     "GRANT SELECT ON TABLE " + s + ".v TO " + a, "GRANT SELECT ON TABLE " + s + ".v TO " + b]
    paths.append({"name": "P5_view_owned_by_admin", "schema": s, "setup": setup, "query": count_t + s + ".v",
                  "closes_in_phase1": True, "direct_must_be_denied": count_t + s + ".t",
                  "phase1": ["REVOKE ALL ON TABLE " + s + ".v FROM " + a, "REVOKE ALL ON SCHEMA " + s + " FROM " + a], "phase2": []})
    s, setup = base(6)
    setup = setup + ["ALTER TABLE " + s + ".t OWNER TO " + a, "ALTER SCHEMA " + s + " OWNER TO " + a]
    paths.append({"name": "P6_objects_owned_by_the_role", "schema": s, "setup": setup, "query": count_t + s + ".t",
                  "closes_in_phase1": False,
                  "phase1": ["REVOKE ALL ON TABLE " + s + ".t FROM " + a, "REVOKE ALL ON SCHEMA " + s + " FROM " + a],
                  "phase2": ["ALTER TABLE " + s + ".t OWNER TO admin", "ALTER SCHEMA " + s + " OWNER TO admin"]})
    s, setup = base(7)
    setup = setup + ["CREATE ROLE probe_alias WITH LOGIN", "GRANT USAGE ON SCHEMA " + s + " TO probe_alias",
                     "GRANT SELECT ON TABLE " + s + ".t TO probe_alias", "AWS IAM GRANT probe_alias TO '" + arn_a + "'"]
    paths.append({"name": "P7_second_IAM_mapping_of_the_same_ARN", "schema": s, "setup": setup, "query": count_t + s + ".t",
                  "connect_as": "probe_alias", "kind": "connect", "closes_in_phase1": False, "phase1": [],
                  "phase2": ["AWS IAM REVOKE probe_alias FROM '" + arn_a + "'"]})
    s, setup = base(8)
    setup = setup + ["GRANT USAGE ON SCHEMA " + s + " TO " + a, "GRANT SELECT ON TABLE " + s + ".t TO " + a]
    paths.append({"name": "P8_statement_prepared_before_the_lockdown", "schema": s, "setup": setup, "query": "EXECUTE rv10_stmt",
                  "prepare": "PREPARE rv10_stmt AS SELECT count(*) FROM " + s + ".t", "preopened_only": True,
                  "closes_in_phase1": True,
                  "phase1": ["REVOKE ALL ON TABLE " + s + ".t FROM " + a, "REVOKE ALL ON SCHEMA " + s + " FROM " + a], "phase2": []})
    s, setup = base(9)
    setup = setup + ["GRANT USAGE ON SCHEMA " + s + " TO " + a, "GRANT SELECT ON TABLE " + s + ".t TO " + a]
    paths.append({"name": "P9_O4_schema_usage_only_timing", "schema": s, "setup": setup, "query": count_t + s + ".t",
                  "closes_in_phase1": True, "phase1": ["REVOKE ALL ON SCHEMA " + s + " FROM " + a], "phase2": []})
    return paths


def fresh_state(ctx, path):
    """Check a path on a NEW connection of role A. Returns (state, outcome).

    state: "open", "closed" (42501 for a statement, an authentication denial for a connect with a
    working role B control) or "inconclusive" (any other error).
    """
    if path.get("kind") == "connect":
        conn, outcome, age = ctx.try_open_role_fresh(fx.ROLE_A, user=path["connect_as"])
        if conn is not None:
            lib.close_quietly(conn)
            return "open", outcome
        control, control_outcome, control_age = ctx.try_open_role_fresh(fx.ROLE_B)
        if control is None:
            return "inconclusive", control_outcome
        lib.close_quietly(control)
        if outcome.is_authentication_denied():
            return "closed", outcome
        return "inconclusive", outcome
    outcome = ctx.run_as(fx.ROLE_A, path["query"])
    if outcome.ok:
        return "open", outcome
    if outcome.is_privilege_denied():
        return "closed", outcome
    return "inconclusive", outcome


def run_rv10_batch(ctx, result, paths, all_active, skipped, verdicts, phase1_ms):
    """Set up, lock down and check the given paths, then drop their schemas and restore role A.

    The active paths are appended to all_active and their verdicts are written into verdicts.
    """
    active = []
    open_connections = {}
    control_connections = {}
    try:
        for path in paths:
            failed_sql = ""
            failed_state = ""
            for sql in path["setup"]:
                outcome = ctx.admin_run(sql)
                result.step(path["name"] + " setup: " + lib.label(sql, 70), outcome)
                if (not outcome.ok) and outcome.sqlstate not in lib.ALREADY_EXISTS_STATES:
                    failed_sql = lib.label(sql, 60)
                    failed_state = outcome.sqlstate
                    break
            if failed_sql != "":
                skipped.append(path["name"] + ": unsupported or failed (" + failed_state + ") at " + failed_sql)
                continue
            positive_ok = True
            if not path.get("preopened_only"):
                state, before = fresh_state(ctx, path)
                result.step(path["name"] + " positive control (fresh connection)", before)
                positive_ok = state == "open"
            if not positive_ok:
                skipped.append(path["name"] + ": positive control failed (" + before.sqlstate + ")")
                continue
            if "direct_must_be_denied" in path:
                direct = ctx.run_as(fx.ROLE_A, path["direct_must_be_denied"])
                result.step(path["name"] + " direct read of the base table is refused", direct)
                if not direct.is_privilege_denied():
                    result.flag_problem(path["name"] + ": direct read was not refused, so the path proves nothing")
            if path.get("kind") == "connect":
                conn, outcome, age = ctx.try_open_role_fresh(fx.ROLE_A, user=path["connect_as"])
                control = None
            else:
                conn = ctx.open_role(fx.ROLE_A)
                control = ctx.open_role(fx.ROLE_B)
                outcome = None
                if "prepare" in path:
                    lib.require_ok(lib.run_statement(conn, path["prepare"]), "PREPARE")
                    lib.require_ok(lib.run_statement(control, path["prepare"]), "control PREPARE")
            if conn is None:
                skipped.append(path["name"] + ": the pre-opened connection could not be opened")
                continue
            first = lib.run_statement(conn, path["query"])
            result.step(path["name"] + " pre-opened connection works", first)
            if not first.ok:
                skipped.append(path["name"] + ": the pre-opened connection failed " + first.sqlstate)
                lib.close_quietly(conn)
                lib.close_quietly(control)
                continue
            if control is not None:
                control_first = lib.run_statement(control, path["query"])
                result.step(path["name"] + " control connection works", control_first)
                if not control_first.ok:
                    skipped.append(path["name"] + ": the role B control failed " + control_first.sqlstate)
                    lib.close_quietly(conn)
                    lib.close_quietly(control)
                    continue
            open_connections[path["name"]] = conn
            control_connections[path["name"]] = control
            active.append(path)

        if len(active) == 0:
            # Every path of the batch was skipped: there is nothing to lock down.
            return

        # Phase 1: the full role-level runbook plus the role-held privileges of every path.
        stopwatch = lib.Stopwatch()
        statements = fx.revoke_statements(fx.ROLE_A)
        for path in active:
            for sql in path["phase1"]:
                statements.append(sql)
        failures = 0
        for sql in statements:
            outcome = ctx.admin_run(sql)
            result.step("phase 1: " + lib.label(sql, 80), outcome)
            if not outcome.ok:
                failures = failures + 1
        phase1_ms[paths[0]["name"]] = stopwatch.elapsed_ms()
        if failures > 0:
            result.flag_problem("phase 1 lock-down statements failed: " + str(failures))
        for path in active:
            verdicts[path["name"]] = {"phase1": "", "phase2": "", "preopened": "", "control_ok": True, "result": ""}
            if path.get("preopened_only"):
                verdicts[path["name"]]["phase1"] = "n/a"
                continue
            state, outcome = fresh_state(ctx, path)
            result.step(path["name"] + " after phase 1 (fresh)", outcome, state)
            verdicts[path["name"]]["phase1"] = state

        # Phase 2: the extras the role-level runbook does not cover.
        for path in active:
            for sql in path["phase2"]:
                outcome = ctx.admin_run(sql)
                result.step("phase 2: " + lib.label(sql, 80), outcome)
                if not outcome.ok:
                    result.flag_problem("phase 2 statement failed: " + lib.label(sql, 60))
        for path in active:
            entry = verdicts[path["name"]]
            if not path.get("preopened_only"):
                state, outcome = fresh_state(ctx, path)
                result.step(path["name"] + " after phase 2 (fresh)", outcome, state)
                entry["phase2"] = state
            else:
                entry["phase2"] = "n/a"
            conn = open_connections.get(path["name"])
            control = control_connections.get(path["name"])
            clock = lib.Stopwatch()
            info = poll_until_denied(conn, control, path["query"], RV10_BOUND_SECONDS, "extended", clock)
            result.step(path["name"] + " pre-opened connection polled", None, str(info))
            if info["denied"]:
                entry["preopened"] = "closed"
            elif info["ended"]:
                entry["preopened"] = "ended"
            else:
                entry["preopened"] = "open"
            if info["control_failures"] > 0 or info["control_ended"]:
                entry["control_ok"] = False
    finally:
        for name in open_connections:
            lib.close_quietly(open_connections[name])
        for name in control_connections:
            lib.close_quietly(control_connections[name])
        for path in paths:
            cleanup_step(ctx, result, "DROP SCHEMA IF EXISTS " + path["schema"] + " CASCADE")
        fx.restore_runtime_role(ctx, result, fx.ROLE_A)
        for path in active:
            all_active.append(path)


def probe_rv10(ctx, result):
    result.set_invariant(
        "After the complete lock-down (O3 + O4 of the role, plus removal of PUBLIC, default-privilege, "
        "owner and alias paths) no path gives the role access. A path counts as closed only on 42501 "
        "(or, for the second IAM mapping, an authentication denial plus a working role B control). "
        "Every path has its own schema, table, pre-opened connection and role B control connection, "
        "and the paths are checked one at a time, each with its own complete lock-down. "
        "Other errors are inconclusive; an ended pre-opened connection is recorded, never closed."
    )
    prepare_grants(ctx, result, 3)
    paths = make_paths(ctx)
    arn_a = lib.validate_role_arn(ctx.role_arn(fx.ROLE_A))
    active = []
    skipped = []
    verdicts = {}
    phase1_ms = {}
    try:
        # One path per batch: the zero-cost connection cap (plan section 17.16) allows the
        # pre-opened connection, its role B control, the admin connection and one fresh check.
        for path in paths:
            run_rv10_batch(ctx, result, [path], active, skipped, verdicts, phase1_ms)
        result.fact("path_verdicts", verdicts)
        result.fact("skipped_paths", skipped)
        result.fact("phase1_total_ms", phase1_ms)
    finally:
        cleanup_step(ctx, result, "REVOKE probe_rv10_group FROM " + fx.ROLE_A)
        ctx.admin_run("AWS IAM REVOKE probe_alias FROM '" + arn_a + "'")
        if mapping_count(ctx, "probe_alias") != 0:
            result.flag_problem("the second IAM mapping (probe_alias) is still present")

    still_open = []
    inconclusive = []
    recorded_ended = []
    for path in active:
        entry = verdicts[path["name"]]
        final = "closed"
        if not entry["control_ok"]:
            final = "inconclusive"
            inconclusive.append(path["name"] + " (control failed)")
        else:
            if entry["phase2"] == "open":
                final = "open"
                still_open.append(path["name"] + " (fresh connection)")
            elif entry["phase2"] == "inconclusive":
                final = "inconclusive"
                inconclusive.append(path["name"] + " (fresh check: another error)")
            if path.get("kind") != "connect":
                if entry["preopened"] == "open":
                    final = "open"
                    still_open.append(path["name"] + " (pre-opened connection)")
                elif entry["preopened"] == "ended":
                    recorded_ended.append(path["name"] + " (pre-opened connection ended without a denial)")
                    if final == "closed":
                        final = "ended"
            else:
                result.fact("p7_preopened_alias_connection", entry["preopened"])
        entry["result"] = final
    result.fact("path_results", verdicts)
    result.fact("still_open_after_complete_lockdown", still_open)
    result.fact("inconclusive_paths", inconclusive)
    result.fact("ended_paths", recorded_ended)
    if len(still_open) > 0:
        result.failed("still open: " + ",".join(still_open) + EVIDENCE_NOTE)
        return
    if len(skipped) > 0 or len(active) == 0 or len(inconclusive) > 0 or len(recorded_ended) > 0:
        result.recorded(
            "no path stayed open, but skipped " + str(len(skipped)) + ", inconclusive " + str(len(inconclusive))
            + ", ended connections " + str(len(recorded_ended)) + "." + EVIDENCE_NOTE
        )
        return
    result.passed("every path was refused with 42501 (or an authentication denial) after the complete lock-down." + EVIDENCE_NOTE)


# ---------------------------------------------------------------------------
# RV-12: kill switch (guard row) against an in-flight definer call
# ---------------------------------------------------------------------------


def probe_rv12(ctx, result):
    result.set_invariant(
        "The kill switch (a write of the guard row) makes an in-flight definer call fail at COMMIT "
        "(40001), makes later calls refuse (the function reads `locked`), and a runtime role cannot "
        "clear it: the runtime baseline grants only UPDATE (guard_version), so UPDATE ... SET locked = "
        "false gets 42501 without any probe-local REVOKE. The definer really elevates: the runtime "
        "role cannot read the owner-only table but the call can."
    )
    prepare_grants(ctx, result, 3)
    if not fx.reset_core_rows(ctx):
        result.error("the guard and organization rows could not be reset")
        return
    if ctx.shared.get("column_grant_unsupported"):
        result.fact("design_decision_needed", "column privileges are refused: the runtime role cannot be limited to UPDATE (guard_version)")
        result.recorded("RECORDED: design decision needed. A column GRANT on platform_guard is refused, so the "
                        "runtime role holds UPDATE on the whole row and could clear `locked`." + EVIDENCE_NOTE)
        return
    call_sql = "SELECT probe.redeem_invitation(%s::bytea, %s::bigint, %s::bigint)"
    conn_two = None
    try:
        owner = fx.owner_of_function(ctx, fx.REDEEM_FUNCTION)
        result.fact("function_owner", owner)
        direct = ctx.run_as(fx.ROLE_A, "SELECT count(*) FROM probe.owner_only_data")
        result.step("elevation: direct read of the owner-only table by the runtime role", direct)
        elevated = ctx.run_as(fx.ROLE_A, "SELECT probe.read_owner_only()")
        result.step("elevation: the definer function reads it", elevated)

        positive_id = lib.new_unique_id()
        token_one, digest_one = fx.new_token_pair()
        lib.require_ok(fx.seed_invitation(ctx, positive_id, 1, digest_one), "seed positive invitation")
        conn = ctx.open_role(fx.ROLE_A)
        committed, outcomes = lib.run_transaction(conn, [(call_sql, (token_one, 5, lib.new_unique_id()))])
        lib.close_quietly(conn)
        result.step("positive: definer call without a kill switch", outcomes[len(outcomes) - 1])
        positive_ok = committed and len(outcomes) > 1 and outcomes[1].first_value() == positive_id

        negative_id = lib.new_unique_id()
        token_two, digest_two = fx.new_token_pair()
        lib.require_ok(fx.seed_invitation(ctx, negative_id, 1, digest_two), "seed negative invitation")
        conn_two = ctx.open_role(fx.ROLE_B)
        lib.require_ok(lib.run_statement(conn_two, "BEGIN"), "BEGIN")
        call = lib.run_statement(conn_two, call_sql, (token_two, 6, lib.new_unique_id()))
        result.step("in-flight definer call (not yet committed)", call)
        lib.require_ok(call, "in-flight call")
        kill = ctx.admin_run(
            "UPDATE probe.platform_guard SET locked = true, guard_version = guard_version + 1 WHERE id = 1"
        )
        result.step("kill switch: write of the guard row (commits)", kill)
        lib.require_ok(kill, "kill switch")
        commit = lib.run_statement(conn_two, "COMMIT")
        result.step("COMMIT of the in-flight definer call", commit)
        if not commit.ok:
            lib.rollback_quietly(conn_two)
        consumed = count_or_stop(
            ctx, "SELECT count(*) FROM probe.invitation_consumptions WHERE invitation_id = %s", (negative_id,), "consumption count"
        )

        # Negative: a later call (a still valid invitation) must refuse.
        later_id = lib.new_unique_id()
        token_three, digest_three = fx.new_token_pair()
        lib.require_ok(fx.seed_invitation(ctx, later_id, 1, digest_three), "seed later invitation")
        # The NULL result of the function only proves the kill switch when the invitation is valid
        # and the flag is set; otherwise the same NULL would come from a bad fixture.
        later_valid = lib.require_ok(
            ctx.admin_run(
                "SELECT count(*) FROM probe.invitations WHERE id = %s AND expires_at > clock_timestamp()",
                (later_id,),
            ),
            "later invitation validity check",
        )
        flag_set = lib.require_ok(
            ctx.admin_run("SELECT locked FROM probe.platform_guard WHERE id = 1"), "kill switch flag check"
        )
        later = ctx.run_as(fx.ROLE_A, call_sql, (token_three, 7, lib.new_unique_id()))
        result.step("negative: a LATER definer call after the kill switch", later)
        later_consumed = count_or_stop(
            ctx, "SELECT count(*) FROM probe.invitation_consumptions WHERE invitation_id = %s", (later_id,), "later consumption count"
        )
        later_refused = False
        if later.ok and later.first_value() is None and later_consumed == 0:
            if later_valid.first_value() == 1 and flag_set.first_value() is True:
                later_refused = True

        # Bypass: the runtime role tries to clear the flag. Positive control first, on the same connection.
        bypass_conn = ctx.open_role(fx.ROLE_A)
        allowed = lib.run_statement(
            bypass_conn, "UPDATE probe.platform_guard SET guard_version = guard_version + 1 WHERE id = 1"
        )
        result.step("positive control: the runtime role may update guard_version", allowed)
        clear = lib.run_statement(bypass_conn, "UPDATE probe.platform_guard SET locked = false WHERE id = 1")
        result.step("bypass: runtime role clears `locked` (no probe-local REVOKE)", clear)
        lib.close_quietly(bypass_conn)
        delete_conn = ctx.open_role(fx.ROLE_B)
        allowed_b = lib.run_statement(
            delete_conn, "UPDATE probe.platform_guard SET guard_version = guard_version + 1 WHERE id = 1"
        )
        result.step("positive control: role B may update guard_version", allowed_b)
        replace = lib.run_statement(delete_conn, "DELETE FROM probe.platform_guard WHERE id = 1")
        result.step("bypass: runtime role deletes the guard row", replace)
        lib.close_quietly(delete_conn)
        still_locked = ctx.admin_run("SELECT locked FROM probe.platform_guard WHERE id = 1")
        flag_kept = still_locked.ok and still_locked.first_value() is True
        result.fact("lock_flag_kept_after_bypass_attempts", flag_kept)
    finally:
        if conn_two is not None:
            lib.close_quietly(conn_two)
        unlock = ctx.admin_run("UPDATE probe.platform_guard SET locked = false WHERE id = 1")
        result.step("cleanup: clear the kill switch", unlock)
        if not unlock.ok:
            result.flag_problem("the kill switch could not be cleared")
    result.decide(
        owner == fx.ROLE_OWNER
        and direct.is_privilege_denied()
        and elevated.ok
        and elevated.first_value() == "owner-only-value"
        and positive_ok
        and (not commit.ok)
        and commit.sqlstate == lib.SQLSTATE_SERIALIZATION
        and consumed == 0
        and later_refused
        and allowed.ok
        and allowed_b.ok
        and clear.is_privilege_denied()
        and replace.is_privilege_denied()
        and flag_kept,
        "elevation proven; in-flight call failed with 40001; later call refused; the flag cannot be cleared." + EVIDENCE_NOTE,
        "owner=" + str(owner) + " direct_denied=" + str(direct.is_privilege_denied()) + " elevated=" + str(elevated.ok)
        + " positive=" + str(positive_ok) + " commit_ok=" + str(commit.ok) + " sqlstate=" + commit.sqlstate
        + " consumed=" + str(consumed) + " later_refused=" + str(later_refused)
        + " controls_ok=" + str(allowed.ok and allowed_b.ok)
        + " clear_denied=" + str(clear.is_privilege_denied()) + " flag_kept=" + str(flag_kept),
    )


PROBES = (
    ("RV-01", probe_rv01),
    ("RV-01M", probe_rv01m),
    ("RV-02", probe_rv02),
    ("RV-03", probe_rv03),
    ("RV-04", probe_rv04),
    ("RV-05", probe_rv05),
    ("RV-06", probe_rv06),
    ("RV-07", probe_rv07),
    ("RV-08", probe_rv08),
    ("RV-09", probe_rv09),
    ("RV-10", probe_rv10),
    ("RV-12", probe_rv12),
)
