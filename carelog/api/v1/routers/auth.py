"""Authentication endpoints (SEC-V1-03).

The endpoints are thin. They are synchronous functions, so FastAPI runs them in
the threadpool and Argon2id never runs on the event loop. The services do the
work: the rate limited password check, the MFA challenge, the session. Tokens
are only in cookies. A password alone never creates a session: the session
cookie is set by /mfa only, after a correct second factor.

Every refusal of /login and /mfa is the same 401 body, so a client cannot tell
an unknown account from a wrong password or a wrong code.
"""

import logging

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import JSONResponse

from carelog.api.client_source import get_trusted_source
from carelog.api.dependencies import get_security_context
from carelog.api.dependencies import require_csrf
from carelog.api.errors import ForbiddenResponse
from carelog.api.errors import AuthenticationRequiredResponse
from carelog.api.errors import InvalidInputResponse
from carelog.api.errors import ServiceUnavailableResponse
from carelog.api.errors import TooManyRequestsResponse
from carelog.api.errors import outcome_unknown_response
from carelog.api.errors import service_unavailable_response
from carelog.api.security_runtime import SecurityRuntime
from carelog.api.security_runtime import get_security_runtime
from carelog.api.session_transport import apply_no_store
from carelog.api.session_transport import delete_mfa_cookie
from carelog.api.session_transport import delete_session_cookie
from carelog.api.session_transport import read_mfa_token
from carelog.api.session_transport import read_session_token
from carelog.api.session_transport import seconds_until
from carelog.api.session_transport import set_csrf_cookie
from carelog.api.session_transport import set_mfa_cookie
from carelog.api.session_transport import set_session_cookie
from carelog.api.v1.schemas.auth import AuthenticationFailedResponse
from carelog.api.v1.schemas.auth import LoginRequest
from carelog.api.v1.schemas.auth import LoginResponse
from carelog.api.v1.schemas.auth import MfaRequest
from carelog.api.v1.schemas.auth import MfaResponse
from carelog.api.v1.schemas.auth import SessionResponse
from carelog.security.authentication_gate import authenticate_with_rate_limit
from carelog.security.mfa_challenge_lookup import find_challenge_result
from carelog.security.mfa_service import complete_mfa_login
from carelog.security.mfa_service import start_mfa_challenge
from carelog.security.security_context import SecurityContext
from carelog.security.session_service import SessionCommitUnknownError
from carelog.security.session_service import SessionUnavailableError
from carelog.security.session_service import revoke_all_sessions
from carelog.security.session_service import revoke_session

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])

SECURITY_RESPONSES = {
    status.HTTP_403_FORBIDDEN: {"model": ForbiddenResponse},
    status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": InvalidInputResponse},
    status.HTTP_429_TOO_MANY_REQUESTS: {"model": TooManyRequestsResponse},
    status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ServiceUnavailableResponse},
}


def authentication_failed_response() -> JSONResponse:
    # The one answer of every refusal of /login and /mfa.
    response = JSONResponse(
        status_code=status.HTTP_401_UNAUTHORIZED,
        content={"detail": "Authentication failed"},
    )
    apply_no_store(response)
    return response


@router.get(
    "/csrf",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ServiceUnavailableResponse}},
)
def issue_csrf_cookie() -> Response:
    # No authentication is needed. The cookie is not a secret of the user.
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    set_csrf_cookie(response)
    return response


@router.post(
    "/login",
    response_model=LoginResponse,
    dependencies=[Depends(require_csrf)],
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": AuthenticationFailedResponse},
        **SECURITY_RESPONSES,
    },
)
def login(
    body: LoginRequest,
    request: Request,
    runtime: SecurityRuntime = Depends(get_security_runtime),
) -> Response:
    source = get_trusted_source(request, runtime.trusted_proxy_networks)

    # The only way to check a password: the rate limiter runs first.
    outcome = authenticate_with_rate_limit(
        body.email,
        body.password,
        source,
        runtime.login_limiter,
        runtime.directory_connect,
        runtime.auth_connect,
    )
    if not outcome.authenticated:
        return authentication_failed_response()

    challenge_outcome = start_mfa_challenge(
        outcome.result,
        runtime.auth_connect,
        runtime.session_policy,
        runtime.clock,
    )
    if challenge_outcome.challenge is None:
        # The open-challenge cap was reached or the challenge could not be
        # generated. The same answer. A user without an authenticator does not
        # come here: that case gets 200 above and fails the same way at /mfa.
        return authentication_failed_response()

    # No token and no user data in the body. The challenge is in its cookie.
    response = JSONResponse(
        status_code=status.HTTP_200_OK,
        content={"status": "mfa_required"},
    )
    set_mfa_cookie(response, challenge_outcome.challenge.token)
    return response


@router.post(
    "/mfa",
    response_model=MfaResponse,
    dependencies=[Depends(require_csrf)],
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": AuthenticationFailedResponse},
        **SECURITY_RESPONSES,
    },
)
def complete_login(
    body: MfaRequest,
    request: Request,
    runtime: SecurityRuntime = Depends(get_security_runtime),
) -> Response:
    token = read_mfa_token(request)
    if token is None:
        return _challenge_refused_response()

    # The password step result is rebuilt from the stored challenge row. Nothing
    # of it comes from the client.
    result = find_challenge_result(
        token,
        runtime.auth_connect,
        runtime.session_policy,
        runtime.clock,
    )
    if result is None:
        return _challenge_refused_response()

    source = get_trusted_source(request, runtime.trusted_proxy_networks)
    outcome = complete_mfa_login(
        result,
        token,
        body.code,
        source,
        runtime.mfa_limiter,
        runtime.mfa_connect,
        runtime.auth_connect,
        runtime.key_provider,
        runtime.scope_id,
        runtime.session_policy,
        runtime.clock,
    )
    if outcome.issued is None:
        # A wrong code consumes nothing, so the challenge stays usable and its
        # cookie is kept (the behavior of the service).
        return authentication_failed_response()

    issued = outcome.issued
    max_age = seconds_until(issued.descriptor.expires_at, runtime.clock())
    response = JSONResponse(
        status_code=status.HTTP_200_OK,
        content={"status": "authenticated"},
    )
    # The token is only in the cookie, never in the body.
    set_session_cookie(response, issued.token, max_age)
    delete_mfa_cookie(response)
    # A new CSRF token for the new session.
    set_csrf_cookie(response)
    return response


def _challenge_refused_response() -> JSONResponse:
    # The challenge is absent, malformed, unknown or expired: the same answer
    # as a wrong code, and the useless cookie is removed.
    response = authentication_failed_response()
    delete_mfa_cookie(response)
    return response


@router.get(
    "/session",
    response_model=SessionResponse,
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": AuthenticationRequiredResponse},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ServiceUnavailableResponse},
    },
)
def read_session(
    response: Response,
    context: SecurityContext = Depends(get_security_context),
) -> SessionResponse:
    apply_no_store(response)
    return SessionResponse(
        authenticated=True,
        assurance_level=context.assurance_level,
        expires_at=context.expires_at,
    )


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    dependencies=[Depends(require_csrf)],
    responses=SECURITY_RESPONSES,
)
def logout(
    request: Request,
    runtime: SecurityRuntime = Depends(get_security_runtime),
) -> Response:
    token = read_session_token(request)

    unknown = False
    failed = False
    if token is not None:
        try:
            # The server side revocation is the real logout. A missing,
            # unknown or revoked session is not an error and shows nothing.
            revoke_session(
                token, runtime.auth_connect, runtime.session_policy, runtime.clock
            )
        except SessionCommitUnknownError as error:
            logger.error("Logout failed: %s", type(error).__name__)
            unknown = True
        except SessionUnavailableError as error:
            logger.error("Logout failed: %s", type(error).__name__)
            failed = True

    # Success is never claimed after a failure, and there is no automatic
    # retry. The HttpOnly cookie is the client's only handle to repeat the
    # logout, so it is kept unless the revocation was confirmed
    # (SEC-V1-04D-R4B, H1).
    if unknown:
        return outcome_unknown_response()
    if failed:
        return service_unavailable_response()

    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    delete_session_cookie(response)
    return response


@router.post(
    "/logout-all",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    dependencies=[Depends(require_csrf)],
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": AuthenticationRequiredResponse},
        **SECURITY_RESPONSES,
    },
)
def logout_all(
    context: SecurityContext = Depends(get_security_context),
    runtime: SecurityRuntime = Depends(get_security_runtime),
) -> Response:
    # The user comes from the validated session only.
    revoke_all_sessions(context.user_id, runtime.state_connect, runtime.session_policy)

    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    delete_session_cookie(response)
    return response
