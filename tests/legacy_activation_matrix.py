"""The v024 activation matrix as a test-only capability (F-R04, v025).

Since v025 no runtime account may execute the legacy definer functions
accept_invitation and complete_account_activation, and the activation
account reads no table (F-03, F-05; tests/test_account_lifecycle_grants.py).
The functions stay in the schema, owned by the definer role, with no grant.

The function body tests (races, fresh clock, boundaries, owner) still test
those bodies and redeem_invitation with the exact v024 privileges. They use
this capability: a disposable login of the test server that gets exactly the
v024 activation privileges. It exists only while runtime_roles creates the
role: it is never part of RUNTIME_CAPABILITIES, install.sh never grants it,
and tests/test_account_lifecycle_grants.py checks that the production matrix
does not know it.
"""

from contextlib import contextmanager

from carelog.database import postgres_permissions
from carelog.database.repositories.auth_statement import execute_auth_statement

LEGACY_ACTIVATION = "legacy_activation"

LEGACY_ACTIVATION_PRIVILEGES = {
    "users": {
        "SELECT": ("id", "email", "is_active", "lifecycle_state"),
    },
    "account_auth_state": {
        "SELECT": ("user_id", "auth_generation"),
    },
    "password_credentials": {
        "SELECT": ("id", "user_id", "version"),
    },
    "organizations": {
        "SELECT": ("id", "name", "is_active"),
    },
    "organization_memberships": {
        "SELECT": ("organization_id", "user_id", "role", "is_active"),
    },
    "invitations": {
        "SELECT": (
            "id",
            "kind",
            "organization_id",
            "email_key",
            "role",
            "invited_by_user_id",
            "operator_reference",
            "token_digest",
            "expires_at",
        ),
    },
    "invitation_consumptions": {
        "SELECT": ("invitation_id", "user_id", "mode"),
    },
    "invitation_revocations": {
        "SELECT": ("invitation_id",),
    },
    "account_activations": {
        "SELECT": (
            "id",
            "user_id",
            "invitation_id",
            "process_digest",
            "auth_generation",
            "credential_id",
            "credential_version",
            "expires_at",
        ),
    },
    "account_activation_completions": {
        "SELECT": ("activation_id",),
    },
    "recovery_digest_keys": {
        "SELECT": postgres_permissions.RECOVERY_DIGEST_KEY_VERSION_COLUMNS,
    },
}

# redeem_invitation, accept_invitation and complete_account_activation
LEGACY_ACTIVATION_FUNCTIONS = postgres_permissions.V024_DEFINER_FUNCTIONS


@contextmanager
def legacy_activation_registered():
    # Only for the grant and the check of one disposable role; removed again
    # even when the grant or the check fails.
    if LEGACY_ACTIVATION in postgres_permissions.RUNTIME_CAPABILITIES:
        raise RuntimeError("The legacy activation capability is already registered")
    postgres_permissions.RUNTIME_CAPABILITIES[LEGACY_ACTIVATION] = LEGACY_ACTIVATION_PRIVILEGES
    postgres_permissions.RUNTIME_FUNCTIONS[LEGACY_ACTIVATION] = LEGACY_ACTIVATION_FUNCTIONS
    try:
        yield
    finally:
        del postgres_permissions.RUNTIME_CAPABILITIES[LEGACY_ACTIVATION]
        del postgres_permissions.RUNTIME_FUNCTIONS[LEGACY_ACTIVATION]


def call_legacy_redemption(cursor, invitation, display_name, verifier, digest, lifetime):
    """Exercise the historical v024 body exclusively with the disposable login."""
    execute_auth_statement(
        cursor,
        """
        SELECT carelog_definer.redeem_invitation(
            %s::bytea, %s::text, %s::text, %s::bytea, %s::integer
        )
        """,
        (invitation, display_name, verifier, digest, lifetime),
    )
    return cursor.fetchone()[0]
