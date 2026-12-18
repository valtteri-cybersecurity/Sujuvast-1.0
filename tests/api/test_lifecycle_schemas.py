"""The request and response models of the account lifecycle (SEC-V1-04, P4).

The API layer must not import the security package, so the schemas repeat some
formats of it: the length of a token, the digits of a TOTP code, the form of a
recovery code, the purposes of a step-up proof and the industries. These tests
assert that every copy equals its source, so a change of the source cannot leave
the API with a stale format. They also show that the models are strict: only
the named fields, no conversion of a type, exact formats and no secret in a
repr.

Every token, password and code is synthetic.
"""

import typing
import uuid

import pytest
from pydantic import ValidationError

from carelog.api.v1.schemas import lifecycle as schema
from carelog.api.v1.schemas import platform as platform_schema
from carelog.database.postgres_migrations.v022_organizations import INDUSTRIES
from carelog.database.postgres_migrations.v022_organizations import (
    MAX_ORGANIZATION_NAME_LENGTH,
)
from carelog.notifications.provider import TOKEN_CHARACTERS
from carelog.notifications.provider import TOKEN_TEXT_LENGTH
from carelog.security import mfa_recovery
from carelog.security.lifecycle_policy import STEP_UP_PURPOSES
from carelog.security.mfa_policy import MFA_CODE_DIGITS
from carelog.security.mfa_policy import RECOVERY_CODE_TEXT_LENGTH
from carelog.security.passwords import MAX_PASSWORD_BYTES
from carelog.security.tokens import generate_token
from carelog.services.account_validation import validate_display_name
from carelog.services.account_validation import validate_email
from carelog.services.exceptions import InputValidationError
from tests.test_mfa_flow import DIGEST_KEY

PASSWORD = "synthetic schema passphrase 5"
RECOVERY_CODE = "A" * 22
TOTP_CODE = "123456"

# Six digits of another script: str.isdigit accepts them, the schema must not
NON_ASCII_DIGITS = "١٢٣٤٥٦"


# A. THE COPIES EQUAL THEIR SOURCES


def test_the_token_format_equals_the_security_format():
    token = generate_token()

    assert schema.TOKEN_LENGTH == TOKEN_TEXT_LENGTH
    assert len(token) == schema.TOKEN_LENGTH
    # A token that this server makes is accepted by every model that takes one
    schema.InvitationAcceptRequest(invitation_token=token)
    schema.InvitationRedeemRequest(
        invitation_token=token, display_name="Name", new_password=PASSWORD
    )
    schema.PasswordResetCompleteRequest(
        reset_token=token, new_password=PASSWORD, code=TOTP_CODE
    )


def test_invitation_redeem_acceptance_metadata_is_strict_and_separate():
    token = generate_token()
    acknowledgements = {
        "terms_accepted": "terms-test-v1",
        "privacy_acknowledged": "privacy-test-v1",
    }

    request = schema.InvitationRedeemRequest(
        invitation_token=token,
        display_name="Name",
        new_password=PASSWORD,
        acknowledgements=acknowledgements,
    )

    assert request.acknowledgements == acknowledgements
    with pytest.raises(ValidationError):
        schema.InvitationRedeemRequest(
            invitation_token=token,
            display_name="Name",
            new_password=PASSWORD,
            acknowledgements={"terms_accepted": "terms-test-v1"},
        )
    with pytest.raises(ValidationError):
        schema.InvitationRedeemRequest(
            invitation_token=token,
            display_name="Name",
            new_password=PASSWORD,
            acknowledgements={
                "terms_accepted": "terms-test-v1",
                "privacy_acknowledged": 1,
            },
        )


def test_the_token_alphabet_is_the_alphabet_of_the_tokens():
    # The shape check of the schema is the one of the notification package, so
    # every character of that alphabet is accepted and no other one is
    for character in TOKEN_CHARACTERS:
        schema.InvitationAcceptRequest(invitation_token=character * schema.TOKEN_LENGTH)
    for bad in ("+", "/", "=", " ", "ä", "\n"):
        with pytest.raises(ValidationError):
            schema.InvitationAcceptRequest(invitation_token=bad * schema.TOKEN_LENGTH)


def test_the_code_formats_equal_the_security_formats():
    assert schema.TOTP_CODE_LENGTH == MFA_CODE_DIGITS
    assert schema.RECOVERY_CODE_LENGTH == RECOVERY_CODE_TEXT_LENGTH
    assert schema.RECOVERY_CODE_ALPHABET == mfa_recovery.CODE_ALPHABET
    assert schema.DIGITS == "0123456789"


def test_the_recovery_codes_that_the_server_makes_pass_the_schema():
    digester = mfa_recovery.RecoveryCodeDigester(key=DIGEST_KEY)

    codes, digests = mfa_recovery.new_recovery_code_batch(1, digester, 20)

    assert len(codes) == 20
    for code in codes:
        assert len(code) == schema.RECOVERY_CODE_LENGTH
        schema.RecoveryRedeemRequest(recovery_code=code)


def test_the_step_up_purposes_equal_the_security_purposes():
    purposes = typing.get_args(schema.StepUpPurpose)

    assert tuple(purposes) == tuple(STEP_UP_PURPOSES)


def test_the_provisioning_formats_equal_their_sources():
    industry = platform_schema.OrganizationProvision.model_fields["industry"]

    assert tuple(typing.get_args(industry.annotation)) == tuple(INDUSTRIES)
    assert platform_schema.MAX_ORGANIZATION_NAME_LENGTH == MAX_ORGANIZATION_NAME_LENGTH
    assert platform_schema.REQUEST_KEY_LENGTH == len(str(uuid.uuid4()))


def test_the_resource_limits_are_not_below_the_service_limits():
    # The limits of the schema are only resource limits: they must never be
    # stricter than the service that decides
    assert schema.MAX_PASSWORD_LENGTH == MAX_PASSWORD_BYTES

    name = "n" * schema.MAX_DISPLAY_NAME_LENGTH
    assert validate_display_name(name) == name
    with pytest.raises(InputValidationError):
        validate_display_name(name + "n")

    local = "a" * (schema.MAX_EMAIL_LENGTH - len("@example.com"))
    email = local + "@example.com"
    assert len(email) == schema.MAX_EMAIL_LENGTH
    assert validate_email(email) == email
    schema.PasswordResetRequest(email=email)
    with pytest.raises(ValidationError):
        schema.PasswordResetRequest(email=email + "m")


# B. THE MODELS ARE STRICT


def test_a_request_with_an_unknown_field_is_refused():
    token = generate_token()
    cases = (
        (schema.InvitationAcceptRequest, {"invitation_token": token}),
        (
            schema.InvitationRedeemRequest,
            {"invitation_token": token, "display_name": "Name", "new_password": PASSWORD},
        ),
        (schema.ActivationCompleteRequest, {"authenticator_id": 1, "code": TOTP_CODE}),
        (schema.PasswordResetRequest, {"email": "a@example.com"}),
        (
            schema.PasswordResetCompleteRequest,
            {"reset_token": token, "new_password": PASSWORD, "code": TOTP_CODE},
        ),
        (schema.RecoveryRedeemRequest, {"recovery_code": RECOVERY_CODE}),
        (schema.RecoveryCompleteRequest, {"authenticator_id": 1, "code": TOTP_CODE}),
        (
            schema.StepUpRequest,
            {"purpose": "password-change", "password": PASSWORD, "code": TOTP_CODE},
        ),
        (schema.PasswordChangeRequest, {"new_password": PASSWORD}),
        (schema.MfaReplacementConfirmRequest, {"authenticator_id": 1, "code": TOTP_CODE}),
    )

    for model, fields in cases:
        # The valid request is accepted ...
        model(**fields)
        # ... and the same request with one more field is not
        extended = dict(fields)
        extended["user_id"] = 1
        with pytest.raises(ValidationError):
            model(**extended)


def test_a_type_is_never_converted():
    token = generate_token()

    with pytest.raises(ValidationError):
        schema.PasswordResetRequest(email=5)
    with pytest.raises(ValidationError):
        schema.PasswordChangeRequest(new_password=123456789012345)
    with pytest.raises(ValidationError):
        schema.ActivationCompleteRequest(authenticator_id="1", code=TOTP_CODE)
    with pytest.raises(ValidationError):
        schema.ActivationCompleteRequest(authenticator_id=1, code=123456)
    with pytest.raises(ValidationError):
        schema.ActivationCompleteRequest(authenticator_id=True, code=TOTP_CODE)
    with pytest.raises(ValidationError):
        schema.InvitationAcceptRequest(invitation_token=token.encode("ascii"))


@pytest.mark.parametrize("authenticator_id", [0, -1, 2**63, 1.5, None])
def test_an_authenticator_id_must_be_a_positive_bigint(authenticator_id):
    with pytest.raises(ValidationError):
        schema.ActivationCompleteRequest(authenticator_id=authenticator_id, code=TOTP_CODE)


@pytest.mark.parametrize(
    "code",
    ["", "12345", "1234567", "12345a", "12 456", "+12345", "-12345", NON_ASCII_DIGITS],
)
def test_a_totp_code_is_exactly_six_ascii_digits(code):
    with pytest.raises(ValidationError):
        schema.ActivationCompleteRequest(authenticator_id=1, code=code)
    with pytest.raises(ValidationError):
        schema.StepUpRequest(purpose="password-change", password=PASSWORD, code=code)


@pytest.mark.parametrize(
    "code",
    ["", "A" * 21, "A" * 23, "!" * 22, "A" * 21 + "+", "A" * 21 + " ", "A" * 21 + "ä"],
)
def test_a_recovery_code_has_the_exact_form(code):
    with pytest.raises(ValidationError):
        schema.RecoveryRedeemRequest(recovery_code=code)


@pytest.mark.parametrize("token", ["", "abc", "A" * 42, "A" * 44, "A" * 5000, "!" * 43])
def test_an_emailed_token_has_the_exact_form(token):
    with pytest.raises(ValidationError):
        schema.InvitationAcceptRequest(invitation_token=token)
    with pytest.raises(ValidationError):
        schema.PasswordResetCompleteRequest(
            reset_token=token, new_password=PASSWORD, code=TOTP_CODE
        )


def test_a_password_reset_needs_exactly_one_second_factor():
    token = generate_token()

    schema.PasswordResetCompleteRequest(
        reset_token=token, new_password=PASSWORD, code=TOTP_CODE
    )
    schema.PasswordResetCompleteRequest(
        reset_token=token, new_password=PASSWORD, recovery_code=RECOVERY_CODE
    )
    with pytest.raises(ValidationError):
        schema.PasswordResetCompleteRequest(reset_token=token, new_password=PASSWORD)
    with pytest.raises(ValidationError):
        schema.PasswordResetCompleteRequest(
            reset_token=token,
            new_password=PASSWORD,
            code=TOTP_CODE,
            recovery_code=RECOVERY_CODE,
        )


def test_a_step_up_purpose_must_be_one_of_the_known_purposes():
    for purpose in STEP_UP_PURPOSES:
        schema.StepUpRequest(purpose=purpose, password=PASSWORD, code=TOTP_CODE)
    for purpose in ("", "anything", "Password-Change", "password_change", 1):
        with pytest.raises(ValidationError):
            schema.StepUpRequest(purpose=purpose, password=PASSWORD, code=TOTP_CODE)


@pytest.mark.parametrize("password", ["", "p" * (schema.MAX_PASSWORD_LENGTH + 1)])
def test_a_password_has_a_resource_limit_only(password):
    with pytest.raises(ValidationError):
        schema.PasswordChangeRequest(new_password=password)
    with pytest.raises(ValidationError):
        schema.StepUpRequest(purpose="password-change", password=password, code=TOTP_CODE)


# C. NO SECRET IN A REPR, NO TOKEN IN A RESPONSE


def test_no_secret_is_in_the_repr_of_a_request():
    token = generate_token()
    other_token = generate_token()
    models = (
        schema.InvitationRedeemRequest(
            invitation_token=token, display_name="Name", new_password=PASSWORD
        ),
        schema.InvitationAcceptRequest(invitation_token=token),
        schema.ActivationCompleteRequest(authenticator_id=1, code=TOTP_CODE),
        schema.PasswordResetCompleteRequest(
            reset_token=other_token,
            new_password=PASSWORD,
            recovery_code=RECOVERY_CODE,
        ),
        schema.RecoveryRedeemRequest(recovery_code=RECOVERY_CODE),
        schema.RecoveryCompleteRequest(authenticator_id=1, code=TOTP_CODE),
        schema.StepUpRequest(purpose="password-change", password=PASSWORD, code=TOTP_CODE),
        schema.PasswordChangeRequest(new_password=PASSWORD),
        schema.MfaReplacementConfirmRequest(authenticator_id=1, code=TOTP_CODE),
    )
    secrets = (token, other_token, PASSWORD, RECOVERY_CODE, TOTP_CODE)

    for model in models:
        for text in (repr(model), str(model)):
            for secret in secrets:
                assert secret not in text


def test_a_validation_error_does_not_show_the_secret():
    with pytest.raises(ValidationError) as caught:
        schema.StepUpRequest(purpose="not-a-purpose", password=PASSWORD, code=TOTP_CODE)

    text = str(caught.value)
    assert PASSWORD not in text
    assert TOTP_CODE not in text


def test_no_response_model_has_a_field_for_a_token_or_a_verifier():
    models = (
        schema.ActivationStartedResponse,
        schema.RecoveryStartedResponse,
        schema.AcceptedResponse,
        schema.EnrollmentResponse,
        schema.RecoveryCodesResponse,
        schema.MfaStatusResponse,
        schema.InvitationAcceptResponse,
        platform_schema.OrganizationProvisionResponse,
    )
    words = ("token", "digest", "verifier", "proof", "password", "hash")

    for model in models:
        for name in model.model_fields:
            for word in words:
                assert word not in name


def test_the_one_time_values_of_a_response_are_only_the_documented_ones():
    # The seed, the provisioning URI and the recovery codes are shown once.
    # Nothing else in a response is a secret.
    assert sorted(schema.EnrollmentResponse.model_fields) == [
        "authenticator_id",
        "expires_at",
        "provisioning_uri",
        "seed_text",
    ]
    assert sorted(schema.RecoveryCodesResponse.model_fields) == ["recovery_codes"]
    assert sorted(schema.MfaStatusResponse.model_fields) == [
        "authenticator_active",
        "recovery_codes_remaining",
    ]
