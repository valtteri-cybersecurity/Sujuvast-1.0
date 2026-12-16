"""Independent attack tests of the activation verifier MFA boundary
(SEC-V1-04F-R03B), at the level of the database.

Written by a security tester who did not write the implementation. Threat
model: the attacker has a stolen database login (the activation login, the
legacy "mfa" login or even the verifier login itself) and a stolen process
cookie. Goal of R03B: the verification of the first TOTP factor of an account
activation moves behind a separate verifier login, so the stolen activation
credential can no longer complete an activation, and the verifier functions
bind the process, the identity and the authenticator to each other inside the
database.

Everything runs against the real disposable database with the real login
roles (fixture http_env, which applies the candidate upgrade). The legitimate
steps (redemption, start of the enrollment) are driven over HTTP. The attacks
call the verifier functions through the repository wrappers or with raw
parameterized SQL, on connections of the real logins. The table owner only
sets up, models time and takes snapshots.

After every refused attack the state of the account is compared with the
state before it (take_snapshot of STATE_TABLES). An attacker that commits what
it gets (also a NULL) must still change nothing. The platform guard, the
organization row, the account fence and the fences of the memberships are
bookkeeping that every call writes on purpose before it decides, so they are
not part of the comparison.

All data is synthetic. A test that fails here shows a real weakness: do not
weaken the test.
"""

from datetime import datetime
from datetime import timedelta
from datetime import timezone
from secrets import randbelow
from secrets import token_bytes

import psycopg
import pytest
from psycopg import sql

from carelog.api.session_transport import ACTIVATION_COOKIE_NAME
from carelog.database import postgres_permissions
from carelog.database.postgres_migrations import activation_verifier_candidate
from carelog.database.postgres_migrations import activation_verifier_mfa_sql
from carelog.database.postgres_migrations import documented_invitation_sql
from carelog.database.postgres_migrations.v024_activation_functions import build_create_function
from carelog.database.repositories.activation_verifier_mfa import complete_verified_activation
from carelog.database.repositories.activation_verifier_mfa import read_activation_authenticator
from carelog.database.repositories.activation_verifier_mfa import start_activation_enrollment
from carelog.database.repositories.delete_expired_lifecycle_records import (
    delete_expired_lifecycle_records,
)
from carelog.database.repositories.delete_expired_mfa_records import delete_expired_mfa_records
from carelog.database.repositories.insert_mfa_authenticator import insert_mfa_authenticator
from carelog.database.repositories.set_local_lock_timeout import set_local_lock_timeout
from carelog.security.account_activation import ACTIVATION_TOKEN_PURPOSE
from carelog.security.lifecycle_support import decode_lifecycle_token
from carelog.security.mfa_enrollment import seal_pending_seed
from carelog.security.mfa_policy import AUTHENTICATOR_ID_LIMIT
from carelog.security.mfa_policy import MAX_PENDING_ENROLLMENTS
from carelog.security.session_policy import to_database_time
from carelog.security.tokens import hash_token
from carelog.security.totp import generate_totp_secret
from tests.api.auth_http_support import Account
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import runtime_roles
from tests.api.auth_http_support import take_snapshot
from tests.api.test_lifecycle_api import ACTIVATION_COMPLETE_PATH
from tests.api.test_lifecycle_api import ACTIVATION_START_PATH
from tests.api.test_lifecycle_api import NEW_PASSWORD
from tests.api.test_lifecycle_api import RECOVERY_CODE_COUNT
from tests.api.test_lifecycle_api import REDEEM_PATH
from tests.api.test_lifecycle_api import complete_by_service
from tests.api.test_lifecycle_api import invite_by_owner
from tests.api.test_lifecycle_api import redeem_body
from tests.api.test_lifecycle_api import redeem_by_service
from tests.api.test_lifecycle_api import seed_of
from tests.api.test_lifecycle_api import setting
from tests.api.test_lifecycle_api import sign_in
from tests.security.test_rate_limiter_unit import make_source
from tests.lifecycle_attack_support import OUTCOME_NULL
from tests.lifecycle_attack_support import OUTCOME_VALUE
from tests.lifecycle_attack_support import RoleSession
from tests.lifecycle_attack_support import SessionCallAction
from tests.lifecycle_attack_support import call_outcome
from tests.lifecycle_attack_support import changed_tables
from tests.lifecycle_attack_support import database_snapshot
from tests.lifecycle_attack_support import hold_platform_guard
from tests.lifecycle_attack_support import join_workers
from tests.lifecycle_attack_support import start_worker
from tests.lifecycle_attack_support import wait_for_blocked_calls
from tests.postgres_helpers import insert_active_authenticator
from tests.test_account_lifecycle_repositories import INVITER_CASES
from tests.test_account_lifecycle_repositories import change_inviter
from tests.test_account_lifecycle_repositories import expire
from tests.test_account_lifecycle_repositories import revoke_invitation
from tests.test_mfa_flow import SCOPE_ID
from tests.test_mfa_flow import code_at

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, http_env, runtime_roles, setting)

SHORT_LOCK_TIMEOUT_MS = 300
LOCK_NOT_AVAILABLE = "55P03"
UNIQUE_VIOLATION = "23505"
NULL_OUTCOME = (OUTCOME_NULL, None)
BINDINGS = "activation_authenticator_bindings"

# What an account activation may change. The fences are left out (see above).
STATE_TABLES = (
    "users",
    "account_activations",
    "account_activation_completions",
    "account_auth_state",
    "password_credentials",
    "invitation_consumptions",
    "invitation_revocations",
    "mfa_authenticators",
    "mfa_authenticator_activations",
    "mfa_authenticator_revocations",
    "mfa_totp_steps",
    "mfa_recovery_sets",
    "mfa_recovery_codes",
    BINDINGS,
    "organization_memberships",
    "platform_permissions",
)

# The raw calls of the stolen activation login, one per function
RAW_STATEMENTS = {
    "start": (
        "SELECT carelog_definer.start_activation_enrollment("
        "%s::bytea, %s::bigint, %s::integer, %s::bytea, %s::text, "
        "%s::text, %s::integer, %s::bytea, %s::bytea)"
    ),
    "read": "SELECT carelog_definer.read_activation_authenticator(%s::bytea, %s::bigint)",
    "complete": (
        "SELECT carelog_definer.complete_verified_activation("
        "%s::bytea, %s::bigint, %s::integer, %s::bigint, %s::integer, %s::bytea[])"
    ),
    "legacy": (
        "SELECT carelog_definer.complete_account_activation("
        "%s::bytea, %s::bigint, %s::bigint, %s::integer, %s::bytea[])"
    ),
}


# HELPERS: THE LEGITIMATE STEPS


class Activation:
    # One redeemed invitation: the person, the process cookie and, after
    # start_enrolled, the started first authenticator with its secret seed
    def __init__(self, email, invitation_token, browser):
        self.email = email
        self.invitation_token = invitation_token
        self.browser = browser
        self.process_text = browser.cookies[ACTIVATION_COOKIE_NAME]
        self.token = decode_lifecycle_token(self.process_text)
        self.activation_id = None
        self.user_id = None
        self.invitation_id = None
        self.authenticator_id = None
        self.seed = None
        self.start_response = None


def redeem_invited(setting, email):
    # An open invitation of the organization, redeemed over HTTP
    env = setting.env
    invitation_token = invite_by_owner(setting, email)
    browser = Browser()
    response = browser.post(REDEEM_PATH, redeem_body(invitation_token))
    assert response.status_code == 200
    act = Activation(email, invitation_token, browser)
    env.cursor.execute(
        "SELECT id, user_id, invitation_id FROM account_activations WHERE process_digest = %s",
        (hash_token(act.process_text, purpose=ACTIVATION_TOKEN_PURPOSE),),
    )
    act.activation_id, act.user_id, act.invitation_id = env.cursor.fetchone()
    return act


def start_enrolled(setting, email):
    # Redeemed and enrolled: the verifier has made and bound the authenticator
    act = redeem_invited(setting, email)
    started = act.browser.post(ACTIVATION_START_PATH)
    assert started.status_code == 200
    enrollment = started.json()
    act.authenticator_id = enrollment["authenticator_id"]
    act.seed = seed_of(enrollment)
    act.start_response = started
    return act


# HELPERS: ARGUMENTS OF THE FUNCTIONS


def new_authenticator_id():
    return randbelow(AUTHENTICATOR_ID_LIMIT - 1) + 1


def make_envelope(env):
    # A sealed seed of the test key provider. The database never opens it.
    return seal_pending_seed(env.provider, SCOPE_ID, new_authenticator_id(), generate_totp_secret())


def start_args(env, token, authenticator_id=None):
    if authenticator_id is None:
        authenticator_id = new_authenticator_id()
    return (token, authenticator_id, make_envelope(env))


def start_parameters(token, authenticator_id, envelope):
    # The nine bound values of start_activation_enrollment, as the repository
    # sends them
    return (
        token,
        authenticator_id,
        envelope.aad_version,
        envelope.dek_id,
        envelope.wrapped.provider_id,
        envelope.wrapped.kek_id,
        envelope.wrapped.kek_version,
        envelope.wrapped.wrapped_key,
        envelope.payload,
    )


def current_step(env):
    # The TOTP time step of the database clock
    env.cursor.execute("SELECT floor(extract(epoch FROM clock_timestamp()) / 30)::bigint")
    return env.cursor.fetchone()[0]


def current_material_version(env):
    env.cursor.execute("SELECT MAX(material_version) FROM recovery_digest_keys")
    return env.cursor.fetchone()[0]


def authenticator_version(env, authenticator_id):
    env.cursor.execute("SELECT version FROM mfa_authenticators WHERE id = %s", (authenticator_id,))
    return env.cursor.fetchone()[0]


def new_digests(count=RECOVERY_CODE_COUNT):
    digests = []
    while len(digests) < count:
        digests.append(token_bytes(32))
    return digests


def complete_args(env, act, authenticator_id=None, version=None, step=None, token=None):
    # The six values of complete_verified_activation, correct unless changed
    if authenticator_id is None:
        authenticator_id = act.authenticator_id
    if version is None:
        version = authenticator_version(env, authenticator_id)
    if step is None:
        step = current_step(env)
    if token is None:
        token = act.token
    return (token, authenticator_id, version, step, current_material_version(env), new_digests())


# HELPERS: CALLS, STATE AND SETUP


def run_as(connect, function, arguments):
    # One call on its own connection of a real login. The attacker COMMITS what
    # it gets (a value or a NULL) and rolls back after an error. Returns the
    # outcome of call_outcome.
    connection = connect()
    try:
        with connection.cursor() as cursor:
            outcome = call_outcome(function, cursor, arguments)
        if outcome[0] == OUTCOME_VALUE or outcome[0] == OUTCOME_NULL:
            connection.commit()
        else:
            connection.rollback()
    finally:
        connection.close()
    return outcome


def verifier_call(env, function, arguments):
    return run_as(env.connect_verifier, function, arguments)


def state_of(env):
    return take_snapshot(env.cursor, STATE_TABLES)


def scalar(env, statement, parameters=()):
    env.cursor.execute(statement, parameters)
    return env.cursor.fetchone()[0]


def binding_count(env, authenticator_id):
    return scalar(
        env,
        "SELECT COUNT(*) FROM activation_authenticator_bindings WHERE authenticator_id = %s",
        (authenticator_id,),
    )


def completion_count(env, activation_id):
    return scalar(
        env,
        "SELECT COUNT(*) FROM account_activation_completions WHERE activation_id = %s",
        (activation_id,),
    )


def step_count(env, authenticator_id):
    return scalar(
        env,
        "SELECT COUNT(*) FROM mfa_totp_steps WHERE authenticator_id = %s",
        (authenticator_id,),
    )


def expire_authenticator(env, authenticator_id):
    # The enrollment ended an hour ago (the new values use the old created_at)
    env.cursor.execute(
        "UPDATE mfa_authenticators SET created_at = created_at - interval '2 hours', "
        "enrollment_expires_at = created_at - interval '1 hour' WHERE id = %s",
        (authenticator_id,),
    )


def plant_pending(env, user_id, seed=None):
    # A pending authenticator of the user made through the legacy "mfa" login
    # (a stolen credential of that capability): a valid sealed seed (a known
    # one when the caller gives it), but no row in the bindings table. Returns
    # its id.
    if seed is None:
        seed = generate_totp_secret()
    authenticator_id = new_authenticator_id()
    sealed = seal_pending_seed(env.provider, SCOPE_ID, authenticator_id, seed)
    now = to_database_time(datetime.now(timezone.utc))
    with env.mfa() as connection:
        with connection.cursor() as cursor:
            planted = insert_mfa_authenticator(
                cursor,
                authenticator_id,
                user_id,
                sealed.aad_version,
                sealed.dek_id,
                sealed.wrapped.provider_id,
                sealed.wrapped.kek_id,
                sealed.wrapped.kek_version,
                sealed.wrapped.wrapped_key,
                sealed.payload,
                now,
                now + timedelta(minutes=5),
                MAX_PENDING_ENROLLMENTS,
            )
        connection.commit()
    assert planted == authenticator_id
    return authenticator_id


def assert_all_refused(env, act, token, authenticator_id):
    # start, read and complete with the token are refused with a committed NULL
    start = verifier_call(env, start_activation_enrollment, start_args(env, token))
    read = verifier_call(env, read_activation_authenticator, (token, authenticator_id))
    complete = verifier_call(
        env,
        complete_verified_activation,
        complete_args(env, act, authenticator_id=authenticator_id, token=token),
    )
    assert start == NULL_OUTCOME
    assert read == NULL_OUTCOME
    assert complete == NULL_OUTCOME


# 1. THE TRUST BOUNDARY: THE ROLES


def test_a_stolen_activation_login_cannot_run_a_verifier_function_with_everything_valid(setting):
    env = setting.env
    act = start_enrolled(setting, "stolen.activation@example.com")
    arguments = complete_args(env, act)
    start = start_parameters(act.token, new_authenticator_id(), make_envelope(env))
    calls = (
        ("start", start),
        ("read", (act.token, act.authenticator_id)),
        ("complete", arguments),
        ("legacy", (arguments[0], arguments[1], arguments[3], arguments[4], arguments[5])),
    )
    before = state_of(env)

    # A valid process token, the bound authenticator, its version and a step of
    # the database clock: the privilege check is the only thing that stops it
    with env.connect_activation() as connection:
        for name, parameters in calls:
            with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
                connection.execute(RAW_STATEMENTS[name], parameters)

    assert state_of(env) == before
    # Control: the same values do complete through the verifier login
    assert verifier_call(env, complete_verified_activation, arguments) == (
        OUTCOME_VALUE,
        act.user_id,
    )


VERIFIER_FORBIDDEN_STATEMENTS = (
    "SELECT count(*) FROM mfa_authenticators",
    "SELECT count(*) FROM activation_authenticator_bindings",
    "SELECT count(*) FROM account_activations",
    "SELECT count(*) FROM users",
    "SELECT count(*) FROM password_credentials",
    "INSERT INTO activation_authenticator_bindings (activation_id, authenticator_id) VALUES (1, 1)",
    "UPDATE activation_authenticator_bindings SET activation_id = 1",
    "DELETE FROM activation_authenticator_bindings",
    "INSERT INTO mfa_authenticators (user_id) VALUES (1)",
    "UPDATE mfa_authenticators SET version = 1",
    "DELETE FROM mfa_authenticators",
)


def test_the_verifier_login_has_no_privilege_on_any_table(http_env):
    env = http_env
    before = database_snapshot(env.cursor)

    with env.connect_verifier() as connection:
        for statement in VERIFIER_FORBIDDEN_STATEMENTS:
            with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
                connection.execute(statement)

    assert changed_tables(before, database_snapshot(env.cursor)) == []


BINDINGS_PRIVILEGES = """
    SELECT has_table_privilege(current_user, 'public.activation_authenticator_bindings', 'SELECT'),
           has_table_privilege(current_user, 'public.activation_authenticator_bindings', 'INSERT'),
           has_table_privilege(current_user, 'public.activation_authenticator_bindings', 'UPDATE'),
           has_table_privilege(current_user, 'public.activation_authenticator_bindings', 'DELETE'),
           has_table_privilege(current_user, 'public.activation_authenticator_bindings', 'TRUNCATE'),
           has_table_privilege(
               current_user, 'public.activation_authenticator_bindings', 'REFERENCES'),
           has_table_privilege(current_user, 'public.activation_authenticator_bindings', 'TRIGGER'),
           has_any_column_privilege(
               current_user, 'public.activation_authenticator_bindings', 'SELECT'),
           has_any_column_privilege(
               current_user, 'public.activation_authenticator_bindings', 'INSERT'),
           has_any_column_privilege(
               current_user, 'public.activation_authenticator_bindings', 'UPDATE'),
           has_any_column_privilege(
               current_user, 'public.activation_authenticator_bindings', 'REFERENCES')
"""


def test_no_runtime_login_has_any_privilege_on_the_bindings_table(http_env, runtime_roles):
    env = http_env
    owner, create_role = runtime_roles
    logins = (
        ("auth", env.auth),
        ("auth_state", env.state),
        ("mfa", env.mfa),
        ("rate_limit", env.connect_rate_limit),
        ("activation", env.connect_activation),
        ("recovery", env.connect_recovery),
        ("credential", env.connect_credential),
        ("app", env.connect_app),
        ("verifier", env.connect_verifier),
    )

    for name, connect in logins:
        with connect() as connection:
            row = connection.execute(BINDINGS_PRIVILEGES).fetchone()
        assert row == (False,) * 11, name

    # Nothing is granted to PUBLIC or to any account at table level, and the
    # only accounts with column privileges are the definer role (and the owner)
    env.cursor.execute(
        """
        SELECT COUNT(*)
        FROM pg_catalog.pg_class AS c
        CROSS JOIN LATERAL pg_catalog.aclexplode(c.relacl) AS a
        WHERE c.oid = 'public.activation_authenticator_bindings'::regclass
          AND a.grantee <> c.relowner
        """
    )
    assert env.cursor.fetchone() == (0,)
    env.cursor.execute(
        """
        SELECT DISTINCT COALESCE(r.rolname, 'PUBLIC')
        FROM pg_catalog.pg_attribute AS t
        CROSS JOIN LATERAL pg_catalog.aclexplode(t.attacl) AS a
        LEFT JOIN pg_catalog.pg_roles AS r ON r.oid = a.grantee
        WHERE t.attrelid = 'public.activation_authenticator_bindings'::regclass
        """
    )
    grantees = []
    for row in env.cursor.fetchall():
        grantees.append(row[0])
    allowed = (create_role.definer_roles[0], owner)
    for grantee in grantees:
        assert grantee in allowed


# 2. BINDING OF PROCESS, IDENTITY AND AUTHENTICATOR


def test_a_pending_authenticator_made_outside_the_verifier_path_is_never_usable(setting):
    env = setting.env
    act = redeem_invited(setting, "unbound.authenticator@example.com")
    planted = plant_pending(env, act.user_id)
    assert binding_count(env, planted) == 0
    before = state_of(env)

    read = verifier_call(env, read_activation_authenticator, (act.token, planted))
    complete = verifier_call(
        env, complete_verified_activation, complete_args(env, act, authenticator_id=planted)
    )

    # A valid sealed seed of the same pending user, enrollment open, a correct
    # version and a correct step: without the binding there is nothing to read
    assert read == NULL_OUTCOME
    assert complete == NULL_OUTCOME
    assert state_of(env) == before
    assert scalar(env, "SELECT lifecycle_state FROM users WHERE id = %s", (act.user_id,)) == "pending"


def test_a_process_cannot_use_the_authenticator_of_another_invited_person(setting):
    env = setting.env
    first = start_enrolled(setting, "binding.first@example.com")
    second = start_enrolled(setting, "binding.second@example.com")
    # Control: each process reads its own authenticator
    own = verifier_call(
        env, read_activation_authenticator, (first.token, first.authenticator_id)
    )
    assert own[0] == OUTCOME_VALUE
    assert own[1]["user_id"] == first.user_id
    before = state_of(env)

    attempts = (
        (first, second.authenticator_id),
        (second, first.authenticator_id),
    )
    for act, foreign_id in attempts:
        read = verifier_call(env, read_activation_authenticator, (act.token, foreign_id))
        complete = verifier_call(
            env,
            complete_verified_activation,
            complete_args(env, act, authenticator_id=foreign_id),
        )
        assert read == NULL_OUTCOME
        assert complete == NULL_OUTCOME

    assert state_of(env) == before


def test_a_restarted_identity_refuses_the_old_process_and_the_old_authenticator(setting):
    env = setting.env
    email = "restart.verifier@example.com"
    first = start_enrolled(setting, email)
    second = redeem_invited(setting, email)
    assert second.user_id == first.user_id
    assert second.activation_id != first.activation_id
    # The restart wrote a new credential version and a new generation
    env.cursor.execute(
        "SELECT auth_generation, credential_version FROM account_activations WHERE id IN (%s, %s) "
        "ORDER BY id",
        (first.activation_id, second.activation_id),
    )
    old_row, new_row = env.cursor.fetchall()
    assert new_row[0] == old_row[0] + 1
    assert new_row[1] == old_row[1] + 1
    before = state_of(env)

    # The old process token is refused for everything, also with its own factor
    assert_all_refused(env, first, first.token, first.authenticator_id)
    # The new process cannot read or complete with the factor of the old one
    read = verifier_call(env, read_activation_authenticator, (second.token, first.authenticator_id))
    complete = verifier_call(
        env,
        complete_verified_activation,
        complete_args(env, second, authenticator_id=first.authenticator_id),
    )
    assert read == NULL_OUTCOME
    assert complete == NULL_OUTCOME
    assert state_of(env) == before

    # A new enrollment under the new process works and completes
    started = second.browser.post(ACTIVATION_START_PATH)
    assert started.status_code == 200
    enrollment = started.json()
    completed = second.browser.post(
        ACTIVATION_COMPLETE_PATH,
        {
            "authenticator_id": enrollment["authenticator_id"],
            "code": code_at(seed_of(enrollment), env.clock),
        },
    )
    assert completed.status_code == 200
    assert scalar(env, "SELECT lifecycle_state FROM users WHERE id = %s", (second.user_id,)) == "active"
    assert binding_count(env, enrollment["authenticator_id"]) == 1
    assert env.count("mfa_authenticator_activations", second.user_id) == 1


def test_an_existing_authenticator_id_is_never_taken_over_by_a_start(setting):
    env = setting.env
    mine = start_enrolled(setting, "takeover.own@example.com")
    other = start_enrolled(setting, "takeover.other@example.com")
    before = state_of(env)

    # The identity of the new authenticator comes from the process, so an id
    # that exists (of the same person or of another one) inserts nothing, binds
    # nothing and changes no row
    for victim in (mine.authenticator_id, other.authenticator_id):
        outcome = verifier_call(
            env,
            start_activation_enrollment,
            start_args(env, mine.token, authenticator_id=victim),
        )
        assert outcome == NULL_OUTCOME

    assert state_of(env) == before
    assert binding_count(env, other.authenticator_id) == 1
    assert env.count("mfa_authenticators", other.user_id) == 1


@pytest.mark.parametrize("bad_id", [0, -1, 2**62, 2**62 + 1, 2**63 - 1])
def test_a_start_refuses_an_authenticator_id_outside_the_envelope_range(setting, bad_id):
    env = setting.env
    act = redeem_invited(setting, "range.verifier@example.com")
    before = state_of(env)

    outcome = verifier_call(
        env, start_activation_enrollment, start_args(env, act.token, authenticator_id=bad_id)
    )

    assert outcome == NULL_OUTCOME
    assert state_of(env) == before


def test_a_fourth_open_pending_enrollment_is_refused_and_an_expired_one_does_not_count(setting):
    env = setting.env
    act = redeem_invited(setting, "cap.verifier@example.com")
    started = []

    while len(started) < MAX_PENDING_ENROLLMENTS:
        authenticator_id = new_authenticator_id()
        outcome = verifier_call(
            env,
            start_activation_enrollment,
            start_args(env, act.token, authenticator_id=authenticator_id),
        )
        assert outcome[0] == OUTCOME_VALUE
        started.append(authenticator_id)
    before = state_of(env)

    refused = verifier_call(env, start_activation_enrollment, start_args(env, act.token))

    assert refused == NULL_OUTCOME
    assert state_of(env) == before
    assert env.count("mfa_authenticators", act.user_id) == MAX_PENDING_ENROLLMENTS

    expire_authenticator(env, started[0])
    again = verifier_call(env, start_activation_enrollment, start_args(env, act.token))
    assert again[0] == OUTCOME_VALUE
    assert env.count("mfa_authenticators", act.user_id) == MAX_PENDING_ENROLLMENTS + 1


def test_pending_authenticators_made_outside_the_verifier_path_count_for_the_cap(setting):
    env = setting.env
    act = redeem_invited(setting, "cap.planted@example.com")
    planted = []
    while len(planted) < MAX_PENDING_ENROLLMENTS:
        planted.append(plant_pending(env, act.user_id))
    before = state_of(env)

    refused = verifier_call(env, start_activation_enrollment, start_args(env, act.token))

    assert refused == NULL_OUTCOME
    assert state_of(env) == before


# 3. TOTP: SINGLE USE AND THE STEP WINDOW


def test_a_completed_process_is_single_use(setting):
    env = setting.env
    act = start_enrolled(setting, "single.use@example.com")
    arguments = complete_args(env, act)

    first = verifier_call(env, complete_verified_activation, arguments)

    assert first == (OUTCOME_VALUE, act.user_id)
    assert completion_count(env, act.activation_id) == 1
    after = state_of(env)
    # The same call again, and a call with the next step, change nothing
    same = verifier_call(env, complete_verified_activation, arguments)
    next_step = verifier_call(
        env,
        complete_verified_activation,
        complete_args(env, act, version=arguments[2], step=arguments[3] + 1),
    )
    assert same == NULL_OUTCOME
    assert next_step == NULL_OUTCOME
    assert state_of(env) == after


@pytest.mark.parametrize("offset", [-4, 4, -1000])
def test_a_step_outside_the_window_of_the_database_clock_is_refused(setting, offset):
    env = setting.env
    act = start_enrolled(setting, "window.verifier@example.com")
    before = state_of(env)

    outcome = verifier_call(
        env,
        complete_verified_activation,
        complete_args(env, act, step=current_step(env) + offset),
    )

    assert outcome == NULL_OUTCOME
    assert state_of(env) == before


@pytest.mark.parametrize("offset", [0, -1])
def test_a_step_not_newer_than_a_recorded_step_is_refused(setting, offset):
    env = setting.env
    act = start_enrolled(setting, "recorded.step@example.com")
    recorded = current_step(env)
    env.cursor.execute(
        "INSERT INTO mfa_totp_steps (authenticator_id, time_step) VALUES (%s, %s)",
        (act.authenticator_id, recorded),
    )
    before = state_of(env)

    outcome = verifier_call(
        env,
        complete_verified_activation,
        complete_args(env, act, step=recorded + offset),
    )

    assert outcome == NULL_OUTCOME
    assert state_of(env) == before


# 4. THE VERSION OF THE AUTHENTICATOR


@pytest.mark.parametrize("delta", [1, -1, 2])
def test_a_wrong_authenticator_version_is_refused(setting, delta):
    env = setting.env
    act = start_enrolled(setting, "version.verifier@example.com")
    version = authenticator_version(env, act.authenticator_id)
    before = state_of(env)

    outcome = verifier_call(
        env,
        complete_verified_activation,
        complete_args(env, act, version=version + delta),
    )

    assert outcome == NULL_OUTCOME
    assert state_of(env) == before


def test_the_version_that_changed_after_the_verifier_read_is_refused(setting):
    env = setting.env
    act = start_enrolled(setting, "version.changed@example.com")
    stored = verifier_call(env, read_activation_authenticator, (act.token, act.authenticator_id))
    assert stored[0] == OUTCOME_VALUE
    arguments = complete_args(env, act, version=stored[1]["version"])
    env.cursor.execute(
        "UPDATE mfa_authenticators SET version = version + 1 WHERE id = %s",
        (act.authenticator_id,),
    )
    before = state_of(env)

    outcome = verifier_call(env, complete_verified_activation, arguments)

    assert outcome == NULL_OUTCOME
    assert state_of(env) == before


# 5. THE CREDENTIAL VERSION AND THE GENERATION OF THE PROCESS


@pytest.mark.parametrize("change", ["credential_version", "auth_generation"])
def test_a_process_of_an_older_credential_or_generation_is_refused_by_every_function(
    setting, change
):
    env = setting.env
    act = start_enrolled(setting, "stale." + change.replace("_", ".") + "@example.com")
    if change == "credential_version":
        env.cursor.execute(
            "UPDATE password_credentials SET version = version + 1 WHERE user_id = %s",
            (act.user_id,),
        )
    else:
        env.cursor.execute(
            "INSERT INTO account_auth_state (user_id, auth_generation) "
            "SELECT user_id, MAX(auth_generation) + 1 FROM account_auth_state "
            "WHERE user_id = %s GROUP BY user_id",
            (act.user_id,),
        )
    before = state_of(env)

    assert_all_refused(env, act, act.token, act.authenticator_id)

    assert state_of(env) == before


# 6. FRESHNESS ON THE DATABASE CLOCK AND THE STATE OF THE PROCESS


def apply_state(setting, act, case):
    # One change that makes the process, the invitation or the factor unusable
    env = setting.env
    if case == "process_expired":
        env.cursor.execute(
            "UPDATE account_activations SET issued_at = issued_at - interval '3 hours', "
            "expires_at = issued_at - interval '2 hours' WHERE id = %s",
            (act.activation_id,),
        )
    elif case == "enrollment_expired":
        expire_authenticator(env, act.authenticator_id)
    elif case == "authenticator_revoked":
        env.cursor.execute(
            "INSERT INTO mfa_authenticator_revocations (authenticator_id) VALUES (%s)",
            (act.authenticator_id,),
        )
    elif case == "other_active_authenticator":
        insert_active_authenticator(env.cursor, act.user_id)
    elif case == "invitation_revoked":
        revoke_invitation(env.cursor, act.invitation_id)
    elif case == "organization_deactivated":
        env.cursor.execute(
            "UPDATE organizations SET is_active = FALSE WHERE id = %s", (setting.org,)
        )
    else:
        change_inviter(env.cursor, case, setting.org, setting.admin.user_id)


PROCESS_CASES = [
    "process_expired",
    "other_active_authenticator",
    "invitation_revoked",
    "organization_deactivated",
] + INVITER_CASES
FACTOR_CASES = ["enrollment_expired", "authenticator_revoked"]


@pytest.mark.parametrize("case", PROCESS_CASES)
def test_start_read_and_complete_are_refused_when_the_process_is_unusable(setting, case):
    env = setting.env
    act = start_enrolled(setting, "state." + case.replace("_", ".") + "@example.com")
    apply_state(setting, act, case)
    before = state_of(env)

    assert_all_refused(env, act, act.token, act.authenticator_id)

    assert state_of(env) == before
    assert scalar(env, "SELECT lifecycle_state FROM users WHERE id = %s", (act.user_id,)) == "pending"


@pytest.mark.parametrize("case", FACTOR_CASES)
def test_read_and_complete_are_refused_when_the_factor_ended(setting, case):
    env = setting.env
    act = start_enrolled(setting, "state." + case.replace("_", ".") + "@example.com")
    apply_state(setting, act, case)
    before = state_of(env)

    read = verifier_call(env, read_activation_authenticator, (act.token, act.authenticator_id))
    complete = verifier_call(env, complete_verified_activation, complete_args(env, act))

    assert read == NULL_OUTCOME
    assert complete == NULL_OUTCOME
    assert state_of(env) == before


# 7. LOCK ORDER AND ATOMICITY


def test_a_start_waits_behind_a_completion_and_is_refused_after_it(setting):
    env = setting.env
    act = start_enrolled(setting, "order.verifier@example.com")
    completing = RoleSession(env.connect_verifier)
    starting = RoleSession(env.connect_verifier)
    try:
        completed = call_outcome(
            complete_verified_activation, completing.cursor, complete_args(env, act)
        )
        # The transaction of the completion stays open: it holds the platform
        # guard and the fences. The start must wait for them and ends with the
        # lock timeout of the service.
        set_local_lock_timeout(starting.cursor, SHORT_LOCK_TIMEOUT_MS)
        blocked = call_outcome(start_activation_enrollment, starting.cursor, start_args(env, act.token))
        starting.rollback()
        completing.commit()
        # The process is completed now: a new start is refused
        refused = call_outcome(start_activation_enrollment, starting.cursor, start_args(env, act.token))
        starting.commit()
    finally:
        starting.close()
        completing.close()

    assert completed == (OUTCOME_VALUE, act.user_id)
    assert blocked[0] == LOCK_NOT_AVAILABLE
    assert refused == NULL_OUTCOME
    assert env.count("mfa_authenticators", act.user_id) == 1
    assert env.count("mfa_authenticator_activations", act.user_id) == 1
    assert binding_count(env, act.authenticator_id) == 1


def test_two_concurrent_completions_of_one_process_activate_exactly_once(setting):
    env = setting.env
    act = start_enrolled(setting, "race.verifier@example.com")
    arguments = complete_args(env, act)
    first = RoleSession(env.connect_verifier)
    second = RoleSession(env.connect_verifier)
    workers = []
    outcomes = []
    try:
        holder = hold_platform_guard(env)
        try:
            # Both calls block on the platform guard of the holder, so they
            # really run at the same moment. The database reports the waiting
            # sessions.
            workers.append(
                start_worker(SessionCallAction(first, complete_verified_activation, arguments))
            )
            workers.append(
                start_worker(SessionCallAction(second, complete_verified_activation, arguments))
            )
            wait_for_blocked_calls(
                env.cursor, 2, "complete_verified_activation(", holder.backend_pid
            )
        finally:
            # The holder rolls back: no new row version, a plain queue on the guard
            holder.abandon()
            join_workers(workers)
        for worker in workers:
            outcomes.append(worker.finish())
    finally:
        first.close()
        second.close()

    winners = []
    losers = []
    for outcome in outcomes:
        if outcome[0] == OUTCOME_VALUE:
            winners.append(outcome[1])
        else:
            losers.append(outcome[0])
    assert winners == [act.user_id]
    assert len(losers) == 1
    assert losers[0] == OUTCOME_NULL or losers[0] == UNIQUE_VIOLATION
    assert completion_count(env, act.activation_id) == 1
    assert env.count("mfa_authenticator_activations", act.user_id) == 1
    assert step_count(env, act.authenticator_id) == 1
    assert env.count("mfa_recovery_sets", act.user_id) == 1
    assert env.count("mfa_recovery_codes", act.user_id) == RECOVERY_CODE_COUNT


def test_a_refused_start_leaves_nothing_even_when_the_caller_commits(setting):
    env = setting.env
    act = start_enrolled(setting, "commit.refused@example.com")
    before = state_of(env)
    session = RoleSession(env.connect_verifier)
    try:
        # The id of the existing authenticator, and an id outside the range
        taken = call_outcome(
            start_activation_enrollment,
            session.cursor,
            start_args(env, act.token, authenticator_id=act.authenticator_id),
        )
        out_of_range = call_outcome(
            start_activation_enrollment,
            session.cursor,
            start_args(env, act.token, authenticator_id=0),
        )
        session.commit()
    finally:
        session.close()

    assert taken == NULL_OUTCOME
    assert out_of_range == NULL_OUTCOME
    assert state_of(env) == before
    assert env.count("mfa_authenticators", act.user_id) == 1
    assert binding_count(env, act.authenticator_id) == 1


# 11. THE CANDIDATE VALIDATOR REFUSES EVERY WEAKENING


class CandidateEnv:
    # The disposable database with the candidate applied (the helper of the
    # fixture runtime_roles ran the upgrade) and the four distinct roles
    def __init__(self, cursor, owner, activation_role, verifier_role, definer_role):
        self.cursor = cursor
        self.owner = owner
        self.activation_role = activation_role
        self.verifier_role = verifier_role
        self.definer_role = definer_role

    def roles(self):
        return {
            "activation_role": self.activation_role,
            "verifier_role": self.verifier_role,
            "owner": self.owner,
            "definer_role": self.definer_role,
        }

    def validate(self):
        activation_verifier_candidate.validate(self.cursor, **self.roles())

    def run(self, template, **identifiers):
        names = {}
        for key in identifiers:
            names[key] = sql.Identifier(identifiers[key])
        self.cursor.execute(sql.SQL(template).format(**names))


@pytest.fixture
def candidate(migrated_cursor, runtime_roles):
    owner, create_role = runtime_roles
    activation_role, connect_activation = create_role("activation")
    verifier_role, connect_verifier = create_role.create_activation_verifier(activation_role)
    return CandidateEnv(
        migrated_cursor, owner, activation_role, verifier_role, create_role.definer_roles[0]
    )


START_FUNCTION = activation_verifier_mfa_sql.FUNCTIONS[0]
READ_FUNCTION = activation_verifier_mfa_sql.FUNCTIONS[1]
VERIFIED_FUNCTION = activation_verifier_mfa_sql.FUNCTIONS[2]
# R03C: the activation login owns exactly the two session verifying functions
ACCEPT_FUNCTION = activation_verifier_candidate.ACTIVATION_FUNCTIONS[0]
READ_ACCEPTANCE_FUNCTION = activation_verifier_candidate.ACTIVATION_FUNCTIONS[1]
LEGACY_ACCEPTANCE = activation_verifier_candidate.LEGACY_ACCEPTANCE
# R03D: the bounded pre-reads. The summary is an activation function, the
# process read a verifier function.
SUMMARY_FUNCTION = activation_verifier_candidate.INVITATION_SUMMARY_FUNCTION
PROCESS_READ_FUNCTION = activation_verifier_candidate.PROCESS_READ_FUNCTION

# (login that must not get it, function)
EXECUTE_CASES = {
    "activation_start": ("activation_role", START_FUNCTION),
    "activation_read": ("activation_role", READ_FUNCTION),
    "activation_verified_completion": ("activation_role", VERIFIED_FUNCTION),
    "activation_legacy_completion": ("activation_role", activation_verifier_candidate.LEGACY_COMPLETION),
    "activation_redeem": ("activation_role", activation_verifier_candidate.REDEMPTION_FUNCTION),
    "verifier_accept": ("verifier_role", ACCEPT_FUNCTION),
    "verifier_read_acceptance": ("verifier_role", READ_ACCEPTANCE_FUNCTION),
    "activation_process_read": ("activation_role", PROCESS_READ_FUNCTION),
    "verifier_summary": ("verifier_role", SUMMARY_FUNCTION),
    "activation_legacy_accept": ("activation_role", LEGACY_ACCEPTANCE),
    "verifier_legacy_accept": ("verifier_role", LEGACY_ACCEPTANCE),
    "verifier_legacy_completion": ("verifier_role", activation_verifier_candidate.LEGACY_COMPLETION),
}

# One statement of the owner that weakens the boundary
STATEMENT_CASES = {
    "verifier_table_select": "GRANT SELECT ON users TO {verifier_role}",
    "verifier_column_select": "GRANT SELECT (id) ON users TO {verifier_role}",
    "bindings_select_activation": "GRANT SELECT ON activation_authenticator_bindings TO {activation_role}",
    "bindings_select_verifier": "GRANT SELECT ON activation_authenticator_bindings TO {verifier_role}",
    "bindings_select_public": "GRANT SELECT ON activation_authenticator_bindings TO PUBLIC",
    "bindings_column_select_activation": (
        "GRANT SELECT (activation_id) ON activation_authenticator_bindings TO {activation_role}"
    ),
    "bindings_column_select_public": (
        "GRANT SELECT (activation_id) ON activation_authenticator_bindings TO PUBLIC"
    ),
    "bindings_table_delete_definer": "GRANT DELETE ON activation_authenticator_bindings TO {definer_role}",
    "definer_extra_column_privilege": "GRANT UPDATE (payload) ON mfa_authenticators TO {definer_role}",
    "bindings_row_level_security": (
        "ALTER TABLE activation_authenticator_bindings ENABLE ROW LEVEL SECURITY"
    ),
    "verifier_inherits": "ALTER ROLE {verifier_role} INHERIT",
    "verifier_member_of_another_role": "GRANT {activation_role} TO {verifier_role}",
}

# The message of the check that must fire for each case (a plain substring of
# the RuntimeError). The relation check of _check_bindings in
# activation_verifier_candidate.py names the binding relation (its ACL, row
# level security, triggers and column ACLs); the exact table privilege check
# of postgres_permissions.check_exact_table_privileges names an excessive
# privilege; the role checks name their own rule.
RELATION_MESSAGE = "Invalid activation authenticator binding relation"
CONSTRAINT_MESSAGE = "Invalid activation authenticator binding constraints"
PRIVILEGE_MESSAGE = "Runtime account has excessive privilege"
STATEMENT_MESSAGES = {
    "verifier_table_select": PRIVILEGE_MESSAGE,
    "verifier_column_select": PRIVILEGE_MESSAGE,
    "bindings_select_activation": RELATION_MESSAGE,
    "bindings_select_verifier": RELATION_MESSAGE,
    # A PUBLIC grant and a table grant of the definer are already refused
    # by the exact privilege check of the definer role, which runs first.
    "bindings_select_public": PRIVILEGE_MESSAGE,
    "bindings_column_select_activation": RELATION_MESSAGE,
    "bindings_column_select_public": RELATION_MESSAGE,
    "bindings_table_delete_definer": PRIVILEGE_MESSAGE,
    "definer_extra_column_privilege": PRIVILEGE_MESSAGE,
    "bindings_row_level_security": RELATION_MESSAGE,
    "verifier_inherits": "The verifier must be a NOINHERIT login",
    "verifier_member_of_another_role": "Runtime account has role memberships",
}

FOREIGN_KEY_CASES = [
    "bindings_activation_key_dropped",
    "bindings_authenticator_key_dropped",
    "bindings_activation_key_restricts",
]
TRIGGER_CASE = "bindings_user_trigger"


def foreign_key_name(cursor, referenced_table):
    cursor.execute(
        "SELECT conname FROM pg_catalog.pg_constraint "
        "WHERE conrelid = 'public.activation_authenticator_bindings'::regclass "
        "AND contype = 'f' AND confrelid = %s::regclass",
        (referenced_table,),
    )
    return cursor.fetchone()[0]


def weaken_foreign_key(cursor, case):
    table = sql.SQL("public.activation_authenticator_bindings")
    if case == "bindings_authenticator_key_dropped":
        name = foreign_key_name(cursor, "public.mfa_authenticators")
    else:
        name = foreign_key_name(cursor, "public.account_activations")
    cursor.execute(sql.SQL("ALTER TABLE {} DROP CONSTRAINT {}").format(table, sql.Identifier(name)))
    if case == "bindings_activation_key_restricts":
        cursor.execute(
            sql.SQL(
                "ALTER TABLE {} ADD FOREIGN KEY (activation_id) "
                "REFERENCES public.account_activations (id) ON DELETE RESTRICT"
            ).format(table)
        )


def add_user_trigger(cursor):
    cursor.execute(
        "CREATE FUNCTION public.test_noop_trigger() RETURNS trigger LANGUAGE plpgsql "
        "AS $body$ BEGIN RETURN NEW; END; $body$"
    )
    cursor.execute(
        "CREATE TRIGGER trg_test_noop BEFORE INSERT ON public.activation_authenticator_bindings "
        "FOR EACH ROW EXECUTE FUNCTION public.test_noop_trigger()"
    )


def test_the_validator_passes_right_after_the_upgrade(candidate):
    candidate.validate()


@pytest.mark.parametrize("case", sorted(EXECUTE_CASES.keys()))
def test_the_validator_refuses_an_execute_grant_that_crosses_the_boundary(candidate, case):
    role_key, function = EXECUTE_CASES[case]
    role = candidate.roles()[role_key]
    signature = postgres_permissions.get_function_signature(*function)
    candidate.cursor.execute(
        sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(signature, sql.Identifier(role))
    )

    with pytest.raises(RuntimeError, match="has excessive privilege: EXECUTE on"):
        candidate.validate()


SESSION_FUNCTIONS = {
    "accept": ACCEPT_FUNCTION,
    "read": READ_ACCEPTANCE_FUNCTION,
}


@pytest.mark.parametrize("name", sorted(SESSION_FUNCTIONS.keys()))
def test_the_validator_refuses_a_revoked_session_function_of_the_activation_login(
    candidate, name
):
    signature = postgres_permissions.get_function_signature(*SESSION_FUNCTIONS[name])
    candidate.cursor.execute(
        sql.SQL("REVOKE EXECUTE ON FUNCTION {} FROM {}").format(
            signature, sql.Identifier(candidate.activation_role)
        )
    )

    with pytest.raises(RuntimeError, match="is missing privilege: EXECUTE on " + SESSION_FUNCTIONS[name][0]):
        candidate.validate()


@pytest.mark.parametrize("name", sorted(SESSION_FUNCTIONS.keys()))
def test_the_validator_refuses_a_session_function_that_public_may_execute(candidate, name):
    signature = postgres_permissions.get_function_signature(*SESSION_FUNCTIONS[name])
    candidate.cursor.execute(
        sql.SQL("GRANT EXECUTE ON FUNCTION {} TO PUBLIC").format(signature)
    )

    with pytest.raises(RuntimeError, match="Invalid definer function privileges"):
        candidate.validate()


@pytest.mark.parametrize("name", sorted(SESSION_FUNCTIONS.keys()))
def test_the_validator_refuses_a_session_function_with_a_replaced_body(candidate, name):
    # Same name, signature and attributes, another body: only the pinned
    # fingerprint finds it
    for function_name, parameters, arguments, return_type, body in (
        documented_invitation_sql.NEW_FUNCTIONS + documented_invitation_sql.REPLACEMENTS
    ):
        if (function_name, arguments) == SESSION_FUNCTIONS[name]:
            statement = build_create_function(
                function_name, parameters, return_type, "\n    SELECT NULL::integer;\n"
            )
            candidate.cursor.execute(
                statement.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
            )
            break
    else:
        pytest.fail("Missing session function in the migration contract")

    with pytest.raises(RuntimeError, match="Changed definer function body"):
        candidate.validate()


@pytest.fixture
def third_role(runtime_roles):
    # A login of the fixture that is neither of the two activation roles
    owner, create_role = runtime_roles
    role, connect = create_role("auth")
    return role


@pytest.mark.parametrize("name", sorted(SESSION_FUNCTIONS.keys()))
def test_the_validator_refuses_a_third_role_with_execute_on_a_session_function(
    candidate, third_role, name
):
    signature = postgres_permissions.get_function_signature(*SESSION_FUNCTIONS[name])
    candidate.cursor.execute(
        sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(
            signature, sql.Identifier(third_role)
        )
    )

    with pytest.raises(RuntimeError, match="Unexpected EXECUTE grant on definer function"):
        candidate.validate()


def test_the_validator_refuses_a_third_role_with_execute_on_the_legacy_acceptance(
    candidate, third_role
):
    signature = postgres_permissions.get_function_signature(*LEGACY_ACCEPTANCE)
    candidate.cursor.execute(
        sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(
            signature, sql.Identifier(third_role)
        )
    )

    with pytest.raises(RuntimeError, match="Unexpected EXECUTE grant on definer function"):
        candidate.validate()


@pytest.mark.parametrize("case", sorted(STATEMENT_CASES.keys()))
def test_the_validator_refuses_a_weakened_boundary(candidate, case):
    candidate.run(STATEMENT_CASES[case], **{
        "activation_role": candidate.activation_role,
        "verifier_role": candidate.verifier_role,
        "definer_role": candidate.definer_role,
    })

    with pytest.raises(RuntimeError, match=STATEMENT_MESSAGES[case]):
        candidate.validate()


@pytest.mark.parametrize("case", FOREIGN_KEY_CASES)
def test_the_validator_refuses_a_changed_foreign_key_of_the_bindings(candidate, case):
    weaken_foreign_key(candidate.cursor, case)

    with pytest.raises(RuntimeError, match=CONSTRAINT_MESSAGE):
        candidate.validate()


def test_the_validator_refuses_a_user_trigger_on_the_bindings(candidate):
    add_user_trigger(candidate.cursor)

    with pytest.raises(RuntimeError, match=RELATION_MESSAGE):
        candidate.validate()


ROLE_PAIRS = [
    ("verifier_role", "activation_role"),
    ("owner", "activation_role"),
    ("owner", "verifier_role"),
    ("definer_role", "activation_role"),
    ("definer_role", "verifier_role"),
    ("definer_role", "owner"),
]


@pytest.mark.parametrize("name,copied", ROLE_PAIRS)
def test_the_candidate_refuses_two_equal_roles(candidate, name, copied):
    roles = candidate.roles()
    roles[name] = roles[copied]

    with pytest.raises(ValueError):
        activation_verifier_candidate.validate(candidate.cursor, **roles)


def grants_of_the_boundary(cursor):
    # The ACLs of the definer functions and of the bindings table, as text
    cursor.execute(
        "SELECT p.proname, oidvectortypes(p.proargtypes), COALESCE(p.proacl::text, '') "
        "FROM pg_catalog.pg_proc AS p "
        "JOIN pg_catalog.pg_namespace AS n ON n.oid = p.pronamespace "
        "WHERE n.nspname = 'carelog_definer' ORDER BY 1, 2"
    )
    grants = cursor.fetchall()
    cursor.execute(
        "SELECT COALESCE(relacl::text, ''), (SELECT string_agg(COALESCE(attacl::text, ''), ',' "
        "ORDER BY attnum) FROM pg_catalog.pg_attribute "
        "WHERE attrelid = c.oid AND attnum > 0) "
        "FROM pg_catalog.pg_class AS c "
        "WHERE c.oid = 'public.activation_authenticator_bindings'::regclass"
    )
    return (grants, cursor.fetchall())


def test_a_second_install_run_leaves_the_grants_as_they_were(candidate):
    # install.sh applies the registered matrix again: the same grants remain
    before = grants_of_the_boundary(candidate.cursor)

    postgres_permissions.grant_definer_permissions(
        candidate.cursor, candidate.definer_role, candidate.owner
    )
    postgres_permissions.grant_runtime_permissions(
        candidate.cursor, candidate.activation_role, candidate.owner, "activation"
    )
    postgres_permissions.grant_runtime_permissions(
        candidate.cursor, candidate.verifier_role, candidate.owner, "activation_verifier"
    )

    assert grants_of_the_boundary(candidate.cursor) == before
    candidate.validate()


# 12. MAINTENANCE: A DELETE REMOVES THE BINDING THROUGH THE CASCADE


def test_the_purge_of_an_expired_pending_authenticator_removes_its_binding(setting, runtime_roles):
    env = setting.env
    owner, create_role = runtime_roles
    maintenance_role, connect_maintenance = create_role("mfa_maintenance")
    act = start_enrolled(setting, "purge.authenticator@example.com")
    expire_authenticator(env, act.authenticator_id)
    assert binding_count(env, act.authenticator_id) == 1

    cutoff = to_database_time(datetime.now(timezone.utc))
    with connect_maintenance() as connection:
        # The purging login has no privilege of its own on the bindings table
        privileges = connection.execute(BINDINGS_PRIVILEGES).fetchone()
        with connection.cursor() as cursor:
            counts = delete_expired_mfa_records(cursor, cutoff, 100)
        connection.commit()

    assert privileges == (False,) * 11
    assert counts["pending_authenticators"] == 1
    assert env.count("mfa_authenticators", act.user_id) == 0
    assert binding_count(env, act.authenticator_id) == 0
    # The process itself is untouched
    assert scalar(env, "SELECT COUNT(*) FROM account_activations WHERE id = %s", (act.activation_id,)) == 1


def test_the_purge_of_an_expired_activation_process_removes_its_binding(setting, runtime_roles):
    env = setting.env
    owner, create_role = runtime_roles
    maintenance_role, connect_maintenance = create_role("auth_maintenance")
    act = start_enrolled(setting, "purge.process@example.com")
    expire(env.cursor, "account_activations", act.activation_id)
    assert binding_count(env, act.authenticator_id) == 1

    cutoff = to_database_time(datetime.now(timezone.utc))
    with connect_maintenance() as connection:
        privileges = connection.execute(BINDINGS_PRIVILEGES).fetchone()
        with connection.cursor() as cursor:
            counts = delete_expired_lifecycle_records(cursor, cutoff, 100)
        connection.commit()

    assert privileges == (False,) * 11
    assert counts["account_activations"] == 1
    assert scalar(env, "SELECT COUNT(*) FROM account_activations WHERE id = %s", (act.activation_id,)) == 0
    assert binding_count(env, act.authenticator_id) == 0
    # The authenticator row itself stays until its own purge
    assert env.count("mfa_authenticators", act.user_id) == 1


# 13. POSITIVE CONTROL: THE WHOLE WAY THROUGH THE VERIFIER


def test_a_legitimate_activation_through_the_verifier_leaves_one_binding_and_signs_in(setting):
    env = setting.env
    email = "positive.verifier@example.com"
    token = invite_by_owner(setting, email)

    process = redeem_by_service(env, token)
    pending = env.runtime.lifecycle.begin_activation_enrollment(
        env.runtime, process.token, make_source()
    )
    assert pending is not None
    seed = seed_of({"seed_text": pending.seed_text})
    code_set = complete_by_service(
        env, process.token, pending.authenticator_id, code_at(seed, env.clock)
    )

    assert code_set is not None
    assert len(code_set.codes) == RECOVERY_CODE_COUNT
    env.cursor.execute(
        "SELECT u.id, u.lifecycle_state, u.is_active, a.auth_generation, a.credential_version "
        "FROM users AS u JOIN account_activations AS a ON a.user_id = u.id "
        "WHERE lower(u.email) = %s",
        (email,),
    )
    user_id, state, active, generation, credential_version = env.cursor.fetchone()
    assert (state, active) == ("active", True)
    # The process kept its credential version, and the activation appended the
    # next generation
    assert scalar(env, "SELECT version FROM password_credentials WHERE user_id = %s", (user_id,)) == (
        credential_version
    )
    assert scalar(
        env, "SELECT MAX(auth_generation) FROM account_auth_state WHERE user_id = %s", (user_id,)
    ) == generation + 1
    # Exactly one binding, of the activated authenticator
    assert scalar(env, "SELECT COUNT(*) FROM activation_authenticator_bindings") == 1
    assert binding_count(env, pending.authenticator_id) == 1
    assert env.count("mfa_authenticator_activations", user_id) == 1
    assert scalar(
        env,
        "SELECT authenticator_id FROM mfa_authenticator_activations WHERE user_id = %s",
        (user_id,),
    ) == pending.authenticator_id
    # A normal sign-in with the password and the next TOTP step works
    newcomer = sign_in(env, Account(user_id, email, NEW_PASSWORD, seed))
    assert newcomer.session_token is not None
