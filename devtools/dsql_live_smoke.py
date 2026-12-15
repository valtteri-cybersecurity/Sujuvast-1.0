"""Live smoke test of the database layer on the Aurora DSQL development cluster.

DSQL-LIVE-01. Development only, synthetic data only. It connects as the
runtime database role carelog_app with the IAM role sujuvast-dev-dsql-runtime,
through the same code as the backend:

    - build_development_settings checks the settings (host, port, database,
      user, iam-token, sslmode verify-full, root certificate file),
    - DsqlCredentialProvider signs a new 15 minute token for every connection
      (botocore, locally; no own signing code),
    - open_database_connection opens the connection with the hardened
      arguments of get_postgres_connection.

The runtime gate DSQL_RUNTIME_PROVIDER_ENABLED stays False: this tool gives
the provider explicitly, which the database layer allows by design. It never
uses the administrator token; the administrator steps are in
docs/dsql/live/dsql_dev.sh.

Run from the repository root, after docs/dsql/live/dsql_dev.sh bootstrap-db:

    CARELOG_ENV=development CARELOG_DSQL_LIVE_APPROVED_CLUSTER=<cluster id> \\
        .venv/bin/python -m devtools.dsql_live_smoke --cluster-id <cluster id> \\
        --root-cert /absolute/path/AmazonRootCA1.pem --i-have-approval

Nothing secret is printed: the output has check names, outcomes, SQLSTATE
codes and counts only. The AWS credentials of the runtime role come from the
AWS CLI (aws configure export-credentials) and stay in memory.
"""

import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from collections.abc import Mapping
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from typing import NoReturn

import psycopg

from carelog.config.errors import ConfigurationError
from carelog.config.errors import CredentialError
from carelog.config.errors import DatabaseConnectionError
from carelog.config.runtime_mode import MODE_DEVELOPMENT
from carelog.config.runtime_mode import get_runtime_mode
from carelog.database.database_settings import AUTH_MODE_IAM_TOKEN
from carelog.database.database_settings import AUTH_MODE_SETTING
from carelog.database.database_settings import DATABASE_SETTING
from carelog.database.database_settings import DSQL_DATABASE
from carelog.database.database_settings import DSQL_PORT
from carelog.database.database_settings import ENGINE_DSQL
from carelog.database.database_settings import ENGINE_SETTING
from carelog.database.database_settings import HOST_SETTING
from carelog.database.database_settings import PORT_SETTING
from carelog.database.database_settings import PRODUCTION_SSLMODE
from carelog.database.database_settings import SSLMODE_SETTING
from carelog.database.database_settings import SSLROOTCERT_SETTING
from carelog.database.database_settings import USER_SETTING
from carelog.database.database_settings import build_development_settings
from carelog.database.database_settings import get_dsql_endpoint_region
from carelog.database.dsql_credentials import ACCESS_KEY_VARIABLE
from carelog.database.dsql_credentials import SECRET_KEY_VARIABLE
from carelog.database.dsql_credentials import SESSION_TOKEN_VARIABLE
from carelog.database.dsql_credentials import TEMPORARY_ACCESS_KEY_PREFIX
from carelog.database.dsql_credentials import create_dsql_credential_provider
from carelog.database.postgres_connection import DatabaseAuthenticationError
from carelog.database.postgres_connection import DatabaseCertificateError
from carelog.database.postgres_connection import open_database_connection
from carelog.database.dsql_admin_connection import check_pinned_root_certificate
from carelog.database.dsql_admin_connection import read_caller_arn
from carelog.database.dsql_admin_connection import DsqlAdminRefusedError
from carelog.database.dsql_credentials import _turn_off_botocore_debug_logging
from carelog.database.workload_credentials import WorkloadCredential

REGION = "eu-north-1"
DEFAULT_RUNTIME_PROFILE = "sujuvast-dev-runtime"
RUNTIME_ROLE_NAME = "sujuvast-dev-dsql-runtime"
RUNTIME_DB_USER = "carelog_app"
MIGRATOR_DB_USER = "carelog_migrator"
SMOKE_TABLE = "live_smoke.smoke_items"

APPROVED_ACCOUNT_VARIABLE = "CARELOG_DSQL_LIVE_APPROVED_ACCOUNT"
APPROVED_CLUSTER_VARIABLE = "CARELOG_DSQL_LIVE_APPROVED_CLUSTER"
# CI mode (GitHub Actions, DSQL-AUTO-01): the workflow step exports the
# temporary credentials of the runtime role into these variables of its own
# processes only (aws configure export-credentials --format env), and the
# role session is named after the run.
GITHUB_ACTIONS_VARIABLE = "GITHUB_ACTIONS"
RUN_ID_VARIABLE = "GITHUB_RUN_ID"
AWS_PROFILE_VARIABLE = "AWS_PROFILE"
EXPIRATION_VARIABLE = "AWS_CREDENTIAL_EXPIRATION"
CI_SESSION_PREFIX = "gh-dsql-"
MAX_RUN_ID_LENGTH = 20
PYTEST_VARIABLE = "PYTEST_CURRENT_TEST"

# The AWS credentials are fetched again when they expire within this margin,
# so every new connection is signed with valid credentials.
CREDENTIAL_REFRESH_MARGIN = timedelta(minutes=5)
AWS_CLI_TIMEOUT_SECONDS = 60

# The fixed-token checks: a token that expires in EXPIRED_TOKEN_SECONDS is
# used after EXPIRED_WAIT_SECONDS; a connection opened with a token that
# expires in ACTIVE_TOKEN_SECONDS is used after ACTIVE_WAIT_SECONDS.
EXPIRED_TOKEN_SECONDS = 10
EXPIRED_WAIT_SECONDS = 15
ACTIVE_TOKEN_SECONDS = 3
ACTIVE_WAIT_SECONDS = 8
# The claimed lifetime of a fixed token for the client-side check. The
# server decides by the real expiry inside the signed token.
FIXED_TOKEN_CLAIMED_LIFETIME = timedelta(minutes=5)

OUTCOME_PASS = "PASS"
OUTCOME_FAIL = "FAIL"
OUTCOME_RECORDED = "RECORDED"
OUTCOME_SKIPPED = "SKIPPED"
OUTCOME_ERROR = "ERROR"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_REFUSED = 2

SQLSTATE_INSUFFICIENT_PRIVILEGE = "42501"
SQLSTATE_SERIALIZATION_FAILURE = "40001"
SQLSTATE_CHECK_VIOLATION = "23514"
SQLSTATE_NOT_NULL_VIOLATION = "23502"

APPROVAL_ERROR = "refused: --i-have-approval is required"
PYTEST_ERROR = "refused: the live smoke test never runs inside pytest"
MODE_ERROR = "refused: CARELOG_ENV must be development"
CLUSTER_ID_ERROR = "refused: the cluster id is not a valid Aurora DSQL cluster id"
CLUSTER_APPROVAL_ERROR = (
    "refused: " + APPROVED_CLUSTER_VARIABLE + " must equal --cluster-id"
)
IDENTITY_ERROR = "refused: the profile is not the runtime role " + RUNTIME_ROLE_NAME
CI_ENVIRONMENT_ERROR = "refused: --ci runs only in GitHub Actions"
CI_RUN_ID_ERROR = "refused: GITHUB_RUN_ID is missing or not a number"
CI_PROFILE_ERROR = "refused: --ci takes the credentials of the step, not a profile"
AWS_CLI_ERROR = "refused: the AWS CLI call failed (output hidden)"
AWS_CREDENTIALS_ERROR = "refused: the AWS CLI returned unusable credentials"
SECRET_CHANGE_ERROR = "credential holders cannot be changed"
SECRET_COPY_ERROR = "credential holders cannot be pickled or copied"

# The runtime-only suite has no DDL or IAM authority. Verify effective
# privileges without attempting mutations of shared objects or role mappings.
DENIED_PRIVILEGES = (
    ("PRIV-01", "has_schema_privilege('live_smoke', 'CREATE')"),
    ("PRIV-02", "has_schema_privilege('public', 'CREATE')"),
    ("PRIV-03", "has_database_privilege(current_database(), 'CREATE')"),
    ("PRIV-04", "pg_has_role('carelog_migrator', 'MEMBER')"),
    ("PRIV-05", "pg_has_role('admin', 'MEMBER')"),
    ("PRIV-06", "has_table_privilege('live_smoke.smoke_items', 'TRUNCATE')"),
    ("PRIV-07", "has_table_privilege('live_smoke.smoke_items', 'SELECT WITH GRANT OPTION')"),
    ("PRIV-08", "has_table_privilege('live_smoke.smoke_items', 'UPDATE WITH GRANT OPTION')"),
    ("PRIV-09", "has_table_privilege('live_smoke.smoke_items', 'INSERT WITH GRANT OPTION')"),
    ("PRIV-10", "has_table_privilege('live_smoke.smoke_items', 'DELETE WITH GRANT OPTION')"),
)
REQUIRED_CHECKS = (
    "CONN-01", "TLS-02", "CRUD-01", "CRUD-02", "CRUD-03", "ORG-01", "ORG-02",
    "CONS-01", "CONS-02", "OCC-01", "OCC-02", "OCC-03", "OCC-04",
    "GUARD-01", "GUARD-02", "GUARD-03", "TOKEN-01", "TOKEN-02", "CLEAN-01",
)


def complete_results(results):
    missing = set(REQUIRED_CHECKS)
    for check, expression in DENIED_PRIVILEGES:
        missing.add(check)
    for check, outcome, detail in results:
        if outcome != OUTCOME_PASS or check not in missing:
            return False
        missing.remove(check)
    return not missing


class RefusedError(Exception):
    """A gate refused the run. The message is fixed and holds no secret."""


def run_aws_cli(arguments: list) -> str:
    """Run the AWS CLI and return its standard output.

    The output can hold credentials, so it is never printed, and a failure
    raises a fixed error without the output.
    """
    command = ["aws"]
    for argument in arguments:
        command.append(argument)
    command.append("--output")
    command.append("json")

    completed = None
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=AWS_CLI_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        completed = None
    if completed is None or completed.returncode != 0:
        raise RefusedError(AWS_CLI_ERROR)
    return completed.stdout


def build_endpoint(cluster_id: str) -> str:
    """Return the endpoint host of the cluster, checked like the settings."""
    endpoint = cluster_id + ".dsql." + REGION + ".on.aws"
    try:
        get_dsql_endpoint_region(endpoint)
    except ConfigurationError:
        raise RefusedError(CLUSTER_ID_ERROR) from None
    return endpoint


def check_gates(args: argparse.Namespace, environ: Mapping) -> str:
    """Return the checked endpoint, or raise RefusedError.

    The run needs the approval flag, the same cluster id in the argument and
    in the environment, the development mode, and no pytest.
    """
    if not args.i_have_approval:
        raise RefusedError(APPROVAL_ERROR)
    if environ.get(PYTEST_VARIABLE):
        raise RefusedError(PYTEST_ERROR)

    mode = None
    try:
        mode = get_runtime_mode(environ)
    except ConfigurationError:
        mode = None
    if mode != MODE_DEVELOPMENT:
        raise RefusedError(MODE_ERROR)

    endpoint = build_endpoint(args.cluster_id)
    if environ.get(APPROVED_CLUSTER_VARIABLE) != args.cluster_id:
        raise RefusedError(CLUSTER_APPROVAL_ERROR)
    return endpoint


def check_runtime_identity(caller_identity_json: str, session_name=None) -> None:
    """Refuse any identity other than a session of the runtime role.

    The AWS account administrator role must never be the runtime identity.
    session_name, when given, must be the exact role session name.
    """
    try:
        identity = json.loads(caller_identity_json)
    except ValueError:
        raise RefusedError(IDENTITY_ERROR) from None
    if type(identity) is not dict:
        raise RefusedError(IDENTITY_ERROR)

    arn = identity.get("Arn")
    if type(arn) is not str:
        raise RefusedError(IDENTITY_ERROR)
    parts = arn.split(":")
    if len(parts) != 6 or parts[:4] != ["arn", "aws", "sts", ""]:
        raise RefusedError(IDENTITY_ERROR)
    if len(parts[4]) != 12 or not parts[4].isascii() or not parts[4].isdecimal():
        raise RefusedError(IDENTITY_ERROR)
    resource = parts[5].split("/")
    if len(resource) != 3 or not resource[2]:
        raise RefusedError(IDENTITY_ERROR)
    if resource[0] != "assumed-role" or resource[1] != RUNTIME_ROLE_NAME:
        raise RefusedError(IDENTITY_ERROR)
    if session_name is not None and resource[2] != session_name:
        raise RefusedError(IDENTITY_ERROR)


def parse_exported_credentials(output: str) -> tuple:
    """Return (values, expiration) from aws configure export-credentials.

    values maps the three environment variable names of temporary
    credentials to their values. Only temporary credentials are accepted.
    """
    try:
        document = json.loads(output)
    except ValueError:
        raise RefusedError(AWS_CREDENTIALS_ERROR) from None
    if type(document) is not dict:
        raise RefusedError(AWS_CREDENTIALS_ERROR)

    access_key_id = document.get("AccessKeyId")
    secret_key = document.get("SecretAccessKey")
    session_token = document.get("SessionToken")
    expiration_text = document.get("Expiration")
    for value in (access_key_id, secret_key, session_token, expiration_text):
        if type(value) is not str or len(value) == 0:
            raise RefusedError(AWS_CREDENTIALS_ERROR)
    if not access_key_id.startswith(TEMPORARY_ACCESS_KEY_PREFIX):
        raise RefusedError(AWS_CREDENTIALS_ERROR)

    try:
        expiration = datetime.fromisoformat(expiration_text)
    except ValueError:
        raise RefusedError(AWS_CREDENTIALS_ERROR) from None
    if expiration.tzinfo is None:
        raise RefusedError(AWS_CREDENTIALS_ERROR)

    values = {
        ACCESS_KEY_VARIABLE: access_key_id,
        SECRET_KEY_VARIABLE: secret_key,
        SESSION_TOKEN_VARIABLE: session_token,
    }
    return values, expiration


def check_ci_environment(environ: Mapping) -> str:
    """Return the exact role session name of this CI run, or raise RefusedError.

    --ci is for the runtime step of the GitHub Actions workflow only: the
    credentials come from that step, never from a profile.
    """
    if environ.get(GITHUB_ACTIONS_VARIABLE) != "true":
        raise RefusedError(CI_ENVIRONMENT_ERROR)
    if environ.get(AWS_PROFILE_VARIABLE):
        raise RefusedError(CI_PROFILE_ERROR)
    run_id = environ.get(RUN_ID_VARIABLE)
    if type(run_id) is not str or len(run_id) == 0 or len(run_id) > MAX_RUN_ID_LENGTH:
        raise RefusedError(CI_RUN_ID_ERROR)
    for character in run_id:
        if character not in "0123456789":
            raise RefusedError(CI_RUN_ID_ERROR)
    return CI_SESSION_PREFIX + run_id


class StepCredentials(Mapping):
    """The temporary credentials that the CI step exported, read once.

    Only the three credential variables are kept. They must be temporary
    (ASIA) and stay valid for more than CREDENTIAL_REFRESH_MARGIN; there is
    no renewal in CI, because the run is shorter than the role session.
    """

    __slots__ = ("_values",)

    def __init__(self, environ: Mapping, clock=None) -> None:
        if clock is None:
            clock = _utc_now
        values = {}
        for name in (ACCESS_KEY_VARIABLE, SECRET_KEY_VARIABLE, SESSION_TOKEN_VARIABLE):
            value = environ.get(name)
            if type(value) is not str or len(value) == 0:
                raise RefusedError(AWS_CREDENTIALS_ERROR)
            values[name] = value
        if not values[ACCESS_KEY_VARIABLE].startswith(TEMPORARY_ACCESS_KEY_PREFIX):
            raise RefusedError(AWS_CREDENTIALS_ERROR)

        expiration = None
        try:
            expiration = datetime.fromisoformat(environ.get(EXPIRATION_VARIABLE, ""))
        except (TypeError, ValueError):
            expiration = None
        if expiration is None or expiration.tzinfo is None:
            raise RefusedError(AWS_CREDENTIALS_ERROR)
        if expiration - clock() <= CREDENTIAL_REFRESH_MARGIN:
            raise RefusedError(AWS_CREDENTIALS_ERROR)
        object.__setattr__(self, "_values", values)

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(SECRET_CHANGE_ERROR)

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(SECRET_CHANGE_ERROR)

    def __repr__(self) -> str:
        return "StepCredentials(<hidden>)"

    def __reduce__(self) -> NoReturn:
        raise TypeError(SECRET_COPY_ERROR)

    def __getitem__(self, name: str) -> str:
        return self._values[name]

    def __iter__(self):
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)


def verify_signing_identity(credentials, approved_account, session_name=None):
    if not approved_account:
        raise RefusedError(IDENTITY_ERROR)
    arn = read_caller_arn(
        REGION, credentials[ACCESS_KEY_VARIABLE], credentials[SECRET_KEY_VARIABLE],
        credentials[SESSION_TOKEN_VARIABLE],
    )
    check_runtime_identity(json.dumps({"Arn": arn}), session_name)
    if arn.split(":")[4] != approved_account:
        raise RefusedError(IDENTITY_ERROR)


class RuntimeRoleCredentials(Mapping):
    """The temporary credentials of the runtime role, renewed when needed.

    DsqlCredentialProvider reads the three values from this mapping instead
    of the process environment. The access key id is read first for every
    token, so the renewal happens only then, and the three values of one
    token always belong together.
    """

    __slots__ = ("_profile", "_runner", "_clock", "_values", "_expiration", "_account")

    def __init__(self, profile: str, runner=run_aws_cli, clock=None, *, account=None) -> None:
        if clock is None:
            clock = _utc_now
        object.__setattr__(self, "_profile", profile)
        object.__setattr__(self, "_account", account)
        object.__setattr__(self, "_runner", runner)
        object.__setattr__(self, "_clock", clock)
        object.__setattr__(self, "_values", {})
        object.__setattr__(self, "_expiration", None)

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(SECRET_CHANGE_ERROR)

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(SECRET_CHANGE_ERROR)

    def __repr__(self) -> str:
        return "RuntimeRoleCredentials(<hidden>)"

    def __reduce__(self) -> NoReturn:
        raise TypeError(SECRET_COPY_ERROR)

    def __getitem__(self, name: str) -> str:
        if name == ACCESS_KEY_VARIABLE:
            self._refresh_when_needed()
        values = self._values
        if name not in values:
            raise KeyError(name)
        return values[name]

    def __iter__(self):
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def _refresh_when_needed(self) -> None:
        expiration = self._expiration
        if expiration is not None:
            if expiration - self._clock() > CREDENTIAL_REFRESH_MARGIN:
                return
        output = self._runner(
            ["configure", "export-credentials", "--profile", self._profile, "--format", "process"]
        )
        values, new_expiration = parse_exported_credentials(output)
        if new_expiration - self._clock() <= CREDENTIAL_REFRESH_MARGIN:
            raise RefusedError(AWS_CREDENTIALS_ERROR)
        if self._account is not None:
            verify_signing_identity(values, self._account)
        object.__setattr__(self, "_values", values)
        object.__setattr__(self, "_expiration", new_expiration)


class FixedTokenProvider:
    """Returns one given token, for the token expiry checks only.

    The claimed expiry passes the client-side check, so the server alone
    decides whether the real expiry inside the signed token is accepted.
    """

    __slots__ = ("_token",)

    def __init__(self, token: str) -> None:
        object.__setattr__(self, "_token", token)

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(SECRET_CHANGE_ERROR)

    def __repr__(self) -> str:
        return "FixedTokenProvider(<hidden>)"

    def __reduce__(self) -> NoReturn:
        raise TypeError(SECRET_COPY_ERROR)

    def get_credential(self, now: datetime) -> WorkloadCredential:
        return WorkloadCredential(
            token=self._token, expires_at=now + FIXED_TOKEN_CLAIMED_LIFETIME
        )


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def build_settings_config(endpoint: str, root_cert: str) -> dict:
    """Return the settings mapping of the runtime role on the cluster."""
    return {
        ENGINE_SETTING: ENGINE_DSQL,
        HOST_SETTING: endpoint,
        PORT_SETTING: DSQL_PORT,
        DATABASE_SETTING: DSQL_DATABASE,
        USER_SETTING: RUNTIME_DB_USER,
        AUTH_MODE_SETTING: AUTH_MODE_IAM_TOKEN,
        SSLMODE_SETTING: PRODUCTION_SSLMODE,
        SSLROOTCERT_SETTING: root_cert,
    }


def sign_short_token(endpoint: str, credentials: Mapping, seconds: int) -> str:
    """Sign a runtime token that expires after the given seconds (botocore)."""
    import botocore.session

    _turn_off_botocore_debug_logging()
    session = botocore.session.Session()
    client = session.create_client(
        "dsql",
        region_name=REGION,
        aws_access_key_id=credentials[ACCESS_KEY_VARIABLE],
        aws_secret_access_key=credentials[SECRET_KEY_VARIABLE],
        aws_session_token=credentials[SESSION_TOKEN_VARIABLE],
    )
    return client.generate_db_connect_auth_token(
        Hostname=endpoint, Region=REGION, ExpiresIn=seconds
    )


class SmokeRun:
    """Holds the settings, the provider, the counters and the results."""

    def __init__(self, settings, provider, endpoint, credentials) -> None:
        self.settings = settings
        self.provider = provider
        self.endpoint = endpoint
        self.credentials = credentials
        self.connections = 0
        self.statements = 0
        self.results = []

    def record(self, check_id: str, outcome: str, detail: str) -> None:
        self.results.append((check_id, outcome, detail))
        print(check_id + " " + outcome + " " + detail, flush=True)

    def connect(self, provider=None, settings=None):
        if provider is None:
            provider = self.provider
        if settings is None:
            settings = self.settings
        self.connections = self.connections + 1
        return open_database_connection(settings, credential_provider=provider)

    def execute(self, connection, sql: str, params=None):
        self.statements = self.statements + 1
        cursor = connection.cursor()
        cursor.execute(sql, params)
        return cursor


def close_quietly(connection) -> None:
    if connection is None:
        return
    try:
        connection.close()
    except Exception:
        pass


def rollback_quietly(connection) -> None:
    try:
        connection.rollback()
    except Exception:
        pass


def check_connection(run: SmokeRun) -> None:
    connection = None
    try:
        connection = run.connect()
        row = run.execute(connection, "SELECT 1, current_user, session_user").fetchone()
        connection.rollback()
        ssl_in_use = connection.pgconn.ssl_in_use
        # psycopg exposes PQsslInUse but not PQsslAttribute. The connection
        # arguments enforce verify-full and a minimum protocol of TLS 1.2.
        detail = "verify-full"
        if row == (1, RUNTIME_DB_USER, RUNTIME_DB_USER) and connection.autocommit is False and ssl_in_use:
            run.record("CONN-01", OUTCOME_PASS, detail + " user=" + RUNTIME_DB_USER)
        else:
            run.record("CONN-01", OUTCOME_FAIL, detail + " unexpected user or no TLS")
    finally:
        close_quietly(connection)


def check_wrong_root_certificate(run: SmokeRun, wrong_root_cert) -> None:
    if wrong_root_cert is None:
        run.record("TLS-02", OUTCOME_SKIPPED, "no --wrong-root-cert given")
        return
    config = build_settings_config(run.endpoint, wrong_root_cert)
    settings = build_development_settings(config, os.environ, MODE_DEVELOPMENT)
    connection = None
    refused = False
    try:
        connection = run.connect(settings=settings)
    except DatabaseCertificateError:
        refused = True
    finally:
        close_quietly(connection)
    if refused:
        run.record("TLS-02", OUTCOME_PASS, "an unknown root certificate is refused")
    else:
        run.record("TLS-02", OUTCOME_FAIL, "connected with a wrong root certificate")


def insert_rows(run: SmokeRun, connection, run_id, rows: list) -> list:
    """Insert (organization_id, label) rows and return their ids in order."""
    ids = []
    for organization_id, label in rows:
        cursor = run.execute(
            connection,
            "INSERT INTO live_smoke.smoke_items (run_id, organization_id, label) "
            "VALUES (%s, %s, %s) RETURNING id",
            (run_id, organization_id, label),
        )
        ids.append(cursor.fetchone()[0])
    connection.commit()
    return ids


def check_crud_and_isolation(run: SmokeRun, run_id) -> None:
    organization_a = uuid.uuid4()
    organization_b = uuid.uuid4()
    connection = None
    try:
        connection = run.connect()
        rows = [
            (organization_a, "smoke-a1"),
            (organization_a, "smoke-a2"),
            (organization_b, "smoke-b1"),
        ]
        ids = insert_rows(run, connection, run_id, rows)
        run.record("CRUD-01", OUTCOME_PASS, "inserted=" + str(len(ids)))

        cursor = run.execute(
            connection,
            "SELECT id FROM live_smoke.smoke_items WHERE run_id = %s AND organization_id = %s",
            (run_id, organization_a),
        )
        visible = []
        for row in cursor.fetchall():
            visible.append(row[0])
        connection.rollback()
        if len(visible) == 2 and set(visible) == set(ids[:2]) and len(set(ids)) == 3:
            run.record("ORG-01", OUTCOME_PASS, "organization A sees 2 of its rows only")
        else:
            run.record("ORG-01", OUTCOME_FAIL, "visible=" + str(len(visible)))

        cursor = run.execute(
            connection,
            "UPDATE live_smoke.smoke_items SET label = %s, version = version + 1 "
            "WHERE id = %s AND organization_id = %s AND version = 1",
            ("smoke-a1-updated", ids[0], organization_a),
        )
        updated = cursor.rowcount
        connection.commit()
        row = run.execute(
            connection,
            "SELECT label, version FROM live_smoke.smoke_items WHERE id = %s",
            (ids[0],),
        ).fetchone()
        connection.rollback()
        if updated == 1 and row[0] == "smoke-a1-updated" and row[1] == 2:
            run.record("CRUD-02", OUTCOME_PASS, "update with version check")
        else:
            run.record("CRUD-02", OUTCOME_FAIL, "updated=" + str(updated))

        cursor = run.execute(
            connection,
            "UPDATE live_smoke.smoke_items SET label = %s "
            "WHERE id = %s AND organization_id = %s",
            ("smoke-cross-org", ids[2], organization_a),
        )
        cross_update = cursor.rowcount
        cursor = run.execute(
            connection,
            "DELETE FROM live_smoke.smoke_items WHERE id = %s AND organization_id = %s",
            (ids[2], organization_a),
        )
        cross_delete = cursor.rowcount
        connection.commit()
        row = run.execute(
            connection,
            "SELECT label FROM live_smoke.smoke_items WHERE id = %s",
            (ids[2],),
        ).fetchone()
        connection.rollback()
        if cross_update == 0 and cross_delete == 0 and row is not None and row[0] == "smoke-b1":
            run.record("ORG-02", OUTCOME_PASS, "a write scoped to another organization changes nothing")
        else:
            run.record("ORG-02", OUTCOME_FAIL, "cross-organization write changed data")

        cursor = run.execute(
            connection,
            "DELETE FROM live_smoke.smoke_items WHERE id = %s AND organization_id = %s",
            (ids[1], organization_a),
        )
        deleted = cursor.rowcount
        connection.commit()
        if deleted == 1:
            run.record("CRUD-03", OUTCOME_PASS, "delete")
        else:
            run.record("CRUD-03", OUTCOME_FAIL, "deleted=" + str(deleted))

        check_constraint(run, connection, run_id, organization_a)
    finally:
        close_quietly(connection)


def check_constraint(run: SmokeRun, connection, run_id, organization_id) -> None:
    cases = (
        ("CONS-01", (run_id, organization_id, ""), SQLSTATE_CHECK_VIOLATION),
        ("CONS-02", (run_id, None, "smoke-null"), SQLSTATE_NOT_NULL_VIOLATION),
    )
    for check_id, params, expected in cases:
        state = None
        try:
            run.execute(
                connection,
                "INSERT INTO live_smoke.smoke_items (run_id, organization_id, label) "
                "VALUES (%s, %s, %s)",
                params,
            )
            connection.commit()
        except psycopg.Error as error:
            state = error.sqlstate
        rollback_quietly(connection)
        if state == expected:
            run.record(check_id, OUTCOME_PASS, "sqlstate=" + expected)
        else:
            run.record(check_id, OUTCOME_FAIL, "sqlstate=" + str(state))


def check_forbidden_statements(run: SmokeRun) -> None:
    connection = None
    try:
        connection = run.connect()
        for check, expression in DENIED_PRIVILEGES:
            row = run.execute(connection, "SELECT " + expression).fetchone()
            if row != (False,) or row[0] is not False:
                run.record(check, OUTCOME_FAIL, "privilege denial not established")
                return
            run.record(check, OUTCOME_PASS, "effective privilege absent")
        connection.rollback()
    finally:
        close_quietly(connection)


def check_optimistic_concurrency(run: SmokeRun, run_id) -> None:
    organization = uuid.uuid4()
    left = run.connect()
    right = None
    try:
        right = run.connect()
        if left is right or left.autocommit or right.autocommit:
            raise RefusedError("independent transactions required")
        read = (
            "SELECT version, label FROM live_smoke.smoke_items "
            "WHERE id = %s AND organization_id = %s AND run_id = %s"
        )
        update = (
            "UPDATE live_smoke.smoke_items SET version = version + 1, label = %s "
            "WHERE id = %s AND organization_id = %s AND run_id = %s AND version = %s"
        )
        for first, last, conflict, retry in (
            (left, right, "OCC-01", "OCC-02"), (right, left, "OCC-03", "OCC-04"),
        ):
            row_id = insert_rows(run, left, run_id, [(organization, "initial")])[0]
            key = (row_id, organization, run_id)
            for connection, label in ((left, "left"), (right, "right")):
                if run.execute(connection, read, key).fetchone() != (1, "initial"):
                    raise RefusedError("unexpected OCC starting row")
                if run.execute(connection, update, (label,) + key + (1,)).rowcount != 1:
                    raise RefusedError("OCC writer missed its row")
            first.commit()
            try:
                last.commit()
            except psycopg.Error as error:
                if error.sqlstate != SQLSTATE_SERIALIZATION_FAILURE:
                    raise
                last.rollback()
            else:
                run.record(conflict, OUTCOME_FAIL, "missing serialization failure")
                return
            winner = "left"
            if first is right:
                winner = "right"
            if run.execute(last, read, key).fetchone() != (2, winner):
                raise RefusedError("unexpected OCC winner")
            run.record(conflict, OUTCOME_PASS, "40001 and winner verified")
            if run.execute(last, update, ("retry",) + key + (2,)).rowcount != 1:
                raise RefusedError("retry missed its row")
            last.commit()
            if run.execute(first, read, key).fetchone() != (3, "retry"):
                raise RefusedError("retry not applied exactly once")
            first.rollback()
            run.record(retry, OUTCOME_PASS, "retry applied once")
    finally:
        close_quietly(left)
        close_quietly(right)


def check_profile_guard(run: SmokeRun, run_id) -> None:
    """Exercise the fence protocol on disposable rows of the approved fixture."""
    reader = run.connect()
    writer = None
    try:
        writer = run.connect()
        if reader is writer or reader.autocommit or writer.autocommit:
            raise RefusedError("independent transactions required")
        organization = uuid.uuid4()
        other = uuid.uuid4()
        rows = [(organization, "guard"), (other, "other")]
        guard_id, other_id = insert_rows(run, writer, run_id, rows)
        read = (
            "SELECT version FROM live_smoke.smoke_items "
            "WHERE id = %s AND organization_id = %s AND run_id = %s"
        )
        revoke = (
            "UPDATE live_smoke.smoke_items SET version = version + 1 "
            "WHERE id = %s AND organization_id = %s AND run_id = %s"
        )
        guard = (guard_id, organization, run_id)
        control = (other_id, other, run_id)
        for check, target, first, second in (
            ("GUARD-01", guard, reader, writer),
            ("GUARD-02", guard, writer, reader),
            ("GUARD-03", control, writer, reader),
        ):
            before = run.execute(reader, read + " FOR UPDATE", guard).fetchone()[0]
            other_before = run.execute(writer, read, target).fetchone()[0]
            if run.execute(writer, revoke, target).rowcount != 1:
                run.record(check, OUTCOME_FAIL, "guard update count")
                return
            first.commit()
            state = None
            try:
                second.commit()
            except psycopg.errors.SerializationFailure as error:
                state = error.sqlstate
                second.rollback()
            expected = SQLSTATE_SERIALIZATION_FAILURE
            if target == control:
                expected = None
            if state != expected:
                run.record(check, OUTCOME_FAIL, "unexpected commit result")
                return
            # A losing revocation must be retried. A losing reader must
            # observe the changed fence before returning any result.
            if first is reader:
                if run.execute(writer, read, guard).fetchone() != (before,):
                    raise RefusedError("unexpected fence before retry")
                if run.execute(writer, revoke, guard).rowcount != 1:
                    run.record(check, OUTCOME_FAIL, "revocation retry count")
                    return
                writer.commit()
            current = run.execute(reader, read + " FOR UPDATE", guard).fetchone()
            updated = run.execute(reader, read, target).fetchone()
            reader.commit()
            if updated != (other_before + 1,):
                raise RefusedError("revocation not applied exactly once")
            if target == guard:
                before += 1
            if current != (before,):
                run.record(check, OUTCOME_FAIL, "wrong committed fence")
                return
            run.record(check, OUTCOME_PASS, "commit order and fence verified")
    finally:
        close_quietly(reader)
        close_quietly(writer)


def check_token_expiry(run: SmokeRun) -> None:
    # Prove this exact token works first. Rejection alone is inconclusive.
    token = sign_short_token(run.endpoint, run.credentials, EXPIRED_TOKEN_SECONDS)
    provider = FixedTokenProvider(token)
    active = run.connect(provider=provider)
    try:
        check_control(run, active)
        time.sleep(EXPIRED_WAIT_SECONDS)
        try:
            unexpected = run.connect(provider=provider)
        except DatabaseAuthenticationError:
            pass
        else:
            close_quietly(unexpected)
            run.record("TOKEN-01", OUTCOME_FAIL, "expired token accepted")
            return
        fresh = run.connect()
        try:
            check_control(run, fresh)
        finally:
            close_quietly(fresh)
        run.record("TOKEN-01", OUTCOME_PASS, "authentication refused between valid controls")
        check_control(run, active)
        run.record("TOKEN-02", OUTCOME_PASS, "existing session usable after token expiry")
    finally:
        close_quietly(active)


def check_control(run, connection):
    row = run.execute(connection, "SELECT 1, current_user, session_user").fetchone()
    connection.rollback()
    if row != (1, RUNTIME_DB_USER, RUNTIME_DB_USER) or not connection.pgconn.ssl_in_use:
        raise RefusedError("invalid connection control")


def clean_up(run: SmokeRun, run_id) -> None:
    connection = None
    try:
        connection = run.connect()
        cursor = run.execute(
            connection, "DELETE FROM live_smoke.smoke_items WHERE run_id = %s", (run_id,)
        )
        removed = cursor.rowcount
        connection.commit()
        close_quietly(connection)
        connection = run.connect()
        rows = run.execute(
            connection, "SELECT count(*) FROM live_smoke.smoke_items WHERE run_id = %s", (run_id,)
        ).fetchall()
        connection.rollback()
        if rows != [(0,)] or removed < 0:
            run.record("CLEAN-01", OUTCOME_FAIL, "cleanup not confirmed")
            return
        run.record("CLEAN-01", OUTCOME_PASS, "removed=" + str(removed))
    except Exception:
        run.record("CLEAN-01", OUTCOME_FAIL, "cleanup not confirmed")
        raise
    finally:
        close_quietly(connection)


def run_checks(run: SmokeRun, args: argparse.Namespace) -> None:
    run_id = uuid.uuid4()
    check_connection(run)
    check_wrong_root_certificate(run, args.wrong_root_cert)
    if len(run.results) != 2 or run.results[0][1] != OUTCOME_PASS or run.results[1][1] != OUTCOME_PASS:
        return
    try:
        check_forbidden_statements(run)
        if run.results[-1][1] != OUTCOME_PASS:
            return
        check_crud_and_isolation(run, run_id)
        check_optimistic_concurrency(run, run_id)
        check_profile_guard(run, run_id)
    finally:
        clean_up(run, run_id)
    if args.skip_token_checks:
        run.record("TOKEN-01", OUTCOME_SKIPPED, "--skip-token-checks")
    else:
        check_token_expiry(run)


def parse_arguments(argv: list) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Aurora DSQL development smoke test")
    parser.add_argument("--cluster-id", required=True)
    parser.add_argument("--root-cert", required=True)
    parser.add_argument("--wrong-root-cert", default=None)
    parser.add_argument("--runtime-profile", default=DEFAULT_RUNTIME_PROFILE)
    parser.add_argument("--skip-token-checks", action="store_true")
    parser.add_argument("--i-have-approval", action="store_true")
    parser.add_argument(
        "--ci",
        action="store_true",
        help="GitHub Actions runtime step: credentials of the step, no profile",
    )
    return parser.parse_args(argv)


def main(argv=None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    args = parse_arguments(argv)

    try:
        endpoint = check_gates(args, os.environ)
        account = os.environ.get(APPROVED_ACCOUNT_VARIABLE, "")
        if args.ci:
            # The step's own credentials; the identity must be this run's
            # session of the runtime role.
            session_name = check_ci_environment(os.environ)
            credentials = StepCredentials(os.environ)
            check_runtime_identity(
                run_aws_cli(["sts", "get-caller-identity"]), session_name
            )
        else:
            check_runtime_identity(
                run_aws_cli(["sts", "get-caller-identity", "--profile", args.runtime_profile])
            )
            credentials = RuntimeRoleCredentials(args.runtime_profile, account=account)
        config = build_settings_config(endpoint, args.root_cert)
        settings = build_development_settings(config, os.environ, MODE_DEVELOPMENT)
        check_pinned_root_certificate(args.root_cert)
        if args.ci:
            verify_signing_identity(credentials, account, session_name)
        elif not account:
            raise RefusedError(IDENTITY_ERROR)
        provider = create_dsql_credential_provider(endpoint, environ=credentials)
    except (RefusedError, ConfigurationError, CredentialError, DsqlAdminRefusedError) as error:
        print("DSQL probe refused", type(error).__name__, file=sys.stderr)
        return EXIT_REFUSED

    run = SmokeRun(settings, provider, endpoint, credentials)
    started = time.monotonic()
    try:
        run_checks(run, args)
    except (RefusedError, ConfigurationError, CredentialError, DatabaseConnectionError) as error:
        run.record("RUN", OUTCOME_ERROR, type(error).__name__)
    except psycopg.Error as error:
        run.record("RUN", OUTCOME_ERROR, "sqlstate=" + str(error.sqlstate))

    except Exception:
        run.record("RUN", OUTCOME_ERROR, "probe failed")
    elapsed = int(time.monotonic() - started)
    print(
        "SUMMARY connections="
        + str(run.connections)
        + " statements="
        + str(run.statements)
        + " seconds="
        + str(elapsed)
        + " utc_end="
        + _utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    if not complete_results(run.results):
        print("Smoke checks incomplete or failed")
        return EXIT_FAILED
    print("Synthetic smoke checks only. Application release not approved.")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
