"""Operator commands on real PostgreSQL with the real "operator" capability
(SEC-V1-04, P3).

The commands run with a disposable login role that has exactly the grants of
the operator capability, so a statement that the capability does not allow
fails here as it would in production. The notification provider is the
in-memory one, and the key provider is a synthetic one that never returns real
key material. Every address, reference and key is synthetic.
"""

import io
import logging
import os
import stat
from datetime import datetime
from datetime import timedelta
from secrets import token_bytes

import psycopg
import pytest

from carelog.config.errors import ConfigurationError
from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.notifications.delivery import LifecycleNotifier
from carelog.notifications.provider import KIND_INVITATION_BOOTSTRAP
from carelog.notifications.provider import KIND_INVITATION_STANDALONE
from carelog.notifications.synthetic import SyntheticNotificationProvider
from carelog.database.repositories.insert_session import insert_session
from carelog.security import operator_cli as cli
from carelog.security import operator_commands
from carelog.security.errors import KeyUnavailableError
from carelog.security.key_management import KEY_PURPOSE_RECOVERY_CODE_DIGEST
from carelog.security.key_management import GeneratedDataKey
from carelog.security.key_management import WrappedDataKey
from carelog.security.operator_commands import OperatorCommands
from carelog.security.operator_commands import OperatorResult
from carelog.security.operator_commands import validate_operator_reference
from carelog.security.session_policy import ASSURANCE_AAL2
from carelog.security.tokens import hash_token
from tests.lifecycle_attack_support import changed_tables
from tests.lifecycle_attack_support import database_snapshot
from tests.postgres_helpers import deactivate_user_row
from tests.postgres_helpers import insert_active_identity
from tests.postgres_helpers import insert_argon2_credential
from tests.postgres_helpers import insert_invitation
from tests.postgres_helpers import insert_pending_identity
from tests.test_auth_runtime_roles import runtime_roles

BASE_URL = "https://app.carelog.example"
SCOPE_ID = bytes(range(1, 17))
PLAINTEXT_KEY = bytes(range(1, 33))
WRAPPED_KEY = b"synthetic-wrapped-key-bytes"
FUTURE = datetime(2099, 1, 1)
REFERENCE = "TICKET-1"


class SyntheticKeyProvider:
    provider_id = "dev-synthetic-kms"

    def __init__(self, error=None):
        self.error = error
        self.contexts = []

    def create_data_key(self, *, context):
        self.contexts.append(context)
        if self.error is not None:
            raise self.error
        wrapped = WrappedDataKey(
            provider_id=self.provider_id,
            kek_id="recovery-kek",
            kek_version=1,
            wrapped_key=WRAPPED_KEY,
        )
        return GeneratedDataKey(plaintext_key=PLAINTEXT_KEY, wrapped=wrapped)


class Environment:
    def __init__(self, cursor, connect, provider, key_provider):
        self.cursor = cursor
        self.connect = connect
        self.provider = provider
        self.key_provider = key_provider
        notifier = LifecycleNotifier(provider, BASE_URL)
        self.commands = OperatorCommands(
            connect, notifier=notifier, key_provider=key_provider, scope_id=SCOPE_ID
        )

    def scalar(self, statement, values=()):
        self.cursor.execute(statement, values)
        return self.cursor.fetchone()[0]

    def rows(self, statement, values=()):
        self.cursor.execute(statement, values)
        return self.cursor.fetchall()


@pytest.fixture
def env(runtime_roles, migrated_cursor):
    owner, create_role = runtime_roles
    role, connect = create_role("operator")
    return Environment(
        migrated_cursor,
        connect,
        SyntheticNotificationProvider(),
        SyntheticKeyProvider(),
    )


def make_organization(cursor, admin_email="org.admin@example.com"):
    admin = insert_active_identity(cursor, admin_email, False)
    cursor.execute(
        "INSERT INTO organizations (name, industry) VALUES ('Synthetic Care', 'home_assistance') "
        "RETURNING id"
    )
    organization_id = cursor.fetchone()[0]
    cursor.execute(
        "INSERT INTO organization_memberships (organization_id, user_id, role) "
        "VALUES (%s, %s, 'admin')",
        (organization_id, admin["user_id"]),
    )
    return organization_id, admin["user_id"]


# THE ARGUMENTS


@pytest.mark.parametrize(
    "value", ["", "has space", "line\nbreak", "tab\there", "x" * 65, "ä-ticket", None, 7]
)
def test_an_invalid_operator_reference_is_refused(env, value):
    assert validate_operator_reference(value) is None

    result = env.commands.quarantine_lifecycle_after_restore(value)

    assert (result.code, result.exit_code) == ("invalid-argument", 2)
    assert env.scalar("SELECT COUNT(*) FROM invitation_revocations") == 0


def test_a_valid_operator_reference_has_one_to_sixty_four_printable_characters():
    assert validate_operator_reference("T") == "T"
    assert validate_operator_reference("x" * 64) == "x" * 64
    assert validate_operator_reference("INC-2030/04_a.b") == "INC-2030/04_a.b"


def test_the_commands_refuse_to_be_built_in_production(monkeypatch):
    monkeypatch.setenv("CARELOG_ENV", "production")

    with pytest.raises(ConfigurationError):
        OperatorCommands(unused_connect)


def unused_connect():
    raise AssertionError("no connection may be opened")


# THE DATABASE REFUSES WHAT THE OPERATOR MUST NEVER DO


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO mfa_authenticator_revocations (authenticator_id) VALUES (1)",
        "UPDATE password_credentials SET verifier = 'x'",
        "SELECT verifier FROM password_credentials",
        "DELETE FROM mfa_authenticator_activations",
        "INSERT INTO invitations (kind, organization_id, email, email_key, role, "
        "invited_by_user_id, token_digest, expires_at) "
        "VALUES ('member', 1, 'a@example.com', 'a@example.com', 'admin', 1, 'x', now())",
    ],
)
def test_the_operator_account_cannot_touch_a_factor_or_invite_a_member(env, statement):
    connection = env.connect()
    try:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with connection.cursor() as cursor:
                cursor.execute(statement)
    finally:
        connection.rollback()
        connection.close()


# BOOTSTRAP-PLATFORM-USER


def test_bootstrap_stores_the_digest_and_sends_the_link_through_the_provider(env):
    result = env.commands.bootstrap_platform_user(REFERENCE, "First.Admin@Example.com")

    assert (result.code, result.exit_code) == ("done", 0)
    assert result.ids[0][0] == "invitation_id"
    message = env.provider.messages[0]
    assert message.kind == KIND_INVITATION_BOOTSTRAP
    assert message.recipient == "First.Admin@Example.com"
    row = env.rows(
        "SELECT kind, email_key, operator_reference, token_digest FROM invitations WHERE id = %s",
        (result.ids[0][1],),
    )[0]
    assert row[0] == "bootstrap"
    assert row[1] == "first.admin@example.com"
    assert row[2] == REFERENCE
    assert bytes(row[3]) == hash_token(message.link_token, purpose="invitation")
    # The result line never holds the token or the address.
    assert message.link_token not in repr(result)
    assert "example.com" not in repr(result)


def test_a_second_bootstrap_is_refused_while_one_is_open(env):
    env.commands.bootstrap_platform_user(REFERENCE, "first@example.com")

    result = env.commands.bootstrap_platform_user(REFERENCE, "second@example.com")

    assert (result.code, result.exit_code) == ("bootstrap-invitation-open", 2)
    assert env.scalar("SELECT COUNT(*) FROM invitations") == 1
    assert len(env.provider.messages) == 1


def test_bootstrap_is_refused_while_an_active_identity_holds_the_permission(env):
    holder = insert_active_identity(env.cursor, "holder@example.com", False)
    env.cursor.execute(
        "INSERT INTO platform_permissions (user_id, permission, sequence, operator_reference) "
        "VALUES (%s, 'organization-provisioning', 1, 'TEST-1')",
        (holder["user_id"],),
    )

    result = env.commands.bootstrap_platform_user(REFERENCE, "late@example.com")

    assert (result.code, result.exit_code) == ("platform-user-exists", 2)
    assert env.scalar("SELECT COUNT(*) FROM invitations") == 0


def test_bootstrap_is_refused_while_an_inactive_identity_holds_an_unrevoked_permission(env):
    # The operator can reactivate a deactivated identity, so its unrevoked
    # grant blocks a new bootstrap until the operator revokes it
    holder = insert_active_identity(env.cursor, "gone.holder@example.com", False)
    env.cursor.execute(
        "INSERT INTO platform_permissions (user_id, permission, sequence, operator_reference) "
        "VALUES (%s, 'organization-provisioning', 1, 'TEST-1')",
        (holder["user_id"],),
    )
    deactivate_user_row(env.cursor, holder["user_id"])

    result = env.commands.bootstrap_platform_user(REFERENCE, "late@example.com")

    assert (result.code, result.exit_code) == ("platform-user-exists", 2)
    assert env.scalar("SELECT COUNT(*) FROM invitations") == 0

    revoked = env.commands.revoke_platform_permission(
        REFERENCE, "gone.holder@example.com", "organization-provisioning"
    )
    assert (revoked.code, revoked.exit_code) == ("done", 0)
    again = env.commands.bootstrap_platform_user(REFERENCE, "late@example.com")
    assert (again.code, again.exit_code) == ("done", 0)


def test_a_second_bootstrap_is_refused_while_the_first_invitation_is_redeemed(env):
    # The first invitation is consumed by a pending identity whose activation
    # process is alive: it is not "waiting" any more, but the bootstrap is not
    # finished, so a second bootstrap is refused
    setup = insert_redeemed_bootstrap(env, "redeemed.boot@example.com")

    result = env.commands.bootstrap_platform_user(REFERENCE, "second.boot@example.com")

    assert (result.code, result.exit_code) == ("bootstrap-invitation-open", 2)
    assert env.scalar("SELECT COUNT(*) FROM invitations") == 1

    # Revoking the redeemed invitation ends the process: the next one is allowed
    revoked = env.commands.revoke_invitation(REFERENCE, setup["invitation_id"])
    assert (revoked.code, revoked.exit_code) == ("done", 0)
    again = env.commands.bootstrap_platform_user(REFERENCE, "second.boot@example.com")
    assert (again.code, again.exit_code) == ("done", 0)


def insert_redeemed_bootstrap(env, email):
    # The state after a redemption, written the way the tables hold it: a
    # bootstrap invitation, its pending identity, the consumption and the live
    # activation process. Only the owner of the tables writes it here.
    invitation_id, digest = insert_invitation(
        env.cursor, kind="bootstrap", email=email, operator_reference="boot-operator"
    )
    user_id = insert_pending_identity(env.cursor, email)
    env.cursor.execute(
        "INSERT INTO invitation_consumptions (invitation_id, user_id, mode) "
        "VALUES (%s, %s, 'redemption')",
        (invitation_id, user_id),
    )
    credential_id, credential_version = insert_argon2_credential(env.cursor, user_id)
    env.cursor.execute(
        "INSERT INTO account_activations (user_id, invitation_id, process_digest, "
        "auth_generation, credential_id, credential_version, expires_at) "
        "VALUES (%s, %s, %s, 1, %s, %s, (CURRENT_TIMESTAMP AT TIME ZONE 'UTC') + interval '1 hour')",
        (user_id, invitation_id, token_bytes(32), credential_id, credential_version),
    )
    return {"invitation_id": invitation_id, "user_id": user_id}


def test_bootstrap_without_a_notifier_writes_nothing(env):
    commands = OperatorCommands(env.connect)

    result = commands.bootstrap_platform_user(REFERENCE, "nobody@example.com")

    assert (result.code, result.exit_code) == ("notifier-missing", 4)
    assert env.scalar("SELECT COUNT(*) FROM invitations") == 0


def test_a_failed_delivery_is_reported_and_the_invitation_can_be_revoked(env):
    env.provider.set_failing(True)

    result = env.commands.bootstrap_platform_user(REFERENCE, "failed@example.com")

    assert (result.code, result.exit_code) == ("notification-failed", 4)
    invitation_id = result.ids[0][1]
    assert env.scalar("SELECT COUNT(*) FROM invitations") == 1
    revoked = env.commands.revoke_invitation(REFERENCE, invitation_id)
    assert (revoked.code, revoked.exit_code) == ("done", 0)


@pytest.mark.parametrize("email", ["", "no-at-sign", "a@@b", "line@example.com\nBcc: x@example.com"])
def test_bootstrap_refuses_an_unsafe_address(env, email):
    result = env.commands.bootstrap_platform_user(REFERENCE, email)

    assert (result.code, result.exit_code) == ("invalid-argument", 2)
    assert env.scalar("SELECT COUNT(*) FROM invitations") == 0


# INVITE-PLATFORM-USER AND RESEND-PLATFORM-INVITATION


def test_an_independent_platform_invitation_uses_the_standalone_storage_kind(env):
    result = env.commands.invite_platform_user(REFERENCE, "Later.User@Example.com")

    assert (result.code, result.exit_code) == ("done", 0)
    message = env.provider.messages[0]
    row = env.rows(
        "SELECT kind, organization_id, role, invited_by_user_id, email_key, "
        "operator_reference, token_digest FROM invitations WHERE id = %s",
        (result.ids[0][1],),
    )[0]
    assert row[:6] == ("standalone", None, None, None, "later.user@example.com", REFERENCE)
    assert bytes(row[6]) == hash_token(message.link_token, purpose="invitation")
    assert message.kind == KIND_INVITATION_STANDALONE
    assert message.recipient == "Later.User@Example.com"
    assert message.link_token not in repr(result)
    assert "example.com" not in repr(result)


def test_resending_an_independent_invitation_revokes_only_the_old_row(env):
    first = env.commands.invite_platform_user(REFERENCE, "resend@example.com")
    old_message = env.provider.messages[0]

    second = env.commands.resend_platform_invitation(REFERENCE, first.ids[0][1])

    assert (second.code, second.exit_code) == ("done", 0)
    assert len(env.provider.messages) == 2
    new_message = env.provider.messages[1]
    rows = env.rows(
        "SELECT i.id, i.token_digest, r.invitation_id "
        "FROM invitations AS i "
        "LEFT JOIN invitation_revocations AS r ON r.invitation_id = i.id "
        "WHERE i.email_key = 'resend@example.com' ORDER BY i.id"
    )
    assert len(rows) == 2
    assert rows[0][0] == first.ids[0][1]
    assert rows[0][2] == first.ids[0][1]
    assert rows[1][0] == second.ids[0][1]
    assert rows[1][2] is None
    assert bytes(rows[0][1]) == hash_token(old_message.link_token, purpose="invitation")
    assert bytes(rows[1][1]) == hash_token(new_message.link_token, purpose="invitation")
    assert old_message.link_token not in repr(second)
    assert new_message.link_token not in repr(second)


def test_an_independent_invitation_delivery_failure_keeps_the_committed_row(env):
    env.provider.set_failing(True)

    result = env.commands.invite_platform_user(REFERENCE, "delivery-failure@example.com")

    assert (result.code, result.exit_code) == ("notification-failed", 4)
    assert env.scalar(
        "SELECT COUNT(*) FROM invitations WHERE email_key = 'delivery-failure@example.com'"
    ) == 1
    assert result.ids[0][0] == "invitation_id"


def test_an_expired_independent_invitation_has_a_fixed_status(env):
    invitation_id, _ = insert_invitation(
        env.cursor,
        kind="standalone",
        email="expired-independent@example.com",
        operator_reference=REFERENCE,
        lifetime=timedelta(hours=1),
    )
    env.cursor.execute(
        "UPDATE invitations SET issued_at = issued_at - interval '2 hours', "
        "expires_at = issued_at - interval '1 hour' "
        "WHERE id = %s",
        (invitation_id,),
    )

    result = env.commands.status_platform_invitation(REFERENCE, invitation_id)

    assert (result.code, result.exit_code) == ("invitation-expired", 0)
    assert result.ids == (("invitation_id", invitation_id),)


# GRANT-PLATFORM-PERMISSION AND REVOKE-PLATFORM-PERMISSION


def test_grant_records_the_reference_and_refuses_a_second_grant(env):
    identity = insert_active_identity(env.cursor, "grantee@example.com", False)

    first = env.commands.grant_platform_permission(
        REFERENCE, "Grantee@Example.com", "organization-provisioning"
    )
    second = env.commands.grant_platform_permission(
        REFERENCE, "grantee@example.com", "organization-provisioning"
    )

    assert (first.code, first.exit_code) == ("done", 0)
    assert (second.code, second.exit_code) == ("permission-already-granted", 2)
    rows = env.rows("SELECT user_id, permission, operator_reference FROM platform_permissions")
    assert rows == [(identity["user_id"], "organization-provisioning", REFERENCE)]
    assert env.scalar(
        "SELECT fence_version FROM account_fences WHERE user_id = %s", (identity["user_id"],)
    ) >= 1


def test_a_grant_writes_the_platform_guard_before_the_account_fence(env, monkeypatch):
    # F-R04: a bootstrap counts the unrevoked permissions under the platform
    # guard, so a grant writes the same row first. Without the common row a
    # bootstrap and a grant could both commit (also on an optimistic
    # database, where nothing waits).
    insert_active_identity(env.cursor, "guarded.grantee@example.com", False)
    order = []
    lock_guard = operator_commands._lock_guard
    bump_fence = operator_commands.bump_account_fence

    def record_guard(cursor):
        order.append("guard")
        return lock_guard(cursor)

    def record_fence(cursor, user_id):
        order.append("fence")
        return bump_fence(cursor, user_id)

    monkeypatch.setattr(operator_commands, "_lock_guard", record_guard)
    monkeypatch.setattr(operator_commands, "bump_account_fence", record_fence)
    guard_before = env.scalar("SELECT guard_version FROM platform_guard")

    granted = env.commands.grant_platform_permission(
        REFERENCE, "guarded.grantee@example.com", "organization-provisioning"
    )

    assert (granted.code, granted.exit_code) == ("done", 0)
    assert order == ["guard", "fence"]
    assert env.scalar("SELECT guard_version FROM platform_guard") == guard_before + 1


def test_a_grant_fails_closed_when_the_platform_guard_row_is_missing(env):
    insert_active_identity(env.cursor, "unguarded.grantee@example.com", False)
    env.cursor.execute("DELETE FROM platform_guard")

    refused = env.commands.grant_platform_permission(
        REFERENCE, "unguarded.grantee@example.com", "organization-provisioning"
    )

    assert (refused.code, refused.exit_code, refused.ids) == ("unavailable", 4, ())
    assert env.scalar("SELECT COUNT(*) FROM platform_permissions") == 0


def test_grant_needs_an_active_identity_that_exists(env):
    insert_pending_identity(env.cursor, "pending.person@example.com")
    deactivated = insert_active_identity(env.cursor, "gone@example.com", False)
    deactivate_user_row(env.cursor, deactivated["user_id"])

    unknown = env.commands.grant_platform_permission(
        REFERENCE, "unknown@example.com", "organization-provisioning"
    )
    not_active = env.commands.grant_platform_permission(
        REFERENCE, "pending.person@example.com", "organization-provisioning"
    )
    gone = env.commands.grant_platform_permission(
        REFERENCE, "gone@example.com", "organization-provisioning"
    )

    assert (unknown.code, unknown.exit_code) == ("not-found", 3)
    assert (not_active.code, not_active.exit_code) == ("account-not-active", 2)
    assert (gone.code, gone.exit_code) == ("account-not-active", 2)
    assert env.scalar("SELECT COUNT(*) FROM platform_permissions") == 0


def test_grant_refuses_a_permission_that_does_not_exist(env):
    insert_active_identity(env.cursor, "grantee@example.com", False)

    result = env.commands.grant_platform_permission(
        REFERENCE, "grantee@example.com", "everything"
    )

    assert (result.code, result.exit_code) == ("invalid-argument", 2)


def test_revoke_is_idempotent_and_a_new_grant_gets_the_next_sequence(env):
    insert_active_identity(env.cursor, "cycle@example.com", False)
    email = "cycle@example.com"
    permission = "organization-provisioning"
    env.commands.grant_platform_permission(REFERENCE, email, permission)

    first = env.commands.revoke_platform_permission("TICKET-2", email, permission)
    second = env.commands.revoke_platform_permission("TICKET-3", email, permission)
    again = env.commands.grant_platform_permission(REFERENCE, email, permission)

    assert (first.code, first.exit_code) == ("done", 0)
    assert (second.code, second.exit_code) == ("unchanged", 0)
    assert (again.code, again.exit_code) == ("done", 0)
    assert env.rows("SELECT sequence FROM platform_permissions ORDER BY id") == [(1,), (2,)]
    assert env.rows("SELECT operator_reference FROM platform_permission_revocations") == [
        ("TICKET-2",)
    ]


def test_revoking_for_an_unknown_identity_is_not_found(env):
    result = env.commands.revoke_platform_permission(
        REFERENCE, "unknown@example.com", "organization-provisioning"
    )

    assert (result.code, result.exit_code) == ("not-found", 3)


# DEACTIVATE-ACCOUNT


def test_deactivation_ends_everything_the_account_holds(env):
    target = insert_active_identity(env.cursor, "Target@Example.com")
    session_id = insert_session(
        env.cursor, target["user_id"], token_bytes(32), 1, ASSURANCE_AAL2, FUTURE
    )
    organization_id, admin_id = make_organization(env.cursor)
    invitation_id, digest = insert_invitation(
        env.cursor,
        organization_id=organization_id,
        email="target@example.com",
        invited_by_user_id=admin_id,
    )

    result = env.commands.deactivate_account("TICKET-9", "TARGET@example.com")

    assert (result.code, result.exit_code) == ("done", 0)
    assert result.ids == (("user_id", target["user_id"]),)
    assert env.rows(
        "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (target["user_id"],)
    ) == [(False, "deactivated")]
    assert env.scalar(
        "SELECT COUNT(*) FROM session_revocations WHERE session_id = %s", (session_id,)
    ) == 1
    assert env.scalar(
        "SELECT MAX(auth_generation) FROM account_auth_state WHERE user_id = %s",
        (target["user_id"],),
    ) == 2
    assert env.rows(
        "SELECT operator_reference FROM invitation_revocations WHERE invitation_id = %s",
        (invitation_id,),
    ) == [("TICKET-9",)]
    assert env.scalar(
        "SELECT fence_version FROM account_fences WHERE user_id = %s", (target["user_id"],)
    ) >= 1


def test_a_second_deactivation_changes_nothing_and_an_unknown_account_is_not_found(env):
    target = insert_active_identity(env.cursor, "twice@example.com")
    env.commands.deactivate_account(REFERENCE, "twice@example.com")

    again = env.commands.deactivate_account(REFERENCE, "twice@example.com")
    unknown = env.commands.deactivate_account(REFERENCE, "unknown@example.com")

    assert (again.code, again.exit_code) == ("unchanged", 0)
    assert (unknown.code, unknown.exit_code) == ("not-found", 3)
    assert env.scalar(
        "SELECT MAX(auth_generation) FROM account_auth_state WHERE user_id = %s",
        (target["user_id"],),
    ) == 2


def test_a_pending_identity_can_be_deactivated(env):
    pending_id = insert_pending_identity(env.cursor, "pending.person@example.com")

    result = env.commands.deactivate_account(REFERENCE, "pending.person@example.com")

    assert (result.code, result.exit_code) == ("done", 0)
    assert env.rows(
        "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (pending_id,)
    ) == [(False, "deactivated")]


# REACTIVATE-ACCOUNT


def test_reactivation_touches_no_factor_and_ends_the_old_sessions(env):
    target = insert_active_identity(env.cursor, "back@example.com")
    env.commands.deactivate_account(REFERENCE, "back@example.com")
    credential_before = env.rows(
        "SELECT id, version, verifier FROM password_credentials WHERE user_id = %s",
        (target["user_id"],),
    )
    activations_before = env.scalar("SELECT COUNT(*) FROM mfa_authenticator_activations")

    result = env.commands.reactivate_account(REFERENCE, "back@example.com")

    assert (result.code, result.exit_code) == ("done", 0)
    assert env.rows(
        "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (target["user_id"],)
    ) == [(True, "active")]
    assert env.scalar(
        "SELECT MAX(auth_generation) FROM account_auth_state WHERE user_id = %s",
        (target["user_id"],),
    ) == 3
    # No factor was revoked, replaced or created, and no message was sent.
    assert env.scalar("SELECT COUNT(*) FROM mfa_authenticator_revocations") == 0
    assert env.scalar("SELECT COUNT(*) FROM mfa_authenticator_activations") == activations_before
    assert env.rows(
        "SELECT id, version, verifier FROM password_credentials WHERE user_id = %s",
        (target["user_id"],),
    ) == credential_before
    assert env.provider.messages == ()


def test_reactivation_is_refused_without_an_authenticator(env):
    target = insert_active_identity(env.cursor, "no.factor@example.com", False)
    deactivate_user_row(env.cursor, target["user_id"])

    result = env.commands.reactivate_account(REFERENCE, "no.factor@example.com")

    assert (result.code, result.exit_code) == ("reactivation-refused", 2)
    assert env.rows(
        "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (target["user_id"],)
    ) == [(False, "deactivated")]
    assert env.scalar(
        "SELECT MAX(auth_generation) FROM account_auth_state WHERE user_id = %s",
        (target["user_id"],),
    ) == 1


def test_reactivation_is_refused_for_an_account_that_is_active(env):
    insert_active_identity(env.cursor, "still.active@example.com")

    result = env.commands.reactivate_account(REFERENCE, "still.active@example.com")

    assert (result.code, result.exit_code) == ("reactivation-refused", 2)


def test_reactivation_of_an_unknown_account_is_not_found(env):
    result = env.commands.reactivate_account(REFERENCE, "unknown@example.com")

    assert (result.code, result.exit_code) == ("not-found", 3)


# REVOKE-INVITATION AND QUARANTINE-LIFECYCLE-AFTER-RESTORE


def test_revoking_a_bootstrap_invitation_is_idempotent(env):
    invitation_id, digest = insert_invitation(
        env.cursor, kind="bootstrap", email="boot@example.com", operator_reference="BOOT-1"
    )

    first = env.commands.revoke_invitation("TICKET-4", invitation_id)
    second = env.commands.revoke_invitation("TICKET-5", invitation_id)

    assert (first.code, first.exit_code) == ("done", 0)
    assert (second.code, second.exit_code) == ("unchanged", 0)
    assert env.rows("SELECT operator_reference FROM invitation_revocations") == [("TICKET-4",)]


def test_revoke_invitation_does_not_find_a_member_invitation_or_an_unknown_one(env):
    organization_id, admin_id = make_organization(env.cursor)
    member_id, digest = insert_invitation(
        env.cursor,
        organization_id=organization_id,
        email="member@example.com",
        invited_by_user_id=admin_id,
    )

    member = env.commands.revoke_invitation(REFERENCE, member_id)
    unknown = env.commands.revoke_invitation(REFERENCE, 9_999_999)

    assert (member.code, member.exit_code) == ("not-found", 3)
    assert (unknown.code, unknown.exit_code) == ("not-found", 3)
    assert env.scalar("SELECT COUNT(*) FROM invitation_revocations") == 0


@pytest.mark.parametrize("invitation_id", [0, -1, "1", None, True])
def test_revoke_invitation_refuses_a_bad_id(env, invitation_id):
    result = env.commands.revoke_invitation(REFERENCE, invitation_id)

    assert (result.code, result.exit_code) == ("invalid-argument", 2)


def test_quarantine_revokes_every_open_invitation_with_the_reason_restored(env):
    organization_id, admin_id = make_organization(env.cursor)
    insert_invitation(
        env.cursor,
        organization_id=organization_id,
        email="member@example.com",
        invited_by_user_id=admin_id,
    )
    insert_invitation(
        env.cursor, kind="bootstrap", email="boot@example.com", operator_reference="BOOT-1"
    )

    result = env.commands.quarantine_lifecycle_after_restore("QUAR-1")
    again = env.commands.quarantine_lifecycle_after_restore("QUAR-2")

    assert (result.code, result.exit_code) == ("done", 0)
    assert result.ids == (("revoked_invitations", 2),)
    assert again.ids == (("revoked_invitations", 0),)
    assert env.rows(
        "SELECT reason, operator_reference FROM invitation_revocations ORDER BY id"
    ) == [("restored", "QUAR-1"), ("restored", "QUAR-1")]


# PROVISION-RECOVERY-DIGEST-KEY


def test_the_recovery_key_is_stored_wrapped_with_the_reference(env):
    result = env.commands.provision_recovery_digest_key(REFERENCE)

    assert (result.code, result.exit_code) == ("done", 0)
    assert result.ids[1] == ("material_version", 1)
    row = env.rows(
        "SELECT material_version, provider_id, kek_id, kek_version, wrapped_key, "
        "operator_reference FROM recovery_digest_keys"
    )[0]
    assert row[:4] == (1, "dev-synthetic-kms", "recovery-kek", 1)
    assert bytes(row[4]) == WRAPPED_KEY
    assert row[5] == REFERENCE
    # The plaintext of the key is never written.
    assert PLAINTEXT_KEY not in bytes(row[4])
    assert env.key_provider.contexts[0].key_purpose == KEY_PURPOSE_RECOVERY_CODE_DIGEST
    assert env.key_provider.contexts[0].scope_id == SCOPE_ID


def test_a_second_key_needs_new_material(env):
    env.commands.provision_recovery_digest_key(REFERENCE)

    refused = env.commands.provision_recovery_digest_key(REFERENCE)
    rotated = env.commands.provision_recovery_digest_key(REFERENCE, True)

    assert (refused.code, refused.exit_code) == ("key-already-provisioned", 2)
    assert (rotated.code, rotated.exit_code) == ("done", 0)
    assert env.rows("SELECT material_version FROM recovery_digest_keys ORDER BY id") == [
        (1,),
        (2,),
    ]
    # The refusal did not ask the provider for another key.
    assert len(env.key_provider.contexts) == 2


def test_a_rotation_writes_the_platform_guard_and_revokes_every_recovery_set(env):
    # SEC-V1-04 review: the rotation writes the platform guard row first (the
    # row that every storing of a recovery set also writes before it checks the
    # key version), so the two run one after the other.
    identity = insert_active_identity(env.cursor, "rotation.sets@example.com")
    env.commands.provision_recovery_digest_key(REFERENCE)
    env.cursor.execute(
        "INSERT INTO mfa_recovery_sets (user_id, sequence, code_count, material_version) "
        "VALUES (%s, 1, 10, 1)",
        (identity["user_id"],),
    )
    guard_before = env.scalar("SELECT guard_version FROM platform_guard")

    rotated = env.commands.provision_recovery_digest_key(REFERENCE, True)

    assert (rotated.code, rotated.exit_code) == ("done", 0)
    assert env.scalar("SELECT guard_version FROM platform_guard") == guard_before + 1
    assert env.scalar("SELECT COUNT(*) FROM mfa_recovery_set_revocations") == 1
    assert env.scalar("SELECT MAX(material_version) FROM recovery_digest_keys") == 2


def test_a_rotation_fails_closed_when_the_platform_guard_row_is_missing(env):
    env.commands.provision_recovery_digest_key(REFERENCE)
    env.cursor.execute("DELETE FROM platform_guard")

    result = env.commands.provision_recovery_digest_key(REFERENCE, True)

    assert (result.code, result.exit_code) == ("unavailable", 4)
    assert env.rows("SELECT material_version FROM recovery_digest_keys") == [(1,)]


def test_the_key_is_not_provisioned_when_the_provider_fails(env):
    env.key_provider.error = KeyUnavailableError("synthetic provider failure")

    result = env.commands.provision_recovery_digest_key(REFERENCE)

    assert (result.code, result.exit_code) == ("key-provider-unavailable", 4)
    assert env.scalar("SELECT COUNT(*) FROM recovery_digest_keys") == 0


def test_the_key_needs_a_provider_and_a_scope(env):
    commands = OperatorCommands(env.connect)

    result = commands.provision_recovery_digest_key(REFERENCE)

    assert (result.code, result.exit_code) == ("key-provider-unavailable", 4)
    assert env.scalar("SELECT COUNT(*) FROM recovery_digest_keys") == 0


@pytest.mark.parametrize("value", [None, 1, "yes"])
def test_new_material_must_be_a_bool(env, value):
    result = env.commands.provision_recovery_digest_key(REFERENCE, value)

    assert (result.code, result.exit_code) == ("invalid-argument", 2)


# UNAVAILABLE DATABASE


def test_an_unavailable_database_gives_a_fixed_result_without_detail():
    def broken_connect():
        raise psycopg.OperationalError("synthetic host db.example.internal unreachable")

    commands = OperatorCommands(broken_connect)

    result = commands.deactivate_account(REFERENCE, "someone@example.com")

    assert (result.code, result.exit_code) == ("unavailable", 4)
    assert "example.internal" not in repr(result)


# BOUNDED LOCK WAITS (SEC-V1-04D-R1, F-04D-5)
#
# Every command that takes the platform guard bounds its lock waits first. A
# redemption, a completion or an acceptance holds the guard while it runs; a
# command that waits longer than the bound ends with SQLSTATE 55P03, a
# rollback and the fixed result "unavailable", without a retry. The tests use a
# short bound instead of the production 10 seconds, and the owner holds the
# guard in an open transaction for the whole failed command.

SHORT_LOCK_TIMEOUT_MS = 300
LOCK_NOT_AVAILABLE = "55P03"
STANDALONE_COMMANDS = ("resend-platform-invitation", "revoke-standalone")
GUARD_COMMANDS = STANDALONE_COMMANDS + (
    "bootstrap-platform-user",
    "invite-platform-user",
    "grant-platform-permission",
    "deactivate-account",
    "revoke-invitation",
    "quarantine-lifecycle-after-restore",
    "provision-recovery-digest-key",
)
LEAVING_EMAIL = "bounded.leaver@example.com"
GRANTEE_EMAIL = "bounded.grantee@example.com"
BOOTSTRAP_EMAIL = "bounded.first@example.com"


class RecordingGuardLock:
    # Wraps lock_platform_guard: counts the calls and keeps the SQLSTATE of
    # each failed one
    def __init__(self, function):
        self.function = function
        self.calls = 0
        self.sqlstates = []

    def __call__(self, cursor):
        self.calls += 1
        try:
            return self.function(cursor)
        except AuthStatementError as error:
            self.sqlstates.append(error.sqlstate)
            raise


class RecordingLockTimeout:
    # Wraps set_local_lock_timeout and keeps every bound it was given
    def __init__(self, function):
        self.function = function
        self.values = []

    def __call__(self, cursor, milliseconds):
        self.values.append(milliseconds)
        return self.function(cursor, milliseconds)


def hold_guard_row(env, connect_to_test_postgres):
    # The owner writes the platform guard row in an open transaction, as a
    # redemption, a completion or an acceptance does while it runs. The caller
    # ends it with rollback() and close() in a finally block.
    connection = connect_to_test_postgres(database=env.cursor.connection.info.dbname)
    try:
        connection.execute(
            "UPDATE platform_guard SET guard_version = guard_version + 1 WHERE id = 1"
        )
    except BaseException:
        connection.close()
        raise
    return connection


def prepare_guard_command(env, command):
    # What a command needs before it can be done. Returns the invitation id
    # for revoke-invitation, otherwise None.
    if command == "deactivate-account":
        insert_active_identity(env.cursor, LEAVING_EMAIL, False)
    if command == "grant-platform-permission":
        insert_active_identity(env.cursor, GRANTEE_EMAIL, False)
    if command in STANDALONE_COMMANDS:
        invitation_id, _ = insert_invitation(
            env.cursor, kind="standalone", email=BOOTSTRAP_EMAIL, operator_reference=REFERENCE
        )
        return invitation_id
    if command == "revoke-invitation":
        invitation_id, digest = insert_invitation(
            env.cursor, kind="bootstrap", email=BOOTSTRAP_EMAIL, operator_reference=REFERENCE
        )
        return invitation_id
    return None


def run_guard_command(env, command, invitation_id):
    if command == "bootstrap-platform-user":
        return env.commands.bootstrap_platform_user(REFERENCE, BOOTSTRAP_EMAIL)
    if command == "invite-platform-user":
        return env.commands.invite_platform_user(REFERENCE, BOOTSTRAP_EMAIL)
    if command == "deactivate-account":
        return env.commands.deactivate_account(REFERENCE, LEAVING_EMAIL)
    if command == "grant-platform-permission":
        return env.commands.grant_platform_permission(
            REFERENCE, GRANTEE_EMAIL, "organization-provisioning"
        )
    if command == "resend-platform-invitation":
        return env.commands.resend_platform_invitation(REFERENCE, invitation_id)
    if command in ("revoke-invitation", "revoke-standalone"):
        return env.commands.revoke_invitation(REFERENCE, invitation_id)
    if command == "quarantine-lifecycle-after-restore":
        return env.commands.quarantine_lifecycle_after_restore(REFERENCE)
    return env.commands.provision_recovery_digest_key(REFERENCE)


def test_the_operator_lock_timeout_is_ten_seconds():
    assert operator_commands.OPERATOR_LOCK_TIMEOUT_MS == 10000


@pytest.mark.parametrize("command", GUARD_COMMANDS)
def test_a_command_behind_a_held_platform_guard_is_unavailable_and_runs_later(
    env, connect_to_test_postgres, monkeypatch, command
):
    invitation_id = prepare_guard_command(env, command)
    monkeypatch.setattr(operator_commands, "OPERATOR_LOCK_TIMEOUT_MS", SHORT_LOCK_TIMEOUT_MS)
    timeouts = RecordingLockTimeout(operator_commands.set_local_lock_timeout)
    monkeypatch.setattr(operator_commands, "set_local_lock_timeout", timeouts)
    lock_name = "lock_platform_guard"
    if command in STANDALONE_COMMANDS:
        lock_name = "lock_platform_guard_without_update"
    guard_lock = RecordingGuardLock(getattr(operator_commands, lock_name))
    monkeypatch.setattr(operator_commands, lock_name, guard_lock)
    before = database_snapshot(env.cursor)

    holder = hold_guard_row(env, connect_to_test_postgres)
    try:
        refused = run_guard_command(env, command, invitation_id)
    finally:
        holder.rollback()
        holder.close()

    # The fixed result without ids, after one bounded wait and no retry
    assert (refused.code, refused.exit_code, refused.ids) == ("unavailable", 4, ())
    assert timeouts.values == [SHORT_LOCK_TIMEOUT_MS]
    assert guard_lock.calls == 1
    assert guard_lock.sqlstates == [LOCK_NOT_AVAILABLE]
    # Nothing was written and nothing was sent
    assert changed_tables(before, database_snapshot(env.cursor)) == []
    assert env.provider.messages == ()

    done = run_guard_command(env, command, invitation_id)

    assert (done.code, done.exit_code) == ("done", 0)
    assert guard_lock.calls == 2
    assert guard_lock.sqlstates == [LOCK_NOT_AVAILABLE]


# THE ACCOUNT FENCE COMMANDS (SEC-V1-04D-R1B, F-04D-5)
#
# The revocation of a platform permission and the reactivation take the
# account fences only; the grant takes the platform guard first and then the
# account fence (F-R04). They bound their lock waits in the same way: the
# owner holds the account fence of the target in an open transaction, as a
# definer call left open would, and the command ends after one bounded wait.

FENCE_COMMANDS = (
    "grant-platform-permission",
    "revoke-platform-permission",
    "reactivate-account",
)
FENCED_EMAIL = "bounded.fenced@example.com"
FENCED_PERMISSION = "organization-provisioning"


def prepare_fence_command(env, command):
    target = insert_active_identity(env.cursor, FENCED_EMAIL)
    if command == "revoke-platform-permission":
        granted = env.commands.grant_platform_permission(
            REFERENCE, FENCED_EMAIL, FENCED_PERMISSION
        )
        assert granted.code == "done"
    if command == "reactivate-account":
        left = env.commands.deactivate_account(REFERENCE, FENCED_EMAIL)
        assert left.code == "done"
    return target["user_id"]


def run_fence_command(env, command):
    if command == "grant-platform-permission":
        return env.commands.grant_platform_permission(REFERENCE, FENCED_EMAIL, FENCED_PERMISSION)
    if command == "revoke-platform-permission":
        return env.commands.revoke_platform_permission(REFERENCE, FENCED_EMAIL, FENCED_PERMISSION)
    return env.commands.reactivate_account(REFERENCE, FENCED_EMAIL)


def hold_account_fence_row(env, connect_to_test_postgres, user_id):
    # The caller ends the transaction with rollback() and close() in a finally
    # block
    connection = connect_to_test_postgres(database=env.cursor.connection.info.dbname)
    try:
        connection.execute(
            "UPDATE account_fences SET fence_version = fence_version + 1 WHERE user_id = %s",
            (user_id,),
        )
    except BaseException:
        connection.close()
        raise
    return connection


@pytest.mark.parametrize("command", FENCE_COMMANDS)
def test_a_command_behind_a_held_account_fence_is_unavailable_and_runs_later(
    env, connect_to_test_postgres, monkeypatch, command
):
    user_id = prepare_fence_command(env, command)
    monkeypatch.setattr(operator_commands, "OPERATOR_LOCK_TIMEOUT_MS", SHORT_LOCK_TIMEOUT_MS)
    timeouts = RecordingLockTimeout(operator_commands.set_local_lock_timeout)
    monkeypatch.setattr(operator_commands, "set_local_lock_timeout", timeouts)
    guard_lock = RecordingGuardLock(operator_commands.lock_platform_guard)
    monkeypatch.setattr(operator_commands, "lock_platform_guard", guard_lock)
    messages = env.provider.messages
    before = database_snapshot(env.cursor)

    # Only the grant takes the platform guard, once per run
    guard_calls = 0
    if command == "grant-platform-permission":
        guard_calls = 1

    holder = hold_account_fence_row(env, connect_to_test_postgres, user_id)
    try:
        refused = run_fence_command(env, command)
    finally:
        holder.rollback()
        holder.close()

    # The fixed result without ids, after one bounded wait and no retry
    assert (refused.code, refused.exit_code, refused.ids) == ("unavailable", 4, ())
    assert timeouts.values == [SHORT_LOCK_TIMEOUT_MS]
    assert guard_lock.calls == guard_calls
    assert guard_lock.sqlstates == []
    # Nothing was written and nothing was sent
    assert changed_tables(before, database_snapshot(env.cursor)) == []
    assert env.provider.messages == messages

    done = run_fence_command(env, command)

    assert (done.code, done.exit_code) == ("done", 0)
    assert timeouts.values == [SHORT_LOCK_TIMEOUT_MS, SHORT_LOCK_TIMEOUT_MS]
    assert guard_lock.calls == 2 * guard_calls


# THE AUDIT LINE


def test_the_audit_line_holds_the_reference_and_numeric_ids_only(caplog):
    commands = OperatorCommands(unused_connect)
    result = OperatorResult("done", 0, (("user_id", 7),))
    caplog.set_level(logging.INFO, logger="carelog.security.operator_commands")

    commands.log_result("deactivate-account", "TICKET-1", result)

    assert "command=deactivate-account reference=TICKET-1 result=done ids=user_id=7" in caplog.text
    assert "@" not in caplog.text


def test_an_invalid_reference_is_not_written_to_the_audit_line(caplog):
    commands = OperatorCommands(unused_connect)
    result = OperatorResult("done", 0)
    caplog.set_level(logging.INFO, logger="carelog.security.operator_commands")

    commands.log_result("quarantine-lifecycle-after-restore", "bad reference\nforged line", result)

    assert "forged" not in caplog.text
    assert "reference=invalid" in caplog.text


@pytest.mark.parametrize("command", ["", "Deactivate", "deactivate account", "x" * 65, 5])
def test_the_audit_line_refuses_a_command_name_that_is_not_fixed(command):
    commands = OperatorCommands(unused_connect)

    with pytest.raises((TypeError, ValueError)):
        commands.log_result(command, "TICKET-1", OperatorResult("done", 0))


# THE COMMAND LINE


def run_cli(env, argv, **changes):
    output = io.StringIO()
    arguments = {
        "environ": {"CARELOG_ENV": "development"},
        "connect": env.connect,
        "notifier": LifecycleNotifier(env.provider, BASE_URL),
        "stdout": output,
    }
    arguments.update(changes)
    exit_code = cli.main(argv, **arguments)
    return exit_code, output.getvalue()


def test_the_command_line_prints_one_fixed_line_and_logs_the_audit_line(env, caplog):
    target = insert_active_identity(env.cursor, "cli.target@example.com")
    caplog.set_level(logging.INFO, logger="carelog.security.operator_commands")

    exit_code, output = run_cli(
        env,
        [
            "deactivate-account",
            "--operator-reference",
            "TICKET-7",
            "--email",
            "cli.target@example.com",
        ],
    )

    assert exit_code == 0
    assert output == "result=done user_id=" + str(target["user_id"]) + "\n"
    assert "command=deactivate-account reference=TICKET-7 result=done" in caplog.text
    assert "example.com" not in caplog.text


def test_the_bootstrap_link_never_reaches_the_output(env):
    exit_code, output = run_cli(
        env,
        [
            "bootstrap-platform-user",
            "--operator-reference",
            "TICKET-8",
            "--email",
            "cli.first@example.com",
        ],
    )

    assert exit_code == 0
    assert output.startswith("result=done invitation_id=")
    token = env.provider.messages[0].link_token
    assert token not in output
    assert "example.com" not in output


def test_the_command_line_without_a_notifier_refuses_the_bootstrap(env):
    exit_code, output = run_cli(
        env,
        [
            "bootstrap-platform-user",
            "--operator-reference",
            "TICKET-8",
            "--email",
            "cli.first@example.com",
        ],
        notifier=None,
    )

    assert exit_code == 4
    assert output == "result=notifier-missing\n"
    assert env.scalar("SELECT COUNT(*) FROM invitations") == 0


def outbox_environ(outbox, mode="development"):
    # The environment of a command line that delivers to the local outbox.
    return {
        "CARELOG_ENV": mode,
        "CARELOG_LOCAL_OUTBOX_DIR": str(outbox),
        "CARELOG_ALLOWED_ORIGINS": BASE_URL,
        "CARELOG_PUBLIC_BASE_URL": BASE_URL,
    }


BOOTSTRAP_ARGUMENTS = [
    "bootstrap-platform-user",
    "--operator-reference",
    "TICKET-9",
    "--email",
    "outbox.first@example.com",
]


def test_the_command_line_delivers_the_bootstrap_link_to_the_local_outbox(
    env, tmp_path, caplog
):
    outbox = tmp_path / "outbox"
    caplog.set_level(logging.DEBUG)

    exit_code, output = run_cli(
        env, BOOTSTRAP_ARGUMENTS, environ=outbox_environ(outbox), notifier=None
    )

    assert exit_code == 0
    assert output.startswith("result=done invitation_id=")
    files = list(outbox.iterdir())
    assert len(files) == 1
    assert stat.S_IMODE(os.stat(outbox).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(files[0]).st_mode) == 0o600

    # The file holds a link whose token is the one of the stored invitation.
    text = files[0].read_text(encoding="utf-8")
    assert BASE_URL + "/kutsu#t=" in text
    token = text.split("#t=")[1].split()[0]
    stored = bytes(env.scalar("SELECT token_digest FROM invitations"))
    assert hash_token(token, purpose="invitation") == stored

    # Neither the output nor a log line holds the token, the link or the address.
    assert token not in output
    assert "example.com" not in output
    assert token not in caplog.text
    assert BASE_URL + "/kutsu" not in caplog.text
    assert "outbox.first@example.com" not in caplog.text


@pytest.mark.parametrize("mode", ["production", "staging"])
def test_the_command_line_refuses_the_local_outbox_in_production_and_staging(
    env, tmp_path, mode
):
    outbox = tmp_path / "outbox"

    exit_code, output = run_cli(
        env,
        BOOTSTRAP_ARGUMENTS,
        environ=outbox_environ(outbox, mode),
        connect=unused_connect,
        notifier=None,
    )

    assert exit_code == 4
    assert output == "result=unavailable\n"
    assert not outbox.exists()


def test_a_bad_outbox_setting_refuses_the_bootstrap_and_writes_nothing(env, tmp_path):
    real = tmp_path / "real"
    real.mkdir(mode=0o700)
    link = tmp_path / "link"
    link.symlink_to(real)

    exit_code, output = run_cli(
        env, BOOTSTRAP_ARGUMENTS, environ=outbox_environ(link), notifier=None
    )

    assert exit_code == 4
    assert output == "result=unavailable\n"
    assert env.scalar("SELECT COUNT(*) FROM invitations") == 0
    assert list(real.iterdir()) == []


def test_an_outbox_without_a_public_base_url_refuses_the_bootstrap(env, tmp_path):
    outbox = tmp_path / "outbox"
    environ = outbox_environ(outbox)
    del environ["CARELOG_PUBLIC_BASE_URL"]

    exit_code, output = run_cli(
        env, BOOTSTRAP_ARGUMENTS, environ=environ, notifier=None
    )

    assert exit_code == 4
    assert output == "result=unavailable\n"
    assert env.scalar("SELECT COUNT(*) FROM invitations") == 0


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["unknown-command"],
        ["reset-authenticator", "--operator-reference", "T-1", "--email", "secret@example.com"],
        ["revoke-authenticator", "--operator-reference", "T-1"],
        ["deactivate-account", "--operator-reference", "T-1"],
        ["deactivate-account", "--operator-reference", "T-1", "--email", "secret@example.com", "--bogus"],
        ["revoke-invitation", "--operator-reference", "T-1", "--invitation-id", "secret-text"],
        ["--help"],
    ],
)
def test_a_wrong_command_line_gives_the_fixed_line_without_the_arguments(env, argv):
    exit_code, output = run_cli(env, argv, connect=unused_connect)

    assert exit_code == 2
    assert output == "result=invalid-argument\n"


@pytest.mark.parametrize("environ", [{"CARELOG_ENV": "production"}, {"CARELOG_ENV": "staging"}, {}])
def test_the_command_line_refuses_production_staging_and_an_unreadable_mode(env, environ):
    argv = ["quarantine-lifecycle-after-restore", "--operator-reference", "T-1"]

    exit_code, output = run_cli(env, argv, environ=environ, connect=unused_connect)

    assert exit_code == 4
    assert output == "result=unavailable\n"


def test_a_missing_operator_password_gives_a_fixed_answer():
    output = io.StringIO()
    argv = ["quarantine-lifecycle-after-restore", "--operator-reference", "T-1"]

    exit_code = cli.main(argv, environ={"CARELOG_ENV": "development"}, stdout=output)

    assert exit_code == 4
    assert output.getvalue() == "result=unavailable\n"
