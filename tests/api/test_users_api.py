import time
from datetime import date
from decimal import Decimal

import psycopg
import pytest

from fastapi import status

from carelog.api.route_protection import PUBLIC_ROUTES
from carelog.database import postgres_permissions
from carelog.services.clients import add_client
from carelog.services.exceptions import (
    AdminRequiredError,
    LastActiveAdminError,
    OrganizationAccessDeniedError,
)
from carelog.services.expenses import add_expense
from carelog.services.services import add_service
from carelog.services.trips import add_trip
from carelog.services import users as users_service
from carelog.services.users import deactivate_user, update_user
from carelog.services.visit_notes import add_visit_note, update_visit_note
from carelog.services.visit_trips import save_visit_trip
from carelog.services.visits import add_planned_visit, complete_visit
from tests.postgres_helpers import (
    assert_postgres_error,
    insert_membership,
    insert_organization,
    insert_user,
    make_access,
    start_in_thread,
)
from tests.test_postgres_permissions import app_database, app_users, get_table_owner


USERS_URL = "/api/v1/users"

EXPECTED_USER_FIELDS = {
    "id",
    "email",
    "display_name",
    "role",
    "is_active",
}

USER_ROWS_SQL = """
    SELECT id, email, display_name, role, is_active
    FROM users
    ORDER BY id
"""


@pytest.fixture
def users_api_database(migrated_cursor, connect_to_test_postgres, monkeypatch):
    database = migrated_cursor.connection.info.dbname

    def get_test_connection():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr("carelog.services.users.get_postgres_connection", get_test_connection)


def collect_ids(users):
    ids = []

    for user in users:
        ids.append(user["id"])

    return ids


def pick_user_ids(user_ids, names):
    picked = []

    for name in names:
        picked.append(user_ids[name])

    return picked


def read_user_rows(cursor):
    cursor.execute(USER_ROWS_SQL)
    return cursor.fetchall()


def read_memberships(cursor):
    cursor.execute(
        "SELECT organization_id, user_id, role, is_active, security_version "
        "FROM organization_memberships ORDER BY organization_id, user_id"
    )
    return cursor.fetchall()


# LIST USERS TESTS


def test_list_users_success_for_admin(api_client, as_user, users_api_database, user_ids):
    with as_user(user_ids["admin"]):
        response = api_client.get(USERS_URL)

    # Every account is listed, the deactivated one too, ordered by id
    assert response.status_code == status.HTTP_200_OK
    assert response.json() == [
        {
            "id": user_ids["admin"],
            "email": "admin.test@example.com",
            "display_name": "Test User",
            "role": "admin",
            "is_active": True,
        },
        {
            "id": user_ids["worker"],
            "email": "worker.test@example.com",
            "display_name": "Test User",
            "role": "worker",
            "is_active": True,
        },
        {
            "id": user_ids["other_worker"],
            "email": "other.worker.test@example.com",
            "display_name": "Test User",
            "role": "worker",
            "is_active": True,
        },
        {
            "id": user_ids["inactive"],
            "email": "inactive.test@example.com",
            "display_name": "Test User",
            "role": "worker",
            "is_active": False,
        },
    ]


def test_list_users_response_has_only_approved_fields(
    api_client, as_user, users_api_database, user_ids
):
    with as_user(user_ids["admin"]):
        response = api_client.get(USERS_URL)

    assert response.status_code == status.HTTP_200_OK

    for user in response.json():
        assert set(user) == EXPECTED_USER_FIELDS

    assert "password_hash" not in response.text
    assert "created_at" not in response.text
    assert "updated_at" not in response.text


@pytest.mark.parametrize(
    "role, expected_names",
    [
        ("admin", ["admin"]),
        ("worker", ["worker", "other_worker", "inactive"]),
    ],
)
def test_list_users_role_filter(
    api_client, as_user, users_api_database, user_ids, role, expected_names
):
    with as_user(user_ids["admin"]):
        response = api_client.get(USERS_URL, params={"role": role})

    assert response.status_code == status.HTTP_200_OK
    assert collect_ids(response.json()) == pick_user_ids(user_ids, expected_names)


@pytest.mark.parametrize(
    "is_active, expected_names",
    [
        ("true", ["admin", "worker", "other_worker"]),
        ("1", ["admin", "worker", "other_worker"]),
        ("false", ["inactive"]),
        ("0", ["inactive"]),
    ],
)
def test_list_users_is_active_filter(
    api_client, as_user, users_api_database, user_ids, is_active, expected_names
):
    with as_user(user_ids["admin"]):
        response = api_client.get(USERS_URL, params={"is_active": is_active})

    assert response.status_code == status.HTTP_200_OK
    assert collect_ids(response.json()) == pick_user_ids(user_ids, expected_names)


@pytest.mark.parametrize(
    "params, expected_names",
    [
        ({"role": "worker", "is_active": "false"}, ["inactive"]),
        ({"role": "worker", "is_active": "true"}, ["worker", "other_worker"]),
        ({"role": "admin", "is_active": "true"}, ["admin"]),
        ({"role": "admin", "is_active": "false"}, []),
    ],
)
def test_list_users_combined_filters(
    api_client, as_user, users_api_database, user_ids, params, expected_names
):
    with as_user(user_ids["admin"]):
        response = api_client.get(USERS_URL, params=params)

    assert response.status_code == status.HTTP_200_OK
    assert collect_ids(response.json()) == pick_user_ids(user_ids, expected_names)


def test_list_users_empty_result_when_filters_match_nothing(
    api_client, as_user, users_api_database, user_ids
):
    with as_user(user_ids["admin"]):
        response = api_client.get(USERS_URL, params={"role": "admin", "is_active": "false"})

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == []


@pytest.mark.parametrize(
    "params",
    [
        {"role": "Admin"},
        {"role": "ADMIN"},
        {"role": "worker "},
        {"role": ""},
        {"role": "owner"},
        {"role": "superuser"},
    ],
)
def test_list_users_rejects_invalid_role(
    api_client, as_user, users_api_database, user_ids, params
):
    with as_user(user_ids["admin"]):
        response = api_client.get(USERS_URL, params=params)

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == {"detail": "Invalid input"}


@pytest.mark.parametrize("is_active", ["maybe", "2", "truee", "none"])
def test_list_users_rejects_invalid_is_active(
    api_client, as_user, users_api_database, user_ids, is_active
):
    with as_user(user_ids["admin"]):
        response = api_client.get(USERS_URL, params={"is_active": is_active})

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == {"detail": "Invalid input"}


@pytest.mark.parametrize("user_name", ["worker", "inactive"])
def test_list_users_forbidden_for_non_admin(
    api_client, as_user, users_api_database, user_ids, user_name
):
    # An active worker and a deactivated worker are both forbidden
    with as_user(user_ids[user_name]):
        response = api_client.get(USERS_URL)

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json() == {"detail": "Forbidden"}


def test_list_users_forbidden_for_worker_with_filters(
    api_client, as_user, users_api_database, user_ids
):
    with as_user(user_ids["worker"]):
        response = api_client.get(USERS_URL, params={"role": "worker", "is_active": "true"})

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json() == {"detail": "Forbidden"}


def test_list_users_unknown_user(api_client, as_user, users_api_database, user_ids):
    unknown_user_id = max(user_ids.values()) + 1

    with as_user(unknown_user_id):
        response = api_client.get(USERS_URL)

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json() == {"detail": "Authentication required"}


def test_list_users_unauthenticated(api_client, users_api_database, monkeypatch):
    def unexpected_service_call(*args, **kwargs):
        pytest.fail("Service must not be called")

    monkeypatch.setattr("carelog.api.v1.routers.users.get_users", unexpected_service_call)

    response = api_client.get(USERS_URL)

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json() == {"detail": "Authentication required"}


def test_list_users_outside_development_environment(api_client, user_ids, monkeypatch):
    # A configured development user id never authenticates a request
    def unexpected_service_call(*args, **kwargs):
        pytest.fail("Service must not be called")

    monkeypatch.setenv("CARELOG_DEV_USER_ID", str(user_ids["admin"]))
    monkeypatch.setattr("carelog.api.v1.routers.users.get_users", unexpected_service_call)

    response = api_client.get(USERS_URL)

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json() == {"detail": "Authentication required"}


def test_list_users_actor_cannot_be_overridden(
    api_client, as_user, users_api_database, user_ids
):
    with as_user(user_ids["worker"]):
        worker_response = api_client.get(
            USERS_URL,
            params={"actor_user_id": user_ids["admin"], "user_id": user_ids["admin"]},
            headers={"X-Actor-User-Id": str(user_ids["admin"]), "X-User-Role": "admin"},
        )

    with as_user(user_ids["admin"]):
        admin_response = api_client.get(
            USERS_URL,
            params={"actor_user_id": user_ids["worker"]},
        )

    # The extra values do not grant or remove access
    assert worker_response.status_code == status.HTTP_403_FORBIDDEN
    assert worker_response.json() == {"detail": "Forbidden"}

    assert admin_response.status_code == status.HTTP_200_OK
    assert collect_ids(admin_response.json()) == pick_user_ids(
        user_ids, ["admin", "worker", "other_worker", "inactive"]
    )


def test_list_users_reading_changes_nothing(
    api_client, as_user, users_api_database, user_ids, migrated_cursor
):
    rows_before = read_user_rows(migrated_cursor)

    with as_user(user_ids["admin"]):
        response = api_client.get(USERS_URL)
        filtered_response = api_client.get(
            USERS_URL, params={"role": "worker", "is_active": "false"}
        )

    rows_after = read_user_rows(migrated_cursor)

    assert response.status_code == status.HTTP_200_OK
    assert filtered_response.status_code == status.HTTP_200_OK
    assert len(rows_before) == 4
    assert rows_after == rows_before


def test_list_users_with_application_account(
    api_client, as_user, app_database, app_users, monkeypatch
):
    # The service runs with the restricted application database role
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    monkeypatch.setattr("carelog.services.users.get_postgres_connection", connect_as_app)

    with as_user(app_users["admin"]):
        response = api_client.get(USERS_URL)
        filtered_response = api_client.get(USERS_URL, params={"role": "worker"})

    with as_user(app_users["worker"]):
        worker_response = api_client.get(USERS_URL)

    assert response.status_code == status.HTTP_200_OK
    assert collect_ids(response.json()) == pick_user_ids(
        app_users, ["admin", "worker", "other_worker", "inactive"]
    )
    assert set(response.json()[0]) == EXPECTED_USER_FIELDS

    assert filtered_response.status_code == status.HTTP_200_OK
    assert collect_ids(filtered_response.json()) == pick_user_ids(
        app_users, ["worker", "other_worker", "inactive"]
    )

    assert worker_response.status_code == status.HTTP_403_FORBIDDEN
    assert worker_response.json() == {"detail": "Forbidden"}


def test_list_users_openapi_contract(api_client):
    document = api_client.get("/openapi.json").json()
    operation = document["paths"][USERS_URL]["get"]

    parameter_names = []

    for parameter in operation["parameters"]:
        parameter_names.append(parameter["name"])

    # Only the filters are accepted; the actor comes from authentication
    assert sorted(parameter_names) == ["is_active", "role"]

    responses = operation["responses"]

    success_schema = responses["200"]["content"]["application/json"]["schema"]
    assert success_schema["type"] == "array"
    assert success_schema["items"]["$ref"].endswith("/UserResponse")

    schema_401 = responses["401"]["content"]["application/json"]["schema"]
    assert schema_401["$ref"].endswith("/AuthenticationRequiredResponse")

    schema_403 = responses["403"]["content"]["application/json"]["schema"]
    assert schema_403["$ref"].endswith("/ForbiddenResponse")

    schema_422 = responses["422"]["content"]["application/json"]["schema"]
    assert schema_422["$ref"].endswith("/InvalidInputResponse")

    user_model = document["components"]["schemas"]["UserResponse"]
    assert set(user_model["properties"]) == EXPECTED_USER_FIELDS
    assert "password_hash" not in user_model["properties"]


# CREATE USER TESTS
#
# SEC-V1-04: an admin cannot create an account any more. An account is
# created by an invitation and its activation. The route, its schemas and the
# service function are removed.

COUNT_USERS_SQL = "SELECT COUNT(*) FROM users"

# The role is the role of the membership (SEC-V1-02): joined, so a user
# without a membership is not found either
STORED_USER_SQL = """
    SELECT u.email, u.display_name, m.role, u.is_active
    FROM users AS u
    JOIN organization_memberships AS m
      ON m.user_id = u.id
    WHERE u.id = %s
"""


def count_users(cursor):
    cursor.execute(COUNT_USERS_SQL)
    return cursor.fetchone()[0]


def read_stored_user(cursor, user_id):
    cursor.execute(STORED_USER_SQL, (user_id,))
    return cursor.fetchone()


@pytest.mark.parametrize("user_name", ["admin", "worker", "inactive"])
def test_create_user_route_does_not_exist(
    api_client, as_user, users_api_database, user_ids, migrated_cursor, user_name
):
    before = count_users(migrated_cursor)
    body = {"email": "new.user.test@example.com", "display_name": "New User", "role": "worker"}

    with as_user(user_ids[user_name]):
        response = api_client.post(USERS_URL, json=body)

    assert response.status_code == status.HTTP_405_METHOD_NOT_ALLOWED
    assert count_users(migrated_cursor) == before


def test_users_service_has_no_create_function():
    assert not hasattr(users_service, "add_user")


def test_users_openapi_has_no_create_operation(api_client):
    document = api_client.get("/openapi.json").json()

    assert set(document["paths"][USERS_URL]) == {"get"}
    assert "UserCreate" not in document["components"]["schemas"]
    assert "UserCreateResponse" not in document["components"]["schemas"]


# READ USER TESTS

USER_DETAILS = {
    "admin": ("admin.test@example.com", "admin", True),
    "worker": ("worker.test@example.com", "worker", True),
    "other_worker": ("other.worker.test@example.com", "worker", True),
    "inactive": ("inactive.test@example.com", "worker", False),
}

NOT_FOUND_BODY = {"detail": "User not found"}


def user_url(user_id):
    return f"{USERS_URL}/{user_id}"


@pytest.mark.parametrize("name", ["admin", "worker", "other_worker", "inactive"])
def test_get_user_admin_reads_any_account(
    api_client, as_user, users_api_database, user_ids, name
):
    email, role, is_active = USER_DETAILS[name]

    with as_user(user_ids["admin"]):
        response = api_client.get(user_url(user_ids[name]))

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {
        "id": user_ids[name],
        "email": email,
        "display_name": "Test User",
        "role": role,
        "is_active": is_active,
    }
    assert set(response.json()) == EXPECTED_USER_FIELDS


def test_get_user_worker_reads_own_account(
    api_client, as_user, users_api_database, user_ids
):
    with as_user(user_ids["worker"]):
        response = api_client.get(user_url(user_ids["worker"]))

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {
        "id": user_ids["worker"],
        "email": "worker.test@example.com",
        "display_name": "Test User",
        "role": "worker",
        "is_active": True,
    }


@pytest.mark.parametrize("name", ["admin", "other_worker", "inactive"])
def test_get_user_worker_other_account_is_not_found(
    api_client, as_user, users_api_database, user_ids, name
):
    with as_user(user_ids["worker"]):
        response = api_client.get(user_url(user_ids[name]))

    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert response.json() == NOT_FOUND_BODY


def test_get_user_missing_account_gives_same_404_for_admin_and_worker(
    api_client, as_user, users_api_database, user_ids
):
    with as_user(user_ids["admin"]):
        admin_response = api_client.get(user_url(999999))

    with as_user(user_ids["worker"]):
        worker_response = api_client.get(user_url(999999))

    # A worker cannot tell a missing account from another worker's account
    with as_user(user_ids["worker"]):
        other_response = api_client.get(user_url(user_ids["other_worker"]))

    assert admin_response.status_code == status.HTTP_404_NOT_FOUND
    assert admin_response.json() == NOT_FOUND_BODY
    assert worker_response.status_code == status.HTTP_404_NOT_FOUND
    assert worker_response.json() == NOT_FOUND_BODY
    assert other_response.status_code == status.HTTP_404_NOT_FOUND
    assert other_response.text == worker_response.text


def test_get_user_largest_valid_id_is_accepted(
    api_client, as_user, users_api_database, user_ids
):
    # 2147483647 is a valid id, so a missing account gives 404, not 422
    with as_user(user_ids["admin"]):
        response = api_client.get(user_url(2147483647))

    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert response.json() == NOT_FOUND_BODY


@pytest.mark.parametrize(
    "raw_id",
    ["0", "-1", "abc", "1.5", "1e3", "2147483648", "99999999999999999999"],
)
def test_get_user_rejects_invalid_id(
    api_client, as_user, users_api_database, user_ids, raw_id
):
    with as_user(user_ids["admin"]):
        response = api_client.get(user_url(raw_id))

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == {"detail": "Invalid input"}


@pytest.mark.parametrize("name", ["inactive", "worker", "admin"])
def test_get_user_forbidden_for_inactive_actor(
    api_client, as_user, users_api_database, user_ids, name
):
    with as_user(user_ids["inactive"]):
        response = api_client.get(user_url(user_ids[name]))

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json() == {"detail": "Forbidden"}


def test_get_user_unknown_actor(api_client, as_user, users_api_database, user_ids):
    unknown_user_id = max(user_ids.values()) + 1

    with as_user(unknown_user_id):
        response = api_client.get(user_url(user_ids["worker"]))

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json() == {"detail": "Authentication required"}


def test_get_user_unauthenticated(api_client, users_api_database, user_ids, monkeypatch):
    def unexpected_service_call(*args, **kwargs):
        pytest.fail("Service must not be called")

    monkeypatch.setattr("carelog.api.v1.routers.users.get_user", unexpected_service_call)

    response = api_client.get(user_url(user_ids["worker"]))

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json() == {"detail": "Authentication required"}


def test_get_user_outside_development_environment(api_client, user_ids, monkeypatch):
    def unexpected_service_call(*args, **kwargs):
        pytest.fail("Service must not be called")

    monkeypatch.setenv("CARELOG_DEV_USER_ID", str(user_ids["admin"]))
    monkeypatch.setattr("carelog.api.v1.routers.users.get_user", unexpected_service_call)

    response = api_client.get(user_url(user_ids["worker"]))

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json() == {"detail": "Authentication required"}


def test_get_user_actor_cannot_be_overridden(
    api_client, as_user, users_api_database, user_ids
):
    with as_user(user_ids["worker"]):
        worker_response = api_client.get(
            user_url(user_ids["admin"]),
            params={"actor_user_id": user_ids["admin"], "user_id": user_ids["admin"]},
            headers={"X-Actor-User-Id": str(user_ids["admin"]), "X-User-Role": "admin"},
        )

    with as_user(user_ids["admin"]):
        admin_response = api_client.get(
            user_url(user_ids["inactive"]),
            params={"actor_user_id": user_ids["worker"]},
        )

    # The extra values do not grant or remove access
    assert worker_response.status_code == status.HTTP_404_NOT_FOUND
    assert worker_response.json() == NOT_FOUND_BODY

    assert admin_response.status_code == status.HTTP_200_OK
    assert admin_response.json()["id"] == user_ids["inactive"]


def test_get_user_reading_changes_nothing(
    api_client, as_user, users_api_database, user_ids, migrated_cursor
):
    rows_before = read_user_rows(migrated_cursor)

    with as_user(user_ids["admin"]):
        api_client.get(user_url(user_ids["inactive"]))
        api_client.get(user_url(999999))

    with as_user(user_ids["worker"]):
        api_client.get(user_url(user_ids["worker"]))
        api_client.get(user_url(user_ids["admin"]))

    rows_after = read_user_rows(migrated_cursor)

    assert len(rows_before) == 4
    assert rows_after == rows_before


def test_get_user_with_application_account(
    api_client, as_user, app_database, app_users, monkeypatch
):
    # The service runs with the restricted application database role
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    monkeypatch.setattr("carelog.services.users.get_postgres_connection", connect_as_app)

    with as_user(app_users["admin"]):
        admin_response = api_client.get(user_url(app_users["worker"]))

    with as_user(app_users["worker"]):
        own_response = api_client.get(user_url(app_users["worker"]))
        other_response = api_client.get(user_url(app_users["admin"]))

    assert admin_response.status_code == status.HTTP_200_OK
    assert admin_response.json() == {
        "id": app_users["worker"],
        "email": "worker.test@example.com",
        "display_name": "Test User",
        "role": "worker",
        "is_active": True,
    }

    assert own_response.status_code == status.HTTP_200_OK
    assert own_response.json()["id"] == app_users["worker"]

    assert other_response.status_code == status.HTTP_404_NOT_FOUND
    assert other_response.json() == NOT_FOUND_BODY


def test_get_user_openapi_contract(api_client):
    document = api_client.get("/openapi.json").json()
    path_item = document["paths"]["/api/v1/users/{user_id}"]
    operation = path_item["get"]

    parameter_names = []

    for parameter in operation["parameters"]:
        parameter_names.append(parameter["name"])

    # Only the path ID is accepted; the actor comes from authentication
    assert parameter_names == ["user_id"]

    responses = operation["responses"]

    success_schema = responses["200"]["content"]["application/json"]["schema"]
    assert success_schema["$ref"].endswith("/UserResponse")

    schema_401 = responses["401"]["content"]["application/json"]["schema"]
    assert schema_401["$ref"].endswith("/AuthenticationRequiredResponse")

    schema_403 = responses["403"]["content"]["application/json"]["schema"]
    assert schema_403["$ref"].endswith("/ForbiddenResponse")

    schema_404 = responses["404"]["content"]["application/json"]["schema"]
    assert schema_404["$ref"].endswith("/UserNotFoundResponse")

    schema_422 = responses["422"]["content"]["application/json"]["schema"]
    assert schema_422["$ref"].endswith("/InvalidInputResponse")

    user_model = document["components"]["schemas"]["UserResponse"]
    assert set(user_model["properties"]) == EXPECTED_USER_FIELDS

    not_found = document["components"]["schemas"]["UserNotFoundResponse"]
    assert not_found["properties"]["detail"]["const"] == "User not found"


# UPDATE USER TESTS

ACTIVE_ADMIN_COUNT_SQL = """
    SELECT COUNT(*)
    FROM organization_memberships AS m
    JOIN users AS u
      ON u.id = m.user_id
    WHERE m.role = 'admin'
      AND m.is_active
      AND u.is_active
"""

IDENTITY_SQL = "SELECT id, created_at FROM users WHERE id = %s"


def patch_user(api_client, user_id, body):
    return api_client.patch(user_url(user_id), json=body)


def count_active_admins(cursor):
    cursor.execute(ACTIVE_ADMIN_COUNT_SQL)
    return cursor.fetchone()[0]


def insert_member(cursor, organization_id, email, role, is_active=True):
    # A new account with an active membership in the organization
    user_id = insert_user(cursor, email, role, is_active)
    insert_membership(cursor, organization_id, user_id, role)
    return user_id


def hold_user_administration_lock(connect_to_test_postgres, database, organization_id):
    # A separate connection takes the lock of the organization (the row that
    # lock_organization writes) and keeps its transaction open, so the
    # service calls of the test wait for it. The lock is released when the
    # holder commits.
    holder = connect_to_test_postgres(database=database)
    holder.execute(
        "UPDATE organizations SET security_version = security_version + 1 WHERE id = %s",
        (organization_id,),
    )
    return holder


def wait_until_lock_waiters(cursor, expected_count, timeout_seconds=10):
    # Waits until expected_count sessions of this test database wait for a
    # lock. The time limit stops the test instead of hanging.
    deadline = time.monotonic() + timeout_seconds

    while time.monotonic() < deadline:
        cursor.execute(
            """
            SELECT COUNT(*)
            FROM pg_stat_activity
            WHERE datname = current_database()
              AND wait_event_type = 'Lock'
            """
        )

        if cursor.fetchone()[0] >= expected_count:
            return

        time.sleep(0.02)

    pytest.fail("The service calls did not wait for the organization lock")


def test_update_user_changes_the_role_only(
    api_client, as_user, users_api_database, user_ids, migrated_cursor
):
    worker_id = user_ids["worker"]

    with as_user(user_ids["admin"]):
        response = patch_user(api_client, worker_id, {"role": "admin"})

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert response.content == b""

    # The role of the membership is saved. The identity fields are the same.
    assert read_stored_user(migrated_cursor, worker_id) == (
        "worker.test@example.com",
        "Test User",
        "admin",
        True,
    )


def test_update_user_does_not_write_the_account_row(
    api_client, as_user, users_api_database, user_ids, migrated_cursor
):
    # A role change belongs to the membership: the account row is not written,
    # so its update trigger does not run
    worker_id = user_ids["worker"]
    migrated_cursor.execute("SELECT updated_at FROM users WHERE id = %s", (worker_id,))
    updated_before = migrated_cursor.fetchone()
    migrated_cursor.execute(IDENTITY_SQL, (worker_id,))
    identity_before = migrated_cursor.fetchone()

    with as_user(user_ids["admin"]):
        response = patch_user(api_client, worker_id, {"role": "admin"})

    assert response.status_code == status.HTTP_204_NO_CONTENT

    migrated_cursor.execute("SELECT updated_at FROM users WHERE id = %s", (worker_id,))
    assert migrated_cursor.fetchone() == updated_before

    migrated_cursor.execute(IDENTITY_SQL, (worker_id,))
    assert migrated_cursor.fetchone() == identity_before


@pytest.mark.parametrize("target", ["other_worker", "worker"])
def test_update_user_forbidden_for_worker(
    api_client, as_user, users_api_database, user_ids, migrated_cursor, target
):
    before = read_user_rows(migrated_cursor)
    memberships_before = read_memberships(migrated_cursor)

    with as_user(user_ids["worker"]):
        response = patch_user(api_client, user_ids[target], {"role": "admin"})

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json() == {"detail": "Forbidden"}
    assert read_user_rows(migrated_cursor) == before
    assert read_memberships(migrated_cursor) == memberships_before


@pytest.mark.parametrize("target", ["worker", "inactive"])
def test_update_user_forbidden_for_inactive_actor(
    api_client, as_user, users_api_database, user_ids, migrated_cursor, target
):
    before = read_user_rows(migrated_cursor)

    with as_user(user_ids["inactive"]):
        response = patch_user(api_client, user_ids[target], {"role": "admin"})

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json() == {"detail": "Forbidden"}
    assert read_user_rows(migrated_cursor) == before


def test_update_user_unknown_actor(
    api_client, as_user, users_api_database, user_ids, migrated_cursor
):
    before = read_user_rows(migrated_cursor)
    unknown_user_id = max(user_ids.values()) + 1

    with as_user(unknown_user_id):
        response = patch_user(api_client, user_ids["worker"], {"role": "admin"})

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json() == {"detail": "Authentication required"}
    assert read_user_rows(migrated_cursor) == before


def test_update_user_unauthenticated(api_client, users_api_database, user_ids, monkeypatch):
    def unexpected_service_call(*args, **kwargs):
        pytest.fail("Service must not be called")

    monkeypatch.setattr("carelog.api.v1.routers.users.update_user", unexpected_service_call)

    response = patch_user(api_client, user_ids["worker"], {"role": "admin"})

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json() == {"detail": "Authentication required"}


def test_update_user_outside_development_environment(api_client, user_ids, monkeypatch):
    def unexpected_service_call(*args, **kwargs):
        pytest.fail("Service must not be called")

    monkeypatch.setenv("CARELOG_DEV_USER_ID", str(user_ids["admin"]))
    monkeypatch.setattr("carelog.api.v1.routers.users.update_user", unexpected_service_call)

    response = patch_user(api_client, user_ids["worker"], {"role": "admin"})

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json() == {"detail": "Authentication required"}


def test_update_user_missing_account_is_not_found_for_admin(
    api_client, as_user, users_api_database, user_ids, migrated_cursor
):
    before = read_user_rows(migrated_cursor)

    with as_user(user_ids["admin"]):
        response = patch_user(api_client, 999999, {"role": "admin"})

    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert response.json() == NOT_FOUND_BODY
    assert read_user_rows(migrated_cursor) == before


def test_update_user_missing_account_is_forbidden_for_worker(
    api_client, as_user, users_api_database, user_ids
):
    with as_user(user_ids["worker"]):
        response = patch_user(api_client, 999999, {"role": "admin"})

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json() == {"detail": "Forbidden"}


@pytest.mark.parametrize("raw_id", ["0", "-1", "abc", "1.5", "2147483648"])
def test_update_user_rejects_invalid_id(
    api_client, as_user, users_api_database, user_ids, migrated_cursor, raw_id
):
    before = read_user_rows(migrated_cursor)

    with as_user(user_ids["admin"]):
        response = patch_user(api_client, raw_id, {"role": "admin"})

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == {"detail": "Invalid input"}
    assert read_user_rows(migrated_cursor) == before


def test_update_user_rejects_explicit_null(
    api_client, as_user, users_api_database, user_ids, migrated_cursor
):
    before = read_user_rows(migrated_cursor)

    with as_user(user_ids["admin"]):
        response = patch_user(api_client, user_ids["worker"], {"role": None})

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == {"detail": "Invalid input"}
    assert read_user_rows(migrated_cursor) == before


def test_update_user_rejects_empty_body(
    api_client, as_user, users_api_database, user_ids, migrated_cursor
):
    before = read_user_rows(migrated_cursor)

    with as_user(user_ids["admin"]):
        response = patch_user(api_client, user_ids["worker"], {})

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == {"detail": "Invalid input"}
    assert read_user_rows(migrated_cursor) == before


@pytest.mark.parametrize(
    "field, value",
    [
        # SEC-V1-04: the email and the name belong to the identity
        ("email", "changed.test@example.com"),
        ("display_name", "Changed Name"),
        ("email", None),
        ("display_name", None),
        ("lifecycle_state", "deactivated"),
        ("id", 999),
        ("is_active", False),
        ("password", "Secret-test-1"),
        ("password_hash", "test-only-hash"),
        ("created_at", "2026-01-01T00:00:00Z"),
        ("updated_at", "2026-01-01T00:00:00Z"),
        ("actor_user_id", 1),
    ],
)
def test_update_user_rejects_protected_fields(
    api_client, as_user, users_api_database, user_ids, migrated_cursor, field, value
):
    before = read_user_rows(migrated_cursor)
    memberships_before = read_memberships(migrated_cursor)

    with as_user(user_ids["admin"]):
        response = patch_user(
            api_client,
            user_ids["worker"],
            {"role": "admin", field: value},
        )
        identity_only = patch_user(api_client, user_ids["worker"], {field: value})

    # The valid role of the same request is not saved either
    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == {"detail": "Invalid input"}
    assert identity_only.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert identity_only.json() == {"detail": "Invalid input"}
    assert read_user_rows(migrated_cursor) == before
    assert read_memberships(migrated_cursor) == memberships_before


@pytest.mark.parametrize(
    "field, value",
    [
        ("role", "Admin"),
        ("role", "owner"),
        ("role", ""),
        ("role", 1),
        ("role", ["admin"]),
    ],
)
def test_update_user_rejects_invalid_values(
    api_client, as_user, users_api_database, user_ids, migrated_cursor, field, value
):
    before = read_user_rows(migrated_cursor)

    with as_user(user_ids["admin"]):
        response = patch_user(api_client, user_ids["worker"], {field: value})

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == {"detail": "Invalid input"}
    assert read_user_rows(migrated_cursor) == before


def test_update_user_rejects_lone_surrogate_in_role(
    api_client, as_user, users_api_database, user_ids, migrated_cursor
):
    before = read_user_rows(migrated_cursor)
    raw_body = '{"role": "adm\\ud800in"}'

    with as_user(user_ids["admin"]):
        response = api_client.patch(
            user_url(user_ids["worker"]),
            content=raw_body,
            headers={"Content-Type": "application/json"},
        )

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == {"detail": "Invalid input"}
    assert read_user_rows(migrated_cursor) == before


def test_last_active_admin_cannot_be_demoted(
    api_client, as_user, users_api_database, user_ids, migrated_cursor
):
    admin_id = user_ids["admin"]
    before = read_user_rows(migrated_cursor)

    with as_user(admin_id):
        response = patch_user(api_client, admin_id, {"role": "worker"})
        still_allowed = api_client.get(USERS_URL)

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == {"detail": "Invalid input"}
    assert read_user_rows(migrated_cursor) == before
    assert still_allowed.status_code == status.HTTP_200_OK


def test_inactive_admin_does_not_count_as_active_admin(
    api_client, as_user, users_api_database, user_ids, migrated_cursor
):
    admin_id = user_ids["admin"]
    insert_member(
        migrated_cursor, user_ids.organization_id, "inactive.admin.test@example.com", "admin", False
    )
    before = read_user_rows(migrated_cursor)

    with as_user(admin_id):
        response = patch_user(api_client, admin_id, {"role": "worker"})

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert read_user_rows(migrated_cursor) == before


def test_last_active_admin_can_keep_admin_role(
    api_client, as_user, users_api_database, user_ids, migrated_cursor
):
    admin_id = user_ids["admin"]

    with as_user(admin_id):
        response = patch_user(api_client, admin_id, {"role": "admin"})

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert read_stored_user(migrated_cursor, admin_id)[2] == "admin"


def test_admin_can_demote_self_when_another_active_admin_exists(
    api_client, as_user, users_api_database, user_ids, migrated_cursor
):
    admin_id = user_ids["admin"]
    second_admin_id = insert_member(
        migrated_cursor, user_ids.organization_id, "second.admin.test@example.com", "admin"
    )

    with as_user(admin_id):
        response = patch_user(api_client, admin_id, {"role": "worker"})

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert read_stored_user(migrated_cursor, admin_id)[2] == "worker"

    # The role is read again on the next request, so the demoted admin is refused
    with as_user(admin_id):
        refused = api_client.get(USERS_URL)

    with as_user(second_admin_id):
        allowed = api_client.get(USERS_URL)

    assert refused.status_code == status.HTTP_403_FORBIDDEN
    assert refused.json() == {"detail": "Forbidden"}
    assert allowed.status_code == status.HTTP_200_OK


def test_admin_can_demote_other_admin_then_is_last(
    api_client, as_user, users_api_database, user_ids, migrated_cursor
):
    admin_id = user_ids["admin"]
    second_admin_id = insert_member(
        migrated_cursor, user_ids.organization_id, "second.admin.test@example.com", "admin"
    )

    with as_user(admin_id):
        demote_other = patch_user(api_client, second_admin_id, {"role": "worker"})

    assert demote_other.status_code == status.HTTP_204_NO_CONTENT
    assert read_stored_user(migrated_cursor, second_admin_id)[2] == "worker"

    with as_user(second_admin_id):
        demoted_request = api_client.get(USERS_URL)

    assert demoted_request.status_code == status.HTTP_403_FORBIDDEN

    # Now the admin is the last active admin again
    with as_user(admin_id):
        demote_self = patch_user(api_client, admin_id, {"role": "worker"})

    assert demote_self.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert read_stored_user(migrated_cursor, admin_id)[2] == "admin"


def test_demoting_inactive_admin_is_allowed(
    api_client, as_user, users_api_database, user_ids, migrated_cursor
):
    admin_id = user_ids["admin"]
    inactive_admin_id = insert_member(
        migrated_cursor, user_ids.organization_id, "inactive.admin.test@example.com", "admin", False
    )

    with as_user(admin_id):
        response = patch_user(api_client, inactive_admin_id, {"role": "worker"})

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert read_stored_user(migrated_cursor, inactive_admin_id)[2:4] == ("worker", False)


def test_errors_never_echo_personal_data(
    api_client, as_user, users_api_database, user_ids, migrated_cursor, caplog
):
    secret_email = "secret.person.test@example.com"
    secret_name = "Secret Person Test"
    worker_id = user_ids["worker"]

    with as_user(user_ids["admin"]):
        invalid_response = patch_user(
            api_client,
            worker_id,
            {"email": secret_email, "display_name": secret_name, "role": "owner"},
        )
        identity_response = patch_user(
            api_client,
            worker_id,
            {"email": "ADMIN.TEST@example.com", "display_name": secret_name},
        )

    assert invalid_response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert identity_response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert secret_email not in invalid_response.text
    assert secret_name not in invalid_response.text
    assert secret_name not in identity_response.text
    assert "ADMIN.TEST" not in identity_response.text
    assert secret_email not in caplog.text
    assert secret_name not in caplog.text


def test_update_user_with_application_account(
    api_client, as_user, app_database, app_users, monkeypatch
):
    # The service runs with the restricted application database role
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    monkeypatch.setattr("carelog.services.users.get_postgres_connection", connect_as_app)

    with as_user(app_users["admin"]):
        # The only admin cannot demote themselves
        last_admin_response = patch_user(api_client, app_users["admin"], {"role": "worker"})
        response = patch_user(api_client, app_users["worker"], {"role": "admin"})

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert read_stored_user(cursor, app_users["worker"])[2] == "admin"

    assert last_admin_response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert read_stored_user(cursor, app_users["admin"])[2] == "admin"


@pytest.mark.parametrize("mode", ["each_other", "each_self"])
def test_concurrent_demotions_leave_one_active_admin(
    migrated_cursor, connect_to_test_postgres, users_api_database, user_ids, mode
):
    # Both demotions wait for the lock held by the test. The lock then lets
    # one of them finish first, so the other sees the change.
    admin_id = user_ids["admin"]
    second_admin_id = insert_member(
        migrated_cursor, user_ids.organization_id, "second.admin.test@example.com", "admin"
    )
    database = migrated_cursor.connection.info.dbname
    holder = hold_user_administration_lock(
        connect_to_test_postgres, database, user_ids.organization_id
    )

    if mode == "each_other":
        first_thread, _, first_outcome = start_in_thread(
            update_user, user_ids.access("admin"), second_admin_id, {"role": "worker"}
        )
        second_thread, _, second_outcome = start_in_thread(
            update_user, make_access(second_admin_id, user_ids.organization_id), admin_id, {"role": "worker"}
        )
    else:
        first_thread, _, first_outcome = start_in_thread(
            update_user, user_ids.access("admin"), admin_id, {"role": "worker"}
        )
        second_thread, _, second_outcome = start_in_thread(
            update_user, make_access(second_admin_id, user_ids.organization_id), second_admin_id, {"role": "worker"}
        )

    try:
        wait_until_lock_waiters(migrated_cursor, 2)
    finally:
        holder.commit()
        holder.close()
        first_thread.join()
        second_thread.join()

    succeeded = 0
    losers = []

    for outcome in [first_outcome, second_outcome]:
        if "error" in outcome:
            losers.append(outcome["error"])
        else:
            succeeded += 1

    assert succeeded == 1
    assert len(losers) == 1

    if mode == "each_other":
        assert isinstance(losers[0], AdminRequiredError)
    else:
        assert isinstance(losers[0], LastActiveAdminError)

    assert count_active_admins(migrated_cursor) == 1


def test_admin_demoted_while_waiting_for_lock_is_rejected(
    migrated_cursor, connect_to_test_postgres, users_api_database, user_ids
):
    admin_id = user_ids["admin"]
    worker_id = user_ids["worker"]
    insert_member(
        migrated_cursor, user_ids.organization_id, "second.admin.test@example.com", "admin"
    )
    database = migrated_cursor.connection.info.dbname
    holder = hold_user_administration_lock(
        connect_to_test_postgres, database, user_ids.organization_id
    )

    waiting_thread, _, outcome = start_in_thread(
        update_user, user_ids.access("admin"), worker_id, {"role": "admin"}
    )

    try:
        wait_until_lock_waiters(migrated_cursor, 1)
    finally:
        # The admin is demoted while the call waits, then the lock is released
        holder.execute(
            "UPDATE organization_memberships SET role = 'worker', "
            "security_version = security_version + 1, fence_version = fence_version + 1 "
            "WHERE user_id = %s",
            (admin_id,),
        )
        holder.commit()
        holder.close()
        waiting_thread.join()

    assert "error" in outcome
    assert isinstance(outcome["error"], AdminRequiredError)
    assert read_stored_user(migrated_cursor, admin_id)[2] == "worker"
    assert read_stored_user(migrated_cursor, worker_id)[2] == "worker"


def test_update_user_openapi_contract(api_client):
    document = api_client.get("/openapi.json").json()
    operation = document["paths"]["/api/v1/users/{user_id}"]["patch"]

    parameter_names = []

    for parameter in operation["parameters"]:
        parameter_names.append(parameter["name"])

    assert parameter_names == ["user_id"]

    body_schema = operation["requestBody"]["content"]["application/json"]["schema"]
    assert body_schema["$ref"].endswith("/UserUpdate")

    responses = operation["responses"]

    # No content is returned on success
    assert "204" in responses
    assert "200" not in responses
    assert "content" not in responses["204"]

    schema_401 = responses["401"]["content"]["application/json"]["schema"]
    assert schema_401["$ref"].endswith("/AuthenticationRequiredResponse")

    schema_403 = responses["403"]["content"]["application/json"]["schema"]
    assert schema_403["$ref"].endswith("/ForbiddenResponse")

    schema_404 = responses["404"]["content"]["application/json"]["schema"]
    assert schema_404["$ref"].endswith("/UserNotFoundResponse")

    schema_422 = responses["422"]["content"]["application/json"]["schema"]
    assert schema_422["$ref"].endswith("/InvalidInputResponse")

    update_model = document["components"]["schemas"]["UserUpdate"]
    assert set(update_model["properties"]) == {"role"}
    assert update_model["additionalProperties"] is False


# DEACTIVATE USER TESTS

# The service modules that the records of a user are created with
RECORD_SERVICE_MODULES = (
    "carelog.services.alias_clients",
    "carelog.services.clients",
    "carelog.services.expenses",
    "carelog.services.invitations",
    "carelog.services.organizations",
    "carelog.services.services",
    "carelog.services.trips",
    "carelog.services.visit_notes",
    "carelog.services.visit_trips",
    "carelog.services.visits",
    "carelog.services.reports",
    "carelog.services.reporting_source",
)


@pytest.fixture
def all_services_database(users_api_database, migrated_cursor, connect_to_test_postgres, monkeypatch):
    database = migrated_cursor.connection.info.dbname

    def get_test_connection():
        return connect_to_test_postgres(database=database)

    for module in RECORD_SERVICE_MODULES:
        monkeypatch.setattr(module + ".get_postgres_connection", get_test_connection)


HISTORY_TABLES = (
    "clients",
    "services",
    "trips",
    "visits",
    "visit_trip_legs",
    "expenses",
    "visit_notes",
    "visit_note_history",
)

USER_KEEP_COLUMNS_SQL = """
    SELECT id, email, display_name, role, created_at
    FROM users
    ORDER BY id
"""

USER_UPDATED_AT_SQL = "SELECT updated_at FROM users WHERE id = %s"

HTTP_METHODS = ("get", "post", "patch", "put", "delete")

# Authentication routes that need a session but no organization: they use
# get_security_context and not get_current_access, so the as_user override
# does not reach them. They are outside the organization route inventory.
# Together with PUBLIC_ROUTES, the token routes and the runtime routes below
# this is the only exemption: a new route that is in none of the lists must be
# added to build_route_samples.
SESSION_ONLY_ROUTES = (
    ("get", "/api/v1/auth/session"),
    ("post", "/api/v1/auth/logout-all"),
    # SEC-V1-04: the account lifecycle of a signed-in person
    ("get", "/api/v1/auth/organizations"),
    ("get", "/api/v1/auth/mfa/status"),
    ("post", "/api/v1/auth/step-up"),
    ("post", "/api/v1/auth/password"),
    ("post", "/api/v1/auth/mfa/authenticator"),
    ("post", "/api/v1/auth/mfa/authenticator/confirm"),
    ("post", "/api/v1/auth/mfa/recovery-codes"),
    ("post", "/api/v1/auth/invitations/accept"),
    ("post", "/api/v1/platform/organizations"),
)

# SEC-V1-04: the token routes. They have no session and no organization.
TOKEN_ONLY_ROUTES = (
    ("post", "/api/v1/auth/invitations/inspect"),
    ("post", "/api/v1/auth/invitations/redeem"),
    ("post", "/api/v1/auth/password-reset/complete"),
    ("post", "/api/v1/auth/activation/authenticator"),
    ("post", "/api/v1/auth/activation/complete"),
    ("post", "/api/v1/auth/mfa/recovery"),
    ("post", "/api/v1/auth/recovery/authenticator"),
    ("post", "/api/v1/auth/recovery/complete"),
)

# SEC-V1-04: organization routes that need the security runtime before the
# service can run: the invitation issuer and the notifier, or the allowed
# origins of the require_csrf dependency (DELETE). This test has no runtime,
# so they would answer 503. The same denial of a deactivated account is shown
# for them with a real runtime in test_api_protection_http.
RUNTIME_ORGANIZATION_ROUTES = (
    ("post", "/api/v1/organization/invitations"),
    ("post", "/api/v1/organization/invitations/{invitation_id}/resend"),
    ("delete", "/api/v1/organization/invitations/{invitation_id}"),
)


def deactivate_request(api_client, user_id):
    return api_client.post(f"{USERS_URL}/{user_id}/deactivate")


def read_table_rows(cursor, table):
    cursor.execute("SELECT * FROM " + table + " ORDER BY id")
    return cursor.fetchall()


def read_all_table_rows(cursor):
    rows = {}

    for table in HISTORY_TABLES:
        rows[table] = read_table_rows(cursor, table)

    return rows


def read_user_keep_columns(cursor):
    cursor.execute(USER_KEEP_COLUMNS_SQL)
    return cursor.fetchall()


def read_is_active(cursor, user_id):
    # The flag of the identity. An organization admin never changes it
    # (SEC-V1-04).
    cursor.execute("SELECT is_active FROM users WHERE id = %s", (user_id,))
    return cursor.fetchone()[0]


def read_membership_state(cursor, organization_id, user_id):
    # (is_active, security_version) of the membership
    cursor.execute(
        "SELECT is_active, security_version FROM organization_memberships "
        "WHERE organization_id = %s AND user_id = %s",
        (organization_id, user_id),
    )
    return cursor.fetchone()


@pytest.mark.parametrize("target", ["worker", "other_worker"])
def test_deactivate_user_success(
    api_client, as_user, users_api_database, user_ids, migrated_cursor, target
):
    user_id = user_ids[target]
    stored_before = read_stored_user(migrated_cursor, user_id)
    migrated_cursor.execute(USER_UPDATED_AT_SQL, (user_id,))
    updated_before = migrated_cursor.fetchone()
    organization_id = user_ids.organization_id

    assert read_membership_state(migrated_cursor, organization_id, user_id)[0] is True

    with as_user(user_ids["admin"]):
        response = deactivate_request(api_client, user_id)

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert response.content == b""

    # Only the membership ends (SEC-V1-04): the identity row, its active flag
    # and its update time are the same
    assert read_stored_user(migrated_cursor, user_id) == stored_before
    assert read_is_active(migrated_cursor, user_id) is True
    migrated_cursor.execute(USER_UPDATED_AT_SQL, (user_id,))
    assert migrated_cursor.fetchone() == updated_before
    assert read_membership_state(migrated_cursor, organization_id, user_id)[0] is False


def test_deactivate_user_repeated_changes_nothing(
    api_client, as_user, users_api_database, user_ids, migrated_cursor
):
    worker_id = user_ids["worker"]
    organization_id = user_ids.organization_id

    with as_user(user_ids["admin"]):
        first = deactivate_request(api_client, worker_id)

    state_after_first = read_membership_state(migrated_cursor, organization_id, worker_id)

    with as_user(user_ids["admin"]):
        second = deactivate_request(api_client, worker_id)

    assert first.status_code == status.HTTP_204_NO_CONTENT
    assert second.status_code == status.HTTP_204_NO_CONTENT

    # The repeat changes nothing: the security version is not bumped again
    assert read_membership_state(migrated_cursor, organization_id, worker_id) == state_after_first
    assert state_after_first[0] is False
    assert read_is_active(migrated_cursor, worker_id) is True


def test_deactivate_other_admin_is_allowed(
    api_client, as_user, users_api_database, user_ids, migrated_cursor
):
    admin_id = user_ids["admin"]
    second_admin_id = insert_member(
        migrated_cursor, user_ids.organization_id, "second.admin.test@example.com", "admin"
    )

    with as_user(admin_id):
        response = deactivate_request(api_client, second_admin_id)

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert read_stored_user(migrated_cursor, second_admin_id)[2:4] == ("admin", True)
    assert read_membership_state(
        migrated_cursor, user_ids.organization_id, second_admin_id
    )[0] is False

    # The remaining admin is the last active admin and cannot deactivate self
    with as_user(admin_id):
        self_response = deactivate_request(api_client, admin_id)

    assert self_response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert self_response.json() == {"detail": "Invalid input"}
    assert read_is_active(migrated_cursor, admin_id) is True


def test_admin_cannot_deactivate_own_account_even_with_other_admins(
    api_client, as_user, users_api_database, user_ids, migrated_cursor
):
    admin_id = user_ids["admin"]
    insert_member(
        migrated_cursor, user_ids.organization_id, "second.admin.test@example.com", "admin"
    )
    before = read_user_keep_columns(migrated_cursor)

    with as_user(admin_id):
        response = deactivate_request(api_client, admin_id)

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == {"detail": "Invalid input"}
    assert read_user_keep_columns(migrated_cursor) == before
    assert read_is_active(migrated_cursor, admin_id) is True


@pytest.mark.parametrize("target", ["admin", "worker", "inactive"])
def test_deactivate_user_forbidden_for_worker(
    api_client, as_user, users_api_database, user_ids, migrated_cursor, target
):
    before = read_user_rows(migrated_cursor)

    with as_user(user_ids["worker"]):
        response = deactivate_request(api_client, user_ids[target])

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json() == {"detail": "Forbidden"}
    assert read_user_rows(migrated_cursor) == before


@pytest.mark.parametrize("target", ["inactive", "worker", "admin"])
def test_deactivate_user_forbidden_for_inactive_actor(
    api_client, as_user, users_api_database, user_ids, migrated_cursor, target
):
    before = read_user_rows(migrated_cursor)

    with as_user(user_ids["inactive"]):
        response = deactivate_request(api_client, user_ids[target])

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json() == {"detail": "Forbidden"}
    assert read_user_rows(migrated_cursor) == before


def test_deactivate_user_unknown_actor(
    api_client, as_user, users_api_database, user_ids, migrated_cursor
):
    before = read_user_rows(migrated_cursor)
    unknown_user_id = max(user_ids.values()) + 1

    with as_user(unknown_user_id):
        response = deactivate_request(api_client, user_ids["worker"])

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json() == {"detail": "Authentication required"}
    assert read_user_rows(migrated_cursor) == before


def test_deactivate_user_unauthenticated(api_client, users_api_database, user_ids, monkeypatch):
    def unexpected_service_call(*args, **kwargs):
        pytest.fail("Service must not be called")

    monkeypatch.setattr("carelog.api.v1.routers.users.deactivate_user", unexpected_service_call)

    response = deactivate_request(api_client, user_ids["worker"])

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json() == {"detail": "Authentication required"}


def test_deactivate_user_outside_development_environment(api_client, user_ids, monkeypatch):
    def unexpected_service_call(*args, **kwargs):
        pytest.fail("Service must not be called")

    monkeypatch.setenv("CARELOG_DEV_USER_ID", str(user_ids["admin"]))
    monkeypatch.setattr("carelog.api.v1.routers.users.deactivate_user", unexpected_service_call)

    response = deactivate_request(api_client, user_ids["worker"])

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json() == {"detail": "Authentication required"}


def test_deactivate_missing_account(
    api_client, as_user, users_api_database, user_ids, migrated_cursor
):
    before = read_user_rows(migrated_cursor)

    with as_user(user_ids["admin"]):
        response = deactivate_request(api_client, 999999)

    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert response.json() == NOT_FOUND_BODY
    assert read_user_rows(migrated_cursor) == before


@pytest.mark.parametrize("raw_id", ["0", "-1", "abc", "1.5", "2147483648"])
def test_deactivate_rejects_invalid_id(
    api_client, as_user, users_api_database, user_ids, migrated_cursor, raw_id
):
    before = read_user_rows(migrated_cursor)

    with as_user(user_ids["admin"]):
        response = deactivate_request(api_client, raw_id)

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == {"detail": "Invalid input"}
    assert read_user_rows(migrated_cursor) == before


def test_deactivate_keeps_historical_data_readable(
    api_client, as_user, all_services_database, user_ids, migrated_cursor
):
    worker_id = user_ids["worker"]
    admin_id = user_ids["admin"]
    admin_access = user_ids.access("admin")
    worker_access = user_ids.access("worker")

    # The worker's records: a planned and a completed visit with legs, a trip,
    # an expense and a note with edit history
    client_id = add_client(admin_access, "Hilma", "Testi")
    service_id = add_service(admin_access, "Kauppa-asiointi", default_hourly_rate=Decimal("30.00"))
    planned_visit_id = add_planned_visit(
        worker_access, client_id, service_id, planned_date=date(2026, 11, 20)
    )
    completed_visit_id = add_planned_visit(
        worker_access, client_id, service_id, planned_date=date(2026, 11, 21)
    )
    complete_visit(
        worker_access, completed_visit_id, completed_date=date(2026, 11, 21), duration_minutes=60
    )
    legs = [{"start_location": "Koti", "destination": "Kauppa", "distance_km": Decimal("3.20")}]
    save_visit_trip(worker_access, completed_visit_id, legs)
    trip_id = add_trip(worker_access, client_id, "Koti", "Kauppa", Decimal("3.20"))
    expense_id = add_expense(
        worker_access, date(2026, 11, 21), Decimal("12.50"), "customer", visit_id=completed_visit_id
    )
    note_id = add_visit_note(worker_access, completed_visit_id, "Muistiinpano")
    update_visit_note(admin_access, note_id, "Muutettu muistiinpano")

    rows_before = read_all_table_rows(migrated_cursor)

    with as_user(admin_id):
        response = deactivate_request(api_client, worker_id)

    assert response.status_code == status.HTTP_204_NO_CONTENT

    # Every record of the worker is unchanged
    assert read_all_table_rows(migrated_cursor) == rows_before

    # The admin still reads the records
    with as_user(admin_id):
        planned_response = api_client.get(f"/api/v1/visits/{planned_visit_id}")
        completed_response = api_client.get(f"/api/v1/visits/{completed_visit_id}")
        trip_response = api_client.get(f"/api/v1/visits/{completed_visit_id}/trip")
        trip_record = api_client.get(f"/api/v1/trips/{trip_id}")
        expense_response = api_client.get(f"/api/v1/expenses/{expense_id}")
        note_response = api_client.get(f"/api/v1/notes/{note_id}")

    assert planned_response.status_code == status.HTTP_200_OK
    assert completed_response.status_code == status.HTTP_200_OK
    assert completed_response.json()["status"] == "completed"
    assert trip_response.status_code == status.HTTP_200_OK
    assert len(trip_response.json()["legs"]) == 1
    assert trip_record.status_code == status.HTTP_200_OK
    assert expense_response.status_code == status.HTTP_200_OK
    assert expense_response.json()["user_id"] == worker_id
    assert note_response.status_code == status.HTTP_200_OK
    assert note_response.json()["content"] == "Muutettu muistiinpano"


def test_deactivated_worker_cannot_be_given_a_visit(
    api_client, as_user, all_services_database, user_ids, migrated_cursor
):
    admin_id = user_ids["admin"]
    worker_id = user_ids["worker"]
    client_id = add_client(user_ids.access("admin"), "Hilma", "Testi")
    service_id = add_service(user_ids.access("admin"), "Kauppa-asiointi")
    visit_id = add_planned_visit(
        user_ids.access("admin"), client_id, service_id, planned_date=date(2026, 11, 20)
    )

    with as_user(admin_id):
        deactivate_response = deactivate_request(api_client, worker_id)
        change_response = api_client.patch(
            f"/api/v1/visits/{visit_id}/worker",
            json={"user_id": worker_id},
        )

    assert deactivate_response.status_code == status.HTTP_204_NO_CONTENT
    assert change_response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert change_response.json() == {"detail": "Invalid input"}

    migrated_cursor.execute("SELECT user_id FROM visits WHERE id = %s", (visit_id,))
    assert migrated_cursor.fetchone()[0] == admin_id


def test_rejected_deactivation_changes_nothing(
    api_client, as_user, users_api_database, user_ids, migrated_cursor
):
    before_users = read_user_keep_columns(migrated_cursor)
    before_flags = read_user_rows(migrated_cursor)

    with as_user(user_ids["admin"]):
        self_response = deactivate_request(api_client, user_ids["admin"])
        missing_response = deactivate_request(api_client, 999999)

    with as_user(user_ids["worker"]):
        worker_response = deactivate_request(api_client, user_ids["other_worker"])

    assert self_response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert missing_response.status_code == status.HTTP_404_NOT_FOUND
    assert worker_response.status_code == status.HTTP_403_FORBIDDEN
    assert read_user_keep_columns(migrated_cursor) == before_users
    assert read_user_rows(migrated_cursor) == before_flags


def test_deactivate_user_openapi_contract(api_client):
    document = api_client.get("/openapi.json").json()
    operation = document["paths"]["/api/v1/users/{user_id}/deactivate"]["post"]

    parameter_names = []

    for parameter in operation["parameters"]:
        parameter_names.append(parameter["name"])

    assert parameter_names == ["user_id"]
    assert "requestBody" not in operation

    responses = operation["responses"]

    assert "204" in responses
    assert "200" not in responses
    assert "content" not in responses["204"]

    schema_401 = responses["401"]["content"]["application/json"]["schema"]
    assert schema_401["$ref"].endswith("/AuthenticationRequiredResponse")

    schema_403 = responses["403"]["content"]["application/json"]["schema"]
    assert schema_403["$ref"].endswith("/ForbiddenResponse")

    schema_404 = responses["404"]["content"]["application/json"]["schema"]
    assert schema_404["$ref"].endswith("/UserNotFoundResponse")

    schema_422 = responses["422"]["content"]["application/json"]["schema"]
    assert schema_422["$ref"].endswith("/InvalidInputResponse")


def build_route_samples(ids):
    # One valid request for every operation of the API. The key is the HTTP
    # method and the path template as app.openapi() shows it. Each value is
    # (path values, query values, JSON body or None).
    admin_id = ids["admin"]
    worker_id = ids["worker"]
    client_id = ids["client"]
    service_id = ids["service"]
    visit_id = ids["planned_visit"]
    completed_id = ids["completed_visit"]
    trip_id = ids["trip"]
    delete_trip_id = ids["delete_trip"]
    note_id = ids["note"]
    expense_id = ids["expense"]
    year_month = {"start_date": "2026-11-01", "end_date": "2026-11-30"}

    return {
        ("get", "/api/v1/organization"): ({}, {}, None),
        ("get", "/api/v1/expenses"): ({}, {}, None),
        ("post", "/api/v1/expenses"): ({}, {}, {"expense_date": "2026-11-18", "amount": "5.00", "category": "company"}),
        ("get", "/api/v1/expenses/{expense_id}"): ({"expense_id": expense_id}, {}, None),
        ("patch", "/api/v1/expenses/{expense_id}"): ({"expense_id": expense_id}, {}, {"description": "Changed"}),
        ("get", "/api/v1/planning/week"): ({}, {"year": 2026, "week": 47}, None),
        ("get", "/api/v1/planning/week/summary"): ({}, {"year": 2026, "week": 47}, None),
        ("get", "/api/v1/planning/overdue"): ({}, {}, None),
        ("get", "/api/v1/visits"): ({}, {"start_date": "2026-11-01", "end_date": "2026-11-30"}, None),
        ("get", "/api/v1/visits/planned"): ({}, {}, None),
        ("post", "/api/v1/visits/planned"): ({}, {}, {"client_id": client_id, "service_id": service_id, "planned_date": "2026-11-20"}),
        ("post", "/api/v1/visits/completed"): ({}, {}, {"client_id": client_id, "service_id": service_id, "completed_date": "2026-11-20", "duration_minutes": 60}),
        ("get", "/api/v1/visits/{visit_id}"): ({"visit_id": visit_id}, {}, None),
        ("patch", "/api/v1/visits/{visit_id}"): ({"visit_id": visit_id}, {}, {"description": "Changed"}),
        ("post", "/api/v1/visits/{visit_id}/complete"): ({"visit_id": visit_id}, {}, {"completed_date": "2026-11-20", "duration_minutes": 60}),
        ("post", "/api/v1/visits/{visit_id}/cancel"): ({"visit_id": visit_id}, {}, {}),
        ("patch", "/api/v1/visits/{visit_id}/worker"): ({"visit_id": visit_id}, {}, {"user_id": admin_id}),
        ("get", "/api/v1/clients/{client_id}/visits"): ({"client_id": client_id}, {}, None),
        ("get", "/api/v1/visits/{visit_id}/trip"): ({"visit_id": completed_id}, {}, None),
        ("put", "/api/v1/visits/{visit_id}/trip"): ({"visit_id": completed_id}, {}, {"legs": [{"start_location": "Koti", "destination": "Kauppa", "distance_km": "3.20"}]}),
        ("get", "/api/v1/clients/{client_id}/trips"): ({"client_id": client_id}, {}, None),
        ("post", "/api/v1/clients/{client_id}/trips"): ({"client_id": client_id}, {}, {"start_location": "Koti", "destination": "Kauppa", "distance_km": "3.20"}),
        ("get", "/api/v1/trips/{trip_id}"): ({"trip_id": trip_id}, {}, None),
        ("patch", "/api/v1/trips/{trip_id}"): ({"trip_id": trip_id}, {}, {"distance_km": "3.50"}),
        ("delete", "/api/v1/trips/{trip_id}"): ({"trip_id": delete_trip_id}, {}, None),
        ("get", "/api/v1/visits/{visit_id}/notes"): ({"visit_id": completed_id}, {}, None),
        ("post", "/api/v1/visits/{visit_id}/notes"): ({"visit_id": completed_id}, {}, {"content": "Uusi muistiinpano"}),
        ("get", "/api/v1/notes/{note_id}"): ({"note_id": note_id}, {}, None),
        ("patch", "/api/v1/notes/{note_id}"): ({"note_id": note_id}, {}, {"content": "Muutettu"}),
        ("get", "/api/v1/clients/{client_id}/notes"): ({"client_id": client_id}, {}, None),
        ("get", "/api/v1/users"): ({}, {}, None),
        ("get", "/api/v1/users/{user_id}"): ({"user_id": admin_id}, {}, None),
        ("patch", "/api/v1/users/{user_id}"): ({"user_id": admin_id}, {}, {"role": "admin"}),
        ("post", "/api/v1/users/{user_id}/deactivate"): ({"user_id": admin_id}, {}, None),
        ("get", "/api/v1/organization/invitations"): ({}, {}, None),
        ("get", "/api/v1/clients"): ({}, {}, None),
        ("post", "/api/v1/clients"): ({}, {}, {"first_name": "Sweep", "last_name": "Client"}),
        ("get", "/api/v1/clients/{client_id}"): ({"client_id": client_id}, {}, None),
        ("get", "/api/v1/alias-clients"): ({}, {}, None),
        ("post", "/api/v1/alias-clients"): ({}, {}, {"nickname": "Sweep"}),
        ("get", "/api/v1/alias-clients/{client_id}"): ({"client_id": client_id}, {}, None),
        ("patch", "/api/v1/alias-clients/{client_id}"): ({"client_id": client_id}, {}, {"nickname": "Changed"}),
        ("post", "/api/v1/alias-clients/{client_id}/archive"): ({"client_id": client_id}, {}, None),
        ("post", "/api/v1/alias-clients/{client_id}/restore"): ({"client_id": client_id}, {}, None),
        ("patch", "/api/v1/clients/{client_id}"): ({"client_id": client_id}, {}, {"city": "Tampere"}),
        ("post", "/api/v1/clients/{client_id}/archive"): ({"client_id": client_id}, {}, None),
        ("get", "/api/v1/services"): ({}, {}, None),
        ("post", "/api/v1/services"): ({}, {}, {"name": "Sweep service"}),
        ("get", "/api/v1/services/{service_id}"): ({"service_id": service_id}, {}, None),
        ("patch", "/api/v1/services/{service_id}"): ({"service_id": service_id}, {}, {"description": "Changed"}),
        ("get", "/api/v1/reports/work-hours"): ({}, year_month, None),
        ("get", "/api/v1/reports/mileage"): ({}, year_month, None),
        ("get", "/api/v1/reports/expenses"): ({}, year_month, None),
        ("get", "/api/v1/reports/revenue"): ({}, year_month, None),
        ("get", "/api/v1/reports/clients"): ({}, year_month, None),
        ("get", "/api/v1/reports/monthly-summary"): ({}, {"year": 2026, "month": 11}, None),
        ("get", "/api/v1/reports/summary"): ({}, {"period": "month", "anchor": "2026-11-15"}, None),
        ("get", "/api/v1/reports/comparison"): ({}, {"period": "month", "anchor": "2026-11-15", "metric": "planned_visit_count", "comparison": "previous"}, None),
        ("get", "/api/v1/reports/export"): ({}, {"period": "month", "anchor": "2026-11-15"}, None),
    }


# The report engine routes of the sweep
REPORT_ENGINE_PATHS = (
    "/api/v1/reports/summary",
    "/api/v1/reports/comparison",
    "/api/v1/reports/export",
)


def test_report_engine_samples_are_valid_for_an_active_admin(
    api_client, as_user, all_services_database, user_ids, migrated_cursor
):
    # Control of the sweep below: the same requests succeed for an active
    # member, so a 403 there is the refusal of the deactivated user.
    ids = create_route_fixtures(user_ids, migrated_cursor)
    samples = build_route_samples(ids)

    with as_user(user_ids["admin"]):
        for path in REPORT_ENGINE_PATHS:
            path_values, query, body = samples[("get", path)]
            response = api_client.get(path, params=query)

            assert response.status_code == status.HTTP_200_OK, path


def fill_path(template, path_values):
    path = template

    for name in path_values:
        path = path.replace("{" + name + "}", str(path_values[name]))

    return path


def create_route_fixtures(user_ids, migrated_cursor):
    # The worker's records are made while the worker is still active.
    admin_access = user_ids.access("admin")
    worker_access = user_ids.access("worker")
    client_id = add_client(admin_access, "Hilma", "Testi")
    service_id = add_service(admin_access, "Kauppa-asiointi", default_hourly_rate=Decimal("30.00"))
    planned_visit_id = add_planned_visit(
        worker_access, client_id, service_id, planned_date=date(2026, 11, 20)
    )
    completed_visit_id = add_planned_visit(
        worker_access, client_id, service_id, planned_date=date(2026, 11, 21)
    )
    complete_visit(
        worker_access, completed_visit_id, completed_date=date(2026, 11, 21), duration_minutes=60
    )
    trip_id = add_trip(worker_access, client_id, "Koti", "Kauppa", Decimal("3.20"))
    delete_trip_id = add_trip(worker_access, client_id, "Koti", "Kirjasto", Decimal("1.10"))
    expense_id = add_expense(
        worker_access, date(2026, 11, 21), Decimal("12.50"), "customer", visit_id=completed_visit_id
    )
    note_id = add_visit_note(worker_access, completed_visit_id, "Muistiinpano")

    return {
        "admin": user_ids["admin"],
        "worker": user_ids["worker"],
        "client": client_id,
        "service": service_id,
        "planned_visit": planned_visit_id,
        "completed_visit": completed_visit_id,
        "trip": trip_id,
        "delete_trip": delete_trip_id,
        "expense": expense_id,
        "note": note_id,
    }


def test_deactivated_user_gets_forbidden_on_every_api_route(
    api_client, as_user, all_services_database, user_ids, migrated_cursor
):
    ids = create_route_fixtures(user_ids, migrated_cursor)

    with as_user(user_ids["admin"]):
        deactivate_response = deactivate_request(api_client, user_ids["worker"])

    assert deactivate_response.status_code == status.HTTP_204_NO_CONTENT

    document = api_client.get("/openapi.json").json()
    samples = build_route_samples(ids)

    # The reviewed exemptions: the public routes of PUBLIC_ROUTES under
    # /api/v1, the session-only routes, the token routes and the organization
    # routes that need the runtime. Method names are lower case here, as in the
    # OpenAPI document.
    exempt_operations = list(SESSION_ONLY_ROUTES)
    exempt_operations.extend(TOKEN_ONLY_ROUTES)
    exempt_operations.extend(RUNTIME_ORGANIZATION_ROUTES)
    for public_method, public_path in PUBLIC_ROUTES:
        if public_path.startswith("/api/v1/"):
            exempt_operations.append((public_method.lower(), public_path))

    # Every other route of the application must have a sample; health and
    # ready are the only routes outside /api/v1 and they are not protected.
    operations = []
    exempt_found = []
    unprotected_paths = []

    for path, item in document["paths"].items():
        if not path.startswith("/api/v1/"):
            unprotected_paths.append(path)
            continue

        for method in item:
            if method in HTTP_METHODS:
                if (method, path) in exempt_operations:
                    exempt_found.append((method, path))
                else:
                    operations.append((method, path))

    assert sorted(unprotected_paths) == ["/health", "/ready"]
    # Every exemption is a real route, so a stale entry cannot hide a gap.
    assert sorted(exempt_found) == sorted(exempt_operations)
    assert sorted(operations) == sorted(samples)

    failures = []

    with as_user(user_ids["worker"]):
        for method, template in operations:
            path_values, query, body = samples[(method, template)]
            response = api_client.request(
                method.upper(),
                fill_path(template, path_values),
                params=query or None,
                json=body,
            )

            if response.status_code != status.HTTP_403_FORBIDDEN:
                failures.append((method.upper(), template, response.status_code))
            elif response.json() != {"detail": "Forbidden"}:
                failures.append((method.upper(), template, response.text))

    assert failures == []


def test_deactivate_user_concurrent_admins_deactivating_each_other(
    migrated_cursor, connect_to_test_postgres, users_api_database, user_ids
):
    # The lock makes one call wait until the other has committed
    admin_id = user_ids["admin"]
    second_admin_id = insert_member(
        migrated_cursor, user_ids.organization_id, "second.admin.test@example.com", "admin"
    )
    database = migrated_cursor.connection.info.dbname
    holder = hold_user_administration_lock(
        connect_to_test_postgres, database, user_ids.organization_id
    )

    first_thread, _, first_outcome = start_in_thread(
        deactivate_user, user_ids.access("admin"), second_admin_id
    )
    second_thread, _, second_outcome = start_in_thread(
        deactivate_user, make_access(second_admin_id, user_ids.organization_id), admin_id
    )

    try:
        wait_until_lock_waiters(migrated_cursor, 2)
    finally:
        holder.commit()
        holder.close()
        first_thread.join()
        second_thread.join()

    succeeded = 0
    losers = []

    for outcome in [first_outcome, second_outcome]:
        if "error" in outcome:
            losers.append(outcome["error"])
        else:
            succeeded += 1

    assert succeeded == 1
    assert len(losers) == 1
    assert isinstance(losers[0], OrganizationAccessDeniedError)
    assert count_active_admins(migrated_cursor) == 1


def test_deactivate_user_races_with_role_demotion_of_other_admin(
    migrated_cursor, connect_to_test_postgres, users_api_database, user_ids
):
    # One admin deactivates the other while the other demotes the first
    admin_id = user_ids["admin"]
    second_admin_id = insert_member(
        migrated_cursor, user_ids.organization_id, "second.admin.test@example.com", "admin"
    )
    database = migrated_cursor.connection.info.dbname
    holder = hold_user_administration_lock(
        connect_to_test_postgres, database, user_ids.organization_id
    )

    deactivate_thread, _, deactivate_outcome = start_in_thread(
        deactivate_user, user_ids.access("admin"), second_admin_id
    )
    demote_thread, _, demote_outcome = start_in_thread(
        update_user, make_access(second_admin_id, user_ids.organization_id), admin_id, {"role": "worker"}
    )

    try:
        wait_until_lock_waiters(migrated_cursor, 2)
    finally:
        holder.commit()
        holder.close()
        deactivate_thread.join()
        demote_thread.join()

    succeeded = 0
    losers = []

    for outcome in [deactivate_outcome, demote_outcome]:
        if "error" in outcome:
            losers.append(outcome["error"])
        else:
            succeeded += 1

    # Whichever call runs first, the other one sees its change and fails
    assert succeeded == 1
    assert len(losers) == 1
    assert isinstance(losers[0], (OrganizationAccessDeniedError, AdminRequiredError))
    assert count_active_admins(migrated_cursor) >= 1


def test_concurrent_repeated_deactivation_succeeds_for_both_calls(
    migrated_cursor, connect_to_test_postgres, users_api_database, user_ids
):
    admin_id = user_ids["admin"]
    worker_id = user_ids["worker"]
    database = migrated_cursor.connection.info.dbname
    holder = hold_user_administration_lock(
        connect_to_test_postgres, database, user_ids.organization_id
    )

    first_thread, _, first_outcome = start_in_thread(
        deactivate_user, user_ids.access("admin"), worker_id
    )
    second_thread, _, second_outcome = start_in_thread(
        deactivate_user, user_ids.access("admin"), worker_id
    )

    try:
        wait_until_lock_waiters(migrated_cursor, 2)
    finally:
        holder.commit()
        holder.close()
        first_thread.join()
        second_thread.join()

    # The second call finds the membership already inactive and still succeeds
    assert first_outcome["result"] is True
    assert second_outcome["result"] is True
    assert read_membership_state(migrated_cursor, user_ids.organization_id, worker_id)[0] is False
    assert read_is_active(migrated_cursor, worker_id) is True


def test_deactivate_user_with_application_account(
    api_client, as_user, app_database, app_users, monkeypatch
):
    # The service runs with the restricted application database role
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    monkeypatch.setattr("carelog.services.users.get_postgres_connection", connect_as_app)

    with as_user(app_users["admin"]):
        response = deactivate_request(api_client, app_users["worker"])
        self_response = deactivate_request(api_client, app_users["admin"])

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert read_membership_state(cursor, app_users.organization_id, app_users["worker"])[0] is False
    assert read_is_active(cursor, app_users["worker"]) is True

    assert self_response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert read_membership_state(cursor, app_users.organization_id, app_users["admin"])[0] is True
    assert read_is_active(cursor, app_users["admin"]) is True

    with as_user(app_users["worker"]):
        forbidden = api_client.get(USERS_URL)

    assert forbidden.status_code == status.HTTP_403_FORBIDDEN
    assert forbidden.json() == {"detail": "Forbidden"}

    # The application account still cannot delete a user
    connection = connect_as_app()
    connection.autocommit = True

    with connection, connection.cursor() as app_cursor:
        assert_postgres_error(
            app_cursor, psycopg.errors.InsufficientPrivilege,
            "DELETE FROM users WHERE id = %s", (app_users["worker"],),
        )

    assert count_users(cursor) == 4


# ORGANIZATION ISOLATION (SEC-V1-02)


@pytest.fixture
def other_organization(migrated_cursor, user_ids):
    # A second organization with its own admin and worker
    organization_id = insert_organization(migrated_cursor, "Other organization")
    admin_id = insert_member(
        migrated_cursor, organization_id, "other.org.admin.test@example.com", "admin"
    )
    worker_id = insert_member(
        migrated_cursor, organization_id, "other.org.worker.test@example.com", "worker"
    )

    return {"id": organization_id, "admin": admin_id, "worker": worker_id}


def test_list_users_shows_only_the_members_of_the_organization(
    api_client, as_user, users_api_database, user_ids, other_organization
):
    with as_user(user_ids["admin"]):
        own_response = api_client.get(USERS_URL)

    with as_user(other_organization["admin"], other_organization["id"]):
        other_response = api_client.get(USERS_URL)

    assert own_response.status_code == status.HTTP_200_OK
    assert collect_ids(own_response.json()) == pick_user_ids(
        user_ids, ["admin", "worker", "other_worker", "inactive"]
    )

    assert other_response.status_code == status.HTTP_200_OK
    assert collect_ids(other_response.json()) == [
        other_organization["admin"],
        other_organization["worker"],
    ]


def test_users_of_another_organization_are_not_found_and_not_changed(
    api_client, as_user, users_api_database, user_ids, migrated_cursor, other_organization
):
    foreign_id = other_organization["worker"]
    foreign_admin_id = other_organization["admin"]
    before = read_user_rows(migrated_cursor)
    memberships_before = read_memberships(migrated_cursor)

    with as_user(user_ids["admin"]):
        read_response = api_client.get(user_url(foreign_id))
        update_response = patch_user(api_client, foreign_id, {"role": "admin"})
        role_response = patch_user(api_client, foreign_admin_id, {"role": "worker"})
        deactivate_response = deactivate_request(api_client, foreign_id)
        missing_response = api_client.get(user_url(999999))

    # The same answer as for an account that does not exist
    assert read_response.status_code == status.HTTP_404_NOT_FOUND
    assert read_response.json() == NOT_FOUND_BODY
    assert read_response.text == missing_response.text
    assert update_response.status_code == status.HTTP_404_NOT_FOUND
    assert update_response.json() == NOT_FOUND_BODY
    assert role_response.status_code == status.HTTP_404_NOT_FOUND
    assert deactivate_response.status_code == status.HTTP_404_NOT_FOUND
    assert deactivate_response.json() == NOT_FOUND_BODY

    assert read_user_rows(migrated_cursor) == before
    assert read_memberships(migrated_cursor) == memberships_before


def test_admin_cannot_use_the_users_api_of_an_organization_without_membership(
    api_client, as_user, users_api_database, user_ids, migrated_cursor, other_organization
):
    before = read_user_rows(migrated_cursor)
    memberships_before = read_memberships(migrated_cursor)

    # An admin of the test organization, but the request is for the other one
    with as_user(user_ids["admin"], other_organization["id"]):
        list_response = api_client.get(USERS_URL)
        read_response = api_client.get(user_url(other_organization["worker"]))
        update_response = patch_user(
            api_client, other_organization["worker"], {"role": "admin"}
        )
        deactivate_response = deactivate_request(api_client, other_organization["worker"])

    for response in (
        list_response,
        read_response,
        update_response,
        deactivate_response,
    ):
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json() == {"detail": "Forbidden"}

    assert read_user_rows(migrated_cursor) == before
    assert read_memberships(migrated_cursor) == memberships_before


def test_worker_of_another_organization_reads_only_their_own_account(
    api_client, as_user, users_api_database, user_ids, other_organization
):
    with as_user(other_organization["worker"], other_organization["id"]):
        own_response = api_client.get(user_url(other_organization["worker"]))
        foreign_response = api_client.get(user_url(user_ids["worker"]))

    assert own_response.status_code == status.HTTP_200_OK
    assert own_response.json()["id"] == other_organization["worker"]
    assert foreign_response.status_code == status.HTTP_404_NOT_FOUND
    assert foreign_response.json() == NOT_FOUND_BODY


def test_role_belongs_to_the_membership_of_the_organization(
    api_client, as_user, users_api_database, user_ids, migrated_cursor, other_organization
):
    # The worker of the test organization is also an admin of the other one.
    # Changing the role in one organization does not change the other.
    worker_id = user_ids["worker"]
    insert_membership(migrated_cursor, other_organization["id"], worker_id, "admin")

    with as_user(user_ids["admin"]):
        response = patch_user(api_client, worker_id, {"role": "admin"})

    assert response.status_code == status.HTTP_204_NO_CONTENT

    migrated_cursor.execute(
        "SELECT organization_id, role FROM organization_memberships "
        "WHERE user_id = %s ORDER BY organization_id",
        (worker_id,),
    )
    assert migrated_cursor.fetchall() == [
        (user_ids.organization_id, "admin"),
        (other_organization["id"], "admin"),
    ]

    with as_user(user_ids["admin"]):
        back_response = patch_user(api_client, worker_id, {"role": "worker"})

    assert back_response.status_code == status.HTTP_204_NO_CONTENT

    migrated_cursor.execute(
        "SELECT organization_id, role FROM organization_memberships "
        "WHERE user_id = %s ORDER BY organization_id",
        (worker_id,),
    )
    assert migrated_cursor.fetchall() == [
        (user_ids.organization_id, "worker"),
        (other_organization["id"], "admin"),
    ]


def test_shared_account_data_cannot_be_changed_by_one_organization(
    api_client, as_user, users_api_database, user_ids, migrated_cursor, other_organization
):
    # The email and the name of an account are shared by all of its
    # organizations, so no admin can rewrite them (SEC-V1-04): the request is
    # refused as invalid input, also when the account has a second membership.
    worker_id = user_ids["worker"]
    insert_membership(migrated_cursor, other_organization["id"], worker_id, "worker")
    before = read_user_rows(migrated_cursor)

    with as_user(user_ids["admin"]):
        response = patch_user(api_client, worker_id, {"display_name": "Rewritten"})

    with as_user(other_organization["admin"], other_organization["id"]):
        other_response = patch_user(api_client, worker_id, {"email": "rewritten@example.com"})

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == {"detail": "Invalid input"}
    assert other_response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert other_response.json() == {"detail": "Invalid input"}
    assert read_user_rows(migrated_cursor) == before


def test_deactivation_ends_only_the_membership_of_the_organization(
    api_client, as_user, users_api_database, user_ids, migrated_cursor, other_organization
):
    worker_id = user_ids["worker"]
    insert_membership(migrated_cursor, other_organization["id"], worker_id, "worker")

    with as_user(user_ids["admin"]):
        response = deactivate_request(api_client, worker_id)

    assert response.status_code == status.HTTP_204_NO_CONTENT

    # The account stays active for the other organization
    assert read_is_active(migrated_cursor, worker_id) is True

    migrated_cursor.execute(
        "SELECT organization_id, is_active FROM organization_memberships "
        "WHERE user_id = %s ORDER BY organization_id",
        (worker_id,),
    )
    assert migrated_cursor.fetchall() == [
        (user_ids.organization_id, False),
        (other_organization["id"], True),
    ]

    # The membership is gone, so the worker cannot act in the test organization
    with as_user(worker_id):
        refused = api_client.get(user_url(worker_id))

    assert refused.status_code == status.HTTP_403_FORBIDDEN
    assert refused.json() == {"detail": "Forbidden"}

    with as_user(worker_id, other_organization["id"]):
        allowed = api_client.get(user_url(worker_id))

    assert allowed.status_code == status.HTTP_200_OK


def test_last_active_admin_rule_is_per_organization(
    api_client, as_user, users_api_database, user_ids, migrated_cursor, other_organization
):
    # The admin of the other organization does not count in this one
    admin_id = user_ids["admin"]
    insert_membership(migrated_cursor, other_organization["id"], admin_id, "admin")
    before = read_memberships(migrated_cursor)

    with as_user(admin_id):
        response = patch_user(api_client, admin_id, {"role": "worker"})

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == {"detail": "Invalid input"}
    assert read_memberships(migrated_cursor) == before
