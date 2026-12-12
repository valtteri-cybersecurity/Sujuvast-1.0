"""Names, grants and small data helpers shared by the probe suites.

Everything here belongs to the synthetic schema `probe` of
sql/setup_synthetic.sql. Role and table names are fixed constants of this
file (they are the only identifiers that are ever put into SQL text).
"""

import hashlib
import os
import time

import dsql_probe_lib as lib
from dsql_probe_lib import run_statement
from dsql_probe_lib import run_transaction
from dsql_probe_lib import new_unique_id

SCHEMA = "probe"
ROLE_A = "probe_runtime_a"
ROLE_B = "probe_runtime_b"
ROLE_OWNER = "probe_definer_owner"
ROLE_NOGRANT = "probe_nogrant"
RUNTIME_ROLES = (ROLE_A, ROLE_B)

REDEEM_FUNCTION = "probe.redeem_invitation(bytea, bigint, bigint)"
OWNER_READ_FUNCTION = "probe.read_owner_only()"
EXECUTE_FUNCTIONS = (REDEEM_FUNCTION, OWNER_READ_FUNCTION)
NOTE_OWNER = "probe_note_owner"

# The grants of the normal runtime baseline (table, privileges).
BASELINE_TABLE_GRANTS = (
    ("platform_guard", "SELECT, UPDATE (guard_version)"),
    ("organizations", "SELECT, UPDATE"),
    ("account_fences", "SELECT, INSERT, UPDATE"),
    ("memberships", "SELECT, INSERT, UPDATE"),
    ("invitations", "SELECT"),
    ("invitation_consumptions", "SELECT, INSERT"),
    ("sessions", "SELECT, INSERT, UPDATE"),
    ("notes", "SELECT, INSERT, UPDATE"),
    ("note_history", "SELECT"),
    ("records", "SELECT, INSERT, UPDATE"),
    ("capacity_slots", "SELECT, UPDATE"),
    ("membership_markers", "SELECT, INSERT"),
)

# The definer owner needs these to run redeem_invitation. It has no privilege
# on `secrets` (that is what DF-04 depends on).
OWNER_TABLE_GRANTS = (
    ("platform_guard", "SELECT, UPDATE"),
    ("organizations", "SELECT, UPDATE"),
    ("account_fences", "SELECT, UPDATE"),
    ("invitations", "SELECT"),
    ("invitation_consumptions", "SELECT, INSERT"),
    ("sessions", "INSERT"),
    ("notes", "SELECT"),
    ("owner_only_data", "SELECT"),
)

ALL_SETUP_TABLES = (
    "platform_guard",
    "organizations",
    "account_fences",
    "memberships",
    "invitations",
    "invitation_consumptions",
    "sessions",
    "secrets",
    "notes",
    "note_history",
    "records",
    "capacity_slots",
    "membership_markers",
    "owner_only_data",
    "phase0_marker",
)


def grant_statements(role, table_grants, with_execute):
    """Build GRANT statements for one role."""
    statements = []
    statements.append("GRANT USAGE ON SCHEMA " + SCHEMA + " TO " + role)
    for entry in table_grants:
        statements.append(
            "GRANT " + entry[1] + " ON " + SCHEMA + "." + entry[0] + " TO " + role
        )
    if with_execute:
        for function in EXECUTE_FUNCTIONS:
            statements.append("GRANT EXECUTE ON FUNCTION " + function + " TO " + role)
    return statements


def revoke_statements(role):
    """Build the lock-down REVOKE statements (O3 and O4) for one runtime role.

    The first statement is the one that the timing probes use as T0.
    """
    statements = []
    statements.append("REVOKE ALL ON TABLE " + SCHEMA + ".records FROM " + role)
    for entry in BASELINE_TABLE_GRANTS:
        if entry[0] != "records":
            statements.append(
                "REVOKE ALL ON TABLE " + SCHEMA + "." + entry[0] + " FROM " + role
            )
    for function in EXECUTE_FUNCTIONS:
        statements.append("REVOKE EXECUTE ON FUNCTION " + function + " FROM " + role)
    statements.append("REVOKE ALL ON SCHEMA " + SCHEMA + " FROM " + role)
    return statements


def apply_statements(ctx, result, statements, label):
    """Run statements on the admin connection (each in its own transaction).

    Returns the number of failures. Steps are added to the result.
    """
    failures = 0
    for sql in statements:
        outcome = ctx.admin_run(sql)
        result.step(label + ": " + lib.label(sql, 90), outcome)
        if not outcome.ok:
            failures = failures + 1
    return failures


def apply_runtime_grants(ctx, result, role, label):
    """Grant the runtime baseline. If the column grant on platform_guard is refused,
    fall back to a table grant and remember it (RV-12 then records "design decision needed")."""
    failures = 0
    for sql in grant_statements(role, BASELINE_TABLE_GRANTS, True):
        outcome = ctx.admin_run(sql)
        result.step(label + ": " + lib.label(sql, 90), outcome)
        if outcome.ok:
            continue
        if "platform_guard" in sql and "(guard_version)" in sql:
            ctx.shared["column_grant_unsupported"] = True
            fallback = ctx.admin_run("GRANT SELECT, UPDATE ON " + SCHEMA + ".platform_guard TO " + role)
            result.step(label + ": fallback table grant on platform_guard", fallback)
            if not fallback.ok:
                failures = failures + 1
        else:
            failures = failures + 1
    return failures


def apply_baseline_grants(ctx, result):
    """Give both runtime roles and the owner their normal baseline grants."""
    failures = 0
    for role in RUNTIME_ROLES:
        failures = failures + apply_runtime_grants(ctx, result, role, "baseline")
    failures = failures + apply_statements(
        ctx,
        result,
        grant_statements(ROLE_OWNER, OWNER_TABLE_GRANTS, False),
        "owner baseline",
    )
    return failures


def restore_runtime_role(ctx, result, role):
    """Re-grant the baseline to one runtime role after a lock-down test.

    Returns the number of failed statements. A failure is also flagged on the
    result, so a probe cannot end in PASS with a broken restore.
    """
    failures = apply_runtime_grants(ctx, result, role, "restore")
    if failures > 0:
        result.flag_problem("restore of the baseline grants for " + role + " failed")
    return failures


def new_token_pair():
    """Return (raw token, sha256 digest) of a random 32-byte token."""
    token = os.urandom(32)
    digest = hashlib.sha256(token).digest()
    return token, digest


def seed_invitation(ctx, invitation_id, organization_id, token_digest):
    """Insert one invitation that is valid for one hour (as admin)."""
    return ctx.admin_run(
        "INSERT INTO probe.invitations "
        "(id, organization_id, email_key, token_digest, token_digest_hex, expires_at) "
        "VALUES (%s, %s, %s, %s, %s, clock_timestamp() + interval '1 hour')",
        (
            invitation_id,
            organization_id,
            "probe-" + str(invitation_id) + "@example.invalid",
            token_digest,
            token_digest.hex(),
        ),
    )


def reset_core_rows(ctx):
    """Reset the guard, the two organizations and 20 account fences (as admin).

    Returns True when the transaction committed.
    """
    statements = []
    statements.append(("DELETE FROM probe.platform_guard", None))
    statements.append(
        (
            "INSERT INTO probe.platform_guard (id, guard_version, locked) "
            "VALUES (1, 1, false)",
            None,
        )
    )
    statements.append(("DELETE FROM probe.organizations", None))
    statements.append(
        (
            "INSERT INTO probe.organizations (id, name, security_version, admin_count) "
            "VALUES (1, 'org-one', 1, 2)",
            None,
        )
    )
    statements.append(
        (
            "INSERT INTO probe.organizations (id, name, security_version, admin_count) "
            "VALUES (2, 'org-two', 1, 1)",
            None,
        )
    )
    statements.append(("DELETE FROM probe.account_fences", None))
    user_id = 1
    while user_id <= 20:
        statements.append(
            (
                "INSERT INTO probe.account_fences (user_id, fence_version) "
                "VALUES (%s, 1)",
                (user_id,),
            )
        )
        user_id = user_id + 1
    committed, outcomes = run_transaction(ctx.admin_conn(), statements)
    return committed


def seed_records(ctx, count):
    """Replace the content of probe.records by `count` rows (as admin)."""
    statements = []
    statements.append(("DELETE FROM probe.records", None))
    number = 1
    while number <= count:
        statements.append(
            (
                "INSERT INTO probe.records "
                "(id, organization_id, title, created_by_user_id) "
                "VALUES (%s, 1, %s, 1)",
                (number, "record-" + str(number)),
            )
        )
        number = number + 1
    committed, outcomes = run_transaction(ctx.admin_conn(), statements)
    return committed


def count_rows(ctx, sql, params=None):
    """Run a count query as admin and return the number (or -1 on failure)."""
    outcome = ctx.admin_run(sql, params)
    if not outcome.ok:
        return -1
    value = outcome.first_value()
    if value is None:
        return -1
    return int(value)


def wait_for_job(ctx, conn, job_id, max_seconds=180):
    """Wait for an asynchronous index job. Returns (status text, how).

    First tries sys.wait_for_job (CALL, then SELECT), then polls sys.jobs.
    """
    how = ""
    outcome = run_statement(conn, "CALL sys.wait_for_job(%s)", (job_id,))
    if outcome.ok:
        how = "call"
    else:
        outcome = run_statement(conn, "SELECT sys.wait_for_job(%s)", (job_id,))
        if outcome.ok:
            how = "select"
    status = ""
    waited = 0
    while waited <= max_seconds:
        status_outcome = run_statement(
            conn, "SELECT status FROM sys.jobs WHERE job_id = %s", (job_id,)
        )
        if status_outcome.ok and len(status_outcome.rows) > 0:
            status = str(status_outcome.rows[0][0])
            lowered = status.lower()
            if lowered != "submitted" and lowered != "processing":
                break
        else:
            if how != "":
                break
        time.sleep(2)
        waited = waited + 2
    if how == "":
        how = "poll"
    return status, how


def create_async_index(ctx, conn, result, label, sql):
    """Run CREATE INDEX ASYNC, wait for the job, return (ok, status, sqlstate)."""
    outcome = lib.run_guarded_statement(ctx, conn, sql)
    result.step(label + ": create", outcome)
    if not outcome.ok:
        return False, "", outcome.sqlstate
    job_id = outcome.first_value()
    if job_id is None:
        return True, "no-job-id", ""
    status, how = wait_for_job(ctx, conn, str(job_id))
    result.step(label + ": wait", None, "job status=" + status + " via " + how)
    return True, status, ""


def insert_many_rows(conn, table, first_id, count, payload_sql):
    """Insert `count` rows (id, payload) in the open transaction.

    Uses generate_series (the caller handles a refusal). Returns the outcome.
    """
    sql = (
        "INSERT INTO "
        + table
        + " (id, payload) SELECT g, "
        + payload_sql
        + " FROM generate_series(%s::bigint, %s::bigint) AS g"
    )
    return run_statement(conn, sql, (first_id, first_id + count - 1))


def fresh_ids(count):
    """Return a list of `count` distinct random ids."""
    ids = []
    while len(ids) < count:
        candidate = new_unique_id()
        if candidate not in ids:
            ids.append(candidate)
    return ids



def owner_of_function(ctx, signature):
    """Return the owner role name of a function from pg_shdepend (None if unreadable)."""
    outcome = ctx.admin_run(
        "SELECT (SELECT r.rolname FROM pg_catalog.pg_roles AS r WHERE r.oid = d.refobjid) "
        "FROM pg_catalog.pg_shdepend AS d WHERE d.classid = 'pg_catalog.pg_proc'::regclass "
        "AND d.objid = to_regprocedure(%s)::oid AND d.deptype = 'o'",
        (signature,),
    )
    if outcome.ok and len(outcome.rows) > 0:
        return outcome.rows[0][0]
    return None


def ensure_mapping(ctx, result, role, arn):
    """Make sure the IAM mapping of role to arn exists (re-grant if it is missing)."""
    check = ctx.admin_run(
        "SELECT count(*) FROM sys.iam_pg_role_mappings WHERE pg_role_name = %s", (role,)
    )
    if check.ok and check.first_value() is not None and int(check.first_value()) > 0:
        return True
    outcome = ctx.admin_run("AWS IAM GRANT " + role + " TO '" + arn + "'")
    result.step("restore: mapping of " + role, outcome)
    if not outcome.ok:
        result.flag_problem("restore of the IAM mapping of " + role + " failed")
        return False
    return True


def restore_everything(ctx, result):
    """Undo what the probes change, used after an interruption. Every failure is a problem."""
    for role in RUNTIME_ROLES:
        restore_runtime_role(ctx, result, role)
        arn = ctx.config.role_arns.get(role)
        if arn is not None:
            ensure_mapping(ctx, result, role, arn)
    steps = [
        "GRANT UPDATE ON TABLE probe.notes TO " + ROLE_A,
        "UPDATE probe.platform_guard SET locked = false WHERE id = 1",
        "REVOKE probe_exec_group FROM " + ROLE_A,
        "REVOKE probe_rv10_group FROM " + ROLE_A,
        "ALTER ROLE " + ROLE_OWNER + " LOGIN",
    ]
    for sql in steps:
        outcome = ctx.admin_run(sql)
        result.step("restore: " + lib.label(sql, 80), outcome)
        # A role or table that does not exist yet is not a failed restore.
        if (not outcome.ok) and outcome.sqlstate not in ("42704", "42P01", "42704"):
            result.flag_problem("restore step failed: " + lib.label(sql, 60))
