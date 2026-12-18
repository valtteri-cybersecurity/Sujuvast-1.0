"""Account lifecycle endpoints (SEC-V1-04, P4, design section 12).

The endpoints are thin. They are synchronous functions, so FastAPI runs them in
the threadpool and Argon2id never runs on the event loop. The work is done by
the facade of the security package (runtime.lifecycle), which calls the
services. Nothing here names a token type, a limiter or a connection.

The classes of the routes (see route_protection):

- public: the password reset request. The answer is the same 202 for every
  address.
- token routes: a person with no session proves the step with a token. An
  emailed token (an invitation, a password reset) comes in the JSON body, once.
  A process token (the activation, the recovery proof, the login challenge)
  comes in its own cookie. The token dependency checks the shape before any
  database work, the service decides.
- session routes: a signed-in person. A step that changes the security of the
  account also needs a step-up proof from its own cookie.

Rules for every endpoint:

- The identity is the user of the session or of the token, never a field of the
  request. The organization is never a field of the request either.
- Every unsafe method needs the Origin check and the CSRF token (require_csrf
  on the route, and the central middleware before it).
- Every refusal of a token, a code or a password is the same 401 body
  "Authentication failed". A password that the policy refuses is a 422 "Invalid
  input", a missing step-up proof is a 403 "Step-up required", a limit is a 429,
  and a failure or an unknown commit result is a 503. No body says why.
- A token or a secret is never in a URL, a log or a body, except the one-time
  values that the person must see once: the seed of a new authenticator and the
  new recovery codes. Those responses are no-store.
- A GET never consumes a token and never changes anything.
"""

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import JSONResponse

from carelog.api.auth_errors import AuthenticationFailedError
from carelog.api.client_source import get_trusted_source
from carelog.api.dependencies import SessionContext
from carelog.api.dependencies import require_activation_cookie
from carelog.api.dependencies import require_csrf
from carelog.api.dependencies import require_invitation_token
from carelog.api.dependencies import require_mfa_challenge_cookie
from carelog.api.dependencies import require_recovery_cookie
from carelog.api.dependencies import require_reset_token
from carelog.api.dependencies import require_step_up_token
from carelog.api.security_runtime import SecurityRuntime
from carelog.api.security_runtime import get_lifecycle_runtime
from carelog.api.session_transport import MFA_COOKIE_NAME
from carelog.api.session_transport import apply_no_store
from carelog.api.session_transport import delete_activation_cookie
from carelog.api.session_transport import delete_mfa_cookie
from carelog.api.session_transport import delete_recovery_cookie
from carelog.api.session_transport import delete_session_cookie
from carelog.api.session_transport import delete_step_up_cookie
from carelog.api.session_transport import read_session_token
from carelog.api.session_transport import seconds_until
from carelog.api.session_transport import set_activation_cookie
from carelog.api.session_transport import set_recovery_cookie
from carelog.api.session_transport import set_step_up_cookie
from carelog.api.v1.routers.lifecycle_responses import SESSION_RESPONSES
from carelog.api.v1.routers.lifecycle_responses import STEP_UP_RESPONSES
from carelog.api.v1.routers.lifecycle_responses import TOKEN_RESPONSES
from carelog.api.v1.schemas.lifecycle import AcceptedResponse
from carelog.api.v1.schemas.lifecycle import ActivationCompleteRequest
from carelog.api.v1.schemas.lifecycle import ActivationStartedResponse
from carelog.api.v1.schemas.lifecycle import EnrollmentResponse
from carelog.api.v1.schemas.lifecycle import InvitationAcceptRequest
from carelog.api.v1.schemas.lifecycle import InvitationAcceptResponse
from carelog.api.v1.schemas.lifecycle import InvitationInspectRequest
from carelog.api.v1.schemas.lifecycle import InvitationInspectResponse
from carelog.api.v1.schemas.lifecycle import InvitationRedeemRequest
from carelog.api.v1.schemas.lifecycle import MfaReplacementConfirmRequest
from carelog.api.v1.schemas.lifecycle import MfaStatusResponse
from carelog.api.v1.schemas.lifecycle import PasswordChangeRequest
from carelog.api.v1.schemas.lifecycle import PasswordResetCompleteRequest
from carelog.api.v1.schemas.lifecycle import PasswordResetRequest
from carelog.api.v1.schemas.lifecycle import RecoveryCodesResponse
from carelog.api.v1.schemas.lifecycle import RecoveryCompleteRequest
from carelog.api.v1.schemas.lifecycle import RecoveryRedeemRequest
from carelog.api.v1.schemas.lifecycle import RecoveryStartedResponse
from carelog.api.v1.schemas.lifecycle import StepUpRequest

router = APIRouter(prefix="/auth", tags=["auth"])


# PASSWORD RESET


@router.post(
    "/password-reset/request",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=AcceptedResponse,
    dependencies=[Depends(require_csrf)],
    responses={
        status.HTTP_422_UNPROCESSABLE_CONTENT: TOKEN_RESPONSES[
            status.HTTP_422_UNPROCESSABLE_CONTENT
        ],
        status.HTTP_429_TOO_MANY_REQUESTS: TOKEN_RESPONSES[
            status.HTTP_429_TOO_MANY_REQUESTS
        ],
        status.HTTP_503_SERVICE_UNAVAILABLE: TOKEN_RESPONSES[
            status.HTTP_503_SERVICE_UNAVAILABLE
        ],
    },
)
def request_password_reset(
    body: PasswordResetRequest,
    request: Request,
    runtime: SecurityRuntime = Depends(get_lifecycle_runtime),
) -> Response:
    # The answer is the same 202 for every address: an unknown, a pending, a
    # deactivated and an active address. The service does all its work, the
    # sending of the mail included, and then waits for a fixed time before it
    # returns: nothing runs after the response, so neither the body, the
    # headers nor the time show whether an account exists, and the work is
    # finished before a serverless environment can be frozen.
    source = _get_source(request, runtime)
    runtime.lifecycle.request_password_reset(runtime, body.email, source)

    response = JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content={"status": "accepted"},
    )
    apply_no_store(response)
    return response


@router.post(
    "/password-reset/complete",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    dependencies=[Depends(require_csrf)],
    responses=TOKEN_RESPONSES,
)
def complete_password_reset(
    body: PasswordResetCompleteRequest,
    request: Request,
    reset_token: str = Depends(require_reset_token),
    runtime: SecurityRuntime = Depends(get_lifecycle_runtime),
) -> Response:
    # The token comes from the dependency (one reading of the body). Exactly
    # one second factor is in the body (the model checks it). No session is
    # issued: the person signs in again.
    source = _get_source(request, runtime)
    done = runtime.lifecycle.complete_password_reset(
        runtime,
        reset_token,
        body.new_password,
        body.code,
        body.recovery_code,
        source,
    )
    if not done:
        raise AuthenticationFailedError()

    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    apply_no_store(response)
    return response


# INVITATION AND ACTIVATION


@router.post(
    "/invitations/inspect",
    response_model=InvitationInspectResponse,
    dependencies=[Depends(require_csrf)],
    responses=TOKEN_RESPONSES,
)
def inspect_invitation(
    body: InvitationInspectRequest,
    request: Request,
    response: Response,
    invitation_token: str = Depends(require_invitation_token),
    runtime: SecurityRuntime = Depends(get_lifecycle_runtime),
) -> InvitationInspectResponse:
    # A read: it shows the holder of an emailed token what the invitation is
    # for, so a client knows whether to offer the new account form or the
    # sign-in. The token is in the body (never in a URL), the attempt is rate
    # limited before the lookup, and every token that is not usable gets the
    # same 401. Nothing is consumed and no cookie is set.
    source = _get_source(request, runtime)
    summary = runtime.lifecycle.inspect_invitation(runtime, invitation_token, source)
    if summary is None:
        raise AuthenticationFailedError()

    apply_no_store(response)
    return InvitationInspectResponse(
        organization_name=summary.organization_name,
        role=summary.role,
        flow=summary.flow,
        expires_at=summary.expires_at,
        accepted_documents=list(runtime.lifecycle.accepted_document_versions(runtime)),
    )


@router.post(
    "/invitations/redeem",
    response_model=ActivationStartedResponse,
    dependencies=[Depends(require_csrf)],
    responses=TOKEN_RESPONSES,
)
def redeem_invitation(
    body: InvitationRedeemRequest,
    request: Request,
    invitation_token: str = Depends(require_invitation_token),
    runtime: SecurityRuntime = Depends(get_lifecycle_runtime),
) -> Response:
    # The invitation token is read once, from the body. The process token is
    # only in its cookie, never in the body.
    source = _get_source(request, runtime)
    process = runtime.lifecycle.redeem_invitation(
        runtime,
        invitation_token,
        body.display_name,
        body.new_password,
        source,
        acknowledgements=body.acknowledgements,
    )
    if process is None:
        raise AuthenticationFailedError()

    response = JSONResponse(
        status_code=status.HTTP_200_OK,
        content={"status": "activation_started"},
    )
    set_activation_cookie(response, process.token, process.max_age_seconds)
    return response


@router.post(
    "/activation/authenticator",
    response_model=EnrollmentResponse,
    dependencies=[Depends(require_csrf)],
    responses=TOKEN_RESPONSES,
)
def begin_activation_authenticator(
    request: Request,
    response: Response,
    process_token: str = Depends(require_activation_cookie),
    runtime: SecurityRuntime = Depends(get_lifecycle_runtime),
) -> EnrollmentResponse:
    # The first authenticator of the account of the open activation. The seed
    # is shown once, in this answer only. The attempt is rate limited by the
    # process token before the process is read.
    source = _get_source(request, runtime)
    pending = runtime.lifecycle.begin_activation_enrollment(runtime, process_token, source)
    if pending is None:
        raise AuthenticationFailedError()

    apply_no_store(response)
    return _enrollment_response(pending)


@router.post(
    "/activation/complete",
    response_model=RecoveryCodesResponse,
    dependencies=[Depends(require_csrf)],
    responses=TOKEN_RESPONSES,
)
def complete_activation(
    body: ActivationCompleteRequest,
    request: Request,
    process_token: str = Depends(require_activation_cookie),
    runtime: SecurityRuntime = Depends(get_lifecycle_runtime),
) -> Response:
    # The first correct code activates the account. The recovery codes are in
    # this answer only. No session is issued.
    source = _get_source(request, runtime)
    code_set = runtime.lifecycle.complete_activation(
        runtime, process_token, body.authenticator_id, body.code, source
    )
    if code_set is None:
        raise AuthenticationFailedError()

    response = JSONResponse(
        status_code=status.HTTP_200_OK,
        content={"recovery_codes": list(code_set.codes)},
    )
    delete_activation_cookie(response)
    return response


@router.post(
    "/invitations/accept",
    response_model=InvitationAcceptResponse,
    dependencies=[Depends(require_csrf)],
    responses=SESSION_RESPONSES,
)
def accept_invitation(
    body: InvitationAcceptRequest,
    request: Request,
    response: Response,
    context: SessionContext,
    runtime: SecurityRuntime = Depends(get_lifecycle_runtime),
) -> InvitationAcceptResponse:
    # A signed-in person with an identity accepts an invitation that is
    # addressed to the address of this identity. The identity is the user of
    # the session. The raw token of the same session cookie that made the
    # context goes to the service, which binds it to the context and lets the
    # database verify it (SEC-V1-04F-R03C).
    source = _get_source(request, runtime)
    session_token = read_session_token(request)
    organization_id = runtime.lifecycle.accept_invitation(
        runtime, context, body.invitation_token, source, session_token,
        acknowledgements=body.acknowledgements,
    )
    if organization_id is None:
        raise AuthenticationFailedError()

    apply_no_store(response)
    return InvitationAcceptResponse(organization_id=organization_id)


# RESTRICTED RECOVERY (the authenticator is lost)


@router.post(
    "/mfa/recovery",
    response_model=RecoveryStartedResponse,
    dependencies=[Depends(require_csrf)],
    responses=TOKEN_RESPONSES,
)
def redeem_recovery_code(
    body: RecoveryRedeemRequest,
    request: Request,
    challenge_token: str = Depends(require_mfa_challenge_cookie),
    runtime: SecurityRuntime = Depends(get_lifecycle_runtime),
) -> Response:
    # The login challenge of the password step is in its cookie. A recovery code
    # gives a bounded recovery proof, never a session.
    source = _get_source(request, runtime)
    outcome = runtime.lifecycle.redeem_recovery(
        runtime, challenge_token, body.recovery_code, source
    )
    if outcome.proof is None:
        # A wrong code leaves the challenge usable. A challenge that is
        # unknown or over is useless, so its cookie is removed.
        clear = ()
        if not outcome.challenge_open:
            clear = (MFA_COOKIE_NAME,)
        raise AuthenticationFailedError(clear)

    proof = outcome.proof
    max_age = seconds_until(proof.expires_at, runtime.clock())
    response = JSONResponse(
        status_code=status.HTTP_200_OK,
        content={"status": "recovery_started"},
    )
    set_recovery_cookie(response, proof.token, max_age)
    # The challenge is used up in the same commit.
    delete_mfa_cookie(response)
    return response


@router.post(
    "/recovery/authenticator",
    response_model=EnrollmentResponse,
    dependencies=[Depends(require_csrf)],
    responses=TOKEN_RESPONSES,
)
def begin_recovery_authenticator(
    response: Response,
    proof_token: str = Depends(require_recovery_cookie),
    runtime: SecurityRuntime = Depends(get_lifecycle_runtime),
) -> EnrollmentResponse:
    # The replacement authenticator. The proof is only checked here: it is used
    # up when the replacement is completed.
    pending = runtime.lifecycle.begin_recovery_enrollment(runtime, proof_token)
    if pending is None:
        raise AuthenticationFailedError()

    apply_no_store(response)
    return _enrollment_response(pending)


@router.post(
    "/recovery/complete",
    response_model=RecoveryCodesResponse,
    dependencies=[Depends(require_csrf)],
    responses=TOKEN_RESPONSES,
)
def complete_recovery(
    body: RecoveryCompleteRequest,
    request: Request,
    proof_token: str = Depends(require_recovery_cookie),
    runtime: SecurityRuntime = Depends(get_lifecycle_runtime),
) -> Response:
    # The first correct code of the new authenticator replaces the lost one
    # and the recovery codes. Every session of the account ends. No session is
    # issued: the person signs in again.
    source = _get_source(request, runtime)
    code_set = runtime.lifecycle.complete_recovery(
        runtime, proof_token, body.authenticator_id, body.code, source
    )
    if code_set is None:
        raise AuthenticationFailedError()

    response = JSONResponse(
        status_code=status.HTTP_200_OK,
        content={"recovery_codes": list(code_set.codes)},
    )
    delete_recovery_cookie(response)
    return response


# STEP-UP, PASSWORD AND SECOND FACTOR OF A SIGNED-IN PERSON


@router.post(
    "/step-up",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    dependencies=[Depends(require_csrf)],
    responses={
        **SESSION_RESPONSES,
        status.HTTP_401_UNAUTHORIZED: TOKEN_RESPONSES[status.HTTP_401_UNAUTHORIZED],
    },
)
def issue_step_up(
    body: StepUpRequest,
    request: Request,
    context: SessionContext,
    runtime: SecurityRuntime = Depends(get_lifecycle_runtime),
) -> Response:
    # The password and a code of the authenticator are checked again, for one
    # purpose. The proof is only in its cookie, with the lifetime of the server.
    source = _get_source(request, runtime)
    proof = runtime.lifecycle.issue_step_up(
        runtime, context, body.purpose, body.password, body.code, source
    )
    if proof is None:
        raise AuthenticationFailedError()

    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    set_step_up_cookie(response, proof.token, proof.max_age_seconds)
    return response


@router.post(
    "/password",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    dependencies=[Depends(require_csrf)],
    responses=STEP_UP_RESPONSES,
)
def change_password(
    body: PasswordChangeRequest,
    context: SessionContext,
    step_up_token: str = Depends(require_step_up_token),
    runtime: SecurityRuntime = Depends(get_lifecycle_runtime),
) -> Response:
    # The session and the proof are checked before the password is hashed. Every
    # session of the account ends in the same commit, this one included.
    runtime.lifecycle.change_password(runtime, context, step_up_token, body.new_password)

    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    delete_session_cookie(response)
    delete_step_up_cookie(response)
    return response


@router.get(
    "/mfa/status",
    response_model=MfaStatusResponse,
    responses={
        status.HTTP_401_UNAUTHORIZED: SESSION_RESPONSES[status.HTTP_401_UNAUTHORIZED],
        status.HTTP_503_SERVICE_UNAVAILABLE: SESSION_RESPONSES[
            status.HTTP_503_SERVICE_UNAVAILABLE
        ],
    },
)
def read_mfa_status(
    response: Response,
    context: SessionContext,
    runtime: SecurityRuntime = Depends(get_lifecycle_runtime),
) -> MfaStatusResponse:
    # A read for the owner of the session. A flag and a count: no seed, digest
    # or code.
    mfa_status = runtime.lifecycle.read_mfa_status(runtime, context)

    apply_no_store(response)
    return MfaStatusResponse(
        authenticator_active=mfa_status.authenticator_active,
        recovery_codes_remaining=mfa_status.recovery_codes_remaining,
    )


@router.post(
    "/mfa/authenticator",
    response_model=EnrollmentResponse,
    dependencies=[Depends(require_csrf)],
    responses=STEP_UP_RESPONSES,
)
def begin_mfa_replacement(
    response: Response,
    context: SessionContext,
    step_up_token: str = Depends(require_step_up_token),
    runtime: SecurityRuntime = Depends(get_lifecycle_runtime),
) -> EnrollmentResponse:
    # A new authenticator for the owner of the session. The proof is only
    # checked here: it is used up when the replacement is confirmed.
    pending = runtime.lifecycle.begin_mfa_replacement(runtime, context, step_up_token)

    apply_no_store(response)
    return _enrollment_response(pending)


@router.post(
    "/mfa/authenticator/confirm",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    dependencies=[Depends(require_csrf)],
    responses={
        **STEP_UP_RESPONSES,
        status.HTTP_401_UNAUTHORIZED: TOKEN_RESPONSES[status.HTTP_401_UNAUTHORIZED],
    },
)
def confirm_mfa_replacement(
    body: MfaReplacementConfirmRequest,
    request: Request,
    context: SessionContext,
    step_up_token: str = Depends(require_step_up_token),
    runtime: SecurityRuntime = Depends(get_lifecycle_runtime),
) -> Response:
    # The first correct code of the new authenticator replaces the old one.
    # Every session of the account ends in the same commit, this one included.
    source = _get_source(request, runtime)
    done = runtime.lifecycle.confirm_mfa_replacement(
        runtime, context, step_up_token, body.authenticator_id, body.code, source
    )
    if not done:
        raise AuthenticationFailedError()

    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    delete_session_cookie(response)
    delete_step_up_cookie(response)
    return response


@router.post(
    "/mfa/recovery-codes",
    response_model=RecoveryCodesResponse,
    dependencies=[Depends(require_csrf)],
    responses=STEP_UP_RESPONSES,
)
def regenerate_recovery_codes(
    context: SessionContext,
    step_up_token: str = Depends(require_step_up_token),
    runtime: SecurityRuntime = Depends(get_lifecycle_runtime),
) -> Response:
    # A new set of recovery codes. The earlier set stops working. The codes are
    # in this answer only.
    code_set = runtime.lifecycle.regenerate_recovery_codes(
        runtime, context, step_up_token
    )

    response = JSONResponse(
        status_code=status.HTTP_200_OK,
        content={"recovery_codes": list(code_set.codes)},
    )
    apply_no_store(response)
    delete_step_up_cookie(response)
    return response


# HELPERS


def _get_source(request: Request, runtime: SecurityRuntime) -> object:
    # The trusted network source of the request, for the rate limits. A header
    # of the client counts only behind a trusted proxy.
    return get_trusted_source(request, runtime.trusted_proxy_networks)


def _enrollment_response(pending: object) -> EnrollmentResponse:
    return EnrollmentResponse(
        authenticator_id=pending.authenticator_id,
        provisioning_uri=pending.provisioning_uri,
        seed_text=pending.seed_text,
        expires_at=pending.expires_at,
    )
