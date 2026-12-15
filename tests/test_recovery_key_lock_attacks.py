"""Independent lock attack tests of the bounded waits (SEC-V1-04D-R1B).

Written by the test engineer who did not write the implementation. Threat
model: the attacker holds the "activation" runtime database credential and has
a direct SQL connection. Since SEC-V1-04D-R1B it cannot reserve an address any
more (tests/test_address_reservation_attacks.py), but one vector of the
finding F-04D-5 stays reachable: a raw call of a definer function with an
EXISTING invitation token (also an expired or a revoked one) writes the global
platform guard first, and the attacker keeps that transaction open. Every
request that writes the guard queues behind it.

The fix bounds the waits of the legitimate callers:

- require_current_recovery_key (the new set of recovery codes: the regeneration
  with a session, the regeneration with a step-up proof and the recovery
  completion, all of the "auth_state" capability) sets a transaction-local
  lock_timeout of RECOVERY_KEY_LOCK_TIMEOUT_MS before it writes the guard;
- the operator commands that take account fences only (grant-platform-permission,
  revoke-platform-permission, reactivate-account) set OPERATOR_LOCK_TIMEOUT_MS
  first.

A wait that exceeds the bound ends with SQLSTATE 55P03. The transaction is
rolled back and the answer is the generic temporary failure (503 over HTTP, the
result "unavailable" with exit code 4 of an operator command), never retried.

The tests use a bound of 300 ms (no test waits for the 5 or the 10 seconds of
production). The attacker's transaction stays OPEN while the failed request is
checked, so nothing is ordered by a sleep. The tests that must NOT time out
(the serialization of a rotation of the key and a new set) use a very long
bound that is never reached, and the order is made by the lock queue with the
wait helpers.

A test that fails here shows a real weakness: do not weaken it. All data is
synthetic.
"""

import time

import psycopg
import pytest

from carelog.database.repositories.auth_statement import AuthStatementError
from tests.legacy_activation_matrix import call_legacy_redemption
from tests.document_support import PINS
from carelog.database.repositories.call_redeem_invitation import call_redeem_invitation as call_documented_redemption
from carelog.security import lifecycle_support
from carelog.security import mfa_recovery
from carelog.security import operator_commands
from carelog.security.operator_commands import CODE_DONE
from carelog.security.session_service import UNAVAILABLE_DATABASE
from carelog.security.session_service import UNAVAILABLE_ERROR
from carelog.security.session_service import SessionUnavailableError
from carelog.security.tokens import decode_token
from carelog.security.tokens import generate_token
from carelog.security.tokens import hash_token
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import assert_generic_unavailable
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import runtime_roles
from tests.api.test_lifecycle_api import RECOVERY_CODE_COUNT
from tests.api.test_lifecycle_api import RECOVERY_CODES_PATH
from tests.api.test_lifecycle_api import RECOVERY_COMPLETE_PATH
from tests.api.test_lifecycle_api import RECOVERY_PATH
from tests.api.test_lifecycle_api import RECOVERY_START_PATH
from tests.api.test_lifecycle_api import assert_no_store
from tests.api.test_lifecycle_api import invite_by_owner
from tests.api.test_lifecycle_api import new_recovery_codes
from tests.api.test_lifecycle_api import seed_of
from tests.api.test_lifecycle_api import setting
from tests.api.test_lifecycle_api import sign_in
from tests.api.test_lifecycle_api import start_challenge
from tests.api.test_lifecycle_api import step_up
from tests.lifecycle_attack_support import OUTCOME_NULL
from tests.lifecycle_attack_support import RoleSession
from tests.lifecycle_attack_support import call_outcome
from tests.lifecycle_attack_support import changed_tables
from tests.lifecycle_attack_support import database_snapshot
from tests.lifecycle_attack_support import definer_lab
from tests.lifecycle_attack_support import factor_fingerprint
from tests.lifecycle_attack_support import hold_platform_guard
from tests.lifecycle_attack_support import log_hits
from tests.lifecycle_attack_support import response_hits
from tests.lifecycle_attack_support import row_is_locked
from tests.lifecycle_attack_support import sessions_behind
from tests.lifecycle_attack_support import text_hits
from tests.lifecycle_attack_support import token_canaries
from tests.postgres_helpers import insert_recovery_digest_key_row
from tests.test_account_lifecycle_repositories import PROCESS_LIFETIME
from tests.test_account_lifecycle_repositories import VERIFIER
from tests.test_account_lifecycle_repositories import activation_setup
from tests.test_account_lifecycle_repositories import expire
from tests.test_account_lifecycle_repositories import new_token
from tests.test_account_lifecycle_repositories import redeem_arguments
from tests.test_account_lifecycle_repositories import redemption_setup
from tests.test_account_lifecycle_repositories import revoke_invitation as revoke_invitation_row
from tests.test_account_lifecycle_repositories import scalar
from tests.test_definer_race_attacks import make_rotating_operator
from tests.test_definer_race_attacks import run_two_in_order
from tests.test_lifecycle_concurrency import Action
from tests.test_lifecycle_concurrency import make_operator
from tests.test_mfa_flow import SHORT_LOCK_TIMEOUT_MS
from tests.test_mfa_flow import Environment
from tests.test_mfa_flow import RecordingLockTimeout
from tests.test_mfa_flow import clock
from tests.test_mfa_flow import code_at
from tests.test_mfa_flow import count_rows
from tests.test_mfa_flow import digester
from tests.test_mfa_flow import guard_and_fence
from tests.test_mfa_flow import login_with_session
from tests.test_mfa_flow import make_provider
from tests.test_mfa_flow import prepared_user
from tests.test_session_service import WIDE_POLICY

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, clock, definer_lab, http_env, runtime_roles, setting)

REFERENCE = "ATTACK-04D-R1B"
LOCK_NOT_AVAILABLE = "55P03"

# The failed key check (only the check, not the whole request) must end far
# below the production bound of 5 seconds; the server cancels it after the
# short bound. The limit is generous so that a loaded machine does not fail it.
BOUNDED_WAIT_LIMIT_SECONDS = 3.0

# A bound that no test reaches: the serialization tests never time out (the
# bound of the recovery key check and the one of the operator commands)
UNREACHED_BOUND_MS = 20000

# The state of the dead token of the attacker, and how it ends its transaction
DEAD_CASES = ["expired", "revoked"]
ENDS = ["rollback", "commit"]

DEAD_TOKEN_EMAIL = "dead.token.holder@example.com"
DEAD_TOKEN_CALLER = "Dead Token Caller"

# The commands that take the account fence only, and the answer of each one
# for a pending identity once the fence is free (not "unavailable": each runs
# to its own decision)
FENCE_COMMANDS = [
    "grant-platform-permission",
    "revoke-platform-permission",
    "reactivate-account",
]
FENCE_COMMAND_RESULTS = {
    "grant-platform-permission": operator_commands.CODE_ACCOUNT_NOT_ACTIVE,
    "revoke-platform-permission": operator_commands.CODE_UNCHANGED,
    "reactivate-account": operator_commands.CODE_REACTIVATION_REFUSED,
}
FENCE_TARGET_EMAIL = "fence.target.holder@example.com"
FENCE_PERMISSION = "organization-provisioning"

# Words that no answer of a failed request may hold
FORBIDDEN_WORDS = ("55p03", "lock timeout", "canceling", "platform_guard", "sqlstate")


# HELPERS


class CountingKeyCheck:
    # Wraps require_current_recovery_key: counts the calls (a retry would make
    # a second one), keeps the SQLSTATE of every database error and the
    # duration of every call. No argument is kept.
    def __init__(self, function):
        self.function = function
        self.calls = 0
        self.sqlstates = []
        self.seconds = []

    def __call__(self, cursor, material_version):
        self.calls += 1
        started = time.monotonic()
        try:
            return self.function(cursor, material_version)
        except AuthStatementError as error:
            self.sqlstates.append(error.sqlstate)
            raise
        finally:
            self.seconds.append(time.monotonic() - started)


class CapturedCall:
    # A call for a thread that returns an unavailable answer as a value, so
    # the wait helpers can join the thread: ("ok", result) or
    # ("unavailable", code)
    def __init__(self, function, *arguments):
        self.function = function
        self.arguments = arguments

    def __call__(self):
        try:
            return ("ok", self.function(*self.arguments))
        except SessionUnavailableError as error:
            return ("unavailable", error.code)


class RecoveryLockEnv:
    # The definer attack lab, and the environment of test_mfa_flow built on
    # the same roles
    def __init__(self, lab, mfa):
        self.lab = lab
        self.mfa = mfa


@pytest.fixture
def recovery_env(definer_lab):
    lab = definer_lab
    insert_recovery_digest_key_row(lab.cursor)
    mfa = Environment(
        lab.cursor,
        lab.roles.connect("auth"),
        lab.roles.connect("mfa"),
        lab.roles.connect("mfa_maintenance"),
        make_provider(),
        lab.roles.connect("auth_state"),
    )
    return RecoveryLockEnv(lab, mfa)


def bound_recovery_key_waits(monkeypatch, milliseconds):
    # The bound of the recovery key check, a recorder of every bound that is
    # set, and a recorder of the check itself. Returns (check, timeouts).
    monkeypatch.setattr(lifecycle_support, "RECOVERY_KEY_LOCK_TIMEOUT_MS", milliseconds)
    timeouts = RecordingLockTimeout(lifecycle_support.set_local_lock_timeout)
    monkeypatch.setattr(lifecycle_support, "set_local_lock_timeout", timeouts)
    check = CountingKeyCheck(mfa_recovery.require_current_recovery_key)
    monkeypatch.setattr(mfa_recovery, "require_current_recovery_key", check)
    return check, timeouts


def guard_version_of(cursor):
    return scalar(cursor, "SELECT guard_version FROM platform_guard WHERE id = 1")


def hold_guard_with_dead_token(lab, case):
    # The activation role calls redeem_invitation with an invitation that
    # exists but is dead (expired or revoked), gets the uniform refusal (NULL)
    # and keeps its transaction OPEN: it holds the platform guard. Returns
    # (the attacker's session, the setup with the token).
    setup = redemption_setup(lab.cursor, DEAD_TOKEN_EMAIL)
    if case == "expired":
        expire(lab.cursor, "invitations", setup["invitation_id"])
    else:
        revoke_invitation_row(lab.cursor, setup["invitation_id"])

    attacker = lab.session()
    try:
        outcome = call_outcome(
            call_legacy_redemption,
            attacker.cursor,
            redeem_arguments(setup, new_token("activation")[2]),
        )
        assert outcome[0] == OUTCOME_NULL
        assert row_is_locked(lab, "platform_guard", 1) is True
    except BaseException:
        attacker.close()
        raise
    return attacker, setup


def end_attacker_transaction(attacker, end):
    if end == "commit":
        attacker.commit()
    else:
        attacker.rollback()


def account_fence_is_locked(lab, user_id):
    # True if another transaction holds the account fence row of the user. The
    # probe is a SELECT ... FOR UPDATE NOWAIT of the table owner on its own
    # autocommit connection: it never waits and keeps no lock.
    connection = lab.connect_to_test_postgres(database=lab.database)
    locked = False
    try:
        connection.autocommit = True
        try:
            connection.execute(
                "SELECT user_id FROM account_fences WHERE user_id = %s FOR UPDATE NOWAIT",
                (user_id,),
            )
        except psycopg.errors.LockNotAvailable:
            locked = True
    finally:
        connection.close()
    return locked


def assert_no_internal_words(text):
    lowered = text.lower()
    for word in FORBIDDEN_WORDS:
        assert word not in lowered


# A. THE NEW SET BEHIND A GUARD HELD BY A RAW DEFINER CALL


@pytest.mark.parametrize("end", ENDS)
@pytest.mark.parametrize("case", DEAD_CASES)
def test_a_new_set_behind_a_guard_held_by_a_raw_definer_call_is_one_bounded_503(
    recovery_env, clock, monkeypatch, caplog, case, end
):
    lab = recovery_env.lab
    env = recovery_env.mfa
    cursor = lab.cursor
    user_id, seed, authenticator_id = prepared_user(env, clock)
    token = login_with_session(env, clock, user_id, seed)
    check, timeouts = bound_recovery_key_waits(monkeypatch, SHORT_LOCK_TIMEOUT_MS)

    attacker, setup = hold_guard_with_dead_token(lab, case)
    secrets = token_canaries(setup["token_text"], setup["token"])
    before = guard_and_fence(cursor, user_id)
    snapshot_before = database_snapshot(cursor)
    fingerprint_before = factor_fingerprint(cursor, user_id)
    try:
        with pytest.raises(SessionUnavailableError) as raised:
            mfa_recovery.generate_recovery_codes(
                token, env.auth, env.state, digester(), WIDE_POLICY, clock
            )
        # The attacker's transaction is still open from here to its end
        waiting = sessions_behind(cursor, attacker.backend_pid)
        guard_held = row_is_locked(lab, "platform_guard", 1)
        changed = changed_tables(snapshot_before, database_snapshot(cursor))
        during = guard_and_fence(cursor, user_id)
        end_attacker_transaction(attacker, end)
    finally:
        attacker.close()

    # The generic database failure after exactly one bounded wait: not
    # retried, within the bound, with the fixed message
    assert type(raised.value) is SessionUnavailableError
    assert raised.value.code == UNAVAILABLE_DATABASE
    assert str(raised.value) == UNAVAILABLE_ERROR
    assert timeouts.values == [SHORT_LOCK_TIMEOUT_MS]
    assert check.calls == 1
    assert check.sqlstates == [LOCK_NOT_AVAILABLE]
    assert check.seconds[0] < BOUNDED_WAIT_LIMIT_SECONDS
    # The failed request left no waiter and wrote nothing: no recovery set, no
    # code, no consumed proof or marker, no change of the guard or the fence
    assert guard_held is True
    assert waiting == 0
    assert changed == []
    assert during == before
    assert count_rows(cursor, "mfa_recovery_sets") == 0
    assert count_rows(cursor, "mfa_recovery_codes") == 0
    assert factor_fingerprint(cursor, user_id) == fingerprint_before
    # No token and no SQL in what the caller sees or logs
    texts = [str(raised.value), repr(raised.value), repr(raised.value.args)]
    assert text_hits(texts, secrets) == []
    assert_no_internal_words(str(raised.value))
    assert log_hits(caplog, secrets) == []

    # The attacker's own end is irrelevant: the guard is free, and the same
    # request stores the set (the guard moves once for it, and once more for
    # the attacker's committed refusal)
    attacker_bumps = 0
    if end == "commit":
        attacker_bumps = 1
    assert guard_version_of(cursor) == before[0] + attacker_bumps
    outcome = mfa_recovery.generate_recovery_codes(
        token, env.auth, env.state, digester(), WIDE_POLICY, clock
    )

    assert outcome.reason == mfa_recovery.REASON_CREATED
    assert check.calls == 2
    assert count_rows(cursor, "mfa_recovery_sets") == 1
    assert guard_version_of(cursor) == before[0] + attacker_bumps + 1


def test_a_55p03_of_the_recovery_key_check_ends_the_bound_with_its_transaction(
    recovery_env, monkeypatch
):
    # lock_timeout is transaction-local (SET LOCAL): after the 55P03 the
    # transaction is rolled back, the same connection and the next connection
    # have the default lock_timeout again, so the bound never stays on a
    # pooled connection. pg_settings.setting shows it in milliseconds.
    lab = recovery_env.lab
    env = recovery_env.mfa
    monkeypatch.setattr(lifecycle_support, "RECOVERY_KEY_LOCK_TIMEOUT_MS", SHORT_LOCK_TIMEOUT_MS)
    query = "SELECT setting FROM pg_settings WHERE name = 'lock_timeout'"

    holder = hold_platform_guard(lab)
    connection = env.state()
    try:
        with connection.cursor() as cursor:
            cursor.execute(query)
            default = cursor.fetchone()[0]
            connection.rollback()
            with pytest.raises(AuthStatementError) as error:
                lifecycle_support.require_current_recovery_key(cursor, 1)
            connection.rollback()
            cursor.execute(query)
            same_connection_after = cursor.fetchone()[0]
            connection.rollback()
    finally:
        holder.abandon()
        connection.close()

    fresh = env.state()
    try:
        fresh_default = fresh.execute(query).fetchone()[0]
        fresh.rollback()
    finally:
        fresh.close()

    assert error.value.sqlstate == LOCK_NOT_AVAILABLE
    assert default != str(SHORT_LOCK_TIMEOUT_MS)
    assert same_connection_after == default
    assert fresh_default == default


# B. THE ROTATION OF THE KEY AND A NEW SET STILL SERIALIZE


def count_unrevoked_sets(cursor):
    return scalar(
        cursor,
        "SELECT COUNT(*) FROM mfa_recovery_sets AS s WHERE NOT EXISTS "
        "(SELECT 1 FROM mfa_recovery_set_revocations AS r WHERE r.set_id = s.id)",
    )


def highest_key_version(cursor):
    return scalar(cursor, "SELECT MAX(material_version) FROM recovery_digest_keys")


def test_a_set_that_commits_before_a_rotation_is_revoked_by_it(
    recovery_env, clock, monkeypatch
):
    # Both queue behind the guard held by the owner; the set was queued first.
    # The set commits under the old key, then the rotation inserts the new key
    # and revokes every set: a set under the old key is never left unrevoked.
    # The bound does not break this (here it is far longer than any wait).
    lab = recovery_env.lab
    env = recovery_env.mfa
    cursor = lab.cursor
    user_id, seed, authenticator_id = prepared_user(env, clock)
    token = login_with_session(env, clock, user_id, seed)
    check, timeouts = bound_recovery_key_waits(monkeypatch, UNREACHED_BOUND_MS)
    monkeypatch.setattr(operator_commands, "OPERATOR_LOCK_TIMEOUT_MS", UNREACHED_BOUND_MS)
    commands = make_rotating_operator(lab)
    new_set = CapturedCall(
        mfa_recovery.generate_recovery_codes,
        token,
        env.auth,
        env.state,
        digester(),
        WIDE_POLICY,
        clock,
    )
    rotation = Action(commands.provision_recovery_digest_key, REFERENCE, True)

    holder = hold_platform_guard(lab)
    results = run_two_in_order(lab, holder, new_set, rotation)

    assert results[0][0] == "ok"
    assert results[0][1].reason == mfa_recovery.REASON_CREATED
    assert results[1].code == CODE_DONE
    assert highest_key_version(cursor) == 2
    assert count_rows(cursor, "mfa_recovery_sets") == 1
    assert count_unrevoked_sets(cursor) == 0
    assert check.sqlstates == []


def test_a_set_behind_a_rotation_that_commits_in_time_sees_the_new_key_and_refuses(
    recovery_env, clock, monkeypatch
):
    # The rotation was queued first and commits within the bound. The waiting
    # request then reads the new version (each statement has its own
    # snapshot) and refuses with the generic 503: it is not the timeout (the
    # code is the one of a stale key) and it writes no set.
    lab = recovery_env.lab
    env = recovery_env.mfa
    cursor = lab.cursor
    user_id, seed, authenticator_id = prepared_user(env, clock)
    token = login_with_session(env, clock, user_id, seed)
    check, timeouts = bound_recovery_key_waits(monkeypatch, UNREACHED_BOUND_MS)
    monkeypatch.setattr(operator_commands, "OPERATOR_LOCK_TIMEOUT_MS", UNREACHED_BOUND_MS)
    commands = make_rotating_operator(lab)
    new_set = CapturedCall(
        mfa_recovery.generate_recovery_codes,
        token,
        env.auth,
        env.state,
        digester(),
        WIDE_POLICY,
        clock,
    )
    rotation = Action(commands.provision_recovery_digest_key, REFERENCE, True)

    holder = hold_platform_guard(lab)
    results = run_two_in_order(lab, holder, rotation, new_set)

    assert results[0].code == CODE_DONE
    assert results[1] == ("unavailable", lifecycle_support.UNAVAILABLE_RECOVERY_KEY)
    assert highest_key_version(cursor) == 2
    assert count_rows(cursor, "mfa_recovery_sets") == 0
    assert count_rows(cursor, "mfa_recovery_codes") == 0
    assert count_unrevoked_sets(cursor) == 0
    # The refusal came from the key check and not from a lock timeout
    assert check.calls == 1
    assert check.sqlstates == []


# C. THE COMMANDS THAT TAKE THE ACCOUNT FENCE


def run_fence_command(commands, name):
    if name == "grant-platform-permission":
        return commands.grant_platform_permission(REFERENCE, FENCE_TARGET_EMAIL, FENCE_PERMISSION)
    if name == "revoke-platform-permission":
        return commands.revoke_platform_permission(REFERENCE, FENCE_TARGET_EMAIL, FENCE_PERMISSION)
    return commands.reactivate_account(REFERENCE, FENCE_TARGET_EMAIL)


@pytest.mark.parametrize("command", FENCE_COMMANDS)
def test_a_fence_only_command_behind_a_fence_held_by_a_raw_definer_call_is_unavailable(
    definer_lab, runtime_roles, monkeypatch, caplog, command
):
    # A redeemed invitation leaves a pending identity with its account fence.
    # A second, refused call of the same (consumed) token still bumps that
    # fence (a lock counter), so the activation role holds the fence of the
    # identity in an open transaction with a raw definer call. The revocation
    # and the reactivation take the fence and not the platform guard; the
    # grant takes the platform guard first (F-R04), which the redemption holds
    # as well. Each ends after one bounded wait with the result "unavailable"
    # (exit code 4). Once the fence
    # is free each runs to its own decision for a pending identity (it cannot
    # be granted, has nothing to revoke and is not deactivated).
    lab = definer_lab
    cursor = lab.cursor
    setup = activation_setup(lab.env, FENCE_TARGET_EMAIL)
    user_id = setup["user_id"]
    secrets = token_canaries(setup["token_text"], setup["token"])
    commands = make_operator(lab, runtime_roles)
    monkeypatch.setattr(operator_commands, "OPERATOR_LOCK_TIMEOUT_MS", SHORT_LOCK_TIMEOUT_MS)
    timeouts = RecordingLockTimeout(operator_commands.set_local_lock_timeout)
    monkeypatch.setattr(operator_commands, "set_local_lock_timeout", timeouts)

    attacker = lab.session()
    try:
        held = call_outcome(
            call_legacy_redemption,
            attacker.cursor,
            redeem_arguments(setup, new_token("activation")[2]),
        )
        assert held[0] == OUTCOME_NULL
        assert account_fence_is_locked(lab, user_id) is True
        snapshot_before = database_snapshot(cursor)
        messages_before = lab.mailbox.messages

        refused = run_fence_command(commands, command)

        # The attacker's transaction is still open from here to its end
        waiting = sessions_behind(cursor, attacker.backend_pid)
        changed = changed_tables(snapshot_before, database_snapshot(cursor))
        attacker.rollback()
    finally:
        attacker.close()

    # The fixed result, without ids, after one bounded wait and no retry
    assert (refused.code, refused.exit_code, refused.ids) == ("unavailable", 4, ())
    assert timeouts.values == [SHORT_LOCK_TIMEOUT_MS]
    assert waiting == 0
    assert changed == []
    assert lab.mailbox.messages == messages_before
    assert text_hits([repr(refused), refused.code], secrets) == []
    assert_no_internal_words(repr(refused))
    assert log_hits(caplog, secrets) == []

    # After the release the same command is not blocked any more
    after = run_fence_command(commands, command)

    assert after.code == FENCE_COMMAND_RESULTS[command]
    assert timeouts.values == [SHORT_LOCK_TIMEOUT_MS, SHORT_LOCK_TIMEOUT_MS]


# D. THE OTHER CALLERS OVER HTTP: STEP-UP REGENERATION AND RECOVERY COMPLETION


def hold_guard_with_dead_token_over_http(setting):
    # An open verifier transaction holds the guard while the application
    # serves HTTP requests. The expired invitation leaves no business writes.
    env = setting.env
    token = invite_by_owner(setting, DEAD_TOKEN_EMAIL)
    invitation_id = scalar(
        env.cursor, "SELECT id FROM invitations WHERE email_key = %s", (DEAD_TOKEN_EMAIL,)
    )
    expire(env.cursor, "invitations", invitation_id)

    attacker = RoleSession(env.connect_verifier)
    try:
        outcome = call_outcome(
            call_documented_redemption,
            attacker.cursor,
            [
                decode_token(token),
                DEAD_TOKEN_CALLER,
                VERIFIER,
                hash_token(generate_token(), purpose="activation"),
                PROCESS_LIFETIME,
                PINS,
            ],
        )
        assert outcome[0] == OUTCOME_NULL
        assert row_is_locked(env, "platform_guard", 1) is True
    except BaseException:
        attacker.close()
        raise
    return attacker, token


def test_a_step_up_regeneration_behind_a_raw_definer_call_is_a_generic_bounded_503(
    setting, monkeypatch, caplog
):
    env = setting.env
    account = setting.member
    check, timeouts = bound_recovery_key_waits(monkeypatch, SHORT_LOCK_TIMEOUT_MS)
    browser = sign_in(env, account)
    proof = step_up(env, browser, account, "recovery-codes")

    attacker, dead_token = hold_guard_with_dead_token_over_http(setting)
    secrets = {"dead invitation token": dead_token, "step-up proof": proof}
    fingerprint_before = factor_fingerprint(env.cursor, account.user_id)
    snapshot_before = database_snapshot(env.cursor)
    consumptions_before = env.count("step_up_proof_consumptions")
    try:
        response = browser.post(RECOVERY_CODES_PATH)
        guard_held = row_is_locked(env, "platform_guard", 1)
        waiting = sessions_behind(env.cursor, attacker.backend_pid)
        changed = changed_tables(snapshot_before, database_snapshot(env.cursor))
        attacker.rollback()
    finally:
        attacker.close()

    # The one generic body: no token, no SQL, no detail, no cookie
    assert_generic_unavailable(response, secrets=(dead_token, proof))
    assert_no_store(response)
    assert_no_internal_words(response.text)
    assert response_hits(response, secrets) == []
    assert log_hits(caplog, secrets) == []
    assert timeouts.values == [SHORT_LOCK_TIMEOUT_MS]
    assert check.calls == 1
    assert check.sqlstates == [LOCK_NOT_AVAILABLE]
    assert check.seconds[0] < BOUNDED_WAIT_LIMIT_SECONDS
    # Nothing was written: no set, no consumed proof, no change of the account
    assert guard_held is True
    assert waiting == 0
    assert changed == []
    assert env.count("step_up_proof_consumptions") == consumptions_before
    assert factor_fingerprint(env.cursor, account.user_id) == fingerprint_before

    # The proof was not consumed: the same request with the same cookie works
    # once the guard is free
    retried = browser.post(RECOVERY_CODES_PATH)

    assert retried.status_code == 200
    assert len(retried.json()["recovery_codes"]) == RECOVERY_CODE_COUNT
    assert check.calls == 2
    assert env.count("step_up_proof_consumptions") == consumptions_before + 1


def test_a_recovery_completion_behind_a_raw_definer_call_is_a_generic_bounded_503(
    setting, monkeypatch, caplog
):
    env = setting.env
    account = setting.member
    codes = new_recovery_codes(env, account)
    challenger = start_challenge(account)
    redeemed = challenger.post(RECOVERY_PATH, {"recovery_code": codes[0]})
    assert redeemed.status_code == 200
    started = challenger.post(RECOVERY_START_PATH)
    assert started.status_code == 200
    new_seed = seed_of(started.json())
    body = {
        "authenticator_id": started.json()["authenticator_id"],
        "code": code_at(new_seed, env.clock),
    }
    check, timeouts = bound_recovery_key_waits(monkeypatch, SHORT_LOCK_TIMEOUT_MS)

    attacker, dead_token = hold_guard_with_dead_token_over_http(setting)
    secrets = {"dead invitation token": dead_token}
    fingerprint_before = factor_fingerprint(env.cursor, account.user_id)
    snapshot_before = database_snapshot(env.cursor)
    consumptions_before = env.count("mfa_challenge_consumptions")
    try:
        response = challenger.post(RECOVERY_COMPLETE_PATH, body)
        waiting = sessions_behind(env.cursor, attacker.backend_pid)
        changed = changed_tables(snapshot_before, database_snapshot(env.cursor))
        attacker.rollback()
    finally:
        attacker.close()

    assert_generic_unavailable(response, secrets=(dead_token,))
    assert_no_store(response)
    assert_no_internal_words(response.text)
    assert response_hits(response, secrets) == []
    assert log_hits(caplog, secrets) == []
    assert timeouts.values == [SHORT_LOCK_TIMEOUT_MS]
    assert check.calls == 1
    assert check.sqlstates == [LOCK_NOT_AVAILABLE]
    assert check.seconds[0] < BOUNDED_WAIT_LIMIT_SECONDS
    # Nothing was written: the recovery proof is not consumed, no set, no
    # change of the authenticators (the old one is still active)
    assert waiting == 0
    assert changed == []
    assert env.count("mfa_challenge_consumptions") == consumptions_before
    assert factor_fingerprint(env.cursor, account.user_id) == fingerprint_before

    # The same request works once the guard is free
    retried = challenger.post(RECOVERY_COMPLETE_PATH, body)

    assert retried.status_code == 200
    assert len(retried.json()["recovery_codes"]) == RECOVERY_CODE_COUNT
    assert check.calls == 2
    assert env.count("mfa_challenge_consumptions") == consumptions_before + 1
