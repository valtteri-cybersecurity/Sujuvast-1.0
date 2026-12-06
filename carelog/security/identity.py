"""Provider independent identity layer (SEC-21 / SR-21, SEC-V1-01).

The internal identity of a person in CareLog is the id of the users row
(users.id): a stable integer that is never reused (rows are never deleted while
anything refers to them) and that does not change when a name, an email
address or a sign-in method changes. An email address is personal data that can
change; it is NEVER an identifier here and NEVER a reason to join two accounts.

A sign-in METHOD only points to an internal identity. Every method has an
adapter with the same contract (IdentityAdapter): it takes the proof of its
method and answers with one IdentityResolutionOutcome, either a ResolvedIdentity
(the internal user id, the method and the id and version of the binding that
was used) or one refusal.

- Local password (LocalPasswordIdentityAdapter): the proof is the
  PasswordAuthenticationResult of SEC-16, made in this process after a correct
  password. The binding is the password credential (its id and version).
- External identity (ExternalIdentityAdapter): the proof is a
  VerifiedExternalAssertion, the verified issuer and subject of an identity
  provider. The binding is a row of external_identities: one exact (issuer,
  subject) pair, unique in the database, linked to exactly one user. There is
  NO verifier of external tokens yet (OIDC and Google sign-in are later
  phases), so no production code can make a VerifiedExternalAssertion, and an
  unverified claim (a dict, a string, the fields of a request) is always
  refused.

A ResolvedIdentity is NOT a session and grants nothing: issuing a session still
needs the second factor and the checks of the session service, and
organization membership and permissions come from the authorization layer.

Refusals: an unknown binding, a disabled binding, an inactive account, an
unverified or malformed claim, and a CONFLICT (the identity resolves to another
user than the caller expected, or the user has more than one linked identity at
the same issuer, so the binding is not unambiguous). The reasons are internal;
every refusal has the same external code.

The layer is stateless: no cache, lock or connection is kept between calls.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from typing import NoReturn
from typing import Protocol

from carelog.database.repositories.select_identity_binding import (
    select_identity_binding,
)
from carelog.security.password_authentication import PasswordAuthenticationResult
from carelog.security.session_policy import DEVELOPMENT_POLICY
from carelog.security.session_policy import SessionPolicy
from carelog.security.session_policy import read_clock
from carelog.security.session_policy import system_clock
from carelog.security.session_service import _run_with_retries

# The keys that only this module has. A ResolvedIdentity and a
# VerifiedExternalAssertion cannot be built from request data. The keys only
# separate data from trusted code inside one process.
_IDENTITY_KEY = object()
_ASSERTION_KEY = object()

METHOD_PASSWORD = "password"
METHOD_EXTERNAL = "external"
METHODS = (METHOD_PASSWORD, METHOD_EXTERNAL)

# Internal reasons. They are never sent to a client.
REASON_RESOLVED = "resolved"
REASON_UNKNOWN = "unknown"
REASON_DISABLED = "disabled"
REASON_INACTIVE_ACCOUNT = "inactive_account"
REASON_UNVERIFIED = "unverified"
REASON_CONFLICT = "conflict"
REASON_INVALID = "invalid"
RESOLUTION_REASONS = (
    REASON_RESOLVED,
    REASON_UNKNOWN,
    REASON_DISABLED,
    REASON_INACTIVE_ACCOUNT,
    REASON_UNVERIFIED,
    REASON_CONFLICT,
    REASON_INVALID,
)

EXTERNAL_RESOLVED = "resolved"
EXTERNAL_NOT_RESOLVED = "not_resolved"

STATE_LINKED = "linked"
MAX_ISSUER_LENGTH = 255
MAX_SUBJECT_LENGTH = 255
ISSUER_PREFIX = "https://"
HOST_CHARACTERS = "abcdefghijklmnopqrstuvwxyz0123456789.-"
PORT_CHARACTERS = "0123456789"
PATH_CHARACTERS = (
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "0123456789"
    "-._~/"
)

IDENTITY_ERROR = "invalid resolved identity"
ASSERTION_ERROR = "invalid external identity assertion"
CHANGE_ERROR = "an identity value cannot be changed or copied"
RESULT_ERROR = "invalid identity resolution"
ARGUMENT_ERROR = "invalid identity argument"


class ResolvedIdentity:
    """The internal user that a sign-in method points to. Not a session."""

    __slots__ = ("_user_id", "_method", "_binding_id", "_binding_version")

    def __init__(
        self,
        key: object,
        user_id: int,
        method: str,
        binding_id: int,
        binding_version: int,
    ) -> None:
        valid = True
        if key is not _IDENTITY_KEY:
            valid = False
        elif not _is_positive_int(user_id):
            valid = False
        elif method not in METHODS:
            valid = False
        elif not _is_positive_int(binding_id):
            valid = False
        elif not _is_positive_int(binding_version):
            valid = False

        # Raise here, outside of any except block.
        if not valid:
            raise ValueError(IDENTITY_ERROR)

        object.__setattr__(self, "_user_id", user_id)
        object.__setattr__(self, "_method", method)
        object.__setattr__(self, "_binding_id", binding_id)
        object.__setattr__(self, "_binding_version", binding_version)

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(CHANGE_ERROR)

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(CHANGE_ERROR)

    def __reduce__(self) -> NoReturn:
        raise TypeError(CHANGE_ERROR)

    def __repr__(self) -> str:
        return "ResolvedIdentity(<hidden>)"

    @property
    def user_id(self) -> int:
        """The internal CareLog user id (users.id)."""
        return self._user_id

    @property
    def method(self) -> str:
        return self._method

    @property
    def binding_id(self) -> int:
        """The id of the credential or of the external identity row."""
        return self._binding_id

    @property
    def binding_version(self) -> int:
        return self._binding_version


class VerifiedExternalAssertion:
    """The verified issuer and subject of an external identity provider.

    Only a trusted verifier of a provider token may make one. No such verifier
    exists in this phase, so production code cannot make one (see the module
    text). issuer must be in canonical form (see _is_canonical_issuer).
    """

    __slots__ = ("_issuer", "_subject", "_verified_at")

    def __init__(
        self, key: object, issuer: str, subject: str, verified_at: datetime
    ) -> None:
        valid = True
        if key is not _ASSERTION_KEY:
            valid = False
        elif not _is_canonical_issuer(issuer):
            valid = False
        elif not _is_valid_subject(subject):
            valid = False
        elif not _is_aware_utc(verified_at):
            valid = False

        # Raise here, outside of any except block.
        if not valid:
            raise ValueError(ASSERTION_ERROR)

        object.__setattr__(self, "_issuer", issuer)
        object.__setattr__(self, "_subject", subject)
        object.__setattr__(self, "_verified_at", verified_at)

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(CHANGE_ERROR)

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(CHANGE_ERROR)

    def __reduce__(self) -> NoReturn:
        raise TypeError(CHANGE_ERROR)

    def __repr__(self) -> str:
        return "VerifiedExternalAssertion(<hidden>)"

    @property
    def issuer(self) -> str:
        return self._issuer

    @property
    def subject(self) -> str:
        return self._subject

    @property
    def verified_at(self) -> datetime:
        return self._verified_at


@dataclass(frozen=True, slots=True)
class IdentityResolutionOutcome:
    """A resolved identity, or one refusal. The reason is internal."""

    reason: str
    identity: ResolvedIdentity | None

    def __post_init__(self) -> None:
        valid = True
        if self.reason not in RESOLUTION_REASONS:
            valid = False
        elif self.reason == REASON_RESOLVED:
            if type(self.identity) is not ResolvedIdentity:
                valid = False
        elif self.identity is not None:
            valid = False

        if not valid:
            raise ValueError(RESULT_ERROR)

    @property
    def resolved(self) -> bool:
        return self.identity is not None

    @property
    def external_code(self) -> str:
        if self.identity is not None:
            return EXTERNAL_RESOLVED
        return EXTERNAL_NOT_RESOLVED


class IdentityAdapter(Protocol):
    """The contract of every sign-in method (see the module text)."""

    def resolve(
        self, proof: object, expected_user_id: int | None = None
    ) -> IdentityResolutionOutcome:
        """Return the internal identity of a proof, or one refusal.

        expected_user_id, if given, is the user that the caller already knows
        from a trusted source (for example a SecurityContext during a
        re-authentication). A proof of another user is a conflict.
        """
        ...


class LocalPasswordIdentityAdapter:
    """The identity of a correct local password (SEC-16). No database work.

    The PasswordAuthenticationResult was made in this process from one
    consistent database view: the account was active and the credential had
    the id and version named in it. Later steps check that again.
    """

    def resolve(
        self, proof: object, expected_user_id: int | None = None
    ) -> IdentityResolutionOutcome:
        _check_expected_user(expected_user_id)
        if type(proof) is not PasswordAuthenticationResult:
            return IdentityResolutionOutcome(REASON_UNVERIFIED, None)

        if expected_user_id is not None:
            if proof.user_id != expected_user_id:
                return IdentityResolutionOutcome(REASON_CONFLICT, None)

        identity = ResolvedIdentity(
            _IDENTITY_KEY,
            proof.user_id,
            METHOD_PASSWORD,
            proof.credential_id,
            proof.credential_version,
        )
        return IdentityResolutionOutcome(REASON_RESOLVED, identity)


class ExternalIdentityAdapter:
    """The identity of a verified external (issuer, subject) pair.

    identity_connect opens a connection of the "identity" database
    capability. The adapter keeps only its configuration, no state.
    """

    __slots__ = ("_identity_connect", "_policy", "_clock")

    def __init__(
        self,
        identity_connect: Callable,
        policy: SessionPolicy = DEVELOPMENT_POLICY,
        clock: Callable = system_clock,
    ) -> None:
        valid = True
        if not callable(identity_connect):
            valid = False
        elif type(policy) is not SessionPolicy:
            valid = False
        elif not callable(clock):
            valid = False
        if not valid:
            raise ValueError(ARGUMENT_ERROR)

        self._identity_connect = identity_connect
        self._policy = policy
        self._clock = clock

    def resolve(
        self, proof: object, expected_user_id: int | None = None
    ) -> IdentityResolutionOutcome:
        """See IdentityAdapter. A database failure raises
        SessionUnavailableError (fail closed): nothing is resolved."""
        _check_expected_user(expected_user_id)
        if type(proof) is not VerifiedExternalAssertion:
            return IdentityResolutionOutcome(REASON_UNVERIFIED, None)

        now = read_clock(self._clock)
        if proof.verified_at > now:
            return IdentityResolutionOutcome(REASON_UNVERIFIED, None)

        issuer = proof.issuer
        subject = proof.subject

        def work(cursor: object) -> tuple:
            return (select_identity_binding(cursor, issuer, subject), False)

        binding = _run_with_retries(
            self._identity_connect, work, self._policy.max_issue_attempts
        )
        reason = _judge_binding(binding, now, expected_user_id)
        if reason != REASON_RESOLVED:
            return IdentityResolutionOutcome(reason, None)

        identity = ResolvedIdentity(
            _IDENTITY_KEY,
            binding["user_id"],
            METHOD_EXTERNAL,
            binding["id"],
            binding["version"],
        )
        return IdentityResolutionOutcome(REASON_RESOLVED, identity)


def _judge_binding(
    binding: dict | None, now: datetime, expected_user_id: int | None
) -> str:
    if binding is None:
        return REASON_UNKNOWN
    if not _is_positive_int(binding["user_id"]):
        return REASON_INVALID
    if not _is_positive_int(binding["id"]):
        return REASON_INVALID
    if not _is_positive_int(binding["version"]):
        return REASON_INVALID
    if binding["state"] != STATE_LINKED:
        return REASON_DISABLED
    if binding["user_is_active"] is not True:
        return REASON_INACTIVE_ACCOUNT

    verified_at = binding["verified_at"]
    if type(verified_at) is not datetime:
        return REASON_UNVERIFIED
    # The database stores UTC without a zone.
    if verified_at.replace(tzinfo=timezone.utc) > now:
        return REASON_UNVERIFIED

    if binding["linked_at_issuer"] != 1:
        return REASON_CONFLICT
    if expected_user_id is not None:
        if binding["user_id"] != expected_user_id:
            return REASON_CONFLICT
    return REASON_RESOLVED


def _check_expected_user(expected_user_id: object) -> None:
    if expected_user_id is None:
        return
    if not _is_positive_int(expected_user_id):
        raise ValueError(ARGUMENT_ERROR)


def _is_canonical_issuer(issuer: object) -> bool:
    """Tell whether an issuer is in the one canonical form that is stored.

    https only, a lowercase host name with an optional port, an optional path
    of plain characters, no user information, query, fragment, empty path
    segment or final slash. One issuer has only one accepted spelling, so a
    variant of letter case or a final slash cannot create a second binding.
    """
    if type(issuer) is not str:
        return False
    if len(issuer) > MAX_ISSUER_LENGTH:
        return False
    if not issuer.startswith(ISSUER_PREFIX):
        return False

    rest = issuer[len(ISSUER_PREFIX):]
    host_and_port = rest
    path = ""
    slash = rest.find("/")
    if slash >= 0:
        host_and_port = rest[:slash]
        path = rest[slash:]

    host = host_and_port
    port = ""
    colon = host_and_port.find(":")
    if colon >= 0:
        host = host_and_port[:colon]
        port = host_and_port[colon + 1:]
        if port == "":
            return False
        for character in port:
            if character not in PORT_CHARACTERS:
                return False

    if host == "":
        return False
    if host.startswith(".") or host.endswith("."):
        return False
    if host.startswith("-") or host.endswith("-"):
        return False
    if ".." in host:
        return False
    for character in host:
        if character not in HOST_CHARACTERS:
            return False

    if path != "":
        if path.endswith("/"):
            return False
        if "//" in path:
            return False
        for character in path:
            if character not in PATH_CHARACTERS:
                return False
    return True


def _is_valid_subject(subject: object) -> bool:
    """A subject is 1 to 255 visible ASCII characters (OIDC 'sub')."""
    if type(subject) is not str:
        return False
    if len(subject) < 1:
        return False
    if len(subject) > MAX_SUBJECT_LENGTH:
        return False
    for character in subject:
        code = ord(character)
        if code < 33:
            return False
        if code > 126:
            return False
    return True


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
