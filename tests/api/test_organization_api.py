import pytest
from pydantic import ValidationError

from carelog.api.main import app
from carelog.api.v1.schemas import users as user_schemas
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
    # SEC-V1-04: besides the read of the own organization there are the own
    # memberships, the invitations of the organization and the provisioning of
    # a new organization (each with its own authorization). No route adds a
    # member, sets the active flag or changes an organization directly.
    assert sorted(organization_paths) == [
        "/api/v1/auth/organizations",
        "/api/v1/organization",
        "/api/v1/organization/invitations",
        "/api/v1/organization/invitations/{invitation_id}",
        "/api/v1/organization/invitations/{invitation_id}/resend",
        "/api/v1/platform/organizations",
    ]
    for path in paths:
        assert "member" not in path
        assert "operator" not in path
        assert "active" not in path.replace("deactivate", "")

    methods = list(app.openapi()["paths"]["/api/v1/organization"].keys())
    assert methods == ["get"]
    assert list(app.openapi()["paths"]["/api/v1/auth/organizations"].keys()) == ["get"]
    assert list(app.openapi()["paths"]["/api/v1/platform/organizations"].keys()) == ["post"]


def test_user_create_schema_no_longer_exists():
    # SEC-V1-04: an account is created by an invitation and its activation
    assert not hasattr(user_schemas, "UserCreate")
    assert not hasattr(user_schemas, "UserCreateResponse")


@pytest.mark.parametrize(
    "field",
    [
        "password",
        "password_hash",
        "is_active",
        "mfa",
        "mfa_secret",
        "totp_secret",
        "email",
        "display_name",
        "lifecycle_state",
    ],
)
def test_user_update_rejects_credential_activation_and_identity_fields(field):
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
