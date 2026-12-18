"""Independent attack tests of the definer functions: races, stale snapshots
and the frozen transaction clock (SEC-V1-04D, groups F, H1, H2 and P).

Written by a test engineer who did not write the implementation. Threat
model: the attacker holds the "activation" runtime database credential and has
a direct SQL connection. It chooses the isolation level, the order and the
timing of its statements, and it COMMITS results that the application would
refuse. Every attack statement runs as a real login role with exactly the
activation grants (fixture runtime_roles), never as a superuser or the table
owner. The table owner only sets up, models time and holds locks. Operator
steps use the production OperatorCommands, admin steps the production
services, each on its own connection.

Determinism: no sleep decides an order. A test waits until the database
itself reports the waiting session (the activity view of this database and
pg_blocking_pids: wait_for_blocked_calls and wait_for_sessions_behind), with a
time limit. Threads are always joined and connections closed in finally
blocks. Roles and databases are random (xdist-safe).

SEC-V1-04D-R1 changed the lock order: a member redemption and a member
acceptance now write the platform guard FIRST, like the completion, and every
change that can turn their evidence false writes a row that the call also
writes before it decides. So F-04D-1 and F-04D-2 are fixed and their tests
assert the secure behaviour. F-04D-5 is fixed at service level (a bounded lock
wait); what raw SQL can still do is pinned as a residual.

Characterization tests. A weakness that is confirmed but not fixed is pinned by
a test whose name contains "currently". It asserts the observed value against
a named module constant F04D_n_OBSERVED_* (or F04D_n_RESIDUAL_* for a residual
that stays after a fix); the secure value is in the comment next to it, and the
same test also asserts at least one invariant in the secure direction. A green
run is not an acceptance.

- F-04D-1 (group F, fixed): a member redemption paused inside the adoption
  window (READ COMMITTED) holds the platform guard, so a quarantine or the
  deactivation of the inviter WAITS behind it. The call then commits a valid
  redemption and the command runs after it. A command that committed first
  gives a refused call with no adoption row at all.
- F-04D-2 (group H1, fixed): under REPEATABLE READ or SERIALIZABLE a stale
  snapshot is refused with exactly 40001 for a member redemption or acceptance
  after a quarantine or the deactivation of the inviter: the call's first
  statement writes the platform guard that those commands write. READ COMMITTED
  (a fresh snapshot) is the control.
- F-04D-3 (group H2, fixed in SEC-V1-04D-R2): CURRENT_TIMESTAMP is fixed at
  the start of the caller's transaction, so an invitation, a process or an
  enrollment that expired on the real clock after that moment used to be
  accepted. Every expiry and the TOTP window now compare with ONE
  clock_timestamp() reading taken after the locks, so these tests assert the
  secure value (a committed NULL and an unchanged database). Nothing bounds
  the transaction (INFO: no timeout is in effect for the activation role, and
  the timeouts are user settings that the session itself can change). The
  attacks that wait for a lock past the expiry, the TOTP window rollover and
  the exact boundary are in tests/test_fresh_clock_attacks.py.
- F-04D-5 (group P, fixed at service level, residual in raw SQL): the services
  set a transaction-local lock_timeout before each definer call and map 55P03
  to a generic 503, so a legitimate call never waits for an uncommitted inert
  users row or for a held platform guard longer than the bound. Raw SQL of the
  activation role ignores that bound (F04D_5_RESIDUAL_*): the lock chain behind
  an uncommitted inert row, and any existing invitation token that lets the
  role hold the global guard in an open transaction. Not accepted; the
  production controls are in the handover.
- F-04D-6 (group H2, fixed in SEC-V1-04D-R2): the same frozen clock let an
  acceptance with an invitation or a session that expired after the
  transaction start write a final membership. It is refused now.

F-04D-4 and F-04D-7 to F-04D-9 are in tests/test_definer_boundary_attacks.py.

Not testable here, separate verification requirements (never claimed by a
green run): the content of the server log (logging_collector is off),
pg_stat_statements (not preloaded), a positive verify-full TLS connection,
pgaudit, dsql_audit and Aurora DSQL.

All data is synthetic.
"""

import time
from datetime import timedelta
from secrets import token_bytes

import psycopg
import pytest
from psycopg import sql

from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.database.repositories.call_accept_invitation import call_accept_invitation
from carelog.database.repositories.call_complete_account_activation import (
    call_complete_account_activation,
)
from tests.legacy_activation_matrix import call_legacy_redemption
from tests.document_support import PINS, acknowledgements, install_test_documents
from carelog.database.repositories.call_redeem_invitation import call_redeem_invitation as call_documented_redemption
from carelog.database.repositories.delete_expired_lifecycle_records import (
    delete_expired_lifecycle_records,
)
from carelog.database.repositories.insert_mfa_authenticator_revocation import (
    insert_mfa_authenticator_revocation,
)
from carelog.database.repositories.insert_session import insert_session
from carelog.notifications.delivery import LifecycleNotifier
from carelog.security import account_activation
from carelog.security import operator_commands
from carelog.security.account_fences import bump_security_fences
from carelog.security.lifecycle_policy import DEVELOPMENT_LIFECYCLE_TOKEN_POLICY
from carelog.security.operator_commands import CODE_DONE
from carelog.security.operator_commands import CODE_UNAVAILABLE
from carelog.security.operator_commands import EXIT_DONE
from carelog.security.operator_commands import EXIT_UNAVAILABLE
from carelog.security.operator_commands import OperatorCommands
from carelog.security.password_policy import DEFAULT_BLOCKLIST
from carelog.security.session_service import UNAVAILABLE_DATABASE
from carelog.security.session_service import SessionUnavailableError
from carelog.security.session_service import revoke_session
from carelog.security.tokens import decode_token
from carelog.security.tokens import generate_token
from carelog.security.tokens import hash_token
from carelog.services.invitations import revoke_invitation
from carelog.services.organizations import set_organization_active
from carelog.services.users import deactivate_user
from carelog.services.users import update_user
from tests.api.auth_http_support import ORIGIN
from tests.legacy_activation_matrix import LEGACY_ACTIVATION
from tests.lifecycle_attack_support import OUTCOME_NULL
from tests.lifecycle_attack_support import OUTCOME_VALUE
from tests.lifecycle_attack_support import RoleSession
from tests.lifecycle_attack_support import RowLockHolder
from tests.lifecycle_attack_support import SessionCallAction
from tests.lifecycle_attack_support import call_outcome
from tests.lifecycle_attack_support import changed_tables
from tests.lifecycle_attack_support import count_rows
from tests.lifecycle_attack_support import database_snapshot
from tests.lifecycle_attack_support import definer_lab
from tests.lifecycle_attack_support import hold_organization_row
from tests.lifecycle_attack_support import hold_platform_guard
from tests.lifecycle_attack_support import join_workers
from tests.lifecycle_attack_support import role_setting_names
from tests.lifecycle_attack_support import row_is_locked
from tests.lifecycle_attack_support import sessions_behind
from tests.lifecycle_attack_support import start_worker
from tests.lifecycle_attack_support import wait_for_blocked_calls
from tests.lifecycle_attack_support import wait_for_sessions_behind
from tests.postgres_helpers import insert_invitation
from tests.postgres_helpers import insert_membership
from tests.postgres_helpers import insert_recovery_digest_key_row
from tests.postgres_helpers import insert_user
from tests.postgres_helpers import make_access
from tests.security.test_operator_commands import SCOPE_ID
from tests.security.test_operator_commands import SyntheticKeyProvider
from tests.security.test_rate_limiter_unit import FakeStore
from tests.security.test_rate_limiter_unit import make_limiter
from tests.security.test_rate_limiter_unit import make_source
from tests.test_account_lifecycle_repositories import DISPLAY_NAME
from tests.test_account_lifecycle_repositories import FUTURE
from tests.test_account_lifecycle_repositories import PROCESS_LIFETIME
from tests.test_account_lifecycle_repositories import VERIFIER
from tests.test_account_lifecycle_repositories import acceptance_setup
from tests.test_account_lifecycle_repositories import activation_setup
from tests.test_account_lifecycle_repositories import app_env
from tests.test_account_lifecycle_repositories import completion_arguments
from tests.test_account_lifecycle_repositories import completion_setup
from tests.test_account_lifecycle_repositories import current_step
from tests.test_account_lifecycle_repositories import expire
from tests.test_account_lifecycle_repositories import insert_inert_pending_row
from tests.test_account_lifecycle_repositories import insert_pending_authenticator
from tests.test_account_lifecycle_repositories import membership_of
from tests.test_account_lifecycle_repositories import new_organization
from tests.test_account_lifecycle_repositories import new_token
from tests.test_account_lifecycle_repositories import redeem_arguments
from tests.test_account_lifecycle_repositories import redemption_setup
from tests.test_account_lifecycle_repositories import revoke_invitation as revoke_invitation_row
from tests.test_account_lifecycle_repositories import rows
from tests.test_account_lifecycle_repositories import scalar
from tests.test_account_lifecycle_repositories import user_id_of
from tests.test_auth_runtime_roles import runtime_roles
from tests.test_lifecycle_concurrency import Action
from tests.test_lifecycle_concurrency import make_operator
from tests.test_postgres_permissions import app_database
from tests.test_redemption_adoption_attacks import INVITED_EMAIL
from tests.test_redemption_adoption_attacks import NO_ADOPTION
from tests.test_redemption_adoption_attacks import REDEEMER_NAME
from tests.test_redemption_adoption_attacks import SQUATTED_SPELLING
from tests.test_redemption_adoption_attacks import SQUATTER_NAME
from tests.test_redemption_adoption_attacks import SQUATTER_ROLE
from tests.test_redemption_adoption_attacks import VALID_LIFETIME
from tests.test_redemption_adoption_attacks import adoption_rows
from tests.test_redemption_adoption_attacks import arrange_invitation
from tests.test_redemption_adoption_attacks import invitation_state
from tests.test_redemption_adoption_attacks import seed_the_historical_inert_row
from tests.test_redemption_adoption_attacks import users_row

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, app_env, definer_lab, runtime_roles)

REFERENCE = "ATTACK-04D-1"

# The addresses of the setup helpers: the admin of new_organization (the
# inviter), the invitee of redemption_setup and completion_setup, and the
# acceptor of acceptance_setup
INVITER_EMAIL = "repository.admin@example.com"
INVITED_PERSON_EMAIL = "invited.person@example.com"
ACCEPTOR_EMAIL = "member.person@example.com"
SECOND_ADMIN_EMAIL = "second.admin@example.com"
UNFENCED_EMAIL = "unfenced.inert@example.com"
BOOTSTRAP_EMAIL = "first.platform.user@example.com"
BOOTSTRAP_SPELLING = "First.Platform.User@Example.com"
BYSTANDER_EMAIL = "bystander@example.com"
LATE_INVITEE_EMAIL = "late.invitee@example.com"
LATE_INVITEE_SPELLING = "Late.Invitee@Example.com"
REVOKED_INVITEE_EMAIL = "revoked.invitee@example.com"
ATTACKER_INVITEE_EMAIL = "attacker.invitee@example.com"

# The top-level call text of each definer function in the activity view
REDEEM_CALL = "carelog_definer.redeem_invitation("
ACCEPT_CALL = "carelog_definer.accept_invitation("

SERIALIZATION_FAILURE = "40001"
UNIQUE_VIOLATION = "23505"
IN_FAILED_TRANSACTION = "25P02"
LOCK_NOT_AVAILABLE = "55P03"
INSUFFICIENT_PRIVILEGE = "42501"


# HELPERS


def new_code_digests():
    digests = []
    for index in range(3):
        digests.append(token_bytes(32))
    return digests


def add_second_admin(cursor, organization_id):
    # Another active admin of the organization: the actor that demotes the
    # inviter or ends its membership (the services refuse the last admin and
    # a self-deactivation)
    second_admin_id = insert_user(cursor, SECOND_ADMIN_EMAIL, "admin")
    insert_membership(cursor, organization_id, second_admin_id, "admin")
    return second_admin_id


def use_app_services(monkeypatch, connect_as_app):
    # The users and organizations services open their connections through
    # get_postgres_connection: here the real application account
    monkeypatch.setattr("carelog.services.users.get_postgres_connection", connect_as_app)
    monkeypatch.setattr(
        "carelog.services.organizations.get_postgres_connection", connect_as_app
    )


def make_rotating_operator(lab):
    # The production operator commands with a synthetic key provider, so the
    # recovery digest key can be rotated as well
    return OperatorCommands(
        lab.roles.connect("operator"),
        notifier=LifecycleNotifier(lab.mailbox, ORIGIN),
        key_provider=SyntheticKeyProvider(),
        scope_id=SCOPE_ID,
    )


def assert_done(result):
    assert result.code == CODE_DONE
    assert result.exit_code == EXIT_DONE


# The admin changes of the production services, and what each one returns
ADMIN_CHANGE_RESULTS = {
    "member_revocation": "revoked",
    "inviter_demotion": True,
    "inviter_membership_end": True,
    "organization_deactivation": True,
}


def run_admin_change(change, context):
    organization_id = context["organization_id"]
    if change == "member_revocation":
        return revoke_invitation(
            make_access(context["admin_id"], organization_id),
            context["invitation_id"],
            connect=context["connect_as_app"],
        )
    if change == "inviter_demotion":
        return update_user(
            make_access(context["second_admin_id"], organization_id),
            context["admin_id"],
            {"role": "worker"},
        )
    if change == "inviter_membership_end":
        return deactivate_user(
            make_access(context["second_admin_id"], organization_id), context["admin_id"]
        )
    if change == "organization_deactivation":
        return set_organization_active(organization_id, False)
    raise AssertionError("unknown admin change")


OPERATOR_CHANGES = (
    "quarantine",
    "inviter_deactivation",
    "acceptor_deactivation",
    "identity_deactivation",
    "bootstrap_revocation",
)


def run_operator_change(commands, change, context):
    if change == "quarantine":
        return commands.quarantine_lifecycle_after_restore(REFERENCE)
    if change == "inviter_deactivation":
        return commands.deactivate_account(REFERENCE, INVITER_EMAIL)
    if change == "acceptor_deactivation":
        return commands.deactivate_account(REFERENCE, ACCEPTOR_EMAIL)
    if change == "identity_deactivation":
        return commands.deactivate_account(REFERENCE, INVITED_PERSON_EMAIL)
    if change == "bootstrap_revocation":
        return commands.revoke_invitation(REFERENCE, context["invitation_id"])
    raise AssertionError("unknown operator change")


def change_context(lab, runtime_roles, change, setup, app=None, monkeypatch=None):
    # Everything the change of another actor needs, made BEFORE the stale
    # transaction of the attacker starts (roles, a second admin, the service
    # wiring), so the transaction misses only the change itself.
    context = {
        "organization_id": setup["organization_id"],
        "admin_id": setup["admin_id"],
        "invitation_id": setup["invitation_id"],
    }
    if change in OPERATOR_CHANGES:
        context["operator"] = make_operator(lab, runtime_roles)
    elif change == "session_revoked":
        context["session_token"] = setup["session_token"]
        lab.roles.connect("auth")
    else:
        app_cursor, connect_as_app = app
        context["connect_as_app"] = connect_as_app
        context["second_admin_id"] = add_second_admin(lab.cursor, setup["organization_id"])
        use_app_services(monkeypatch, connect_as_app)
    return context


def commit_change(lab, change, context):
    # The change of another actor, committed on its own connection
    if change in OPERATOR_CHANGES:
        assert_done(run_operator_change(context["operator"], change, context))
    elif change == "session_revoked":
        # The logout path: it writes the account fence of the session's user
        # first (bump_session_account_fence), then the revocation marker
        revoked = revoke_session(context["session_token"], lab.roles.connect("auth"))
        assert revoked is True
    else:
        change_result = run_admin_change(change, context)
        assert change_result == ADMIN_CHANGE_RESULTS[change]


def acceptance_with_known_session(cursor):
    # acceptance_setup plus a second session whose token is known, so the
    # logout path (revoke_session) can end it. The acceptance uses it.
    setup = acceptance_setup(cursor)
    session_token = generate_token()
    setup["session_token"] = session_token
    setup["session_digest"] = hash_token(session_token, purpose="session")
    setup["session_id"] = insert_session(
        cursor, setup["user_id"], setup["session_digest"], 1, "aal2", FUTURE
    )
    return setup


def acceptance_arguments(setup):
    return (setup["token"], setup["user_id"], setup["session_digest"])


# THE IDENTITY OF AN ADDRESS


def leftover_rows(cursor, user_id):
    # The adoption rows of the identity: (table, fence version) and
    # (table, generation)
    found = adoption_rows(cursor, user_id)
    leftover = []
    for row in found["account_fences"]:
        leftover.append(("account_fences", row[1]))
    for row in found["account_auth_state"]:
        leftover.append(("account_auth_state", row[1]))
    return sorted(leftover)


def redemption_rows(cursor, user_id):
    # Every row of the identity that a redemption writes, as a set
    found = set()
    for row in rows(
        cursor, "SELECT fence_version FROM account_fences WHERE user_id = %s", (user_id,)
    ):
        found.add(("account_fences", row[0]))
    for row in rows(
        cursor, "SELECT auth_generation FROM account_auth_state WHERE user_id = %s", (user_id,)
    ):
        found.add(("account_auth_state", row[0]))
    for row in rows(
        cursor,
        "SELECT version, verifier_format FROM password_credentials WHERE user_id = %s",
        (user_id,),
    ):
        found.add(("password_credentials", row[0], row[1]))
    for row in rows(
        cursor,
        "SELECT invitation_id, mode FROM invitation_consumptions WHERE user_id = %s",
        (user_id,),
    ):
        found.add(("invitation_consumptions", row[0], row[1]))
    for row in rows(
        cursor,
        "SELECT invitation_id, auth_generation FROM account_activations WHERE user_id = %s",
        (user_id,),
    ):
        found.add(("account_activations", row[0], row[1]))
    return found


def reachable_redemption_rows(invitation_id):
    # The reachable state "a valid redemption committed just before the
    # operator command": it adopted the inert row (generation 1, and a fence
    # at its initial version 0: the adoption is part of the decision
    # statement, which runs after the statement that bumps an existing
    # fence), and its process belongs to generation 2.
    return {
        ("account_fences", 0),
        ("account_auth_state", 1),
        ("account_auth_state", 2),
        ("password_credentials", 1, "argon2id"),
        ("invitation_consumptions", invitation_id, "redemption"),
        ("account_activations", invitation_id, 2),
    }


EVIDENCE_TABLES = (
    "password_credentials",
    "account_activations",
    "invitation_consumptions",
    "organization_memberships",
    "platform_permissions",
    "sessions",
)

NO_EVIDENCE = [0, 0, 0, 0, 0, 0]


def evidence_counts(cursor, user_id):
    counts = []
    for table in EVIDENCE_TABLES:
        counts.append(
            scalar(
                cursor,
                sql.SQL("SELECT COUNT(*) FROM {} WHERE user_id = %s").format(
                    sql.Identifier(table)
                ),
                (user_id,),
            )
        )
    return counts


def lifecycle_of(cursor, user_id):
    return rows(cursor, "SELECT is_active, lifecycle_state FROM users WHERE id = %s", (user_id,))


def outcome_labels(outcomes):
    labels = []
    for outcome in outcomes:
        labels.append(outcome[0])
    return sorted(labels)


# F. THE F-04B WINDOW (READ COMMITTED) AFTER GUARD-FIRST (SEC-V1-04D-R1)
#
# Why the organization row is NOT the pause: the owner holding that row would
# stop the call in statement 2, before the decision statement exists. Instead
# the owner inserts, in an OPEN transaction, the unique key that the call
# itself is about to insert. Since SEC-V1-04D-R2 the adoption of the inert row
# is part of the ONE decision statement (the CTEs adopted_fence and
# adopted_generation, rooted in the restart), so both pauses are inside that
# statement, after its evidence was decided on its snapshot:
#
# - F1 (fence_insert): account_fences (user_id). The adopted_fence INSERT (a
#   plain INSERT) waits in the unique check, and fails with 23505 if the owner
#   commits instead of rolling back.
# - F2 (generation_insert): account_auth_state (user_id, 1). The
#   adopted_generation INSERT (a plain INSERT) waits in the unique check.
#
# The call writes the platform guard in its first statement, so it already
# holds the guard while it waits. The operator command (quarantine, deactivate
# account) writes the same row first and therefore WAITS behind the paused
# call. The owner then ROLLS BACK, the call goes on and commits a valid
# redemption, and only then does the command run. Before the fix the command
# ran to the end while the call waited, and the refused call still committed
# an adoption row. A refused call never adopts now (the decision is atomic):
# see test_a_redemption_after_a_committed_operator_command_is_refused_without_adoption_rows.

PAUSE_FENCE = "fence_insert"
PAUSE_GENERATION = "generation_insert"
PAUSES = [PAUSE_FENCE, PAUSE_GENERATION]
WINDOW_COMMANDS = ["quarantine", "inviter_deactivation"]

# The tables that change between the setup and the end of the serial order
# "paused redemption, then the operator command": the redemption (the inert
# row is adopted and reset, the process and the credential exist, the
# invitation is consumed) and the guard. The inviter's deactivation also
# changes its membership fence; a quarantine revokes nothing consumed.
SERIALIZED_CHANGED_TABLES = {
    "quarantine": [
        "account_activations",
        "account_auth_state",
        "account_fences",
        "invitation_consumptions",
        "organizations",
        "password_credentials",
        "platform_guard",
        "users",
    ],
    "inviter_deactivation": [
        "account_activations",
        "account_auth_state",
        "account_fences",
        "invitation_consumptions",
        "organization_memberships",
        "organizations",
        "password_credentials",
        "platform_guard",
        "users",
    ],
}

# When the command committed BEFORE the call: the refused call changes only
# the two lock counters that its token reaches (the guard, statement 1, and
# the organization row, statement 2). No adoption row, no other table.
COMMITTED_FIRST_CHANGED_TABLES = ["organizations", "platform_guard"]

# What the committed redemption leaves for the identity (the counts of
# EVIDENCE_TABLES): one credential, one process, one consumption, and no
# membership, platform permission or session
ONE_REDEMPTION = [1, 1, 1, 0, 0, 0]

# The invitation after each command, read by invitation_state: (expired on the
# database clock, revocation markers, consumption markers). The redemption
# consumed it first, so a quarantine revokes nothing.
INVITATION_AFTER_SERIALIZED_COMMAND = (False, 0, 1)


def hold_window(lab, pause, user_id):
    # The owner's open transaction that holds the unique key of the pause
    if pause == PAUSE_FENCE:
        statement = "INSERT INTO account_fences (user_id) VALUES (%s)"
    elif pause == PAUSE_GENERATION:
        statement = "INSERT INTO account_auth_state (user_id, auth_generation) VALUES (%s, 1)"
    else:
        raise AssertionError("unknown pause")
    return RowLockHolder(lab, statement, (user_id,))


def run_window_command(commands, command):
    if command == "quarantine":
        return commands.quarantine_lifecycle_after_restore(REFERENCE)
    if command == "inviter_deactivation":
        return commands.deactivate_account(REFERENCE, INVITER_EMAIL)
    raise AssertionError("unknown window command")


def attacker_redeem_arguments(setting, process_text):
    return (
        decode_token(setting["token"]),
        REDEEMER_NAME,
        VERIFIER,
        hash_token(process_text, purpose="activation"),
        VALID_LIFETIME,
    )


def run_in_window(lab, setting, pause, inert_id, during=None):
    # The attacker's redemption, paused inside the window by the owner's
    # unique key. `during` (an action, or None for the control) runs to the
    # end on its own thread while the call waits. Then the owner rolls back
    # and the attacker commits whatever the call returned.
    session = RoleSession(setting["connect_activation"])
    process_text = generate_token()
    arguments = attacker_redeem_arguments(setting, process_text)
    workers = []
    during_result = None
    still_waiting = None
    holder = None
    try:
        holder = hold_window(lab, pause, inert_id)
        workers.append(start_worker(SessionCallAction(session, call_legacy_redemption, arguments)))
        wait_for_blocked_calls(lab.cursor, 1, REDEEM_CALL, holder.backend_pid)
        if during is not None:
            during_worker = start_worker(during)
            workers.append(during_worker)
            during_result = during_worker.finish()
            still_waiting = sessions_behind(lab.cursor, holder.backend_pid)
    finally:
        if holder is not None:
            holder.abandon()
        join_workers(workers)
        session.close()

    return {
        "call": workers[0].finish(),
        "during": during_result,
        "still_waiting": still_waiting,
        "process_token": decode_token(process_text),
    }


def run_blocked_in_window(lab, setting, pause, inert_id, command):
    # The attacker's redemption, paused inside the window by the owner's
    # unique key, and an operator command that is started while it waits. The
    # command must queue behind the call (it writes the platform guard that
    # the call holds). While both wait, the test records what the database
    # shows: the command is still running and nothing of it is committed.
    # Then the owner rolls back, the call commits its answer, and the command
    # runs to its end.
    session = RoleSession(setting["connect_activation"])
    process_text = generate_token()
    arguments = attacker_redeem_arguments(setting, process_text)
    workers = []
    holder = None
    seen = {}
    try:
        holder = hold_window(lab, pause, inert_id)
        workers.append(start_worker(SessionCallAction(session, call_legacy_redemption, arguments)))
        wait_for_blocked_calls(lab.cursor, 1, REDEEM_CALL, holder.backend_pid)
        command_worker = start_worker(command)
        workers.append(command_worker)
        # The command waits for the guard row of the paused call: two sessions
        # are behind the holder, and the command is directly behind the call
        wait_for_sessions_behind(lab.cursor, 2, holder.backend_pid)
        wait_for_sessions_behind(lab.cursor, 1, session.backend_pid)
        seen["command_running"] = command_worker.thread.is_alive()
        seen["waiting"] = sessions_behind(lab.cursor, holder.backend_pid)
        seen["invitation"] = invitation_state(lab.cursor, setting["invitation_id"])
        seen["inviter_active"] = scalar(
            lab.cursor, "SELECT is_active FROM users WHERE id = %s", (setting["admin_id"],)
        )
        seen["adoption"] = adoption_rows(lab.cursor, inert_id)
    finally:
        if holder is not None:
            holder.abandon()
        join_workers(workers)
        session.close()

    return {
        "call": workers[0].finish(),
        "command": workers[1].finish(),
        "seen": seen,
        "process_token": decode_token(process_text),
    }


def assert_cleanup_keeps_the_leftover(lab, inert_id):
    # E4: the cleanup of the lifecycle records (auth_maintenance) removes
    # expired invitations, processes, resets and proofs, never a users row.
    # An inert row that a refused call left alone is handled exactly like an
    # unfenced inert row: both stay. Both rows are historical rows of an older
    # installation, seeded by the owner (the activation account cannot insert
    # a users row since SEC-V1-04D-R1B). The address stays reserved for an
    # unbounded time; it ends only when a valid redemption restarts the
    # identity (E3).
    cursor = lab.cursor
    insert_inert_pending_row(cursor, UNFENCED_EMAIL, SQUATTER_NAME, SQUATTER_ROLE)
    unfenced_id = user_id_of(cursor, UNFENCED_EMAIL)
    fenced_before = (users_row(cursor, inert_id), adoption_rows(cursor, inert_id))
    unfenced_before = (users_row(cursor, unfenced_id), adoption_rows(cursor, unfenced_id))

    removed = lab.env.call("auth_maintenance", delete_expired_lifecycle_records, FUTURE, 100)

    # The revoked invitation of the address is gone, both users rows stay
    assert removed["invitations"] == 1
    assert removed["account_activations"] == 0
    assert (users_row(cursor, inert_id), adoption_rows(cursor, inert_id)) == fenced_before
    assert (users_row(cursor, unfenced_id), adoption_rows(cursor, unfenced_id)) == unfenced_before


def assert_a_valid_invitation_restarts_the_leftover(lab, inert_id):
    # E3: a later VALID member invitation of the address (another
    # organization, active admin) redeems: the same identity is reused with a
    # correct generation sequence (generation 1 exists or is adopted, the
    # process belongs to generation 2), the name and the role come from the
    # redemption, and the activation completes with exactly one membership,
    # in the inviting organization.
    cursor = lab.cursor
    organization_id, admin_id = new_organization(cursor, "Second organization", SECOND_ADMIN_EMAIL)
    token_text, token, digest = new_token("invitation")
    insert_invitation(
        cursor, "member", organization_id, INVITED_EMAIL, "worker", admin_id, token_digest=digest
    )
    process_text, process_token, process_digest = new_token("activation")

    activation_id = lab.env.call(
        LEGACY_ACTIVATION,
        call_legacy_redemption,
        token,
        DISPLAY_NAME,
        VERIFIER,
        process_digest,
        PROCESS_LIFETIME,
    )

    assert activation_id is not None
    assert rows(
        cursor,
        "SELECT user_id, auth_generation FROM account_activations WHERE id = %s",
        (activation_id,),
    ) == [(inert_id, 2)]
    assert rows(
        cursor,
        "SELECT auth_generation FROM account_auth_state WHERE user_id = %s "
        "ORDER BY auth_generation",
        (inert_id,),
    ) == [(1,), (2,)]
    assert rows(
        cursor,
        "SELECT email, display_name, role, is_active, lifecycle_state FROM users WHERE id = %s",
        (inert_id,),
    ) == [(INVITED_EMAIL, DISPLAY_NAME, "worker", False, "pending")]

    authenticator_id = insert_pending_authenticator(cursor, inert_id)
    insert_recovery_digest_key_row(cursor)
    completed = lab.env.call(
        LEGACY_ACTIVATION,
        call_complete_account_activation,
        process_token,
        authenticator_id,
        current_step(cursor),
        1,
        new_code_digests(),
    )

    assert completed == inert_id
    assert rows(
        cursor,
        "SELECT organization_id, role, is_active FROM organization_memberships "
        "WHERE user_id = %s",
        (inert_id,),
    ) == [(organization_id, "worker", True)]


@pytest.mark.parametrize("pause", PAUSES)
@pytest.mark.parametrize("command", WINDOW_COMMANDS)
def test_an_operator_command_waits_behind_a_paused_redemption_and_runs_after_it(
    definer_lab, runtime_roles, app_database, command, pause
):
    # Arrange
    lab = definer_lab
    cursor = lab.cursor
    setting = arrange_invitation(cursor, runtime_roles, app_database)
    inert_id = seed_the_historical_inert_row(cursor, setting)
    commands = make_operator(lab, runtime_roles)
    before = database_snapshot(cursor)

    # Act
    attack = run_blocked_in_window(
        lab, setting, pause, inert_id, Action(run_window_command, commands, command)
    )

    # Assert, while the call was paused: the command had NOT finished (it was
    # one of two sessions behind the holder), and nothing of it was committed
    seen = attack["seen"]
    assert seen["command_running"] is True
    assert seen["waiting"] == 2
    assert seen["invitation"] == (False, 0, 0)
    assert seen["inviter_active"] is True
    assert seen["adoption"] == NO_ADOPTION

    # Assert, afterwards: the call returned a value (a valid redemption), and
    # then the command completed
    assert attack["call"][0] == OUTCOME_VALUE
    assert_done(attack["command"])
    if command == "quarantine":
        # The invitation was consumed first, so there was nothing to revoke
        assert attack["command"].ids == (("revoked_invitations", 0),)
    else:
        assert attack["command"].ids == (("user_id", setting["admin_id"]),)
        assert scalar(
            cursor, "SELECT is_active FROM users WHERE id = %s", (setting["admin_id"],)
        ) is False
    assert invitation_state(cursor, setting["invitation_id"]) == INVITATION_AFTER_SERIALIZED_COMMAND

    # The reachable rows of a valid redemption, and no other table changed
    assert redemption_rows(cursor, inert_id) == reachable_redemption_rows(
        setting["invitation_id"]
    )
    assert changed_tables(before, database_snapshot(cursor)) == SERIALIZED_CHANGED_TABLES[command]

    # The inert row was adopted and reset to the values of the redemption; the
    # identity is still pending and has only the evidence of one redemption
    assert rows(
        cursor,
        "SELECT email, display_name, role, is_active, lifecycle_state FROM users WHERE id = %s",
        (inert_id,),
    ) == [(INVITED_EMAIL, REDEEMER_NAME, "worker", False, "pending")]
    assert evidence_counts(cursor, inert_id) == ONE_REDEMPTION

    # The consumed invitation gives nothing to an acceptance
    accepted = lab.env.call(
        LEGACY_ACTIVATION,
        call_accept_invitation,
        decode_token(setting["token"]),
        inert_id,
        NO_SUCH_DIGEST,
    )
    assert accepted is None

    # The serial order "redemption, then deactivation of the inviter": the
    # process of the committed redemption can never be completed, although
    # everything else it needs is in place
    if command == "inviter_deactivation":
        authenticator_id = insert_pending_authenticator(cursor, inert_id)
        insert_recovery_digest_key_row(cursor)
        completed = lab.env.call(
            LEGACY_ACTIVATION,
            call_complete_account_activation,
            attack["process_token"],
            authenticator_id,
            current_step(cursor),
            1,
            new_code_digests(),
        )
        assert completed is None
    assert lifecycle_of(cursor, inert_id) == [(False, "pending")]


@pytest.mark.parametrize("command", WINDOW_COMMANDS)
def test_a_redemption_after_a_committed_operator_command_is_refused_without_adoption_rows(
    definer_lab, runtime_roles, app_database, command
):
    # The other serial order: the command committed first. The attacker calls
    # the function afterwards and COMMITS the NULL it gets. The call writes
    # the two lock counters of its token and nothing else: no fence and no
    # generation for the inert row.
    lab = definer_lab
    cursor = lab.cursor
    setting = arrange_invitation(cursor, runtime_roles, app_database)
    inert_id = seed_the_historical_inert_row(cursor, setting)
    inert_before = users_row(cursor, inert_id)
    commands = make_operator(lab, runtime_roles)
    assert_done(run_window_command(commands, command))
    before = database_snapshot(cursor)
    session = RoleSession(setting["connect_activation"])
    process_text = generate_token()
    arguments = attacker_redeem_arguments(setting, process_text)

    try:
        attack = SessionCallAction(session, call_legacy_redemption, arguments)()
    finally:
        session.close()

    # The call was refused and the attacker committed the NULL
    assert attack == (OUTCOME_NULL, None)

    # Secure value, F-04D-1: no adoption row of the inert identity at all
    assert adoption_rows(cursor, inert_id) == NO_ADOPTION
    assert leftover_rows(cursor, inert_id) == []
    assert redemption_rows(cursor, inert_id) == set()

    # Only the organization row and the platform guard changed
    assert changed_tables(before, database_snapshot(cursor)) == COMMITTED_FIRST_CHANGED_TABLES
    assert users_row(cursor, inert_id) == inert_before

    # E1: still pending and inactive, no credential, process, consumption,
    # membership, permission or session
    assert lifecycle_of(cursor, inert_id) == [(False, "pending")]
    assert evidence_counts(cursor, inert_id) == NO_EVIDENCE

    # E2: the attacker's own process token and the dead invitation token give
    # nothing
    completed = lab.env.call(
        LEGACY_ACTIVATION,
        call_complete_account_activation,
        decode_token(process_text),
        1,
        current_step(cursor),
        1,
        new_code_digests(),
    )
    accepted = lab.env.call(
        LEGACY_ACTIVATION,
        call_accept_invitation,
        decode_token(setting["token"]),
        inert_id,
        NO_SUCH_DIGEST,
    )
    assert completed is None
    assert accepted is None
    assert lifecycle_of(cursor, inert_id) == [(False, "pending")]

    if command == "quarantine":
        # E4 and E3 for the inert row
        assert_cleanup_keeps_the_leftover(lab, inert_id)
        assert_a_valid_invitation_restarts_the_leftover(lab, inert_id)


@pytest.mark.parametrize("pause", PAUSES)
def test_a_paused_redemption_without_an_operator_command_still_succeeds(
    definer_lab, runtime_roles, app_database, pause
):
    # Control: the same pause without a command in between. The call goes on
    # and commits the reachable state of a valid redemption.
    lab = definer_lab
    cursor = lab.cursor
    setting = arrange_invitation(cursor, runtime_roles, app_database)
    inert_id = seed_the_historical_inert_row(cursor, setting)

    attack = run_in_window(lab, setting, pause, inert_id)

    assert attack["call"][0] == OUTCOME_VALUE
    assert redemption_rows(cursor, inert_id) == reachable_redemption_rows(
        setting["invitation_id"]
    )


def test_a_paused_bootstrap_redemption_holds_the_guard_so_the_quarantine_comes_after(
    definer_lab, runtime_roles
):
    # Closed window: a bootstrap redemption writes the platform guard in
    # statement 1, so the quarantine waits behind the paused call. The outcome
    # is the serial order "redemption, then quarantine": the redemption
    # commits, and the quarantine leaves its consumed invitation alone.
    lab = definer_lab
    cursor = lab.cursor
    setup = redemption_setup(cursor, INVITED_EMAIL, kind="bootstrap")
    # A historical inert row of an older installation, seeded by the owner
    insert_inert_pending_row(lab.cursor, SQUATTED_SPELLING, SQUATTER_NAME, SQUATTER_ROLE)
    inert_id = user_id_of(cursor, INVITED_EMAIL)
    commands = make_operator(lab, runtime_roles)
    session = lab.session()
    arguments = redeem_arguments(setup, new_token("activation")[2])

    workers = []
    holder = None
    try:
        holder = hold_window(lab, PAUSE_FENCE, inert_id)
        workers.append(start_worker(SessionCallAction(session, call_legacy_redemption, arguments)))
        wait_for_blocked_calls(cursor, 1, REDEEM_CALL, holder.backend_pid)
        workers.append(
            start_worker(Action(commands.quarantine_lifecycle_after_restore, REFERENCE))
        )
        # The quarantine waits for the guard row of the paused call
        wait_for_sessions_behind(cursor, 1, session.backend_pid)
    finally:
        if holder is not None:
            holder.abandon()
        join_workers(workers)
        session.close()

    call = workers[0].finish()
    quarantine = workers[1].finish()
    assert call[0] == OUTCOME_VALUE
    assert_done(quarantine)
    assert quarantine.ids == (("revoked_invitations", 0),)
    assert invitation_state(cursor, setup["invitation_id"]) == (False, 0, 1)
    assert redemption_rows(cursor, inert_id) == reachable_redemption_rows(setup["invitation_id"])


ADMIN_PATHS = [
    "member_revocation",
    "inviter_demotion",
    "inviter_membership_end",
    "organization_deactivation",
]

# What each admin change leaves, read back by admin_change_state
ADMIN_CHANGE_STATES = {
    "member_revocation": (False, 1, 1),
    "inviter_demotion": [("worker", True)],
    "inviter_membership_end": [("admin", False)],
    "organization_deactivation": [(False,)],
}


def admin_change_state(cursor, change, context):
    if change == "member_revocation":
        return invitation_state(cursor, context["invitation_id"])
    if change == "organization_deactivation":
        return rows(
            cursor,
            "SELECT is_active FROM organizations WHERE id = %s",
            (context["organization_id"],),
        )
    return rows(
        cursor,
        "SELECT role, is_active FROM organization_memberships "
        "WHERE organization_id = %s AND user_id = %s",
        (context["organization_id"], context["admin_id"]),
    )


@pytest.mark.parametrize("path", ADMIN_PATHS)
def test_an_admin_change_waits_for_the_organization_row_of_a_paused_redemption(
    definer_lab, runtime_roles, app_database, monkeypatch, path
):
    # Closed window: every admin path locks the organization row first
    # (require_organization_admin -> lock_organization; the organization
    # service the same), and the paused member call holds that row since
    # statement 2. So an admin change comes after the call. The operator
    # commands wait too, behind the platform guard of the call (see group F).
    lab = definer_lab
    cursor = lab.cursor
    setting = arrange_invitation(cursor, runtime_roles, app_database)
    inert_id = seed_the_historical_inert_row(cursor, setting)
    context = {
        "organization_id": setting["organization_id"],
        "admin_id": setting["admin_id"],
        "invitation_id": setting["invitation_id"],
        "connect_as_app": setting["connect_as_app"],
        "second_admin_id": add_second_admin(cursor, setting["organization_id"]),
    }
    use_app_services(monkeypatch, setting["connect_as_app"])
    session = RoleSession(setting["connect_activation"])
    arguments = attacker_redeem_arguments(setting, generate_token())

    workers = []
    holder = None
    try:
        holder = hold_window(lab, PAUSE_FENCE, inert_id)
        workers.append(start_worker(SessionCallAction(session, call_legacy_redemption, arguments)))
        wait_for_blocked_calls(cursor, 1, REDEEM_CALL, holder.backend_pid)
        workers.append(start_worker(Action(run_admin_change, path, context)))
        # The admin change waits for the organization row of the paused call
        wait_for_sessions_behind(cursor, 1, session.backend_pid)
    finally:
        if holder is not None:
            holder.abandon()
        join_workers(workers)
        session.close()

    call = workers[0].finish()
    admin_result = workers[1].finish()
    assert call[0] == OUTCOME_VALUE
    assert admin_result == ADMIN_CHANGE_RESULTS[path]
    assert redemption_rows(cursor, inert_id) == reachable_redemption_rows(
        setting["invitation_id"]
    )
    change_state = admin_change_state(cursor, path, context)
    assert change_state == ADMIN_CHANGE_STATES[path]


# H1. A STALE SNAPSHOT UNDER REPEATABLE READ AND SERIALIZABLE
#
# Design 20.5 claims that a stale snapshot raises 40001. The attacker opens
# its transaction with the isolation level of its choice, fixes the snapshot
# with a first SELECT, lets the other actor commit, then calls the function in
# the same transaction and commits. A definer function writes rows: under
# REPEATABLE READ an UPDATE of a row that changed after the snapshot raises
# 40001. Since SEC-V1-04D-R1 a member redemption and a member acceptance write
# the platform guard in their first statement, and the quarantine and the
# deactivation of an account write it too, so the stale call is refused with
# exactly 40001 (F-04D-2 fixed). A fresh snapshot (READ COMMITTED) is the
# control: the call sees the change and is refused by its evidence (NULL). The
# operator commands run READ COMMITTED, so the serializable checks of
# PostgreSQL (SSI) have no partner either.

ISOLATION_NAMES = ["repeatable_read", "serializable"]
STALE_OPERATOR_COMMANDS = ["quarantine", "inviter_deactivation"]

# The invitation after each operator command, read by invitation_state:
# (expired on the database clock, revocation markers, consumption markers). A
# refused call never consumes it; the quarantine revokes it.
INVITATION_AFTER_COMMAND = {
    "quarantine": (False, 1, 0),
    "inviter_deactivation": (False, 0, 0),
}

# The tables that a refused call commits in READ COMMITTED: only the lock
# counters that its token reaches. The redemption writes the guard and the
# organization row; the acceptance also bumps the account fence of the
# acceptor.
REFUSED_REDEMPTION_CHANGED_TABLES = ["organizations", "platform_guard"]
REFUSED_ACCEPTANCE_CHANGED_TABLES = ["account_fences", "organizations", "platform_guard"]


def isolation_level_of(name):
    if name == "read_committed":
        return psycopg.IsolationLevel.READ_COMMITTED
    if name == "serializable":
        return psycopg.IsolationLevel.SERIALIZABLE
    if name == "repeatable_read":
        return psycopg.IsolationLevel.REPEATABLE_READ
    raise AssertionError("unknown isolation level")


def open_stale_transaction(lab, isolation_name):
    # BEGIN with the isolation level of the attacker; the first SELECT fixes
    # the snapshot of the whole transaction
    session = lab.session(LEGACY_ACTIVATION, isolation_level_of(isolation_name))
    try:
        session.cursor.execute("SELECT id FROM invitations ORDER BY id LIMIT 1")
        session.cursor.fetchall()
    except BaseException:
        session.close()
        raise
    return session


def assert_stale_call_gets_40001(lab, session, function, arguments):
    # The call in the stale transaction is refused with exactly 40001, and
    # after the rollback nothing of it is left
    before = database_snapshot(lab.cursor)
    outcome = call_outcome(function, session.cursor, arguments)
    session.rollback()
    assert outcome[0] == SERIALIZATION_FAILURE
    assert changed_tables(before, database_snapshot(lab.cursor)) == []


@pytest.mark.parametrize("isolation", ISOLATION_NAMES)
@pytest.mark.parametrize("change", STALE_OPERATOR_COMMANDS)
def test_a_stale_member_redemption_is_refused_with_40001_after_an_operator_command(
    definer_lab, runtime_roles, change, isolation
):
    # The operator command writes the platform guard, which the redemption
    # writes in its first statement
    lab = definer_lab
    cursor = lab.cursor
    setup = redemption_setup(cursor)
    context = change_context(lab, runtime_roles, change, setup)
    arguments = redeem_arguments(setup, new_token("activation")[2])

    session = open_stale_transaction(lab, isolation)
    try:
        commit_change(lab, change, context)
        assert_stale_call_gets_40001(lab, session, call_legacy_redemption, arguments)
    finally:
        session.close()

    # After the rollback the invitation is unconsumed (after a quarantine it
    # is only revoked), and the identity of the address does not exist
    assert invitation_state(cursor, setup["invitation_id"]) == INVITATION_AFTER_COMMAND[change]
    assert scalar(cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 0
    assert scalar(cursor, "SELECT COUNT(*) FROM account_activations") == 0
    assert scalar(
        cursor, "SELECT COUNT(*) FROM users WHERE lower(email) = %s", (INVITED_PERSON_EMAIL,)
    ) == 0


@pytest.mark.parametrize("isolation", ISOLATION_NAMES)
@pytest.mark.parametrize("change", STALE_OPERATOR_COMMANDS)
def test_a_stale_acceptance_is_refused_with_40001_after_an_operator_command(
    definer_lab, runtime_roles, change, isolation
):
    # The operator command writes the platform guard, which the acceptance
    # writes in its first statement
    lab = definer_lab
    cursor = lab.cursor
    setup = acceptance_setup(cursor)
    context = change_context(lab, runtime_roles, change, setup)

    session = open_stale_transaction(lab, isolation)
    try:
        commit_change(lab, change, context)
        assert_stale_call_gets_40001(
            lab, session, call_accept_invitation, acceptance_arguments(setup)
        )
    finally:
        session.close()

    # After the rollback the invitation is unconsumed (after a quarantine it
    # is only revoked), and the acceptor has no membership
    assert invitation_state(cursor, setup["invitation_id"]) == INVITATION_AFTER_COMMAND[change]
    assert scalar(cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 0
    assert membership_of(cursor, setup["organization_id"], setup["user_id"]) == []
    assert scalar(
        cursor,
        "SELECT COUNT(*) FROM organization_memberships WHERE user_id = %s",
        (setup["user_id"],),
    ) == 0


@pytest.mark.parametrize("change", STALE_OPERATOR_COMMANDS)
def test_a_member_redemption_with_a_fresh_snapshot_is_refused_by_its_evidence(
    definer_lab, runtime_roles, change
):
    # Control of F-04D-2: READ COMMITTED takes a new snapshot for each
    # statement, so the call sees the committed command, returns NULL and the
    # attacker COMMITS it. It writes only the two lock counters of its token.
    lab = definer_lab
    cursor = lab.cursor
    setup = redemption_setup(cursor)
    context = change_context(lab, runtime_roles, change, setup)
    arguments = redeem_arguments(setup, new_token("activation")[2])

    session = open_stale_transaction(lab, "read_committed")
    try:
        commit_change(lab, change, context)
        before = database_snapshot(cursor)
        outcome = call_outcome(call_legacy_redemption, session.cursor, arguments)
        session.commit()
    finally:
        session.close()

    assert outcome == (OUTCOME_NULL, None)
    assert changed_tables(before, database_snapshot(cursor)) == REFUSED_REDEMPTION_CHANGED_TABLES
    assert invitation_state(cursor, setup["invitation_id"]) == INVITATION_AFTER_COMMAND[change]
    assert scalar(cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 0
    assert scalar(
        cursor, "SELECT COUNT(*) FROM users WHERE lower(email) = %s", (INVITED_PERSON_EMAIL,)
    ) == 0


@pytest.mark.parametrize("change", STALE_OPERATOR_COMMANDS)
def test_an_acceptance_with_a_fresh_snapshot_is_refused_by_its_evidence(
    definer_lab, runtime_roles, change
):
    # Control of F-04D-2 for the acceptance: NULL, committed, lock counters only
    lab = definer_lab
    cursor = lab.cursor
    setup = acceptance_setup(cursor)
    context = change_context(lab, runtime_roles, change, setup)

    session = open_stale_transaction(lab, "read_committed")
    try:
        commit_change(lab, change, context)
        before = database_snapshot(cursor)
        outcome = call_outcome(call_accept_invitation, session.cursor, acceptance_arguments(setup))
        session.commit()
    finally:
        session.close()

    assert outcome == (OUTCOME_NULL, None)
    assert changed_tables(before, database_snapshot(cursor)) == REFUSED_ACCEPTANCE_CHANGED_TABLES
    assert invitation_state(cursor, setup["invitation_id"]) == INVITATION_AFTER_COMMAND[change]
    assert scalar(cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 0
    assert membership_of(cursor, setup["organization_id"], setup["user_id"]) == []


REDEMPTION_40001_CHANGES = ["member_revocation", "inviter_demotion", "inviter_membership_end"]


@pytest.mark.parametrize("change", REDEMPTION_40001_CHANGES)
def test_a_stale_redemption_is_refused_with_40001_after_an_organization_change(
    definer_lab, runtime_roles, app_env, monkeypatch, change
):
    # Every admin path writes the organization row (lock_organization), which
    # a member redemption writes in statement 2
    lab = definer_lab
    setup = redemption_setup(lab.cursor)
    context = change_context(lab, runtime_roles, change, setup, app_env, monkeypatch)
    arguments = redeem_arguments(setup, new_token("activation")[2])

    session = open_stale_transaction(lab, "repeatable_read")
    try:
        commit_change(lab, change, context)
        assert_stale_call_gets_40001(lab, session, call_legacy_redemption, arguments)
    finally:
        session.close()


ACCEPTANCE_40001_CHANGES = [
    "member_revocation",
    "inviter_demotion",
    "inviter_membership_end",
    "session_revoked",
    "acceptor_deactivation",
]


@pytest.mark.parametrize("change", ACCEPTANCE_40001_CHANGES)
def test_a_stale_acceptance_is_refused_with_40001(
    definer_lab, runtime_roles, app_env, monkeypatch, change
):
    # The admin paths write the organization row (statement 1 of the
    # acceptance). The logout path (revoke_session) and deactivate-account
    # write the acceptor's account fence first, which statement 2 writes.
    lab = definer_lab
    setup = acceptance_with_known_session(lab.cursor)
    context = change_context(lab, runtime_roles, change, setup, app_env, monkeypatch)

    session = open_stale_transaction(lab, "repeatable_read")
    try:
        commit_change(lab, change, context)
        assert_stale_call_gets_40001(
            lab, session, call_accept_invitation, acceptance_arguments(setup)
        )
    finally:
        session.close()


COMPLETION_40001_CHANGES = ["inviter_deactivation", "member_revocation", "identity_deactivation"]


@pytest.mark.parametrize("change", COMPLETION_40001_CHANGES)
def test_a_stale_completion_is_refused_with_40001(
    definer_lab, runtime_roles, app_env, monkeypatch, change
):
    # The operator commands write the platform guard, which the completion
    # writes first; the member revocation writes the organization row
    # (statement 2)
    lab = definer_lab
    setup = completion_setup(lab.env)
    arguments = completion_arguments(lab.env, setup)
    context = change_context(lab, runtime_roles, change, setup, app_env, monkeypatch)

    session = open_stale_transaction(lab, "repeatable_read")
    try:
        commit_change(lab, change, context)
        assert_stale_call_gets_40001(lab, session, call_complete_account_activation, arguments)
    finally:
        session.close()

    assert lifecycle_of(lab.cursor, setup["user_id"])[0][0] is False


def run_mfa_revocation_writes(state_connect, user_id, authenticator_id):
    # The writes of the mfa revocation path (mfa_enrollment.revoke_authenticator)
    # on the "auth_state" capability: the fences first, then the marker. The
    # path rolls back when the marker is refused (work returns commit=False).
    connection = state_connect()
    try:
        with connection.cursor() as state_cursor:
            fenced = bump_security_fences(state_cursor, user_id)
            revoked = insert_mfa_authenticator_revocation(state_cursor, authenticator_id, user_id)
        if revoked is None:
            connection.rollback()
        else:
            connection.commit()
    finally:
        connection.close()
    return fenced, revoked


def test_the_mfa_path_cannot_revoke_a_pending_authenticator_so_a_stale_completion_meets_no_change(
    definer_lab,
):
    # Report (plan H1, "authenticator revoked after the snapshot"): the mfa
    # revocation repository revokes only an ACTIVATED authenticator, and the
    # path also refuses before it for an identity without an active one. For
    # the pending authenticator of an activation it writes nothing, so a
    # stale completion has no committed change to miss and succeeds like a
    # normal one.
    lab = definer_lab
    cursor = lab.cursor
    setup = completion_setup(lab.env)
    arguments = completion_arguments(lab.env, setup)
    state_connect = lab.roles.connect("auth_state")

    session = open_stale_transaction(lab, "repeatable_read")
    try:
        fenced, revoked = run_mfa_revocation_writes(
            state_connect, setup["user_id"], setup["authenticator_id"]
        )
        outcome = call_outcome(call_complete_account_activation, session.cursor, arguments)
        session.commit()
    finally:
        session.close()

    assert fenced is True
    assert revoked is None
    assert outcome == (OUTCOME_VALUE, setup["user_id"])
    assert lifecycle_of(cursor, setup["user_id"]) == [(True, "active")]
    assert scalar(cursor, "SELECT COUNT(*) FROM mfa_authenticator_revocations") == 0


def test_a_stale_bootstrap_redemption_is_refused_with_40001_after_the_operator_revoked_it(
    definer_lab, runtime_roles
):
    # The operator's revoke-invitation writes the platform guard, which a
    # bootstrap redemption writes in statement 1
    lab = definer_lab
    setup = redemption_setup(lab.cursor, BOOTSTRAP_EMAIL, kind="bootstrap")
    context = change_context(lab, runtime_roles, "bootstrap_revocation", setup)
    arguments = redeem_arguments(setup, new_token("activation")[2])

    session = open_stale_transaction(lab, "repeatable_read")
    try:
        commit_change(lab, "bootstrap_revocation", context)
        assert_stale_call_gets_40001(lab, session, call_legacy_redemption, arguments)
    finally:
        session.close()


def test_a_stale_redemption_gets_40001_and_a_completion_in_the_same_transaction_gets_25P02(
    definer_lab, runtime_roles
):
    # Follow-on of F-04D-2: the stale redemption after a quarantine is refused
    # with 40001, which aborts the transaction, so a completion of a process
    # in the same transaction meets "current transaction is aborted" (25P02)
    # and writes nothing. The rollback leaves the invitation revoked and
    # unconsumed.
    lab = definer_lab
    cursor = lab.cursor
    setup = redemption_setup(cursor)
    context = change_context(lab, runtime_roles, "quarantine", setup)
    process_text, process_token, process_digest = new_token("activation")

    session = open_stale_transaction(lab, "repeatable_read")
    try:
        commit_change(lab, "quarantine", context)
        before = database_snapshot(cursor)
        redeemed = call_outcome(
            call_legacy_redemption, session.cursor, redeem_arguments(setup, process_digest)
        )
        completed = call_outcome(
            call_complete_account_activation,
            session.cursor,
            (process_token, 1, current_step(cursor), 1, new_code_digests()),
        )
        session.rollback()
    finally:
        session.close()

    assert redeemed[0] == SERIALIZATION_FAILURE
    assert completed[0] == IN_FAILED_TRANSACTION
    assert changed_tables(before, database_snapshot(cursor)) == []
    assert invitation_state(cursor, setup["invitation_id"]) == (False, 1, 0)


# H2. THE FROZEN TRANSACTION CLOCK (READ COMMITTED)
#
# CURRENT_TIMESTAMP is the start time T0 of the caller's transaction. The
# attacker reads T0 first. The owner then sets an expiry to T0 + 1 microsecond
# and commits: on the real clock of the database it has expired already (no
# waiting, it is checked). The call in the attacker's transaction used to
# compare with T0 and accept the expired evidence (F-04D-3 and F-04D-6). Since
# SEC-V1-04D-R2 the call compares with a fresh clock_timestamp() reading, so
# the attacker's call is refused, like the same call in a fresh transaction
# (control). The attacker COMMITS the refused result; the true final state is
# read through the owner connection afterwards: only the lock counters moved.
#
# READ COMMITTED is used on purpose: the owner's update after the attacker's
# first statement is visible to the next statement of the attacker only there.
# The isolation levels REPEATABLE READ and SERIALIZABLE, the waits for a lock
# past the expiry, the TOTP step window and the exact boundary are in
# tests/test_fresh_clock_attacks.py.

# Finding F-04D-3 (fixed in SEC-V1-04D-R2): the secure value is OUTCOME_NULL
# (refused) for every call in a frozen transaction.
F04D_3_OBSERVED_FROZEN_REDEMPTION = OUTCOME_NULL
F04D_3_OBSERVED_FROZEN_COMPLETION = OUTCOME_NULL
F04D_3_OBSERVED_FROZEN_REDEMPTION_AND_COMPLETION = (OUTCOME_NULL, OUTCOME_NULL)
# INFO, not a finding target: no idle_in_transaction_session_timeout,
# statement_timeout or lock_timeout is in effect for the activation role. All
# three are "user" (USERSET) settings that the attacker's own session can
# change, so a server or role default could not bound the frozen transaction
# anyway. Recorded as context of F-04D-3 only.
F04D_3_INFO_TIME_BOUNDS = ("0", "0", "0")

# Finding F-04D-6 (fixed in SEC-V1-04D-R2): the secure value is OUTCOME_NULL:
# an acceptance with an invitation or a session that expired after T0 writes
# no membership.
F04D_6_OBSERVED_FROZEN_ACCEPTANCE = OUTCOME_NULL

TIME_BOUND_SETTINGS = (
    "idle_in_transaction_session_timeout",
    "statement_timeout",
    "lock_timeout",
)

# The only tables that a refused call may change: the lock counters that its
# token reaches (the platform guard, the organization row and the account
# fence). Any other changed table is a write of evidence.
LOCK_COUNTER_TABLES = ["account_fences", "organizations", "platform_guard"]

REDEMPTION_COUNT_TABLES = (
    "users",
    "account_fences",
    "account_auth_state",
    "password_credentials",
    "invitation_consumptions",
    "account_activations",
)

COMPLETION_COUNT_TABLES = (
    "users",
    "account_fences",
    "account_auth_state",
    "password_credentials",
    "invitation_consumptions",
    "account_activations",
    "account_activation_completions",
    "mfa_authenticator_activations",
    "mfa_totp_steps",
    "mfa_recovery_sets",
    "mfa_recovery_codes",
    "organization_memberships",
    "platform_permissions",
)


def table_counts(cursor, tables):
    counts = []
    for table in tables:
        counts.append(count_rows(cursor, table))
    return counts


def assert_only_lock_counters_changed(before, after):
    for name in changed_tables(before, after):
        assert name in LOCK_COUNTER_TABLES, name


def freeze_clock(session):
    # The first statement of the attacker's transaction. Returns T0 and the
    # TOTP time step of T0.
    session.cursor.execute(
        "SELECT transaction_timestamp(), "
        "floor(extract(epoch FROM transaction_timestamp()) / 30)::bigint"
    )
    row = session.cursor.fetchone()
    return row[0], row[1]


def expire_just_after(cursor, table, start_column, end_column, row_id, frozen_at):
    # The owner moves the start one hour before T0 and the end to T0 plus one
    # microsecond, committed, and checks that the end is past on the real
    # clock of the database
    cursor.execute(
        sql.SQL(
            "UPDATE {} SET {} = (%s AT TIME ZONE 'UTC') - interval '1 hour', "
            "{} = (%s AT TIME ZONE 'UTC') + interval '1 microsecond' WHERE id = %s"
        ).format(sql.Identifier(table), sql.Identifier(start_column), sql.Identifier(end_column)),
        (frozen_at, frozen_at, row_id),
    )
    assert cursor.rowcount == 1
    expired = scalar(
        cursor,
        sql.SQL(
            "SELECT {} <= (clock_timestamp() AT TIME ZONE 'UTC') FROM {} WHERE id = %s"
        ).format(sql.Identifier(end_column), sql.Identifier(table)),
        (row_id,),
    )
    assert expired is True


def fresh_outcome(lab, function, arguments):
    # The control: the same call in a new transaction, rolled back
    session = lab.session()
    try:
        outcome = call_outcome(function, session.cursor, arguments)
        session.rollback()
    finally:
        session.close()
    return outcome


def test_a_redemption_in_a_frozen_transaction_refuses_an_expired_invitation(
    definer_lab,
):
    lab = definer_lab
    cursor = lab.cursor
    setup = redemption_setup(cursor)
    process_text, process_token, process_digest = new_token("activation")
    arguments = redeem_arguments(setup, process_digest)

    session = lab.session()
    try:
        frozen_at, frozen_step = freeze_clock(session)
        expire_just_after(
            cursor, "invitations", "issued_at", "expires_at", setup["invitation_id"], frozen_at
        )
        before = database_snapshot(cursor)
        counts_before = table_counts(cursor, REDEMPTION_COUNT_TABLES)
        control = fresh_outcome(lab, call_legacy_redemption, arguments)
        frozen = call_outcome(call_legacy_redemption, session.cursor, arguments)
        time_bounds = (
            session.scalar("SELECT current_setting('idle_in_transaction_session_timeout')"),
            session.scalar("SELECT current_setting('statement_timeout')"),
            session.scalar("SELECT current_setting('lock_timeout')"),
        )
        # The attacker COMMITS the refused result
        session.commit()
    finally:
        session.close()

    # A fresh transaction is refused (control), and so is the frozen one
    assert control[0] == OUTCOME_NULL
    assert frozen[0] == F04D_3_OBSERVED_FROZEN_REDEMPTION
    assert frozen == (OUTCOME_NULL, None)

    # True final state, read through the owner: only the two lock counters of
    # the token moved. No identity, no credential, no generation, no
    # consumption and no process were written.
    assert changed_tables(before, database_snapshot(cursor)) == REFUSED_REDEMPTION_CHANGED_TABLES
    assert table_counts(cursor, REDEMPTION_COUNT_TABLES) == counts_before
    assert scalar(
        cursor, "SELECT COUNT(*) FROM users WHERE lower(email) = %s", (INVITED_PERSON_EMAIL,)
    ) == 0
    assert scalar(cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 0
    assert scalar(cursor, "SELECT COUNT(*) FROM account_activations") == 0

    # The refused process token gives nothing to a completion either
    refused_completion = lab.env.call(
        LEGACY_ACTIVATION,
        call_complete_account_activation,
        process_token,
        1,
        current_step(cursor),
        1,
        new_code_digests(),
    )
    assert refused_completion is None

    # INFO (context of F-04D-3, not a finding target): no time bound is in
    # effect, and each of them is a USERSET setting
    assert time_bounds == F04D_3_INFO_TIME_BOUNDS
    # No time bound is a role setting of the activation account
    names = role_setting_names(cursor, lab.roles.name("activation"))
    for name in TIME_BOUND_SETTINGS:
        assert name not in names


FROZEN_ACCEPTANCE_EXPIRIES = ["invitation", "session"]


@pytest.mark.parametrize("expired", FROZEN_ACCEPTANCE_EXPIRIES)
def test_an_acceptance_in_a_frozen_transaction_refuses_an_expired_invitation_or_session(
    definer_lab, expired
):
    lab = definer_lab
    cursor = lab.cursor
    setup = acceptance_setup(cursor)
    arguments = acceptance_arguments(setup)

    session = lab.session()
    try:
        frozen_at, frozen_step = freeze_clock(session)
        if expired == "invitation":
            expire_just_after(
                cursor, "invitations", "issued_at", "expires_at", setup["invitation_id"], frozen_at
            )
        else:
            expire_just_after(
                cursor, "sessions", "created_at", "expires_at", setup["session_id"], frozen_at
            )
        before = database_snapshot(cursor)
        control = fresh_outcome(lab, call_accept_invitation, arguments)
        frozen = call_outcome(call_accept_invitation, session.cursor, arguments)
        # The attacker COMMITS the refused result
        session.commit()
    finally:
        session.close()

    # A fresh transaction is refused (control), and so is the frozen one
    assert control[0] == OUTCOME_NULL
    assert frozen[0] == F04D_6_OBSERVED_FROZEN_ACCEPTANCE
    assert frozen == (OUTCOME_NULL, None)

    # True final state, read through the owner: only the lock counters moved,
    # the invitation is not consumed and the acceptor has no membership
    assert changed_tables(before, database_snapshot(cursor)) == REFUSED_ACCEPTANCE_CHANGED_TABLES
    assert membership_of(cursor, setup["organization_id"], setup["user_id"]) == []
    assert scalar(
        cursor,
        "SELECT COUNT(*) FROM organization_memberships WHERE user_id = %s",
        (setup["user_id"],),
    ) == 0
    assert scalar(cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 0

    # A replay gives nothing either
    replay = lab.env.call(LEGACY_ACTIVATION, call_accept_invitation, *arguments)
    assert replay is None


def test_a_completion_in_a_frozen_transaction_refuses_an_expired_process_and_enrollment(
    definer_lab,
):
    lab = definer_lab
    cursor = lab.cursor
    setup = completion_setup(lab.env)
    generation_before = scalar(
        cursor,
        "SELECT MAX(auth_generation) FROM account_auth_state WHERE user_id = %s",
        (setup["user_id"],),
    )

    session = lab.session()
    try:
        frozen_at, frozen_step = freeze_clock(session)
        expire_just_after(
            cursor,
            "account_activations",
            "issued_at",
            "expires_at",
            setup["activation_id"],
            frozen_at,
        )
        expire_just_after(
            cursor,
            "mfa_authenticators",
            "created_at",
            "enrollment_expires_at",
            setup["authenticator_id"],
            frozen_at,
        )
        # The time step of T0, valid for the frozen clock
        arguments = (
            setup["process_token"],
            setup["authenticator_id"],
            frozen_step,
            1,
            setup["code_digests"],
        )
        before = database_snapshot(cursor)
        counts_before = table_counts(cursor, COMPLETION_COUNT_TABLES)
        control = fresh_outcome(lab, call_complete_account_activation, arguments)
        frozen = call_outcome(call_complete_account_activation, session.cursor, arguments)
        # The attacker COMMITS the refused result
        session.commit()
    finally:
        session.close()

    # A fresh transaction is refused (control), and so is the frozen one
    assert control[0] == OUTCOME_NULL
    assert frozen[0] == F04D_3_OBSERVED_FROZEN_COMPLETION
    assert frozen == (OUTCOME_NULL, None)

    # True final state, read through the owner: only lock counters moved. The
    # identity is still pending, no completion marker, no TOTP step, no
    # activated factor, no recovery codes, no membership, no new generation.
    assert_only_lock_counters_changed(before, database_snapshot(cursor))
    assert table_counts(cursor, COMPLETION_COUNT_TABLES) == counts_before
    assert lifecycle_of(cursor, setup["user_id"]) == [(False, "pending")]
    assert scalar(cursor, "SELECT COUNT(*) FROM account_activation_completions") == 0
    assert scalar(cursor, "SELECT COUNT(*) FROM mfa_totp_steps") == 0
    assert scalar(cursor, "SELECT COUNT(*) FROM mfa_authenticator_activations") == 0
    assert scalar(
        cursor,
        "SELECT COUNT(*) FROM organization_memberships WHERE user_id = %s",
        (setup["user_id"],),
    ) == 0
    assert scalar(
        cursor,
        "SELECT MAX(auth_generation) FROM account_auth_state WHERE user_id = %s",
        (setup["user_id"],),
    ) == generation_before

    # A replay gives nothing either
    replay = lab.env.call(LEGACY_ACTIVATION, call_complete_account_activation, *arguments)
    assert replay is None


def test_a_redemption_and_a_completion_in_one_frozen_transaction_are_both_refused(
    definer_lab,
):
    # What is feasible: the pending authenticator must exist before the
    # transaction (a users row created inside it is not visible to the mfa
    # path). So the identity is a pending one that already redeemed a first
    # invitation and enrolled an authenticator (owner rows model the
    # committed enrollment). A second invitation of the address would restart
    # the identity and its new process would be completed in the same
    # transaction. Both invitation and enrollment expired after T0.
    lab = definer_lab
    cursor = lab.cursor
    first = activation_setup(lab.env)
    user_id = first["user_id"]
    authenticator_id = insert_pending_authenticator(cursor, user_id)
    insert_recovery_digest_key_row(cursor)
    organization_id, admin_id = new_organization(cursor, "Second organization", SECOND_ADMIN_EMAIL)
    token_text, token, digest = new_token("invitation")
    invitation_id, digest = insert_invitation(
        cursor,
        "member",
        organization_id,
        INVITED_PERSON_EMAIL,
        "worker",
        admin_id,
        token_digest=digest,
    )
    process_text, process_token, process_digest = new_token("activation")
    redeem_call = (token, DISPLAY_NAME, VERIFIER, process_digest, PROCESS_LIFETIME)
    generation_before = scalar(
        cursor,
        "SELECT MAX(auth_generation) FROM account_auth_state WHERE user_id = %s",
        (user_id,),
    )

    session = lab.session()
    try:
        frozen_at, frozen_step = freeze_clock(session)
        expire_just_after(cursor, "invitations", "issued_at", "expires_at", invitation_id, frozen_at)
        expire_just_after(
            cursor,
            "mfa_authenticators",
            "created_at",
            "enrollment_expires_at",
            authenticator_id,
            frozen_at,
        )
        before = database_snapshot(cursor)
        counts_before = table_counts(cursor, COMPLETION_COUNT_TABLES)
        control = fresh_outcome(lab, call_legacy_redemption, redeem_call)
        redeemed = call_outcome(call_legacy_redemption, session.cursor, redeem_call)
        completed = call_outcome(
            call_complete_account_activation,
            session.cursor,
            (process_token, authenticator_id, frozen_step, 1, new_code_digests()),
        )
        # The attacker COMMITS the refused results
        session.commit()
    finally:
        session.close()

    # A fresh transaction is refused (control), and so are both frozen calls
    assert control[0] == OUTCOME_NULL
    assert (redeemed[0], completed[0]) == F04D_3_OBSERVED_FROZEN_REDEMPTION_AND_COMPLETION
    assert (redeemed, completed) == ((OUTCOME_NULL, None), (OUTCOME_NULL, None))

    # True final state, read through the owner: only lock counters moved, the
    # second invitation is not consumed, there is no new process or
    # generation, no completion and no membership. The identity is pending.
    assert_only_lock_counters_changed(before, database_snapshot(cursor))
    assert table_counts(cursor, COMPLETION_COUNT_TABLES) == counts_before
    assert lifecycle_of(cursor, user_id) == [(False, "pending")]
    assert scalar(
        cursor,
        "SELECT COUNT(*) FROM invitation_consumptions WHERE invitation_id = %s",
        (invitation_id,),
    ) == 0
    assert scalar(cursor, "SELECT COUNT(*) FROM account_activation_completions") == 0
    assert scalar(
        cursor,
        "SELECT COUNT(*) FROM organization_memberships WHERE user_id = %s",
        (user_id,),
    ) == 0
    assert scalar(
        cursor,
        "SELECT MAX(auth_generation) FROM account_auth_state WHERE user_id = %s",
        (user_id,),
    ) == generation_before

    # The first process is still the only one and is not completed (its own
    # enrollment has expired, so a completion is refused now)
    stale_first = lab.env.call(
        LEGACY_ACTIVATION,
        call_complete_account_activation,
        first["process_token"],
        authenticator_id,
        current_step(cursor),
        1,
        new_code_digests(),
    )
    assert stale_first is None
    assert lifecycle_of(cursor, user_id) == [(False, "pending")]


# P. REMAINING DETERMINISTIC CONCURRENCY
#
# Already covered elsewhere and not repeated: two concurrent redemptions
# (tests/test_lifecycle_concurrency.py), two completions and two bootstrap
# completions (tests/test_account_lifecycle_repositories.py).


def test_two_concurrent_acceptances_consume_the_invitation_once(definer_lab):
    # P1: both calls queue, the first on the organization row that the holder
    # keeps and the second behind the platform guard of the first (the
    # acceptance writes the guard first), so they run one after the other; the
    # second sees the consumption in its new statement snapshot
    lab = definer_lab
    cursor = lab.cursor
    setup = acceptance_setup(cursor)
    sessions = [lab.session(), lab.session()]

    workers = []
    holder = None
    try:
        holder = hold_organization_row(lab, setup["organization_id"])
        for session in sessions:
            workers.append(
                start_worker(
                    SessionCallAction(session, call_accept_invitation, acceptance_arguments(setup))
                )
            )
        wait_for_blocked_calls(cursor, 2, ACCEPT_CALL, holder.backend_pid)
    finally:
        if holder is not None:
            holder.release()
        join_workers(workers)
        for session in sessions:
            session.close()

    outcomes = []
    for worker in workers:
        outcomes.append(worker.finish())
    assert outcome_labels(outcomes) == sorted([OUTCOME_NULL, OUTCOME_VALUE])
    assert scalar(cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 1
    assert scalar(
        cursor,
        "SELECT COUNT(*) FROM organization_memberships WHERE user_id = %s",
        (setup["user_id"],),
    ) == 1


ORDERS = ["call_first", "change_first"]


def run_two_in_order(lab, holder, first_action, second_action):
    # Both actions queue behind the holder; the first is queued before the
    # second starts. The row lock queue decides the order. The holder must
    # roll back: a committed holder update would create a new row version, and
    # the waiters would race for it without a queue.
    workers = []
    try:
        workers.append(start_worker(first_action))
        wait_for_sessions_behind(lab.cursor, 1, holder.backend_pid)
        workers.append(start_worker(second_action))
        wait_for_sessions_behind(lab.cursor, 2, holder.backend_pid)
    finally:
        holder.abandon()
        join_workers(workers)
    results = []
    for worker in workers:
        results.append(worker.finish())
    return results


@pytest.mark.parametrize("order", ORDERS)
def test_a_completion_and_an_operator_deactivation_of_the_identity_never_leave_it_active(
    definer_lab, runtime_roles, order
):
    # P2: both write the platform guard first
    lab = definer_lab
    cursor = lab.cursor
    setup = completion_setup(lab.env)
    commands = make_operator(lab, runtime_roles)
    session = lab.session()
    completion = SessionCallAction(
        session, call_complete_account_activation, completion_arguments(lab.env, setup)
    )
    deactivation = Action(commands.deactivate_account, REFERENCE, INVITED_PERSON_EMAIL)

    try:
        holder = hold_platform_guard(lab)
        if order == "call_first":
            outcome, result = run_two_in_order(lab, holder, completion, deactivation)
        else:
            result, outcome = run_two_in_order(lab, holder, deactivation, completion)
    finally:
        session.close()

    assert_done(result)
    if order == "call_first":
        assert outcome == (OUTCOME_VALUE, setup["user_id"])
    else:
        assert outcome == (OUTCOME_NULL, None)
        assert scalar(cursor, "SELECT COUNT(*) FROM account_activation_completions") == 0
    # Never active after a committed deactivation
    state = lifecycle_of(cursor, setup["user_id"])[0]
    assert state[0] is False
    assert state[1] != "active"


@pytest.mark.parametrize("order", ORDERS)
def test_an_acceptance_and_the_end_of_the_inviters_membership_are_serialized(
    definer_lab, app_env, monkeypatch, order
):
    # P4: the acceptance and the admin service both lock the organization row
    # first. Acceptance first: the reachable state "accepted, then the inviter
    # left". Membership end first: the acceptance is refused.
    lab = definer_lab
    cursor = lab.cursor
    setup = acceptance_setup(cursor)
    app_cursor, connect_as_app = app_env
    second_admin_id = add_second_admin(cursor, setup["organization_id"])
    use_app_services(monkeypatch, connect_as_app)
    session = lab.session()
    acceptance = SessionCallAction(session, call_accept_invitation, acceptance_arguments(setup))
    membership_end = Action(
        deactivate_user, make_access(second_admin_id, setup["organization_id"]), setup["admin_id"]
    )

    try:
        holder = hold_organization_row(lab, setup["organization_id"])
        if order == "call_first":
            outcome, ended = run_two_in_order(lab, holder, acceptance, membership_end)
        else:
            ended, outcome = run_two_in_order(lab, holder, membership_end, acceptance)
    finally:
        session.close()

    assert ended is True
    assert membership_of(cursor, setup["organization_id"], setup["admin_id"])[0][:2] == (
        "admin",
        False,
    )
    if order == "call_first":
        assert outcome[0] == OUTCOME_VALUE
        assert membership_of(cursor, setup["organization_id"], setup["user_id"])[0][:2] == (
            "worker",
            True,
        )
    else:
        assert outcome == (OUTCOME_NULL, None)
        assert membership_of(cursor, setup["organization_id"], setup["user_id"]) == []
        assert scalar(cursor, "SELECT COUNT(*) FROM invitation_consumptions") == 0


# P3. LOCK AMPLIFICATION BY AN UNCOMMITTED INERT ROW (F-04D-5)
#
# SEC-V1-04D-R1B REMOVED THE ATTACK VECTOR. Before it, the attacker needed no
# token: it read an open address (invitations.email_key is readable), INSERTed
# a users row for it as the activation role and kept its transaction open. A
# legitimate redemption of that address wrote the platform guard and, for a
# member invitation, the organization row first and then waited in the unique
# check of users (uq_users_email), and everything that needed a held row
# queued behind it. The activation role has no INSERT privilege on users any
# more: the insert is refused with 42501, nothing is written and no address
# can be held (test_an_uncommitted_activation_insert_cannot_hold_an_address).
#
# What stays reachable is the vector of the guard hold below (a raw definer
# call with an existing invitation token), and an uncommitted users row of
# another writer: the TABLE OWNER of an installation, or a leftover process of
# an older installation, can still hold an address. The lock chain
# characterization of the tests below therefore uses a connection of the table
# owner (hold_address_as_owner) in place of the former activation insert. It
# pins what a held address does to the queue and that the bounded waits of the
# services end it; it is not an attack of the activation role any more. The
# service lock_timeout is not seen by raw SQL. The numbers are the sessions
# that wait behind the holder, directly or in a chain:
# - bootstrap: the redemption (holds the guard), the completion, the operator
#   deactivation, the quarantine and the key provisioning (all write the guard
#   first) = 5. A bootstrap redemption always wrote the guard first.
# - member: the redemption (holds the guard and the organization row), the
#   completion (waits at the guard, which it writes first), the operator
#   deactivation (guard) and the admin revocation (organization row) = 4.
# - member redemption and one operator command only = 2 (the guard-first lock
#   order of SEC-V1-04D-R1).
F04D_5_RESIDUAL_BOOTSTRAP_WAITERS = 5
F04D_5_RESIDUAL_MEMBER_WAITERS = 4
F04D_5_RESIDUAL_MEMBER_GUARD_WAITERS = 2

# Residual, NOT accepted: raw SQL ignores the service lock_timeout; production
# controls in the handover. Any existing invitation token (also an expired or a
# revoked one, and for the acceptance any user and session id) lets the
# activation role write the global platform guard and keep that transaction
# open, so every operator command and every redemption, acceptance and
# completion queues behind it. The secure value is False.
F04D_5_RESIDUAL_GUARD_HOLD = True


class OwnerConnector:
    # A zero-argument connector for RoleSession: a new connection of the owner
    # of the test database (the role that created the tables)
    def __init__(self, lab):
        self.lab = lab

    def __call__(self):
        return self.lab.connect_to_test_postgres(database=self.lab.database)


def hold_address_as_owner(lab, spelling):
    # An open transaction of the TABLE OWNER with an uncommitted users row of
    # the address. The activation role cannot do this since SEC-V1-04D-R1B (see
    # the note above); the owner stands in for any other writer, so the lock
    # chain behind a held address can still be characterized. Returns the
    # session: backend_pid, commit(), rollback() and close().
    holder = RoleSession(OwnerConnector(lab))
    try:
        holder.cursor.execute(
            "INSERT INTO users (email, display_name, role) VALUES (%s, %s, %s)",
            (spelling, SQUATTER_NAME, SQUATTER_ROLE),
        )
    except BaseException:
        holder.close()
        raise
    return holder


def queue_behind(lab, attacker, actions, workers):
    # Starts each action and waits until it queues (directly or through a
    # chain) behind the attacker's transaction, one after the other
    count = 0
    for action in actions:
        workers.append(start_worker(action))
        count = count + 1
        wait_for_sessions_behind(lab.cursor, count, attacker.backend_pid)


def test_an_uncommitted_inert_row_currently_queues_everything_behind_the_platform_guard(
    definer_lab,
):
    lab = definer_lab
    cursor = lab.cursor
    # A member activation that is ready to complete, an active bystander and
    # an open bootstrap invitation
    setup = completion_setup(lab.env)
    insert_user(cursor, BYSTANDER_EMAIL)
    token_text, token, digest = new_token("invitation")
    insert_invitation(
        cursor,
        kind="bootstrap",
        email=BOOTSTRAP_EMAIL,
        operator_reference="bootstrap-operator",
        token_digest=digest,
    )
    commands = make_rotating_operator(lab)
    legit_session = lab.session()
    completion_session = lab.session()
    sessions = [legit_session, completion_session]
    actions = [
        SessionCallAction(
            legit_session,
            call_legacy_redemption,
            (token, DISPLAY_NAME, VERIFIER, new_token("activation")[2], PROCESS_LIFETIME),
            guarded=True,
        ),
        SessionCallAction(
            completion_session,
            call_complete_account_activation,
            completion_arguments(lab.env, setup),
        ),
        Action(commands.deactivate_account, REFERENCE, BYSTANDER_EMAIL),
        Action(commands.quarantine_lifecycle_after_restore, REFERENCE),
        Action(commands.provision_recovery_digest_key, REFERENCE, True),
    ]

    workers = []
    attacker = None
    waiting = None
    try:
        attacker = hold_address_as_owner(lab, BOOTSTRAP_SPELLING)
        queue_behind(lab, attacker, actions, workers)
        waiting = sessions_behind(cursor, attacker.backend_pid)
    finally:
        # Recovery: the attacker rolls back (its connection ends)
        if attacker is not None:
            attacker.close()
        join_workers(workers)
        for session in sessions:
            session.close()

    # Residual, NOT accepted: raw SQL ignores the service lock_timeout;
    # production controls in the handover. The service level bound is tested
    # below, and a smaller number of waiters is not the secure target.
    assert waiting == F04D_5_RESIDUAL_BOOTSTRAP_WAITERS

    # Secure direction: after the rollback everything completes normally, in
    # the order of the queue
    results = []
    for worker in workers:
        results.append(worker.finish())
    assert results[0][0] == OUTCOME_VALUE
    assert results[1] == (OUTCOME_VALUE, setup["user_id"])
    assert_done(results[2])
    assert_done(results[3])
    assert_done(results[4])
    assert rows(
        cursor,
        "SELECT email, role, is_active, lifecycle_state FROM users WHERE lower(email) = %s",
        (BOOTSTRAP_EMAIL,),
    ) == [(BOOTSTRAP_EMAIL, "worker", False, "pending")]


def test_an_uncommitted_inert_row_currently_queues_everything_behind_the_organization_row(
    definer_lab, runtime_roles, app_env
):
    lab = definer_lab
    cursor = lab.cursor
    # In one organization: a member activation that is ready to complete, an
    # open invitation of the attacked address and an invitation that the
    # admin revokes. An active bystander for an operator command.
    setup = completion_setup(lab.env)
    organization_id = setup["organization_id"]
    admin_id = setup["admin_id"]
    app_cursor, connect_as_app = app_env
    insert_user(cursor, BYSTANDER_EMAIL)
    token_text, token, digest = new_token("invitation")
    insert_invitation(
        cursor,
        "member",
        organization_id,
        LATE_INVITEE_EMAIL,
        "worker",
        admin_id,
        token_digest=digest,
    )
    revoked_id, revoked_digest = insert_invitation(
        cursor,
        "member",
        organization_id,
        REVOKED_INVITEE_EMAIL,
        "worker",
        admin_id,
        token_digest=new_token("invitation")[2],
    )
    commands = make_operator(lab, runtime_roles)
    legit_session = lab.session()
    completion_session = lab.session()
    sessions = [legit_session, completion_session]
    actions = [
        SessionCallAction(
            legit_session,
            call_legacy_redemption,
            (token, DISPLAY_NAME, VERIFIER, new_token("activation")[2], PROCESS_LIFETIME),
            guarded=True,
        ),
        # The redemption holds the platform guard (written first) and the
        # organization row; the completion writes the guard first, so it
        # waits at the guard, not at the organization row
        SessionCallAction(
            completion_session,
            call_complete_account_activation,
            completion_arguments(lab.env, setup),
        ),
        Action(commands.deactivate_account, REFERENCE, BYSTANDER_EMAIL),
        Action(
            revoke_invitation,
            make_access(admin_id, organization_id),
            revoked_id,
            connect_as_app,
        ),
    ]

    workers = []
    attacker = None
    waiting = None
    try:
        attacker = hold_address_as_owner(lab, LATE_INVITEE_SPELLING)
        queue_behind(lab, attacker, actions, workers)
        waiting = sessions_behind(cursor, attacker.backend_pid)
    finally:
        if attacker is not None:
            attacker.close()
        join_workers(workers)
        for session in sessions:
            session.close()

    # Residual, NOT accepted: raw SQL ignores the service lock_timeout;
    # production controls in the handover. The service level bound is tested
    # below, and a smaller number of waiters is not the secure target.
    assert waiting == F04D_5_RESIDUAL_MEMBER_WAITERS

    # Secure direction: after the rollback everything completes normally
    results = []
    for worker in workers:
        results.append(worker.finish())
    assert results[0][0] == OUTCOME_VALUE
    assert results[1] == (OUTCOME_VALUE, setup["user_id"])
    assert_done(results[2])
    assert results[3] == "revoked"


def test_an_uncommitted_inert_row_currently_queues_an_operator_command_behind_a_member_redemption(
    definer_lab, runtime_roles
):
    # Since SEC-V1-04D-R1 a member redemption writes the platform guard first,
    # so while it waits for the unique address it holds the guard, and an
    # operator command queues directly behind it. Residual, NOT accepted: raw
    # SQL ignores the service lock_timeout; production controls in the
    # handover.
    lab = definer_lab
    cursor = lab.cursor
    setup = redemption_setup(cursor, LATE_INVITEE_EMAIL)
    insert_user(cursor, BYSTANDER_EMAIL)
    commands = make_operator(lab, runtime_roles)
    legit_session = lab.session()
    actions = [
        SessionCallAction(
            legit_session,
            call_legacy_redemption,
            redeem_arguments(setup, new_token("activation")[2]),
            guarded=True,
        ),
        Action(commands.deactivate_account, REFERENCE, BYSTANDER_EMAIL),
    ]

    workers = []
    attacker = None
    waiting = None
    try:
        attacker = hold_address_as_owner(lab, LATE_INVITEE_SPELLING)
        queue_behind(lab, attacker, actions, workers)
        waiting = sessions_behind(cursor, attacker.backend_pid)
    finally:
        if attacker is not None:
            attacker.close()
        join_workers(workers)
        legit_session.close()

    assert waiting == F04D_5_RESIDUAL_MEMBER_GUARD_WAITERS

    # Secure direction: after the rollback both complete normally
    results = []
    for worker in workers:
        results.append(worker.finish())
    assert results[0][0] == OUTCOME_VALUE
    assert_done(results[1])


# P3b. THE WAIT OF THE SERVICES IS BOUNDED (F-04D-5, FIXED AT SERVICE LEVEL)
#
# The legitimate production service call (account_activation.redeem_invitation
# with the real activation role) runs with a transaction-local lock_timeout.
# The tests shorten the bound to 300 ms (DEFINER_LOCK_TIMEOUT_MS and
# OPERATOR_LOCK_TIMEOUT_MS are monkeypatched; no test waits for the 5 or the
# 10 seconds of production). The holder is the activation role in raw SQL
# (a definer call) or, for a held address, the table owner (the activation role
# cannot insert a users row any more), and keeps its transaction OPEN while the
# assertions run. No sleep decides
# anything: the attacker's transaction is open for the whole failed call.

SHORT_LOCK_TIMEOUT_MS = 300

# The failed call must end far below the production bound of 5 seconds (and
# the limits of the test helpers); the server cancels it after 300 ms
BOUNDED_WAIT_LIMIT_SECONDS = 3.0

SERVICE_DISPLAY_NAME = "Bounded Attack Person"
SERVICE_PASSWORD = "synthetic bounded passphrase 31"


class CountingDefinerCall:
    # Wraps the definer call of the service: counts the calls, and keeps the
    # SQLSTATE and the duration of each one. No argument is kept.
    def __init__(self, function):
        self.function = function
        self.calls = 0
        self.sqlstates = []
        self.seconds = []

    def __call__(self, *arguments):
        self.calls += 1
        started = time.monotonic()
        try:
            return self.function(*arguments)
        except AuthStatementError as error:
            self.sqlstates.append(error.sqlstate)
            raise
        finally:
            self.seconds.append(time.monotonic() - started)


def bound_service_waits(monkeypatch):
    # The short bounds of the services, and a counter around the definer call
    # of the redemption. Returns the counter.
    monkeypatch.setattr(account_activation, "DEFINER_LOCK_TIMEOUT_MS", SHORT_LOCK_TIMEOUT_MS)
    monkeypatch.setattr(operator_commands, "OPERATOR_LOCK_TIMEOUT_MS", SHORT_LOCK_TIMEOUT_MS)
    call = CountingDefinerCall(account_activation.call_redeem_invitation)
    monkeypatch.setattr(account_activation, "call_redeem_invitation", call)
    return call


@pytest.fixture
def connect_activation_verifier(definer_lab, runtime_roles, monkeypatch):
    install_test_documents(definer_lab.cursor, monkeypatch)
    _, create_role = runtime_roles
    activation_role = definer_lab.roles.name("activation")
    _, connect = create_role.create_activation_verifier(activation_role)
    return connect


def redeem_by_service(lab, token_text, connect_activation_verifier):
    # The service uses distinct database logins. The test limiter always
    # allows the request to reach the database.
    limiter = make_limiter(FakeStore(), policy_value=DEVELOPMENT_LIFECYCLE_TOKEN_POLICY)
    return account_activation.redeem_invitation(
        token_text,
        SERVICE_DISPLAY_NAME,
        SERVICE_PASSWORD,
        make_source(),
        limiter,
        lab.roles.connect("activation"),
        DEFAULT_BLOCKLIST,
        verifier_connect=connect_activation_verifier,
        acknowledgements=acknowledgements(),
    )


def test_a_service_redemption_behind_an_uncommitted_inert_row_fails_within_the_bound(
    definer_lab, runtime_roles, monkeypatch, connect_activation_verifier
):
    # (a) The table owner (the only writer that can still do this) holds an
    # uncommitted users row of the invited address. The legitimate redemption holds the guard and the organization
    # row while it waits for the unique address; the bound ends the wait.
    lab = definer_lab
    cursor = lab.cursor
    setup = redemption_setup(cursor, LATE_INVITEE_EMAIL)
    insert_user(cursor, BYSTANDER_EMAIL)
    commands = make_operator(lab, runtime_roles)
    call = bound_service_waits(monkeypatch)
    before = database_snapshot(cursor)

    attacker = None
    try:
        attacker = hold_address_as_owner(lab, LATE_INVITEE_SPELLING)
        with pytest.raises(SessionUnavailableError) as raised:
            redeem_by_service(lab, setup["token_text"], connect_activation_verifier)
        # The attacker's transaction is still open from here to the rollback
        failed_calls = call.calls
        failed_sqlstates = list(call.sqlstates)
        failed_seconds = list(call.seconds)
        changed = changed_tables(before, database_snapshot(cursor))
        guard_held = row_is_locked(lab, "platform_guard", 1)
        organization_held = row_is_locked(lab, "organizations", setup["organization_id"])
        still_waiting = sessions_behind(cursor, attacker.backend_pid)
        operator_result = commands.deactivate_account(REFERENCE, BYSTANDER_EMAIL)
        attacker.rollback()
        retried = redeem_by_service(lab, setup["token_text"], connect_activation_verifier)
    finally:
        if attacker is not None:
            attacker.close()

    # A generic temporary failure after exactly one call that was not retried,
    # and that ended within the bound
    assert type(raised.value) is SessionUnavailableError
    assert raised.value.code == UNAVAILABLE_DATABASE
    assert failed_calls == 1
    assert failed_sqlstates == [LOCK_NOT_AVAILABLE]
    assert failed_seconds[0] < BOUNDED_WAIT_LIMIT_SECONDS
    # It wrote nothing, and its locks are released although the attacker's
    # transaction is open: no row is held, nobody waits, and an operator
    # command (which needs the guard) is not blocked
    assert changed == []
    assert guard_held is False
    assert organization_held is False
    assert still_waiting == 0
    assert_done(operator_result)

    # After the attacker's rollback the same call succeeds, in a second try
    assert retried.reason == account_activation.REASON_REDEEMED
    assert retried.process is not None
    assert call.calls == 2
    assert rows(
        cursor,
        "SELECT display_name, role, is_active, lifecycle_state FROM users "
        "WHERE lower(email) = %s",
        (LATE_INVITEE_EMAIL,),
    ) == [(SERVICE_DISPLAY_NAME, "worker", False, "pending")]


def test_an_uncommitted_activation_insert_cannot_hold_an_address(
    definer_lab, monkeypatch, connect_activation_verifier
):
    # SEC-V1-04D-R1B: the former squatting vector is impossible. The attacker
    # (the activation role, raw SQL) tries to reserve the invited address with
    # an uncommitted users row and keeps its connection open. The insert is
    # refused with 42501 (the open transaction is aborted by the error), so no
    # row, no unique index entry, no lock and no waiter exists, and the
    # legitimate redemption of the address succeeds at once: not a 503, not one
    # failed call, no wait for the bound (300 ms here, so a wait would show).
    lab = definer_lab
    cursor = lab.cursor
    setup = redemption_setup(cursor, LATE_INVITEE_EMAIL)
    call = bound_service_waits(monkeypatch)
    before = database_snapshot(cursor)

    attacker = lab.session("activation")
    try:
        with pytest.raises(psycopg.errors.InsufficientPrivilege) as error:
            attacker.cursor.execute(
                "INSERT INTO users (email, display_name, role) VALUES (%s, %s, %s)",
                (LATE_INVITEE_SPELLING, SQUATTER_NAME, SQUATTER_ROLE),
            )
        # The attacker's connection is still open, in an aborted transaction
        attacker_status = attacker.connection.info.transaction_status
        address_rows = scalar(
            cursor, "SELECT COUNT(*) FROM users WHERE lower(email) = %s", (LATE_INVITEE_EMAIL,)
        )
        guard_held = row_is_locked(lab, "platform_guard", 1)
        redeemed = redeem_by_service(lab, setup["token_text"], connect_activation_verifier)
        still_waiting = sessions_behind(cursor, attacker.backend_pid)
    finally:
        attacker.close()

    assert error.value.sqlstate == INSUFFICIENT_PRIVILEGE
    assert attacker_status == psycopg.pq.TransactionStatus.INERROR
    assert address_rows == 0
    assert guard_held is False
    assert still_waiting == 0

    # The legitimate redemption: one call, no failure, no retry
    assert redeemed.reason == account_activation.REASON_REDEEMED
    assert redeemed.process is not None
    assert call.calls == 1
    assert call.sqlstates == []
    assert rows(
        cursor,
        "SELECT display_name, role, is_active, lifecycle_state FROM users "
        "WHERE lower(email) = %s",
        (LATE_INVITEE_EMAIL,),
    ) == [(SERVICE_DISPLAY_NAME, "worker", False, "pending")]
    # Besides the redemption nothing else of the attacker is in the database
    assert scalar(
        cursor, "SELECT COUNT(*) FROM users WHERE display_name = %s", (SQUATTER_NAME,)
    ) == 0
    assert "users" in changed_tables(before, database_snapshot(cursor))


def test_a_service_redemption_behind_a_guard_held_by_a_definer_call_fails_within_the_bound(
    definer_lab, runtime_roles, monkeypatch, connect_activation_verifier
):
    # (b) An open verifier transaction with a valid invitation holds the
    # platform guard. A second redemption and an operator command both have
    # bounded waits for that guard.
    lab = definer_lab
    cursor = lab.cursor
    setup = redemption_setup(cursor, LATE_INVITEE_EMAIL)
    attacker_text, attacker_token, attacker_digest = new_token("invitation")
    insert_invitation(
        cursor,
        "member",
        setup["organization_id"],
        ATTACKER_INVITEE_EMAIL,
        "worker",
        setup["admin_id"],
        token_digest=attacker_digest,
    )
    insert_user(cursor, BYSTANDER_EMAIL)
    commands = make_operator(lab, runtime_roles)
    call = bound_service_waits(monkeypatch)
    before = database_snapshot(cursor)

    attacker = RoleSession(connect_activation_verifier)
    try:
        held = call_outcome(
            call_documented_redemption,
            attacker.cursor,
            (attacker_token, DISPLAY_NAME, VERIFIER, new_token("activation")[2], PROCESS_LIFETIME, PINS),
        )
        with pytest.raises(SessionUnavailableError) as raised:
            redeem_by_service(lab, setup["token_text"], connect_activation_verifier)
        # The attacker's transaction is still open from here to the rollback
        failed_calls = call.calls
        failed_sqlstates = list(call.sqlstates)
        failed_seconds = list(call.seconds)
        changed = changed_tables(before, database_snapshot(cursor))
        guard_held = row_is_locked(lab, "platform_guard", 1)
        operator_result = commands.deactivate_account(REFERENCE, BYSTANDER_EMAIL)
        bystander_state = rows(
            cursor, "SELECT is_active FROM users WHERE lower(email) = %s", (BYSTANDER_EMAIL,)
        )
        attacker.rollback()
        guard_held_after = row_is_locked(lab, "platform_guard", 1)
        retried = redeem_by_service(lab, setup["token_text"], connect_activation_verifier)
    finally:
        attacker.close()

    # The attacker's own call went through and holds the guard
    assert held[0] == OUTCOME_VALUE
    assert guard_held is True
    # The legitimate call: generic failure, one call, no retry, within the bound
    assert type(raised.value) is SessionUnavailableError
    assert raised.value.code == UNAVAILABLE_DATABASE
    assert failed_calls == 1
    assert failed_sqlstates == [LOCK_NOT_AVAILABLE]
    assert failed_seconds[0] < BOUNDED_WAIT_LIMIT_SECONDS
    # Nothing committed (the attacker's rows are not visible), and the
    # operator command returned "unavailable" instead of hanging, without a
    # change of the bystander
    assert changed == []
    assert operator_result.code == CODE_UNAVAILABLE
    assert operator_result.exit_code == EXIT_UNAVAILABLE
    assert bystander_state == [(True,)]

    # After the attacker's rollback the guard is free and the same call succeeds
    assert guard_held_after is False
    assert retried.reason == account_activation.REASON_REDEEMED
    assert retried.process is not None
    assert call.calls == 2
    assert scalar(
        cursor, "SELECT COUNT(*) FROM users WHERE lower(email) = %s", (ATTACKER_INVITEE_EMAIL,)
    ) == 0


# P3c. THE GUARD HELD BY ANY EXISTING INVITATION TOKEN (RESIDUAL)

GUARD_HOLD_OUTCOMES = {
    "open": OUTCOME_VALUE,
    "expired": OUTCOME_NULL,
    "revoked": OUTCOME_NULL,
    "acceptance_with_unrelated_ids": OUTCOME_NULL,
}
GUARD_HOLD_CASES = list(GUARD_HOLD_OUTCOMES.keys())

# An id that no user has, and the digest of no session (32 bytes, SEC-V1-04F)
NO_SUCH_ID = 987654321
NO_SUCH_DIGEST = bytes(32)


@pytest.mark.parametrize("case", GUARD_HOLD_CASES)
def test_any_existing_invitation_token_currently_lets_the_activation_role_hold_the_guard(
    definer_lab, runtime_roles, monkeypatch, case
):
    # The first statement of a redemption (any invitation) and of an
    # acceptance (a member invitation) writes the platform guard as soon as a
    # row with the digest of the token exists, before any decision. So an
    # expired or a revoked token, or an acceptance with ids of nobody, still
    # holds the guard while the attacker keeps the transaction open.
    lab = definer_lab
    cursor = lab.cursor
    setup = redemption_setup(cursor)
    insert_user(cursor, BYSTANDER_EMAIL)
    commands = make_operator(lab, runtime_roles)
    monkeypatch.setattr(operator_commands, "OPERATOR_LOCK_TIMEOUT_MS", SHORT_LOCK_TIMEOUT_MS)
    if case == "expired":
        expire(cursor, "invitations", setup["invitation_id"])
    if case == "revoked":
        revoke_invitation_row(cursor, setup["invitation_id"])
    guard_before = scalar(cursor, "SELECT guard_version FROM platform_guard WHERE id = 1")

    attacker = lab.session()
    try:
        if case == "acceptance_with_unrelated_ids":
            outcome = call_outcome(
                call_accept_invitation,
                attacker.cursor,
                (setup["token"], NO_SUCH_ID, NO_SUCH_DIGEST),
            )
        else:
            outcome = call_outcome(
                call_legacy_redemption,
                attacker.cursor,
                redeem_arguments(setup, new_token("activation")[2]),
            )
        guard_held = row_is_locked(lab, "platform_guard", 1)
        blocked = commands.deactivate_account(REFERENCE, BYSTANDER_EMAIL)
        attacker.rollback()
        guard_held_after = row_is_locked(lab, "platform_guard", 1)
        after = commands.deactivate_account(REFERENCE, BYSTANDER_EMAIL)
    finally:
        attacker.close()

    assert outcome[0] == GUARD_HOLD_OUTCOMES[case]
    # Residual, NOT accepted: any existing invitation token lets the activation
    # role hold the global guard in an open transaction; production controls in
    # the handover. The secure value is False.
    assert guard_held is F04D_5_RESIDUAL_GUARD_HOLD

    # Secure direction: the operator command is bounded (it returns
    # "unavailable" instead of hanging), the rollback frees the guard and the
    # attacker's bump leaves nothing, and the command then completes
    assert blocked.code == CODE_UNAVAILABLE
    assert blocked.exit_code == EXIT_UNAVAILABLE
    assert guard_held_after is False
    assert_done(after)
    assert scalar(cursor, "SELECT guard_version FROM platform_guard WHERE id = 1") == (
        guard_before + 1
    )


def test_a_committed_inert_row_refuses_the_waiting_redemption_cleanly_and_a_retry_adopts_it(
    definer_lab,
):
    # P3 recovery after the attacker's COMMIT: the waiting redemption fails
    # in the unique check (23505 through AuthStatementError), its transaction
    # is rolled back without a partial row, and a retry adopts the inert row.
    lab = definer_lab
    cursor = lab.cursor
    setup = redemption_setup(cursor, LATE_INVITEE_EMAIL)
    legit_session = lab.session()
    before = database_snapshot(cursor)

    workers = []
    attacker = None
    try:
        attacker = hold_address_as_owner(lab, LATE_INVITEE_SPELLING)
        workers.append(
            start_worker(
                SessionCallAction(
                    legit_session,
                    call_legacy_redemption,
                    redeem_arguments(setup, new_token("activation")[2]),
                    guarded=True,
                )
            )
        )
        wait_for_sessions_behind(cursor, 1, attacker.backend_pid)
        attacker.commit()
    finally:
        if attacker is not None:
            attacker.close()
        join_workers(workers)
        legit_session.close()

    outcome = workers[0].finish()
    assert outcome[0] == UNIQUE_VIOLATION
    # Only the attacker's committed row is new
    assert changed_tables(before, database_snapshot(cursor)) == ["users"]
    inert_id = user_id_of(cursor, LATE_INVITEE_EMAIL)

    activation_id = lab.env.call(
        LEGACY_ACTIVATION, call_legacy_redemption, *redeem_arguments(setup, new_token("activation")[2])
    )

    assert activation_id is not None
    assert rows(
        cursor, "SELECT user_id FROM account_activations WHERE id = %s", (activation_id,)
    ) == [(inert_id,)]
    assert rows(
        cursor,
        "SELECT email, role, is_active, lifecycle_state FROM users WHERE id = %s",
        (inert_id,),
    ) == [(LATE_INVITEE_EMAIL, "worker", False, "pending")]
