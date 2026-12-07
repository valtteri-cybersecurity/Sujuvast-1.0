from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from carelog.security.mfa_policy import MFA_CODE_CHARACTERS
from carelog.security.mfa_policy import MFA_CODE_DIGITS

MAX_EMAIL_LENGTH = 254
# The service applies the password policy. This is only a resource limit.
MAX_PASSWORD_LENGTH = 1024


class LoginRequest(BaseModel):
    # Only these fields may be given. Types are not converted.
    model_config = ConfigDict(extra="forbid", strict=True)

    email: str = Field(max_length=MAX_EMAIL_LENGTH)
    password: str = Field(max_length=MAX_PASSWORD_LENGTH, repr=False)


class MfaRequest(BaseModel):
    # The challenge is not part of the body: it travels in its own cookie.
    model_config = ConfigDict(extra="forbid", strict=True)

    code: str = Field(
        min_length=MFA_CODE_DIGITS, max_length=MFA_CODE_DIGITS, repr=False
    )

    @field_validator("code")
    @classmethod
    def check_code_digits(cls, value: str) -> str:
        # Only ASCII digits. str.isdigit would accept other scripts.
        for character in value:
            if character not in MFA_CODE_CHARACTERS:
                raise ValueError("invalid code")
        return value


class LoginResponse(BaseModel):
    # Neither a token nor any user data.
    status: Literal["mfa_required"]


class MfaResponse(BaseModel):
    # The session token is only in the cookie.
    status: Literal["authenticated"]


class SessionResponse(BaseModel):
    # No user id, token or organization.
    authenticated: Literal[True]
    assurance_level: str
    expires_at: datetime


class AuthenticationFailedResponse(BaseModel):
    detail: Literal["Authentication failed"]
