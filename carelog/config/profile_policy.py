"""The name of the customer profile deployment policy of the process.

The name comes only from the process environment variable
CARELOG_CUSTOMER_PROFILE_POLICY. It is never read from the .env file, the same
rule as for CARELOG_ENV. The value must be exactly one of the names that the
runtime mode allows. It is not stripped or case folded, and there is no
default: a missing, empty, unknown or forbidden value is an error.

    production, staging   production-v1
    development, test     production-v1 or development

The name only selects one of the deployment policies that are constants in
code (carelog/services/profile_runtime.py). The configuration holds no list of
profiles, so it can never build a new policy. The name alone grants no
organization any profile: an organization also needs its own grant, and the
resolver uses the intersection of both.

Nothing is cached and no module state changes, so every call reads the
environment again.
"""

import os
from collections.abc import Mapping
from types import MappingProxyType

from carelog.config.errors import ConfigurationError
from carelog.config.runtime_mode import MODE_DEVELOPMENT
from carelog.config.runtime_mode import MODE_PRODUCTION
from carelog.config.runtime_mode import MODE_STAGING
from carelog.config.runtime_mode import MODE_TEST
from carelog.config.runtime_mode import get_runtime_mode

PROFILE_POLICY_VARIABLE = "CARELOG_CUSTOMER_PROFILE_POLICY"
POLICY_PRODUCTION_V1 = "production-v1"
POLICY_DEVELOPMENT = "development"

# The policy names that each runtime mode allows. Immutable.
ALLOWED_POLICY_NAMES = MappingProxyType(
    {
        MODE_PRODUCTION: (POLICY_PRODUCTION_V1,),
        MODE_STAGING: (POLICY_PRODUCTION_V1,),
        MODE_DEVELOPMENT: (POLICY_PRODUCTION_V1, POLICY_DEVELOPMENT),
        MODE_TEST: (POLICY_PRODUCTION_V1, POLICY_DEVELOPMENT),
    }
)

# Error messages are fixed so that a value from the environment never
# appears in them.
POLICY_REQUIRED_ERROR = "CARELOG_CUSTOMER_PROFILE_POLICY must be set"
POLICY_NOT_ALLOWED_ERROR = (
    "CARELOG_CUSTOMER_PROFILE_POLICY has a value that is not allowed in this runtime mode"
)


def get_profile_policy_name(environ: Mapping[str, str] | None = None) -> str:
    """Return the validated profile policy name of the process.

    environ is the process environment. It is os.environ when it is not given.
    The runtime mode is read first with get_runtime_mode, and its errors are
    the errors of this function. Anything but an exact allowed name raises
    ConfigurationError with a fixed message.
    """
    if environ is None:
        environ = os.environ

    mode = get_runtime_mode(environ)

    if PROFILE_POLICY_VARIABLE not in environ:
        raise ConfigurationError(POLICY_REQUIRED_ERROR)

    name = environ[PROFILE_POLICY_VARIABLE]
    if type(name) is not str:
        raise ConfigurationError(POLICY_NOT_ALLOWED_ERROR)
    if name == "":
        raise ConfigurationError(POLICY_REQUIRED_ERROR)

    # get_runtime_mode returns only known modes, but a mode without a list
    # must never allow anything.
    if mode not in ALLOWED_POLICY_NAMES:
        raise ConfigurationError(POLICY_NOT_ALLOWED_ERROR)

    for allowed_name in ALLOWED_POLICY_NAMES[mode]:
        if name == allowed_name:
            return allowed_name

    raise ConfigurationError(POLICY_NOT_ALLOWED_ERROR)
