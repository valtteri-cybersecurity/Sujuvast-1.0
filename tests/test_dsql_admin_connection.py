"""The Aurora DSQL administrator connection (operator tools only).

No AWS and no database: the STS identity reader, the signing client and the
connect function are replaced. The conditions are those of the security
layer (DSQL Security Contract v2, administrator connection decision).
"""

import hashlib
import ssl

import pytest

from carelog.config.errors import CredentialError
from carelog.database import dsql_admin_connection
from carelog.database.dsql_admin_connection import DsqlAdminRefusedError
from carelog.database.dsql_admin_connection import open_dsql_admin_connection
from carelog.database.postgres_connection import build_connection_arguments

CLUSTER_ID = "abcdefghijklmnopqrstuvwxyz"
ENDPOINT = CLUSTER_ID + ".dsql.eu-north-1.on.aws"
OPERATOR_ROLE = "sujuvast-dev-dsql-operator"
OPERATOR_ARN = "arn:aws:sts::123456789012:assumed-role/" + OPERATOR_ROLE + "/operator-session"
TOKEN = "admin-token-secret-value"
ACCESS_KEY = "ASIAEXAMPLEEXAMPLE"
SECRET_KEY = "secret-key-value"
SESSION_TOKEN = "session-token-value"


class FakeSigningClient:
    def __init__(self, token=TOKEN):
        self.token = token
        self.calls = []

    def generate_db_connect_admin_auth_token(self, **arguments):
        self.calls.append(arguments)
        if isinstance(self.token, Exception):
            raise self.token
        return self.token


class FakeConnection:
    def __init__(self):
        self.autocommit = True


class Recorder:
    def __init__(self, arn=OPERATOR_ARN, token=TOKEN):
        self.arn = arn
        self.client = FakeSigningClient(token)
        self.identity_calls = []
        self.client_calls = []
        self.connected = []

    def identity_reader(self, region, access_key_id, secret_key, session_token):
        self.identity_calls.append((region, access_key_id))
        return self.arn

    def client_factory(self, region, access_key_id, secret_key, session_token):
        self.client_calls.append((region, access_key_id, secret_key, session_token))
        return self.client

    def connector(self, arguments):
        # A copy: the module clears the arguments after the connect
        self.connected.append(dict(arguments))
        return FakeConnection()


TEST_CERTIFICATE = "-----BEGIN CERTIFICATE-----\nMIIBAAAA\n-----END CERTIFICATE-----\n"
OTHER_CERTIFICATE = "-----BEGIN CERTIFICATE-----\nMIIBBBBB\n-----END CERTIFICATE-----\n"


def write_certificate(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text)
    path.chmod(0o600)
    return str(path)


@pytest.fixture
def root_certificate(tmp_path, monkeypatch):
    # The real pin is the Amazon Root CA 1; these tests pin the stand-in
    # certificate in the same way (SHA-256 of the DER form).
    pin = hashlib.sha256(ssl.PEM_cert_to_DER_cert(TEST_CERTIFICATE)).hexdigest()
    monkeypatch.setattr(dsql_admin_connection, "AMAZON_ROOT_CA_1_SHA256", pin)
    return write_certificate(tmp_path, "AmazonRootCA1.pem", TEST_CERTIFICATE)


@pytest.fixture
def outside_pytest(monkeypatch):
    # The module refuses to run under pytest. These tests give it a process
    # environment without the pytest marker, so the other gates and the
    # success path can be checked.
    monkeypatch.setattr(dsql_admin_connection, "PROCESS_ENVIRON", {})


def operator_environ():
    return {
        "CARELOG_ENV": "development",
        dsql_admin_connection.APPROVED_CLUSTER_VARIABLE: CLUSTER_ID,
        dsql_admin_connection.APPROVED_ROLE_VARIABLE: OPERATOR_ROLE,
        dsql_admin_connection.APPROVED_ACCOUNT_VARIABLE: "123456789012",
        "AWS_ACCESS_KEY_ID": ACCESS_KEY,
        "AWS_SECRET_ACCESS_KEY": SECRET_KEY,
        "AWS_SESSION_TOKEN": SESSION_TOKEN,
    }


def open_with(recorder, root_certificate, environ=None, approval=True, cluster_id=CLUSTER_ID):
    if environ is None:
        environ = operator_environ()
    return open_dsql_admin_connection(
        cluster_id=cluster_id,
        root_certificate=root_certificate,
        approval=approval,
        environ=environ,
        identity_reader=recorder.identity_reader,
        client_factory=recorder.client_factory,
        connector=recorder.connector,
    )


def test_approved_operator_gets_an_admin_connection_with_the_runtime_tls_rules(
    root_certificate, outside_pytest
):
    recorder = Recorder()

    connection, arn = open_with(recorder, root_certificate)

    assert arn == OPERATOR_ARN
    assert connection.autocommit is False
    assert recorder.client.calls == [
        {"Hostname": ENDPOINT, "Region": "eu-north-1", "ExpiresIn": 300}
    ]
    # The same builder as the runtime token connection: no drifted copy
    expected = build_connection_arguments(
        host=ENDPOINT,
        port="5432",
        dbname="postgres",
        user="admin",
        password=TOKEN,
        connect_timeout=10,
        sslmode="verify-full",
        sslrootcert=root_certificate,
        strict_transport=True,
    )
    assert recorder.connected == [expected]
    assert expected["sslmode"] == "verify-full"
    assert expected["gssencmode"] == "disable"
    assert expected["ssl_min_protocol_version"] == "TLSv1.2"


def test_the_token_lifetime_is_at_most_five_minutes():
    assert dsql_admin_connection.ADMIN_TOKEN_LIFETIME_SECONDS <= 300


def test_inside_pytest_the_connection_is_refused(root_certificate):
    recorder = Recorder()

    with pytest.raises(DsqlAdminRefusedError, match="never runs inside pytest"):
        open_with(recorder, root_certificate)

    assert recorder.connected == []


@pytest.mark.parametrize("approval", [False, None, "yes", 1])
def test_a_missing_approval_is_refused(root_certificate, outside_pytest, approval):
    recorder = Recorder()

    with pytest.raises(DsqlAdminRefusedError, match="explicit approval"):
        open_with(recorder, root_certificate, approval=approval)

    assert recorder.identity_calls == []
    assert recorder.connected == []


@pytest.mark.parametrize("mode", ["production", "staging", "test", None])
def test_production_staging_and_test_modes_are_refused(root_certificate, outside_pytest, mode):
    recorder = Recorder()
    environ = operator_environ()
    if mode is None:
        del environ["CARELOG_ENV"]
    else:
        environ["CARELOG_ENV"] = mode

    with pytest.raises(DsqlAdminRefusedError, match="development mode"):
        open_with(recorder, root_certificate, environ=environ)

    assert recorder.connected == []


@pytest.mark.parametrize(
    "approved_cluster, cluster_id",
    [
        ("othercluster", CLUSTER_ID),
        (None, CLUSTER_ID),
        (CLUSTER_ID.upper(), CLUSTER_ID.upper()),
        ("bad_cluster", "bad_cluster"),
    ],
)
def test_a_wrong_or_unapproved_cluster_is_refused(
    root_certificate, outside_pytest, approved_cluster, cluster_id
):
    recorder = Recorder()
    environ = operator_environ()
    if approved_cluster is None:
        del environ[dsql_admin_connection.APPROVED_CLUSTER_VARIABLE]
    else:
        environ[dsql_admin_connection.APPROVED_CLUSTER_VARIABLE] = approved_cluster

    with pytest.raises(DsqlAdminRefusedError, match="cluster"):
        open_with(recorder, root_certificate, environ=environ, cluster_id=cluster_id)

    assert recorder.connected == []


def test_a_pg_environment_variable_is_refused(root_certificate, outside_pytest):
    recorder = Recorder()
    environ = operator_environ()
    environ["PGPASSWORD"] = "never"

    with pytest.raises(DsqlAdminRefusedError, match="PG environment"):
        open_with(recorder, root_certificate, environ=environ)

    assert recorder.connected == []


@pytest.mark.parametrize("path", ["system", "relative.pem", "/nonexistent/root.pem"])
def test_an_unusable_root_certificate_is_refused(outside_pytest, path):
    recorder = Recorder()

    with pytest.raises(DsqlAdminRefusedError, match="root certificate"):
        open_with(recorder, path)

    assert recorder.connected == []


@pytest.mark.parametrize(
    "arn",
    [
        "arn:aws:sts::123456789012:assumed-role/sujuvast-dev-dsql-runtime/session",
        "arn:aws:sts::123456789012:assumed-role/carelog-migrator/session",
        "arn:aws:iam::123456789012:root",
        "arn:aws:sts::123456789012:root",
        "arn:aws:iam::123456789012:user/operator",
        "arn:aws:sts::123456789012:assumed-role/other-admin/session",
        "arn:aws:sts::123456789012:assumed-role/" + OPERATOR_ROLE + "/",
        "arn:aws:sts::210987654321:assumed-role/" + OPERATOR_ROLE + "/operator-session",
        "not-an-arn",
    ],
)
def test_any_identity_but_the_approved_operator_role_is_refused(
    root_certificate, outside_pytest, arn
):
    recorder = Recorder(arn=arn)

    with pytest.raises(DsqlAdminRefusedError, match="approved operator role"):
        open_with(recorder, root_certificate)

    assert recorder.client.calls == []
    assert recorder.connected == []


@pytest.mark.parametrize(
    "role", [None, "", "sujuvast-dev-dsql-runtime", "carelog-Migrator-role", "x" * 65]
)
def test_a_runtime_or_migrator_role_can_never_be_approved(root_certificate, outside_pytest, role):
    recorder = Recorder(arn="arn:aws:sts::123456789012:assumed-role/" + str(role) + "/s")
    environ = operator_environ()
    if role is None:
        del environ[dsql_admin_connection.APPROVED_ROLE_VARIABLE]
    else:
        environ[dsql_admin_connection.APPROVED_ROLE_VARIABLE] = role

    with pytest.raises(DsqlAdminRefusedError, match="approved operator role"):
        open_with(recorder, root_certificate, environ=environ)

    assert recorder.identity_calls == []
    assert recorder.connected == []


def test_long_lived_aws_keys_are_refused(root_certificate, outside_pytest):
    recorder = Recorder()
    environ = operator_environ()
    environ["AWS_ACCESS_KEY_ID"] = "AKIAEXAMPLEEXAMPLE"

    with pytest.raises(CredentialError):
        open_with(recorder, root_certificate, environ=environ)

    assert recorder.connected == []


@pytest.mark.parametrize("token", [None, "", RuntimeError("signing failed with " + SECRET_KEY)])
def test_a_signing_failure_has_a_fixed_text_without_secrets(root_certificate, outside_pytest, token):
    recorder = Recorder(token=token)

    with pytest.raises(DsqlAdminRefusedError) as caught:
        open_with(recorder, root_certificate)

    assert str(caught.value) == dsql_admin_connection.SIGNING_ERROR
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    assert recorder.connected == []


def test_no_secret_in_any_error_text_or_repr(root_certificate, outside_pytest):
    texts = []
    recorder = Recorder(arn="arn:aws:sts::123456789012:assumed-role/other/s")
    with pytest.raises(DsqlAdminRefusedError) as caught:
        open_with(recorder, root_certificate)
    texts.append(str(caught.value))
    texts.append(repr(caught.value))

    for text in texts:
        for secret in (TOKEN, SECRET_KEY, SESSION_TOKEN, ACCESS_KEY):
            assert secret not in text


def test_the_connect_arguments_are_cleared_after_the_connect(root_certificate, outside_pytest):
    kept = []

    class KeepingRecorder(Recorder):
        def connector(self, arguments):
            kept.append(arguments)
            return FakeConnection()

    open_with(KeepingRecorder(), root_certificate)

    # The dictionary that held the token is empty after the call
    assert kept == [{}]


def test_the_real_pin_is_the_amazon_root_ca_1_fingerprint():
    assert dsql_admin_connection.AMAZON_ROOT_CA_1_SHA256 == (
        "8ecde6884f3d87b1125ba31ac3fcb13d7016de7f57cc904fe1cb97c6ae98196e"
    )


def test_another_certificate_than_the_pinned_root_is_refused(
    root_certificate, tmp_path, outside_pytest
):
    recorder = Recorder()
    other = write_certificate(tmp_path, "other.pem", OTHER_CERTIFICATE)
    both = write_certificate(tmp_path, "both.pem", TEST_CERTIFICATE + OTHER_CERTIFICATE)

    for path in (other, both):
        with pytest.raises(DsqlAdminRefusedError, match="root certificate"):
            open_with(recorder, path)

    assert recorder.identity_calls == []
    assert recorder.connected == []


@pytest.mark.parametrize("account", [None, "", "12345678901", "1234567890123", "12345678901a"])
def test_an_invalid_approved_account_is_refused(root_certificate, outside_pytest, account):
    recorder = Recorder()
    environ = operator_environ()
    if account is None:
        del environ[dsql_admin_connection.APPROVED_ACCOUNT_VARIABLE]
    else:
        environ[dsql_admin_connection.APPROVED_ACCOUNT_VARIABLE] = account

    with pytest.raises(DsqlAdminRefusedError, match="approved AWS account"):
        open_with(recorder, root_certificate, environ=environ)

    assert recorder.identity_calls == []
    assert recorder.connected == []


def test_the_arguments_are_cleared_when_the_connect_fails(root_certificate, outside_pytest):
    kept = []

    class FailingRecorder(Recorder):
        def connector(self, arguments):
            kept.append(arguments)
            raise RuntimeError("connection failed")

    with pytest.raises(RuntimeError):
        open_with(FailingRecorder(), root_certificate)

    # The token is gone from the dictionary although the connect failed
    assert kept == [{}]
