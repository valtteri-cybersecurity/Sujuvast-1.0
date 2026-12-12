import pytest

from carelog.services.clients import get_client, get_clients
from carelog.services.services import get_service, get_services
from carelog.services.trips import get_trip, get_trips
from tests.postgres_helpers import (
    insert_client,
    insert_membership,
    insert_organization,
    insert_service,
    insert_user,
    make_access,
)


# Authorization of the reads of shared data: clients, services and
# saved trips. They have no owner, so every active admin and worker of the
# organization may read them, and nobody else. The access value is validated
# before the database is opened and checked in the database (account,
# membership and organization) before any data is read. Data of another
# organization is never read.


# Every shared read: module, function, repository function and the
# arguments after the access value
SHARED_READS = [
    pytest.param("carelog.services.clients", get_client, "select_client", (1,), id="get_client"),
    pytest.param("carelog.services.clients", get_clients, "select_clients", (), id="get_clients"),
    pytest.param("carelog.services.services", get_service, "select_service", (1,), id="get_service"),
    pytest.param("carelog.services.services", get_services, "select_services", (), id="get_services"),
    pytest.param("carelog.services.trips", get_trip, "select_trip", (1,), id="get_trip"),
    pytest.param("carelog.services.trips", get_trips, "select_trips", (1,), id="get_trips"),
]

# Anything but an OrganizationAccess, including a bare user id: the old
# contract is refused
INVALID_ACCESS_VALUES = [None, True, False, 0, -1, 1, 1.0, 2.5, "1", [1], {"id": 1}]

ORGANIZATION_ID = 1


def make_state(**changes):
    # The row that select_authorization_state() gives for an active member
    state = {
        "user_is_active": True,
        "membership_id": 1,
        "role": "worker",
        "membership_is_active": True,
        "organization_is_active": True,
        "current_generation": 1,
        "session_id": None,
        "session_generation": None,
        "session_not_expired": None,
        "session_revoked": None,
    }
    state.update(changes)
    return state


class FakeCursor:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class FakeConnection:
    def __init__(self):
        self.test_cursor = FakeCursor()
        self.closed = False
        self.commits = 0

    def cursor(self):
        return self.test_cursor

    def commit(self):
        self.commits += 1

    def close(self):
        self.closed = True


def use_fake_connection(monkeypatch, module):
    connection = FakeConnection()

    def get_test_connection():
        return connection

    monkeypatch.setattr(f"{module}.get_postgres_connection", get_test_connection)

    return connection


def record_repository_calls(monkeypatch, module, repository_function):
    # Replaces the repository function and records its cursors
    calls = []

    def fake_repository(cursor, *args):
        calls.append(cursor)
        return []

    monkeypatch.setattr(f"{module}.{repository_function}", fake_repository)

    return calls


def fake_state(state):
    def select(cursor, organization_id, user_id, session_id):
        return state

    return select


# Invalid access values


@pytest.mark.parametrize("module, read, repository_function, args", SHARED_READS)
@pytest.mark.parametrize("access", INVALID_ACCESS_VALUES)
def test_shared_read_rejects_invalid_access_before_database(
    monkeypatch, module, read, repository_function, args, access
):
    opened = []

    def get_test_connection():
        opened.append(True)
        return FakeConnection()

    monkeypatch.setattr(f"{module}.get_postgres_connection", get_test_connection)

    with pytest.raises(ValueError, match="invalid organization access"):
        read(access, *args)

    assert opened == []


@pytest.mark.parametrize("module, read, repository_function, args", SHARED_READS)
def test_shared_read_requires_actor(module, read, repository_function, args):
    # The old signatures without the access value no longer work
    with pytest.raises(TypeError):
        read(*args)


# Users that may not read


@pytest.mark.parametrize("module, read, repository_function, args", SHARED_READS)
@pytest.mark.parametrize(
    "state, error",
    [
        pytest.param(None, ValueError, id="unknown_user"),
        pytest.param(make_state(user_is_active=False, role="admin"), PermissionError, id="inactive_admin"),
        pytest.param(make_state(user_is_active=False), PermissionError, id="inactive_worker"),
        pytest.param(make_state(membership_id=None, role=None, membership_is_active=None,
                                organization_is_active=None), PermissionError, id="not_a_member"),
        pytest.param(make_state(membership_is_active=False), PermissionError, id="inactive_membership"),
        pytest.param(make_state(organization_is_active=False), PermissionError, id="inactive_organization"),
        pytest.param(make_state(role="superuser"), PermissionError, id="unknown_role"),
        pytest.param(make_state(role=""), PermissionError, id="empty_role"),
    ],
)
def test_shared_read_rejects_user_before_reading(
    monkeypatch, module, read, repository_function, args, state, error
):
    connection = use_fake_connection(monkeypatch, module)
    calls = record_repository_calls(monkeypatch, module, repository_function)
    monkeypatch.setattr(
        "carelog.services.authorization.select_authorization_state",
        fake_state(state)
    )

    with pytest.raises(error):
        read(make_access(1, ORGANIZATION_ID), *args)

    # The data is never read, and the connection is closed
    assert calls == []
    assert connection.test_cursor.closed is True
    assert connection.closed is True


@pytest.mark.parametrize("module, read, repository_function, args", SHARED_READS)
@pytest.mark.parametrize("role", ["admin", "worker"])
def test_shared_read_allows_active_user_with_same_cursor(
    monkeypatch, module, read, repository_function, args, role
):
    connection = use_fake_connection(monkeypatch, module)
    calls = record_repository_calls(monkeypatch, module, repository_function)
    checked_cursors = []

    def select_state(cursor, organization_id, user_id, session_id):
        checked_cursors.append(cursor)
        assert organization_id == ORGANIZATION_ID
        assert user_id == 7
        return make_state(role=role)

    monkeypatch.setattr("carelog.services.authorization.select_authorization_state", select_state)

    read(make_access(7, ORGANIZATION_ID), *args)

    # The user is checked and the data read with the same cursor, and a
    # read does not commit.
    assert checked_cursors == [connection.test_cursor]
    assert calls == [connection.test_cursor]
    assert connection.commits == 0
    assert connection.closed is True


# Fail secure


@pytest.mark.parametrize("module, read, repository_function, args", SHARED_READS)
def test_shared_read_fails_when_connection_fails(
    monkeypatch, module, read, repository_function, args
):
    calls = record_repository_calls(monkeypatch, module, repository_function)

    def connection_fails():
        raise ConnectionError("Simulated connection failure")

    monkeypatch.setattr(f"{module}.get_postgres_connection", connection_fails)

    with pytest.raises(ConnectionError):
        read(make_access(1, ORGANIZATION_ID), *args)

    assert calls == []


@pytest.mark.parametrize("module, read, repository_function, args", SHARED_READS)
def test_shared_read_fails_when_user_lookup_fails(
    monkeypatch, module, read, repository_function, args
):
    connection = use_fake_connection(monkeypatch, module)
    calls = record_repository_calls(monkeypatch, module, repository_function)

    def lookup_fails(cursor, organization_id, user_id, session_id):
        raise RuntimeError("Simulated user lookup failure")

    monkeypatch.setattr("carelog.services.authorization.select_authorization_state", lookup_fails)

    with pytest.raises(RuntimeError, match="Simulated user lookup failure"):
        read(make_access(1, ORGANIZATION_ID), *args)

    assert calls == []
    assert connection.closed is True


@pytest.mark.parametrize("module, read, repository_function, args", SHARED_READS)
def test_shared_read_fails_when_authorization_raises(
    monkeypatch, module, read, repository_function, args
):
    connection = use_fake_connection(monkeypatch, module)
    calls = record_repository_calls(monkeypatch, module, repository_function)

    def authorization_fails(cursor, access):
        raise RuntimeError("Simulated authorization failure")

    monkeypatch.setattr(f"{module}.authorize_read", authorization_fails)

    with pytest.raises(RuntimeError, match="Simulated authorization failure"):
        read(make_access(1, ORGANIZATION_ID), *args)

    assert calls == []
    assert connection.test_cursor.closed is True
    assert connection.closed is True


# PostgreSQL integration


@pytest.fixture
def shared_data(migrated_cursor, user_ids, connect_to_test_postgres, monkeypatch):
    # Shared rows created by the admin, and the three services connected
    # to the temporary test database
    cursor = migrated_cursor

    cursor.execute("SELECT current_database()")
    database = cursor.fetchone()[0]

    def get_test_connection():
        return connect_to_test_postgres(database=database)

    for module in ("carelog.services.clients", "carelog.services.services", "carelog.services.trips"):
        monkeypatch.setattr(f"{module}.get_postgres_connection", get_test_connection)

    client_id = insert_client(cursor, user_ids["admin"])
    service_id = insert_service(cursor, user_ids["admin"])

    cursor.execute(
        "INSERT INTO trips (organization_id, client_id, start_location, destination, created_by_user_id) "
        "VALUES (%s, %s, 'Koti', 'Kauppa', %s) RETURNING id",
        (user_ids.organization_id, client_id, user_ids["other_worker"]),
    )
    trip_id = cursor.fetchone()[0]

    inactive_admin = insert_user(cursor, "inactive.admin.test@example.com", "admin", False)
    insert_membership(cursor, user_ids.organization_id, inactive_admin, "admin")

    # An admin of another organization, who is no member of the test
    # organization
    other_admin = insert_user(cursor, "other.org.admin.test@example.com", "admin")
    other_organization_id = insert_organization(cursor, "Other organization")
    insert_membership(cursor, other_organization_id, other_admin, "admin")

    return {
        "cursor": cursor,
        "client_id": client_id,
        "service_id": service_id,
        "trip_id": trip_id,
        "inactive_admin": inactive_admin,
        "other_admin": other_admin,
        "other_organization_id": other_organization_id,
    }


def call_shared_read(read_name, access, data):
    if read_name == "get_client":
        return get_client(access, data["client_id"])
    elif read_name == "get_clients":
        return get_clients(access)
    elif read_name == "get_service":
        return get_service(access, data["service_id"])
    elif read_name == "get_services":
        return get_services(access)
    elif read_name == "get_trip":
        return get_trip(access, data["trip_id"])
    else:
        return get_trips(access, data["client_id"])


SHARED_READ_NAMES = ["get_client", "get_clients", "get_service", "get_services", "get_trip", "get_trips"]


def read_all(access, data):
    result = {}

    for read_name in SHARED_READ_NAMES:
        result[read_name] = call_shared_read(read_name, access, data)

    return result


@pytest.mark.parametrize("user", ["admin", "worker", "other_worker"])
def test_active_users_read_shared_data(shared_data, user_ids, user):
    # Shared data is not limited by its creator: a worker reads the
    # client and service of the admin and the trip of another worker.
    result = read_all(user_ids.access(user), shared_data)

    assert result["get_client"]["id"] == shared_data["client_id"]
    assert result["get_service"]["id"] == shared_data["service_id"]
    assert result["get_trip"]["id"] == shared_data["trip_id"]

    assert len(result["get_clients"]) == 1
    assert len(result["get_services"]) == 1
    assert len(result["get_trips"]) == 1


def test_admin_and_worker_get_the_same_shared_data(shared_data, user_ids):
    assert read_all(user_ids.access("admin"), shared_data) == read_all(user_ids.access("worker"), shared_data)


@pytest.mark.parametrize("read_name", SHARED_READ_NAMES)
def test_unknown_user_cannot_read_shared_data(shared_data, user_ids, read_name):
    access = make_access(999999, user_ids.organization_id)

    with pytest.raises(ValueError, match="User not found"):
        call_shared_read(read_name, access, shared_data)


@pytest.mark.parametrize("user", ["inactive_worker", "inactive_admin"])
def test_inactive_user_cannot_read_shared_data(shared_data, user_ids, user):
    if user == "inactive_worker":
        access = user_ids.access("inactive")
    else:
        access = make_access(shared_data["inactive_admin"], user_ids.organization_id)

    for read_name in SHARED_READ_NAMES:
        with pytest.raises(PermissionError):
            call_shared_read(read_name, access, shared_data)


@pytest.mark.parametrize("read_name", SHARED_READ_NAMES)
def test_user_of_another_organization_cannot_read_shared_data(shared_data, user_ids, read_name):
    # The admin of another organization is no member of the test
    # organization: selecting it is refused. In their own organization
    # they see none of the shared data of the test organization.
    other_admin = shared_data["other_admin"]

    with pytest.raises(PermissionError):
        call_shared_read(
            read_name,
            make_access(other_admin, user_ids.organization_id),
            shared_data,
        )

    own_access = make_access(other_admin, shared_data["other_organization_id"])

    if read_name == "get_clients" or read_name == "get_services" or read_name == "get_trips":
        assert call_shared_read(read_name, own_access, shared_data) == []
    else:
        assert call_shared_read(read_name, own_access, shared_data) is None


def test_deactivated_user_loses_read_access(shared_data, user_ids):
    # The status is read from the database on every call, never kept
    # from an earlier call.
    cursor = shared_data["cursor"]
    worker_id = user_ids["worker"]

    assert get_clients(user_ids.access("worker")) != []

    cursor.execute("UPDATE users SET is_active = FALSE, lifecycle_state = 'deactivated' WHERE id = %s", (worker_id,))

    with pytest.raises(PermissionError):
        get_clients(user_ids.access("worker"))


def test_deactivated_membership_loses_read_access(shared_data, user_ids):
    cursor = shared_data["cursor"]

    assert get_clients(user_ids.access("worker")) != []

    cursor.execute(
        "UPDATE organization_memberships SET is_active = FALSE "
        "WHERE organization_id = %s AND user_id = %s",
        (user_ids.organization_id, user_ids["worker"]),
    )

    with pytest.raises(PermissionError):
        get_clients(user_ids.access("worker"))


def test_archived_client_is_still_readable_by_id(shared_data, user_ids):
    # Regression: archiving hides the client from the list, as before,
    # but get_client() still returns it.
    cursor = shared_data["cursor"]
    cursor.execute(
        "UPDATE clients SET archived_at = NOW() WHERE id = %s",
        (shared_data["client_id"],),
    )

    client = get_client(user_ids.access("worker"), shared_data["client_id"])

    assert client["archived_at"] is not None
    assert get_clients(user_ids.access("worker")) == []


def test_get_trips_of_missing_client_is_empty(shared_data, user_ids):
    # A missing client gives an empty list, the same as a client without
    # saved trips, after the user check.
    assert get_trips(user_ids.access("worker"), 999999) == []

    with pytest.raises(PermissionError):
        get_trips(user_ids.access("inactive"), 999999)
