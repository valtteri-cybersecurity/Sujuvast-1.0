"""The startup security gate of the application.

check_production_startup runs when the application starts, not when a module
is imported. In development and test it only checks the runtime mode. In
production and staging it refuses to start unless every check passes:

    - the database settings are valid and use verified TLS
    - no development identity variable is present
    - the HTTP settings are valid: allowed hosts and allowed origins are set
      (no "*") and the trusted proxy networks, if any, are valid
    - the variable FORWARDED_ALLOW_IPS is absent. uvicorn must be started with
      --no-proxy-headers and --no-server-header, so that only
      CARELOG_TRUSTED_PROXY_CIDRS decides which proxy is trusted
    - no migration, maintenance or admin secret is present
    - no static AWS credential is present. A workload must get its credentials
      from the platform role when it makes a call, never from a configured key
      or profile. On AWS Lambda the platform itself injects the temporary
      credentials of the function role. They are accepted only when all three
      variables are present and the access key id starts with ASIA.
      Nothing about the key is ever put into an error.
    - CARELOG_ENV is set. A missing value never means development.
    - a key provider that the production allowlist approves is configured
    - the recovery code digest key is loaded. The caller states it
      (recovery_digest_key_available, computed inside the security package or
      by the runtime builder); the default is False, so production stays
      closed. Without the key no recovery code can be created or checked
    - an approved notification provider is configured. Without one no
      invitation and no password reset link can be sent
    - CARELOG_PUBLIC_BASE_URL is one https origin that is also an allowed
      origin. It is the only source of the links in emails
    - the lifecycle policy (lifetimes, caps and quotas of the account
      lifecycle) is approved. The caller states it (lifecycle_policy_approved);
      the default is False, so production stays closed
    - CARELOG_LOCAL_OUTBOX_DIR is absent. It names the development outbox of
      the operator command line, which writes the emailed links to files

No production key provider is approved yet and no factory for one exists, so
production startup fails closed today. The check creates no cloud client and
makes no network call.
"""

import os
from collections.abc import Mapping
from types import MappingProxyType

from carelog.api.client_source import TRUSTED_PROXY_VARIABLE
from carelog.api.client_source import parse_trusted_proxy_networks
from carelog.api.session_transport import ALLOWED_ORIGINS_VARIABLE
from carelog.api.session_transport import all_origins_are_https
from carelog.api.session_transport import parse_allowed_origins
from carelog.config.errors import ConfigurationError
from carelog.config.errors import StartupSecurityError
from carelog.config.http_settings import ALLOWED_HOSTS_VARIABLE
from carelog.config.http_settings import parse_allowed_hosts
from carelog.config.public_base_url import PUBLIC_BASE_URL_VARIABLE
from carelog.config.public_base_url import parse_public_base_url
from carelog.config.runtime_mode import get_runtime_mode
from carelog.config.runtime_mode import has_all_lambda_variables
from carelog.config.runtime_mode import is_production_mode
from carelog.database.database_settings import contains_role_secrets
from carelog.database.database_settings import load_production_database_settings
from carelog.notifications.provider import require_production_notification_provider
from carelog.security.key_management import require_production_provider

# Fixed codes that name what blocked the startup.
BLOCKER_RUNTIME_MODE = "runtime-mode-invalid"
BLOCKER_DEV_IDENTITY = "dev-identity-present"
BLOCKER_ROLE_SECRETS = "role-secrets-present"
BLOCKER_STATIC_AWS = "static-aws-credentials-present"
BLOCKER_DATABASE_SETTINGS = "database-settings-invalid"
BLOCKER_HTTP_SETTINGS = "http-settings-invalid"
BLOCKER_PROXY_HEADERS = "proxy-headers-untrusted"
BLOCKER_KEY_PROVIDER_MISSING = "key-provider-missing"
BLOCKER_KEY_PROVIDER_NOT_APPROVED = "key-provider-not-approved"
BLOCKER_RECOVERY_KEY_UNAVAILABLE = "recovery-key-unavailable"
# One code for "no notification provider" and "a provider that is not approved":
# in both cases production has no approved way to send a link.
BLOCKER_NOTIFICATION_PROVIDER_MISSING = "notification-provider-missing"
BLOCKER_PUBLIC_BASE_URL_INVALID = "public-base-url-invalid"
BLOCKER_LIFECYCLE_POLICY_NOT_APPROVED = "lifecycle-policy-not-approved"
# The local development outbox of the operator command line (it writes the
# emailed links to a directory). It must never exist in production.
BLOCKER_DEV_OUTBOX_PRESENT = "dev-outbox-present"

DEV_IDENTITY_PREFIX = "CARELOG_DEV_"
# The setting of the development outbox of the operator command line
# (carelog.notifications.outbox). It does not start with CARELOG_DEV_, because
# it is no identity setting, so it has its own blocker.
DEV_OUTBOX_VARIABLE = "CARELOG_LOCAL_OUTBOX_DIR"
# uvicorn reads this variable to trust the proxy headers of some peers and then
# rewrites the client address and the scheme before the application runs.
FORWARDED_ALLOW_IPS_VARIABLE = "FORWARDED_ALLOW_IPS"
AWS_ACCESS_KEY_VARIABLE = "AWS_ACCESS_KEY_ID"
AWS_SECRET_KEY_VARIABLE = "AWS_SECRET_ACCESS_KEY"
AWS_SESSION_TOKEN_VARIABLE = "AWS_SESSION_TOKEN"
STATIC_AWS_VARIABLES = (
    AWS_ACCESS_KEY_VARIABLE,
    AWS_SECRET_KEY_VARIABLE,
    AWS_SESSION_TOKEN_VARIABLE,
)
# These are never allowed in production, also not on Lambda.
FORBIDDEN_AWS_VARIABLES = (
    "AWS_PROFILE",
    "AWS_SHARED_CREDENTIALS_FILE",
    "AWS_CONFIG_FILE",
    "AWS_SECURITY_TOKEN",
)
# The access key ids of temporary credentials start like this.
TEMPORARY_ACCESS_KEY_PREFIX = "ASIA"

# Maps each approved provider id to the exact adapter class. No provider is
# approved yet, so an empty mapping rejects every provider. A provider is added
# here only after it has passed its security review.
PRODUCTION_APPROVED_PROVIDERS: Mapping[str, type] = MappingProxyType({})


def check_production_startup(
    *,
    environ: Mapping[str, str] | None = None,
    key_provider: object | None = None,
    approved_providers: Mapping[str, type] | None = None,
    approved_root_fingerprints: frozenset[str] | None = None,
    recovery_digest_key_available: bool = False,
    notification_provider: object | None = None,
    approved_notification_providers: Mapping[str, type] | None = None,
    lifecycle_policy_approved: bool = False,
) -> str:
    """Return the runtime mode, or raise StartupSecurityError.

    environ is the process environment, which is os.environ when it is not
    given. key_provider is the configured production key provider, or None if
    there is none. recovery_digest_key_available is True only when trusted code
    has loaded the key of the recovery codes (False if it could not be loaded).
    notification_provider is the configured provider of the emails (None if
    there is none).
    lifecycle_policy_approved is True only when trusted code has checked that
    the lifecycle policy of the application is on the approved list of the
    security package (the list is empty today, so nothing is approved).
    approved_providers, approved_notification_providers and
    approved_root_fingerprints are for trusted code and tests, and default to
    the allowlists of the code (both provider allowlists are empty today). The
    error holds only fixed blocker codes.
    """
    if environ is None:
        environ = os.environ
    if approved_providers is None:
        approved_providers = PRODUCTION_APPROVED_PROVIDERS

    mode = None
    try:
        mode = get_runtime_mode(environ)
    except ConfigurationError:
        mode = None
    if mode is None:
        raise StartupSecurityError((BLOCKER_RUNTIME_MODE,))

    dsql_selected = environ.get("CARELOG_DB_ENGINE") == "dsql"
    if not is_production_mode(mode):
        from dotenv import dotenv_values
        from carelog.database.postgres_connection import ENV_FILE

        if ENV_FILE.is_file():
            local_settings = dotenv_values(ENV_FILE)
            if local_settings.get("CARELOG_DB_ENGINE") == "dsql":
                dsql_selected = True
    if dsql_selected:
        from carelog.database.dsql_acl_validator import require_dsql_activation
        from carelog.database.dsql_acl_validator import DsqlSecurityValidationError

        refused = False
        try:
            require_dsql_activation()
        except DsqlSecurityValidationError:
            refused = True
        if refused:
            raise StartupSecurityError(("dsql-live-security-unverified",))

    if not is_production_mode(mode):
        return mode

    blockers = []

    if _contains_dev_identity(environ):
        blockers.append(BLOCKER_DEV_IDENTITY)
    if contains_role_secrets(environ, production=True):
        blockers.append(BLOCKER_ROLE_SECRETS)
    if _contains_static_aws_credentials(environ):
        blockers.append(BLOCKER_STATIC_AWS)
    if not _database_settings_are_valid(environ, approved_root_fingerprints):
        blockers.append(BLOCKER_DATABASE_SETTINGS)
    if not _http_settings_are_valid(environ):
        blockers.append(BLOCKER_HTTP_SETTINGS)
    if FORWARDED_ALLOW_IPS_VARIABLE in environ:
        blockers.append(BLOCKER_PROXY_HEADERS)
    if _contains_dev_outbox(environ):
        blockers.append(BLOCKER_DEV_OUTBOX_PRESENT)

    if key_provider is None:
        blockers.append(BLOCKER_KEY_PROVIDER_MISSING)
    else:
        if not _key_provider_is_approved(key_provider, approved_providers):
            blockers.append(BLOCKER_KEY_PROVIDER_NOT_APPROVED)

    # Without the key no recovery code can be created or checked (SEC-V1-04).
    if recovery_digest_key_available is not True:
        blockers.append(BLOCKER_RECOVERY_KEY_UNAVAILABLE)

    # Without an approved provider no link can be sent (SEC-V1-04).
    if not _notification_provider_is_approved(
        notification_provider, approved_notification_providers
    ):
        blockers.append(BLOCKER_NOTIFICATION_PROVIDER_MISSING)
    if not _public_base_url_is_valid(environ):
        blockers.append(BLOCKER_PUBLIC_BASE_URL_INVALID)
    if lifecycle_policy_approved is not True:
        blockers.append(BLOCKER_LIFECYCLE_POLICY_NOT_APPROVED)

    if len(blockers) > 0:
        raise StartupSecurityError(tuple(blockers))

    return mode


def _contains_dev_identity(environ: Mapping[str, str]) -> bool:
    """Tell whether any CARELOG_DEV_* variable is present."""
    for name in environ:
        if type(name) is not str:
            continue
        if name.upper().startswith(DEV_IDENTITY_PREFIX):
            return True
    return False


def _contains_dev_outbox(environ: Mapping[str, str]) -> bool:
    """Tell whether the variable of the development outbox is present."""
    for name in environ:
        if type(name) is not str:
            continue
        if name.upper() == DEV_OUTBOX_VARIABLE:
            return True
    return False


def _contains_static_aws_credentials(environ: Mapping[str, str]) -> bool:
    """Tell whether the environment holds an AWS credential that is not allowed.

    The key id and the other values are only inspected and never returned.
    """
    for name in FORBIDDEN_AWS_VARIABLES:
        if name in environ:
            return True

    present_count = 0
    for name in STATIC_AWS_VARIABLES:
        if name in environ:
            present_count = present_count + 1

    if present_count == 0:
        return False

    # Outside Lambda no key is expected, so any key is a static credential.
    if not has_all_lambda_variables(environ):
        return True

    # On Lambda only the credentials that the platform injects are allowed.
    if present_count != len(STATIC_AWS_VARIABLES):
        return True
    return not _is_platform_injected_credential(environ)


def _is_platform_injected_credential(environ: Mapping[str, str]) -> bool:
    """Tell whether the three variables look like temporary role credentials."""
    access_key = environ[AWS_ACCESS_KEY_VARIABLE]
    secret_key = environ[AWS_SECRET_KEY_VARIABLE]
    session_token = environ[AWS_SESSION_TOKEN_VARIABLE]

    if type(access_key) is not str or type(secret_key) is not str:
        return False
    if type(session_token) is not str:
        return False
    if not access_key.startswith(TEMPORARY_ACCESS_KEY_PREFIX):
        return False
    if len(secret_key) == 0 or len(session_token) == 0:
        return False
    return True


def _database_settings_are_valid(
    environ: Mapping[str, str],
    approved_root_fingerprints: frozenset[str] | None,
) -> bool:
    """Tell whether the production database settings pass every check."""
    is_valid = True
    try:
        load_production_database_settings(
            environ, approved_root_fingerprints=approved_root_fingerprints
        )
    except Exception:
        # Any failure means that the settings cannot be trusted. The error is
        # not kept, so that it cannot carry a setting value.
        is_valid = False
    return is_valid


def _http_settings_are_valid(environ: Mapping[str, str]) -> bool:
    """Tell whether the HTTP settings of production are usable.

    The allowed hosts and the allowed origins must be present, non-empty and
    valid ("*" is invalid), and every origin must use https. The trusted proxy
    networks may be empty, but not
    invalid. Nothing is resolved or contacted, and no value is returned.
    """
    is_valid = True
    try:
        hosts = parse_allowed_hosts(environ.get(ALLOWED_HOSTS_VARIABLE))
        if len(hosts) == 0:
            is_valid = False
        origins = parse_allowed_origins(environ.get(ALLOWED_ORIGINS_VARIABLE))
        if len(origins) == 0:
            is_valid = False
        # Production and staging accept https origins only.
        if not all_origins_are_https(origins):
            is_valid = False
        parse_trusted_proxy_networks(environ.get(TRUSTED_PROXY_VARIABLE))
    except Exception:
        # The error could describe a setting value, so it is dropped.
        is_valid = False
    return is_valid


def _key_provider_is_approved(
    key_provider: object, approved_providers: Mapping[str, type]
) -> bool:
    """Tell whether the production allowlist approves the key provider."""
    is_approved = True
    try:
        require_production_provider(
            key_provider, approved_providers=approved_providers
        )
    except Exception:
        # A provider whose id or class cannot even be read is not approved. The
        # error is dropped, because it could describe the provider.
        is_approved = False
    return is_approved


def _notification_provider_is_approved(
    provider: object | None, approved_providers: Mapping[str, type] | None
) -> bool:
    """Tell whether the allowlist approves the notification provider."""
    if provider is None:
        return False
    is_approved = True
    try:
        require_production_notification_provider(
            provider, approved_providers=approved_providers
        )
    except Exception:
        # A provider whose id or class cannot be read is not approved. The
        # error is dropped, because it could describe the provider.
        is_approved = False
    return is_approved


def _public_base_url_is_valid(environ: Mapping[str, str]) -> bool:
    """Tell whether CARELOG_PUBLIC_BASE_URL is one https origin.

    When the allowed origins are valid and https, the URL must also be one of
    them. When they are not (the HTTP settings blocker reports that), only the
    URL itself is checked, so one mistake is not reported twice.
    """
    is_valid = True
    text = environ.get(PUBLIC_BASE_URL_VARIABLE)
    try:
        origins = None
        try:
            origins = parse_allowed_origins(environ.get(ALLOWED_ORIGINS_VARIABLE))
        except Exception:
            origins = None
        if origins is not None:
            if len(origins) == 0:
                origins = None
        if origins is not None:
            if not all_origins_are_https(origins):
                origins = None
        if origins is None:
            origins = (text,)
        parse_public_base_url(text, origins, True)
    except Exception:
        # The error could describe a setting value, so it is dropped.
        is_valid = False
    return is_valid
