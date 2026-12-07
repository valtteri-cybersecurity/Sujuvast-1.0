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
        CommitUnknownError,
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
