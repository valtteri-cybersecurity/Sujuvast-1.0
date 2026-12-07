"""Read the stored MFA challenge of a token (SEC-V1-03).

The second step of a login (complete_mfa_login) needs the
PasswordAuthenticationResult of the password step. The HTTP layer must not
take it from the client. The authenticity of a challenge is its stored row
(see mfa_service), so this function rebuilds the result from that row: the
user, the generation, the credential id and version are the stored values of
the challenge and nothing of the request.

It only reads, in one read-only transaction, with the "auth" capability and the
same bounded retry of definite rollbacks as the other services. It does not
consume anything: consumption, TOTP replay protection and the checks of the
credential version and the generation happen in the transaction of
issue_session. An unknown, malformed, foreign-purpose or expired challenge
gives None, and the caller answers with one uniform refusal.
"""

from collections.abc import Callable

from carelog.database.repositories.select_mfa_challenge_by_digest import (
    select_mfa_challenge_by_digest,
)
from carelog.security.mfa_policy import CHALLENGE_PURPOSE_MFA_LOGIN
from carelog.security.mfa_service import _hash_challenge_token
from carelog.security.password_authentication import PasswordAuthenticationResult
from carelog.security.session_policy import DEVELOPMENT_POLICY
from carelog.security.session_policy import SessionPolicy
from carelog.security.session_policy import read_clock
from carelog.security.session_policy import system_clock
from carelog.security.session_policy import to_database_time
from carelog.security.session_service import _run_with_retries

ARGUMENT_ERROR = "invalid MFA challenge lookup argument"


def find_challenge_result(
    challenge_token: object,
    auth_connect: Callable,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
) -> PasswordAuthenticationResult | None:
    """Return the password step result of a stored, open challenge, or None.

    A failure of the database raises SessionUnavailableError (fail closed).
    """
    if type(policy) is not SessionPolicy:
        raise ValueError(ARGUMENT_ERROR)
    now = read_clock(clock)

    digest = _hash_challenge_token(challenge_token)
    if digest is None:
        return None

    def work(cursor: object) -> tuple:
        # Read only: the transaction is rolled back.
        return (select_mfa_challenge_by_digest(cursor, digest), False)

    row = _run_with_retries(auth_connect, work, policy.max_issue_attempts)
    if row is None:
        return None
    return _result_from_row(row, to_database_time(now))


def _result_from_row(row: dict, database_now: object) -> PasswordAuthenticationResult | None:
    if row["purpose"] != CHALLENGE_PURPOSE_MFA_LOGIN:
        return None
    if not _is_positive_int(row["user_id"]):
        return None
    if not _is_positive_int(row["auth_generation"]):
        return None
    if not _is_positive_int(row["credential_id"]):
        return None
    if not _is_positive_int(row["credential_version"]):
        return None

    expires_at = row["expires_at"]
    if expires_at is None:
        return None
    if expires_at <= database_now:
        return None

    # The values come from the row. The password step is already done, and a
    # password alone never completes a login: mfa_required is always True.
    return PasswordAuthenticationResult(
        user_id=row["user_id"],
        auth_generation=row["auth_generation"],
        credential_id=row["credential_id"],
        credential_version=row["credential_version"],
        password_verified=True,
        mfa_required=True,
        rehash_required=False,
    )


def _is_positive_int(value: object) -> bool:
    if type(value) is not int:
        return False
    return value >= 1
