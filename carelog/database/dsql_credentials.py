"""Short-lived Amazon Aurora DSQL tokens for the runtime database role.

Aurora DSQL has no database passwords. A connection is opened with a token
that botocore signs with the temporary credentials of the workload (on AWS
Lambda the execution role). Signing is a local operation: no request is sent
to AWS when a token is made.

Rules of this module:

    - Only the non-admin token (the action DbConnect) is made here. The token
      of the cluster administrator is never used by the application, and no
      code of the application may make one.
    - The AWS credentials are read from the three environment variables of
      temporary credentials and are passed to botocore directly, so botocore
      never searches for other credentials (shared files or a metadata
      service). A long-lived access key is refused. A long-running process
      can give a renewable source instead (aws_credential_source.py).
    - A new token is signed for every connection attempt. A token is never
      kept.
    - A token holds the access key id and the session token in clear text, so
      a token is a secret. It is only returned inside a WorkloadCredential.
      Error messages are fixed, and the logging of botocore below the level
      WARNING is turned off, because its debug output holds the signed
      request.
"""

import hashlib
import logging
import os
import threading
from collections.abc import Mapping
from datetime import datetime
from datetime import timedelta
from typing import NoReturn

import botocore.session

from carelog.config.errors import CredentialError
from carelog.database.aws_credential_source import RefreshingAwsCredentialSource
from carelog.database.database_settings import get_dsql_endpoint_region
from carelog.database.workload_credentials import DSQL_MAX_CREDENTIAL_LIFETIME
from carelog.database.workload_credentials import WorkloadCredential

SERVICE_NAME = "dsql"
# The debug output of these loggers holds the signed request, and so the
# session token. The second one writes it; it is named too, so that a level of
# its own cannot turn the output back on.
BOTOCORE_LOGGER_NAMES = ("botocore", "botocore.auth")

# The lifetime that is asked for a token. It is the limit of the connection
# code, so a token is never valid for longer than that code accepts.
TOKEN_LIFETIME = DSQL_MAX_CREDENTIAL_LIFETIME

ACCESS_KEY_VARIABLE = "AWS_ACCESS_KEY_ID"
SECRET_KEY_VARIABLE = "AWS_SECRET_ACCESS_KEY"
SESSION_TOKEN_VARIABLE = "AWS_SESSION_TOKEN"
# The access key ids of temporary credentials start like this.
TEMPORARY_ACCESS_KEY_PREFIX = "ASIA"
MAX_AWS_VALUE_LENGTH = 8192

AWS_CREDENTIALS_ERROR = "temporary AWS credentials are not available"
PROVIDER_UNAVAILABLE_ERROR = "the dsql credential provider is not available"
SIGNING_FAILED_ERROR = "the dsql token could not be signed"
SECRET_CHANGE_ERROR = "credential providers cannot be changed"
SECRET_COPY_ERROR = "credential providers cannot be pickled or copied"


class DsqlCredentialProvider:
    """Signs a new Aurora DSQL token for every connection attempt.

    It offers the method of DatabaseCredentialProvider. The signing client is
    kept between calls, because building it is slow, and is built again when
    any of the three credential values of the environment changes.
    """

    # A plain class with __slots__, like the other secret holders, so that
    # vars() cannot collect the signing client from it.
    __slots__ = (
        "_hostname",
        "_region",
        "_environ",
        "_source",
        "_lock",
        "_signer",
    )

    def __init__(
        self,
        *,
        hostname: str,
        environ: Mapping | None = None,
        source: RefreshingAwsCredentialSource | None = None,
    ) -> None:
        # The region comes from the checked host name, so a token is never
        # signed for a host or a region that the settings would refuse.
        region = get_dsql_endpoint_region(hostname)
        # Exactly one place of the credentials, never a fallback between two.
        if source is not None:
            if type(source) is not RefreshingAwsCredentialSource or environ is not None:
                raise CredentialError(PROVIDER_UNAVAILABLE_ERROR)
        elif environ is None:
            environ = os.environ
        object.__setattr__(self, "_hostname", hostname)
        object.__setattr__(self, "_region", region)
        object.__setattr__(self, "_environ", environ)
        object.__setattr__(self, "_source", source)
        object.__setattr__(self, "_lock", threading.Lock())
        object.__setattr__(self, "_signer", (None, None))

    @property
    def _fingerprint(self):
        return self._signer[0]

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(SECRET_CHANGE_ERROR)

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(SECRET_CHANGE_ERROR)

    def __repr__(self) -> str:
        return "DsqlCredentialProvider(<hidden>)"

    def __reduce__(self) -> NoReturn:
        raise TypeError(SECRET_COPY_ERROR)

    def get_credential(self, now: datetime) -> WorkloadCredential:
        """Return a new token that is valid for TOKEN_LIFETIME after "now".

        With a source the token is reported to end no later than the
        credentials that sign it.
        """
        expires_at = now + TOKEN_LIFETIME
        if self._source is None:
            access_key_id, secret_key, session_token = _read_temporary_credentials(
                self._environ
            )
            expires_at = _read_environment_expiry(self._environ, now, expires_at)
        else:
            credentials = self._source.get_credentials(now)
            access_key_id = credentials.access_key_id
            secret_key = credentials.secret_access_key
            session_token = credentials.session_token
            if credentials.expires_at < expires_at:
                expires_at = credentials.expires_at

        # Only a digest of the credentials is kept, to see when they change.
        fingerprint = _fingerprint_credentials(access_key_id, secret_key, session_token)
        # The client and its fingerprint change together, so that parallel
        # callers never get the client of other credentials.
        with self._lock:
            cached_fingerprint, client = self._signer
            if client is None or fingerprint != cached_fingerprint:
                client = _create_signing_client(
                    self._region, access_key_id, secret_key, session_token
                )
                object.__setattr__(self, "_signer", (fingerprint, client))

        # Checked before every signing, because the logging settings of the
        # process can change after the client was built.
        _turn_off_botocore_debug_logging()

        token = None
        try:
            # The non-admin token only. botocore signs it locally.
            token = client.generate_db_connect_auth_token(
                Hostname=self._hostname,
                Region=self._region,
                ExpiresIn=int(TOKEN_LIFETIME.total_seconds()),
            )
        except Exception:
            # The error of botocore can hold a credential, so it is dropped.
            # The new error is raised below, outside this block.
            token = None
        if type(token) is not str or len(token) == 0:
            raise CredentialError(SIGNING_FAILED_ERROR)

        # botocore signs with its own clock, which is not earlier than "now",
        # so the token is valid at least until this moment.
        return WorkloadCredential(token=token, expires_at=expires_at)


def create_dsql_credential_provider(
    hostname: str, environ: Mapping | None = None
) -> DsqlCredentialProvider:
    """Return a provider for the cluster endpoint, or raise CredentialError.

    Every failure has the same fixed error text, and the first error is not
    attached to it.
    """
    provider = None
    try:
        provider = DsqlCredentialProvider(hostname=hostname, environ=environ)
    except Exception:
        # The new error is raised below, outside this block.
        provider = None
    if provider is None:
        raise CredentialError(PROVIDER_UNAVAILABLE_ERROR)
    return provider


def _read_temporary_credentials(environ: Mapping) -> tuple[str, str, str]:
    """Return the three values of temporary AWS credentials.

    All three must be present. The access key id must be one of temporary
    credentials, so a long-lived access key is never used for the database.
    """
    access_key_id = _read_aws_value(environ, ACCESS_KEY_VARIABLE)
    secret_key = _read_aws_value(environ, SECRET_KEY_VARIABLE)
    session_token = _read_aws_value(environ, SESSION_TOKEN_VARIABLE)

    if not access_key_id.startswith(TEMPORARY_ACCESS_KEY_PREFIX):
        raise CredentialError(AWS_CREDENTIALS_ERROR)
    return access_key_id, secret_key, session_token


def _read_aws_value(environ: Mapping, name: str) -> str:
    """Return one credential value, or raise CredentialError."""
    value = environ.get(name)
    if type(value) is not str:
        raise CredentialError(AWS_CREDENTIALS_ERROR)
    if len(value) == 0 or len(value) > MAX_AWS_VALUE_LENGTH:
        raise CredentialError(AWS_CREDENTIALS_ERROR)
    return value


def _read_environment_expiry(environ: Mapping, now: datetime, fallback: datetime) -> datetime:
    """Honor the AWS SDK credential expiry when credentials came from env."""
    raw_expiry = environ.get("AWS_CREDENTIAL_EXPIRATION")
    if raw_expiry is None:
        return fallback
    if type(raw_expiry) is not str:
        raise CredentialError(AWS_CREDENTIALS_ERROR)
    try:
        expiry = datetime.fromisoformat(raw_expiry.replace("Z", "+00:00"))
    except ValueError:
        raise CredentialError(AWS_CREDENTIALS_ERROR) from None
    if expiry.tzinfo is None or expiry.utcoffset() != timedelta(0) or expiry <= now:
        raise CredentialError(AWS_CREDENTIALS_ERROR)
    return min(fallback, expiry)


def _fingerprint_credentials(
    access_key_id: str, secret_key: str, session_token: str
) -> str:
    """Return a SHA-256 digest that changes when any of the values changes."""
    digest = hashlib.sha256()
    for value in (access_key_id, secret_key, session_token):
        encoded = value.encode("utf-8")
        # The length goes first, so two different sets of values can never
        # give the same input.
        digest.update(str(len(encoded)).encode("ascii"))
        digest.update(b":")
        digest.update(encoded)
    return digest.hexdigest()


def _turn_off_botocore_debug_logging() -> None:
    """Keep the loggers of botocore at the level WARNING or above."""
    for name in BOTOCORE_LOGGER_NAMES:
        logger = logging.getLogger(name)
        if logger.level < logging.WARNING:
            logger.setLevel(logging.WARNING)


def _create_signing_client(
    region: str, access_key_id: str, secret_key: str, session_token: str
) -> object:
    """Return a botocore client that can sign Aurora DSQL tokens.

    The credentials are given directly, so botocore does not search for
    others. Building the client sends no request.
    """
    _turn_off_botocore_debug_logging()

    client = None
    try:
        session = botocore.session.Session()
        client = session.create_client(
            SERVICE_NAME,
            region_name=region,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_key,
            aws_session_token=session_token,
        )
    except Exception:
        # The new error is raised below, outside this block.
        client = None
    if client is None:
        raise CredentialError(PROVIDER_UNAVAILABLE_ERROR)
    return client
