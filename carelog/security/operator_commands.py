"""The operator commands of the account lifecycle (SEC-V1-04, design 5.14, 11.1).

OperatorCommands runs only with a connection of the "operator" database
capability (the factory is injected). That capability has no INSERT on
mfa_authenticator_revocations and no column grant that could invite a member,
so the database itself refuses what the commands must never do. The commands
are:

- bootstrap_platform_user: invites the first platform user (one bootstrap in
  progress at a time, and only while no identity holds an unrevoked
  provisioning permission). A bootstrap is in progress while its invitation
  waits, or was redeemed and its activation is not completed, expired or
  ended. The link goes to the notification provider, never to the output.
- invite_platform_user, resend_platform_invitation and
  status_platform_invitation manage later independent users with the
  standalone invitation kind. They do not reopen the first-bootstrap gate.
  Each completed activation receives only the standalone provisioning
  permission and must create its own organization through the protected
  provisioning route.
- grant_platform_permission and revoke_platform_permission.
- deactivate_account and reactivate_account. Reactivation never touches a
  factor: it succeeds only if the identity still has an Argon2id password
  credential and an unrevoked activated authenticator.
- revoke_invitation (bootstrap and standalone invitations).
- provision_recovery_digest_key (the wrapped HMAC key of the recovery codes;
  new_material also revokes every recovery set).
- quarantine_lifecycle_after_restore (revokes every open invitation).

There is NO command that resets, revokes, removes or replaces the factors of an
account, and none that moves an identity back to pending. A person who lost
every factor and every recovery code needs the product decision of a later
phase (the design lists this as an open decision).

Rules of every command:

- The operator reference (a ticket id, 1 to 64 printable ASCII characters
  without spaces) is required and is stored in every row that has a column for
  it. Rows of tables that have no such column (the lifecycle state, the
  generation, the session and recovery-set markers) cannot hold it; the command
  line adds a fixed audit log line with the command, the reference and the
  numeric ids.
- A command returns an OperatorResult: a fixed code, an exit code and numeric
  ids. Never an address, a token, a link, a verifier or a code.
- One transaction per command with the lock order of the design (platform
  guard, then the account fences, then the state change, the generation and the
  session revocations). Only a definite rollback (40001 or a deadlock, 40P01)
  is retried, a bounded number of times, with backoff and jitter, and the work
  has no side effect. After an unknown commit the
  result is "commit-unknown" and nothing is retried.
- Every command that writes bounds its lock waits first
  (OPERATOR_LOCK_TIMEOUT_MS, transaction-local): the commands that take the
  platform guard and, since SEC-V1-04D-R1B, the grant and the revocation of a
  platform permission and the reactivation, which take the account fences
  only. A longer wait (55P03) rolls the transaction back and the result is
  "unavailable"; the operator runs the command again later.
- No network call and no Argon2id run while a transaction is open: the key of
  the recovery digest is made BEFORE its transaction, and the notification is
  sent AFTER the commit.
- The class keeps no state between calls. It refuses to be built in production
  and staging: no approved credential provider and no approved lifecycle policy
  exist for them yet.
"""

import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass

from carelog.config.errors import ConfigurationError
from carelog.config.operation_budget import OPERATOR_OPERATION_BUDGET_SECONDS
from carelog.config.operation_budget import OperationBudget
from carelog.config.operation_budget import install_budget
from carelog.config.operation_budget import remove_budget
from carelog.config.runtime_mode import get_runtime_mode
from carelog.config.runtime_mode import is_production_mode
from carelog.database.repositories.bump_account_fence import bump_account_fence
from carelog.database.repositories.count_open_bootstrap_invitations import (
    count_open_bootstrap_invitations,
)
from carelog.database.repositories.count_open_standalone_invitations_of_email import (
    count_open_standalone_invitations_of_email,
)
from carelog.database.repositories.count_unrevoked_platform_permissions import (
    count_unrevoked_platform_permissions,
)
from carelog.database.repositories.deactivate_account import deactivate_account
from carelog.database.repositories.insert_bootstrap_invitation import (
    insert_bootstrap_invitation,
)
from carelog.database.repositories.insert_standalone_invitation import (
    insert_standalone_invitation,
)
from carelog.database.repositories.insert_platform_permission import (
    insert_platform_permission,
)
from carelog.database.repositories.insert_alias_lookup_key import insert_alias_lookup_key
from carelog.database.repositories.profile_grants import grant_alias_profile
from carelog.database.repositories.profile_grants import revoke_alias_profile
from carelog.database.repositories.insert_recovery_digest_key import (
    insert_recovery_digest_key,
)
from carelog.database.repositories.lock_platform_guard import lock_platform_guard
from carelog.database.repositories.lock_platform_guard_without_update import (
    lock_platform_guard_without_update,
)
from carelog.database.repositories.reactivate_account import reactivate_account
from carelog.database.repositories.revoke_all_open_invitations import (
    revoke_all_open_invitations,
)
from carelog.database.repositories.revoke_all_recovery_sets import (
    revoke_all_recovery_sets,
)
from carelog.database.repositories.revoke_bootstrap_invitation import (
    revoke_bootstrap_invitation,
)
from carelog.database.repositories.revoke_standalone_invitation import (
    revoke_standalone_invitation,
)
from carelog.database.repositories.revoke_open_invitations_of_email import (
    revoke_open_invitations_of_email,
)
from carelog.database.repositories.revoke_platform_permission import (
    revoke_platform_permission,
)
from carelog.database.repositories.revoke_user_sessions import revoke_user_sessions
from carelog.database.repositories.select_account_auth_state import (
    select_account_auth_state,
)
from carelog.database.repositories.select_bootstrap_invitation import (
    select_bootstrap_invitation,
)
from carelog.database.repositories.select_standalone_invitation import (
    select_standalone_invitation,
)
from carelog.database.repositories.select_recovery_digest_key import (
    select_recovery_digest_key,
)
from carelog.database.repositories.select_user_by_email_key import (
    select_user_by_email_key,
)
from carelog.database.repositories.set_local_lock_timeout import (
    set_local_lock_timeout,
)
from carelog.notifications.provider import KIND_INVITATION_BOOTSTRAP
from carelog.notifications.provider import KIND_INVITATION_STANDALONE
from carelog.notifications.provider import is_valid_recipient
from carelog.security.account_fences import bump_security_fences
from carelog.security.errors import EncryptedDataError
from carelog.security.errors import KeyUnavailableError
from carelog.security.alias_nickname_protection import create_alias_lookup_key
from carelog.security.key_management import KEY_PURPOSE_RECOVERY_CODE_DIGEST
from carelog.security.key_management import KeyContext
from carelog.security.key_management import create_checked_data_key
from carelog.security.lifecycle_gates import new_invitation_token
from carelog.security.lifecycle_policy import DEVELOPMENT_LIFECYCLE_POLICY
from carelog.security.lifecycle_policy import LifecyclePolicy
from carelog.security.lifecycle_policy import require_lifecycle_policy
from carelog.security.lifecycle_support import append_generation
from carelog.security.session_service import SessionCommitUnknownError
from carelog.security.session_service import SessionUnavailableError
from carelog.security.session_service import _run_with_retries

EXIT_DONE = 0
EXIT_REFUSED = 2
EXIT_NOT_FOUND = 3
EXIT_UNAVAILABLE = 4
EXIT_CODES = (EXIT_DONE, EXIT_REFUSED, EXIT_NOT_FOUND, EXIT_UNAVAILABLE)

CODE_DONE = "done"
CODE_UNCHANGED = "unchanged"
CODE_INVALID_ARGUMENT = "invalid-argument"
CODE_NOT_FOUND = "not-found"
CODE_UNAVAILABLE = "unavailable"
CODE_COMMIT_UNKNOWN = "commit-unknown"
CODE_PLATFORM_USER_EXISTS = "platform-user-exists"
CODE_BOOTSTRAP_OPEN = "bootstrap-invitation-open"
CODE_PLATFORM_INVITATION_OPEN = "platform-invitation-open"
CODE_NOTIFICATION_FAILED = "notification-failed"
CODE_ACCOUNT_NOT_ACTIVE = "account-not-active"
CODE_PERMISSION_HELD = "permission-already-granted"
CODE_REACTIVATION_REFUSED = "reactivation-refused"
CODE_GENERATION_UNSAFE = "generation-unsafe"
CODE_INVITATION_COMPLETED = "invitation-completed"
CODE_KEY_EXISTS = "key-already-provisioned"
CODE_KEY_UNAVAILABLE = "key-provider-unavailable"
CODE_NOTIFIER_MISSING = "notifier-missing"

# Bootstrap keeps the original permission; standalone activation gets its own
# permission and the operator cannot grant it manually.
PLATFORM_PERMISSION_PROVISIONING = "organization-provisioning"
PLATFORM_PERMISSION_STANDALONE_PROVISIONING = "standalone-organization-provisioning"
GRANTABLE_PLATFORM_PERMISSIONS = (PLATFORM_PERMISSION_PROVISIONING,)
REVOCABLE_PLATFORM_PERMISSIONS = (
    PLATFORM_PERMISSION_PROVISIONING,
    PLATFORM_PERMISSION_STANDALONE_PROVISIONING,
)

COMMAND_NAME_CHARACTERS = "abcdefghijklmnopqrstuvwxyz-"
MAX_OPERATOR_REFERENCE_LENGTH = 64
DEK_ID_BYTES = 16
DEFAULT_ATTEMPTS = 3

# The longest wait of a command for one lock, in milliseconds (SEC-V1-04D-R1,
# finding F-04D-5). A command that takes the platform guard waits behind a
# redemption, a completion or an acceptance that holds it; a longer wait ends
# with SQLSTATE 55P03, a rollback and the result "unavailable" (not retried).
OPERATOR_LOCK_TIMEOUT_MS = 10000

LOGGER = logging.getLogger(__name__)

ARGUMENT_ERROR = "invalid operator argument"
PRODUCTION_ERROR = "operator commands are not available in this runtime mode"
CHANGE_ERROR = "operator commands cannot be changed"


@dataclass(frozen=True, slots=True)
class OperatorResult:
    """The fixed answer of a command: a code, an exit code and numeric ids."""

    code: str
    exit_code: int
    ids: tuple = ()

    def __post_init__(self) -> None:
        valid = True
        if type(self.code) is not str:
            valid = False
        elif len(self.code) == 0:
            valid = False
        elif self.exit_code not in EXIT_CODES:
            valid = False
        elif type(self.ids) is not tuple:
            valid = False
        else:
            for item in self.ids:
                if type(item) is not tuple:
                    valid = False
                elif len(item) != 2:
                    valid = False
                elif type(item[0]) is not str:
                    valid = False
                elif type(item[1]) is not int:
                    valid = False

        # Raise here, outside of any except block.
        if not valid:
            raise ValueError(ARGUMENT_ERROR)


def validate_operator_reference(value: object) -> str | None:
    """Return the operator reference if it is valid, else None.

    1 to 64 printable ASCII characters, without spaces (explicit loop, no
    pattern matching).
    """
    if type(value) is not str:
        return None
    if len(value) == 0:
        return None
    if len(value) > MAX_OPERATOR_REFERENCE_LENGTH:
        return None
    for character in value:
        code = ord(character)
        if code < 33 or code > 126:
            return None
    return value


def _refused(code: str) -> tuple:
    # A refusal rolls the transaction back: nothing is written.
    return (OperatorResult(code, EXIT_REFUSED), False)


def _unavailable() -> tuple:
    return (OperatorResult(CODE_UNAVAILABLE, EXIT_UNAVAILABLE), False)


def _not_found() -> tuple:
    return (OperatorResult(CODE_NOT_FOUND, EXIT_NOT_FOUND), False)


def _unchanged(ids: tuple) -> tuple:
    return (OperatorResult(CODE_UNCHANGED, EXIT_DONE, ids), False)


def _done(ids: tuple) -> tuple:
    return (OperatorResult(CODE_DONE, EXIT_DONE, ids), True)


class OperatorCommands:
    """The operator commands. See the module text."""

    __slots__ = (
        "_connect",
        "_notifier",
        "_key_provider",
        "_scope_id",
        "_policy",
        "_attempts",
    )

    def __init__(
        self,
        connect: Callable,
        *,
        notifier: object = None,
        key_provider: object = None,
        scope_id: bytes | None = None,
        lifecycle_policy: LifecyclePolicy = DEVELOPMENT_LIFECYCLE_POLICY,
        attempts: int = DEFAULT_ATTEMPTS,
    ) -> None:
        if not callable(connect):
            raise TypeError(ARGUMENT_ERROR)
        if type(lifecycle_policy) is not LifecyclePolicy:
            raise ValueError(ARGUMENT_ERROR)
        if type(attempts) is not int:
            raise TypeError(ARGUMENT_ERROR)
        if attempts < 1 or attempts > 10:
            raise ValueError(ARGUMENT_ERROR)
        if scope_id is not None:
            if type(scope_id) is not bytes:
                raise TypeError(ARGUMENT_ERROR)

        # Never in production or staging, and never with an unreadable mode.
        mode = None
        failed = False
        try:
            mode = get_runtime_mode()
        except ConfigurationError:
            failed = True
        if failed:
            raise ConfigurationError(PRODUCTION_ERROR)
        if is_production_mode(mode):
            raise ConfigurationError(PRODUCTION_ERROR)

        object.__setattr__(self, "_connect", connect)
        object.__setattr__(self, "_notifier", notifier)
        object.__setattr__(self, "_key_provider", key_provider)
        object.__setattr__(self, "_scope_id", scope_id)
        object.__setattr__(self, "_policy", lifecycle_policy)
        object.__setattr__(self, "_attempts", attempts)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError(CHANGE_ERROR)

    def __delattr__(self, name: str) -> None:
        raise AttributeError(CHANGE_ERROR)

    def __repr__(self) -> str:
        return "OperatorCommands(<hidden>)"

    # ------------------------------------------------------------------
    # bootstrap-platform-user
    # ------------------------------------------------------------------

    def bootstrap_platform_user(
        self, operator_reference: object, email: object
    ) -> OperatorResult:
        """Invite the first platform user. The link goes to the notifier."""
        reference = validate_operator_reference(operator_reference)
        address = _validate_email(email)
        if reference is None or address is None:
            return OperatorResult(CODE_INVALID_ARGUMENT, EXIT_REFUSED)

        # Without a way to deliver the link nothing is written: an invitation
        # whose token is lost would only block the next bootstrap.
        if not callable(getattr(self._notifier, "send_invitation", None)):
            return OperatorResult(CODE_NOTIFIER_MISSING, EXIT_UNAVAILABLE)

        require_lifecycle_policy(self._policy)
        lifetime_seconds = int(self._policy.bootstrap_invitation_lifetime.total_seconds())
        token, digest = new_invitation_token()

        def work(cursor):
            return _bootstrap_in_transaction(
                cursor, reference, address, digest, lifetime_seconds
            )

        value, failure = self._execute(work)
        if failure is not None:
            return failure
        result, expires_at = value
        if result.exit_code != EXIT_DONE:
            return result

        # After the commit. The token is in this frame only.
        delivered = self._notifier.send_invitation(
            KIND_INVITATION_BOOTSTRAP, address, token, None, expires_at
        )
        token = None
        if delivered is not True:
            # The invitation exists. The operator revokes it by id and starts
            # again, or sends nothing and lets it expire.
            return OperatorResult(CODE_NOTIFICATION_FAILED, EXIT_UNAVAILABLE, result.ids)
        return result

    def invite_platform_user(
        self, operator_reference: object, email: object
    ) -> OperatorResult:
        """Invite a later independent user without reopening bootstrap."""
        reference = validate_operator_reference(operator_reference)
        address = _validate_email(email)
        if reference is None or address is None:
            return OperatorResult(CODE_INVALID_ARGUMENT, EXIT_REFUSED)
        if not callable(getattr(self._notifier, "send_invitation", None)):
            return OperatorResult(CODE_NOTIFIER_MISSING, EXIT_UNAVAILABLE)

        require_lifecycle_policy(self._policy)
        lifetime_seconds = int(self._policy.invitation_lifetime.total_seconds())
        token, digest = new_invitation_token()

        def work(cursor):
            return _platform_invitation_in_transaction(
                cursor, reference, address, digest, lifetime_seconds
            )

        value, failure = self._execute(work)
        if failure is not None:
            return failure
        result, expires_at = value
        if result.exit_code != EXIT_DONE:
            return result

        delivered = self._notifier.send_invitation(
            KIND_INVITATION_STANDALONE, address, token, None, expires_at
        )
        token = None
        if delivered is not True:
            return OperatorResult(CODE_NOTIFICATION_FAILED, EXIT_UNAVAILABLE, result.ids)
        return result

    def resend_platform_invitation(
        self, operator_reference: object, invitation_id: object
    ) -> OperatorResult:
        """Replace an independent invitation with a new one and send it."""
        reference = validate_operator_reference(operator_reference)
        if reference is None or type(invitation_id) is not int or invitation_id < 1:
            return OperatorResult(CODE_INVALID_ARGUMENT, EXIT_REFUSED)
        if not callable(getattr(self._notifier, "send_invitation", None)):
            return OperatorResult(CODE_NOTIFIER_MISSING, EXIT_UNAVAILABLE)

        require_lifecycle_policy(self._policy)
        lifetime_seconds = int(self._policy.invitation_lifetime.total_seconds())
        token, digest = new_invitation_token()

        def work(cursor):
            return _resend_platform_invitation_in_transaction(
                cursor, reference, invitation_id, digest, lifetime_seconds
            )

        value, failure = self._execute(work)
        if failure is not None:
            return failure
        result, address, expires_at = value
        if result.exit_code != EXIT_DONE:
            return result

        delivered = self._notifier.send_invitation(
            KIND_INVITATION_STANDALONE, address, token, None, expires_at
        )
        token = None
        if delivered is not True:
            return OperatorResult(CODE_NOTIFICATION_FAILED, EXIT_UNAVAILABLE, result.ids)
        return result

    def status_platform_invitation(
        self, operator_reference: object, invitation_id: object
    ) -> OperatorResult:
        """Return a fixed-code status for an independent invitation."""
        reference = validate_operator_reference(operator_reference)
        if reference is None or type(invitation_id) is not int or invitation_id < 1:
            return OperatorResult(CODE_INVALID_ARGUMENT, EXIT_REFUSED)

        def work(cursor):
            return _status_platform_invitation_in_transaction(cursor, invitation_id)

        return self._run_result(work)

    # ------------------------------------------------------------------
    # grant-platform-permission, revoke-platform-permission
    # ------------------------------------------------------------------

    def grant_platform_permission(
        self, operator_reference: object, email: object, permission: object
    ) -> OperatorResult:
        """Grant a platform permission to an ACTIVE identity (once)."""
        reference = validate_operator_reference(operator_reference)
        address = _validate_email(email)
        if reference is None or address is None:
            return OperatorResult(CODE_INVALID_ARGUMENT, EXIT_REFUSED)
        if permission not in GRANTABLE_PLATFORM_PERMISSIONS:
            return OperatorResult(CODE_INVALID_ARGUMENT, EXIT_REFUSED)

        def work(cursor):
            return _grant_in_transaction(cursor, reference, address, permission)

        return self._run_result(work)

    def revoke_platform_permission(
        self, operator_reference: object, email: object, permission: object
    ) -> OperatorResult:
        """Revoke a platform permission. A second revocation changes nothing."""
        reference = validate_operator_reference(operator_reference)
        address = _validate_email(email)
        if reference is None or address is None:
            return OperatorResult(CODE_INVALID_ARGUMENT, EXIT_REFUSED)
        if permission not in REVOCABLE_PLATFORM_PERMISSIONS:
            return OperatorResult(CODE_INVALID_ARGUMENT, EXIT_REFUSED)

        def work(cursor):
            return _revoke_permission_in_transaction(cursor, reference, address, permission)

        return self._run_result(work)

    def grant_alias_profile(
        self, operator_reference: object, organization_id: object
    ) -> OperatorResult:
        """Grant Alias to one existing organization using the operator role."""
        reference = validate_operator_reference(operator_reference)
        if reference is None or type(organization_id) is not int or organization_id < 1:
            return OperatorResult(CODE_INVALID_ARGUMENT, EXIT_REFUSED)

        def work(cursor):
            grant_id = grant_alias_profile(cursor, organization_id, reference)
            if grant_id is None:
                return (OperatorResult(CODE_UNCHANGED, EXIT_DONE), False)
            return _done((("grant_id", grant_id),))

        return self._run_result(work)

    def revoke_alias_profile(
        self, operator_reference: object, organization_id: object
    ) -> OperatorResult:
        """Revoke Alias without deleting the grant audit row."""
        reference = validate_operator_reference(operator_reference)
        if reference is None or type(organization_id) is not int or organization_id < 1:
            return OperatorResult(CODE_INVALID_ARGUMENT, EXIT_REFUSED)

        def work(cursor):
            grant_id = revoke_alias_profile(cursor, organization_id, reference)
            if grant_id is None:
                return (OperatorResult(CODE_UNCHANGED, EXIT_DONE), False)
            return _done((("grant_id", grant_id),))

        return self._run_result(work)

    def provision_alias_lookup_key(
        self, operator_reference: object, organization_id: object
    ) -> OperatorResult:
        """Store one wrapped lookup key; never replace existing material."""
        reference = validate_operator_reference(operator_reference)
        if reference is None or type(organization_id) is not int or organization_id < 1:
            return OperatorResult(CODE_INVALID_ARGUMENT, EXIT_REFUSED)
        if self._key_provider is None or self._scope_id is None:
            return OperatorResult(CODE_KEY_UNAVAILABLE, EXIT_UNAVAILABLE)

        try:
            wrapped = create_alias_lookup_key(
                self._key_provider,
                scope_id=self._scope_id,
                organization_id=organization_id,
            )
        except (EncryptedDataError, KeyUnavailableError, TypeError, ValueError):
            return OperatorResult(CODE_KEY_UNAVAILABLE, EXIT_UNAVAILABLE)

        def work(cursor):
            if not insert_alias_lookup_key(cursor, organization_id, wrapped, reference):
                return (OperatorResult(CODE_KEY_EXISTS, EXIT_REFUSED), False)
            return _done((("organization_id", organization_id),))

        return self._run_result(work)

    # ------------------------------------------------------------------
    # deactivate-account, reactivate-account
    # ------------------------------------------------------------------

    def deactivate_account(
        self, operator_reference: object, email: object
    ) -> OperatorResult:
        """Deactivate an account and end everything that it holds (L5)."""
        reference = validate_operator_reference(operator_reference)
        address = _validate_email(email)
        if reference is None or address is None:
            return OperatorResult(CODE_INVALID_ARGUMENT, EXIT_REFUSED)

        def work(cursor):
            return _deactivate_in_transaction(cursor, reference, address)

        return self._run_result(work)

    def reactivate_account(
        self, operator_reference: object, email: object
    ) -> OperatorResult:
        """Reactivate a deactivated account (L6). No factor is touched.

        It succeeds only if the identity still has an Argon2id password
        credential and an unrevoked activated authenticator. No invitation and
        no message is sent.
        """
        reference = validate_operator_reference(operator_reference)
        address = _validate_email(email)
        if reference is None or address is None:
            return OperatorResult(CODE_INVALID_ARGUMENT, EXIT_REFUSED)

        def work(cursor):
            return _reactivate_in_transaction(cursor, address)

        return self._run_result(work)

    # ------------------------------------------------------------------
    # revoke-invitation, quarantine-lifecycle-after-restore
    # ------------------------------------------------------------------

    def revoke_invitation(
        self, operator_reference: object, invitation_id: object
    ) -> OperatorResult:
        """Revoke a bootstrap or standalone invitation idempotently."""
        reference = validate_operator_reference(operator_reference)
        if reference is None:
            return OperatorResult(CODE_INVALID_ARGUMENT, EXIT_REFUSED)
        if type(invitation_id) is not int:
            return OperatorResult(CODE_INVALID_ARGUMENT, EXIT_REFUSED)
        if invitation_id < 1:
            return OperatorResult(CODE_INVALID_ARGUMENT, EXIT_REFUSED)

        def work(cursor):
            return _revoke_invitation_in_transaction(cursor, reference, invitation_id)

        return self._run_result(work)

    def quarantine_lifecycle_after_restore(
        self, operator_reference: object
    ) -> OperatorResult:
        """Revoke every open invitation (reason "restored") after a restore."""
        reference = validate_operator_reference(operator_reference)
        if reference is None:
            return OperatorResult(CODE_INVALID_ARGUMENT, EXIT_REFUSED)

        def work(cursor):
            return _quarantine_in_transaction(cursor, reference)

        return self._run_result(work)

    # ------------------------------------------------------------------
    # provision-recovery-digest-key
    # ------------------------------------------------------------------

    def provision_recovery_digest_key(
        self, operator_reference: object, new_material: object = False
    ) -> OperatorResult:
        """Provision the wrapped HMAC key of the recovery codes.

        Without new_material it is refused if any key exists. With
        new_material (an incident command) it inserts the next material
        version and revokes every recovery set in the same transaction, and
        the people make new codes. The plaintext key is dropped at once: only
        the wrapped key is stored.
        """
        reference = validate_operator_reference(operator_reference)
        if reference is None:
            return OperatorResult(CODE_INVALID_ARGUMENT, EXIT_REFUSED)
        if type(new_material) is not bool:
            return OperatorResult(CODE_INVALID_ARGUMENT, EXIT_REFUSED)
        if self._key_provider is None or self._scope_id is None:
            return OperatorResult(CODE_KEY_UNAVAILABLE, EXIT_UNAVAILABLE)

        # 1. A first read, so a refusal does not ask the provider for a key.
        def check_work(cursor):
            return _check_key_state(cursor, new_material)

        checked, failure = self._execute(check_work)
        if failure is not None:
            return failure
        if checked.exit_code != EXIT_DONE:
            return checked

        # 2. The key is made BEFORE the transaction: no network call while a
        # transaction is open. A key that is not stored has no effect.
        generated = None
        failed = False
        try:
            context = KeyContext(
                scope_id=self._scope_id, key_purpose=KEY_PURPOSE_RECOVERY_CODE_DIGEST
            )
            generated = create_checked_data_key(self._key_provider, context=context)
        except (EncryptedDataError, KeyUnavailableError, TypeError, ValueError):
            failed = True
        if failed or generated is None:
            return OperatorResult(CODE_KEY_UNAVAILABLE, EXIT_UNAVAILABLE)

        # The plaintext of the data key is never read: only the wrapped form.
        wrapped = generated.wrapped
        generated = None
        dek_id = secrets.token_bytes(DEK_ID_BYTES)

        def work(cursor):
            return _provision_in_transaction(
                cursor, reference, new_material, wrapped, dek_id
            )

        return self._run_result(work)

    # ------------------------------------------------------------------

    def log_result(
        self, command: str, operator_reference: object, result: object
    ) -> None:
        """Write the audit line of a command.

        Some tables that a command writes have no column for the operator
        reference (the lifecycle state, the generation and the session
        markers). This line is the record of who did what: the command, the
        reference, the fixed result code and the numeric ids. It holds no
        address, token, link or code. A reference that is not valid is not
        written.
        """
        if type(command) is not str:
            raise TypeError(ARGUMENT_ERROR)
        if type(result) is not OperatorResult:
            raise TypeError(ARGUMENT_ERROR)
        if len(command) == 0 or len(command) > 64:
            raise ValueError(ARGUMENT_ERROR)
        for character in command:
            if character not in COMMAND_NAME_CHARACTERS:
                raise ValueError(ARGUMENT_ERROR)
        reference = validate_operator_reference(operator_reference)
        if reference is None:
            reference = "invalid"
        parts = []
        for name, number in result.ids:
            parts.append(name + "=" + str(number))
        LOGGER.info(
            "operator command: command=%s reference=%s result=%s ids=%s",
            command,
            reference,
            result.code,
            ",".join(parts),
        )

    def _execute(self, work: Callable) -> tuple:
        # work(cursor) returns (value, commit). A definite rollback is retried
        # a bounded number of times by _run_with_retries. Returns
        # (value, failure): failure is None when the transaction ran, else the
        # fixed result of the failure (no detail) and value is None. The
        # command runs inside its own time budget (SEC-V1-04D-R4B), which the
        # runner uses for the connect, the attempts and the statement timeout.
        unknown = False
        unavailable = False
        value = None
        budget_token = install_budget(OperationBudget(OPERATOR_OPERATION_BUDGET_SECONDS))
        try:
            try:
                value = _run_with_retries(self._connect, work, self._attempts)
            except SessionCommitUnknownError:
                unknown = True
            except SessionUnavailableError:
                unavailable = True
        finally:
            remove_budget(budget_token)

        if unknown:
            return (None, OperatorResult(CODE_COMMIT_UNKNOWN, EXIT_UNAVAILABLE))
        if unavailable:
            return (None, OperatorResult(CODE_UNAVAILABLE, EXIT_UNAVAILABLE))
        return (value, None)

    def _run_result(self, work: Callable) -> OperatorResult:
        # For a command whose transaction value is an OperatorResult.
        value, failure = self._execute(work)
        if failure is not None:
            return failure
        return value


# ----------------------------------------------------------------------
# The transactions. Each returns (value, commit). They have no side effect
# except database writes, so a retry of a definite rollback is safe.
# ----------------------------------------------------------------------


def _lock_guard(cursor: object) -> bool:
    # The first statements of every command that takes the platform guard:
    # the lock waits of the transaction are bounded, then the guard row is
    # written. A wait longer than OPERATOR_LOCK_TIMEOUT_MS raises
    # AuthStatementError (55P03); _execute turns it into "unavailable" after
    # the rollback. Returns False if the guard row is missing (fail closed).
    set_local_lock_timeout(cursor, OPERATOR_LOCK_TIMEOUT_MS)
    return lock_platform_guard(cursor)


def _bootstrap_in_transaction(
    cursor: object,
    reference: str,
    address: str,
    digest: bytes,
    lifetime_seconds: int,
) -> tuple:
    # The platform guard serializes the check and the insert. The completion of
    # a bootstrap activation writes the same row (design 5.1, step 1), so the
    # two never overlap: a completion that started first has committed its
    # permission when the counts below are read, and a completion that starts
    # later waits for this transaction.
    if not _lock_guard(cursor):
        return ((OperatorResult(CODE_UNAVAILABLE, EXIT_UNAVAILABLE), None), False)

    # No bootstrap while any unrevoked grant exists, even one of an inactive
    # identity (the operator can reactivate it).
    holders = count_unrevoked_platform_permissions(
        cursor, PLATFORM_PERMISSION_PROVISIONING
    )
    if holders > 0:
        return ((OperatorResult(CODE_PLATFORM_USER_EXISTS, EXIT_REFUSED), None), False)

    # No bootstrap while another one is in progress: an invitation that waits,
    # or one that was redeemed and whose activation is not completed, expired
    # or ended (see the repository). The redeemed invitation is consumed, so
    # it must be counted here, or two people could finish a bootstrap.
    if count_open_bootstrap_invitations(cursor) > 0:
        return ((OperatorResult(CODE_BOOTSTRAP_OPEN, EXIT_REFUSED), None), False)

    invitation_id = insert_bootstrap_invitation(
        cursor, address, reference, digest, lifetime_seconds
    )
    stored = select_bootstrap_invitation(cursor, invitation_id)
    if stored is None:
        return ((OperatorResult(CODE_UNAVAILABLE, EXIT_UNAVAILABLE), None), False)

    ids = (("invitation_id", invitation_id),)
    result = OperatorResult(CODE_DONE, EXIT_DONE, ids)
    return ((result, stored["expires_at"]), True)


def _platform_invitation_in_transaction(
    cursor: object,
    reference: str,
    address: str,
    digest: bytes,
    lifetime_seconds: int,
) -> tuple:
    if not _lock_guard(cursor):
        return ((_unavailable()[0], None), False)

    account = select_user_by_email_key(cursor, address.lower())
    if account is not None:
        return ((_refused(CODE_PLATFORM_USER_EXISTS)[0], None), False)
    if count_open_standalone_invitations_of_email(cursor, address.lower()) > 0:
        return ((_refused(CODE_PLATFORM_INVITATION_OPEN)[0], None), False)

    invitation_id = insert_standalone_invitation(
        cursor, address, reference, digest, lifetime_seconds
    )
    stored = select_standalone_invitation(cursor, invitation_id)
    if stored is None:
        return ((_unavailable()[0], None), False)
    result = OperatorResult(CODE_DONE, EXIT_DONE, (("invitation_id", invitation_id),))
    return ((result, stored["expires_at"]), True)


def _resend_platform_invitation_in_transaction(
    cursor: object,
    reference: str,
    invitation_id: int,
    digest: bytes,
    lifetime_seconds: int,
) -> tuple:
    set_local_lock_timeout(cursor, OPERATOR_LOCK_TIMEOUT_MS)
    stored = select_standalone_invitation(cursor, invitation_id)
    if stored is not None:
        if not lock_platform_guard_without_update(cursor):
            return ((_unavailable()[0], None, None), False)
        stored = select_standalone_invitation(cursor, invitation_id)
    elif not lock_platform_guard(cursor):
        return ((_unavailable()[0], None, None), False)
    if stored is None:
        return ((_not_found()[0], None, None), False)
    if stored["is_completed"]:
        return ((_refused(CODE_INVITATION_COMPLETED)[0], None, None), False)
    if stored["is_revoked"]:
        return ((_not_found()[0], None, None), False)
    if not revoke_standalone_invitation(cursor, invitation_id, reference):
        return ((_refused(CODE_INVITATION_COMPLETED)[0], None, None), False)

    new_id = insert_standalone_invitation(
        cursor, stored["email"], reference, digest, lifetime_seconds
    )
    replacement = select_standalone_invitation(cursor, new_id)
    if replacement is None:
        return ((_unavailable()[0], None, None), False)
    result = OperatorResult(CODE_DONE, EXIT_DONE, (("invitation_id", new_id),))
    return ((result, stored["email"], replacement["expires_at"]), True)


def _status_platform_invitation_in_transaction(
    cursor: object, invitation_id: int
) -> tuple:
    stored = select_standalone_invitation(cursor, invitation_id)
    if stored is None:
        return _not_found()
    ids = (("invitation_id", invitation_id),)
    if stored["is_revoked"]:
        return (OperatorResult("invitation-revoked", EXIT_DONE, ids), False)
    if stored["is_completed"]:
        return (OperatorResult("invitation-completed", EXIT_DONE, ids), False)
    if stored["is_expired"]:
        return (OperatorResult("invitation-expired", EXIT_DONE, ids), False)
    return (OperatorResult("invitation-open", EXIT_DONE, ids), False)


def _grant_in_transaction(
    cursor: object, reference: str, address: str, permission: str
) -> tuple:
    # The platform guard first, then the account fence (the order of every
    # guard writer). A bootstrap counts the unrevoked platform permissions
    # under the guard, so a grant must write the same row: without it a
    # bootstrap and a grant could both commit and leave a bootstrap open
    # while a holder exists (on PostgreSQL by timing, on an optimistic
    # database because the two transactions write no common row).
    if not _lock_guard(cursor):
        return _unavailable()

    account = select_user_by_email_key(cursor, address.lower())
    if account is None:
        return _not_found()
    user_id = account["id"]

    # The account fence first, then the state is read again in a new statement.
    if not bump_account_fence(cursor, user_id):
        return _refused(CODE_ACCOUNT_NOT_ACTIVE)
    account = select_user_by_email_key(cursor, address.lower())
    if account is None:
        return _not_found()
    if account["lifecycle_state"] != "active":
        return _refused(CODE_ACCOUNT_NOT_ACTIVE)

    permission_id = insert_platform_permission(cursor, user_id, permission, reference)
    if permission_id is None:
        return _refused(CODE_PERMISSION_HELD)

    return _done((("user_id", user_id), ("permission_id", permission_id)))


def _revoke_permission_in_transaction(
    cursor: object, reference: str, address: str, permission: str
) -> tuple:
    # Every lock wait is bounded (the fence below), like a guard command.
    set_local_lock_timeout(cursor, OPERATOR_LOCK_TIMEOUT_MS)

    account = select_user_by_email_key(cursor, address.lower())
    if account is None:
        return _not_found()
    user_id = account["id"]

    if not bump_account_fence(cursor, user_id):
        return _refused(CODE_ACCOUNT_NOT_ACTIVE)

    ids = (("user_id", user_id),)
    if revoke_platform_permission(cursor, user_id, permission, reference):
        return _done(ids)
    # Nothing was granted or it was revoked already: a revocation is idempotent.
    return _unchanged(ids)


def _deactivate_in_transaction(cursor: object, reference: str, address: str) -> tuple:
    email_key = address.lower()

    # The platform guard first: open invitations of the address are revoked.
    if not _lock_guard(cursor):
        return _unavailable()

    account = select_user_by_email_key(cursor, email_key)
    if account is None:
        return _not_found()
    user_id = account["id"]
    ids = (("user_id", user_id),)

    # fences(U): the account fence and the fence of every membership.
    if not bump_security_fences(cursor, user_id):
        return _refused(CODE_ACCOUNT_NOT_ACTIVE)

    # The state is read AFTER the fences, in a new statement.
    if not deactivate_account(cursor, user_id):
        # Deactivated already (or gone): a second deactivation changes nothing.
        return _unchanged(ids)

    revoke_open_invitations_of_email(cursor, email_key, reference)

    # A pending identity has no generation and no session yet.
    state = select_account_auth_state(cursor, user_id)
    if state is not None:
        if append_generation(cursor, user_id, state["auth_generation"]) is None:
            return _refused(CODE_GENERATION_UNSAFE)
        revoke_user_sessions(cursor, user_id)

    return _done(ids)


def _reactivate_in_transaction(cursor: object, address: str) -> tuple:
    # Every lock wait is bounded (the fences below), like a guard command.
    set_local_lock_timeout(cursor, OPERATOR_LOCK_TIMEOUT_MS)

    account = select_user_by_email_key(cursor, address.lower())
    if account is None:
        return _not_found()
    user_id = account["id"]
    ids = (("user_id", user_id),)

    if not bump_security_fences(cursor, user_id):
        return _refused(CODE_REACTIVATION_REFUSED)

    # ONE statement that needs the deactivated state, an Argon2id password
    # credential and an unrevoked activated authenticator. No factor is
    # written, revoked or replaced.
    if not reactivate_account(cursor, user_id):
        return _refused(CODE_REACTIVATION_REFUSED)

    state = select_account_auth_state(cursor, user_id)
    if state is None:
        return _refused(CODE_GENERATION_UNSAFE)
    if append_generation(cursor, user_id, state["auth_generation"]) is None:
        return _refused(CODE_GENERATION_UNSAFE)
    revoke_user_sessions(cursor, user_id)

    return _done(ids)


def _revoke_invitation_in_transaction(
    cursor: object, reference: str, invitation_id: int
) -> tuple:
    set_local_lock_timeout(cursor, OPERATOR_LOCK_TIMEOUT_MS)
    stored = select_standalone_invitation(cursor, invitation_id)
    revoke = revoke_standalone_invitation
    if stored is not None:
        if not lock_platform_guard_without_update(cursor):
            return _unavailable()
        stored = select_standalone_invitation(cursor, invitation_id)
    else:
        if not lock_platform_guard(cursor):
            return _unavailable()
        stored = select_bootstrap_invitation(cursor, invitation_id)
        revoke = revoke_bootstrap_invitation
    if stored is None:
        return _not_found()

    ids = (("invitation_id", invitation_id),)
    if stored["is_revoked"]:
        return _unchanged(ids)
    if stored["is_completed"]:
        return _refused(CODE_INVITATION_COMPLETED)

    if revoke(cursor, invitation_id, reference):
        return _done(ids)
    return _refused(CODE_INVITATION_COMPLETED)


def _quarantine_in_transaction(cursor: object, reference: str) -> tuple:
    if not _lock_guard(cursor):
        return _unavailable()

    revoked = revoke_all_open_invitations(cursor, reference)
    return _done((("revoked_invitations", revoked),))


def _check_key_state(cursor: object, new_material: bool) -> tuple:
    current = select_recovery_digest_key(cursor)
    if current is not None:
        if not new_material:
            return _refused(CODE_KEY_EXISTS)
    return _unchanged(())


def _provision_in_transaction(
    cursor: object,
    reference: str,
    new_material: bool,
    wrapped: object,
    dek_id: bytes,
) -> tuple:
    # The platform guard row is written FIRST. Every transaction that stores a
    # new set of recovery codes writes the same row before it checks the key
    # version (see require_current_recovery_key), so a rotation and a
    # generation run one after the other: a set made under the old key either
    # committed before this statement and is revoked below, or is never
    # committed (its transaction sees the new version and refuses). No
    # advisory lock or trigger is needed. Fail closed if the row is missing.
    if not _lock_guard(cursor):
        return _unavailable()

    # The state is read after the guard: the first read was a different
    # transaction.
    current = select_recovery_digest_key(cursor)

    material_version = 1
    if current is not None:
        if not new_material:
            return _refused(CODE_KEY_EXISTS)
        material_version = current["material_version"] + 1

    key_id = insert_recovery_digest_key(
        cursor,
        material_version,
        wrapped.provider_id,
        wrapped.kek_id,
        wrapped.kek_version,
        dek_id,
        wrapped.wrapped_key,
        reference,
    )
    ids = (("key_id", key_id), ("material_version", material_version))

    if new_material:
        # Every code set was made with the old key: it can never be used again.
        revoke_all_recovery_sets(cursor)

    return _done(ids)


def _validate_email(email: object) -> str | None:
    # The same shape check that keeps control characters out of a message. The
    # letter case is kept for the stored address; the key is lower case.
    if not is_valid_recipient(email):
        return None
    return email
