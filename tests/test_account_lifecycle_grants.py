import psycopg
import pytest
from psycopg import sql

from carelog.database import postgres_permissions
from tests.document_support import install_test_documents, PINS
from tests.legacy_activation_matrix import LEGACY_ACTIVATION
from tests.legacy_activation_matrix import legacy_activation_registered
from tests.postgres_helpers import assert_postgres_error
from tests.test_auth_runtime_roles import check_capability_permissions
from tests.test_auth_runtime_roles import runtime_roles
from tests.test_postgres_permissions import app_database
from tests.test_postgres_permissions import get_table_owner


# The database accounts of the account lifecycle (SEC-V1-04): the new
# capabilities "activation", "recovery" and "operator", the changed
# capabilities and the application account. The database itself decides what
# is allowed, so every statement below runs as the account in question.

NEW_CAPABILITIES = ("activation", "recovery", "operator")

CHANGED_CAPABILITIES = (
    "auth",
    "auth_state",
    "credential",
    "mfa",
    "auth_maintenance",
)


@pytest.mark.parametrize("capability", NEW_CAPABILITIES + CHANGED_CAPABILITIES)
def test_the_capability_passes_its_exact_check(migrated_cursor, runtime_roles, capability):
    # create_role grants the capability and runs check_runtime_permissions,
    # which fails on a missing and on an excess privilege of any column.
    owner, create_role = runtime_roles
    role, connect_as_role = create_role(capability)

    check_capability_permissions(migrated_cursor, create_role, role, capability)


def test_the_new_capabilities_are_registered():
    for capability in NEW_CAPABILITIES:
        assert capability in postgres_permissions.RUNTIME_CAPABILITIES

    # The recovery code sets are written by "auth_state" since SEC-V1-04
    mfa_sets = postgres_permissions.RUNTIME_CAPABILITIES["mfa"]["mfa_recovery_sets"]
    assert "INSERT" not in mfa_sets
    assert "mfa_recovery_codes" not in postgres_permissions.RUNTIME_CAPABILITIES["mfa"]

    auth_state_sets = postgres_permissions.RUNTIME_CAPABILITIES["auth_state"]["mfa_recovery_sets"]
    assert "INSERT" in auth_state_sets


# 1. THE CHECK FINDS AN EXCESS AND A MISSING PRIVILEGE


@pytest.mark.parametrize(
    ("capability", "change_sql", "message"),
    [
        # excess
        (
            "activation",
            "GRANT DELETE ON invitation_consumptions TO {}",
            "excessive privilege: DELETE on invitation_consumptions",
        ),
        (
            "activation",
            "GRANT UPDATE ON invitation_consumptions TO {}",
            "excessive privilege: UPDATE on invitation_consumptions",
        ),
        (
            "activation",
            "GRANT UPDATE (token_digest) ON invitations TO {}",
            "excessive privilege: UPDATE on invitations.token_digest",
        ),
        (
            "activation",
            "GRANT SELECT (verifier) ON password_credentials TO {}",
            "excessive privilege: SELECT on password_credentials.verifier",
        ),
        (
            "activation",
            "GRANT INSERT ON platform_permission_revocations TO {}",
            "excessive privilege: INSERT on platform_permission_revocations",
        ),
        # The bootstrap permission is granted only if no other unrevoked grant
        # exists: the activation reads the id of the grant in a revocation and
        # nothing else of it
        (
            "activation",
            "GRANT SELECT (operator_reference) ON platform_permission_revocations TO {}",
            "excessive privilege: SELECT on platform_permission_revocations.operator_reference",
        ),
        # The bootstrap command sees a live activation process, never its digest
        (
            "operator",
            "GRANT SELECT (process_digest) ON account_activations TO {}",
            "excessive privilege: SELECT on account_activations.process_digest",
        ),
        (
            "activation",
            "GRANT UPDATE (email) ON users TO {}",
            "excessive privilege: UPDATE on users.email",
        ),
        (
            # SEC-V1-04D-R1B: the removed grant is detected if it comes back
            "activation",
            "GRANT INSERT (email, display_name, role) ON users TO {}",
            "excessive privilege: INSERT on users.email",
        ),
        (
            "recovery",
            "GRANT SELECT (verifier) ON password_credentials TO {}",
            "excessive privilege: SELECT on password_credentials.verifier",
        ),
        (
            "recovery",
            "GRANT UPDATE ON password_reset_consumptions TO {}",
            "excessive privilege: UPDATE on password_reset_consumptions",
        ),
        (
            "recovery",
            "GRANT INSERT ON users TO {}",
            "excessive privilege: INSERT on users",
        ),
        (
            "recovery",
            "GRANT UPDATE (is_active) ON users TO {}",
            "excessive privilege: UPDATE on users.is_active",
        ),
        (
            "operator",
            "GRANT SELECT (token_digest) ON invitations TO {}",
            "excessive privilege: SELECT on invitations.token_digest",
        ),
        (
            "operator",
            "GRANT INSERT ON users TO {}",
            "excessive privilege: INSERT on users",
        ),
        (
            "operator",
            "GRANT DELETE ON platform_permissions TO {}",
            "excessive privilege: DELETE on platform_permissions",
        ),
        (
            "operator",
            "GRANT INSERT ON mfa_authenticator_revocations TO {}",
            "excessive privilege: INSERT on mfa_authenticator_revocations",
        ),
        (
            "mfa",
            "GRANT INSERT ON mfa_recovery_sets TO {}",
            "excessive privilege: INSERT on mfa_recovery_sets",
        ),
        (
            "credential",
            "GRANT INSERT ON sessions TO {}",
            "excessive privilege: INSERT on sessions",
        ),
        (
            "auth_maintenance",
            "GRANT DELETE ON password_reset_consumptions TO {}",
            "excessive privilege: DELETE on password_reset_consumptions",
        ),
        # The revocation of one session counts the account fence up and does
        # nothing else with it
        (
            "auth",
            "GRANT INSERT ON account_fences TO {}",
            "excessive privilege: INSERT on account_fences",
        ),
        (
            "auth",
            "GRANT DELETE ON account_fences TO {}",
            "excessive privilege: DELETE on account_fences",
        ),
        # A system column is checked like any other column (F-R04, R03D-R3):
        # a grant on it gives no secret, but it must never pass unnoticed
        (
            "operator",
            "GRANT SELECT (xmin) ON users TO {}",
            "excessive privilege: SELECT on users.xmin",
        ),
        (
            "recovery",
            "GRANT SELECT (ctid) ON password_credentials TO {}",
            "excessive privilege: SELECT on password_credentials.ctid",
        ),
        (
            "auth",
            "GRANT REFERENCES (xmin) ON account_fences TO {}",
            "excessive privilege: REFERENCES on account_fences.xmin",
        ),
        # F-R04 (R03D-R3): a definer function outside the definer schema
        (
            "activation",
            "CREATE FUNCTION public.unreviewed_definer() RETURNS integer "
            "LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog "
            "AS 'SELECT 1'; "
            "REVOKE ALL ON FUNCTION public.unreviewed_definer() FROM PUBLIC; "
            "GRANT EXECUTE ON FUNCTION public.unreviewed_definer() TO {}",
            "EXECUTE on security definer function public.unreviewed_definer",
        ),
        # missing
        (
            "auth",
            "REVOKE UPDATE (fence_version) ON account_fences FROM {}",
            "missing privilege: UPDATE on account_fences.fence_version",
        ),
        # SEC-V1-04 section 20: the activation account writes no fence, no
        # generation, no credential, no marker and no membership any more:
        # only the definer functions do. A grant of one of them is an excess.
        # (Contract change: INSERT on account_fences was required before.)
        (
            "activation",
            "GRANT INSERT (user_id) ON account_fences TO {}",
            "excessive privilege: INSERT on account_fences.user_id",
        ),
        (
            "activation",
            "GRANT UPDATE (lifecycle_state) ON users TO {}",
            "excessive privilege: UPDATE on users.lifecycle_state",
        ),
        (
            "activation",
            "GRANT INSERT (activation_id) ON account_activation_completions TO {}",
            "excessive privilege: INSERT on account_activation_completions.activation_id",
        ),
        (
            "activation",
            "GRANT INSERT (user_id) ON platform_permissions TO {}",
            "excessive privilege: INSERT on platform_permissions.user_id",
        ),
        (
            "activation",
            "GRANT UPDATE (role) ON organization_memberships TO {}",
            "excessive privilege: UPDATE on organization_memberships.role",
        ),
        # v025: the inviter column is no longer readable, so a grant is an excess
        (
            # v025 (F-05): the activation login reads no table any more, so
            # a column it read before is an excess when it comes back
            "activation",
            "GRANT SELECT (invited_by_user_id) ON invitations TO {}",
            "excessive privilege: SELECT on invitations.invited_by_user_id",
        ),
        (
            "recovery",
            "REVOKE UPDATE (fence_version) ON account_fences FROM {}",
            "missing privilege: UPDATE on account_fences.fence_version",
        ),
        (
            "operator",
            "REVOKE SELECT (id) ON account_activations FROM {}",
            "missing privilege: SELECT on account_activations.id",
        ),
        # The bootstrap command needs the identity, the generation and the
        # expiry of an activation to tell a live process from an ended one
        (
            "operator",
            "REVOKE SELECT (expires_at) ON account_activations FROM {}",
            "missing privilege: SELECT on account_activations.expires_at",
        ),
        (
            "operator",
            "REVOKE SELECT (auth_generation) ON account_activations FROM {}",
            "missing privilege: SELECT on account_activations.auth_generation",
        ),
        # SEC-V1-04F (F-05): the activation account reads only the id of an
        # invitation revocation; the revocation of a platform permission is
        # not readable by it any more, so a grant of it is an excess
        (
            "activation",
            "GRANT SELECT (invitation_id) ON invitation_revocations TO {}",
            "excessive privilege: SELECT on invitation_revocations.invitation_id",
        ),
        (
            "activation",
            "GRANT SELECT (permission_id) ON platform_permission_revocations TO {}",
            "excessive privilege: SELECT on platform_permission_revocations.permission_id",
        ),
        # SEC-V1-04F (F-03, F-05): the activation account can never read a
        # session digest, a session id or a security counter
        (
            "activation",
            "GRANT SELECT (token_digest) ON sessions TO {}",
            "excessive privilege: SELECT on sessions.token_digest",
        ),
        (
            "activation",
            "GRANT SELECT (id) ON sessions TO {}",
            "excessive privilege: SELECT on sessions.id",
        ),
        (
            "activation",
            "GRANT SELECT (security_version) ON organizations TO {}",
            "excessive privilege: SELECT on organizations.security_version",
        ),
        (
            "activation",
            "GRANT SELECT (fence_version) ON organization_memberships TO {}",
            "excessive privilege: SELECT on organization_memberships.fence_version",
        ),
        (
            "auth_state",
            "REVOKE INSERT (set_id) ON mfa_recovery_set_revocations FROM {}",
            "missing privilege: INSERT on mfa_recovery_set_revocations.set_id",
        ),
        # F34: the operator writes users.updated_at and no other new column
        (
            "operator",
            "REVOKE UPDATE (updated_at) ON users FROM {}",
            "missing privilege: UPDATE on users.updated_at",
        ),
        (
            "operator",
            "GRANT UPDATE (created_at) ON users TO {}",
            "excessive privilege: UPDATE on users.created_at",
        ),
        (
            "operator",
            "GRANT UPDATE (display_name) ON users TO {}",
            "excessive privilege: UPDATE on users.display_name",
        ),
        (
            "operator",
            "GRANT SELECT (updated_at) ON users TO {}",
            "excessive privilege: SELECT on users.updated_at",
        ),
    ],
)
def test_the_check_rejects_a_changed_grant(
    migrated_cursor, runtime_roles, capability, change_sql, message
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role(capability)

    migrated_cursor.execute(sql.SQL(change_sql).format(sql.Identifier(role)))

    with pytest.raises(RuntimeError) as error:
        check_capability_permissions(migrated_cursor, create_role, role, capability)

    assert message in str(error.value)


# 2. WHAT EACH ACCOUNT CANNOT DO

# Statements that the database must refuse for lack of a privilege. A
# statement is refused before any row is read, so the ids do not matter. The
# marker tables are append-only: no account may update or delete one.
DENIED_STATEMENTS = {
    "auth": (
        # The account fence is only counted up by the session revocation
        "INSERT INTO account_fences (user_id) VALUES (1)",
        "UPDATE account_fences SET user_id = 1",
        "DELETE FROM account_fences",
    ),
    "activation": (
        "INSERT INTO invitations (kind, email, email_key, operator_reference, token_digest, "
        "expires_at) VALUES ('bootstrap', 'a@example.test', 'a@example.test', 'x', "
        "'\\x00', now())",
        "UPDATE invitations SET expires_at = expires_at",
        "DELETE FROM invitations",
        "SELECT email FROM invitations",
        "UPDATE invitation_consumptions SET mode = 'redemption'",
        "DELETE FROM invitation_consumptions",
        "INSERT INTO invitation_revocations (invitation_id, reason) VALUES (1, 'revoked')",
        "UPDATE account_activations SET expires_at = expires_at",
        "DELETE FROM account_activations",
        "UPDATE account_activation_completions SET activation_id = 1",
        "DELETE FROM account_activation_completions",
        "INSERT INTO users (id, email, display_name) VALUES (9999, 'b@example.test', 'B')",
        # SEC-V1-04D-R1B: no users row at all, not even an inert pending one
        "INSERT INTO users (email, display_name, role) VALUES ('b@example.test', 'B', 'worker')",
        "INSERT INTO users (email) VALUES ('b@example.test')",
        # SEC-V1-04 review: a new identity gets its state only from the
        # defaults of v023 (inactive, pending). The activation account has no
        # INSERT privilege on the state columns, so it cannot create an
        # identity that is active (or in any other state) in one statement.
        "INSERT INTO users (email, display_name, is_active) VALUES ('b@example.test', 'B', TRUE)",
        "INSERT INTO users (email, display_name, lifecycle_state) "
        "VALUES ('b@example.test', 'B', 'active')",
        "INSERT INTO users (email, display_name, is_active, lifecycle_state) "
        "VALUES ('b@example.test', 'B', TRUE, 'active')",
        "UPDATE users SET email = 'c@example.test'",
        "UPDATE users SET role = 'admin'",
        "DELETE FROM users",
        "SELECT verifier FROM password_credentials",
        "DELETE FROM password_credentials",
        "INSERT INTO platform_permission_revocations (permission_id, operator_reference) "
        "VALUES (1, 'x')",
        "UPDATE platform_permissions SET sequence = 2",
        "DELETE FROM platform_permissions",
        "UPDATE account_fences SET user_id = 1",
        "DELETE FROM account_fences",
        "INSERT INTO password_resets (user_id, request_digest, auth_generation, credential_id, "
        "credential_version, expires_at) VALUES (1, '\\x00', 1, 1, 1, now())",
        "SELECT * FROM recovery_digest_keys",
        "INSERT INTO recovery_digest_keys (material_version, provider_id, kek_id, kek_version, "
        "dek_id, wrapped_key, operator_reference) VALUES (1, 'a', 'b', 1, '\\x00', '\\x00', 'x')",
        "INSERT INTO organization_provisioning_requests (requested_by_user_id, request_key, "
        "request_digest, organization_id) "
        "VALUES (1, '00000000-0000-0000-0000-000000000000', '\\x00', 1)",
        "INSERT INTO sessions (user_id) VALUES (1)",
        "UPDATE sessions SET auth_generation = 2",
        "DELETE FROM sessions",
        "INSERT INTO session_revocations (session_id) VALUES (1)",
        "INSERT INTO mfa_authenticators (user_id) VALUES (1)",
        "INSERT INTO mfa_authenticator_revocations (authenticator_id) VALUES (1)",
        "DELETE FROM mfa_authenticators",
        # SEC-V1-04 section 20: the former direct paths of the activation
        # steps. Each is done only inside a definer function now, as its
        # owner, after the function verified the raw token. (Contract change:
        # these statements were allowed before.)
        "UPDATE users SET lifecycle_state = 'active'",
        "UPDATE users SET is_active = TRUE",
        "UPDATE users SET is_active = TRUE, lifecycle_state = 'active'",
        "UPDATE users SET display_name = 'B'",
        "INSERT INTO password_credentials (user_id, verifier, verifier_format) "
        "VALUES (1, '$argon2id$x', 'argon2id')",
        "UPDATE password_credentials SET version = version + 1",
        "UPDATE password_credentials SET verifier = 'x'",
        "INSERT INTO account_fences (user_id) VALUES (1)",
        "UPDATE account_fences SET fence_version = fence_version + 1",
        "INSERT INTO account_auth_state (user_id, auth_generation) VALUES (1, 2)",
        "INSERT INTO invitation_consumptions (invitation_id, user_id, mode) "
        "VALUES (1, 1, 'redemption')",
        "INSERT INTO account_activations (user_id, invitation_id, process_digest, "
        "auth_generation, credential_id, credential_version, expires_at) "
        "VALUES (1, 1, '\\x00', 1, 1, 1, now())",
        "INSERT INTO account_activation_completions (activation_id) VALUES (1)",
        "INSERT INTO mfa_totp_steps (authenticator_id, time_step) VALUES (1, 1)",
        "INSERT INTO mfa_authenticator_activations (authenticator_id, user_id, sequence) "
        "VALUES (1, 1, 1)",
        "INSERT INTO mfa_recovery_sets (user_id, sequence, code_count, material_version) "
        "VALUES (1, 1, 10, 1)",
        "INSERT INTO mfa_recovery_codes (set_id, user_id, code_digest) VALUES (1, 1, '\\x00')",
        "INSERT INTO platform_permissions (user_id, permission, sequence, operator_reference) "
        "VALUES (1, 'organization-provisioning', 1, 'x')",
        "INSERT INTO organization_memberships (organization_id, user_id, role, is_active) "
        "VALUES (1, 1, 'admin', TRUE)",
        "UPDATE organization_memberships SET role = 'admin'",
        "UPDATE organization_memberships SET fence_version = fence_version + 1",
        "UPDATE organizations SET security_version = security_version + 1",
        "UPDATE platform_guard SET guard_version = guard_version + 1",
        # A definer function can be found only through its schema, which the
        # account may use, but it cannot create anything there
        "CREATE TABLE carelog_definer.users (id integer)",
        "CREATE FUNCTION carelog_definer.redeem_invitation(integer) RETURNS integer "
        "LANGUAGE sql AS 'SELECT 1'",
    ),
    # The account that stores recovery code sets sees the material version of
    # the recovery digest key and nothing else of the key table, and it cannot
    # write a key or read any other column of the guard row than the ones it
    # needs (the guard row only counts up).
    "auth_state": (
        "SELECT wrapped_key FROM recovery_digest_keys",
        "SELECT dek_id FROM recovery_digest_keys",
        "SELECT * FROM recovery_digest_keys",
        "INSERT INTO recovery_digest_keys (material_version, provider_id, kek_id, kek_version, "
        "dek_id, wrapped_key, operator_reference) VALUES (1, 'a', 'b', 1, '\\x00', '\\x00', 'x')",
        "UPDATE recovery_digest_keys SET material_version = 9",
        "DELETE FROM recovery_digest_keys",
        "UPDATE platform_guard SET id = 1",
        "INSERT INTO platform_guard (id) VALUES (1)",
        "DELETE FROM platform_guard",
    ),
    "recovery": (
        "SELECT wrapped_key FROM recovery_digest_keys",
        "SELECT * FROM recovery_digest_keys",
        "INSERT INTO recovery_digest_keys (material_version, provider_id, kek_id, kek_version, "
        "dek_id, wrapped_key, operator_reference) VALUES (1, 'a', 'b', 1, '\\x00', '\\x00', 'x')",
        "UPDATE recovery_digest_keys SET material_version = 9",
        "INSERT INTO mfa_recovery_sets (user_id, sequence, code_count, material_version) "
        "VALUES (1, 1, 10, 1)",
        "INSERT INTO users (email, display_name) VALUES ('a@example.test', 'A')",
        "UPDATE users SET is_active = TRUE",
        "UPDATE users SET lifecycle_state = 'active'",
        "DELETE FROM users",
        "SELECT verifier FROM password_credentials",
        "INSERT INTO password_credentials (user_id, verifier, verifier_format) "
        "VALUES (1, 'x', 'legacy')",
        "DELETE FROM password_credentials",
        "UPDATE password_resets SET expires_at = expires_at",
        "DELETE FROM password_resets",
        "UPDATE password_reset_consumptions SET reset_id = 1",
        "DELETE FROM password_reset_consumptions",
        "INSERT INTO invitations (kind, email, email_key, operator_reference, token_digest, "
        "expires_at) VALUES ('bootstrap', 'a@example.test', 'a@example.test', 'x', "
        "'\\x00', now())",
        "SELECT token_digest FROM invitations",
        "INSERT INTO platform_permissions (user_id, permission, sequence, operator_reference) "
        "VALUES (1, 'organization-provisioning', 1, 'x')",
        "INSERT INTO sessions (user_id) VALUES (1)",
        "UPDATE sessions SET expires_at = expires_at",
        "DELETE FROM sessions",
        "DELETE FROM session_revocations",
        "UPDATE session_revocations SET session_id = 1",
        "INSERT INTO mfa_authenticators (user_id) VALUES (1)",
        "INSERT INTO mfa_authenticator_activations (authenticator_id, user_id, sequence) "
        "VALUES (1, 1, 1)",
        "INSERT INTO mfa_authenticator_revocations (authenticator_id) VALUES (1)",
        "INSERT INTO mfa_recovery_sets (user_id, sequence, code_count) VALUES (1, 1, 10)",
        "INSERT INTO mfa_recovery_set_revocations (set_id) VALUES (1)",
        "INSERT INTO mfa_recovery_codes (set_id, user_id, code_digest) VALUES (1, 1, '\\x00')",
        "UPDATE mfa_recovery_code_consumptions SET code_id = 1",
        "DELETE FROM mfa_recovery_code_consumptions",
        "SELECT * FROM recovery_digest_keys",
        "UPDATE account_fences SET user_id = 1",
        "DELETE FROM account_fences",
        "INSERT INTO account_fences (user_id) VALUES (1)",
    ),
    "operator": (
        "INSERT INTO users (email, display_name) VALUES ('a@example.test', 'A')",
        "UPDATE users SET email = 'b@example.test'",
        "UPDATE users SET role = 'admin'",
        # F34: updated_at is writable, nothing else of an account is
        "UPDATE users SET display_name = 'B'",
        "UPDATE users SET created_at = now()",
        "UPDATE users SET id = id",
        "UPDATE users SET updated_at = now(), email = 'b@example.test'",
        "UPDATE users SET updated_at = now(), role = 'admin'",
        "SELECT updated_at FROM users",
        "SELECT created_at FROM users",
        "DELETE FROM users",
        "UPDATE invitations SET expires_at = expires_at",
        "DELETE FROM invitations",
        "SELECT token_digest FROM invitations",
        "INSERT INTO invitations (kind, organization_id, email, email_key, role, "
        "invited_by_user_id, token_digest, expires_at) "
        "VALUES ('member', 1, 'a@example.test', 'a@example.test', 'worker', 1, '\\x00', now())",
        "UPDATE invitation_revocations SET reason = 'revoked'",
        "DELETE FROM invitation_revocations",
        "INSERT INTO invitation_consumptions (invitation_id, user_id, mode) "
        "VALUES (1, 1, 'redemption')",
        "INSERT INTO password_credentials (user_id, verifier, verifier_format) "
        "VALUES (1, 'x', 'legacy')",
        "UPDATE password_credentials SET verifier_format = 'legacy'",
        "SELECT verifier FROM password_credentials",
        "DELETE FROM password_credentials",
        "INSERT INTO account_activations (user_id, invitation_id, process_digest, "
        "auth_generation, credential_id, credential_version, expires_at) "
        "VALUES (1, 1, '\\x00', 1, 1, 1, now())",
        "INSERT INTO password_resets (user_id, request_digest, auth_generation, credential_id, "
        "credential_version, expires_at) VALUES (1, '\\x00', 1, 1, 1, now())",
        "INSERT INTO sessions (user_id) VALUES (1)",
        "UPDATE sessions SET expires_at = expires_at",
        "DELETE FROM sessions",
        "DELETE FROM session_revocations",
        "INSERT INTO mfa_authenticators (user_id) VALUES (1)",
        "INSERT INTO mfa_authenticator_activations (authenticator_id, user_id, sequence) "
        "VALUES (1, 1, 1)",
        "INSERT INTO mfa_authenticator_revocations (authenticator_id) VALUES (1)",
        "INSERT INTO mfa_recovery_sets (user_id, sequence, code_count) VALUES (1, 1, 10)",
        "DELETE FROM mfa_recovery_set_revocations",
        "UPDATE platform_permissions SET sequence = 1",
        "DELETE FROM platform_permissions",
        "UPDATE platform_permission_revocations SET operator_reference = 'x'",
        "DELETE FROM platform_permission_revocations",
        "UPDATE recovery_digest_keys SET kek_version = 2",
        "DELETE FROM recovery_digest_keys",
        "INSERT INTO account_fences (user_id) VALUES (1)",
        "DELETE FROM account_fences",
        "INSERT INTO platform_guard (id) VALUES (1)",
        "DELETE FROM platform_guard",
        "INSERT INTO organization_provisioning_requests (requested_by_user_id, request_key, "
        "request_digest, organization_id) "
        "VALUES (1, '00000000-0000-0000-0000-000000000000', '\\x00', 1)",
    ),
    "mfa": (
        "INSERT INTO mfa_recovery_sets (user_id, sequence, code_count) VALUES (1, 1, 10)",
        "INSERT INTO mfa_recovery_set_revocations (set_id) VALUES (1)",
        "INSERT INTO mfa_recovery_codes (set_id, user_id, code_digest) VALUES (1, 1, '\\x00')",
    ),
    "credential": (
        "INSERT INTO sessions (user_id) VALUES (1)",
        "UPDATE sessions SET expires_at = expires_at",
        "DELETE FROM sessions",
        "DELETE FROM session_revocations",
        "UPDATE session_revocations SET session_id = 1",
        "UPDATE step_up_proofs SET expires_at = expires_at",
        "INSERT INTO step_up_proofs (user_id, session_id, purpose, proof_digest, "
        "auth_generation, credential_id, credential_version, expires_at) "
        "VALUES (1, 1, 'mfa-change', '\\x00', 1, 1, 1, now())",
        "DELETE FROM step_up_proof_consumptions",
        "UPDATE step_up_proof_consumptions SET proof_id = 1",
    ),
    "auth_maintenance": (
        "INSERT INTO invitations (kind, email, email_key, operator_reference, token_digest, "
        "expires_at) VALUES ('bootstrap', 'a@example.test', 'a@example.test', 'x', "
        "'\\x00', now())",
        "UPDATE invitations SET expires_at = expires_at",
        "SELECT token_digest FROM invitations",
        "SELECT email FROM invitations",
        "DELETE FROM invitation_consumptions",
        "DELETE FROM invitation_revocations",
        "DELETE FROM account_activation_completions",
        "DELETE FROM password_reset_consumptions",
        "DELETE FROM step_up_proof_consumptions",
        "DELETE FROM account_fences",
        "DELETE FROM platform_permissions",
        "DELETE FROM recovery_digest_keys",
        "SELECT request_digest FROM password_resets",
        "SELECT proof_digest FROM step_up_proofs",
    ),
}


@pytest.mark.parametrize("capability", sorted(DENIED_STATEMENTS))
def test_the_database_refuses_what_the_account_may_not_do(
    migrated_cursor, runtime_roles, capability
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role(capability)

    connection = connect_as_role()

    # autocommit: a refused statement does not stop the next one
    connection.autocommit = True

    with connection, connection.cursor() as role_cursor:
        for statement in DENIED_STATEMENTS[capability]:
            assert_postgres_error(
                role_cursor, psycopg.errors.InsufficientPrivilege, statement
            )


def test_the_test_only_legacy_activation_capability_is_unknown_to_production():
    # tests/legacy_activation_matrix.py: the v024 activation matrix exists
    # only while a disposable test role is created. install.sh iterates the
    # production matrix, which never knows it.
    assert LEGACY_ACTIVATION not in postgres_permissions.RUNTIME_CAPABILITIES
    assert LEGACY_ACTIVATION not in postgres_permissions.RUNTIME_FUNCTIONS
    with pytest.raises(ValueError):
        postgres_permissions.get_runtime_privileges(LEGACY_ACTIVATION)

    with legacy_activation_registered():
        assert LEGACY_ACTIVATION in postgres_permissions.RUNTIME_CAPABILITIES

    assert LEGACY_ACTIVATION not in postgres_permissions.RUNTIME_CAPABILITIES
    assert LEGACY_ACTIVATION not in postgres_permissions.RUNTIME_FUNCTIONS


def test_the_legacy_registration_is_removed_when_the_grant_fails():
    with pytest.raises(RuntimeError):
        with legacy_activation_registered():
            raise RuntimeError("grant failed")

    assert LEGACY_ACTIVATION not in postgres_permissions.RUNTIME_CAPABILITIES
    assert LEGACY_ACTIVATION not in postgres_permissions.RUNTIME_FUNCTIONS


def test_the_activation_capability_reads_no_invitation_column(
    migrated_cursor, runtime_roles
):
    # v025 (F-05): the bounded definer read replaced the direct reads, so the
    # capability can read neither the inviter id nor an address.
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("activation")

    connection = connect_as_role()
    connection.autocommit = True

    with connection, connection.cursor() as role_cursor:
        assert_postgres_error(
            role_cursor,
            psycopg.errors.InsufficientPrivilege,
            "SELECT invited_by_user_id FROM invitations",
        )
        assert_postgres_error(
            role_cursor,
            psycopg.errors.InsufficientPrivilege,
            "SELECT email FROM invitations",
        )


@pytest.mark.parametrize("capability", NEW_CAPABILITIES)
def test_the_new_capabilities_can_never_remove_a_marker_or_a_ledger_row(
    migrated_cursor, runtime_roles, capability
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role(capability)
    tables = (
        "account_auth_state",
        "invitation_consumptions",
        "invitation_revocations",
        "account_activation_completions",
        "password_reset_consumptions",
        "step_up_proof_consumptions",
        "platform_permission_revocations",
        "session_revocations",
        "mfa_authenticator_revocations",
        "mfa_recovery_set_revocations",
        "mfa_recovery_code_consumptions",
    )

    for table in tables:
        migrated_cursor.execute("SELECT has_table_privilege(%s, %s, 'DELETE')", (role, table))
        assert migrated_cursor.fetchone()[0] is False, table
        migrated_cursor.execute(
            "SELECT has_any_column_privilege(%s, %s, 'UPDATE')", (role, table)
        )
        assert migrated_cursor.fetchone()[0] is False, table


def test_no_runtime_capability_inserts_an_account_directly(migrated_cursor, runtime_roles):
    # The account lifecycle is the only way to a new identity (SEC-V1-04),
    # and since SEC-V1-04D-R1B no runtime account inserts a users row
    # itself: a new identity is created only inside
    # carelog_definer.redeem_invitation, after the token was verified. The
    # activation account lost its INSERT (email, display_name, role), which
    # had no production use and let a stolen credential reserve an address.
    owner, create_role = runtime_roles
    holders = []

    for capability in postgres_permissions.RUNTIME_CAPABILITIES:
        role, connect_as_role = create_role(capability)
        migrated_cursor.execute("SELECT has_any_column_privilege(%s, 'users', 'INSERT')", (role,))
        if migrated_cursor.fetchone()[0]:
            holders.append(capability)

    assert holders == []
    # v025 (F-05): the activation login holds no table privilege at all
    assert postgres_permissions.get_runtime_privileges("activation") == {}


def test_no_runtime_account_can_change_the_email_or_the_name_of_an_account(
    migrated_cursor, runtime_roles
):
    owner, create_role = runtime_roles

    for capability in postgres_permissions.RUNTIME_CAPABILITIES:
        role, connect_as_role = create_role(capability)

        for column in ("email", "display_name", "created_at"):
            migrated_cursor.execute(
                "SELECT has_column_privilege(%s, 'users', %s, 'UPDATE')", (role, column)
            )
            assert migrated_cursor.fetchone()[0] is False, (capability, column)


# F34: the operator may update exactly lifecycle_state, is_active and
# updated_at of users. No other capability, and not the application account,
# gained updated_at.
OPERATOR_USERS_UPDATE = ("is_active", "lifecycle_state", "updated_at")


def test_the_operator_updates_exactly_three_columns_of_users(migrated_cursor, runtime_roles):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("operator")
    migrated_cursor.execute(
        "SELECT attname FROM pg_attribute WHERE attrelid = 'public.users'::regclass "
        "AND attnum > 0 AND NOT attisdropped ORDER BY attname"
    )
    columns = []
    for row in migrated_cursor.fetchall():
        columns.append(row[0])
    assert "updated_at" in columns
    assert "created_at" in columns

    updatable = []
    for column in columns:
        migrated_cursor.execute(
            "SELECT has_column_privilege(%s, 'users', %s, 'UPDATE')", (role, column)
        )
        if migrated_cursor.fetchone()[0]:
            updatable.append(column)

    assert updatable == list(OPERATOR_USERS_UPDATE)


def test_only_the_operator_matrix_gained_users_updated_at():
    for capability in postgres_permissions.RUNTIME_CAPABILITIES:
        users = postgres_permissions.get_runtime_privileges(capability).get("users", {})
        update_columns = users.get("UPDATE", ())
        if capability == "operator":
            assert sorted(update_columns) == list(OPERATOR_USERS_UPDATE)
            assert "updated_at" not in users.get("SELECT", ())
        else:
            assert "updated_at" not in update_columns, capability

    app_users = postgres_permissions.APP_COLUMN_PRIVILEGES["users"]
    assert "updated_at" not in app_users.get("UPDATE", ())


# 3. THE APPLICATION ACCOUNT

APP_DENIED_STATEMENTS = (
    # No account is created and no column of users is changed: not an identity
    # field, not the lifecycle state, and not the active flag or the legacy
    # role (ending a membership no longer deactivates the identity; only the
    # activation and operator capabilities activate or deactivate an account)
    "INSERT INTO users (email, display_name) VALUES ('a@example.test', 'A')",
    "UPDATE users SET email = 'b@example.test'",
    "UPDATE users SET display_name = 'B'",
    "UPDATE users SET lifecycle_state = 'active'",
    "UPDATE users SET is_active = FALSE",
    "UPDATE users SET is_active = TRUE, lifecycle_state = 'active'",
    "UPDATE users SET role = 'admin'",
    "SELECT id FROM users FOR NO KEY UPDATE",
    "DELETE FROM users",
    # An invitation is written once: no token digest read, no change, no removal
    "SELECT token_digest FROM invitations",
    "UPDATE invitations SET expires_at = expires_at",
    "DELETE FROM invitations",
    "INSERT INTO invitations (kind, email, email_key, operator_reference, token_digest, "
    "expires_at) VALUES ('bootstrap', 'a@example.test', 'a@example.test', 'x', "
    "'\\x00', now())",
    # The markers are append-only, and consumption belongs to the capabilities
    "UPDATE invitation_revocations SET reason = 'revoked'",
    "DELETE FROM invitation_revocations",
    "INSERT INTO invitation_consumptions (invitation_id, user_id, mode) "
    "VALUES (1, 1, 'acceptance')",
    "UPDATE invitation_consumptions SET mode = 'redemption'",
    "DELETE FROM invitation_consumptions",
    "INSERT INTO account_activations (user_id, invitation_id, process_digest, "
    "auth_generation, credential_id, credential_version, expires_at) "
    "VALUES (1, 1, '\\x00', 1, 1, 1, now())",
    "SELECT process_digest FROM account_activations",
    "INSERT INTO account_activation_completions (activation_id) VALUES (1)",
    # Platform permissions are written by the operator only
    "INSERT INTO platform_permissions (user_id, permission, sequence, operator_reference) "
    "VALUES (1, 'organization-provisioning', 1, 'x')",
    "SELECT operator_reference FROM platform_permissions",
    "INSERT INTO platform_permission_revocations (permission_id, operator_reference) "
    "VALUES (1, 'x')",
    # A proof is consumed, never created or changed
    "INSERT INTO step_up_proofs (user_id, session_id, purpose, proof_digest, "
    "auth_generation, credential_id, credential_version, expires_at) "
    "VALUES (1, 1, 'mfa-change', '\\x00', 1, 1, 1, now())",
    "UPDATE step_up_proofs SET expires_at = expires_at",
    "DELETE FROM step_up_proofs",
    "UPDATE step_up_proof_consumptions SET proof_id = 1",
    "DELETE FROM step_up_proof_consumptions",
    # Never a verifier, a reset, a key or the guard
    "SELECT verifier FROM password_credentials",
    "UPDATE password_credentials SET version = 2",
    "SELECT * FROM password_resets",
    "SELECT * FROM password_reset_consumptions",
    "SELECT * FROM recovery_digest_keys",
    "SELECT * FROM platform_guard",
    "UPDATE platform_guard SET guard_version = 1",
    # The account fence is only counted up
    "INSERT INTO account_fences (user_id) VALUES (1)",
    "UPDATE account_fences SET user_id = 1",
    "DELETE FROM account_fences",
    # A provisioning request is only added and read
    "UPDATE organization_provisioning_requests SET request_digest = '\\x00'",
    "DELETE FROM organization_provisioning_requests",
)


def test_the_application_account_has_no_update_privilege_on_any_column_of_users(app_database):
    # Intentional contract change (SEC-V1-04): the application can no longer
    # change users.is_active or users.role. The account state belongs to the
    # activation and operator capabilities.
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    cursor.execute("SELECT has_any_column_privilege(%s, 'users', 'UPDATE')", (app_user,))
    assert cursor.fetchone()[0] is False

    for column in ("is_active", "role", "lifecycle_state", "email", "display_name"):
        cursor.execute(
            "SELECT has_column_privilege(%s, 'users', %s, 'UPDATE')", (app_user, column)
        )
        assert cursor.fetchone()[0] is False, column

    assert postgres_permissions.APP_COLUMN_PRIVILEGES["users"] == {
        "SELECT": postgres_permissions.APP_USERS_COLUMNS
    }


def test_the_application_account_cannot_do_what_belongs_to_the_capabilities(app_database):
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    postgres_permissions.check_app_permissions(cursor, app_user)

    connection = connect_as_app()
    connection.autocommit = True

    with connection, connection.cursor() as app_cursor:
        for statement in APP_DENIED_STATEMENTS:
            assert_postgres_error(
                app_cursor, psycopg.errors.InsufficientPrivilege, statement
            )


def test_the_application_account_can_do_what_the_invitation_services_need(app_database):
    # Every statement of the invitation, platform check and provisioning
    # repositories of the application account must run with these grants.
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    connection = connect_as_app()
    connection.autocommit = True

    allowed = (
        "SELECT id, kind, organization_id, email, email_key, role, invited_by_user_id, "
        "operator_reference, issued_at, expires_at FROM invitations",
        "SELECT id, invitation_id, reason, revoked_by_user_id, operator_reference, revoked_at "
        "FROM invitation_revocations",
        "SELECT invitation_id, mode FROM invitation_consumptions",
        "SELECT id, invitation_id FROM account_activations",
        "SELECT activation_id FROM account_activation_completions",
        "SELECT id, user_id, permission, sequence FROM platform_permissions",
        "SELECT permission_id FROM platform_permission_revocations",
        "SELECT id, user_id, session_id, purpose, proof_digest, auth_generation, credential_id, "
        "credential_version, issued_at, expires_at FROM step_up_proofs",
        "SELECT proof_id FROM step_up_proof_consumptions",
        "SELECT id, version FROM password_credentials",
        "SELECT user_id, fence_version FROM account_fences",
        "SELECT id, requested_by_user_id, request_key, request_digest, organization_id, "
        "created_at FROM organization_provisioning_requests",
    )

    with connection, connection.cursor() as app_cursor:
        for statement in allowed:
            app_cursor.execute(statement)
            assert app_cursor.fetchall() == [], statement


# 4. THE DEFINER FUNCTIONS OF THE ACTIVATION BOUNDARY (SEC-V1-04 SECTION 20)

DEFINER_CALLS = (
    "SELECT carelog_definer.redeem_invitation("
    "'\\x00'::bytea, 'A'::text, 'x'::text, '\\x00'::bytea, 1)",
    "SELECT carelog_definer.complete_account_activation("
    "'\\x00'::bytea, 1::bigint, 1::bigint, 1, ARRAY['\\x00'::bytea])",
    "SELECT carelog_definer.accept_invitation('\\x00'::bytea, 1, '\\x00'::bytea)",
)


def function_signature(name, argument_types):
    return postgres_permissions.DEFINER_SCHEMA + "." + name + "(" + argument_types + ")"


def test_each_capability_executes_exactly_its_definer_functions(
    migrated_cursor, runtime_roles
):
    # v025: activation and activation_verifier each execute exactly their own
    # functions, every other capability none
    owner, create_role = runtime_roles

    for capability in postgres_permissions.RUNTIME_CAPABILITIES:
        role, connect_as_role = create_role(capability)
        own_functions = postgres_permissions.get_runtime_functions(capability)
        allowed = len(own_functions) > 0

        migrated_cursor.execute(
            "SELECT has_schema_privilege(%s, %s, 'USAGE'), "
            "has_schema_privilege(%s, %s, 'CREATE')",
            (
                role,
                postgres_permissions.DEFINER_SCHEMA,
                role,
                postgres_permissions.DEFINER_SCHEMA,
            ),
        )
        assert migrated_cursor.fetchone() == (allowed, False), capability

        for name, argument_types in postgres_permissions.DEFINER_FUNCTIONS:
            migrated_cursor.execute(
                "SELECT has_function_privilege(%s, %s, 'EXECUTE')",
                (role, function_signature(name, argument_types)),
            )
            expected = (name, argument_types) in own_functions
            assert migrated_cursor.fetchone()[0] is expected, (capability, name)


def test_the_definer_functions_belong_to_a_role_that_cannot_log_in(
    migrated_cursor, runtime_roles
):
    owner, create_role = runtime_roles
    create_role("activation")

    for name, argument_types in postgres_permissions.DEFINER_FUNCTIONS:
        migrated_cursor.execute(
            "SELECT r.rolname, r.rolcanlogin, r.rolsuper, p.prosecdef "
            "FROM pg_proc AS p JOIN pg_roles AS r ON r.oid = p.proowner "
            "WHERE p.oid = %s::regprocedure",
            (function_signature(name, argument_types),),
        )
        role_name, can_login, is_superuser, security_definer = migrated_cursor.fetchone()

        assert role_name != owner
        assert can_login is False
        assert is_superuser is False
        assert security_definer is True


def test_the_legacy_functions_are_refused_and_redemption_needs_the_token(
    migrated_cursor, runtime_roles, monkeypatch
):
    install_test_documents(migrated_cursor, monkeypatch)
    # v025 (F-03): neither activation login can execute the legacy acceptance
    # or completion of v024. Redemption belongs to the verifier, and without a
    # valid raw token it returns NULL and writes nothing.
    owner, create_role = runtime_roles
    activation, connect_as_activation = create_role("activation")
    verifier, connect_as_verifier = create_role("activation_verifier")

    connection = connect_as_activation()
    connection.autocommit = True
    with connection, connection.cursor() as role_cursor:
        for statement in DEFINER_CALLS:
            assert_postgres_error(
                role_cursor, psycopg.errors.InsufficientPrivilege, statement
            )

    redemption = (
        "SELECT carelog_definer.redeem_documented_invitation("
        "%s::bytea, %s::text, %s::text, %s::bytea, %s::integer, %s::text, %s::text, %s::text, %s::text)"
    )
    connection = connect_as_verifier()
    connection.autocommit = True
    with connection, connection.cursor() as role_cursor:
        role_cursor.execute(redemption, (b"invalid", "A", "x", b"invalid", 1, *PINS))
        assert role_cursor.fetchone() == (None,)
        for statement in DEFINER_CALLS:
            assert_postgres_error(
                role_cursor, psycopg.errors.InsufficientPrivilege, statement
            )

    migrated_cursor.execute("SELECT COUNT(*) FROM invitation_consumptions")
    assert migrated_cursor.fetchone()[0] == 0


@pytest.mark.parametrize(
    "capability",
    sorted(
        set(postgres_permissions.RUNTIME_CAPABILITIES) - {"activation", "activation_verifier"}
    ),
)
def test_the_other_capabilities_cannot_call_a_definer_function(
    migrated_cursor, runtime_roles, capability
):
    owner, create_role = runtime_roles
    create_role("activation")
    role, connect_as_role = create_role(capability)

    connection = connect_as_role()
    connection.autocommit = True

    with connection, connection.cursor() as role_cursor:
        for statement in DEFINER_CALLS:
            assert_postgres_error(
                role_cursor, psycopg.errors.InsufficientPrivilege, statement
            )


def test_the_application_account_cannot_call_a_definer_function(app_database):
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    postgres_permissions.check_app_permissions(cursor, app_user)

    connection = connect_as_app()
    connection.autocommit = True

    with connection, connection.cursor() as app_cursor:
        for statement in DEFINER_CALLS:
            assert_postgres_error(
                app_cursor, psycopg.errors.InsufficientPrivilege, statement
            )


@pytest.mark.parametrize(
    "capability, change_sql, message",
    [
        (
            "auth",
            "GRANT USAGE ON SCHEMA carelog_definer TO {}",
            "excessive privilege: USAGE on schema carelog_definer",
        ),
        (
            "activation",
            "GRANT CREATE ON SCHEMA carelog_definer TO {}",
            "can create objects in schema carelog_definer",
        ),
        (
            "activation",
            "REVOKE EXECUTE ON FUNCTION carelog_definer.read_invitation_summary"
            "(bytea) FROM {}",
            "missing privilege: EXECUTE on read_invitation_summary",
        ),
        (
            # v025 (F-03): the legacy acceptance is an excess when it returns
            "activation",
            "GRANT EXECUTE ON FUNCTION carelog_definer.accept_invitation"
            "(bytea, integer, bytea) TO {}",
            "excessive privilege: EXECUTE on accept_invitation",
        ),
        (
            "activation_verifier",
            "GRANT EXECUTE ON FUNCTION carelog_definer.complete_account_activation"
            "(bytea, bigint, bigint, integer, bytea[]) TO {}",
            "excessive privilege: EXECUTE on complete_account_activation",
        ),
        (
            "activation",
            "REVOKE USAGE ON SCHEMA carelog_definer FROM {}",
            "missing privilege: USAGE on schema carelog_definer",
        ),
        (
            "activation",
            "ALTER ROLE {} RESET log_parameter_max_length",
            "role setting log_parameter_max_length = 0",
        ),
        (
            "activation",
            "ALTER ROLE {} SET log_parameter_max_length_on_error = 64",
            "role setting log_parameter_max_length_on_error = 0",
        ),
        (
            # SEC-V1-04D-R3 (F-04D-4): any other persistent role setting
            "activation",
            "ALTER ROLE {} SET debug_print_plan = on",
            "role setting that is not approved (all databases)",
        ),
    ],
)
def test_the_check_rejects_a_changed_definer_grant_or_setting(
    migrated_cursor, runtime_roles, capability, change_sql, message
):
    owner, create_role = runtime_roles
    create_role("activation")
    role, connect_as_role = create_role(capability)

    migrated_cursor.execute(sql.SQL(change_sql).format(sql.Identifier(role)))

    with pytest.raises(RuntimeError) as error:
        check_capability_permissions(migrated_cursor, create_role, role, capability)

    assert message in str(error.value)


def test_the_check_rejects_a_definer_function_that_public_can_execute(
    migrated_cursor, runtime_roles
):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("activation")

    migrated_cursor.execute(
        "GRANT EXECUTE ON FUNCTION carelog_definer.redeem_invitation"
        "(bytea, text, text, bytea, integer) TO PUBLIC"
    )

    with pytest.raises(RuntimeError):
        check_capability_permissions(migrated_cursor, create_role, role, "activation")


def test_execute_is_never_granted_while_the_table_owner_owns_the_functions(
    migrated_cursor, runtime_roles
):
    # The inert state after v024: the functions belong to the migration
    # account (no definer role exists in this test). A grant of EXECUTE in
    # that state is refused before any grant.
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth")

    with pytest.raises(RuntimeError) as error:
        postgres_permissions.grant_runtime_functions(migrated_cursor, role, owner, "activation")

    assert "still owned by the table owner" in str(error.value)

    for name, argument_types in postgres_permissions.DEFINER_FUNCTIONS:
        migrated_cursor.execute(
            "SELECT proacl FROM pg_proc WHERE oid = %s::regprocedure",
            (function_signature(name, argument_types),),
        )
        acl = migrated_cursor.fetchone()[0]
        assert acl is not None
        for entry in acl:
            assert entry.startswith(owner + "="), entry
