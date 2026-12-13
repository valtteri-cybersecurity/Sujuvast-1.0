"""Tests for the database engine setting and the Aurora DSQL connection rules.

All values are synthetic. No test connects to a database: psycopg.connect is
replaced by a recorder in every test that reaches a connection call, and no
test calls a cloud service.
"""

import hashlib
import os
from datetime import timedelta

import psycopg
import pytest

from carelog.config.errors import ConfigurationError
from carelog.config.errors import CredentialError
from carelog.config.errors import DatabaseConnectionError
from carelog.database import database_settings
from carelog.database import postgres_connection
from carelog.database.database_settings import DatabaseSettings
from carelog.database.database_settings import build_database_settings
from carelog.database.database_settings import load_production_database_settings
from carelog.database import workload_credentials
from carelog.database.workload_credentials import WorkloadCredential
from tests.environment_isolation import clean_ambient_environment

DSQL_HOST = "abcdefghijklmnopqrstuvwx12.dsql.eu-north-1.on.aws"
DSQL_USER = "carelog_app"
POSTGRES_HOST = "db.example.internal"
SYNTHETIC_PASSWORD = "synthetic-runtime-pass-0001"
ENGINE_VALUE_MARKER = "engine-value-marker-0001"

SYNTHETIC_PEM = (
    "-----BEGIN CERTIFICATE-----\n"
    "c3ludGhldGljLXJvb3QtY2VydGlmaWNhdGUtZm9yLWRzcWwtdGVzdHM=\n"
    "-----END CERTIFICATE-----\n"
)
SYNTHETIC_PEM_FINGERPRINT = hashlib.sha256(SYNTHETIC_PEM.encode("ascii")).hexdigest()

# Captured before any fixture changes the constant, to test the shipped value.
SHIPPED_DSQL_PRODUCTION_ENABLED = database_settings.DSQL_PRODUCTION_ENABLED


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch, tmp_path):
    # Every test starts without CARELOG_*, AWS_* and PG* variables, and the
    # .env file is absent unless a test creates one.
    clean_ambient_environment(monkeypatch)
    monkeypatch.setattr(postgres_connection, "ENV_FILE", tmp_path / "absent.env")


@pytest.fixture
def root_cert(tmp_path):
    path = tmp_path / "root-ca.pem"
    path.write_bytes(SYNTHETIC_PEM.encode("ascii"))
    os.chmod(path, 0o644)
    return path


class ConnectRecorder:
    """Replaces psycopg.connect and records the keyword arguments."""

    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def connect(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return "fake-connection"


def install_connect_recorder(monkeypatch, error=None):
    recorder = ConnectRecorder(error=error)
    monkeypatch.setattr(postgres_connection.psycopg, "connect", recorder.connect)
    return recorder


class CountingProvider:
    """A credential provider that returns a new synthetic token every time."""

    def __init__(self, error=None, lifetime=timedelta(minutes=15)):
        self.calls = 0
        self.error = error
        self.lifetime = lifetime

    def get_credential(self, now):
        self.calls = self.calls + 1
        if self.error is not None:
            raise self.error
        token = "synthetic-dsql-token-000" + str(self.calls)
        return WorkloadCredential(token=token, expires_at=now + self.lifetime)


def apply_changes(mapping, changes):
    if changes is None:
        return mapping
    for name in changes:
        value = changes[name]
        if value is None:
            mapping.pop(name, None)
        else:
            mapping[name] = value
    return mapping


def make_dsql_mapping(root_cert, changes=None):
    mapping = {
        "CARELOG_DB_ENGINE": "dsql",
        "CARELOG_PG_HOST": DSQL_HOST,
        "CARELOG_PG_PORT": "5432",
        "CARELOG_PG_DATABASE": "postgres",
        "CARELOG_PG_USER": DSQL_USER,
        "CARELOG_PG_AUTH_MODE": "iam-token",
        "CARELOG_PG_SSLMODE": "verify-full",
        "CARELOG_PG_SSLROOTCERT": str(root_cert),
    }
    return apply_changes(mapping, changes)


def make_postgres_mapping(changes=None):
    mapping = {
        "CARELOG_PG_HOST": "127.0.0.1",
        "CARELOG_PG_PORT": "5433",
        "CARELOG_PG_DATABASE": "carelog",
        "CARELOG_PG_USER": DSQL_USER,
        "CARELOG_PG_PASSWORD": SYNTHETIC_PASSWORD,
    }
    return apply_changes(mapping, changes)


def make_production_environ(root_cert, changes=None):
    environ = make_dsql_mapping(root_cert)
    environ["CARELOG_ENV"] = "production"
    environ["CARELOG_ALLOWED_HOSTS"] = "api.carelog.example"
    environ["CARELOG_ALLOWED_ORIGINS"] = "https://app.carelog.example"
    environ["CARELOG_PUBLIC_BASE_URL"] = "https://app.carelog.example"
    return apply_changes(environ, changes)


def write_env_file(monkeypatch, tmp_path, mapping):
    lines = []
    for name in mapping:
        lines.append(name + "=" + mapping[name] + "\n")
    env_file = tmp_path / "dsql.env"
    env_file.write_text("".join(lines))
    monkeypatch.setattr(postgres_connection, "ENV_FILE", env_file)
    monkeypatch.setenv("CARELOG_ENV", "development")


def build_development(mapping):
    return build_database_settings(mapping, runtime_mode="development")


# ---------------------------------------------------------------------------
# The engine setting
# ---------------------------------------------------------------------------


def test_engine_is_postgres_when_nothing_is_set():
    settings = build_development(make_postgres_mapping())

    assert settings.engine == "postgres"


def test_engine_postgres_can_be_named():
    settings = build_development(make_postgres_mapping({"CARELOG_DB_ENGINE": "postgres"}))

    assert settings.engine == "postgres"
    assert settings.auth_mode == "password"


def test_engine_setting_does_not_change_the_settings_repr():
    settings = build_development(make_postgres_mapping({"CARELOG_DB_ENGINE": "postgres"}))

    assert repr(settings) == (
        "DatabaseSettings(runtime_mode='development', auth_mode='password', sslmode=None)"
    )


@pytest.mark.parametrize(
    "value",
    [
        "DSQL",
        "Postgres",
        "postgresql",
        "aurora",
        "aurora-dsql",
        "dsql ",
        " dsql",
        "dsql\n",
        "mysql",
        "postgres,dsql",
        ENGINE_VALUE_MARKER,
    ],
)
@pytest.mark.parametrize("runtime_mode", ["development", "test", "production", "staging"])
def test_unknown_engine_is_refused_in_every_runtime_mode(root_cert, value, runtime_mode):
    mapping = make_dsql_mapping(root_cert, {"CARELOG_DB_ENGINE": value})

    with pytest.raises(ConfigurationError) as caught:
        build_database_settings(mapping, runtime_mode=runtime_mode)

    assert str(caught.value) == "Invalid database setting: CARELOG_DB_ENGINE"


def test_engine_error_never_holds_the_value():
    mapping = make_postgres_mapping({"CARELOG_DB_ENGINE": ENGINE_VALUE_MARKER})

    with pytest.raises(ConfigurationError) as caught:
        build_development(mapping)

    assert ENGINE_VALUE_MARKER not in str(caught.value)
    assert caught.value.__cause__ is None


def test_engine_value_that_is_not_text_is_refused():
    mapping = make_postgres_mapping({"CARELOG_DB_ENGINE": 1})

    with pytest.raises(ConfigurationError):
        build_development(mapping)


def test_engine_name_is_an_allowed_production_name():
    assert "CARELOG_DB_ENGINE" in database_settings.PRODUCTION_ALLOWED_NAMES
    assert not database_settings.contains_role_secrets(
        {"CARELOG_DB_ENGINE": "postgres"}, production=True
    )


def test_engine_name_in_lower_case_is_refused_in_production():
    assert database_settings.contains_role_secrets(
        {"carelog_db_engine": "postgres"}, production=True
    )


# ---------------------------------------------------------------------------
# Aurora DSQL settings in development and test
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("runtime_mode", ["development", "test"])
def test_dsql_settings_are_accepted_outside_production(root_cert, runtime_mode):
    settings = build_database_settings(make_dsql_mapping(root_cert), runtime_mode=runtime_mode)

    assert settings.engine == "dsql"
    assert settings.auth_mode == "iam-token"
    assert settings.secret is None
    assert settings.sslmode == "verify-full"
    assert settings.sslrootcert == str(root_cert)
    assert settings.host == DSQL_HOST
    assert settings.port == "5432"
    assert settings.dbname == "postgres"


@pytest.mark.parametrize(
    "host",
    [
        "abcdefghijklmnopqrstuvwx12.dsql.eu-west-1.on.aws",
        "abcdefghijklmnopqrstuvwx12.dsql.us-east-1.on.aws",
        "ABCDEFGHIJKLMNOPQRSTUVWX12.dsql.eu-north-1.on.aws",
        "abcdefghijklmnopqrstuvwx12.DSQL.eu-north-1.on.aws",
        "abcdefghijklmnopqrstuvwx12.dsql.EU-NORTH-1.on.aws",
        "abcdefghijklmnopqrstuvwx12.dsql.eu-north-1.on.aws.",
        "abcdefghijklmnopqrstuvwx12.dsql.eu-north-1.on.aws.example.com",
        "evil.abcdefghijklmnopqrstuvwx12.dsql.eu-north-1.on.aws",
        "abcdefghijklmnopqrstuvwx12.rds.eu-north-1.on.aws",
        "abcdefghijklmnopqrstuvwx12.dsql.eu-north-1.amazonaws.com",
        "abcdefghijklmnopqrstuvwx12.dsql.eu-north-1.on.com",
        "abcdefghijklmnopqrstuvwx12.dsql.eu-north-1.off.aws",
        ".dsql.eu-north-1.on.aws",
        "abc-def.dsql.eu-north-1.on.aws",
        "abc_def.dsql.eu-north-1.on.aws",
        "abc:def.dsql.eu-north-1.on.aws",
        "dsql.eu-north-1.on.aws",
        "a" * 64 + ".dsql.eu-north-1.on.aws",
        "localhost",
        "127.0.0.1",
        "db.example.internal",
        "abcdefghijklmnopqrstuvwx12.dsql.eu-north-1.on.aws/path",
        "abcdefghijklmnopqrstuvwx12.dsql.eu-north-1.on.aws:5432",
    ],
)
def test_dsql_host_must_be_a_cluster_endpoint_in_an_approved_region(root_cert, host):
    mapping = make_dsql_mapping(root_cert, {"CARELOG_PG_HOST": host})

    with pytest.raises(ConfigurationError) as caught:
        build_development(mapping)

    assert str(caught.value) == database_settings.DSQL_HOST_ERROR
    assert host not in str(caught.value)


def test_dsql_cluster_id_of_the_longest_allowed_length_is_accepted(root_cert):
    host = "a" * 63 + ".dsql.eu-north-1.on.aws"

    settings = build_development(make_dsql_mapping(root_cert, {"CARELOG_PG_HOST": host}))

    assert settings.host == host


def test_only_eu_north_1_is_an_approved_dsql_region():
    assert database_settings.DSQL_APPROVED_REGIONS == ("eu-north-1",)


@pytest.mark.parametrize("port", ["5433", "443", "6432", "05432"])
def test_dsql_port_must_be_5432(root_cert, port):
    mapping = make_dsql_mapping(root_cert, {"CARELOG_PG_PORT": port})

    with pytest.raises(ConfigurationError) as caught:
        build_development(mapping)

    assert str(caught.value) == database_settings.DSQL_PORT_ERROR


@pytest.mark.parametrize("dbname", ["carelog", "Postgres", "template1"])
def test_dsql_database_must_be_postgres(root_cert, dbname):
    mapping = make_dsql_mapping(root_cert, {"CARELOG_PG_DATABASE": dbname})

    with pytest.raises(ConfigurationError) as caught:
        build_development(mapping)

    assert str(caught.value) == database_settings.DSQL_DATABASE_ERROR


def test_dsql_refuses_the_password_auth_mode(root_cert):
    mapping = make_dsql_mapping(
        root_cert,
        {"CARELOG_PG_AUTH_MODE": "password", "CARELOG_PG_PASSWORD": SYNTHETIC_PASSWORD},
    )

    with pytest.raises(ConfigurationError) as caught:
        build_development(mapping)

    assert str(caught.value) == database_settings.DSQL_AUTH_MODE_ERROR
    assert SYNTHETIC_PASSWORD not in str(caught.value)


def test_dsql_refuses_a_missing_auth_mode(root_cert):
    # The auth mode is "password" when nothing is set, which Aurora DSQL
    # never accepts.
    mapping = make_dsql_mapping(root_cert, {"CARELOG_PG_AUTH_MODE": None})

    with pytest.raises(ConfigurationError) as caught:
        build_development(mapping)

    assert str(caught.value) == database_settings.DSQL_AUTH_MODE_ERROR


def test_dsql_refuses_a_password_next_to_the_token_mode(root_cert):
    mapping = make_dsql_mapping(root_cert, {"CARELOG_PG_PASSWORD": SYNTHETIC_PASSWORD})

    with pytest.raises(ConfigurationError) as caught:
        build_development(mapping)

    assert str(caught.value) == database_settings.IAM_PASSWORD_ERROR
    assert SYNTHETIC_PASSWORD not in str(caught.value)


@pytest.mark.parametrize("user", ["admin", "Admin", "ADMIN"])
def test_dsql_refuses_the_cluster_admin_user(root_cert, user):
    mapping = make_dsql_mapping(root_cert, {"CARELOG_PG_USER": user})

    with pytest.raises(ConfigurationError) as caught:
        build_development(mapping)

    assert str(caught.value) == database_settings.DSQL_USER_ERROR


def test_dsql_refuses_the_migration_user(root_cert):
    mapping = make_dsql_mapping(root_cert, {"CARELOG_PG_USER": "carelog_migrator"})

    with pytest.raises(ConfigurationError) as caught:
        build_development(mapping)

    assert str(caught.value) == database_settings.MIGRATION_USER_ERROR


@pytest.mark.parametrize("sslmode", [None, "disable", "allow", "prefer", "require", "verify-ca"])
def test_dsql_needs_sslmode_verify_full_in_every_mode(root_cert, sslmode):
    mapping = make_dsql_mapping(root_cert, {"CARELOG_PG_SSLMODE": sslmode})

    with pytest.raises(ConfigurationError) as caught:
        build_development(mapping)

    assert str(caught.value) == database_settings.DSQL_TLS_ERROR


def test_dsql_needs_a_root_certificate_file(root_cert):
    mapping = make_dsql_mapping(root_cert, {"CARELOG_PG_SSLROOTCERT": None})

    with pytest.raises(ConfigurationError) as caught:
        build_development(mapping)

    assert str(caught.value) == database_settings.DSQL_TLS_ERROR


def test_dsql_refuses_the_system_root_store(root_cert):
    mapping = make_dsql_mapping(root_cert, {"CARELOG_PG_SSLROOTCERT": "system"})

    with pytest.raises(ConfigurationError) as caught:
        build_development(mapping)

    assert str(caught.value) == database_settings.SYSTEM_ROOT_ERROR


def test_dsql_refuses_a_relative_root_path(root_cert):
    mapping = make_dsql_mapping(root_cert, {"CARELOG_PG_SSLROOTCERT": "root-ca.pem"})

    with pytest.raises(ConfigurationError) as caught:
        build_development(mapping)

    assert str(caught.value) == database_settings.ROOT_PATH_ERROR


def test_dsql_refuses_a_missing_root_file(root_cert, tmp_path):
    missing = tmp_path / "missing-root.pem"
    mapping = make_dsql_mapping(root_cert, {"CARELOG_PG_SSLROOTCERT": str(missing)})

    with pytest.raises(ConfigurationError) as caught:
        build_development(mapping)

    assert str(caught.value) == database_settings.ROOT_FILE_ERROR
    assert str(missing) not in str(caught.value)


def test_dsql_refuses_a_root_file_that_others_can_write(root_cert):
    os.chmod(root_cert, 0o666)
    mapping = make_dsql_mapping(root_cert)

    with pytest.raises(ConfigurationError) as caught:
        build_development(mapping)

    assert str(caught.value) == database_settings.ROOT_FILE_ERROR


def test_dsql_refuses_a_root_file_that_is_a_symbolic_link(root_cert, tmp_path):
    link = tmp_path / "link-root.pem"
    os.symlink(root_cert, link)
    mapping = make_dsql_mapping(root_cert, {"CARELOG_PG_SSLROOTCERT": str(link)})

    with pytest.raises(ConfigurationError) as caught:
        build_development(mapping)

    assert str(caught.value) == database_settings.ROOT_FILE_ERROR


def test_dsql_refuses_a_root_file_without_a_certificate(root_cert):
    root_cert.write_bytes(b"not a certificate\n")
    os.chmod(root_cert, 0o644)
    mapping = make_dsql_mapping(root_cert)

    with pytest.raises(ConfigurationError) as caught:
        build_development(mapping)

    assert str(caught.value) == database_settings.ROOT_CONTENT_ERROR


def test_postgres_engine_is_not_bound_by_the_dsql_rules():
    # The PostgreSQL development path keeps its present rules: a local host,
    # another port and database, a password and no TLS setting.
    settings = build_development(make_postgres_mapping())

    assert settings.engine == "postgres"
    assert settings.host == "127.0.0.1"
    assert settings.port == "5433"
    assert settings.dbname == "carelog"
    assert settings.sslmode is None
    assert settings.secret.reveal() == SYNTHETIC_PASSWORD


# ---------------------------------------------------------------------------
# Aurora DSQL in production
# ---------------------------------------------------------------------------


def test_dsql_production_gate_is_shipped_closed():
    assert SHIPPED_DSQL_PRODUCTION_ENABLED is False


@pytest.mark.parametrize("runtime_mode", ["production", "staging"])
def test_dsql_is_refused_in_production_while_the_gate_is_closed(
    monkeypatch, root_cert, runtime_mode
):
    monkeypatch.setattr(
        database_settings,
        "PRODUCTION_APPROVED_ROOT_FINGERPRINTS",
        frozenset({SYNTHETIC_PEM_FINGERPRINT}),
    )
    environ = make_production_environ(root_cert, {"CARELOG_ENV": runtime_mode})

    with pytest.raises(ConfigurationError) as caught:
        load_production_database_settings(environ)

    assert str(caught.value) == database_settings.DSQL_PRODUCTION_ERROR


def test_dsql_production_gate_comes_before_every_other_dsql_rule(root_cert):
    # Even a wrong host is reported as the closed gate, so nothing about the
    # other settings is learned while Aurora DSQL is not approved.
    environ = make_production_environ(root_cert, {"CARELOG_PG_HOST": "db.example.internal"})

    with pytest.raises(ConfigurationError) as caught:
        load_production_database_settings(environ)

    assert str(caught.value) == database_settings.DSQL_PRODUCTION_ERROR


def test_dsql_production_is_accepted_only_with_the_gate_and_an_approved_root(
    monkeypatch, root_cert
):
    monkeypatch.setattr(database_settings, "DSQL_PRODUCTION_ENABLED", True)
    environ = make_production_environ(root_cert)

    settings = load_production_database_settings(
        environ, approved_root_fingerprints=frozenset({SYNTHETIC_PEM_FINGERPRINT})
    )

    assert settings.engine == "dsql"
    assert settings.auth_mode == "iam-token"
    assert settings.secret is None


def test_dsql_production_still_needs_an_approved_root_fingerprint(monkeypatch, root_cert):
    monkeypatch.setattr(database_settings, "DSQL_PRODUCTION_ENABLED", True)
    environ = make_production_environ(root_cert)

    # The shipped allowlist is empty, so production fails closed.
    with pytest.raises(ConfigurationError) as caught:
        load_production_database_settings(environ)

    assert str(caught.value) == database_settings.ROOT_NOT_APPROVED_ERROR


def test_dsql_production_keeps_the_dsql_rules_when_the_gate_is_open(monkeypatch, root_cert):
    monkeypatch.setattr(database_settings, "DSQL_PRODUCTION_ENABLED", True)
    environ = make_production_environ(root_cert, {"CARELOG_PG_HOST": "db.example.internal"})

    with pytest.raises(ConfigurationError) as caught:
        load_production_database_settings(
            environ, approved_root_fingerprints=frozenset({SYNTHETIC_PEM_FINGERPRINT})
        )

    assert str(caught.value) == database_settings.DSQL_HOST_ERROR


def test_postgres_production_accepts_the_engine_name(root_cert):
    environ = make_production_environ(
        root_cert,
        {
            "CARELOG_DB_ENGINE": "postgres",
            "CARELOG_PG_HOST": POSTGRES_HOST,
            "CARELOG_PG_DATABASE": "carelog",
            "CARELOG_PG_AUTH_MODE": None,
            "CARELOG_PG_PASSWORD": SYNTHETIC_PASSWORD,
        },
    )

    settings = load_production_database_settings(
        environ, approved_root_fingerprints=frozenset({SYNTHETIC_PEM_FINGERPRINT})
    )

    assert settings.engine == "postgres"
    assert settings.auth_mode == "password"


# ---------------------------------------------------------------------------
# The connection with the dsql engine
# ---------------------------------------------------------------------------


def test_dsql_connection_without_a_provider_fails_closed(monkeypatch, tmp_path, root_cert):
    write_env_file(monkeypatch, tmp_path, make_dsql_mapping(root_cert))
    recorder = install_connect_recorder(monkeypatch)

    with pytest.raises(CredentialError):
        postgres_connection.get_postgres_connection()

    assert recorder.calls == []


def test_dsql_connection_uses_a_new_token_and_verified_tls(monkeypatch, tmp_path, root_cert):
    write_env_file(monkeypatch, tmp_path, make_dsql_mapping(root_cert))
    recorder = install_connect_recorder(monkeypatch)
    provider = CountingProvider()

    first = postgres_connection.get_postgres_connection(credential_provider=provider)
    second = postgres_connection.get_postgres_connection(credential_provider=provider)

    assert first == "fake-connection"
    assert second == "fake-connection"
    assert provider.calls == 2
    assert len(recorder.calls) == 2
    arguments = recorder.calls[0]
    assert arguments["host"] == DSQL_HOST
    assert arguments["port"] == "5432"
    assert arguments["dbname"] == "postgres"
    assert arguments["user"] == DSQL_USER
    assert arguments["password"] == "synthetic-dsql-token-0001"
    assert arguments["sslmode"] == "verify-full"
    assert arguments["sslrootcert"] == str(root_cert)
    assert arguments["gssencmode"] == "disable"
    assert arguments["ssl_min_protocol_version"] == "TLSv1.2"
    assert arguments["connect_timeout"] == 10
    # A token is never used for a second connection.
    assert recorder.calls[1]["password"] == "synthetic-dsql-token-0002"


@pytest.mark.parametrize(
    "overrides",
    [
        {"database": "carelog"},
        {"user": "carelog_migrator"},
        {"user": "admin"},
        {"password": SYNTHETIC_PASSWORD},
        {"database": "postgres", "user": DSQL_USER},
    ],
)
def test_dsql_connection_refuses_every_override(monkeypatch, tmp_path, root_cert, overrides):
    write_env_file(monkeypatch, tmp_path, make_dsql_mapping(root_cert))
    recorder = install_connect_recorder(monkeypatch)
    provider = CountingProvider()

    with pytest.raises(ConfigurationError) as caught:
        postgres_connection.get_postgres_connection(credential_provider=provider, **overrides)

    assert str(caught.value) == postgres_connection.DSQL_OVERRIDE_ERROR
    assert recorder.calls == []
    assert provider.calls == 0


def test_dsql_connection_hides_the_driver_error(monkeypatch, tmp_path, root_cert):
    write_env_file(monkeypatch, tmp_path, make_dsql_mapping(root_cert))
    driver_error = psycopg.OperationalError(
        "connection to " + DSQL_HOST + " failed for synthetic-dsql-token-0001"
    )
    recorder = install_connect_recorder(monkeypatch, error=driver_error)
    provider = CountingProvider()

    with pytest.raises(DatabaseConnectionError) as caught:
        postgres_connection.get_postgres_connection(credential_provider=provider)

    assert str(caught.value) == postgres_connection.CONNECTION_FAILED_ERROR
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    assert DSQL_HOST not in str(caught.value)
    assert "synthetic-dsql-token" not in str(caught.value)
    assert len(recorder.calls) == 1


def test_dsql_connection_has_no_password_fallback_when_the_provider_fails(
    monkeypatch, tmp_path, root_cert
):
    write_env_file(monkeypatch, tmp_path, make_dsql_mapping(root_cert))
    recorder = install_connect_recorder(monkeypatch)
    provider = CountingProvider(error=RuntimeError("provider detail marker"))

    with pytest.raises(CredentialError) as caught:
        postgres_connection.get_postgres_connection(credential_provider=provider)

    assert "provider detail marker" not in str(caught.value)
    assert recorder.calls == []


def test_dsql_connection_refuses_an_expired_token(monkeypatch, tmp_path, root_cert):
    write_env_file(monkeypatch, tmp_path, make_dsql_mapping(root_cert))
    recorder = install_connect_recorder(monkeypatch)

    class ExpiredProvider:
        def get_credential(self, now):
            return WorkloadCredential(
                token="synthetic-dsql-token-expired", expires_at=now - timedelta(seconds=1)
            )

    with pytest.raises(CredentialError):
        postgres_connection.get_postgres_connection(credential_provider=ExpiredProvider())

    assert recorder.calls == []


def make_settings_object(root_cert, **changes):
    values = {
        "runtime_mode": "development",
        "host": DSQL_HOST,
        "port": "5432",
        "dbname": "postgres",
        "user": DSQL_USER,
        "auth_mode": "iam-token",
        "sslmode": "verify-full",
        "sslrootcert": str(root_cert),
        "connect_timeout": 10,
        "secret": None,
        "engine": "dsql",
    }
    for name in changes:
        values[name] = changes[name]
    return DatabaseSettings(**values)


def install_settings_object(monkeypatch, settings):
    # Settings that did not come from the settings loader. The connection
    # code must check its own rules again.
    def fake_load_database_settings():
        return settings

    monkeypatch.setattr(
        postgres_connection, "load_database_settings", fake_load_database_settings
    )


def test_dsql_engine_with_a_password_setting_object_is_refused(monkeypatch, root_cert):
    settings = make_settings_object(
        root_cert,
        auth_mode="password",
        secret=database_settings.DatabaseSecret(SYNTHETIC_PASSWORD),
    )
    install_settings_object(monkeypatch, settings)
    recorder = install_connect_recorder(monkeypatch)

    with pytest.raises(ConfigurationError) as caught:
        postgres_connection.get_postgres_connection(credential_provider=CountingProvider())

    assert str(caught.value) == database_settings.DSQL_AUTH_MODE_ERROR
    assert recorder.calls == []


@pytest.mark.parametrize("engine", ["DSQL", "Dsql", "aurora", "postgresql", "", "dsql "])
def test_connection_refuses_a_setting_object_with_an_unknown_engine(
    monkeypatch, root_cert, engine
):
    # An unknown engine must never select the PostgreSQL rules for a host
    # that is an Aurora DSQL cluster.
    install_settings_object(monkeypatch, make_settings_object(root_cert, engine=engine))
    recorder = install_connect_recorder(monkeypatch)
    provider = CountingProvider()

    with pytest.raises(ConfigurationError) as caught:
        postgres_connection.get_postgres_connection(credential_provider=provider)

    assert str(caught.value) == "Invalid database setting: CARELOG_DB_ENGINE"
    assert recorder.calls == []
    assert provider.calls == 0


@pytest.mark.parametrize("sslmode", [None, "disable", "prefer", "require", "verify-ca"])
def test_dsql_connection_checks_the_tls_mode_of_a_setting_object(
    monkeypatch, root_cert, sslmode
):
    install_settings_object(monkeypatch, make_settings_object(root_cert, sslmode=sslmode))
    recorder = install_connect_recorder(monkeypatch)
    provider = CountingProvider()

    with pytest.raises(ConfigurationError) as caught:
        postgres_connection.get_postgres_connection(credential_provider=provider)

    assert str(caught.value) == database_settings.DSQL_TLS_ERROR
    assert recorder.calls == []
    assert provider.calls == 0


def test_dsql_connection_needs_a_root_file_in_a_setting_object(monkeypatch, root_cert):
    install_settings_object(monkeypatch, make_settings_object(root_cert, sslrootcert=None))
    recorder = install_connect_recorder(monkeypatch)

    with pytest.raises(ConfigurationError) as caught:
        postgres_connection.get_postgres_connection(credential_provider=CountingProvider())

    assert str(caught.value) == database_settings.DSQL_TLS_ERROR
    assert recorder.calls == []


def test_dsql_production_connection_keeps_the_dsql_rules(monkeypatch, root_cert):
    settings = make_settings_object(root_cert, runtime_mode="production")
    install_settings_object(monkeypatch, settings)
    recorder = install_connect_recorder(monkeypatch)
    provider = CountingProvider()

    postgres_connection.get_postgres_connection(credential_provider=provider)

    arguments = recorder.calls[0]
    assert arguments["password"] == "synthetic-dsql-token-0001"
    assert arguments["sslmode"] == "verify-full"
    assert arguments["gssencmode"] == "disable"
    assert arguments["ssl_min_protocol_version"] == "TLSv1.2"

    with pytest.raises(ConfigurationError) as caught:
        postgres_connection.get_postgres_connection(
            credential_provider=provider, user="carelog_migrator"
        )

    assert str(caught.value) == postgres_connection.DSQL_OVERRIDE_ERROR
    assert len(recorder.calls) == 1
    assert provider.calls == 1


@pytest.mark.parametrize(
    "name", ["PGHOSTADDR", "PGSERVICE", "PGSSLCERT", "PGSSLKEY", "PGOPTIONS", "PGPASSWORD"]
)
def test_dsql_refuses_libpq_variables_outside_production(
    monkeypatch, tmp_path, root_cert, name
):
    write_env_file(monkeypatch, tmp_path, make_dsql_mapping(root_cert))
    monkeypatch.setenv(name, "synthetic-libpq-value-0001")
    recorder = install_connect_recorder(monkeypatch)
    provider = CountingProvider()

    with pytest.raises(ConfigurationError) as caught:
        postgres_connection.get_postgres_connection(credential_provider=provider)

    assert str(caught.value) == database_settings.DSQL_LIBPQ_VARIABLE_ERROR
    assert "synthetic-libpq-value-0001" not in str(caught.value)
    assert recorder.calls == []
    assert provider.calls == 0


def test_postgres_development_still_allows_a_libpq_variable(monkeypatch, tmp_path):
    # The PostgreSQL development path is unchanged: the PG variable rule of
    # development applies to the dsql engine only.
    write_env_file(monkeypatch, tmp_path, make_postgres_mapping())
    monkeypatch.setenv("PGAPPNAME", "synthetic-app-name")
    recorder = install_connect_recorder(monkeypatch)

    postgres_connection.get_postgres_connection()

    assert len(recorder.calls) == 1


def test_postgres_development_connection_is_unchanged(monkeypatch, tmp_path):
    write_env_file(monkeypatch, tmp_path, make_postgres_mapping())
    recorder = install_connect_recorder(monkeypatch)

    connection = postgres_connection.get_postgres_connection()

    assert connection == "fake-connection"
    arguments = recorder.calls[0]
    assert arguments["host"] == "127.0.0.1"
    assert arguments["password"] == SYNTHETIC_PASSWORD
    assert arguments["options"] == "-c timezone=UTC"
    assert "gssencmode" not in arguments
    assert "ssl_min_protocol_version" not in arguments
    assert "sslmode" not in arguments


def test_postgres_development_connection_still_allows_the_migration_overrides(
    monkeypatch, tmp_path
):
    write_env_file(monkeypatch, tmp_path, make_postgres_mapping())
    recorder = install_connect_recorder(monkeypatch)

    postgres_connection.get_postgres_connection(
        database="carelog_other", user="carelog_migrator", password="synthetic-override-0001"
    )

    arguments = recorder.calls[0]
    assert arguments["dbname"] == "carelog_other"
    assert arguments["user"] == "carelog_migrator"
    assert arguments["password"] == "synthetic-override-0001"


# ---------------------------------------------------------------------------
# Token lifetime and TLS of every token connection (security contract v1.1)
# ---------------------------------------------------------------------------


def test_dsql_token_lifetime_limit_is_15_minutes():
    assert workload_credentials.DSQL_MAX_CREDENTIAL_LIFETIME == timedelta(minutes=15)
    assert workload_credentials.MAX_CREDENTIAL_LIFETIME == timedelta(minutes=60)


@pytest.mark.parametrize(
    "lifetime",
    [timedelta(minutes=15, seconds=30), timedelta(minutes=16), timedelta(minutes=60)],
)
def test_dsql_connection_refuses_a_token_that_lives_longer_than_15_minutes(
    monkeypatch, tmp_path, root_cert, lifetime
):
    write_env_file(monkeypatch, tmp_path, make_dsql_mapping(root_cert))
    recorder = install_connect_recorder(monkeypatch)
    provider = CountingProvider(lifetime=lifetime)

    with pytest.raises(CredentialError) as caught:
        postgres_connection.get_postgres_connection(credential_provider=provider)

    assert str(caught.value) == workload_credentials.LIFETIME_ERROR
    assert "synthetic-dsql-token" not in str(caught.value)
    assert recorder.calls == []


def test_dsql_connection_accepts_a_token_of_a_shorter_lifetime(
    monkeypatch, tmp_path, root_cert
):
    write_env_file(monkeypatch, tmp_path, make_dsql_mapping(root_cert))
    recorder = install_connect_recorder(monkeypatch)
    provider = CountingProvider(lifetime=timedelta(minutes=10))

    postgres_connection.get_postgres_connection(credential_provider=provider)

    assert len(recorder.calls) == 1


def test_postgres_token_connection_keeps_the_general_lifetime_limit(monkeypatch, root_cert):
    # The shorter limit belongs to the dsql engine only.
    settings = make_settings_object(
        root_cert, engine="postgres", host=POSTGRES_HOST, dbname="carelog"
    )
    install_settings_object(monkeypatch, settings)
    recorder = install_connect_recorder(monkeypatch)
    provider = CountingProvider(lifetime=timedelta(minutes=45))

    postgres_connection.get_postgres_connection(credential_provider=provider)

    assert len(recorder.calls) == 1


def test_token_is_passed_only_as_the_password_argument(monkeypatch, tmp_path, root_cert):
    write_env_file(monkeypatch, tmp_path, make_dsql_mapping(root_cert))
    recorder = install_connect_recorder(monkeypatch)

    postgres_connection.get_postgres_connection(credential_provider=CountingProvider())

    arguments = recorder.calls[0]
    token = "synthetic-dsql-token-0001"
    holders = []
    for name in arguments:
        if token in str(arguments[name]):
            holders.append(name)
    assert holders == ["password"]
    assert "conninfo" not in arguments
    assert "application_name" not in arguments


@pytest.mark.parametrize("max_lifetime", [timedelta(0), timedelta(seconds=-1), timedelta(minutes=61)])
def test_lifetime_limit_can_only_shorten_the_general_limit(max_lifetime):
    now = workload_credentials.utc_now()

    with pytest.raises(ValueError):
        workload_credentials.get_checked_credential(
            CountingProvider(), now=now, max_lifetime=max_lifetime
        )


def test_lifetime_limit_must_be_a_timedelta():
    now = workload_credentials.utc_now()

    with pytest.raises(TypeError):
        workload_credentials.get_checked_credential(
            CountingProvider(), now=now, max_lifetime=900
        )


@pytest.mark.parametrize("sslmode", [None, "disable", "prefer", "require", "verify-ca"])
def test_postgres_token_connection_needs_verified_tls_in_development(
    monkeypatch, root_cert, sslmode
):
    # A token must not be sent over an unverified connection, also with the
    # postgres engine outside production.
    settings = make_settings_object(
        root_cert, engine="postgres", host=POSTGRES_HOST, dbname="carelog", sslmode=sslmode
    )
    install_settings_object(monkeypatch, settings)
    recorder = install_connect_recorder(monkeypatch)
    provider = CountingProvider()

    with pytest.raises(ConfigurationError) as caught:
        postgres_connection.get_postgres_connection(credential_provider=provider)

    assert str(caught.value) == postgres_connection.TOKEN_TLS_ERROR
    assert recorder.calls == []
    assert provider.calls == 0


def test_postgres_token_connection_needs_a_root_file_in_development(monkeypatch, root_cert):
    settings = make_settings_object(
        root_cert, engine="postgres", host=POSTGRES_HOST, dbname="carelog", sslrootcert=None
    )
    install_settings_object(monkeypatch, settings)
    recorder = install_connect_recorder(monkeypatch)
    provider = CountingProvider()

    with pytest.raises(ConfigurationError) as caught:
        postgres_connection.get_postgres_connection(credential_provider=provider)

    assert str(caught.value) == postgres_connection.TOKEN_TLS_ERROR
    assert recorder.calls == []
    assert provider.calls == 0


def test_postgres_token_connection_in_development_uses_the_strict_tls_arguments(
    monkeypatch, root_cert
):
    settings = make_settings_object(
        root_cert, engine="postgres", host=POSTGRES_HOST, dbname="carelog"
    )
    install_settings_object(monkeypatch, settings)
    recorder = install_connect_recorder(monkeypatch)

    postgres_connection.get_postgres_connection(credential_provider=CountingProvider())

    arguments = recorder.calls[0]
    assert arguments["sslmode"] == "verify-full"
    assert arguments["sslrootcert"] == str(root_cert)
    assert arguments["gssencmode"] == "disable"
    assert arguments["ssl_min_protocol_version"] == "TLSv1.2"


# ---------------------------------------------------------------------------
# The engine of the checked settings, for the transaction runners
# ---------------------------------------------------------------------------


def test_get_database_engine_is_postgres_by_default(monkeypatch, tmp_path):
    write_env_file(monkeypatch, tmp_path, make_postgres_mapping())

    assert postgres_connection.get_database_engine() == "postgres"


def test_get_database_engine_reports_dsql(monkeypatch, tmp_path, root_cert):
    write_env_file(monkeypatch, tmp_path, make_dsql_mapping(root_cert))

    assert postgres_connection.get_database_engine() == "dsql"


def test_get_database_engine_opens_no_connection(monkeypatch, tmp_path, root_cert):
    write_env_file(monkeypatch, tmp_path, make_dsql_mapping(root_cert))
    recorder = install_connect_recorder(monkeypatch)

    postgres_connection.get_database_engine()

    assert recorder.calls == []


def test_get_database_engine_refuses_an_unknown_engine_in_the_settings_file(
    monkeypatch, tmp_path
):
    write_env_file(
        monkeypatch, tmp_path, make_postgres_mapping({"CARELOG_DB_ENGINE": "aurora"})
    )

    with pytest.raises(ConfigurationError) as caught:
        postgres_connection.get_database_engine()

    assert str(caught.value) == "Invalid database setting: CARELOG_DB_ENGINE"


@pytest.mark.parametrize("engine", ["DSQL", "aurora", ""])
def test_get_database_engine_refuses_an_unknown_engine_in_a_setting_object(
    monkeypatch, root_cert, engine
):
    install_settings_object(monkeypatch, make_settings_object(root_cert, engine=engine))

    with pytest.raises(ConfigurationError) as caught:
        postgres_connection.get_database_engine()

    assert str(caught.value) == "Invalid database setting: CARELOG_DB_ENGINE"
