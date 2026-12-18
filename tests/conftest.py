import os
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest

from carelog.database import postgres_connection, postgres_migrate, postgres_permissions
from tests.database_safety import (
    DatabaseConnectionBlocked,
    HiddenPassword,
    UnsafeTestServerError,
    read_application_target,
    read_test_server_settings,
    verify_test_server,
)
from tests.postgres_helpers import insert_test_users

# The runtime mode is mandatory. The test process runs in development mode
# unless the environment already names a mode. Individual tests override it.
os.environ.setdefault("CARELOG_ENV", "development")

# The customer profile policy is mandatory too. The services of the business
# profile are allowed only under the development policy. The tests of the
# production refusal set the production policy themselves.
os.environ.setdefault("CARELOG_CUSTOMER_PROFILE_POLICY", "development")


# PostgreSQL fixtures. Every test gets its own temporary database named
# carelog_test_*, which is dropped after the test. Use a separate,
# disposable PostgreSQL server for these tests.
#
# - postgres_cursor: an empty database, for the migration tests that
#   build older schema versions themselves.
# - migrated_cursor: the full current schema, for everything else. All
#   migrations are run once per test session into a template database,
#   and every test gets its own copy of it.
#
# Parallel runs (pytest -n N, pytest-xdist) share one test server. Every
# worker is a separate process with its own session fixtures, so it has its
# own template database, and every name below is random, so no database or
# account is ever shared. tests/test_parallel_isolation.py checks the rules
# that keep this true.


# Connection guard. While the tests run, every way to open a Psycopg
# connection is replaced with a function that refuses. Only the fixtures
# below use the real function, and only after verify_test_server() has
# accepted the server. So a test whose mock of get_postgres_connection
# fails, or that forgets to mock it, can never reach the real database.
#
# The real function is saved here, when conftest.py is imported and
# before the guard is installed in pytest_configure(). Only the
# fixtures of this file may use it.
REAL_PSYCOPG_CONNECT = psycopg.Connection.connect

connection_guard = pytest.MonkeyPatch()


def connection_not_allowed(*args, **kwargs):
    raise DatabaseConnectionBlocked(
        "Database connection blocked in tests. Use the PostgreSQL test "
        "fixtures, which connect only to a verified disposable test server."
    )


def classmethod_connection_not_allowed(cls, *args, **kwargs):
    connection_not_allowed()


LEFTOVER_AUDIT_OPTION = "--audit-test-server-leftovers"

LEFTOVER_AUDIT_MARKER = "leftover_audit"

# The only tests that may carry the leftover_audit marker, as node ids
# relative to the repository root. The marker deselects a test from every
# default run and from CI, so it must never become a general switch: any
# other test that carries it stops the collection with an error.
LEFTOVER_AUDIT_NODE_IDS = (
    "tests/test_parallel_isolation.py::test_no_test_databases_or_accounts_are_left_on_the_server",
)

REPOSITORY_DIRECTORY = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def use_the_postgres_engine_of_the_test_server(monkeypatch):
    # The test server is PostgreSQL, and the tests inject their connection
    # factories, so no settings file exists. The engine guard of the three
    # transaction runners and of the login read (C6) reads the engine of the settings; here it is
    # the one of the test server. tests/test_engine_guard.py restores and
    # checks the real read path.
    from carelog.database.database_settings import ENGINE_POSTGRES
    from carelog.security import password_authentication
    from carelog.security import postgres_rate_limit_store
    from carelog.security import session_service
    from carelog.services import authorization
    from carelog.services import alias_clients

    def postgres_engine():
        return ENGINE_POSTGRES

    for module in (authorization, session_service, postgres_rate_limit_store, password_authentication, alias_clients):
        monkeypatch.setattr(module, "get_database_engine", postgres_engine)


def pytest_addoption(parser):
    # The audit of tests/test_parallel_isolation.py looks for temporary
    # databases and accounts that a finished run left on the test server. It
    # must run alone, after a run, so it is only selected on request.
    parser.addoption(
        LEFTOVER_AUDIT_OPTION,
        action="store_true",
        default=False,
        dest="audit_test_server_leftovers",
        help="also run the audit for databases and accounts left on the test server",
    )


def repository_node_id(item):
    # item.nodeid is relative to the rootdir of pytest. Without an ini file
    # the rootdir depends on the command line arguments (for example tests/
    # when only tests/test_parallel_isolation.py is given), so the node id is
    # rebuilt relative to the repository root before it is compared.
    nodeid = item.nodeid
    separator = nodeid.find("::")

    if separator < 0:
        return nodeid

    try:
        path_text = Path(item.path).resolve().relative_to(REPOSITORY_DIRECTORY).as_posix()
    except ValueError:
        return nodeid

    return path_text + nodeid[separator:]


def pytest_collection_modifyitems(config, items):
    # Without the option the audit is deselected, not skipped: a normal run
    # (sequential or parallel) behaves as before and shows 0 skipped.
    audit_requested = config.getoption("audit_test_server_leftovers")

    selected = []
    deselected = []

    for item in items:
        if item.get_closest_marker(LEFTOVER_AUDIT_MARKER) is None:
            selected.append(item)
            continue

        # Checked in every run, also with the option, so a misplaced marker
        # (on another test, a class or a module pytestmark) always fails
        # loudly instead of silently removing a test from the default runs.
        if repository_node_id(item) not in LEFTOVER_AUDIT_NODE_IDS:
            raise pytest.UsageError(
                f"{item.nodeid} carries the {LEFTOVER_AUDIT_MARKER} marker, but only "
                "the tests in LEFTOVER_AUDIT_NODE_IDS of tests/conftest.py may use it"
            )

        if audit_requested:
            selected.append(item)
        else:
            deselected.append(item)

    if deselected:
        config.hook.pytest_deselected(items=deselected)
        items[:] = selected


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        f"{LEFTOVER_AUDIT_MARKER}: audit of the test server after a run; needs "
        f"{LEFTOVER_AUDIT_OPTION} and a sequential run",
    )

    # Installed before the test modules are imported, so even code that
    # runs at import time cannot connect.
    connection_guard.setattr(psycopg, "connect", connection_not_allowed)
    connection_guard.setattr(
        psycopg.Connection, "connect", classmethod(classmethod_connection_not_allowed)
    )
    connection_guard.setattr(
        psycopg.AsyncConnection, "connect", classmethod(classmethod_connection_not_allowed)
    )


def pytest_unconfigure(config):
    connection_guard.undo()


def connect_without_secret_traceback(**connection_arguments):
    # psycopg keeps the whole connection string, with the password, in
    # the local variables of its frames, and pytest prints frame locals in
    # a traceback. A failed connection is raised again as the same
    # exception, but without the psycopg frames and without a context.
    failure = None

    try:
        return REAL_PSYCOPG_CONNECT(**connection_arguments)
    except psycopg.Error as error:
        failure = error

    failure.__context__ = None
    failure.__cause__ = None
    raise failure.with_traceback(None)


def connect_to_server_check_database(settings):
    return connect_without_secret_traceback(
        host=settings["host"],
        port=settings["port"],
        dbname="postgres",
        user=settings["user"],
        password=settings["password"],
        autocommit=True,
        connect_timeout=10,
    )


def refuse_test_server(reason):
    # Stops the tests before any (further) connection to the server.
    #
    # Sequential run: pytest.exit ends the whole run at once with one clear
    # message and exit code 1, as before.
    #
    # Parallel run (inside a pytest-xdist worker): pytest.exit in a worker
    # reaches the controller only as an INTERNALERROR, and the reason is lost.
    # So the fixture fails instead. pytest keeps the failure of a session
    # fixture and raises it again for every later test of the worker without
    # running the fixture again, so the server is not touched after the
    # refusal. Every test that needs the server errors with the reason, and
    # the run still ends with a non-zero exit code.
    if os.environ.get("PYTEST_XDIST_WORKER"):
        pytest.fail(reason, pytrace=False)

    pytest.exit(reason, returncode=1)


@pytest.fixture(scope="session")
def test_server_settings():
    try:
        settings = read_test_server_settings(os.environ)
    except UnsafeTestServerError as error:
        refuse_test_server(f"Invalid PostgreSQL test settings: {error}")

    if settings is None:
        pytest.skip("Set CARELOG_TEST_PG_USER to run the PostgreSQL tests")

    # The application's own database from .env, so that the tests can
    # refuse it. Only the address, database and user are read.
    try:
        application_target = read_application_target(postgres_connection.ENV_FILE)
    except (OSError, ValueError) as error:
        refuse_test_server(f"Could not read the application settings: {error}")

    # The tests create and drop databases and accounts, so the server
    # itself is checked once before any test, not only the settings.
    # Any problem stops all tests at once.
    try:
        verify_test_server(settings, application_target, connect_to_server_check_database)
    except UnsafeTestServerError as error:
        refuse_test_server(
            f"Refusing to run tests against this PostgreSQL server: {error}. "
            "See Running Tests in README.md."
        )

    return settings


@pytest.fixture(scope="session")
def connect_to_test_postgres(test_server_settings):
    def connect(database="postgres", user=None, password=None, autocommit=False):
        if user is None:
            user = test_server_settings["user"]

        if password is None:
            password = test_server_settings["password"]

        # The repr of the password stays hidden in this frame
        password = HiddenPassword(password)

        return connect_without_secret_traceback(
            host=test_server_settings["host"],
            port=test_server_settings["port"],
            dbname=database,
            user=user,
            password=password,
            autocommit=autocommit,
            connect_timeout=10,
            options="-c timezone=UTC",
        )

    return connect


def create_test_database(connect_to_test_postgres, template=None):
    # Creates a temporary test database, empty or as a copy of template,
    # yields a cursor to it and drops it afterwards.
    database = f"carelog_test_{uuid4().hex}"
    admin_connection = connect_to_test_postgres(autocommit=True)

    with admin_connection:
        if template is None:
            admin_connection.execute(f'CREATE DATABASE "{database}"')
        else:
            admin_connection.execute(f'CREATE DATABASE "{database}" TEMPLATE "{template}"')

        try:
            # autocommit: every statement of the test is saved at once, so
            # the services see the rows in their own connections.
            connection = connect_to_test_postgres(database=database, autocommit=True)

            # The administrator step of an installation (SEC-V1-04D-R4): no
            # account but the superuser may execute the large object
            # functions in this database. A copy of the template has it
            # already.
            if template is None:
                connection.execute(postgres_permissions.LARGE_OBJECT_ADMIN_STEP)

            with connection, connection.cursor() as test_cursor:
                yield test_cursor

        finally:
            # FORCE closes connections that a failed test left open.
            admin_connection.execute(f'DROP DATABASE "{database}" WITH (FORCE)')


@pytest.fixture
def postgres_cursor(connect_to_test_postgres):
    yield from create_test_database(connect_to_test_postgres)


@pytest.fixture(scope="session")
def migrated_template_database(connect_to_test_postgres):
    # Runs every migration once per test session into a template
    # database, with apply_migrations(), the same function that
    # run_postgres_migrations() uses in production.
    #
    # Three kinds of connections are kept apart:
    # - admin_connection (autocommit): CREATE and DROP DATABASE, which
    #   PostgreSQL does not allow inside a transaction
    # - migration_connection (autocommit off): apply_migrations() runs
    #   each migration in its own transaction
    # - the test cursors of create_test_database() (autocommit)
    database = f"carelog_test_template_{uuid4().hex}"
    admin_connection = connect_to_test_postgres(autocommit=True)

    with admin_connection:
        admin_connection.execute(f'CREATE DATABASE "{database}"')

        try:
            migration_connection = connect_to_test_postgres(database=database, autocommit=False)

            # The connection is closed before the copies are made:
            # PostgreSQL copies a template only when nobody is connected.
            try:
                postgres_migrate.apply_migrations(migration_connection)
                # The administrator step of an installation (SEC-V1-04D-R4),
                # inherited by every copy of the template.
                migration_connection.execute(postgres_permissions.LARGE_OBJECT_ADMIN_STEP)
                migration_connection.commit()
            finally:
                migration_connection.close()

            yield database

        finally:
            admin_connection.execute(f'DROP DATABASE "{database}" WITH (FORCE)')


@pytest.fixture
def migrated_cursor(connect_to_test_postgres, migrated_template_database):
    yield from create_test_database(connect_to_test_postgres, migrated_template_database)


@pytest.fixture
def user_ids(migrated_cursor):
    # Test users with the ids that the database gave them
    return insert_test_users(migrated_cursor)


# The fixtures below are kept so that the tests need not be renamed.
# Every one of them now gives the full current schema, so the service
# tests run against the same schema as the application.


@pytest.fixture
def postgres_cursor_with_clients(migrated_cursor):
    return migrated_cursor


@pytest.fixture
def postgres_cursor_with_clients_and_services(migrated_cursor):
    return migrated_cursor


@pytest.fixture
def postgres_cursor_with_trips(migrated_cursor):
    return migrated_cursor


@pytest.fixture
def postgres_cursor_with_visits(migrated_cursor):
    return migrated_cursor


@pytest.fixture
def postgres_cursor_with_visit_scheduling(migrated_cursor):
    return migrated_cursor


@pytest.fixture
def postgres_cursor_with_visit_notes(migrated_cursor):
    return migrated_cursor


@pytest.fixture
def postgres_cursor_with_expenses(migrated_cursor):
    return migrated_cursor


@pytest.fixture
def postgres_cursor_with_visit_trips(migrated_cursor):
    return migrated_cursor
