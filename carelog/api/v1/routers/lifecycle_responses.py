"""The documented error responses of the account lifecycle endpoints (SEC-V1-04).

Each dictionary is the "responses" part of an endpoint, so the OpenAPI document
shows the real, fixed bodies of the handlers in carelog.api.errors. No body has
a reason code, an identifier or a secret.
"""

from fastapi import status

from carelog.api.errors import AuthenticationRequiredResponse
from carelog.api.errors import ConflictResponse
from carelog.api.errors import ForbiddenResponse
from carelog.api.errors import InvalidInputResponse
from carelog.api.errors import InvitationNotFoundResponse
from carelog.api.errors import ServiceUnavailableResponse
from carelog.api.errors import StepUpRequiredResponse
from carelog.api.errors import TooManyRequestsResponse
from carelog.api.v1.schemas.auth import AuthenticationFailedResponse

# A step of a person that has no session: the answer for a token that is not
# accepted is the one uniform 401.
TOKEN_RESPONSES = {
    status.HTTP_401_UNAUTHORIZED: {"model": AuthenticationFailedResponse},
    status.HTTP_403_FORBIDDEN: {"model": ForbiddenResponse},
    status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": InvalidInputResponse},
    status.HTTP_429_TOO_MANY_REQUESTS: {"model": TooManyRequestsResponse},
    status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ServiceUnavailableResponse},
}

# A step of a signed-in person: no session is "Authentication required". A
# refused proof of the person (a password, a code, a token) is the uniform
# "Authentication failed".
SESSION_RESPONSES = {
    status.HTTP_401_UNAUTHORIZED: {"model": AuthenticationRequiredResponse},
    status.HTTP_403_FORBIDDEN: {"model": ForbiddenResponse},
    status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": InvalidInputResponse},
    status.HTTP_429_TOO_MANY_REQUESTS: {"model": TooManyRequestsResponse},
    status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ServiceUnavailableResponse},
}

# A signed-in step that also needs a step-up proof.
STEP_UP_RESPONSES = {
    status.HTTP_401_UNAUTHORIZED: {"model": AuthenticationRequiredResponse},
    status.HTTP_403_FORBIDDEN: {"model": StepUpRequiredResponse},
    status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": InvalidInputResponse},
    status.HTTP_429_TOO_MANY_REQUESTS: {"model": TooManyRequestsResponse},
    status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ServiceUnavailableResponse},
}

# The invitations of an organization (an admin of the selected organization).
INVITATION_RESPONSES = {
    status.HTTP_401_UNAUTHORIZED: {"model": AuthenticationRequiredResponse},
    status.HTTP_403_FORBIDDEN: {"model": ForbiddenResponse},
    status.HTTP_404_NOT_FOUND: {"model": InvitationNotFoundResponse},
    status.HTTP_409_CONFLICT: {"model": ConflictResponse},
    status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": InvalidInputResponse},
    status.HTTP_429_TOO_MANY_REQUESTS: {"model": TooManyRequestsResponse},
    status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ServiceUnavailableResponse},
}
