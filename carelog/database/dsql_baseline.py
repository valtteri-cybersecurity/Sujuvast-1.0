"""Aurora DSQL baseline runner with a step journal (DSQL-ARCH-02 L7, section 8).

The PostgreSQL migrations (postgres_migrate.py) never run on Aurora DSQL:
they lock tables, create triggers and send several DDL statements in one
transaction. Aurora DSQL instead gets the head schema as a list of steps,
each one statement, applied in order by this runner. Non-secret seed INSERTs
may follow the DDL as separate steps with exact seed-state reconcilers.

Rules of Aurora DSQL that shape the runner:

    - One DDL statement per transaction, and DDL and DML never in the same
      transaction. Every step, every journal write and every read has a
      transaction of its own.
    - DDL and its journal row are therefore not atomic. The journal records
      a step as "started" before its statement and as "done" after it. A
      step that was left "started" (a crash, a lost connection, a commit
      with an unknown outcome) is reconciled against the catalog on the next
      run: object present and equal -> done; absent -> run again; different
      -> stop for the operator.
    - A step whose text changed after it was journaled is refused, so a
      reviewed baseline cannot change under an existing database.
    - A unique index is built with CREATE UNIQUE INDEX ASYNC, which returns
      a job id. The runner waits with sys.wait_for_job and then requires the
      step's reconcile to find the index valid. A failed build leaves an
      invalid index, which the reconcile reports as different: the operator
      drops it, nothing is dropped here.

Nothing is retried automatically. A commit that fails is reported (an
unknown outcome is never treated as a rollback), and the next run reconciles
the journal, so running the runner again is the retry.

The runner does not open connections and imports no signer. The caller
gives an open connection of the schema owner; the administrator connection
of Aurora DSQL is a separate operator module that the runtime packages never
import (adapter security contract C4). The head version is recorded in
schema_migrations only after the caller's validate function has passed.

A reconcile result is not a security proof. A table reconcile compares
columns only, so a table that someone created by hand after a crash, without
its UNIQUE, CHECK or generated definitions, could pass it. The DSQL validator
of the security layer, which the caller passes as validate, proves the exact
constraints, indexes, owners and ACLs before any version is recorded.

Order rules for the step list (security layer, contract v2): the first step
is ALTER DEFAULT PRIVILEGES ... REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC, the
grants come last, and every GRANT, REVOKE and ALTER DEFAULT PRIVILEGES step
uses an ACL reconcile below. The runner grants nothing itself: the journal
table gets no runtime privilege. No runtime role is mapped to IAM before
run_dsql_baseline has returned (the operator runbook keeps this order).

Only one runner may run at a time. Two runners collide on the journal key or
on the DDL and stop; neither can record a step it did not finish.

Error texts hold step names and SQLSTATE codes only, never a statement, a
parameter or a driver message.
"""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass

import psycopg
from psycopg import pq


JOURNAL_TABLE = "dsql_baseline_journal"
CREATE_JOURNAL_STATEMENT = """
    CREATE TABLE IF NOT EXISTS dsql_baseline_journal (
        step_name VARCHAR(100) PRIMARY KEY,
        statement_sha256 CHAR(64) NOT NULL,
        state VARCHAR(10) NOT NULL CHECK (state IN ('started', 'done')),
        changed_at TIMESTAMP NOT NULL
            DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
    )
"""
SELECT_JOURNAL_STATEMENT = (
    "SELECT step_name, statement_sha256, state FROM dsql_baseline_journal"
)
INSERT_STARTED_STATEMENT = (
    "INSERT INTO dsql_baseline_journal (step_name, statement_sha256, state) "
    "VALUES (%s, %s, 'started')"
)
MARK_DONE_STATEMENT = (
    "UPDATE dsql_baseline_journal "
    "SET state = 'done', changed_at = (CURRENT_TIMESTAMP AT TIME ZONE 'UTC') "
    "WHERE step_name = %s AND statement_sha256 = %s AND state = 'started'"
)
WAIT_FOR_JOB_STATEMENT = "SELECT sys.wait_for_job(%s)"
SELECT_VERSIONS_STATEMENT = "SELECT version FROM schema_migrations"
INSERT_VERSION_STATEMENT = "INSERT INTO schema_migrations (version) VALUES (%s)"

STATE_STARTED = "started"
STATE_DONE = "done"
JOURNAL_STATES = (STATE_STARTED, STATE_DONE)

# Results of a step's reconcile function.
RECONCILE_PRESENT = "present"
RECONCILE_ABSENT = "absent"
RECONCILE_DIFFERENT = "different"
RECONCILE_RESULTS = (RECONCILE_PRESENT, RECONCILE_ABSENT, RECONCILE_DIFFERENT)

JOURNAL_STEP_NAME = "journal"
MAX_STEP_NAME_LENGTH = 100
STEP_NAME_CHARACTERS = "abcdefghijklmnopqrstuvwxyz0123456789_"
DIGEST_LENGTH = 64
# Every recorded version is one row of one transaction, far below the limit
# of 3,000 changed rows of Aurora DSQL.
MAX_HEAD_VERSION = 1000

# Certain rollbacks: the server reports an Aurora DSQL conflict (also OC000
# and OC001) as 40001.
ROLLBACK_SQLSTATES = ("40001", "40P01")

STEPS_ERROR = "the baseline needs a non-empty list of steps"
STEP_ERROR = "invalid baseline step"
STEP_NAME_ERROR = "invalid or duplicate baseline step name"
CONNECTION_AUTOCOMMIT_ERROR = "the baseline needs a connection with autocommit off"
CONNECTION_TRANSACTION_ERROR = (
    "the baseline needs a connection without an open transaction"
)
HEAD_VERSION_ERROR = "invalid head version"
JOURNAL_ROW_ERROR = "the baseline journal holds an invalid row"
JOURNAL_UNKNOWN_STEP_ERROR = "the baseline journal holds an unknown step: "
JOURNAL_ORDER_ERROR = "the baseline journal is out of order at step: "
STEP_CHANGED_ERROR = "the text of a journaled step changed: "
STEP_DIFFERENT_ERROR = "the object of a step differs from the baseline: "
STEP_MISSING_ERROR = "a step did not produce its object: "
STEP_FAILED_ERROR = "a baseline step failed: "
RECONCILE_ERROR = "a reconcile function returned an invalid result: "
JOB_ID_ERROR = "an asynchronous index step returned no job id: "
JOB_FAILED_ERROR = "an asynchronous index build did not succeed: "
JOURNAL_WRITE_ERROR = "the baseline journal row was not written: "
COMMIT_ROLLED_BACK_ERROR = "a baseline transaction was rolled back, run again: "
COMMIT_UNKNOWN_ERROR = (
    "the outcome of a baseline commit is unknown, run again to reconcile: "
)
VALIDATE_ERROR = "the baseline validation did not pass"
HISTORY_ERROR = "schema_migrations holds another history than the baseline"


class DsqlBaselineError(RuntimeError):
    """The baseline stopped. The text holds no statement or driver detail."""


class DsqlBaselineCommitUnknownError(DsqlBaselineError):
    """A commit failed with an unknown outcome. It is never retried here."""


@dataclass(frozen=True)
class BaselineStep:
    """One DDL or seed DML statement and the check of its result.

    reconcile(cursor) reads the catalog and returns RECONCILE_PRESENT when
    the object exists exactly as the step makes it, RECONCILE_ABSENT when
    it does not exist, and RECONCILE_DIFFERENT otherwise (also an index
    that is not valid). async_index marks a CREATE [UNIQUE] INDEX ASYNC
    statement, which returns the job id of the build.
    """

    name: str
    statement: str
    reconcile: Callable
    async_index: bool = False

    def digest(self) -> str:
        """Return the SHA-256 of the statement text, in hexadecimal."""
        return hashlib.sha256(self.statement.encode("utf-8")).hexdigest()


def run_dsql_baseline(connection, steps, validate, head_version):
    """Apply the pending steps, validate, and record the head version.

    connection: an open connection of the schema owner, autocommit off and
    no open transaction. The caller owns and closes it.
    steps: the BaselineStep list, in order.
    validate(cursor): the DSQL validator of the security layer; it must
    return True, any other result or an error stops the run.
    head_version: the PostgreSQL migration version that the baseline equals.
    """
    check_steps(steps)
    check_connection(connection)
    if type(head_version) is not int or head_version < 1:
        raise DsqlBaselineError(HEAD_VERSION_ERROR)
    if head_version > MAX_HEAD_VERSION:
        raise DsqlBaselineError(HEAD_VERSION_ERROR)

    _run_ddl(connection, JOURNAL_STEP_NAME, CREATE_JOURNAL_STATEMENT)
    journal = _run_transaction(connection, JOURNAL_STEP_NAME, read_journal)
    check_journal(steps, journal)

    for step in steps:
        entry = journal.get(step.name)
        if entry is not None and entry[1] == STATE_DONE:
            continue

        if entry is not None:
            # Left "started" by an earlier run: the catalog decides.
            result = _reconcile(connection, step)
            if result == RECONCILE_DIFFERENT:
                raise DsqlBaselineError(STEP_DIFFERENT_ERROR + step.name)
            if result == RECONCILE_PRESENT:
                _mark_done(connection, step)
                continue
        else:
            _write_journal(connection, step, INSERT_STARTED_STATEMENT, (step.name, step.digest()))

        _apply_step(connection, step)

        result = _reconcile(connection, step)
        if result == RECONCILE_DIFFERENT:
            raise DsqlBaselineError(STEP_DIFFERENT_ERROR + step.name)
        if result != RECONCILE_PRESENT:
            raise DsqlBaselineError(STEP_MISSING_ERROR + step.name)
        _mark_done(connection, step)

    passed = _run_transaction(connection, JOURNAL_STEP_NAME, validate)
    if passed is not True:
        raise DsqlBaselineError(VALIDATE_ERROR)

    _record_head_version(connection, head_version)


def check_steps(steps):
    """Refuse an empty list, an invalid step or a duplicate name."""
    if type(steps) not in (list, tuple) or len(steps) == 0:
        raise DsqlBaselineError(STEPS_ERROR)

    names = set()
    for step in steps:
        if not isinstance(step, BaselineStep):
            raise DsqlBaselineError(STEP_ERROR)
        if type(step.statement) is not str or len(step.statement.strip()) == 0:
            raise DsqlBaselineError(STEP_ERROR)
        if not callable(step.reconcile):
            raise DsqlBaselineError(STEP_ERROR)
        if type(step.async_index) is not bool:
            raise DsqlBaselineError(STEP_ERROR)
        if not is_valid_step_name(step.name):
            raise DsqlBaselineError(STEP_NAME_ERROR)
        if step.name == JOURNAL_STEP_NAME or step.name in names:
            raise DsqlBaselineError(STEP_NAME_ERROR)
        names.add(step.name)


def is_valid_step_name(name):
    """Tell whether a step name is 1 to 100 lower-case letters, digits or _."""
    if type(name) is not str:
        return False
    if len(name) == 0 or len(name) > MAX_STEP_NAME_LENGTH:
        return False
    for character in name:
        if character not in STEP_NAME_CHARACTERS:
            return False
    return True


def check_connection(connection):
    """Refuse autocommit and an open transaction of the caller."""
    if connection.autocommit:
        raise DsqlBaselineError(CONNECTION_AUTOCOMMIT_ERROR)
    if connection.info.transaction_status != pq.TransactionStatus.IDLE:
        raise DsqlBaselineError(CONNECTION_TRANSACTION_ERROR)


def read_journal(cursor):
    """Return {step name: (statement digest, state)} of the journal."""
    cursor.execute(SELECT_JOURNAL_STATEMENT)
    rows = cursor.fetchall()

    journal = {}
    for row in rows:
        if len(row) != 3:
            raise DsqlBaselineError(JOURNAL_ROW_ERROR)
        name = row[0]
        digest = row[1]
        state = row[2]
        if not is_valid_step_name(name) or name in journal:
            raise DsqlBaselineError(JOURNAL_ROW_ERROR)
        if type(digest) is not str or len(digest) != DIGEST_LENGTH:
            raise DsqlBaselineError(JOURNAL_ROW_ERROR)
        for digit in digest:
            if digit not in "0123456789abcdef":
                raise DsqlBaselineError(JOURNAL_ROW_ERROR)
        if state not in JOURNAL_STATES:
            raise DsqlBaselineError(JOURNAL_ROW_ERROR)
        journal[name] = (digest, state)
    return journal


def check_journal(steps, journal):
    """Refuse an unknown step, a changed text or a gap in the order.

    The journaled steps must be a prefix of the step list in which every
    step but the last is done: steps are applied in order, one at a time.
    """
    names = set()
    for step in steps:
        names.add(step.name)
    for name in journal:
        if name not in names:
            raise DsqlBaselineError(JOURNAL_UNKNOWN_STEP_ERROR + name)

    earlier_incomplete = False
    for step in steps:
        entry = journal.get(step.name)
        if entry is None:
            earlier_incomplete = True
            continue
        if earlier_incomplete:
            raise DsqlBaselineError(JOURNAL_ORDER_ERROR + step.name)
        if entry[0] != step.digest():
            raise DsqlBaselineError(STEP_CHANGED_ERROR + step.name)
        if entry[1] != STATE_DONE:
            earlier_incomplete = True


def _apply_step(connection, step):
    """Run the DDL of one step in a transaction of its own."""
    if not step.async_index:
        _run_ddl(connection, step.name, step.statement)
        return

    job_id = _run_ddl(connection, step.name, step.statement, fetch_job_id=True)

    def wait_for_job(cursor):
        cursor.execute(WAIT_FOR_JOB_STATEMENT, (job_id,))
        row = cursor.fetchone()
        if row is None:
            return False
        return row[0]

    finished = _run_transaction(connection, step.name, wait_for_job)
    if finished is not True:
        raise DsqlBaselineError(JOB_FAILED_ERROR + step.name)


def _run_ddl(connection, step_name, statement, fetch_job_id=False):
    """Run one DDL statement and commit it. Return the job id when asked."""
    job_id = None
    failure = None
    cursor = connection.cursor()
    try:
        cursor.execute(statement)
        if fetch_job_id:
            row = cursor.fetchone()
            if row is not None:
                job_id = row[0]
    except psycopg.Error as error:
        failure = _sqlstate_text(error)
    finally:
        cursor.close()

    if failure is not None:
        _rollback_quietly(connection)
        raise DsqlBaselineError(STEP_FAILED_ERROR + step_name + failure)

    if fetch_job_id:
        if type(job_id) is not str or len(job_id) == 0:
            _rollback_quietly(connection)
            raise DsqlBaselineError(JOB_ID_ERROR + step_name)

    _commit(connection, step_name)
    return job_id


def _run_transaction(connection, step_name, function):
    """Run function(cursor) in a transaction of its own and end it."""
    result = None
    failure = None
    cursor = connection.cursor()
    try:
        result = function(cursor)
    except psycopg.Error as error:
        failure = _sqlstate_text(error)
    except Exception:
        _rollback_quietly(connection)
        raise
    finally:
        cursor.close()

    if failure is not None:
        _rollback_quietly(connection)
        raise DsqlBaselineError(STEP_FAILED_ERROR + step_name + failure)

    _commit(connection, step_name)
    return result


def _reconcile(connection, step):
    """Return the checked reconcile result of a step."""
    result = _run_transaction(connection, step.name, step.reconcile)
    if result not in RECONCILE_RESULTS:
        raise DsqlBaselineError(RECONCILE_ERROR + step.name)
    return result


def _write_journal(connection, step, statement, parameters):
    """Write one journal row in a transaction of its own; one row or stop."""
    def write(cursor):
        cursor.execute(statement, parameters)
        return cursor.rowcount

    changed = _run_transaction(connection, step.name, write)
    if changed != 1:
        raise DsqlBaselineError(JOURNAL_WRITE_ERROR + step.name)


def _mark_done(connection, step):
    _write_journal(connection, step, MARK_DONE_STATEMENT, (step.name, step.digest()))


def _record_head_version(connection, head_version):
    """Record versions 1..head_version once, after the validation passed.

    The history has the same shape as on PostgreSQL. An existing equal
    history is kept; any other history stops the run.
    """
    expected = set()
    for version in range(1, head_version + 1):
        expected.add(version)

    def read_versions(cursor):
        cursor.execute(SELECT_VERSIONS_STATEMENT)
        versions = set()
        for row in cursor.fetchall():
            versions.add(row[0])
        return versions

    recorded = _run_transaction(connection, JOURNAL_STEP_NAME, read_versions)
    if recorded == expected:
        return
    if len(recorded) != 0:
        raise DsqlBaselineError(HISTORY_ERROR)

    def insert_versions(cursor):
        for version in range(1, head_version + 1):
            cursor.execute(INSERT_VERSION_STATEMENT, (version,))
        return True

    _run_transaction(connection, JOURNAL_STEP_NAME, insert_versions)


def _commit(connection, step_name):
    """Commit, or report a certain rollback or an unknown outcome."""
    commit_error = None
    try:
        connection.commit()
    except psycopg.Error as error:
        commit_error = error

    if commit_error is None:
        return

    sqlstate = getattr(commit_error, "sqlstate", None)
    if sqlstate in ROLLBACK_SQLSTATES:
        raise DsqlBaselineError(COMMIT_ROLLED_BACK_ERROR + step_name)
    raise DsqlBaselineCommitUnknownError(COMMIT_UNKNOWN_ERROR + step_name)


def _rollback_quietly(connection):
    # No COMMIT was sent, so nothing of the transaction is saved even when
    # the rollback itself fails on a lost connection.
    try:
        connection.rollback()
    except psycopg.Error:
        return


def _sqlstate_text(error):
    sqlstate = getattr(error, "sqlstate", None)
    if type(sqlstate) is not str:
        return " (no sqlstate)"
    return " (sqlstate " + sqlstate + ")"


def make_table_reconciler(table, columns):
    """Return a reconcile function for a CREATE TABLE step.

    columns: tuple of (name, type as format_type prints it, not null).
    The table must have exactly these columns in this order. Only the
    catalogs pg_class, pg_namespace and pg_attribute are read, which Aurora
    DSQL documents as available.
    """
    expected = []
    for column in columns:
        expected.append((column[0], column[1], column[2]))

    def reconcile(cursor):
        cursor.execute(
            """
            SELECT a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull
            FROM pg_class AS c
            JOIN pg_namespace AS n ON n.oid = c.relnamespace
            JOIN pg_attribute AS a ON a.attrelid = c.oid
            WHERE n.nspname = 'public'
              AND c.relname = %s
              AND c.relkind = 'r'
              AND a.attnum > 0
              AND NOT a.attisdropped
            ORDER BY a.attnum
            """,
            (table,),
        )
        rows = cursor.fetchall()
        if len(rows) == 0:
            return RECONCILE_ABSENT
        found = []
        for row in rows:
            found.append((row[0], row[1], row[2]))
        if found != expected:
            return RECONCILE_DIFFERENT
        return RECONCILE_PRESENT

    return reconcile


def make_index_reconciler(index, table, unique, *, columns=None):
    """Return a reconcile function for a CREATE [UNIQUE] INDEX [ASYNC] step.

    The index must exist on the table, have the expected uniqueness and be
    valid and ready. An invalid index (a failed or a running build) is
    reported as different, never as absent, so it is never built twice.
    When columns is supplied, require those plain keys in that order and
    no predicate. This also rejects a same-name index on different columns.
    """
    def reconcile(cursor):
        cursor.execute(
            """
            SELECT t.relname, i.indisunique, i.indisvalid, i.indisready
            FROM pg_class AS c
            JOIN pg_namespace AS n ON n.oid = c.relnamespace
            JOIN pg_index AS i ON i.indexrelid = c.oid
            JOIN pg_class AS t ON t.oid = i.indrelid
            WHERE n.nspname = 'public'
              AND c.relname = %s
              AND c.relkind = 'i'
            """,
            (index,),
        )
        rows = cursor.fetchall()
        if len(rows) == 0:
            return RECONCILE_ABSENT
        if len(rows) != 1:
            return RECONCILE_DIFFERENT
        row = rows[0]
        if row[0] != table or row[1] is not unique:
            return RECONCILE_DIFFERENT
        if row[2] is not True or row[3] is not True:
            return RECONCILE_DIFFERENT
        if columns is not None:
            cursor.execute(
                """
                SELECT a.attname, i.indpred IS NULL AND i.indexprs IS NULL
                FROM pg_class AS c
                JOIN pg_namespace AS n ON n.oid = c.relnamespace
                JOIN pg_index AS i ON i.indexrelid = c.oid
                CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, position)
                LEFT JOIN pg_attribute AS a
                    ON a.attrelid = i.indrelid AND a.attnum = k.attnum
                WHERE n.nspname = 'public' AND c.relname = %s AND c.relkind = 'i'
                ORDER BY k.position
                """,
                (index,),
            )
            found = []
            for key, plain in cursor.fetchall():
                if plain is not True or key is None:
                    return RECONCILE_DIFFERENT
                found.append(key)
            if tuple(found) != tuple(columns):
                return RECONCILE_DIFFERENT
        return RECONCILE_PRESENT

    return reconcile


# The ACL readers of the ACL reconcile. The query is chosen from this fixed
# table by kind; no SQL text is built from an argument.
ACL_QUERIES = {
    "table": (
        "SELECT c.relacl::text[] FROM pg_class AS c "
        "JOIN pg_namespace AS n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relname = %s AND c.relkind = 'r'"
    ),
    "sequence": (
        "SELECT c.relacl::text[] FROM pg_class AS c "
        "JOIN pg_namespace AS n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relname = %s AND c.relkind = 'S'"
    ),
    "schema": "SELECT n.nspacl::text[] FROM pg_namespace AS n WHERE n.nspname = %s",
}
COLUMN_ACL_QUERY = (
    "SELECT a.attacl::text[] FROM pg_attribute AS a "
    "JOIN pg_class AS c ON c.oid = a.attrelid "
    "JOIN pg_namespace AS n ON n.oid = c.relnamespace "
    "WHERE n.nspname = 'public' AND c.relname = %s AND c.relkind = 'r' "
    "AND a.attname = %s AND a.attnum > 0 AND NOT a.attisdropped"
)
DEFAULT_ACL_QUERY = (
    "SELECT d.defaclacl::text[] FROM pg_default_acl AS d "
    "JOIN pg_roles AS r ON r.oid = d.defaclrole "
    "WHERE r.rolname = %s AND d.defaclnamespace = 0 AND d.defaclobjtype = %s"
)
FUNCTION_PRIVILEGE_QUERY = "SELECT has_function_privilege(%s, %s, 'EXECUTE')"
PROBE_MEMBERSHIP_QUERY = (
    "SELECT count(*) FROM pg_auth_members AS m "
    "JOIN pg_roles AS r ON r.oid = m.member WHERE r.rolname = %s"
)
DEFAULT_ACL_OBJECT_TYPES = ("r", "S", "f", "T", "n")
ACL_ARGUMENT_ERROR = "invalid ACL reconcile arguments"


def make_acl_reconciler(kind, name, before, after):
    """Return a reconcile function for a GRANT or REVOKE step on one object.

    before and after are the exact ACL items (aclitem text, for example
    "carelog_app=r/owner") before and after the step; an empty frozenset
    stands for a NULL ACL (the built-in default). The ACL found equal to
    after is present, equal to before is absent, anything else (and a
    missing object) is different.
    """
    if kind not in ACL_QUERIES:
        raise DsqlBaselineError(ACL_ARGUMENT_ERROR)
    _check_acl_arguments(name, before, after)
    query = ACL_QUERIES[kind]

    def reconcile(cursor):
        cursor.execute(query, (name,))
        rows = cursor.fetchall()
        if len(rows) != 1:
            return RECONCILE_DIFFERENT
        return _compare_acl(rows[0][0], before, after)

    return reconcile


def make_column_acl_reconciler(table, column, before, after):
    """Return a reconcile function for a column GRANT or REVOKE step.

    A column privilege (for example SELECT (id, session_id) or UPDATE
    (updated_at)) is kept in pg_attribute.attacl, not in the table ACL.
    The same comparison as make_acl_reconciler; a missing column is
    different.
    """
    if type(column) is not str or len(column) == 0:
        raise DsqlBaselineError(ACL_ARGUMENT_ERROR)
    _check_acl_arguments(table, before, after)

    def reconcile(cursor):
        cursor.execute(COLUMN_ACL_QUERY, (table, column))
        rows = cursor.fetchall()
        if len(rows) != 1:
            return RECONCILE_DIFFERENT
        return _compare_acl(rows[0][0], before, after)

    return reconcile


def make_default_acl_reconciler(role, object_type, before, after):
    """Return a reconcile function for an ALTER DEFAULT PRIVILEGES step.

    It reads the global entry (no schema) of the role for the object type
    ("f" for functions). No entry is the empty frozenset.
    """
    if object_type not in DEFAULT_ACL_OBJECT_TYPES:
        raise DsqlBaselineError(ACL_ARGUMENT_ERROR)
    _check_acl_arguments(role, before, after)

    def reconcile(cursor):
        cursor.execute(DEFAULT_ACL_QUERY, (role, object_type))
        rows = cursor.fetchall()
        if len(rows) == 0:
            return _compare_acl(None, before, after)
        if len(rows) != 1:
            return RECONCILE_DIFFERENT
        return _compare_acl(rows[0][0], before, after)

    return reconcile


def make_function_privilege_reconciler(signature, roles, public_probe_role, before, after):
    """Return a reconcile function for a GRANT or REVOKE EXECUTE step.

    Aurora DSQL has no pg_proc, so the function ACL is read through
    has_function_privilege for every role of roles. public_probe_role is one
    of them: a role without grants that stands for PUBLIC. has_function_privilege
    counts inherited privileges, so the probe role must be a member of no
    role; a membership makes the result different. before and after are the
    frozensets of the roles that may execute before and after the step.
    """
    if type(signature) is not str or len(signature) == 0:
        raise DsqlBaselineError(ACL_ARGUMENT_ERROR)
    if type(roles) is not tuple or len(roles) == 0:
        raise DsqlBaselineError(ACL_ARGUMENT_ERROR)
    if public_probe_role not in roles:
        raise DsqlBaselineError(ACL_ARGUMENT_ERROR)
    if public_probe_role in before or public_probe_role in after:
        raise DsqlBaselineError(ACL_ARGUMENT_ERROR)
    for role in roles:
        if type(role) is not str or len(role) == 0:
            raise DsqlBaselineError(ACL_ARGUMENT_ERROR)
    _check_acl_arguments(signature, before, after)
    for role in before | after:
        if role not in roles:
            raise DsqlBaselineError(ACL_ARGUMENT_ERROR)

    def reconcile(cursor):
        cursor.execute(PROBE_MEMBERSHIP_QUERY, (public_probe_role,))
        rows = cursor.fetchall()
        if len(rows) != 1 or rows[0][0] != 0:
            return RECONCILE_DIFFERENT
        allowed = set()
        for role in roles:
            cursor.execute(FUNCTION_PRIVILEGE_QUERY, (role, signature))
            rows = cursor.fetchall()
            if len(rows) != 1 or type(rows[0][0]) is not bool:
                return RECONCILE_DIFFERENT
            if rows[0][0]:
                allowed.add(role)
        return _compare_acl_sets(frozenset(allowed), before, after)

    return reconcile


def _check_acl_arguments(name, before, after):
    if type(name) is not str or len(name) == 0:
        raise DsqlBaselineError(ACL_ARGUMENT_ERROR)
    if type(before) is not frozenset or type(after) is not frozenset:
        raise DsqlBaselineError(ACL_ARGUMENT_ERROR)
    if before == after:
        raise DsqlBaselineError(ACL_ARGUMENT_ERROR)
    for item in before | after:
        if type(item) is not str or len(item) == 0:
            raise DsqlBaselineError(ACL_ARGUMENT_ERROR)


def _compare_acl(value, before, after):
    """Compare an ACL read from the catalog (a text array or NULL)."""
    found = set()
    if value is not None:
        if type(value) is not list:
            return RECONCILE_DIFFERENT
        for item in value:
            if type(item) is not str:
                return RECONCILE_DIFFERENT
            found.add(item)
    return _compare_acl_sets(frozenset(found), before, after)


def _compare_acl_sets(found, before, after):
    if found == after:
        return RECONCILE_PRESENT
    if found == before:
        return RECONCILE_ABSENT
    return RECONCILE_DIFFERENT
