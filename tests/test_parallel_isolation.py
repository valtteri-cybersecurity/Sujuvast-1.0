import os
import threading
from pathlib import Path
from secrets import token_hex

import psycopg
import pytest
from psycopg import sql

from tests.conftest import (
    LEFTOVER_AUDIT_NODE_IDS,
    create_test_database,
    pytest_collection_modifyitems,
    refuse_test_server,
)
from tests.database_safety import (
    TEST_DATABASE_PREFIX,
    TEST_SERVER_MARKER,
    collect_server_state,
    find_server_problems,
)
from tests.lifecycle_attack_support import wait_for_lock_waiters
from tests.postgres_helpers import (
    insert_organization,
    start_in_thread,
    wait_until_waiting_for_lock,
)


# Rules that keep a parallel run (pytest -n N, pytest-xdist) safe. All workers
# use one PostgreSQL test server. This is safe because every resource a test
# touches is either private to its worker or private to its own database:
#
# - every test database and every template database has a random name, and
#   every worker builds its own template (session fixtures run once per
#   worker);
# - every login or owner role of a test has a random name; the fixed
#   production names (carelog_app, carelog_migrator, carelog_activation_definer)
#   are only used in tests with fakes or monkeypatched connections;
# - the helpers that wait for a lock look only at their own database;
# - no test changes a setting of the whole server;
# - temporary files live in the private directory of the worker, and the one
#   test server socket uses a port that the operating system picks.
#
# The tests below check these rules. The static scans catch the common
# literal forms of a violation (a tripwire, not a proof): SQL that is built
# at run time, for example an ALTER ROLE of the shared test account formatted
# from the settings, is not found by them.

THIS_FILE = Path(__file__).resolve()
TESTS_DIRECTORY = THIS_FILE.parent
REPOSITORY_DIRECTORY = TESTS_DIRECTORY.parent

# How many characters after the name of a catalogue view must show the scope
SCOPE_WINDOW = 250

# Statements that change the whole server or end other sessions. No test may
# contain them: another worker's databases and sessions would be affected.
# The shared databases postgres and template1 and the shared test account
# (postgres, or whoever runs the session) are used by every worker.
SERVER_WIDE_FRAGMENTS = (
    "ALTER SYSTEM",
    "PG_RELOAD_CONF",
    "PG_TERMINATE_BACKEND",
    "PG_CANCEL_BACKEND",
    "CREATE TABLESPACE",
    "ON PARAMETER",
    "CREATE ROLE CARELOG_",
    "DROP ROLE CARELOG_",
    "CREATE USER CARELOG_",
    "ALTER DATABASE POSTGRES",
    'ALTER DATABASE "POSTGRES"',
    "ALTER DATABASE TEMPLATE1",
    'ALTER DATABASE "TEMPLATE1"',
    "ALTER ROLE POSTGRES",
    'ALTER ROLE "POSTGRES"',
    "ALTER USER POSTGRES",
    'ALTER USER "POSTGRES"',
    "ALTER ROLE CURRENT_USER",
    "ALTER ROLE SESSION_USER",
    "ALTER USER CURRENT_USER",
    "ALTER USER SESSION_USER",
)

# The only exemptions from SERVER_WIDE_FRAGMENTS, as file name relative to the
# repository root -> the exact fragments that file may contain. Every other
# fragment still applies to that file, and these fragments still apply to every
# other file.
# tests/test_credential_compromise_attacks.py (SEC-V1-04D-R4):
# - PG_TERMINATE_BACKEND: it signals only a session of its own admin connection
#   and of its own random roles, from a role that must be refused (and the
#   fake connection of a unit test names the function);
# - ON PARAMETER: the committed grant is for a custom parameter name that is
#   unique to the test and for its own random role only, and is revoked in a
#   finally block; the PUBLIC grant is made in a transaction that is rolled back.
SERVER_WIDE_EXEMPT_FRAGMENTS_BY_FILE = {
    "tests/test_credential_compromise_attacks.py": ("PG_TERMINATE_BACKEND", "ON PARAMETER"),
}

# Only the fixtures of tests/conftest.py may create and drop whole databases,
# and they only touch the random names of their own worker.
# (A bare "CREATE DATABASE" would also match the words "create database
# objects" of the permission tests.)
DATABASE_STATEMENT_FRAGMENTS = (
    "DROP DATABASE",
    'CREATE DATABASE "',
    "CREATE DATABASE {",
    "CREATE DATABASE %",
)

DATABASE_STATEMENT_EXEMPT_FILES = ("tests/conftest.py",)

# The disposable marker of the test server is a comment on its postgres
# database. Changing it would affect the server check of every worker. Only
# tests/database_safety.py names the statement, in its instructions.
MARKER_TAMPERING_FRAGMENTS = ("COMMENT ON DATABASE",)

MARKER_TAMPERING_EXEMPT_FILES = ("tests/database_safety.py",)

# A role or database identifier with a fixed CareLog name would be shared by
# all workers. Test roles and databases always start with carelog_test_ and
# end with a random part.
FIXED_IDENTIFIER_NEEDLES = (
    'IDENTIFIER("CARELOG_',
    "IDENTIFIER('CARELOG_",
    'IDENTIFIER(F"CARELOG_',
    "IDENTIFIER(F'CARELOG_",
)

ALLOWED_IDENTIFIER_PREFIX = "TEST_"

# Built from two parts, so that the marker tripwire below does not find its
# own needle in this file.
LEFTOVER_AUDIT_MARKER = "leftover" + "_audit"
LEFTOVER_AUDIT_TEST = "test_no_test_databases_or_accounts_are_left_on_the_server"
LEFTOVER_AUDIT_DECORATED_TEST = (
    "@pytest.mark." + LEFTOVER_AUDIT_MARKER + "\ndef " + LEFTOVER_AUDIT_TEST + "("
)

# The most connections one worker has open at the same moment: the 16 threads
# of the rate limit race tests plus the connections of the fixtures, with a
# margin. N workers need N times this from max_connections.
WORKER_PEAK_CONNECTIONS = 24

CONCURRENT_COPIES = 4


def relative_name(path):
    # The path relative to the repository root, for example tests/conftest.py
    return path.resolve().relative_to(REPOSITORY_DIRECTORY).as_posix()


def read_all_test_sources():
    sources = []

    for path in sorted(TESTS_DIRECTORY.rglob("*.py")):
        sources.append((path, path.read_text(encoding="utf-8")))

    return sources


def read_test_sources():
    # Every test source except this file, which names the fragments itself
    sources = []

    for path, source in read_all_test_sources():
        if path.resolve() == THIS_FILE:
            continue
        sources.append((path, source))

    return sources


def find_fragments(source, fragments):
    # Returns (fragment, line number) for every use of a fragment
    found = []
    upper_source = source.upper()

    for fragment in fragments:
        start = 0
        while True:
            index = upper_source.find(fragment, start)
            if index < 0:
                break
            found.append((fragment, source.count("\n", 0, index) + 1))
            start = index + len(fragment)

    return found


def find_server_wide_problems(file_name, source):
    # The fragments of SERVER_WIDE_FRAGMENTS in a source, except the exact
    # fragments that SERVER_WIDE_EXEMPT_FRAGMENTS_BY_FILE grants to this file
    exempt = SERVER_WIDE_EXEMPT_FRAGMENTS_BY_FILE.get(file_name, ())
    found = []

    for fragment, line in find_fragments(source, SERVER_WIDE_FRAGMENTS):
        if fragment in exempt:
            continue
        found.append((fragment, line))

    return found


def find_unscoped_catalog_queries(source, view, required_fragment):
    # Returns the line number of every query on a catalogue view that does not
    # show its scope shortly after the name of the view.
    found = []
    upper_source = source.upper()
    required = required_fragment.upper()

    for keyword in ("FROM ", "JOIN "):
        needle = keyword + view.upper()
        start = 0
        while True:
            index = upper_source.find(needle, start)
            if index < 0:
                break
            window = upper_source[index : index + SCOPE_WINDOW]
            if required not in window:
                found.append(source.count("\n", 0, index) + 1)
            start = index + len(needle)

    return found


def find_fixed_identifiers(source):
    # Returns the line number of every literal sql.Identifier("carelog_...")
    # whose name does not continue with test_.
    found = []
    upper_source = source.upper()

    for needle in FIXED_IDENTIFIER_NEEDLES:
        start = 0
        while True:
            index = upper_source.find(needle, start)
            if index < 0:
                break
            name_start = index + len(needle)
            if not upper_source.startswith(ALLOWED_IDENTIFIER_PREFIX, name_start):
                found.append(source.count("\n", 0, index) + 1)
            start = name_start

    return found


def find_leftover_audit_marker_problems(sources):
    # sources holds (name relative to the repository root, source text). The
    # marker deselects a test from every default run, so it may appear only
    # in tests/conftest.py and once, as the decorator of the audit, here.
    problems = []
    marker_use = "mark." + LEFTOVER_AUDIT_MARKER

    for name, source in sources:
        if name == "tests/conftest.py":
            continue

        if name != "tests/test_parallel_isolation.py":
            if LEFTOVER_AUDIT_MARKER in source:
                problems.append(f"{name} names the {LEFTOVER_AUDIT_MARKER} marker")
            continue

        if source.count(marker_use) != 1:
            problems.append(f"{name} uses the marker {source.count(marker_use)} times")

        if source.count(LEFTOVER_AUDIT_DECORATED_TEST) != 1:
            problems.append(f"{name} does not decorate only {LEFTOVER_AUDIT_TEST}")

        line_number = 0
        for line in source.split("\n"):
            line_number = line_number + 1
            if "pytestmark" in line and LEFTOVER_AUDIT_MARKER in line:
                problems.append(f"{name}:{line_number} pytestmark with the marker")

    return problems


# STATIC RULES FOR ALL TEST SOURCES


def test_no_test_changes_a_setting_of_the_whole_server():
    problems = []

    for path, source in read_test_sources():
        for fragment, line in find_server_wide_problems(relative_name(path), source):
            problems.append(f"{relative_name(path)}:{line} {fragment}")

    assert problems == []


def test_only_conftest_creates_and_drops_databases():
    problems = []

    for path, source in read_test_sources():
        # Only the exact file tests/conftest.py, not any conftest.py
        if relative_name(path) in DATABASE_STATEMENT_EXEMPT_FILES:
            continue
        for fragment, line in find_fragments(source, DATABASE_STATEMENT_FRAGMENTS):
            problems.append(f"{relative_name(path)}:{line} {fragment}")

    assert problems == []


def test_no_test_changes_the_disposable_marker_of_the_server():
    problems = []

    for path, source in read_test_sources():
        if relative_name(path) in MARKER_TAMPERING_EXEMPT_FILES:
            continue
        for fragment, line in find_fragments(source, MARKER_TAMPERING_FRAGMENTS):
            problems.append(f"{relative_name(path)}:{line} {fragment}")

    assert problems == []


def test_no_test_uses_a_fixed_carelog_role_or_database_identifier():
    problems = []

    for path, source in read_test_sources():
        for line in find_fixed_identifiers(source):
            problems.append(f"{relative_name(path)}:{line} fixed carelog_ identifier")

    assert problems == []


def test_the_leftover_audit_marker_is_used_only_on_the_audit():
    # The marker removes a test from every default run and from CI. A static
    # check of the sources, in addition to the collection check of
    # tests/conftest.py, which stops a run with a misplaced marker.
    assert LEFTOVER_AUDIT_NODE_IDS == (
        "tests/test_parallel_isolation.py::" + LEFTOVER_AUDIT_TEST,
    )

    sources = []
    for path, source in read_all_test_sources():
        sources.append((relative_name(path), source))

    assert find_leftover_audit_marker_problems(sources) == []


def test_every_session_and_lock_query_stays_in_its_own_database_or_backend():
    problems = []

    # This file is scanned as well: its own report query must be scoped too.
    for path, source in read_all_test_sources():
        name = relative_name(path)
        for line in find_unscoped_catalog_queries(
            source, "pg_stat_activity", "datname = current_database()"
        ):
            problems.append(f"{name}:{line} pg_stat_activity without the current database")
        for line in find_unscoped_catalog_queries(source, "pg_locks", "pid = "):
            problems.append(f"{name}:{line} pg_locks without a backend")

    assert problems == []


def test_the_static_rules_notice_a_violation():
    # Controls: the scans above must find what they are made to find, or they
    # would pass for every source.
    assert find_fragments("cursor.execute('ALTER SYSTEM SET x = 1')", SERVER_WIDE_FRAGMENTS) == [
        ("ALTER SYSTEM", 1)
    ]
    assert find_fragments("conn.execute('drop database x')", DATABASE_STATEMENT_FRAGMENTS) == [
        ("DROP DATABASE", 1)
    ]
    assert find_fragments("a can create database objects", DATABASE_STATEMENT_FRAGMENTS) == []
    # The exemptions name exact files relative to the repository root
    assert relative_name(TESTS_DIRECTORY / "conftest.py") in DATABASE_STATEMENT_EXEMPT_FILES
    assert relative_name(TESTS_DIRECTORY / "api" / "conftest.py") not in DATABASE_STATEMENT_EXEMPT_FILES
    assert find_fragments(
        "conn.execute('alter database postgres set work_mem = 1')", SERVER_WIDE_FRAGMENTS
    ) == [("ALTER DATABASE POSTGRES", 1)]
    assert find_fragments(
        "x\nconn.execute('ALTER DATABASE template1 SET work_mem = 1')", SERVER_WIDE_FRAGMENTS
    ) == [("ALTER DATABASE TEMPLATE1", 2)]
    assert find_fragments(
        "conn.execute('ALTER ROLE current_user SET work_mem = 1')", SERVER_WIDE_FRAGMENTS
    ) == [("ALTER ROLE CURRENT_USER", 1)]
    assert find_fragments(
        'conn.execute("ALTER USER postgres SET work_mem = 1")', SERVER_WIDE_FRAGMENTS
    ) == [("ALTER USER POSTGRES", 1)]
    # A database of the test itself may still be changed
    assert find_fragments("ALTER DATABASE {} SET search_path = x", SERVER_WIDE_FRAGMENTS) == []
    assert find_fragments(
        "conn.execute(\"comment on database postgres is 'x'\")", MARKER_TAMPERING_FRAGMENTS
    ) == [("COMMENT ON DATABASE", 1)]
    assert find_fixed_identifiers('sql.Identifier("carelog_app")') == [1]
    assert find_fixed_identifiers("x\nsql.Identifier('carelog_migrator')") == [2]
    assert find_fixed_identifiers('Identifier(f"carelog_owner_{suffix}")') == [1]
    assert find_fixed_identifiers('sql.Identifier(f"carelog_test_owner_{token_hex(6)}")') == []
    assert find_fixed_identifiers("sql.Identifier(role_name)") == []
    # The unscoped controls are split, so that the scan of this file itself
    # does not find them.
    unscoped = "x\nSELECT COUNT(*) FROM " + "pg_stat_activity WHERE wait_event_type = 'Lock'"
    scoped = "SELECT COUNT(*) FROM pg_stat_activity WHERE datname = current_database()"
    assert find_unscoped_catalog_queries(unscoped, "pg_stat_activity", "datname = current_database()") == [2]
    assert find_unscoped_catalog_queries(scoped, "pg_stat_activity", "datname = current_database()") == []
    assert find_unscoped_catalog_queries("FROM " + "pg_locks WHERE NOT granted", "pg_locks", "pid = ") == [1]
    assert find_unscoped_catalog_queries("FROM pg_locks WHERE pid = 5", "pg_locks", "pid = ") == []


def test_the_server_wide_exemption_is_one_file_with_two_fragments():
    credential_file = "tests/test_credential_compromise_attacks.py"

    assert SERVER_WIDE_EXEMPT_FRAGMENTS_BY_FILE == {
        credential_file: ("PG_TERMINATE_BACKEND", "ON PARAMETER"),
    }
    for fragment in SERVER_WIDE_EXEMPT_FRAGMENTS_BY_FILE[credential_file]:
        assert fragment in SERVER_WIDE_FRAGMENTS

    signal = "x\nconn.execute('SELECT pg_terminate_backend(5)')"
    grant = "conn.execute('GRANT SET ON PARAMETER work_mem TO x')"
    other = "conn.execute('ALTER SYSTEM SET x = 1')"

    # The exempt file may use exactly its two fragments ...
    assert find_server_wide_problems(credential_file, signal) == []
    assert find_server_wide_problems(credential_file, grant) == []
    # ... but every other fragment still applies to it ...
    assert find_server_wide_problems(credential_file, other) == [("ALTER SYSTEM", 1)]
    # ... and the two fragments are still caught in every other file
    assert find_server_wide_problems("tests/test_other.py", signal) == [
        ("PG_TERMINATE_BACKEND", 2)
    ]
    assert find_server_wide_problems("tests/test_other.py", grant) == [("ON PARAMETER", 1)]
    assert find_server_wide_problems("tests/api/test_credential_compromise_attacks.py", signal) == [
        ("PG_TERMINATE_BACKEND", 2)
    ]


def test_the_marker_tripwire_notices_a_misplaced_leftover_audit_marker():
    marker_use = "@pytest.mark." + LEFTOVER_AUDIT_MARKER
    allowed = marker_use + "\ndef " + LEFTOVER_AUDIT_TEST + "(\n    pass\n"
    conftest = "MARKER = '" + LEFTOVER_AUDIT_MARKER + "'\n"

    assert find_leftover_audit_marker_problems(
        [("tests/conftest.py", conftest), ("tests/test_parallel_isolation.py", allowed)]
    ) == []

    # The marker in any other test file
    other = marker_use + "\ndef test_security_rule():\n    pass\n"
    assert find_leftover_audit_marker_problems([("tests/test_other.py", other)]) == [
        "tests/test_other.py names the " + LEFTOVER_AUDIT_MARKER + " marker"
    ]

    # A second conftest.py is not exempt
    assert find_leftover_audit_marker_problems([("tests/api/conftest.py", conftest)]) == [
        "tests/api/conftest.py names the " + LEFTOVER_AUDIT_MARKER + " marker"
    ]

    # A module-level pytestmark in this file
    module_mark = "pytestmark = pytest.mark." + LEFTOVER_AUDIT_MARKER + "\n" + allowed
    assert find_leftover_audit_marker_problems(
        [("tests/test_parallel_isolation.py", module_mark)]
    ) == [
        "tests/test_parallel_isolation.py uses the marker 2 times",
        "tests/test_parallel_isolation.py:1 pytestmark with the marker",
    ]

    # The marker moved to another test of this file
    moved = marker_use + "\ndef test_security_rule():\n    pass\n"
    assert find_leftover_audit_marker_problems([("tests/test_parallel_isolation.py", moved)]) == [
        "tests/test_parallel_isolation.py does not decorate only " + LEFTOVER_AUDIT_TEST
    ]


class FakeItem:
    # The parts of a pytest item that pytest_collection_modifyitems uses
    def __init__(self, nodeid, path, marked):
        self.nodeid = nodeid
        self.path = path
        self.marked = marked

    def get_closest_marker(self, name):
        if self.marked and name == LEFTOVER_AUDIT_MARKER:
            return name
        return None


class FakeHook:
    def __init__(self):
        self.deselected = []

    def pytest_deselected(self, items):
        for item in items:
            self.deselected.append(item)


class FakeConfig:
    def __init__(self, audit_requested):
        self.audit_requested = audit_requested
        self.hook = FakeHook()

    def getoption(self, name):
        assert name == "audit_test_server_leftovers"
        return self.audit_requested


def test_the_leftover_audit_marker_deselects_only_its_exact_test():
    this_file = REPOSITORY_DIRECTORY / "tests" / "test_parallel_isolation.py"
    other_file = REPOSITORY_DIRECTORY / "tests" / "test_other.py"
    plain = FakeItem("tests/test_other.py::test_security_rule", other_file, False)
    # The rootdir of pytest can be tests/, so the node id has no tests/ part
    audit = FakeItem("test_parallel_isolation.py::" + LEFTOVER_AUDIT_TEST, this_file, True)

    # Without the option the audit is deselected, the other test stays
    config = FakeConfig(False)
    items = [plain, audit]
    pytest_collection_modifyitems(config, items)
    assert items == [plain]
    assert config.hook.deselected == [audit]

    # With the option both run
    config = FakeConfig(True)
    items = [plain, audit]
    pytest_collection_modifyitems(config, items)
    assert items == [plain, audit]
    assert config.hook.deselected == []

    # The marker on any other test stops the collection, with or without the
    # option, instead of deselecting that test.
    misplaced = [
        FakeItem("tests/test_other.py::test_security_rule", other_file, True),
        FakeItem(
            "tests/test_parallel_isolation.py::TestGroup::" + LEFTOVER_AUDIT_TEST,
            this_file,
            True,
        ),
        FakeItem(
            "tests/test_parallel_isolation.py::" + LEFTOVER_AUDIT_TEST,
            other_file,
            True,
        ),
    ]
    for item in misplaced:
        for audit_requested in (False, True):
            config = FakeConfig(audit_requested)
            items = [plain, item]
            with pytest.raises(pytest.UsageError) as error:
                pytest_collection_modifyitems(config, items)
            assert item.nodeid in str(error.value)
            assert items == [plain, item]
            assert config.hook.deselected == []


def test_a_refused_server_stops_with_its_reason_in_both_run_modes(monkeypatch):
    reason = "Refusing to run tests against this PostgreSQL server: example"

    # Sequential run: the whole run ends at once with exit code 1
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
    with pytest.raises(pytest.exit.Exception) as stopped:
        refuse_test_server(reason)
    assert stopped.value.returncode == 1
    assert stopped.value.msg == reason

    # Inside an xdist worker: the fixture fails with the same reason, which
    # the controller shows for every test that needs the server.
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw0")
    with pytest.raises(pytest.fail.Exception) as failed:
        refuse_test_server(reason)
    assert failed.value.msg == reason
    assert failed.value.pytrace is False


# WORKER ENVIRONMENT


def test_temporary_directories_are_private_to_the_worker(tmp_path_factory, tmp_path):
    base = tmp_path_factory.getbasetemp()
    worker = os.environ.get("PYTEST_XDIST_WORKER", "")

    assert tmp_path.is_dir()
    assert base in tmp_path.parents

    if worker:
        # pytest gives every xdist worker its own base directory
        assert "popen-" + worker in base.parts


def test_the_server_has_connection_headroom_for_all_workers(connect_to_test_postgres):
    worker_text = os.environ.get("PYTEST_XDIST_WORKER_COUNT", "1")
    assert worker_text.isdigit()
    workers = int(worker_text)
    assert workers >= 1

    connection = connect_to_test_postgres(autocommit=True)
    with connection:
        maximum = int(connection.execute("SHOW max_connections").fetchone()[0])
        reserved = int(connection.execute("SHOW superuser_reserved_connections").fetchone()[0])

    available = maximum - reserved
    needed = workers * WORKER_PEAK_CONNECTIONS

    # A failure here means: run fewer workers, or ask the owner of the test
    # server to raise max_connections. Not enough connections would otherwise
    # appear as random "too many clients" errors in the busiest tests.
    assert available >= needed, (
        f"{workers} workers may need {needed} connections, but the server allows "
        f"{available} (max_connections {maximum}, reserved {reserved})"
    )


def test_the_size_numbers_for_a_parallel_run_are_reported(
    migrated_template_database, connect_to_test_postgres
):
    # Only reports (use -rP to see it): the test server keeps its data in
    # memory, so every worker holds one template and one test database, and
    # the write-ahead log of all workers shares the same memory.
    connection = connect_to_test_postgres(autocommit=True)
    with connection:
        template_bytes = connection.execute(
            "SELECT pg_database_size(%s)", (migrated_template_database,)
        ).fetchone()[0]
        # The admin connection is to the postgres database, which all workers
        # share, so this counts the fixture connections of every worker there.
        sessions = connection.execute(
            "SELECT COUNT(*) FROM pg_stat_activity WHERE datname = current_database()"
        ).fetchone()[0]
        # Report only, never used for a decision: the backends of the whole
        # server, from pg_stat_database instead of the sessions of others.
        server_backends = connection.execute(
            "SELECT COALESCE(SUM(numbackends), 0) FROM pg_stat_database"
        ).fetchone()[0]
        wal_bytes = "not available"
        try:
            wal_bytes = connection.execute(
                "SELECT COALESCE(SUM(size), 0) FROM pg_ls_waldir()"
            ).fetchone()[0]
        except psycopg.Error:
            pass

    print(
        f"template_database_bytes={template_bytes} wal_directory_bytes={wal_bytes} "
        f"sessions_in_postgres_database={sessions} "
        f"server_wide_backends_report_only={server_backends} "
        f"workers={os.environ.get('PYTEST_XDIST_WORKER_COUNT', '1')}"
    )
    assert template_bytes > 0


# SHARED SERVER BEHAVIOUR


@pytest.fixture
def second_migrated_cursor(connect_to_test_postgres, migrated_template_database):
    # A second, independent test database of this worker. It stands for the
    # database of a test that another worker is running at the same moment.
    yield from create_test_database(connect_to_test_postgres, migrated_template_database)


def test_lock_wait_helpers_count_only_sessions_of_their_own_database(
    migrated_cursor, second_migrated_cursor, connect_to_test_postgres
):
    own_database = migrated_cursor.connection.info.dbname
    other_database = second_migrated_cursor.connection.info.dbname
    assert own_database != other_database
    assert own_database.startswith(TEST_DATABASE_PREFIX)
    assert other_database.startswith(TEST_DATABASE_PREFIX)

    organization_id = insert_organization(second_migrated_cursor, "Other worker")

    holder = connect_to_test_postgres(database=other_database, autocommit=False)
    waiter = connect_to_test_postgres(database=other_database, autocommit=True)
    thread = None

    try:
        holder.execute(
            "UPDATE organizations SET name = 'Held' WHERE id = %s", (organization_id,)
        )
        thread, done, outcome = start_in_thread(
            waiter.execute,
            "UPDATE organizations SET name = 'Waiting for the other worker' WHERE id = %s",
            (organization_id,),
        )

        # The helpers of the other database see the waiting session, so the
        # situation is real.
        wait_until_waiting_for_lock(second_migrated_cursor)
        wait_for_lock_waiters(second_migrated_cursor, 1, "Waiting for the other worker")

        # The helpers of this database do not see it. Their time limit is
        # short, because the correct result is a failure.
        with pytest.raises(pytest.fail.Exception):
            wait_until_waiting_for_lock(migrated_cursor, timeout_seconds=0.5)

        with pytest.raises(pytest.fail.Exception):
            wait_for_lock_waiters(
                migrated_cursor, 1, "Waiting for the other worker", timeout_seconds=0.5
            )
    finally:
        # Ending the first transaction lets the waiting update finish
        holder.rollback()
        if thread is not None:
            thread.join(30)
        holder.close()
        waiter.close()

    assert not thread.is_alive()
    assert "error" not in outcome


def test_other_workers_databases_and_accounts_do_not_disturb_the_server_check(
    second_migrated_cursor, connect_to_test_postgres
):
    # The check of the whole server (tests/database_safety.py) runs once per
    # worker, while other workers have databases and accounts on the server.
    other_database = second_migrated_cursor.connection.info.dbname
    other_role = f"carelog_test_otherworker_{token_hex(6)}"

    admin_connection = connect_to_test_postgres(autocommit=True)

    with admin_connection:
        admin_connection.execute(
            sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(other_role))
        )

        try:
            state = collect_server_state(admin_connection)
        finally:
            admin_connection.execute(
                sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(other_role))
            )

    # The objects of the other worker are really there
    assert other_database in state["databases"]
    assert other_role in state["roles"]
    assert state["marker"] == TEST_SERVER_MARKER

    # ... and the check still passes, for the right reason
    assert find_server_problems(state, None) == []

    # Control: a database that is not a test database is still refused
    refused = dict(state)
    refused["databases"] = list(state["databases"])
    refused["databases"].append("carelog")
    assert find_server_problems(refused, None) == [
        "the server has a non-test database: carelog"
    ]


def copy_database_and_drop_it(connect, template, barrier, outcomes, index):
    # The same code path as the fixtures: create_test_database() creates the
    # database from the template, and closing the generator drops it again.
    try:
        barrier.wait(timeout=30)
        databases = create_test_database(connect, template)
        cursor = next(databases)
        try:
            cursor.execute("SELECT COUNT(*) FROM pg_tables WHERE schemaname = 'public'")
            outcomes[index] = cursor.fetchone()[0]
        finally:
            databases.close()
    except BaseException as error:
        outcomes[index] = error


def test_databases_are_created_and_dropped_concurrently_from_their_templates(
    connect_to_test_postgres, migrated_template_database
):
    # Workers create databases from template1 (empty databases) and each from
    # its own template at the same moment. Both must work without a lock
    # error. Here the same template is even copied several times at once.
    barrier = threading.Barrier(CONCURRENT_COPIES * 2, timeout=30)
    outcomes = {}
    threads = []

    for index in range(CONCURRENT_COPIES):
        threads.append(
            threading.Thread(
                target=copy_database_and_drop_it,
                args=(connect_to_test_postgres, None, barrier, outcomes, index),
            )
        )
        threads.append(
            threading.Thread(
                target=copy_database_and_drop_it,
                args=(
                    connect_to_test_postgres,
                    migrated_template_database,
                    barrier,
                    outcomes,
                    CONCURRENT_COPIES + index,
                ),
            )
        )

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join(120)
        assert not thread.is_alive()

    for index in range(CONCURRENT_COPIES):
        assert outcomes[index] == 0, repr(outcomes[index])
        migrated_tables = outcomes[CONCURRENT_COPIES + index]
        assert isinstance(migrated_tables, int), repr(migrated_tables)
        assert migrated_tables > 0


def grant_and_drop_member_role(connect, owner, barrier, outcomes, index):
    # What the fixtures do on the shared server: create a random role and make
    # the shared test account a member of it, at the same moment as the other
    # workers do the same with their own random roles.
    role = f"carelog_test_parallelrole_{token_hex(6)}"
    admin_connection = None
    created = False

    try:
        barrier.wait(timeout=30)
        admin_connection = connect(autocommit=True)
        admin_connection.execute(
            sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(role))
        )
        created = True
        admin_connection.execute(
            sql.SQL("GRANT {} TO {} WITH INHERIT TRUE, SET TRUE").format(
                sql.Identifier(role), sql.Identifier(owner)
            )
        )
        outcomes[index] = "granted"
    except BaseException as error:
        outcomes[index] = error
    finally:
        if admin_connection is not None:
            if created:
                try:
                    admin_connection.execute(
                        sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role))
                    )
                except psycopg.Error as error:
                    outcomes[index] = error
            admin_connection.close()


def test_roles_are_created_granted_and_dropped_concurrently(
    connect_to_test_postgres, test_server_settings
):
    owner = test_server_settings["user"]
    barrier = threading.Barrier(CONCURRENT_COPIES, timeout=30)
    outcomes = {}
    threads = []

    for index in range(CONCURRENT_COPIES):
        threads.append(
            threading.Thread(
                target=grant_and_drop_member_role,
                args=(connect_to_test_postgres, owner, barrier, outcomes, index),
            )
        )

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join(60)
        assert not thread.is_alive()

    for index in range(CONCURRENT_COPIES):
        assert outcomes[index] == "granted", repr(outcomes[index])


# AUDIT AFTER A RUN (only with --audit-test-server-leftovers)


def find_leftovers(state, own_databases):
    # Returns the test databases and test accounts on the server that do not
    # belong to the session that is still running. own_databases holds exact
    # names only, so every other carelog_test_* name is still reported.
    leftover_databases = []
    for database in state["databases"]:
        if not database.startswith(TEST_DATABASE_PREFIX):
            continue
        if database in own_databases:
            continue
        leftover_databases.append(database)

    leftover_roles = []
    for role in state["roles"]:
        if role.startswith(TEST_DATABASE_PREFIX):
            leftover_roles.append(role)

    return leftover_databases, leftover_roles


def describe_leftovers(leftover_databases, leftover_roles):
    # Both lists are always reported, so a database failure never hides the
    # result of the account check.
    return (
        f"{len(leftover_databases)} test databases are left: {sorted(leftover_databases)}; "
        f"{len(leftover_roles)} test accounts are left: {sorted(leftover_roles)}"
    )


def test_the_leftover_audit_excludes_only_the_exact_names_of_its_own_session():
    # Control without a server: only the exact name of the own template is
    # excluded. Another template, a test database and a test account of an
    # earlier run are still leftovers.
    own_template = "carelog_test_template_" + "a" * 32
    old_template = "carelog_test_template_" + "b" * 32
    old_database = "carelog_test_" + "c" * 32
    old_role = "carelog_test_owner_" + "d" * 12
    state = {
        "databases": ["postgres", "template0", "template1", own_template, old_template, old_database],
        "roles": ["postgres", "pg_monitor", old_role],
    }

    leftover_databases, leftover_roles = find_leftovers(state, [own_template])

    assert leftover_databases == [old_template, old_database]
    assert leftover_roles == [old_role]

    # Without the exclusion the own template would be reported as well
    leftover_databases, leftover_roles = find_leftovers(state, [])
    assert leftover_databases == [own_template, old_template, old_database]

    message = describe_leftovers([old_database], [])
    assert "1 test databases are left" in message
    assert "0 test accounts are left" in message


@pytest.mark.leftover_audit
def test_no_test_databases_or_accounts_are_left_on_the_server(
    connect_to_test_postgres, migrated_template_database
):
    # Run it alone, as its own sequential command, after a (parallel) run:
    # pytest tests/test_parallel_isolation.py --audit-test-server-leftovers
    # While other workers run, their databases and accounts are not leftovers.
    if os.environ.get("PYTEST_XDIST_WORKER"):
        pytest.fail(
            "The audit must run alone in a sequential run, without -n: other "
            "workers' databases and accounts would look like leftovers"
        )

    # The template database of this session is not a leftover: the session
    # fixture drops it only when the session ends, after this test. Other
    # tests of the same run usually have created it already, so it is
    # excluded by its exact name, which this test gets from the fixture.
    # This test requests no per-test database of its own.
    own_databases = [migrated_template_database]
    problems = []

    # Negative control: a genuine extra test database and test account must
    # still be reported, even with the exclusion above. Both are removed
    # before the real audit, also when something fails.
    control_role = f"carelog_test_auditcontrol_{token_hex(6)}"
    control_database = None
    control_state = None
    control_databases = create_test_database(connect_to_test_postgres)

    try:
        control_cursor = next(control_databases)
        control_database = control_cursor.connection.info.dbname
        control_connection = connect_to_test_postgres(autocommit=True)

        with control_connection:
            control_connection.execute(
                sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(control_role))
            )
            try:
                control_state = collect_server_state(control_connection)
            finally:
                control_connection.execute(
                    sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(control_role))
                )
    finally:
        # Closing the generator drops the control database
        control_databases.close()

    control_found_databases, control_found_roles = find_leftovers(control_state, own_databases)

    if control_database not in control_found_databases:
        problems.append(f"the audit missed the control database {control_database}")

    if control_role not in control_found_roles:
        problems.append(f"the audit missed the control account {control_role}")

    # The real audit, after the control objects are gone
    admin_connection = connect_to_test_postgres(autocommit=True)

    with admin_connection:
        state = collect_server_state(admin_connection)

    leftover_databases, leftover_roles = find_leftovers(state, own_databases)

    if leftover_databases or leftover_roles:
        problems.append(describe_leftovers(leftover_databases, leftover_roles))

    assert problems == [], "; ".join(problems)
