"""Account activation and invitation acceptance (SEC-V1-04, design 5.3 to 5.6).

An identity is created only by the redemption of an invitation, and it becomes
active only when the person has set a password AND confirmed a first TOTP
authenticator. Nothing here issues a session: after the activation the person
signs in normally.

Before the four steps, inspect_invitation (design 12.1) lets the holder of an
emailed token see what it is for (the organization, the role, whether the
address already has an active account, the expiry), so a client knows which
step to offer. It only reads: it passes the rate limit "lifecycle_token" first,
then one read transaction, and it changes nothing. An unknown, expired,
revoked, consumed or otherwise unusable token gets the same refusal.

Every write is done by a SECURITY DEFINER function of carelog_definer.
Redemption, MFA enrollment, completion and the process pre-read use the
verifier capability. Activation retains invitation acceptance and the
invitation pre-read. Each function
receives the RAW token as a bind parameter, computes its digest inside the
database, takes the locks of design 5.1 in their order and then decides and
writes in ONE statement and one snapshot. Neither capability can write tables
directly. The verifier obtains the encrypted pending factor through a lookup
bound to the raw process token and authenticator ID. The preliminary reads before
a call are not authoritative: they only choose an early uniform refusal or a
503. Since SEC-V1-04F-R03D (finding F-05) they are bounded definer reads that
require the RAW token as well: read_invitation_summary on the activation
connection and read_activation_process on the verifier connection. In the
candidate the activation login holds no table privilege at all. Before every
call, also before every pre-read, require_safe_token_transport checks, on the
same cursor, that the token cannot be logged by the server or sent
unencrypted in production (the bounded exception of invariant 7).

Every lock wait of a call is bounded (SEC-V1-04D-R1, finding F-04D-5): right
before the transport check, set_local_lock_timeout sets a transaction-local
lock_timeout of DEFINER_LOCK_TIMEOUT_MS, so a holder of a lock (a definer
call left open by a holder of the database credential, a long operator
transaction) cannot make the call wait without end while it holds the
platform guard or the organization row. A longer wait ends the statement with SQLSTATE 55P03: the transaction
runner closes the connection (a certain rollback, nothing is committed) and
raises SessionUnavailableError, the generic 503. It is never retried, because
a retry would send the token again; the person simply tries later.
lock_timeout is a user setting, so it bounds only the waits of legitimate
callers and is no protection against a stolen database credential.

1. redeem_invitation (design 5.3). The emailed invitation token and a new
   password come in. The attempt passes the rate limit "lifecycle_token" first
   (its lease also covers the Argon2id capacity). The password policy runs, the
   invitation is read once to refuse an unusable token BEFORE Argon2id starts,
   the new password is hashed with NO connection open, and a process token is
   made. ONE transaction on the verifier connection then calls
   carelog_definer.redeem_invitation, which locks the platform guard (both
   kinds) and, for a member invitation, the organization, writes the fences,
   and then, in one decision statement on one fresh clock_timestamp() reading
   (SEC-V1-04D-R2), creates the pending identity or restarts a stalled one
   (adopting an inert pending row of an older installation), consumes the
   invitation, writes the credential and a new generation and inserts the
   activation process. A restart is allowed only
   for a pending identity without an active authenticator. An active or
   deactivated identity is refused: control of an email address never
   touches the factors of an existing identity. Two concurrent first
   redemptions of one address conflict on the unique email (SQLSTATE 23505, a
   conflict, not a retry): one wins, the other is refused and can try again.
2. begin_activation_enrollment (5.4). A preliminary process read avoids key
   service calls for unusable cookies. The verifier seals a seed and submits
   its envelope. The definer rechecks the process and records the pending
   authenticator and its process binding atomically.
3. complete_activation (5.5). The attempt passes the rate limit "mfa_verify"
   first. The verifier reads the bound envelope and checks the submitted TOTP
   in memory. It generates recovery codes and their keyed digests, then calls
   carelog_definer.complete_verified_activation, which takes the locks and the
   fences, completes the process once, moves the identity from pending to
   active, records the TOTP step, activates the authenticator, stores the
   recovery codes, writes the membership or the first platform permission and
   appends a generation. It checks the process binding and factor version
   again under the locks. A refusal rolls everything back. The codes are
   shown only after the commit.
4. accept_invitation (5.6). A signed-in person with an existing identity
   accepts a member invitation addressed to the email of that identity, through
   carelog_definer.accept_verified_invitation, which locks the platform guard,
   then the organization and the account fence. The session is proven inside
   the database by the RAW session token of the same request (SEC-V1-04F-R03C,
   F-03): the function computes its purpose-bound digest and compares it with
   the stored one, so the stored digest never works as a proof, and the
   numeric id never does. Before any database work the raw token is bound to
   the validated session: its digest must equal the digest of the
   SecurityContext, so the session cannot be swapped during the operation. No
   generation is appended: a membership is a grant that authorization reads on
   every request. A replay by the same person after the commit returns the
   same organization through carelog_definer.read_verified_acceptance, which
   only reads and verifies the session exactly like the acceptance.

An invitation is an offer of its inviter. At redemption, at the completion of
the activation and at acceptance, inside the transaction and under the
organization row lock, the inviter must still be an active admin member of the
organization with an active account, and the organization must be active. The
reads that start each step and the definer functions both check it. If the
inviter was demoted, removed or deactivated, or the organization was
deactivated, the invitation is unusable: the answer is the same refusal as for
an unknown token and nothing is written.

Every refusal inside a transaction rolls it back, and the answers of a refused
token do not say why. The user of acceptance comes from the SecurityContext,
never from the request. Raw tokens, codes, passwords and digests are never
logged or put into an error. The raw bytes of a token live only in local
variables of this module until they are sent as a bind parameter.
"""

import hmac
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field

from carelog.database.repositories.activation_bounded_reads import read_activation_process
from carelog.database.repositories.activation_bounded_reads import read_invitation_summary
from carelog.database.repositories.activation_session_proof import (
    call_accept_verified_invitation,
)
from carelog.database.repositories.activation_session_proof import (
    call_read_verified_acceptance,
)
from carelog.database.repositories.activation_verifier_mfa import complete_verified_activation
from carelog.database.repositories.activation_verifier_mfa import read_activation_authenticator
from carelog.database.repositories.activation_verifier_mfa import start_activation_enrollment
from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.database.repositories.call_redeem_invitation import (
    call_redeem_invitation,
)
from carelog.database.repositories.set_local_lock_timeout import (
    set_local_lock_timeout,
)
from carelog.security.authentication_gate import get_capacity_pool
from carelog.security.lifecycle_policy import DEVELOPMENT_LIFECYCLE_POLICY
from carelog.security.lifecycle_policy import LifecyclePolicy
from carelog.security.lifecycle_policy import require_lifecycle_policy
from carelog.security.lifecycle_support import LifecycleUnavailableError
from carelog.security.lifecycle_support import UNAVAILABLE_RECOVERY_KEY
from carelog.security.lifecycle_support import decode_lifecycle_token
from carelog.security.lifecycle_support import document_pins
from carelog.security.lifecycle_support import get_token_account_key
from carelog.security.lifecycle_support import hash_lifecycle_token
from carelog.security.lifecycle_support import hash_new_password_checked
from carelog.security.mfa_enrollment import EnrollmentStartOutcome
from carelog.security.mfa_enrollment import REASON_INVALID_CODE
from carelog.security.mfa_enrollment import REASON_REFUSED as START_REFUSED
from carelog.security.mfa_enrollment import REASON_STARTED
from carelog.security.mfa_enrollment import make_pending_enrollment
from carelog.security.mfa_enrollment import match_pending_seed
from carelog.security.mfa_enrollment import seal_pending_seed
from carelog.security.mfa_policy import AUTHENTICATOR_ID_LIMIT
from carelog.security.mfa_recovery import RecoveryCodeDigester
from carelog.security.mfa_recovery import RecoveryCodeSet
from carelog.security.mfa_recovery import new_recovery_code_batch
from carelog.security.mfa_service import run_rate_limited
from carelog.security.mfa_service import run_rate_limited_with_key
from carelog.security.passwords import DEFAULT_CONFIG
from carelog.security.passwords import PasswordHashingConfig
from carelog.security.rate_limit_policy import PURPOSE_LIFECYCLE_TOKEN
from carelog.security.rate_limit_policy import PURPOSE_MFA_VERIFY
from carelog.security.security_context import SecurityContext
from carelog.security.security_context import get_acceptance_session_digest
from carelog.security.session_policy import DEVELOPMENT_POLICY
from carelog.security.session_policy import SessionPolicy
from carelog.security.session_policy import read_clock
from carelog.security.session_policy import system_clock
from carelog.security.session_service import _run_with_retries
from carelog.security.session_service import arm_statement_timeout
from carelog.security.token_transport import require_safe_token_transport
from carelog.security.tokens import generate_token
from carelog.security.tokens import hash_token
from carelog.security.totp import generate_totp_secret
from carelog.services.account_validation import validate_display_name
from carelog.services.exceptions import InputValidationError

INVITATION_TOKEN_PURPOSE = "invitation"
ACTIVATION_TOKEN_PURPOSE = "activation"
SESSION_TOKEN_PURPOSE = "session"

KIND_MEMBER = "member"
STATE_ACTIVE = "active"

# What a client does with an invitation (the answer of inspect_invitation): a
# new password and a second factor, or the sign-in of an identity that exists.
FLOW_NEW_ACCOUNT = "new_account"
FLOW_EXISTING_ACCOUNT = "existing_account"
SQLSTATE_UNIQUE_VIOLATION = "23505"

# The longest wait of a definer call for one lock (F-04D-5), in milliseconds.
# A longer wait ends the call with SQLSTATE 55P03, a generic 503 that is not
# retried. The legitimate holders of these locks (another redemption, a
# completion, an acceptance, an operator command) finish far sooner.
DEFINER_LOCK_TIMEOUT_MS = 5000

# Internal reasons. They are not for a client.
REASON_REDEEMED = "redeemed"
REASON_ACTIVATED = "activated"
REASON_ACCEPTED = "accepted"
REASON_REFUSED = "refused"
REASON_INVALID_INPUT = "invalid_input"
REASON_WEAK_PASSWORD = "weak_password"
REDEEM_REASONS = (
    REASON_REDEEMED,
    REASON_REFUSED,
    REASON_INVALID_INPUT,
    REASON_WEAK_PASSWORD,
)
ACTIVATE_REASONS = (REASON_ACTIVATED, REASON_REFUSED, REASON_INVALID_CODE)
ACCEPT_REASONS = (REASON_ACCEPTED, REASON_REFUSED)

ARGUMENT_ERROR = "invalid account activation argument"
RESULT_ERROR = "invalid account activation result"


@dataclass(frozen=True, slots=True)
class InvitationSummary:
    """What the holder of an invitation token may see (design 12.1).

    organization_name and role are None for a bootstrap invitation (it has no
    organization). flow is FLOW_EXISTING_ACCOUNT only if the invited address
    belongs to an ACTIVE identity (the person signs in and accepts). A pending
    or deactivated identity, and an address without an identity, are
    FLOW_NEW_ACCOUNT, as in the choice of the notification text when the
    invitation is issued. The invited address itself is never part of it.
    """

    organization_name: str | None
    role: str | None
    flow: str
    expires_at: object

    def __post_init__(self) -> None:
        valid = True
        if self.flow not in (FLOW_NEW_ACCOUNT, FLOW_EXISTING_ACCOUNT):
            valid = False
        if self.organization_name is not None:
            if type(self.organization_name) is not str:
                valid = False
        if self.role is not None:
            if type(self.role) is not str:
                valid = False

        if not valid:
            raise ValueError(RESULT_ERROR)


@dataclass(frozen=True, slots=True)
class ActivationProcess:
    """A new activation process. The token is the only copy, not in the repr."""

    token: str = field(repr=False)
    max_age_seconds: int


@dataclass(frozen=True, slots=True)
class RedemptionOutcome:
    """The answer of redeem_invitation.

    violation is the REASON_ code of the password policy for a weak password,
    otherwise None. It is a fixed code, never a part of the password.
    """

    reason: str
    process: ActivationProcess | None
    violation: str | None = None

    def __post_init__(self) -> None:
        valid = True
        if self.reason not in REDEEM_REASONS:
            valid = False
        elif self.reason == REASON_REDEEMED:
            if type(self.process) is not ActivationProcess:
                valid = False
        elif self.process is not None:
            valid = False

        if not valid:
            raise ValueError(RESULT_ERROR)


@dataclass(frozen=True, slots=True)
class ActivationOutcome:
    """The answer of complete_activation: the recovery codes or a refusal."""

    reason: str
    code_set: RecoveryCodeSet | None

    def __post_init__(self) -> None:
        valid = True
        if self.reason not in ACTIVATE_REASONS:
            valid = False
        elif self.reason == REASON_ACTIVATED:
            if type(self.code_set) is not RecoveryCodeSet:
                valid = False
        elif self.code_set is not None:
            valid = False

        if not valid:
            raise ValueError(RESULT_ERROR)


@dataclass(frozen=True, slots=True)
class AcceptanceOutcome:
    """The answer of accept_invitation: the organization or a refusal."""

    reason: str
    organization_id: int | None
    replayed: bool = False

    def __post_init__(self) -> None:
        valid = True
        if self.reason not in ACCEPT_REASONS:
            valid = False
        elif self.reason == REASON_ACCEPTED:
            if type(self.organization_id) is not int:
                valid = False
        elif self.organization_id is not None:
            valid = False

        if not valid:
            raise ValueError(RESULT_ERROR)


def inspect_invitation(
    invitation_token: object,
    source: object,
    token_limiter: object,
    activation_connect: Callable,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
) -> InvitationSummary | None:
    """Tell the holder of an emailed token what the invitation is for.

    token_limiter is the limiter of the purpose "lifecycle_token": the attempt
    is counted BEFORE the lookup, like a redemption, so the endpoint cannot be
    used to test tokens faster than the other token routes. It is a read: one
    transaction that is rolled back, no marker and no fence is written, and
    nothing is consumed. Returns None, the same for every token that is not
    usable (malformed, unknown, expired, revoked, consumed, inviter no longer an
    admin, organization inactive).
    """
    _check_policy(policy)
    read_clock(clock)

    # A token that is not well formed needs no budget and no work. The digest
    # only keys the rate limiter; the database verifies the raw token itself.
    digest = hash_lifecycle_token(invitation_token, INVITATION_TOKEN_PURPOSE)
    token_bytes = decode_lifecycle_token(invitation_token)
    if digest is None or token_bytes is None:
        return None

    def operation() -> InvitationSummary | None:
        return _inspect(token_bytes, activation_connect, policy)

    return run_rate_limited_with_key(
        token_limiter,
        PURPOSE_LIFECYCLE_TOKEN,
        get_token_account_key(digest),
        source,
        # No password is hashed here: the standard pool is the lightest.
        get_capacity_pool(DEFAULT_CONFIG),
        operation,
    )


def redeem_invitation(
    invitation_token: object,
    display_name: object,
    password: object,
    source: object,
    token_limiter: object,
    activation_connect: Callable,
    blocklist: object,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    lifecycle_policy: LifecyclePolicy = DEVELOPMENT_LIFECYCLE_POLICY,
    clock: Callable = system_clock,
    config: PasswordHashingConfig = DEFAULT_CONFIG,
    *,
    verifier_connect: Callable | None = None,
    acknowledgements: object = None,
) -> RedemptionOutcome:
    """Redeem an invitation for a new or stalled identity (design 5.3).

    token_limiter is the limiter of the purpose "lifecycle_token". The process
    token is in the answer only after the verifier transaction commits. The
    activation connection can only do the invitation preflight. An unknown commit
    result raises SessionCommitUnknownError: the person asks for a new
    invitation, a replay is refused uniformly.
    """
    _check_policy(policy)
    lifecycle = require_lifecycle_policy(lifecycle_policy)
    read_clock(clock)
    if type(config) is not PasswordHashingConfig:
        raise TypeError(ARGUMENT_ERROR)

    # A token that is not well formed needs no budget and no work.
    digest = hash_lifecycle_token(invitation_token, INVITATION_TOKEN_PURPOSE)
    token_bytes = decode_lifecycle_token(invitation_token)
    if digest is None or token_bytes is None:
        return RedemptionOutcome(REASON_REFUSED, None)

    if not callable(verifier_connect) or verifier_connect is activation_connect:
        raise LifecycleUnavailableError("wiring")

    def operation() -> RedemptionOutcome:
        return _redeem(
            token_bytes,
            display_name,
            password,
            activation_connect,
            verifier_connect,
            blocklist,
            policy,
            lifecycle,
            config,
            document_pins(acknowledgements, clock),
        )

    return run_rate_limited_with_key(
        token_limiter,
        PURPOSE_LIFECYCLE_TOKEN,
        get_token_account_key(digest),
        source,
        get_capacity_pool(config),
        operation,
    )


def begin_activation_enrollment(
    process_token: object,
    auth_connect: Callable,
    activation_connect: Callable,
    mfa_connect: Callable,
    key_provider: object,
    scope_id: bytes,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
    *,
    verifier_connect: Callable | None = None,
    token_limiter: object = None,
    source: object = None,
) -> EnrollmentStartOutcome:
    """Seal a first factor and bind it to an open process inside the database.

    token_limiter is the limiter of the purpose "lifecycle_token". The attempt
    is counted BEFORE the process is read (F-R04, R03D-R5 and F9), so the
    endpoint cannot read processes or fill the pending enrollments faster than
    the other token routes. A missing limiter is "unavailable" (503).
    """
    _check_policy(policy)
    require_lifecycle_policy(DEVELOPMENT_LIFECYCLE_POLICY)
    read_clock(clock)

    digest = hash_lifecycle_token(process_token, ACTIVATION_TOKEN_PURPOSE)
    token_bytes = decode_lifecycle_token(process_token)
    if digest is None or token_bytes is None:
        return EnrollmentStartOutcome(START_REFUSED, None)
    if not callable(verifier_connect) or verifier_connect is activation_connect:
        raise LifecycleUnavailableError("wiring")
    if token_limiter is None:
        raise LifecycleUnavailableError("wiring")

    def operation() -> EnrollmentStartOutcome:
        return _begin_enrollment(
            token_bytes, verifier_connect, key_provider, scope_id, policy
        )

    return run_rate_limited_with_key(
        token_limiter,
        PURPOSE_LIFECYCLE_TOKEN,
        get_token_account_key(digest),
        source,
        # No password is hashed here: the standard pool is the lightest.
        get_capacity_pool(DEFAULT_CONFIG),
        operation,
    )


def _begin_enrollment(
    token_bytes: bytes,
    verifier_connect: Callable,
    key_provider: object,
    scope_id: bytes,
    policy: SessionPolicy,
) -> EnrollmentStartOutcome:
    """Run after the rate limiter allowed the attempt."""
    # Avoid key service work for unknown cookies. This read does not
    # authorize writing or determine the identity of the authenticator. It
    # runs on the verifier connection, which already carries the raw process
    # token (SEC-V1-04F-R03D).
    process = _read_process(token_bytes, verifier_connect, policy)
    if process is None or process["is_open"] is not True:
        return EnrollmentStartOutcome(START_REFUSED, None)

    seed = generate_totp_secret()
    authenticator_id = secrets.randbelow(AUTHENTICATOR_ID_LIMIT - 1) + 1
    envelope = seal_pending_seed(key_provider, scope_id, authenticator_id, seed)

    def work(cursor: object) -> tuple:
        _prepare_verifier_call(cursor)
        expiry = start_activation_enrollment(cursor, token_bytes, authenticator_id, envelope)
        return (expiry, expiry is not None)

    expires_at = _run_with_retries(
        verifier_connect, work, policy.max_issue_attempts, arm_statement_timeout=False
    )
    # A refused process or an exceptionally rare ID collision ends this
    # request. Only definite database conflicts are retried by the runner.
    if expires_at is None:
        return EnrollmentStartOutcome(START_REFUSED, None)
    pending = make_pending_enrollment(authenticator_id, expires_at, seed)
    return EnrollmentStartOutcome(REASON_STARTED, pending)


def complete_activation(
    process_token: object,
    authenticator_id: object,
    code: object,
    source: object,
    mfa_limiter: object,
    activation_connect: Callable,
    mfa_connect: Callable,
    key_provider: object,
    scope_id: bytes,
    digester: object,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    lifecycle_policy: LifecyclePolicy = DEVELOPMENT_LIFECYCLE_POLICY,
    clock: Callable = system_clock,
    *,
    verifier_connect: Callable | None = None,
    token_limiter: object = None,
) -> ActivationOutcome:
    """Complete an activation with the first correct TOTP code (design 5.5).

    token_limiter is the limiter of the purpose "lifecycle_token": the attempt
    is counted by the process token BEFORE the process is read (F-R04,
    R03D-R5); a missing limiter is "unavailable" (503). mfa_limiter is the
    limiter of the purpose "mfa_verify", keyed by the account. A missing digester
    (no recovery key) raises LifecycleUnavailableError before anything is read
    or consumed. The recovery codes are in the answer only after the commit
    succeeded; a replay of the process is refused.
    """
    _check_policy(policy)
    lifecycle = require_lifecycle_policy(lifecycle_policy)
    read_clock(clock)
    if type(authenticator_id) is not int:
        raise TypeError(ARGUMENT_ERROR)
    if authenticator_id < 1:
        raise TypeError(ARGUMENT_ERROR)
    if digester is None:
        raise LifecycleUnavailableError(UNAVAILABLE_RECOVERY_KEY)
    if type(digester) is not RecoveryCodeDigester:
        raise TypeError(ARGUMENT_ERROR)

    digest = hash_lifecycle_token(process_token, ACTIVATION_TOKEN_PURPOSE)
    token_bytes = decode_lifecycle_token(process_token)
    if digest is None or token_bytes is None:
        return ActivationOutcome(REASON_REFUSED, None)
    if not callable(verifier_connect) or verifier_connect is activation_connect:
        raise LifecycleUnavailableError("wiring")
    if token_limiter is None:
        raise LifecycleUnavailableError("wiring")

    def token_operation() -> ActivationOutcome:
        return _complete_open_process(
            token_bytes,
            authenticator_id,
            code,
            source,
            mfa_limiter,
            verifier_connect,
            key_provider,
            scope_id,
            digester,
            policy,
            lifecycle.recovery_code_count,
            clock,
        )

    return run_rate_limited_with_key(
        token_limiter,
        PURPOSE_LIFECYCLE_TOKEN,
        get_token_account_key(digest),
        source,
        get_capacity_pool(DEFAULT_CONFIG),
        token_operation,
    )


def _complete_open_process(
    token_bytes: bytes,
    authenticator_id: int,
    code: object,
    source: object,
    mfa_limiter: object,
    verifier_connect: Callable,
    key_provider: object,
    scope_id: bytes,
    digester: object,
    policy: SessionPolicy,
    code_count: int,
    clock: Callable,
) -> ActivationOutcome:
    """Run after the token limiter allowed the attempt."""
    process = _read_process(token_bytes, verifier_connect, policy)
    if process is None:
        return ActivationOutcome(REASON_REFUSED, None)
    if process["is_open"] is not True:
        return ActivationOutcome(REASON_REFUSED, None)
    user_id = process["user_id"]

    def operation() -> ActivationOutcome:
        return _complete(
            token_bytes,
            user_id,
            authenticator_id,
            code,
            verifier_connect,
            key_provider,
            scope_id,
            digester,
            policy,
            code_count,
            clock,
        )

    return run_rate_limited(mfa_limiter, PURPOSE_MFA_VERIFY, user_id, source, operation)


def accept_invitation(
    context: object,
    invitation_token: object,
    source: object,
    token_limiter: object,
    activation_connect: Callable,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    lifecycle_policy: LifecyclePolicy = DEVELOPMENT_LIFECYCLE_POLICY,
    clock: Callable = system_clock,
    *,
    session_token: object,
    acknowledgements: object = None,
) -> AcceptanceOutcome:
    """Accept a member invitation with an existing identity (design 5.6).

    context is the SecurityContext of the request: the identity and the session
    come from it, never from the request. session_token is the raw session
    token of the same request (the session cookie that made the context); the
    database verifies it itself (SEC-V1-04F-R03C). token_limiter is the limiter
    of the purpose "lifecycle_token". The invitation must be addressed to the
    email of this identity (checked by the database). The same person asking
    again after the commit, with a valid session, gets the same organization.
    """
    _check_policy(policy)
    require_lifecycle_policy(lifecycle_policy)
    read_clock(clock)
    if type(context) is not SecurityContext:
        raise TypeError(ARGUMENT_ERROR)

    digest = hash_lifecycle_token(invitation_token, INVITATION_TOKEN_PURPOSE)
    token_bytes = decode_lifecycle_token(invitation_token)
    if digest is None or token_bytes is None:
        return AcceptanceOutcome(REASON_REFUSED, None)

    # A missing or malformed session token needs no budget and no work.
    session_bytes = decode_lifecycle_token(session_token)
    session_digest = hash_lifecycle_token(session_token, SESSION_TOKEN_PURPOSE)
    if session_bytes is None or session_digest is None:
        return AcceptanceOutcome(REASON_REFUSED, None)

    # Bind the raw token to the validated session of the context, so another
    # session cannot be swapped in during the operation. The digest of the
    # context is only this binding value, never a proof for the database.
    bound = hmac.compare_digest(session_digest, get_acceptance_session_digest(context))
    session_digest = None
    if not bound:
        return AcceptanceOutcome(REASON_REFUSED, None)

    def operation() -> AcceptanceOutcome:
        return _accept(
            context, token_bytes, session_bytes, activation_connect, policy,
            document_pins(acknowledgements, clock),
        )

    return run_rate_limited_with_key(
        token_limiter,
        PURPOSE_LIFECYCLE_TOKEN,
        get_token_account_key(digest),
        source,
        # No password is hashed here: the standard pool is the lightest.
        get_capacity_pool(DEFAULT_CONFIG),
        operation,
    )


def _inspect(
    token_bytes: bytes, activation_connect: Callable, policy: SessionPolicy
) -> InvitationSummary | None:
    """Run after the rate limiter allowed the attempt (a read only)."""

    def work(cursor: object) -> tuple:
        # Before the raw token is bound: the lock timeout, the transport
        # guard and the statement timeout, in this order.
        _prepare_verifier_call(cursor)
        invitation = read_invitation_summary(cursor, token_bytes)
        if invitation is None:
            return (None, False)
        if invitation["is_open"] is not True:
            return (None, False)

        # A member invitation of an organization that is not active is
        # unusable (the redemption refuses it under the organization lock).
        is_member = invitation["kind"] == KIND_MEMBER
        if is_member:
            if invitation["organization_is_active"] is not True:
                return (None, False)

        # Only an active identity signs in and accepts. Every other state,
        # and no identity at all, is the flow of a new account. The database
        # tells only whether the invited address has an ACTIVE identity.
        flow = FLOW_NEW_ACCOUNT
        if invitation["account_is_active"] is True:
            flow = FLOW_EXISTING_ACCOUNT

        organization_name = None
        role = None
        if is_member:
            organization_name = invitation["organization_name"]
            role = invitation["role"]

        summary = InvitationSummary(
            organization_name, role, flow, invitation["expires_at"]
        )
        # Nothing was written: the transaction is not committed.
        return (summary, False)

    return _run_with_retries(
        activation_connect, work, policy.max_issue_attempts, arm_statement_timeout=False
    )


def _redeem(
    token_bytes: bytes,
    display_name: object,
    password: object,
    activation_connect: Callable,
    verifier_connect: Callable,
    blocklist: object,
    policy: SessionPolicy,
    lifecycle: LifecyclePolicy,
    config: PasswordHashingConfig,
    documents: tuple[str, str, str, str],
) -> RedemptionOutcome:
    """Run after the rate limiter allowed the attempt."""
    name = None
    invalid_name = False
    try:
        name = validate_display_name(display_name)
    except InputValidationError:
        invalid_name = True
    if invalid_name:
        return RedemptionOutcome(REASON_INVALID_INPUT, None)

    # An unusable invitation is refused before Argon2id starts. A bounded
    # read with the raw token on the activation connection, not
    # authoritative: the redemption decides again under its locks.
    def read_work(cursor: object) -> tuple:
        _prepare_verifier_call(cursor)
        return (read_invitation_summary(cursor, token_bytes), False)

    invitation = _run_with_retries(
        activation_connect, read_work, policy.max_issue_attempts, arm_statement_timeout=False
    )
    if invitation is None:
        return RedemptionOutcome(REASON_REFUSED, None)
    if invitation["is_open"] is not True:
        return RedemptionOutcome(REASON_REFUSED, None)

    # No connection is open while the password is hashed.
    verifier, violation = hash_new_password_checked(password, blocklist, config)
    password = None
    if violation is not None:
        return RedemptionOutcome(REASON_WEAK_PASSWORD, None, violation)

    process_token = generate_token()
    process_digest = hash_token(process_token, purpose=ACTIVATION_TOKEN_PURPOSE)
    lifetime_seconds = int(lifecycle.activation_process_lifetime.total_seconds())

    def work(cursor: object) -> tuple:
        # Every lock wait of the call is bounded (55P03 is a 503).
        set_local_lock_timeout(cursor, DEFINER_LOCK_TIMEOUT_MS)

        # Protect the raw token and verifier on this connection before
        # sending them as bind parameters.
        require_safe_token_transport(cursor)

        # The statement timeout of the time budget (SEC-V1-04D-R4B), armed
        # only after the guard, which demands statement_timeout 0.
        arm_statement_timeout(cursor)

        # The definer revalidates the invitation after taking the locks and
        # atomically binds the credential to the identity and process.
        created = None
        conflict = False
        try:
            created = call_redeem_invitation(
                cursor, token_bytes, name, verifier, process_digest, lifetime_seconds, documents
            )
        except AuthStatementError as error:
            if error.sqlstate != SQLSTATE_UNIQUE_VIOLATION:
                raise
            conflict = True
        # A concurrent redemption of the same address or invitation won. This
        # one is refused, and a new try finds the identity pending.
        if conflict:
            return (REASON_REFUSED, False)
        if created is None:
            return (REASON_REFUSED, False)
        return (REASON_REDEEMED, True)

    reason = _run_with_retries(
        verifier_connect, work, policy.max_issue_attempts, arm_statement_timeout=False
    )
    verifier = None
    if reason != REASON_REDEEMED:
        return RedemptionOutcome(REASON_REFUSED, None)
    return RedemptionOutcome(
        REASON_REDEEMED, ActivationProcess(process_token, lifetime_seconds)
    )


def _prepare_verifier_call(cursor: object) -> None:
    # Before any raw token is bound to a definer call, on the verifier or the
    # activation connection: bound lock waits (55P03 is a 503), the transport
    # guard (or 503, nothing is sent), then the statement timeout of the time
    # budget, armed only after the guard, which demands statement_timeout 0.
    set_local_lock_timeout(cursor, DEFINER_LOCK_TIMEOUT_MS)
    require_safe_token_transport(cursor)
    arm_statement_timeout(cursor)


def _complete(
    token_bytes: bytes,
    user_id: int,
    authenticator_id: int,
    code: object,
    verifier_connect: Callable,
    key_provider: object,
    scope_id: bytes,
    digester: object,
    policy: SessionPolicy,
    code_count: int,
    clock: Callable,
) -> ActivationOutcome:
    """Run after the rate limiter allowed the attempt."""
    now = read_clock(clock)

    def read_work(cursor: object) -> tuple:
        _prepare_verifier_call(cursor)
        return (read_activation_authenticator(cursor, token_bytes, authenticator_id), False)

    stored = _run_with_retries(
        verifier_connect, read_work, policy.max_issue_attempts, arm_statement_timeout=False
    )
    if stored is None or stored["user_id"] != user_id:
        return ActivationOutcome(REASON_REFUSED, None)
    # The verifier's own read is the authority for the identity and the
    # pending factor. The preflight identity only keyed the rate limiter.
    verified_user_id = stored["user_id"]
    factor_version = stored["version"]
    # The recovery key version is compared BEFORE the code is judged
    # (SEC-V1-04 F3): with a stale key the request ends as "unavailable"
    # without telling whether the code was right.
    material_version = digester.material_version
    if stored["material_version"] != material_version:
        raise LifecycleUnavailableError(UNAVAILABLE_RECOVERY_KEY)
    step = match_pending_seed(stored, code, now, key_provider, scope_id)
    if step is None:
        return ActivationOutcome(REASON_INVALID_CODE, None)
    codes, digests = new_recovery_code_batch(verified_user_id, digester, code_count)
    code_digests = list(digests)

    def work(cursor: object) -> tuple:
        _prepare_verifier_call(cursor)
        # The definer revalidates the process, bound authenticator version,
        # unused step and recovery key version after taking the fences.
        activated = None
        conflict = False
        try:
            activated = complete_verified_activation(
                cursor, token_bytes, authenticator_id, factor_version, step,
                material_version, code_digests,
            )
        except AuthStatementError as error:
            if error.sqlstate != SQLSTATE_UNIQUE_VIOLATION:
                raise
            conflict = True
        if conflict:
            return (REASON_REFUSED, False)
        if activated is None:
            return (REASON_REFUSED, False)
        if activated != verified_user_id:
            return (REASON_REFUSED, False)
        return (REASON_ACTIVATED, True)

    reason = _run_with_retries(
        verifier_connect, work, policy.max_issue_attempts, arm_statement_timeout=False
    )
    if reason != REASON_ACTIVATED:
        return ActivationOutcome(REASON_REFUSED, None)
    return ActivationOutcome(REASON_ACTIVATED, RecoveryCodeSet(tuple(codes)))


def _accept(
    context: SecurityContext,
    token_bytes: bytes,
    session_bytes: bytes,
    activation_connect: Callable,
    policy: SessionPolicy,
    documents: tuple[str, str, str, str],
) -> AcceptanceOutcome:
    """Run after the rate limiter allowed the attempt."""
    user_id = context.user_id

    def work(cursor: object) -> tuple:
        # 1. Before any raw token is bound: the lock timeout, the transport
        # guard and the statement timeout, in this order.
        _prepare_verifier_call(cursor)

        # 2. The invitation (not authoritative), a bounded read with the raw
        # invitation token.
        invitation = read_invitation_summary(cursor, token_bytes)
        if invitation is None:
            return (None, False)
        if invitation["kind"] != KIND_MEMBER:
            return (None, False)

        if invitation["is_open"] is not True:
            # 3. A replay by the same person after the commit. The definer
            # function only reads and verifies the raw invitation and session
            # tokens like the acceptance. Nothing is written or committed.
            replayed = call_read_verified_acceptance(
                cursor, token_bytes, user_id, session_bytes
            )
            if replayed is None:
                return (None, False)
            return ((replayed, True), False)

        # 4. One call: the platform guard, the organization lock, the account
        # fence, the verification of the raw session token, the consumption by
        # this identity and the membership (design 20.2.3).
        organization_id = None
        conflict = False
        try:
            organization_id = call_accept_verified_invitation(
                cursor, token_bytes, user_id, session_bytes, documents
            )
        except AuthStatementError as error:
            if error.sqlstate != SQLSTATE_UNIQUE_VIOLATION:
                raise
            conflict = True
        if conflict:
            return (None, False)
        if organization_id is None:
            return (None, False)
        return ((organization_id, False), True)

    result = _run_with_retries(
        activation_connect, work, policy.max_issue_attempts, arm_statement_timeout=False
    )
    if result is None:
        return AcceptanceOutcome(REASON_REFUSED, None)
    return AcceptanceOutcome(REASON_ACCEPTED, result[0], result[1])


def _read_process(
    token_bytes: bytes, verifier_connect: Callable, policy: SessionPolicy
) -> dict | None:
    """Read the identity and state of a process by its raw token.

    Not authoritative. A bounded definer read on the verifier connection
    (SEC-V1-04F-R03D): only the user id and whether the process is open.
    """

    def work(cursor: object) -> tuple:
        _prepare_verifier_call(cursor)
        return (read_activation_process(cursor, token_bytes), False)

    return _run_with_retries(
        verifier_connect, work, policy.max_issue_attempts, arm_statement_timeout=False
    )


def _check_policy(policy: object) -> None:
    if type(policy) is not SessionPolicy:
        raise ValueError(ARGUMENT_ERROR)
