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
from carelog.security.rate_limiter import DistributedRateLimiter
from carelog.security.session_policy import SessionPolicy

RUNTIME_ATTRIBUTE = "security_runtime"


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

        # Raise here, outside of any except block.
        if not valid:
            raise SecurityRuntimeUnavailableError()

    def __repr__(self) -> str:
        # Nothing of the wiring is shown.
        return "SecurityRuntime(<hidden>)"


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
