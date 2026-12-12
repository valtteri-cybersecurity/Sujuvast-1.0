import psycopg
import pytest

from fastapi import status
from fastapi.testclient import TestClient

from carelog.api.main import app
from carelog.api.dependencies import get_current_access

from carelog.config.errors import CredentialError
from carelog.config.errors import DatabaseConnectionError
from carelog.services.authorization import CommitUnknownError
from carelog.services.exceptions import (
    UserNotFoundError,
    InactiveUserError,
    InvalidUserRoleError,
    OrganizationAccessDeniedError,
    TransactionRolledBackError,
)
from tests.postgres_helpers import make_access


client = TestClient(
    app,
    raise_server_exceptions=False
)


@pytest.fixture
def override_dependency(monkeypatch):

    def override_current_access():
        return make_access(1, 1)

    monkeypatch.setitem(
        app.dependency_overrides,
        get_current_access,
        override_current_access
    )


@pytest.mark.parametrize(
    "exception_type, expected_status, expected_detail",
    [
        (
            UserNotFoundError,
            status.HTTP_401_UNAUTHORIZED,
            "Authentication required"
        ),
        (
            InactiveUserError,
            status.HTTP_403_FORBIDDEN,
            "Forbidden"
        ),
        (
            InvalidUserRoleError,
            status.HTTP_403_FORBIDDEN,
            "Forbidden"
        ),
        (
            OrganizationAccessDeniedError,
            status.HTTP_403_FORBIDDEN,
            "Forbidden"
        ),
    ]
)
def test_registered_exception_handlers(
    monkeypatch,
    override_dependency,
    exception_type,
    expected_status,
    expected_detail
):

    def failing_service(access):
        raise exception_type("Sensitive internal error")

    monkeypatch.setattr(
        "carelog.api.v1.routers.clients.get_clients",
        failing_service
    )

    response = client.get("/api/v1/clients")

    assert response.status_code == expected_status
    assert response.json() == {"detail": expected_detail}

    assert "Sensitive internal error" not in response.text


@pytest.mark.parametrize(
    "exception_type",
    [
        ValueError,
        PermissionError,
        RuntimeError,
    ]
)
def test_unexpected_exception(
    monkeypatch,
    override_dependency,
    exception_type
):

    def failing_service(access):
        raise exception_type("Sensitive internal error")

    monkeypatch.setattr(
        "carelog.api.v1.routers.clients.get_clients",
        failing_service
    )

    response = client.get("/api/v1/clients")

    assert response.status_code == (
        status.HTTP_500_INTERNAL_SERVER_ERROR
    )

    assert "Sensitive internal error" not in response.text

@pytest.mark.parametrize(
    "exception_type",
    [
        DatabaseConnectionError,
        CredentialError,
    ]
)
def test_unmapped_failures_are_a_generic_503(
    monkeypatch,
    override_dependency,
    exception_type
):

    def failing_service(access):
        raise exception_type("Sensitive internal error")

    monkeypatch.setattr(
        "carelog.api.v1.routers.clients.get_clients",
        failing_service
    )

    response = client.get("/api/v1/clients")

    assert response.status_code == (
        status.HTTP_503_SERVICE_UNAVAILABLE
    )
    assert response.json() == {"detail": "Service unavailable"}
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"

    assert "Sensitive internal error" not in response.text


def test_an_unknown_commit_result_is_a_503_with_its_own_body(
    monkeypatch,
    override_dependency
):
    # SEC-V1-04D-R4B (H3): a commit whose result is not known may have been
    # saved, so it is not answered like a failure that is certain
    def failing_service(access):
        raise CommitUnknownError("Sensitive internal error")

    monkeypatch.setattr(
        "carelog.api.v1.routers.clients.get_clients",
        failing_service
    )

    response = client.get("/api/v1/clients")

    assert response.status_code == (
        status.HTTP_503_SERVICE_UNAVAILABLE
    )
    assert response.json() == {"detail": "Outcome unknown"}
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"

    assert "Sensitive internal error" not in response.text


# The driver errors that a service did not convert (SEC-V1-04D-R4B, H3, review
# finding M1). The two classes that the handler is registered for, and three
# with a SQLSTATE: they are subclasses of OperationalError.
DRIVER_ERRORS = [
    pytest.param(psycopg.OperationalError, id="OperationalError"),
    pytest.param(psycopg.InterfaceError, id="InterfaceError"),
    pytest.param(psycopg.errors.SerializationFailure, id="SerializationFailure"),
    pytest.param(psycopg.errors.DeadlockDetected, id="DeadlockDetected"),
    pytest.param(psycopg.errors.QueryCanceled, id="QueryCanceled"),
]

DRIVER_DETAIL = "Sensitive driver detail INSERT INTO clients SQLSTATE 40P01"


def get_errors_logged(caplog):
    # The messages of the log lines of the error handlers
    lines = []
    for record in caplog.records:
        if record.name == "carelog.api.errors":
            lines.append(record.getMessage())
    return lines


@pytest.mark.parametrize("exception_type", DRIVER_ERRORS)
def test_a_driver_error_of_a_safe_request_is_a_503_service_unavailable(
    monkeypatch,
    override_dependency,
    caplog,
    exception_type
):
    # A GET changes nothing, so the client may repeat it
    def failing_service(access):
        raise exception_type(DRIVER_DETAIL)

    monkeypatch.setattr(
        "carelog.api.v1.routers.clients.get_clients",
        failing_service
    )
    caplog.set_level("INFO")
    caplog.clear()

    response = client.get("/api/v1/clients")

    assert response.status_code == (
        status.HTTP_503_SERVICE_UNAVAILABLE
    )
    assert response.json() == {"detail": "Service unavailable"}
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"

    # Only the class name is logged, never the message
    assert get_errors_logged(caplog) == [
        "Request failed: " + exception_type.__name__
    ]
    assert DRIVER_DETAIL not in response.text
    assert DRIVER_DETAIL not in caplog.text
    assert "40P01" not in response.text
    assert "40P01" not in caplog.text


@pytest.mark.parametrize("exception_type", DRIVER_ERRORS)
def test_a_driver_error_of_an_unsafe_request_is_a_503_outcome_unknown(
    monkeypatch,
    override_dependency,
    caplog,
    exception_type
):
    # The service commits directly and the error may have come during or after
    # the COMMIT: the result is not known, whatever the SQLSTATE
    def failing_service(access, **client_data):
        raise exception_type(DRIVER_DETAIL)

    monkeypatch.setattr(
        "carelog.api.v1.routers.clients.add_client",
        failing_service
    )
    caplog.set_level("INFO")
    caplog.clear()

    response = client.post(
        "/api/v1/clients",
        json={"first_name": "Test", "last_name": "Client"}
    )

    assert response.status_code == (
        status.HTTP_503_SERVICE_UNAVAILABLE
    )
    assert response.json() == {"detail": "Outcome unknown"}
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"

    assert get_errors_logged(caplog) == [
        "Request failed: " + exception_type.__name__
    ]
    assert DRIVER_DETAIL not in response.text
    assert DRIVER_DETAIL not in caplog.text
    assert "40P01" not in response.text
    assert "40P01" not in caplog.text


def test_a_rolled_back_transaction_of_a_safe_request_is_a_503_service_unavailable(
    monkeypatch,
    override_dependency,
    caplog
):
    # SEC-V1-04D-R4B (H3, review finding r1): the protected transaction was
    # certainly rolled back, so nothing was saved
    def failing_service(access):
        raise TransactionRolledBackError(DRIVER_DETAIL)

    monkeypatch.setattr(
        "carelog.api.v1.routers.clients.get_clients",
        failing_service
    )
    caplog.set_level("INFO")
    caplog.clear()

    response = client.get("/api/v1/clients")

    assert response.status_code == (
        status.HTTP_503_SERVICE_UNAVAILABLE
    )
    assert response.json() == {"detail": "Service unavailable"}
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"

    # Only the class name is logged, never the message
    assert get_errors_logged(caplog) == [
        "Request failed: TransactionRolledBackError"
    ]
    assert DRIVER_DETAIL not in response.text
    assert DRIVER_DETAIL not in caplog.text


def test_a_rolled_back_transaction_of_an_unsafe_request_is_a_503_service_unavailable(
    monkeypatch,
    override_dependency,
    caplog
):
    # The answer of an unsafe request does not depend on the method here: a
    # certain rollback is never "Outcome unknown", so the client may repeat
    # the request without checking first
    def failing_service(access, **client_data):
        raise TransactionRolledBackError(DRIVER_DETAIL)

    monkeypatch.setattr(
        "carelog.api.v1.routers.clients.add_client",
        failing_service
    )
    caplog.set_level("INFO")
    caplog.clear()

    response = client.post(
        "/api/v1/clients",
        json={"first_name": "Test", "last_name": "Client"}
    )

    assert response.status_code == (
        status.HTTP_503_SERVICE_UNAVAILABLE
    )
    assert response.json() == {"detail": "Service unavailable"}
    assert response.json() != {"detail": "Outcome unknown"}
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"

    assert get_errors_logged(caplog) == [
        "Request failed: TransactionRolledBackError"
    ]
    assert DRIVER_DETAIL not in response.text
    assert DRIVER_DETAIL not in caplog.text
    assert "40P01" not in response.text
    assert "40P01" not in caplog.text


def test_unexpected_exception_carries_security_headers(
    monkeypatch,
    override_dependency
):

    def failing_service(access):
        raise RuntimeError("Sensitive internal error")

    monkeypatch.setattr(
        "carelog.api.v1.routers.clients.get_clients",
        failing_service
    )

    response = client.get("/api/v1/clients")

    assert response.status_code == (
        status.HTTP_500_INTERNAL_SERVER_ERROR
    )
    assert response.json() == {"detail": "Internal server error"}
    assert response.headers.get_list("cache-control") == ["no-store"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["content-security-policy"] == (
        "default-src 'none'; frame-ancestors 'none'"
    )

    assert "Sensitive internal error" not in response.text
