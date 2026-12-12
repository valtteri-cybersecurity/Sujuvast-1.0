"""The trusted authentication context of one request (SEC-V1-01).

A SecurityContext says WHO made a request and HOW STRONGLY that person was
authenticated. It is made only by establish_security_context, from a session
token that validate_session (carelog.security.session_service) accepted: the
session exists, is not revoked or expired, the account is active, the
generation is the current one and the assurance level is high enough. No value
of a context comes from the client: not the user id, not a role, not an
organization and not a security state. The token itself is not kept.

What a context is NOT:

- It is not an authorization. It grants nothing by itself. Organization
  membership, roles and permissions are decided later by the authorization
  layer (SEC-V1-02); a global role (admin or worker) is deliberately not part
  of the context, so identity and organization authorization stay apart.
- It is not proof that the security state is still current in a LATER
  transaction. The session can be revoked right after the context was made. A
  protected write must check the session state again inside its own
  transaction (contract for SEC-18 in session_service).

It holds no password, token, MFA secret, email, name or other personal data,
and its repr shows nothing. It keeps one secret-derived value: the
purpose-bound digest of the validated session token. That digest is only a
binding value: the invitation acceptance compares it with the digest of the
raw session token of the same request, so the raw token is tied to exactly
the validated session. It is NOT a proof for the database any more
(SEC-V1-04F-R03C, F-03): the database verifies the raw token itself. It has
no property; only get_acceptance_session_digest returns it, and only the
invitation acceptance calls that function. It is never logged or returned.
It cannot be changed, copied or pickled, and its
constructor needs a key that is private to this module, so it cannot be made
from request data. Like the key of MfaEvidence, that key only separates data
from trusted code inside one process: code that runs in the process can import
it. The module is stateless: no cache, lock or connection is kept.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from datetime import timedelta
from typing import NoReturn

from carelog.security.session_policy import ASSURANCE_LEVELS
from carelog.security.session_policy import DEVELOPMENT_POLICY
from carelog.security.session_policy import MINIMUM_ISSUE_ASSURANCE
from carelog.security.session_policy import SessionPolicy
from carelog.security.session_policy import system_clock
from carelog.security.session_service import REASON_VALID
from carelog.security.session_service import VALIDATION_REASONS
from carelog.security.session_service import validate_session
from carelog.security.tokens import hash_token

# The key that only this module has (see the module text).
_CONTEXT_KEY = object()

EXTERNAL_AUTHENTICATED = "authenticated"
EXTERNAL_NOT_AUTHENTICATED = "unauthenticated"

CONTEXT_ERROR = "invalid security context"
CONTEXT_CHANGE_ERROR = "a security context cannot be changed or copied"
RESULT_ERROR = "invalid security context result"

# The length of a session token digest (SHA-256).
SESSION_DIGEST_LENGTH = 32


class SecurityContext:
    """Who is authenticated, by which session, and how strongly."""

    __slots__ = (
        "_user_id",
        "_session_id",
        "_auth_generation",
        "_assurance_level",
        "_authenticated_at",
        "_expires_at",
        "_session_digest",
    )

    def __init__(
        self,
        key: object,
        user_id: int,
        session_id: int,
        auth_generation: int,
        assurance_level: str,
        authenticated_at: datetime,
        expires_at: datetime,
        session_digest: bytes,
    ) -> None:
        valid = True
        if key is not _CONTEXT_KEY:
            valid = False
        elif not _is_positive_int(user_id):
            valid = False
        elif not _is_positive_int(session_id):
            valid = False
        elif not _is_positive_int(auth_generation):
            valid = False
        elif assurance_level not in ASSURANCE_LEVELS:
            valid = False
        elif not _is_aware_utc(authenticated_at):
            valid = False
        elif not _is_aware_utc(expires_at):
            valid = False
        elif expires_at <= authenticated_at:
            valid = False
        elif type(session_digest) is not bytes:
            valid = False
        elif len(session_digest) != SESSION_DIGEST_LENGTH:
            valid = False

        # Raise here, outside of any except block.
        if not valid:
            raise ValueError(CONTEXT_ERROR)

        object.__setattr__(self, "_user_id", user_id)
        object.__setattr__(self, "_session_id", session_id)
        object.__setattr__(self, "_auth_generation", auth_generation)
        object.__setattr__(self, "_assurance_level", assurance_level)
        object.__setattr__(self, "_authenticated_at", authenticated_at)
        object.__setattr__(self, "_expires_at", expires_at)
        object.__setattr__(self, "_session_digest", session_digest)

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(CONTEXT_CHANGE_ERROR)

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(CONTEXT_CHANGE_ERROR)

    def __reduce__(self) -> NoReturn:
        raise TypeError(CONTEXT_CHANGE_ERROR)

    def __repr__(self) -> str:
        return "SecurityContext(<hidden>)"

    @property
    def user_id(self) -> int:
        """The internal CareLog user id (users.id). Never an email."""
        return self._user_id

    @property
    def session_id(self) -> int:
        """The internal id of the session row. Never the token."""
        return self._session_id

    @property
    def auth_generation(self) -> int:
        return self._auth_generation

    @property
    def assurance_level(self) -> str:
        return self._assurance_level

    @property
    def authenticated_at(self) -> datetime:
        """When the session was issued (database clock, UTC)."""
        return self._authenticated_at

    @property
    def expires_at(self) -> datetime:
        """The end of the session under the server policy (UTC)."""
        return self._expires_at


@dataclass(frozen=True, slots=True)
class SecurityContextOutcome:
    """A context, or one refusal. The reason is internal, never for a client."""

    reason: str
    context: SecurityContext | None

    def __post_init__(self) -> None:
        valid = True
        if self.reason not in VALIDATION_REASONS:
            valid = False
        elif self.reason == REASON_VALID:
            if type(self.context) is not SecurityContext:
                valid = False
        elif self.context is not None:
            valid = False

        if not valid:
            raise ValueError(RESULT_ERROR)

    @property
    def authenticated(self) -> bool:
        return self.context is not None

    @property
    def external_code(self) -> str:
        if self.context is not None:
            return EXTERNAL_AUTHENTICATED
        return EXTERNAL_NOT_AUTHENTICATED


def establish_security_context(
    token: object,
    auth_connect: Callable,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
    required_assurance: str = MINIMUM_ISSUE_ASSURANCE,
) -> SecurityContextOutcome:
    """Make the context of a request from its session token.

    Every refusal of validate_session is a refusal here, with the same
    internal reason. A failure of the database raises SessionUnavailableError
    (fail closed): no context is made.
    """
    outcome = validate_session(token, auth_connect, policy, clock, required_assurance)
    if not outcome.valid:
        return SecurityContextOutcome(outcome.reason, None)

    descriptor = outcome.descriptor
    # The digest of the same token that validate_session found the session
    # row by (WHERE token_digest = digest): the binding value of this session.
    session_digest = hash_token(token, purpose="session")
    context = SecurityContext(
        _CONTEXT_KEY,
        descriptor.user_id,
        descriptor.session_id,
        descriptor.auth_generation,
        descriptor.assurance_level,
        descriptor.issued_at,
        descriptor.expires_at,
        session_digest,
    )
    return SecurityContextOutcome(REASON_VALID, context)


def get_acceptance_session_digest(context: object) -> bytes:
    """Return the session binding value of a context for accept_invitation only.

    The digest ties the raw session token of the request to the validated
    session: the acceptance compares it with the digest of that raw token
    before any database work. It is NOT a proof for the database any more
    (SEC-V1-04F-R03C); the database verifies the raw token itself. It is still
    sensitive: never logged, stored, sent, returned or put in an error.
    """
    if type(context) is not SecurityContext:
        raise TypeError(CONTEXT_ERROR)
    return context._session_digest


def _is_positive_int(value: object) -> bool:
    if type(value) is not int:
        return False
    return value >= 1


def _is_aware_utc(value: object) -> bool:
    if type(value) is not datetime:
        return False
    if value.tzinfo is None:
        return False
    return value.utcoffset() == timedelta(0)
