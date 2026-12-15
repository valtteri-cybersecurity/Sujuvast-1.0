"""Renewable temporary AWS credentials for a long-running process.

The DSQL token provider signs every token with temporary AWS credentials. On
AWS Lambda they come from the environment of the execution environment, which
the provider reads itself. A long-running process needs credentials that are
renewed before they end; this module keeps them for that case.

Rules:

    - The loader is given by trusted code. This module imports no AWS library
      and reads no file, variable or metadata service of its own.
    - Only temporary credentials with a known end are accepted.
    - The credentials are renewed when less than the refresh margin is left.
      If the loader fails, the kept credentials are used only while they are
      still valid for longer than the expiry skew. After that every request
      fails: nothing older, longer lived or weaker is used instead.
    - One thread loads at a time.
    - No value of a credential appears in an error, a log or a repr, and the
      error of the loader is dropped, because it can hold a secret.
    - Renewing credentials does not end a database connection that is already
      open. It is not a solution of blocker C-15.
"""

import threading
from collections.abc import Callable
from datetime import datetime
from datetime import timedelta
from typing import NoReturn

from carelog.config.errors import CredentialError
from carelog.database.workload_credentials import CREDENTIAL_EXPIRY_SKEW

# The access key ids of temporary credentials start like this.
TEMPORARY_ACCESS_KEY_PREFIX = "ASIA"
MAX_AWS_VALUE_LENGTH = 8192

DEFAULT_REFRESH_MARGIN = timedelta(minutes=5)
MAX_REFRESH_MARGIN = timedelta(minutes=30)

UNAVAILABLE_ERROR = "temporary AWS credentials are not available"
ARGUMENT_ERROR = "invalid argument of the AWS credential source"
SECRET_CHANGE_ERROR = "AWS credentials cannot be changed"
SECRET_COPY_ERROR = "AWS credentials cannot be pickled or copied"


class TemporaryAwsCredentials:
    """The three values of temporary credentials and the moment they end."""

    __slots__ = ("access_key_id", "secret_access_key", "session_token", "expires_at")

    def __init__(
        self,
        *,
        access_key_id: str,
        secret_access_key: str,
        session_token: str,
        expires_at: datetime,
    ) -> None:
        for value in (access_key_id, secret_access_key, session_token):
            if type(value) is not str:
                raise CredentialError(UNAVAILABLE_ERROR)
            if len(value) == 0 or len(value) > MAX_AWS_VALUE_LENGTH:
                raise CredentialError(UNAVAILABLE_ERROR)
        # A long-lived access key is never used for the database.
        if not access_key_id.startswith(TEMPORARY_ACCESS_KEY_PREFIX):
            raise CredentialError(UNAVAILABLE_ERROR)
        if type(expires_at) is not datetime or expires_at.utcoffset() != timedelta(0):
            raise CredentialError(UNAVAILABLE_ERROR)
        object.__setattr__(self, "access_key_id", access_key_id)
        object.__setattr__(self, "secret_access_key", secret_access_key)
        object.__setattr__(self, "session_token", session_token)
        object.__setattr__(self, "expires_at", expires_at)

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(SECRET_CHANGE_ERROR)

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(SECRET_CHANGE_ERROR)

    def __repr__(self) -> str:
        return "TemporaryAwsCredentials(<hidden>)"

    def __reduce__(self) -> NoReturn:
        raise TypeError(SECRET_COPY_ERROR)


class RefreshingAwsCredentialSource:
    """Keeps temporary credentials and renews them before they end."""

    __slots__ = ("_loader", "_margin", "_lock", "_credentials", "_loaded_at")

    def __init__(
        self,
        loader: Callable[[], TemporaryAwsCredentials],
        refresh_margin: timedelta = DEFAULT_REFRESH_MARGIN,
    ) -> None:
        if not callable(loader) or type(refresh_margin) is not timedelta:
            raise TypeError(ARGUMENT_ERROR)
        if refresh_margin < CREDENTIAL_EXPIRY_SKEW or refresh_margin > MAX_REFRESH_MARGIN:
            raise ValueError(ARGUMENT_ERROR)
        self._loader = loader
        self._margin = refresh_margin
        self._lock = threading.Lock()
        self._credentials = None
        self._loaded_at = None

    def __repr__(self) -> str:
        return "RefreshingAwsCredentialSource(<hidden>)"

    def __reduce__(self) -> NoReturn:
        raise TypeError(SECRET_COPY_ERROR)

    def get_credentials(self, now: datetime) -> TemporaryAwsCredentials:
        """Return credentials that are valid at "now", or raise CredentialError."""
        if type(now) is not datetime or now.utcoffset() != timedelta(0):
            raise TypeError(ARGUMENT_ERROR)
        with self._lock:
            if self._needs_loading(now):
                loaded = self._load()
                if loaded is not None and is_usable(loaded, now):
                    self._credentials = loaded
                    self._loaded_at = now
            kept = self._credentials
        if kept is None or not is_usable(kept, now):
            raise CredentialError(UNAVAILABLE_ERROR)
        return kept

    def _needs_loading(self, now: datetime) -> bool:
        if self._credentials is None:
            return True
        # A clock that went back would make old credentials look fresh.
        if now + CREDENTIAL_EXPIRY_SKEW < self._loaded_at:
            return True
        return self._credentials.expires_at - now <= self._margin

    def _load(self) -> TemporaryAwsCredentials | None:
        loaded = None
        try:
            loaded = self._loader()
        except Exception:
            # The error of the loader can hold a secret, so it is dropped.
            loaded = None
        if type(loaded) is not TemporaryAwsCredentials:
            return None
        return loaded


def is_usable(credentials: TemporaryAwsCredentials, now: datetime) -> bool:
    return credentials.expires_at > now + CREDENTIAL_EXPIRY_SKEW
