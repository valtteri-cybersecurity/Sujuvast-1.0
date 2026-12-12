"""Loading of the recovery code digest key (SEC-V1-04, design section 8).

The recovery codes are stored as keyed digests (HMAC-SHA256). The HMAC key is a
32 byte data key with its own key purpose, "recovery-code-digest". Only its
WRAPPED form is stored (table recovery_digest_keys, written by the operator
provisioning path). This module reads the newest wrapped key and unwraps it
with the key provider of the runtime, under the same KeyContext that the
operator used. The plaintext key goes straight into a RecoveryCodeDigester,
which the frozen SecurityRuntime keeps in memory. The key is never logged,
cached on disk or returned in any other form.

Order of the work:

1. One short transaction of the "auth" capability reads the row. No key is in
   the database and no connection stays open.
2. The key is unwrapped after the connection was closed.

The function fails closed. It returns None (no digester) for every one of
these: no key is provisioned, the stored data is damaged, the provider cannot
unwrap it, the key has an unusable form, or, in production, the key or the
provider has a development or test provider id. A caller that gets None must
refuse everything that needs a recovery code (new codes, redemption, the
completion of an activation or of a recovery) with "unavailable". There is no
synthetic or default key. Database errors are not hidden: they raise the
errors of the session service.
"""

from collections.abc import Callable

from carelog.database.repositories.select_recovery_digest_key import (
    select_recovery_digest_key,
)
from carelog.security.errors import EncryptedDataError
from carelog.security.errors import KeyUnavailableError
from carelog.security.key_management import KEY_PURPOSE_RECOVERY_CODE_DIGEST
from carelog.security.key_management import KeyContext
from carelog.security.key_management import NON_PRODUCTION_ID_PREFIXES
from carelog.security.key_management import read_provider_id
from carelog.security.key_management import unwrap_checked_data_key
from carelog.security.key_management import wrapped_data_key_from_storage
from carelog.security.mfa_recovery import RecoveryCodeDigester
from carelog.security.session_policy import DEVELOPMENT_POLICY
from carelog.security.session_policy import SessionPolicy
from carelog.security.session_service import _run_with_retries

ARGUMENT_ERROR = "invalid recovery digest key argument"


def is_recovery_digester(value: object) -> bool:
    """Tell whether a value is a loaded digester of the recovery codes.

    This is an opaque check for the layers outside the security package (the
    API runtime and the startup gate). They keep the object they were given
    and never name its class, so no code outside this package imports a
    key-holding type. The exact type is required: a subclass or a look-alike
    is not a digester.
    """
    return type(value) is RecoveryCodeDigester


def load_recovery_digester(
    auth_connect: Callable,
    key_provider: object,
    scope_id: bytes,
    production: bool,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
) -> RecoveryCodeDigester | None:
    """Return the digester of the newest recovery key, or None (fail closed).

    The digester carries the material version of that key. A runtime that
    loaded an older version (a rotation happened after the start) refuses to
    write new code sets (503) until it is restarted, and the codes it checks
    never match a set of another version.

    auth_connect opens a connection of the "auth" capability. production is
    True in production and staging: a key or a provider with a development or
    test id is then never used. The caller still has to check that the
    provider is approved for production (startup gate).
    """
    if not callable(auth_connect):
        raise TypeError(ARGUMENT_ERROR)
    if type(production) is not bool:
        raise TypeError(ARGUMENT_ERROR)
    if type(policy) is not SessionPolicy:
        raise ValueError(ARGUMENT_ERROR)

    def work(cursor: object) -> tuple:
        return (select_recovery_digest_key(cursor), False)

    stored = _run_with_retries(auth_connect, work, policy.max_issue_attempts)
    if stored is None:
        return None

    if production:
        if stored["provider_id"].startswith(NON_PRODUCTION_ID_PREFIXES):
            return None
        provider_id = None
        try:
            provider_id = read_provider_id(key_provider)
        except (TypeError, ValueError, KeyUnavailableError):
            provider_id = None
        if provider_id is None:
            return None
        if provider_id.startswith(NON_PRODUCTION_ID_PREFIXES):
            return None

    # The connection is closed here: unwrapping can take a network call.
    digester = None
    try:
        wrapped = wrapped_data_key_from_storage(
            provider_id=stored["provider_id"],
            kek_id=stored["kek_id"],
            kek_version=stored["kek_version"],
            wrapped_key=stored["wrapped_key"],
        )
        context = KeyContext(
            scope_id=scope_id, key_purpose=KEY_PURPOSE_RECOVERY_CODE_DIGEST
        )
        plaintext_key = unwrap_checked_data_key(
            key_provider, wrapped, context=context
        )
        # The digester knows the material version of the key it was made from:
        # a set of codes is stored with it, and a code is redeemed only if its
        # set has the current version.
        digester = RecoveryCodeDigester(
            key=plaintext_key, material_version=stored["material_version"]
        )
        plaintext_key = None
    except (EncryptedDataError, KeyUnavailableError, TypeError, ValueError):
        # The error could describe key material or stored data, so it is
        # dropped. The answer is the same for every cause.
        digester = None
    return digester
