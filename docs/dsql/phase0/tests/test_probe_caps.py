"""Every runnable probe must fit its own caps of probe_plan.py (plan section 17.16).

Each probe runs with its real code, a real LoadGuard with the real statement and connection
caps, a fake connection and a virtual clock. Nothing reaches a network and nothing really
waits for a poll. The test proves that the caps do not stop a probe on its main path; it
does not say anything about the outcome on a real cluster.

RV-01M is not covered: it is OPTIONAL and needs an operator at an interactive terminal.
"""

import threading
import time

import psycopg
import pytest
from psycopg import pq

import dsql_probe_lib as lib
import probe_fixtures as fx
import probe_plan
import run_probes
import suite_revocation

ACCOUNT_ID = "123456789012"
ROLE_ARN_PREFIX = "arn:aws:iam::" + ACCOUNT_ID + ":role/dsql-phase0/"
INVALID_TOKEN = "invalid-token-for-calibration"
# Real seconds the main thread gives to the worker threads on every virtual sleep. OC-08 gets
# more, so that its flood writer reaches its own bound (the most statements the probe can run).
MAIN_THREAD_YIELD_SECONDS = 0.001
FLOOD_PROBE_YIELD_SECONDS = 0.2
# Real seconds the long query of RV-07 stays running after the last lock-down statement.
LONG_QUERY_TAIL_SECONDS = 0.5
ASSUMED_ROLE_ANSWER = (
    '{"Credentials": {"AccessKeyId": "AKIAFAKEFAKE1", "SecretAccessKey": "secretsecret1", '
    '"SessionToken": "tokentoken1"}}'
)

# The least number of statements a probe runs when it reaches its main path, as
# (connect, read, write, ddl). A probe that bails out early stays below these numbers.
MINIMUM_STATEMENTS = {
    "CAL-01": (6, 30, 30, 10),
    "SETUP": (3, 4, 29, 70),
    "TLS-01": (3, 0, 0, 0),
    "TT-01": (1, 190, 0, 39),
    "PR-01": (14, 7, 8, 40),
    "PR-02": (10, 4, 9, 40),
    "PR-03": (12, 6, 5, 50),
    "PR-04": (7, 7, 1, 50),
    "PR-05": (0, 1, 7, 40),
    "CT-01": (16, 39, 3, 50),
    "CT-02": (15, 12, 3, 55),
    "TO-01": (2, 20, 300, 39),
    "MG-01": (0, 6, 12, 16),
    "DF-01": (3, 13, 30, 39),
    "DF-02": (1, 2, 29, 50),
    "DF-03": (3, 2, 29, 40),
    "DF-04": (4, 5, 30, 50),
    "DF-05": (1, 7, 27, 45),
    "DF-06": (3, 1, 30, 40),
    "DF-07": (1, 10, 36, 40),
    "DF-08": (0, 0, 1, 5),
    "DF-09": (7, 7, 39, 45),
    "MG-02": (5, 16, 0, 49),
    "DG-01": (0, 2, 5, 5),
    "DG-02": (0, 1, 7, 5),
    "DG-04": (0, 1, 0, 5),
    "DG-05": (2, 25, 2, 3),
    "DG-06": (0, 2, 5, 5),
    "OC-01": (11, 17, 55, 39),
    "OC-02": (30, 31, 140, 39),
    "OC-06": (30, 46, 140, 39),
    "OC-07": (30, 46, 135, 39),
    "OC-08": (5, 100, 260, 39),
    "OC-09": (2, 7, 32, 39),
    "OC-10": (36, 55, 90, 39),
    "OC-11": (21, 31, 73, 43),
    "OC-12": (11, 17, 83, 39),
    "DG-03": (30, 37, 60, 2),
    "TO-02": (4, 50, 300, 39),
    "RV-01": (6, 2, 0, 2),
    "RV-02": (27, 50, 5, 170),
    "RV-03": (2, 7, 5, 69),
    "RV-04": (2, 6, 5, 69),
    "RV-05": (1, 5, 7, 69),
    "RV-06": (2, 5, 12, 69),
    "RV-07": (1, 2, 100, 100),
    "RV-08": (30, 50, 5, 450),
    "RV-09": (40, 1, 1400, 150),
    "RV-10": (45, 90, 20, 450),
    "RV-12": (7, 11, 47, 39),
    "TEARDOWN": (0, 5, 0, 120),
}

# A connection that is never refused is polled until the bound: these probes then run fewer
# rounds but far more reads. The least number of reads of each.
MINIMUM_READS_WHEN_NEVER_REFUSED = {
    "RV-02": 1500,
    "RV-03": 60,
    "RV-04": 150,
    "RV-05": 20,
    "RV-08": 380,
    "RV-10": 600,
}

RACE_PROBES = ("OC-01", "OC-02", "OC-06", "OC-07", "OC-11", "OC-12", "DG-03")
IAM_PROBES = ("MG-02", "RV-01")
# Seconds until a changed IAM mapping takes effect. The last value is never within a probe's wait.
IAM_DELAYS = (25, 45, 59, 100, 100000)
# MG-02 waits this long for the unmapped starting state; a slower change ends it without a result.
MG02_START_WAIT_SECONDS = 60


class Denied(psycopg.Error):
    sqlstate = "42501"


class AuthDenied(psycopg.Error):
    sqlstate = "28000"


class Conflict(psycopg.Error):
    sqlstate = "40001"


class VirtualClock:
    """A monotonic clock that only sleeping moves. Every thread has its own time line."""

    def __init__(self):
        self.main_thread = threading.get_ident()
        self.main_now = 1000.0
        self.local = threading.local()
        self.main_yield_seconds = MAIN_THREAD_YIELD_SECONDS

    def advance(self, seconds):
        if threading.get_ident() == self.main_thread:
            self.main_now = self.main_now + seconds
            return self.main_now
        if not hasattr(self.local, "now"):
            self.local.now = self.main_now
        self.local.now = self.local.now + seconds
        return self.local.now

    def monotonic(self):
        return self.advance(0.001)

    def sleep(self, seconds):
        self.advance(seconds)
        if threading.get_ident() == self.main_thread:
            threading.Event().wait(self.main_yield_seconds)


class FakeCluster:
    """The little state the probes look at: the table grant of role A and the IAM mappings."""

    def __init__(self):
        self.records_revoked = False
        self.unmapped = set()
        self.every_second_commit_conflicts = False
        self.open_connections_keep_reading = False
        self.iam_delay = 0
        self.unmapped_at = {}
        self.mapped_at = {}
        self.removal_took_effect = set()
        self.commit_count = 0
        self.commit_lock = threading.Lock()
        self.lockdown_committed = threading.Event()

    def open_connection(self, endpoint, root_cert, user, token, autocommit=True, options=None,
                        hostaddr=None, sslmode="verify-full"):
        if token == INVALID_TOKEN or user == "probe_definer_owner":
            raise AuthDenied("access denied")
        if self.iam_delay > 0 and (user == fx.ROLE_A or user == fx.ROLE_B):
            return self.open_with_slow_iam(user)
        if user in self.unmapped:
            raise AuthDenied("access denied")
        return FakeConnection(self, user)

    def open_with_slow_iam(self, user):
        """A removed mapping still works for a while, and so does the refusal after a new grant."""
        now = time.monotonic()
        if user in self.unmapped:
            self.mapped_at.pop(user, None)
            if user not in self.unmapped_at:
                self.unmapped_at[user] = now
            if now - self.unmapped_at[user] < self.iam_delay:
                return FakeConnection(self, user)
            self.removal_took_effect.add(user)
            raise AuthDenied("access denied")
        if user in self.removal_took_effect:
            if user not in self.mapped_at:
                self.mapped_at[user] = now
            if now - self.mapped_at[user] < self.iam_delay:
                raise AuthDenied("access denied")
        return FakeConnection(self, user)

    def apply_admin_statement(self, text):
        upper = text.upper()
        if upper.startswith("REVOKE ALL ON TABLE PROBE.RECORDS FROM PROBE_RUNTIME_A"):
            self.records_revoked = True
        if upper.startswith("GRANT ") and "PROBE.RECORDS TO PROBE_RUNTIME_A" in upper:
            self.records_revoked = False
        if upper.startswith("REVOKE ALL ON SCHEMA PROBE FROM PROBE_RUNTIME_A"):
            self.lockdown_committed.set()
        if upper.startswith("AWS IAM REVOKE"):
            self.unmapped.add(text.split()[3])
        if upper.startswith("AWS IAM GRANT"):
            self.unmapped.discard(text.split()[3])

    def commit_conflicts(self):
        with self.commit_lock:
            self.commit_count = self.commit_count + 1
            return self.commit_count % 2 == 0


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows
        self.description = None
        if rows is not None:
            self.description = ["column"]
        self.rowcount = 1

    def fetchall(self):
        return self.rows


class FakeAnswer:
    """The result of the simple query protocol (pgconn.exec_)."""

    def __init__(self, sqlstate):
        self.status = pq.ExecStatus.TUPLES_OK
        self.ntuples = 1
        self.sqlstate = sqlstate
        self.error_message = b""
        if sqlstate != "":
            self.status = pq.ExecStatus.FATAL_ERROR
            self.error_message = b"denied"

    def error_field(self, code):
        return self.sqlstate.encode()


class FakePgConnection:
    def __init__(self, connection):
        self.connection = connection
        self.socket = -1

    def exec_(self, sql):
        try:
            self.connection.execute(sql.decode())
        except psycopg.Error as exc:
            return FakeAnswer(exc.sqlstate)
        return FakeAnswer("")

    def send_query(self, sql):
        return None

    def flush(self):
        return 0

    def finish(self):
        self.connection.closed = True


class FakeConnection:
    def __init__(self, cluster, user):
        self.cluster = cluster
        self.user = user
        self.closed = False
        self.broken = False
        self.pgconn = FakePgConnection(self)
        self.opened_before_revoke = not cluster.records_revoked

    def close(self):
        self.closed = True

    def cancel(self):
        return None

    def execute(self, sql, params=None):
        text = " ".join(str(sql).split())
        upper = text.upper()
        if self.user == "admin":
            self.cluster.apply_admin_statement(text)
        else:
            self.check_runtime_statement(upper)
        if str(sql) == suite_revocation.HEAVY_SQL:
            self.cluster.lockdown_committed.wait(10)
            threading.Event().wait(LONG_QUERY_TAIL_SECONDS)
        rows = None
        if upper.startswith(("SELECT", "WITH", "SHOW", "EXPLAIN")):
            rows = [(1,)]
            if "TO_REGCLASS" in upper:
                rows = [(True,)]
        if upper.startswith("CREATE") and "INDEX ASYNC" in upper:
            rows = [("job",)]
        if "FROM SYS.JOBS" in upper:
            rows = [("completed",)]
        return FakeCursor(rows)

    def check_runtime_statement(self, upper):
        if upper == "COMMIT" and self.cluster.every_second_commit_conflicts:
            if self.cluster.commit_conflicts():
                raise Conflict("conflict")
        if self.user != fx.ROLE_A or not self.cluster.records_revoked:
            return
        if self.cluster.open_connections_keep_reading and self.opened_before_revoke:
            return
        if "PROBE" in upper or upper.startswith("EXECUTE"):
            raise Denied("permission denied")


def fake_run_aws(arguments, extra_env=None, label="aws"):
    if "assume-role" in arguments:
        return ASSUMED_ROLE_ANSWER
    return "faketoken-0123456789"


def fake_abort_socket(conn):
    conn.closed = True
    return True


def fake_resolve_host(host):
    return "192.0.2.1"


@pytest.fixture
def cluster(monkeypatch):
    """A fake cluster and a virtual clock in place of the network and of real waiting."""
    fake = FakeCluster()
    clock = VirtualClock()
    fake.clock = clock
    monkeypatch.setattr(time, "monotonic", clock.monotonic)
    monkeypatch.setattr(time, "sleep", clock.sleep)
    monkeypatch.setattr(lib, "open_connection", fake.open_connection)
    monkeypatch.setattr(lib, "run_aws", fake_run_aws)
    monkeypatch.setattr(lib, "abort_socket", fake_abort_socket)
    monkeypatch.setattr(lib, "resolve_host", fake_resolve_host)
    # The calibrated denial messages are process wide: the fake's message must not outlive a test.
    monkeypatch.setattr(lib, "_calibrated_denials", [])
    return fake


def make_config(results_dir):
    config = lib.ProbeConfig()
    config.profile = "test-profile"
    config.region = "eu-north-1"
    config.endpoint = "abc.dsql.eu-north-1.on.aws"
    config.root_cert = "/nonexistent/root.pem"
    config.results_dir = results_dir
    config.account_id = ACCOUNT_ID
    config.role_arns = {
        "probe_runtime_a": ROLE_ARN_PREFIX + "runtime-a",
        "probe_runtime_b": ROLE_ARN_PREFIX + "runtime-b",
        "probe_definer_owner": ROLE_ARN_PREFIX + "owner",
    }
    config.rv07_reduced = True
    config.tx_bound_seconds = 300
    config.rv02_max_seconds = 3900
    return config


def find_probe(probe_id):
    """Return (suite name, probe function) of a probe id."""
    for suite_name in run_probes.SUITE_PROBES:
        for probe in run_probes.SUITE_PROBES[suite_name]:
            if probe[0] == probe_id:
                return suite_name, probe[1]
    raise AssertionError("no probe function for " + probe_id)


def runnable_probe_ids():
    ids = []
    for row in probe_plan.PLAN_ROWS:
        if row[5] == probe_plan.STATE_ACTIVE or row[5] == probe_plan.STATE_GATED:
            ids.append(row[0])
    return ids


def iam_cases():
    cases = []
    for probe_id in IAM_PROBES:
        for delay in IAM_DELAYS:
            cases.append((probe_id, delay))
    return cases


def run_with_real_caps(probe_id, cluster, tmp_path):
    """Run one probe the way the runner does it. Returns (guard, result)."""
    if probe_id == "OC-08":
        cluster.clock.main_yield_seconds = FLOOD_PROBE_YIELD_SECONDS
    suite_name, function = find_probe(probe_id)
    guard = lib.LoadGuard()
    lib.install_load_guard(guard)
    ctx = lib.ProbeContext(make_config(str(tmp_path)))
    ctx.shared["restore_hook"] = fx.restore_everything
    try:
        if suite_name not in run_probes.MARKER_FREE_SUITES:
            guard.start_probe("RUNNER", probe_plan.RUNNER_CAPS, probe_plan.MAX_CONNECTIONS_DEFAULT)
            assert lib.marker_present(ctx)
        guard.start_probe(probe_id, probe_plan.probe_caps(probe_id), probe_plan.max_connections(probe_id))
        result = lib.run_probe(ctx, probe_id, function)
    finally:
        ctx.close_all()
    return guard, result


def assert_fits_and_reaches_main_path(probe_id, guard, result):
    counts = guard.per_probe[probe_id]
    assert guard.tripped == "", probe_id + ": " + guard.tripped
    measured = (counts["connect"], counts["read"], counts["write"], counts["ddl"])
    minimum = MINIMUM_STATEMENTS[probe_id]
    index = 0
    while index < len(minimum):
        assert measured[index] >= minimum[index], (
            probe_id + " stopped early: " + str(measured) + " below " + str(minimum) + " " + result.note
        )
        index = index + 1


def test_every_runnable_probe_has_a_minimum():
    assert sorted(MINIMUM_STATEMENTS) == sorted(runnable_probe_ids())


@pytest.mark.parametrize("probe_id", runnable_probe_ids())
def test_probe_stays_within_its_caps(probe_id, cluster, tmp_path):
    guard, result = run_with_real_caps(probe_id, cluster, tmp_path)
    assert_fits_and_reaches_main_path(probe_id, guard, result)


@pytest.mark.parametrize("probe_id", RACE_PROBES)
def test_race_probe_with_one_conflict_loser_per_pair_stays_within_its_caps(probe_id, cluster, tmp_path):
    cluster.every_second_commit_conflicts = True
    guard, result = run_with_real_caps(probe_id, cluster, tmp_path)
    assert_fits_and_reaches_main_path(probe_id, guard, result)


@pytest.mark.parametrize("probe_id", sorted(MINIMUM_READS_WHEN_NEVER_REFUSED))
def test_probe_stays_within_its_caps_when_open_connections_are_never_refused(probe_id, cluster, tmp_path):
    cluster.open_connections_keep_reading = True
    guard, result = run_with_real_caps(probe_id, cluster, tmp_path)
    assert guard.tripped == "", probe_id + ": " + guard.tripped
    reads = guard.per_probe[probe_id]["read"]
    assert reads >= MINIMUM_READS_WHEN_NEVER_REFUSED[probe_id], probe_id + " reads " + str(reads) + " " + result.note


@pytest.mark.parametrize("probe_id, delay", iam_cases())
def test_probe_stays_within_its_caps_with_slow_iam_propagation(probe_id, delay, cluster, tmp_path):
    cluster.iam_delay = delay
    guard, result = run_with_real_caps(probe_id, cluster, tmp_path)
    if probe_id == "MG-02" and delay > MG02_START_WAIT_SECONDS:
        # By design the probe gives up before its main path: it must do so inside the caps.
        assert guard.tripped == "", guard.tripped
        assert result.outcome == lib.STATUS_ERROR
        assert guard.per_probe[probe_id]["connect"] >= MG02_START_WAIT_SECONDS
        return
    assert_fits_and_reaches_main_path(probe_id, guard, result)
