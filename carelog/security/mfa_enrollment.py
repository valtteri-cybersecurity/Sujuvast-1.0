"""Enrollment and lifecycle of TOTP authenticators (SEC-25).

API independent and stateless, like carelog.security.mfa_service. A seed is made
here, sealed with the envelope encryption (mfa_seed_protection) and stored by the
"mfa" role as a PENDING authenticator. It authenticates nobody until a correct
code activates it, and it ends by itself after ENROLLMENT_LIFETIME.

Who may enroll
--------------
- REPLACING an authenticator of an account that has one needs, since SEC-V1-04,
  a STEP-UP PROOF with the purpose "mfa-change" (carelog.security.step_up): the
  password AND a current TOTP code, checked again in one request, bound to the
  session. begin_replacement_with_step_up only VALIDATES the proof (read only);
  confirm_replacement_with_step_up CONSUMES it in the transaction that revokes
  the old authenticator and activates the new one. A password alone never
  replaces an active authenticator. The older functions that take only a fresh
  session token (begin_enrollment_with_session and a session token in
  confirm_enrollment) are the legacy freshness path: no endpoint uses them and
  the API must use the step-up functions only (open item, see the report of
  SEC-V1-04 P2).
- The FIRST authenticator of an account needs a TrustedActivationAuthorization,
  whose constructor needs a key that is private to this module. Only the
  account activation service (carelog.security.account_activation) makes one,
  through the module private factory below, and only for the account of a
  validated activation process; a static test allows no other caller. The key
  only separates data from trusted code inside one process (see
  session_service); the database re-checks everything when the enrollment is
  completed. An activation authorization can never replace an active
  authenticator.
- A TrustedRecoveryAuthorization (made only by carelog.security.mfa_recovery for
  the account of a valid, unused recovery proof) starts the replacement of the
  authenticator of an account that lost it (design section 5.10). Its
  completion revokes every earlier authenticator in one transaction.

There is NO administrator path: no function lets an administrator, a business
role or a support process read a seed, skip the second factor or enroll for
another user. The seed is returned once, to the caller of begin_*: it is in the
provisioning URI (for the QR code) and as text, both only in memory of that
answer and never in logs, errors, a cache or the database in plain form.

Activation (confirm_enrollment) first passes the rate limiter (purpose
"mfa_verify"), then opens the pending seed and compares the code. In ONE
transaction of the "auth_state" role it records the confirming TOTP time step, revokes
the replaced authenticator if there is one, activates the new one and raises the
account generation (for a replacement), so every older session ends in the same
commit. If any step is refused, nothing remains. Two concurrent activations for
one user cannot both succeed (the compare-and-set sequence of the activations).

A revocation (revoke_authenticator) adds a marker row, which can never be undone,
and raises the generation in the same transaction. It REFUSES the last active
authenticator of an active identity (design G9): an account is never left
without an authenticator. Replacing is the only way to remove one.
"""

import secrets
from base64 import b32encode
from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field
from datetime import datetime

from carelog.database.repositories.advance_auth_generation import (
    advance_auth_generation,
)
from carelog.database.repositories.consume_step_up_proof import consume_step_up_proof
from carelog.database.repositories.insert_mfa_activation import insert_mfa_activation
from carelog.database.repositories.insert_mfa_authenticator import (
    insert_mfa_authenticator,
)
from carelog.database.repositories.insert_mfa_authenticator_revocation import (
    insert_mfa_authenticator_revocation,
)
from carelog.database.repositories.insert_pending_totp_step import (
    insert_pending_totp_step,
)
from carelog.database.repositories.select_account_auth_state import (
    select_account_auth_state,
)
from carelog.database.repositories.select_active_mfa_authenticator_state import (
    select_active_mfa_authenticator_state,
)
from carelog.database.repositories.select_pending_mfa_authenticator_secret import (
    select_pending_mfa_authenticator_secret,
)
from carelog.database.repositories.set_local_lock_timeout import (
    set_local_lock_timeout,
)
from carelog.security.account_fences import FENCE_LOCK_TIMEOUT_MS
from carelog.security.account_fences import bump_security_fences
from carelog.security.errors import EncryptedDataError
from carelog.security.errors import KeyUnavailableError
from carelog.security.key_management import RuntimeKeyProvider
from carelog.security.lifecycle_policy import STEP_UP_PURPOSE_MFA_CHANGE
from carelog.security.mfa_policy import AUTHENTICATOR_ID_LIMIT
from carelog.security.mfa_policy import ENROLLMENT_LIFETIME
from carelog.security.mfa_policy import MAX_ID_ATTEMPTS
from carelog.security.mfa_policy import MAX_PENDING_ENROLLMENTS
from carelog.security.mfa_policy import STEP_UP_FRESHNESS
from carelog.security.mfa_seed_protection import open_totp_seed
from carelog.security.mfa_seed_protection import seal_totp_seed
from carelog.security.mfa_service import MfaUnavailableError
from carelog.security.mfa_service import UNAVAILABLE_KEY_SERVICE
from carelog.security.mfa_service import run_rate_limited
from carelog.security.rate_limit_policy import PURPOSE_MFA_VERIFY
from carelog.security.security_context import SecurityContext
from carelog.security.session_policy import ASSURANCE_AAL2
from carelog.security.session_policy import DEVELOPMENT_POLICY
from carelog.security.session_policy import SessionPolicy
from carelog.security.session_policy import read_clock
from carelog.security.session_policy import system_clock
from carelog.security.session_policy import to_database_time
from carelog.security.session_service import MAX_SAFE_GENERATION
from carelog.security.session_service import _run_with_retries
from carelog.security.session_service import validate_session
from carelog.security.step_up import hash_step_up_token
from carelog.security.step_up import validate_step_up
from carelog.security.totp import build_provisioning_uri
from carelog.security.totp import find_matching_step
from carelog.security.totp import generate_totp_secret
from carelog.security.totp import get_step_bounds

# The keys that only this module has. They make a TrustedActivationAuthorization
# and a TrustedRecoveryAuthorization hard to build from data. Only the module
# private factories below use them (see the module text), and a static test
# allows exactly one caller of each factory.
_ACTIVATION_KEY = object()
_RECOVERY_KEY = object()

# Internal reasons. They are not for a client.
REASON_STARTED = "started"
REASON_ACTIVATED = "activated"
REASON_REVOKED = "revoked"
REASON_REFUSED = "refused"
REASON_INVALID_CODE = "invalid_code"
REASON_STEP_UP_REQUIRED = "step_up_required"
REASON_ALREADY_ACTIVE = "already_active"
START_REASONS = (
    REASON_STARTED,
    REASON_REFUSED,
    REASON_STEP_UP_REQUIRED,
    REASON_ALREADY_ACTIVE,
)
LIFECYCLE_REASONS = (
    REASON_ACTIVATED,
    REASON_REVOKED,
    REASON_REFUSED,
    REASON_INVALID_CODE,
    REASON_STEP_UP_REQUIRED,
)

ARGUMENT_ERROR = "invalid MFA enrollment argument"
RESULT_ERROR = "invalid MFA enrollment result"
AUTHORIZATION_ERROR = "invalid activation authorization"
AUTHORIZATION_CHANGE_ERROR = "an activation authorization cannot be changed or copied"
RECOVERY_AUTHORIZATION_ERROR = "invalid recovery authorization"
RECOVERY_AUTHORIZATION_CHANGE_ERROR = (
    "a recovery authorization cannot be changed or copied"
)
MAX_REVOKE_ACTIVE_AUTHENTICATORS = 5
ISSUER_NAME = "CareLog"
ACCOUNT_LABEL_PREFIX = "carelog-"


class TrustedActivationAuthorization:
    """The right to start the FIRST authenticator of one account.

    Only trusted code can make it: the account activation service, through
    _issue_activation_authorization, for the account of a validated activation
    process (see the module text).
    """

    __slots__ = ("_user_id",)

    def __init__(self, key: object, user_id: int) -> None:
        valid = True
        if key is not _ACTIVATION_KEY:
            valid = False
        elif type(user_id) is not int:
            valid = False
        elif user_id < 1:
            valid = False

        # Raise here, outside of any except block.
        if not valid:
            raise ValueError(AUTHORIZATION_ERROR)
        object.__setattr__(self, "_user_id", user_id)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError(AUTHORIZATION_CHANGE_ERROR)

    def __delattr__(self, name: str) -> None:
        raise AttributeError(AUTHORIZATION_CHANGE_ERROR)

    def __reduce__(self) -> tuple:
        raise TypeError(AUTHORIZATION_CHANGE_ERROR)

    def __repr__(self) -> str:
        return "TrustedActivationAuthorization(<hidden>)"

    @property
    def user_id(self) -> int:
        return self._user_id


class TrustedRecoveryAuthorization:
    """The right to start a REPLACEMENT authenticator after a recovery proof.

    Only carelog.security.mfa_recovery makes it, through
    _issue_recovery_authorization, for the account of a valid, unused recovery
    proof. It is not proof by itself: the completion consumes the proof.
    """

    __slots__ = ("_user_id",)

    def __init__(self, key: object, user_id: int) -> None:
        valid = True
        if key is not _RECOVERY_KEY:
            valid = False
        elif type(user_id) is not int:
            valid = False
        elif user_id < 1:
            valid = False

        # Raise here, outside of any except block.
        if not valid:
            raise ValueError(RECOVERY_AUTHORIZATION_ERROR)
        object.__setattr__(self, "_user_id", user_id)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError(RECOVERY_AUTHORIZATION_CHANGE_ERROR)

    def __delattr__(self, name: str) -> None:
        raise AttributeError(RECOVERY_AUTHORIZATION_CHANGE_ERROR)

    def __reduce__(self) -> tuple:
        raise TypeError(RECOVERY_AUTHORIZATION_CHANGE_ERROR)

    def __repr__(self) -> str:
        return "TrustedRecoveryAuthorization(<hidden>)"

    @property
    def user_id(self) -> int:
        return self._user_id


def _issue_activation_authorization(user_id: int) -> TrustedActivationAuthorization:
    # Module private factory. Only carelog/security/account_activation.py may
    # call it (static test), after it validated an activation process.
    return TrustedActivationAuthorization(_ACTIVATION_KEY, user_id)


def _issue_recovery_authorization(user_id: int) -> TrustedRecoveryAuthorization:
    # Module private factory. Only carelog/security/mfa_recovery.py may call
    # it (static test), after it validated a recovery proof.
    return TrustedRecoveryAuthorization(_RECOVERY_KEY, user_id)


@dataclass(frozen=True, slots=True)
class PendingEnrollment:
    """A new pending authenticator. The seed is shown once.

    The provisioning URI and the text of the seed are the only copies. They are
    not in the repr, and they are never stored in plain form.
    """

    authenticator_id: int
    expires_at: datetime
    provisioning_uri: str = field(repr=False)
    seed_text: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class EnrollmentStartOutcome:
    """The answer of begin_*: a pending enrollment or a refusal."""

    reason: str
    pending: PendingEnrollment | None

    def __post_init__(self) -> None:
        valid = True
        if self.reason not in START_REASONS:
            valid = False
        elif self.reason == REASON_STARTED:
            if type(self.pending) is not PendingEnrollment:
                valid = False
        elif self.pending is not None:
            valid = False

        if not valid:
            raise ValueError(RESULT_ERROR)


@dataclass(frozen=True, slots=True)
class LifecycleOutcome:
    """The answer of an activation or a revocation."""

    reason: str

    def __post_init__(self) -> None:
        if self.reason not in LIFECYCLE_REASONS:
            raise ValueError(RESULT_ERROR)

    @property
    def succeeded(self) -> bool:
        return self.reason == REASON_ACTIVATED or self.reason == REASON_REVOKED


def begin_enrollment_with_session(
    session_token: object,
    auth_connect: Callable,
    mfa_connect: Callable,
    key_provider: RuntimeKeyProvider,
    scope_id: bytes,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
) -> EnrollmentStartOutcome:
    """Start a new authenticator for the owner of a fresh, strong session.

    The user id comes from the validated session, never from the caller. A
    session that is missing, invalid, too weak or not fresh gives
    REASON_STEP_UP_REQUIRED and nothing is stored.
    """
    _check_policy(policy)
    session_user = _get_fresh_session_user(session_token, auth_connect, policy, clock)
    if session_user is None:
        return EnrollmentStartOutcome(REASON_STEP_UP_REQUIRED, None)
    return _create_pending(
        session_user[0], mfa_connect, key_provider, scope_id, policy, clock
    )


def begin_first_enrollment(
    authorization: object,
    auth_connect: Callable,
    mfa_connect: Callable,
    key_provider: RuntimeKeyProvider,
    scope_id: bytes,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
) -> EnrollmentStartOutcome:
    """Start the FIRST authenticator of an account (blocked in public use).

    It needs a TrustedActivationAuthorization (see the module text) and it is
    refused for an account that already has an active authenticator.
    """
    _check_policy(policy)
    read_clock(clock)
    if type(authorization) is not TrustedActivationAuthorization:
        return EnrollmentStartOutcome(REASON_STEP_UP_REQUIRED, None)

    user_id = authorization.user_id

    def work(cursor: object) -> tuple:
        return (select_active_mfa_authenticator_state(cursor, user_id), False)

    active = _run_with_retries(auth_connect, work, policy.max_issue_attempts)
    if active is not None:
        return EnrollmentStartOutcome(REASON_ALREADY_ACTIVE, None)
    return _create_pending(user_id, mfa_connect, key_provider, scope_id, policy, clock)


def begin_recovery_enrollment(
    authorization: object,
    mfa_connect: Callable,
    key_provider: RuntimeKeyProvider,
    scope_id: bytes,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
) -> EnrollmentStartOutcome:
    """Start the replacement authenticator of an account that lost its own.

    It needs a TrustedRecoveryAuthorization (see the module text). Unlike
    begin_first_enrollment it is allowed while an authenticator is active: the
    completion revokes every earlier authenticator in the same transaction that
    consumes the recovery proof, so nothing is replaced before then.
    """
    _check_policy(policy)
    read_clock(clock)
    if type(authorization) is not TrustedRecoveryAuthorization:
        return EnrollmentStartOutcome(REASON_STEP_UP_REQUIRED, None)
    return _create_pending(
        authorization.user_id, mfa_connect, key_provider, scope_id, policy, clock
    )


def begin_replacement_with_step_up(
    context: object,
    step_up_token: object,
    state_connect: Callable,
    mfa_connect: Callable,
    key_provider: RuntimeKeyProvider,
    scope_id: bytes,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
) -> EnrollmentStartOutcome:
    """Start a replacement authenticator for the owner of a session.

    context is the SecurityContext of the request. The step-up proof (purpose
    "mfa-change", bound to this session) is only VALIDATED here, with a read
    through state_connect ("auth_state" capability): it is consumed when the
    replacement is confirmed. A missing, used, expired or foreign proof gives
    REASON_STEP_UP_REQUIRED and nothing is stored.
    """
    _check_policy(policy)
    read_clock(clock)
    if type(context) is not SecurityContext:
        raise TypeError(ARGUMENT_ERROR)

    usable = validate_step_up(
        context, step_up_token, STEP_UP_PURPOSE_MFA_CHANGE, state_connect, policy
    )
    if not usable:
        return EnrollmentStartOutcome(REASON_STEP_UP_REQUIRED, None)
    return _create_pending(
        context.user_id, mfa_connect, key_provider, scope_id, policy, clock
    )


def confirm_enrollment(
    actor: object,
    authenticator_id: object,
    code: object,
    source: object,
    limiter: object,
    auth_connect: Callable,
    state_connect: Callable,
    mfa_connect: Callable,
    key_provider: RuntimeKeyProvider,
    scope_id: bytes,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
) -> LifecycleOutcome:
    """Activate a pending authenticator with its first correct code.

    actor is the token of a fresh, strong session (it may replace an active
    authenticator) or a TrustedActivationAuthorization (it may only activate
    the first one). The attempt passes the rate limiter first. See the module
    text for the transaction. auth_connect validates the session;
    state_connect ("auth_state" capability) runs the write transaction.
    """
    _check_policy(policy)
    read_clock(clock)
    if type(authenticator_id) is not int:
        raise TypeError(ARGUMENT_ERROR)
    if authenticator_id < 1:
        raise TypeError(ARGUMENT_ERROR)

    user_id, may_replace, session_generation = _resolve_actor(
        actor, auth_connect, policy, clock
    )
    if user_id is None:
        return LifecycleOutcome(REASON_STEP_UP_REQUIRED)

    def operation() -> LifecycleOutcome:
        return _confirm(
            user_id,
            may_replace,
            session_generation,
            authenticator_id,
            code,
            state_connect,
            mfa_connect,
            key_provider,
            scope_id,
            policy,
            clock,
        )

    return run_rate_limited(limiter, PURPOSE_MFA_VERIFY, user_id, source, operation)


def confirm_replacement_with_step_up(
    context: object,
    step_up_token: object,
    authenticator_id: object,
    code: object,
    source: object,
    limiter: object,
    state_connect: Callable,
    mfa_connect: Callable,
    key_provider: RuntimeKeyProvider,
    scope_id: bytes,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
) -> LifecycleOutcome:
    """Replace the active authenticator with a pending one (SEC-V1-04).

    context is the SecurityContext of the request. The attempt passes the rate
    limiter ("mfa_verify") first. Then ONE transaction of the "auth_state"
    capability writes the fences first, consumes the step-up proof (purpose
    "mfa-change", this session) as the first marker, records the confirming
    TOTP step, revokes the old authenticator, activates the new one and
    appends a generation, so every session of the account ends in the same
    commit. A wrong code, a used or foreign proof or any refused step rolls
    everything back.
    """
    _check_policy(policy)
    read_clock(clock)
    if type(context) is not SecurityContext:
        raise TypeError(ARGUMENT_ERROR)
    if type(authenticator_id) is not int:
        raise TypeError(ARGUMENT_ERROR)
    if authenticator_id < 1:
        raise TypeError(ARGUMENT_ERROR)

    # A malformed proof needs no budget and no work.
    digest = hash_step_up_token(step_up_token)
    if digest is None:
        return LifecycleOutcome(REASON_STEP_UP_REQUIRED)

    def operation() -> LifecycleOutcome:
        return _confirm(
            context.user_id,
            True,
            context.auth_generation,
            authenticator_id,
            code,
            state_connect,
            mfa_connect,
            key_provider,
            scope_id,
            policy,
            clock,
            (digest, context.session_id),
        )

    return run_rate_limited(
        limiter, PURPOSE_MFA_VERIFY, context.user_id, source, operation
    )


def revoke_authenticator(
    session_token: object,
    authenticator_id: object,
    auth_connect: Callable,
    state_connect: Callable,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
) -> LifecycleOutcome:
    """Revoke an authenticator of the owner of a fresh, strong session.

    auth_connect validates the session; state_connect ("auth_state"
    capability) writes the revocation marker and the new generation.

    The revocation marker and the new account generation are committed
    together, so every older session ends with it. The authenticator must be an
    activated one of the same user: another user's authenticator is refused.
    """
    _check_policy(policy)
    read_clock(clock)
    if type(authenticator_id) is not int:
        raise TypeError(ARGUMENT_ERROR)
    if authenticator_id < 1:
        raise TypeError(ARGUMENT_ERROR)

    session_user = _get_fresh_session_user(session_token, auth_connect, policy, clock)
    if session_user is None:
        return LifecycleOutcome(REASON_STEP_UP_REQUIRED)
    user_id = session_user[0]
    session_generation = session_user[1]

    def work(cursor: object) -> tuple:
        # Bounded wait (SEC-V1-04D-R4B): 55P03 -> rollback -> generic 503,
        # never retried.
        set_local_lock_timeout(cursor, FENCE_LOCK_TIMEOUT_MS)

        # The fences first (SEC-18), see carelog/services/authorization.py.
        # The account fence comes first (SEC-V1-04). A missing account fence
        # row fails closed: nothing is written.
        if not bump_security_fences(cursor, user_id):
            return (REASON_REFUSED, False)
        state = select_account_auth_state(cursor, user_id)
        if not _can_advance(state):
            return (REASON_REFUSED, False)
        # The session was valid at the generation it was issued for. If the
        # generation moved on meanwhile (for example "revoke all sessions"),
        # the session is dead and must not write.
        if state["auth_generation"] != session_generation:
            return (REASON_STEP_UP_REQUIRED, False)
        # The last active authenticator of an active identity is never
        # revoked (design G9): the account would be locked out. Only a
        # replacement (which activates the new one in the same transaction) or
        # a recovery removes an authenticator. The session user is active:
        # the session was validated, and the state is read after the fences.
        active = select_active_mfa_authenticator_state(cursor, user_id)
        if active is None:
            return (REASON_REFUSED, False)
        if active["id"] == authenticator_id:
            return (REASON_REFUSED, False)
        revoked = insert_mfa_authenticator_revocation(
            cursor, authenticator_id, user_id
        )
        if revoked is None:
            return (REASON_REFUSED, False)
        advanced = advance_auth_generation(cursor, user_id, state["auth_generation"])
        if advanced is None:
            return (REASON_REFUSED, False)
        return (REASON_REVOKED, True)

    reason = _run_with_retries(state_connect, work, policy.max_issue_attempts)
    return LifecycleOutcome(reason)


def _create_pending(
    user_id: int,
    mfa_connect: Callable,
    key_provider: RuntimeKeyProvider,
    scope_id: bytes,
    policy: SessionPolicy,
    clock: Callable,
) -> EnrollmentStartOutcome:
    now = read_clock(clock)
    expires_at = now + ENROLLMENT_LIFETIME

    seed = generate_totp_secret()
    stored_id = None
    attempt = 0
    while attempt < MAX_ID_ATTEMPTS and stored_id is None:
        attempt += 1
        # A random positive id below the limit. It is part of the AAD, so the
        # seed is sealed for exactly this id.
        authenticator_id = secrets.randbelow(AUTHENTICATOR_ID_LIMIT - 1) + 1
        stored_id = _store_pending(
            user_id,
            authenticator_id,
            seed,
            now,
            expires_at,
            mfa_connect,
            key_provider,
            scope_id,
            policy,
        )

    if stored_id is None:
        seed = None
        return EnrollmentStartOutcome(REASON_REFUSED, None)

    pending = make_pending_enrollment(stored_id, expires_at, seed)
    seed = None
    return EnrollmentStartOutcome(REASON_STARTED, pending)


def make_pending_enrollment(
    authenticator_id: int, expires_at: datetime, seed: bytes
) -> PendingEnrollment:
    return PendingEnrollment(
        authenticator_id=authenticator_id,
        expires_at=expires_at,
        provisioning_uri=build_provisioning_uri(
            seed, ACCOUNT_LABEL_PREFIX + str(authenticator_id), ISSUER_NAME
        ),
        seed_text=b32encode(seed).decode("ascii").rstrip("="),
    )


def _store_pending(
    user_id: int,
    authenticator_id: int,
    seed: bytes,
    now: datetime,
    expires_at: datetime,
    mfa_connect: Callable,
    key_provider: RuntimeKeyProvider,
    scope_id: bytes,
    policy: SessionPolicy,
) -> int | None:
    sealed = seal_pending_seed(key_provider, scope_id, authenticator_id, seed)

    def work(cursor: object) -> tuple:
        # Bounded wait (SEC-V1-04D-R4B): 55P03 -> rollback -> generic 503,
        # never retried.
        set_local_lock_timeout(cursor, FENCE_LOCK_TIMEOUT_MS)

        inserted = insert_mfa_authenticator(
            cursor,
            authenticator_id,
            user_id,
            sealed.aad_version,
            sealed.dek_id,
            sealed.wrapped.provider_id,
            sealed.wrapped.kek_id,
            sealed.wrapped.kek_version,
            sealed.wrapped.wrapped_key,
            sealed.payload,
            to_database_time(now),
            to_database_time(expires_at),
            MAX_PENDING_ENROLLMENTS,
        )
        return (inserted, True)

    return _run_with_retries(mfa_connect, work, policy.max_issue_attempts)


def seal_pending_seed(
    provider: RuntimeKeyProvider, scope_id: bytes, authenticator_id: int, seed: bytes
) -> object:
    sealed = None
    failed = False
    try:
        sealed = seal_totp_seed(
            provider, scope_id=scope_id, authenticator_id=authenticator_id, seed=seed
        )
    except (EncryptedDataError, KeyUnavailableError, TypeError, ValueError):
        failed = True
    if failed:
        raise MfaUnavailableError(UNAVAILABLE_KEY_SERVICE)
    return sealed


def check_pending_code(
    user_id: int,
    authenticator_id: int,
    code: object,
    mfa_connect: Callable,
    key_provider: RuntimeKeyProvider,
    scope_id: bytes,
    policy: SessionPolicy,
    clock: Callable,
) -> tuple:
    """Check a TOTP code against the seed of a PENDING authenticator.

    Returns (reason, time step). reason is None for a correct code (the step is
    then the confirming time step, which the caller records in its transaction)
    or REASON_REFUSED (no such pending authenticator, or it ended) or
    REASON_INVALID_CODE (step is None). The seed is read with the "mfa"
    capability, decrypted in memory and dropped at once. A failure of the key
    service raises MfaUnavailableError: there is no plaintext fallback. The
    caller runs this only after the rate limiter allowed the attempt.
    """
    now = read_clock(clock)

    def read_work(cursor: object) -> tuple:
        stored = select_pending_mfa_authenticator_secret(
            cursor, user_id, authenticator_id, to_database_time(now)
        )
        return (stored, False)

    stored = _run_with_retries(mfa_connect, read_work, policy.max_issue_attempts)
    if stored is None:
        return (REASON_REFUSED, None)

    step = match_pending_seed(stored, code, now, key_provider, scope_id)
    if step is None:
        return (REASON_INVALID_CODE, None)
    return (None, step)


def match_pending_seed(
    stored: dict, code: object, now: datetime, provider: RuntimeKeyProvider, scope_id: bytes
) -> int | None:
    seed = None
    failed = False
    try:
        seed = open_totp_seed(provider, stored, scope_id=scope_id)
    except (EncryptedDataError, KeyUnavailableError, TypeError, ValueError):
        failed = True
    if failed:
        raise MfaUnavailableError(UNAVAILABLE_KEY_SERVICE)

    return find_matching_step(seed, code, now)


def _confirm(
    user_id: int,
    may_replace: bool,
    session_generation: int | None,
    authenticator_id: int,
    code: object,
    state_connect: Callable,
    mfa_connect: Callable,
    key_provider: RuntimeKeyProvider,
    scope_id: bytes,
    policy: SessionPolicy,
    clock: Callable,
    step_up: tuple | None = None,
) -> LifecycleOutcome:
    """Run after the rate limiter allowed the attempt.

    step_up is (digest of the step-up proof, session id) for a replacement
    with a proof, or None.
    """
    # A broken clock refuses before any work.
    read_clock(clock)

    failure, step = check_pending_code(
        user_id, authenticator_id, code, mfa_connect, key_provider, scope_id, policy, clock
    )
    if failure is not None:
        return LifecycleOutcome(failure)

    def work(cursor: object) -> tuple:
        # Bounded wait (SEC-V1-04D-R4B): 55P03 -> rollback -> generic 503,
        # never retried. The clock below is still read after the fences.
        set_local_lock_timeout(cursor, FENCE_LOCK_TIMEOUT_MS)

        # The fences first (SEC-18), see carelog/services/authorization.py.
        # The account fence comes first (SEC-V1-04). A missing account fence
        # row fails closed: nothing is written.
        if not bump_security_fences(cursor, user_id):
            return (REASON_REFUSED, False)
        # The TOTP window and the enrollment expiry are judged on a clock
        # read after the fences (SEC-V1-04D-R2B): the fences can be held,
        # and every retry reads the clock again.
        now = read_clock(clock)
        lowest_step, highest_step = get_step_bounds(now)
        database_now = to_database_time(now)
        # The step-up proof is the first marker of a replacement with a proof
        # (design section 5.11). It is single use: of two concurrent
        # confirmations exactly one consumes it.
        if step_up is not None:
            consumed = consume_step_up_proof(
                cursor, step_up[0], STEP_UP_PURPOSE_MFA_CHANGE, user_id, step_up[1]
            )
            if consumed is None:
                return (REASON_STEP_UP_REQUIRED, False)
        active = select_active_mfa_authenticator_state(cursor, user_id)
        if active is not None and not may_replace:
            return (REASON_REFUSED, False)
        # A session may only replace an authenticator. The first one needs the
        # trusted activation authorization.
        if active is None and session_generation is not None:
            return (REASON_REFUSED, False)
        state = select_account_auth_state(cursor, user_id)
        if active is not None and not _can_advance(state):
            return (REASON_REFUSED, False)
        # The session must still be of the current generation, checked in the
        # same transaction as the write.
        if session_generation is not None:
            if state["auth_generation"] != session_generation:
                return (REASON_STEP_UP_REQUIRED, False)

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

        if active is not None:
            revoked = insert_mfa_authenticator_revocation(
                cursor, active["id"], user_id
            )
            if revoked is None:
                return (REASON_REFUSED, False)

        activated = insert_mfa_activation(
            cursor, authenticator_id, user_id, database_now
        )
        if activated is None:
            return (REASON_REFUSED, False)

        if active is not None:
            advanced = advance_auth_generation(
                cursor, user_id, state["auth_generation"]
            )
            if advanced is None:
                return (REASON_REFUSED, False)
        return (REASON_ACTIVATED, True)

    reason = _run_with_retries(state_connect, work, policy.max_issue_attempts)
    return LifecycleOutcome(reason)


def _resolve_actor(
    actor: object,
    auth_connect: Callable,
    policy: SessionPolicy,
    clock: Callable,
) -> tuple:
    """Return (user id, may replace, session generation) or (None, False, None).

    An activation authorization has no session generation (None).
    """
    if type(actor) is TrustedActivationAuthorization:
        return (actor.user_id, False, None)
    session_user = _get_fresh_session_user(actor, auth_connect, policy, clock)
    if session_user is None:
        return (None, False, None)
    return (session_user[0], True, session_user[1])


def _get_fresh_session_user(
    session_token: object,
    auth_connect: Callable,
    policy: SessionPolicy,
    clock: Callable,
) -> tuple | None:
    """Return (user id, session generation) of a valid, strong, fresh session.

    Returns None otherwise.

    The session is validated by the session service (assurance aal2 or higher,
    account active, current generation, not revoked, not expired) and it must
    have been issued at most STEP_UP_FRESHNESS ago.
    """
    if type(session_token) is not str:
        return None
    outcome = validate_session(
        session_token, auth_connect, policy, clock, ASSURANCE_AAL2
    )
    if not outcome.valid:
        return None
    issued_at = outcome.descriptor.issued_at
    if issued_at is None:
        return None
    now = read_clock(clock)
    if issued_at > now:
        return None
    if now - issued_at > STEP_UP_FRESHNESS:
        return None
    return (outcome.descriptor.user_id, outcome.descriptor.auth_generation)


def _can_advance(state: object) -> bool:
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


def _check_policy(policy: object) -> None:
    if type(policy) is not SessionPolicy:
        raise ValueError(ARGUMENT_ERROR)
