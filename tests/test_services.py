from decimal import Decimal

import pytest

from carelog.services.services import (
    add_service,
    get_service,
    get_services,
    update_service,
)
from carelog.services.exceptions import AdminRequiredError, InputValidationError
from tests.postgres_helpers import (
    insert_membership,
    insert_user,
    make_access,
    patch_authorization,
)


@pytest.fixture(autouse=True)
def block_real_database(monkeypatch):

    # A test that does not replace the connection with the test database
    # must never reach the real database.

    def connection_not_allowed():
        raise RuntimeError("Unexpected database connection in a test")

    monkeypatch.setattr(
        "carelog.services.services.get_postgres_connection",
        connection_not_allowed
    )


def test_add_service_rejects_empty_name():
    with pytest.raises(ValueError):
        add_service(make_access(1, 1), "")


def test_add_service_rejects_spaces_name():
    with pytest.raises(ValueError):
        add_service(make_access(1, 1), "   ")


def test_add_service_rejects_invalid_name_type():
    with pytest.raises(ValueError):
        add_service(make_access(1, 1), 123)


def test_add_service_rejects_long_name():
    with pytest.raises(ValueError):
        add_service(make_access(1, 1), "A" * 151)


def test_add_service_rejects_invalid_description():
    with pytest.raises(ValueError):
        add_service(make_access(1, 1), "Kaupassa käynti", description=123)


def test_add_service_rejects_negative_rate():
    with pytest.raises(ValueError):
        add_service(make_access(1, 1), "Kaupassa käynti", default_hourly_rate=-10)


def test_add_service_rejects_boolean_rate():
    with pytest.raises(ValueError):
        add_service(make_access(1, 1), "Kaupassa käynti", default_hourly_rate=True)


def test_add_service_rejects_infinite_rate():
    with pytest.raises(ValueError):
        add_service(make_access(1, 1), "Kaupassa käynti", default_hourly_rate=float("inf"))


def test_add_service_rejects_nan_rate():
    with pytest.raises(ValueError):
        add_service(make_access(1, 1), "Kaupassa käynti", default_hourly_rate=float("nan"))


def test_add_service_rejects_too_many_decimals():
    with pytest.raises(ValueError):
        add_service(
            make_access(1, 1),
            "Kaupassa käynti",
            default_hourly_rate=Decimal("35.555")
        )


def test_add_service_rejects_rate_over_limit():
    with pytest.raises(ValueError):
        add_service(
            make_access(1, 1),
            "Kaupassa käynti",
            default_hourly_rate=Decimal("100000000.00")
        )


def test_add_service_saves_to_database(
    postgres_cursor_with_clients_and_services,
    user_ids,
    connect_to_test_postgres,
    monkeypatch
):
    cursor = postgres_cursor_with_clients_and_services

    cursor.execute("SELECT current_database()")
    database = cursor.fetchone()[0]

    def get_test_connection():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr(
        "carelog.services.services.get_postgres_connection",
        get_test_connection
    )

    service_id = add_service(
        user_ids.access("admin"),
        "  Kaupassa käynti  ",
        "  Asiointiapu  ",
        Decimal("35.50")
    )

    cursor.execute(
        """
        SELECT name, description, default_hourly_rate
        FROM services
        WHERE id = %s
        """,
        (service_id,)
    )

    result = cursor.fetchone()

    assert result == (
        "Kaupassa käynti",
        "Asiointiapu",
        Decimal("35.50")
    )


def test_add_service_saves_null_values(
    postgres_cursor_with_clients_and_services,
    user_ids,
    connect_to_test_postgres,
    monkeypatch
):
    cursor = postgres_cursor_with_clients_and_services

    cursor.execute("SELECT current_database()")
    database = cursor.fetchone()[0]

    def get_test_connection():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr(
        "carelog.services.services.get_postgres_connection",
        get_test_connection
    )

    service_id = add_service(user_ids.access("admin"), "Ulkoilu")

    cursor.execute(
        """
        SELECT description, default_hourly_rate
        FROM services
        WHERE id = %s
        """,
        (service_id,)
    )

    assert cursor.fetchone() == (None, None)


def test_add_service_rolls_back_on_error(
    postgres_cursor_with_clients_and_services,
    user_ids,
    connect_to_test_postgres,
    monkeypatch
):
    cursor = postgres_cursor_with_clients_and_services

    cursor.execute("SELECT current_database()")
    database = cursor.fetchone()[0]

    def get_test_connection():
        return connect_to_test_postgres(database=database)

    def insert_then_fail(
        cursor,
        organization_id,
        created_by_user_id,
        name,
        description,
        default_hourly_rate
    ):
        cursor.execute(
            "INSERT INTO services (organization_id, name, created_by_user_id) VALUES (%s, %s, %s)",
            (organization_id, name, created_by_user_id)
        )

        raise RuntimeError("Simulated insert failure")

    monkeypatch.setattr(
        "carelog.services.services.get_postgres_connection",
        get_test_connection
    )

    monkeypatch.setattr(
        "carelog.services.services.insert_service",
        insert_then_fail
    )

    with pytest.raises(RuntimeError):
        add_service(user_ids.access("admin"), "Ulkoilu")

    cursor.execute(
        "SELECT COUNT(*) FROM services WHERE name = %s",
        ("Ulkoilu",)
    )

    assert cursor.fetchone()[0] == 0



def test_add_service_rejects_worker(
    postgres_cursor_with_clients_and_services,
    user_ids,
    connect_to_test_postgres,
    monkeypatch
):
    # Regression test: only an admin may create services. Both workers
    # are active, so an active worker must be rejected, and nothing may
    # be saved.

    cursor = postgres_cursor_with_clients_and_services

    cursor.execute("SELECT current_database()")
    database = cursor.fetchone()[0]

    def get_test_connection():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr(
        "carelog.services.services.get_postgres_connection",
        get_test_connection
    )

    for worker_name in ("worker", "other_worker"):
        with pytest.raises(PermissionError, match="Only an admin can create services"):
            add_service(
                user_ids.access(worker_name),
                "Ulkoilu",
                "Asiointiapu",
                Decimal("35.50")
            )

    # The rejected operations saved nothing
    cursor.execute("SELECT COUNT(*) FROM services")

    assert cursor.fetchone()[0] == 0



# GET SERVICE TESTS


def test_get_service_rejects_invalid_id_type():
    with pytest.raises(ValueError):
        get_service(make_access(1, 1), "123")


def test_get_service_rejects_none_id():
    with pytest.raises(ValueError):
        get_service(make_access(1, 1), None)


def test_get_service_rejects_boolean_id():
    with pytest.raises(ValueError):
        get_service(make_access(1, 1), True)


def test_get_service_rejects_zero_id():
    with pytest.raises(ValueError):
        get_service(make_access(1, 1), 0)


def test_get_service_rejects_negative_id():
    with pytest.raises(ValueError):
        get_service(make_access(1, 1), -1)


def test_get_service_returns_service(
    postgres_cursor_with_clients_and_services,
    user_ids,
    connect_to_test_postgres,
    monkeypatch
):
    cursor = postgres_cursor_with_clients_and_services

    cursor.execute("SELECT current_database()")
    database = cursor.fetchone()[0]

    def get_test_connection():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr(
        "carelog.services.services.get_postgres_connection",
        get_test_connection
    )

    cursor.execute(
        """
        INSERT INTO services (organization_id,
            name,
            description,
            default_hourly_rate, created_by_user_id
        )
        VALUES (%s, %s, %s, %s, %s)
        RETURNING id
        """,
        (user_ids.organization_id, "Kaupassa käynti", "Asiointiapu", Decimal("35.50"), user_ids["worker"])
    )

    service_id = cursor.fetchone()[0]

    service = get_service(user_ids.access("worker"), service_id)

    assert isinstance(service, dict)
    assert service["id"] == service_id
    assert service["name"] == "Kaupassa käynti"
    assert service["description"] == "Asiointiapu"
    assert service["default_hourly_rate"] == Decimal("35.50")


def test_get_service_returns_none_if_not_found(
    postgres_cursor_with_clients_and_services,
    user_ids,
    connect_to_test_postgres,
    monkeypatch
):
    cursor = postgres_cursor_with_clients_and_services

    cursor.execute("SELECT current_database()")
    database = cursor.fetchone()[0]

    def get_test_connection():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr(
        "carelog.services.services.get_postgres_connection",
        get_test_connection
    )

    service = get_service(user_ids.access("worker"), 999999)

    assert service is None


def test_get_service_closes_connection_on_error(monkeypatch):

    class FakeCursor:
        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    class FakeConnection:
        def __init__(self):
            self.test_cursor = FakeCursor()
            self.closed = False

        def cursor(self):
            return self.test_cursor

        def close(self):
            self.closed = True

    connection = FakeConnection()

    def get_test_connection():
        return connection

    def select_then_fail(cursor, organization_id, service_id):
        raise RuntimeError("Simulated select failure")

    monkeypatch.setattr(
        "carelog.services.services.get_postgres_connection",
        get_test_connection
    )

    patch_authorization(monkeypatch, "carelog.services.services")

    monkeypatch.setattr(
        "carelog.services.services.select_service",
        select_then_fail
    )

    with pytest.raises(RuntimeError, match="Simulated select failure"):
        get_service(make_access(1, 1), 1)

    assert connection.test_cursor.closed is True
    assert connection.closed is True



# GET SERVICES TESTS


def test_get_services_returns_empty_list(
    postgres_cursor_with_clients_and_services,
    user_ids,
    connect_to_test_postgres,
    monkeypatch
):
    cursor = postgres_cursor_with_clients_and_services

    cursor.execute("SELECT current_database()")
    database = cursor.fetchone()[0]

    def get_test_connection():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr(
        "carelog.services.services.get_postgres_connection",
        get_test_connection
    )

    services = get_services(user_ids.access("worker"))

    assert services == []


def test_get_services_returns_sorted_services(
    postgres_cursor_with_clients_and_services,
    user_ids,
    connect_to_test_postgres,
    monkeypatch
):
    cursor = postgres_cursor_with_clients_and_services

    cursor.execute("SELECT current_database()")
    database = cursor.fetchone()[0]

    def get_test_connection():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr(
        "carelog.services.services.get_postgres_connection",
        get_test_connection
    )

    cursor.execute(
        """
        INSERT INTO services (organization_id,
            name,
            description,
            default_hourly_rate, created_by_user_id
        )
        VALUES (%s, %s, %s, %s, %s)
        """,
        (user_ids.organization_id, "Ulkoilu", None, None, user_ids["worker"])
    )

    cursor.execute(
        """
        INSERT INTO services (organization_id,
            name,
            description,
            default_hourly_rate, created_by_user_id
        )
        VALUES (%s, %s, %s, %s, %s)
        """,
        (user_ids.organization_id, "Apteekkiasiointi", "Lääkkeiden nouto", Decimal("35.00"), user_ids["worker"])
    )

    cursor.execute(
        """
        INSERT INTO services (organization_id,
            name,
            description,
            default_hourly_rate, created_by_user_id
        )
        VALUES (%s, %s, %s, %s, %s)
        """,
        (user_ids.organization_id, "Kaupassa käynti", "Asiointiapu", Decimal("40.00"), user_ids["worker"])
    )

    services = get_services(user_ids.access("worker"))

    assert len(services) == 3

    assert services[0]["name"] == "Apteekkiasiointi"
    assert services[1]["name"] == "Kaupassa käynti"
    assert services[2]["name"] == "Ulkoilu"

    assert isinstance(services[0]["id"], int)
    assert services[0]["description"] == "Lääkkeiden nouto"
    assert services[0]["default_hourly_rate"] == Decimal("35.00")

    assert services[2]["description"] is None
    assert services[2]["default_hourly_rate"] is None


def test_get_services_closes_connection_on_error(monkeypatch):

    class FakeCursor:
        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    class FakeConnection:
        def __init__(self):
            self.test_cursor = FakeCursor()
            self.closed = False

        def cursor(self):
            return self.test_cursor

        def close(self):
            self.closed = True

    connection = FakeConnection()

    def get_test_connection():
        return connection

    def select_then_fail(cursor, organization_id):
        raise RuntimeError("Simulated select failure")

    monkeypatch.setattr(
        "carelog.services.services.get_postgres_connection",
        get_test_connection
    )

    patch_authorization(monkeypatch, "carelog.services.services")

    monkeypatch.setattr(
        "carelog.services.services.select_services",
        select_then_fail
    )

    with pytest.raises(RuntimeError, match="Simulated select failure"):
        get_services(make_access(1, 1))

    assert connection.test_cursor.closed is True
    assert connection.closed is True



# UPDATE SERVICE TESTS


def test_update_service_rejects_invalid_id():
    with pytest.raises(ValueError):
        update_service(make_access(1, 1), "123", {"name": "Ulkoilu"})


def test_update_service_rejects_boolean_id():
    with pytest.raises(ValueError):
        update_service(make_access(1, 1), True, {"name": "Ulkoilu"})


def test_update_service_rejects_empty_changes():
    with pytest.raises(ValueError):
        update_service(make_access(1, 1), 1, {})


def test_update_service_rejects_invalid_field():
    with pytest.raises(ValueError):
        update_service(make_access(1, 1), 1, {"id": 5})


def test_update_service_rejects_empty_name():
    with pytest.raises(ValueError):
        update_service(make_access(1, 1), 1, {"name": "   "})


def test_update_service_rejects_invalid_description():
    with pytest.raises(ValueError):
        update_service(make_access(1, 1), 1, {"description": 123})


def test_update_service_rejects_negative_rate():
    with pytest.raises(ValueError):
        update_service(make_access(1, 1), 1, {"default_hourly_rate": -10})


def test_update_service_changes_name_and_rate(
    postgres_cursor_with_clients_and_services,
    user_ids,
    connect_to_test_postgres,
    monkeypatch
):
    cursor = postgres_cursor_with_clients_and_services

    cursor.execute("SELECT current_database()")
    database = cursor.fetchone()[0]

    def get_test_connection():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr(
        "carelog.services.services.get_postgres_connection",
        get_test_connection
    )

    cursor.execute(
        """
        INSERT INTO services (organization_id,
            name,
            description,
            default_hourly_rate, created_by_user_id
        )
        VALUES (%s, %s, %s, %s, %s)
        RETURNING id
        """,
        (user_ids.organization_id, "Kaupassa käynti", "Asiointiapu", Decimal("35.50"), user_ids["worker"])
    )

    service_id = cursor.fetchone()[0]

    original = get_service(user_ids.access("worker"), service_id)
    with pytest.raises(PermissionError, match="Only an admin can change the hourly rate"):
        update_service(
            user_ids.access("worker"), service_id,
            {"name": "Apteekkiasiointi", "default_hourly_rate": Decimal("40.25")},
        )
    assert get_service(user_ids.access("worker"), service_id) == original

    updated = update_service(
        user_ids.access("admin"),
        service_id,
        {
            "name": "  Apteekkiasiointi  ",
            "default_hourly_rate": Decimal("40.25")
        }
    )

    assert updated is True

    cursor.execute(
        """
        SELECT name, description, default_hourly_rate
        FROM services
        WHERE id = %s
        """,
        (service_id,)
    )

    # The description was not given, so it must stay the same
    assert cursor.fetchone() == (
        "Apteekkiasiointi",
        "Asiointiapu",
        Decimal("40.25")
    )


def test_update_service_clears_description_and_rate(
    postgres_cursor_with_clients_and_services,
    user_ids,
    connect_to_test_postgres,
    monkeypatch
):
    cursor = postgres_cursor_with_clients_and_services

    cursor.execute("SELECT current_database()")
    database = cursor.fetchone()[0]

    def get_test_connection():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr(
        "carelog.services.services.get_postgres_connection",
        get_test_connection
    )

    cursor.execute(
        """
        INSERT INTO services (organization_id,
            name,
            description,
            default_hourly_rate, created_by_user_id
        )
        VALUES (%s, %s, %s, %s, %s)
        RETURNING id
        """,
        (user_ids.organization_id, "Kaupassa käynti", "Asiointiapu", Decimal("35.50"), user_ids["worker"])
    )

    service_id = cursor.fetchone()[0]

    original = get_service(user_ids.access("worker"), service_id)
    with pytest.raises(PermissionError, match="Only an admin can change the hourly rate"):
        update_service(user_ids.access("worker"), service_id, {"default_hourly_rate": None})
    assert get_service(user_ids.access("worker"), service_id) == original

    updated = update_service(
        user_ids.access("admin"),
        service_id,
        {
            "description": None,
            "default_hourly_rate": None
        }
    )

    assert updated is True

    cursor.execute(
        """
        SELECT name, description, default_hourly_rate
        FROM services
        WHERE id = %s
        """,
        (service_id,)
    )

    assert cursor.fetchone() == ("Kaupassa käynti", None, None)


def test_update_service_returns_false_if_not_found(
    postgres_cursor_with_clients_and_services,
    user_ids,
    connect_to_test_postgres,
    monkeypatch
):
    cursor = postgres_cursor_with_clients_and_services

    cursor.execute("SELECT current_database()")
    database = cursor.fetchone()[0]

    def get_test_connection():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr(
        "carelog.services.services.get_postgres_connection",
        get_test_connection
    )

    updated = update_service(
        user_ids.access("worker"),
        999999,
        {"name": "Ulkoilu"}
    )

    assert updated is False


def test_update_service_rolls_back_on_error(
    postgres_cursor_with_clients_and_services,
    user_ids,
    connect_to_test_postgres,
    monkeypatch
):
    cursor = postgres_cursor_with_clients_and_services

    cursor.execute("SELECT current_database()")
    database = cursor.fetchone()[0]

    def get_test_connection():
        return connect_to_test_postgres(database=database)

    def update_then_fail(cursor, organization_id, updated_by_user_id, service_id, changes):
        cursor.execute(
            """
            UPDATE services
            SET name = %s
            WHERE id = %s
            """,
            ("Ulkoilu", service_id)
        )

        raise RuntimeError("Simulated update failure")

    monkeypatch.setattr(
        "carelog.services.services.get_postgres_connection",
        get_test_connection
    )

    monkeypatch.setattr(
        "carelog.services.services.update_service_record",
        update_then_fail
    )

    cursor.execute(
        "INSERT INTO services (organization_id, name, created_by_user_id) VALUES (%s, %s, %s) RETURNING id",
        (user_ids.organization_id, "Kaupassa käynti", user_ids["worker"])
    )

    service_id = cursor.fetchone()[0]

    with pytest.raises(RuntimeError, match="Simulated update failure"):
        update_service(user_ids.access("worker"), service_id, {"name": "Ulkoilu"})

    cursor.execute(
        "SELECT name FROM services WHERE id = %s",
        (service_id,)
    )

    assert cursor.fetchone()[0] == "Kaupassa käynti"


def test_update_service_closes_connection_on_error(monkeypatch):

    class FakeCursor:
        def execute(self, query, params=None):
            # The transaction runner sets the statement timeout first.
            return None

        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    class FakeConnection:
        def __init__(self):
            self.test_cursor = FakeCursor()
            self.closed = False
            self.rolled_back = False

        def cursor(self):
            return self.test_cursor

        def rollback(self):
            self.rolled_back = True

        def close(self):
            self.closed = True

    connection = FakeConnection()

    def get_test_connection():
        return connection

    # The fake cursor cannot run the user check, so it is replaced
    patch_authorization(monkeypatch, "carelog.services.services")

    def update_then_fail(cursor, organization_id, updated_by_user_id, service_id, changes):
        raise RuntimeError("Simulated update failure")

    monkeypatch.setattr(
        "carelog.services.services.get_postgres_connection",
        get_test_connection
    )

    monkeypatch.setattr(
        "carelog.services.services.update_service_record",
        update_then_fail
    )

    with pytest.raises(RuntimeError, match="Simulated update failure"):
        update_service(make_access(1, 1), 1, {"name": "Ulkoilu"})

    # The runner closes the connection, which closes its cursors.
    assert connection.rolled_back is True
    assert connection.closed is True


# API EXCEPTION CONTRACT TESTS


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"name": None},
        {"name": ""},
        {"name": 123},
        {"field": "value"},
        {"default_hourly_rate": Decimal("35.555")},
    ],
    ids=[
        "empty-changes", "null-name", "empty-name", "numeric-name",
        "unknown-field", "three-decimals-rate",
    ],
)
def test_update_service_rejects_invalid_changes_as_input_validation_error(
    changes
):
    # Every change validation failure of update_service must use
    # InputValidationError, which the API layer maps to 422 without a
    # generic ValueError handler.
    with pytest.raises(InputValidationError):
        update_service(make_access(1, 1), 1, changes)


def test_update_service_rate_change_requires_admin_error(
    postgres_cursor_with_clients_and_services,
    user_ids,
    connect_to_test_postgres,
    monkeypatch
):
    cursor = postgres_cursor_with_clients_and_services

    cursor.execute("SELECT current_database()")
    database = cursor.fetchone()[0]

    def get_test_connection():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr(
        "carelog.services.services.get_postgres_connection",
        get_test_connection
    )

    cursor.execute(
        """
        INSERT INTO services (organization_id, name, default_hourly_rate, created_by_user_id)
        VALUES (%s, 'Kaupassa käynti', %s, %s)
        RETURNING id
        """,
        (user_ids.organization_id, Decimal("35.50"), user_ids["admin"])
    )
    service_id = cursor.fetchone()[0]

    # A worker may not change or clear the rate, and the rejection must
    # use AdminRequiredError, which the API layer maps to 403. An
    # unauthorized field rejects the whole update.
    with pytest.raises(
        AdminRequiredError, match="Only an admin can change the hourly rate"
    ):
        update_service(
            user_ids.access("worker"), service_id, {"default_hourly_rate": None}
        )

    with pytest.raises(
        AdminRequiredError, match="Only an admin can change the hourly rate"
    ):
        update_service(
            user_ids.access("worker"),
            service_id,
            {"name": "Apteekkiasiointi", "default_hourly_rate": Decimal("40.25")}
        )

    # The rejected updates changed nothing
    cursor.execute(
        """
        SELECT name, default_hourly_rate, updated_by_user_id
        FROM services
        WHERE id = %s
        """,
        (service_id,)
    )

    assert cursor.fetchone() == ("Kaupassa käynti", Decimal("35.50"), None)


# USER TRACKING TESTS


def test_service_writes_reject_invalid_access():
    # Only an OrganizationAccess is accepted: a bare user id (the old
    # contract) is refused like any other value. The membership check
    # itself is tested in test_organization_authorization.py
    for invalid_access in (None, True, "1", 0, 1):
        with pytest.raises(ValueError):
            add_service(invalid_access, "Ulkoilu")

        with pytest.raises(ValueError):
            update_service(invalid_access, 1, {"name": "Ulkoilu"})


def test_service_saves_creator_and_latest_editor(
    postgres_cursor_with_clients_and_services,
    user_ids,
    connect_to_test_postgres,
    monkeypatch
):
    cursor = postgres_cursor_with_clients_and_services

    cursor.execute("SELECT current_database()")
    database = cursor.fetchone()[0]

    def get_test_connection():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr(
        "carelog.services.services.get_postgres_connection",
        get_test_connection
    )

    admin_id = user_ids["admin"]

    # Only an admin may create services, so the creator is an admin. A
    # second admin keeps the creator and the latest editor distinct
    # users, as the worker creator did before.
    creator_id = insert_user(cursor, "creator.admin.test@example.com", "admin")
    insert_membership(cursor, user_ids.organization_id, creator_id, "admin")

    service_id = add_service(make_access(creator_id, user_ids.organization_id), "Ulkoilu")

    service = get_service(user_ids.access("worker"), service_id)
    assert service["created_by_user_id"] == creator_id
    assert service["updated_by_user_id"] is None
    created_updated_at = service["updated_at"]

    assert update_service(user_ids.access("admin"), service_id, {"default_hourly_rate": Decimal("32.00")})

    # get_services() returns the same user columns as get_service()
    service = get_services(user_ids.access("worker"))[0]
    assert service["created_by_user_id"] == creator_id
    assert service["updated_by_user_id"] == admin_id
    assert service["updated_at"] >= created_updated_at


def test_service_writes_reject_missing_and_inactive_users(
    postgres_cursor_with_clients_and_services,
    user_ids,
    connect_to_test_postgres,
    monkeypatch
):
    cursor = postgres_cursor_with_clients_and_services

    cursor.execute("SELECT current_database()")
    database = cursor.fetchone()[0]

    def get_test_connection():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr(
        "carelog.services.services.get_postgres_connection",
        get_test_connection
    )

    service_id = add_service(user_ids.access("admin"), "Ulkoilu")
    missing_id = user_ids["admin"] + user_ids["worker"] + 1000

    with pytest.raises(ValueError, match="User not found"):
        add_service(make_access(missing_id, user_ids.organization_id), "Kauppa-asiointi")

    with pytest.raises(PermissionError):
        update_service(user_ids.access("inactive"), service_id, {"name": "Kauppa-asiointi"})

    # Nothing was saved
    cursor.execute("SELECT id, name, updated_by_user_id FROM services")

    assert cursor.fetchall() == [(service_id, "Ulkoilu", None)]
