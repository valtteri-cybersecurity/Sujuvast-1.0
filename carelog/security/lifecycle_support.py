"""Shared helpers of the account lifecycle services (SEC-V1-04).

The services of the lifecycle (step-up proofs, activation, password change,
password reset, recovery) share a few small steps. They are kept here so that
every service takes them the same way:

- the digest of a lifecycle token, or None for a malformed token (no
  database work is done for such a token),
- the rate limit account keys of the new purposes,
- the check of the current password of a signed-in user (Argon2id with NO
  database connection open: snapshot, verify, read the snapshot again),
- the check of a TOTP code of the active authenticator,
- hashing a new password after the cheap policy checks,
- the append of a new account generation (compare-and-set) inside a
  transaction,
- the check that the recovery digest key of the runtime is the current one,
  before a new set of recovery codes is stored,
- the response floor of the password reset request.

Nothing here keeps state: no cache, lock, connection or thread. Every function
that needs the database takes a connection factory and opens its own short
connection. Secrets (passwords, codes, tokens, digests, verifiers) are never put
into an error, a result repr or a log.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from carelog.config.runtime_mode import get_runtime_mode
from carelog.config.runtime_mode import is_production_mode
from carelog.database.repositories.advance_auth_generation import (
    advance_auth_generation,
)
from carelog.database.repositories.lock_platform_guard import lock_platform_guard
from carelog.database.repositories.select_account_auth_state import (
    select_account_auth_state,
)
from carelog.database.repositories.select_current_recovery_key_version import (
    select_current_recovery_key_version,
)
from carelog.database.repositories.set_local_lock_timeout import (
    set_local_lock_timeout,
)
from carelog.security import acceptance_documents
from carelog.security.mfa_service import _read_seed
from carelog.security.passwords import DEFAULT_CONFIG
from carelog.security.passwords import PasswordHashingConfig
from carelog.security.passwords import PasswordServiceError
from carelog.security.password_authentication import _check_snapshot
from carelog.security.password_authentication import _is_unchanged
from carelog.security.password_authentication import _password_is_usable
from carelog.security.password_authentication import _read_snapshot
from carelog.security.password_authentication import _read_step
from carelog.security.password_authentication import _verify
from carelog.security.password_policy import BlocklistUnavailableError
from carelog.security.password_policy import PasswordPolicyConfigError
from carelog.security.password_policy import PasswordPolicyViolation
from carelog.security.password_policy import hash_new_password
from carelog.security.password_policy import validate_new_password
from carelog.security.session_policy import SessionPolicy
from carelog.security.session_policy import read_clock
from carelog.security.session_service import MAX_SAFE_GENERATION
from carelog.security.session_service import SessionUnavailableError
from carelog.security.tokens import decode_token
from carelog.security.tokens import hash_token
from carelog.security.totp import find_matching_step
from carelog.services.exceptions import InputValidationError

# Internal codes of LifecycleUnavailableError.
UNAVAILABLE_PASSWORD_CHECK = "password_check"
UNAVAILABLE_PASSWORD_HASH = "password_hash"
UNAVAILABLE_RECOVERY_KEY = "recovery_key"

ARGUMENT_ERROR = "invalid lifecycle argument"

# The longest wait for one lock of a transaction that stores a new set of
# recovery codes (SEC-V1-04D-R1B, finding F-04D-5), in milliseconds. The
# legitimate holders of the platform guard (a definer call, an operator
# command, another new set) finish far sooner. A longer wait ends the
# statement with SQLSTATE 55P03: the transaction is rolled back and the
# answer is the generic 503, never retried.
RECOVERY_KEY_LOCK_TIMEOUT_MS = 5000

USER_KEY_PREFIX = "user-"


class LifecycleUnavailableError(SessionUnavailableError):
    """A lifecycle service cannot answer: a key, a check or a hash failed.

    It is a SessionUnavailableError, so the API layer answers with the same
    generic temporary failure for every cause (503). The message is fixed.
    """

    def __reduce__(self) -> tuple[type, tuple[str]]:
        return (LifecycleUnavailableError, (self.code,))


def approved_documents(clock: Callable) -> tuple:
    """Resolve the current server release independently of user input."""
    try:
        return acceptance_documents.current_documents(
            acceptance_documents.PRODUCTION_DOCUMENT_REGISTRY,
            read_clock(clock),
            is_production_mode(get_runtime_mode()),
        )
    except (TypeError, ValueError, OverflowError):
        raise LifecycleUnavailableError("document_registry") from None


def document_pins(supplied: object, clock: Callable) -> tuple[str, str, str, str]:
    versions = approved_documents(clock)
    try:
        acceptance_documents.require_version_ids(supplied, versions)
    except ValueError:
        raise InputValidationError("Invalid input") from None
    terms, privacy = versions
    return (terms.document_id, terms.content_sha256, privacy.document_id, privacy.content_sha256)


@dataclass(frozen=True, slots=True)
class VerifiedPassword:
    """The state that a successful check of the current password verified.

    It holds ids only: no password, verifier or token.
    """

    user_id: int
    auth_generation: int
    credential_id: int
    credential_version: int


@dataclass(frozen=True, slots=True)
class VerifiedTotp:
    """A correct TOTP code of the active authenticator (not yet recorded).

    The caller must record the time step durably, in the transaction of the
    protected write, before it accepts the code (replay protection).
    """

    authenticator_id: int
    authenticator_version: int
    time_step: int


def hash_lifecycle_token(token: object, purpose: str) -> bytes | None:
    """Return the digest of a well formed token of one purpose, or None.

    A token that is not exactly the text that generate_token makes (length,
    alphabet, canonical encoding) gives None, so the caller refuses it before
    any database work.
    """
    digest = None
    try:
        digest = hash_token(token, purpose=purpose)
    except (TypeError, ValueError):
        digest = None
    return digest


def decode_lifecycle_token(token: object) -> bytes | None:
    """Return the 32 raw bytes of a well formed token, or None.

    Only for a definer function call that verifies the token inside the
    database (design 20.7). The caller keeps the bytes in a local variable,
    sends them only as a bind parameter after require_safe_token_transport,
    and never logs, stores or returns them.
    """
    token_bytes = None
    try:
        token_bytes = decode_token(token)
    except (TypeError, ValueError):
        token_bytes = None
    return token_bytes


def get_user_account_key(user_id: int) -> str:
    """Return the rate limit account key of an authenticated user.

    The id is the one of a validated security context, never a request value.
    The limiter turns the key into a keyed digest.
    """
    if type(user_id) is not int:
        raise TypeError(ARGUMENT_ERROR)
    if user_id < 1:
        raise ValueError(ARGUMENT_ERROR)
    return USER_KEY_PREFIX + str(user_id)


def get_token_account_key(token_digest: bytes) -> str:
    """Return the rate limit account key of a lifecycle token (its digest)."""
    if type(token_digest) is not bytes:
        raise TypeError(ARGUMENT_ERROR)
    return token_digest.hex()


def verify_current_password(
    user_id: int,
    password: object,
    auth_connect: Callable,
    config: PasswordHashingConfig = DEFAULT_CONFIG,
) -> VerifiedPassword | None:
    """Check the current password of a signed-in user.

    Returns the verified state, or None for a wrong password or an account
    that cannot be verified (no usable credential, inactive). The steps are
    those of password_authentication: read the snapshot, verify with NO
    connection open (a missing credential runs the dummy verification), and
    accept only if the snapshot is unchanged. A failure of the database or of
    the hashing backend raises, it is never a wrong password.
    """
    if not _password_is_usable(password):
        return None

    snapshot = _read_step(auth_connect, _read_snapshot, user_id)
    reason = _check_snapshot(snapshot, user_id)
    credential = None
    auth_generation = None
    if reason is None:
        credential = snapshot["credential"]
        auth_generation = snapshot["generation"]["auth_generation"]

    # No connection is open here.
    verification = _verify(password, credential, config)
    password = None

    if reason is not None:
        return None
    if not verification.authenticated:
        return None

    current = _read_step(auth_connect, _read_snapshot, user_id)
    if not _is_unchanged(current, user_id, credential, auth_generation):
        return None

    return VerifiedPassword(
        user_id=user_id,
        auth_generation=auth_generation,
        credential_id=credential["id"],
        credential_version=credential["version"],
    )


def verify_active_totp(
    user_id: int,
    code: object,
    mfa_connect: Callable,
    key_provider: object,
    scope_id: bytes,
    policy: SessionPolicy,
    clock: Callable,
) -> VerifiedTotp | None:
    """Check a TOTP code against the active authenticator of a user.

    Returns None if the user has no active authenticator or the code is wrong.
    The seed is read with the "mfa" capability, decrypted in memory and dropped
    at once. A failure of the key service raises MfaUnavailableError (there is
    no plaintext fallback). The time step is NOT recorded here.
    """
    authenticator = _read_seed(user_id, mfa_connect, key_provider, scope_id, policy)
    if authenticator is None:
        return None

    authenticator_id, authenticator_version, seed = authenticator
    now = read_clock(clock)
    step = find_matching_step(seed, code, now)
    seed = None
    authenticator = None

    if step is None:
        return None
    return VerifiedTotp(authenticator_id, authenticator_version, step)


def check_new_password(password: object, blocklist: object) -> str | None:
    """Return None for a new password that meets the policy, or the reason.

    This is the cheap check only (no Argon2id): type, length, content and the
    blocklist. A check that could not be completed raises
    LifecycleUnavailableError: the password is then not accepted.
    """
    reason = None
    unavailable = False

    try:
        validate_new_password(password, blocklist)
    except PasswordPolicyViolation as violation:
        reason = violation.reason
    except (BlocklistUnavailableError, PasswordPolicyConfigError):
        unavailable = True

    # Raise here, outside of the except blocks, so no chain holds a message.
    if unavailable:
        raise LifecycleUnavailableError(UNAVAILABLE_PASSWORD_CHECK)
    return reason


def hash_new_password_checked(
    password: object,
    blocklist: object,
    config: PasswordHashingConfig = DEFAULT_CONFIG,
) -> tuple:
    """Return (verifier, None) for a new password, or (None, reason).

    The policy and the blocklist run first, so a refused password never starts
    an Argon2id operation (reason is the REASON_ code of password_policy).
    A check that could not be completed, and a failure of the hashing backend,
    raise LifecycleUnavailableError: the password is then not accepted.
    No connection may be open when this runs.
    """
    verifier = None
    reason = None
    unavailable_code = None

    try:
        verifier = hash_new_password(password, blocklist, config=config)
    except PasswordPolicyViolation as violation:
        reason = violation.reason
    except (BlocklistUnavailableError, PasswordPolicyConfigError):
        unavailable_code = UNAVAILABLE_PASSWORD_CHECK
    except PasswordServiceError:
        unavailable_code = UNAVAILABLE_PASSWORD_HASH

    # Raise here, outside of the except blocks, so no chain holds a message.
    if unavailable_code is not None:
        raise LifecycleUnavailableError(unavailable_code)
    return (verifier, reason)


def can_advance_generation(state: object) -> bool:
    """Tell whether a new generation can be appended safely."""
    if state is None:
        return False
    current = state["auth_generation"]
    if type(current) is not int:
        return False
    if current < 1:
        return False
    # The next generation must stay below the safe limit (migration 21).
    if current >= MAX_SAFE_GENERATION - 1:
        return False
    return True


def append_generation(
    cursor: object, user_id: int, expected_generation: int | None = None
) -> int | None:
    """Append the next generation of an account inside a transaction.

    The state is read after the fences were written. If expected_generation is
    given, the current generation must be exactly that. The append is a
    compare-and-set on the value that was read. Returns the new generation, or
    None if the generation is not safe, was not the expected one, or another
    request advanced it first. The caller must then refuse and roll back.
    """
    state = select_account_auth_state(cursor, user_id)
    if not can_advance_generation(state):
        return None
    if expected_generation is not None:
        if state["auth_generation"] != expected_generation:
            return None
    return advance_auth_generation(cursor, user_id, state["auth_generation"])


def require_current_recovery_key(cursor: object, material_version: int) -> None:
    """Refuse (503) unless the runtime key is the current recovery key.

    Call it FIRST in every transaction of a runtime capability that stores a
    new set of recovery codes (recovery completion, regeneration), before the
    organization row and the fences, so the lock order stays platform guard ->
    organization -> fences. The completion of an activation does the same
    inside carelog_definer.complete_account_activation (v024). It writes the
    platform guard row and then reads the highest material version of the
    recovery digest key.

    Why the guard row. A rotation of the key (the operator command
    provision-recovery-digest-key --new-material) writes the same row first,
    then inserts the new key row and revokes every set. Under READ COMMITTED
    two transactions that only read the version could interleave so that a
    set made with the old key is committed after the rotation revoked "every"
    set (the revocation statement cannot see an uncommitted set). With the
    guard row the two kinds of transaction run one after the other: if the
    rotation commits first, this transaction sees the new version here (each
    statement has its own snapshot) and refuses; if this transaction commits
    first, the rotation revokes the set it wrote. A set under the old key can
    therefore never be left behind. On a database with optimistic concurrency
    (DSQL) the write of the guard row becomes a conflict (SQLSTATE 40001) of
    the later transaction, which the runner retries; no trigger or advisory
    lock is used.

    Every lock wait of the transaction is bounded first (SEC-V1-04D-R1B,
    finding F-04D-5): a transaction-local lock_timeout of
    RECOVERY_KEY_LOCK_TIMEOUT_MS, so a holder of the guard (a definer call
    left open by a holder of a stolen database credential, a long operator
    transaction) cannot make this transaction wait without end. The setting
    covers this statement and every later one of the transaction (the
    fences, the sets) and ends with the commit or the rollback. A longer wait
    raises AuthStatementError (SQLSTATE 55P03); the transaction runner closes
    the connection (a certain rollback, nothing is committed) and raises
    SessionUnavailableError, the generic 503, without a retry. lock_timeout is
    a user setting: it bounds the waits of this legitimate caller and is no
    protection against a holder of a stolen database credential.

    Raises LifecycleUnavailableError (the generic 503, nothing is written) if
    the guard row is missing, no key exists, or the key of the runtime is not
    the current one (restart the application after a rotation).
    """
    if type(material_version) is not int:
        raise TypeError(ARGUMENT_ERROR)

    set_local_lock_timeout(cursor, RECOVERY_KEY_LOCK_TIMEOUT_MS)

    stale = True
    if lock_platform_guard(cursor):
        current = select_current_recovery_key_version(cursor)
        if current == material_version:
            stale = False

    # Raise here, after the checks, with a fixed code.
    if stale:
        raise LifecycleUnavailableError(UNAVAILABLE_RECOVERY_KEY)


def wait_for_response_floor(
    started: float,
    floor: timedelta,
    monotonic: Callable = time.monotonic,
    sleep: Callable = time.sleep,
) -> None:
    """Wait until at least `floor` has passed since `started`.

    Used after the database work of a request ended and every connection and
    every rate limit lease was given back, so waiting holds no resource. It
    makes the time of the answer independent of the work that was done.
    """
    elapsed = monotonic() - started
    remaining = floor.total_seconds() - elapsed
    if remaining > 0:
        sleep(remaining)
