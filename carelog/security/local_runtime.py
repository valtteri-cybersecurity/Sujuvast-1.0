"""The local security runtime for development and test (DSQL-LITE-02A).

The HTTP layer has no security runtime until trusted startup code installs
one (carelog/api/security_runtime.py). This module builds the parts of that
runtime for a LOCAL PostgreSQL database with synthetic data. It never builds
anything in production or staging, or when the runtime mode cannot be read:
there the approved wiring (workload credentials of each role and an approved
key service) is still missing, and every runtime route stays 503.

Rules:

- Opt-in: nothing is built unless CARELOG_LOCAL_RUNTIME is "enabled".
- Every capability connects as its own account, "carelog_<capability>" as
  install.sh provisions it. The password is read from
  CARELOG_<CAPABILITY>_DB_PASSWORD at the moment of each connection and is
  never kept, like the operator command line does. No account is shared, and
  the application account is never a capability account.
- Before anything is returned, every capability account is checked with
  check_runtime_permissions on its own connection (the exact privileges,
  functions and role shape that install.sh checks). Any difference stops the
  build with one fixed error: nothing is weakened or skipped.
- The keys are in-memory development keys (DevKeyProvider), new for every
  process. Encrypted data of an earlier process cannot be read, and no
  recovery key of the database can be unwrapped, so the steps that need a
  recovery code answer "unavailable". This is a development limit, never a
  production path.
- The activation verifier capability of the unregistered candidate
  (SEC-V1-04F-R03D) is not wired: on the registered migration chain the
  activation steps answer "unavailable" until F-R04 is registered.

Nothing here logs, prints or stores a password, a key or a token, and every
error has a fixed text.
"""

import os
import secrets

import psycopg
from collections.abc import Callable
from collections.abc import Mapping
from typing import NoReturn

from carelog.config.errors import ConfigurationError
from carelog.config.errors import CredentialError
from carelog.config.errors import DatabaseConnectionError
from carelog.config.public_base_url import read_public_base_url
from carelog.config.runtime_mode import get_runtime_mode
from carelog.config.runtime_mode import is_production_mode
from carelog.database import postgres_permissions
from carelog.database.postgres_connection import get_postgres_connection
from carelog.notifications.delivery import LifecycleNotifier
from carelog.notifications.outbox import build_outbox_provider
from carelog.security.dev_key_provider import DevKeyProvider
from carelog.security.dev_keyring import DevKeyring
from carelog.security.dev_keyring import generate_dev_key
from carelog.security.key_management import KEY_PURPOSE_AUTHENTICATOR_SEED
from carelog.security.key_management import KEY_PURPOSE_BUSINESS_FIELD
from carelog.security.key_management import KEY_PURPOSE_RECOVERY_CODE_DIGEST
from carelog.security.lifecycle_api import LifecycleApi
from carelog.security.lifecycle_gates import InvitationIssuer
from carelog.security.lifecycle_gates import ProvisioningGate
from carelog.security.lifecycle_policy import DEVELOPMENT_INVITATION_ISSUE_POLICY
from carelog.security.lifecycle_policy import DEVELOPMENT_LIFECYCLE_TOKEN_POLICY
from carelog.security.lifecycle_policy import DEVELOPMENT_PASSWORD_RESET_REQUEST_POLICY
from carelog.security.lifecycle_policy import DEVELOPMENT_REAUTHENTICATION_POLICY
from carelog.security.mfa_policy import DEVELOPMENT_ACCOUNT_RECOVERY_POLICY
from carelog.security.mfa_policy import DEVELOPMENT_MFA_VERIFY_POLICY
from carelog.security.organization_key_hook import DevelopmentOrganizationKeyHook
from carelog.security.postgres_rate_limit_store import PostgresRateLimitStore
from carelog.security.rate_limit_policy import DEVELOPMENT_PASSWORD_LOGIN_POLICY
from carelog.security.rate_limiter import DistributedRateLimiter
from carelog.security.rate_limiter import RateLimitPseudonymizer
from carelog.security.recovery_digest_key import load_recovery_digester
from carelog.security.session_policy import DEVELOPMENT_POLICY
from carelog.security.session_policy import system_clock

LOCAL_RUNTIME_VARIABLE = "CARELOG_LOCAL_RUNTIME"
# The name that connect_for gets for the application account.
DIRECTORY = "directory"
LOCAL_RUNTIME_ENABLED = "enabled"
LOCAL_MODES = ("development", "test")

ACCOUNT_PREFIX = "carelog_"
PASSWORD_VARIABLE_PREFIX = "CARELOG_"
PASSWORD_VARIABLE_SUFFIX = "_DB_PASSWORD"

# The capabilities of the runtime, as RUNTIME_CAPABILITIES names them. The
# "operator" capability is never part of the HTTP runtime.
LOCAL_CAPABILITIES = (
    "auth",
    "auth_state",
    "mfa",
    "rate_limit",
    "activation",
    "recovery",
    "credential",
)

KEY_PURPOSES = (
    KEY_PURPOSE_AUTHENTICATOR_SEED,
    KEY_PURPOSE_BUSINESS_FIELD,
    KEY_PURPOSE_RECOVERY_CODE_DIGEST,
)
SCOPE_ID_BYTES = 16
PSEUDONYM_KEY_BYTES = 32
MAX_PASSWORD_LENGTH = 1024

# What a connection or a privilege check can raise. Any other error is a
# programming error and is not hidden. The settings of a connection can also
# raise ValueError (a missing setting) and OSError (no settings file).
CHECK_FAILURES = (
    RuntimeError,
    ConfigurationError,
    ValueError,
    OSError,
    CredentialError,
    DatabaseConnectionError,
    psycopg.Error,
)

MODE_ERROR = "the local runtime is only available in development and test"
SETTING_ERROR = "CARELOG_LOCAL_RUNTIME is invalid"
PASSWORD_ERROR = "a local runtime database password is missing or invalid"
CHECK_ERROR = "a local runtime database account failed its privilege check"
CHANGE_ERROR = "connection factories cannot be changed"
COPY_ERROR = "connection factories cannot be pickled or copied"


class CapabilityConnect:
    """Opens a connection of one capability account.

    The password is read from the environment for every connection and is
    never kept. It holds only the account name and the variable name.
    """

    __slots__ = ("_account", "_variable", "_environ")

    def __init__(self, capability: str, environ: Mapping[str, str]) -> None:
        object.__setattr__(self, "_account", ACCOUNT_PREFIX + capability)
        object.__setattr__(self, "_variable", password_variable(capability))
        object.__setattr__(self, "_environ", environ)

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(CHANGE_ERROR)

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(CHANGE_ERROR)

    def __reduce__(self) -> NoReturn:
        raise TypeError(COPY_ERROR)

    def __repr__(self) -> str:
        return "CapabilityConnect(<hidden>)"

    def __call__(self) -> object:
        password = _read_password(self._environ, self._variable)
        return get_postgres_connection(user=self._account, password=password)


def password_variable(capability: str) -> str:
    """Return the name of the password variable of a capability account."""
    return PASSWORD_VARIABLE_PREFIX + capability.upper() + PASSWORD_VARIABLE_SUFFIX


def is_local_runtime_requested(environ: Mapping[str, str] | None = None) -> bool:
    """Tell whether CARELOG_LOCAL_RUNTIME asks for the local runtime.

    A value other than empty or "enabled" is refused (ConfigurationError), so a
    typing error is never read as "off" without a word.
    """
    if environ is None:
        environ = os.environ
    value = environ.get(LOCAL_RUNTIME_VARIABLE)
    if value is None or value == "":
        return False
    if value != LOCAL_RUNTIME_ENABLED:
        raise ConfigurationError(SETTING_ERROR)
    return True


def build_local_runtime_parts(
    environ: Mapping[str, str] | None = None,
    *,
    connect_for: Callable | None = None,
) -> dict:
    """Return the keyword arguments of a SecurityRuntime for local work.

    The caller adds allowed_origins and builds the runtime. Raises
    ConfigurationError in production, in staging, with an unreadable mode and
    when any account fails its check. connect_for(capability) returns the
    connection factory of a capability; only tests pass it, to use the
    disposable accounts of the test server.
    """
    if environ is None:
        environ = os.environ
    mode = _require_local_mode()

    if connect_for is None:
        connects = _environment_connects(environ)
        # The application account of the settings (CARELOG_PG_USER).
        directory_connect = get_postgres_connection
    else:
        connects = {}
        for capability in LOCAL_CAPABILITIES:
            connects[capability] = connect_for(capability)
        directory_connect = connect_for(DIRECTORY)

    # Every account is checked on its own connection, and no two
    # capabilities may log in as the same account.
    accounts = []
    for capability in LOCAL_CAPABILITIES:
        account = check_capability_account(connects[capability], capability)
        if account in accounts:
            raise ConfigurationError(CHECK_ERROR)
        accounts.append(account)

    # The application account has its own exact check and is never one of
    # the capability accounts.
    if check_application_account(directory_connect) in accounts:
        raise ConfigurationError(CHECK_ERROR)

    keyring = DevKeyring(environment=mode, keys=_new_keys())
    key_provider = DevKeyProvider(keyring=keyring)
    scope_id = secrets.token_bytes(SCOPE_ID_BYTES)
    pseudonymizer = RateLimitPseudonymizer(key=secrets.token_bytes(PSEUDONYM_KEY_BYTES))
    store = PostgresRateLimitStore(connects["rate_limit"])

    def make_limiter(policy: object) -> DistributedRateLimiter:
        return DistributedRateLimiter(store=store, policy=policy, pseudonymizer=pseudonymizer)

    recovery_digester = load_recovery_digester(
        connects["auth"], key_provider, scope_id, False
    )

    notifier = None
    public_base_url = None
    provider = build_outbox_provider(environ)
    if provider is not None:
        public_base_url = read_public_base_url(environ)
        notifier = LifecycleNotifier(provider, public_base_url)

    return {
        "directory_connect": directory_connect,
        "auth_connect": connects["auth"],
        "state_connect": connects["auth_state"],
        "mfa_connect": connects["mfa"],
        "login_limiter": make_limiter(DEVELOPMENT_PASSWORD_LOGIN_POLICY),
        "mfa_limiter": make_limiter(DEVELOPMENT_MFA_VERIFY_POLICY),
        "key_provider": key_provider,
        "scope_id": scope_id,
        "session_policy": DEVELOPMENT_POLICY,
        "clock": system_clock,
        "recovery_digester": recovery_digester,
        "activation_connect": connects["activation"],
        "recovery_connect": connects["recovery"],
        "credential_connect": connects["credential"],
        "password_reset_limiter": make_limiter(DEVELOPMENT_PASSWORD_RESET_REQUEST_POLICY),
        "lifecycle_token_limiter": make_limiter(DEVELOPMENT_LIFECYCLE_TOKEN_POLICY),
        "reauthentication_limiter": make_limiter(DEVELOPMENT_REAUTHENTICATION_POLICY),
        "recovery_limiter": make_limiter(DEVELOPMENT_ACCOUNT_RECOVERY_POLICY),
        "invitation_issuer": InvitationIssuer(
            limiter=make_limiter(DEVELOPMENT_INVITATION_ISSUE_POLICY)
        ),
        "provisioning_gate": ProvisioningGate(),
        "notifier": notifier,
        "public_base_url": public_base_url,
        "key_hook": DevelopmentOrganizationKeyHook(),
        "lifecycle": LifecycleApi(),
    }


def check_capability_account(connect: Callable, capability: str) -> str:
    """Check one capability account on its own connection, or raise.

    Returns the name of the account that the factory logged in as.

    The account is the one that the factory logs in as (current_user), so a
    factory that logs in as another account is checked as that account and
    refused for the privileges it holds. Any failure is the fixed CHECK_ERROR.
    """
    passed = False
    role_user = None
    try:
        connection = connect()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT current_user")
                role_user = cursor.fetchone()[0]
                postgres_permissions.check_runtime_permissions(cursor, role_user, capability)
            passed = True
        finally:
            connection.rollback()
            connection.close()
    except CHECK_FAILURES:
        # The detail can name an account or a privilege. The fixed error is
        # raised below, outside this block.
        passed = False
    if not passed:
        raise ConfigurationError(CHECK_ERROR)
    return role_user


def check_application_account(connect: Callable) -> str:
    """Check the application account on its own connection, or raise.

    The same exact check as install.sh (check_app_permissions). Returns the
    account name. Any failure is the fixed CHECK_ERROR.
    """
    passed = False
    role_user = None
    try:
        connection = connect()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT current_user")
                role_user = cursor.fetchone()[0]
                postgres_permissions.check_app_permissions(cursor, role_user)
            passed = True
        finally:
            connection.rollback()
            connection.close()
    except CHECK_FAILURES:
        # The fixed error is raised below, outside this block.
        passed = False
    if not passed:
        raise ConfigurationError(CHECK_ERROR)
    return role_user


def _require_local_mode() -> str:
    # Returns "development" or "test", or raises.
    mode = None
    failed = False
    try:
        mode = get_runtime_mode()
    except ConfigurationError:
        failed = True
    if failed:
        raise ConfigurationError(MODE_ERROR)
    if is_production_mode(mode):
        raise ConfigurationError(MODE_ERROR)
    if mode not in LOCAL_MODES:
        raise ConfigurationError(MODE_ERROR)
    return mode


def _environment_connects(environ: Mapping[str, str]) -> dict:
    connects = {}
    for capability in LOCAL_CAPABILITIES:
        # Every password must be there before anything connects.
        _read_password(environ, password_variable(capability))
        connects[capability] = CapabilityConnect(capability, environ)
    return connects


def _read_password(environ: Mapping[str, str], variable: str) -> str:
    value = environ.get(variable)
    if type(value) is not str:
        raise ConfigurationError(PASSWORD_ERROR)
    if len(value) == 0 or len(value) > MAX_PASSWORD_LENGTH:
        raise ConfigurationError(PASSWORD_ERROR)
    return value


def _new_keys() -> tuple:
    keys = []
    for purpose in KEY_PURPOSES:
        keys.append(
            generate_dev_key(key_purpose=purpose, kek_id="local-" + purpose, kek_version=1)
        )
    return tuple(keys)
