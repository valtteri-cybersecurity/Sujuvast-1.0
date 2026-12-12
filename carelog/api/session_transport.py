"""Cookie transport of the session, the MFA challenge and the CSRF token.

Tokens travel in cookies only. They are never read from the URL, the request
body or the Authorization header, and nothing here belongs to a browser
storage API. The session and challenge cookies are HttpOnly, Secure and
SameSite=Strict, have the __Host- prefix (so Secure, Path=/ and no Domain are
required by the browser too) and carry a lifetime that comes from the server.

The account lifecycle (SEC-V1-04) adds three process cookies with the same
flags: the activation process, the restricted recovery proof and the step-up
proof. Each has its own name, so a process token is never read as a session
token and a session token is never read as a process token. Their lifetime is
the one that the server chose for the process, never a value of the client.
The two tokens that arrive by email (an invitation and a password reset) are
not cookies: they are accepted once in a JSON body (see dependencies.py).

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

# The cookies of the account lifecycle processes (SEC-V1-04).
ACTIVATION_COOKIE_NAME = "__Host-carelog_activation"
RECOVERY_COOKIE_NAME = "__Host-carelog_recovery"
STEP_UP_COOKIE_NAME = "__Host-carelog_step_up"

# The cookies that a response may delete by name (see delete_known_cookie).
PROCESS_COOKIE_NAMES = (
    MFA_COOKIE_NAME,
    ACTIVATION_COOKIE_NAME,
    RECOVERY_COOKIE_NAME,
    STEP_UP_COOKIE_NAME,
)

# The longest lifetime of a process cookie. The processes are shorter (the
# system limit of a process is two hours), so this only bounds a wrong value.
MAX_PROCESS_COOKIE_AGE_SECONDS = 2 * 3600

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


def set_activation_cookie(response: Response, token: str, max_age_seconds: int) -> None:
    _set_process_cookie(response, ACTIVATION_COOKIE_NAME, token, max_age_seconds)


def delete_activation_cookie(response: Response) -> None:
    _delete_cookie(response, ACTIVATION_COOKIE_NAME, True)


def set_recovery_cookie(response: Response, token: str, max_age_seconds: int) -> None:
    _set_process_cookie(response, RECOVERY_COOKIE_NAME, token, max_age_seconds)


def delete_recovery_cookie(response: Response) -> None:
    _delete_cookie(response, RECOVERY_COOKIE_NAME, True)


def set_step_up_cookie(response: Response, token: str, max_age_seconds: int) -> None:
    _set_process_cookie(response, STEP_UP_COOKIE_NAME, token, max_age_seconds)


def delete_step_up_cookie(response: Response) -> None:
    _delete_cookie(response, STEP_UP_COOKIE_NAME, True)


def delete_known_cookie(response: Response, name: object) -> None:
    """Delete one process cookie by its name. Another name is ignored.

    The name comes from trusted code (a constant), but the list is checked
    anyway, so no response can be made to delete or set an unrelated cookie.
    """
    if name not in PROCESS_COOKIE_NAMES:
        return
    _delete_cookie(response, name, True)


def _set_process_cookie(
    response: Response, name: str, token: str, max_age_seconds: int
) -> None:
    # The lifetime comes from the server. It is kept inside a fixed range.
    max_age = max_age_seconds
    if type(max_age) is not int:
        max_age = 1
    if max_age < 1:
        max_age = 1
    if max_age > MAX_PROCESS_COOKIE_AGE_SECONDS:
        max_age = MAX_PROCESS_COOKIE_AGE_SECONDS
    _set_cookie(response, name, token, max_age, True)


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


def read_activation_token(request: Request) -> str | None:
    """Return the activation process token of the cookie, or None."""
    return _read_cookie(request, ACTIVATION_COOKIE_NAME)


def read_recovery_token(request: Request) -> str | None:
    """Return the recovery proof token of the cookie, or None."""
    return _read_cookie(request, RECOVERY_COOKIE_NAME)


def read_step_up_token(request: Request) -> str | None:
    """Return the step-up proof token of the cookie, or None."""
    return _read_cookie(request, STEP_UP_COOKIE_NAME)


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
