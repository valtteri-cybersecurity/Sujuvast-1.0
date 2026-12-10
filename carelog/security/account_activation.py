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

The four steps, each with its own transaction of the "activation" capability.
Every write of steps 1, 3 and 4 is done by a SECURITY DEFINER function of the
schema carelog_definer (migration v024, design section 20). The function
receives the RAW token as a bind parameter, computes its digest inside the
database, takes the locks of design 5.1 in their order and then decides and
writes in ONE statement and one snapshot. The capability itself has only
reads and EXECUTE on the functions (no direct table write, SEC-V1-04D-R1B), so
a compromised activation runtime cannot forge a process, a completion, a
credential, a factor, a membership or a platform permission, and cannot
reserve an address with a users row of its own. The reads before
a call are not authoritative: they only choose an early uniform refusal or a
503. Before every call require_safe_token_transport checks, on the same
cursor, that the token cannot be logged by the server or sent unencrypted in
production (the bounded exception of invariant 7).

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
   made. ONE transaction then reads the invitation again and calls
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
2. begin_activation_enrollment (5.4). The process token (a cookie) is checked
   with a read, then the first pending authenticator is started through the
   TrustedActivationAuthorization of mfa_enrollment, made here and nowhere else.
3. complete_activation (5.5). The attempt passes the rate limit "mfa_verify"
   first. The first TOTP code and the new recovery codes are made before the
   transaction (a missing recovery key raises LifecycleUnavailableError). ONE
   transaction reads the process and the current recovery key version (a
   stale runtime key is a 503) and calls
   carelog_definer.complete_account_activation, which takes the locks and the
   fences, completes the process once, moves the identity from pending to
   active, records the TOTP step, activates the authenticator, stores the
   recovery codes, writes the membership or the first platform permission and
   appends a generation. A refusal rolls everything back and consumes
   nothing; if the process is still open after a refusal the answer is
   "invalid code" (try again). The codes are shown only after the commit.
4. accept_invitation (5.6). A signed-in person with an existing identity
   accepts a member invitation addressed to the email of that identity, through
   carelog_definer.accept_invitation, which locks the platform guard, then the
   organization and the account fence. No generation is appended: a membership
   is a grant that authorization reads on every request. A replay by the same
   person after the commit returns the same organization.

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

from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field

from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.database.repositories.call_accept_invitation import (
    call_accept_invitation,
)
from carelog.database.repositories.call_complete_account_activation import (
    call_complete_account_activation,
)
from carelog.database.repositories.call_redeem_invitation import (
    call_redeem_invitation,
)
from carelog.database.repositories.select_account_activation import (
    select_account_activation,
)
from carelog.database.repositories.select_current_recovery_key_version import (
    select_current_recovery_key_version,
)
from carelog.database.repositories.select_invitation_acceptance import (
    select_invitation_acceptance,
)
from carelog.database.repositories.select_invitation_by_digest import (
    select_invitation_by_digest,
)
from carelog.database.repositories.select_user_by_email_key import (
    select_user_by_email_key,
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
from carelog.security.lifecycle_support import get_token_account_key
from carelog.security.lifecycle_support import hash_lifecycle_token
from carelog.security.lifecycle_support import hash_new_password_checked
from carelog.security.mfa_enrollment import EnrollmentStartOutcome
from carelog.security.mfa_enrollment import REASON_INVALID_CODE
from carelog.security.mfa_enrollment import REASON_REFUSED as START_REFUSED
from carelog.security.mfa_enrollment import _issue_activation_authorization
from carelog.security.mfa_enrollment import begin_first_enrollment
from carelog.security.mfa_enrollment import check_pending_code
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
from carelog.security.session_policy import DEVELOPMENT_POLICY
from carelog.security.session_policy import SessionPolicy
from carelog.security.session_policy import read_clock
from carelog.security.session_policy import system_clock
from carelog.security.session_service import _run_with_retries
from carelog.security.session_service import arm_statement_timeout
from carelog.security.token_transport import require_safe_token_transport
from carelog.security.tokens import generate_token
from carelog.security.tokens import hash_token
from carelog.services.account_validation import validate_display_name
from carelog.services.exceptions import InputValidationError

INVITATION_TOKEN_PURPOSE = "invitation"
ACTIVATION_TOKEN_PURPOSE = "activation"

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

    # A token that is not well formed needs no budget and no work.
    digest = hash_lifecycle_token(invitation_token, INVITATION_TOKEN_PURPOSE)
    if digest is None:
        return None

    def operation() -> InvitationSummary | None:
        return _inspect(digest, activation_connect, policy)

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
) -> RedemptionOutcome:
    """Redeem an invitation for a new or stalled identity (design 5.3).

    token_limiter is the limiter of the purpose "lifecycle_token". The process
    token is in the answer only after the commit succeeded. An unknown commit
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

    def operation() -> RedemptionOutcome:
        return _redeem(
            digest,
            token_bytes,
            display_name,
            password,
            activation_connect,
            blocklist,
            policy,
            lifecycle,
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


def begin_activation_enrollment(
    process_token: object,
    auth_connect: Callable,
    activation_connect: Callable,
    mfa_connect: Callable,
    key_provider: object,
    scope_id: bytes,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
) -> EnrollmentStartOutcome:
    """Start the first authenticator of an identity with an open process.

    The process (open, current generation and credential, identity pending) is
    read with the "activation" capability. The authorization is made here, for
    the user of that process only. The database re-checks everything when the
    activation is completed: the authorization is not proof.
    """
    _check_policy(policy)
    read_clock(clock)

    digest = hash_lifecycle_token(process_token, ACTIVATION_TOKEN_PURPOSE)
    if digest is None:
        return EnrollmentStartOutcome(START_REFUSED, None)

    process = _read_process(digest, activation_connect, policy)
    if process is None:
        return EnrollmentStartOutcome(START_REFUSED, None)
    if process["is_open"] is not True:
        return EnrollmentStartOutcome(START_REFUSED, None)

    authorization = _issue_activation_authorization(process["user_id"])
    return begin_first_enrollment(
        authorization, auth_connect, mfa_connect, key_provider, scope_id, policy, clock
    )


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
) -> ActivationOutcome:
    """Complete an activation with the first correct TOTP code (design 5.5).

    mfa_limiter is the limiter of the purpose "mfa_verify". A missing digester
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
    process = _read_process(digest, activation_connect, policy)
    if process is None:
        return ActivationOutcome(REASON_REFUSED, None)
    if process["is_open"] is not True:
        return ActivationOutcome(REASON_REFUSED, None)
    user_id = process["user_id"]

    def operation() -> ActivationOutcome:
        return _complete(
            digest,
            token_bytes,
            user_id,
            authenticator_id,
            code,
            activation_connect,
            mfa_connect,
            key_provider,
            scope_id,
            digester,
            policy,
            lifecycle.recovery_code_count,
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
) -> AcceptanceOutcome:
    """Accept a member invitation with an existing identity (design 5.6).

    context is the SecurityContext of the request: the identity and the session
    come from it, never from the request. token_limiter is the limiter of the
    purpose "lifecycle_token". The invitation must be addressed to the email of
    this identity (checked by the database). The same person asking again after
    the commit gets the same organization.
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

    def operation() -> AcceptanceOutcome:
        return _accept(context, digest, token_bytes, activation_connect, policy)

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
    digest: bytes, activation_connect: Callable, policy: SessionPolicy
) -> InvitationSummary | None:
    """Run after the rate limiter allowed the attempt (a read only)."""

    def work(cursor: object) -> tuple:
        invitation = select_invitation_by_digest(cursor, digest)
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
        # and no identity at all, is the flow of a new account.
        flow = FLOW_NEW_ACCOUNT
        account = select_user_by_email_key(cursor, invitation["email_key"])
        if account is not None:
            if account["lifecycle_state"] == STATE_ACTIVE:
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

    return _run_with_retries(activation_connect, work, policy.max_issue_attempts)


def _redeem(
    digest: bytes,
    token_bytes: bytes,
    display_name: object,
    password: object,
    activation_connect: Callable,
    blocklist: object,
    policy: SessionPolicy,
    lifecycle: LifecyclePolicy,
    config: PasswordHashingConfig,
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

    # An unusable invitation is refused before Argon2id starts.
    def read_work(cursor: object) -> tuple:
        return (select_invitation_by_digest(cursor, digest), False)

    invitation = _run_with_retries(activation_connect, read_work, policy.max_issue_attempts)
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
        # 1. The invitation again (not authoritative): an early uniform
        # refusal without sending the token.
        found = select_invitation_by_digest(cursor, digest)
        if found is None:
            return (REASON_REFUSED, False)
        if found["is_open"] is not True:
            return (REASON_REFUSED, False)

        # 2. Every lock wait of the call is bounded (55P03 is a 503).
        set_local_lock_timeout(cursor, DEFINER_LOCK_TIMEOUT_MS)

        # 3. The token may be sent on this cursor (or 503, nothing is sent).
        # The last check before the call.
        require_safe_token_transport(cursor)

        # 3b. The statement timeout of the time budget (SEC-V1-04D-R4B), armed
        # only after the guard, which demands statement_timeout 0.
        arm_statement_timeout(cursor)

        # 4. One call: the locks, the identity, the consumption, the
        # credential, the generation and the process (design 20.2.1).
        created = None
        conflict = False
        try:
            created = call_redeem_invitation(
                cursor, token_bytes, name, verifier, process_digest, lifetime_seconds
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
        activation_connect, work, policy.max_issue_attempts, arm_statement_timeout=False
    )
    verifier = None
    if reason != REASON_REDEEMED:
        return RedemptionOutcome(REASON_REFUSED, None)
    return RedemptionOutcome(
        REASON_REDEEMED, ActivationProcess(process_token, lifetime_seconds)
    )


def _complete(
    digest: bytes,
    token_bytes: bytes,
    user_id: int,
    authenticator_id: int,
    code: object,
    activation_connect: Callable,
    mfa_connect: Callable,
    key_provider: object,
    scope_id: bytes,
    digester: object,
    policy: SessionPolicy,
    code_count: int,
    clock: Callable,
) -> ActivationOutcome:
    """Run after the rate limiter allowed the attempt."""
    failure, step = check_pending_code(
        user_id, authenticator_id, code, mfa_connect, key_provider, scope_id, policy, clock
    )
    if failure == REASON_INVALID_CODE:
        return ActivationOutcome(REASON_INVALID_CODE, None)
    if failure is not None:
        return ActivationOutcome(REASON_REFUSED, None)

    codes, digests = new_recovery_code_batch(user_id, digester, code_count)
    material_version = digester.material_version
    code_digests = []
    for code_digest in digests:
        code_digests.append(code_digest)

    def work(cursor: object) -> tuple:
        # 1. The process and its invitation (not authoritative).
        process = select_account_activation(cursor, digest)
        if process is None:
            return (REASON_REFUSED, False)
        if process["is_open"] is not True:
            return (REASON_REFUSED, False)
        if process["user_id"] != user_id:
            return (REASON_REFUSED, False)

        # 2. A stale recovery key of the runtime is a 503 before the token is
        # sent (restart the application after a rotation). Not authoritative:
        # the function compares the version again after the platform guard.
        if select_current_recovery_key_version(cursor) != material_version:
            raise LifecycleUnavailableError(UNAVAILABLE_RECOVERY_KEY)

        # 3. Every lock wait of the call is bounded (55P03 is a 503).
        set_local_lock_timeout(cursor, DEFINER_LOCK_TIMEOUT_MS)

        # 4. The token may be sent on this cursor (or 503, nothing is sent).
        # The last check before the call.
        require_safe_token_transport(cursor)

        # 4b. The statement timeout of the time budget (SEC-V1-04D-R4B), armed
        # only after the guard, which demands statement_timeout 0.
        arm_statement_timeout(cursor)

        # 5. One call: the locks, the fences, the single use of the process,
        # pending -> active, the TOTP step, the authenticator, the recovery
        # codes, the membership or the first platform permission and a new
        # generation (design 20.2.2).
        activated = None
        conflict = False
        try:
            activated = call_complete_account_activation(
                cursor, token_bytes, authenticator_id, step, material_version, code_digests
            )
        except AuthStatementError as error:
            if error.sqlstate != SQLSTATE_UNIQUE_VIOLATION:
                raise
            conflict = True
        if conflict:
            return (REASON_REFUSED, False)

        if activated is None:
            # The function does not say what failed. If the process is still
            # open, the code (its step or the authenticator) was the problem
            # and the person may try again. The read tells the holder of the
            # cookie nothing new, and everything is rolled back.
            again = select_account_activation(cursor, digest)
            if again is not None:
                if again["is_open"] is True:
                    return (REASON_INVALID_CODE, False)
            return (REASON_REFUSED, False)

        if activated != user_id:
            return (REASON_REFUSED, False)
        return (REASON_ACTIVATED, True)

    reason = _run_with_retries(
        activation_connect, work, policy.max_issue_attempts, arm_statement_timeout=False
    )
    if reason == REASON_INVALID_CODE:
        return ActivationOutcome(REASON_INVALID_CODE, None)
    if reason != REASON_ACTIVATED:
        return ActivationOutcome(REASON_REFUSED, None)
    return ActivationOutcome(REASON_ACTIVATED, RecoveryCodeSet(tuple(codes)))


def _accept(
    context: SecurityContext,
    digest: bytes,
    token_bytes: bytes,
    activation_connect: Callable,
    policy: SessionPolicy,
) -> AcceptanceOutcome:
    """Run after the rate limiter allowed the attempt."""
    user_id = context.user_id
    session_id = context.session_id

    def work(cursor: object) -> tuple:
        # 1. The invitation (not authoritative).
        invitation = select_invitation_by_digest(cursor, digest)
        if invitation is None:
            return (None, False)
        if invitation["kind"] != KIND_MEMBER:
            return (None, False)
        if invitation["is_open"] is not True:
            # A replay by the same person after the commit.
            replayed = select_invitation_acceptance(cursor, digest, user_id)
            if replayed is None:
                return (None, False)
            return ((replayed, True), False)

        # 2. Every lock wait of the call is bounded (55P03 is a 503).
        set_local_lock_timeout(cursor, DEFINER_LOCK_TIMEOUT_MS)

        # 3. The token may be sent on this cursor (or 503, nothing is sent).
        # The last check before the call.
        require_safe_token_transport(cursor)

        # 3b. The statement timeout of the time budget (SEC-V1-04D-R4B), armed
        # only after the guard, which demands statement_timeout 0.
        arm_statement_timeout(cursor)

        # 4. One call: the platform guard, the organization lock, the account
        # fence, the consumption by this identity and session, and the
        # membership (design 20.2.3).
        organization_id = None
        conflict = False
        try:
            organization_id = call_accept_invitation(
                cursor, token_bytes, user_id, session_id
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
    digest: bytes, activation_connect: Callable, policy: SessionPolicy
) -> dict | None:
    """Read an activation process by its digest. Not authoritative."""

    def work(cursor: object) -> tuple:
        return (select_account_activation(cursor, digest), False)

    return _run_with_retries(activation_connect, work, policy.max_issue_attempts)


def _check_policy(policy: object) -> None:
    if type(policy) is not SessionPolicy:
        raise ValueError(ARGUMENT_ERROR)
