"""The engine guard of the three transaction runners (C6, DSQL-LITE-02A).

Aurora DSQL has no approved compensation for C-09, C-12 and C-13 yet, so the
protected writes, the session transactions, the rate limit store and the
login read (DSQL-LIVE-03) refuse it with their fixed unavailable error before
any connection. A database setting
that cannot be read is refused the same way. PostgreSQL works as before.
"""

from types import SimpleNamespace

import pytest

from carelog.config.errors import ConfigurationError
from carelog.config.errors import DatabaseConnectionError
from carelog.database import database_settings
from carelog.database import postgres_connection
from carelog.security import password_authentication
from carelog.security import postgres_rate_limit_store
from carelog.security import session_service
from carelog.security.rate_limiter import StoreUnavailableError
from carelog.services import authorization

RUNNER_MODULES = (authorization, session_service, postgres_rate_limit_store, password_authentication)

# What each runner module binds itself, recorded at import, before any fixture
# of conftest.py replaces it for the other tests.
PRODUCTION_ENGINE_READS = {}
for _module in RUNNER_MODULES:
    PRODUCTION_ENGINE_READS[_module] = _module.get_database_engine


@pytest.fixture(autouse=True)
def use_the_production_engine_read(monkeypatch):
    # conftest.py gives every other test the PostgreSQL engine of the test
    # server. These tests check the engine read that production code binds.
    for module in RUNNER_MODULES:
        monkeypatch.setattr(module, "get_database_engine", PRODUCTION_ENGINE_READS[module])


class CountingConnect:
    """A connection factory that only counts its calls."""

    def __init__(self):
        self.calls = 0

    def __call__(self):
        self.calls = self.calls + 1
        raise DatabaseConnectionError("test connection refused")


def never_called_work(cursor):
    raise AssertionError("work must not run")


def run_protected(connect):
    return authorization.run_protected_transaction(connect, never_called_work)


def run_session(connect):
    return session_service._run_transaction(connect, never_called_work)


def run_store(connect):
    return postgres_rate_limit_store._run_transaction(connect, never_called_work)


def run_store_release(connect):
    return postgres_rate_limit_store._run_transaction(connect, never_called_work, admit=False)


def never_called_reader(cursor, argument):
    raise AssertionError("reader must not run")


def run_login_read(connect):
    return password_authentication._read_step(connect, never_called_reader, 1)


# Each runner, the error it raises and its fixed text.
RUNNERS = [
    (run_protected, DatabaseConnectionError, authorization.ENGINE_UNAVAILABLE_ERROR),
    (run_session, session_service.SessionUnavailableError, session_service.UNAVAILABLE_ERROR),
    (run_store, StoreUnavailableError, postgres_rate_limit_store.UNAVAILABLE_ERROR),
    (run_store_release, StoreUnavailableError, postgres_rate_limit_store.UNAVAILABLE_ERROR),
    (
        run_login_read,
        password_authentication.AuthenticationUnavailableError,
        password_authentication.UNAVAILABLE_ERROR,
    ),
]
RUNNER_IDS = ["protected", "session", "store", "store_release", "login_read"]


def use_settings_engine(monkeypatch, engine):
    # The real get_database_engine reads this settings object
    def load_settings():
        return SimpleNamespace(engine=engine)

    monkeypatch.setattr(postgres_connection, "load_database_settings", load_settings)


def missing_setting():
    raise ConfigurationError("Missing database setting: CARELOG_PG_HOST")


def missing_settings_file():
    raise FileNotFoundError("The .env file was not found")


def invalid_setting():
    raise ValueError("Missing required setting: CARELOG_PG_HOST")


UNREADABLE_SETTINGS = [missing_setting, missing_settings_file, invalid_setting]


@pytest.mark.parametrize("runner, error_type, text", RUNNERS, ids=RUNNER_IDS)
def test_the_dsql_engine_is_refused_before_a_connection(monkeypatch, runner, error_type, text):
    use_settings_engine(monkeypatch, database_settings.ENGINE_DSQL)
    connect = CountingConnect()

    with pytest.raises(error_type) as raised:
        runner(connect)

    assert str(raised.value) == text
    assert connect.calls == 0
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None


@pytest.mark.parametrize("engine", ["aurora", "DSQL", ""])
@pytest.mark.parametrize("runner, error_type, text", RUNNERS, ids=RUNNER_IDS)
def test_an_unknown_engine_is_refused_before_a_connection(
    monkeypatch, runner, error_type, text, engine
):
    use_settings_engine(monkeypatch, engine)
    connect = CountingConnect()

    with pytest.raises(error_type) as raised:
        runner(connect)

    assert str(raised.value) == text
    assert connect.calls == 0
    assert raised.value.__context__ is None


@pytest.mark.parametrize("load_settings", UNREADABLE_SETTINGS)
@pytest.mark.parametrize("runner, error_type, text", RUNNERS, ids=RUNNER_IDS)
def test_unreadable_settings_are_refused_before_a_connection(
    monkeypatch, runner, error_type, text, load_settings
):
    monkeypatch.setattr(postgres_connection, "load_database_settings", load_settings)
    connect = CountingConnect()

    with pytest.raises(error_type) as raised:
        runner(connect)

    assert str(raised.value) == text
    assert "CARELOG_PG_HOST" not in str(raised.value)
    assert ".env" not in str(raised.value)
    assert connect.calls == 0
    assert raised.value.__context__ is None


@pytest.mark.parametrize("runner, error_type, text", RUNNERS, ids=RUNNER_IDS)
def test_the_postgres_engine_still_connects(monkeypatch, runner, error_type, text):
    use_settings_engine(monkeypatch, database_settings.ENGINE_POSTGRES)
    connect = CountingConnect()

    with pytest.raises((DatabaseConnectionError, error_type)):
        runner(connect)

    assert connect.calls == 1


@pytest.mark.parametrize("module", RUNNER_MODULES)
def test_each_runner_reads_the_engine_of_the_checked_settings(module):
    # The guard uses the one engine helper of the database layer, the same
    # read path as the connection itself, and no copy of it
    assert PRODUCTION_ENGINE_READS[module] is postgres_connection.get_database_engine


def test_the_dsql_gates_stay_closed():
    assert database_settings.DSQL_PRODUCTION_ENABLED is False
