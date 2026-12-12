"""Fake connections, cursors, clocks and a fake probe context for the offline tests.

Nothing here talks to a network. The fake database errors are created from
psycopg.Error with a class level `sqlstate`, because the library reads
`error.sqlstate`.
"""

import datetime
import time

import psycopg

import cost_gate
import dsql_probe_lib as lib
import probe_fixtures as fx
import probe_plan

ACCOUNT = "123456789012"
OTHER_ACCOUNT = "210987654321"
REGION = "eu-north-1"
ENDPOINT = "abcdefghijklmnopqrstuvwxyz.dsql.eu-north-1.on.aws"
PROFILE = "phase0-test"
ROLE_PATH_PREFIX = "arn:aws:iam::" + ACCOUNT + ":role/dsql-phase0/"
ARN_A = ROLE_PATH_PREFIX + "runtime-a"
ARN_B = ROLE_PATH_PREFIX + "runtime-b"
ARN_OWNER = ROLE_PATH_PREFIX + "owner-probe"
FAKE_TOKEN = "FAKE-IAM-TOKEN-must-never-leak-0123456789"
FAKE_ACCESS_KEY = "AKIAFAKEFAKEFAKE0001"
FAKE_SECRET_KEY = "fake-secret-access-key-value-0002"
FAKE_SESSION_TOKEN = "fake-session-token-value-0003"


def make_db_error(message, sqlstate):
    """Return a psycopg.Error whose sqlstate attribute is the given value (or None)."""
    namespace = {"sqlstate": sqlstate}
    error_class = type("FakeDbError", (psycopg.Error,), namespace)
    return error_class(message)


# ---------------------------------------------------------------------------
# Statement outcomes
# ---------------------------------------------------------------------------


def ok_outcome(rows=None):
    outcome = lib.StatementOutcome()
    outcome.ok = True
    if rows is not None:
        outcome.rows = rows
        outcome.rowcount = len(rows)
    return outcome


def failed_outcome(sqlstate, message="failed", connection_lost=False):
    outcome = lib.StatementOutcome()
    outcome.ok = False
    outcome.sqlstate = sqlstate
    outcome.message = message
    outcome.connection_lost = connection_lost
    return outcome


# ---------------------------------------------------------------------------
# Fake connection
# ---------------------------------------------------------------------------


class FakeCursor:
    """The part of a psycopg cursor that run_statement reads."""

    def __init__(self, rows):
        self.rows = rows
        self.description = None
        self.rowcount = 0
        if rows is not None:
            self.description = ("value",)
            self.rowcount = len(rows)

    def fetchall(self):
        return list(self.rows)


def ok_item(rows=None):
    """One scripted answer: the statement works and returns rows (default one row)."""
    if rows is None:
        rows = [(3,)]
    return ("ok", rows, "", False)


def error_item(sqlstate, message="scripted error", closes=False):
    """One scripted answer: the statement fails with this SQLSTATE (None means no SQLSTATE)."""
    return ("error", sqlstate, message, closes)


class ScriptConn:
    """A connection that answers execute() from a list. The last answer repeats."""

    def __init__(self, script=None):
        if script is None:
            script = [ok_item()]
        self.script = script
        self.position = 0
        self.calls = []
        self.closed = False
        self.broken = False
        self.close_calls = 0

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        if len(self.script) == 0:
            raise AssertionError("empty script")
        index = self.position
        if index >= len(self.script):
            index = len(self.script) - 1
        else:
            self.position = self.position + 1
        item = self.script[index]
        if item[0] == "ok":
            return FakeCursor(item[1])
        if item[3]:
            self.closed = True
        raise make_db_error(item[2], item[1])

    def close(self):
        self.closed = True
        self.close_calls = self.close_calls + 1


# ---------------------------------------------------------------------------
# Fake clock
# ---------------------------------------------------------------------------


class FakeStopwatch:
    """A clock that moves one second every time elapsed_seconds() is asked.

    The probe loops ask the clock once per iteration, so a loop bound of N
    seconds ends after about N iterations without waiting in real time.
    """

    def __init__(self):
        self.now = 0.0

    def elapsed_seconds(self):
        current = self.now
        self.now = self.now + 1.0
        return current

    def elapsed_ms(self):
        return int(self.now * 1000)


# ---------------------------------------------------------------------------
# Fake probe context
# ---------------------------------------------------------------------------


def make_config():
    config = lib.ProbeConfig()
    config.profile = PROFILE
    config.region = REGION
    config.endpoint = ENDPOINT
    config.root_cert = "/nonexistent/root.pem"
    config.account_id = ACCOUNT
    config.role_arns[fx.ROLE_A] = ARN_A
    config.role_arns[fx.ROLE_B] = ARN_B
    config.role_arns[fx.ROLE_OWNER] = ARN_OWNER
    return config


class FakeCtx:
    """A stand-in for lib.ProbeContext that never connects anywhere.

    Handlers (functions set by the test) decide what the connection helpers return.
    """

    def __init__(self):
        self.config = make_config()
        self.shared = {}
        self.admin_sql = []
        self.admin_ok = True
        self.fail_rules = []
        self.rows_rules = []
        self.fresh_handler = None
        self.fresh_calls = []
        self.with_token_handler = None
        self.with_token_calls = []
        self.role_handler = None
        self.role_calls = []
        self.run_as_handler = None
        self.run_as_calls = []
        self.open_role_queue = []
        self.open_role_calls = []
        self.admin_connection_queue = []
        self.open_admin_calls = 0
        self.token_requests = []
        self.mint_calls = []
        self.opened = []

    def role_arn(self, db_role):
        arn = self.config.role_arns.get(db_role)
        if arn is None:
            raise lib.ProbeToolError("no IAM role ARN was given for " + db_role)
        return arn

    def admin_run(self, sql, params=None):
        self.admin_sql.append(sql)
        for rule in self.fail_rules:
            if sql.startswith(rule[0]):
                return failed_outcome(rule[1], "scripted admin failure")
        if not self.admin_ok:
            return failed_outcome("XX000", "scripted admin failure")
        for rule in self.rows_rules:
            if rule[0] in sql:
                return ok_outcome(rule[1])
        return ok_outcome()

    def get_token(self, db_role):
        self.token_requests.append(db_role)
        return FAKE_TOKEN

    def calibrate_auth_denial(self, result=None):
        """Stand-in for the calibration step: a known denial with SQLSTATE 28000."""
        outcome = failed_outcome("28000", "authentication failed", connection_lost=True)
        lib.register_denial_message(outcome.message)
        if result is not None:
            result.step("calibration: a known authentication denial (invalid token)", outcome)
        return outcome

    def mint_token(self, db_role):
        self.mint_calls.append(db_role)
        return FAKE_TOKEN, time.monotonic()

    def try_open_role_fresh(self, db_role, user=None):
        self.fresh_calls.append((db_role, user))
        return self.fresh_handler(self, db_role, user)

    def try_open_with_token(self, user_name, token, minted_at):
        self.with_token_calls.append((user_name, token))
        return self.with_token_handler(self, user_name, token, minted_at)

    def try_open_role(self, db_role, user=None, options=None):
        self.role_calls.append((db_role, user, options))
        if self.role_handler is not None:
            return self.role_handler(self, db_role, user, options)
        conn = ScriptConn([ok_item()])
        self.opened.append(conn)
        return conn, ok_outcome()

    def open_role(self, db_role, autocommit=True, options=None, user=None):
        self.open_role_calls.append(db_role)
        if len(self.open_role_queue) > 0:
            conn = self.open_role_queue.pop(0)
        else:
            conn = ScriptConn([ok_item()])
        self.opened.append(conn)
        return conn

    def open_admin(self, autocommit=True):
        self.open_admin_calls = self.open_admin_calls + 1
        conn = self.admin_connection_queue.pop(0)
        self.opened.append(conn)
        return conn

    def run_as(self, db_role, sql, params=None, user=None):
        self.run_as_calls.append((db_role, sql))
        if self.run_as_handler is not None:
            return self.run_as_handler(self, db_role, sql, user)
        return ok_outcome([(3,)])

    def close_all(self):
        return None


def admin_sql_starting_with(ctx, prefix):
    """Return the recorded admin statements that start with the prefix."""
    found = []
    for sql in ctx.admin_sql:
        if sql.startswith(prefix):
            found.append(sql)
    return found


# ---------------------------------------------------------------------------
# Budget ledger for the tests of run_probes.main
# ---------------------------------------------------------------------------

TEST_TODAY = datetime.date(2026, 12, 12)
TEST_PRICES = {"connect": 0.5, "read": 0.5, "write": 1.0, "ddl": 2.0}


def make_calibrated_ledger(cluster_id, u0=0.0):
    """Return a ledger of TEST_TODAY whose calibration is recorded and whose phase P1C is closed."""
    ledger = cost_gate.new_ledger(u0, TEST_TODAY, cluster_id)
    ledger["calibration"]["state"] = cost_gate.CALIBRATION_RECORDED
    ledger["calibration"]["d"] = dict(TEST_PRICES)
    ledger["calibration"]["counts"] = {"connect": 6, "read": 30, "write": 30, "ddl": 11, "other": 0}
    ledger["closed_phases"][cost_gate.CALIBRATION_PHASE] = {"closed_at": "test"}
    return ledger


def write_approved_ledger(cluster_id, phase, probe_ids=None, optional_ids=None):
    """Save a ledger in which every earlier phase is closed and `phase` is approved for TEST_TODAY."""
    ledger = make_calibrated_ledger(cluster_id)
    for name in cost_gate.earlier_phases(phase):
        ledger["closed_phases"][name] = {"closed_at": "test"}
    if phase == cost_gate.CALIBRATION_PHASE:
        ledger["calibration"] = {"state": cost_gate.CALIBRATION_NONE, "counts": {}, "d": {}, "idle_metered": False}
        ledger["closed_phases"] = {}
    if optional_ids is None:
        optional_ids = []
    if probe_ids is None:
        probe_ids = probe_plan.phase_probe_ids(phase, (probe_plan.STATE_ACTIVE,))
        for probe_id in optional_ids:
            probe_ids.append(probe_id)
    caps = probe_plan.approval_caps(probe_ids)
    cost_gate.add_approval(ledger, phase, probe_ids, optional_ids, caps, 0.0, 0.0, TEST_TODAY)
    cost_gate.save_ledger(ledger)
    return ledger
