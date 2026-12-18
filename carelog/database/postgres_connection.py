import os
from pathlib import Path

from dotenv import dotenv_values
import psycopg

from carelog.config.errors import ConfigurationError
from carelog.config.errors import CredentialError
from carelog.config.errors import DatabaseConnectionError
from carelog.config.operation_budget import get_current_budget
from carelog.config.runtime_mode import get_runtime_mode
from carelog.config.runtime_mode import is_production_mode
from carelog.database.database_settings import AUTH_MODE_IAM_TOKEN
from carelog.database.database_settings import AUTH_MODE_SETTING
from carelog.database.database_settings import DSQL_AUTH_MODE_ERROR
from carelog.database.database_settings import DSQL_LIBPQ_VARIABLE_ERROR
from carelog.database.database_settings import DSQL_TLS_ERROR
from carelog.database.database_settings import ENGINE_DSQL
from carelog.database.database_settings import ENGINE_SETTING
from carelog.database.database_settings import ENGINES
from carelog.database.database_settings import INVALID_SETTING_ERROR
from carelog.database.database_settings import PRODUCTION_SSLMODE
from carelog.database.database_settings import build_development_settings
from carelog.database.database_settings import check_root_certificate_file
from carelog.database.database_settings import contains_libpq_variables
from carelog.database.database_settings import get_dsql_endpoint_region
from carelog.database.database_settings import load_production_database_settings
from carelog.database.workload_credentials import DSQL_MAX_CREDENTIAL_LIFETIME
from carelog.database.workload_credentials import MAX_CREDENTIAL_LIFETIME
from carelog.database.workload_credentials import PROVIDER_FAILED_ERROR
from carelog.database.workload_credentials import get_checked_credential
from carelog.database.workload_credentials import utc_now


PROJECT_DIR = Path(__file__).resolve().parent.parent.parent
ENV_FILE = PROJECT_DIR / ".env"

OVERRIDE_NOT_ALLOWED_ERROR = "connection overrides are not allowed in production"
PASSWORD_OVERRIDE_ERROR = "a password override is not allowed with iam-token"
DSQL_OVERRIDE_ERROR = "connection overrides are not allowed with the dsql engine"
TOKEN_TLS_ERROR = (
    "the auth mode iam-token needs sslmode verify-full and a root certificate file"
)
CONNECTION_FAILED_ERROR = "the database connection failed"
TOKEN_LIBPQ_VARIABLE_ERROR = (
    "PG environment variables are not allowed with the auth mode iam-token"
)

# TCP keepalive and user timeout of every connection (SEC-V1-04D-R4B, H2). A
# peer that stops answering (a network black hole) fails the socket after
# about 4 to 5 s on Linux, so a statement or a commit cannot wait without end:
# psycopg raises OperationalError (a rollback before the commit, an unknown
# result during it).
KEEPALIVES = 1
KEEPALIVES_IDLE_SECONDS = 2
KEEPALIVES_INTERVAL_SECONDS = 1
KEEPALIVES_COUNT = 2
TCP_USER_TIMEOUT_MS = 4000

# The runtime uses the Aurora DSQL token provider of its own accord only when
# this is True. It is trusted code and never comes from the environment. While
# it is False, a caller that gives no credential provider cannot connect to
# Aurora DSQL (CredentialError), so no request path of the application runs
# there. It is set only after the security layer has approved its protection
# of the transaction runners on Aurora DSQL.
DSQL_RUNTIME_PROVIDER_ENABLED = False

# One provider for each cluster endpoint host. A provider keeps its signing
# client, which is slow to build. It never keeps a token.
_DSQL_PROVIDERS = {}


def load_postgres_config():
    if not ENV_FILE.is_file():
        raise FileNotFoundError("The .env file was not found")

    config = dotenv_values(ENV_FILE)

    required_settings = [
        "CARELOG_PG_HOST",
        "CARELOG_PG_PORT",
        "CARELOG_PG_DATABASE",
        "CARELOG_PG_USER",
    ]

    # With iam-token the password is a short-lived credential, so a stored
    # password is neither needed nor allowed.
    if config.get(AUTH_MODE_SETTING) != AUTH_MODE_IAM_TOKEN:
        required_settings.append("CARELOG_PG_PASSWORD")

    for setting in required_settings:
        if not config.get(setting):
            raise ValueError(f"Missing required setting: {setting}")

    return config


def load_database_settings(environ=None, approved_root_fingerprints=None):
    """Return the injected database settings for the runtime mode.

    Production and staging read only the process environment and never open
    the .env file. Development and test read the .env file.
    approved_root_fingerprints is for trusted code and tests and is used in
    production only. It defaults to the allowlist in database_settings.
    """
    if environ is None:
        environ = os.environ

    runtime_mode = get_runtime_mode(environ)

    if is_production_mode(runtime_mode):
        return load_production_database_settings(
            environ, approved_root_fingerprints=approved_root_fingerprints
        )

    config = load_postgres_config()
    return build_development_settings(config, environ, runtime_mode)


def get_database_engine():
    """Return the database engine of the injected settings.

    The value is ENGINE_POSTGRES or ENGINE_DSQL of database_settings. It comes
    from the checked settings and never from an answer of the server. Only the
    database layer and the transaction runners of the security layer call
    this; services, repositories and the API do not read the engine.
    """
    settings = load_database_settings()
    if settings.engine not in ENGINES:
        raise ConfigurationError(INVALID_SETTING_ERROR + ENGINE_SETTING)
    return settings.engine


def get_postgres_connection(
    database=None, user=None, password=None, *, credential_provider=None
):
    """Open a database connection from the injected settings.

    database, user and password are overrides for the migration code path.
    They are refused in production, where only the runtime settings are used.
    credential_provider is needed only when the auth mode is iam-token. A new
    credential is fetched for every call and is never kept.

    With the dsql engine (Aurora DSQL) the rules of production apply in every
    runtime mode: no override, a token for every connection, no Kerberos
    encryption, TLS 1.2 or newer and a fixed error text. The engine is read
    from the settings here and is not checked by the callers.
    """
    settings = load_database_settings()
    return open_database_connection(
        settings,
        database=database,
        user=user,
        password=password,
        credential_provider=credential_provider,
    )


def open_database_connection(
    settings, database=None, user=None, password=None, *, credential_provider=None
):
    """Open a connection from settings that a settings loader has checked.

    get_postgres_connection uses this with the injected settings. The Aurora
    DSQL development tool (devtools/dsql_live_smoke.py) uses it with settings
    that build_development_settings has checked, so both use the same rules
    for the token, TLS and the connection arguments.
    """
    production = is_production_mode(settings.runtime_mode)
    uses_token = settings.auth_mode == AUTH_MODE_IAM_TOKEN

    # An engine that is not known is refused, so that a wrong value can never
    # select the PostgreSQL rules for an Aurora DSQL cluster.
    if settings.engine not in ENGINES:
        raise ConfigurationError(INVALID_SETTING_ERROR + ENGINE_SETTING)
    uses_dsql = settings.engine == ENGINE_DSQL

    if uses_dsql:
        # The settings loader already refuses these. Everything is checked
        # again here, whatever built the settings (S1/S2 of the security
        # contract v2): open_database_connection accepts a settings object
        # from its caller, so the token, the verified TLS mode, the
        # overrides, the endpoint host and the root certificate file must
        # never depend on the loader alone.
        if not uses_token:
            raise ConfigurationError(DSQL_AUTH_MODE_ERROR)
        if settings.sslmode != PRODUCTION_SSLMODE or settings.sslrootcert is None:
            raise ConfigurationError(DSQL_TLS_ERROR)
        if database is not None or user is not None or password is not None:
            raise ConfigurationError(DSQL_OVERRIDE_ERROR)
        # Raises ConfigurationError unless the host is a cluster endpoint
        # in an approved region.
        get_dsql_endpoint_region(settings.host)

    if uses_token:
        # A token is sent only over a verified TLS connection, in every
        # runtime mode and with every engine.
        if settings.sslmode != PRODUCTION_SSLMODE or settings.sslrootcert is None:
            raise ConfigurationError(TOKEN_TLS_ERROR)
        # The root certificate file is read and checked again (path, type,
        # owner, permissions, size, certificate markers), so a hand-built
        # settings object cannot point libpq at an unchecked trust store.
        # The production fingerprint stays the loader's check.
        check_root_certificate_file(settings.sslrootcert)
        # libpq reads PG* variables of the process itself (for example
        # PGSSLMAXPROTOCOLVERSION or PGSERVICEFILE), so the loader's check
        # is repeated here for a settings object built by hand.
        if contains_libpq_variables(os.environ):
            if uses_dsql:
                raise ConfigurationError(DSQL_LIBPQ_VARIABLE_ERROR)
            raise ConfigurationError(TOKEN_LIBPQ_VARIABLE_ERROR)

    if production:
        if database is not None or user is not None or password is not None:
            raise ConfigurationError(OVERRIDE_NOT_ALLOWED_ERROR)
    if uses_token and password is not None:
        raise ConfigurationError(PASSWORD_OVERRIDE_ERROR)

    if database is None:
        database = settings.dbname

    if user is None:
        user = settings.user

    if password is None:
        if uses_token:
            if uses_dsql and credential_provider is None:
                credential_provider = _get_dsql_runtime_provider(settings.host)
            # There is no fallback to a password if this fails. An Aurora
            # DSQL token has a shorter allowed lifetime.
            max_lifetime = MAX_CREDENTIAL_LIFETIME
            if uses_dsql:
                max_lifetime = DSQL_MAX_CREDENTIAL_LIFETIME
            credential = get_checked_credential(
                credential_provider, now=utc_now(), max_lifetime=max_lifetime
            )
            password = credential.token
        else:
            password = settings.secret.reveal()

    # The connect timeout comes from the time budget of the operation, when
    # there is one, and is never longer than the configured one.
    connect_timeout = settings.connect_timeout
    budget = get_current_budget()
    if budget is not None:
        connect_timeout = budget.get_connect_timeout_seconds(settings.connect_timeout)

    arguments = build_connection_arguments(
        host=settings.host,
        port=settings.port,
        dbname=database,
        user=user,
        password=password,
        connect_timeout=connect_timeout,
        sslmode=settings.sslmode,
        sslrootcert=settings.sslrootcert,
        strict_transport=production or uses_token,
    )

    # The values are in the arguments now. The local names are cleared, so
    # that a traceback or a debugger does not show the secrets.
    password = None
    credential = None

    if production or uses_token:
        return _connect_with_fixed_error(arguments)

    connection = psycopg.connect(**arguments)

    return connection


def build_connection_arguments(
    *,
    host,
    port,
    dbname,
    user,
    password,
    connect_timeout,
    sslmode,
    sslrootcert,
    strict_transport,
):
    """Return the psycopg arguments of a connection.

    The runtime connection and the Aurora DSQL administrator connection
    (dsql_admin_connection) both use this, so their TLS and socket rules can
    never drift apart. strict_transport is True in production and for every
    token connection: no Kerberos encryption and no TLS older than 1.2.
    """
    arguments = {
        "host": host,
        "port": port,
        "dbname": dbname,
        "user": user,
        "password": password,
        "connect_timeout": connect_timeout,
        "options": "-c timezone=UTC",
        "keepalives": KEEPALIVES,
        "keepalives_idle": KEEPALIVES_IDLE_SECONDS,
        "keepalives_interval": KEEPALIVES_INTERVAL_SECONDS,
        "keepalives_count": KEEPALIVES_COUNT,
        "tcp_user_timeout": TCP_USER_TIMEOUT_MS,
    }

    # These TLS settings go to psycopg (libpq) unchanged. Production always
    # has sslmode verify-full and a root certificate file.
    if sslmode is not None:
        arguments["sslmode"] = sslmode
    if sslrootcert is not None:
        arguments["sslrootcert"] = sslrootcert

    # Production and every connection with a token (so also Aurora DSQL)
    # never try Kerberos encryption and never accept an old TLS version.
    if strict_transport:
        arguments["gssencmode"] = "disable"
        arguments["ssl_min_protocol_version"] = "TLSv1.2"

    return arguments


def connect_with_fixed_error(arguments):
    """Open a connection; a failure raises the fixed connection error.

    For the administrator connection of Aurora DSQL, which must hide the
    driver error like the runtime does.
    """
    return _connect_with_fixed_error(arguments)


def _get_dsql_runtime_provider(host):
    """Return the token provider of the runtime, or None while it is off.

    None makes the caller fail closed with CredentialError, because there is
    then no provider at all.
    """
    if not DSQL_RUNTIME_PROVIDER_ENABLED:
        return None

    provider = _DSQL_PROVIDERS.get(host)
    if provider is None:
        # botocore is imported only when Aurora DSQL is used, so the
        # PostgreSQL path does not load it. A missing module is reported with
        # the fixed credential error, raised outside the except block.
        create_provider = None
        try:
            from carelog.database.dsql_credentials import (
                create_dsql_credential_provider,
            )

            create_provider = create_dsql_credential_provider
        except ImportError:
            create_provider = None
        if create_provider is None:
            raise CredentialError(PROVIDER_FAILED_ERROR)

        provider = create_provider(host)
        _DSQL_PROVIDERS[host] = provider
    return provider


class DatabaseAuthenticationError(DatabaseConnectionError):
    """The database explicitly rejected authentication."""


class DatabaseCertificateError(DatabaseConnectionError):
    """TLS certificate validation failed."""


def _connect_with_fixed_error(arguments):
    """Open a connection and hide the driver error if it fails.

    The error of the driver can hold the host name, the user name or other
    details, so it is not attached to the new error. The arguments, which hold
    the password, are cleared before the new error is raised.
    """
    connection = None
    failure = DatabaseConnectionError(CONNECTION_FAILED_ERROR)
    try:
        connection = psycopg.connect(**arguments)
    except psycopg.OperationalError as error:
        # libpq can omit the SQLSTATE during connection establishment.
        # Only a fixed classification can cross the driver boundary.
        message = str(error).strip()
        if "certificate verify failed" in message:
            failure = DatabaseCertificateError(CONNECTION_FAILED_ERROR)
        elif len(message.splitlines()) == 1 and (
            error.sqlstate in ("28000", "28P01")
            or 'FATAL:  IAM authentication failed for user "' in message
        ):
            failure = DatabaseAuthenticationError(CONNECTION_FAILED_ERROR)
    except Exception:
        # The new error is raised below, outside this block, so that the
        # driver error is not attached to it in the exception chain. A
        # BaseException, such as the test guard, is not caught here.
        connection = None

    if connection is None:
        arguments.clear()
        raise failure

    return connection
