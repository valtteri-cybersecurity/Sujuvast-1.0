"""The security runtime of the HTTP layer (SEC-V1-03).

SecurityRuntime holds everything that the authentication endpoints and the
SecurityContext dependency need, and nothing that changes: connection
factories, the two rate limiters, the key provider, the scope id, the session
policy, the clock and the parsed HTTP settings. It keeps no connection, cache,
secret copy or lock. Every database step opens its own short connection.

Where it comes from:

- A test (or a trusted startup code) sets app.state.security_runtime.
- Otherwise build_runtime_from_environment is tried for every request. It
  fails closed with SecurityRuntimeUnavailableError (HTTP 503) whenever
  anything is missing. In production and staging it ALWAYS fails closed: the
  approved wiring (workload credentials of the database roles and an approved
  key provider) is not part of this phase. In development and test it fails
  closed too, because the repository has no persistent loader for the
  per-role database credentials and no persistent development key provider
  (DevKeyring reads nothing from the environment or from files, by design).
  A runtime for local work is therefore built by the code that starts the
  application and set on app.state.
"""

from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Request

from carelog.api.auth_errors import SecurityRuntimeUnavailableError
from carelog.api.session_transport import load_allowed_origins
from carelog.config.errors import ConfigurationError
from carelog.config.runtime_mode import get_runtime_mode
from carelog.config.runtime_mode import is_production_mode
from carelog.config.public_base_url import parse_public_base_url
from carelog.notifications.delivery import LifecycleNotifier
from carelog.security.rate_limiter import DistributedRateLimiter
from carelog.security.recovery_digest_key import is_recovery_digester
from carelog.security.session_policy import SessionPolicy

RUNTIME_ATTRIBUTE = "security_runtime"

# The methods that the lifecycle endpoints call on the facade. Only the shape
# is checked here: this layer names no type of the security package.
LIFECYCLE_METHODS = (
    "accepted_document_versions",
    "redeem_invitation",
    "begin_activation_enrollment",
    "complete_activation",
    "request_password_reset",
    "complete_password_reset",
    "redeem_recovery",
    "begin_recovery_enrollment",
    "complete_recovery",
    "issue_step_up",
    "change_password",
    "begin_mfa_replacement",
    "confirm_mfa_replacement",
    "regenerate_recovery_codes",
    "accept_invitation",
    "read_mfa_status",
)


# The purposes of the receipt limiters (rate_limit_policy.BUSINESS_PURPOSES)
RECEIPT_FILE_PURPOSE = "receipt_file"
RECEIPT_LIST_PURPOSE = "receipt_list"


@dataclass(frozen=True, slots=True)
class SecurityRuntime:
    """The immutable wiring of the authentication layer."""

    directory_connect: Callable
    auth_connect: Callable
    state_connect: Callable
    mfa_connect: Callable
    login_limiter: DistributedRateLimiter
    mfa_limiter: DistributedRateLimiter
    key_provider: object
    scope_id: bytes
    session_policy: SessionPolicy
    clock: Callable
    # Exact origins that may send unsafe requests. Empty: every unsafe
    # request is refused.
    allowed_origins: tuple = ()
    # Networks of the trusted proxies. Empty: no forwarding header is read.
    trusted_proxy_networks: tuple = ()
    # The keyed digester of the recovery codes (SEC-V1-04), loaded once by
    # carelog.security.recovery_digest_key.load_recovery_digester. None: the
    # key is unavailable, and everything that needs a recovery code answers
    # "unavailable". It is never a synthetic key.
    recovery_digester: object | None = None
    # The connection factories of the lifecycle capabilities (SEC-V1-04):
    # "activation" (invitation reads, activation, acceptance), "recovery"
    # (password reset and restricted recovery) and "credential" (password
    # change). None: the endpoints that need one answer "unavailable". There
    # is NO factory of the "operator" capability here: the operator commands
    # run in their own process and no API code can reach them.
    # The legacy activation factory is available only in development and test.
    activation_connect: Callable | None = None
    activation_verifier_connect: Callable | None = None
    recovery_connect: Callable | None = None
    credential_connect: Callable | None = None
    # The limiters of the lifecycle purposes (password_reset_request,
    # lifecycle_token, reauthentication, account_recovery). Each service
    # checks the purpose of the limiter it is given. None: unavailable.
    password_reset_limiter: DistributedRateLimiter | None = None
    lifecycle_token_limiter: DistributedRateLimiter | None = None
    reauthentication_limiter: DistributedRateLimiter | None = None
    recovery_limiter: DistributedRateLimiter | None = None
    # The InvitationIssuer and the ProvisioningGate of the security package
    # (rate limit, token and lifetime of an invitation; step-up proof and
    # quota of a provisioning). Opaque here: the API never reads inside them.
    invitation_issuer: object | None = None
    provisioning_gate: object | None = None
    # The LifecycleNotifier (delivery after commit) and the validated
    # CARELOG_PUBLIC_BASE_URL. Links are built only from that URL, never from a
    # request. In production the notifier must have an approved provider.
    notifier: LifecycleNotifier | None = None
    public_base_url: str | None = None
    # The key hook of organization provisioning (SEC-V1-05 seam). A
    # development hook is refused in production and staging.
    key_hook: object | None = None
    # The facade of the account lifecycle endpoints (SEC-V1-04, P4). It lives
    # in the security package and is stateless: it takes this runtime for the
    # connection factories, limiters, digester and notifier, and it is opaque
    # here. None: the lifecycle endpoints answer "unavailable" (503).
    lifecycle: object | None = None
    # The counters-only limiters of the receipt routes (RECEIPT-03, R7): the
    # business purposes receipt_file (upload and file open) and receipt_list.
    # None: allowed only in development and test; production and staging
    # refuse the receipt routes (503).
    receipt_file_limiter: DistributedRateLimiter | None = None
    receipt_list_limiter: DistributedRateLimiter | None = None

    def __post_init__(self) -> None:
        valid = True
        if not callable(self.directory_connect):
            valid = False
        elif not callable(self.auth_connect):
            valid = False
        elif not callable(self.state_connect):
            valid = False
        elif not callable(self.mfa_connect):
            valid = False
        elif type(self.login_limiter) is not DistributedRateLimiter:
            valid = False
        elif type(self.mfa_limiter) is not DistributedRateLimiter:
            valid = False
        elif type(self.scope_id) is not bytes:
            valid = False
        elif type(self.session_policy) is not SessionPolicy:
            valid = False
        elif not callable(self.clock):
            valid = False
        elif type(self.allowed_origins) is not tuple:
            valid = False
        elif type(self.trusted_proxy_networks) is not tuple:
            valid = False
        elif self.recovery_digester is not None:
            # The security package decides what a digester is: this layer
            # keeps the opaque object and names no key-holding type.
            if not is_recovery_digester(self.recovery_digester):
                valid = False

        if valid:
            valid = self._lifecycle_parts_are_valid()

        # Raise here, outside of any except block.
        if not valid:
            raise SecurityRuntimeUnavailableError()

    def _lifecycle_parts_are_valid(self) -> bool:
        connects = (
            self.activation_connect,
            self.activation_verifier_connect,
            self.recovery_connect,
            self.credential_connect,
        )
        for connect in connects:
            if connect is not None:
                if not callable(connect):
                    return False
        if self.activation_verifier_connect is not None:
            if self.activation_verifier_connect is self.activation_connect:
                return False

        limiters = (
            self.password_reset_limiter,
            self.lifecycle_token_limiter,
            self.reauthentication_limiter,
            self.recovery_limiter,
            self.receipt_file_limiter,
            self.receipt_list_limiter,
        )
        for limiter in limiters:
            if limiter is not None:
                if type(limiter) is not DistributedRateLimiter:
                    return False

        # A receipt limiter must have its own purpose
        if self.receipt_file_limiter is not None:
            if self.receipt_file_limiter.purpose != RECEIPT_FILE_PURPOSE:
                return False
        if self.receipt_list_limiter is not None:
            if self.receipt_list_limiter.purpose != RECEIPT_LIST_PURPOSE:
                return False

        # The gates come from trusted wiring. Only their shape is checked
        # here (the methods that the services call): this layer names no type
        # of the security package for them.
        if self.invitation_issuer is not None:
            if not _has_methods(self.invitation_issuer, ("admit", "new_token")):
                return False
        if self.provisioning_gate is not None:
            if not _has_methods(
                self.provisioning_gate,
                ("require_available", "proof_digest", "consume_proof"),
            ):
                return False

        # A mode that cannot be read counts as production: fail closed.
        production = _is_production_runtime()

        # The legacy activation can submit a TOTP step directly. The local
        # verifier factory does not establish workload isolation.
        if production and self.activation_connect is not None:
            return False
        if production and self.activation_verifier_connect is not None:
            return False

        if self.public_base_url is not None:
            if not _is_valid_public_base_url(
                self.public_base_url, self.allowed_origins, production
            ):
                return False

        if self.notifier is not None:
            if type(self.notifier) is not LifecycleNotifier:
                return False
            if self.public_base_url is not None:
                if self.notifier.public_base_url != self.public_base_url:
                    return False
            if production:
                if not self.notifier.is_approved_for_production():
                    return False

        if self.key_hook is not None:
            if not callable(getattr(self.key_hook, "prepare", None)):
                return False
            if production:
                if getattr(self.key_hook, "is_development", False) is True:
                    return False

        if self.lifecycle is not None:
            if not _has_methods(self.lifecycle, LIFECYCLE_METHODS):
                return False

        return True

    def __repr__(self) -> str:
        # Nothing of the wiring is shown.
        return "SecurityRuntime(<hidden>)"


def _has_methods(value: object, names: tuple) -> bool:
    for name in names:
        if not callable(getattr(value, name, None)):
            return False
    return True


def _is_production_runtime() -> bool:
    # True in production and staging, and also when the mode cannot be read.
    mode = None
    failed = False
    try:
        mode = get_runtime_mode()
    except ConfigurationError:
        failed = True
    if failed:
        return True
    return is_production_mode(mode)


def _is_valid_public_base_url(
    value: object, allowed_origins: tuple, production: bool
) -> bool:
    valid = True
    try:
        parse_public_base_url(value, allowed_origins, production)
    except ConfigurationError:
        valid = False
    return valid


def build_runtime_from_environment() -> SecurityRuntime:
    """Build the runtime from the process environment, or fail closed.

    See the module text: there is no approved loader yet, so this always
    raises SecurityRuntimeUnavailableError after it has checked the mode.
    """
    mode = None
    failed = False
    try:
        mode = get_runtime_mode()
    except ConfigurationError:
        failed = True

    if failed:
        raise SecurityRuntimeUnavailableError()
    if is_production_mode(mode):
        # No approved wiring of the database roles and the key provider.
        raise SecurityRuntimeUnavailableError()

    # Development and test: no persistent loader exists in the repository.
    raise SecurityRuntimeUnavailableError()


def resolve_allowed_origins(app) -> tuple:
    """Return the allowed origins for an application, without a request.

    The runtime of the application is used when there is one. Otherwise the
    origins come from CARELOG_ALLOWED_ORIGINS (empty by default). An unusable
    runtime or an invalid setting raises SecurityRuntimeUnavailableError.
    """
    runtime = getattr(app.state, RUNTIME_ATTRIBUTE, None)
    if runtime is not None:
        if type(runtime) is not SecurityRuntime:
            raise SecurityRuntimeUnavailableError()
        return runtime.allowed_origins
    return load_allowed_origins()


def get_security_runtime(request: Request) -> SecurityRuntime:
    """FastAPI dependency: the runtime of the application, or a 503."""
    runtime = getattr(request.app.state, RUNTIME_ATTRIBUTE, None)
    if runtime is not None:
        if type(runtime) is not SecurityRuntime:
            raise SecurityRuntimeUnavailableError()
        return runtime
    return build_runtime_from_environment()


def get_lifecycle_runtime(request: Request) -> SecurityRuntime:
    """FastAPI dependency: the runtime, with the lifecycle facade, or a 503.

    A runtime without the facade cannot run an account lifecycle step. The
    answer is the generic temporary failure, never a success and never a
    refusal that says what is missing.
    """
    runtime = get_security_runtime(request)
    if runtime.lifecycle is None:
        raise SecurityRuntimeUnavailableError()
    return runtime
