"""Trusted construction of the customer profile registry and resolver.

Four things stay separate:

    deployment policy      the ceiling of the whole installation. Chosen here
                           from the policy name of the process environment
                           (carelog/config/profile_policy.py) with a fixed
                           mapping to code constants. The configuration holds
                           no list of profiles.
    organization grant     the profiles granted to one organization. Never
                           built here: the caller reads it from the database
                           and passes it to the resolver for every decision.
    adapter availability   code in build_profile_registry. No environment
                           variable or grant can make a profile available.
    per-operation decision the ProfileResolver, which intersects all of the
                           above for one request.

Every call builds a new registry and resolver. Nothing is cached and no
module state changes, so a policy change in the environment is seen by the
next call and nothing leaks between organizations, requests or Lambda
invocations.

There is no fallback: an invalid configuration raises ConfigurationError, and
an unknown policy name never falls back to a policy or to the person profile.
The alias profile stays NOT_IMPLEMENTED until the nickname storage contract of
SEC-V1-05 exists, even though its validation rules exist
(carelog/profiles/alias/alias_rules.py). The industry of an organization is not an
input of anything here.

The services use it through carelog/services/profile_gate.py (business
profile) and carelog/services/alias_clients.py (alias profile).
"""

from collections.abc import Mapping
from types import MappingProxyType

from carelog.config.errors import ConfigurationError
from carelog.config.profile_policy import POLICY_DEVELOPMENT
from carelog.config.profile_policy import POLICY_PRODUCTION_V1
from carelog.config.profile_policy import get_profile_policy_name
from carelog.profiles.definitions import ALIAS_OPERATIONS
from carelog.profiles.definitions import PERSON_OPERATIONS
from carelog.profiles.definitions import ProfileDefinition
from carelog.profiles.business.person_profile import PersonProfileAdapter
from carelog.profiles.business.person_profile import PersonValidationRules
from carelog.profiles.policies import DEVELOPMENT_DEPLOYMENT_POLICY
from carelog.profiles.policies import PRODUCTION_V1_DEPLOYMENT_POLICY
from carelog.profiles.policies import DeploymentProfilePolicy
from carelog.profiles.profile_types import ProfileAvailability
from carelog.profiles.profile_types import ProfileType
from carelog.profiles.registry import ProfileRegistry
from carelog.profiles.resolver import ProfileResolver

# The fixed mapping from a validated policy name to a code constant.
DEPLOYMENT_POLICIES = MappingProxyType(
    {
        POLICY_PRODUCTION_V1: PRODUCTION_V1_DEPLOYMENT_POLICY,
        POLICY_DEVELOPMENT: DEVELOPMENT_DEPLOYMENT_POLICY,
    }
)

# The message is fixed so that a value from the environment never appears.
UNKNOWN_POLICY_ERROR = "the customer profile policy has no deployment policy"


def build_profile_registry() -> ProfileRegistry:
    """Return a new registry: PERSON available, ALIAS not implemented."""
    person_definition = ProfileDefinition(
        profile_type=ProfileType.PERSON,
        availability=ProfileAvailability.AVAILABLE,
        supported_operations=PERSON_OPERATIONS,
        adapter=PersonProfileAdapter(),
        validation_rules=PersonValidationRules(),
    )
    alias_definition = ProfileDefinition(
        profile_type=ProfileType.ALIAS,
        availability=ProfileAvailability.NOT_IMPLEMENTED,
        supported_operations=ALIAS_OPERATIONS,
        adapter=None,
        validation_rules=None,
    )
    return ProfileRegistry((alias_definition, person_definition))


def get_deployment_policy(
    environ: Mapping[str, str] | None = None,
) -> DeploymentProfilePolicy:
    """Return the deployment policy that the process environment names.

    Raises ConfigurationError when the runtime mode or the policy name is
    missing, invalid or not allowed in the runtime mode.
    """
    name = get_profile_policy_name(environ)
    if name not in DEPLOYMENT_POLICIES:
        raise ConfigurationError(UNKNOWN_POLICY_ERROR)
    return DEPLOYMENT_POLICIES[name]


def build_profile_resolver(
    environ: Mapping[str, str] | None = None,
) -> ProfileResolver:
    """Return a new resolver from a new registry and the deployment policy.

    The policy is read before anything is built, so an invalid configuration
    raises ConfigurationError and returns no resolver.
    """
    deployment_policy = get_deployment_policy(environ)
    return ProfileResolver(
        registry=build_profile_registry(),
        deployment_policy=deployment_policy,
    )
