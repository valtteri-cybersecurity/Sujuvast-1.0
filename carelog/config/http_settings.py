"""HTTP settings of the application (SEC-V1-03).

Everything here is read from the process environment and is validated and
bounded. Nothing is cached, so every call reads the environment again. A bad
value raises ConfigurationError with a fixed message that never holds the
value.

    CARELOG_ALLOWED_HOSTS            exact host names, comma separated, no "*"
    CARELOG_MAX_BODY_BYTES           largest request body (default 262144)
    CARELOG_REQUEST_TIMEOUT_SECONDS  time budget of one request (default 30)
    CARELOG_THREADPOOL_SIZE          concurrent synchronous endpoints (default 40)

In development and test an unset host list means the local host names. In
production and staging there is no default: a missing list refuses every
request.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass

from carelog.config.errors import ConfigurationError

ALLOWED_HOSTS_VARIABLE = "CARELOG_ALLOWED_HOSTS"
MAX_BODY_BYTES_VARIABLE = "CARELOG_MAX_BODY_BYTES"
REQUEST_TIMEOUT_VARIABLE = "CARELOG_REQUEST_TIMEOUT_SECONDS"
THREADPOOL_SIZE_VARIABLE = "CARELOG_THREADPOOL_SIZE"

DEVELOPMENT_HOSTS = ("localhost", "127.0.0.1", "testserver")

MAX_ALLOWED_HOSTS = 16
MAX_HOST_LENGTH = 253
MAX_LABEL_LENGTH = 63
MAX_CONFIG_LENGTH = 4096
HOST_CHARACTERS = "abcdefghijklmnopqrstuvwxyz0123456789-."

# The default leaves room for the largest valid JSON body: a note of 65535
# bytes escaped as ASCII JSON can take up to 6 bytes per character.
DEFAULT_MAX_BODY_BYTES = 262144
MIN_MAX_BODY_BYTES = 1024
MAX_MAX_BODY_BYTES = 1048576

DEFAULT_REQUEST_TIMEOUT_SECONDS = 30
MIN_REQUEST_TIMEOUT_SECONDS = 1
MAX_REQUEST_TIMEOUT_SECONDS = 120

DEFAULT_THREADPOOL_SIZE = 40
MIN_THREADPOOL_SIZE = 4
MAX_THREADPOOL_SIZE = 200

HOSTS_ERROR = "CARELOG_ALLOWED_HOSTS is invalid"
LIMIT_ERROR = "An HTTP limit setting is invalid"


@dataclass(frozen=True, slots=True)
class HttpLimits:
    """The bounded limits of the HTTP layer."""

    max_body_bytes: int
    request_timeout_seconds: int
    threadpool_size: int


# ALLOWED HOSTS


def parse_allowed_hosts(text: object) -> tuple:
    """Return the exact host names of a comma separated list.

    An empty text gives an empty tuple. "*" and every value that is not a
    plain lower case host name or IPv4 address raises ConfigurationError.
    """
    if text is None:
        return ()
    if type(text) is not str:
        raise ConfigurationError(HOSTS_ERROR)
    if len(text) > MAX_CONFIG_LENGTH:
        raise ConfigurationError(HOSTS_ERROR)
    if text.strip() == "":
        return ()

    hosts = []
    failed = False
    for part in text.split(","):
        value = part.strip()
        if not _is_valid_host(value):
            failed = True
            break
        hosts.append(value)

    if failed:
        raise ConfigurationError(HOSTS_ERROR)
    if len(hosts) > MAX_ALLOWED_HOSTS:
        raise ConfigurationError(HOSTS_ERROR)
    return tuple(hosts)


def resolve_allowed_hosts(
    production: bool, environ: Mapping | None = None
) -> tuple:
    """Return the allowed hosts of the mode, or raise ConfigurationError.

    Production and staging need an explicit, non-empty list. Development and
    test use the local host names when the variable is not set.
    """
    if environ is None:
        environ = os.environ

    hosts = parse_allowed_hosts(environ.get(ALLOWED_HOSTS_VARIABLE))
    if len(hosts) > 0:
        return hosts
    if production:
        raise ConfigurationError(HOSTS_ERROR)
    return DEVELOPMENT_HOSTS


def normalize_request_host(value: object) -> str | None:
    """Return the host name of a Host header without its port, or None.

    The result is lower case. A value that is not a plain host name with an
    optional port gives None, so it can never match an allowed host.
    """
    if type(value) is not str:
        return None
    if len(value) == 0:
        return None
    if len(value) > MAX_HOST_LENGTH + 6:
        return None
    if not value.isascii():
        return None

    text = value.lower()
    if text.count(":") > 1:
        return None

    host = text
    if ":" in text:
        parts = text.split(":")
        host = parts[0]
        port = parts[1]
        if not _is_valid_port(port):
            return None

    if len(host) == 0:
        return None
    return host


def _is_valid_port(port: str) -> bool:
    if len(port) == 0:
        return False
    if len(port) > 5:
        return False
    if not port.isdecimal():
        return False
    number = int(port)
    if number < 1:
        return False
    if number > 65535:
        return False
    return True


def _is_valid_host(value: str) -> bool:
    if value == "":
        return False
    if len(value) > MAX_HOST_LENGTH:
        return False

    for character in value:
        if character not in HOST_CHARACTERS:
            return False

    for label in value.split("."):
        if len(label) == 0:
            return False
        if len(label) > MAX_LABEL_LENGTH:
            return False
        if label.startswith("-"):
            return False
        if label.endswith("-"):
            return False
    return True


# LIMITS


def load_http_limits(environ: Mapping | None = None) -> HttpLimits:
    """Read the bounded limits, or raise ConfigurationError."""
    if environ is None:
        environ = os.environ

    max_body_bytes = _read_bounded_integer(
        environ.get(MAX_BODY_BYTES_VARIABLE),
        DEFAULT_MAX_BODY_BYTES,
        MIN_MAX_BODY_BYTES,
        MAX_MAX_BODY_BYTES,
    )
    request_timeout = _read_bounded_integer(
        environ.get(REQUEST_TIMEOUT_VARIABLE),
        DEFAULT_REQUEST_TIMEOUT_SECONDS,
        MIN_REQUEST_TIMEOUT_SECONDS,
        MAX_REQUEST_TIMEOUT_SECONDS,
    )
    threadpool_size = _read_bounded_integer(
        environ.get(THREADPOOL_SIZE_VARIABLE),
        DEFAULT_THREADPOOL_SIZE,
        MIN_THREADPOOL_SIZE,
        MAX_THREADPOOL_SIZE,
    )
    return HttpLimits(max_body_bytes, request_timeout, threadpool_size)


def _read_bounded_integer(
    text: object, default: int, minimum: int, maximum: int
) -> int:
    if text is None:
        return default
    if type(text) is not str:
        raise ConfigurationError(LIMIT_ERROR)

    value = text.strip()
    if value == "":
        raise ConfigurationError(LIMIT_ERROR)
    if len(value) > 9:
        raise ConfigurationError(LIMIT_ERROR)
    if not value.isascii():
        raise ConfigurationError(LIMIT_ERROR)
    if not value.isdecimal():
        raise ConfigurationError(LIMIT_ERROR)

    number = int(value)
    if number < minimum:
        raise ConfigurationError(LIMIT_ERROR)
    if number > maximum:
        raise ConfigurationError(LIMIT_ERROR)
    return number
