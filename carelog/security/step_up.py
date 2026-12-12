"""Step-up proofs (SEC-V1-04, design sections 5.7 and 7).

A step-up proof says: "the owner of this session proved the password AND a
current TOTP code again, a moment ago, for this one kind of protected change".
It is needed for a password change, for the replacement of an authenticator, for
new recovery codes and for the provisioning of an organization.

Issue (issue_step_up_proof). Both factors are checked in ONE request:

1. The password is checked under the rate limit "reauthentication" (account key
   user-<id>). Argon2id runs with NO connection open.
2. The TOTP code is checked under the rate limit "mfa_verify" (the same key as
   the login). The seed is decrypted in memory and dropped.
3. ONE transaction of the "auth" capability records the TOTP time step (replay
   protection: the step is used up) and inserts the proof with one statement
   that re-checks the session (unrevoked, unexpired, current generation), the
   account (active), the credential (the verified id and version) and the cap
   of open proofs of the session. The TOTP window of the step is judged on a
   clock read inside every attempt of that transaction, after its connect
   (SEC-V1-04D-R2C), never on a time read before it.

The proof is a fresh 32 byte token. Only its purpose bound digest is stored. The
token is returned only after the commit succeeded, to be put into the
__Host-carelog_step_up cookie by the API layer, never into a body or a URL. It
is bound to the user, the session, the generation, the credential id and
version, and to ONE purpose, and it lives STEP_UP_PROOF_LIFETIME (database
clock). A failure before the commit gives no token. A failure DURING the commit
raises SessionCommitUnknownError: the token is never returned and the person
starts again.

Validation (validate_step_up) is a read only check for the start of a change.
It never consumes the proof. The consumption (consume_step_up) belongs to the
transaction of the protected write: it runs after the fences were written and
is the authoritative decision. Of N concurrent consumptions exactly one
succeeds.

The user and the session come from the validated SecurityContext, never from the
request. Nothing is cached or locked here and the module keeps no state.
"""

from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field

from carelog.database.repositories.consume_step_up_proof import consume_step_up_proof
from carelog.database.repositories.insert_active_totp_step import insert_active_totp_step
from carelog.database.repositories.insert_step_up_proof import insert_step_up_proof
from carelog.database.repositories.set_local_lock_timeout import (
    set_local_lock_timeout,
)
from carelog.database.repositories.validate_step_up_proof import validate_step_up_proof
from carelog.security.account_fences import FENCE_LOCK_TIMEOUT_MS
from carelog.security.authentication_gate import get_capacity_pool
from carelog.security.lifecycle_policy import DEVELOPMENT_LIFECYCLE_POLICY
from carelog.security.lifecycle_policy import LifecyclePolicy
from carelog.security.lifecycle_policy import STEP_UP_PURPOSES
from carelog.security.lifecycle_policy import require_lifecycle_policy
from carelog.security.lifecycle_support import get_user_account_key
from carelog.security.lifecycle_support import hash_lifecycle_token
from carelog.security.lifecycle_support import verify_active_totp
from carelog.security.lifecycle_support import verify_current_password
from carelog.security.mfa_service import run_rate_limited
from carelog.security.mfa_service import run_rate_limited_with_key
from carelog.security.passwords import DEFAULT_CONFIG
from carelog.security.passwords import PasswordHashingConfig
from carelog.security.rate_limit_policy import PURPOSE_MFA_VERIFY
from carelog.security.rate_limit_policy import PURPOSE_REAUTHENTICATION
from carelog.security.security_context import SecurityContext
from carelog.security.session_policy import DEVELOPMENT_POLICY
from carelog.security.session_policy import SessionPolicy
from carelog.security.session_policy import read_clock
from carelog.security.session_policy import system_clock
from carelog.security.session_service import _run_with_retries
from carelog.security.totp import get_step_bounds
from carelog.security.tokens import generate_token
from carelog.security.tokens import hash_token

STEP_UP_TOKEN_PURPOSE = "step-up"

# Internal reasons. They are not for a client.
REASON_ISSUED = "issued"
REASON_REFUSED = "refused"
ISSUE_REASONS = (REASON_ISSUED, REASON_REFUSED)

EXTERNAL_ISSUED = "step_up_issued"
EXTERNAL_REFUSED = "step_up_required"

ARGUMENT_ERROR = "invalid step-up argument"
RESULT_ERROR = "invalid step-up result"


@dataclass(frozen=True, slots=True)
class StepUpProof:
    """A new proof. The token is the only copy and is not in the repr."""

    token: str = field(repr=False)
    purpose: str
    max_age_seconds: int


@dataclass(frozen=True, slots=True)
class StepUpOutcome:
    """The answer of issue_step_up_proof: a proof or one uniform refusal."""

    reason: str
    proof: StepUpProof | None

    def __post_init__(self) -> None:
        valid = True
        if self.reason not in ISSUE_REASONS:
            valid = False
        elif self.reason == REASON_ISSUED:
            if type(self.proof) is not StepUpProof:
                valid = False
        elif self.proof is not None:
            valid = False

        if not valid:
            raise ValueError(RESULT_ERROR)

    @property
    def external_code(self) -> str:
        if self.proof is not None:
            return EXTERNAL_ISSUED
        return EXTERNAL_REFUSED


def hash_step_up_token(token: object) -> bytes | None:
    """Return the digest of a well formed step-up token, or None."""
    return hash_lifecycle_token(token, STEP_UP_TOKEN_PURPOSE)


def issue_step_up_proof(
    context: object,
    purpose: object,
    password: object,
    code: object,
    source: object,
    reauth_limiter: object,
    mfa_limiter: object,
    auth_connect: Callable,
    mfa_connect: Callable,
    key_provider: object,
    scope_id: bytes,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    lifecycle_policy: LifecyclePolicy = DEVELOPMENT_LIFECYCLE_POLICY,
    clock: Callable = system_clock,
    config: PasswordHashingConfig = DEFAULT_CONFIG,
) -> StepUpOutcome:
    """Issue a step-up proof after the password and a TOTP code were checked.

    context is the SecurityContext of the request. reauth_limiter is the limiter
    of the purpose "reauthentication" and mfa_limiter the one of "mfa_verify".
    Every refusal (wrong password, wrong code, no authenticator, a session or an
    account that changed meanwhile, too many open proofs) is the same outcome. A
    refused or limited attempt writes nothing. Rate limit refusals raise the
    errors of the password gate, so the API layer handles them alike.
    """
    _check_policy(policy)
    lifecycle = require_lifecycle_policy(lifecycle_policy)
    read_clock(clock)
    if type(context) is not SecurityContext:
        raise TypeError(ARGUMENT_ERROR)
    if purpose not in STEP_UP_PURPOSES:
        raise ValueError(ARGUMENT_ERROR)
    if type(config) is not PasswordHashingConfig:
        raise TypeError(ARGUMENT_ERROR)

    user_id = context.user_id

    def password_operation() -> object:
        return verify_current_password(user_id, password, auth_connect, config)

    verified = run_rate_limited_with_key(
        reauth_limiter,
        PURPOSE_REAUTHENTICATION,
        get_user_account_key(user_id),
        source,
        get_capacity_pool(config),
        password_operation,
    )
    password = None
    if verified is None:
        return StepUpOutcome(REASON_REFUSED, None)
    # The session must be of the generation that the password check saw.
    if verified.auth_generation != context.auth_generation:
        return StepUpOutcome(REASON_REFUSED, None)

    def totp_operation() -> object:
        return verify_active_totp(
            user_id, code, mfa_connect, key_provider, scope_id, policy, clock
        )

    verified_code = run_rate_limited(
        mfa_limiter, PURPOSE_MFA_VERIFY, user_id, source, totp_operation
    )
    if verified_code is None:
        return StepUpOutcome(REASON_REFUSED, None)

    # The token is made before the transaction, so a retry of the transaction
    # inserts the same digest.
    token = generate_token()
    digest = hash_token(token, purpose=STEP_UP_TOKEN_PURPOSE)
    lifetime_seconds = int(lifecycle.step_up_proof_lifetime.total_seconds())

    def work(cursor: object) -> tuple:
        # Bounded wait (SEC-V1-04D-R4B): 55P03 -> rollback -> generic 503,
        # never retried.
        set_local_lock_timeout(cursor, FENCE_LOCK_TIMEOUT_MS)

        # The TOTP window is judged on a clock read after the connect
        # (SEC-V1-04D-R2C); every retry reads the clock again.
        lowest_step, highest_step = get_step_bounds(read_clock(clock))

        recorded = insert_active_totp_step(
            cursor,
            verified_code.authenticator_id,
            verified_code.authenticator_version,
            user_id,
            verified_code.time_step,
            lowest_step,
            highest_step,
        )
        if recorded is None:
            return (REASON_REFUSED, False)
        proof_id = insert_step_up_proof(
            cursor,
            user_id,
            context.session_id,
            purpose,
            digest,
            verified.credential_id,
            verified.credential_version,
            lifetime_seconds,
            lifecycle.max_open_step_up_per_session,
        )
        if proof_id is None:
            return (REASON_REFUSED, False)
        return (REASON_ISSUED, True)

    reason = _run_with_retries(auth_connect, work, policy.max_issue_attempts)
    if reason != REASON_ISSUED:
        return StepUpOutcome(REASON_REFUSED, None)
    return StepUpOutcome(REASON_ISSUED, StepUpProof(token, purpose, lifetime_seconds))


def validate_step_up(
    context: object,
    token: object,
    purpose: str,
    connect: Callable,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
) -> bool:
    """Tell, without consuming the proof, whether it can be used now.

    connect opens a connection of a capability that may read the proof tables
    ("auth_state", "credential"). The answer is only an early refusal: the
    consumption in the transaction of the protected write decides.
    """
    _check_policy(policy)
    if type(context) is not SecurityContext:
        raise TypeError(ARGUMENT_ERROR)
    if purpose not in STEP_UP_PURPOSES:
        raise ValueError(ARGUMENT_ERROR)

    digest = hash_step_up_token(token)
    if digest is None:
        return False

    def work(cursor: object) -> tuple:
        usable = validate_step_up_proof(
            cursor, digest, purpose, context.user_id, context.session_id
        )
        return (usable, False)

    return _run_with_retries(connect, work, policy.max_issue_attempts)


def consume_step_up(
    cursor: object, digest: bytes, purpose: str, context: object
) -> bool:
    """Consume a step-up proof inside the transaction of a protected write.

    The caller has written the fences first and rolls back on False. The
    statement re-checks the proof, the session, the generation, the credential
    and the account in one snapshot, so a proof works once.
    """
    if type(context) is not SecurityContext:
        raise TypeError(ARGUMENT_ERROR)
    if purpose not in STEP_UP_PURPOSES:
        raise ValueError(ARGUMENT_ERROR)
    consumed = consume_step_up_proof(
        cursor, digest, purpose, context.user_id, context.session_id
    )
    return consumed is not None


def _check_policy(policy: object) -> None:
    if type(policy) is not SessionPolicy:
        raise ValueError(ARGUMENT_ERROR)
