"""Request and response models of the account lifecycle (SEC-V1-04, P4).

Every request model is strict: only the named fields are accepted
(extra="forbid"), types are not converted (strict=True), and every text has a
length bound and an exact format. A token, a password or a code travels only in
a body under /api/v1/auth/, never in a URL, a header or a query. A secret field
is excluded from the repr, so a validation error or a log line of a model never
shows it.

The limits below are resource limits and format checks. The services apply the
policies (the password policy, the display name rules, the rate limits). The
formats repeat the ones of the security package (the API layer must not import
them): the tests assert that the values are equal.

No response model has a field for a token, a proof, a verifier or a digest. The
only secrets in a response are the one-time values of a process that the person
must see once: the seed and the provisioning URI of a new authenticator and the
new recovery codes.
"""

from datetime import datetime
from typing import Annotated
from typing import Literal

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field
from pydantic import StringConstraints
from pydantic import field_validator
from pydantic import model_validator

from carelog.notifications.provider import is_valid_link_token

MAX_EMAIL_LENGTH = 254
MAX_DISPLAY_NAME_LENGTH = 150
# The password policy decides. This is only a resource limit (as for the login).
MAX_PASSWORD_LENGTH = 1024
TOKEN_LENGTH = 43
TOTP_CODE_LENGTH = 6
RECOVERY_CODE_LENGTH = 22
RECOVERY_CODE_ALPHABET = (
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
)
DIGITS = "0123456789"
# The largest id that the database holds in a bigint.
MAX_ID = 2**63 - 1

# The uses of a step-up proof. They match carelog.security.lifecycle_policy.
StepUpPurpose = Literal[
    "password-change",
    "mfa-change",
    "recovery-codes",
    "organization-provision",
]


class StrictRequest(BaseModel):
    # Only the given fields. Types are not converted.
    model_config = ConfigDict(extra="forbid", strict=True)


def check_token_text(value: str) -> str:
    # The exact shape of a token that this server makes.
    if not is_valid_link_token(value):
        raise ValueError("invalid token")
    return value


def check_totp_text(value: str) -> str:
    # Only ASCII digits. str.isdigit would accept other scripts.
    for character in value:
        if character not in DIGITS:
            raise ValueError("invalid code")
    return value


def check_recovery_code_text(value: str) -> str:
    for character in value:
        if character not in RECOVERY_CODE_ALPHABET:
            raise ValueError("invalid recovery code")
    return value


# One reusable type per kind of secret text. repr=False keeps the value out of
# every repr of a model.
TokenText = Annotated[
    str,
    StringConstraints(min_length=TOKEN_LENGTH, max_length=TOKEN_LENGTH),
]
PasswordText = Annotated[
    str,
    StringConstraints(min_length=1, max_length=MAX_PASSWORD_LENGTH),
]
TotpCodeText = Annotated[
    str,
    StringConstraints(min_length=TOTP_CODE_LENGTH, max_length=TOTP_CODE_LENGTH),
]
RecoveryCodeText = Annotated[
    str,
    StringConstraints(min_length=RECOVERY_CODE_LENGTH, max_length=RECOVERY_CODE_LENGTH),
]
AuthenticatorId = Annotated[int, Field(ge=1, le=MAX_ID)]


# REQUESTS


class InvitationAcceptRequest(StrictRequest):
    invitation_token: TokenText = Field(repr=False)
    # Optional only to preserve the existing HTTP shape while clients roll
    # forward. The backend refuses redemption when these are absent.
    acknowledgements: dict[str, str] | None = None

    @field_validator("acknowledgements")
    @classmethod
    def check_acknowledgements(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        if value is None:
            return value
        document_types = ("terms_accepted", "privacy_acknowledged")
        if set(value) != set(document_types):
            raise ValueError("invalid document acknowledgements")
        for document_type in document_types:
            version_id = value.get(document_type)
            if type(version_id) is not str or len(version_id) < 1 or len(version_id) > 200:
                raise ValueError("invalid document acknowledgements")
        return value

    @field_validator("invitation_token")
    @classmethod
    def check_token(cls, value: str) -> str:
        return check_token_text(value)


class InvitationRedeemRequest(InvitationAcceptRequest):
    display_name: str = Field(min_length=1, max_length=MAX_DISPLAY_NAME_LENGTH)
    new_password: PasswordText = Field(repr=False)


class ActivationCompleteRequest(StrictRequest):
    # The process is in its cookie: it is not part of the body.
    authenticator_id: AuthenticatorId
    code: TotpCodeText = Field(repr=False)

    @field_validator("code")
    @classmethod
    def check_code(cls, value: str) -> str:
        return check_totp_text(value)


class PasswordResetRequest(StrictRequest):
    email: str = Field(min_length=1, max_length=MAX_EMAIL_LENGTH)


class PasswordResetCompleteRequest(StrictRequest):
    reset_token: TokenText = Field(repr=False)
    new_password: PasswordText = Field(repr=False)
    # Exactly one second factor: a code of the authenticator or a recovery code.
    code: TotpCodeText | None = Field(default=None, repr=False)
    recovery_code: RecoveryCodeText | None = Field(default=None, repr=False)

    @field_validator("reset_token")
    @classmethod
    def check_token(cls, value: str) -> str:
        return check_token_text(value)

    @field_validator("code")
    @classmethod
    def check_code(cls, value: str | None) -> str | None:
        if value is not None:
            check_totp_text(value)
        return value

    @field_validator("recovery_code")
    @classmethod
    def check_recovery_code(cls, value: str | None) -> str | None:
        if value is not None:
            check_recovery_code_text(value)
        return value

    @model_validator(mode="after")
    def check_exactly_one_factor(self) -> "PasswordResetCompleteRequest":
        has_code = self.code is not None
        has_recovery = self.recovery_code is not None
        if has_code == has_recovery:
            raise ValueError("exactly one second factor is needed")
        return self


class RecoveryRedeemRequest(StrictRequest):
    # The login challenge is in its cookie: it is not part of the body.
    recovery_code: RecoveryCodeText = Field(repr=False)

    @field_validator("recovery_code")
    @classmethod
    def check_recovery_code(cls, value: str) -> str:
        return check_recovery_code_text(value)


class RecoveryCompleteRequest(StrictRequest):
    # The recovery proof is in its cookie: it is not part of the body.
    authenticator_id: AuthenticatorId
    code: TotpCodeText = Field(repr=False)

    @field_validator("code")
    @classmethod
    def check_code(cls, value: str) -> str:
        return check_totp_text(value)


class StepUpRequest(StrictRequest):
    purpose: StepUpPurpose
    password: PasswordText = Field(repr=False)
    code: TotpCodeText = Field(repr=False)

    @field_validator("code")
    @classmethod
    def check_code(cls, value: str) -> str:
        return check_totp_text(value)


class PasswordChangeRequest(StrictRequest):
    # The step-up proof is in its cookie: it is not part of the body.
    new_password: PasswordText = Field(repr=False)


class MfaReplacementConfirmRequest(StrictRequest):
    # The step-up proof is in its cookie: it is not part of the body.
    authenticator_id: AuthenticatorId
    code: TotpCodeText = Field(repr=False)

    @field_validator("code")
    @classmethod
    def check_code(cls, value: str) -> str:
        return check_totp_text(value)


class InvitationInspectRequest(StrictRequest):
    # Only the emailed token: the lookup is a read of what it is for.
    invitation_token: TokenText = Field(repr=False)

    @field_validator("invitation_token")
    @classmethod
    def check_token(cls, value: str) -> str:
        return check_token_text(value)


# RESPONSES


class ActivationStartedResponse(BaseModel):
    # The process token is only in its cookie, never in the body.
    status: Literal["activation_started"]


class RecoveryStartedResponse(BaseModel):
    # The recovery proof is only in its cookie, never in the body.
    status: Literal["recovery_started"]


class AcceptedResponse(BaseModel):
    # The answer of the password reset request. It is the same for every
    # address.
    status: Literal["accepted"]


class EnrollmentResponse(BaseModel):
    # The one-time data of a new authenticator. The seed is shown once.
    authenticator_id: int
    provisioning_uri: str = Field(repr=False)
    seed_text: str = Field(repr=False)
    expires_at: datetime


class RecoveryCodesResponse(BaseModel):
    # The new recovery codes, shown once.
    recovery_codes: list[str] = Field(repr=False)


class MfaStatusResponse(BaseModel):
    # Flags and counts only: no seed, digest or code.
    authenticator_active: bool
    recovery_codes_remaining: int


class InvitationAcceptResponse(BaseModel):
    organization_id: int


class AcceptedDocumentVersionResponse(BaseModel):
    document_id: str
    document_type: Literal["terms_accepted", "privacy_acknowledged"]
    version: str
    effective_at: datetime
    content_sha256: str
    immutable_reference: str


class InvitationInspectResponse(BaseModel):
    # What the holder of an emailed token sees: no address, no id, no token.
    # organization_name and role are null for a bootstrap invitation (it has no
    # organization). "existing_account" means that the invited address belongs
    # to an active identity: the person signs in and accepts. Every other case
    # is "new_account": the person chooses a password and a second factor.
    organization_name: str | None
    role: Literal["admin", "worker"] | None
    flow: Literal["new_account", "existing_account"]
    expires_at: datetime
    accepted_documents: list[AcceptedDocumentVersionResponse] = Field(default_factory=list)
