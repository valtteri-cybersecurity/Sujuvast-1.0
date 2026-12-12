"""The security parts of the business services of the lifecycle (SEC-V1-04, P3).

The invitation service and the organization provisioning service live in the
service layer (carelog/services). They need three things that belong to this
package and that the service layer must not touch directly: the rate limit of
the invitation issue, the new invitation token with its digest, and the
step-up proof of a provisioning request with the quota of the lifecycle
policy. This module wraps exactly those, in two small objects that trusted
code (the runtime wiring or a test) builds and gives to the services:

- InvitationIssuer: admit() passes the rate limit "invitation_issue" with the
  organization and the normalized target address as the account key (so one
  organization cannot use up the budget of another, and the source and global
  dimensions still bound a flood), new_token() makes a token and its purpose
  bound digest. Both run BEFORE the transaction of the service, and after the
  service checked that the caller is an admin of the organization.
- ProvisioningGate: reads the quota and its window from the lifecycle policy,
  makes the digest of a step-up proof token and consumes the proof in the
  transaction of the provisioning request.

Both refuse to work in production and staging while no lifecycle policy is
approved (require_lifecycle_policy), like every other lifecycle service. The
objects keep no state: no cache, lock, connection or thread. A token and a
digest exist only in the value that new_token returns.

new_invitation_token is also used by the operator command that issues the
bootstrap invitation, so there is one definition of an invitation token.
"""

from carelog.security.lifecycle_policy import DEVELOPMENT_LIFECYCLE_POLICY
from carelog.security.lifecycle_policy import LifecyclePolicy
from carelog.security.lifecycle_policy import STEP_UP_PURPOSE_ORGANIZATION_PROVISION
from carelog.security.lifecycle_policy import require_lifecycle_policy
from carelog.security.mfa_service import run_rate_limited_with_key
from carelog.security.rate_limit_policy import POOL_ARGON2ID_STANDARD
from carelog.security.rate_limit_policy import PURPOSE_INVITATION_ISSUE
from carelog.security.rate_limiter import DistributedRateLimiter
from carelog.security.step_up import consume_step_up
from carelog.security.step_up import hash_step_up_token
from carelog.security.tokens import generate_token
from carelog.security.tokens import hash_token

INVITATION_TOKEN_PURPOSE = "invitation"
# The account key of the invitation limit: organization id, separator, address.
INVITATION_KEY_PREFIX = "invitation-org-"
INVITATION_KEY_SEPARATOR = ":"

ARGUMENT_ERROR = "invalid lifecycle gate argument"
CHANGE_ERROR = "a lifecycle gate cannot be changed"


def new_invitation_token() -> tuple[str, bytes]:
    """Return (token, digest) of a new invitation token.

    The token is the only copy of the secret: the caller sends it by email
    after the commit and stores only the digest. The digest is bound to the
    purpose "invitation".
    """
    token = generate_token()
    digest = hash_token(token, purpose=INVITATION_TOKEN_PURPOSE)
    return (token, digest)


def _admit_without_work() -> None:
    # The admission has nothing to run: the lease of the limiter is given back
    # at once. The counters stay reserved, so the rate limit counts the attempt.
    return None


class InvitationIssuer:
    """The rate limit, the token and the lifetime of an invitation issue."""

    __slots__ = ("_limiter", "_policy")

    def __init__(
        self,
        *,
        limiter: DistributedRateLimiter,
        lifecycle_policy: LifecyclePolicy = DEVELOPMENT_LIFECYCLE_POLICY,
    ) -> None:
        valid = True
        if type(limiter) is not DistributedRateLimiter:
            valid = False
        elif limiter.purpose != PURPOSE_INVITATION_ISSUE:
            valid = False
        elif type(lifecycle_policy) is not LifecyclePolicy:
            valid = False

        # Raise here, outside of any except block.
        if not valid:
            raise ValueError(ARGUMENT_ERROR)
        object.__setattr__(self, "_limiter", limiter)
        object.__setattr__(self, "_policy", lifecycle_policy)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError(CHANGE_ERROR)

    def __delattr__(self, name: str) -> None:
        raise AttributeError(CHANGE_ERROR)

    def __repr__(self) -> str:
        return "InvitationIssuer(<hidden>)"

    @property
    def lifetime_seconds(self) -> int:
        """The lifetime of a new invitation, in whole seconds."""
        return int(self._policy.invitation_lifetime.total_seconds())

    @property
    def max_open_invitations(self) -> int:
        """The cap of open invitations of one organization."""
        return self._policy.max_open_invitations_per_organization

    def admit(self, organization_id: int, email_key: str, source: object) -> None:
        """Pass the rate limit of the invitation issue, or raise.

        organization_id is the organization of the verified access of the
        caller and email_key the normalized target address: the account bucket
        belongs to that pair, so an admin of one organization cannot spend the
        budget that another organization has for the same address. The source
        and the global dimensions are shared and bound a flood of any kind.
        source is the TrustedSourceContext of the caller. The errors are those
        of the password gate, so the API layer answers them alike (429 or 503).
        The caller has already checked that the caller is an admin.
        """
        require_lifecycle_policy(self._policy)
        if type(organization_id) is not int:
            raise TypeError(ARGUMENT_ERROR)
        if organization_id < 1:
            raise ValueError(ARGUMENT_ERROR)
        if type(email_key) is not str:
            raise TypeError(ARGUMENT_ERROR)
        if len(email_key) == 0:
            raise ValueError(ARGUMENT_ERROR)
        account_key = (
            INVITATION_KEY_PREFIX
            + str(organization_id)
            + INVITATION_KEY_SEPARATOR
            + email_key
        )
        run_rate_limited_with_key(
            self._limiter,
            PURPOSE_INVITATION_ISSUE,
            account_key,
            source,
            POOL_ARGON2ID_STANDARD,
            _admit_without_work,
        )

    def new_token(self) -> tuple[str, bytes]:
        """Return (token, digest) of a new invitation token."""
        require_lifecycle_policy(self._policy)
        return new_invitation_token()


class ProvisioningGate:
    """The step-up proof and the quota of an organization provisioning."""

    __slots__ = ("_policy",)

    def __init__(
        self, *, lifecycle_policy: LifecyclePolicy = DEVELOPMENT_LIFECYCLE_POLICY
    ) -> None:
        if type(lifecycle_policy) is not LifecyclePolicy:
            raise ValueError(ARGUMENT_ERROR)
        object.__setattr__(self, "_policy", lifecycle_policy)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError(CHANGE_ERROR)

    def __delattr__(self, name: str) -> None:
        raise AttributeError(CHANGE_ERROR)

    def __repr__(self) -> str:
        return "ProvisioningGate(<hidden>)"

    @property
    def quota(self) -> int:
        """The number of provisioning requests of one founder per window."""
        return self._policy.provisioning_quota

    @property
    def quota_window_seconds(self) -> int:
        """The window of the quota, in whole seconds."""
        return int(self._policy.provisioning_quota_window.total_seconds())

    def require_available(self) -> None:
        """Raise ConfigurationError in production while no policy is approved."""
        require_lifecycle_policy(self._policy)

    def proof_digest(self, token: object) -> bytes | None:
        """Return the digest of a well formed step-up token, or None."""
        return hash_step_up_token(token)

    def consume_proof(self, cursor: object, digest: bytes, context: object) -> bool:
        """Consume the organization-provision proof of the session of context.

        The caller wrote the account fence first and rolls back on False.
        """
        return consume_step_up(
            cursor, digest, STEP_UP_PURPOSE_ORGANIZATION_PROVISION, context
        )

