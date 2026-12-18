"""Suite `kms`: RV-11 only (customer managed key disabled with an open session).

DANGER: disabling the key makes the whole cluster unusable. This suite
- runs only with --allow-cluster-outage and never as part of `--suite all`,
- never runs an AWS KMS command itself: it prints the exact commands and the
  operator runs them by hand in another terminal,
- records the time until an open session, an open transaction and a new
  connection fail, and the time until a new connection works again after the
  key is enabled.
"""

import sys
import time

import dsql_probe_lib as lib
import probe_fixtures as fx

STATEMENT_DEADLINE_SECONDS = 30
POLL_PAUSE_SECONDS = 2
RECOVERY_WAIT_SECONDS = 1200
KEY_ALLOWED_CHARACTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-:/_"


# Operator cleanup text (print-only, never executed). Lines do not start with the program name,
# and the enable command itself is only printed by RV-11 after the disable step.
CLEANUP_LINES = (
    "Manual cleanup (nothing here is run by the tool):",
    "  1. Delete the inline policy phase0-deny on the IAM roles runtime-a and runtime-b if present:",
    "     command: aws iam delete-role-policy --role-name runtime-a --policy-name phase0-deny",
    "     command: aws iam delete-role-policy --role-name runtime-b --policy-name phase0-deny",
    "  2. Delete the KMS alias: command: aws kms delete-alias --alias-name alias/dsql-phase0",
    "  3. If the key was disabled, enable it again (the enable command printed by RV-11) BEFORE",
    "     scheduling its deletion.",
)


def print_manual_cleanup():
    """Print the operator cleanup steps (RV-01M and RV-11 call this when interrupted)."""
    print("")
    for line in CLEANUP_LINES:
        print(line, flush=True)


def validate_key_id(key_id):
    if len(key_id) == 0:
        raise lib.ProbeToolError("--kms-key-id is required for RV-11")
    if len(key_id) > 200:
        raise lib.ProbeToolError("--kms-key-id is too long")
    for character in key_id:
        if character not in KEY_ALLOWED_CHARACTERS:
            raise lib.ProbeToolError("--kms-key-id has a character that is not allowed")
    return key_id


def guarded(function):
    """Run function() with a deadline. Returns a StatementOutcome (hung = failed)."""
    done, value = lib.run_with_deadline(function, STATEMENT_DEADLINE_SECONDS)
    if done and value is not None:
        return value
    outcome = lib.StatementOutcome()
    outcome.ok = False
    outcome.sqlstate = "HUNG"
    outcome.message = "no answer within " + str(STATEMENT_DEADLINE_SECONDS) + " s"
    return outcome


def new_connection_outcome(ctx):
    conn, outcome = ctx.try_open_role(fx.ROLE_A)
    if conn is not None:
        lib.close_quietly(conn)
    return outcome


def probe_rv11(ctx, result):
    result.set_invariant(
        "Records how fast a disabled customer managed key stops an already open session, an "
        "open transaction and new connections, and how long recovery takes after the key is "
        "enabled again. This is the last-resort containment control O6 (full outage)."
    )
    try:
        run_rv11(ctx, result)
    except KeyboardInterrupt:
        print_manual_cleanup()
        raise
    if result.outcome == lib.STATUS_RECORDED:
        print_manual_cleanup()


def run_rv11(ctx, result):
    key_id = validate_key_id(ctx.config.kms_key_id)
    if not sys.stdin.isatty():
        result.error("RV-11 needs an interactive terminal (the operator confirms each step)")
        return
    profile = ctx.config.profile
    region = ctx.config.region
    disable_command = (
        "aws kms disable-key --profile " + profile + " --region " + region + " --key-id " + key_id
    )
    enable_command = (
        "aws kms enable-key --profile " + profile + " --region " + region + " --key-id " + key_id
    )
    if fx.apply_baseline_grants(ctx, result) > 0:
        result.error("preparation failed")
        return
    session = ctx.open_role(fx.ROLE_A)
    transaction = ctx.open_role(fx.ROLE_A)
    record_id = lib.new_unique_id()
    lib.run_statement(transaction, "BEGIN")
    insert = lib.run_statement(
        transaction,
        "INSERT INTO probe.records (id, organization_id, title, created_by_user_id) "
        "VALUES (%s, 1, 'rv11', 1)",
        (record_id,),
    )
    first = lib.run_statement(session, "SELECT count(*) FROM probe.records")
    result.step("positive: open transaction wrote a row", insert)
    result.step("positive: idle session reads", first)
    if not (insert.ok and first.ok):
        result.error("the positive cases failed")
        return

    print("")
    print("RV-11: the cluster will become unusable. In ANOTHER terminal run exactly:")
    print("  " + disable_command)
    input("Press Enter the moment the disable command has returned: ")
    clock = lib.Stopwatch()
    failures = {"session": None, "transaction": None, "new_connection": None}
    while clock.elapsed_seconds() <= ctx.config.kms_wait_seconds:
        if failures["session"] is None:
            outcome = guarded(make_session_check(session))
            if not outcome.ok:
                failures["session"] = (clock.elapsed_ms(), outcome.sqlstate, outcome.message)
        if failures["transaction"] is None:
            outcome = guarded(make_transaction_check(transaction))
            if not outcome.ok:
                failures["transaction"] = (clock.elapsed_ms(), outcome.sqlstate, outcome.message)
        if failures["new_connection"] is None:
            outcome = guarded(make_connect_check(ctx))
            if not outcome.ok:
                failures["new_connection"] = (clock.elapsed_ms(), outcome.sqlstate, outcome.message)
        all_failed = True
        for key in failures:
            if failures[key] is None:
                all_failed = False
        if all_failed:
            break
        time.sleep(POLL_PAUSE_SECONDS)
    for key in failures:
        if failures[key] is None:
            result.fact("first_failure_" + key, "no failure within " + str(ctx.config.kms_wait_seconds) + " s")
        else:
            result.fact("first_failure_" + key + "_ms", failures[key][0])
            result.fact("first_failure_" + key + "_sqlstate", failures[key][1])
            result.step("first failure: " + key, None, "ms=" + str(failures[key][0]) + " sqlstate=" + failures[key][1])

    print("")
    print("Now enable the key again. In the other terminal run exactly:")
    print("  " + enable_command)
    input("Press Enter the moment the enable command has returned: ")
    recovery = lib.Stopwatch()
    recovered = False
    while recovery.elapsed_seconds() <= RECOVERY_WAIT_SECONDS and not recovered:
        outcome = guarded(make_connect_check(ctx))
        if outcome.ok:
            recovered = True
        else:
            time.sleep(5)
    result.fact("recovery_new_connection_ms", recovery.elapsed_ms())
    result.fact("recovered", recovered)
    if recovered:
        # The transaction dies at 300 s regardless of the key, so a failed COMMIT here does not
        # prove an effect of the key. The COMMIT is guarded by a deadline in case it hangs.
        commit = guarded(make_commit_check(transaction))
        result.step("record: COMMIT of the transaction that was open during the outage (it dies at 300 s anyway)", commit)
        result.fact("note_transaction_dies_at_300_s_regardless", True)
        result.fact("transaction_commit_after_recovery_ok", commit.ok)
        result.fact("transaction_commit_after_recovery_sqlstate", commit.sqlstate)
        lib.rollback_quietly(transaction)
        ctx.admin_run("DELETE FROM probe.records WHERE id = %s", (record_id,))
    lib.close_quietly(session)
    lib.close_quietly(transaction)
    result.recorded(
        "session failed=" + str(failures["session"] is not None)
        + " transaction failed=" + str(failures["transaction"] is not None)
        + " new connection failed=" + str(failures["new_connection"] is not None)
        + " recovered=" + str(recovered)
    )


def make_commit_check(conn):
    """Return a function that sends COMMIT on the open transaction."""

    def run():
        return lib.run_statement(conn, "COMMIT")

    return run


def make_session_check(conn):
    """Return a function that runs one read on the idle session."""

    def run():
        return lib.run_statement(conn, "SELECT count(*) FROM probe.records")

    return run


def make_transaction_check(conn):
    """Return a function that runs one read inside the open transaction."""

    def run():
        return lib.run_statement(conn, "SELECT 1")

    return run


def make_connect_check(ctx):
    """Return a function that tries one new connection."""

    def run():
        return new_connection_outcome(ctx)

    return run


PROBES = (("RV-11", probe_rv11),)
