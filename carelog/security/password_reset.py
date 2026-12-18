"""Password reset by email (SEC-V1-04, design section 5.9).

A reset needs control of the mailbox (the emailed token) AND a second factor: a
current TOTP code or an unused recovery code. Email control alone never changes
a password, and a reset never issues a session: the person signs in normally
afterwards.

Request (request_password_reset)
--------------------------------
The answer never shows whether an address belongs to an account. The attempt
passes the rate limit "password_reset_request" first, with the normalized
address as the account key, BEFORE any lookup. Then the directory is read with
the application account (the same statement as the login), the token is made,
and ONE statement of the "recovery" capability inserts the reset only for an
active identity that has a credential and an active authenticator and fewer
than MAX_OPEN_RESETS_PER_USER open resets. For every other address (unknown,
pending, deactivated, no authenticator) the same connections are opened and
nothing is inserted. The token is in the answer only if a reset was inserted and
the commit succeeded, and then the service itself hands it to the deliver function
of the caller, once, AFTER the commit and after every connection and every rate
limit lease was given back (the notifier reads the address with its own short
connection and closes it before it sends). The mail is therefore sent inside
the response window, never in a task that runs after the response: the request
does all its work before it answers, which is also the only model that a
serverless runtime (the environment may be frozen after the response) keeps
alive. The caller answers 202 in every case. The service waits until
RESET_REQUEST_RESPONSE_FLOOR has passed since the start (also after the send,
with no connection and no lease held), so the time of the answer does not show
which path ran as long as the work and the send stay below the floor. A
delivery failure never changes the answer: the deliver function reports no
result and never raises (the notifier returns False and logs a fixed line).
Rate limit refusals are the errors of the password gate; they do not depend on
whether the address exists.

Completion (complete_password_reset)
------------------------------------
1. The attempt passes the rate limit "lifecycle_token" (the digest of the
   token is the account key; the lease also covers the Argon2id capacity).
2. The reset is read by the digest of its token (not authoritative) to learn the
   account.
3. The new password passes the cheap policy checks.
4. The second factor is checked under its own rate limit ("mfa_verify" for a
   TOTP code, "account_recovery" for a recovery code) for that account. A wrong
   factor consumes nothing: the reset stays usable until it ends.
5. The new password is hashed with NO connection open.
6. ONE transaction of the "recovery" capability: the fences of the account, the
   consumption of the reset (single use; the generation, the credential
   version and the active state are re-checked in one snapshot), the TOTP step
   (replay protection) or the recovery code, the credential change with the
   compare-and-set on the version of the reset, a new generation and the
   revocation markers of every session.

A recovery code needs the digester (the recovery key): without it the service
raises LifecycleUnavailableError and consumes nothing. The service keeps no
state. Passwords, codes, tokens and digests are never logged or put into an
error.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field

from carelog.database.repositories.consume_password_reset import consume_password_reset
from carelog.database.repositories.consume_recovery_code import consume_recovery_code
from carelog.database.repositories.insert_active_totp_step import insert_active_totp_step
from carelog.database.repositories.insert_password_reset import insert_password_reset
from carelog.database.repositories.revoke_user_sessions import revoke_user_sessions
from carelog.database.repositories.select_password_reset import select_password_reset
from carelog.database.repositories.set_local_lock_timeout import (
    set_local_lock_timeout,
)
from carelog.database.repositories.update_password_credential import (
    update_password_credential,
)
from carelog.security.account_fences import FENCE_LOCK_TIMEOUT_MS
from carelog.security.account_fences import bump_security_fences
from carelog.security.authentication_gate import get_account_limit_key
from carelog.security.authentication_gate import get_capacity_pool
from carelog.security.lifecycle_policy import DEVELOPMENT_LIFECYCLE_POLICY
from carelog.security.lifecycle_policy import LifecyclePolicy
from carelog.security.lifecycle_policy import require_lifecycle_policy
from carelog.security.lifecycle_support import LifecycleUnavailableError
from carelog.security.lifecycle_support import UNAVAILABLE_RECOVERY_KEY
from carelog.security.lifecycle_support import append_generation
from carelog.security.lifecycle_support import check_new_password
from carelog.security.lifecycle_support import get_token_account_key
from carelog.security.lifecycle_support import hash_lifecycle_token
from carelog.security.lifecycle_support import hash_new_password_checked
from carelog.security.lifecycle_support import verify_active_totp
from carelog.security.lifecycle_support import wait_for_response_floor
from carelog.security.mfa_recovery import RecoveryCodeDigester
from carelog.security.mfa_service import run_rate_limited
from carelog.security.mfa_service import run_rate_limited_with_key
from carelog.security.password_authentication import NO_ACCOUNT_ID
from carelog.security.password_authentication import _read_directory
from carelog.security.password_authentication import _read_step
from carelog.security.password_authentication import normalize_login_identifier
from carelog.security.passwords import DEFAULT_CONFIG
from carelog.security.passwords import PasswordHashingConfig
from carelog.security.rate_limit_policy import POOL_ARGON2ID_STANDARD
from carelog.security.rate_limit_policy import PURPOSE_ACCOUNT_RECOVERY
from carelog.security.rate_limit_policy import PURPOSE_LIFECYCLE_TOKEN
from carelog.security.rate_limit_policy import PURPOSE_MFA_VERIFY
from carelog.security.rate_limit_policy import PURPOSE_PASSWORD_RESET_REQUEST
from carelog.security.session_policy import DEVELOPMENT_POLICY
from carelog.security.session_policy import SessionPolicy
from carelog.security.session_policy import read_clock
from carelog.security.session_policy import system_clock
from carelog.security.session_service import _run_with_retries
from carelog.security.tokens import generate_token
from carelog.security.tokens import hash_token
from carelog.security.totp import get_step_bounds

RESET_TOKEN_PURPOSE = "password-reset"

# Internal reasons. They are not for a client.
REASON_RESET = "reset"
REASON_REFUSED = "refused"
REASON_INVALID_FACTOR = "invalid_factor"
REASON_WEAK_PASSWORD = "weak_password"
COMPLETE_REASONS = (
    REASON_RESET,
    REASON_REFUSED,
    REASON_INVALID_FACTOR,
    REASON_WEAK_PASSWORD,
)

ARGUMENT_ERROR = "invalid password reset argument"
RESULT_ERROR = "invalid password reset result"


@dataclass(frozen=True, slots=True)
class ResetRequestOutcome:
    """The answer of request_password_reset.

    token is not None only if a reset was inserted and committed. The caller
    sends it by email AFTER the commit and never puts it into a response. The
    caller answers the same way whether it is None or not.
    """

    token: str | None = field(repr=False)
    user_id: int | None

    @property
    def issued(self) -> bool:
        return self.token is not None


@dataclass(frozen=True, slots=True)
class PasswordResetOutcome:
    """The answer of complete_password_reset.

    violation is the REASON_ code of the password policy for a weak password,
    otherwise None. used_recovery_code is True when the reset used a recovery
    code (for the notification of its use). user_id is the account that the
    reset belongs to, only for a completed reset.
    """

    reason: str
    violation: str | None = None
    used_recovery_code: bool = False
    user_id: int | None = None

    def __post_init__(self) -> None:
        valid = True
        if self.reason not in COMPLETE_REASONS:
            valid = False
        elif self.reason == REASON_WEAK_PASSWORD:
            if type(self.violation) is not str:
                valid = False
        elif self.violation is not None:
            valid = False

        if not valid:
            raise ValueError(RESULT_ERROR)

    @property
    def completed(self) -> bool:
        return self.reason == REASON_RESET


def request_password_reset(
    identifier: object,
    source: object,
    limiter: object,
    directory_connect: Callable,
    recovery_connect: Callable,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    lifecycle_policy: LifecyclePolicy = DEVELOPMENT_LIFECYCLE_POLICY,
    clock: Callable = system_clock,
    monotonic: Callable = time.monotonic,
    sleep: Callable = time.sleep,
    deliver: Callable | None = None,
) -> ResetRequestOutcome:
    """Start a password reset for an email address (design section 5.9).

    limiter is the limiter of the purpose "password_reset_request". deliver is
    the function that sends the link: deliver(user_id, token, expires_at). It is
    called only for a reset that was inserted and committed, after every
    connection and lease was given back, inside the response floor, and it must
    not raise. See the module text: the answer does not depend on the address,
    and it is never returned earlier than RESET_REQUEST_RESPONSE_FLOOR.
    """
    _check_policy(policy)
    lifecycle = require_lifecycle_policy(lifecycle_policy)
    read_clock(clock)
    if deliver is not None:
        if not callable(deliver):
            raise TypeError(ARGUMENT_ERROR)

    started = monotonic()
    outcome = None
    try:
        outcome = _request(
            identifier,
            source,
            limiter,
            directory_connect,
            recovery_connect,
            policy,
            lifecycle,
        )
        # Every connection and every lease is given back by now. The send has
        # none either. Its time is inside the floor.
        _deliver(outcome, deliver, clock, lifecycle)
    finally:
        # Every connection and every lease is given back by now. This waits
        # also when the request failed, so a failure has the same time.
        wait_for_response_floor(
            started, lifecycle.reset_request_response_floor, monotonic, sleep
        )
    return outcome


def complete_password_reset(
    reset_token: object,
    new_password: object,
    totp_code: object,
    recovery_code: object,
    source: object,
    token_limiter: object,
    mfa_limiter: object,
    recovery_limiter: object,
    recovery_connect: Callable,
    mfa_connect: Callable,
    key_provider: object,
    scope_id: bytes,
    digester: object,
    blocklist: object,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    lifecycle_policy: LifecyclePolicy = DEVELOPMENT_LIFECYCLE_POLICY,
    clock: Callable = system_clock,
    config: PasswordHashingConfig = DEFAULT_CONFIG,
) -> PasswordResetOutcome:
    """Complete a password reset with a second factor (design section 5.9).

    Exactly one of totp_code and recovery_code is used: a request that has both
    or neither is refused. token_limiter is the limiter of "lifecycle_token",
    mfa_limiter the one of "mfa_verify" and recovery_limiter the one of
    "account_recovery". No session is issued.
    """
    _check_policy(policy)
    require_lifecycle_policy(lifecycle_policy)
    read_clock(clock)
    if type(config) is not PasswordHashingConfig:
        raise TypeError(ARGUMENT_ERROR)

    digest = hash_lifecycle_token(reset_token, RESET_TOKEN_PURPOSE)
    if digest is None:
        return PasswordResetOutcome(REASON_REFUSED)

    has_totp = totp_code is not None
    has_recovery = recovery_code is not None
    if has_totp == has_recovery:
        return PasswordResetOutcome(REASON_REFUSED)
    if has_recovery:
        if digester is None:
            raise LifecycleUnavailableError(UNAVAILABLE_RECOVERY_KEY)
        if type(digester) is not RecoveryCodeDigester:
            raise TypeError(ARGUMENT_ERROR)

    def operation() -> PasswordResetOutcome:
        return _complete(
            digest,
            new_password,
            totp_code,
            recovery_code,
            source,
            mfa_limiter,
            recovery_limiter,
            recovery_connect,
            mfa_connect,
            key_provider,
            scope_id,
            digester,
            blocklist,
            policy,
            clock,
            config,
        )

    return run_rate_limited_with_key(
        token_limiter,
        PURPOSE_LIFECYCLE_TOKEN,
        get_token_account_key(digest),
        source,
        get_capacity_pool(config),
        operation,
    )


def _deliver(
    outcome: ResetRequestOutcome,
    deliver: Callable | None,
    clock: Callable,
    lifecycle: LifecyclePolicy,
) -> None:
    # Only a reset that exists has a link to send. The expiry time is the one
    # that the statement of the database gave the reset, estimated with the
    # clock of the runtime (it only appears in the text of the message).
    if deliver is None:
        return
    if not outcome.issued:
        return
    expires_at = read_clock(clock) + lifecycle.password_reset_lifetime
    deliver(outcome.user_id, outcome.token, expires_at)


def _request(
    identifier: object,
    source: object,
    limiter: object,
    directory_connect: Callable,
    recovery_connect: Callable,
    policy: SessionPolicy,
    lifecycle: LifecyclePolicy,
) -> ResetRequestOutcome:
    normalized = normalize_login_identifier(identifier)
    account_key = get_account_limit_key(identifier)
    if normalized is None:
        return ResetRequestOutcome(None, None)
    if account_key is None:
        return ResetRequestOutcome(None, None)

    def operation() -> ResetRequestOutcome:
        return _issue_reset(normalized, directory_connect, recovery_connect, policy, lifecycle)

    # The limit comes before the lookup, and it counts every address alike.
    return run_rate_limited_with_key(
        limiter,
        PURPOSE_PASSWORD_RESET_REQUEST,
        account_key,
        source,
        POOL_ARGON2ID_STANDARD,
        operation,
    )


def _issue_reset(
    normalized: str,
    directory_connect: Callable,
    recovery_connect: Callable,
    policy: SessionPolicy,
    lifecycle: LifecyclePolicy,
) -> ResetRequestOutcome:
    account = _read_step(directory_connect, _read_directory, normalized)

    # Every path opens the same connections. An address without an active
    # account reads the id 0, which no account has: nothing is inserted.
    user_id = NO_ACCOUNT_ID
    if account is not None:
        if account["is_active"] is True:
            user_id = account["id"]

    # The token is made before the transaction, so a retry inserts the same
    # digest.
    token = generate_token()
    digest = hash_token(token, purpose=RESET_TOKEN_PURPOSE)
    lifetime_seconds = int(lifecycle.password_reset_lifetime.total_seconds())

    def work(cursor: object) -> tuple:
        # Bounded wait (SEC-V1-04D-R4B): 55P03 -> rollback -> generic 503,
        # never retried.
        set_local_lock_timeout(cursor, FENCE_LOCK_TIMEOUT_MS)

        reset_id = insert_password_reset(
            cursor,
            user_id,
            digest,
            lifetime_seconds,
            lifecycle.max_open_resets_per_user,
        )
        return (reset_id, True)

    reset_id = _run_with_retries(recovery_connect, work, policy.max_issue_attempts)
    if reset_id is None:
        return ResetRequestOutcome(None, None)
    return ResetRequestOutcome(token, user_id)


def _complete(
    digest: bytes,
    new_password: object,
    totp_code: object,
    recovery_code: object,
    source: object,
    mfa_limiter: object,
    recovery_limiter: object,
    recovery_connect: Callable,
    mfa_connect: Callable,
    key_provider: object,
    scope_id: bytes,
    digester: object,
    blocklist: object,
    policy: SessionPolicy,
    clock: Callable,
    config: PasswordHashingConfig,
) -> PasswordResetOutcome:
    """Run after the rate limiter allowed the attempt."""

    # 2. The reset (not authoritative): it tells which account it belongs to.
    def read_work(cursor: object) -> tuple:
        return (select_password_reset(cursor, digest), False)

    reset = _run_with_retries(recovery_connect, read_work, policy.max_issue_attempts)
    if reset is None:
        return PasswordResetOutcome(REASON_REFUSED)
    if reset["is_open"] is not True:
        return PasswordResetOutcome(REASON_REFUSED)
    user_id = reset["user_id"]

    # 3. The cheap policy checks. A refused password consumes nothing.
    violation = check_new_password(new_password, blocklist)
    if violation is not None:
        return PasswordResetOutcome(REASON_WEAK_PASSWORD, violation)

    # 4. The second factor, under its own limit, before any write.
    verified_totp = None
    code_digest = None
    material_version = None
    if totp_code is not None:

        def totp_operation() -> object:
            return verify_active_totp(
                user_id, totp_code, mfa_connect, key_provider, scope_id, policy, clock
            )

        verified_totp = run_rate_limited(
            mfa_limiter, PURPOSE_MFA_VERIFY, user_id, source, totp_operation
        )
        if verified_totp is None:
            return PasswordResetOutcome(REASON_INVALID_FACTOR)
    else:
        # Only a code of a set that was made with the current key counts.
        material_version = digester.material_version

        def recovery_operation() -> object:
            return digester.digest(user_id, recovery_code)

        code_digest = run_rate_limited(
            recovery_limiter, PURPOSE_ACCOUNT_RECOVERY, user_id, source, recovery_operation
        )
        if code_digest is None:
            return PasswordResetOutcome(REASON_INVALID_FACTOR)

    # 5. No connection is open while the password is hashed.
    verifier, hash_violation = hash_new_password_checked(new_password, blocklist, config)
    new_password = None
    if hash_violation is not None:
        return PasswordResetOutcome(REASON_WEAK_PASSWORD, hash_violation)

    # A broken clock refuses before any work.
    read_clock(clock)

    def work(cursor: object) -> tuple:
        # Bounded wait (SEC-V1-04D-R4B): 55P03 -> rollback -> generic 503,
        # never retried. The clock below is still read after the fences.
        set_local_lock_timeout(cursor, FENCE_LOCK_TIMEOUT_MS)

        # 1. The fences first (SEC-18 and SEC-V1-04). A missing account fence
        # row fails closed: nothing is written.
        if not bump_security_fences(cursor, user_id):
            return (REASON_REFUSED, False)
        # The TOTP window is judged on a clock read after the fences
        # (SEC-V1-04D-R2B); every retry reads the clock again.
        lowest_step, highest_step = get_step_bounds(read_clock(clock))

        # 2. The reset, once.
        if consume_password_reset(cursor, digest, user_id) is None:
            return (REASON_REFUSED, False)

        # 3. The factor is used up: a TOTP step is recorded (replay
        # protection) or a recovery code is consumed.
        if verified_totp is not None:
            recorded = insert_active_totp_step(
                cursor,
                verified_totp.authenticator_id,
                verified_totp.authenticator_version,
                user_id,
                verified_totp.time_step,
                lowest_step,
                highest_step,
            )
            if recorded is None:
                return (REASON_INVALID_FACTOR, False)
        else:
            used = consume_recovery_code(
                cursor, code_digest, user_id, material_version
            )
            if used is None:
                return (REASON_INVALID_FACTOR, False)

        # 4. The credential, with the compare-and-set on the version that the
        # reset is bound to.
        changed = update_password_credential(
            cursor, user_id, reset["credential_version"], verifier, "argon2id"
        )
        if not changed:
            return (REASON_REFUSED, False)

        # 5. A new generation and the revocation of every session.
        if append_generation(cursor, user_id) is None:
            return (REASON_REFUSED, False)
        revoke_user_sessions(cursor, user_id)
        return (REASON_RESET, True)

    reason = _run_with_retries(recovery_connect, work, policy.max_issue_attempts)
    verifier = None
    if reason == REASON_RESET:
        return PasswordResetOutcome(
            REASON_RESET,
            None,
            recovery_code is not None,
            user_id,
        )
    if reason == REASON_INVALID_FACTOR:
        return PasswordResetOutcome(REASON_INVALID_FACTOR)
    return PasswordResetOutcome(REASON_REFUSED)


def _check_policy(policy: object) -> None:
    if type(policy) is not SessionPolicy:
        raise ValueError(ARGUMENT_ERROR)
