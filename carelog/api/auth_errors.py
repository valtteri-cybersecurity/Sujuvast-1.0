"""Errors of the HTTP authentication layer.

The messages are fixed strings. They never hold request data, identifiers,
cookies, tokens or configuration values. The handlers in carelog.api.errors
turn them into generic HTTP responses.
"""

AUTHENTICATION_REQUIRED_MESSAGE = "authentication required"
AUTHENTICATION_FAILED_MESSAGE = "authentication failed"
RUNTIME_UNAVAILABLE_MESSAGE = "security runtime is unavailable"
CROSS_SITE_REQUEST_MESSAGE = "cross-site request refused"


class AuthenticationRequiredError(Exception):
    """The request has no valid session. It is answered with HTTP 401."""

    def __init__(self) -> None:
        super().__init__(AUTHENTICATION_REQUIRED_MESSAGE)


class AuthenticationFailedError(Exception):
    """A token or a proof of an account process was not accepted.

    It is answered with HTTP 401 and one body ("Authentication failed"), the
    same for a missing, malformed, unknown, expired or used token. clear_cookies
    names the process cookies that the answer deletes (see
    session_transport.PROCESS_COOKIE_NAMES). A name that is not a known cookie
    is ignored by the handler.
    """

    def __init__(self, clear_cookies: tuple = ()) -> None:
        super().__init__(AUTHENTICATION_FAILED_MESSAGE)
        self.clear_cookies = tuple(clear_cookies)


class SecurityRuntimeUnavailableError(Exception):
    """The security runtime is missing, incomplete or not approved.

    It is answered with HTTP 503. The message is fixed, so no setting or
    credential can appear in it.
    """

    def __init__(self) -> None:
        super().__init__(RUNTIME_UNAVAILABLE_MESSAGE)


class CrossSiteRequestError(Exception):
    """The CSRF token or the Origin header of an unsafe request is not valid.

    It is answered with HTTP 403.
    """

    def __init__(self) -> None:
        super().__init__(CROSS_SITE_REQUEST_MESSAGE)
