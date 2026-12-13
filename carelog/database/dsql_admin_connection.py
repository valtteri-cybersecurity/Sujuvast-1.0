"""The administrator connection of Aurora DSQL, for operator tools only.

The cluster role "admin" runs the DSQL baseline (dsql_baseline), the role
and grant bootstrap and the C-15 lock-down. The application never uses it:
the runtime packages must not import this module (adapter security contract
C4, tests/test_dsql_runtime_imports.py), and no business data is written
through it.

Rules (DSQL Security Contract v2 of the security layer):

    - Gates: an explicit approval, the development runtime mode, the same
      cluster id in the approval variable and in the call, no pytest, no PG*
      variable in the environment. Production and staging are refused.
    - The AWS identity is checked with STS GetCallerIdentity: only a session
      of the operator role that the owner approved is accepted. The account
      root, any runtime or migrator role and every other role are refused.
    - One token per connection, signed locally by botocore for the admin
      action (DbConnectAdmin), valid for at most 300 seconds. It goes only
      into the password argument and is never kept, logged or returned.
    - The connection arguments come from the same builder as the runtime
      connection: verify-full, a checked root certificate file, TLS 1.2 or
      newer, no Kerberos encryption, no fallback. The root file must be the
      pinned Amazon Root CA 1, and the identity must be in the approved account.
    - The connection has autocommit off. The caller uses one connection per
      run and closes it in a finally block.

Error texts are fixed and hold no credential, token or driver detail.
"""

import hashlib
import os
import ssl

import botocore.session

from carelog.config.errors import ConfigurationError
from carelog.config.runtime_mode import MODE_DEVELOPMENT
from carelog.config.runtime_mode import get_runtime_mode
from carelog.database.database_settings import DEFAULT_CONNECT_TIMEOUT
from carelog.database.database_settings import DSQL_ADMIN_USER_NAME
from carelog.database.database_settings import DSQL_DATABASE
from carelog.database.database_settings import DSQL_PORT
from carelog.database.database_settings import PRODUCTION_SSLMODE
from carelog.database.database_settings import check_root_certificate_file
from carelog.database.database_settings import contains_libpq_variables
from carelog.database.database_settings import get_dsql_endpoint_region
from carelog.database.dsql_credentials import _create_signing_client
from carelog.database.dsql_credentials import _read_temporary_credentials
from carelog.database.dsql_credentials import _turn_off_botocore_debug_logging
from carelog.database.postgres_connection import build_connection_arguments
from carelog.database.postgres_connection import connect_with_fixed_error

# The environment of the process, which libpq and pytest use. The checks read
# it besides the given environ. Tests replace it.
PROCESS_ENVIRON = os.environ

DEFAULT_REGION = "eu-north-1"
ADMIN_TOKEN_LIFETIME_SECONDS = 300
STS_SERVICE_NAME = "sts"

APPROVED_CLUSTER_VARIABLE = "CARELOG_DSQL_ADMIN_APPROVED_CLUSTER"
APPROVED_ROLE_VARIABLE = "CARELOG_DSQL_ADMIN_APPROVED_ROLE"
APPROVED_ACCOUNT_VARIABLE = "CARELOG_DSQL_ADMIN_APPROVED_ACCOUNT"
ACCOUNT_ID_LENGTH = 12
# SHA-256 of the DER form of Amazon Root CA 1, the same pin as the operator
# script (docs/dsql/live/dsql_dev.sh). The root file must hold exactly this
# one certificate.
AMAZON_ROOT_CA_1_SHA256 = (
    "8ecde6884f3d87b1125ba31ac3fcb13d7016de7f57cc904fe1cb97c6ae98196e"
)
CERTIFICATE_MARKER = b"-----BEGIN CERTIFICATE-----"
PYTEST_VARIABLE = "PYTEST_CURRENT_TEST"
# An operator role whose name holds one of these is never accepted, so a
# runtime or migration role cannot be approved by mistake.
FORBIDDEN_ROLE_WORDS = ("runtime", "migrator", "carelog_app")
MAX_ROLE_NAME_LENGTH = 64

APPROVAL_ERROR = "refused: an explicit approval is required"
PYTEST_ERROR = "refused: the administrator connection never runs inside pytest"
MODE_ERROR = "refused: the administrator connection needs the development mode"
CLUSTER_ERROR = "refused: the cluster id is not an approved Aurora DSQL cluster"
CLUSTER_APPROVAL_ERROR = (
    "refused: " + APPROVED_CLUSTER_VARIABLE + " must equal the cluster id"
)
LIBPQ_ERROR = "refused: PG environment variables are not allowed"
ROOT_ERROR = "refused: the root certificate file is not usable"
ROLE_APPROVAL_ERROR = "refused: no valid approved operator role is set"
ACCOUNT_APPROVAL_ERROR = "refused: no valid approved AWS account is set"
IDENTITY_ERROR = "refused: the AWS identity is not the approved operator role"
IDENTITY_READ_ERROR = "refused: the AWS identity could not be read"
SIGNING_ERROR = "refused: the administrator token could not be signed"


class DsqlAdminRefusedError(Exception):
    """A gate refused the administrator connection. The text is fixed."""


def build_admin_endpoint(cluster_id, region=DEFAULT_REGION):
    """Return the cluster endpoint, checked like the runtime settings."""
    if type(cluster_id) is not str or type(region) is not str:
        raise DsqlAdminRefusedError(CLUSTER_ERROR)
    endpoint = cluster_id + ".dsql." + region + ".on.aws"
    refused = False
    try:
        get_dsql_endpoint_region(endpoint)
    except ConfigurationError:
        refused = True
    if refused:
        raise DsqlAdminRefusedError(CLUSTER_ERROR)
    return endpoint


def check_admin_gates(*, cluster_id, approval, environ, region=DEFAULT_REGION):
    """Return the checked endpoint, or raise DsqlAdminRefusedError."""
    if approval is not True:
        raise DsqlAdminRefusedError(APPROVAL_ERROR)
    if environ.get(PYTEST_VARIABLE) or PROCESS_ENVIRON.get(PYTEST_VARIABLE):
        raise DsqlAdminRefusedError(PYTEST_ERROR)

    mode = None
    try:
        mode = get_runtime_mode(environ)
    except ConfigurationError:
        mode = None
    if mode != MODE_DEVELOPMENT:
        raise DsqlAdminRefusedError(MODE_ERROR)

    endpoint = build_admin_endpoint(cluster_id, region)
    if environ.get(APPROVED_CLUSTER_VARIABLE) != cluster_id:
        raise DsqlAdminRefusedError(CLUSTER_APPROVAL_ERROR)

    # libpq reads the process environment itself, so both are checked.
    if contains_libpq_variables(environ) or contains_libpq_variables(PROCESS_ENVIRON):
        raise DsqlAdminRefusedError(LIBPQ_ERROR)
    return endpoint


def check_approved_role_name(role_name):
    """Raise unless the owner's approved operator role name is usable."""
    if type(role_name) is not str:
        raise DsqlAdminRefusedError(ROLE_APPROVAL_ERROR)
    if len(role_name) == 0 or len(role_name) > MAX_ROLE_NAME_LENGTH:
        raise DsqlAdminRefusedError(ROLE_APPROVAL_ERROR)
    lowered = role_name.lower()
    for word in FORBIDDEN_ROLE_WORDS:
        if word in lowered:
            raise DsqlAdminRefusedError(ROLE_APPROVAL_ERROR)


def check_approved_account(account_id):
    """Raise unless the owner's approved AWS account id is 12 digits."""
    if type(account_id) is not str or len(account_id) != ACCOUNT_ID_LENGTH:
        raise DsqlAdminRefusedError(ACCOUNT_APPROVAL_ERROR)
    for character in account_id:
        if character not in "0123456789":
            raise DsqlAdminRefusedError(ACCOUNT_APPROVAL_ERROR)


def check_operator_identity(caller_arn, approved_role, approved_account):
    """Accept only a session of the approved operator role in the approved account.

    The ARN of a role session is arn:aws:sts::<account>:assumed-role/<role>/<session>.
    The account root, an IAM user, every other role and every other account
    are refused.
    """
    check_approved_role_name(approved_role)
    check_approved_account(approved_account)
    if type(caller_arn) is not str:
        raise DsqlAdminRefusedError(IDENTITY_ERROR)

    parts = caller_arn.split(":")
    if len(parts) != 6 or parts[0] != "arn" or parts[2] != "sts":
        raise DsqlAdminRefusedError(IDENTITY_ERROR)
    if parts[4] != approved_account:
        raise DsqlAdminRefusedError(IDENTITY_ERROR)
    resource = parts[5].split("/")
    if len(resource) != 3 or resource[0] != "assumed-role":
        raise DsqlAdminRefusedError(IDENTITY_ERROR)
    if resource[1] != approved_role or len(resource[2]) == 0:
        raise DsqlAdminRefusedError(IDENTITY_ERROR)


def check_pinned_root_certificate(path):
    """Raise unless the file is exactly the pinned Amazon Root CA 1.

    The file checks of the settings loader come first; then the single
    certificate is decoded to DER and its SHA-256 compared with the pin.
    """
    content = None
    try:
        content = check_root_certificate_file(path)
    except (ConfigurationError, TypeError):
        content = None
    if content is None or content.count(CERTIFICATE_MARKER) != 1:
        raise DsqlAdminRefusedError(ROOT_ERROR)

    fingerprint = None
    try:
        der = ssl.PEM_cert_to_DER_cert(content.decode("ascii"))
        fingerprint = hashlib.sha256(der).hexdigest()
    except (ValueError, UnicodeDecodeError):
        fingerprint = None
    if fingerprint != AMAZON_ROOT_CA_1_SHA256:
        raise DsqlAdminRefusedError(ROOT_ERROR)


def read_caller_arn(region, access_key_id, secret_key, session_token):
    """Return the ARN of the AWS identity of the three credential values.

    One STS GetCallerIdentity request. The credentials are given directly,
    so botocore does not search for others.
    """
    _turn_off_botocore_debug_logging()
    arn = None
    try:
        session = botocore.session.Session()
        client = session.create_client(
            STS_SERVICE_NAME,
            region_name=region,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_key,
            aws_session_token=session_token,
        )
        answer = client.get_caller_identity()
        arn = answer.get("Arn")
    except Exception:
        # The error can hold request details; the fixed error is raised below.
        arn = None
    if type(arn) is not str:
        raise DsqlAdminRefusedError(IDENTITY_READ_ERROR)
    return arn


def open_dsql_admin_connection(
    *,
    cluster_id,
    root_certificate,
    approval,
    environ=None,
    region=DEFAULT_REGION,
    identity_reader=None,
    client_factory=None,
    connector=None,
):
    """Return (connection, operator ARN) of the cluster role admin.

    identity_reader, client_factory and connector are for the tests; the
    defaults are STS, the botocore signing client and the hardened connect.
    The ARN holds no secret and may be shown to the operator.
    """
    if environ is None:
        environ = os.environ
    if identity_reader is None:
        identity_reader = read_caller_arn
    if client_factory is None:
        client_factory = _create_signing_client
    if connector is None:
        connector = connect_with_fixed_error

    endpoint = check_admin_gates(
        cluster_id=cluster_id, approval=approval, environ=environ, region=region
    )

    check_pinned_root_certificate(root_certificate)

    approved_role = environ.get(APPROVED_ROLE_VARIABLE)
    check_approved_role_name(approved_role)
    approved_account = environ.get(APPROVED_ACCOUNT_VARIABLE)
    check_approved_account(approved_account)

    access_key_id, secret_key, session_token = _read_temporary_credentials(environ)
    caller_arn = identity_reader(region, access_key_id, secret_key, session_token)
    check_operator_identity(caller_arn, approved_role, approved_account)

    client = client_factory(region, access_key_id, secret_key, session_token)
    access_key_id = None
    secret_key = None
    session_token = None

    _turn_off_botocore_debug_logging()
    token = None
    try:
        token = client.generate_db_connect_admin_auth_token(
            Hostname=endpoint,
            Region=region,
            ExpiresIn=ADMIN_TOKEN_LIFETIME_SECONDS,
        )
    except Exception:
        # The error of botocore can hold a credential; it is dropped.
        token = None
    if type(token) is not str or len(token) == 0:
        raise DsqlAdminRefusedError(SIGNING_ERROR)

    arguments = build_connection_arguments(
        host=endpoint,
        port=DSQL_PORT,
        dbname=DSQL_DATABASE,
        user=DSQL_ADMIN_USER_NAME,
        password=token,
        connect_timeout=DEFAULT_CONNECT_TIMEOUT,
        sslmode=PRODUCTION_SSLMODE,
        sslrootcert=root_certificate,
        strict_transport=True,
    )
    token = None

    connection = None
    try:
        connection = connector(arguments)
    finally:
        # The token must not stay in memory longer than the connect needs
        # it, also when the connect fails.
        arguments.clear()
    connection.autocommit = False
    return connection, caller_arn

