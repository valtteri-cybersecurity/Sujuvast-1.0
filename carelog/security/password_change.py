"""Password change of a signed-in user (SEC-V1-04, design section 5.8).

Changing the password needs a step-up proof with the purpose "password-change"
(carelog.security.step_up): the person proved the old password AND a current
TOTP code again, in one request, for this session. The proof is single use.

Order of the work, with the "credential" capability:

1. The step-up proof is validated with a read (it is not consumed). A missing,
   used, expired or foreign proof is refused BEFORE Argon2id starts, so a
   caller without a proof cannot make the server hash.
2. The new password passes the policy and the blocklist. A refused password
   consumes nothing: the proof stays usable.
3. The new password is hashed with NO connection open.
4. ONE transaction:
   1. the fences of the account (the account fence first, then the memberships),
   2. the step-up proof is consumed (it is the authoritative check),
   3. the credential is changed with a compare-and-set on the version that was
      read after the fences (the version grows once),
   4. a new generation is appended (compare-and-set on the session generation),
   5. every session of the account gets a revocation marker. The session that
      asked is revoked too: the person signs in again with the new password.

A failure before the commit changes nothing. A failure during the commit
raises SessionCommitUnknownError and is never retried: the person tries to sign
in with the new password. The service keeps no state. The password, the
verifier, the token and the digest are never logged or put into an error.
"""

from collections.abc import Callable
from dataclasses import dataclass

from carelog.database.repositories.revoke_user_sessions import revoke_user_sessions
from carelog.database.repositories.select_password_credential import (
    select_password_credential,
)
from carelog.database.repositories.set_local_lock_timeout import (
    set_local_lock_timeout,
)
from carelog.database.repositories.update_password_credential import (
    update_password_credential,
)
from carelog.security.account_fences import FENCE_LOCK_TIMEOUT_MS
from carelog.security.account_fences import bump_security_fences
from carelog.security.lifecycle_policy import STEP_UP_PURPOSE_PASSWORD_CHANGE
from carelog.security.lifecycle_support import append_generation
from carelog.security.lifecycle_support import hash_new_password_checked
from carelog.security.passwords import DEFAULT_CONFIG
from carelog.security.passwords import PasswordHashingConfig
from carelog.security.security_context import SecurityContext
from carelog.security.session_policy import DEVELOPMENT_POLICY
from carelog.security.session_policy import SessionPolicy
from carelog.security.session_policy import read_clock
from carelog.security.session_policy import system_clock
from carelog.security.session_service import _run_with_retries
from carelog.security.step_up import consume_step_up
from carelog.security.step_up import hash_step_up_token
from carelog.security.step_up import validate_step_up

# Internal reasons. They are not for a client.
REASON_CHANGED = "changed"
REASON_REFUSED = "refused"
REASON_STEP_UP_REQUIRED = "step_up_required"
REASON_WEAK_PASSWORD = "weak_password"
CHANGE_REASONS = (
    REASON_CHANGED,
    REASON_REFUSED,
    REASON_STEP_UP_REQUIRED,
    REASON_WEAK_PASSWORD,
)

ARGUMENT_ERROR = "invalid password change argument"
RESULT_ERROR = "invalid password change result"


@dataclass(frozen=True, slots=True)
class PasswordChangeOutcome:
    """The answer of change_password.

    violation is the REASON_ code of the password policy for a weak password,
    otherwise None. It is a fixed code, never a part of the password.
    """

    reason: str
    violation: str | None = None

    def __post_init__(self) -> None:
        valid = True
        if self.reason not in CHANGE_REASONS:
            valid = False
        elif self.reason == REASON_WEAK_PASSWORD:
            if type(self.violation) is not str:
                valid = False
        elif self.violation is not None:
            valid = False

        if not valid:
            raise ValueError(RESULT_ERROR)

    @property
    def changed(self) -> bool:
        return self.reason == REASON_CHANGED


def change_password(
    context: object,
    step_up_token: object,
    new_password: object,
    credential_connect: Callable,
    blocklist: object,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    clock: Callable = system_clock,
    config: PasswordHashingConfig = DEFAULT_CONFIG,
) -> PasswordChangeOutcome:
    """Change the password of the owner of a session (design section 5.8).

    context is the SecurityContext of the request: the user and the session come
    from it, never from the request. credential_connect opens a connection of
    the "credential" capability. After a change every session of the account,
    the current one included, is invalid.
    """
    _check_policy(policy)
    read_clock(clock)
    if type(context) is not SecurityContext:
        raise TypeError(ARGUMENT_ERROR)
    if type(config) is not PasswordHashingConfig:
        raise TypeError(ARGUMENT_ERROR)

    # A malformed proof needs no work.
    digest = hash_step_up_token(step_up_token)
    if digest is None:
        return PasswordChangeOutcome(REASON_STEP_UP_REQUIRED)

    # The proof is checked before Argon2id starts. The consumption below is
    # the decision.
    usable = validate_step_up(
        context,
        step_up_token,
        STEP_UP_PURPOSE_PASSWORD_CHANGE,
        credential_connect,
        policy,
    )
    if not usable:
        return PasswordChangeOutcome(REASON_STEP_UP_REQUIRED)

    # No connection is open while the password is hashed.
    verifier, violation = hash_new_password_checked(new_password, blocklist, config)
    new_password = None
    if violation is not None:
        return PasswordChangeOutcome(REASON_WEAK_PASSWORD, violation)

    user_id = context.user_id

    def work(cursor: object) -> tuple:
        # Bounded wait (SEC-V1-04D-R4B): 55P03 -> rollback -> generic 503,
        # never retried.
        set_local_lock_timeout(cursor, FENCE_LOCK_TIMEOUT_MS)

        # 1. The fences first (SEC-18 and SEC-V1-04). A missing account fence
        # row fails closed: nothing is written.
        if not bump_security_fences(cursor, user_id):
            return (REASON_REFUSED, False)

        # 2. The proof, once.
        if not consume_step_up(cursor, digest, STEP_UP_PURPOSE_PASSWORD_CHANGE, context):
            return (REASON_STEP_UP_REQUIRED, False)

        # 3. The credential, with a compare-and-set on the version that is
        # read now, after the fences.
        credential = select_password_credential(cursor, user_id)
        if credential is None:
            return (REASON_REFUSED, False)
        changed = update_password_credential(
            cursor, user_id, credential["version"], verifier, "argon2id"
        )
        if not changed:
            return (REASON_REFUSED, False)

        # 4. A new generation. The session of the request must be of the
        # current generation.
        if append_generation(cursor, user_id, context.auth_generation) is None:
            return (REASON_REFUSED, False)

        # 5. Every session of the account ends.
        revoke_user_sessions(cursor, user_id)
        return (REASON_CHANGED, True)

    reason = _run_with_retries(credential_connect, work, policy.max_issue_attempts)
    verifier = None
    if reason == REASON_CHANGED:
        return PasswordChangeOutcome(REASON_CHANGED)
    if reason == REASON_STEP_UP_REQUIRED:
        return PasswordChangeOutcome(REASON_STEP_UP_REQUIRED)
    return PasswordChangeOutcome(REASON_REFUSED)


def _check_policy(policy: object) -> None:
    if type(policy) is not SessionPolicy:
        raise ValueError(ARGUMENT_ERROR)
