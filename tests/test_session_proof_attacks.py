"""Attack tests of the session proof of the invitation acceptance
(SEC-V1-04F-R03C, finding F-03), at the level of the database roles.

The legacy function carelog_definer.accept_invitation took the STORED session
digest (sessions.token_digest) as the proof of a session. Anybody who could
read that column (a leak, a backup, a log of a query) could therefore act as
the session. The candidate replaces it with two functions that take the RAW
32-byte session token and compute the purpose-bound digest inside the database:

- accept_verified_invitation(invitation token, user id, session token): the
  first acceptance, which writes one consumption and one membership.
- read_verified_acceptance(invitation token, user id, session token): the
  replay answer, which only reads.

Every call that is an attack is made on a connection that is logged in as the
real activation role (never as the owner). The owner only arranges the data
and reads the result. All data is synthetic. A test that fails here shows a
real weakness: do not weaken the test.

The counters of the locks (platform_guard.guard_version,
organizations.security_version and account_fences.fence_version) are checked
apart from the state tables, see the section on the counters.
"""

import difflib
import hashlib
import time
from pathlib import Path

import psycopg
import pytest

from carelog.database import postgres_migrate
from carelog.database.postgres_migrations import activation_verifier_session_sql
from carelog.database.postgres_migrations.v024_activation_functions import (
    ACCEPT_INVITATION_BODY,
)
from carelog.database.repositories.activation_session_proof import (
    call_accept_verified_invitation as accept_with_pins,
)
from carelog.database.repositories.activation_session_proof import (
    call_read_verified_acceptance,
)
from carelog.security.session_service import revoke_session
from carelog.security.tokens import decode_token
from carelog.security.tokens import generate_token
from carelog.security.tokens import hash_token
from tests.document_support import PINS
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import runtime_roles
from tests.api.auth_http_support import take_snapshot
from tests.api.test_lifecycle_api import invite_by_owner
from tests.api.test_lifecycle_api import setting
from tests.lifecycle_attack_support import OUTCOME_NULL
from tests.lifecycle_attack_support import OUTCOME_VALUE
from tests.lifecycle_attack_support import RoleSession
from tests.lifecycle_attack_support import SessionCallAction
from tests.lifecycle_attack_support import call_outcome
from tests.lifecycle_attack_support import database_hits
from tests.lifecycle_attack_support import token_canaries
from tests.lifecycle_attack_support import hold_platform_guard
from tests.lifecycle_attack_support import run_threads
from tests.lifecycle_attack_support import start_worker
from tests.lifecycle_attack_support import wait_for_blocked_calls
from tests.lifecycle_attack_support import wait_for_lock_waiters
from tests.postgres_helpers import deactivate_user_row
from tests.postgres_helpers import insert_active_identity
from tests.test_activation_verifier_mfa_attacks import run_as
from tests.test_activation_verifier_mfa_attacks import scalar
from tests.test_session_service import WIDE_POLICY

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, http_env, runtime_roles, setting)

NULL_OUTCOME = (OUTCOME_NULL, None)
UNIQUE_VIOLATION = "23505"
REPOSITORY_DIRECTORY = Path(__file__).resolve().parent.parent

# The prefix of the digest of a session token: "carelog-token-v1" 0x00
# "session" 0x00 (carelog/security/tokens.py), as the hex text that is inside
# both function bodies.
SESSION_PREFIX = b"carelog-token-v1\x00session\x00"
SESSION_PREFIX_HEX = "636172656c6f672d746f6b656e2d76310073657373696f6e00"

def call_accept_verified_invitation(cursor, invitation, user_id, session_token):
    return accept_with_pins(cursor, invitation, user_id, session_token, PINS)


FUNCTIONS = {
    "accept": call_accept_verified_invitation,
    "read": call_read_verified_acceptance,
}
FUNCTION_NAMES = ("accept", "read")
FUNCTION_SQL = {
    "accept": "carelog_definer.accept_documented_invitation",
    "read": "carelog_definer.read_verified_acceptance",
}
LEGACY_ACCEPT_STATEMENT = (
    "SELECT carelog_definer.accept_invitation(%s::bytea, %s::integer, %s::bytea)"
)

# What an acceptance may write or what a refusal must leave as it was. The
# counters of the locks are NOT in this list (see the counters section).
STATE_TABLES = (
    "invitations",
    "invitation_consumptions",
    "invitation_revocations",
    "organization_memberships",
    "sessions",
    "session_revocations",
    "users",
    "account_auth_state",
)


# HELPERS: THE DATA


class Case:
    # One person with a live session and an open invitation of its address.
    # The raw tokens are kept as text (what a browser holds) and as bytes
    # (what the function gets).
    def __init__(self, user_id, email, session_id, session_token, invitation_token):
        self.user_id = user_id
        self.email = email
        self.session_id = session_id
        self.session_token = session_token
        self.session_raw = decode_token(session_token)
        self.session_digest = hash_token(session_token, purpose="session")
        self.invitation_token = invitation_token
        self.invitation_raw = decode_token(invitation_token)


def add_session(env, user_id, token=None, assurance="aal2", generation=1):
    # A session row as the owner of the tables. It is 2 hours old and valid
    # for one more day, so a later test step can end it by moving expires_at.
    # Returns (session id, token text).
    if token is None:
        token = generate_token()
    env.cursor.execute(
        "INSERT INTO sessions (user_id, token_digest, auth_generation, "
        "assurance_level, created_at, expires_at) VALUES (%s, %s, %s, %s, "
        "(clock_timestamp() AT TIME ZONE 'UTC') - interval '2 hours', "
        "(clock_timestamp() AT TIME ZONE 'UTC') + interval '1 day') RETURNING id",
        (user_id, hash_token(token, purpose="session"), generation, assurance),
    )
    return (env.cursor.fetchone()[0], token)


def make_person(env, email):
    # An active identity (with its fence and generation 1)
    identity = insert_active_identity(env.cursor, email, with_authenticator=False)
    return identity["user_id"]


def arrange(setting, label):
    # A person, a live aal2 session of it and an open invitation of its address
    env = setting.env
    email = label + ".proof.sec27@example.com"
    user_id = make_person(env, email)
    session_id, session_token = add_session(env, user_id)
    invitation_token = invite_by_owner(setting, email)
    return Case(user_id, email, session_id, session_token, invitation_token)


def arguments_of(case, invitation=None, user_id=None, session=None):
    # The three values of a call, correct unless changed
    if invitation is None:
        invitation = case.invitation_raw
    if user_id is None:
        user_id = case.user_id
    if session is None:
        session = case.session_raw
    return (invitation, user_id, session)


def activation_call(env, name, arguments):
    # One call on its own connection of the real activation login
    return run_as(env.connect_activation, FUNCTIONS[name], arguments)


def accept_legitimately(env, case):
    outcome = activation_call(env, "accept", arguments_of(case))
    assert outcome[0] == OUTCOME_VALUE
    return outcome[1]


def prepare(setting, label, name):
    # The case for a refusal test of one function: the replay function needs an
    # invitation that was really accepted, the first acceptance needs an open one
    case = arrange(setting, label)
    if name == "read":
        accept_legitimately(setting.env, case)
    return case


def state_of(env):
    return take_snapshot(env.cursor, STATE_TABLES)


def counters_of(env, case):
    # The three lock counters of the case: the platform guard, the organization
    # of the invitation and the account fence of the person
    return (
        scalar(env, "SELECT guard_version FROM platform_guard WHERE id = 1"),
        scalar(env, "SELECT SUM(security_version) FROM organizations"),
        scalar(env, "SELECT fence_version FROM account_fences WHERE user_id = %s", (case.user_id,)),
        scalar(env, "SELECT SUM(fence_version) FROM account_fences"),
    )


def count_of(env, table, case):
    return scalar(env, "SELECT COUNT(*) FROM " + table + " WHERE user_id = %s", (case.user_id,))


def assert_refused_without_effect(env, name, case, arguments):
    # The call gets NULL and no table of the state changes
    before = state_of(env)
    outcome = activation_call(env, name, arguments)
    assert outcome == NULL_OUTCOME
    assert state_of(env) == before


def assert_not_accepted(outcome):
    # A refusal: no value (a NULL, or an error of the types)
    assert outcome[0] != OUTCOME_VALUE


def revoke_by_owner(env, case):
    env.cursor.execute(
        "INSERT INTO session_revocations (session_id) VALUES (%s)", (case.session_id,)
    )


def expire_by_owner(env, case):
    env.cursor.execute(
        "UPDATE sessions SET expires_at = created_at + interval '1 second' WHERE id = %s",
        (case.session_id,),
    )


def append_generation(env, case):
    env.cursor.execute(
        "INSERT INTO account_auth_state (user_id, auth_generation) VALUES (%s, 2)",
        (case.user_id,),
    )


def lower_assurance(env, case):
    env.cursor.execute(
        "UPDATE sessions SET assurance_level = 'aal1' WHERE id = %s", (case.session_id,)
    )


def runtime_logins(env):
    # Every runtime login that the fixture creates: activation, verifier, auth,
    # auth_state, mfa, rate_limit, recovery, credential and the application
    return (
        ("activation", env.connect_activation),
        ("verifier", env.connect_verifier),
        ("auth", env.connect_as_auth),
        ("auth_state", env.state),
        ("mfa", env.mfa),
        ("rate_limit", env.connect_rate_limit),
        ("recovery", env.connect_recovery),
        ("credential", env.connect_credential),
        ("app", env.connect_app),
    )


def read_digest_as_auth(env, session_id):
    # The stored digest as the real auth login reads it (None if it cannot)
    connection = env.connect_as_auth()
    try:
        try:
            row = connection.execute(
                "SELECT token_digest FROM sessions WHERE id = %s", (session_id,)
            ).fetchone()
        except psycopg.errors.InsufficientPrivilege:
            return None
    finally:
        connection.close()
    return bytes(row[0])


# 1. THE CORRECT ORIGINAL SESSION SECRET IS ACCEPTED


def test_the_original_session_secret_is_accepted_and_writes_one_consumption_and_one_membership(
    setting,
):
    env = setting.env
    case = arrange(setting, "positive")
    assert count_of(env, "invitation_consumptions", case) == 0

    outcome = activation_call(env, "accept", arguments_of(case))

    assert outcome == (OUTCOME_VALUE, setting.org)
    env.cursor.execute(
        "SELECT mode FROM invitation_consumptions WHERE user_id = %s", (case.user_id,)
    )
    assert env.cursor.fetchall() == [("acceptance",)]
    env.cursor.execute(
        "SELECT organization_id, role, is_active FROM organization_memberships "
        "WHERE user_id = %s",
        (case.user_id,),
    )
    assert env.cursor.fetchall() == [(setting.org, "worker", True)]


# 2. THE SESSION ID ALONE IS REJECTED


@pytest.mark.parametrize("name", FUNCTION_NAMES)
def test_the_numeric_session_id_alone_is_refused_by_both_functions(setting, name):
    env = setting.env
    case = prepare(setting, "idonly" + name, name)
    before = state_of(env)
    identifier = case.session_id
    candidates = [
        str(identifier).encode("ascii"),
        identifier.to_bytes(32, "big"),
        identifier.to_bytes(32, "little"),
        identifier.to_bytes(8, "big"),
        hashlib.sha256(str(identifier).encode("ascii")).digest(),
    ]

    for candidate in candidates:
        outcome = activation_call(env, name, arguments_of(case, session=candidate))
        assert outcome == NULL_OUTCOME

    # The numeric id itself is not even a bytea: it is never a proof
    outcome = activation_call(env, name, arguments_of(case, session=identifier))
    assert_not_accepted(outcome)
    assert state_of(env) == before


# 3. THE STORED SESSION DIGEST IS REJECTED


def digest_candidates(digest):
    # The stored digest in the forms an attacker would try
    return [
        digest,
        hashlib.sha256(digest).digest(),
        hashlib.sha256(SESSION_PREFIX + digest).digest(),
        digest.hex().encode("ascii"),
        digest.hex().upper().encode("ascii"),
    ]


@pytest.mark.parametrize("name", FUNCTION_NAMES)
def test_the_stored_session_digest_read_by_the_owner_is_refused_by_both_functions(setting, name):
    env = setting.env
    case = prepare(setting, "ownerdigest" + name, name)
    env.cursor.execute("SELECT token_digest FROM sessions WHERE id = %s", (case.session_id,))
    stored = bytes(env.cursor.fetchone()[0])
    assert stored == case.session_digest
    before = state_of(env)

    for candidate in digest_candidates(stored):
        outcome = activation_call(env, name, arguments_of(case, session=candidate))
        assert outcome == NULL_OUTCOME

    assert state_of(env) == before


@pytest.mark.parametrize("name", FUNCTION_NAMES)
def test_the_stored_session_digest_read_by_the_auth_login_is_refused_by_both_functions(
    setting, name
):
    # The leak scenario: the auth login reads sessions.token_digest to validate
    # a session. If it can read it, it holds exactly the value that the legacy
    # function accepted as the proof of the session.
    env = setting.env
    case = prepare(setting, "authdigest" + name, name)
    leaked = read_digest_as_auth(env, case.session_id)
    if leaked is None:
        # The auth login cannot read the column: the owner copy is the leak
        leaked = case.session_digest
    assert leaked == case.session_digest
    before = state_of(env)

    for candidate in digest_candidates(leaked):
        outcome = activation_call(env, name, arguments_of(case, session=candidate))
        assert outcome == NULL_OUTCOME

    assert state_of(env) == before
    # The real secret still works for the right person, so the refusal above
    # is about the value and not about a broken arrangement
    if name == "read":
        again = activation_call(env, name, arguments_of(case))
        assert again == (OUTCOME_VALUE, setting.org)


# 4. ANOTHER SESSION'S SECRET IS REJECTED


@pytest.mark.parametrize("name", FUNCTION_NAMES)
def test_the_valid_session_secret_of_another_user_is_refused_for_the_victim_user_id(
    setting, name
):
    env = setting.env
    victim = prepare(setting, "victim" + name, name)
    attacker_id = make_person(env, "attacker" + name + ".proof.sec27@example.com")
    attacker_session_id, attacker_token = add_session(env, attacker_id)
    assert attacker_session_id != victim.session_id

    assert_refused_without_effect(
        env, name, victim, arguments_of(victim, session=decode_token(attacker_token))
    )


# 5. THE WRONG USER'S SESSION


@pytest.mark.parametrize("name", FUNCTION_NAMES)
def test_a_valid_session_secret_with_a_different_user_id_is_refused(setting, name):
    env = setting.env
    first = prepare(setting, "ownerof" + name, name)
    other = prepare(setting, "otheruser" + name, name)

    # The session of the first person, the user id and invitation of the other
    assert_refused_without_effect(
        env,
        name,
        other,
        arguments_of(other, session=first.session_raw),
    )
    # The session of the first person with the user id of the other person
    # and the invitation of the first person
    assert_refused_without_effect(
        env,
        name,
        first,
        arguments_of(first, user_id=other.user_id),
    )


# 6. REVOKED AND EXPIRED SESSIONS


@pytest.mark.parametrize("name", FUNCTION_NAMES)
def test_a_revoked_session_is_refused_by_both_functions(setting, name):
    env = setting.env
    case = prepare(setting, "revoked" + name, name)
    revoke_by_owner(env, case)

    assert_refused_without_effect(env, name, case, arguments_of(case))


@pytest.mark.parametrize("name", FUNCTION_NAMES)
def test_an_expired_session_is_refused_by_both_functions(setting, name):
    env = setting.env
    case = prepare(setting, "expired" + name, name)
    expire_by_owner(env, case)

    assert_refused_without_effect(env, name, case, arguments_of(case))


# 7. A STALE AUTHENTICATION GENERATION


@pytest.mark.parametrize("name", FUNCTION_NAMES)
def test_a_session_of_an_older_generation_is_refused_by_both_functions(setting, name):
    env = setting.env
    case = prepare(setting, "stale" + name, name)
    append_generation(env, case)

    assert_refused_without_effect(env, name, case, arguments_of(case))


# 8. ASSURANCE BELOW aal2


@pytest.mark.parametrize("name", FUNCTION_NAMES)
def test_a_session_below_aal2_is_refused_by_both_functions(setting, name):
    env = setting.env
    case = prepare(setting, "aalone" + name, name)
    lower_assurance(env, case)

    assert_refused_without_effect(env, name, case, arguments_of(case))


# 9. FIRST ACCEPTANCE AND LEGITIMATE REPLAY


def test_the_replay_with_the_same_secret_gives_the_same_organization_and_writes_nothing(setting):
    env = setting.env
    case = arrange(setting, "replaysame")
    first = accept_legitimately(env, case)
    before = state_of(env)

    replayed = activation_call(env, "read", arguments_of(case))

    assert replayed == (OUTCOME_VALUE, first)
    assert first == setting.org
    assert state_of(env) == before


def test_the_replay_with_another_valid_session_of_the_same_user_gives_the_same_organization(
    setting,
):
    # The replay is bound to the person and to a valid session, not to the
    # session that made the first acceptance
    env = setting.env
    case = arrange(setting, "replayother")
    first = accept_legitimately(env, case)
    second_id, second_token = add_session(env, case.user_id)
    assert second_id != case.session_id
    before = state_of(env)

    replayed = activation_call(
        env, "read", arguments_of(case, session=decode_token(second_token))
    )

    assert replayed == (OUTCOME_VALUE, first)
    assert state_of(env) == before


def test_the_replay_still_works_after_the_first_session_was_revoked_if_another_is_valid(setting):
    env = setting.env
    case = arrange(setting, "replayrevoked")
    first = accept_legitimately(env, case)
    second_id, second_token = add_session(env, case.user_id)
    revoke_by_owner(env, case)

    revoked = activation_call(env, "read", arguments_of(case))
    valid = activation_call(
        env, "read", arguments_of(case, session=decode_token(second_token))
    )

    assert revoked == NULL_OUTCOME
    assert valid == (OUTCOME_VALUE, first)


# 10. THE REPLAY WITHOUT THE CORRECT SESSION SECRET


def test_the_replay_without_the_correct_session_secret_is_refused_in_every_case(setting):
    env = setting.env
    case = arrange(setting, "replaymany")
    accept_legitimately(env, case)
    other_id = make_person(env, "replaymany.other.proof.sec27@example.com")
    other_session_id, other_token = add_session(env, other_id)
    before = state_of(env)
    guard_before = counters_of(env, case)

    refused_arguments = [
        arguments_of(case, session=case.session_digest),
        arguments_of(case, session=decode_token(other_token)),
        arguments_of(case, session=bytes(32)),
        arguments_of(case, session=case.session_raw[:31]),
        arguments_of(case, session=case.session_raw + b"\x00"),
        arguments_of(case, user_id=other_id),
        arguments_of(case, invitation=case.session_raw),
        arguments_of(case, invitation=bytes(32)),
    ]
    for arguments in refused_arguments:
        assert activation_call(env, "read", arguments) == NULL_OUTCOME

    assert state_of(env) == before
    assert counters_of(env, case) == guard_before


@pytest.mark.parametrize("condition", ["revoked", "expired", "stale_generation", "aal1"])
def test_the_replay_with_a_broken_session_is_refused_and_counts_nothing(setting, condition):
    env = setting.env
    case = arrange(setting, "replaybroken" + condition)
    accept_legitimately(env, case)
    if condition == "revoked":
        revoke_by_owner(env, case)
    if condition == "expired":
        expire_by_owner(env, case)
    if condition == "stale_generation":
        append_generation(env, case)
    if condition == "aal1":
        lower_assurance(env, case)
    counters_before = counters_of(env, case)

    assert_refused_without_effect(env, "read", case, arguments_of(case))

    assert counters_of(env, case) == counters_before


def test_the_replay_for_a_deactivated_user_is_refused(setting):
    env = setting.env
    case = arrange(setting, "replaydeactivated")
    accept_legitimately(env, case)
    deactivate_user_row(env.cursor, case.user_id)

    assert_refused_without_effect(env, "read", case, arguments_of(case))


def test_the_replay_for_a_deactivated_membership_is_refused(setting):
    env = setting.env
    case = arrange(setting, "replaymembership")
    accept_legitimately(env, case)
    env.cursor.execute(
        "UPDATE organization_memberships SET is_active = FALSE WHERE user_id = %s",
        (case.user_id,),
    )

    assert_refused_without_effect(env, "read", case, arguments_of(case))


def test_no_read_of_the_replay_function_changes_a_row_or_a_counter(setting):
    # Successful and refused reads alike
    env = setting.env
    case = arrange(setting, "readnever")
    accept_legitimately(env, case)
    other_id = make_person(env, "readnever.other.proof.sec27@example.com")
    other_session_id, other_token = add_session(env, other_id)
    before = state_of(env)
    counters_before = counters_of(env, case)

    activation_call(env, "read", arguments_of(case))
    activation_call(env, "read", arguments_of(case, session=case.session_digest))
    activation_call(env, "read", arguments_of(case, session=decode_token(other_token)))
    activation_call(env, "read", arguments_of(case, invitation=bytes(32)))

    assert state_of(env) == before
    assert counters_of(env, case) == counters_before


# 11. A REPLAY CANNOT CREATE A MEMBERSHIP


def test_the_replay_function_for_an_invitation_that_was_never_accepted_creates_nothing(setting):
    env = setting.env
    case = arrange(setting, "neveraccepted")
    before = state_of(env)
    counters_before = counters_of(env, case)

    outcome = activation_call(env, "read", arguments_of(case))

    assert outcome == NULL_OUTCOME
    assert state_of(env) == before
    assert counters_of(env, case) == counters_before
    assert count_of(env, "invitation_consumptions", case) == 0
    assert count_of(env, "organization_memberships", case) == 0


def test_a_second_first_acceptance_of_the_same_invitation_makes_no_second_membership(setting):
    env = setting.env
    case = arrange(setting, "twice")
    first = accept_legitimately(env, case)
    before = state_of(env)

    second = activation_call(env, "accept", arguments_of(case))

    assert first == setting.org
    # The consumption is unique: the second call is a NULL (the decision sees
    # the consumption) or a unique violation, never a value
    assert second == NULL_OUTCOME or second[0] == UNIQUE_VIOLATION
    assert state_of(env) == before
    assert count_of(env, "invitation_consumptions", case) == 1
    assert count_of(env, "organization_memberships", case) == 1


# 12. THE OLD SQL INTERFACE ALLOWS NO BYPASS


def test_the_legacy_acceptance_with_the_stored_digest_is_refused_for_every_runtime_login(
    setting,
):
    env = setting.env
    case = arrange(setting, "legacy")
    before = state_of(env)
    for label, connect in runtime_logins(env):
        connection = connect()
        try:
            with pytest.raises(psycopg.errors.InsufficientPrivilege) as raised:
                connection.execute(
                    LEGACY_ACCEPT_STATEMENT,
                    (case.invitation_raw, case.user_id, case.session_digest),
                )
            assert raised.value.sqlstate == "42501"
        finally:
            connection.close()

    assert state_of(env) == before
    assert count_of(env, "organization_memberships", case) == 0


def test_the_execute_matrix_of_every_acceptance_function_is_exact(setting, runtime_roles):
    env = setting.env
    owner, create_role = runtime_roles
    definer_role = create_role.definer_roles[0]
    env.cursor.execute(
        "SELECT n.nspname, p.proname, oidvectortypes(p.proargtypes), p.oid, "
        "p.prosecdef, p.proisstrict, r.rolname, p.proconfig "
        "FROM pg_proc AS p JOIN pg_namespace AS n ON n.oid = p.pronamespace "
        "JOIN pg_roles AS r ON r.oid = p.proowner "
        "WHERE p.proname LIKE 'accept%' OR p.proname LIKE 'read%' "
        "ORDER BY p.proname"
    )
    rows = env.cursor.fetchall()
    found = []
    for row in rows:
        found.append((row[0], row[1], row[2]))
    # Exactly these functions named accept* or read* in any schema, no
    # overload (R03D added the two bounded pre-reads)
    assert found == [
        ("carelog_definer", "accept_documented_invitation", "bytea, integer, bytea, text, text, text, text"),
        ("carelog_definer", "accept_invitation", "bytea, integer, bytea"),
        ("carelog_definer", "accept_verified_invitation", "bytea, integer, bytea"),
        ("carelog_definer", "read_activation_authenticator", "bytea, bigint"),
        ("carelog_definer", "read_activation_process", "bytea"),
        ("carelog_definer", "read_invitation_summary", "bytea"),
        ("carelog_definer", "read_verified_acceptance", "bytea, integer, bytea"),
    ]

    logins = {}
    for label, connect in runtime_logins(env):
        connection = connect()
        try:
            logins[label] = connection.execute("SELECT current_user").fetchone()[0]
        finally:
            connection.close()
    expected = {}
    function_names = (
        "accept_documented_invitation",
        "accept_invitation",
        "accept_verified_invitation",
        "read_activation_authenticator",
        "read_activation_process",
        "read_invitation_summary",
        "read_verified_acceptance",
    )
    for function_name in function_names:
        expected[function_name] = {"public": False}
        for label in logins:
            expected[function_name][label] = False
    # The activation login: the two session functions and the invitation read
    expected["accept_documented_invitation"]["activation"] = True
    expected["read_verified_acceptance"]["activation"] = True
    expected["read_invitation_summary"]["activation"] = True
    # The verifier login: the authenticator read and the process read
    expected["read_activation_authenticator"]["verifier"] = True
    expected["read_activation_process"]["verifier"] = True
    for row in rows:
        name = row[1]
        function_oid = row[3]
        actual = {}
        for label in logins:
            actual[label] = scalar(
                env,
                "SELECT has_function_privilege(%s, %s::oid, 'EXECUTE')",
                (logins[label], function_oid),
            )
        actual["public"] = scalar(
            env, "SELECT has_function_privilege('public', %s::oid, 'EXECUTE')", (function_oid,)
        )
        assert actual == expected[name]
        assert row[4] is True
        assert row[5] is True
        assert row[6] == definer_role
        assert row[7] == postgres_migrate.DEFINER_SEARCH_PATH


@pytest.mark.parametrize("name", FUNCTION_NAMES)
def test_a_null_argument_gives_null_and_changes_nothing(setting, name):
    # The functions are STRICT: a NULL argument ends the call without any work
    env = setting.env
    case = prepare(setting, "strict" + name, name)
    before = state_of(env)
    counters_before = counters_of(env, case)
    statement = "SELECT " + FUNCTION_SQL[name] + "(%s::bytea, %s::integer, %s::bytea)"
    values = [
        (None, case.user_id, case.session_raw),
        (case.invitation_raw, None, case.session_raw),
        (case.invitation_raw, case.user_id, None),
    ]

    if name == "accept":
        statement = statement[:-1] + ", %s::text, %s::text, %s::text, %s::text)"
        extended = []
        for arguments in values:
            extended.append((*arguments, *PINS))
        for index in range(len(PINS)):
            pins = list(PINS)
            pins[index] = None
            extended.append((case.invitation_raw, case.user_id, case.session_raw, *pins))
        values = extended

    for parameters in values:
        connection = env.connect_activation()
        try:
            row = connection.execute(statement, parameters).fetchone()
            connection.commit()
        finally:
            connection.close()
        assert row == (None,)

    assert state_of(env) == before
    assert counters_of(env, case) == counters_before


# 13. REJECTED CALLS CHANGE NO AUTHORIZATION STATE; THE COUNTERS ARE APART
#
# What accept_verified_invitation may bump, by its body (the v024 body, only
# the session proof is replaced), BEFORE it decides, and which stays even if
# the decision is a refusal (the call COMMITS a NULL):
# - platform_guard.guard_version: +1 only if an invitation of kind 'member'
#   has this token digest;
# - organizations.security_version of that invitation: +1 under the same
#   condition;
# - account_fences.fence_version of the user: +1 only if that invitation names
#   the address of exactly this user id.
# For an unknown invitation token no counter moves. read_verified_acceptance
# never moves a counter.


def test_a_refused_acceptance_of_a_known_invitation_bumps_exactly_the_three_counters(setting):
    env = setting.env
    case = arrange(setting, "countersknown")
    other_id = make_person(env, "countersknown.other.proof.sec27@example.com")
    other_session_id, other_token = add_session(env, other_id)
    guard_before = scalar(env, "SELECT guard_version FROM platform_guard WHERE id = 1")
    organization_before = scalar(
        env, "SELECT security_version FROM organizations WHERE id = %s", (setting.org,)
    )
    fence_before = scalar(
        env, "SELECT fence_version FROM account_fences WHERE user_id = %s", (case.user_id,)
    )
    other_fence_before = scalar(
        env, "SELECT fence_version FROM account_fences WHERE user_id = %s", (other_id,)
    )
    before = state_of(env)

    # The right person and invitation with the wrong session secret
    outcome = activation_call(
        env, "accept", arguments_of(case, session=decode_token(other_token))
    )

    assert outcome == NULL_OUTCOME
    assert state_of(env) == before
    assert scalar(env, "SELECT guard_version FROM platform_guard WHERE id = 1") == guard_before + 1
    assert scalar(
        env, "SELECT security_version FROM organizations WHERE id = %s", (setting.org,)
    ) == organization_before + 1
    assert scalar(
        env, "SELECT fence_version FROM account_fences WHERE user_id = %s", (case.user_id,)
    ) == fence_before + 1
    assert scalar(
        env, "SELECT fence_version FROM account_fences WHERE user_id = %s", (other_id,)
    ) == other_fence_before


def test_a_refused_acceptance_by_another_user_does_not_bump_the_fence_of_that_user(setting):
    # The invitation names the address of the first person: the fence of the
    # caller's user id is not that of the invitation, so it does not move
    env = setting.env
    case = arrange(setting, "countersother")
    other_id = make_person(env, "countersother.other.proof.sec27@example.com")
    other_session_id, other_token = add_session(env, other_id)
    other_fence_before = scalar(
        env, "SELECT fence_version FROM account_fences WHERE user_id = %s", (other_id,)
    )
    fence_before = scalar(
        env, "SELECT fence_version FROM account_fences WHERE user_id = %s", (case.user_id,)
    )
    before = state_of(env)

    outcome = activation_call(
        env,
        "accept",
        (case.invitation_raw, other_id, decode_token(other_token)),
    )

    assert outcome == NULL_OUTCOME
    assert state_of(env) == before
    assert scalar(
        env, "SELECT fence_version FROM account_fences WHERE user_id = %s", (other_id,)
    ) == other_fence_before
    assert scalar(
        env, "SELECT fence_version FROM account_fences WHERE user_id = %s", (case.user_id,)
    ) == fence_before


def test_a_refused_acceptance_of_an_unknown_invitation_token_moves_no_counter(setting):
    env = setting.env
    case = arrange(setting, "countersunknown")
    counters_before = counters_of(env, case)
    before = state_of(env)

    outcome = activation_call(
        env, "accept", arguments_of(case, invitation=decode_token(generate_token()))
    )

    assert outcome == NULL_OUTCOME
    assert state_of(env) == before
    assert counters_of(env, case) == counters_before


# 14. CONCURRENCY


def revoke_by_service(env, token):
    # The real revocation of the session service: the marker first, then the
    # fenced transaction
    return revoke_session(token, env.connect_as_auth, WIDE_POLICY)


class RevokeAction:
    def __init__(self, env, token):
        self.env = env
        self.token = token

    def __call__(self):
        return revoke_by_service(self.env, self.token)


def test_a_revocation_that_committed_before_the_decision_refuses_the_acceptance(setting):
    env = setting.env
    case = arrange(setting, "revokefirst")
    before_revoke = state_of(env)

    assert revoke_by_service(env, case.session_token) is True
    outcome = activation_call(env, "accept", arguments_of(case))

    assert outcome == NULL_OUTCOME
    assert count_of(env, "invitation_consumptions", case) == 0
    assert count_of(env, "organization_memberships", case) == 0
    assert state_of(env) != before_revoke
    assert scalar(
        env, "SELECT COUNT(*) FROM session_revocations WHERE session_id = %s", (case.session_id,)
    ) == 1


def test_an_acceptance_that_holds_the_fence_makes_the_revocation_wait_and_both_finish(setting):
    # The acceptance has decided and holds the account fence (its transaction is
    # open). The revocation of the same session writes its marker and then waits
    # for the fence. When the acceptance commits, the revocation finishes. The
    # invariant: a membership is never made by a session that was already
    # revoked at the time of the decision.
    env = setting.env
    case = arrange(setting, "revokewait")
    holder = RoleSession(env.connect_activation)
    waiting = None
    try:
        outcome = call_outcome(
            call_accept_verified_invitation, holder.cursor, arguments_of(case)
        )
        assert outcome == (OUTCOME_VALUE, setting.org)

        waiting = start_worker(RevokeAction(env, case.session_token))
        wait_for_lock_waiters(env.cursor, 1, "account_fences")
        holder.commit()
    finally:
        holder.close()

    assert waiting.finish() is True
    assert count_of(env, "invitation_consumptions", case) == 1
    assert count_of(env, "organization_memberships", case) == 1
    # The acceptance decided first and succeeded, the session is revoked, and
    # a replay with the revoked session's raw token is refused while the
    # membership exists exactly once
    assert scalar(
        env, "SELECT COUNT(*) FROM session_revocations WHERE session_id = %s", (case.session_id,)
    ) == 1
    replay = activation_call(env, "read", arguments_of(case))
    assert replay == NULL_OUTCOME
    assert count_of(env, "organization_memberships", case) == 1
    assert count_of(env, "invitation_consumptions", case) == 1


def test_two_concurrent_first_acceptances_of_one_invitation_make_one_membership(setting):
    env = setting.env
    case = arrange(setting, "concurrent")
    second_id, second_token = add_session(env, case.user_id)
    first_session = RoleSession(env.connect_activation)
    second_session = RoleSession(env.connect_activation)
    try:
        results = run_threads(
            [
                SessionCallAction(
                    first_session, call_accept_verified_invitation, arguments_of(case)
                ),
                SessionCallAction(
                    second_session,
                    call_accept_verified_invitation,
                    arguments_of(case, session=decode_token(second_token)),
                ),
            ]
        )
    finally:
        first_session.close()
        second_session.close()

    values = 0
    others = []
    for result in results:
        if result[0] == OUTCOME_VALUE:
            values = values + 1
        else:
            others.append(result)
    assert values == 1
    assert len(others) == 1
    assert others[0] == NULL_OUTCOME or others[0][0] == UNIQUE_VIOLATION
    assert count_of(env, "invitation_consumptions", case) == 1
    assert count_of(env, "organization_memberships", case) == 1


def test_an_acceptance_that_waited_on_a_lock_past_the_session_expiry_is_refused(setting):
    # The clock is read inside the statement after the locks (fresh clock): a
    # wait behind the platform guard that outlasts the session ends in a refusal
    env = setting.env
    case = arrange(setting, "waitexpiry")
    env.cursor.execute(
        "UPDATE sessions SET expires_at = (clock_timestamp() AT TIME ZONE 'UTC') "
        "+ interval '4 seconds' WHERE id = %s",
        (case.session_id,),
    )
    session = RoleSession(env.connect_activation)
    holder = hold_platform_guard(env)
    worker = None
    try:
        worker = start_worker(
            SessionCallAction(session, call_accept_verified_invitation, arguments_of(case))
        )
        wait_for_blocked_calls(
            env.cursor, 1, "carelog_definer.accept_documented_invitation(", holder.backend_pid
        )
        deadline = time.monotonic() + 20
        expired = False
        while not expired and time.monotonic() < deadline:
            expired = scalar(
                env,
                "SELECT (clock_timestamp() AT TIME ZONE 'UTC') > expires_at "
                "FROM sessions WHERE id = %s",
                (case.session_id,),
            )
            if not expired:
                time.sleep(0.1)
        assert expired is True
    finally:
        holder.release()

    outcome = worker.finish()
    session.close()

    assert outcome == NULL_OUTCOME
    assert count_of(env, "invitation_consumptions", case) == 0
    assert count_of(env, "organization_memberships", case) == 0


def test_a_revocation_that_commits_while_the_acceptance_waits_refuses_the_acceptance(setting):
    # The acceptance has started and waits behind the held platform guard. The
    # revocation of its session COMMITS meanwhile, through the real revocation
    # service (the waiting call holds no account fence yet, so the service is
    # not blocked). After the blocker is released the acceptance must be NULL.
    env = setting.env
    case = arrange(setting, "revokewhilewaiting")
    session = RoleSession(env.connect_activation)
    holder = hold_platform_guard(env)
    worker = None
    try:
        worker = start_worker(
            SessionCallAction(session, call_accept_verified_invitation, arguments_of(case))
        )
        wait_for_blocked_calls(
            env.cursor, 1, "carelog_definer.accept_documented_invitation(", holder.backend_pid
        )
        assert revoke_by_service(env, case.session_token) is True
    finally:
        holder.release()

    outcome = worker.finish()
    session.close()

    assert outcome == NULL_OUTCOME
    assert count_of(env, "invitation_consumptions", case) == 0
    assert count_of(env, "organization_memberships", case) == 0


# R03C-5: THE ORGANIZATION ENDS AFTER THE ACCEPTANCE


def test_the_replay_for_an_organization_deactivated_after_the_acceptance_is_refused(setting):
    env = setting.env
    case = arrange(setting, "replayorg")
    accept_legitimately(env, case)
    env.cursor.execute(
        "UPDATE organizations SET is_active = FALSE WHERE id = %s", (setting.org,)
    )
    counters_before = counters_of(env, case)

    assert_refused_without_effect(env, "read", case, arguments_of(case))

    assert counters_of(env, case) == counters_before


# R03C-6: THE RAW SESSION TOKEN IS STORED NOWHERE


def test_the_raw_session_token_is_stored_nowhere_after_an_acceptance_and_a_replay(setting):
    env = setting.env
    case = arrange(setting, "stored")
    secrets = {}
    forms = token_canaries(case.session_token, case.session_raw)
    for label in forms:
        secrets["session " + label] = forms[label]

    accept_legitimately(env, case)
    first_hits = database_hits(env.cursor, secrets)
    replayed = activation_call(env, "read", arguments_of(case))
    replay_hits = database_hits(env.cursor, secrets)

    assert replayed == (OUTCOME_VALUE, setting.org)
    assert first_hits == []
    assert replay_hits == []
    # Only the digest is stored
    assert scalar(
        env, "SELECT token_digest FROM sessions WHERE id = %s", (case.session_id,)
    ) is not None
    assert bytes(
        scalar(env, "SELECT token_digest FROM sessions WHERE id = %s", (case.session_id,))
    ) == case.session_digest


# 17. STATIC CONTRACT


def test_the_session_digest_of_the_application_is_the_hash_that_the_database_computes():
    token = generate_token()
    expected = hashlib.sha256(SESSION_PREFIX + decode_token(token)).digest()

    assert hash_token(token, purpose="session") == expected
    for definition in activation_verifier_session_sql.DEFINITIONS:
        body = definition[4]
        assert SESSION_PREFIX_HEX in body
        assert bytes.fromhex(SESSION_PREFIX_HEX) == SESSION_PREFIX


def test_neither_new_body_mentions_the_session_digest_parameter():
    for definition in activation_verifier_session_sql.DEFINITIONS:
        body = definition[4]
        assert "p_session_digest" not in body
        assert "p_session_token" in body
        parameters = []
        for parameter in definition[1]:
            parameters.append(parameter[0])
        assert "p_session_digest" not in parameters


def test_the_accept_body_equals_the_v024_body_outside_the_session_proof():
    old_lines = ACCEPT_INVITATION_BODY.split("\n")
    new_lines = activation_verifier_session_sql.ACCEPT_BODY.split("\n")
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    changes = []
    equal_lines = 0
    for tag, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        if tag == "equal":
            equal_lines = equal_lines + (old_end - old_start)
        else:
            changes.append(
                (
                    "\n".join(old_lines[old_start:old_end]),
                    "\n".join(new_lines[new_start:new_end]),
                )
            )

    # One block differs and it is the proof of the session on both sides
    assert len(changes) == 1
    old_text, new_text = changes[0]
    assert "p_session_digest" in old_text
    assert "p_session_token" in new_text
    assert "p_session_digest" not in new_text
    assert "s.token_digest" in old_text
    assert "s.token_digest" in new_text
    assert equal_lines > len(old_lines) - 15


def test_the_pinned_fingerprints_are_the_hashes_of_the_bodies():
    expected = activation_verifier_session_sql.EXPECTED_FUNCTIONS
    names = []
    for definition in activation_verifier_session_sql.DEFINITIONS:
        name = definition[0]
        names.append(name)
        digest = hashlib.sha256(definition[4].encode("utf-8")).hexdigest()
        assert expected[name][2] == digest
        assert expected[name][0] == definition[2]
        assert expected[name][1] == definition[3]
    assert sorted(names) == sorted(expected.keys())


def test_no_module_of_the_application_uses_the_legacy_acceptance_or_its_read():
    # Plain text scan of every module under carelog/: the two names may only
    # appear in the line that defines them (the repository wrappers stay for
    # the v024 tests). An import or a call anywhere else is a use.
    names = ("call_accept_invitation", "select_invitation_acceptance")
    used = []
    for path in sorted((REPOSITORY_DIRECTORY / "carelog").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        line_number = 0
        for line in text.split("\n"):
            line_number = line_number + 1
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if stripped.startswith("def "):
                continue
            for name in names:
                if name in line:
                    used.append((path.name, line_number, name))
    assert used == []
