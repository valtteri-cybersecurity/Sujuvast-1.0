"""The facade of the account lifecycle endpoints (SEC-V1-04 P4, design 12).

The API layer must not name a key-holding or token-making type of this package
(see the crypto boundary test), and it must not know which security service,
limiter, connection or digester a step needs. LifecycleApi is the one object
that the API layer holds, opaque, in SecurityRuntime.lifecycle. Its methods take
the runtime (a duck typed object: only the attributes below are read), call the
services of this package with the parts of the runtime and give back only plain
results: the value that the endpoint shows, or None for the one uniform refusal.

Rules that the facade keeps for every method:

- It is stateless. It keeps no cache, lock, connection, key or secret, and a
  method runs the same on every instance of the application.
- A part of the wiring that is missing (a limiter, a connection factory, the
  recovery digester) raises LifecycleUnavailableError, which the API layer
  answers with the generic temporary failure (503). Nothing is skipped and
  nothing is replaced by a default: there is no path without the rate limit,
  without the second factor or without the recovery key.
- A refusal of a token, a proof or a code is None (the API layer answers one
  uniform 401). A password or a name that the policy refuses is an
  InputValidationError (422); a missing or spent step-up proof is a
  StepUpRequiredError (403). The services decide, this module only maps.
- A notification (a security notice or a reset link) is sent only after the
  change was committed, through the notifier of the runtime. A delivery failure
  never changes the committed change or the answer.
- The password reset link is sent by the reset service itself, inside the
  response floor: request_password_reset does all its work, including the
  send, before it returns, with no connection and no rate limit lease held. The
  time of the answer is the same for every address as long as the work and the
  send stay below the floor, and nothing runs after the response (a serverless
  environment can be frozen then).
- Raw tokens, passwords, codes and seeds stay in the arguments of one call.
  Nothing here logs or stores them, and no repr shows them.
"""

from dataclasses import dataclass

from carelog.database.repositories.select_mfa_status import select_mfa_status
from carelog.notifications.provider import KIND_SECURITY_MFA_CHANGED
from carelog.notifications.provider import KIND_SECURITY_PASSWORD_CHANGED
from carelog.notifications.provider import KIND_SECURITY_RECOVERY_CODE_USED
from carelog.security import acceptance_documents
from carelog.security import account_activation
from carelog.security import mfa_challenge_lookup
from carelog.security import mfa_enrollment
from carelog.security import mfa_recovery
from carelog.security import password_change
from carelog.security import password_reset
from carelog.security import step_up
from carelog.security.lifecycle_policy import STEP_UP_PURPOSES
from carelog.security.lifecycle_support import LifecycleUnavailableError
from carelog.security.lifecycle_support import approved_documents
from carelog.security.password_policy import DEFAULT_BLOCKLIST
from carelog.security.security_context import SecurityContext
from carelog.security.session_policy import read_clock
from carelog.security.session_service import _run_with_retries
from carelog.services.exceptions import InputValidationError
from carelog.services.exceptions import StepUpRequiredError

# The internal code of LifecycleUnavailableError for a part of the wiring that
# is missing.
UNAVAILABLE_WIRING = "wiring"

INVALID_INPUT_MESSAGE = "Invalid input"
STEP_UP_REQUIRED_MESSAGE = "Step-up required"
ARGUMENT_ERROR = "invalid lifecycle argument"


@dataclass(frozen=True, slots=True)
class MfaStatus:
    """What the owner of an account may see of the second factor.

    Counts and a flag only: never a seed, a digest or a code.
    """

    authenticator_active: bool
    recovery_codes_remaining: int


@dataclass(frozen=True, slots=True)
class RecoveryRedemption:
    """The answer of redeem_recovery.

    proof is the recovery proof (a token and an expiry time) or None.
    challenge_open is False when the login challenge of the request was
    absent, unknown or expired, so the API layer removes the useless cookie. A
    wrong code leaves it True: nothing was consumed, and the person can try
    again.
    """

    proof: object | None
    challenge_open: bool


class LifecycleApi:
    """The stateless facade of the lifecycle endpoints. See the module text."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "LifecycleApi()"

    # INVITATION, ACTIVATION

    def inspect_invitation(
        self, runtime: object, invitation_token: object, source: object
    ) -> object | None:
        """Show the holder of an emailed token what the invitation is for.

        Returns the InvitationSummary (organization, role, flow, expiry) or
        None for a token that is not usable. It only reads.
        """
        return account_activation.inspect_invitation(
            invitation_token,
            source,
            _need(runtime.lifecycle_token_limiter),
            _need(runtime.activation_connect),
            runtime.session_policy,
            clock=runtime.clock,
        )

    def accepted_document_versions(self, runtime: object) -> tuple:
        """Return only backend-pinned, non-secret document metadata."""
        if not acceptance_documents.PRODUCTION_DOCUMENT_REGISTRY:
            return ()
        versions = []
        for document in approved_documents(runtime.clock):
            versions.append(
                {
                    "document_id": document.document_id,
                    "document_type": document.document_type,
                    "version": document.version,
                    "effective_at": document.effective_at,
                    "content_sha256": document.content_sha256,
                    "immutable_reference": document.immutable_reference,
                }
            )
        return tuple(versions)

    def redeem_invitation(
        self,
        runtime: object,
        invitation_token: object,
        display_name: object,
        password: object,
        source: object,
        acknowledgements: object = None,
    ) -> object | None:
        """Redeem an emailed invitation. Returns the activation process or None.

        The process has a token and a lifetime in seconds. A name or a password
        that the policy refuses is an InputValidationError.
        """
        if not acceptance_documents.PRODUCTION_DOCUMENT_REGISTRY:
            raise LifecycleUnavailableError(UNAVAILABLE_WIRING)
        outcome = account_activation.redeem_invitation(
            invitation_token,
            display_name,
            password,
            source,
            _need(runtime.lifecycle_token_limiter),
            _need(runtime.activation_connect),
            DEFAULT_BLOCKLIST,
            runtime.session_policy,
            clock=runtime.clock,
            verifier_connect=_need(runtime.activation_verifier_connect),
            acknowledgements=acknowledgements,
        )
        if outcome.reason == account_activation.REASON_INVALID_INPUT:
            raise InputValidationError(INVALID_INPUT_MESSAGE)
        if outcome.reason == account_activation.REASON_WEAK_PASSWORD:
            raise InputValidationError(INVALID_INPUT_MESSAGE)
        return outcome.process

    def begin_activation_enrollment(
        self, runtime: object, process_token: object, source: object
    ) -> object | None:
        """Start the first authenticator of an open activation, or None."""
        outcome = account_activation.begin_activation_enrollment(
            process_token,
            runtime.auth_connect,
            _need(runtime.activation_connect),
            runtime.mfa_connect,
            runtime.key_provider,
            runtime.scope_id,
            runtime.session_policy,
            runtime.clock,
            verifier_connect=_need(runtime.activation_verifier_connect),
            token_limiter=_need(runtime.lifecycle_token_limiter),
            source=source,
        )
        return outcome.pending

    def complete_activation(
        self,
        runtime: object,
        process_token: object,
        authenticator_id: object,
        code: object,
        source: object,
    ) -> object | None:
        """Complete an activation. Returns the recovery code set or None.

        A missing recovery key is LifecycleUnavailableError before anything is
        consumed.
        """
        outcome = account_activation.complete_activation(
            process_token,
            authenticator_id,
            code,
            source,
            _need(runtime.mfa_limiter),
            _need(runtime.activation_connect),
            runtime.mfa_connect,
            runtime.key_provider,
            runtime.scope_id,
            runtime.recovery_digester,
            runtime.session_policy,
            clock=runtime.clock,
            verifier_connect=_need(runtime.activation_verifier_connect),
            token_limiter=_need(runtime.lifecycle_token_limiter),
        )
        return outcome.code_set

    def accept_invitation(
        self,
        runtime: object,
        context: object,
        invitation_token: object,
        source: object,
        session_token: object,
        acknowledgements: object = None,
    ) -> int | None:
        """Accept a member invitation with the signed-in identity.

        Returns the organization id or None. The identity comes from the
        security context, never from the request. session_token is the raw
        session token of the same request; the database verifies it.
        """
        outcome = account_activation.accept_invitation(
            context,
            invitation_token,
            source,
            _need(runtime.lifecycle_token_limiter),
            _need(runtime.activation_connect),
            runtime.session_policy,
            clock=runtime.clock,
            session_token=session_token,
            acknowledgements=acknowledgements,
        )
        return outcome.organization_id

    # PASSWORD RESET

    def request_password_reset(
        self, runtime: object, email: object, source: object
    ) -> None:
        """Start a password reset. The link is sent inside this call.

        The result is always None: nothing in it says whether the address had
        an account. The reset service sends the link after the commit, with
        no connection or lease open and inside its response floor, so the
        API layer answers 202 for every address after the same time. A
        delivery failure is not shown (the notifier returns False and logs a
        fixed line).
        """
        notifier = runtime.notifier
        directory_connect = runtime.directory_connect

        def deliver(user_id: int, token: str, expires_at: object) -> None:
            if notifier is None:
                return
            # The notifier never raises: a failed delivery only returns False.
            notifier.send_password_reset_for_user(
                user_id, token, expires_at, directory_connect
            )

        password_reset.request_password_reset(
            email,
            source,
            _need(runtime.password_reset_limiter),
            runtime.directory_connect,
            _need(runtime.recovery_connect),
            runtime.session_policy,
            clock=runtime.clock,
            deliver=deliver,
        )
        return None

    def complete_password_reset(
        self,
        runtime: object,
        reset_token: object,
        new_password: object,
        totp_code: object,
        recovery_code: object,
        source: object,
    ) -> bool:
        """Complete a reset with exactly one second factor. True if it was done.

        No session is issued. A password that the policy refuses is an
        InputValidationError. After the commit the owner gets a notice, and a
        second one when a recovery code was used.
        """
        outcome = password_reset.complete_password_reset(
            reset_token,
            new_password,
            totp_code,
            recovery_code,
            source,
            _need(runtime.lifecycle_token_limiter),
            _need(runtime.mfa_limiter),
            _need(runtime.recovery_limiter),
            _need(runtime.recovery_connect),
            runtime.mfa_connect,
            runtime.key_provider,
            runtime.scope_id,
            runtime.recovery_digester,
            DEFAULT_BLOCKLIST,
            runtime.session_policy,
            clock=runtime.clock,
        )
        if outcome.reason == password_reset.REASON_WEAK_PASSWORD:
            raise InputValidationError(INVALID_INPUT_MESSAGE)
        if not outcome.completed:
            return False
        _send_notice(runtime, KIND_SECURITY_PASSWORD_CHANGED, outcome.user_id)
        if outcome.used_recovery_code:
            _send_notice(runtime, KIND_SECURITY_RECOVERY_CODE_USED, outcome.user_id)
        return True

    # RESTRICTED RECOVERY

    def redeem_recovery(
        self,
        runtime: object,
        challenge_token: object,
        recovery_code: object,
        source: object,
    ) -> RecoveryRedemption:
        """Use a recovery code with the login challenge of the request.

        The password step result is rebuilt from the stored challenge, never
        taken from the request. No session is issued: a success is a bounded
        recovery proof.
        """
        limiter = _need(runtime.recovery_limiter)
        digester = _need(runtime.recovery_digester)
        result = mfa_challenge_lookup.find_challenge_result(
            challenge_token,
            runtime.auth_connect,
            runtime.session_policy,
            runtime.clock,
        )
        if result is None:
            return RecoveryRedemption(None, False)

        outcome = mfa_recovery.redeem_recovery_code(
            result,
            challenge_token,
            recovery_code,
            source,
            limiter,
            runtime.auth_connect,
            digester,
            runtime.session_policy,
            runtime.clock,
        )
        if outcome.proof is None:
            return RecoveryRedemption(None, True)

        _send_notice(runtime, KIND_SECURITY_RECOVERY_CODE_USED, result.user_id)
        return RecoveryRedemption(outcome.proof, True)

    def begin_recovery_enrollment(
        self, runtime: object, proof_token: object
    ) -> object | None:
        """Start the replacement authenticator of a valid recovery proof."""
        outcome = mfa_recovery.begin_recovery_enrollment_with_proof(
            proof_token,
            runtime.auth_connect,
            runtime.mfa_connect,
            runtime.key_provider,
            runtime.scope_id,
            runtime.session_policy,
            runtime.clock,
        )
        return outcome.pending

    def complete_recovery(
        self,
        runtime: object,
        proof_token: object,
        authenticator_id: object,
        code: object,
        source: object,
    ) -> object | None:
        """Replace the lost authenticator. Returns the new code set or None."""
        policy = runtime.session_policy
        now = read_clock(runtime.clock)

        # The owner of the proof, for the notice after the commit. The service
        # reads the proof again and decides: this read is not authority.
        digest = mfa_recovery._hash_proof_token(proof_token)
        if digest is None:
            return None
        user_id = mfa_recovery._read_proof_user(
            digest, runtime.auth_connect, policy, now
        )
        if user_id is None:
            return None

        outcome = mfa_recovery.complete_recovery_enrollment(
            proof_token,
            authenticator_id,
            code,
            source,
            _need(runtime.mfa_limiter),
            runtime.auth_connect,
            _need(runtime.state_connect),
            runtime.mfa_connect,
            runtime.key_provider,
            runtime.scope_id,
            runtime.recovery_digester,
            policy,
            runtime.clock,
        )
        if outcome.code_set is None:
            return None
        _send_notice(runtime, KIND_SECURITY_MFA_CHANGED, user_id)
        return outcome.code_set

    # STEP-UP, PASSWORD, SECOND FACTOR (signed in)

    def issue_step_up(
        self,
        runtime: object,
        context: object,
        purpose: object,
        password: object,
        code: object,
        source: object,
    ) -> object | None:
        """Issue a step-up proof after the password and a TOTP code. Or None."""
        if purpose not in STEP_UP_PURPOSES:
            raise InputValidationError(INVALID_INPUT_MESSAGE)
        outcome = step_up.issue_step_up_proof(
            context,
            purpose,
            password,
            code,
            source,
            _need(runtime.reauthentication_limiter),
            _need(runtime.mfa_limiter),
            runtime.auth_connect,
            runtime.mfa_connect,
            runtime.key_provider,
            runtime.scope_id,
            runtime.session_policy,
            clock=runtime.clock,
        )
        return outcome.proof

    def change_password(
        self,
        runtime: object,
        context: object,
        step_up_token: object,
        new_password: object,
    ) -> None:
        """Change the password of the owner of the session.

        Every session of the account ends in the same commit. A password that
        the policy refuses is an InputValidationError; a proof that is missing,
        spent or no longer fitting is a StepUpRequiredError.
        """
        outcome = password_change.change_password(
            context,
            step_up_token,
            new_password,
            _need(runtime.credential_connect),
            DEFAULT_BLOCKLIST,
            runtime.session_policy,
            runtime.clock,
        )
        if outcome.reason == password_change.REASON_WEAK_PASSWORD:
            raise InputValidationError(INVALID_INPUT_MESSAGE)
        if not outcome.changed:
            raise StepUpRequiredError(STEP_UP_REQUIRED_MESSAGE)
        _send_notice(runtime, KIND_SECURITY_PASSWORD_CHANGED, context.user_id)

    def begin_mfa_replacement(
        self, runtime: object, context: object, step_up_token: object
    ) -> object:
        """Start a replacement authenticator. The proof is validated, not used.

        Any refusal is a StepUpRequiredError: the person proves again.
        """
        outcome = mfa_enrollment.begin_replacement_with_step_up(
            context,
            step_up_token,
            _need(runtime.state_connect),
            runtime.mfa_connect,
            runtime.key_provider,
            runtime.scope_id,
            runtime.session_policy,
            runtime.clock,
        )
        if outcome.pending is None:
            raise StepUpRequiredError(STEP_UP_REQUIRED_MESSAGE)
        return outcome.pending

    def confirm_mfa_replacement(
        self,
        runtime: object,
        context: object,
        step_up_token: object,
        authenticator_id: object,
        code: object,
        source: object,
    ) -> bool:
        """Replace the active authenticator. True if it was done.

        A wrong code is False. A missing, spent or foreign proof is a
        StepUpRequiredError. Every session of the account ends in the commit.
        """
        outcome = mfa_enrollment.confirm_replacement_with_step_up(
            context,
            step_up_token,
            authenticator_id,
            code,
            source,
            _need(runtime.mfa_limiter),
            _need(runtime.state_connect),
            runtime.mfa_connect,
            runtime.key_provider,
            runtime.scope_id,
            runtime.session_policy,
            runtime.clock,
        )
        if outcome.reason == mfa_enrollment.REASON_STEP_UP_REQUIRED:
            raise StepUpRequiredError(STEP_UP_REQUIRED_MESSAGE)
        if not outcome.succeeded:
            return False
        _send_notice(runtime, KIND_SECURITY_MFA_CHANGED, context.user_id)
        return True

    def regenerate_recovery_codes(
        self, runtime: object, context: object, step_up_token: object
    ) -> object:
        """Make a new set of recovery codes. The earlier set stops working.

        A missing recovery key is LifecycleUnavailableError. A proof that is
        missing or spent is a StepUpRequiredError.
        """
        outcome = mfa_recovery.regenerate_recovery_codes(
            context,
            step_up_token,
            _need(runtime.state_connect),
            runtime.recovery_digester,
            runtime.session_policy,
            runtime.clock,
        )
        if outcome.code_set is None:
            raise StepUpRequiredError(STEP_UP_REQUIRED_MESSAGE)
        return outcome.code_set

    def read_mfa_status(self, runtime: object, context: object) -> MfaStatus:
        """Return the state of the second factor of the owner of the session."""
        if type(context) is not SecurityContext:
            raise TypeError(ARGUMENT_ERROR)
        user_id = context.user_id

        def work(cursor: object) -> tuple:
            return (select_mfa_status(cursor, user_id), False)

        status = _run_with_retries(
            runtime.auth_connect, work, runtime.session_policy.max_issue_attempts
        )
        return MfaStatus(
            authenticator_active=status["authenticator_active"],
            recovery_codes_remaining=status["recovery_codes_remaining"],
        )


def _need(value: object) -> object:
    # A part of the wiring that is missing is a temporary failure for the
    # client. There is no default for it.
    if value is None:
        raise LifecycleUnavailableError(UNAVAILABLE_WIRING)
    return value


def _send_notice(runtime: object, kind: str, user_id: object) -> None:
    # After the commit. The notifier never raises and logs no address.
    notifier = runtime.notifier
    if notifier is None:
        return
    notifier.send_security_notice_for_user(kind, user_id, runtime.directory_connect)
