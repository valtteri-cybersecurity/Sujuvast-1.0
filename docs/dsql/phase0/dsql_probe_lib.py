"""Shared helpers for the Aurora DSQL phase 0 probes.

Rules of this file (and of every probe module):
- Python standard library and psycopg 3 only.
- IAM tokens come from the AWS CLI, called with a list of arguments
  (never through a shell). Temporary role credentials are passed only through
  the environment of that child process.
- Tokens and credentials are never printed, logged or written. Every secret
  that is created is registered here, and every text that leaves this module
  (messages, results) is scrubbed against the registered secrets.
"""

import datetime
import json
import os
import socket
import subprocess
import threading
import time

import psycopg
from psycopg import pq

CONNECT_TIMEOUT_SECONDS = 10
TOKEN_EXPIRES_SECONDS = 900
TOKEN_CACHE_SECONDS = 600
# Admin tokens live 5 minutes (agent C, CloudShell condition); a cached admin
# token is reused for 4 minutes at most, so it never reaches a connect expired.
ADMIN_TOKEN_EXPIRES_SECONDS = 300
ADMIN_TOKEN_CACHE_SECONDS = 240
ASSUME_ROLE_SECONDS = 3600
CREDENTIAL_CACHE_SECONDS = 1800
ADMIN_CONNECTION_MAX_SECONDS = 2700

STATUS_PASS = "PASS"
STATUS_FAIL = "FAIL"
STATUS_RECORDED = "RECORDED"
STATUS_ERROR = "ERROR"

SQLSTATE_PRIVILEGE = "42501"
SQLSTATE_SERIALIZATION = "40001"
SQLSTATE_UNIQUE = "23505"
SQLSTATE_CHECK = "23514"
SQLSTATE_NOT_NULL = "23502"
SQLSTATE_FOREIGN_KEY = "23503"
SQLSTATE_QUERY_CANCELED = "57014"

# Errors that only say "the object already exists" (setup can run twice).
ALREADY_EXISTS_STATES = ("42710", "42P07", "42P06", "42723", "42P16")

ARN_ALLOWED_CHARACTERS = (
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+=,.@_-:/"
)

_registered_secrets = []
_registered_secrets_lock = threading.Lock()


class ProbeToolError(Exception):
    """A tool problem (AWS CLI, arguments, safety gate). The text has no secret."""


class LoadLimitStop(Exception):
    """The load guard stopped the run (plan section 17.16). The text has no secret."""


# ---------------------------------------------------------------------------
# Load guard: statement and connection caps of the zero-cost plan (section 17.16)
# ---------------------------------------------------------------------------

STATEMENT_CLASSES = ("connect", "read", "write", "ddl", "other")
READ_CLASS_WORDS = ("SELECT", "WITH", "EXPLAIN", "SHOW", "BEGIN", "START", "ROLLBACK", "SET", "RESET", "PREPARE", "EXECUTE")
WRITE_CLASS_WORDS = ("INSERT", "UPDATE", "DELETE", "COMMIT", "END", "CALL")
DDL_CLASS_WORDS = ("CREATE", "ALTER", "DROP", "GRANT", "REVOKE", "AWS")
DATA_CHANGING_WORDS = ("INSERT", "UPDATE", "DELETE")
IDENTIFIER_CHARACTERS = "abcdefghijklmnopqrstuvwxyz0123456789_"
# Statements that the restore hook may still run after the guard has stopped a probe.
CLEANUP_RESERVE_STATEMENTS = 150


def first_sql_word(sql):
    """Return the first word of a statement in upper case (comment lines are skipped)."""
    for line in str(sql).splitlines():
        stripped = line.strip()
        if stripped == "" or stripped.startswith("--"):
            continue
        word = ""
        for character in stripped:
            if character.isalpha() or character == "_":
                word = word + character
            else:
                break
        return word.upper()
    return ""


def has_probe_function_call(sql):
    """True when the text calls a function of a probe schema, like probe.redeem_invitation(...).

    Such a call may write (a definer function), so the statement is counted as a write.
    """
    lowered = str(sql).lower()
    position = lowered.find("probe")
    while position >= 0:
        index = position + len("probe")
        while index < len(lowered) and lowered[index] in IDENTIFIER_CHARACTERS:
            index = index + 1
        if index < len(lowered) and lowered[index] == ".":
            name_start = index + 1
            index = name_start
            while index < len(lowered) and lowered[index] in IDENTIFIER_CHARACTERS:
                index = index + 1
            if index > name_start and index < len(lowered) and lowered[index] == "(":
                return True
        position = lowered.find("probe", position + 1)
    return False


def classify_statement(sql):
    """Return the statement class used by the load guard and the cost gate.

    read: plain reads and transaction control. write: data changes, COMMIT and calls of probe
    functions. ddl: schema and privilege statements. other: anything else (the gate prices it
    like the most expensive class).
    """
    word = first_sql_word(sql)
    if word in DDL_CLASS_WORDS:
        return "ddl"
    if word in WRITE_CLASS_WORDS:
        return "write"
    if word in READ_CLASS_WORDS:
        if has_probe_function_call(sql):
            return "write"
        if word == "WITH":
            cleaned = str(sql).upper()
            for character in "(),;":
                cleaned = cleaned.replace(character, " ")
            for part in cleaned.split():
                if part in DATA_CHANGING_WORDS:
                    return "write"
        return "read"
    return "other"


class LoadGuard:
    """Counts connects and statements of the running probe and stops the run at a cap.

    The caps come from probe_plan.py. A probe without caps may not run anything. Once the
    guard has tripped every later statement is refused, except the bounded restore that
    run_probe starts with enter_cleanup().
    """

    def __init__(self):
        self.probe_id = ""
        self.caps = None
        self.max_connections = 0
        self.counts = {}
        self.per_probe = {}
        self.tripped = ""
        self.in_cleanup = False
        self.cleanup_left = 0
        self.cleanup_used = 0
        self.cleanup_thread = None
        self._lock = threading.Lock()

    def start_probe(self, probe_id, caps, max_connections):
        """Set the caps of the next probe. caps maps every statement class to a number."""
        with self._lock:
            self.probe_id = probe_id
            self.caps = {}
            self.counts = {}
            for name in STATEMENT_CLASSES:
                self.caps[name] = int(caps.get(name, 0))
                self.counts[name] = 0
            self.max_connections = int(max_connections)
            self.per_probe[probe_id] = self.counts
            self.in_cleanup = False

    def trip(self, reason):
        """Stop the run. Returns the reason that is kept (the first one wins)."""
        with self._lock:
            if self.tripped == "":
                self.tripped = reason
            return self.tripped

    def note(self, statement_class):
        """Count one connect or statement; raise LoadLimitStop when it is over a cap."""
        with self._lock:
            if self.in_cleanup:
                if threading.get_ident() != self.cleanup_thread:
                    # A worker thread that is still running must not use up the restore reserve.
                    raise LoadLimitStop("the run is being cleaned up: no other thread may run anything")
                if self.cleanup_left <= 0:
                    raise LoadLimitStop("the restore reserve of the load guard is used up")
                self.cleanup_left = self.cleanup_left - 1
                self.cleanup_used = self.cleanup_used + 1
                return
            if self.tripped != "":
                raise LoadLimitStop(self.tripped)
            if self.caps is None:
                self.tripped = "no load caps are set: nothing may run"
                raise LoadLimitStop(self.tripped)
            name = statement_class
            if name not in self.caps:
                name = "other"
            if self.counts[name] + 1 > self.caps[name]:
                self.tripped = (
                    "load cap reached in " + self.probe_id + ": more than " + str(self.caps[name])
                    + " statements of class " + name
                )
                raise LoadLimitStop(self.tripped)
            self.counts[name] = self.counts[name] + 1

    def note_quiet(self, statement_class):
        """Count a statement of a cleanup helper without raising (ROLLBACK in a finally block)."""
        with self._lock:
            if self.caps is None or self.in_cleanup:
                return
            name = statement_class
            if name not in self.counts:
                name = "other"
            self.counts[name] = self.counts[name] + 1

    def enter_cleanup(self):
        """Allow the restore hook (the calling thread only) a bounded number of statements."""
        with self._lock:
            if self.in_cleanup:
                return
            self.in_cleanup = True
            self.cleanup_left = CLEANUP_RESERVE_STATEMENTS
            self.cleanup_thread = threading.get_ident()

    def totals(self):
        """Return the counts of the whole run per statement class."""
        with self._lock:
            sums = {}
            for name in STATEMENT_CLASSES:
                sums[name] = 0
            for probe_id in self.per_probe:
                for name in STATEMENT_CLASSES:
                    sums[name] = sums[name] + self.per_probe[probe_id].get(name, 0)
            return sums

    def report(self):
        """Return a JSON-safe summary for the results file and the budget ledger."""
        totals = self.totals()
        with self._lock:
            per_probe = {}
            for probe_id in self.per_probe:
                per_probe[probe_id] = dict(self.per_probe[probe_id])
            return {
                "per_probe": per_probe,
                "totals": totals,
                "stopped": self.tripped,
                "restore_statements_after_stop": self.cleanup_used,
            }


_load_guard = None


def install_load_guard(guard):
    """Make guard the load guard of this process (None removes it; only tests do that)."""
    global _load_guard
    _load_guard = guard


def current_load_guard():
    return _load_guard


def note_statement(sql):
    """Count one statement on the installed load guard (may raise LoadLimitStop)."""
    guard = _load_guard
    if guard is not None:
        guard.note(classify_statement(sql))


def note_connect():
    """Count one connection attempt on the installed load guard (may raise LoadLimitStop).

    Refuses when no load guard is installed: nothing may connect without caps.
    """
    guard = _load_guard
    if guard is None:
        raise ProbeToolError("no load guard is installed: connections are refused")
    guard.note("connect")


# ---------------------------------------------------------------------------
# Secrets, time, timer
# ---------------------------------------------------------------------------


def register_secret(value, replacement="[removed]"):
    """Remember a text so that scrub_text replaces it everywhere.

    Used for tokens and credentials, and to mask role ARNs and the account id.
    """
    if value is None:
        return
    text = str(value)
    if len(text) < 8:
        return
    with _registered_secrets_lock:
        for entry in _registered_secrets:
            if entry[0] == text:
                return
        _registered_secrets.append((text, replacement))


def scrub_text(text):
    """Return the text with every registered secret replaced."""
    cleaned = str(text)
    with _registered_secrets_lock:
        known = list(_registered_secrets)
    for entry in known:
        cleaned = cleaned.replace(entry[0], entry[1])
    return cleaned


_calibrated_denials = []
_calibrated_denials_lock = threading.Lock()


def register_denial_message(message):
    """Remember the exact message of a known authentication denial (calibration step)."""
    with _calibrated_denials_lock:
        if message != "" and message not in _calibrated_denials:
            _calibrated_denials.append(message)


def calibrated_denial_messages():
    with _calibrated_denials_lock:
        return list(_calibrated_denials)


def label(text, limit):
    """Scrub first, then shorten (a cut can hide the start of a registered secret)."""
    return scrub_text(text)[:limit]


def resolve_host(host):
    """Return the IPv4 address of host (the only name lookup of the suite; patchable in tests)."""
    return socket.gethostbyname(host)


def utc_now_text():
    """Return the current UTC time as an ISO 8601 text with milliseconds."""
    now = datetime.datetime.now(datetime.timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (now.microsecond // 1000)


class Stopwatch:
    """Monotonic timer in milliseconds."""

    def __init__(self):
        self.started = time.monotonic()

    def elapsed_ms(self):
        return int((time.monotonic() - self.started) * 1000)

    def elapsed_seconds(self):
        return time.monotonic() - self.started


def validate_role_arn(arn, required_prefix=None):
    """Refuse a text that is not a plain IAM role ARN (it goes into SQL).

    required_prefix is the approved prefix arn:aws:iam::<account>:role/dsql-phase0/.
    """
    if not isinstance(arn, str):
        raise ProbeToolError("role ARN is missing")
    if not arn.startswith("arn:aws:iam::"):
        raise ProbeToolError("role ARN must start with arn:aws:iam::")
    if len(arn) > 300:
        raise ProbeToolError("role ARN is too long")
    for character in arn:
        if character not in ARN_ALLOWED_CHARACTERS:
            raise ProbeToolError("role ARN has a character that is not allowed")
    if required_prefix is not None:
        if not arn.startswith(required_prefix):
            raise ProbeToolError(
                "role ARN is not under the approved path arn:aws:iam::<confirmed account>:role/dsql-phase0/"
            )
        if len(arn) == len(required_prefix):
            raise ProbeToolError("role ARN has no role name")
        remainder = arn[len(required_prefix):]
        if "/" in remainder:
            raise ProbeToolError("role ARN path is nested: the role name must follow dsql-phase0/ directly")
    if ".." in arn:
        raise ProbeToolError("role ARN must not contain ..")
    return arn


# ---------------------------------------------------------------------------
# AWS CLI helpers (no shell, secrets only in the child environment)
# ---------------------------------------------------------------------------


def run_aws(arguments, extra_env=None, label="aws"):
    """Run the AWS CLI and return its stdout. Never includes secrets in errors."""
    command = ["aws"]
    for argument in arguments:
        command.append(argument)
    environment = dict(os.environ)
    environment.pop("AWS_PROFILE", None)
    environment.pop("AWS_DEFAULT_PROFILE", None)
    if extra_env is not None:
        for key in extra_env:
            environment[key] = extra_env[key]
    try:
        completed = subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            env=environment,
        )
    except FileNotFoundError:
        raise ProbeToolError("the aws command was not found") from None
    except subprocess.CalledProcessError as exc:
        detail = scrub_text(str(exc.stderr)).strip()
        detail = detail.splitlines()
        first_line = ""
        if len(detail) > 0:
            first_line = detail[0][:200]
        raise ProbeToolError(
            label + " failed with exit code " + str(exc.returncode) + ": " + first_line
        ) from None
    return completed.stdout.strip()


def profile_arguments(profile):
    """Return ["--profile", P], or [] in CloudShell where the console session is the identity."""
    if profile == "":
        return []
    return ["--profile", profile]


def get_caller_account(profile):
    """Return the Account value of `aws sts get-caller-identity` (with --profile P unless in CloudShell)."""
    arguments = ["sts", "get-caller-identity", "--output", "json"]
    for item in profile_arguments(profile):
        arguments.append(item)
    text = run_aws(arguments, label="sts get-caller-identity")
    try:
        data = json.loads(text)
    except ValueError:
        raise ProbeToolError("get-caller-identity returned no JSON") from None
    return str(data.get("Account", ""))


def assume_role_environment(profile, region, role_arn):
    """Assume the role and return the child-process environment for it."""
    arguments = [
        "sts",
        "assume-role",
        "--region",
        region,
        "--role-arn",
        role_arn,
        "--role-session-name",
        "dsql-phase0-probe",
        "--duration-seconds",
        str(ASSUME_ROLE_SECONDS),
        "--output",
        "json",
    ]
    for item in profile_arguments(profile):
        arguments.append(item)
    text = run_aws(arguments, label="sts assume-role")
    try:
        data = json.loads(text)
        credentials = data["Credentials"]
        key_id = credentials["AccessKeyId"]
        secret_key = credentials["SecretAccessKey"]
        session_token = credentials["SessionToken"]
    except (ValueError, KeyError):
        raise ProbeToolError("assume-role returned an unexpected answer") from None
    register_secret(key_id)
    register_secret(secret_key)
    register_secret(session_token)
    return {
        "AWS_ACCESS_KEY_ID": key_id,
        "AWS_SECRET_ACCESS_KEY": secret_key,
        "AWS_SESSION_TOKEN": session_token,
        "AWS_REGION": region,
    }


def generate_token(profile, region, endpoint, role_environment):
    """Create an IAM token: admin when role_environment is None, else the role."""
    if role_environment is None:
        arguments = [
            "dsql",
            "generate-db-connect-admin-auth-token",
            "--hostname",
            endpoint,
            "--region",
            region,
            "--expires-in",
            str(ADMIN_TOKEN_EXPIRES_SECONDS),
        ]
        for item in profile_arguments(profile):
            arguments.append(item)
        token = run_aws(arguments, label="dsql admin token")
    else:
        arguments = [
            "dsql",
            "generate-db-connect-auth-token",
            "--hostname",
            endpoint,
            "--region",
            region,
            "--expires-in",
            str(TOKEN_EXPIRES_SECONDS),
        ]
        token = run_aws(arguments, extra_env=role_environment, label="dsql role token")
    if len(token) == 0:
        raise ProbeToolError("the token command returned nothing")
    register_secret(token)
    return token


# ---------------------------------------------------------------------------
# Connections and statements
# ---------------------------------------------------------------------------


def get_sqlstate(exc):
    """Return the SQLSTATE of a psycopg error, or NONE when there is none."""
    state = getattr(exc, "sqlstate", None)
    if state is None:
        return "NONE"
    return str(state)


def short_message(exc):
    """Return the first line of an error text, scrubbed and shortened."""
    lines = scrub_text(str(exc)).strip().splitlines()
    if len(lines) == 0:
        return ""
    return lines[0][:240]


def open_connection(
    endpoint,
    root_cert,
    user,
    token,
    autocommit=True,
    options=None,
    hostaddr=None,
    sslmode="verify-full",
):
    """Open one real connection. The password is the IAM token.

    Refuses when no load guard is installed: a process without statement and connection
    caps must never reach the cluster.
    """
    if current_load_guard() is None:
        raise ProbeToolError("no load guard is installed: connections are refused")
    settings = {
        "host": endpoint,
        "dbname": "postgres",
        "user": user,
        "password": token,
        "sslmode": sslmode,
        "sslrootcert": root_cert,
        "connect_timeout": CONNECT_TIMEOUT_SECONDS,
        "keepalives": 1,
        "keepalives_idle": 30,
        "keepalives_interval": 10,
        "keepalives_count": 3,
        "tcp_user_timeout": 60000,
        "autocommit": autocommit,
        "prepare_threshold": None,
    }
    if options is not None:
        settings["options"] = options
    if hostaddr is not None:
        settings["hostaddr"] = hostaddr
    return psycopg.connect(**settings)


class StatementOutcome:
    """The observed result of one statement."""

    def __init__(self):
        self.ok = False
        self.sqlstate = ""
        self.message = ""
        self.rows = []
        self.rowcount = -1
        self.elapsed_ms = 0
        self.connection_lost = False

    def is_privilege_denied(self):
        if self.connection_lost:
            return False
        return (not self.ok) and self.sqlstate == SQLSTATE_PRIVILEGE

    def is_authentication_denied(self):
        """True for a failed CONNECT that the server refused as an authentication denial.

        Only two things count: an SQLSTATE of class 28 (invalid authorization specification), or
        the exact message that the calibration step captured from a known denial (a connection
        with a deliberately invalid token). A loose text match is not used: an OS error such as
        "Permission denied" or a timeout must never count as a revocation.
        """
        if self.ok:
            return False
        if self.sqlstate[:2] == "28":
            return True
        if self.message != "" and self.message in calibrated_denial_messages():
            return True
        return False

    def first_value(self):
        if len(self.rows) == 0:
            return None
        return self.rows[0][0]

    def kind(self):
        """Classify: ok, privilege, serialization, connection or other."""
        if self.ok:
            return "ok"
        if self.sqlstate == SQLSTATE_PRIVILEGE:
            return "privilege"
        if self.sqlstate == SQLSTATE_SERIALIZATION:
            return "serialization"
        if self.connection_lost:
            return "connection"
        if self.sqlstate == "NONE" or self.sqlstate[:2] == "08" or self.sqlstate[:3] == "57P":
            return "connection"
        return "other"


def run_statement(conn, sql, params=None):
    """Run one statement and capture rows, SQLSTATE and the time in ms."""
    note_statement(sql)
    outcome = StatementOutcome()
    timer = Stopwatch()
    try:
        cursor = conn.execute(sql, params)
        if cursor.description is not None:
            outcome.rows = cursor.fetchall()
        outcome.rowcount = cursor.rowcount
        outcome.ok = True
    except psycopg.Error as exc:
        outcome.ok = False
        outcome.sqlstate = get_sqlstate(exc)
        outcome.message = short_message(exc)
        if conn.closed or conn.broken:
            outcome.connection_lost = True
    outcome.elapsed_ms = timer.elapsed_ms()
    return outcome


def run_simple_query(conn, sql):
    """Run a statement with the simple query protocol (psql style, no binding)."""
    note_statement(sql)
    outcome = StatementOutcome()
    timer = Stopwatch()
    try:
        answer = conn.pgconn.exec_(sql.encode("utf-8"))
        status = answer.status
        if status == pq.ExecStatus.TUPLES_OK:
            outcome.ok = True
            outcome.rowcount = answer.ntuples
        elif status == pq.ExecStatus.COMMAND_OK:
            outcome.ok = True
        else:
            outcome.ok = False
            state = answer.error_field(pq.DiagnosticField.SQLSTATE)
            if state is None:
                outcome.sqlstate = "NONE"
            else:
                outcome.sqlstate = state.decode("ascii", errors="replace")
            text = answer.error_message.decode("utf-8", errors="replace")
            lines = scrub_text(text).strip().splitlines()
            if len(lines) > 0:
                outcome.message = lines[0][:240]
    except psycopg.Error as exc:
        outcome.ok = False
        outcome.sqlstate = get_sqlstate(exc)
        outcome.message = short_message(exc)
        outcome.connection_lost = True
    outcome.elapsed_ms = timer.elapsed_ms()
    return outcome


def cancel_connection(conn):
    """Ask the server to cancel the running statement (returns True when the request was sent)."""
    try:
        conn.cancel()
        return True
    except psycopg.Error:
        return False


def rollback_quietly(conn):
    """Send ROLLBACK and ignore every error (the transaction may be gone)."""
    guard = _load_guard
    if guard is not None:
        guard.note_quiet("read")
    try:
        conn.execute("ROLLBACK")
    except psycopg.Error:
        pass


def close_quietly(conn):
    """Close a connection and ignore every error."""
    if conn is None:
        return
    try:
        conn.close()
    except psycopg.Error:
        pass


def run_transaction(conn, statements):
    """Run (sql, params) pairs in one explicit transaction.

    Returns (committed, outcomes). On the first failure the transaction is
    rolled back and the failing outcome is the last one in the list.
    """
    outcomes = []
    try:
        begin_outcome = run_statement(conn, "BEGIN")
        outcomes.append(begin_outcome)
        if not begin_outcome.ok:
            return False, outcomes
        for statement in statements:
            sql = statement[0]
            params = statement[1]
            outcome = run_statement(conn, sql, params)
            outcomes.append(outcome)
            if not outcome.ok:
                rollback_quietly(conn)
                return False, outcomes
        commit_outcome = run_statement(conn, "COMMIT")
        outcomes.append(commit_outcome)
        if not commit_outcome.ok:
            rollback_quietly(conn)
            return False, outcomes
        return True, outcomes
    except BaseException:
        # A load stop or Ctrl-C in the middle: the restore must not run inside this transaction.
        rollback_quietly(conn)
        raise


def send_commit_and_abandon(conn):
    """Send COMMIT, then close the connection without reading the answer.

    This simulates an ambiguous commit: the server may or may not apply it.
    """
    note_statement("COMMIT")
    pgconn = conn.pgconn
    pgconn.send_query(b"COMMIT")
    attempts = 0
    while attempts < 2000:
        if pgconn.flush() == 0:
            break
        attempts = attempts + 1
        time.sleep(0.001)
    pgconn.finish()


def abort_socket(conn):
    """Abort the connection at socket level, without a protocol Terminate message.

    pgconn.finish() sends Terminate (a graceful close). This shuts the socket
    down through a duplicate of its file descriptor, so the server only sees
    the connection vanish. The duplicate is closed here; psycopg closes the rest.
    """
    descriptor = conn.pgconn.socket
    duplicate = os.dup(descriptor)
    try:
        sock = socket.socket(fileno=duplicate)
    except OSError:
        os.close(duplicate)
        return False
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    sock.close()
    return True


def send_commit_and_abort(conn):
    """Send COMMIT, then abort the socket without reading the answer."""
    note_statement("COMMIT")
    pgconn = conn.pgconn
    pgconn.send_query(b"COMMIT")
    attempts = 0
    while attempts < 2000:
        if pgconn.flush() == 0:
            break
        attempts = attempts + 1
        time.sleep(0.001)
    return abort_socket(conn)


def run_with_deadline(function, seconds):
    """Run function() in a daemon thread. Returns (finished, value)."""
    holder = {"value": None, "done": False}

    def worker():
        holder["value"] = function()
        holder["done"] = True

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    thread.join(seconds)
    return holder["done"], holder["value"]


def new_unique_id():
    """Return a random positive 48-bit id for BIGINT primary keys."""
    return int.from_bytes(os.urandom(6), "big") + 1000


# ---------------------------------------------------------------------------
# JSON-safe values
# ---------------------------------------------------------------------------


def to_jsonable(value):
    """Convert a value to something json.dump accepts, without secrets."""
    if value is None or isinstance(value, bool) or isinstance(value, int):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "<bytes:" + str(len(value)) + ">"
    if isinstance(value, dict):
        converted = {}
        for key in value:
            converted[scrub_text(str(key))] = to_jsonable(value[key])
        return converted
    if isinstance(value, (list, tuple, set)):
        converted_list = []
        for item in value:
            converted_list.append(to_jsonable(item))
        return converted_list
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    return scrub_text(str(value))


# ---------------------------------------------------------------------------
# Probe result
# ---------------------------------------------------------------------------


class ProbeResult:
    """Everything one probe observed: invariant, steps, facts and the outcome."""

    def __init__(self, probe_id):
        self.probe_id = probe_id
        self.invariant = ""
        self.steps = []
        self.facts = {}
        self.outcome = ""
        self.sqlstate = ""
        self.note = ""
        self.problems = []
        self.started_at = utc_now_text()
        self.finished_at = ""
        self.elapsed_ms = 0
        self._timer = Stopwatch()
        self._lock = threading.Lock()

    def set_invariant(self, text):
        self.invariant = text

    def step(self, name, outcome=None, note=""):
        """Add one step. A StatementOutcome adds its SQLSTATE and timing."""
        entry = {"name": scrub_text(name), "at": utc_now_text(), "note": scrub_text(note)}
        if outcome is not None:
            entry["ok"] = outcome.ok
            entry["sqlstate"] = outcome.sqlstate
            entry["elapsed_ms"] = outcome.elapsed_ms
            entry["message"] = outcome.message
        with self._lock:
            self.steps.append(entry)

    def fact(self, key, value):
        with self._lock:
            self.facts[key] = to_jsonable(value)

    def flag_problem(self, text):
        """Record a problem that withdraws a PASS (failed restore, invalid control)."""
        with self._lock:
            self.problems.append(text)

    def passed(self, note=""):
        self.outcome = STATUS_PASS
        self.note = note

    def failed(self, note="", sqlstate=""):
        self.outcome = STATUS_FAIL
        self.note = note
        self.sqlstate = sqlstate

    def recorded(self, note=""):
        self.outcome = STATUS_RECORDED
        self.note = note

    def error(self, note="", sqlstate=""):
        self.outcome = STATUS_ERROR
        self.note = note
        self.sqlstate = sqlstate

    def decide(self, condition, note_if_pass, note_if_fail):
        """PASS when the security invariant holds, otherwise FAIL."""
        if condition:
            self.passed(note_if_pass)
        else:
            self.failed(note_if_fail)

    def finish(self):
        if len(self.problems) > 0 and self.outcome == STATUS_PASS:
            self.outcome = STATUS_ERROR
            self.note = "PASS withdrawn: " + "; ".join(self.problems) + " | " + self.note
        self.finished_at = utc_now_text()
        self.elapsed_ms = self._timer.elapsed_ms()

    def to_dict(self):
        return to_jsonable(
            {
                "probe_id": self.probe_id,
                "invariant": self.invariant,
                "outcome": self.outcome,
                "sqlstate": self.sqlstate,
                "note": self.note,
                "problems": self.problems,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
                "elapsed_ms": self.elapsed_ms,
                "steps": self.steps,
                "facts": self.facts,
            }
        )


# ---------------------------------------------------------------------------
# Probe configuration and context
# ---------------------------------------------------------------------------


class ProbeConfig:
    """The validated command line settings (no secrets)."""

    def __init__(self):
        self.profile = ""
        self.region = ""
        self.endpoint = ""
        self.root_cert = ""
        self.wrong_root_cert = ""
        self.role_arns = {}
        self.results_dir = ""
        self.tx_bound_seconds = 300
        self.rv02_max_seconds = 3900
        self.kms_key_id = ""
        self.kms_wait_seconds = 900
        self.account_id = ""
        self.allow_cluster_wide_ddl = False
        self.manual_o1 = False
        self.rv07_reduced = False


class ProbeContext:
    """Connections, tokens and shared state of one run."""

    def __init__(self, config):
        self.config = config
        self.shared = {}
        self._connections = []
        self._connections_lock = threading.Lock()
        self._token_cache = {}
        self._credential_cache = {}
        self._cache_lock = threading.Lock()
        self._admin = None
        self._admin_opened = 0.0
        self._pending_connects = 0

    # --- load guard -------------------------------------------------------

    def reserve_connection(self):
        """Check the connection cap and count one connect, before the connection is opened.

        Refuses when no load guard is installed: a context without caps must never connect.
        Every reserve_connection() is followed by release_connection().
        """
        guard = current_load_guard()
        if guard is None:
            raise ProbeToolError("no load guard is installed: connections are refused")
        with self._connections_lock:
            still_open = []
            for conn in self._connections:
                if not getattr(conn, "closed", False):
                    still_open.append(conn)
            self._connections = still_open
            open_now = len(still_open) + self._pending_connects
            over_the_cap = open_now >= guard.max_connections and not guard.in_cleanup
            if not over_the_cap:
                self._pending_connects = self._pending_connects + 1
        if over_the_cap:
            reason = guard.trip(
                "connection cap reached in " + guard.probe_id + ": " + str(open_now)
                + " connections are open and the cap is " + str(guard.max_connections)
            )
            raise LoadLimitStop(reason)
        try:
            guard.note("connect")
        except LoadLimitStop:
            self.release_connection()
            raise

    def release_connection(self):
        """The connection attempt is over (the connection is tracked now, or it failed)."""
        with self._connections_lock:
            if self._pending_connects > 0:
                self._pending_connects = self._pending_connects - 1

    def open_connection_counted(self, user, token, autocommit=True, options=None):
        """The only way this context opens a connection: cap check, connect, track."""
        self.reserve_connection()
        try:
            conn = open_connection(
                self.config.endpoint,
                self.config.root_cert,
                user,
                token,
                autocommit=autocommit,
                options=options,
            )
            self.track(conn)
        finally:
            self.release_connection()
        return conn

    # --- tokens -----------------------------------------------------------

    def role_arn(self, db_role):
        arn = self.config.role_arns.get(db_role)
        if arn is None:
            raise ProbeToolError("no IAM role ARN was given for " + db_role)
        return arn

    def get_token(self, db_role):
        """Return a token for db_role, or the admin token when db_role is None."""
        cache_key = "admin"
        cache_seconds = ADMIN_TOKEN_CACHE_SECONDS
        if db_role is not None:
            cache_key = db_role
            cache_seconds = TOKEN_CACHE_SECONDS
        with self._cache_lock:
            cached = self._token_cache.get(cache_key)
            if cached is not None:
                if time.monotonic() - cached[0] < cache_seconds:
                    return cached[1]
        role_environment = None
        if db_role is not None:
            role_environment = self._get_role_environment(db_role)
        token = generate_token(
            self.config.profile,
            self.config.region,
            self.config.endpoint,
            role_environment,
        )
        with self._cache_lock:
            self._token_cache[cache_key] = (time.monotonic(), token)
        return token

    def _get_role_environment(self, db_role):
        arn = self.role_arn(db_role)
        with self._cache_lock:
            cached = self._credential_cache.get(arn)
            if cached is not None:
                if time.monotonic() - cached[0] < CREDENTIAL_CACHE_SECONDS:
                    return cached[1]
        environment = assume_role_environment(
            self.config.profile, self.config.region, arn
        )
        with self._cache_lock:
            self._credential_cache[arn] = (time.monotonic(), environment)
        return environment

    # --- connections ------------------------------------------------------

    def track(self, conn):
        with self._connections_lock:
            self._connections.append(conn)

    def open_admin(self, autocommit=True):
        """Open a new tracked connection as admin."""
        token = self.get_token(None)
        return self.open_connection_counted("admin", token, autocommit=autocommit)

    def open_role(self, db_role, autocommit=True, options=None, user=None):
        """Open a new tracked connection with the IAM role mapped to db_role.

        user overrides the database user name (used for refusal tests).
        """
        token = self.get_token(db_role)
        user_name = db_role
        if user is not None:
            user_name = user
        return self.open_connection_counted(user_name, token, autocommit=autocommit, options=options)

    def try_open_role(self, db_role, user=None, options=None):
        """Return (connection or None, StatementOutcome describing a failure)."""
        outcome = StatementOutcome()
        timer = Stopwatch()
        conn = None
        try:
            conn = self.open_role(db_role, user=user, options=options)
            outcome.ok = True
        except psycopg.Error as exc:
            outcome.ok = False
            outcome.sqlstate = get_sqlstate(exc)
            outcome.message = short_message(exc)
            outcome.connection_lost = True
        outcome.elapsed_ms = timer.elapsed_ms()
        return conn, outcome

    def calibrate_auth_denial(self, result=None):
        """Capture the exact message of a known authentication denial (once per run).

        A connection with a deliberately invalid token for a real role is refused by the
        server; its message is remembered, so a later refusal is judged against it.
        """
        if self.shared.get("auth_calibrated"):
            return self.shared["auth_calibrated"]
        conn, outcome, age = self.try_open_with_token(
            "probe_runtime_a", "invalid-token-for-calibration", time.monotonic()
        )
        if conn is not None:
            close_quietly(conn)
        if not outcome.ok:
            state = outcome.sqlstate
            if state != "NONE" and state != "" and state[:2] != "08" and state[:3] != "57P":
                register_denial_message(outcome.message)
        if result is not None:
            result.step("calibration: a known authentication denial (invalid token)", outcome)
            result.fact("calibration_denial_sqlstate", outcome.sqlstate)
            result.fact("calibration_denial_message", outcome.message)
        self.shared["auth_calibrated"] = outcome
        return outcome

    def mint_token(self, db_role):
        """Mint a NEW token for db_role (never cached). Returns (token, minted_at monotonic)."""
        role_environment = self._get_role_environment(db_role)
        token = generate_token(
            self.config.profile,
            self.config.region,
            self.config.endpoint,
            role_environment,
        )
        return token, time.monotonic()

    def try_open_role_fresh(self, db_role, user=None):
        """Connect with a token minted right now. Returns (connection or None, outcome, token age s)."""
        token, minted_at = self.mint_token(db_role)
        user_name = db_role
        if user is not None:
            user_name = user
        return self.try_open_with_token(user_name, token, minted_at)

    def try_open_with_token(self, user_name, token, minted_at):
        """Connect with a given token and report the token age at the moment of the attempt."""
        outcome = StatementOutcome()
        timer = Stopwatch()
        age = time.monotonic() - minted_at
        conn = None
        try:
            conn = self.open_connection_counted(user_name, token)
            outcome.ok = True
        except psycopg.Error as exc:
            outcome.ok = False
            outcome.sqlstate = get_sqlstate(exc)
            outcome.message = short_message(exc)
            outcome.connection_lost = True
        outcome.elapsed_ms = timer.elapsed_ms()
        return conn, outcome, age

    def admin_conn(self):
        """Return the shared admin connection (reopened when it is old or broken)."""
        reopen = False
        if self._admin is None:
            reopen = True
        elif self._admin.closed or self._admin.broken:
            reopen = True
        elif time.monotonic() - self._admin_opened > ADMIN_CONNECTION_MAX_SECONDS:
            reopen = True
        if reopen:
            if self._admin is not None:
                close_quietly(self._admin)
            self._admin = self.open_admin()
            self._admin_opened = time.monotonic()
        return self._admin

    def admin_run(self, sql, params=None):
        """Run one autocommit statement as admin (its own transaction).

        DDL and privilege statements are limited to the schema `probe`, the
        roles `probe_*` and schemas `probe_*`. Anything wider is refused
        unless --allow-cluster-wide-ddl was given, and is then logged so the
        teardown can undo it.
        """
        reason = ddl_scope_reason(sql)
        if reason != "":
            if not self.config.allow_cluster_wide_ddl:
                outcome = StatementOutcome()
                outcome.ok = False
                outcome.sqlstate = "SCOPE"
                outcome.message = "refused by the scope guard: " + reason
                return outcome
            log = self.shared.setdefault("cluster_wide_ddl_log", [])
            log.append(sql.strip()[:120])
        return run_statement(self.admin_conn(), sql, params)

    def run_as(self, db_role, sql, params=None, user=None):
        """Run one statement as db_role on a brand new connection."""
        conn, open_outcome = self.try_open_role(db_role, user=user)
        if conn is None:
            return open_outcome
        outcome = run_statement(conn, sql, params)
        close_quietly(conn)
        return outcome

    def close_all(self):
        with self._connections_lock:
            known = list(self._connections)
            self._connections = []
        for conn in known:
            close_quietly(conn)
        self._admin = None


# ---------------------------------------------------------------------------
# Probe runner and SQL step files
# ---------------------------------------------------------------------------


def run_probe(ctx, probe_id, function):
    """Run one probe function and always return a ProbeResult."""
    result = ProbeResult(probe_id)
    try:
        function(ctx, result)
        if result.outcome == "":
            result.error("the probe did not set an outcome")
    except LoadLimitStop as exc:
        # A cap of the zero-cost plan was reached: keep the partial result, undo what the
        # probes change with the bounded restore reserve, then stop the whole run.
        result.error("stopped by the load guard: " + scrub_text(str(exc)))
        guard = current_load_guard()
        if guard is not None:
            guard.enter_cleanup()
        run_restore_hook(ctx, result)
        result.finish()
        ctx.shared["stopped_result"] = result
        raise
    except ProbeToolError as exc:
        result.error("tool error: " + scrub_text(str(exc)))
    except psycopg.Error as exc:
        result.error(
            "unexpected database error: " + short_message(exc), get_sqlstate(exc)
        )
    except KeyboardInterrupt:
        # Keep the partial result, undo what the probes change, then re-raise.
        result.error("interrupted by the operator")
        guard = current_load_guard()
        if guard is not None:
            guard.enter_cleanup()
        run_restore_hook(ctx, result)
        result.finish()
        ctx.shared["interrupted_result"] = result
        raise
    except Exception as exc:  # the harness must always produce a result
        result.error(
            "unexpected " + type(exc).__name__ + ": " + short_message(exc)
        )
    guard = current_load_guard()
    if guard is not None and guard.tripped != "":
        # A worker thread hit a cap, whatever the probe concluded or raised afterwards: it is
        # not a PASS. The probe's own cleanup may have been refused, so the restore runs.
        result.flag_problem("the load guard stopped a statement of this probe: " + guard.tripped)
        guard.enter_cleanup()
        run_restore_hook(ctx, result)
    result.finish()
    return result


def run_restore_hook(ctx, result):
    """Run the restore function registered in ctx.shared (it reports failures as problems)."""
    hook = ctx.shared.get("restore_hook")
    if hook is None:
        return
    try:
        # A probe that stopped inside an explicit admin transaction leaves it open.
        admin = getattr(ctx, "_admin", None)
        if admin is not None and not admin.closed:
            rollback_quietly(admin)
        hook(ctx, result)
    except KeyboardInterrupt:
        result.flag_problem("the restore was interrupted")
    except Exception as exc:
        result.flag_problem("the restore failed: " + type(exc).__name__)


def parse_sql_steps(text):
    """Split a SQL file into steps. A line `-- step` starts a new step.

    `-- step optional` marks a step whose failure is recorded but not fatal.
    Returns a list of (sql, optional) pairs.
    """
    steps = []
    current_lines = []
    current_optional = False
    started = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("-- step"):
            if started:
                sql = "\n".join(current_lines).strip()
                if len(sql) > 0:
                    steps.append((sql, current_optional))
            rest = stripped[len("-- step") :].strip()
            current_optional = False
            if rest == "optional":
                current_optional = True
            current_lines = []
            started = True
        else:
            if started:
                current_lines.append(line)
    if started:
        sql = "\n".join(current_lines).strip()
        if len(sql) > 0:
            steps.append((sql, current_optional))
    return steps


def apply_replacements(sql, replacements):
    """Replace placeholder texts (plain string replacement, no patterns)."""
    changed = sql
    for key in replacements:
        changed = changed.replace(key, replacements[key])
    return changed


def read_text_file(path):
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def run_one_sql_step(ctx, result, number, sql, optional):
    """Run one step as admin in its own transaction. Returns True when fine."""
    outcome = ctx.admin_run(sql)
    first_line = sql.strip().splitlines()[0][:80]
    label = "step " + str(number) + ": " + first_line
    if outcome.ok:
        result.step(label, outcome)
        return True
    if outcome.sqlstate in ALREADY_EXISTS_STATES:
        result.step(label, outcome, "already exists (accepted)")
        return True
    if optional:
        result.step(label, outcome, "optional step failed (recorded)")
        return True
    result.step(label, outcome, "required step failed")
    return False


DDL_FIRST_WORDS = ("CREATE", "ALTER", "DROP", "GRANT", "REVOKE", "AWS")

# Exact statements that touch an object outside `probe` on purpose (a cleanup of what a
# negative probe may have created by mistake). Nothing else outside `probe` is allowed.
ALLOWED_OUTSIDE_STATEMENTS = ("DROP TABLE IF EXISTS public.rt_made",)


# The only schemas a probe statement may name: the synthetic schema and the helper schemas of
# single probes (each of them is dropped again by its probe or by the teardown).
ALLOWED_SCHEMAS = (
    "probe",
    "probe_cal",
    "probe_attack",
    "probe_pr03s",
    "probe_rt_schema",
    "probe_rv10_p0",
    "probe_rv10_p1",
    "probe_rv10_p2",
    "probe_rv10_p3",
    "probe_rv10_p4",
    "probe_rv10_p5",
    "probe_rv10_p6",
    "probe_rv10_p7",
    "probe_rv10_p8",
    "probe_rv10_p9",
)

# Words after ON that name no object (GRANT ... ON SCHEMA, ON ALL TABLES, ON DELETE CASCADE ...).
ON_WITHOUT_OBJECT = (
    "SCHEMA", "TABLE", "TABLES", "FUNCTION", "FUNCTIONS", "PROCEDURE", "SEQUENCE", "SEQUENCES",
    "ALL", "DATABASE", "LANGUAGE", "TYPE", "DOMAIN", "DELETE", "UPDATE", "CONFLICT", "COMMIT",
)
OBJECT_KEYWORDS = ("TABLE", "VIEW", "FUNCTION", "PROCEDURE", "SEQUENCE")
SKIPPED_WORDS = ("IF", "NOT", "EXISTS", "ONLY")


def strip_quoted_text(text):
    """Remove dollar-quoted bodies and single-quoted literals. Returns None when a quote is open."""
    result = []
    position = 0
    length = len(text)
    while position < length:
        character = text[position]
        if character == "'":
            end = text.find("'", position + 1)
            while end >= 0 and end + 1 < length and text[end + 1] == "'":
                end = text.find("'", end + 2)
            if end < 0:
                return None
            result.append(" ")
            position = end + 1
        elif character == "$":
            tag_end = position + 1
            while tag_end < length and (text[tag_end].isalnum() or text[tag_end] == "_"):
                tag_end = tag_end + 1
            if tag_end < length and text[tag_end] == "$":
                tag = text[position:tag_end + 1]
                end = text.find(tag, tag_end + 1)
                if end < 0:
                    return None
                result.append(" ")
                position = end + len(tag)
            else:
                result.append(character)
                position = position + 1
        else:
            result.append(character)
            position = position + 1
    return "".join(result)


def next_name(words, index):
    """The word after position index, skipping IF / NOT / EXISTS / ONLY. Empty text when none."""
    position = index + 1
    while position < len(words) and words[position].upper() in SKIPPED_WORDS:
        position = position + 1
    if position < len(words):
        return words[position]
    return ""


def schema_of_dotted(word):
    """For a name like probe.t return the part before the first dot, else an empty text."""
    if "." not in word:
        return ""
    return word.split(".")[0].strip('"')


CATALOG_SCHEMAS = ("pg_catalog", "sys", "information_schema")
READ_FIRST_WORDS = ("SELECT", "WITH", "EXPLAIN", "SHOW")


def object_reference_reason(words, is_ddl):
    """Check the object references of a statement (a word list without quotes and bodies).

    This is an accident guard, not a security boundary.
    """
    first = words[0].upper()
    is_create_index = False
    if first == "CREATE":
        for word in words[1:4]:
            if word.upper() == "INDEX":
                is_create_index = True
    allowed_here = ALLOWED_SCHEMAS
    if first in READ_FIRST_WORDS:
        allowed_here = ALLOWED_SCHEMAS + CATALOG_SCHEMAS
    # Names that the statement itself defines with AS (table aliases, CTE names) are no schemas.
    local_names = []
    position = 0
    while position < len(words):
        if words[position].upper() == "AS":
            if position + 1 < len(words):
                local_names.append(words[position + 1])
            if position > 0:
                local_names.append(words[position - 1])
        position = position + 1
    for word in words:
        if word[0].isdigit():
            continue
        schema = schema_of_dotted(word)
        if schema != "" and schema not in allowed_here and schema not in local_names:
            return "names the schema " + schema + " (only probe and its helper schemas are allowed)"
    index = 0
    while index < len(words):
        upper = words[index].upper()
        following = next_name(words, index)
        if upper == "SCHEMA" and is_ddl:
            if following not in ALLOWED_SCHEMAS:
                return "names the schema " + following + " (only probe and its helper schemas are allowed)"
        elif upper in OBJECT_KEYWORDS and is_ddl:
            if schema_of_dotted(following) not in ALLOWED_SCHEMAS:
                return "an object is not schema-qualified with probe: " + following
        elif upper == "ROLE" and is_ddl and index == 1 and first in ("CREATE", "ALTER", "DROP"):
            if not following.startswith("probe_"):
                return "role names must start with probe_: " + following
        elif upper == "ON" and (first == "GRANT" or first == "REVOKE" or is_create_index):
            if following.upper() not in ON_WITHOUT_OBJECT and following != "":
                if schema_of_dotted(following) not in ALLOWED_SCHEMAS:
                    return "an object is not schema-qualified with probe: " + following
        elif upper == "INTO" and first == "INSERT" and index == 1:
            if schema_of_dotted(following) not in ALLOWED_SCHEMAS:
                return "an object is not schema-qualified with probe: " + following
        elif upper == "UPDATE" and first == "UPDATE" and index == 0:
            if schema_of_dotted(following) not in ALLOWED_SCHEMAS:
                return "an object is not schema-qualified with probe: " + following
        elif upper == "FROM" and first == "DELETE" and index == 1:
            if schema_of_dotted(following) not in ALLOWED_SCHEMAS:
                return "an object is not schema-qualified with probe: " + following
        index = index + 1
    if first == "AWS":
        if len(words) < 4 or not words[3].startswith("probe_"):
            return "the IAM mapping must name a probe_ role"
    return ""


def ddl_scope_reason(sql):
    """Return why a statement leaves the probe scope, or an empty text.

    Applies to EVERY statement. Rules: object references are schema-qualified with probe (or a
    helper schema; read-only SELECT may also name the catalog schemas), no comments inside the
    statement, no second statement after a semicolon, DDL names a probe object. This is an
    accident guard, not a security boundary.
    """
    code_lines = []
    for line in sql.strip().splitlines():
        if not line.strip().startswith("--"):
            code_lines.append(line)
    text = " ".join(code_lines).strip()
    words = text.split()
    if len(words) == 0:
        return ""
    is_ddl = words[0].upper() in DDL_FIRST_WORDS
    if text in ALLOWED_OUTSIDE_STATEMENTS:
        return ""
    lowered = text.lower()
    if is_ddl and "probe" not in lowered:
        return "no probe object in the statement"
    if "public." in lowered or "schema public" in lowered:
        return "touches the public schema"
    if lowered.startswith("alter default privileges") and "in schema probe" not in lowered:
        return "cluster-wide default privileges"
    stripped = strip_quoted_text(text)
    if stripped is None:
        return "an open quote or dollar quote"
    if "--" in stripped or "/*" in stripped:
        return "the statement contains a comment"
    semicolon = stripped.find(";")
    if semicolon >= 0 and stripped[semicolon + 1:].strip() != "":
        return "more than one statement"
    cleaned = stripped
    for character in "(),;":
        cleaned = cleaned.replace(character, " ")
    cleaned_words = cleaned.split()
    if len(cleaned_words) == 0:
        return ""
    return object_reference_reason(cleaned_words, is_ddl)


def run_guarded_statement(ctx, conn, sql, params=None):
    """Run DDL on a given connection, but only inside the scope guard of admin_run."""
    reason = ddl_scope_reason(sql)
    if reason != "":
        if not ctx.config.allow_cluster_wide_ddl:
            outcome = StatementOutcome()
            outcome.ok = False
            outcome.sqlstate = "SCOPE"
            outcome.message = "refused by the scope guard: " + reason
            return outcome
        log = ctx.shared.setdefault("cluster_wide_ddl_log", [])
        log.append(sql.strip()[:120])
    return run_statement(conn, sql, params)


def run_guarded_transaction(ctx, conn, statements):
    """Like run_transaction, but every DDL statement must pass the scope guard first."""
    for statement in statements:
        reason = ddl_scope_reason(statement[0])
        if reason != "" and not ctx.config.allow_cluster_wide_ddl:
            outcome = StatementOutcome()
            outcome.ok = False
            outcome.sqlstate = "SCOPE"
            outcome.message = "refused by the scope guard: " + reason
            return False, [outcome]
    return run_transaction(conn, statements)


def require_ok(outcome, label):
    """Stop the probe (ERROR) when a precondition statement failed."""
    if not outcome.ok:
        raise ProbeToolError(label + " failed (SQLSTATE " + outcome.sqlstate + ")")
    return outcome


def marker_present(ctx):
    """True when probe.phase0_marker exists (this cluster holds the phase 0 schema)."""
    outcome = ctx.admin_run("SELECT to_regclass('probe.phase0_marker') IS NOT NULL")
    return outcome.ok and outcome.first_value() is True


def poll_sleep(seconds):
    """Sleep helper kept in one place so loops stay readable."""
    time.sleep(seconds)
