"""Tests for the Aurora DSQL token provider of the runtime.

All values are synthetic. No test sends a request: botocore signs a token
locally, and the tests that use the real botocore signer also block every
socket connection, so a network call would fail the test. No test connects to
a database: psycopg.connect is replaced by a recorder.
"""

import logging
import os
import pickle
import socket
import sys
from datetime import datetime
from datetime import timedelta
from datetime import timezone

import pytest

from carelog.config.errors import ConfigurationError
from carelog.config.errors import CredentialError
from carelog.database import dsql_credentials
from carelog.database import postgres_connection
from carelog.database import workload_credentials
from carelog.database.dsql_credentials import DsqlCredentialProvider
from carelog.database.dsql_credentials import create_dsql_credential_provider
from carelog.database.workload_credentials import WorkloadCredential
from tests.environment_isolation import clean_ambient_environment

DSQL_HOST = "abcdefghijklmnopqrstuvwx12.dsql.eu-north-1.on.aws"
OTHER_DSQL_HOST = "zyxwvutsrqponmlkjihgfedc34.dsql.eu-north-1.on.aws"
DSQL_USER = "carelog_app"

ACCESS_KEY_ID = "ASIASYNTHETICKEY0001"
OTHER_ACCESS_KEY_ID = "ASIASYNTHETICKEY0002"
LONG_LIVED_ACCESS_KEY_ID = "AKIASYNTHETICKEY0001"
SECRET_KEY = "synthetic-aws-secret-0001"
SESSION_TOKEN = "synthetic-aws-session-0001"

NOW = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)

SYNTHETIC_PEM = (
    "-----BEGIN CERTIFICATE-----\n"
    "c3ludGhldGljLXJvb3QtY2VydGlmaWNhdGUtZm9yLWRzcWwtdGVzdHM=\n"
    "-----END CERTIFICATE-----\n"
)


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch, tmp_path):
    # Every test starts without CARELOG_*, AWS_* and PG* variables, without a
    # .env file and without a kept provider.
    clean_ambient_environment(monkeypatch)
    monkeypatch.setattr(postgres_connection, "ENV_FILE", tmp_path / "absent.env")
    monkeypatch.setattr(postgres_connection, "_DSQL_PROVIDERS", {})


@pytest.fixture(autouse=True)
def block_network(monkeypatch):
    # Signing a token is local. Any socket connection or name lookup in these
    # tests is a defect.
    def refuse(*args, **kwargs):
        raise AssertionError("network use is not allowed in these tests")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


@pytest.fixture
def restore_botocore_logger():
    # Gives the "botocore" logger and puts back the levels of both loggers
    # that the provider changes.
    logger = logging.getLogger("botocore")
    auth_logger = logging.getLogger("botocore.auth")
    level = logger.level
    auth_level = auth_logger.level
    yield logger
    logger.setLevel(level)
    auth_logger.setLevel(auth_level)


def make_aws_environ(changes=None):
    environ = {
        "AWS_ACCESS_KEY_ID": ACCESS_KEY_ID,
        "AWS_SECRET_ACCESS_KEY": SECRET_KEY,
        "AWS_SESSION_TOKEN": SESSION_TOKEN,
    }
    if changes is not None:
        for name in changes:
            value = changes[name]
            if value is None:
                environ.pop(name, None)
            else:
                environ[name] = value
    return environ


class FakeSigningClient:
    """Stands in for the botocore client and records every signing call."""

    def __init__(self, result="synthetic-signed-token", error=None):
        self.calls = []
        self.result = result
        self.error = error

    def generate_db_connect_auth_token(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.result

    def generate_db_connect_admin_auth_token(self, **kwargs):
        raise AssertionError("the administrator signer must never be called")


class ClientFactory:
    """Replaces _create_signing_client and records how clients are built."""

    def __init__(self, result="synthetic-signed-token", error=None):
        self.calls = []
        self.clients = []
        self.result = result
        self.error = error

    def create(self, region, access_key_id, secret_key, session_token):
        self.calls.append((region, access_key_id, secret_key, session_token))
        client = FakeSigningClient(result=self.result, error=self.error)
        self.clients.append(client)
        return client


def install_client_factory(monkeypatch, result="synthetic-signed-token", error=None):
    factory = ClientFactory(result=result, error=error)
    monkeypatch.setattr(dsql_credentials, "_create_signing_client", factory.create)
    return factory


class ConnectRecorder:
    """Replaces psycopg.connect and records the keyword arguments."""

    def __init__(self):
        self.calls = []

    def connect(self, **kwargs):
        self.calls.append(kwargs)
        return "fake-connection"


def install_connect_recorder(monkeypatch):
    recorder = ConnectRecorder()
    monkeypatch.setattr(postgres_connection.psycopg, "connect", recorder.connect)
    return recorder


def write_dsql_env_file(monkeypatch, tmp_path, host=DSQL_HOST):
    root_cert = tmp_path / "root-ca.pem"
    root_cert.write_bytes(SYNTHETIC_PEM.encode("ascii"))
    os.chmod(root_cert, 0o644)
    env_file = tmp_path / "dsql.env"
    env_file.write_text(
        "CARELOG_DB_ENGINE=dsql\n"
        "CARELOG_PG_HOST=" + host + "\n"
        "CARELOG_PG_PORT=5432\n"
        "CARELOG_PG_DATABASE=postgres\n"
        "CARELOG_PG_USER=" + DSQL_USER + "\n"
        "CARELOG_PG_AUTH_MODE=iam-token\n"
        "CARELOG_PG_SSLMODE=verify-full\n"
        "CARELOG_PG_SSLROOTCERT=" + str(root_cert) + "\n"
    )
    monkeypatch.setattr(postgres_connection, "ENV_FILE", env_file)
    monkeypatch.setenv("CARELOG_ENV", "development")


def set_aws_environment(monkeypatch, changes=None):
    environ = make_aws_environ(changes)
    for name in environ:
        monkeypatch.setenv(name, environ[name])


# ---------------------------------------------------------------------------
# The provider with the real botocore signer (local signing, no network)
# ---------------------------------------------------------------------------


def test_provider_signs_a_non_admin_token_for_the_cluster(restore_botocore_logger):
    provider = DsqlCredentialProvider(hostname=DSQL_HOST, environ=make_aws_environ())

    credential = provider.get_credential(NOW)

    assert type(credential) is WorkloadCredential
    token = credential.token
    assert token.startswith(DSQL_HOST + "/?")
    assert "Action=DbConnect&" in token
    assert "DbConnectAdmin" not in token
    assert "X-Amz-Expires=900&" in token
    assert "%2Feu-north-1%2Fdsql%2Faws4_request" in token
    assert "X-Amz-Credential=" + ACCESS_KEY_ID in token
    assert "X-Amz-Signature=" in token
    # The secret key signs the token and is never part of it.
    assert SECRET_KEY not in token


def test_provider_credential_lives_15_minutes_and_passes_the_dsql_check(
    restore_botocore_logger,
):
    provider = DsqlCredentialProvider(hostname=DSQL_HOST, environ=make_aws_environ())

    credential = provider.get_credential(NOW)

    assert credential.expires_at == NOW + timedelta(minutes=15)
    workload_credentials.check_credential_validity(
        credential,
        now=NOW,
        max_lifetime=workload_credentials.DSQL_MAX_CREDENTIAL_LIFETIME,
    )


def test_provider_caps_token_expiry_to_aws_environment_expiry(restore_botocore_logger):
    environ = make_aws_environ({
        "AWS_CREDENTIAL_EXPIRATION": "2026-12-12T12:04:00Z",
    })
    provider = DsqlCredentialProvider(hostname=DSQL_HOST, environ=environ)

    credential = provider.get_credential(NOW)

    assert credential.expires_at == NOW + timedelta(minutes=4)


def test_provider_fails_closed_for_invalid_aws_environment_expiry():
    environ = make_aws_environ({"AWS_CREDENTIAL_EXPIRATION": "invalid"})
    provider = DsqlCredentialProvider(hostname=DSQL_HOST, environ=environ)

    with pytest.raises(CredentialError):
        provider.get_credential(NOW)


def test_asked_token_lifetime_is_the_limit_of_the_connection_code():
    assert dsql_credentials.TOKEN_LIFETIME == timedelta(minutes=15)
    assert dsql_credentials.TOKEN_LIFETIME == workload_credentials.DSQL_MAX_CREDENTIAL_LIFETIME


def test_botocore_debug_logging_never_shows_the_credentials(restore_botocore_logger):
    records = []

    class Collector(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    collector = Collector(level=logging.DEBUG)
    root_logger = logging.getLogger()
    root_level = root_logger.level
    root_logger.addHandler(collector)
    root_logger.setLevel(logging.DEBUG)
    restore_botocore_logger.setLevel(logging.DEBUG)
    try:
        provider = DsqlCredentialProvider(hostname=DSQL_HOST, environ=make_aws_environ())
        credential = provider.get_credential(NOW)
    finally:
        root_logger.removeHandler(collector)
        root_logger.setLevel(root_level)

    assert restore_botocore_logger.level >= logging.WARNING
    for message in records:
        assert SECRET_KEY not in message
        assert SESSION_TOKEN not in message
        assert credential.token not in message


def test_debug_logging_turned_on_later_never_shows_the_credentials(restore_botocore_logger):
    # The logging settings change after the signing client was built: both
    # loggers are set to DEBUG again before the second token is signed.
    records = []

    class Collector(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    collector = Collector(level=logging.DEBUG)
    root_logger = logging.getLogger()
    root_level = root_logger.level
    auth_logger = logging.getLogger("botocore.auth")
    root_logger.addHandler(collector)
    root_logger.setLevel(logging.DEBUG)
    try:
        provider = DsqlCredentialProvider(hostname=DSQL_HOST, environ=make_aws_environ())
        provider.get_credential(NOW)
        restore_botocore_logger.setLevel(logging.DEBUG)
        auth_logger.setLevel(logging.DEBUG)
        credential = provider.get_credential(NOW)
    finally:
        root_logger.removeHandler(collector)
        root_logger.setLevel(root_level)

    assert restore_botocore_logger.level == logging.WARNING
    assert auth_logger.level == logging.WARNING
    for message in records:
        assert SECRET_KEY not in message
        assert SESSION_TOKEN not in message
        assert credential.token not in message


def test_provider_keeps_a_stricter_botocore_log_level(monkeypatch, restore_botocore_logger):
    install_client_factory(monkeypatch)
    restore_botocore_logger.setLevel(logging.ERROR)
    provider = DsqlCredentialProvider(hostname=DSQL_HOST, environ=make_aws_environ())

    provider.get_credential(NOW)

    assert restore_botocore_logger.level == logging.ERROR


def test_provider_reads_only_the_given_environment(monkeypatch, restore_botocore_logger):
    # The process environment holds other credentials. The provider must sign
    # with the ones it was given.
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", OTHER_ACCESS_KEY_ID)
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "synthetic-aws-secret-0002")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "synthetic-aws-session-0002")
    provider = DsqlCredentialProvider(hostname=DSQL_HOST, environ=make_aws_environ())

    token = provider.get_credential(NOW).token

    assert "X-Amz-Credential=" + ACCESS_KEY_ID in token
    assert OTHER_ACCESS_KEY_ID not in token


# ---------------------------------------------------------------------------
# The provider with a recorded signing client
# ---------------------------------------------------------------------------


def test_provider_signs_again_for_every_credential(monkeypatch):
    factory = install_client_factory(monkeypatch)
    provider = DsqlCredentialProvider(hostname=DSQL_HOST, environ=make_aws_environ())

    provider.get_credential(NOW)
    provider.get_credential(NOW + timedelta(seconds=5))

    assert len(factory.calls) == 1
    client = factory.clients[0]
    assert len(client.calls) == 2
    assert client.calls[0] == {
        "Hostname": DSQL_HOST,
        "Region": "eu-north-1",
        "ExpiresIn": 900,
    }


def test_provider_gives_the_credentials_to_the_client_directly(monkeypatch):
    factory = install_client_factory(monkeypatch)
    provider = DsqlCredentialProvider(hostname=DSQL_HOST, environ=make_aws_environ())

    provider.get_credential(NOW)

    assert factory.calls == [("eu-north-1", ACCESS_KEY_ID, SECRET_KEY, SESSION_TOKEN)]


def test_provider_builds_a_new_client_when_the_access_key_changes(monkeypatch):
    factory = install_client_factory(monkeypatch)
    environ = make_aws_environ()
    provider = DsqlCredentialProvider(hostname=DSQL_HOST, environ=environ)

    provider.get_credential(NOW)
    environ["AWS_ACCESS_KEY_ID"] = OTHER_ACCESS_KEY_ID
    environ["AWS_SECRET_ACCESS_KEY"] = "synthetic-aws-secret-0002"
    environ["AWS_SESSION_TOKEN"] = "synthetic-aws-session-0002"
    provider.get_credential(NOW)

    assert len(factory.calls) == 2
    assert factory.calls[1][1] == OTHER_ACCESS_KEY_ID
    assert len(factory.clients[0].calls) == 1
    assert len(factory.clients[1].calls) == 1


@pytest.mark.parametrize(
    "name, value",
    [
        ("AWS_SECRET_ACCESS_KEY", "synthetic-aws-secret-0002"),
        ("AWS_SESSION_TOKEN", "synthetic-aws-session-0002"),
    ],
)
def test_provider_builds_a_new_client_when_only_one_secret_value_changes(
    monkeypatch, name, value
):
    # The access key id stays the same. The client must still be built again,
    # so that it never signs with a value that is no longer current.
    factory = install_client_factory(monkeypatch)
    environ = make_aws_environ()
    provider = DsqlCredentialProvider(hostname=DSQL_HOST, environ=environ)

    provider.get_credential(NOW)
    environ[name] = value
    provider.get_credential(NOW)

    assert len(factory.calls) == 2
    assert factory.calls[1][0] == "eu-north-1"
    assert factory.calls[1][1] == ACCESS_KEY_ID
    assert value in factory.calls[1]


def test_provider_keeps_only_a_digest_of_the_credentials(monkeypatch):
    install_client_factory(monkeypatch)
    provider = DsqlCredentialProvider(hostname=DSQL_HOST, environ=make_aws_environ())

    provider.get_credential(NOW)

    fingerprint = provider._fingerprint
    assert type(fingerprint) is str
    assert len(fingerprint) == 64
    assert ACCESS_KEY_ID not in fingerprint
    assert SECRET_KEY not in fingerprint
    assert SESSION_TOKEN not in fingerprint


def test_credential_digest_separates_the_three_values():
    first = dsql_credentials._fingerprint_credentials("ASIAab", "c", "d")
    second = dsql_credentials._fingerprint_credentials("ASIAa", "bc", "d")
    third = dsql_credentials._fingerprint_credentials("ASIAa", "b", "cd")

    assert first != second
    assert second != third
    assert first != third


@pytest.mark.parametrize(
    "changes",
    [
        {"AWS_ACCESS_KEY_ID": None},
        {"AWS_SECRET_ACCESS_KEY": None},
        {"AWS_SESSION_TOKEN": None},
        {"AWS_ACCESS_KEY_ID": ""},
        {"AWS_SECRET_ACCESS_KEY": ""},
        {"AWS_SESSION_TOKEN": ""},
        {"AWS_SESSION_TOKEN": 123},
        {"AWS_SECRET_ACCESS_KEY": b"synthetic-bytes"},
        {"AWS_SESSION_TOKEN": "x" * 8193},
    ],
)
def test_provider_needs_all_three_temporary_credential_values(monkeypatch, changes):
    factory = install_client_factory(monkeypatch)
    provider = DsqlCredentialProvider(hostname=DSQL_HOST, environ=make_aws_environ(changes))

    with pytest.raises(CredentialError) as caught:
        provider.get_credential(NOW)

    assert str(caught.value) == dsql_credentials.AWS_CREDENTIALS_ERROR
    assert factory.calls == []


@pytest.mark.parametrize(
    "access_key_id", [LONG_LIVED_ACCESS_KEY_ID, "asiasynthetickey0001", "SYNTHETIC", " ASIAKEY"]
)
def test_provider_refuses_an_access_key_that_is_not_temporary(monkeypatch, access_key_id):
    factory = install_client_factory(monkeypatch)
    environ = make_aws_environ({"AWS_ACCESS_KEY_ID": access_key_id})
    provider = DsqlCredentialProvider(hostname=DSQL_HOST, environ=environ)

    with pytest.raises(CredentialError) as caught:
        provider.get_credential(NOW)

    assert str(caught.value) == dsql_credentials.AWS_CREDENTIALS_ERROR
    assert access_key_id not in str(caught.value)
    assert factory.calls == []


def test_provider_hides_the_error_of_the_signer(monkeypatch):
    error = RuntimeError("signer detail " + SECRET_KEY + " " + SESSION_TOKEN)
    install_client_factory(monkeypatch, error=error)
    provider = DsqlCredentialProvider(hostname=DSQL_HOST, environ=make_aws_environ())

    with pytest.raises(CredentialError) as caught:
        provider.get_credential(NOW)

    assert str(caught.value) == dsql_credentials.SIGNING_FAILED_ERROR
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


@pytest.mark.parametrize("result", ["", None, b"synthetic-bytes", 12345])
def test_provider_refuses_an_unusable_answer_of_the_signer(monkeypatch, result):
    install_client_factory(monkeypatch, result=result)
    provider = DsqlCredentialProvider(hostname=DSQL_HOST, environ=make_aws_environ())

    with pytest.raises(CredentialError) as caught:
        provider.get_credential(NOW)

    assert str(caught.value) == dsql_credentials.SIGNING_FAILED_ERROR


@pytest.mark.parametrize(
    "hostname",
    [
        "abcdefghijklmnopqrstuvwx12.dsql.eu-west-1.on.aws",
        "abcdefghijklmnopqrstuvwx12.dsql.us-east-1.on.aws",
        "db.example.internal",
        "localhost",
        "",
        None,
        123,
    ],
)
def test_provider_is_built_only_for_an_approved_cluster_endpoint(hostname):
    with pytest.raises(ConfigurationError):
        DsqlCredentialProvider(hostname=hostname, environ=make_aws_environ())


def test_create_provider_has_one_fixed_error_for_a_refused_host():
    with pytest.raises(CredentialError) as caught:
        create_dsql_credential_provider("db.example.internal", make_aws_environ())

    assert str(caught.value) == dsql_credentials.PROVIDER_UNAVAILABLE_ERROR
    assert "db.example.internal" not in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


def test_provider_is_a_closed_secret_holder(monkeypatch):
    install_client_factory(monkeypatch)
    provider = DsqlCredentialProvider(hostname=DSQL_HOST, environ=make_aws_environ())
    provider.get_credential(NOW)

    assert repr(provider) == "DsqlCredentialProvider(<hidden>)"
    assert str(provider) == "DsqlCredentialProvider(<hidden>)"
    with pytest.raises(AttributeError):
        provider._hostname = OTHER_DSQL_HOST
    with pytest.raises(AttributeError):
        del provider._client
    with pytest.raises(TypeError):
        vars(provider)
    with pytest.raises(TypeError):
        pickle.dumps(provider)


def test_client_builder_turns_off_botocore_debug_logging(restore_botocore_logger):
    restore_botocore_logger.setLevel(logging.DEBUG)

    dsql_credentials._create_signing_client(
        "eu-north-1", ACCESS_KEY_ID, SECRET_KEY, SESSION_TOKEN
    )

    assert restore_botocore_logger.level == logging.WARNING


def test_real_client_offers_the_non_admin_signer(restore_botocore_logger):
    client = dsql_credentials._create_signing_client(
        "eu-north-1", ACCESS_KEY_ID, SECRET_KEY, SESSION_TOKEN
    )

    assert callable(client.generate_db_connect_auth_token)


# ---------------------------------------------------------------------------
# The connection code and the runtime provider
# ---------------------------------------------------------------------------


def test_runtime_provider_gate_is_shipped_closed():
    assert postgres_connection.DSQL_RUNTIME_PROVIDER_ENABLED is False


def test_closed_gate_keeps_the_dsql_connection_failing_closed(monkeypatch, tmp_path):
    # Valid temporary credentials exist, but the gate is closed: the runtime
    # must not make a provider of its own accord.
    write_dsql_env_file(monkeypatch, tmp_path)
    set_aws_environment(monkeypatch)
    factory = install_client_factory(monkeypatch)
    recorder = install_connect_recorder(monkeypatch)

    with pytest.raises(CredentialError) as caught:
        postgres_connection.get_postgres_connection()

    assert str(caught.value) == workload_credentials.NO_PROVIDER_ERROR
    assert factory.calls == []
    assert recorder.calls == []
    assert postgres_connection._DSQL_PROVIDERS == {}


def test_open_gate_connects_with_a_signed_token(monkeypatch, tmp_path):
    monkeypatch.setattr(postgres_connection, "DSQL_RUNTIME_PROVIDER_ENABLED", True)
    write_dsql_env_file(monkeypatch, tmp_path)
    set_aws_environment(monkeypatch)
    factory = install_client_factory(monkeypatch, result="synthetic-signed-token-0001")
    recorder = install_connect_recorder(monkeypatch)

    connection = postgres_connection.get_postgres_connection()

    assert connection == "fake-connection"
    arguments = recorder.calls[0]
    assert arguments["password"] == "synthetic-signed-token-0001"
    assert arguments["host"] == DSQL_HOST
    assert arguments["user"] == DSQL_USER
    assert arguments["sslmode"] == "verify-full"
    assert arguments["gssencmode"] == "disable"
    assert factory.calls == [("eu-north-1", ACCESS_KEY_ID, SECRET_KEY, SESSION_TOKEN)]


def test_open_gate_keeps_one_provider_and_signs_for_every_connection(monkeypatch, tmp_path):
    monkeypatch.setattr(postgres_connection, "DSQL_RUNTIME_PROVIDER_ENABLED", True)
    write_dsql_env_file(monkeypatch, tmp_path)
    set_aws_environment(monkeypatch)
    factory = install_client_factory(monkeypatch)
    recorder = install_connect_recorder(monkeypatch)

    postgres_connection.get_postgres_connection()
    postgres_connection.get_postgres_connection()
    postgres_connection.get_postgres_connection()

    assert len(recorder.calls) == 3
    assert len(factory.calls) == 1
    assert len(factory.clients[0].calls) == 3
    assert list(postgres_connection._DSQL_PROVIDERS) == [DSQL_HOST]


def test_open_gate_without_aws_credentials_fails_closed(monkeypatch, tmp_path):
    monkeypatch.setattr(postgres_connection, "DSQL_RUNTIME_PROVIDER_ENABLED", True)
    write_dsql_env_file(monkeypatch, tmp_path)
    factory = install_client_factory(monkeypatch)
    recorder = install_connect_recorder(monkeypatch)

    with pytest.raises(CredentialError):
        postgres_connection.get_postgres_connection()

    assert factory.calls == []
    assert recorder.calls == []


def test_open_gate_refuses_a_long_lived_access_key(monkeypatch, tmp_path):
    monkeypatch.setattr(postgres_connection, "DSQL_RUNTIME_PROVIDER_ENABLED", True)
    write_dsql_env_file(monkeypatch, tmp_path)
    set_aws_environment(monkeypatch, {"AWS_ACCESS_KEY_ID": LONG_LIVED_ACCESS_KEY_ID})
    factory = install_client_factory(monkeypatch)
    recorder = install_connect_recorder(monkeypatch)

    with pytest.raises(CredentialError):
        postgres_connection.get_postgres_connection()

    assert factory.calls == []
    assert recorder.calls == []


def test_given_provider_is_used_and_no_runtime_provider_is_made(monkeypatch, tmp_path):
    monkeypatch.setattr(postgres_connection, "DSQL_RUNTIME_PROVIDER_ENABLED", True)
    write_dsql_env_file(monkeypatch, tmp_path)
    set_aws_environment(monkeypatch)
    factory = install_client_factory(monkeypatch)
    recorder = install_connect_recorder(monkeypatch)

    class GivenProvider:
        def get_credential(self, now):
            return WorkloadCredential(
                token="synthetic-given-token", expires_at=now + timedelta(minutes=10)
            )

    postgres_connection.get_postgres_connection(credential_provider=GivenProvider())

    assert recorder.calls[0]["password"] == "synthetic-given-token"
    assert factory.calls == []
    assert postgres_connection._DSQL_PROVIDERS == {}


def test_postgres_engine_never_asks_for_the_dsql_provider(monkeypatch, tmp_path):
    monkeypatch.setattr(postgres_connection, "DSQL_RUNTIME_PROVIDER_ENABLED", True)

    def refuse(host):
        raise AssertionError("the dsql provider must not be used with postgres")

    monkeypatch.setattr(postgres_connection, "_get_dsql_runtime_provider", refuse)
    env_file = tmp_path / "postgres.env"
    env_file.write_text(
        "CARELOG_PG_HOST=127.0.0.1\n"
        "CARELOG_PG_PORT=5433\n"
        "CARELOG_PG_DATABASE=carelog\n"
        "CARELOG_PG_USER=carelog_app\n"
        "CARELOG_PG_PASSWORD=synthetic-dev-pass-0001\n"
    )
    monkeypatch.setattr(postgres_connection, "ENV_FILE", env_file)
    monkeypatch.setenv("CARELOG_ENV", "development")
    recorder = install_connect_recorder(monkeypatch)

    postgres_connection.get_postgres_connection()

    assert recorder.calls[0]["password"] == "synthetic-dev-pass-0001"


def test_open_gate_reports_a_missing_provider_module_with_the_fixed_error(
    monkeypatch, tmp_path
):
    # None in sys.modules makes the import statement raise ImportError, as a
    # missing botocore would.
    monkeypatch.setattr(postgres_connection, "DSQL_RUNTIME_PROVIDER_ENABLED", True)
    monkeypatch.setitem(sys.modules, "carelog.database.dsql_credentials", None)
    write_dsql_env_file(monkeypatch, tmp_path)
    set_aws_environment(monkeypatch)
    recorder = install_connect_recorder(monkeypatch)

    with pytest.raises(CredentialError) as caught:
        postgres_connection.get_postgres_connection()

    assert str(caught.value) == workload_credentials.PROVIDER_FAILED_ERROR
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    assert recorder.calls == []
    assert postgres_connection._DSQL_PROVIDERS == {}
