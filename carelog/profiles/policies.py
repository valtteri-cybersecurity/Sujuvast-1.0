"""Deployment and organization policies of the customer profiles.

Combination rule: a profile is usable only if the deployment ceiling AND the
organization grant both allow it, so the usable profiles are the intersection
of the two. An organization grant never widens the deployment ceiling. An
organization without a grant for a profile is refused that profile. An empty
set of allowed profiles is valid and allows nothing.
"""

from dataclasses import dataclass

from carelog.profiles.immutability import refuse_reinitialization
from carelog.profiles.models import is_positive_id
from carelog.profiles.profile_types import ProfileType

# Error messages are fixed so that input values never appear in them.
ALLOWED_PROFILES_ERROR = "allowed_profiles must be a frozenset of ProfileType"
ORGANIZATION_ID_ERROR = "invalid organization_id"


def _check_allowed_profiles(allowed_profiles: object) -> None:
    if type(allowed_profiles) is not frozenset:
        raise TypeError(ALLOWED_PROFILES_ERROR)
    for profile_type in allowed_profiles:
        if type(profile_type) is not ProfileType:
            raise TypeError(ALLOWED_PROFILES_ERROR)


def _allows(allowed_profiles: frozenset[ProfileType], profile_type: object) -> bool:
    if type(profile_type) is not ProfileType:
        return False
    return profile_type in allowed_profiles


@refuse_reinitialization
@dataclass(frozen=True, kw_only=True)
class DeploymentProfilePolicy:
    """The profiles that one deployment may use at most."""

    allowed_profiles: frozenset[ProfileType]

    def __post_init__(self) -> None:
        _check_allowed_profiles(self.allowed_profiles)

    def allows(self, profile_type: object) -> bool:
        """Return True only for an exact ProfileType in the allowed set."""
        return _allows(self.allowed_profiles, profile_type)


@refuse_reinitialization
@dataclass(frozen=True, kw_only=True)
class OrganizationProfilePolicy:
    """The profiles that are granted to one organization."""

    organization_id: int
    allowed_profiles: frozenset[ProfileType]

    def __post_init__(self) -> None:
        if not is_positive_id(self.organization_id):
            raise ValueError(ORGANIZATION_ID_ERROR)
        _check_allowed_profiles(self.allowed_profiles)

    def allows(self, profile_type: object) -> bool:
        """Return True only for an exact ProfileType in the allowed set."""
        return _allows(self.allowed_profiles, profile_type)


# Trusted server code chooses the deployment policy. The engine never chooses
# it from the runtime mode, a role, an industry, a session or request data.

# Sujuvast 1.0 uses only the alias profile.
PRODUCTION_V1_DEPLOYMENT_POLICY = DeploymentProfilePolicy(
    allowed_profiles=frozenset({ProfileType.ALIAS})
)
DEVELOPMENT_DEPLOYMENT_POLICY = DeploymentProfilePolicy(
    allowed_profiles=frozenset({ProfileType.ALIAS, ProfileType.PERSON})
)
