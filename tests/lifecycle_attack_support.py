"""Shared helpers of the independent attack tests of the account lifecycle
(SEC-V1-04).

The attack tests use the REAL application, the REAL PostgreSQL runtime roles
and the fixtures of tests/api/auth_http_support.py. This module adds the parts
that several attack modules need:

- RowLockHolder and wait_for_lock_waiters: a deterministic way to make
  concurrent requests meet. The owner of the test database holds a row lock
  (the account fence, the organization row, the platform guard) in an open
  transaction, the requests start and block on that row, the test waits until
  the database itself reports the waiting sessions (pg_stat_activity), and only
  then releases the lock. No sleep decides the order of anything.
- wait_for_blocked_calls: the same wait for requests whose locking statement
  runs inside a database function (the SECURITY DEFINER functions of v024).
  The database shows only the top-level call of such a request, so the waiter
  is found by its call, and the database must name the holder as the reason
  of its wait.
- build_instance: a second, independently built SecurityRuntime ("another
  instance of the application") that shares only the database.
- CommitThenFailFactory: a connection factory whose connections commit for real
  and then raise a driver error, so the caller meets an UNKNOWN commit result.
  It counts the commits, so a test can show that nothing was retried.
- database_hits and log_hits: a scan of every table of the database and of
  the captured log for a secret value.
- run_threads: threads released by a barrier.

All data is synthetic.
"""

import base64
import copy
import threading
import time

import psycopg
import pytest
from psycopg import sql

from starlette.datastructures import State

from carelog.api.main import app
from carelog.api.security_runtime import RUNTIME_ATTRIBUTE
from carelog.api.security_runtime import SecurityRuntime
from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.notifications.synthetic import SyntheticNotificationProvider
from carelog.security import rate_limit_policy as policy
from carelog.security.mfa_policy import DEVELOPMENT_MFA_VERIFY_POLICY
from carelog.security.token_transport import require_safe_token_transport
from tests.api.auth_http_support import ORIGIN
from tests.api.auth_http_support import make_lifecycle_parts
from tests.api.auth_http_support import relaxed_policy
from tests.test_account_lifecycle_repositories import LifecycleEnv
from tests.test_mfa_flow import SCOPE_ID
from tests.test_mfa_flow import make_provider
from tests.test_session_service import WIDE_POLICY

# The longest time that a test waits for the database or for a thread
WAIT_SECONDS = 30
LOCK_WAIT_SECONDS = 20

# A token of the right shape that no record holds
UNKNOWN_TOKEN = "Z" * 43


# DETERMINISTIC CONCURRENCY


class RowLockHolder:
    # The owner of the test database holds a row lock in an open transaction
    # until release() is called. Always release it in a finally block.

    def __init__(self, env, statement, values=()):
        self.connection = env.connect_to_test_postgres(database=env.database)
        self.released = False
        try:
            self.connection.execute(statement, values)
            # The server process of this transaction, so that a test can check
            # that a request waits for this holder and not for something else
            row = self.connection.execute("SELECT pg_backend_pid()").fetchone()
            self.backend_pid = row[0]
        except BaseException:
            self.release()
            raise

    def release(self):
        if self.released:
            return
        self.released = True
        try:
            self.connection.commit()
        finally:
            self.connection.close()

    def abandon(self):
        # Ends the transaction without keeping what it wrote
        if self.released:
            return
        self.released = True
        try:
            self.connection.rollback()
        finally:
            self.connection.close()


def hold_account_fence(env, user_id):
    return RowLockHolder(
        env,
        "UPDATE account_fences SET fence_version = fence_version + 1 WHERE user_id = %s",
        (user_id,),
    )


def hold_organization_row(env, organization_id):
    return RowLockHolder(
        env,
        "UPDATE organizations SET security_version = security_version + 1 "
        "WHERE id = %s",
        (organization_id,),
    )


def hold_all_recovery_code_markers(env, user_id):
    # An uncommitted consumption of every recovery code of the user. A request
    # that uses a code of the user waits for this transaction (the unique
    # marker). abandon() lets all waiting requests go at the same moment.
    return RowLockHolder(
        env,
        "INSERT INTO mfa_recovery_code_consumptions (code_id) "
        "SELECT id FROM mfa_recovery_codes WHERE user_id = %s",
        (user_id,),
    )


def hold_platform_guard(env):
    return RowLockHolder(
        env,
        "UPDATE platform_guard SET guard_version = guard_version + 1 WHERE id = 1",
    )


def wait_for_lock_waiters(cursor, count, fragment, timeout_seconds=LOCK_WAIT_SECONDS):
    # Waits until at least `count` sessions of this test database wait for a
    # row lock in a statement whose text holds `fragment`. The time limit stops
    # the test instead of hanging.
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        cursor.execute(
            "SELECT COUNT(*) FROM pg_stat_activity "
            "WHERE datname = current_database() "
            "AND wait_event_type = 'Lock' "
            "AND query LIKE %s",
            ("%" + fragment + "%",),
        )
        if cursor.fetchone()[0] >= count:
            return
        time.sleep(0.02)
    pytest.fail("The requests did not wait for the row lock")


def wait_for_blocked_calls(cursor, count, call, holder_pid, timeout_seconds=LOCK_WAIT_SECONDS):
    # Waits until at least `count` sessions of this test database wait for a
    # lock inside a call whose text holds `call` (for example
    # "carelog_definer.redeem_invitation("), and each of them waits for the
    # transaction of the holder, the server process holder_pid.
    #
    # The statements inside a database function are not shown by the
    # database, only the top-level call of the client, so the call is matched
    # and not the inner statement. pg_blocking_pids tells which sessions keep
    # a waiting session from its lock. The first request on a held row waits
    # for the holder itself. Every later request on the same row queues behind
    # the tuple lock of the request before it, so PostgreSQL names that
    # request instead. A session therefore counts if the holder blocks it, or
    # if another counted session blocks it. The time limit stops the test
    # instead of hanging.
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        cursor.execute(
            "SELECT pid, pg_blocking_pids(pid) FROM pg_stat_activity "
            "WHERE datname = current_database() "
            "AND wait_event_type = 'Lock' "
            "AND strpos(query, %s) > 0",
            (call,),
        )
        if count_waiters_behind(cursor.fetchall(), holder_pid) >= count:
            return
        time.sleep(0.02)
    pytest.fail("The calls did not wait for the lock of the holder")


def count_waiters_behind(waiters, holder_pid):
    # waiters holds (pid, blocking pids) rows. Returns how many of them wait
    # for the holder, directly or through a chain of other listed waiters.
    behind = []
    changed = True
    while changed:
        changed = False
        for pid, blockers in waiters:
            if pid in behind:
                continue
            if holder_pid in blockers:
                behind.append(pid)
                changed = True
                continue
            for blocker in blockers:
                if blocker in behind:
                    behind.append(pid)
                    changed = True
                    break
    return len(behind)


class Worker:
    # Runs one action in a thread and keeps its result or its error
    def __init__(self, action):
        self.action = action
        self.result = None
        self.error = None
        self.thread = threading.Thread(target=self.run, daemon=True)

    def start(self):
        self.thread.start()

    def run(self):
        try:
            self.result = self.action()
        except BaseException as error:
            self.error = error

    def finish(self):
        self.thread.join(WAIT_SECONDS)
        assert not self.thread.is_alive()
        assert self.error is None, repr(self.error)
        return self.result


def start_worker(action):
    worker = Worker(action)
    worker.start()
    return worker


def run_threads(actions):
    # Starts every action at the same moment (a barrier) and returns the results
    barrier = threading.Barrier(len(actions))
    workers = []

    for action in actions:
        workers.append(Worker(BarrierAction(action, barrier)))
    for worker in workers:
        worker.start()

    results = []
    for worker in workers:
        results.append(worker.finish())
    return results


class BarrierAction:
    def __init__(self, action, barrier):
        self.action = action
        self.barrier = barrier

    def __call__(self):
        self.barrier.wait(WAIT_SECONDS)
        return self.action()


class PostAction:
    # One HTTP POST of a browser, for a thread
    def __init__(self, browser, path, body=None, **keywords):
        self.browser = browser
        self.path = path
        self.body = body
        self.keywords = keywords

    def __call__(self):
        return self.browser.post(self.path, self.body, **self.keywords)


class SendAction:
    # One HTTP request of a browser, for a thread
    def __init__(self, browser, method, path, body=None, **keywords):
        self.browser = browser
        self.method = method
        self.path = path
        self.body = body
        self.keywords = keywords

    def __call__(self):
        return self.browser.send(self.method, self.path, body=self.body, **self.keywords)


def status_codes(responses):
    codes = []
    for response in responses:
        codes.append(response.status_code)
    return sorted(codes)


# ANOTHER INSTANCE OF THE APPLICATION


def build_instance(env):
    # A runtime that is built from scratch: its own limiters, its own key
    # provider object, its own digester, its own facade, its own notifier and
    # mailbox. It shares only the database (the connection factories of the
    # roles open new connections), as a second server process would. The
    # mailbox of the environment stays the one of the first instance.
    first_mailbox = env.mailbox
    parts = make_lifecycle_parts(
        env, env.connect_activation, env.connect_recovery, env.connect_credential
    )
    second_mailbox = env.mailbox
    env.mailbox = first_mailbox
    runtime = SecurityRuntime(
        directory_connect=env.connect_app,
        auth_connect=env.auth,
        state_connect=env.state,
        mfa_connect=env.mfa,
        login_limiter=env.make_limiter(relaxed_policy(policy.DEVELOPMENT_PASSWORD_LOGIN_POLICY)),
        mfa_limiter=env.make_limiter(relaxed_policy(DEVELOPMENT_MFA_VERIFY_POLICY)),
        key_provider=make_provider(),
        scope_id=SCOPE_ID,
        session_policy=WIDE_POLICY,
        clock=env.clock,
        allowed_origins=(ORIGIN,),
        trusted_proxy_networks=(),
        **parts,
    )
    return runtime, second_mailbox


def make_second_instance(env):
    # A second application object (a copy that shares the routes but has its own
    # state) with its own runtime, as a second server process would be.
    # Returns (application, mailbox of that instance).
    runtime, mailbox = build_instance(env)
    application = copy.copy(app)
    application.state = State()
    setattr(application.state, RUNTIME_ATTRIBUTE, runtime)
    return application, mailbox


# AN UNKNOWN COMMIT RESULT


class CommitThenFailConnection:
    # Delegates everything to a real connection. commit() commits for real and
    # then raises a driver error, so the caller cannot know the result.
    def __init__(self, connection, factory):
        self._connection = connection
        self._factory = factory

    def commit(self):
        self._connection.commit()
        self._factory.commits += 1
        raise psycopg.OperationalError("synthetic failure after the commit")

    def __getattr__(self, name):
        return getattr(self._connection, name)


class CommitThenFailFactory:
    # A connection factory. commits counts the commits that were made (and
    # reported as failed): a retry of the write would make a second one.
    def __init__(self, connect):
        self.connect = connect
        self.commits = 0
        self.connections = 0

    def __call__(self):
        self.connections += 1
        return CommitThenFailConnection(self.connect(), self)


class CommitThenFailOnNthFactory:
    # A connection factory for a service that runs more than one transaction
    # (each with its own connection), for example a short read transaction
    # before the write transaction. Only the connection with the number
    # failing_connection (1 is the first) commits for real and then raises;
    # every other connection is a plain one. commits counts the failed commits
    # and connections the connections opened, so a retry of the failing
    # transaction (a new connection) would be seen.
    def __init__(self, connect, failing_connection):
        self.connect = connect
        self.failing_connection = failing_connection
        self.commits = 0
        self.connections = 0

    def __call__(self):
        self.connections += 1
        connection = self.connect()
        if self.connections == self.failing_connection:
            return CommitThenFailConnection(connection, self)
        return connection


class CountingFactory:
    # A connection factory that only counts the connections it opened
    def __init__(self, connect):
        self.connect = connect
        self.connections = 0

    def __call__(self):
        self.connections += 1
        return self.connect()


# SECRETS


def database_hits(cursor, secrets):
    # Every row of every table of the schema is turned into text and searched
    # for each secret, as it is and as lower case hex of its UTF-8 bytes (how a
    # bytea column is shown). Returns a list of (table, label) hits. A digest
    # of a secret does not match: only the secret itself does.
    cursor.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname = current_schema() ORDER BY 1"
    )
    tables = []
    for row in cursor.fetchall():
        tables.append(row[0])

    needles = []
    for label in secrets:
        value = secrets[label]
        needles.append((label, value))
        needles.append((label + " (hex)", value.encode("utf-8").hex()))

    hits = []
    for table in tables:
        cursor.execute(sql.SQL("SELECT t::text FROM {} AS t").format(sql.Identifier(table)))
        for row in cursor.fetchall():
            text = row[0].lower()
            for label, needle in needles:
                if needle.lower() in text:
                    hits.append((table, label))
    return hits


def log_hits(caplog, secrets):
    # The names of the secrets that appear in the captured log (the formatted
    # text of every record and its raw arguments)
    texts = [caplog.text]
    for record in caplog.records:
        texts.append(record.getMessage())
        texts.append(str(record.args))
    found = []
    for label in secrets:
        value = secrets[label]
        for text in texts:
            if value in text:
                found.append(label)
                break
    return found


def response_hits(response, secrets):
    # The names of the secrets that appear in the body or a header of a response
    found = []
    headers = str(response.headers)
    for label in secrets:
        value = secrets[label]
        if value in response.text:
            found.append(label)
        elif value in headers:
            found.append(label)
    return found


# STATE OF AN ACCOUNT


def factor_fingerprint(cursor, user_id):
    # Everything that makes up the factors of an account. An attempt that must
    # not touch a factor leaves it the same.
    queries = (
        ("SELECT COUNT(*) FROM mfa_authenticators WHERE user_id = %s", (user_id,)),
        ("SELECT COUNT(*) FROM mfa_authenticator_activations WHERE user_id = %s", (user_id,)),
        (
            "SELECT COUNT(*) FROM mfa_authenticator_revocations r "
            "JOIN mfa_authenticators a ON a.id = r.authenticator_id WHERE a.user_id = %s",
            (user_id,),
        ),
        ("SELECT COUNT(*) FROM mfa_recovery_sets WHERE user_id = %s", (user_id,)),
        (
            "SELECT COUNT(*) FROM mfa_recovery_set_revocations r "
            "JOIN mfa_recovery_sets s ON s.id = r.set_id WHERE s.user_id = %s",
            (user_id,),
        ),
        (
            "SELECT COUNT(*) FROM mfa_recovery_code_consumptions c "
            "JOIN mfa_recovery_codes k ON k.id = c.code_id WHERE k.user_id = %s",
            (user_id,),
        ),
        (
            "SELECT version::text || ':' || md5(verifier) FROM password_credentials "
            "WHERE user_id = %s",
            (user_id,),
        ),
        ("SELECT MAX(auth_generation) FROM account_auth_state WHERE user_id = %s", (user_id,)),
    )
    values = []
    for statement, parameters in queries:
        cursor.execute(statement, parameters)
        values.append(cursor.fetchone()[0])
    return tuple(values)


# The tables that a request may change on purpose: the rate limiter counts
# every attempt, also a refused one.
LIMITER_TABLES = ("rate_limit_counters", "auth_capacity_slots")


def database_snapshot(cursor, skip=LIMITER_TABLES):
    # A fingerprint of every table of the schema: the number of rows and a hash
    # of all rows. Two snapshots are equal only if no row of any table was
    # added, removed or changed in between (except the skipped tables).
    cursor.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname = current_schema() ORDER BY 1"
    )
    tables = []
    for row in cursor.fetchall():
        tables.append(row[0])

    snapshot = {}
    for table in tables:
        if table in skip:
            continue
        cursor.execute(
            sql.SQL(
                "SELECT COUNT(*), md5(COALESCE(string_agg(t::text, ',' ORDER BY t::text), '')) "
                "FROM {} AS t"
            ).format(sql.Identifier(table))
        )
        snapshot[table] = cursor.fetchone()
    return snapshot


def changed_tables(before, after):
    # The names of the tables whose snapshot differs
    names = []
    for table in sorted(after.keys()):
        if before.get(table) != after[table]:
            names.append(table)
    return names


def count_rows(cursor, table):
    cursor.execute(sql.SQL("SELECT COUNT(*) FROM {}").format(sql.Identifier(table)))
    return cursor.fetchone()[0]


# DEFINER ATTACKS (SEC-V1-04D)
#
# The attack steps of tests/test_definer_race_attacks.py and
# tests/test_definer_boundary_attacks.py run as the real login roles of the
# fixture runtime_roles (tests/test_auth_runtime_roles.py), on connections
# whose transactions the test controls itself (RoleSession): the isolation
# level, the order of the statements, COMMIT or ROLLBACK. The table owner only
# sets up, models time and holds locks.

# The outcome labels of call_outcome. An error is labelled with its SQLSTATE.
OUTCOME_VALUE = "value"
OUTCOME_NULL = "null"


class CapabilityRoles:
    # The login roles of the fixture runtime_roles, one per capability. A role
    # is made on first use and then shared, so LifecycleEnv (which calls this
    # object like create_role) and the attack steps use the same role.

    def __init__(self, create_role):
        self.create_role = create_role
        self.made = {}

    def __call__(self, capability):
        if capability not in self.made:
            self.made[capability] = self.create_role(capability)
        return self.made[capability]

    def name(self, capability):
        return self(capability)[0]

    def connect(self, capability):
        return self(capability)[1]


class RoleSession:
    # One connection of a runtime role that stays open across statements, so
    # the test decides where its transaction starts and ends. The server
    # process id comes from the driver: reading it sends no statement, so it
    # never starts a transaction or takes a snapshot. close() rolls back what
    # is still open and can be called more than once.

    def __init__(self, connect, isolation_level=None):
        self.connection = connect()
        try:
            if isolation_level is not None:
                self.connection.isolation_level = isolation_level
            self.cursor = self.connection.cursor()
            self.backend_pid = self.connection.info.backend_pid
        except BaseException:
            self.connection.close()
            raise

    def scalar(self, query, parameters=()):
        self.cursor.execute(query, parameters)
        return self.cursor.fetchone()[0]

    def commit(self):
        self.connection.commit()

    def rollback(self):
        self.connection.rollback()

    def close(self):
        if self.connection.closed:
            return
        try:
            self.connection.rollback()
        finally:
            self.connection.close()


def call_outcome(function, cursor, arguments):
    # One definer call through its repository wrapper. Returns (label, value):
    # (OUTCOME_VALUE, the result), (OUTCOME_NULL, None) or (SQLSTATE, the
    # AuthStatementError). The error keeps only its SQLSTATE, never a value of
    # the call.
    failed = None
    result = None
    try:
        result = function(cursor, *arguments)
    except AuthStatementError as error:
        failed = error

    if failed is not None:
        return (failed.sqlstate, failed)
    if result is None:
        return (OUTCOME_NULL, None)
    return (OUTCOME_VALUE, result)


class SessionCallAction:
    # A definer call on a RoleSession, for a thread. With guarded=True the
    # transport guard runs first on the same cursor, as the service does
    # before it sends a raw token. After a value or a NULL the transaction is
    # COMMITTED (a holder of the activation credential may commit a NULL too),
    # after an error it is rolled back. Returns the outcome of call_outcome.

    def __init__(self, session, function, arguments, guarded=False):
        self.session = session
        self.function = function
        self.arguments = arguments
        self.guarded = guarded

    def __call__(self):
        if self.guarded:
            require_safe_token_transport(self.session.cursor)
        outcome = call_outcome(self.function, self.session.cursor, self.arguments)
        if outcome[0] == OUTCOME_VALUE or outcome[0] == OUTCOME_NULL:
            self.session.commit()
        else:
            self.session.rollback()
        return outcome


def sessions_behind(cursor, holder_pid):
    # How many sessions of this test database wait for a lock behind the
    # transaction of the server process holder_pid now, directly or queued
    # behind another waiting session (count_waiters_behind). Every statement
    # counts, so waiters that run different statements (a definer call, an
    # operator command, an admin service) are seen together.
    cursor.execute(
        "SELECT pid, pg_blocking_pids(pid) FROM pg_stat_activity "
        "WHERE datname = current_database() "
        "AND wait_event_type = 'Lock'"
    )
    return count_waiters_behind(cursor.fetchall(), holder_pid)


def wait_for_sessions_behind(cursor, count, holder_pid, timeout_seconds=LOCK_WAIT_SECONDS):
    # Waits until at least `count` sessions of this test database wait behind
    # holder_pid (sessions_behind). The database reports the waits; nothing
    # is ordered by a sleep. The time limit stops the test instead of hanging.
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if sessions_behind(cursor, holder_pid) >= count:
            return
        time.sleep(0.02)
    pytest.fail("The sessions did not wait behind the holder")


def join_workers(workers, timeout_seconds=WAIT_SECONDS):
    # Joins every worker thread with a time limit, also after a failure of the
    # test, so no thread is left behind unnoticed. It never raises: finish()
    # of each worker then reports a thread that did not end, or its error.
    for worker in workers:
        worker.thread.join(timeout_seconds)


class DefinerAttackLab:
    # The parts of one definer attack test: the owner cursor (setup, time,
    # checks), the login roles of runtime_roles (one per capability, shared
    # with LifecycleEnv and its setup helpers), what RowLockHolder needs
    # (connect_to_test_postgres and database) and a synthetic mailbox, so the
    # lab can be given to make_operator of tests/test_lifecycle_concurrency.py.

    def __init__(self, cursor, runtime_roles, connect_to_test_postgres):
        owner, create_role = runtime_roles
        self.cursor = cursor
        self.owner = owner
        self.create_role = create_role
        self.roles = CapabilityRoles(create_role)
        self.env = LifecycleEnv(cursor, self.roles)
        self.database = cursor.connection.info.dbname
        self.connect_to_test_postgres = connect_to_test_postgres
        self.mailbox = SyntheticNotificationProvider()

    def session(self, capability="activation", isolation_level=None):
        return RoleSession(self.roles.connect(capability), isolation_level)


@pytest.fixture
def definer_lab(migrated_cursor, runtime_roles, connect_to_test_postgres):
    # Needs runtime_roles in the namespace of the test module
    return DefinerAttackLab(migrated_cursor, runtime_roles, connect_to_test_postgres)


# SYNTHETIC CANARY TOKENS


def bytea_escape_text(raw):
    # The "escape" output format of a PostgreSQL bytea value
    parts = []
    for value in raw:
        if value == 92:
            parts.append("\\\\")
        elif value >= 32 and value <= 126:
            parts.append(chr(value))
        else:
            parts.append("\\" + format(value, "03o"))
    return "".join(parts)


def token_canaries(token_text, raw):
    # Every form in which a raw token could show up in a text: the token text
    # (base64url), lower case hex (the bytea hex format without its prefix),
    # the bytea escape format, standard base64 and the raw bytes as Latin-1
    # characters. The labels name the forms; the values are never printed.
    return {
        "token base64url": token_text,
        "token hex": raw.hex(),
        "token escape": bytea_escape_text(raw),
        "token base64": base64.b64encode(raw).decode("ascii"),
        "token raw": raw.decode("latin-1"),
    }


def text_hits(texts, secrets):
    # The labels of the secrets that appear in any of the texts
    found = []
    for label in secrets:
        value = secrets[label]
        for text in texts:
            if value in text:
                found.append(label)
                break
    return found


def role_setting_names(cursor, role):
    # The names of the role settings of a role (pg_db_role_setting, every
    # database), sorted. The values are not returned.
    cursor.execute(
        "SELECT s.setconfig FROM pg_db_role_setting AS s "
        "JOIN pg_roles AS r ON r.oid = s.setrole WHERE r.rolname = %s",
        (role,),
    )
    names = []
    for row in cursor.fetchall():
        for entry in row[0]:
            name, separator, value = entry.partition("=")
            names.append(name)
    return sorted(names)


def row_is_locked(env, table, row_id):
    # True if another transaction holds a write lock on the row (table is a
    # constant of the test, quoted as an identifier). The probe is a
    # SELECT ... FOR UPDATE NOWAIT of the table owner on its own autocommit
    # connection: it never waits, and it keeps no lock when it succeeds.
    connection = env.connect_to_test_postgres(database=env.database)
    locked = False
    try:
        connection.autocommit = True
        try:
            connection.execute(
                sql.SQL("SELECT id FROM {} WHERE id = %s FOR UPDATE NOWAIT").format(
                    sql.Identifier(table)
                ),
                (row_id,),
            )
        except psycopg.errors.LockNotAvailable:
            locked = True
    finally:
        connection.close()
    return locked
