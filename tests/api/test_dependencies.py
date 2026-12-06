import pytest

from fastapi import HTTPException, status

from carelog.api.dependencies import get_current_access, get_current_user_id
from carelog.services.authorization import OrganizationAccess


def test_get_current_user_id_refuses_when_mode_is_unset(monkeypatch):
    # A missing CARELOG_ENV never means development.
    monkeypatch.delenv("CARELOG_ENV", raising=False)
    settings = {
        "CARELOG_ENV": "development",
        "CARELOG_DEV_USER_ID": "1",
    }

    def fake_dotenv_values(path):
        return settings

    monkeypatch.setattr(
        "carelog.api.dependencies.dotenv_values",
        fake_dotenv_values
    )

    with pytest.raises(HTTPException) as exc:

        get_current_user_id()

    assert exc.value.status_code == status.HTTP_401_UNAUTHORIZED
    assert exc.value.detail == "Authentication required"


@pytest.mark.parametrize("user_id", ["1", "5", "100"])
def test_get_current_user_id_success(monkeypatch, user_id):
    monkeypatch.setenv("CARELOG_ENV", "development")

    settings = {
        "CARELOG_ENV": "development",
        "CARELOG_DEV_USER_ID": user_id,
    }

    monkeypatch.setattr(
        "carelog.api.dependencies.dotenv_values",
        lambda path: settings
    )

    result = get_current_user_id()

    assert result == int(user_id)
    assert type(result) is int


@pytest.mark.parametrize(
    "environment",
    [
        None,
        "",
        "production",
        "testing",
        "Development",
    ]
)
def test_get_current_user_id_invalid_environment(
    monkeypatch,
    environment
):
    monkeypatch.setenv("CARELOG_ENV", "development")
    settings = {
        "CARELOG_ENV": environment,
        "CARELOG_DEV_USER_ID": "1",
    }

    monkeypatch.setattr(
        "carelog.api.dependencies.dotenv_values",
        lambda path: settings
    )

    with pytest.raises(HTTPException) as exc:

        get_current_user_id()

    assert exc.value.status_code == status.HTTP_401_UNAUTHORIZED
    assert exc.value.detail == "Authentication required"


@pytest.mark.parametrize(
    "user_id",
    [
        None,
        "",
        "0",
        "-1",
        "abc",
        "1.5",
        " 1 ",
    ]
)
def test_get_current_user_id_invalid_id(
    monkeypatch,
    user_id
):
    monkeypatch.setenv("CARELOG_ENV", "development")
    settings = {
        "CARELOG_ENV": "development",
        "CARELOG_DEV_USER_ID": user_id,
    }

    monkeypatch.setattr(
        "carelog.api.dependencies.dotenv_values",
        lambda path: settings
    )

    with pytest.raises(HTTPException) as exc:

        get_current_user_id()

    assert exc.value.status_code == (
        status.HTTP_500_INTERNAL_SERVER_ERROR
    )

    assert exc.value.detail == "Internal server error"


# GET CURRENT ACCESS TESTS (SEC-V1-02)


def make_access_settings(user_id="5", organization_id="3"):
    return {
        "CARELOG_ENV": "development",
        "CARELOG_DEV_USER_ID": user_id,
        "CARELOG_DEV_ORGANIZATION_ID": organization_id,
    }


def use_settings(monkeypatch, settings, calls=None):
    def fake_dotenv_values(path):
        if calls is not None:
            calls.append(path)
        return settings

    monkeypatch.setattr("carelog.api.dependencies.dotenv_values", fake_dotenv_values)


@pytest.mark.parametrize(
    "user_id, organization_id",
    [("1", "1"), ("5", "3"), ("100", "42")],
)
def test_get_current_access_success(monkeypatch, user_id, organization_id):
    monkeypatch.setenv("CARELOG_ENV", "development")
    use_settings(monkeypatch, make_access_settings(user_id, organization_id))

    access = get_current_access()

    assert type(access) is OrganizationAccess
    assert access.user_id == int(user_id)
    assert access.organization_id == int(organization_id)
    assert type(access.user_id) is int
    assert type(access.organization_id) is int


@pytest.mark.parametrize(
    "organization_id",
    [
        None,
        "",
        "0",
        "-1",
        "abc",
        "1.5",
        " 1 ",
    ]
)
def test_get_current_access_invalid_organization_id(monkeypatch, organization_id):
    monkeypatch.setenv("CARELOG_ENV", "development")
    use_settings(monkeypatch, make_access_settings("5", organization_id))

    with pytest.raises(HTTPException) as exc:
        get_current_access()

    assert exc.value.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
    assert exc.value.detail == "Internal server error"


def test_get_current_access_missing_organization_id(monkeypatch):
    monkeypatch.setenv("CARELOG_ENV", "development")
    settings = {
        "CARELOG_ENV": "development",
        "CARELOG_DEV_USER_ID": "5",
    }
    use_settings(monkeypatch, settings)

    with pytest.raises(HTTPException) as exc:
        get_current_access()

    assert exc.value.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
    assert exc.value.detail == "Internal server error"


@pytest.mark.parametrize("user_id", [None, "", "0", "-1", "abc"])
def test_get_current_access_invalid_user_id(monkeypatch, user_id):
    # The user is read as for get_current_user_id()
    monkeypatch.setenv("CARELOG_ENV", "development")
    use_settings(monkeypatch, make_access_settings(user_id, "3"))

    with pytest.raises(HTTPException) as exc:
        get_current_access()

    assert exc.value.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR


@pytest.mark.parametrize("mode", ["production", "testing", "Development", ""])
def test_get_current_access_refuses_outside_development_mode(monkeypatch, mode):
    # The mode comes from the process environment. The .env file is not
    # even read, and its values never turn another mode into development.
    monkeypatch.setenv("CARELOG_ENV", mode)
    calls = []
    use_settings(monkeypatch, make_access_settings(), calls)

    with pytest.raises(HTTPException) as exc:
        get_current_access()

    assert exc.value.status_code == status.HTTP_401_UNAUTHORIZED
    assert exc.value.detail == "Authentication required"
    assert calls == []


def test_get_current_access_refuses_when_mode_is_unset(monkeypatch):
    monkeypatch.delenv("CARELOG_ENV", raising=False)
    calls = []
    use_settings(monkeypatch, make_access_settings(), calls)

    with pytest.raises(HTTPException) as exc:
        get_current_access()

    assert exc.value.status_code == status.HTTP_401_UNAUTHORIZED
    assert exc.value.detail == "Authentication required"
    assert calls == []


def test_get_current_access_refuses_when_dotenv_is_not_development(monkeypatch):
    # The process runs in development mode, but the .env file does not
    # name it
    monkeypatch.setenv("CARELOG_ENV", "development")
    settings = make_access_settings()
    settings["CARELOG_ENV"] = "production"
    use_settings(monkeypatch, settings)

    with pytest.raises(HTTPException) as exc:
        get_current_access()

    assert exc.value.status_code == status.HTTP_401_UNAUTHORIZED
    assert exc.value.detail == "Authentication required"
