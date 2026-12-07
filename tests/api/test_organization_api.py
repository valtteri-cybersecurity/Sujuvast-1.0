import pytest
from pydantic import ValidationError

from carelog.api.main import app
from carelog.api.v1.schemas.users import UserCreate
from carelog.api.v1.schemas.users import UserUpdate
from carelog.services.exceptions import OrganizationAccessDeniedError

ORGANIZATION = {
    "id": 1,
    "name": "Test Care Oy",
    "industry": "home_assistance",
    "is_active": True,
}


def test_organization_requires_authentication(api_client):
    response = api_client.get("/api/v1/organization")

    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication required"}


def test_organization_returns_only_the_approved_fields(
    api_client, as_user, monkeypatch
):
    calls = []

    def read_organization(access):
        calls.append((access.user_id, access.organization_id))
        record = dict(ORGANIZATION)
        record["internal_note"] = "must not be returned"
        return record

    monkeypatch.setattr(
        "carelog.api.v1.routers.organization.get_organization", read_organization
    )

    with as_user(7):
        response = api_client.get("/api/v1/organization")

    assert response.status_code == 200
    assert response.json() == ORGANIZATION
    assert calls == [(7, 1)]


def test_organization_denial_is_a_generic_403(api_client, as_user, monkeypatch):
    def deny(access):
        raise OrganizationAccessDeniedError()

    monkeypatch.setattr("carelog.api.v1.routers.organization.get_organization", deny)

    with as_user(7):
        response = api_client.get("/api/v1/organization")

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}


def test_organization_is_read_only(api_client, as_user):
    with as_user(7):
        for method in ["post", "put", "patch", "delete"]:
            response = getattr(api_client, method)("/api/v1/organization")
            assert response.status_code == 405


def test_organization_operator_functions_are_not_exposed():
    paths = []
    for route in app.openapi()["paths"]:
        paths.append(route)

    organization_paths = []
    for path in paths:
        if "organization" in path:
            organization_paths.append(path)
    assert organization_paths == ["/api/v1/organization"]

    methods = list(app.openapi()["paths"]["/api/v1/organization"].keys())
    assert methods == ["get"]


@pytest.mark.parametrize(
    "field",
    ["password", "password_hash", "is_active", "mfa", "mfa_secret", "totp_secret"],
)
def test_user_create_rejects_credential_and_activation_fields(field):
    with pytest.raises(ValidationError):
        UserCreate(email="a@example.test", display_name="A", **{field: "x"})


@pytest.mark.parametrize(
    "field",
    ["password", "password_hash", "is_active", "mfa", "mfa_secret", "totp_secret"],
)
def test_user_update_rejects_credential_and_activation_fields(field):
    with pytest.raises(ValidationError):
        UserUpdate(**{field: "x"})


def test_user_routes_have_no_credential_or_activation_endpoint():
    # Deactivation ends a membership and is an admin action of the existing
    # contract. No route sets a password, an authenticator or an active flag.
    forbidden_words = ["password", "mfa", "totp", "credential", "activate"]
    for path in app.openapi()["paths"]:
        if not path.startswith("/api/v1/users"):
            continue
        for word in forbidden_words:
            if word == "activate":
                # "deactivate" is the one reviewed endpoint.
                if path.endswith("/deactivate"):
                    continue
            assert word not in path
