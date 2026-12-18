"""The Aurora DSQL baseline runner and its journal (DSQL-ARCH-02 L7).

No database: a fake connection keeps committed and pending changes apart,
so the tests see exactly what a commit, a rollback, a lost commit or an
unknown commit outcome leaves behind. The PostgreSQL migration driver's
refusal of an Aurora DSQL host is tested here too.
"""

import psycopg
import pytest
from psycopg import pq

from carelog.database import dsql_baseline
from carelog.database import postgres_migrate
from carelog.database.dsql_baseline import BaselineStep
from carelog.database.dsql_baseline import DsqlBaselineCommitUnknownError
from carelog.database.dsql_baseline import DsqlBaselineError
from carelog.database.dsql_baseline import RECONCILE_ABSENT
from carelog.database.dsql_baseline import RECONCILE_DIFFERENT
from carelog.database.dsql_baseline import RECONCILE_PRESENT
from carelog.database.dsql_baseline import make_acl_reconciler
from carelog.database.dsql_baseline import make_column_acl_reconciler
from carelog.database.dsql_baseline import make_default_acl_reconciler
from carelog.database.dsql_baseline import make_function_privilege_reconciler
from carelog.database.dsql_baseline import make_index_reconciler
from carelog.database.dsql_baseline import make_table_reconciler
from carelog.database.dsql_baseline import run_dsql_baseline

HEAD_VERSION = 3

# Commit failure modes of the fake connection
COMMIT_UNKNOWN_SAVED = "unknown-saved"
COMMIT_UNKNOWN_LOST = "unknown-lost"
COMMIT_CONFLICT = "conflict"


class FakeInfo:
    def __init__(self):
        self.transaction_status = pq.TransactionStatus.IDLE
        self.host = "abcdefghijklmnopqrstuvwxyz.dsql.eu-north-1.on.aws"


class FakeDatabase:
    # The committed state of a fake Aurora DSQL cluster
    def __init__(self):
        self.journal = {}
        self.objects = {}
        self.versions = set()
        self.executed_ddl = []
        self.waited_jobs = []
        self.job_result = True
        self.job_id = "job-1"
        self.statement_failures = {}
        self.commit_failures = {}


class FakeConnection:
    def __init__(self, database):
        self.database = database
        self.autocommit = False
        self.info = FakeInfo()
        self.pending = []
        self.pending_ddl = 0
        self.transactions = []
        self.rollbacks = 0

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        failure = self.database.commit_failures.pop(len(self.transactions), None)
        self.transactions.append(self.pending_ddl)
        pending = self.pending
        self.pending = []
        self.pending_ddl = 0
        if failure == COMMIT_CONFLICT:
            raise psycopg.errors.SerializationFailure("conflict")
        if failure == COMMIT_UNKNOWN_LOST:
            raise psycopg.OperationalError("lost")
        for change in pending:
            change()
        if failure == COMMIT_UNKNOWN_SAVED:
            raise psycopg.OperationalError("lost after saving")

    def rollback(self):
        self.rollbacks = self.rollbacks + 1
        self.pending = []
        self.pending_ddl = 0


class FakeCursor:
    def __init__(self, connection):
        self.connection = connection
        self.database = connection.database
        self.rows = []
        self.rowcount = -1

    def close(self):
        return None

    def fetchall(self):
        return self.rows

    def fetchone(self):
        if len(self.rows) == 0:
            return None
        return self.rows[0]

    def execute(self, query, parameters=()):
        database = self.database
        connection = self.connection
        self.rows = []
        self.rowcount = -1

        if query == dsql_baseline.CREATE_JOURNAL_STATEMENT:
            return
        if query == dsql_baseline.SELECT_JOURNAL_STATEMENT:
            for name in database.journal:
                entry = database.journal[name]
                self.rows.append((name, entry[0], entry[1]))
            return
        if query == dsql_baseline.INSERT_STARTED_STATEMENT:
            name = parameters[0]
            if name in database.journal:
                raise psycopg.errors.UniqueViolation("duplicate")
            connection.pending.append(JournalInsert(database, name, parameters[1]))
            self.rowcount = 1
            return
        if query == dsql_baseline.MARK_DONE_STATEMENT:
            entry = database.journal.get(parameters[0])
            self.rowcount = 0
            if entry is not None and entry[0] == parameters[1] and entry[1] == "started":
                connection.pending.append(JournalDone(database, parameters[0]))
                self.rowcount = 1
            return
        if query == dsql_baseline.WAIT_FOR_JOB_STATEMENT:
            database.waited_jobs.append(parameters[0])
            self.rows = [(database.job_result,)]
            return
        if query == dsql_baseline.SELECT_VERSIONS_STATEMENT:
            for version in sorted(database.versions):
                self.rows.append((version,))
            return
        if query == dsql_baseline.INSERT_VERSION_STATEMENT:
            connection.pending.append(VersionInsert(database, parameters[0]))
            self.rowcount = 1
            return
        if query.startswith("CREATE "):
            failure = database.statement_failures.get(query)
            if failure is not None:
                raise failure
            database.executed_ddl.append(query)
            name = query.split()[-1]
            connection.pending.append(ObjectCreate(database, name))
            connection.pending_ddl = connection.pending_ddl + 1
            if " ASYNC " in query:
                self.rows = [(database.job_id,)]
            return
        raise AssertionError("unexpected statement")


class JournalInsert:
    def __init__(self, database, name, digest):
        self.database = database
        self.name = name
        self.digest = digest

    def __call__(self):
        self.database.journal[self.name] = (self.digest, "started")


class JournalDone:
    def __init__(self, database, name):
        self.database = database
        self.name = name

    def __call__(self):
        digest = self.database.journal[self.name][0]
        self.database.journal[self.name] = (digest, "done")


class VersionInsert:
    def __init__(self, database, version):
        self.database = database
        self.version = version

    def __call__(self):
        self.database.versions.add(self.version)


class ObjectCreate:
    def __init__(self, database, name):
        self.database = database
        self.name = name

    def __call__(self):
        self.database.objects[self.name] = RECONCILE_PRESENT


class ObjectReconciler:
    # Reads the committed fake catalog
    def __init__(self, name):
        self.name = name

    def __call__(self, cursor):
        return cursor.database.objects.get(self.name, RECONCILE_ABSENT)


def make_step(name, async_index=False, statement=None):
    if statement is None:
        if async_index:
            statement = "CREATE UNIQUE INDEX ASYNC " + name
        else:
            statement = "CREATE TABLE " + name
    return BaselineStep(
        name=name, statement=statement, reconcile=ObjectReconciler(name), async_index=async_index
    )


def make_steps():
    return [make_step("users"), make_step("clients"), make_step("idx_clients_hex", async_index=True)]


class Validator:
    def __init__(self, result=True):
        self.result = result
        self.calls = 0

    def __call__(self, cursor):
        self.calls = self.calls + 1
        return self.result


def run(database, steps=None, validate=None, head_version=HEAD_VERSION):
    if steps is None:
        steps = make_steps()
    if validate is None:
        validate = Validator()
    connection = FakeConnection(database)
    run_dsql_baseline(connection, steps, validate, head_version)
    return connection


def journal_states(database):
    states = {}
    for name in database.journal:
        states[name] = database.journal[name][1]
    return states


# A fresh cluster


def test_fresh_cluster_gets_every_step_journal_and_history():
    database = FakeDatabase()
    validator = Validator()

    connection = run(database, validate=validator)

    assert database.executed_ddl == [
        "CREATE TABLE users",
        "CREATE TABLE clients",
        "CREATE UNIQUE INDEX ASYNC idx_clients_hex",
    ]
    assert journal_states(database) == {
        "users": "done",
        "clients": "done",
        "idx_clients_hex": "done",
    }
    assert database.waited_jobs == ["job-1"]
    assert validator.calls == 1
    assert database.versions == {1, 2, 3}
    # Never more than one DDL statement in one transaction
    for ddl_count in connection.transactions:
        assert ddl_count <= 1


def test_journal_row_is_committed_before_its_ddl():
    database = FakeDatabase()
    # The commit of the first DDL is lost after saving: the journal must
    # already say "started" for that step.
    database.commit_failures[3] = COMMIT_UNKNOWN_SAVED

    with pytest.raises(DsqlBaselineCommitUnknownError):
        run(database)

    assert journal_states(database) == {"users": "started"}


def test_a_complete_baseline_runs_no_ddl_again():
    database = FakeDatabase()
    run(database)
    database.executed_ddl = []
    validator = Validator()

    run(database, validate=validator)

    assert database.executed_ddl == []
    assert validator.calls == 1
    assert database.versions == {1, 2, 3}


# Journal integrity


def test_a_changed_step_text_is_refused_before_any_ddl():
    database = FakeDatabase()
    run(database)
    database.executed_ddl = []
    steps = make_steps()
    steps[1] = make_step("clients", statement="CREATE TABLE  clients")

    with pytest.raises(DsqlBaselineError, match="text of a journaled step changed: clients"):
        run(database, steps=steps)

    assert database.executed_ddl == []


def test_an_unknown_journal_step_is_refused():
    database = FakeDatabase()
    database.journal["dropped_step"] = ("0" * 64, "done")

    with pytest.raises(DsqlBaselineError, match="unknown step: dropped_step"):
        run(database)

    assert database.executed_ddl == []


def test_a_gap_in_the_journal_is_refused():
    database = FakeDatabase()
    steps = make_steps()
    database.journal["clients"] = (steps[1].digest(), "done")

    with pytest.raises(DsqlBaselineError, match="out of order at step: clients"):
        run(database, steps=steps)

    assert database.executed_ddl == []


def test_a_step_after_a_started_step_is_refused():
    database = FakeDatabase()
    steps = make_steps()
    database.journal["users"] = (steps[0].digest(), "started")
    database.journal["clients"] = (steps[1].digest(), "started")

    with pytest.raises(DsqlBaselineError, match="out of order at step: clients"):
        run(database, steps=steps)


@pytest.mark.parametrize(
    "row",
    [
        ("Users", "0" * 64, "done"),
        ("users", "0" * 63, "done"),
        ("users", "0" * 64, "finished"),
        ("users", None, "done"),
    ],
)
def test_an_invalid_journal_row_is_refused(row):
    cursor = FakeCursor(FakeConnection(FakeDatabase()))
    cursor.database.journal[row[0]] = (row[1], row[2])

    with pytest.raises(DsqlBaselineError, match="invalid row"):
        dsql_baseline.read_journal(cursor)


# Interruptions and reconciliation


def test_started_step_whose_object_exists_is_marked_done_without_ddl():
    database = FakeDatabase()
    steps = make_steps()
    database.journal["users"] = (steps[0].digest(), "started")
    database.objects["users"] = RECONCILE_PRESENT

    run(database, steps=steps)

    assert "CREATE TABLE users" not in database.executed_ddl
    assert journal_states(database)["users"] == "done"


def test_started_step_whose_object_is_absent_runs_again():
    database = FakeDatabase()
    steps = make_steps()
    database.journal["users"] = (steps[0].digest(), "started")

    run(database, steps=steps)

    assert database.executed_ddl[0] == "CREATE TABLE users"
    assert journal_states(database)["users"] == "done"


def test_started_step_whose_object_differs_stops_the_run():
    database = FakeDatabase()
    steps = make_steps()
    database.journal["users"] = (steps[0].digest(), "started")
    database.objects["users"] = RECONCILE_DIFFERENT

    with pytest.raises(DsqlBaselineError, match="differs from the baseline: users"):
        run(database, steps=steps)

    assert database.executed_ddl == []
    assert database.versions == set()


def test_unknown_commit_that_saved_the_ddl_is_reconciled_not_repeated():
    database = FakeDatabase()
    # Transactions: 0 journal table, 1 journal read, 2 journal row, 3 DDL
    database.commit_failures[3] = COMMIT_UNKNOWN_SAVED

    with pytest.raises(DsqlBaselineCommitUnknownError, match="unknown, run again"):
        run(database)

    assert database.executed_ddl == ["CREATE TABLE users"]

    run(database)

    # The table was saved, so the second run only marks it done
    assert database.executed_ddl.count("CREATE TABLE users") == 1
    assert journal_states(database)["users"] == "done"
    assert database.versions == {1, 2, 3}


def test_unknown_commit_that_lost_the_ddl_runs_it_again_on_the_next_run():
    database = FakeDatabase()
    database.commit_failures[3] = COMMIT_UNKNOWN_LOST

    with pytest.raises(DsqlBaselineCommitUnknownError):
        run(database)

    run(database)

    assert database.executed_ddl.count("CREATE TABLE users") == 2
    assert journal_states(database)["users"] == "done"


def test_a_conflict_at_commit_is_a_rollback_and_is_not_retried_in_the_run():
    database = FakeDatabase()
    database.commit_failures[3] = COMMIT_CONFLICT

    with pytest.raises(DsqlBaselineError, match="rolled back, run again: users") as caught:
        run(database)

    assert not isinstance(caught.value, DsqlBaselineCommitUnknownError)
    # Sent once: the runner never retries by itself
    assert database.executed_ddl == ["CREATE TABLE users"]


def test_an_unknown_commit_of_the_done_mark_is_reconciled():
    database = FakeDatabase()
    # Transactions: 3 DDL, 4 reconcile, 5 done mark of users
    database.commit_failures[5] = COMMIT_UNKNOWN_SAVED

    with pytest.raises(DsqlBaselineCommitUnknownError):
        run(database)

    assert journal_states(database)["users"] == "done"
    run(database)
    assert database.executed_ddl.count("CREATE TABLE users") == 1


def test_a_failed_statement_reports_only_its_step_and_sqlstate():
    database = FakeDatabase()
    database.statement_failures["CREATE TABLE clients"] = psycopg.errors.InsufficientPrivilege(
        "permission denied for secret_schema"
    )

    with pytest.raises(DsqlBaselineError) as caught:
        run(database)

    message = str(caught.value)
    assert message == "a baseline step failed: clients (sqlstate 42501)"
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    assert journal_states(database) == {"users": "done", "clients": "started"}
    assert database.versions == set()


def test_a_concurrent_runner_that_journaled_first_stops_this_one():
    database = FakeDatabase()
    steps = make_steps()

    class OtherRunnerFirst(FakeConnection):
        # The other runner commits the journal row of users between this
        # runner's journal read and its own insert.
        def commit(self):
            FakeConnection.commit(self)
            # Transaction 1 is this runner's journal read
            if len(self.transactions) == 2:
                database.journal["users"] = (steps[0].digest(), "started")

    connection = OtherRunnerFirst(database)

    with pytest.raises(DsqlBaselineError, match="sqlstate 23505"):
        run_dsql_baseline(connection, steps, Validator(), HEAD_VERSION)

    assert database.executed_ddl == []


# Asynchronous indexes


def test_a_failed_async_index_build_stops_before_done():
    database = FakeDatabase()
    database.job_result = False

    with pytest.raises(DsqlBaselineError, match="did not succeed: idx_clients_hex"):
        run(database)

    assert journal_states(database)["idx_clients_hex"] == "started"
    assert database.versions == set()


def test_an_async_index_step_without_a_job_id_is_rolled_back():
    database = FakeDatabase()
    database.job_id = None

    with pytest.raises(DsqlBaselineError, match="no job id: idx_clients_hex"):
        run(database)

    assert "idx_clients_hex" not in database.objects


def test_an_invalid_index_after_its_build_stops_the_run():
    database = FakeDatabase()
    steps = make_steps()

    class InvalidIndex:
        def __call__(self, cursor):
            if "idx_clients_hex" in cursor.database.objects:
                return RECONCILE_DIFFERENT
            return RECONCILE_ABSENT

    steps[2] = BaselineStep(
        name="idx_clients_hex",
        statement="CREATE UNIQUE INDEX ASYNC idx_clients_hex",
        reconcile=InvalidIndex(),
        async_index=True,
    )

    with pytest.raises(DsqlBaselineError, match="differs from the baseline: idx_clients_hex"):
        run(database, steps=steps)

    assert journal_states(database)["idx_clients_hex"] == "started"


# Validation and history


@pytest.mark.parametrize("result", [False, None, "yes", 1])
def test_the_head_version_is_recorded_only_after_validation_passes(result):
    database = FakeDatabase()

    with pytest.raises(DsqlBaselineError, match="validation did not pass"):
        run(database, validate=Validator(result))

    assert database.versions == set()


def test_a_validator_error_stops_the_run_without_history():
    database = FakeDatabase()

    class FailingValidator:
        def __call__(self, cursor):
            raise RuntimeError("privilege matrix differs")

    with pytest.raises(RuntimeError, match="privilege matrix differs"):
        run(database, validate=FailingValidator())

    assert database.versions == set()


def test_another_recorded_history_is_refused():
    database = FakeDatabase()
    database.versions = {1, 2}

    with pytest.raises(DsqlBaselineError, match="another history"):
        run(database)

    assert database.versions == {1, 2}


@pytest.mark.parametrize("head_version", [0, -1, 1001, "3", 3.0, True])
def test_an_invalid_head_version_is_refused(head_version):
    database = FakeDatabase()

    with pytest.raises(DsqlBaselineError, match="head version"):
        run(database, head_version=head_version)

    assert database.executed_ddl == []


# Input checks


def test_autocommit_and_an_open_transaction_are_refused():
    database = FakeDatabase()
    connection = FakeConnection(database)
    connection.autocommit = True

    with pytest.raises(DsqlBaselineError, match="autocommit off"):
        run_dsql_baseline(connection, make_steps(), Validator(), HEAD_VERSION)

    connection.autocommit = False
    connection.info.transaction_status = pq.TransactionStatus.INTRANS

    with pytest.raises(DsqlBaselineError, match="open transaction"):
        run_dsql_baseline(connection, make_steps(), Validator(), HEAD_VERSION)

    assert connection.transactions == []


@pytest.mark.parametrize(
    "steps",
    [
        [],
        None,
        [make_step("users"), make_step("users")],
        [make_step("journal")],
        [make_step("Users")],
        [make_step("users-table")],
        [make_step("a" * 101)],
        [BaselineStep(name="users", statement="  ", reconcile=ObjectReconciler("users"))],
        [BaselineStep(name="users", statement="CREATE TABLE users", reconcile=None)],
        ["CREATE TABLE users"],
    ],
)
def test_invalid_steps_are_refused_before_any_statement(steps):
    database = FakeDatabase()
    connection = FakeConnection(database)

    with pytest.raises(DsqlBaselineError):
        run_dsql_baseline(connection, steps, Validator(), HEAD_VERSION)

    assert connection.transactions == []


# Catalog reconcilers


class CatalogCursor:
    def __init__(self, rows):
        self.rows = rows
        self.parameters = None

    def execute(self, query, parameters=()):
        self.parameters = parameters

    def fetchall(self):
        return self.rows


TABLE_COLUMNS = (("id", "bigint", True), ("name", "character varying(100)", True))


def test_table_reconciler_results():
    reconcile = make_table_reconciler("clients", TABLE_COLUMNS)

    cursor = CatalogCursor([])
    assert reconcile(cursor) == RECONCILE_ABSENT
    assert cursor.parameters == ("clients",)

    exact = [("id", "bigint", True), ("name", "character varying(100)", True)]
    assert reconcile(CatalogCursor(exact)) == RECONCILE_PRESENT

    other_type = [("id", "integer", True), ("name", "character varying(100)", True)]
    assert reconcile(CatalogCursor(other_type)) == RECONCILE_DIFFERENT

    nullable = [("id", "bigint", True), ("name", "character varying(100)", False)]
    assert reconcile(CatalogCursor(nullable)) == RECONCILE_DIFFERENT

    extra = exact + [("extra", "text", False)]
    assert reconcile(CatalogCursor(extra)) == RECONCILE_DIFFERENT


def test_index_reconciler_never_reports_an_invalid_index_as_absent():
    reconcile = make_index_reconciler("idx_clients_hex", "clients", True)

    assert reconcile(CatalogCursor([])) == RECONCILE_ABSENT
    assert reconcile(CatalogCursor([("clients", True, True, True)])) == RECONCILE_PRESENT
    assert reconcile(CatalogCursor([("clients", True, False, True)])) == RECONCILE_DIFFERENT
    assert reconcile(CatalogCursor([("clients", True, True, False)])) == RECONCILE_DIFFERENT
    assert reconcile(CatalogCursor([("clients", False, True, True)])) == RECONCILE_DIFFERENT
    assert reconcile(CatalogCursor([("visits", True, True, True)])) == RECONCILE_DIFFERENT


# The PostgreSQL migrations never run on Aurora DSQL


@pytest.mark.parametrize(
    "host",
    [
        "abcdefghijklmnopqrstuvwxyz.dsql.eu-north-1.on.aws",
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ.DSQL.EU-NORTH-1.ON.AWS.",
        "vpce-0123.dsql-fnh4.eu-north-1.vpce.amazonaws.com",
    ],
)
def test_postgres_migrations_refuse_an_aurora_dsql_host(host):
    connection = FakeConnection(FakeDatabase())
    connection.info.host = host

    with pytest.raises(RuntimeError, match="never run on Aurora DSQL"):
        postgres_migrate.apply_migrations(connection)

    assert connection.transactions == []
    assert connection.rollbacks == 0


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "/var/run/postgresql", "db.internal", "", None])
def test_postgres_hosts_are_not_taken_for_aurora_dsql(host):
    assert postgres_migrate.is_dsql_host(host) is False


# ACL reconcilers (security layer condition B2)

OWNER_ONLY = frozenset(["carelog_owner=arwdDxt/carelog_owner"])
WITH_APP = frozenset(["carelog_owner=arwdDxt/carelog_owner", "carelog_app=r/carelog_owner"])


def test_acl_reconciler_reads_the_exact_acl():
    reconcile = make_acl_reconciler("table", "clients", OWNER_ONLY, WITH_APP)

    assert reconcile(CatalogCursor([(sorted(WITH_APP),)])) == RECONCILE_PRESENT
    assert reconcile(CatalogCursor([(sorted(OWNER_ONLY),)])) == RECONCILE_ABSENT
    # One privilege more than the step gives is not accepted
    wider = sorted(WITH_APP) + ["carelog_app=w/carelog_owner"]
    assert reconcile(CatalogCursor([(wider,)])) == RECONCILE_DIFFERENT
    # A missing object, or a NULL ACL that is neither state
    assert reconcile(CatalogCursor([])) == RECONCILE_DIFFERENT
    assert reconcile(CatalogCursor([(None,)])) == RECONCILE_DIFFERENT


def test_column_acl_reconciler_reads_the_column_acl():
    # F36: auth_maintenance may read step_up_proofs.session_id only
    before = frozenset()
    after = frozenset(["carelog_auth_maintenance=r/carelog_owner"])
    reconcile = make_column_acl_reconciler("step_up_proofs", "session_id", before, after)
    cursor = CatalogCursor([(None,)])

    assert reconcile(cursor) == RECONCILE_ABSENT
    assert cursor.parameters == ("step_up_proofs", "session_id")
    assert reconcile(CatalogCursor([(sorted(after),)])) == RECONCILE_PRESENT
    wider = ["carelog_auth_maintenance=rw/carelog_owner"]
    assert reconcile(CatalogCursor([(wider,)])) == RECONCILE_DIFFERENT
    # A missing column or table
    assert reconcile(CatalogCursor([])) == RECONCILE_DIFFERENT

    with pytest.raises(DsqlBaselineError, match="ACL reconcile"):
        make_column_acl_reconciler("step_up_proofs", "", before, after)


def test_default_acl_reconciler_revoke_from_public_first_step():
    # ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC: no
    # entry before, an owner-only entry after
    after = frozenset(["carelog_owner=X/carelog_owner"])
    reconcile = make_default_acl_reconciler("carelog_owner", "f", frozenset(), after)
    cursor = CatalogCursor([])

    assert reconcile(cursor) == RECONCILE_ABSENT
    assert cursor.parameters == ("carelog_owner", "f")
    assert reconcile(CatalogCursor([(sorted(after),)])) == RECONCILE_PRESENT
    assert reconcile(CatalogCursor([(["=X/carelog_owner"],)])) == RECONCILE_DIFFERENT


class PrivilegeCursor:
    def __init__(self, allowed, probe_memberships=0):
        self.allowed = allowed
        self.probe_memberships = probe_memberships
        self.result = None

    def execute(self, query, parameters=()):
        if query == dsql_baseline.PROBE_MEMBERSHIP_QUERY:
            self.result = [(self.probe_memberships,)]
            return
        self.result = [(parameters[0] in self.allowed,)]

    def fetchall(self):
        return self.result


def test_function_privilege_reconciler_checks_every_role_and_public():
    roles = ("carelog_activation", "carelog_app", "carelog_public_probe")
    reconcile = make_function_privilege_reconciler(
        "carelog_definer.redeem_invitation(bytea)",
        roles,
        "carelog_public_probe",
        frozenset(),
        frozenset(["carelog_activation"]),
    )

    assert reconcile(PrivilegeCursor(set())) == RECONCILE_ABSENT
    assert reconcile(PrivilegeCursor({"carelog_activation"})) == RECONCILE_PRESENT
    # PUBLIC still holds EXECUTE: every role can run it
    assert reconcile(PrivilegeCursor(set(roles))) == RECONCILE_DIFFERENT
    # A probe role with a membership could inherit EXECUTE: never trusted
    assert reconcile(PrivilegeCursor({"carelog_activation"}, 1)) == RECONCILE_DIFFERENT


@pytest.mark.parametrize(
    "arguments",
    [
        ("view", "clients", OWNER_ONLY, WITH_APP),
        ("table", "", OWNER_ONLY, WITH_APP),
        ("table", "clients", OWNER_ONLY, OWNER_ONLY),
        ("table", "clients", set(OWNER_ONLY), WITH_APP),
        ("table", "clients", OWNER_ONLY, frozenset([""])),
    ],
)
def test_acl_reconciler_refuses_invalid_arguments(arguments):
    with pytest.raises(DsqlBaselineError, match="ACL reconcile"):
        make_acl_reconciler(*arguments)


@pytest.mark.parametrize(
    "roles, probe, after",
    [
        (("carelog_app", "probe"), "probe", frozenset(["carelog_activation"])),
        (("carelog_app",), "probe", frozenset(["carelog_app"])),
        (("carelog_app", "probe"), "probe", frozenset(["probe"])),
    ],
)
def test_function_privilege_reconciler_refuses_invalid_roles(roles, probe, after):
    # Every named role must be checked, and the probe role is never allowed
    with pytest.raises(DsqlBaselineError, match="ACL reconcile"):
        make_function_privilege_reconciler("f(bigint)", roles, probe, frozenset(), after)


# The runner grants nothing (security layer condition B4)


class StatementRecorder(FakeConnection):
    def __init__(self, database):
        FakeConnection.__init__(self, database)
        self.sent = []

    def cursor(self):
        cursor = FakeCursor(self)
        sent = self.sent
        original = cursor.execute

        def record(query, parameters=()):
            sent.append(query)
            return original(query, parameters)

        cursor.execute = record
        return cursor


def test_the_runner_itself_never_grants_or_revokes_a_privilege():
    database = FakeDatabase()
    connection = StatementRecorder(database)

    run_dsql_baseline(connection, make_steps(), Validator(), HEAD_VERSION)

    for query in connection.sent:
        words = query.upper().split()
        assert "GRANT" not in words
        assert "REVOKE" not in words
        assert "OWNER" not in words
    assert "GRANT" not in dsql_baseline.CREATE_JOURNAL_STATEMENT.upper()


@pytest.mark.parametrize("digests", [("x" * 64,), ("a" * 64, "a" * 64)])
def test_read_journal_rejects_non_hex_and_duplicate_rows(digests):
    class Cursor:
        def execute(self, query):
            assert query == dsql_baseline.SELECT_JOURNAL_STATEMENT

        def fetchall(self):
            rows = []
            for digest in digests:
                rows.append(("table_users", digest, "done"))
            return rows

    with pytest.raises(DsqlBaselineError):
        dsql_baseline.read_journal(Cursor())
