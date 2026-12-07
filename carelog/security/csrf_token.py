"""CSRF token service for the API layer (SEC-V1-03).

The API issues and checks the double submit CSRF token through these two
functions only, so it never imports the token primitives (the random source and
the token format) itself. A CSRF token has the same shape as every other token
of the application: 43 URL-safe characters from 256 random bits. It is never
stored and never hashed.
"""

from carelog.security.tokens import TOKEN_ALPHABET
from carelog.security.tokens import TOKEN_TEXT_LENGTH
from carelog.security.tokens import generate_token


def issue_csrf_token() -> str:
    """Return a new random CSRF token."""
    return generate_token()


def is_well_formed_csrf_token(value: object) -> bool:
    """Tell whether a value has the exact shape of a token.

    This checks the shape only. The caller still compares two tokens in
    constant time.
    """
    if type(value) is not str:
        return False
    if len(value) != TOKEN_TEXT_LENGTH:
        return False
    for character in value:
        if character not in TOKEN_ALPHABET:
            return False
    return True
