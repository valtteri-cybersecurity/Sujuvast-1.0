from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from carelog.api.dependencies import get_current_access
from carelog.api.main import app
from tests.postgres_helpers import make_access

# Used when a test has no test organization (no user_ids fixture): the first
# organization of a fresh test database
FALLBACK_ORGANIZATION_ID = 1


@pytest.fixture
def api_client(monkeypatch):
    # Isolate all overrides made during the client's lifespan.
    monkeypatch.setattr(app, "dependency_overrides", app.dependency_overrides.copy())
    with TestClient(app) as client:
        yield client


@pytest.fixture
def as_user(api_client, request):
    # Acts as the given user in the organization of the test: the test
    # organization of the user_ids (or app_users) fixture, or the given organization. The
    # real get_current_access() is replaced like the real authentication
    # would be; the services still check the membership in the database.
    @contextmanager
    def override(user_id, organization_id=None):
        if organization_id is None:
            organization_id = FALLBACK_ORGANIZATION_ID
            if "user_ids" in request.fixturenames:
                organization_id = request.getfixturevalue("user_ids").organization_id
            elif "app_users" in request.fixturenames:
                organization_id = request.getfixturevalue("app_users").organization_id

        def current_access():
            return make_access(user_id, organization_id)

        with pytest.MonkeyPatch.context() as patch:
            patch.setitem(app.dependency_overrides, get_current_access, current_access)
            yield

    return override


@pytest.fixture
def clients_api_database(migrated_cursor, connect_to_test_postgres, monkeypatch):
    database = migrated_cursor.connection.info.dbname

    def get_test_connection():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr("carelog.services.clients.get_postgres_connection", get_test_connection)
