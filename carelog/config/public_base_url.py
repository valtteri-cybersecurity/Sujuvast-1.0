"""The public base URL of the application (SEC-V1-04, design sections 9 and 11.2).

CARELOG_PUBLIC_BASE_URL is the ONLY source of the links that the application
puts into emails (invitations and password resets). A link is never built from
a request: not from the Host header, not from X-Forwarded-* headers and not
from the Origin header. Those values are chosen by the caller, so a link built
from them could send a token to an address that an attacker controls.

The value must be exactly one origin (scheme://host[:port], no path, no query,
no fragment, no user information, lower case ASCII) and it must be one of the
configured allowed origins (CARELOG_ALLOWED_ORIGINS). Production and staging
accept https only. Development and test also accept http (for localhost).
A bad or missing value raises ConfigurationError with a fixed message that
never holds the value.

Nothing is cached: every call reads the environment again.
"""

import os
from collections.abc import Mapping

from carelog.api.auth_errors import SecurityRuntimeUnavailableError
from carelog.api.session_transport import all_origins_are_https
from carelog.api.session_transport import load_allowed_origins
from carelog.api.session_transport import parse_allowed_origins
from carelog.config.errors import ConfigurationError
from carelog.config.runtime_mode import get_runtime_mode
from carelog.config.runtime_mode import is_production_mode

PUBLIC_BASE_URL_VARIABLE = "CARELOG_PUBLIC_BASE_URL"

MAX_PUBLIC_BASE_URL_LENGTH = 256

PUBLIC_BASE_URL_ERROR = "CARELOG_PUBLIC_BASE_URL is invalid"


def parse_public_base_url(
    text: object, allowed_origins: object, production: bool
) -> str:
    """Return the validated public base URL, or raise ConfigurationError.

    allowed_origins is the tuple of the configured allowed origins. production
    is True for production and staging, where only https is accepted.
    """
    valid = True
    origins = ()

    if type(text) is not str:
        valid = False
    elif len(text) == 0:
        valid = False
    elif len(text) > MAX_PUBLIC_BASE_URL_LENGTH:
        valid = False
    elif type(allowed_origins) is not tuple:
        valid = False
    elif type(production) is not bool:
        valid = False

    if valid:
        # The shape check of an origin is the one of the allowed origins, so
        # there is one definition of what an origin is. A list is refused
        # here: the base URL is exactly one origin.
        try:
            origins = parse_allowed_origins(text)
        except SecurityRuntimeUnavailableError:
            valid = False

    if valid:
        if len(origins) != 1:
            valid = False
        elif text != origins[0]:
            valid = False

    if valid:
        if production:
            if not all_origins_are_https(origins):
                valid = False

    if valid:
        listed = False
        for allowed in allowed_origins:
            if allowed == text:
                listed = True
        if not listed:
            valid = False

    # Raise here, outside of any except block, so no chain holds the value.
    if not valid:
        raise ConfigurationError(PUBLIC_BASE_URL_ERROR)
    return text


def read_public_base_url(environ: Mapping[str, str] | None = None) -> str:
    """Read and validate CARELOG_PUBLIC_BASE_URL of the environment.

    The runtime mode and the allowed origins come from the same environment.
    A missing variable is an error in every mode: there is no default link.
    """
    if environ is None:
        environ = os.environ

    mode = get_runtime_mode(environ)
    production = is_production_mode(mode)

    failed = False
    origins = ()
    try:
        origins = load_allowed_origins(environ)
    except SecurityRuntimeUnavailableError:
        failed = True
    if failed:
        raise ConfigurationError(PUBLIC_BASE_URL_ERROR)

    return parse_public_base_url(
        environ.get(PUBLIC_BASE_URL_VARIABLE), origins, production
    )
