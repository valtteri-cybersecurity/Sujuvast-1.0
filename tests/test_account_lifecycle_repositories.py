import threading
import time
from datetime import datetime, timedelta
from secrets import token_bytes
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

from carelog.database import postgres_permissions
from carelog.database.repositories.advance_auth_generation import advance_auth_generation
from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.database.repositories.bump_account_fence import bump_account_fence
from carelog.database.repositories.call_accept_invitation import call_accept_invitation
from carelog.database.repositories.call_complete_account_activation import (
    call_complete_account_activation,
)
from carelog.database.repositories.call_redeem_invitation import call_redeem_invitation
from carelog.database.repositories.consume_password_reset import consume_password_reset
from carelog.database.repositories.consume_step_up_proof import consume_step_up_proof
from carelog.database.repositories.count_open_bootstrap_invitations import (
    count_open_bootstrap_invitations,
)
from carelog.database.repositories.count_unrevoked_platform_permissions import (
    count_unrevoked_platform_permissions,
)
from carelog.database.repositories.count_open_member_invitations import (
    count_open_member_invitations,
)
from carelog.database.repositories.count_recent_provisioning_requests import (
    count_recent_provisioning_requests,
)
from carelog.database.repositories.deactivate_account import deactivate_account
from carelog.database.repositories.delete_expired_lifecycle_records import (
    delete_expired_lifecycle_records,
)
from carelog.database.repositories.insert_bootstrap_invitation import (
    insert_bootstrap_invitation,
)
from carelog.database.repositories.insert_member_invitation import insert_member_invitation
from carelog.database.repositories.insert_mfa_authenticator_revocation import (
    insert_mfa_authenticator_revocation,
)
from carelog.database.repositories.insert_password_reset import insert_password_reset
from carelog.database.repositories.insert_platform_permission import (
    insert_platform_permission,
)
from carelog.database.repositories.insert_provisioning_request import (
    insert_provisioning_request,
)
from carelog.database.repositories.insert_recovery_code import insert_recovery_code
from carelog.database.repositories.insert_recovery_digest_key import (
    insert_recovery_digest_key,
)
from carelog.database.repositories.insert_recovery_set import insert_recovery_set
from carelog.database.repositories.insert_session import insert_session
from carelog.database.repositories.insert_step_up_proof import insert_step_up_proof
from carelog.database.repositories.lock_platform_guard import lock_platform_guard
from carelog.database.repositories.reactivate_account import reactivate_account
from carelog.database.repositories.revoke_all_open_invitations import (
    revoke_all_open_invitations,
)
from carelog.database.repositories.revoke_all_recovery_sets import revoke_all_recovery_sets
from carelog.database.repositories.revoke_bootstrap_invitation import (
    revoke_bootstrap_invitation,
)
from carelog.database.repositories.revoke_member_invitation import (
    revoke_member_invitation,
)
from carelog.database.repositories.revoke_open_invitations_of_email import (
    revoke_open_invitations_of_email,
)
from carelog.database.repositories.revoke_older_recovery_sets import (
    revoke_older_recovery_sets,
)
from carelog.database.repositories.revoke_platform_permission import (
    revoke_platform_permission,
)
from carelog.database.repositories.select_account_activation import select_account_activation
from carelog.database.repositories.select_invitation_by_digest import (
    select_invitation_by_digest,
)
from carelog.database.repositories.select_invitation_target import select_invitation_target
from carelog.database.repositories.select_member_invitation import select_member_invitation
from carelog.database.repositories.select_organization_invitations import (
    select_organization_invitations,
)
from carelog.database.repositories.select_password_reset import select_password_reset
from carelog.database.repositories.select_platform_authorization import (
    select_platform_authorization,
)
from carelog.database.repositories.consume_recovery_code import consume_recovery_code
from carelog.database.repositories.delete_expired_auth_records import (
    delete_expired_auth_records,
)
from carelog.database.repositories.select_lifecycle_cutoff import select_lifecycle_cutoff
from carelog.database.repositories.select_current_recovery_key_version import (
    select_current_recovery_key_version,
)
from carelog.database.repositories.select_mfa_status import select_mfa_status
from carelog.database.repositories.select_provisioning_request import (
    select_provisioning_request,
)
from carelog.database.repositories.select_recovery_digest_key import (
    select_recovery_digest_key,
)
from carelog.database.repositories.select_user_by_email_key import select_user_by_email_key
from carelog.database.repositories.set_local_lock_timeout import set_local_lock_timeout
from carelog.database.repositories.supersede_open_invitations import (
    supersede_open_invitations,
)
from carelog.database.repositories.validate_step_up_proof import validate_step_up_proof
from carelog.security.account_fences import bump_security_fences
from carelog.security.lifecycle_support import LifecycleUnavailableError
from carelog.security.token_transport import require_safe_token_transport
from carelog.security.tokens import decode_token, generate_token, hash_token
from tests.postgres_helpers import (
    deactivate_user_row,
    insert_active_authenticator,
    insert_active_identity,
    insert_invitation,
    insert_membership,
    insert_organization,
    insert_pending_identity,
    insert_recovery_digest_key_row,
    insert_user,
    utc_now,
)
from tests.legacy_activation_matrix import LEGACY_ACTIVATION
from tests.test_auth_runtime_roles import runtime_roles
from tests.test_postgres_permissions import app_database, get_table_owner


# The repositories of the account lifecycle (SEC-V1-04, package P1). Each
# repository runs here as the database account that owns it in production
# (a runtime capability or the application account), so a missing privilege
# of a statement shows up as an error of the test. The tests that change the
# state of an account do it as the owner of the tables, the way a setup does.

FUTURE = datetime(2099, 1, 1)
PERMISSION = "organization-provisioning"


class LifecycleEnv:
    # The owner cursor, and one new connection per call for a capability.
    # Every call is one transaction that is committed when the repository
    # returns, and rolled back when it raises.

    def __init__(self, cursor, create_role):
        self.cursor = cursor
        self.create_role = create_role
        self.connectors = {}

    def connector(self, capability):
        if capability not in self.connectors:
            role, connect_as_role = self.create_role(capability)
            self.connectors[capability] = connect_as_role

        return self.connectors[capability]

    def call(self, capability, function, *arguments):
        connection = self.connector(capability)()

        try:
            with connection.cursor() as role_cursor:
                result = function(role_cursor, *arguments)

            connection.commit()
            return result

        finally:
            connection.close()


@pytest.fixture
def env(migrated_cursor, runtime_roles):
    owner, create_role = runtime_roles
    return LifecycleEnv(migrated_cursor, create_role)


@pytest.fixture
def app_env(app_database):
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))
    return cursor, connect_as_app


def call_as_app(connect_as_app, function, *arguments):
    connection = connect_as_app()

    try:
        with connection.cursor() as app_cursor:
            result = function(app_cursor, *arguments)

        connection.commit()
        return result

    finally:
        connection.close()


def run_in_parallel(env, capability, function, argument_sets):
    # One connection and one thread per argument set. The barrier makes every
    # statement start at the same moment. Returns the results and the errors.
    connect_as_role = env.connector(capability)
    count = len(argument_sets)
    barrier = threading.Barrier(count, timeout=10)
    results = [None] * count
    errors = [None] * count

    def run(index):
        connection = connect_as_role()

        try:
            barrier.wait()

            with connection.cursor() as role_cursor:
                results[index] = function(role_cursor, *argument_sets[index])

            connection.commit()

        except Exception as error:
            errors[index] = error

        finally:
            connection.close()

    threads = []

    for index in range(count):
        thread = threading.Thread(target=run, args=(index,))
        threads.append(thread)
        thread.start()

    for thread in threads:
        thread.join(timeout=30)

    return results, errors


# Data of the owner of the test database


def scalar(cursor, query, parameters=()):
    cursor.execute(query, parameters)
    return cursor.fetchone()[0]


def rows(cursor, query, parameters=()):
    cursor.execute(query, parameters)
    return cursor.fetchall()


def new_organization(cursor, name="Repository organization", admin_email="repository.admin@example.com"):
    organization_id = insert_organization(cursor, name)
    admin_id = insert_user(cursor, admin_email, "admin")
    insert_membership(cursor, organization_id, admin_id, "admin")
    return organization_id, admin_id


def insert_unfenced_user(cursor, email="unfenced.user@example.com"):
    cursor.execute(
        "INSERT INTO users (email, display_name) VALUES (%s, 'No fence') RETURNING id",
        (email,),
    )
    return cursor.fetchone()[0]


def fence_of(cursor, user_id):
    return scalar(
        cursor, "SELECT fence_version FROM account_fences WHERE user_id = %s", (user_id,)
    )


def guard_version(cursor):
    return scalar(cursor, "SELECT guard_version FROM platform_guard WHERE id = 1")


def expire(cursor, table, row_id):
    # Moves a row of the lifecycle into the past. The table name is a constant
    # of the tests, and it is quoted as an identifier.
    cursor.execute(
        sql.SQL(
            "UPDATE {} SET issued_at = issued_at - interval '10 days', "
            "expires_at = expires_at - interval '10 days' WHERE id = %s"
        ).format(sql.Identifier(table)),
        (row_id,),
    )


def expire_session(cursor, session_id):
    # The expiry of a session must stay after its creation (chk_sessions_expiry),
    # so both times move: the session was created two days ago and ended one
    # day ago. Both new values are calculated from the old creation time.
    cursor.execute(
        "UPDATE sessions SET created_at = created_at - interval '2 days', "
        "expires_at = created_at - interval '1 day' WHERE id = %s",
        (session_id,),
    )


def revoke_invitation(cursor, invitation_id, reason="revoked"):
    cursor.execute(
        "INSERT INTO invitation_revocations (invitation_id, reason) VALUES (%s, %s)",
        (invitation_id, reason),
    )


def activate_user_row(cursor, user_id):
    cursor.execute(
        "UPDATE users SET lifecycle_state = 'active', is_active = TRUE WHERE id = %s",
        (user_id,),
    )


def demote_member(cursor, organization_id, user_id):
    cursor.execute(
        "UPDATE organization_memberships SET role = 'worker' "
        "WHERE organization_id = %s AND user_id = %s",
        (organization_id, user_id),
    )


def end_membership(cursor, organization_id, user_id):
    cursor.execute(
        "UPDATE organization_memberships SET is_active = FALSE "
        "WHERE organization_id = %s AND user_id = %s",
        (organization_id, user_id),
    )


def change_inviter(cursor, case, organization_id, inviter_id):
    # What makes an open member invitation unusable besides its own state: the
    # inviter is demoted, removed from the organization or deactivated.
    if case == "inviter_demoted":
        demote_member(cursor, organization_id, inviter_id)
    elif case == "inviter_removed":
        end_membership(cursor, organization_id, inviter_id)
    else:
        deactivate_user_row(cursor, inviter_id)


INVITER_CASES = ["inviter_demoted", "inviter_removed", "inviter_deactivated"]


# The definer functions of the activation boundary (v024, design section 20)
# take the RAW token as a bind parameter and compute its digest in the
# database. The tests make tokens the way the service does: the text token of
# carelog.security.tokens, its 32 raw bytes, and its digest for one purpose.
VERIFIER = "$argon2id$v=19$m=65536,t=3,p=4$test-only-salt$test-only-hash"
DISPLAY_NAME = "Invited Person"
PROCESS_LIFETIME = 3600


def new_token(purpose):
    # Returns (text token, raw token bytes, digest of the purpose)
    token = generate_token()
    return token, decode_token(token), hash_token(token, purpose=purpose)


def redemption_setup(cursor, email="invited.person@example.com", kind="member"):
    # An open invitation of an email address and its raw token. Since section
    # 20 the redemption itself creates the pending identity, so none exists.
    token_text, token, digest = new_token("invitation")

    if kind == "member":
        organization_id, admin_id = new_organization(cursor)
        invitation_id, digest = insert_invitation(
            cursor, "member", organization_id, email, "worker", admin_id, token_digest=digest
        )
    else:
        organization_id = None
        admin_id = None
        invitation_id, digest = insert_invitation(
            cursor,
            kind="bootstrap",
            email=email,
            operator_reference="bootstrap-operator",
            token_digest=digest,
        )

    return {
        "organization_id": organization_id,
        "admin_id": admin_id,
        "invitation_id": invitation_id,
        "email": email,
        "token_text": token_text,
        "token": token,
        "digest": digest,
    }


def redeem_arguments(setup, process_digest):
    # The arguments of call_redeem_invitation, as a list a test may change
    return [setup["token"], DISPLAY_NAME, VERIFIER, process_digest, PROCESS_LIFETIME]


def activation_setup(env, email="invited.person@example.com", kind="member"):
    # A redeemed invitation: the pending identity, its credential and its
    # generation, and the open activation process. Everything is written by
    # redeem_invitation as the activation account.
    setup = redemption_setup(env.cursor, email, kind)
    process_text, process_token, process_digest = new_token("activation")

    activation_id = env.call(
        LEGACY_ACTIVATION, call_redeem_invitation, *redeem_arguments(setup, process_digest)
    )
    assert activation_id is not None

    found = rows(
        env.cursor,
        "SELECT user_id, credential_id, credential_version FROM account_activations "
        "WHERE id = %s",
        (activation_id,),
    )
    setup["activation_id"] = activation_id
    setup["process_text"] = process_text
    setup["process_token"] = process_token
    setup["process_digest"] = process_digest
    setup["user_id"] = found[0][0]
    setup["credential_id"] = found[0][1]
    setup["credential_version"] = found[0][2]
    return setup


def insert_pending_authenticator(cursor, user_id):
    # An enrolled TOTP authenticator that is not activated yet. The envelope
    # bytes are placeholders: no test of the lifecycle opens a seed.
    created_at = utc_now()
    cursor.execute(
        "INSERT INTO mfa_authenticators (user_id, kind, aad_version, dek_id, "
        "provider_id, kek_id, kek_version, wrapped_key, payload, created_at, "
        "enrollment_expires_at) VALUES (%s, 'totp', 1, %s, 'test', 'test', 1, "
        "%s, %s, %s, %s) RETURNING id",
        (
            user_id,
            b"\x02" * 16,
            b"\x03" * 8,
            b"\x04" * 8,
            created_at,
            created_at + timedelta(days=1),
        ),
    )
    return cursor.fetchone()[0]


def current_step(cursor):
    # The TOTP time step (30 seconds) of the database clock
    return scalar(cursor, "SELECT floor(extract(epoch FROM CURRENT_TIMESTAMP) / 30)::bigint")


def wait_for_step_margin(cursor, seconds, timeout_seconds=40):
    # Polls the database clock until at least `seconds` of the current 30
    # second TOTP step are left, so that a step computed now is still the step
    # of the clock when a definer call (which reads the clock afresh) runs. The
    # time limit fails the test instead of hanging.
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        left = scalar(cursor, "SELECT 30 - mod(extract(epoch FROM clock_timestamp()), 30)")
        if left >= seconds:
            return
        time.sleep(0.05)
    pytest.fail("The TOTP step did not leave a safe margin")


def completion_setup(env, **options):
    # A redeemed invitation and what its completion needs: a pending
    # authenticator of the identity, the current recovery digest key
    # (material version 1) and the digests of a new set of recovery codes.
    setup = activation_setup(env, **options)
    setup["authenticator_id"] = insert_pending_authenticator(env.cursor, setup["user_id"])

    if scalar(env.cursor, "SELECT COUNT(*) FROM recovery_digest_keys") == 0:
        insert_recovery_digest_key_row(env.cursor)

    code_digests = []
    for index in range(3):
        code_digests.append(token_bytes(32))
    setup["code_digests"] = code_digests
    return setup


def completion_arguments(env, setup):
    # The arguments of call_complete_account_activation, as a list a test may
    # change: the raw process token, the authenticator, the step of the
    # verified code, the material version of the digester and the digests
    return [
        setup["process_token"],
        setup["authenticator_id"],
        current_step(env.cursor),
        1,
        setup["code_digests"],
    ]


def complete(env, setup):
    return env.call(
        LEGACY_ACTIVATION, call_complete_account_activation, *completion_arguments(env, setup)
    )


def insert_inert_pending_row(cursor, email, display_name, role):
    # A historical inert row: the activation account of an older installation
    # could insert the three columns of a users row. Since SEC-V1-04D-R1B it
    # cannot (42501), so the owner cursor stands in for that installation.
    cursor.execute(
        "INSERT INTO users (email, display_name, role) VALUES (%s, %s, %s)",
        (email, display_name, role),
    )
    return None


def user_id_of(cursor, email):
    return scalar(cursor, "SELECT id FROM users WHERE lower(email) = lower(%s)", (email,))


def started_reset(env, email="reset.user@example.com"):
    identity = insert_active_identity(env.cursor, email)
    digest = token_bytes(32)
    reset_id = env.call("recovery", insert_password_reset, identity["user_id"], digest, 3600, 3)
    assert reset_id is not None
    identity["reset_id"] = reset_id
    identity["digest"] = digest
    return identity


def started_proof(env, email="proof.user@example.com", purpose="password-change"):
    identity = insert_active_identity(env.cursor, email, with_authenticator=False)
    session_id = insert_session(
        env.cursor, identity["user_id"], token_bytes(32), 1, "aal2", FUTURE
    )
    digest = token_bytes(32)
    proof_id = env.call(
        "auth",
        insert_step_up_proof,
        identity["user_id"],
        session_id,
        purpose,
        digest,
        identity["credential_id"],
        identity["credential_version"],
        300,
        3,
    )
    assert proof_id is not None
    identity["session_id"] = session_id
    identity["proof_id"] = proof_id
    identity["digest"] = digest
    identity["purpose"] = purpose
    return identity


# 1. FENCES

# Contract change (SEC-V1-04 section 20): "activation" bumps no fence any
# more; only its definer functions do, as their owner.
ACCOUNT_FENCE_CAPABILITIES = ("recovery", "operator", "auth_state", "credential")


@pytest.mark.parametrize("capability", ACCOUNT_FENCE_CAPABILITIES)
def test_bump_account_fence_counts_up(env, capability):
    user_id = insert_user(env.cursor, "fence.user@example.com")

    assert env.call(capability, bump_account_fence, user_id) is True
    assert env.call(capability, bump_account_fence, user_id) is True

    assert fence_of(env.cursor, user_id) == 2


@pytest.mark.parametrize("capability", ACCOUNT_FENCE_CAPABILITIES)
def test_bump_account_fence_fails_closed_without_a_row(env, capability):
    unfenced_id = insert_unfenced_user(env.cursor)

    assert env.call(capability, bump_account_fence, unfenced_id) is False
    assert env.call(capability, bump_account_fence, 999999) is False


@pytest.mark.parametrize("capability", ACCOUNT_FENCE_CAPABILITIES)
def test_bump_security_fences_writes_the_account_and_every_membership_fence(env, capability):
    first_organization_id, admin_id = new_organization(env.cursor)
    second_organization_id = insert_organization(env.cursor, "Second repository organization")
    user_id = insert_user(env.cursor, "member.user@example.com")
    insert_membership(env.cursor, first_organization_id, user_id)
    insert_membership(env.cursor, second_organization_id, user_id)
    query = (
        "SELECT organization_id, fence_version FROM organization_memberships "
        "WHERE user_id = %s ORDER BY organization_id"
    )
    before = rows(env.cursor, query, (user_id,))

    assert env.call(capability, bump_security_fences, user_id) is True

    after = rows(env.cursor, query, (user_id,))
    assert len(after) == 2
    for index in range(2):
        assert after[index][1] == before[index][1] + 1
    assert fence_of(env.cursor, user_id) == 1


def test_bump_security_fences_changes_nothing_without_an_account_fence(env):
    organization_id, admin_id = new_organization(env.cursor)
    unfenced_id = insert_unfenced_user(env.cursor)
    insert_membership(env.cursor, organization_id, unfenced_id)
    query = "SELECT fence_version FROM organization_memberships WHERE user_id = %s"
    before = rows(env.cursor, query, (unfenced_id,))

    assert env.call("recovery", bump_security_fences, unfenced_id) is False

    assert rows(env.cursor, query, (unfenced_id,)) == before


# 2. THE REDEMPTION OF AN INVITATION (DEFINER FUNCTION)
#
# Since SEC-V1-04 section 20 the activation account calls
# carelog_definer.redeem_invitation with the raw invitation token. The
# function creates or restarts the pending identity, consumes the invitation,
# stores the credential, appends the generation and starts the activation
# process, all in one statement. (Contract change: insert_pending_user,
# consume_invitation_redemption and insert_account_activation, and the
# direct writes behind them, were removed.)


def redemption_counts(cursor):
    # The number of rows of every table that a redemption writes
    counts = []
    for table in (
        "users",
        "account_fences",
        "account_auth_state",
        "password_credentials",
        "invitation_consumptions",
        "account_activations",
    ):
        counts.append(scalar(cursor, sql.SQL("SELECT COUNT(*) FROM {}").format(sql.Identifier(table))))
    return counts


def test_redeem_creates_the_identity_and_binds_the_process_to_its_state(env):
    setup = redemption_setup(env.cursor, "New.Person@Example.com")
    process_text, process_token, process_digest = new_token("activation")

    # The database clock around the call (clock_timestamp(), never the frozen
    # transaction clock): the decision of the call lies between the two
    clock_before = scalar(env.cursor, "SELECT clock_timestamp() AT TIME ZONE 'UTC'")
    activation_id = env.call(
        LEGACY_ACTIVATION, call_redeem_invitation, *redeem_arguments(setup, process_digest)
    )
    clock_after = scalar(env.cursor, "SELECT clock_timestamp() AT TIME ZONE 'UTC'")

    user_id = user_id_of(env.cursor, "new.person@example.com")
    # The address of the invitation (its key), never a spelling of the caller
    assert rows(
        env.cursor,
        "SELECT email, display_name, role, is_active, lifecycle_state FROM users WHERE id = %s",
        (user_id,),
    ) == [("new.person@example.com", DISPLAY_NAME, "worker", False, "pending")]
    assert fence_of(env.cursor, user_id) == 0
    assert rows(
        env.cursor,
        "SELECT auth_generation FROM account_auth_state WHERE user_id = %s",
        (user_id,),
    ) == [(1,)]
    credential = rows(
        env.cursor,
        "SELECT id, version, verifier, verifier_format FROM password_credentials "
        "WHERE user_id = %s",
        (user_id,),
    )
    assert credential[0][2:] == (VERIFIER, "argon2id")
    assert rows(
        env.cursor, "SELECT invitation_id, user_id, mode FROM invitation_consumptions"
    ) == [(setup["invitation_id"], user_id, "redemption")]
    assert rows(
        env.cursor,
        "SELECT user_id, invitation_id, process_digest, auth_generation, credential_id, "
        "credential_version FROM account_activations WHERE id = %s",
        (activation_id,),
    ) == [
        (
            user_id,
            setup["invitation_id"],
            process_digest,
            1,
            credential[0][0],
            credential[0][1],
        )
    ]
    # The lifetime starts at the decision (the fresh clock): the start of the
    # lifetime lies between the clock before and the clock after the call.
    # issued_at keeps its column default, the transaction clock (an audit
    # value only, never compared by a decision).
    expires_at = scalar(
        env.cursor, "SELECT expires_at FROM account_activations WHERE id = %s", (activation_id,)
    )
    lifetime_start = expires_at - timedelta(seconds=PROCESS_LIFETIME)
    assert clock_before <= lifetime_start
    assert lifetime_start <= clock_after


def test_redemption_consumes_the_invitation_once(env):
    setup = redemption_setup(env.cursor)

    first = env.call(
        LEGACY_ACTIVATION, call_redeem_invitation, *redeem_arguments(setup, new_token("activation")[2])
    )
    counts = redemption_counts(env.cursor)
    second = env.call(
        LEGACY_ACTIVATION, call_redeem_invitation, *redeem_arguments(setup, new_token("activation")[2])
    )

    assert first is not None
    assert second is None
    assert redemption_counts(env.cursor) == counts
    assert scalar(env.cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 1


def test_redemption_of_a_bootstrap_invitation_needs_no_organization(env):
    setup = redemption_setup(env.cursor, "first.platform.user@example.com", kind="bootstrap")

    redeemed = env.call(
        LEGACY_ACTIVATION, call_redeem_invitation, *redeem_arguments(setup, new_token("activation")[2])
    )

    assert redeemed is not None
    assert rows(env.cursor, "SELECT invitation_id, mode FROM invitation_consumptions") == [
        (setup["invitation_id"], "redemption")
    ]


@pytest.mark.parametrize("kind", ["member", "bootstrap"])
def test_a_redemption_of_either_kind_writes_the_platform_guard_once(env, kind):
    # SEC-V1-04D-R1 (F-04D-1, F-04D-2): the platform guard is the first lock
    # of every redemption, so a quarantine or an operator deactivation and a
    # redemption run one after the other, whatever the kind.
    setup = redemption_setup(env.cursor, kind=kind)
    before = guard_version(env.cursor)

    redeemed = env.call(
        LEGACY_ACTIVATION, call_redeem_invitation, *redeem_arguments(setup, new_token("activation")[2])
    )

    assert redeemed is not None
    assert guard_version(env.cursor) == before + 1


@pytest.mark.parametrize(
    "case",
    [
        "unknown_token",
        "token_of_another_purpose",
        "expired",
        "revoked",
        "organization_inactive",
        "identity_active",
        "identity_deactivated",
        "pending_identity_with_an_active_factor",
        "short_token",
        "short_process_digest",
        "no_lifetime",
        "lifetime_too_long",
        "verifier_not_argon2id",
        "verifier_too_long",
        "blank_display_name",
        "missing_verifier",
    ]
    + INVITER_CASES,
)
def test_redemption_is_refused_and_writes_nothing(env, case):
    setup = redemption_setup(env.cursor)
    arguments = redeem_arguments(setup, new_token("activation")[2])

    if case == "unknown_token":
        arguments[0] = token_bytes(32)
    elif case == "token_of_another_purpose":
        # The stored digest is of the same token, for the activation purpose
        env.cursor.execute(
            "UPDATE invitations SET token_digest = %s WHERE id = %s",
            (hash_token(setup["token_text"], purpose="activation"), setup["invitation_id"]),
        )
    elif case == "expired":
        expire(env.cursor, "invitations", setup["invitation_id"])
    elif case == "revoked":
        revoke_invitation(env.cursor, setup["invitation_id"])
    elif case == "organization_inactive":
        env.cursor.execute(
            "UPDATE organizations SET is_active = FALSE WHERE id = %s",
            (setup["organization_id"],),
        )
    elif case == "identity_active":
        insert_user(env.cursor, setup["email"])
    elif case == "identity_deactivated":
        insert_user(env.cursor, setup["email"], "worker", False)
    elif case == "pending_identity_with_an_active_factor":
        pending_id = insert_pending_identity(env.cursor, setup["email"])
        insert_active_authenticator(env.cursor, pending_id)
    elif case == "short_token":
        arguments[0] = setup["token"][:31]
    elif case == "short_process_digest":
        arguments[3] = arguments[3][:31]
    elif case == "no_lifetime":
        arguments[4] = 0
    elif case == "lifetime_too_long":
        arguments[4] = 7201
    elif case == "verifier_not_argon2id":
        arguments[2] = "$2b$12$not-an-argon2id-verifier"
    elif case == "verifier_too_long":
        arguments[2] = "$argon2id$" + "a" * 600
    elif case == "blank_display_name":
        arguments[1] = "   "
    elif case == "missing_verifier":
        arguments[2] = None
    else:
        change_inviter(env.cursor, case, setup["organization_id"], setup["admin_id"])
    counts = redemption_counts(env.cursor)

    assert env.call(LEGACY_ACTIVATION, call_redeem_invitation, *arguments) is None

    assert redemption_counts(env.cursor) == counts
    assert scalar(env.cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 0


def test_a_new_invitation_restarts_a_pending_identity(env):
    first = activation_setup(env)
    token_text, token, digest = new_token("invitation")
    second_invitation_id, digest = insert_invitation(
        env.cursor,
        "member",
        first["organization_id"],
        "invited.person@example.com",
        "worker",
        first["admin_id"],
        token_digest=digest,
    )
    users = scalar(env.cursor, "SELECT COUNT(*) FROM users")
    process_text, process_token, process_digest = new_token("activation")

    activation_id = env.call(
        LEGACY_ACTIVATION,
        call_redeem_invitation,
        token,
        "Renamed Person",
        VERIFIER,
        process_digest,
        PROCESS_LIFETIME,
    )

    assert activation_id is not None
    assert activation_id != first["activation_id"]
    assert scalar(env.cursor, "SELECT COUNT(*) FROM users") == users
    assert rows(
        env.cursor,
        "SELECT user_id, invitation_id, auth_generation, credential_id, credential_version "
        "FROM account_activations WHERE id = %s",
        (activation_id,),
    ) == [
        (
            first["user_id"],
            second_invitation_id,
            2,
            first["credential_id"],
            first["credential_version"] + 1,
        )
    ]
    assert rows(
        env.cursor,
        "SELECT display_name, lifecycle_state FROM users WHERE id = %s",
        (first["user_id"],),
    ) == [("Renamed Person", "pending")]
    # The first process belongs to an older generation: it is not open any more
    first_process = env.call(LEGACY_ACTIVATION, select_account_activation, first["process_digest"])
    assert first_process["is_open"] is False


def test_an_inert_pending_row_is_adopted_and_reset_by_the_redemption(env):
    # An inert row of an older installation (see insert_inert_pending_row):
    # three columns only, inactive and pending, without a fence, a generation
    # or a credential, and never evidence. A redemption with the token of the
    # address adopts it and resets every field that the INSERT chose.
    setup = redemption_setup(env.cursor)
    insert_inert_pending_row(env.cursor, "Invited.Person@Example.com", "Squatter", "admin")
    squatted_id = user_id_of(env.cursor, "invited.person@example.com")
    assert rows(
        env.cursor, "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (squatted_id,)
    ) == [(False, "pending")]
    assert scalar(
        env.cursor, "SELECT COUNT(*) FROM account_fences WHERE user_id = %s", (squatted_id,)
    ) == 0
    users = scalar(env.cursor, "SELECT COUNT(*) FROM users")

    activation_id = env.call(
        LEGACY_ACTIVATION, call_redeem_invitation, *redeem_arguments(setup, new_token("activation")[2])
    )

    assert activation_id is not None
    assert scalar(env.cursor, "SELECT COUNT(*) FROM users") == users
    assert rows(
        env.cursor,
        "SELECT email, display_name, role, is_active, lifecycle_state FROM users WHERE id = %s",
        (squatted_id,),
    ) == [("invited.person@example.com", DISPLAY_NAME, "worker", False, "pending")]
    # Adopted inside the decision statement (SEC-V1-04D-R2): a fence at its
    # initial version (the statement that bumps an existing fence runs before
    # the decision, so it never saw this one) and generation 1, then the
    # redemption appended generation 2 for its process
    assert fence_of(env.cursor, squatted_id) == 0
    assert rows(
        env.cursor,
        "SELECT user_id, auth_generation FROM account_activations WHERE id = %s",
        (activation_id,),
    ) == [(squatted_id, 2)]


def test_a_bootstrap_redemption_also_adopts_an_inert_pending_row(env):
    # The adoption has the conditions of the decision for both kinds (F-04B,
    # SEC-V1-04B). A bootstrap invitation has no organization and no inviter,
    # and its redemption still adopts the inert row of its address.
    setup = redemption_setup(env.cursor, "first.platform.user@example.com", kind="bootstrap")
    insert_inert_pending_row(env.cursor, "First.Platform.User@Example.com", "Squatter", "admin")
    squatted_id = user_id_of(env.cursor, "first.platform.user@example.com")
    users = scalar(env.cursor, "SELECT COUNT(*) FROM users")

    activation_id = env.call(
        LEGACY_ACTIVATION, call_redeem_invitation, *redeem_arguments(setup, new_token("activation")[2])
    )

    assert activation_id is not None
    assert scalar(env.cursor, "SELECT COUNT(*) FROM users") == users
    # Adopted inside the decision statement: the fence has its initial version
    assert fence_of(env.cursor, squatted_id) == 0
    assert rows(
        env.cursor,
        "SELECT auth_generation FROM account_auth_state WHERE user_id = %s ORDER BY auth_generation",
        (squatted_id,),
    ) == [(1,), (2,)]
    assert rows(
        env.cursor,
        "SELECT user_id, auth_generation FROM account_activations WHERE id = %s",
        (activation_id,),
    ) == [(squatted_id, 2)]
    assert rows(env.cursor, "SELECT invitation_id, user_id, mode FROM invitation_consumptions") == [
        (setup["invitation_id"], squatted_id, "redemption")
    ]


@pytest.mark.parametrize(
    "case",
    [
        "organization_inactive",
        "short_process_digest",
        "verifier_not_argon2id",
        "verifier_too_long",
        "blank_display_name",
        "bootstrap_expired",
    ]
    + INVITER_CASES,
)
def test_a_refused_redemption_adopts_no_inert_pending_row(env, case):
    # F-04B (SEC-V1-04B): a refused call writes no fence and no generation for
    # an inert row. tests/test_redemption_adoption_attacks.py covers an expired
    # or revoked member invitation and a lifetime out of bounds; these are the
    # other refusals whose token reaches the row.
    kind = "member"
    if case == "bootstrap_expired":
        kind = "bootstrap"
    setup = redemption_setup(env.cursor, kind=kind)
    insert_inert_pending_row(env.cursor, "Invited.Person@Example.com", "Squatter", "admin")
    inert_id = user_id_of(env.cursor, "invited.person@example.com")
    arguments = redeem_arguments(setup, new_token("activation")[2])

    if case == "organization_inactive":
        env.cursor.execute(
            "UPDATE organizations SET is_active = FALSE WHERE id = %s",
            (setup["organization_id"],),
        )
    elif case == "short_process_digest":
        arguments[3] = arguments[3][:31]
    elif case == "verifier_not_argon2id":
        arguments[2] = "$2b$12$not-an-argon2id-verifier"
    elif case == "verifier_too_long":
        arguments[2] = "$argon2id$" + "a" * 600
    elif case == "blank_display_name":
        arguments[1] = "   "
    elif case == "bootstrap_expired":
        expire(env.cursor, "invitations", setup["invitation_id"])
    else:
        change_inviter(env.cursor, case, setup["organization_id"], setup["admin_id"])
    counts = redemption_counts(env.cursor)

    assert env.call(LEGACY_ACTIVATION, call_redeem_invitation, *arguments) is None

    assert redemption_counts(env.cursor) == counts
    assert scalar(
        env.cursor, "SELECT COUNT(*) FROM account_fences WHERE user_id = %s", (inert_id,)
    ) == 0
    assert scalar(
        env.cursor, "SELECT COUNT(*) FROM account_auth_state WHERE user_id = %s", (inert_id,)
    ) == 0


def test_an_inert_pending_row_alone_activates_nothing(env):
    organization_id, admin_id = new_organization(env.cursor)
    insert_inert_pending_row(env.cursor, "inert.person@example.com", "Inert", "worker")
    inert_id = user_id_of(env.cursor, "inert.person@example.com")
    authenticator_id = insert_pending_authenticator(env.cursor, inert_id)
    insert_recovery_digest_key_row(env.cursor)
    owner_id = insert_user(env.cursor, "session.owner@example.com")
    owner_digest = token_bytes(32)
    insert_session(env.cursor, owner_id, owner_digest, 1, "aal2", FUTURE)

    completed = env.call(
        LEGACY_ACTIVATION,
        call_complete_account_activation,
        token_bytes(32),
        authenticator_id,
        current_step(env.cursor),
        1,
        [token_bytes(32)],
    )
    accepted = env.call(
        LEGACY_ACTIVATION, call_accept_invitation, token_bytes(32), inert_id, owner_digest
    )

    assert completed is None
    assert accepted is None
    assert rows(
        env.cursor, "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (inert_id,)
    ) == [(False, "pending")]
    assert scalar(env.cursor, "SELECT COUNT(*) FROM mfa_authenticator_activations") == 0
    assert scalar(
        env.cursor,
        "SELECT COUNT(*) FROM organization_memberships WHERE user_id = %s",
        (inert_id,),
    ) == 0


def test_two_concurrent_redemptions_consume_the_invitation_once(env):
    setup = redemption_setup(env.cursor)
    first_arguments = redeem_arguments(setup, new_token("activation")[2])
    second_arguments = redeem_arguments(setup, new_token("activation")[2])

    results, errors = run_in_parallel(
        env, LEGACY_ACTIVATION, call_redeem_invitation, [first_arguments, second_arguments]
    )

    assert errors == [None, None]
    redeemed = []
    for result in results:
        if result is not None:
            redeemed.append(result)
    assert len(redeemed) == 1
    assert scalar(env.cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 1
    assert scalar(env.cursor, "SELECT COUNT(*) FROM account_activations") == 1
    assert scalar(
        env.cursor,
        "SELECT COUNT(*) FROM users WHERE lower(email) = 'invited.person@example.com'",
    ) == 1


@pytest.mark.parametrize("capability", (LEGACY_ACTIVATION, "operator"))
def test_select_user_by_email_key_returns_only_the_id_and_the_state(env, capability):
    user_id = insert_user(env.cursor, "Found.Person@Example.com")

    found = env.call(capability, select_user_by_email_key, "found.person@example.com")

    assert found == {"id": user_id, "lifecycle_state": "active"}
    assert env.call(capability, select_user_by_email_key, "nobody@example.com") is None


def test_select_invitation_by_digest_never_returns_the_digest(env):
    setup = redemption_setup(env.cursor)

    found = env.call(LEGACY_ACTIVATION, select_invitation_by_digest, setup["digest"])

    assert found["id"] == setup["invitation_id"]
    assert found["kind"] == "member"
    assert found["organization_id"] == setup["organization_id"]
    assert found["email_key"] == "invited.person@example.com"
    assert found["role"] == "worker"
    assert found["is_open"] is True
    assert "token_digest" not in found
    assert env.call(LEGACY_ACTIVATION, select_invitation_by_digest, token_bytes(32)) is None

    env.call(
        LEGACY_ACTIVATION, call_redeem_invitation, *redeem_arguments(setup, new_token("activation")[2])
    )
    consumed = env.call(LEGACY_ACTIVATION, select_invitation_by_digest, setup["digest"])
    assert consumed["is_open"] is False


@pytest.mark.parametrize("case", INVITER_CASES)
def test_an_invitation_is_not_open_when_its_inviter_can_no_longer_invite(env, case):
    setup = redemption_setup(env.cursor)
    assert env.call(LEGACY_ACTIVATION, select_invitation_by_digest, setup["digest"])["is_open"] is True

    change_inviter(env.cursor, case, setup["organization_id"], setup["admin_id"])

    found = env.call(LEGACY_ACTIVATION, select_invitation_by_digest, setup["digest"])
    assert found["is_open"] is False
    assert scalar(env.cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 0


def test_a_bootstrap_invitation_has_no_inviter_and_stays_open(env):
    setup = redemption_setup(env.cursor, "first.platform.user@example.com", kind="bootstrap")

    found = env.call(LEGACY_ACTIVATION, select_invitation_by_digest, setup["digest"])

    assert found["is_open"] is True


def test_another_admin_keeps_the_invitation_of_a_demoted_inviter_unusable(env):
    # The offer belongs to its inviter: a second admin does not make it usable.
    setup = redemption_setup(env.cursor)
    other_admin_id = insert_user(env.cursor, "second.admin@example.com", "admin")
    insert_membership(env.cursor, setup["organization_id"], other_admin_id, "admin")
    demote_member(env.cursor, setup["organization_id"], setup["admin_id"])

    result = env.call(
        LEGACY_ACTIVATION, call_redeem_invitation, *redeem_arguments(setup, new_token("activation")[2])
    )

    assert result is None
    assert scalar(env.cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 0


# 3. THE ACCEPTANCE OF AN INVITATION BY AN EXISTING ACCOUNT (DEFINER FUNCTION)
#
# carelog_definer.accept_invitation consumes the invitation for the session
# identity and inserts or reactivates the membership in one statement.
# (Contract change: consume_invitation_acceptance and the membership writes
# of the activation account were removed.)


def acceptance_setup(cursor, email="member.person@example.com"):
    organization_id, admin_id = new_organization(cursor)
    token_text, token, digest = new_token("invitation")
    invitation_id, digest = insert_invitation(
        cursor, "member", organization_id, email, "worker", admin_id, token_digest=digest
    )
    identity = insert_active_identity(cursor, email, with_authenticator=False)
    session_digest = token_bytes(32)
    session_id = insert_session(cursor, identity["user_id"], session_digest, 1, "aal2", FUTURE)

    return {
        "organization_id": organization_id,
        "admin_id": admin_id,
        "invitation_id": invitation_id,
        "token_text": token_text,
        "token": token,
        "digest": digest,
        "user_id": identity["user_id"],
        "session_id": session_id,
        "session_digest": session_digest,
    }


def membership_of(cursor, organization_id, user_id):
    return rows(
        cursor,
        "SELECT role, is_active, fence_version FROM organization_memberships "
        "WHERE organization_id = %s AND user_id = %s",
        (organization_id, user_id),
    )


def test_acceptance_consumes_the_invitation_once_and_adds_the_membership(env):
    setup = acceptance_setup(env.cursor)
    arguments = (setup["token"], setup["user_id"], setup["session_digest"])

    first = env.call(LEGACY_ACTIVATION, call_accept_invitation, *arguments)
    second = env.call(LEGACY_ACTIVATION, call_accept_invitation, *arguments)

    assert first == setup["organization_id"]
    assert second is None
    assert rows(
        env.cursor, "SELECT invitation_id, user_id, mode FROM invitation_consumptions"
    ) == [(setup["invitation_id"], setup["user_id"], "acceptance")]
    assert membership_of(env.cursor, setup["organization_id"], setup["user_id"])[0][:2] == (
        "worker",
        True,
    )


def test_acceptance_reactivates_an_ended_membership_with_the_invited_role(env):
    setup = acceptance_setup(env.cursor)
    insert_membership(env.cursor, setup["organization_id"], setup["user_id"], "admin", False)
    before = membership_of(env.cursor, setup["organization_id"], setup["user_id"])

    result = env.call(
        LEGACY_ACTIVATION,
        call_accept_invitation,
        setup["token"],
        setup["user_id"],
        setup["session_digest"],
    )

    assert result == setup["organization_id"]
    assert membership_of(env.cursor, setup["organization_id"], setup["user_id"]) == [
        ("worker", True, before[0][2] + 1)
    ]


def test_an_acceptance_writes_the_platform_guard_once(env):
    # SEC-V1-04D-R1 (F-04D-1, F-04D-2): the platform guard is the first lock
    # of an acceptance, so a quarantine or an operator deactivation and an
    # acceptance run one after the other.
    setup = acceptance_setup(env.cursor)
    before = guard_version(env.cursor)

    result = env.call(
        LEGACY_ACTIVATION,
        call_accept_invitation,
        setup["token"],
        setup["user_id"],
        setup["session_digest"],
    )

    assert result == setup["organization_id"]
    assert guard_version(env.cursor) == before + 1


@pytest.mark.parametrize(
    "case",
    [
        "unknown_token",
        "token_of_another_purpose",
        "expired",
        "revoked",
        "email_mismatch",
        "user_inactive",
        "organization_inactive",
        "already_an_active_member",
        "session_of_another_user",
        "session_revoked",
        "session_expired",
        "stale_generation",
        "short_token",
    ]
    + INVITER_CASES,
)
def test_acceptance_is_refused_and_writes_nothing(env, case):
    setup = acceptance_setup(env.cursor)
    token = setup["token"]
    session_id = setup["session_id"]
    session_digest = setup["session_digest"]

    if case == "unknown_token":
        token = token_bytes(32)
    elif case == "token_of_another_purpose":
        env.cursor.execute(
            "UPDATE invitations SET token_digest = %s WHERE id = %s",
            (hash_token(setup["token_text"], purpose="session"), setup["invitation_id"]),
        )
    elif case == "expired":
        expire(env.cursor, "invitations", setup["invitation_id"])
    elif case == "revoked":
        revoke_invitation(env.cursor, setup["invitation_id"])
    elif case == "email_mismatch":
        env.cursor.execute(
            "UPDATE users SET email = 'someone.else@example.com' WHERE id = %s",
            (setup["user_id"],),
        )
    elif case == "user_inactive":
        deactivate_user_row(env.cursor, setup["user_id"])
    elif case == "organization_inactive":
        env.cursor.execute(
            "UPDATE organizations SET is_active = FALSE WHERE id = %s",
            (setup["organization_id"],),
        )
    elif case == "already_an_active_member":
        # The role of an active membership is never changed by an acceptance
        insert_membership(env.cursor, setup["organization_id"], setup["user_id"], "admin")
    elif case == "session_of_another_user":
        other = insert_active_identity(env.cursor, "other.person@example.com", False)
        # A valid digest of another user's valid session proves nothing for
        # this user (SEC-V1-04F, F-03)
        session_digest = token_bytes(32)
        session_id = insert_session(
            env.cursor, other["user_id"], session_digest, 1, "aal2", FUTURE
        )
    elif case == "session_revoked":
        env.cursor.execute(
            "INSERT INTO session_revocations (session_id) VALUES (%s)", (session_id,)
        )
    elif case == "session_expired":
        expire_session(env.cursor, session_id)
    elif case == "stale_generation":
        assert advance_auth_generation(env.cursor, setup["user_id"], 1) == 2
    elif case == "short_token":
        token = setup["token"][:31]
    else:
        change_inviter(env.cursor, case, setup["organization_id"], setup["admin_id"])
    memberships = rows(
        env.cursor,
        "SELECT organization_id, user_id, role, is_active FROM organization_memberships "
        "ORDER BY organization_id, user_id",
    )

    result = env.call(
        LEGACY_ACTIVATION, call_accept_invitation, token, setup["user_id"], session_digest
    )

    assert result is None
    assert scalar(env.cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 0
    assert rows(
        env.cursor,
        "SELECT organization_id, user_id, role, is_active FROM organization_memberships "
        "ORDER BY organization_id, user_id",
    ) == memberships


def test_acceptance_refuses_a_bootstrap_invitation(env):
    identity = insert_active_identity(env.cursor, "boot.person@example.com", False)
    session_digest = token_bytes(32)
    insert_session(env.cursor, identity["user_id"], session_digest, 1, "aal2", FUTURE)
    token_text, token, digest = new_token("invitation")
    insert_invitation(
        env.cursor,
        kind="bootstrap",
        email="boot.person@example.com",
        operator_reference="op",
        token_digest=digest,
    )
    guard_before = guard_version(env.cursor)

    result = env.call(
        LEGACY_ACTIVATION, call_accept_invitation, token, identity["user_id"], session_digest
    )

    assert result is None
    assert scalar(env.cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 0
    # The guard is locked only for a member invitation (SEC-V1-04D-R1)
    assert guard_version(env.cursor) == guard_before


# 4. THE ACTIVATION PROCESS (DEFINER FUNCTION)
#
# carelog_definer.complete_account_activation checks the raw process token,
# the TOTP step, the authenticator and the recovery key version, and makes
# the identity active with its factor, recovery codes, membership or first
# platform permission and a new generation in one statement. (Contract
# change: consume_account_activation, activate_pending_user,
# insert_bootstrap_platform_permission and select_membership were removed.)


def activation_counts(cursor):
    # The number of rows of every table that a completion writes
    counts = []
    for table in (
        "account_activation_completions",
        "mfa_totp_steps",
        "mfa_authenticator_activations",
        "mfa_recovery_sets",
        "mfa_recovery_codes",
        "organization_memberships",
        "platform_permissions",
        "account_auth_state",
    ):
        counts.append(scalar(cursor, sql.SQL("SELECT COUNT(*) FROM {}").format(sql.Identifier(table))))
    return counts


def test_select_account_activation_tells_whether_the_process_is_open(env):
    setup = activation_setup(env)

    found = env.call(LEGACY_ACTIVATION, select_account_activation, setup["process_digest"])

    assert found["id"] == setup["activation_id"]
    assert found["user_id"] == setup["user_id"]
    assert found["invitation_id"] == setup["invitation_id"]
    assert found["kind"] == "member"
    assert found["organization_id"] == setup["organization_id"]
    assert found["role"] == "worker"
    assert found["is_open"] is True
    assert "process_digest" not in found
    assert env.call(LEGACY_ACTIVATION, select_account_activation, token_bytes(32)) is None

    assert advance_auth_generation(env.cursor, setup["user_id"], 1) == 2
    stale = env.call(LEGACY_ACTIVATION, select_account_activation, setup["process_digest"])
    assert stale["is_open"] is False


@pytest.mark.parametrize("case", INVITER_CASES)
def test_an_activation_process_is_not_open_when_its_inviter_can_no_longer_invite(env, case):
    setup = activation_setup(env)
    found = env.call(LEGACY_ACTIVATION, select_account_activation, setup["process_digest"])
    assert found["is_open"] is True

    change_inviter(env.cursor, case, setup["organization_id"], setup["admin_id"])

    stale = env.call(LEGACY_ACTIVATION, select_account_activation, setup["process_digest"])
    assert stale["is_open"] is False


def test_completing_an_activation_activates_the_identity_once(env):
    setup = completion_setup(env)
    arguments = completion_arguments(env, setup)

    first = env.call(LEGACY_ACTIVATION, call_complete_account_activation, *arguments)
    counts = activation_counts(env.cursor)
    second = env.call(LEGACY_ACTIVATION, call_complete_account_activation, *arguments)

    assert first == setup["user_id"]
    assert second is None
    assert activation_counts(env.cursor) == counts
    user_id = setup["user_id"]
    assert rows(
        env.cursor, "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (user_id,)
    ) == [(True, "active")]
    assert rows(env.cursor, "SELECT activation_id FROM account_activation_completions") == [
        (setup["activation_id"],)
    ]
    assert rows(env.cursor, "SELECT authenticator_id, time_step FROM mfa_totp_steps") == [
        (setup["authenticator_id"], arguments[2])
    ]
    assert rows(
        env.cursor, "SELECT authenticator_id, user_id, sequence FROM mfa_authenticator_activations"
    ) == [(setup["authenticator_id"], user_id, 1)]
    assert rows(
        env.cursor,
        "SELECT user_id, sequence, code_count, material_version FROM mfa_recovery_sets",
    ) == [(user_id, 1, 3, 1)]
    stored = rows(
        env.cursor,
        "SELECT code_digest FROM mfa_recovery_codes WHERE user_id = %s ORDER BY id",
        (user_id,),
    )
    stored_digests = []
    for row in stored:
        stored_digests.append(bytes(row[0]))
    assert sorted(stored_digests) == sorted(setup["code_digests"])
    assert membership_of(env.cursor, setup["organization_id"], user_id)[0][:2] == ("worker", True)
    assert scalar(env.cursor, "SELECT COUNT(*) FROM platform_permissions") == 0
    assert scalar(
        env.cursor,
        "SELECT MAX(auth_generation) FROM account_auth_state WHERE user_id = %s",
        (user_id,),
    ) == 2


def test_a_bootstrap_activation_grants_the_first_platform_permission(env):
    setup = completion_setup(env, email="first.platform.user@example.com", kind="bootstrap")

    completed = complete(env, setup)

    assert completed == setup["user_id"]
    assert rows(
        env.cursor,
        "SELECT user_id, permission, sequence, operator_reference FROM platform_permissions",
    ) == [(setup["user_id"], PERMISSION, 1, "bootstrap-operator")]
    assert scalar(
        env.cursor,
        "SELECT COUNT(*) FROM organization_memberships WHERE user_id = %s",
        (setup["user_id"],),
    ) == 0


def test_an_activation_reactivates_an_ended_membership_and_keeps_an_active_one(env):
    setup = completion_setup(env)
    second_organization_id = insert_organization(env.cursor, "Second repository organization")
    insert_membership(env.cursor, setup["organization_id"], setup["user_id"], "admin", False)
    insert_membership(env.cursor, second_organization_id, setup["user_id"], "admin")

    assert complete(env, setup) == setup["user_id"]

    # The invited role for the ended membership of the organization, and no
    # change of the role of an active membership elsewhere
    assert membership_of(env.cursor, setup["organization_id"], setup["user_id"])[0][:2] == (
        "worker",
        True,
    )
    assert membership_of(env.cursor, second_organization_id, setup["user_id"])[0][:2] == (
        "admin",
        True,
    )


@pytest.mark.parametrize(
    "case",
    [
        "unknown_token",
        "token_of_another_purpose",
        "expired",
        "stale_generation",
        "credential_changed",
        "user_not_pending",
        "user_deactivated",
        "email_mismatch",
        "invitation_revoked",
        "organization_inactive",
        "authenticator_of_another_identity",
        "authenticator_revoked",
        "enrollment_expired",
        "other_active_authenticator",
        "step_already_used",
        "step_too_old",
        "step_too_new",
        "stale_material_version",
        "no_code_digests",
        "too_many_code_digests",
        "short_token",
    ]
    + INVITER_CASES,
)
def test_completing_an_activation_is_refused_and_writes_nothing(env, case):
    setup = completion_setup(env)
    arguments = completion_arguments(env, setup)
    user_id = setup["user_id"]

    if case == "unknown_token":
        arguments[0] = token_bytes(32)
    elif case == "token_of_another_purpose":
        env.cursor.execute(
            "UPDATE account_activations SET process_digest = %s WHERE id = %s",
            (hash_token(setup["process_text"], purpose="invitation"), setup["activation_id"]),
        )
    elif case == "expired":
        expire(env.cursor, "account_activations", setup["activation_id"])
    elif case == "stale_generation":
        assert advance_auth_generation(env.cursor, user_id, 1) == 2
    elif case == "credential_changed":
        env.cursor.execute(
            "UPDATE password_credentials SET version = version + 1 WHERE id = %s",
            (setup["credential_id"],),
        )
    elif case == "user_not_pending":
        activate_user_row(env.cursor, user_id)
    elif case == "user_deactivated":
        deactivate_user_row(env.cursor, user_id)
    elif case == "email_mismatch":
        env.cursor.execute(
            "UPDATE users SET email = 'someone.else@example.com' WHERE id = %s", (user_id,)
        )
    elif case == "invitation_revoked":
        revoke_invitation(env.cursor, setup["invitation_id"])
    elif case == "organization_inactive":
        env.cursor.execute(
            "UPDATE organizations SET is_active = FALSE WHERE id = %s",
            (setup["organization_id"],),
        )
    elif case == "authenticator_of_another_identity":
        other_id = insert_pending_identity(env.cursor, "other.pending@example.com")
        arguments[1] = insert_pending_authenticator(env.cursor, other_id)
    elif case == "authenticator_revoked":
        env.cursor.execute(
            "INSERT INTO mfa_authenticator_revocations (authenticator_id) VALUES (%s)",
            (setup["authenticator_id"],),
        )
    elif case == "enrollment_expired":
        env.cursor.execute(
            "UPDATE mfa_authenticators SET created_at = created_at - interval '2 days', "
            "enrollment_expires_at = created_at - interval '1 day' WHERE id = %s",
            (setup["authenticator_id"],),
        )
    elif case == "other_active_authenticator":
        insert_active_authenticator(env.cursor, user_id)
    elif case == "step_already_used":
        env.cursor.execute(
            "INSERT INTO mfa_totp_steps (authenticator_id, time_step) VALUES (%s, %s)",
            (setup["authenticator_id"], arguments[2]),
        )
    elif case == "step_too_old":
        arguments[2] = arguments[2] - 3
    elif case == "step_too_new":
        # The call reads the database clock afresh, so a step rollover between
        # the read of the step and the call would turn +3 into +2 (inside the
        # window). Wait for a safe margin, then take the step.
        wait_for_step_margin(env.cursor, 2)
        arguments[2] = current_step(env.cursor) + 3
    elif case == "stale_material_version":
        insert_recovery_digest_key_row(env.cursor, material_version=2)
    elif case == "no_code_digests":
        arguments[4] = []
    elif case == "too_many_code_digests":
        many = []
        for index in range(21):
            many.append(token_bytes(32))
        arguments[4] = many
    elif case == "short_token":
        arguments[0] = arguments[0][:31]
    else:
        change_inviter(env.cursor, case, setup["organization_id"], setup["admin_id"])
    counts = activation_counts(env.cursor)
    state = rows(env.cursor, "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (user_id,))

    result = env.call(LEGACY_ACTIVATION, call_complete_account_activation, *arguments)

    assert result is None
    assert activation_counts(env.cursor) == counts
    assert rows(
        env.cursor, "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (user_id,)
    ) == state


def test_two_concurrent_completions_consume_the_process_once(env):
    setup = completion_setup(env)
    arguments = completion_arguments(env, setup)

    results, errors = run_in_parallel(
        env, LEGACY_ACTIVATION, call_complete_account_activation, [arguments, arguments]
    )

    assert errors == [None, None]
    assert sorted(results, key=str) == sorted([setup["user_id"], None], key=str)
    assert scalar(env.cursor, "SELECT COUNT(*) FROM account_activation_completions") == 1
    assert scalar(env.cursor, "SELECT COUNT(*) FROM mfa_recovery_sets") == 1


def test_the_transport_guard_accepts_the_connection_of_the_activation_account(env):
    # The role settings of the activation account (set by the fixture as an
    # administrator would) keep the token out of the log; a local test
    # connection needs no TLS in development.
    assert env.call("activation", require_safe_token_transport) is None


def test_the_transport_guard_refuses_an_account_without_the_role_settings(env):
    # The server default of log_parameter_max_length (-1) logs every bind
    # parameter in full
    with pytest.raises(LifecycleUnavailableError):
        env.call("auth", require_safe_token_transport)


def test_the_transport_guard_refuses_a_setting_changed_in_the_session(env):
    def change_then_check(cursor):
        cursor.execute("SET log_parameter_max_length_on_error = 64")
        return require_safe_token_transport(cursor)

    with pytest.raises(LifecycleUnavailableError):
        env.call("activation", change_then_check)


def test_the_transport_guard_refuses_a_client_side_binding_cursor(env):
    connection = env.connector("activation")()

    try:
        with psycopg.ClientCursor(connection) as client_cursor:
            with pytest.raises(LifecycleUnavailableError):
                require_safe_token_transport(client_cursor)
    finally:
        connection.close()


# 5. DEACTIVATION AND REACTIVATION OF AN ACCOUNT (OPERATOR)


def test_deactivate_account_moves_both_columns_together(env):
    user_id = insert_user(env.cursor, "leaving.person@example.com")

    assert env.call("operator", deactivate_account, user_id) is True
    assert env.call("operator", deactivate_account, user_id) is False

    assert rows(
        env.cursor, "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (user_id,)
    ) == [(False, "deactivated")]
    assert env.call("operator", deactivate_account, 999999) is False


def test_deactivate_account_also_ends_a_pending_account(env):
    user_id = insert_pending_identity(env.cursor, "pending.leaving@example.com")

    assert env.call("operator", deactivate_account, user_id) is True

    assert rows(
        env.cursor, "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (user_id,)
    ) == [(False, "deactivated")]


def test_reactivation_needs_the_password_and_an_unrevoked_authenticator(env):
    identity = insert_active_identity(env.cursor, "back.person@example.com")
    user_id = identity["user_id"]
    assert env.call("operator", deactivate_account, user_id) is True

    assert env.call("operator", reactivate_account, user_id) is True
    assert rows(
        env.cursor, "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (user_id,)
    ) == [(True, "active")]

    # An active account is not "reactivated"
    assert env.call("operator", reactivate_account, user_id) is False


@pytest.mark.parametrize("case", ["no_credential", "legacy_credential", "no_authenticator", "revoked"])
def test_reactivation_is_refused_without_both_factors(env, case):
    identity = insert_active_identity(
        env.cursor, "refused.person@example.com", with_authenticator=(case != "no_authenticator")
    )
    user_id = identity["user_id"]

    if case == "no_credential":
        env.cursor.execute("DELETE FROM password_credentials WHERE user_id = %s", (user_id,))
    elif case == "legacy_credential":
        env.cursor.execute(
            "UPDATE password_credentials SET verifier_format = 'legacy' WHERE user_id = %s",
            (user_id,),
        )
    elif case == "revoked":
        env.cursor.execute(
            "INSERT INTO mfa_authenticator_revocations (authenticator_id) VALUES (%s)",
            (identity["authenticator_id"],),
        )

    assert env.call("operator", deactivate_account, user_id) is True
    assert env.call("operator", reactivate_account, user_id) is False

    assert rows(
        env.cursor, "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (user_id,)
    ) == [(False, "deactivated")]


# F34: the deactivation and the reactivation write updated_at from the
# database clock in their own statement, because Aurora DSQL has no trigger.
# With the trigger switched off (the DSQL case) the statement alone must move
# it; with the trigger on (PostgreSQL) the result is the same.

PAST_UPDATED_AT = datetime(2000, 1, 1)
FUTURE_UPDATED_AT = datetime(2999, 1, 1)
USERS_TRIGGER = "trg_users_updated_at"


def database_clock(cursor):
    # The UTC clock of the server in a transaction of its own (the owner
    # cursor is in autocommit mode)
    return scalar(cursor, "SELECT CURRENT_TIMESTAMP AT TIME ZONE 'UTC'")


def updated_at_of(cursor, user_id):
    return scalar(cursor, "SELECT updated_at FROM users WHERE id = %s", (user_id,))


def set_trigger(cursor, enabled):
    # The trigger of the disposable test database, switched by its owner
    if enabled:
        cursor.execute("ALTER TABLE users ENABLE TRIGGER " + USERS_TRIGGER)
    else:
        cursor.execute("ALTER TABLE users DISABLE TRIGGER " + USERS_TRIGGER)


def put_updated_at(cursor, user_id, value):
    # The owner puts a known old value in place. The trigger would overwrite
    # it, so it is off for this one statement.
    set_trigger(cursor, False)
    try:
        cursor.execute("UPDATE users SET updated_at = %s WHERE id = %s", (value, user_id))
    finally:
        set_trigger(cursor, True)
    assert updated_at_of(cursor, user_id) == value


def forge_updated_at(cursor, user_id, value):
    # The operator sends its own value for updated_at
    cursor.execute("UPDATE users SET updated_at = %s WHERE id = %s", (value, user_id))
    return cursor.rowcount


class RecordingCursor:
    # Keeps the statement and its parameters, sends nothing
    def __init__(self):
        self.statements = []
        self.rowcount = 1

    def execute(self, query, parameters=()):
        self.statements.append((query, parameters))


@pytest.mark.parametrize("function", [deactivate_account, reactivate_account])
def test_updated_at_is_written_in_the_statement_and_never_from_a_parameter(function):
    cursor = RecordingCursor()

    assert function(cursor, 42) is True

    assert len(cursor.statements) == 1
    query, parameters = cursor.statements[0]
    assert "updated_at = (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')" in query
    assert query.count("updated_at") == 1
    # The only parameter is the account id
    assert parameters == (42,)


@pytest.mark.parametrize("trigger", ["enabled", "disabled"])
def test_deactivation_and_reactivation_write_updated_at_from_the_database_clock(env, trigger):
    identity = insert_active_identity(env.cursor, "clock.person@example.com")
    user_id = identity["user_id"]
    put_updated_at(env.cursor, user_id, PAST_UPDATED_AT)
    if trigger == "disabled":
        set_trigger(env.cursor, False)

    try:
        before = database_clock(env.cursor)
        assert env.call("operator", deactivate_account, user_id) is True
        after = database_clock(env.cursor)
        deactivated_at = updated_at_of(env.cursor, user_id)
        assert before <= deactivated_at <= after

        if trigger == "disabled":
            set_trigger(env.cursor, True)
        put_updated_at(env.cursor, user_id, PAST_UPDATED_AT)
        if trigger == "disabled":
            set_trigger(env.cursor, False)

        before = database_clock(env.cursor)
        assert env.call("operator", reactivate_account, user_id) is True
        after = database_clock(env.cursor)
        reactivated_at = updated_at_of(env.cursor, user_id)
        assert before <= reactivated_at <= after
    finally:
        set_trigger(env.cursor, True)

    assert rows(
        env.cursor, "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (user_id,)
    ) == [(True, "active")]


@pytest.mark.parametrize("trigger", ["enabled", "disabled"])
def test_a_refused_deactivation_or_reactivation_leaves_updated_at_alone(env, trigger):
    # A statement that changes no row writes no time either
    identity = insert_active_identity(env.cursor, "unchanged.person@example.com")
    user_id = identity["user_id"]
    put_updated_at(env.cursor, user_id, PAST_UPDATED_AT)
    if trigger == "disabled":
        set_trigger(env.cursor, False)

    try:
        # Active: not reactivated
        assert env.call("operator", reactivate_account, user_id) is False
        assert updated_at_of(env.cursor, user_id) == PAST_UPDATED_AT
        # The owner deactivates the row without the trigger, then a second
        # deactivation changes nothing
        set_trigger(env.cursor, False)
        env.cursor.execute(
            "UPDATE users SET lifecycle_state = 'deactivated', is_active = FALSE WHERE id = %s",
            (user_id,),
        )
        if trigger == "enabled":
            set_trigger(env.cursor, True)
        assert updated_at_of(env.cursor, user_id) == PAST_UPDATED_AT
        assert env.call("operator", deactivate_account, user_id) is False
        assert updated_at_of(env.cursor, user_id) == PAST_UPDATED_AT
    finally:
        set_trigger(env.cursor, True)


@pytest.mark.parametrize("forged", [PAST_UPDATED_AT, FUTURE_UPDATED_AT])
def test_the_trigger_overrides_a_value_that_the_operator_forges(env, forged):
    # PostgreSQL: the operator may write updated_at (F34), but the trigger
    # replaces any value with the database clock. Aurora DSQL has no trigger;
    # there the value is only a timestamp that no check relies on.
    user_id = insert_user(env.cursor, "forged.clock@example.com")
    put_updated_at(env.cursor, user_id, PAST_UPDATED_AT)

    before = database_clock(env.cursor)
    assert env.call("operator", forge_updated_at, user_id, forged) == 1
    after = database_clock(env.cursor)

    stored = updated_at_of(env.cursor, user_id)
    assert stored != forged
    assert before <= stored <= after
    # Nothing else of the account changed
    assert rows(
        env.cursor, "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (user_id,)
    ) == [(True, "active")]


# 6. PASSWORD RESET


def test_insert_password_reset_binds_the_reset_to_the_current_state(env):
    identity = insert_active_identity(env.cursor, "reset.person@example.com")
    digest = token_bytes(32)

    reset_id = env.call("recovery", insert_password_reset, identity["user_id"], digest, 900, 3)

    assert rows(
        env.cursor,
        "SELECT user_id, request_digest, auth_generation, credential_id, credential_version, "
        "expires_at - issued_at FROM password_resets WHERE id = %s",
        (reset_id,),
    ) == [
        (
            identity["user_id"],
            digest,
            1,
            identity["credential_id"],
            identity["credential_version"],
            timedelta(seconds=900),
        )
    ]


@pytest.mark.parametrize(
    "case", ["no_authenticator", "revoked_authenticator", "deactivated", "unknown_user"]
)
def test_insert_password_reset_is_refused_and_writes_nothing(env, case):
    identity = insert_active_identity(
        env.cursor, "refused.reset@example.com", with_authenticator=(case != "no_authenticator")
    )
    user_id = identity["user_id"]

    if case == "revoked_authenticator":
        env.cursor.execute(
            "INSERT INTO mfa_authenticator_revocations (authenticator_id) VALUES (%s)",
            (identity["authenticator_id"],),
        )
    elif case == "deactivated":
        deactivate_user_row(env.cursor, user_id)
    elif case == "unknown_user":
        user_id = 999999

    result = env.call("recovery", insert_password_reset, user_id, token_bytes(32), 900, 3)

    assert result is None
    assert scalar(env.cursor, "SELECT COUNT(*) FROM password_resets") == 0


def test_insert_password_reset_limits_the_open_resets_of_one_account(env):
    identity = insert_active_identity(env.cursor, "limited.reset@example.com")
    user_id = identity["user_id"]

    first = env.call("recovery", insert_password_reset, user_id, token_bytes(32), 900, 1)
    second = env.call("recovery", insert_password_reset, user_id, token_bytes(32), 900, 1)

    assert first is not None
    assert second is None

    # An expired reset no longer counts
    expire(env.cursor, "password_resets", first)
    third = env.call("recovery", insert_password_reset, user_id, token_bytes(32), 900, 1)
    assert third is not None


def test_select_password_reset_tells_whether_the_reset_is_open(env):
    reset = started_reset(env)

    found = env.call("recovery", select_password_reset, reset["digest"])

    assert found["id"] == reset["reset_id"]
    assert found["user_id"] == reset["user_id"]
    assert found["is_open"] is True
    assert "request_digest" not in found
    assert env.call("recovery", select_password_reset, token_bytes(32)) is None

    env.call("recovery", consume_password_reset, reset["digest"], reset["user_id"])
    used = env.call("recovery", select_password_reset, reset["digest"])
    assert used["is_open"] is False


def test_a_password_reset_is_consumed_once(env):
    reset = started_reset(env)
    arguments = (reset["digest"], reset["user_id"])

    first = env.call("recovery", consume_password_reset, *arguments)
    second = env.call("recovery", consume_password_reset, *arguments)

    assert first == reset["reset_id"]
    assert second is None
    assert scalar(env.cursor, "SELECT COUNT(*) FROM password_reset_consumptions") == 1


@pytest.mark.parametrize(
    "case",
    [
        "wrong_digest",
        "wrong_user",
        "expired",
        "stale_generation",
        "credential_changed",
        "deactivated",
    ],
)
def test_a_password_reset_is_refused_and_writes_nothing(env, case):
    reset = started_reset(env)
    digest = reset["digest"]
    user_id = reset["user_id"]

    if case == "wrong_digest":
        digest = token_bytes(32)
    elif case == "wrong_user":
        user_id = insert_user(env.cursor, "other.reset@example.com")
    elif case == "expired":
        expire(env.cursor, "password_resets", reset["reset_id"])
    elif case == "stale_generation":
        assert advance_auth_generation(env.cursor, user_id, 1) == 2
    elif case == "credential_changed":
        env.cursor.execute(
            "UPDATE password_credentials SET version = version + 1 WHERE id = %s",
            (reset["credential_id"],),
        )
    else:
        deactivate_user_row(env.cursor, user_id)

    result = env.call("recovery", consume_password_reset, digest, user_id)

    assert result is None
    assert scalar(env.cursor, "SELECT COUNT(*) FROM password_reset_consumptions") == 0


def test_two_concurrent_resets_are_consumed_once(env):
    reset = started_reset(env)
    arguments = (reset["digest"], reset["user_id"])

    results, errors = run_in_parallel(
        env, "recovery", consume_password_reset, [arguments, arguments]
    )

    assert errors == [None, None]
    assert sorted(results, key=str) == sorted([reset["reset_id"], None], key=str)
    assert scalar(env.cursor, "SELECT COUNT(*) FROM password_reset_consumptions") == 1


# 7. STEP-UP PROOFS


def test_insert_step_up_proof_binds_the_proof_to_the_session_and_the_state(env):
    # The lifetime starts at the fresh clock of the statement (SEC-V1-04D-R2B),
    # so the expiry lies between "the clock before the call plus the lifetime"
    # and "the clock after the call plus the lifetime". issued_at keeps its
    # column default.
    clock_query = "SELECT clock_timestamp() AT TIME ZONE 'UTC'"
    before = scalar(env.cursor, clock_query)
    proof = started_proof(env)
    after = scalar(env.cursor, clock_query)

    found = rows(
        env.cursor,
        "SELECT user_id, session_id, purpose, proof_digest, auth_generation, credential_id, "
        "credential_version, expires_at FROM step_up_proofs WHERE id = %s",
        (proof["proof_id"],),
    )

    assert len(found) == 1
    assert found[0][0:7] == (
        proof["user_id"],
        proof["session_id"],
        "password-change",
        proof["digest"],
        1,
        proof["credential_id"],
        proof["credential_version"],
    )
    expires_at = found[0][7]
    assert before + timedelta(seconds=300) <= expires_at
    assert expires_at <= after + timedelta(seconds=300)


@pytest.mark.parametrize(
    "case",
    [
        "session_revoked",
        "session_expired",
        "credential_version",
        "other_user",
        "stale_generation",
        "user_inactive",
    ],
)
def test_insert_step_up_proof_is_refused_and_writes_nothing(env, case):
    identity = insert_active_identity(env.cursor, "refused.proof@example.com", False)
    user_id = identity["user_id"]
    session_id = insert_session(env.cursor, user_id, token_bytes(32), 1, "aal2", FUTURE)
    credential_version = identity["credential_version"]

    if case == "session_revoked":
        env.cursor.execute(
            "INSERT INTO session_revocations (session_id) VALUES (%s)", (session_id,)
        )
    elif case == "session_expired":
        expire_session(env.cursor, session_id)
    elif case == "credential_version":
        credential_version = credential_version + 1
    elif case == "other_user":
        user_id = insert_user(env.cursor, "other.proof@example.com")
    elif case == "stale_generation":
        assert advance_auth_generation(env.cursor, user_id, 1) == 2
    else:
        deactivate_user_row(env.cursor, user_id)

    result = env.call(
        "auth",
        insert_step_up_proof,
        user_id,
        session_id,
        "password-change",
        token_bytes(32),
        identity["credential_id"],
        credential_version,
        300,
        3,
    )

    assert result is None
    assert scalar(env.cursor, "SELECT COUNT(*) FROM step_up_proofs") == 0


def test_a_session_has_a_limited_number_of_open_proofs(env):
    identity = insert_active_identity(env.cursor, "limited.proof@example.com", False)
    session_id = insert_session(
        env.cursor, identity["user_id"], token_bytes(32), 1, "aal2", FUTURE
    )
    results = []

    for count in range(3):
        results.append(
            env.call(
                "auth",
                insert_step_up_proof,
                identity["user_id"],
                session_id,
                "mfa-change",
                token_bytes(32),
                identity["credential_id"],
                identity["credential_version"],
                300,
                2,
            )
        )

    assert results[0] is not None
    assert results[1] is not None
    assert results[2] is None


def test_a_proof_is_validated_without_being_consumed_and_then_consumed_once(env):
    proof = started_proof(env)
    arguments = (proof["digest"], proof["purpose"], proof["user_id"], proof["session_id"])

    assert env.call("auth_state", validate_step_up_proof, *arguments) is True
    assert env.call("auth_state", validate_step_up_proof, *arguments) is True

    assert env.call("credential", consume_step_up_proof, *arguments) == proof["proof_id"]
    assert env.call("credential", consume_step_up_proof, *arguments) is None
    assert env.call("auth_state", validate_step_up_proof, *arguments) is False
    assert scalar(env.cursor, "SELECT COUNT(*) FROM step_up_proof_consumptions") == 1


@pytest.mark.parametrize(
    "case",
    [
        "wrong_digest",
        "wrong_purpose",
        "wrong_session",
        "wrong_user",
        "expired",
        "session_revoked",
        "stale_generation",
        "credential_changed",
        "user_inactive",
    ],
)
def test_a_proof_is_refused_and_writes_nothing(env, case):
    proof = started_proof(env)
    digest = proof["digest"]
    purpose = proof["purpose"]
    user_id = proof["user_id"]
    session_id = proof["session_id"]

    if case == "wrong_digest":
        digest = token_bytes(32)
    elif case == "wrong_purpose":
        purpose = "mfa-change"
    elif case == "wrong_session":
        session_id = insert_session(env.cursor, user_id, token_bytes(32), 1, "aal2", FUTURE)
    elif case == "wrong_user":
        user_id = insert_user(env.cursor, "other.proof@example.com")
    elif case == "expired":
        expire(env.cursor, "step_up_proofs", proof["proof_id"])
    elif case == "session_revoked":
        env.cursor.execute(
            "INSERT INTO session_revocations (session_id) VALUES (%s)", (session_id,)
        )
    elif case == "stale_generation":
        assert advance_auth_generation(env.cursor, user_id, 1) == 2
    elif case == "credential_changed":
        env.cursor.execute(
            "UPDATE password_credentials SET version = version + 1 WHERE id = %s",
            (proof["credential_id"],),
        )
    else:
        deactivate_user_row(env.cursor, user_id)

    arguments = (digest, purpose, user_id, session_id)

    assert env.call("credential", consume_step_up_proof, *arguments) is None
    assert env.call("auth_state", validate_step_up_proof, *arguments) is False
    assert scalar(env.cursor, "SELECT COUNT(*) FROM step_up_proof_consumptions") == 0


def test_two_concurrent_proof_consumptions_succeed_once(env):
    proof = started_proof(env)
    arguments = (proof["digest"], proof["purpose"], proof["user_id"], proof["session_id"])

    results, errors = run_in_parallel(
        env, "credential", consume_step_up_proof, [arguments, arguments]
    )

    assert errors == [None, None]
    assert sorted(results, key=str) == sorted([proof["proof_id"], None], key=str)
    assert scalar(env.cursor, "SELECT COUNT(*) FROM step_up_proof_consumptions") == 1


def test_the_application_account_consumes_a_proof_once(env, app_env):
    cursor, connect_as_app = app_env
    proof = started_proof(env)
    arguments = (proof["digest"], proof["purpose"], proof["user_id"], proof["session_id"])

    first = call_as_app(connect_as_app, consume_step_up_proof, *arguments)
    second = call_as_app(connect_as_app, consume_step_up_proof, *arguments)

    assert first == proof["proof_id"]
    assert second is None


# 8. PLATFORM PERMISSIONS


def test_the_platform_guard_row_is_written_by_the_operator(env):
    assert env.call("operator", lock_platform_guard) is True
    assert env.call("operator", lock_platform_guard) is True

    assert scalar(env.cursor, "SELECT guard_version FROM platform_guard") == 2


def test_the_platform_guard_fails_closed_when_the_row_is_missing(env):
    env.cursor.execute("DELETE FROM platform_guard")

    assert env.call("operator", lock_platform_guard) is False


# Bounded lock waits (SEC-V1-04D-R1, F-04D-5)

LOCK_NOT_AVAILABLE = "55P03"


def lock_timeout_of(cursor):
    return scalar(cursor, "SELECT current_setting('lock_timeout')")


def hold_platform_guard_row(env, connect_to_test_postgres):
    # The owner writes the platform guard row in an open transaction. The
    # caller ends it with rollback() and close() in a finally block.
    connection = connect_to_test_postgres(database=env.cursor.connection.info.dbname)
    try:
        connection.execute(
            "UPDATE platform_guard SET guard_version = guard_version + 1 WHERE id = 1"
        )
    except BaseException:
        connection.close()
        raise
    return connection


def bounded_lock_platform_guard(cursor):
    set_local_lock_timeout(cursor, 200)
    return lock_platform_guard(cursor)


class NoStatementCursor:
    # A cursor that refuses every statement
    def execute(self, query, params=None):
        raise AssertionError("no statement may run")


@pytest.mark.parametrize("capability", ("activation", "operator"))
@pytest.mark.parametrize("ending", ("commit", "rollback"))
def test_the_lock_timeout_holds_only_inside_its_transaction(env, capability, ending):
    connection = env.connector(capability)()

    try:
        with connection.cursor() as role_cursor:
            default = lock_timeout_of(role_cursor)
            set_local_lock_timeout(role_cursor, 1234)
            inside = lock_timeout_of(role_cursor)

            if ending == "commit":
                connection.commit()
            else:
                connection.rollback()

            after = lock_timeout_of(role_cursor)

    finally:
        connection.close()

    assert inside == "1234ms"
    # Nothing stays on the connection after the transaction
    assert after == default


@pytest.mark.parametrize(
    "value, error",
    [
        (0, ValueError),
        (-1, ValueError),
        (True, TypeError),
        (False, TypeError),
        (1.5, TypeError),
        ("300", TypeError),
        (None, TypeError),
    ],
)
def test_the_lock_timeout_must_be_a_positive_int(value, error):
    # 0 would turn the bound off. A refused value runs no statement.
    with pytest.raises(error):
        set_local_lock_timeout(NoStatementCursor(), value)


def test_a_lock_wait_longer_than_the_timeout_ends_with_55p03(env, connect_to_test_postgres):
    before = guard_version(env.cursor)
    holder = hold_platform_guard_row(env, connect_to_test_postgres)

    try:
        with pytest.raises(AuthStatementError) as raised:
            env.call("operator", bounded_lock_platform_guard)
    finally:
        holder.rollback()
        holder.close()

    assert raised.value.sqlstate == LOCK_NOT_AVAILABLE
    # The failed wait wrote nothing, and the guard works once it is free
    assert guard_version(env.cursor) == before
    assert env.call("operator", bounded_lock_platform_guard) is True
    assert guard_version(env.cursor) == before + 1


def test_a_platform_permission_is_granted_once_and_revoked_once(env):
    user_id = insert_user(env.cursor, "platform.person@example.com")

    first = env.call("operator", insert_platform_permission, user_id, PERMISSION, "op-one")
    again = env.call("operator", insert_platform_permission, user_id, PERMISSION, "op-one")

    assert first is not None
    assert again is None

    assert env.call("operator", revoke_platform_permission, user_id, PERMISSION, "op-two") is True
    assert env.call("operator", revoke_platform_permission, user_id, PERMISSION, "op-two") is False

    # A re-grant after a revocation is a new row with the next sequence
    regrant = env.call("operator", insert_platform_permission, user_id, PERMISSION, "op-three")
    assert regrant is not None
    assert rows(
        env.cursor,
        "SELECT sequence, operator_reference FROM platform_permissions "
        "WHERE user_id = %s ORDER BY sequence",
        (user_id,),
    ) == [(1, "op-one"), (2, "op-three")]


def test_a_platform_permission_needs_an_active_account(env):
    pending_id = insert_pending_identity(env.cursor, "pending.platform@example.com")
    deactivated_id = insert_user(env.cursor, "gone.platform@example.com", "worker", False)

    assert env.call("operator", insert_platform_permission, pending_id, PERMISSION, "op") is None
    assert env.call("operator", insert_platform_permission, deactivated_id, PERMISSION, "op") is None
    assert env.call("operator", insert_platform_permission, 999999, PERMISSION, "op") is None
    assert scalar(env.cursor, "SELECT COUNT(*) FROM platform_permissions") == 0


def test_revoking_an_unknown_grant_changes_nothing(env):
    user_id = insert_user(env.cursor, "never.granted@example.com")

    assert env.call("operator", revoke_platform_permission, user_id, PERMISSION, "op") is False
    assert scalar(env.cursor, "SELECT COUNT(*) FROM platform_permission_revocations") == 0


def test_count_unrevoked_platform_permissions(env):
    first_id = insert_user(env.cursor, "holder.one@example.com")
    second_id = insert_user(env.cursor, "holder.two@example.com")

    assert env.call("operator", count_unrevoked_platform_permissions, PERMISSION) == 0

    env.call("operator", insert_platform_permission, first_id, PERMISSION, "op")
    env.call("operator", insert_platform_permission, second_id, PERMISSION, "op")
    assert env.call("operator", count_unrevoked_platform_permissions, PERMISSION) == 2

    # A revoked grant does not count
    env.call("operator", revoke_platform_permission, first_id, PERMISSION, "op")
    assert env.call("operator", count_unrevoked_platform_permissions, PERMISSION) == 1

    # Intentional contract change: a deactivated holder still counts, because
    # the operator can reactivate the identity and it would hold the
    # permission again. Only a revocation frees the place.
    deactivate_user_row(env.cursor, second_id)
    assert env.call("operator", count_unrevoked_platform_permissions, PERMISSION) == 1
    env.call("operator", revoke_platform_permission, second_id, PERMISSION, "op")
    assert env.call("operator", count_unrevoked_platform_permissions, PERMISSION) == 0


def test_a_member_activation_never_grants_a_platform_permission(env):
    setup = completion_setup(env)

    assert complete(env, setup) == setup["user_id"]

    assert scalar(env.cursor, "SELECT COUNT(*) FROM platform_permissions") == 0


def test_the_bootstrap_activation_is_refused_while_another_grant_is_unrevoked(env):
    # Whatever the invitations say, a second bootstrap permission is never
    # inserted while one is unrevoked, and the identity stays pending
    holder_id = insert_user(env.cursor, "other.holder@example.com")
    assert env.call("operator", insert_platform_permission, holder_id, PERMISSION, "op") is not None
    setup = completion_setup(env, email="first.platform.user@example.com", kind="bootstrap")

    assert complete(env, setup) is None
    assert scalar(env.cursor, "SELECT COUNT(*) FROM platform_permissions") == 1

    # A deactivated holder still counts: the operator can reactivate it
    deactivate_user_row(env.cursor, holder_id)
    assert complete(env, setup) is None
    assert scalar(env.cursor, "SELECT COUNT(*) FROM platform_permissions") == 1
    assert rows(
        env.cursor,
        "SELECT lifecycle_state FROM users WHERE id = %s",
        (setup["user_id"],),
    ) == [("pending",)]


def test_the_bootstrap_activation_completes_after_the_only_grant_was_revoked(env):
    # The recovery path stays open: with no platform user left, a new
    # bootstrap can complete
    holder_id = insert_user(env.cursor, "revoked.holder@example.com")
    env.call("operator", insert_platform_permission, holder_id, PERMISSION, "op")
    assert env.call("operator", revoke_platform_permission, holder_id, PERMISSION, "op") is True
    setup = completion_setup(env, email="new.platform.user@example.com", kind="bootstrap")

    assert complete(env, setup) == setup["user_id"]

    assert env.call("operator", count_unrevoked_platform_permissions, PERMISSION) == 1


def test_two_bootstrap_completions_grant_the_permission_once(env):
    first = completion_setup(env, email="first.platform.user@example.com", kind="bootstrap")
    second = completion_setup(env, email="second.platform.user@example.com", kind="bootstrap")

    results, errors = run_in_parallel(
        env,
        LEGACY_ACTIVATION,
        call_complete_account_activation,
        [completion_arguments(env, first), completion_arguments(env, second)],
    )

    assert errors == [None, None]
    activated = []
    for result in results:
        if result is not None:
            activated.append(result)
    assert len(activated) == 1
    assert env.call("operator", count_unrevoked_platform_permissions, PERMISSION) == 1


def test_the_application_account_checks_a_platform_permission(env, app_env):
    cursor, connect_as_app = app_env
    identity = insert_active_identity(cursor, "platform.check@example.com", False)
    user_id = identity["user_id"]
    session_id = insert_session(cursor, user_id, token_bytes(32), 1, "aal2", FUTURE)
    arguments = (user_id, session_id, PERMISSION)

    assert call_as_app(connect_as_app, select_platform_authorization, *arguments) is False

    env.call("operator", insert_platform_permission, user_id, PERMISSION, "op")
    assert call_as_app(connect_as_app, select_platform_authorization, *arguments) is True

    # Another session of the account that has the current generation
    other_session_id = insert_session(cursor, user_id, token_bytes(32), 1, "aal2", FUTURE)
    assert call_as_app(
        connect_as_app, select_platform_authorization, user_id, other_session_id, PERMISSION
    ) is True

    # A session of another account never carries the permission
    other = insert_active_identity(cursor, "platform.other@example.com", False)
    foreign_session_id = insert_session(cursor, other["user_id"], token_bytes(32), 1, "aal2", FUTURE)
    assert call_as_app(
        connect_as_app, select_platform_authorization, user_id, foreign_session_id, PERMISSION
    ) is False

    cursor.execute("INSERT INTO session_revocations (session_id) VALUES (%s)", (session_id,))
    assert call_as_app(connect_as_app, select_platform_authorization, *arguments) is False

    assert advance_auth_generation(cursor, user_id, 1) == 2
    assert call_as_app(
        connect_as_app, select_platform_authorization, user_id, other_session_id, PERMISSION
    ) is False


def test_the_application_account_sees_no_permission_after_a_revocation(env, app_env):
    cursor, connect_as_app = app_env
    identity = insert_active_identity(cursor, "platform.revoked@example.com", False)
    user_id = identity["user_id"]
    session_id = insert_session(cursor, user_id, token_bytes(32), 1, "aal2", FUTURE)
    env.call("operator", insert_platform_permission, user_id, PERMISSION, "op")
    arguments = (user_id, session_id, PERMISSION)

    assert call_as_app(connect_as_app, select_platform_authorization, *arguments) is True

    env.call("operator", revoke_platform_permission, user_id, PERMISSION, "op")

    assert call_as_app(connect_as_app, select_platform_authorization, *arguments) is False


# 9. INVITATIONS OF AN ORGANIZATION (APPLICATION ACCOUNT)


def issue_member_invitation(connect_as_app, organization_id, email, admin_id, lifetime=3600):
    digest = token_bytes(32)
    invitation_id = call_as_app(
        connect_as_app,
        insert_member_invitation,
        organization_id,
        email,
        "worker",
        admin_id,
        digest,
        lifetime,
    )
    return invitation_id, digest


def test_insert_member_invitation_stores_the_key_the_expiry_and_no_digest_readable(app_env):
    cursor, connect_as_app = app_env
    organization_id, admin_id = new_organization(cursor)

    invitation_id, digest = issue_member_invitation(
        connect_as_app, organization_id, "New.Hire@Example.com", admin_id
    )

    assert rows(
        cursor,
        "SELECT kind, organization_id, email, email_key, role, invited_by_user_id, "
        "operator_reference, token_digest, expires_at - issued_at FROM invitations WHERE id = %s",
        (invitation_id,),
    ) == [
        (
            "member",
            organization_id,
            "New.Hire@Example.com",
            "new.hire@example.com",
            "worker",
            admin_id,
            None,
            digest,
            timedelta(seconds=3600),
        )
    ]


def test_the_same_token_digest_cannot_be_stored_twice(app_env):
    cursor, connect_as_app = app_env
    organization_id, admin_id = new_organization(cursor)
    digest = token_bytes(32)
    call_as_app(
        connect_as_app, insert_member_invitation,
        organization_id, "one@example.com", "worker", admin_id, digest, 3600,
    )

    with pytest.raises(psycopg.errors.UniqueViolation):
        call_as_app(
            connect_as_app, insert_member_invitation,
            organization_id, "two@example.com", "worker", admin_id, digest, 3600,
        )

    assert scalar(cursor, "SELECT COUNT(*) FROM invitations") == 1


def test_open_invitations_are_counted_per_organization(app_env):
    cursor, connect_as_app = app_env
    organization_id, admin_id = new_organization(cursor)
    other_organization_id, other_admin_id = new_organization(
        cursor, "Other repository organization", "other.admin@example.com"
    )

    pending_id, pending_digest = issue_member_invitation(
        connect_as_app, organization_id, "pending@example.com", admin_id
    )
    revoked_id, revoked_digest = issue_member_invitation(
        connect_as_app, organization_id, "revoked@example.com", admin_id
    )
    expired_id, expired_digest = issue_member_invitation(
        connect_as_app, organization_id, "expired@example.com", admin_id
    )
    consumed_id, consumed_digest = issue_member_invitation(
        connect_as_app, organization_id, "consumed@example.com", admin_id
    )
    issue_member_invitation(
        connect_as_app, other_organization_id, "elsewhere@example.com", other_admin_id
    )
    revoke_invitation(cursor, revoked_id)
    expire(cursor, "invitations", expired_id)
    consumed_user_id = insert_user(cursor, "consumed@example.com")
    cursor.execute(
        "INSERT INTO invitation_consumptions (invitation_id, user_id, mode) "
        "VALUES (%s, %s, 'acceptance')",
        (consumed_id, consumed_user_id),
    )

    assert call_as_app(connect_as_app, count_open_member_invitations, organization_id) == 1
    assert call_as_app(connect_as_app, count_open_member_invitations, other_organization_id) == 1


def test_a_new_invitation_supersedes_the_open_ones_of_the_same_address(app_env):
    cursor, connect_as_app = app_env
    organization_id, admin_id = new_organization(cursor)
    other_organization_id, other_admin_id = new_organization(
        cursor, "Other repository organization", "other.admin@example.com"
    )
    first_id, first_digest = issue_member_invitation(
        connect_as_app, organization_id, "same@example.com", admin_id
    )
    second_id, second_digest = issue_member_invitation(
        connect_as_app, organization_id, "Same@Example.com", admin_id
    )
    different_id, different_digest = issue_member_invitation(
        connect_as_app, organization_id, "different@example.com", admin_id
    )
    foreign_id, foreign_digest = issue_member_invitation(
        connect_as_app, other_organization_id, "same@example.com", other_admin_id
    )
    consumed_id, consumed_digest = issue_member_invitation(
        connect_as_app, organization_id, "same@example.com", admin_id
    )
    consumed_user_id = insert_user(cursor, "same@example.com")
    cursor.execute(
        "INSERT INTO invitation_consumptions (invitation_id, user_id, mode) "
        "VALUES (%s, %s, 'acceptance')",
        (consumed_id, consumed_user_id),
    )

    superseded = call_as_app(
        connect_as_app, supersede_open_invitations,
        organization_id, "same@example.com", admin_id,
    )

    # The two open ones of the address. The other address, the other
    # organization and the consumed invitation are not touched.
    assert superseded == 2
    assert rows(
        cursor,
        "SELECT invitation_id, reason, revoked_by_user_id FROM invitation_revocations "
        "ORDER BY invitation_id",
        (),
    ) == [
        (first_id, "superseded", admin_id),
        (second_id, "superseded", admin_id),
    ]


def test_an_invitation_is_revoked_only_before_it_is_accepted_or_completed(app_env):
    cursor, connect_as_app = app_env
    organization_id, admin_id = new_organization(cursor)
    other_organization_id, other_admin_id = new_organization(
        cursor, "Other repository organization", "other.admin@example.com"
    )
    open_id, open_digest = issue_member_invitation(
        connect_as_app, organization_id, "open@example.com", admin_id
    )
    accepted_id, accepted_digest = issue_member_invitation(
        connect_as_app, organization_id, "accepted@example.com", admin_id
    )
    foreign_id, foreign_digest = issue_member_invitation(
        connect_as_app, other_organization_id, "foreign@example.com", other_admin_id
    )
    accepted_user_id = insert_user(cursor, "accepted@example.com")
    cursor.execute(
        "INSERT INTO invitation_consumptions (invitation_id, user_id, mode) "
        "VALUES (%s, %s, 'acceptance')",
        (accepted_id, accepted_user_id),
    )

    assert call_as_app(
        connect_as_app, revoke_member_invitation, organization_id, open_id, admin_id
    ) is True
    assert call_as_app(
        connect_as_app, revoke_member_invitation, organization_id, open_id, admin_id
    ) is False
    assert call_as_app(
        connect_as_app, revoke_member_invitation, organization_id, accepted_id, admin_id
    ) is False
    assert call_as_app(
        connect_as_app, revoke_member_invitation, organization_id, foreign_id, admin_id
    ) is False
    assert call_as_app(
        connect_as_app, revoke_member_invitation, organization_id, 999999, admin_id
    ) is False
    assert rows(cursor, "SELECT invitation_id, reason FROM invitation_revocations") == [
        (open_id, "revoked")
    ]


def test_a_completed_activation_blocks_the_revocation_of_its_invitation(env, app_env):
    cursor, connect_as_app = app_env
    setup = completion_setup(env)
    assert complete(env, setup) == setup["user_id"]

    revoked = call_as_app(
        connect_as_app,
        revoke_member_invitation,
        setup["organization_id"],
        setup["invitation_id"],
        setup["admin_id"],
    )

    assert revoked is False
    assert scalar(cursor, "SELECT COUNT(*) FROM invitation_revocations") == 0


def test_the_status_of_an_invitation_is_derived_from_the_markers(app_env):
    cursor, connect_as_app = app_env
    organization_id, admin_id = new_organization(cursor)

    pending_id, pending_digest = issue_member_invitation(
        connect_as_app, organization_id, "status.pending@example.com", admin_id
    )
    revoked_id, revoked_digest = issue_member_invitation(
        connect_as_app, organization_id, "status.revoked@example.com", admin_id
    )
    expired_id, expired_digest = issue_member_invitation(
        connect_as_app, organization_id, "status.expired@example.com", admin_id
    )
    redeemed_id, redeemed_digest = issue_member_invitation(
        connect_as_app, organization_id, "status.redeemed@example.com", admin_id
    )
    accepted_id, accepted_digest = issue_member_invitation(
        connect_as_app, organization_id, "status.accepted@example.com", admin_id
    )
    revoke_invitation(cursor, revoked_id)
    expire(cursor, "invitations", expired_id)
    redeemed_user_id = insert_pending_identity(cursor, "status.redeemed@example.com")
    cursor.execute(
        "INSERT INTO invitation_consumptions (invitation_id, user_id, mode) "
        "VALUES (%s, %s, 'redemption')",
        (redeemed_id, redeemed_user_id),
    )
    accepted_user_id = insert_user(cursor, "status.accepted@example.com")
    cursor.execute(
        "INSERT INTO invitation_consumptions (invitation_id, user_id, mode) "
        "VALUES (%s, %s, 'acceptance')",
        (accepted_id, accepted_user_id),
    )

    listed = call_as_app(connect_as_app, select_organization_invitations, organization_id)

    statuses = {}
    for invitation in listed:
        statuses[invitation["id"]] = invitation["status"]
        assert "token_digest" not in invitation

    assert statuses == {
        pending_id: "pending",
        revoked_id: "revoked",
        expired_id: "expired",
        redeemed_id: "redeemed",
        accepted_id: "accepted",
    }

    # Newest first
    assert listed[0]["id"] == accepted_id

    one = call_as_app(connect_as_app, select_member_invitation, organization_id, revoked_id)
    assert one["status"] == "revoked"
    assert one["email"] == "status.revoked@example.com"

    # An invitation of another organization is not found
    assert call_as_app(
        connect_as_app, select_member_invitation, organization_id + 1000, revoked_id
    ) is None


def test_select_invitation_target_returns_ids_and_flags_only(app_env):
    cursor, connect_as_app = app_env
    organization_id, admin_id = new_organization(cursor)
    member_id = insert_user(cursor, "Target.Member@Example.com")
    insert_membership(cursor, organization_id, member_id)
    outsider_id = insert_user(cursor, "target.outsider@example.com")

    member = call_as_app(
        connect_as_app, select_invitation_target, organization_id, "target.member@example.com"
    )
    outsider = call_as_app(
        connect_as_app, select_invitation_target, organization_id, "target.outsider@example.com"
    )
    unknown = call_as_app(
        connect_as_app, select_invitation_target, organization_id, "nobody@example.com"
    )

    assert member["user_id"] == member_id
    assert member["user_is_active"] is True
    assert member["membership_id"] is not None
    assert member["membership_is_active"] is True
    assert set(member) == {"user_id", "user_is_active", "membership_id", "membership_is_active"}
    assert outsider["user_id"] == outsider_id
    assert outsider["membership_id"] is None
    assert unknown is None


# 10. INVITATIONS WITHOUT AN ORGANIZATION (OPERATOR)


def test_a_bootstrap_invitation_has_no_organization_role_or_inviter(env):
    invitation_id = env.call(
        "operator",
        insert_bootstrap_invitation,
        "Boot.Person@Example.com",
        "operator-one",
        token_bytes(32),
        3600,
    )

    assert rows(
        env.cursor,
        "SELECT kind, organization_id, role, invited_by_user_id, email_key, operator_reference, "
        "expires_at - issued_at FROM invitations WHERE id = %s",
        (invitation_id,),
    ) == [
        (
            "bootstrap",
            None,
            None,
            None,
            "boot.person@example.com",
            "operator-one",
            timedelta(seconds=3600),
        )
    ]
    assert env.call("operator", count_open_bootstrap_invitations) == 1


def test_a_bootstrap_invitation_is_revoked_only_before_its_activation_is_completed(env):
    open_id = env.call(
        "operator", insert_bootstrap_invitation,
        "open.boot@example.com", "operator-one", token_bytes(32), 3600,
    )
    organization_id, admin_id = new_organization(env.cursor)
    member_id, member_digest = insert_invitation(
        env.cursor, "member", organization_id, "member.boot@example.com", "worker", admin_id
    )

    assert env.call("operator", revoke_bootstrap_invitation, open_id, "operator-two") is True
    assert env.call("operator", revoke_bootstrap_invitation, open_id, "operator-two") is False

    # A member invitation is not a bootstrap invitation
    assert env.call("operator", revoke_bootstrap_invitation, member_id, "operator-two") is False
    assert env.call("operator", count_open_bootstrap_invitations) == 0


def test_a_completed_bootstrap_activation_cannot_be_revoked(env):
    setup = completion_setup(env, email="boot.person@example.com", kind="bootstrap")
    assert complete(env, setup) == setup["user_id"]

    revoked = env.call(
        "operator", revoke_bootstrap_invitation, setup["invitation_id"], "operator-two"
    )

    assert revoked is False


def test_a_redeemed_bootstrap_invitation_is_open_while_its_activation_is_alive(env):
    # A redeemed invitation is consumed, but the bootstrap is not finished: the
    # person may still complete the activation, so a second bootstrap must be
    # refused
    assert env.call("operator", count_open_bootstrap_invitations) == 0
    setup = activation_setup(env, email="boot.person@example.com", kind="bootstrap")

    assert scalar(env.cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 1
    assert env.call("operator", count_open_bootstrap_invitations) == 1
    assert setup["activation_id"] is not None


@pytest.mark.parametrize(
    "case", ["expired", "completed", "revoked", "superseded", "identity_not_pending"]
)
def test_a_redeemed_bootstrap_invitation_is_not_open_once_its_activation_has_ended(env, case):
    setup = completion_setup(env, email="boot.person@example.com", kind="bootstrap")
    assert env.call("operator", count_open_bootstrap_invitations) == 1

    if case == "expired":
        expire(env.cursor, "account_activations", setup["activation_id"])
    elif case == "completed":
        assert complete(env, setup) == setup["user_id"]
    elif case == "revoked":
        revoke_invitation(env.cursor, setup["invitation_id"])
    elif case == "superseded":
        assert advance_auth_generation(env.cursor, setup["user_id"], 1) == 2
    else:
        activate_user_row(env.cursor, setup["user_id"])

    assert env.call("operator", count_open_bootstrap_invitations) == 0


def test_the_open_invitations_of_an_address_are_revoked_for_every_kind(env):
    organization_id, admin_id = new_organization(env.cursor)
    member_id, member_digest = insert_invitation(
        env.cursor, "member", organization_id, "Gone.Person@Example.com", "worker", admin_id
    )
    bootstrap_id, bootstrap_digest = insert_invitation(
        env.cursor, kind="bootstrap", email="gone.person@example.com", operator_reference="op"
    )
    other_id, other_digest = insert_invitation(
        env.cursor, "member", organization_id, "other.person@example.com", "worker", admin_id
    )
    consumed_id, consumed_digest = insert_invitation(
        env.cursor, "member", organization_id, "gone.person@example.com", "worker", admin_id
    )
    consumed_user_id = insert_user(env.cursor, "gone.person@example.com")
    env.cursor.execute(
        "INSERT INTO invitation_consumptions (invitation_id, user_id, mode) "
        "VALUES (%s, %s, 'acceptance')",
        (consumed_id, consumed_user_id),
    )

    revoked = env.call(
        "operator", revoke_open_invitations_of_email, "gone.person@example.com", "op-revoke"
    )

    assert revoked == 2
    assert rows(
        env.cursor,
        "SELECT invitation_id, reason, operator_reference FROM invitation_revocations "
        "ORDER BY invitation_id",
    ) == [
        (member_id, "revoked", "op-revoke"),
        (bootstrap_id, "revoked", "op-revoke"),
    ]


def test_every_open_invitation_is_revoked_after_a_restore(env):
    organization_id, admin_id = new_organization(env.cursor)
    first_id, first_digest = insert_invitation(
        env.cursor, "member", organization_id, "one@example.com", "worker", admin_id
    )
    second_id, second_digest = insert_invitation(
        env.cursor, kind="bootstrap", email="two@example.com", operator_reference="op"
    )
    expired_id, expired_digest = insert_invitation(
        env.cursor, "member", organization_id, "three@example.com", "worker", admin_id
    )
    expire(env.cursor, "invitations", expired_id)

    revoked = env.call("operator", revoke_all_open_invitations, "op-restore")

    assert revoked == 2
    assert rows(
        env.cursor,
        "SELECT invitation_id, reason FROM invitation_revocations ORDER BY invitation_id",
    ) == [(first_id, "restored"), (second_id, "restored")]
    assert env.call("operator", revoke_all_open_invitations, "op-restore") == 0


# 11. ORGANIZATION PROVISIONING REQUESTS (APPLICATION ACCOUNT)


def test_a_provisioning_request_is_replayed_by_its_key_for_one_founder_only(app_env):
    cursor, connect_as_app = app_env
    organization_id, founder_id = new_organization(cursor)
    other_founder_id = insert_user(cursor, "other.founder@example.com")
    request_key = uuid4()
    digest = token_bytes(32)

    request_id = call_as_app(
        connect_as_app, insert_provisioning_request,
        founder_id, request_key, digest, organization_id,
    )
    found = call_as_app(connect_as_app, select_provisioning_request, founder_id, request_key)

    assert found["id"] == request_id
    assert found["request_digest"] == digest
    assert found["organization_id"] == organization_id

    # The key of another founder is never found, and a key is used once
    assert call_as_app(
        connect_as_app, select_provisioning_request, other_founder_id, request_key
    ) is None
    with pytest.raises(psycopg.errors.UniqueViolation):
        call_as_app(
            connect_as_app, insert_provisioning_request,
            founder_id, request_key, token_bytes(32), organization_id,
        )


def test_recent_provisioning_requests_are_counted_from_the_database_clock(app_env):
    cursor, connect_as_app = app_env
    organization_id, founder_id = new_organization(cursor)

    for count in range(3):
        call_as_app(
            connect_as_app, insert_provisioning_request,
            founder_id, uuid4(), token_bytes(32), organization_id,
        )

    assert call_as_app(connect_as_app, count_recent_provisioning_requests, founder_id, 3600) == 3

    cursor.execute(
        "UPDATE organization_provisioning_requests "
        "SET created_at = created_at - interval '2 hours' WHERE id = ("
        "SELECT MIN(id) FROM organization_provisioning_requests)"
    )
    assert call_as_app(connect_as_app, count_recent_provisioning_requests, founder_id, 3600) == 2
    assert call_as_app(connect_as_app, count_recent_provisioning_requests, 999999, 3600) == 0


# 12. THE RECOVERY CODE DIGEST KEY


def test_the_newest_key_of_the_highest_material_version_is_returned(env):
    assert env.call("operator", select_recovery_digest_key) is None
    assert env.call("auth", select_recovery_digest_key) is None

    first_dek = token_bytes(16)
    env.call(
        "operator", insert_recovery_digest_key,
        1, "provider", "kek-one", 1, first_dek, token_bytes(40), "op-one",
    )
    second_dek = token_bytes(16)
    second_wrapped = token_bytes(40)
    env.call(
        "operator", insert_recovery_digest_key,
        2, "provider", "kek-one", 1, second_dek, second_wrapped, "op-two",
    )
    env.call(
        "operator", insert_recovery_digest_key,
        1, "provider", "kek-two", 1, token_bytes(16), token_bytes(40), "op-three",
    )

    for capability in ("operator", "auth"):
        found = env.call(capability, select_recovery_digest_key)

        assert found["material_version"] == 2
        assert found["kek_id"] == "kek-one"
        assert found["dek_id"] == second_dek
        assert found["wrapped_key"] == second_wrapped


def test_the_same_key_cannot_be_stored_twice(env):
    arguments = (1, "provider", "kek-one", 1, token_bytes(16), token_bytes(40), "op-one")
    env.call("operator", insert_recovery_digest_key, *arguments)

    with pytest.raises(AuthStatementError) as error:
        env.call("operator", insert_recovery_digest_key, *arguments)

    assert error.value.sqlstate == "23505"
    assert scalar(env.cursor, "SELECT COUNT(*) FROM recovery_digest_keys") == 1


def test_a_new_key_version_revokes_every_recovery_set_but_no_authenticator(env):
    first = insert_active_identity(env.cursor, "codes.one@example.com")
    second = insert_active_identity(env.cursor, "codes.two@example.com")
    for user_id in (first["user_id"], second["user_id"]):
        env.cursor.execute(
            "INSERT INTO mfa_recovery_sets (user_id, sequence, code_count, material_version) "
            "VALUES (%s, 1, 10, 1)",
            (user_id,),
        )

    assert env.call("operator", revoke_all_recovery_sets) == 2
    assert env.call("operator", revoke_all_recovery_sets) == 0
    assert scalar(env.cursor, "SELECT COUNT(*) FROM mfa_recovery_set_revocations") == 2
    assert scalar(env.cursor, "SELECT COUNT(*) FROM mfa_authenticator_revocations") == 0


def test_the_current_key_version_is_the_highest_version_and_nothing_else_is_read(env):
    for capability in ("auth_state", LEGACY_ACTIVATION):
        assert env.call(capability, select_current_recovery_key_version) is None

    insert_recovery_digest_key_row(env.cursor, 1)
    insert_recovery_digest_key_row(env.cursor, 3)
    insert_recovery_digest_key_row(env.cursor, 2)

    for capability in ("auth_state", LEGACY_ACTIVATION, "recovery"):
        assert env.call(capability, select_current_recovery_key_version) == 3


def test_a_recovery_set_is_stored_with_the_version_of_its_key(env):
    identity = insert_active_identity(env.cursor, "set.version@example.com")
    user_id = identity["user_id"]

    set_id, sequence = env.call("auth_state", insert_recovery_set, user_id, 10, 4)
    other_id, other_sequence = env.call("auth_state", insert_recovery_set, user_id, 10, 7)

    assert (sequence, other_sequence) == (1, 2)
    assert scalar(
        env.cursor, "SELECT material_version FROM mfa_recovery_sets WHERE id = %s", (set_id,)
    ) == 4
    assert scalar(
        env.cursor, "SELECT material_version FROM mfa_recovery_sets WHERE id = %s", (other_id,)
    ) == 7


def test_a_recovery_set_without_a_valid_version_is_refused_by_the_database(env):
    identity = insert_active_identity(env.cursor, "set.invalid@example.com")

    with pytest.raises(AuthStatementError) as error:
        env.call("auth_state", insert_recovery_set, identity["user_id"], 10, -1)

    assert error.value.sqlstate == "23514"
    assert scalar(env.cursor, "SELECT COUNT(*) FROM mfa_recovery_sets") == 0


def make_known_code(env, user_id, material_version):
    # A set of one code with a known digest. Returns the digest.
    ensure_recovery_key_row(env.cursor, material_version)
    set_id, sequence = insert_recovery_set(env.cursor, user_id, 1, material_version)
    digest = token_bytes(32)
    insert_recovery_code(env.cursor, set_id, user_id, digest)
    return digest


@pytest.mark.parametrize("capability", ["auth", "recovery"])
def test_a_code_of_the_current_key_version_is_consumed_once(env, capability):
    identity = insert_active_identity(env.cursor, "consume.current@example.com")
    user_id = identity["user_id"]
    digest = make_known_code(env, user_id, 1)

    first = env.call(capability, consume_recovery_code, digest, user_id, 1)
    second = env.call(capability, consume_recovery_code, digest, user_id, 1)

    assert first is not None
    assert second is None


@pytest.mark.parametrize("capability", ["auth", "recovery"])
def test_a_code_is_refused_when_the_runtime_key_version_is_not_the_one_of_the_set(
    env, capability
):
    identity = insert_active_identity(env.cursor, "consume.wrong@example.com")
    user_id = identity["user_id"]
    digest = make_known_code(env, user_id, 1)

    assert env.call(capability, consume_recovery_code, digest, user_id, 2) is None
    assert scalar(env.cursor, "SELECT COUNT(*) FROM mfa_recovery_code_consumptions") == 0


@pytest.mark.parametrize("capability", ["auth", "recovery"])
def test_a_code_of_a_set_of_an_older_key_is_refused_even_without_a_revocation_marker(
    env, capability
):
    # A rotation of the key revokes every set, but the version alone also
    # keeps the old set out (for example after a restore that lost a marker).
    identity = insert_active_identity(env.cursor, "consume.old@example.com")
    user_id = identity["user_id"]
    digest = make_known_code(env, user_id, 1)
    insert_recovery_digest_key_row(env.cursor, 2)

    assert scalar(env.cursor, "SELECT COUNT(*) FROM mfa_recovery_set_revocations") == 0
    assert env.call(capability, consume_recovery_code, digest, user_id, 1) is None
    assert env.call(capability, consume_recovery_code, digest, user_id, 2) is None


@pytest.mark.parametrize("capability", ["auth", "recovery"])
def test_a_code_is_refused_when_no_key_exists(env, capability):
    identity = insert_active_identity(env.cursor, "consume.nokey@example.com")
    user_id = identity["user_id"]
    ensure_recovery_key_row(env.cursor, 1)
    set_id, sequence = insert_recovery_set(env.cursor, user_id, 1, 1)
    digest = token_bytes(32)
    insert_recovery_code(env.cursor, set_id, user_id, digest)
    env.cursor.execute("DELETE FROM recovery_digest_keys")

    assert env.call(capability, consume_recovery_code, digest, user_id, 1) is None


# 13. THE CLEANUP OF EXPIRED RECORDS


def insert_expired_invitation(cursor, organization_id, admin_id, email):
    invitation_id, digest = insert_invitation(
        cursor, "member", organization_id, email, "worker", admin_id
    )
    expire(cursor, "invitations", invitation_id)
    return invitation_id


def test_expired_lifecycle_records_are_removed_with_their_markers(env):
    organization_id, admin_id = new_organization(env.cursor)
    identity = insert_active_identity(env.cursor, "cleanup.person@example.com", False)
    user_id = identity["user_id"]
    session_id = insert_session(env.cursor, user_id, token_bytes(32), 1, "aal2", FUTURE)

    loose_id = insert_expired_invitation(env.cursor, organization_id, admin_id, "loose@example.com")
    guarded_id = insert_expired_invitation(
        env.cursor, organization_id, admin_id, "guarded@example.com"
    )
    released_id = insert_expired_invitation(
        env.cursor, organization_id, admin_id, "released@example.com"
    )
    fresh_id, fresh_digest = insert_invitation(
        env.cursor, "member", organization_id, "fresh@example.com", "worker", admin_id
    )

    activation_query = (
        "INSERT INTO account_activations (user_id, invitation_id, process_digest, "
        "auth_generation, credential_id, credential_version, issued_at, expires_at) "
        "VALUES (%s, %s, %s, 1, %s, %s, %s, %s) RETURNING id"
    )
    now = utc_now()
    # An activation that has not expired keeps its (expired) invitation
    env.cursor.execute(
        activation_query,
        (user_id, guarded_id, token_bytes(32), identity["credential_id"],
         identity["credential_version"], now, FUTURE),
    )
    # An expired activation goes with its invitation
    env.cursor.execute(
        activation_query,
        (user_id, released_id, token_bytes(32), identity["credential_id"],
         identity["credential_version"], now - timedelta(days=20), now - timedelta(days=10)),
    )
    released_activation_id = env.cursor.fetchone()[0]
    env.cursor.execute(
        "INSERT INTO account_activation_completions (activation_id) VALUES (%s)",
        (released_activation_id,),
    )

    # Resets and proofs: one expired and one fresh of each
    for expires_at in (now - timedelta(days=10), FUTURE):
        issued_at = now - timedelta(days=20)
        env.cursor.execute(
            "INSERT INTO password_resets (user_id, request_digest, auth_generation, "
            "credential_id, credential_version, issued_at, expires_at) "
            "VALUES (%s, %s, 1, %s, %s, %s, %s) RETURNING id",
            (user_id, token_bytes(32), identity["credential_id"],
             identity["credential_version"], issued_at, expires_at),
        )
        reset_id = env.cursor.fetchone()[0]
        env.cursor.execute(
            "INSERT INTO password_reset_consumptions (reset_id) VALUES (%s)", (reset_id,)
        )
        env.cursor.execute(
            "INSERT INTO step_up_proofs (user_id, session_id, purpose, proof_digest, "
            "auth_generation, credential_id, credential_version, issued_at, expires_at) "
            "VALUES (%s, %s, 'mfa-change', %s, 1, %s, %s, %s, %s) RETURNING id",
            (user_id, session_id, token_bytes(32), identity["credential_id"],
             identity["credential_version"], issued_at, expires_at),
        )
        proof_id = env.cursor.fetchone()[0]
        env.cursor.execute(
            "INSERT INTO step_up_proof_consumptions (proof_id) VALUES (%s)", (proof_id,)
        )

    counts = env.call("auth_maintenance", delete_expired_lifecycle_records, utc_now(), 100)

    assert counts == {
        "account_activations": 1,
        "invitations": 2,
        "password_resets": 1,
        "step_up_proofs": 1,
    }

    # The loose one and the released one are gone. The guarded one and the
    # fresh one stay.
    remaining = rows(env.cursor, "SELECT id FROM invitations ORDER BY id")
    assert remaining == [(guarded_id,), (fresh_id,)]
    assert scalar(env.cursor, "SELECT COUNT(*) FROM account_activations") == 1
    assert scalar(env.cursor, "SELECT COUNT(*) FROM account_activation_completions") == 0
    assert scalar(env.cursor, "SELECT COUNT(*) FROM password_resets") == 1
    assert scalar(env.cursor, "SELECT COUNT(*) FROM password_reset_consumptions") == 1
    assert scalar(env.cursor, "SELECT COUNT(*) FROM step_up_proofs") == 1
    assert scalar(env.cursor, "SELECT COUNT(*) FROM step_up_proof_consumptions") == 1


def test_the_cleanup_removes_at_most_one_batch_of_each_kind(env):
    organization_id, admin_id = new_organization(env.cursor)
    for index in range(3):
        insert_expired_invitation(
            env.cursor, organization_id, admin_id, "batch" + str(index) + "@example.com"
        )

    first = env.call("auth_maintenance", delete_expired_lifecycle_records, utc_now(), 2)
    second = env.call("auth_maintenance", delete_expired_lifecycle_records, utc_now(), 2)

    assert first["invitations"] == 2
    assert second["invitations"] == 1
    assert scalar(env.cursor, "SELECT COUNT(*) FROM invitations") == 0


def test_the_retention_cutoff_comes_from_the_database_clock(env):
    cutoff = env.call("auth_maintenance", select_lifecycle_cutoff, 3600)

    database_now = scalar(env.cursor, "SELECT CURRENT_TIMESTAMP AT TIME ZONE 'UTC'")

    assert cutoff.tzinfo is None
    elapsed = database_now - cutoff
    assert timedelta(seconds=3600) <= elapsed < timedelta(seconds=3600 + 60)


def test_expired_sessions_are_removed_in_bounded_batches_and_live_ones_stay(env):
    identity = insert_active_identity(env.cursor, "cleanup.sessions@example.com", False)
    user_id = identity["user_id"]
    expired_ids = []
    for index in range(3):
        session_id = insert_session(env.cursor, user_id, token_bytes(32), 1, "aal2", FUTURE)
        expire_session(env.cursor, session_id)
        expired_ids.append(session_id)
    live_id = insert_session(env.cursor, user_id, token_bytes(32), 1, "aal2", FUTURE)

    first = env.call("auth_maintenance", delete_expired_auth_records, 2)
    second = env.call("auth_maintenance", delete_expired_auth_records, 2)
    third = env.call("auth_maintenance", delete_expired_auth_records, 2)

    assert first == {"sessions": 2, "one_time_tokens": 0}
    assert second == {"sessions": 1, "one_time_tokens": 0}
    assert third == {"sessions": 0, "one_time_tokens": 0}
    assert rows(env.cursor, "SELECT id FROM sessions ORDER BY id") == [(live_id,)]


# CHANGED (F36): the unbounded run ("None means no limit") was removed, so
# the former test test_expired_auth_records_without_a_bound_are_all_removed
# now uses a bound above the number of expired rows.
def test_a_bound_above_the_expired_rows_removes_them_all(env):
    identity = insert_active_identity(env.cursor, "cleanup.unbounded@example.com", False)
    for index in range(3):
        session_id = insert_session(
            env.cursor, identity["user_id"], token_bytes(32), 1, "aal2", FUTURE
        )
        expire_session(env.cursor, session_id)

    removed = env.call("auth_maintenance", delete_expired_auth_records, 10)

    assert removed == {"sessions": 3, "one_time_tokens": 0}


# F36 (DSQL-LIVE-03R): the step-up proofs of an expired session are removed
# first and in bounded batches; a session goes only when none is left, and
# the proofs of a live session are never touched.
def insert_proofs(env, identity, session_id, count):
    now = utc_now()
    for index in range(count):
        env.cursor.execute(
            "INSERT INTO step_up_proofs (user_id, session_id, purpose, proof_digest, "
            "auth_generation, credential_id, credential_version, issued_at, expires_at) "
            "VALUES (%s, %s, 'mfa-change', %s, 1, %s, %s, %s, %s)",
            (identity["user_id"], session_id, token_bytes(32), identity["credential_id"],
             identity["credential_version"], now - timedelta(minutes=5), FUTURE),
        )


def proofs_of(env, session_id):
    return scalar(env.cursor, "SELECT COUNT(*) FROM step_up_proofs WHERE session_id = %s", (session_id,))


def test_the_proofs_of_an_expired_session_go_first_and_live_ones_stay(env):
    identity = insert_active_identity(env.cursor, "cleanup.drain@example.com", False)
    user_id = identity["user_id"]
    expired_id = insert_session(env.cursor, user_id, token_bytes(32), 1, "aal2", FUTURE)
    insert_proofs(env, identity, expired_id, 3)
    expire_session(env.cursor, expired_id)
    live_id = insert_session(env.cursor, user_id, token_bytes(32), 1, "aal2", FUTURE)
    insert_proofs(env, identity, live_id, 2)

    # batch 2: two proofs of the expired session go, the session stays
    first = env.call("auth_maintenance", delete_expired_auth_records, 2)
    assert first == {"sessions": 0, "one_time_tokens": 0}
    assert proofs_of(env, expired_id) == 1

    # the last proof goes, then the session in the same call
    second = env.call("auth_maintenance", delete_expired_auth_records, 2)
    assert second == {"sessions": 1, "one_time_tokens": 0}
    assert proofs_of(env, expired_id) == 0
    assert rows(env.cursor, "SELECT id FROM sessions ORDER BY id") == [(live_id,)]
    assert proofs_of(env, live_id) == 2


def test_auth_maintenance_cannot_read_a_proof_digest(env):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        env.call("auth_maintenance", read_proof_digests)


def read_proof_digests(cursor):
    cursor.execute("SELECT proof_digest FROM step_up_proofs")
    return cursor.fetchall()


class NoStatementAuthCursor:
    # Fails the test if any statement is sent
    def execute(self, query, parameters=()):
        raise AssertionError("no statement may be sent")


@pytest.mark.parametrize(
    "batch_size",
    [None, 0, -1, True, False, 1.0, "10"],
    ids=["none", "zero", "negative", "true", "false", "float", "text"],
)
def test_an_invalid_batch_size_is_refused_before_any_statement(batch_size):
    with pytest.raises(ValueError) as raised:
        delete_expired_auth_records(NoStatementAuthCursor(), batch_size)

    assert str(raised.value) == "batch_size must be an int of at least 1"


def test_the_batch_size_is_required():
    with pytest.raises(TypeError):
        delete_expired_auth_records(NoStatementAuthCursor())


def test_a_valid_batch_size_is_sent_as_the_limit_of_every_statement():
    # RecordingCursor (section 5) answers every statement with one row.
    # F36: the step-up proofs of expired sessions are removed first.
    cursor = RecordingCursor()

    assert delete_expired_auth_records(cursor, 1) == {"sessions": 1, "one_time_tokens": 1}
    parameters = []
    for query, values in cursor.statements:
        assert "LIMIT %s" in query
        parameters.append(values)
    assert parameters == [(1,), (1,), (1,)]
    assert "DELETE FROM step_up_proofs" in cursor.statements[0][0]


# 9. THE STATUS OF THE SECOND FACTOR (SEC-V1-04, P4)


def ensure_recovery_key_row(cursor, material_version):
    # The key row of one material version (the current version of the key
    # table is the highest one).
    count = scalar(
        cursor,
        "SELECT COUNT(*) FROM recovery_digest_keys WHERE material_version = %s",
        (material_version,),
    )
    if count == 0:
        insert_recovery_digest_key_row(cursor, material_version)


def make_recovery_codes(cursor, user_id, count, material_version=1):
    # A set with count unused codes (random digests: no code is known). Returns
    # the id of the set and the ids of its codes. The set is made under the key
    # of the given material version, and that key row exists.
    ensure_recovery_key_row(cursor, material_version)
    set_id, sequence = insert_recovery_set(cursor, user_id, count, material_version)
    code_ids = []
    for index in range(count):
        insert_recovery_code(cursor, set_id, user_id, token_bytes(32))
    for row in rows(cursor, "SELECT id FROM mfa_recovery_codes WHERE set_id = %s ORDER BY id", (set_id,)):
        code_ids.append(row[0])
    return set_id, code_ids


def test_the_mfa_status_shows_an_active_authenticator_and_no_codes(env):
    identity = insert_active_identity(env.cursor, "status.active@example.com")

    status = env.call("auth", select_mfa_status, identity["user_id"])

    assert status == {"authenticator_active": True, "recovery_codes_remaining": 0}


def test_the_mfa_status_of_an_account_without_an_authenticator(env):
    identity = insert_active_identity(env.cursor, "status.none@example.com", False)

    status = env.call("auth", select_mfa_status, identity["user_id"])

    assert status == {"authenticator_active": False, "recovery_codes_remaining": 0}


def test_a_revoked_authenticator_is_not_active(env):
    identity = insert_active_identity(env.cursor, "status.revoked@example.com")
    revoked = insert_mfa_authenticator_revocation(
        env.cursor, identity["authenticator_id"], identity["user_id"]
    )
    assert revoked is not None

    status = env.call("auth", select_mfa_status, identity["user_id"])

    assert status["authenticator_active"] is False


def test_the_mfa_status_counts_only_the_unused_codes_of_the_current_set(env):
    identity = insert_active_identity(env.cursor, "status.codes@example.com")
    user_id = identity["user_id"]
    old_set, old_codes = make_recovery_codes(env.cursor, user_id, 3)
    env.cursor.execute(
        "INSERT INTO mfa_recovery_code_consumptions (code_id) VALUES (%s)", (old_codes[0],)
    )

    assert env.call("auth", select_mfa_status, user_id)["recovery_codes_remaining"] == 2

    # A new set revokes the older one: only its codes count
    new_set, new_codes = make_recovery_codes(env.cursor, user_id, 4)
    revoke_older_recovery_sets(env.cursor, user_id, new_set)

    assert env.call("auth", select_mfa_status, user_id)["recovery_codes_remaining"] == 4


def test_the_mfa_status_counts_no_code_of_a_set_of_an_older_key_version(env):
    # SEC-V1-04 review: a code of a set that was made under another key
    # version than the current one can no longer be redeemed, so it is not
    # counted as a remaining code (also if no revocation marker exists).
    identity = insert_active_identity(env.cursor, "status.version@example.com")
    user_id = identity["user_id"]
    make_recovery_codes(env.cursor, user_id, 3, material_version=1)

    assert env.call("auth", select_mfa_status, user_id)["recovery_codes_remaining"] == 3

    insert_recovery_digest_key_row(env.cursor, 2)

    assert env.call("auth", select_mfa_status, user_id)["recovery_codes_remaining"] == 0

    make_recovery_codes(env.cursor, user_id, 4, material_version=2)

    assert env.call("auth", select_mfa_status, user_id)["recovery_codes_remaining"] == 4


def test_the_mfa_status_of_one_account_never_counts_another_account(env):
    first = insert_active_identity(env.cursor, "status.first@example.com")
    second = insert_active_identity(env.cursor, "status.second@example.com")
    make_recovery_codes(env.cursor, first["user_id"], 5)

    assert env.call("auth", select_mfa_status, first["user_id"])["recovery_codes_remaining"] == 5
    assert env.call("auth", select_mfa_status, second["user_id"])["recovery_codes_remaining"] == 0


def test_the_mfa_status_reads_ids_and_markers_only(env):
    # The statement runs as the "auth" account: it has no privilege on the seed
    # envelope or on the digests, so a statement that read them would fail
    identity = insert_active_identity(env.cursor, "status.columns@example.com")
    make_recovery_codes(env.cursor, identity["user_id"], 2)

    status = env.call("auth", select_mfa_status, identity["user_id"])

    assert sorted(status.keys()) == ["authenticator_active", "recovery_codes_remaining"]
