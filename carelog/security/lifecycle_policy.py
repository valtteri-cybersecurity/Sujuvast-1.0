"""Policy values of the account lifecycle (SEC-V1-04, design section 14).

All values are chosen by the server. A client can never choose a lifetime, a
cap, a quota or a response time. The values below are a bounded DEVELOPMENT
profile. The roadmap has no approved production values, so production use is
an open decision: in production and staging no policy is approved, and every
lifecycle service refuses to run (require_lifecycle_policy raises
ConfigurationError). Production startup keeps failing closed for the same
reason (carelog.config.startup).

A policy outside the system limits below cannot be created, so a later
organization or deployment specific policy can only choose values inside them.
Expiry decisions always use the database clock (invariant 10): these values
are only the lifetimes that are added to it.

The rate limit policies of the four new purposes (section 13) are here too.
They follow the shape of the policies of mfa_policy.py: every dimension has a
burst rule and a sustained rule, and both capacity pools have a limit.
"""

from dataclasses import dataclass
from datetime import timedelta

from carelog.config.errors import ConfigurationError
from carelog.config.runtime_mode import get_runtime_mode
from carelog.config.runtime_mode import is_production_mode
from carelog.security.mfa_policy import MAX_RECOVERY_CODE_COUNT
from carelog.security.mfa_policy import RECOVERY_CODE_COUNT
from carelog.security.mfa_policy import STEP_UP_FRESHNESS
from carelog.security.rate_limit_policy import CapacityRule
from carelog.security.rate_limit_policy import DIMENSION_ACCOUNT
from carelog.security.rate_limit_policy import DIMENSION_ACCOUNT_SOURCE
from carelog.security.rate_limit_policy import DIMENSION_GLOBAL
from carelog.security.rate_limit_policy import DIMENSION_SOURCE
from carelog.security.rate_limit_policy import LimitRule
from carelog.security.rate_limit_policy import POOL_ARGON2ID_STANDARD
from carelog.security.rate_limit_policy import POOL_ARGON2ID_STRONG
from carelog.security.rate_limit_policy import PURPOSE_INVITATION_ISSUE
from carelog.security.rate_limit_policy import PURPOSE_LIFECYCLE_TOKEN
from carelog.security.rate_limit_policy import PURPOSE_PASSWORD_RESET_REQUEST
from carelog.security.rate_limit_policy import PURPOSE_REAUTHENTICATION
from carelog.security.rate_limit_policy import RateLimitPolicy

# The development defaults of the design (section 14).
INVITATION_LIFETIME = timedelta(hours=72)
BOOTSTRAP_INVITATION_LIFETIME = timedelta(hours=24)
ACTIVATION_PROCESS_LIFETIME = timedelta(minutes=30)
PASSWORD_RESET_LIFETIME = timedelta(minutes=30)
STEP_UP_PROOF_LIFETIME = STEP_UP_FRESHNESS
MAX_OPEN_INVITATIONS_PER_ORGANIZATION = 100
MAX_OPEN_RESETS_PER_USER = 3
MAX_OPEN_STEP_UP_PER_SESSION = 3
PROVISIONING_QUOTA = 3
PROVISIONING_QUOTA_WINDOW = timedelta(hours=24)
RESET_REQUEST_RESPONSE_FLOOR = timedelta(milliseconds=750)
LIFECYCLE_RETENTION = timedelta(days=30)

# The uses of a step-up proof (design section 7). They match the CHECK
# constraint of step_up_proofs.
STEP_UP_PURPOSE_PASSWORD_CHANGE = "password-change"
STEP_UP_PURPOSE_MFA_CHANGE = "mfa-change"
STEP_UP_PURPOSE_RECOVERY_CODES = "recovery-codes"
STEP_UP_PURPOSE_ORGANIZATION_PROVISION = "organization-provision"
STEP_UP_PURPOSES = (
    STEP_UP_PURPOSE_PASSWORD_CHANGE,
    STEP_UP_PURPOSE_MFA_CHANGE,
    STEP_UP_PURPOSE_RECOVERY_CODES,
    STEP_UP_PURPOSE_ORGANIZATION_PROVISION,
)

# System limits. A policy outside them is refused.
MIN_INVITATION_LIFETIME = timedelta(hours=1)
MAX_INVITATION_LIFETIME = timedelta(days=14)
MAX_BOOTSTRAP_INVITATION_LIFETIME = timedelta(hours=72)
MIN_PROCESS_LIFETIME = timedelta(minutes=5)
MAX_PROCESS_LIFETIME = timedelta(hours=2)
MIN_STEP_UP_PROOF_LIFETIME = timedelta(seconds=30)
MAX_OPEN_LIMIT = 1000
MAX_QUOTA = 100
MIN_QUOTA_WINDOW = timedelta(hours=1)
MAX_QUOTA_WINDOW = timedelta(days=7)
MIN_RESPONSE_FLOOR = timedelta(milliseconds=100)
MAX_RESPONSE_FLOOR = timedelta(seconds=5)
MIN_RETENTION = timedelta(days=1)
MAX_RETENTION = timedelta(days=365)

POLICY_ERROR = "invalid lifecycle policy"
POLICY_NOT_APPROVED_ERROR = "no lifecycle policy is approved for this runtime mode"


def _is_plain_int(value: object) -> bool:
    # bool is a subclass of int and is not accepted.
    return type(value) is int


def _is_duration_between(value: object, lowest: timedelta, highest: timedelta) -> bool:
    if type(value) is not timedelta:
        return False
    if value < lowest:
        return False
    if value > highest:
        return False
    return True


def _is_count_between(value: object, lowest: int, highest: int) -> bool:
    if not _is_plain_int(value):
        return False
    if value < lowest:
        return False
    if value > highest:
        return False
    return True


@dataclass(frozen=True, slots=True)
class LifecyclePolicy:
    """The lifetimes, caps and quotas of the account lifecycle."""

    invitation_lifetime: timedelta
    bootstrap_invitation_lifetime: timedelta
    activation_process_lifetime: timedelta
    password_reset_lifetime: timedelta
    step_up_proof_lifetime: timedelta
    max_open_invitations_per_organization: int
    max_open_resets_per_user: int
    max_open_step_up_per_session: int
    provisioning_quota: int
    provisioning_quota_window: timedelta
    reset_request_response_floor: timedelta
    lifecycle_retention: timedelta
    recovery_code_count: int

    def __post_init__(self) -> None:
        valid = self._is_valid()

        # Raise here, outside of any except block.
        if not valid:
            raise ValueError(POLICY_ERROR)

    def _is_valid(self) -> bool:
        if not _is_duration_between(
            self.invitation_lifetime, MIN_INVITATION_LIFETIME, MAX_INVITATION_LIFETIME
        ):
            return False
        if not _is_duration_between(
            self.bootstrap_invitation_lifetime,
            MIN_INVITATION_LIFETIME,
            MAX_BOOTSTRAP_INVITATION_LIFETIME,
        ):
            return False
        if not _is_duration_between(
            self.activation_process_lifetime, MIN_PROCESS_LIFETIME, MAX_PROCESS_LIFETIME
        ):
            return False
        if not _is_duration_between(
            self.password_reset_lifetime, MIN_PROCESS_LIFETIME, MAX_PROCESS_LIFETIME
        ):
            return False
        # A proof is never valid longer than the freshness of a strong
        # session of SEC-25.
        if not _is_duration_between(
            self.step_up_proof_lifetime, MIN_STEP_UP_PROOF_LIFETIME, STEP_UP_FRESHNESS
        ):
            return False
        if not _is_count_between(self.max_open_invitations_per_organization, 1, MAX_OPEN_LIMIT):
            return False
        if not _is_count_between(self.max_open_resets_per_user, 1, 10):
            return False
        if not _is_count_between(self.max_open_step_up_per_session, 1, 10):
            return False
        if not _is_count_between(self.provisioning_quota, 1, MAX_QUOTA):
            return False
        if not _is_duration_between(
            self.provisioning_quota_window, MIN_QUOTA_WINDOW, MAX_QUOTA_WINDOW
        ):
            return False
        if not _is_duration_between(
            self.reset_request_response_floor, MIN_RESPONSE_FLOOR, MAX_RESPONSE_FLOOR
        ):
            return False
        if not _is_duration_between(self.lifecycle_retention, MIN_RETENTION, MAX_RETENTION):
            return False
        if not _is_count_between(self.recovery_code_count, 1, MAX_RECOVERY_CODE_COUNT):
            return False
        return True


# A bounded DEVELOPMENT profile. It is not a production policy.
DEVELOPMENT_LIFECYCLE_POLICY = LifecyclePolicy(
    invitation_lifetime=INVITATION_LIFETIME,
    bootstrap_invitation_lifetime=BOOTSTRAP_INVITATION_LIFETIME,
    activation_process_lifetime=ACTIVATION_PROCESS_LIFETIME,
    password_reset_lifetime=PASSWORD_RESET_LIFETIME,
    step_up_proof_lifetime=STEP_UP_PROOF_LIFETIME,
    max_open_invitations_per_organization=MAX_OPEN_INVITATIONS_PER_ORGANIZATION,
    max_open_resets_per_user=MAX_OPEN_RESETS_PER_USER,
    max_open_step_up_per_session=MAX_OPEN_STEP_UP_PER_SESSION,
    provisioning_quota=PROVISIONING_QUOTA,
    provisioning_quota_window=PROVISIONING_QUOTA_WINDOW,
    reset_request_response_floor=RESET_REQUEST_RESPONSE_FLOOR,
    lifecycle_retention=LIFECYCLE_RETENTION,
    recovery_code_count=RECOVERY_CODE_COUNT,
)

# The policies that are approved for production and staging. There are none:
# the production values are an open decision, so production fails closed.
PRODUCTION_APPROVED_POLICIES = ()


def is_policy_approved_for_production(policy: object) -> bool:
    """Tell whether a policy is on the approved list for production."""
    for approved in PRODUCTION_APPROVED_POLICIES:
        if policy == approved:
            return True
    return False


def require_lifecycle_policy(policy: object) -> LifecyclePolicy:
    """Return the policy if a lifecycle service may run with it.

    A value that is not a LifecyclePolicy raises ValueError. In production and
    staging a policy that is not on the approved list (today: every policy) is
    refused with ConfigurationError, and so is a missing or invalid runtime
    mode. Nothing is cached: every call reads the mode again.
    """
    if type(policy) is not LifecyclePolicy:
        raise ValueError(POLICY_ERROR)

    mode = None
    failed = False
    try:
        mode = get_runtime_mode()
    except ConfigurationError:
        failed = True

    # A mode that cannot be read is never treated as development.
    if failed:
        raise ConfigurationError(POLICY_NOT_APPROVED_ERROR)
    if is_production_mode(mode):
        if not is_policy_approved_for_production(policy):
            raise ConfigurationError(POLICY_NOT_APPROVED_ERROR)
    return policy


def _build_rate_limit_policy(
    purpose: str,
    account_rules: tuple,
    source_rules: tuple,
    account_source_rules: tuple,
    global_rules: tuple,
) -> RateLimitPolicy:
    # Every tuple holds the burst limit (60 seconds) and the sustained limit
    # (3600 seconds) of one dimension.
    rules = (
        LimitRule(DIMENSION_ACCOUNT, 60, account_rules[0]),
        LimitRule(DIMENSION_ACCOUNT, 3600, account_rules[1]),
        LimitRule(DIMENSION_SOURCE, 60, source_rules[0]),
        LimitRule(DIMENSION_SOURCE, 3600, source_rules[1]),
        LimitRule(DIMENSION_ACCOUNT_SOURCE, 60, account_source_rules[0]),
        LimitRule(DIMENSION_ACCOUNT_SOURCE, 3600, account_source_rules[1]),
        LimitRule(DIMENSION_GLOBAL, 60, global_rules[0]),
        LimitRule(DIMENSION_GLOBAL, 3600, global_rules[1]),
    )
    return RateLimitPolicy(
        purpose=purpose,
        rules=rules,
        capacity=(
            CapacityRule(POOL_ARGON2ID_STANDARD, 4),
            CapacityRule(POOL_ARGON2ID_STRONG, 2),
        ),
        lease_seconds=30,
        max_store_attempts=3,
        backoff_base_seconds=0.02,
        backoff_cap_seconds=0.2,
        retention_grace_seconds=300,
    )


# A reset request sends one email, so the limits protect mailboxes and bound
# the timing of the enumeration of addresses. The account key is the
# normalized email.
DEVELOPMENT_PASSWORD_RESET_REQUEST_POLICY = _build_rate_limit_policy(
    PURPOSE_PASSWORD_RESET_REQUEST, (3, 5), (10, 50), (2, 5), (100, 1500)
)

# The account key is the digest of the token (hex), so a token that is guessed
# at random is counted per token only. The source and global dimensions carry
# the protection. Hashing a new password leases a capacity slot.
DEVELOPMENT_LIFECYCLE_TOKEN_POLICY = _build_rate_limit_policy(
    PURPOSE_LIFECYCLE_TOKEN, (5, 20), (20, 100), (5, 20), (200, 3000)
)

# The password check of a step-up proof (Argon2id, one capacity slot). The
# account key is user-<id>.
DEVELOPMENT_REAUTHENTICATION_POLICY = _build_rate_limit_policy(
    PURPOSE_REAUTHENTICATION, (5, 20), (20, 100), (3, 10), (200, 3000)
)

# An invitation sends one email to a third party. The account key is the
# organization of the verified caller together with the normalized target
# email, so an admin cannot spend the budget that another organization has for
# the same address. The source and global dimensions bound a flood of any kind
# across organizations (the admin check runs before the limiter).
DEVELOPMENT_INVITATION_ISSUE_POLICY = _build_rate_limit_policy(
    PURPOSE_INVITATION_ISSUE, (3, 10), (20, 100), (3, 10), (100, 1500)
)
