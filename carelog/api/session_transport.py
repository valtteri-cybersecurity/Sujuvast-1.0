"""Cookie transport of the session, the MFA challenge and the CSRF token.

Tokens travel in cookies only. They are never read from the URL, the request
body or the Authorization header, and nothing here belongs to a browser
storage API. The session and challenge cookies are HttpOnly, Secure and
SameSite=Strict, have the __Host- prefix (so Secure, Path=/ and no Domain are
required by the browser too) and carry a lifetime that comes from the server.

CSRF protection for unsafe methods has two parts: an Origin check against the
exact origins of the configuration (CARELOG_ALLOWED_ORIGINS), and a stateless
double submit token (the __Host-carelog_csrf cookie must equal the
X-CSRF-Token header, compared in constant time). Nothing is stored on the
server for it.

Every response that carries a cookie, and every authentication response, is
marked no-store.
"""

import hmac
import os
from collections.abc import Mapping
from datetime import datetime
from urllib.parse import urlsplit

from fastapi import Request
from fastapi import Response

from carelog.api.auth_errors import CrossSiteRequestError
from carelog.api.auth_errors import SecurityRuntimeUnavailableError
from carelog.security.csrf_token import is_well_formed_csrf_token
from carelog.security.csrf_token import issue_csrf_token
from carelog.security.mfa_policy import CHALLENGE_LIFETIME

SESSION_COOKIE_NAME = "__Host-carelog_session"
MFA_COOKIE_NAME = "__Host-carelog_mfa"
CSRF_COOKIE_NAME = "__Host-carelog_csrf"
CSRF_HEADER_NAME = "x-csrf-token"

COOKIE_PATH = "/"
COOKIE_SAME_SITE = "Strict"
# The CSRF cookie is bounded. A client asks for a new one at /csrf.
CSRF_COOKIE_MAX_AGE_SECONDS = 8 * 3600

SAFE_METHODS = ("GET", "HEAD", "OPTIONS")

ALLOWED_ORIGINS_VARIABLE = "CARELOG_ALLOWED_ORIGINS"
ALLOWED_SCHEMES = ("http", "https")
HTTPS_ORIGIN_PREFIX = "https://"
MAX_ALLOWED_ORIGINS = 16
MAX_ORIGIN_LENGTH = 256
MAX_CONFIG_LENGTH = 4096

CACHE_CONTROL_VALUE = "no-store"
PRAGMA_VALUE = "no-cache"


# NO-STORE HEADERS


def apply_no_store(response: Response) -> None:
    """Mark a response so that no cache keeps it."""
    response.headers["Cache-Control"] = CACHE_CONTROL_VALUE
    response.headers["Pragma"] = PRAGMA_VALUE


# COOKIES


def seconds_until(expires_at: datetime, now: datetime) -> int:
    """Return the whole seconds from now to expires_at, at least 1."""
    seconds = int((expires_at - now).total_seconds())
    if seconds < 1:
        return 1
    return seconds


def set_session_cookie(response: Response, token: str, max_age_seconds: int) -> None:
    _set_cookie(response, SESSION_COOKIE_NAME, token, max_age_seconds, True)


def delete_session_cookie(response: Response) -> None:
    _delete_cookie(response, SESSION_COOKIE_NAME, True)


def set_mfa_cookie(response: Response, token: str) -> None:
    max_age = int(CHALLENGE_LIFETIME.total_seconds())
    _set_cookie(response, MFA_COOKIE_NAME, token, max_age, True)


def delete_mfa_cookie(response: Response) -> None:
    _delete_cookie(response, MFA_COOKIE_NAME, True)


def set_csrf_cookie(response: Response) -> None:
    """Set a new CSRF cookie. It is not HttpOnly, so a client can echo it."""
    token = issue_csrf_token()
    _set_cookie(response, CSRF_COOKIE_NAME, token, CSRF_COOKIE_MAX_AGE_SECONDS, False)


def _set_cookie(
    response: Response, name: str, value: str, max_age: int, http_only: bool
) -> None:
    # No domain is given: the cookie belongs to the exact host only.
    response.set_cookie(
        key=name,
        value=value,
        max_age=max_age,
        path=COOKIE_PATH,
        secure=True,
        httponly=http_only,
        samesite=COOKIE_SAME_SITE,
    )
    apply_no_store(response)


def _delete_cookie(response: Response, name: str, http_only: bool) -> None:
    response.delete_cookie(
        key=name,
        path=COOKIE_PATH,
        secure=True,
        httponly=http_only,
        samesite=COOKIE_SAME_SITE,
    )
    apply_no_store(response)


# READING TOKENS (COOKIES ONLY)


def read_session_token(request: Request) -> str | None:
    """Return the session token of the cookie, or None."""
    return _read_cookie(request, SESSION_COOKIE_NAME)


def read_mfa_token(request: Request) -> str | None:
    """Return the challenge token of the cookie, or None."""
    return _read_cookie(request, MFA_COOKIE_NAME)


def _read_cookie(request: Request, name: str) -> str | None:
    value = request.cookies.get(name)
    if type(value) is not str:
        return None
    if value == "":
        return None
    return value


# CSRF AND ORIGIN


def verify_csrf(request: Request) -> None:
    """Check the double submit token. Raises CrossSiteRequestError."""
    cookie_value = _read_cookie(request, CSRF_COOKIE_NAME)
    header_value = request.headers.get(CSRF_HEADER_NAME)

    if not is_well_formed_csrf_token(cookie_value):
        raise CrossSiteRequestError()
    if not is_well_formed_csrf_token(header_value):
        raise CrossSiteRequestError()

    same = hmac.compare_digest(cookie_value.encode("ascii"), header_value.encode("ascii"))
    if not same:
        raise CrossSiteRequestError()


def verify_origin(request: Request, allowed_origins: tuple) -> None:
    """Check the Origin header of an unsafe request.

    A safe method needs no check. For every other method the Origin header
    must be present once and must be one of the allowed origins. A missing
    header is refused, and so is "null".
    """
    if request.method.upper() in SAFE_METHODS:
        return

    values = request.headers.getlist("origin")
    if len(values) != 1:
        raise CrossSiteRequestError()

    origin = values[0]
    if len(origin) > MAX_ORIGIN_LENGTH:
        raise CrossSiteRequestError()

    matched = False
    for allowed in allowed_origins:
        if hmac.compare_digest(origin.encode("utf-8"), allowed.encode("utf-8")):
            matched = True
    if not matched:
        raise CrossSiteRequestError()


# CONFIGURATION OF THE ALLOWED ORIGINS


def parse_allowed_origins(text: object) -> tuple:
    """Return the exact origins of a comma separated list.

    An empty text gives an empty tuple, so every unsafe request is refused.
    "*" and every value that is not exactly scheme://host[:port] is invalid and
    raises SecurityRuntimeUnavailableError.
    """
    if text is None:
        return ()
    if type(text) is not str:
        raise SecurityRuntimeUnavailableError()
    if len(text) > MAX_CONFIG_LENGTH:
        raise SecurityRuntimeUnavailableError()
    if text.strip() == "":
        return ()

    origins = []
    failed = False
    for part in text.split(","):
        value = part.strip()
        if not _is_valid_origin(value):
            failed = True
            break
        origins.append(value)

    if failed:
        raise SecurityRuntimeUnavailableError()
    if len(origins) > MAX_ALLOWED_ORIGINS:
        raise SecurityRuntimeUnavailableError()
    return tuple(origins)


def all_origins_are_https(origins: tuple) -> bool:
    """Tell whether every origin uses https.

    Production and staging accept no other scheme. Development and test may
    use http://localhost style origins.
    """
    for origin in origins:
        if not origin.startswith(HTTPS_ORIGIN_PREFIX):
            return False
    return True


def load_allowed_origins(environ: Mapping | None = None) -> tuple:
    """Read CARELOG_ALLOWED_ORIGINS. The default is an empty tuple."""
    if environ is None:
        environ = os.environ
    return parse_allowed_origins(environ.get(ALLOWED_ORIGINS_VARIABLE))


def _is_valid_origin(value: str) -> bool:
    if value == "":
        return False
    if len(value) > MAX_ORIGIN_LENGTH:
        return False
    if "*" in value:
        return False
    if not value.isascii():
        return False
    if value != value.lower():
        return False

    parts = None
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return False

    if parts.scheme not in ALLOWED_SCHEMES:
        return False
    if parts.hostname is None:
        return False
    if parts.username is not None:
        return False
    if parts.password is not None:
        return False
    if parts.path != "":
        return False
    if parts.query != "":
        return False
    if parts.fragment != "":
        return False

    # The origin must be exactly the scheme and the host (and port): no
    # trailing slash and no other part.
    if value != parts.scheme + "://" + parts.netloc:
        return False
    if port is not None:
        if port < 1:
            return False
    return True
