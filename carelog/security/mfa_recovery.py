"""Recovery codes (SEC-25).

Recovery codes are a way to prove access to an account when the authenticator is
lost. They are NOT an ordinary second factor and they NEVER give a session:
redeeming a code gives only a RecoveryProof, a short lived, single use record
that a later account recovery phase can consume (consume_recovery_proof_once).
No part of this module calls the session service, and there is no email or SMS
path. The recovery and authentication level agreement is not decided yet, so the
proof stays a bounded token with no authority of its own: it does not log anyone
in, it does not skip the second factor of a login, and it does not create or
change an authenticator.

Codes
-----
Each code is an independent draw of 16 random bytes (128 bits) from the secure
random source, written as 22 Base64url characters. A set has at most
MAX_RECOVERY_CODE_COUNT codes (ten by default). The plaintext codes are returned
once, after the commit, and are never stored or logged. The database holds only
the full HMAC-SHA256 digest of each code under a key of its own (the digester),
bound to the purpose and to the user, so a digest of one user is useless for
another user and for any other purpose. The digester key is independent of every
other key. Since SEC-V1-04 it is the key of the approved key purpose
"recovery-code-digest": carelog.security.recovery_digest_key loads the wrapped
key at the start of the runtime and gives it to the digester, which only the
runtime holds. Without that key (no provisioned key, a failed unwrap, a
development or test provider in production) there is no digester and every
function here that needs one answers with LifecycleUnavailableError (503).

Generating a set after the activation needs a STEP-UP PROOF with the purpose
"recovery-codes" (regenerate_recovery_codes): the proof is consumed in the
transaction that writes the fences, inserts the new set and revokes every older
set, so a new set always invalidates the earlier one, and two concurrent
requests cannot leave two active sets (the compare-and-set sequence of the
sets). The older generate_recovery_codes, which only needs a fresh session, is
the legacy freshness path: no endpoint uses it (see the report of SEC-V1-04 P2).

Restricted recovery (design section 5.10). A person who lost the authenticator
redeems a code (redeem_recovery_code) and gets a RecoveryProof. The proof
enables ONE thing: the replacement of the authenticator.
begin_recovery_enrollment_with_proof validates the proof (read only) and starts
a pending authenticator. complete_recovery_enrollment checks the first code of
the new authenticator and, in ONE transaction of the "auth_state" role, writes
the fences, consumes the proof, records the TOTP step, revokes every earlier
authenticator, activates the new one, replaces the recovery set and appends a
generation (every session ends). It issues no session.

Redeeming (redeem_recovery_code) needs the challenge of the password step. The
attempt first passes the rate limiter (purpose "account_recovery", mandatory,
before anything is read). Then ONE transaction of the "auth" role consumes the
challenge, uses up the code (a unique marker per code, so a code works once
also for parallel requests and parallel instances) and stores the proof. The
challenge expiry and the proof times are judged on a clock read inside every
attempt of that transaction (SEC-V1-04D-R2C), and so are the proof expiry and
age when the proof is consumed. A wrong code rolls everything back and
consumes nothing. Every refusal is the same
outcome for a client. A restored backup cannot make a used code or a revoked set
work again if the restore procedure raises every account generation before
traffic opens (a challenge and a proof are bound to the generation).
"""

import base64
import hashlib
import hmac
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field
from datetime import datetime
from typing import NoReturn

from carelog.database.repositories.consume_mfa_challenge import consume_mfa_challenge
from carelog.database.repositories.consume_recovery_code import consume_recovery_code
from carelog.database.repositories.consume_recovery_proof import consume_recovery_proof
from carelog.database.repositories.insert_mfa_activation import insert_mfa_activation
from carelog.database.repositories.insert_mfa_authenticator_revocation import (
    insert_mfa_authenticator_revocation,
)
from carelog.database.repositories.insert_pending_totp_step import (
    insert_pending_totp_step,
)
from carelog.database.repositories.insert_recovery_code import insert_recovery_code
from carelog.database.repositories.insert_recovery_proof import insert_recovery_proof
from carelog.database.repositories.insert_recovery_set import insert_recovery_set
from carelog.database.repositories.revoke_older_recovery_sets import (
    revoke_older_recovery_sets,
)
from carelog.database.repositories.revoke_user_sessions import revoke_user_sessions
from carelog.database.repositories.select_active_mfa_authenticator_state import (
    select_active_mfa_authenticator_state,
)
from carelog.database.repositories.set_local_lock_timeout import (
    set_local_lock_timeout,
)
from carelog.database.repositories.validate_recovery_proof import (
    validate_recovery_proof,
)
from carelog.security.account_fences import FENCE_LOCK_TIMEOUT_MS
from carelog.security.account_fences import bump_security_fences
from carelog.security.lifecycle_policy import STEP_UP_PURPOSE_RECOVERY_CODES
from carelog.security.lifecycle_support import LifecycleUnavailableError
from carelog.security.lifecycle_support import UNAVAILABLE_RECOVERY_KEY
from carelog.security.lifecycle_support import append_generation
from carelog.security.lifecycle_support import require_current_recovery_key
from carelog.security.mfa_enrollment import EnrollmentStartOutcome
from carelog.security.mfa_enrollment import MAX_REVOKE_ACTIVE_AUTHENTICATORS
from carelog.security.mfa_enrollment import REASON_INVALID_CODE
from carelog.security.mfa_enrollment import _get_fresh_session_user
from carelog.security.mfa_enrollment import _issue_recovery_authorization
from carelog.security.mfa_enrollment import begin_recovery_enrollment
from carelog.security.mfa_enrollment import check_pending_code
from carelog.security.mfa_policy import CHALLENGE_LIFETIME
from carelog.security.mfa_policy import CHALLENGE_PURPOSE_MFA_LOGIN
from carelog.security.mfa_policy import MAX_RECOVERY_CODE_COUNT
from carelog.security.mfa_policy import RECOVERY_CODE_BYTE_LENGTH
from carelog.security.mfa_policy import RECOVERY_CODE_COUNT
from carelog.security.mfa_policy import RECOVERY_CODE_TEXT_LENGTH
from carelog.security.mfa_policy import RECOVERY_PROOF_LIFETIME
from carelog.security.mfa_service import _hash_challenge_token
from carelog.security.mfa_service import run_rate_limited
from carelog.security.password_authentication import PasswordAuthenticationResult
from carelog.security.rate_limit_policy import PURPOSE_ACCOUNT_RECOVERY
from carelog.security.rate_limit_policy import PURPOSE_MFA_VERIFY
from carelog.security.security_context import SecurityContext
from carelog.security.session_policy import DEVELOPMENT_POLICY
from carelog.security.session_policy import SessionPolicy
from carelog.security.session_policy import read_clock
from carelog.security.session_policy import system_clock
from carelog.security.session_policy import to_database_time
from carelog.security.session_service import MAX_SAFE_GENERATION
from carelog.security.session_service import _run_with_retries
from carelog.security.step_up import consume_step_up
from carelog.security.step_up import hash_step_up_token
from carelog.security.totp import get_step_bounds
from carelog.security.tokens import generate_token
from carelog.security.tokens import hash_token

MIN_DIGEST_KEY_BYTES = 32
DIGEST_LABEL = b"carelog-recovery-code-v1"
DIGEST_PURPOSE = b"recovery-code"
SEPARATOR = b"\x00"
USER_ID_BYTES = 8
CODE_ALPHABET = (
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "abcdefghijklmnopqrstuvwxyz"
    "0123456789"
    "-_"
)

# Internal reasons. They are not for a client.
REASON_CREATED = "created"
REASON_REDEEMED = "redeemed"
REASON_REFUSED = "refused"
REASON_STEP_UP_REQUIRED = "step_up_required"
GENERATE_REASONS = (REASON_CREATED, REASON_REFUSED, REASON_STEP_UP_REQUIRED)
REDEEM_REASONS = (REASON_REDEEMED, REASON_REFUSED)
# The completion of a restricted recovery (design section 5.10).
REASON_COMPLETED = "completed"
COMPLETE_REASONS = (REASON_COMPLETED, REASON_REFUSED, REASON_INVALID_CODE)

EXTERNAL_REDEEMED = "recovery_proof_issued"
EXTERNAL_NOT_REDEEMED = "not_issued"

KEY_ERROR = "invalid recovery digest key"
KEY_CHANGE_ERROR = "a recovery digester cannot be changed or copied"
ARGUMENT_ERROR = "invalid recovery argument"
RESULT_ERROR = "invalid recovery result"
PROOF_TOKEN_PURPOSE = "recovery-proof"


class RecoveryCodeDigester:
    """Keyed digests (HMAC-SHA256) of recovery codes.

    It holds the key and the material version of that key (the version of the
    row of recovery_digest_keys that the key was unwrapped from) and nothing
    else. A set of codes is stored with the version of the key that made its
    digests: a set is written only while this version is the current one of the
    database, and a code is redeemed only if its set has this version and it
    is still the current one. It cannot be changed, copied or pickled and it
    shows nothing in its repr.
    """

    __slots__ = ("_key", "_material_version")

    def __init__(self, *, key: bytes, material_version: int = 1) -> None:
        valid = True
        if type(key) is not bytes:
            valid = False
        elif len(key) < MIN_DIGEST_KEY_BYTES:
            valid = False
        elif key == bytes(len(key)):
            valid = False
        elif type(material_version) is not int:
            valid = False
        elif material_version < 1:
            valid = False

        # Raise here, outside of any except block.
        if not valid:
            raise ValueError(KEY_ERROR)
        object.__setattr__(self, "_key", key)
        object.__setattr__(self, "_material_version", material_version)

    @property
    def material_version(self) -> int:
        """The material version of the key that this digester holds."""
        return self._material_version

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(KEY_CHANGE_ERROR)

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(KEY_CHANGE_ERROR)

    def __reduce__(self) -> NoReturn:
        raise TypeError(KEY_CHANGE_ERROR)

    def __repr__(self) -> str:
        return "RecoveryCodeDigester(<hidden>)"

    def digest(self, user_id: int, code: str) -> bytes | None:
        """Return the 32 byte digest of a canonical code of one user.

        Returns None for text that is not a canonical recovery code.
        """
        if type(user_id) is not int:
            raise TypeError(ARGUMENT_ERROR)
        if user_id < 1:
            raise ValueError(ARGUMENT_ERROR)
        code_bytes = _decode_code(code)
        if code_bytes is None:
            return None

        message = DIGEST_LABEL + SEPARATOR + DIGEST_PURPOSE + SEPARATOR
        message += user_id.to_bytes(USER_ID_BYTES, "big") + SEPARATOR
        message += code_bytes
        return hmac.new(self._key, message, hashlib.sha256).digest()


@dataclass(frozen=True, slots=True)
class RecoveryCodeSet:
    """A new set of codes. The codes are shown once and are not in the repr."""

    codes: tuple = field(repr=False)


@dataclass(frozen=True, slots=True)
class RecoveryCodeSetOutcome:
    """The answer of generate_recovery_codes: a set or a refusal."""

    reason: str
    code_set: RecoveryCodeSet | None

    def __post_init__(self) -> None:
        valid = True
        if self.reason not in GENERATE_REASONS:
            valid = False
        elif self.reason == REASON_CREATED:
            if type(self.code_set) is not RecoveryCodeSet:
                valid = False
        elif self.code_set is not None:
            valid = False

        if not valid:
            raise ValueError(RESULT_ERROR)


@dataclass(frozen=True, slots=True)
class RecoveryCompletionOutcome:
    """The answer of complete_recovery_enrollment: new codes or a refusal.

    The codes are the first set of the replaced authenticator. They are not in
    the repr, and there is never a session.
    """

    reason: str
    code_set: RecoveryCodeSet | None

    def __post_init__(self) -> None:
        valid = True
        if self.reason not in COMPLETE_REASONS:
            valid = False
        elif self.reason == REASON_COMPLETED:
            if type(self.code_set) is not RecoveryCodeSet:
                valid = False
        elif self.code_set is not None:
            valid = False

        if not valid:
            raise ValueError(RESULT_ERROR)


@dataclass(frozen=True, slots=True)
class RecoveryProof:
    """The proof of a used recovery code. It is NOT a session.

    The token is the only copy and is not in the repr. It authorizes nothing by
    itself: a later account recovery phase consumes it once.
    """

    token: str = field(repr=False)
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class RecoveryRedemptionOutcome:
    """The answer of redeem_recovery_code: a proof or one uniform refusal."""

    reason: str
    proof: RecoveryProof | None

    def __post_init__(self) -> None:
        valid = True
        if self.reason not in REDEEM_REASONS:
            valid = False
        elif self.reason == REASON_REDEEMED:
            if type(self.proof) is not RecoveryProof:
                valid = False
        elif self.proof is not None:
            valid = False

        if not valid:
            raise ValueError(RESULT_ERROR)

    @property
    def external_code(self) -> str:
        if self.proof is not None:
            return EXTERNAL_REDEEMED
        return EXTERNAL_NOT_REDEEMED


def generate_recovery_codes(
    session_token: object,
    auth_connect: Callable,
    state_connect: Callable,
    digester: object,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
    count: int = RECOVERY_CODE_COUNT,
) -> RecoveryCodeSetOutcome:
    """Create a new set of recovery codes and revoke the earlier sets.

    It needs a fresh, strong session; the user comes from that session.
    state_connect opens a connection of the "auth_state" capability: since
    SEC-V1-04 the recovery sets are written there, together with the account
    fence (the "mfa" capability keeps the seed envelopes only). The plaintext
    codes are in the answer only after the commit succeeded. An unknown commit
    result raises SessionCommitUnknownError: the codes were never shown, so
    the user generates a new set.
    """
    _check_policy(policy)
    read_clock(clock)
    if type(digester) is not RecoveryCodeDigester:
        raise TypeError(ARGUMENT_ERROR)
    valid_count = True
    if type(count) is not int:
        valid_count = False
    elif count < 1:
        valid_count = False
    elif count > MAX_RECOVERY_CODE_COUNT:
        valid_count = False
    if not valid_count:
        raise ValueError(ARGUMENT_ERROR)

    session_user = _get_fresh_session_user(session_token, auth_connect, policy, clock)
    if session_user is None:
        return RecoveryCodeSetOutcome(REASON_STEP_UP_REQUIRED, None)
    user_id = session_user[0]

    codes, digests = new_recovery_code_batch(user_id, digester, count)
    material_version = digester.material_version

    def work(cursor: object) -> tuple:
        # The platform guard and the key version first: a rotation of the key
        # waits for this transaction, or this one refuses (503). Then the
        # fences (SEC-18 and SEC-V1-04): a recovery set is a change of the
        # security state of the account. A missing account fence row fails
        # closed: nothing is written.
        require_current_recovery_key(cursor, material_version)
        if not bump_security_fences(cursor, user_id):
            return (REASON_REFUSED, False)
        created = insert_recovery_set(cursor, user_id, count, material_version)
        if created is None:
            return (REASON_REFUSED, False)
        set_id = created[0]
        for digest in digests:
            insert_recovery_code(cursor, set_id, user_id, digest)
        revoke_older_recovery_sets(cursor, user_id, set_id)
        return (REASON_CREATED, True)

    reason = _run_with_retries(state_connect, work, policy.max_issue_attempts)
    if reason != REASON_CREATED:
        return RecoveryCodeSetOutcome(REASON_REFUSED, None)
    return RecoveryCodeSetOutcome(REASON_CREATED, RecoveryCodeSet(tuple(codes)))


def new_recovery_code_batch(user_id: int, digester: object, count: int) -> tuple:
    """Return (codes, digests) of a new set of recovery codes for one user.

    The codes are independent random draws. The digests are the keyed digests
    that the database stores. The caller shows the codes only after the commit
    of the transaction that stores the digests. A missing digester (no key was
    unwrapped) raises LifecycleUnavailableError: there is no fallback key.
    """
    if digester is None:
        raise LifecycleUnavailableError(UNAVAILABLE_RECOVERY_KEY)
    if type(digester) is not RecoveryCodeDigester:
        raise TypeError(ARGUMENT_ERROR)
    valid_count = True
    if type(count) is not int:
        valid_count = False
    elif count < 1:
        valid_count = False
    elif count > MAX_RECOVERY_CODE_COUNT:
        valid_count = False
    if not valid_count:
        raise ValueError(ARGUMENT_ERROR)

    codes = []
    digests = []
    while len(codes) < count:
        code = _generate_code()
        digest = digester.digest(user_id, code)
        # A duplicate has a probability of about 2**-120 and is skipped.
        if digest in digests:
            continue
        codes.append(code)
        digests.append(digest)
    return (codes, digests)


def regenerate_recovery_codes(
    context: object,
    step_up_token: object,
    state_connect: Callable,
    digester: object,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
    count: int = RECOVERY_CODE_COUNT,
) -> RecoveryCodeSetOutcome:
    """Create a new set of recovery codes with a step-up proof (SEC-V1-04).

    context is the SecurityContext of the request. The proof (purpose
    "recovery-codes", bound to this session) is consumed in the transaction of
    the "auth_state" capability, after the fences were written and before the
    new set is inserted and every older set is revoked (design section 5.11).
    A used, expired or foreign proof gives REASON_STEP_UP_REQUIRED and nothing is
    written. The plaintext codes are in the answer only after the commit
    succeeded. An unknown commit result raises SessionCommitUnknownError: the
    codes were never shown, so the person generates a new set.
    """
    _check_policy(policy)
    read_clock(clock)
    if type(context) is not SecurityContext:
        raise TypeError(ARGUMENT_ERROR)

    # A malformed proof needs no work.
    digest = hash_step_up_token(step_up_token)
    if digest is None:
        return RecoveryCodeSetOutcome(REASON_STEP_UP_REQUIRED, None)

    user_id = context.user_id
    codes, digests = new_recovery_code_batch(user_id, digester, count)
    material_version = digester.material_version

    def work(cursor: object) -> tuple:
        # The platform guard and the key version first (a stale key is a 503
        # and the proof stays unused), then the fences (SEC-18 and
        # SEC-V1-04). A missing account fence row fails closed: nothing is
        # written.
        require_current_recovery_key(cursor, material_version)
        if not bump_security_fences(cursor, user_id):
            return (REASON_REFUSED, False)
        if not consume_step_up(cursor, digest, STEP_UP_PURPOSE_RECOVERY_CODES, context):
            return (REASON_STEP_UP_REQUIRED, False)
        created = insert_recovery_set(cursor, user_id, count, material_version)
        if created is None:
            return (REASON_REFUSED, False)
        set_id = created[0]
        for code_digest in digests:
            insert_recovery_code(cursor, set_id, user_id, code_digest)
        revoke_older_recovery_sets(cursor, user_id, set_id)
        return (REASON_CREATED, True)

    reason = _run_with_retries(state_connect, work, policy.max_issue_attempts)
    if reason == REASON_STEP_UP_REQUIRED:
        return RecoveryCodeSetOutcome(REASON_STEP_UP_REQUIRED, None)
    if reason != REASON_CREATED:
        return RecoveryCodeSetOutcome(REASON_REFUSED, None)
    return RecoveryCodeSetOutcome(REASON_CREATED, RecoveryCodeSet(tuple(codes)))


def begin_recovery_enrollment_with_proof(
    proof_token: object,
    auth_connect: Callable,
    mfa_connect: Callable,
    key_provider: object,
    scope_id: bytes,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
) -> EnrollmentStartOutcome:
    """Start the replacement authenticator of a valid recovery proof.

    The proof is only VALIDATED here (unexpired, unconsumed, generation
    unchanged, identity active), with a read of the "auth" capability: it is
    consumed when the replacement is completed. The user comes from the proof,
    never from the request. An unusable proof gives REASON_STEP_UP_REQUIRED and
    nothing is stored.
    """
    _check_policy(policy)
    now = read_clock(clock)

    digest = _hash_proof_token(proof_token)
    if digest is None:
        return EnrollmentStartOutcome(REASON_STEP_UP_REQUIRED, None)

    user_id = _read_proof_user(digest, auth_connect, policy, now)
    if user_id is None:
        return EnrollmentStartOutcome(REASON_STEP_UP_REQUIRED, None)

    authorization = _issue_recovery_authorization(user_id)
    return begin_recovery_enrollment(
        authorization, mfa_connect, key_provider, scope_id, policy, clock
    )


def complete_recovery_enrollment(
    proof_token: object,
    authenticator_id: object,
    code: object,
    source: object,
    limiter: object,
    auth_connect: Callable,
    state_connect: Callable,
    mfa_connect: Callable,
    key_provider: object,
    scope_id: bytes,
    digester: object,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
    count: int = RECOVERY_CODE_COUNT,
) -> RecoveryCompletionOutcome:
    """Replace the lost authenticator and the recovery codes (section 5.10).

    The user comes from the recovery proof. The attempt passes the rate limiter
    ("mfa_verify") first. A wrong code or a refused step rolls everything back
    and consumes nothing: the proof stays usable until it ends. No session is
    issued. The new codes are in the answer only after the commit succeeded.
    A missing digester raises LifecycleUnavailableError before anything is
    consumed.
    """
    _check_policy(policy)
    now = read_clock(clock)
    if type(authenticator_id) is not int:
        raise TypeError(ARGUMENT_ERROR)
    if authenticator_id < 1:
        raise TypeError(ARGUMENT_ERROR)
    if digester is None:
        raise LifecycleUnavailableError(UNAVAILABLE_RECOVERY_KEY)

    digest = _hash_proof_token(proof_token)
    if digest is None:
        return RecoveryCompletionOutcome(REASON_REFUSED, None)
    user_id = _read_proof_user(digest, auth_connect, policy, now)
    if user_id is None:
        return RecoveryCompletionOutcome(REASON_REFUSED, None)

    def operation() -> RecoveryCompletionOutcome:
        return _complete_recovery(
            digest,
            user_id,
            authenticator_id,
            code,
            state_connect,
            mfa_connect,
            key_provider,
            scope_id,
            digester,
            policy,
            clock,
            count,
        )

    return run_rate_limited(limiter, PURPOSE_MFA_VERIFY, user_id, source, operation)


def redeem_recovery_code(
    result: object,
    challenge_token: object,
    code: object,
    source: object,
    limiter: object,
    auth_connect: Callable,
    digester: object,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
) -> RecoveryRedemptionOutcome:
    """Use a recovery code once and return a bounded proof, never a session.

    result must be the PasswordAuthenticationResult of SEC-16 for the same
    challenge. The limiter must be the one of the purpose "account_recovery".
    """
    _check_policy(policy)
    read_clock(clock)
    if type(result) is not PasswordAuthenticationResult:
        raise TypeError(ARGUMENT_ERROR)
    if type(digester) is not RecoveryCodeDigester:
        raise TypeError(ARGUMENT_ERROR)

    # A challenge or a code that is not well formed needs no budget and no work.
    challenge_digest = _hash_challenge_token(challenge_token)
    if challenge_digest is None:
        return RecoveryRedemptionOutcome(REASON_REFUSED, None)
    code_digest = digester.digest(result.user_id, code)
    if code_digest is None:
        return RecoveryRedemptionOutcome(REASON_REFUSED, None)
    if result.auth_generation < 1:
        return RecoveryRedemptionOutcome(REASON_REFUSED, None)
    if result.auth_generation >= MAX_SAFE_GENERATION:
        return RecoveryRedemptionOutcome(REASON_REFUSED, None)

    def operation() -> RecoveryRedemptionOutcome:
        return _redeem(
            result,
            challenge_digest,
            code_digest,
            digester.material_version,
            auth_connect,
            policy,
            clock,
        )

    return run_rate_limited(
        limiter, PURPOSE_ACCOUNT_RECOVERY, result.user_id, source, operation
    )


def consume_recovery_proof_once(
    proof_token: object,
    user_id: object,
    auth_connect: Callable,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
) -> bool:
    """Consume a recovery proof once. For the account recovery phase.

    Returns True only for the one call that consumed an unexpired proof of this
    user, whose account generation has not changed since. Every other case is
    False. The proof gives no session by itself. The proof expiry and age are
    judged on a clock read inside every attempt of the transaction.
    """
    _check_policy(policy)
    # A broken clock refuses before any work.
    read_clock(clock)
    if type(user_id) is not int:
        raise TypeError(ARGUMENT_ERROR)
    if user_id < 1:
        raise ValueError(ARGUMENT_ERROR)

    digest = None
    try:
        digest = hash_token(proof_token, purpose=PROOF_TOKEN_PURPOSE)
    except (TypeError, ValueError):
        digest = None
    if digest is None:
        return False

    max_age_seconds = int(RECOVERY_PROOF_LIFETIME.total_seconds())

    def work(cursor: object) -> tuple:
        # Bounded wait (SEC-V1-04D-R4B): 55P03 -> rollback -> generic 503,
        # never retried.
        set_local_lock_timeout(cursor, FENCE_LOCK_TIMEOUT_MS)

        # The time of this attempt (SEC-V1-04D-R2C): read after the connect
        # and again for every retry, never before the transaction.
        now = read_clock(clock)
        consumed = consume_recovery_proof(
            cursor, digest, user_id, to_database_time(now), max_age_seconds
        )
        return (consumed is not None, True)

    return _run_with_retries(auth_connect, work, policy.max_issue_attempts)


def _redeem(
    result: PasswordAuthenticationResult,
    challenge_digest: bytes,
    code_digest: bytes,
    material_version: int,
    auth_connect: Callable,
    policy: SessionPolicy,
    clock: Callable,
) -> RecoveryRedemptionOutcome:
    """Run after the rate limiter allowed the attempt.

    The challenge expiry and the times of the proof come from a clock read
    inside every attempt of the transaction; the proof carries the expiry of
    the attempt that committed.
    """
    # A broken clock refuses before any work.
    read_clock(clock)
    # The token and the proof expiry of the attempt that ran last. The runner
    # returns the result of that attempt, so they belong to it.
    context = {"token": None, "expires_at": None}

    def work(cursor: object) -> tuple:
        # Bounded wait (SEC-V1-04D-R4B): 55P03 -> rollback -> generic 503,
        # never retried.
        set_local_lock_timeout(cursor, FENCE_LOCK_TIMEOUT_MS)

        # The time of this attempt (SEC-V1-04D-R2C): read after the connect
        # and again for every retry, never before the transaction.
        now = read_clock(clock)
        expires_at = now + RECOVERY_PROOF_LIFETIME
        database_now = to_database_time(now)
        context["expires_at"] = expires_at

        consumed = consume_mfa_challenge(
            cursor,
            challenge_digest,
            CHALLENGE_PURPOSE_MFA_LOGIN,
            result.user_id,
            result.credential_id,
            result.credential_version,
            result.auth_generation,
            database_now,
            int(CHALLENGE_LIFETIME.total_seconds()),
        )
        if consumed is None:
            return (REASON_REFUSED, False)

        # Only a code of a set that was made with the current key counts.
        used = consume_recovery_code(
            cursor, code_digest, result.user_id, material_version
        )
        if used is None:
            return (REASON_REFUSED, False)

        # A new token for every attempt. Only the digest goes to the database.
        token = generate_token()
        proof_digest = hash_token(token, purpose=PROOF_TOKEN_PURPOSE)
        context["token"] = token
        stored = insert_recovery_proof(
            cursor,
            result.user_id,
            proof_digest,
            result.credential_id,
            result.credential_version,
            result.auth_generation,
            database_now,
            to_database_time(expires_at),
        )
        if stored is None:
            return (REASON_REFUSED, False)
        return (REASON_REDEEMED, True)

    succeeded = False
    try:
        reason = _run_with_retries(auth_connect, work, policy.max_issue_attempts)
        succeeded = True
    finally:
        if not succeeded:
            # No token stays in the frame of a traceback after a failure.
            context["token"] = None

    if reason != REASON_REDEEMED:
        context["token"] = None
        return RecoveryRedemptionOutcome(REASON_REFUSED, None)
    proof = RecoveryProof(token=context["token"], expires_at=context["expires_at"])
    return RecoveryRedemptionOutcome(REASON_REDEEMED, proof)


def _hash_proof_token(proof_token: object) -> bytes | None:
    """Return the digest of a well formed recovery proof token, or None."""
    digest = None
    try:
        digest = hash_token(proof_token, purpose=PROOF_TOKEN_PURPOSE)
    except (TypeError, ValueError):
        digest = None
    return digest


def _read_proof_user(
    digest: bytes, auth_connect: Callable, policy: SessionPolicy, now: datetime
) -> int | None:
    """Return the user of a usable recovery proof, or None. Read only."""
    max_age_seconds = int(RECOVERY_PROOF_LIFETIME.total_seconds())
    database_now = to_database_time(now)

    def work(cursor: object) -> tuple:
        user_id = validate_recovery_proof(cursor, digest, database_now, max_age_seconds)
        return (user_id, False)

    return _run_with_retries(auth_connect, work, policy.max_issue_attempts)


def _complete_recovery(
    proof_digest: bytes,
    user_id: int,
    authenticator_id: int,
    code: object,
    state_connect: Callable,
    mfa_connect: Callable,
    key_provider: object,
    scope_id: bytes,
    digester: object,
    policy: SessionPolicy,
    clock: Callable,
    count: int,
) -> RecoveryCompletionOutcome:
    """Run after the rate limiter allowed the attempt."""
    failure, step = check_pending_code(
        user_id, authenticator_id, code, mfa_connect, key_provider, scope_id, policy, clock
    )
    if failure == REASON_INVALID_CODE:
        return RecoveryCompletionOutcome(REASON_INVALID_CODE, None)
    if failure is not None:
        return RecoveryCompletionOutcome(REASON_REFUSED, None)

    codes, digests = new_recovery_code_batch(user_id, digester, count)
    material_version = digester.material_version

    # A broken clock refuses before any work.
    read_clock(clock)
    max_age_seconds = int(RECOVERY_PROOF_LIFETIME.total_seconds())

    def work(cursor: object) -> tuple:
        # 0. The platform guard and the key version: a rotation of the key
        # waits for this transaction, or this one refuses with a 503 before it
        # consumes anything.
        require_current_recovery_key(cursor, material_version)
        # 1. The fences first (SEC-18 and SEC-V1-04). A missing account fence
        # row fails closed: nothing is written.
        if not bump_security_fences(cursor, user_id):
            return (REASON_REFUSED, False)
        # The proof age, the TOTP window and the activation are judged on a
        # clock read after the guard and the fences (SEC-V1-04D-R2B); every
        # retry reads the clock again.
        now = read_clock(clock)
        database_now = to_database_time(now)
        lowest_step, highest_step = get_step_bounds(now)
        # 2. The proof, once.
        consumed = consume_recovery_proof(
            cursor, proof_digest, user_id, database_now, max_age_seconds
        )
        if consumed is None:
            return (REASON_REFUSED, False)
        # 3. The confirming TOTP step of the new authenticator.
        recorded = insert_pending_totp_step(
            cursor,
            authenticator_id,
            user_id,
            step,
            lowest_step,
            highest_step,
            database_now,
        )
        if recorded is None:
            return (REASON_INVALID_CODE, False)
        # 4. Every active authenticator is revoked, in this transaction only.
        attempt = 0
        while attempt < MAX_REVOKE_ACTIVE_AUTHENTICATORS:
            attempt += 1
            active = select_active_mfa_authenticator_state(cursor, user_id)
            if active is None:
                break
            revoked = insert_mfa_authenticator_revocation(cursor, active["id"], user_id)
            if revoked is None:
                return (REASON_REFUSED, False)
        # 5. The new one is activated (refused while another is still active).
        activated = insert_mfa_activation(cursor, authenticator_id, user_id, database_now)
        if activated is None:
            return (REASON_REFUSED, False)
        # 6. The new set of codes replaces every older set.
        created = insert_recovery_set(cursor, user_id, count, material_version)
        if created is None:
            return (REASON_REFUSED, False)
        set_id = created[0]
        for code_digest in digests:
            insert_recovery_code(cursor, set_id, user_id, code_digest)
        revoke_older_recovery_sets(cursor, user_id, set_id)
        # 7. A new generation and the revocation of every session.
        if append_generation(cursor, user_id) is None:
            return (REASON_REFUSED, False)
        revoke_user_sessions(cursor, user_id)
        return (REASON_COMPLETED, True)

    reason = _run_with_retries(state_connect, work, policy.max_issue_attempts)
    if reason == REASON_INVALID_CODE:
        return RecoveryCompletionOutcome(REASON_INVALID_CODE, None)
    if reason != REASON_COMPLETED:
        return RecoveryCompletionOutcome(REASON_REFUSED, None)
    return RecoveryCompletionOutcome(REASON_COMPLETED, RecoveryCodeSet(tuple(codes)))


def _generate_code() -> str:
    """Return a new recovery code: 16 random bytes as 22 Base64url characters."""
    random_bytes = secrets.token_bytes(RECOVERY_CODE_BYTE_LENGTH)
    # Zero bytes only means that the random source is broken.
    if random_bytes == bytes(RECOVERY_CODE_BYTE_LENGTH):
        raise ValueError(ARGUMENT_ERROR)
    return _encode_code(random_bytes)


def _encode_code(code_bytes: bytes) -> str:
    padded = base64.urlsafe_b64encode(code_bytes)
    return padded.rstrip(b"=").decode("ascii")


def _decode_code(code: object) -> bytes | None:
    """Return the 16 bytes of a canonical code, or None."""
    if type(code) is not str:
        return None
    if len(code) != RECOVERY_CODE_TEXT_LENGTH:
        return None
    for character in code:
        if character not in CODE_ALPHABET:
            return None

    decoded = None
    try:
        decoded = base64.b64decode(code + "==", altchars=b"-_", validate=True)
    except ValueError:
        decoded = None
    if decoded is None:
        return None
    if len(decoded) != RECOVERY_CODE_BYTE_LENGTH:
        return None
    # The last character has unused bits. Only the text that the encoder
    # produces is accepted.
    if _encode_code(decoded) != code:
        return None
    return decoded


def _check_policy(policy: object) -> None:
    if type(policy) is not SessionPolicy:
        raise ValueError(ARGUMENT_ERROR)
