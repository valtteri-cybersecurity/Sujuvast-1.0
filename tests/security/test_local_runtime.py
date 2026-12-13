"""The local security runtime of development and test (DSQL-LITE-02A).

carelog/security/local_runtime.py builds the parts of the HTTP security runtime
for a local database. These tests check that it never builds in production,
staging or an unreadable mode, that it needs an explicit opt-in, that every
capability account is checked on its own connection before anything is
returned, and that no password is kept or shown.
"""

import pickle

import pytest
from fastapi.testclient import TestClient
from psycopg import sql

from carelog.api import main
from devtools import local_app
from carelog.api.security_runtime import SecurityRuntime
from carelog.config.errors import ConfigurationError
from carelog.config.errors import DatabaseConnectionError
from carelog.security import local_runtime
from carelog.database import postgres_permissions
from tests.test_postgres_permissions import get_table_owner
from tests.test_auth_runtime_roles import runtime_roles  # noqa: F401
from tests.test_postgres_permissions import app_database  # noqa: F401

PASSWORD = "local-password-canary-0123456789"


# The in-memory development keys of the launcher
DEV_KEYS = local_app.new_dev_key_provider


def full_environment():
    environ = {local_runtime.LOCAL_RUNTIME_VARIABLE: "enabled"}
    for capability in local_runtime.LOCAL_CAPABILITIES:
        environ[local_runtime.password_variable(capability)] = PASSWORD
    return environ


class RecordingConnect:
    # Stands in for get_postgres_connection: keeps the arguments, connects
    # nowhere
    def __init__(self):
        self.calls = []

    def __call__(self, **arguments):
        self.calls.append(arguments)
        raise DatabaseConnectionError("no connection in this test")


def set_mode(monkeypatch, mode):
    def read_mode():
        return mode

    monkeypatch.setattr(local_runtime, "get_runtime_mode", read_mode)


# THE OPT-IN


@pytest.mark.parametrize("value", [None, ""])
def test_the_local_runtime_is_off_without_the_setting(value):
    environ = {}
    if value is not None:
        environ[local_runtime.LOCAL_RUNTIME_VARIABLE] = value

    assert local_runtime.is_local_runtime_requested(environ) is False


def test_the_local_runtime_is_requested_only_by_the_exact_value():
    environ = {local_runtime.LOCAL_RUNTIME_VARIABLE: "enabled"}

    assert local_runtime.is_local_runtime_requested(environ) is True


@pytest.mark.parametrize("value", ["yes", "true", "Enabled", "enabled ", "1"])
def test_another_value_of_the_setting_is_refused_and_never_read_as_off(value):
    environ = {local_runtime.LOCAL_RUNTIME_VARIABLE: value}

    with pytest.raises(ConfigurationError) as raised:
        local_runtime.is_local_runtime_requested(environ)

    assert str(raised.value) == local_runtime.SETTING_ERROR


# THE MODE


@pytest.mark.parametrize("mode", ["production", "staging"])
def test_nothing_is_built_in_production_or_staging(monkeypatch, mode):
    connect = RecordingConnect()
    monkeypatch.setattr(local_runtime, "get_postgres_connection", connect)
    set_mode(monkeypatch, mode)

    with pytest.raises(ConfigurationError) as raised:
        local_runtime.build_local_runtime_parts(full_environment(), key_provider_factory=DEV_KEYS)

    assert str(raised.value) == local_runtime.MODE_ERROR
    assert connect.calls == []


def test_nothing_is_built_when_the_mode_cannot_be_read(monkeypatch):
    connect = RecordingConnect()
    monkeypatch.setattr(local_runtime, "get_postgres_connection", connect)

    def unreadable():
        raise ConfigurationError("unreadable")

    monkeypatch.setattr(local_runtime, "get_runtime_mode", unreadable)

    with pytest.raises(ConfigurationError) as raised:
        local_runtime.build_local_runtime_parts(full_environment(), key_provider_factory=DEV_KEYS)

    assert str(raised.value) == local_runtime.MODE_ERROR
    assert connect.calls == []


# THE PASSWORDS


@pytest.mark.parametrize("capability", local_runtime.LOCAL_CAPABILITIES)
@pytest.mark.parametrize("value", [None, "", "x" * 1025])
def test_a_missing_or_invalid_password_stops_the_build_before_any_connection(
    monkeypatch, capability, value
):
    connect = RecordingConnect()
    monkeypatch.setattr(local_runtime, "get_postgres_connection", connect)
    set_mode(monkeypatch, "development")
    environ = full_environment()
    del environ[local_runtime.password_variable(capability)]
    if value is not None:
        environ[local_runtime.password_variable(capability)] = value

    with pytest.raises(ConfigurationError) as raised:
        local_runtime.build_local_runtime_parts(environ, key_provider_factory=DEV_KEYS)

    assert str(raised.value) == local_runtime.PASSWORD_ERROR
    assert connect.calls == []


def test_each_capability_connects_as_its_own_account_with_a_fresh_password(monkeypatch):
    connect = RecordingConnect()
    monkeypatch.setattr(local_runtime, "get_postgres_connection", connect)
    environ = full_environment()
    factory = local_runtime.CapabilityConnect("auth_state", environ)

    with pytest.raises(DatabaseConnectionError):
        factory()
    environ["CARELOG_AUTH_STATE_DB_PASSWORD"] = "rotated-password-0123456789"
    with pytest.raises(DatabaseConnectionError):
        factory()

    assert connect.calls == [
        {"user": "carelog_auth_state", "password": PASSWORD},
        {"user": "carelog_auth_state", "password": "rotated-password-0123456789"},
    ]


def test_a_connection_factory_keeps_and_shows_no_password():
    factory = local_runtime.CapabilityConnect("auth", full_environment())

    assert repr(factory) == "CapabilityConnect(<hidden>)"
    assert PASSWORD not in repr(factory)
    assert not hasattr(factory, "__dict__")
    with pytest.raises(TypeError):
        pickle.dumps(factory)
    with pytest.raises(AttributeError):
        factory._account = "carelog_admin"


def test_the_password_variables_have_no_name_of_a_role_secret():
    # The settings refuse migration and maintenance secrets in the runtime
    for capability in local_runtime.LOCAL_CAPABILITIES:
        name = local_runtime.password_variable(capability)
        assert "MIGRAT" not in name
        assert "MAINTENANCE" not in name
        assert "ADMIN" not in name
        assert "OWNER" not in name


def test_the_operator_capability_is_never_part_of_the_runtime():
    assert "operator" not in local_runtime.LOCAL_CAPABILITIES


# THE ACCOUNT CHECK


def test_a_failed_connection_is_the_fixed_check_error():
    def broken():
        raise DatabaseConnectionError("connection failed for carelog_auth")

    with pytest.raises(ConfigurationError) as raised:
        local_runtime.check_capability_account(broken, "auth")

    assert str(raised.value) == local_runtime.CHECK_ERROR
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None


@pytest.mark.parametrize(
    "error",
    [
        FileNotFoundError("The .env file was not found"),
        ValueError("Missing required setting: CARELOG_PG_HOST"),
    ],
)
def test_a_settings_failure_of_either_check_is_the_fixed_check_error(error):
    def broken():
        raise error

    with pytest.raises(ConfigurationError) as capability_raised:
        local_runtime.check_capability_account(broken, "auth")
    with pytest.raises(ConfigurationError) as application_raised:
        local_runtime.check_application_account(broken)

    for raised in (capability_raised, application_raised):
        assert str(raised.value) == local_runtime.CHECK_ERROR
        assert "CARELOG_PG_HOST" not in str(raised.value)
        assert raised.value.__context__ is None


def test_a_failed_application_connection_is_the_fixed_check_error():
    canary = "carelog_app password=" + "canary-" + "a1b2c3"

    def broken():
        raise DatabaseConnectionError(canary)

    with pytest.raises(ConfigurationError) as raised:
        local_runtime.check_application_account(broken)

    assert str(raised.value) == local_runtime.CHECK_ERROR
    assert "canary" not in str(raised.value)
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None


def use_test_definer_role(monkeypatch, create_role):
    # The production code always checks against the production definer role
    # (a static test keeps it so). The disposable definer role of the test
    # server is given here, around the real check.
    check = local_runtime.postgres_permissions.check_runtime_permissions
    definer_role = create_role.definer_roles[0]

    def check_with_test_definer(cursor, role_user, capability):
        return check(cursor, role_user, capability, definer_role=definer_role)

    monkeypatch.setattr(
        local_runtime.postgres_permissions,
        "check_runtime_permissions",
        check_with_test_definer,
    )


def make_role_set(create_role, app_database=None):
    connects = {}
    roles = {}
    for capability in local_runtime.LOCAL_CAPABILITIES:
        role, connect = create_role(capability)
        roles[capability] = role
        connects[capability] = connect
    if app_database is not None:
        cursor, app_user, connect_as_app = app_database
        postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
        cursor.connection.commit()
        roles[local_runtime.DIRECTORY] = app_user
        connects[local_runtime.DIRECTORY] = connect_as_app
    return roles, connects


def test_the_runtime_is_built_from_checked_accounts(
    monkeypatch, runtime_roles, app_database  # noqa: F811
):
    owner, create_role = runtime_roles
    roles, connects = make_role_set(create_role, app_database)
    set_mode(monkeypatch, "test")

    def connect_for(capability):
        return connects.get(capability)

    use_test_definer_role(monkeypatch, create_role)
    parts = local_runtime.build_local_runtime_parts({}, key_provider_factory=DEV_KEYS, connect_for=connect_for)
    runtime = SecurityRuntime(allowed_origins=(), **parts)

    assert runtime.lifecycle is not None
    assert parts["auth_connect"] is connects["auth"]
    assert parts["mfa_connect"] is connects["mfa"]
    assert parts["directory_connect"] is connects[local_runtime.DIRECTORY]
    # Since v025 the separate verifier login is checked and wired, and it is
    # never the activation login. No notifier exists without the local outbox.
    assert runtime.activation_verifier_connect is connects["activation_verifier"]
    assert runtime.activation_verifier_connect is not runtime.activation_connect
    assert roles["activation_verifier"] != roles["activation"]
    assert runtime.notifier is None


def test_a_factory_that_logs_in_as_another_capability_is_refused(
    monkeypatch, runtime_roles  # noqa: F811
):
    # The "auth" factory logs in as the "mfa" account: the check runs for the
    # account of the connection, which has the wrong privileges
    owner, create_role = runtime_roles
    roles, connects = make_role_set(create_role)
    set_mode(monkeypatch, "test")

    def connect_for(capability):
        if capability == "auth":
            return connects["mfa"]
        return connects.get(capability)

    use_test_definer_role(monkeypatch, create_role)
    with pytest.raises(ConfigurationError) as raised:
        local_runtime.build_local_runtime_parts({}, key_provider_factory=DEV_KEYS, connect_for=connect_for)

    assert str(raised.value) == local_runtime.CHECK_ERROR


def test_an_account_with_an_excess_privilege_is_refused(
    monkeypatch, migrated_cursor, runtime_roles  # noqa: F811
):
    owner, create_role = runtime_roles
    roles, connects = make_role_set(create_role)
    migrated_cursor.execute(
        sql.SQL("GRANT SELECT (token_digest) ON sessions TO {}").format(
            sql.Identifier(roles["mfa"])
        )
    )
    migrated_cursor.connection.commit()
    set_mode(monkeypatch, "test")

    def connect_for(capability):
        return connects.get(capability)

    use_test_definer_role(monkeypatch, create_role)
    with pytest.raises(ConfigurationError) as raised:
        local_runtime.build_local_runtime_parts({}, key_provider_factory=DEV_KEYS, connect_for=connect_for)

    assert str(raised.value) == local_runtime.CHECK_ERROR


def test_an_inheriting_verifier_account_stops_the_build(
    monkeypatch, migrated_cursor, runtime_roles, app_database  # noqa: F811
):
    # F-R04: the verifier account must be NOINHERIT. Every other account,
    # also the activation account, keeps the default INHERIT and passes.
    owner, create_role = runtime_roles
    roles, connects = make_role_set(create_role, app_database)
    verifier = sql.Identifier(roles["activation_verifier"])
    definer_role = create_role.definer_roles[0]
    migrated_cursor.execute(sql.SQL("ALTER ROLE {} INHERIT").format(verifier))
    migrated_cursor.connection.commit()

    # The reason of the refusal, read with the registered check before the
    # test definer role is patched in below
    with pytest.raises(RuntimeError) as raised:
        postgres_permissions.check_runtime_permissions(
            migrated_cursor,
            roles["activation_verifier"],
            "activation_verifier",
            definer_role=definer_role,
        )
    assert str(raised.value) == (
        "Runtime account must be a NOINHERIT login. Manual review required"
    )
    migrated_cursor.execute(
        "SELECT rolinherit FROM pg_roles WHERE rolname = %s", (roles["activation"],)
    )
    assert migrated_cursor.fetchone()[0] is True

    set_mode(monkeypatch, "test")
    use_test_definer_role(monkeypatch, create_role)

    def connect_for(capability):
        return connects.get(capability)

    with pytest.raises(ConfigurationError) as raised:
        local_runtime.build_local_runtime_parts({}, key_provider_factory=DEV_KEYS, connect_for=connect_for)

    assert str(raised.value) == local_runtime.CHECK_ERROR
    assert local_runtime.check_capability_account(connects["activation"], "activation") == (
        roles["activation"]
    )

    # NOINHERIT again: the same accounts build the runtime
    migrated_cursor.execute(sql.SQL("ALTER ROLE {} NOINHERIT").format(verifier))
    migrated_cursor.connection.commit()
    parts = local_runtime.build_local_runtime_parts({}, key_provider_factory=DEV_KEYS, connect_for=connect_for)

    assert parts["activation_verifier_connect"] is connects["activation_verifier"]


def test_two_capabilities_that_log_in_as_one_account_are_refused(
    monkeypatch, runtime_roles  # noqa: F811
):
    # Each account passes its own check, but the factories must not share one
    owner, create_role = runtime_roles
    roles, connects = make_role_set(create_role)
    set_mode(monkeypatch, "test")
    checked = []

    def check_only_the_name(connect, capability):
        checked.append(capability)
        return "carelog_shared_account"

    monkeypatch.setattr(local_runtime, "check_capability_account", check_only_the_name)

    def connect_for(capability):
        return connects.get(capability)

    with pytest.raises(ConfigurationError) as raised:
        local_runtime.build_local_runtime_parts({}, key_provider_factory=DEV_KEYS, connect_for=connect_for)

    assert str(raised.value) == local_runtime.CHECK_ERROR
    assert checked == ["auth", "auth_state"]


def test_an_application_account_with_an_excess_privilege_is_refused(
    monkeypatch, migrated_cursor, runtime_roles, app_database  # noqa: F811
):
    owner, create_role = runtime_roles
    roles, connects = make_role_set(create_role, app_database)
    migrated_cursor.execute(
        sql.SQL("GRANT SELECT (token_digest) ON sessions TO {}").format(
            sql.Identifier(roles[local_runtime.DIRECTORY])
        )
    )
    migrated_cursor.connection.commit()
    set_mode(monkeypatch, "test")
    use_test_definer_role(monkeypatch, create_role)

    def connect_for(name):
        return connects[name]

    with pytest.raises(ConfigurationError) as raised:
        local_runtime.build_local_runtime_parts({}, key_provider_factory=DEV_KEYS, connect_for=connect_for)

    assert str(raised.value) == local_runtime.CHECK_ERROR


def test_an_application_account_that_is_a_capability_account_is_refused(
    monkeypatch, runtime_roles  # noqa: F811
):
    owner, create_role = runtime_roles
    roles, connects = make_role_set(create_role)
    set_mode(monkeypatch, "test")
    use_test_definer_role(monkeypatch, create_role)

    def same_account(connect):
        return roles["auth"]

    monkeypatch.setattr(local_runtime, "check_application_account", same_account)

    def connect_for(name):
        if name == local_runtime.DIRECTORY:
            return connects["auth"]
        return connects[name]

    with pytest.raises(ConfigurationError) as raised:
        local_runtime.build_local_runtime_parts({}, key_provider_factory=DEV_KEYS, connect_for=connect_for)

    assert str(raised.value) == local_runtime.CHECK_ERROR


# THE APPLICATION START


def test_a_failed_local_runtime_stops_the_application_start(monkeypatch):
    def requested():
        return True

    def failing_build(**arguments):
        raise ConfigurationError(local_runtime.CHECK_ERROR)

    monkeypatch.setattr(local_app, "is_local_runtime_requested", requested)
    monkeypatch.setattr(local_app, "build_local_runtime_parts", failing_build)
    monkeypatch.setattr(main.app.router, "lifespan_context", local_app.local_lifespan)
    before = getattr(main.app.state, "security_runtime", None)

    with pytest.raises(ConfigurationError):
        with TestClient(main.app):
            pass

    assert getattr(main.app.state, "security_runtime", None) is before


def test_the_launcher_builds_nothing_without_the_opt_in(monkeypatch):
    built = []

    def not_requested():
        return False

    def build(**arguments):
        built.append(True)
        return {}

    monkeypatch.setattr(local_app, "is_local_runtime_requested", not_requested)
    monkeypatch.setattr(local_app, "build_local_runtime_parts", build)

    local_app.install_local_runtime(main.app)

    assert built == []


def test_the_production_application_has_no_local_runtime():
    # The production start knows no local runtime and loads no development
    # key module; importing the launcher changes nothing of it.
    assert not hasattr(main, "install_local_runtime")
    assert not hasattr(main, "build_local_runtime_parts")
    assert main.app.router.lifespan_context is local_app.APPLICATION_LIFESPAN
    with open(main.__file__, encoding="utf-8") as source_file:
        source = source_file.read()
    assert "local_runtime" not in source
    assert "dev_key" not in source


def test_a_key_provider_factory_that_is_not_callable_stops_the_build(monkeypatch):
    set_mode(monkeypatch, "test")

    with pytest.raises(ConfigurationError) as raised:
        local_runtime.build_local_runtime_parts(full_environment(), key_provider_factory=None)

    assert str(raised.value) == local_runtime.CHECK_ERROR
