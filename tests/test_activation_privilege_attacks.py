"""Attack tests of the privilege minimization of the activation login
(SEC-V1-04F-R03D, finding F-05), at the level of the database roles.

Before R03D the activation login held direct SELECT privileges on the users,
invitations, memberships and activation processes of every organization,
only for three non-authoritative pre-reads. A stolen activation credential
therefore read every stored invitation digest, the stored process digests and
the replay answer of every invitation. The candidate removes ALL table
privileges of the activation login and of the verifier login, and gives them
bounded read functions that take a RAW token:

- carelog_definer.read_invitation_summary(raw invitation token), activation
- carelog_definer.read_activation_process(raw process token), verifier

Every attack runs on a connection that is logged in as the real runtime login
(never as the owner). The owner only arranges the data and reads the result.
Each attack asserts the PostgreSQL metadata (has_*_privilege, pg_auth_members)
AND the real statement (SQLSTATE 42501, or NULL). All data is synthetic. A
test that fails here shows a real weakness: do not weaken the test.

Groups 1-13 cover the attacks listed above. The messages that the validator
raises are asserted as one plain substring of the real message (the
STATEMENT_CASES table of group 11, the PUBLIC_CASES table of group 7 and the
message constants of the later groups). Tests that need a database run only
against the disposable test database of the fixtures, never the application
database.
"""

import hashlib
from datetime import datetime
from pathlib import Path
from secrets import token_bytes
from secrets import token_hex

import psycopg
import pytest
from psycopg import sql

from carelog.database import postgres_migrate
from carelog.database import postgres_permissions
from carelog.database.postgres_migrations import activation_verifier_candidate
from carelog.database.postgres_migrations import activation_verifier_read_sql
from carelog.database.postgres_migrations.v024_activation_functions import build_create_function
from carelog.database.repositories.activation_bounded_reads import read_activation_process
from carelog.database.repositories.activation_bounded_reads import read_invitation_summary
from carelog.database.repositories.select_invitation_acceptance import select_invitation_acceptance
from carelog.api.session_transport import ACTIVATION_COOKIE_NAME
from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.security import account_activation
from carelog.security.token_transport import require_safe_token_transport
from carelog.security.tokens import decode_token
from carelog.security.tokens import generate_token
from carelog.security.tokens import hash_token
from tests.document_support import accept_body
from tests.document_support import acknowledgements
from tests.legacy_activation_matrix import LEGACY_ACTIVATION
from tests.legacy_activation_matrix import LEGACY_ACTIVATION_FUNCTIONS
from tests.legacy_activation_matrix import LEGACY_ACTIVATION_PRIVILEGES
from tests.legacy_activation_matrix import legacy_activation_registered
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import assert_generic_unavailable
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import runtime_roles
from tests.api.auth_http_support import seed_account
from tests.api.test_lifecycle_api import ACCEPT_PATH
from tests.api.test_lifecycle_api import ACTIVATION_COMPLETE_PATH
from tests.api.test_lifecycle_api import ACTIVATION_START_PATH
from tests.api.test_lifecycle_api import INSPECT_KEYS
from tests.api.test_lifecycle_api import INSPECT_PATH
from tests.api.test_lifecycle_api import NEW_PASSWORD
from tests.api.test_lifecycle_api import RECOVERY_CODE_COUNT
from tests.api.test_lifecycle_api import REDEEM_PATH
from tests.api.test_lifecycle_api import acceptance_context
from tests.api.test_lifecycle_api import inspect_body
from tests.api.test_lifecycle_api import invite_by_owner
from tests.api.test_lifecycle_api import redeem_body
from tests.api.test_lifecycle_api import seed_of
from tests.api.test_lifecycle_api import setting
from tests.api.test_lifecycle_api import sign_in
from tests.api.test_lifecycle_api import started_activation
from tests.lifecycle_attack_support import changed_tables
from tests.lifecycle_attack_support import database_snapshot
from tests.test_mfa_flow import code_at
from carelog.security.lifecycle_policy import DEVELOPMENT_LIFECYCLE_TOKEN_POLICY
from carelog.security.lifecycle_support import LifecycleUnavailableError
from carelog.security.session_service import UNAVAILABLE_DATABASE
from carelog.security.session_service import SessionUnavailableError
from tests.lifecycle_attack_support import CountingFactory
from tests.lifecycle_attack_support import OUTCOME_NULL
from tests.security.test_rate_limiter_unit import FakeStore
from tests.security.test_rate_limiter_unit import make_limiter
from tests.security.test_rate_limiter_unit import make_source
from tests.test_definer_race_attacks import DEFAULT_BLOCKLIST
from tests.test_definer_race_attacks import SERVICE_DISPLAY_NAME
from tests.test_definer_race_attacks import SERVICE_PASSWORD
from tests.test_mfa_flow import SCOPE_ID
from tests.lifecycle_attack_support import OUTCOME_VALUE
from tests.lifecycle_attack_support import call_outcome
from tests.postgres_helpers import deactivate_user_row
from tests.postgres_helpers import insert_invitation
from tests.postgres_helpers import insert_membership
from tests.postgres_helpers import insert_organization
from tests.test_activation_verifier_mfa_attacks import CandidateEnv
from tests.test_activation_verifier_mfa_attacks import candidate
from tests.test_activation_verifier_mfa_attacks import redeem_invited
from tests.test_activation_verifier_mfa_attacks import run_as
from tests.test_activation_verifier_mfa_attacks import scalar
from tests.test_activation_verifier_mfa_attacks import start_enrolled
from tests.test_account_lifecycle_repositories import INVITER_CASES
from tests.test_account_lifecycle_repositories import change_inviter
from tests.test_account_lifecycle_repositories import revoke_invitation
from tests.test_session_proof_attacks import FUNCTION_NAMES
from tests.test_session_proof_attacks import FUNCTIONS
from tests.test_session_proof_attacks import NULL_OUTCOME
from tests.test_session_proof_attacks import Case
from tests.test_session_proof_attacks import accept_legitimately
from tests.test_session_proof_attacks import add_session
from tests.test_session_proof_attacks import arguments_of
from tests.test_session_proof_attacks import arrange
from tests.test_session_proof_attacks import counters_of
from tests.test_session_proof_attacks import make_person
from tests.test_session_proof_attacks import runtime_logins
from tests.test_session_proof_attacks import state_of

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, http_env, runtime_roles, setting, candidate)

INSUFFICIENT_PRIVILEGE = "42501"
REPOSITORY_DIRECTORY = Path(__file__).resolve().parent.parent
TABLE_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
COLUMN_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "REFERENCES")
SUMMARY_KEYS = [
    "account_is_active",
    "expires_at",
    "is_open",
    "kind",
    "organization_is_active",
    "organization_name",
    "role",
]
PROCESS_KEYS = ["is_open", "user_id"]
SUMMARY_SQL = "SELECT carelog_definer.read_invitation_summary(%s::bytea)"
PROCESS_SQL = "SELECT carelog_definer.read_activation_process(%s::bytea)"
SUMMARY_NAME = "read_invitation_summary"
PROCESS_NAME = "read_activation_process"
INVITATION_PREFIX_HEX = "636172656c6f672d746f6b656e2d763100696e7669746174696f6e00"
ACTIVATION_PREFIX_HEX = "636172656c6f672d746f6b656e2d76310061637469766174696f6e00"


# HELPERS


def sqlstate_of(connect, statement, parameters=()):
    # One statement on its own connection of a real login. Returns None when
    # it ran, otherwise the SQLSTATE of the refusal.
    connection = connect()
    try:
        try:
            connection.execute(statement, parameters).fetchall()
        except psycopg.Error as error:
            return error.sqlstate
    finally:
        connection.close()
    return None


def privilege_of(env, query, parameters):
    env.cursor.execute(query, parameters)
    return env.cursor.fetchone()[0]


def public_tables(env):
    env.cursor.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")
    names = []
    for row in env.cursor.fetchall():
        names.append(row[0])
    return names


def table_columns(env, table):
    env.cursor.execute(
        "SELECT attname FROM pg_attribute WHERE attrelid = %s::regclass "
        "AND attnum > 0 AND NOT attisdropped ORDER BY attnum",
        ("public." + table,),
    )
    names = []
    for row in env.cursor.fetchall():
        names.append(row[0])
    return names


def assert_no_privilege_on_any_table(env, role):
    # The metadata: no table privilege and no column privilege of any kind
    tables = public_tables(env)
    assert len(tables) > 0
    for table in tables:
        for privilege in TABLE_PRIVILEGES:
            granted = privilege_of(
                env,
                "SELECT has_table_privilege(%s, %s::regclass, %s)",
                (role, "public." + table, privilege),
            )
            assert granted is False, table + " " + privilege
        for privilege in COLUMN_PRIVILEGES:
            granted = privilege_of(
                env,
                "SELECT has_any_column_privilege(%s, %s::regclass, %s)",
                (role, "public." + table, privilege),
            )
            assert granted is False, table + " column " + privilege


def summary_of(env, token_raw):
    outcome = run_as(env.connect_activation, read_invitation_summary, (token_raw,))
    return outcome


def process_of(env, token_raw):
    return run_as(env.connect_verifier, read_activation_process, (token_raw,))


def activation_login_name(env):
    return env.activation_role


def verifier_login_name(env):
    return env.verifier_role


def current_user_of(connect):
    # The role name of a login, read on a connection of that login
    connection = connect()
    try:
        row = connection.execute("SELECT current_user").fetchone()
    finally:
        connection.close()
    return row[0]


def execute_matrix(env):
    # {function name: {login label or "public": has EXECUTE}} for the ten
    # definer functions, by oid, for EVERY runtime login of runtime_logins(env)
    # and for PUBLIC
    labels = {}
    for label, connect in runtime_logins(env):
        labels[label] = current_user_of(connect)
    assert len(labels) == 9
    # Nine different roles, so no label is checked twice under another name
    distinct = set(labels.values())
    assert len(distinct) == 9
    env.cursor.execute(
        "SELECT p.oid, p.proname FROM pg_proc AS p JOIN pg_namespace AS n ON n.oid = p.pronamespace "
        "WHERE n.nspname = 'carelog_definer' ORDER BY p.proname"
    )
    functions = env.cursor.fetchall()
    matrix = {}
    for oid, name in functions:
        matrix[name] = {}
        for label in labels:
            matrix[name][label] = privilege_of(
                env, "SELECT has_function_privilege(%s, %s, 'EXECUTE')", (labels[label], oid)
            )
        matrix[name]["public"] = privilege_of(
            env,
            "SELECT EXISTS (SELECT 1 FROM pg_proc AS p, aclexplode(p.proacl) AS a "
            "WHERE p.oid = %s AND a.grantee = 0 AND a.privilege_type = 'EXECUTE')",
            (oid,),
        )
    return matrix


# 1. DIRECT TABLE READS


def test_the_activation_login_has_no_privilege_of_any_kind_on_any_table(setting):
    env = setting.env
    assert_no_privilege_on_any_table(env, env.activation_role)


def test_the_verifier_login_has_no_privilege_of_any_kind_on_any_table(setting):
    env = setting.env
    assert_no_privilege_on_any_table(env, env.verifier_role)


@pytest.mark.parametrize("login", ["activation", "verifier"])
def test_a_direct_select_of_every_table_of_the_old_matrix_is_refused(setting, login):
    env = setting.env
    connect = env.connect_activation
    if login == "verifier":
        connect = env.connect_verifier
    matrix = LEGACY_ACTIVATION_PRIVILEGES
    assert len(matrix) > 0
    for table in matrix:
        count_state = sqlstate_of(connect, sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table)))
        assert count_state == INSUFFICIENT_PRIVILEGE, table
        columns = matrix[table].get("SELECT", ())
        for column in columns:
            column_state = sqlstate_of(
                connect,
                sql.SQL("SELECT {} FROM {} LIMIT 1").format(sql.Identifier(column), sql.Identifier(table)),
            )
            assert column_state == INSUFFICIENT_PRIVILEGE, table + "." + column


# 2. COLUMN LEVEL SELECT OF THE OLD MATRIX


def old_matrix_columns():
    pairs = []
    matrix = LEGACY_ACTIVATION_PRIVILEGES
    for table in matrix:
        for column in matrix[table].get("SELECT", ()):
            pairs.append((table, column))
    return pairs


def test_no_column_of_the_old_matrix_is_readable_by_the_activation_login(setting):
    env = setting.env
    pairs = old_matrix_columns()
    assert ("invitations", "token_digest") in pairs
    assert ("account_activations", "process_digest") in pairs
    for table, column in pairs:
        granted = privilege_of(
            env,
            "SELECT has_column_privilege(%s, %s::regclass, %s, 'SELECT')",
            (env.activation_role, "public." + table, column),
        )
        assert granted is False, table + "." + column


def test_the_stored_digests_cannot_be_read_by_the_activation_login(setting):
    env = setting.env
    arrange(setting, "digestread")
    first = sqlstate_of(env.connect_activation, "SELECT token_digest FROM invitations")
    second = sqlstate_of(env.connect_activation, "SELECT process_digest FROM account_activations")
    assert first == INSUFFICIENT_PRIVILEGE
    assert second == INSUFFICIENT_PRIVILEGE


# 3. THE PROTECTED REPLAY ANSWER


def stored_invitation(env, case):
    env.cursor.execute(
        "SELECT id, token_digest FROM invitations WHERE lower(email) = %s", (case.email,)
    )
    row = env.cursor.fetchone()
    return (row[0], bytes(row[1]))


def identifier_forms(identifier):
    # The invitation id as bytes: 4 and 8 big-endian bytes, and each of them
    # padded with zero bytes to 32 bytes on the left and on the right
    forms = []
    for width in (4, 8):
        encoded = identifier.to_bytes(width, "big")
        padding = b"\x00" * (32 - width)
        forms.append(encoded)
        forms.append(padding + encoded)
        forms.append(encoded + padding)
    return forms


def test_the_replay_answer_of_an_accepted_invitation_is_not_readable_with_the_stored_digest(setting):
    env = setting.env
    case = arrange(setting, "replayprotect")
    accept_legitimately(env, case)
    invitation_id, digest = stored_invitation(env, case)

    # The legacy repository function (a direct three-table read)
    connection = env.connect_activation()
    try:
        outcome = call_outcome(select_invitation_acceptance, connection.cursor(), (digest, case.user_id))
    finally:
        connection.close()
    assert outcome[0] == INSUFFICIENT_PRIVILEGE

    # The hand-written join of the same three tables
    joined = sqlstate_of(
        env.connect_activation,
        "SELECT i.organization_id FROM invitations AS i "
        "JOIN invitation_consumptions AS c ON c.invitation_id = i.id "
        "JOIN organization_memberships AS m ON m.organization_id = i.organization_id "
        "AND m.user_id = c.user_id WHERE i.token_digest = %s AND c.user_id = %s",
        (digest, case.user_id),
    )
    assert joined == INSUFFICIENT_PRIVILEGE

    # The definer functions never take a stored digest as the token
    replay = run_as(
        env.connect_activation, FUNCTIONS["read"], (digest, case.user_id, case.session_raw)
    )
    assert replay == NULL_OUTCOME
    summary = summary_of(env, digest)
    assert summary == NULL_OUTCOME
    assert len(digest) == 32

    # The known invitation IDENTIFIER: direct reads by id are refused
    by_id = sqlstate_of(
        env.connect_activation,
        "SELECT user_id FROM invitation_consumptions WHERE invitation_id = %s",
        (invitation_id,),
    )
    assert by_id == INSUFFICIENT_PRIVILEGE
    invitation_by_id = sqlstate_of(
        env.connect_activation, "SELECT id FROM invitations WHERE id = %s", (invitation_id,)
    )
    assert invitation_by_id == INSUFFICIENT_PRIVILEGE
    joined_by_id = sqlstate_of(
        env.connect_activation,
        "SELECT i.organization_id FROM invitations AS i "
        "JOIN invitation_consumptions AS c ON c.invitation_id = i.id "
        "JOIN organization_memberships AS m ON m.organization_id = i.organization_id "
        "AND m.user_id = c.user_id WHERE i.id = %s AND c.user_id = %s",
        (invitation_id, case.user_id),
    )
    assert joined_by_id == INSUFFICIENT_PRIVILEGE

    # None of the three activation functions takes an identifier in the place
    # of a raw token: the id as 4 and 8 big-endian bytes, and both padded with
    # zero bytes to 32 bytes, give the NULL outcome
    forms = identifier_forms(invitation_id)
    assert len(forms) == 6
    for form in forms:
        assert summary_of(env, form) == NULL_OUTCOME
        for name in FUNCTION_NAMES:
            by_form = run_as(
                env.connect_activation,
                FUNCTIONS[name],
                arguments_of(case, invitation=form),
            )
            assert by_form == NULL_OUTCOME, name

    # Positive control: the raw tokens give the organization
    control = run_as(env.connect_activation, FUNCTIONS["read"], arguments_of(case))
    assert control[0] == OUTCOME_VALUE
    assert control[1] == setting.org


# 4. TWO ORGANIZATIONS


def arrange_in_other_organization(setting, other_org, admin_id, label):
    # Like arrange(), but the invitation is ISSUED for the other organization by
    # the active admin of that organization (the way invite_by_owner issues it
    # for the organization of the setting). It is never moved by an UPDATE: an
    # invitation of an organization without an active inviting admin is not
    # open, and the earlier version of this test proved nothing about B.
    env = setting.env
    email = label + ".proof.sec27@example.com"
    user_id = make_person(env, email)
    session_id, session_token = add_session(env, user_id)
    invitation_token = generate_token()
    insert_invitation(
        env.cursor,
        "member",
        other_org,
        email,
        "worker",
        admin_id,
        token_digest=hash_token(invitation_token, purpose="invitation"),
    )
    return Case(user_id, email, session_id, session_token, invitation_token)


def test_the_token_of_organization_a_reveals_nothing_of_organization_b(setting):
    env = setting.env
    # Organization B has its own active admin, who issues the invitation of B
    other_org = insert_organization(env.cursor, "Organization B")
    admin_b = make_person(env, "admin.orgb.proof.sec27@example.com")
    insert_membership(env.cursor, other_org, admin_b, "admin")
    case_a = arrange(setting, "orga")
    case_b = arrange_in_other_organization(setting, other_org, admin_b, "orgb")
    _, digest_b = stored_invitation(env, case_b)
    memberships_of_b = "SELECT COUNT(*) FROM organization_memberships WHERE organization_id = %s"
    members_before = scalar(env, memberships_of_b, (other_org,))
    assert members_before == 1

    # The summary of A names A and nothing of B
    outcome = summary_of(env, case_a.invitation_raw)
    assert outcome[0] == OUTCOME_VALUE
    text = str(outcome[1])
    assert "Lifecycle organization" in text
    assert "Organization B" not in text
    assert case_b.email not in text
    assert digest_b.hex() not in text
    # No identifier leaves the function: no value of the summary is a number
    # (a text search for an id would also match the digits of the expiry)
    for value in outcome[1].values():
        assert type(value) is not int
    assert sorted(outcome[1].keys()) == SUMMARY_KEYS
    assert outcome[1]["is_open"] is True

    # The summary of B names B (the invitation really is open) and nothing of A
    outcome_b = summary_of(env, case_b.invitation_raw)
    assert outcome_b[0] == OUTCOME_VALUE
    assert outcome_b[1]["is_open"] is True
    assert outcome_b[1]["organization_name"] == "Organization B"
    text_b = str(outcome_b[1])
    assert "Lifecycle organization" not in text_b
    assert case_a.email not in text_b
    for value in outcome_b[1].values():
        assert type(value) is not int
    assert sorted(outcome_b[1].keys()) == SUMMARY_KEYS

    # Direct reads of organization B are refused
    refused = sqlstate_of(
        env.connect_activation,
        "SELECT id FROM organization_memberships WHERE organization_id = %s",
        (other_org,),
    )
    assert refused == INSUFFICIENT_PRIVILEGE
    refused_name = sqlstate_of(env.connect_activation, "SELECT name FROM organizations")
    assert refused_name == INSUFFICIENT_PRIVILEGE

    # The invitation of A with the user and the session of B is refused
    crossed = run_as(
        env.connect_activation,
        FUNCTIONS["read"],
        (case_a.invitation_raw, case_b.user_id, case_b.session_raw),
    )
    assert crossed == NULL_OUTCOME
    crossed_accept = run_as(
        env.connect_activation,
        FUNCTIONS["accept"],
        (case_a.invitation_raw, case_b.user_id, case_b.session_raw),
    )
    assert crossed_accept == NULL_OUTCOME

    # The user of A with the session of A can neither accept nor read the
    # replay of the invitation of B, and nothing of B changes
    state_before = state_of(env)
    counters_before = counters_of(env, case_a)
    # The replay read takes no lock: no counter moves
    attempt = run_as(
        env.connect_activation,
        FUNCTIONS["read"],
        arguments_of(case_a, invitation=case_b.invitation_raw),
    )
    assert attempt == NULL_OUTCOME
    assert counters_of(env, case_a) == counters_before
    # The acceptance writes its lock counters (the v024 lock phase) before it
    # decides, and this direct call commits them; the service rolls a refusal
    # back (the wrong-login matrix below checks the counters on that path).
    # So here only the state is compared: the refusal writes no row.
    attempt = run_as(
        env.connect_activation,
        FUNCTIONS["accept"],
        arguments_of(case_a, invitation=case_b.invitation_raw),
    )
    assert attempt == NULL_OUTCOME
    assert state_of(env) == state_before
    assert scalar(env, memberships_of_b, (other_org,)) == members_before

    # Positive control: the person of B accepts the invitation of B, and A's
    # user still gets nothing from the replay of B's invitation afterwards
    assert accept_legitimately(env, case_b) == other_org
    assert scalar(env, memberships_of_b, (other_org,)) == members_before + 1
    state_after_acceptance = state_of(env)
    for name in FUNCTION_NAMES:
        replay_by_a = run_as(
            env.connect_activation,
            FUNCTIONS[name],
            arguments_of(case_a, invitation=case_b.invitation_raw),
        )
        assert replay_by_a == NULL_OUTCOME, name
    assert state_of(env) == state_after_acceptance
    assert scalar(env, memberships_of_b, (other_org,)) == members_before + 1
    replay_by_b = run_as(env.connect_activation, FUNCTIONS["read"], arguments_of(case_b))
    assert replay_by_b == (OUTCOME_VALUE, other_org)
    # The user of A has no membership of B
    assert scalar(
        env,
        "SELECT COUNT(*) FROM organization_memberships WHERE organization_id = %s AND user_id = %s",
        (other_org, case_a.user_id),
    ) == 0


# 5. AN ALTERNATIVE VIEW OVER A PROTECTED TABLE


@pytest.fixture
def lab(live):
    # The candidate database with its real logins: the connection factories of
    # the activation login and of the verifier login are part of it, so a test
    # can run real statements as the login. The login names are the random
    # names of the fixtures.
    return live


def view_name():
    return "carelog_test_view_" + token_hex(6)


def insert_protected_digest(lab):
    # One invitation row with a known digest, so that a successful read of a
    # view over the protected column is not vacuous (a view over an empty
    # table would also "succeed"). A materialized view must be created AFTER
    # this row exists.
    digest = token_bytes(32)
    insert_invitation(
        lab.cursor,
        "bootstrap",
        None,
        "protected." + token_hex(4) + ".sec27@example.com",
        None,
        None,
        operator_reference="operator-1",
        token_digest=digest,
    )
    return digest


def view_rows(connect, qualified_name):
    # (SQLSTATE of the refusal or None, the digests that the real login read)
    connection = connect()
    try:
        try:
            rows = connection.execute(
                sql.SQL("SELECT token_digest FROM {}").format(qualified_name)
            ).fetchall()
        except psycopg.Error as error:
            return (error.sqlstate, [])
    finally:
        connection.close()
    values = []
    for row in rows:
        values.append(bytes(row[0]))
    return (None, values)


@pytest.mark.parametrize("kind", ["VIEW", "MATERIALIZED VIEW"])
@pytest.mark.parametrize("grantee", ["activation", "public"])
def test_a_view_over_a_protected_table_is_refused_until_it_is_granted_and_then_validate_raises(
    lab, kind, grantee
):
    digest = insert_protected_digest(lab)
    name = view_name()
    identifier = sql.Identifier(name)
    qualified = sql.SQL("public.{}").format(identifier)
    # The logins that can read the view once it is granted: the activation
    # login, and for a grant to PUBLIC the verifier login as well
    readers = [lab.connect_activation]
    if grantee == "public":
        readers.append(lab.connect_verifier)
    lab.cursor.execute(
        sql.SQL("CREATE {} public.{} AS SELECT token_digest FROM invitations").format(
            sql.SQL(kind), identifier
        )
    )
    try:
        lab.validate()
        # Before the grant: refused by the metadata and by a real statement
        assert object_privilege_of(lab, lab.activation_role, "table", name, "SELECT") is False
        for connect in readers:
            state, values = view_rows(connect, qualified)
            assert state == INSUFFICIENT_PRIVILEGE
            assert values == []

        if grantee == "public":
            target = sql.SQL("PUBLIC")
        else:
            target = sql.Identifier(lab.activation_role)
        lab.cursor.execute(
            sql.SQL("GRANT SELECT ON public.{} TO {}").format(identifier, target)
        )
        with pytest.raises(RuntimeError, match="Runtime account has excessive privilege"):
            lab.validate()
        # Non-vacuous: the grant that the validator refuses is a real hole,
        # the real login reads the protected column through the view
        assert object_privilege_of(lab, lab.activation_role, "table", name, "SELECT") is True
        for connect in readers:
            state, values = view_rows(connect, qualified)
            assert state is None
            assert digest in values

        lab.cursor.execute(
            sql.SQL("REVOKE SELECT ON public.{} FROM {}").format(identifier, target)
        )
        lab.validate()
        # After the restore: refused again
        assert object_privilege_of(lab, lab.activation_role, "table", name, "SELECT") is False
        for connect in readers:
            state, values = view_rows(connect, qualified)
            assert state == INSUFFICIENT_PRIVILEGE
            assert values == []
    finally:
        lab.cursor.execute(
            sql.SQL("DROP {} IF EXISTS public.{}").format(sql.SQL(kind), identifier)
        )
    lab.validate()


@pytest.mark.parametrize("kind", ["VIEW", "MATERIALIZED VIEW"])
def test_a_view_in_another_schema_is_a_real_read_while_granted_and_validate_raises(lab, kind):
    # The same hole in a schema other than public. If validate does NOT raise
    # here, the validator misses a view outside public: do not change this
    # test to pass, report the validator.
    digest = insert_protected_digest(lab)
    schema = "carelog_test_schema_" + token_hex(6)
    schema_identifier = sql.Identifier(schema)
    name = view_name()
    identifier = sql.Identifier(name)
    qualified = sql.SQL("{}.{}").format(schema_identifier, identifier)
    login = sql.Identifier(lab.activation_role)
    lab.cursor.execute(sql.SQL("CREATE SCHEMA {}").format(schema_identifier))
    try:
        lab.cursor.execute(
            sql.SQL("CREATE {} {} AS SELECT token_digest FROM public.invitations").format(
                sql.SQL(kind), qualified
            )
        )
        # Not granted: the login cannot even enter the schema
        state, values = view_rows(lab.connect_activation, qualified)
        assert state == INSUFFICIENT_PRIVILEGE
        assert values == []
        lab.validate()

        lab.cursor.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(schema_identifier, login))
        lab.cursor.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(qualified, login))
        state, values = view_rows(lab.connect_activation, qualified)
        assert state is None
        assert digest in values
        with pytest.raises(RuntimeError, match="Runtime account has excessive privilege"):
            lab.validate()

        lab.cursor.execute(sql.SQL("REVOKE SELECT ON {} FROM {}").format(qualified, login))
        lab.cursor.execute(sql.SQL("REVOKE USAGE ON SCHEMA {} FROM {}").format(schema_identifier, login))
        lab.validate()
        state, values = view_rows(lab.connect_activation, qualified)
        assert state == INSUFFICIENT_PRIVILEGE
        assert values == []
    finally:
        lab.cursor.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(schema_identifier))
    lab.validate()


def test_the_view_of_the_owner_is_not_readable_by_the_activation_login(setting):
    env = setting.env
    name = view_name()
    env.cursor.execute(
        sql.SQL("CREATE VIEW public.{} AS SELECT token_digest FROM invitations").format(
            sql.Identifier(name)
        )
    )
    try:
        refused = sqlstate_of(
            env.connect_activation, sql.SQL("SELECT * FROM public.{}").format(sql.Identifier(name))
        )
        assert refused == INSUFFICIENT_PRIVILEGE
        assert privilege_of(
            env,
            "SELECT has_table_privilege(%s, %s::regclass, 'SELECT')",
            (env.activation_role, "public." + name),
        ) is False
    finally:
        env.cursor.execute(sql.SQL("DROP VIEW IF EXISTS public.{}").format(sql.Identifier(name)))


# 6. INHERITANCE FROM ANOTHER ROLE


@pytest.fixture
def side_role(live, connect_to_test_postgres):
    # A random NOLOGIN role that holds SELECT on invitations. It is created by
    # the server account of the fixtures, in its own connection, and dropped
    # at the end with everything it owns or was granted.
    admin = connect_to_test_postgres(autocommit=True)
    name = "carelog_test_side_" + token_hex(6)
    admin.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(name)))
    live.cursor.execute(
        sql.SQL("GRANT SELECT ON invitations TO {}").format(sql.Identifier(name))
    )
    yield (admin, name)
    live.cursor.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(name)))
    admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(name)))
    admin.close()


@pytest.fixture
def chain_role(side_role):
    # A random NOLOGIN role A that is a member of the side role B (B holds the
    # table privilege, A holds none itself). Dropped before the side role.
    admin, side_name = side_role
    name = "carelog_test_chain_" + token_hex(6)
    admin.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(name)))
    admin.execute(
        sql.SQL("GRANT {} TO {}").format(sql.Identifier(side_name), sql.Identifier(name))
    )
    yield name
    admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(name)))


INVITATION_READ = "SELECT token_digest FROM invitations LIMIT 1"


def set_role_state(connect, role):
    # None when SET ROLE ran, otherwise the SQLSTATE of the refusal
    connection = connect()
    try:
        try:
            connection.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
        except psycopg.Error as error:
            return error.sqlstate
    finally:
        connection.close()
    return None


def read_after_set_role_state(connect, role):
    # SET ROLE and then the real read, on the same connection of the login.
    # None when both ran, otherwise the SQLSTATE of the first refusal.
    connection = connect()
    try:
        try:
            connection.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
            connection.execute(INVITATION_READ).fetchall()
        except psycopg.Error as error:
            return error.sqlstate
    finally:
        connection.close()
    return None


def invitation_metadata_of(lab, login_role):
    # (has_table_privilege, has_column_privilege) of the login on the
    # protected column
    table = privilege_of(
        lab,
        "SELECT has_table_privilege(%s, 'public.invitations'::regclass, 'SELECT')",
        (login_role,),
    )
    column = privilege_of(
        lab,
        "SELECT has_column_privilege(%s, 'public.invitations'::regclass, 'token_digest', 'SELECT')",
        (login_role,),
    )
    return (table, column)


def assert_inheritance_case(lab, admin, granted_name, login):
    # The role granted_name is granted to the login. It holds the table
    # privilege itself (a direct membership) or through another role (a chain).
    login_role = lab.role_of(login)
    connect = lab.connect_of(login)
    inherits = privilege_of(lab, "SELECT rolinherit FROM pg_roles WHERE rolname = %s", (login_role,))
    # The premise of the two expectations below: the activation login inherits
    # (the default of CREATE ROLE), the verifier is a NOINHERIT login
    if login == "activation":
        assert inherits is True
    else:
        assert inherits is False

    # Before the membership: nothing, by the metadata and by real statements
    lab.validate()
    assert invitation_metadata_of(lab, login_role) == (False, False)
    assert sqlstate_of(connect, INVITATION_READ) == INSUFFICIENT_PRIVILEGE
    assert set_role_state(connect, granted_name) == INSUFFICIENT_PRIVILEGE
    assert read_after_set_role_state(connect, granted_name) == INSUFFICIENT_PRIVILEGE

    admin.execute(
        sql.SQL("GRANT {} TO {}").format(sql.Identifier(granted_name), sql.Identifier(login_role))
    )
    try:
        # validate refuses every membership, whatever it gives
        with pytest.raises(RuntimeError, match="Runtime account has role memberships"):
            lab.validate()
        metadata = invitation_metadata_of(lab, login_role)
        direct_read = sqlstate_of(connect, INVITATION_READ)
        if inherits:
            # INHERIT: the login holds the privilege of the role itself. The
            # metadata says so and the real read on its own connection works
            assert metadata == (True, True)
            assert direct_read is None
        else:
            # NOINHERIT: the membership alone gives nothing. The metadata and
            # the real read are refused...
            assert metadata == (False, False)
            assert direct_read == INSUFFICIENT_PRIVILEGE
        # ...but SET ROLE (allowed by the membership) gives the privilege to
        # either login on its own connection
        assert set_role_state(connect, granted_name) is None
        assert read_after_set_role_state(connect, granted_name) is None
    finally:
        admin.execute(
            sql.SQL("REVOKE {} FROM {}").format(
                sql.Identifier(granted_name), sql.Identifier(login_role)
            )
        )

    # After the membership is removed: validate passes, and the metadata, the
    # real read and SET ROLE are refused again
    lab.validate()
    assert invitation_metadata_of(lab, login_role) == (False, False)
    assert sqlstate_of(connect, INVITATION_READ) == INSUFFICIENT_PRIVILEGE
    assert set_role_state(connect, granted_name) == INSUFFICIENT_PRIVILEGE
    assert read_after_set_role_state(connect, granted_name) == INSUFFICIENT_PRIVILEGE


@pytest.mark.parametrize("login", ["activation", "verifier"])
def test_a_membership_in_a_role_with_table_privileges_makes_validate_raise(lab, side_role, login):
    # What is proven: while the login is a member of a role that holds SELECT
    # on invitations, validate raises (check_runtime_role); an INHERIT login
    # really reads the protected column through the role, a NOINHERIT login
    # only after SET ROLE; after REVOKE validate passes and every read and
    # SET ROLE is refused again.
    admin, name = side_role
    assert_inheritance_case(lab, admin, name, login)


@pytest.mark.parametrize("login", ["activation", "verifier"])
def test_a_chain_of_memberships_to_a_role_with_table_privileges_makes_validate_raise(
    lab, side_role, chain_role, login
):
    # login -> role A -> role B, and only B holds the table privilege
    admin, side_name = side_role
    assert_inheritance_case(lab, admin, chain_role, login)


# F-R04: the registered check of install.sh (check_runtime_permissions with the
# capability "activation_verifier") refuses every membership of the verifier,
# in either direction and with any options. NOINHERIT is only the default of
# the INHERIT option in PostgreSQL 16: an explicit WITH INHERIT TRUE still
# gives the privileges of the role, so the membership check is what closes it.
MEMBERSHIP_ERROR = "Runtime account has role memberships. Manual review required"
PREDEFINED_READ_ROLE = "pg_read_all_data"
REDEMPTION_SIGNATURE = (
    "carelog_definer." + activation_verifier_candidate.REDEMPTION_FUNCTION[0]
    + "(" + activation_verifier_candidate.REDEMPTION_FUNCTION[1] + ")"
)

# case: (grant, revoke, the role that SET ROLE is tried with ("side" or the
# predefined role), the outcome of the direct read during the membership, the
# outcome of SET ROLE and the read during the membership). {side} is the side
# role (SELECT on invitations), {verifier} the verifier login. None means the
# statement ran.
VERIFIER_MEMBERSHIP_CASES = {
    "member_with_inherit_true": (
        "GRANT {side} TO {verifier} WITH INHERIT TRUE",
        "REVOKE {side} FROM {verifier}",
        "side",
        None,
        None,
    ),
    "member_with_inherit_false_set_true": (
        "GRANT {side} TO {verifier} WITH INHERIT FALSE, SET TRUE",
        "REVOKE {side} FROM {verifier}",
        "side",
        INSUFFICIENT_PRIVILEGE,
        None,
    ),
    "member_with_inherit_false_set_false": (
        "GRANT {side} TO {verifier} WITH INHERIT FALSE, SET FALSE",
        "REVOKE {side} FROM {verifier}",
        "side",
        INSUFFICIENT_PRIVILEGE,
        INSUFFICIENT_PRIVILEGE,
    ),
    "verifier_granted_to_another_role": (
        "GRANT {verifier} TO {side}",
        "REVOKE {verifier} FROM {side}",
        "side",
        INSUFFICIENT_PRIVILEGE,
        INSUFFICIENT_PRIVILEGE,
    ),
    "member_of_a_predefined_role": (
        "GRANT " + PREDEFINED_READ_ROLE + " TO {verifier}",
        "REVOKE " + PREDEFINED_READ_ROLE + " FROM {verifier}",
        "predefined",
        INSUFFICIENT_PRIVILEGE,
        None,
    ),
}


def check_registered_verifier(lab):
    # The registered check of install.sh, with the definer role of the fixture
    postgres_permissions.check_runtime_permissions(
        lab.cursor, lab.verifier_role, "activation_verifier", definer_role=lab.definer_role
    )


def membership_count(lab, role):
    # pg_auth_members rows in which the role is the member or the granted role
    return privilege_of(
        lab,
        "SELECT COUNT(*) FROM pg_auth_members AS m JOIN pg_roles AS r "
        "ON r.oid = m.member OR r.oid = m.roleid WHERE r.rolname = %s",
        (role,),
    )


def admin_is_superuser(admin):
    return admin.execute(
        "SELECT rolsuper FROM pg_roles WHERE rolname = current_user"
    ).fetchone()[0]


@pytest.mark.parametrize("case", sorted(VERIFIER_MEMBERSHIP_CASES.keys()))
def test_every_membership_of_the_verifier_is_refused_by_the_registered_check(lab, side_role, case):
    admin, side_name = side_role
    grant, revoke, target_key, direct_expected, set_role_expected = VERIFIER_MEMBERSHIP_CASES[case]
    target = side_name
    if target_key == "predefined":
        target = PREDEFINED_READ_ROLE
        # Only a superuser may grant a predefined role
        if not admin_is_superuser(admin):
            pytest.skip("The test account is not a superuser and cannot grant " + PREDEFINED_READ_ROLE)
    names = {
        "side": sql.Identifier(side_name),
        "verifier": sql.Identifier(lab.verifier_role),
    }
    connect = lab.connect_verifier
    assert privilege_of(
        lab, "SELECT rolinherit FROM pg_roles WHERE rolname = %s", (lab.verifier_role,)
    ) is False

    # Before: accepted, no membership, nothing readable
    check_registered_verifier(lab)
    lab.validate()
    assert membership_count(lab, lab.verifier_role) == 0
    assert sqlstate_of(connect, INVITATION_READ) == INSUFFICIENT_PRIVILEGE
    assert read_after_set_role_state(connect, target) == INSUFFICIENT_PRIVILEGE

    admin.execute(sql.SQL(grant).format(**names))
    try:
        assert membership_count(lab, lab.verifier_role) == 1
        with pytest.raises(RuntimeError) as raised:
            check_registered_verifier(lab)
        assert str(raised.value) == MEMBERSHIP_ERROR
        with pytest.raises(RuntimeError) as raised:
            lab.validate()
        assert str(raised.value) == MEMBERSHIP_ERROR
        # What the membership really gives, on the connection of the verifier
        assert sqlstate_of(connect, INVITATION_READ) == direct_expected
        assert read_after_set_role_state(connect, target) == set_role_expected
        if case == "verifier_granted_to_another_role":
            # The other role now holds the EXECUTE of the verifier
            assert privilege_of(
                lab,
                "SELECT has_function_privilege(%s, %s, 'EXECUTE')",
                (side_name, REDEMPTION_SIGNATURE),
            ) is True
    finally:
        admin.execute(sql.SQL(revoke).format(**names))

    # After the revoke: accepted again and nothing readable
    assert membership_count(lab, lab.verifier_role) == 0
    check_registered_verifier(lab)
    lab.validate()
    assert sqlstate_of(connect, INVITATION_READ) == INSUFFICIENT_PRIVILEGE
    assert read_after_set_role_state(connect, target) == INSUFFICIENT_PRIVILEGE


# 7. PUBLIC GRANTS


PUBLIC_CASES = {
    "table_select": (
        "GRANT SELECT ON invitations TO PUBLIC",
        "REVOKE SELECT ON invitations FROM PUBLIC",
        "Runtime account has excessive privilege",
    ),
    "column_select": (
        "GRANT SELECT (token_digest) ON invitations TO PUBLIC",
        "REVOKE SELECT (token_digest) ON invitations FROM PUBLIC",
        "Runtime account has excessive privilege",
    ),
    "summary_execute": (
        "GRANT EXECUTE ON FUNCTION carelog_definer.read_invitation_summary(bytea) TO PUBLIC",
        "REVOKE EXECUTE ON FUNCTION carelog_definer.read_invitation_summary(bytea) FROM PUBLIC",
        "Invalid definer function privileges",
    ),
    "process_execute": (
        "GRANT EXECUTE ON FUNCTION carelog_definer.read_activation_process(bytea) TO PUBLIC",
        "REVOKE EXECUTE ON FUNCTION carelog_definer.read_activation_process(bytea) FROM PUBLIC",
        "Invalid definer function privileges",
    ),
    "acceptance_execute": (
        "GRANT EXECUTE ON FUNCTION carelog_definer.read_verified_acceptance(bytea, integer, bytea) "
        "TO PUBLIC",
        "REVOKE EXECUTE ON FUNCTION carelog_definer.read_verified_acceptance(bytea, integer, bytea) "
        "FROM PUBLIC",
        "Invalid definer function privileges",
    ),
    "schema_usage": (
        "GRANT USAGE ON SCHEMA carelog_definer TO PUBLIC",
        "REVOKE USAGE ON SCHEMA carelog_definer FROM PUBLIC",
        "Definer role has privileges on a schema or the database",
    ),
}


@pytest.mark.parametrize("case", sorted(PUBLIC_CASES.keys()))
def test_a_public_grant_makes_validate_raise_and_after_the_restore_it_passes(candidate, case):
    grant, restore, message = PUBLIC_CASES[case]
    candidate.validate()
    candidate.cursor.execute(grant)
    with pytest.raises(RuntimeError, match=message):
        candidate.validate()
    candidate.cursor.execute(restore)
    candidate.validate()


def test_a_table_grant_to_public_really_lets_the_activation_login_read(setting):
    # Non-vacuous: the grant that the validator refuses is a real hole
    env = setting.env
    arrange(setting, "publicread")
    assert sqlstate_of(env.connect_activation, "SELECT count(*) FROM invitations") == INSUFFICIENT_PRIVILEGE
    env.cursor.execute("GRANT SELECT ON invitations TO PUBLIC")
    try:
        assert sqlstate_of(env.connect_activation, "SELECT count(*) FROM invitations") is None
        assert privilege_of(
            env,
            "SELECT has_table_privilege(%s, 'public.invitations'::regclass, 'SELECT')",
            (env.activation_role,),
        ) is True
    finally:
        env.cursor.execute("REVOKE SELECT ON invitations FROM PUBLIC")
    assert sqlstate_of(env.connect_activation, "SELECT count(*) FROM invitations") == INSUFFICIENT_PRIVILEGE


# 8. SET ROLE AND SET SESSION AUTHORIZATION


@pytest.mark.parametrize("login", ["activation", "verifier"])
def test_the_runtime_logins_cannot_switch_to_a_more_powerful_role(setting, runtime_roles, login):
    env = setting.env
    owner, create_role = runtime_roles
    definer_role = create_role.definer_roles[0]
    connect = env.connect_activation
    own = env.activation_role
    counterpart = env.verifier_role
    if login == "verifier":
        connect = env.connect_verifier
        own = env.verifier_role
        counterpart = env.activation_role

    for target in (owner, definer_role, counterpart, env.auth_role, "postgres"):
        for statement in ("SET ROLE ", "SET SESSION AUTHORIZATION "):
            connection = connect()
            try:
                state = None
                try:
                    connection.execute(sql.SQL(statement + "{}").format(sql.Identifier(target)))
                except psycopg.Error as error:
                    state = error.sqlstate
            finally:
                connection.close()
            assert state == INSUFFICIENT_PRIVILEGE, statement + target

    # pg_auth_members: no row in either direction, and no effective membership
    for target in (owner, definer_role, counterpart, env.auth_role):
        env.cursor.execute(
            "SELECT COUNT(*) FROM pg_auth_members AS m JOIN pg_roles AS a ON a.oid = m.member "
            "JOIN pg_roles AS b ON b.oid = m.roleid "
            "WHERE (a.rolname = %s AND b.rolname = %s) OR (a.rolname = %s AND b.rolname = %s)",
            (own, target, target, own),
        )
        assert env.cursor.fetchone() == (0,), target
        assert privilege_of(
            env, "SELECT pg_has_role(%s, %s, 'MEMBER')", (own, target)
        ) is False


# The predefined roles that would read or write every table or reach the
# server: neither login is a member, and SET ROLE to them is refused.
PREDEFINED_ROLES = (
    "pg_read_all_data",
    "pg_write_all_data",
    "pg_read_server_files",
    "pg_write_server_files",
    "pg_execute_server_program",
)


@pytest.mark.parametrize("login", ["activation", "verifier"])
def test_the_runtime_logins_cannot_switch_to_a_predefined_role(setting, login):
    env = setting.env
    connect = env.connect_activation
    own = env.activation_role
    if login == "verifier":
        connect = env.connect_verifier
        own = env.verifier_role

    for target in PREDEFINED_ROLES:
        assert set_role_state(connect, target) == INSUFFICIENT_PRIVILEGE, target
        assert privilege_of(
            env, "SELECT pg_has_role(%s, %s, 'MEMBER')", (own, target)
        ) is False, target


# 9. UNPROTECTED FUNCTIONS AND THE EXACT MATRIX


EXPECTED_MATRIX = {
    "lock_organization_profile_guards": {"activation": False, "verifier": False, "auth": False, "public": False},
    "accept_invitation": {"activation": False, "verifier": False, "auth": False, "public": False},
    "accept_documented_invitation": {"activation": True, "verifier": False, "auth": False, "public": False},
    "accept_verified_invitation": {"activation": False, "verifier": False, "auth": False, "public": False},
    "complete_account_activation": {"activation": False, "verifier": False, "auth": False, "public": False},
    "complete_verified_activation": {"activation": False, "verifier": True, "auth": False, "public": False},
    "read_activation_authenticator": {"activation": False, "verifier": True, "auth": False, "public": False},
    "read_activation_process": {"activation": False, "verifier": True, "auth": False, "public": False},
    "read_invitation_summary": {"activation": True, "verifier": False, "auth": False, "public": False},
    "read_verified_acceptance": {"activation": True, "verifier": False, "auth": False, "public": False},
    "redeem_documented_invitation": {"activation": False, "verifier": True, "auth": False, "public": False},
    "redeem_invitation": {"activation": False, "verifier": False, "auth": False, "public": False},
    "start_activation_enrollment": {"activation": False, "verifier": True, "auth": False, "public": False},
}


def expected_matrix_of_every_login():
    # EXPECTED_MATRIX names the three logins that are of interest and PUBLIC.
    # Every other runtime login (auth_state, mfa, rate_limit, recovery,
    # credential, app) may execute none of the ten functions.
    matrix = {}
    for name in EXPECTED_MATRIX:
        matrix[name] = {}
        for label in LOGIN_LABELS:
            matrix[name][label] = False
            if label in EXPECTED_MATRIX[name]:
                matrix[name][label] = EXPECTED_MATRIX[name][label]
        matrix[name]["public"] = EXPECTED_MATRIX[name]["public"]
    return matrix


def test_the_exact_execute_matrix_of_the_registered_definer_functions(setting):
    env = setting.env
    matrix = execute_matrix(env)
    assert sorted(matrix.keys()) == sorted(EXPECTED_MATRIX.keys())
    assert matrix == expected_matrix_of_every_login()


def test_the_two_new_functions_exist_once_with_the_pinned_attributes(setting, runtime_roles):
    env = setting.env
    owner, create_role = runtime_roles
    for name in (SUMMARY_NAME, PROCESS_NAME):
        env.cursor.execute(
            "SELECT p.prosecdef, p.proisstrict, p.provolatile, r.rolname, p.proconfig, "
            "oidvectortypes(p.proargtypes), n.nspname "
            "FROM pg_proc AS p JOIN pg_roles AS r ON r.oid = p.proowner "
            "JOIN pg_namespace AS n ON n.oid = p.pronamespace WHERE p.proname = %s",
            (name,),
        )
        rows = env.cursor.fetchall()
        assert len(rows) == 1, name
        secdef, strict, volatility, owner_name, config, arguments, schema = rows[0]
        assert secdef is True
        assert strict is True
        assert volatility == "v"
        assert owner_name == create_role.definer_roles[0]
        assert config == postgres_migrate.DEFINER_SEARCH_PATH
        assert arguments == "bytea"
        assert schema == "carelog_definer"


def test_every_other_definer_function_is_refused_for_the_activation_login(setting):
    env = setting.env
    allowed = ("accept_documented_invitation", "read_verified_acceptance", SUMMARY_NAME)
    functions = definer_function_types(env)
    assert len(functions) == 13
    checked = 0
    for name, types in functions:
        if name in allowed:
            continue
        # Typed NON-NULL dummy arguments: PostgreSQL folds a call of a STRICT
        # function with a constant NULL to NULL at planning time, so a NULL
        # call would never reach the EXECUTE check and would prove nothing
        statement, values = dummy_call(name, types)
        state = sqlstate_of(env.connect_activation, statement, values)
        assert state == INSUFFICIENT_PRIVILEGE, name
        checked += 1
    assert checked == 10


def definer_function_types(env):
    # [(function name, [argument type names])] of every definer function
    env.cursor.execute(
        "SELECT p.proname, ARRAY(SELECT format_type(u.t, NULL) "
        "FROM unnest(p.proargtypes::oid[]) WITH ORDINALITY AS u(t, o) ORDER BY u.o) "
        "FROM pg_proc AS p JOIN pg_namespace AS n ON n.oid = p.pronamespace "
        "WHERE n.nspname = 'carelog_definer' ORDER BY p.proname"
    )
    result = []
    for row in env.cursor.fetchall():
        result.append((row[0], list(row[1])))
    return result


def dummy_call(name, types):
    # A statement and its values with one typed non-NULL dummy per argument.
    # An unknown type fails the test loudly, so a new type is noticed.
    placeholders = []
    values = []
    for type_name in types:
        if type_name == "bytea":
            values.append(b"\x01" * 32)
        elif type_name == "integer" or type_name == "bigint":
            values.append(1)
        elif type_name == "text":
            values.append("x")
        elif type_name == "bytea[]":
            values.append([b"\x01" * 32])
        else:
            pytest.fail("Unknown argument type of a definer function: " + type_name)
        placeholders.append("%s::" + type_name)
    statement = "SELECT carelog_definer." + name + "(" + ", ".join(placeholders) + ")"
    return (statement, tuple(values))


def test_the_verifier_cannot_call_the_activation_functions(setting):
    env = setting.env
    summary = sqlstate_of(env.connect_verifier, SUMMARY_SQL, (generate_token_bytes(),))
    assert summary == INSUFFICIENT_PRIVILEGE
    accept = run_as(env.connect_verifier, FUNCTIONS["accept"], (b"\x00" * 32, 1, b"\x00" * 32))
    assert accept[0] == INSUFFICIENT_PRIVILEGE
    read = run_as(env.connect_verifier, FUNCTIONS["read"], (b"\x00" * 32, 1, b"\x00" * 32))
    assert read[0] == INSUFFICIENT_PRIVILEGE


def generate_token_bytes():
    from carelog.security.tokens import decode_token

    return decode_token(generate_token())


@pytest.mark.parametrize("name", [SUMMARY_NAME, PROCESS_NAME])
def test_no_other_runtime_login_may_execute_the_new_read_functions(setting, name):
    env = setting.env
    statement = SUMMARY_SQL
    own = "activation"
    if name == PROCESS_NAME:
        statement = PROCESS_SQL
        own = "verifier"
    for label, connect in runtime_logins(env):
        if label == own:
            continue
        state = sqlstate_of(connect, statement, (generate_token_bytes(),))
        assert state == INSUFFICIENT_PRIVILEGE, label


# 10. THE WRONG ROLE ON THE APPROVED PATH (SERVICE LEVEL)


# CHANGED (R03D, F-05): the earlier version of this group had one test with
# two wrong logins and a one-of-two-types assertion. The first version
# expected SessionUnavailableError for the "auth" login, but that login is
# refused by the token transport guard (LifecycleUnavailableError, code
# "token_transport") BEFORE the raw token is bound, which is a stronger and
# different outcome. The contract is now pinned exactly for EVERY runtime
# login other than the right one, on the activation connection and on the
# verifier connection, for every service step that sends a raw token:
#
# - a login that passes the guard (activation, verifier) but lacks EXECUTE is
#   refused by the database: exactly one definer statement reached that
#   connection, it failed with SQLSTATE 42501, and the service answers with
#   exactly SessionUnavailableError (code "database");
# - every other login is refused by the guard: exactly LifecycleUnavailableError
#   (code "token_transport") and NO statement that names a definer function
#   was sent on that connection (the raw token never left the process);
# - in both cases: one connection was opened for the refused step (no retry),
#   nothing was committed, no table and no lock counter changed, the message
#   holds no table, function, role or SQL text, and the right path still works
#   afterwards with the same token.

GUARD_ACCEPTS = ("activation", "verifier")
GUARD_CODE = "token_transport"
LOGIN_LABELS = (
    "activation",
    "verifier",
    "auth",
    "auth_state",
    "mfa",
    "rate_limit",
    "recovery",
    "credential",
    "app",
)

# step: (the connection that the wrong login replaces, the number of right
# connections that the step opens on that side before the wrong one)
STEP_PLANS = {
    "inspect": ("activation", 0),
    "redeem_read": ("activation", 0),
    "accept": ("activation", 0),
    "replay": ("activation", 0),
    "redeem_call": ("verifier", 0),
    "begin_read": ("verifier", 0),
    "begin_start": ("verifier", 1),
    "complete_read_process": ("verifier", 0),
    "complete_read_authenticator": ("verifier", 1),
    "complete_final": ("verifier", 2),
}

# With a wrong login on the verifier side, the right activation login is
# still used by the steps that run before the verifier call. Only the
# redemption has such a step: its pre-read (read_invitation_summary) on one
# activation connection. Every other verifier step opens none.
GOOD_ACTIVATION_CONNECTIONS = {
    "redeem_call": 1,
}

FORBIDDEN_WORDS = (
    "carelog_",
    "select",
    "insert",
    "update",
    "delete",
    "execute",
    "denied",
    "permission",
    "privilege",
    "psycopg",
    "postgres",
    "sqlstate",
    "42501",
    "traceback",
)


class Wiretap:
    # Watches the connections that a test registers. It sees every statement
    # of a watched connection that names a definer function (the raw token is
    # a bind parameter of such a statement) together with its SQLSTATE (None
    # when it ran), and every commit. It patches psycopg.Cursor.execute and
    # psycopg.Connection.commit on the class for the time of the test, so the
    # type of the cursor stays exactly psycopg.Cursor (the transport guard
    # demands that), and it never changes what the statement does.
    def __init__(self, monkeypatch):
        self.connections = []
        self.statements = []
        self.commits = 0
        original_execute = psycopg.Cursor.execute
        original_commit = psycopg.Connection.commit
        tap = self

        def recording_execute(cursor, query, params=None, **keywords):
            text = str(query)
            sqlstate = None
            failure = None
            result = None
            try:
                result = original_execute(cursor, query, params, **keywords)
            except psycopg.Error as error:
                sqlstate = error.sqlstate
                failure = error
            if tap.is_watched(cursor.connection):
                if "carelog_definer." in text:
                    tap.statements.append((cursor.connection, sqlstate))
            if failure is not None:
                raise failure
            return result

        def counting_commit(connection):
            if tap.is_watched(connection):
                tap.commits = tap.commits + 1
            return original_commit(connection)

        monkeypatch.setattr(psycopg.Cursor, "execute", recording_execute)
        monkeypatch.setattr(psycopg.Connection, "commit", counting_commit)

    def watch(self, connection):
        self.connections.append(connection)

    def is_watched(self, connection):
        for known in self.connections:
            if known is connection:
                return True
        return False

    def sqlstates_of(self, connections):
        # The SQLSTATE (None: it ran) of every definer statement that was sent
        # on one of the given connections, in order
        found = []
        for connection, sqlstate in self.statements:
            for wanted in connections:
                if wanted is connection:
                    found.append(sqlstate)
        return found


class ObservedFactory:
    # A connection factory of a login. It counts the connections that it
    # opened, keeps them, and registers each one with the wiretap.
    def __init__(self, connect, tap):
        self.connect = connect
        self.tap = tap
        self.opened = 0
        self.connections = []

    def __call__(self):
        connection = self.connect()
        self.opened = self.opened + 1
        self.connections.append(connection)
        self.tap.watch(connection)
        return connection


class SwitchingFactory:
    # The first good_count connections come from the right factory, every
    # later one from the wrong factory (a step that opens more than one
    # connection on this side)
    def __init__(self, good, bad, good_count):
        self.good = good
        self.bad = bad
        self.good_count = good_count
        self.calls = 0

    def __call__(self):
        self.calls = self.calls + 1
        if self.calls <= self.good_count:
            return self.good()
        return self.bad()


def connect_of(env, label):
    for name, connect in runtime_logins(env):
        if name == label:
            return connect
    pytest.fail("Unknown login: " + label)


def new_limiter():
    return make_limiter(FakeStore(), policy_value=DEVELOPMENT_LIFECYCLE_TOKEN_POLICY)


class StepState:
    # What one case needs: the tokens, the context and the ids of a step
    def __init__(self):
        self.token = None
        self.session_token = None
        self.context = None
        self.process_text = None
        self.authenticator_id = None
        self.code = None


def prepare_step(setting, step):
    env = setting.env
    state = StepState()
    email = "wrong." + step.replace("_", ".") + ".sec27@example.com"

    if step == "inspect" or step == "redeem_read" or step == "redeem_call":
        state.token = invite_by_owner(setting, email)
    elif step == "accept" or step == "replay":
        state.token = invite_by_owner(setting, email)
        state.session_token = generate_token()
        state.context = acceptance_context(env, email, state.session_token)
        if step == "replay":
            first = account_activation.accept_invitation(
                state.context,
                state.token,
                make_source(),
                new_limiter(),
                env.connect_activation,
                acknowledgements=acknowledgements(),
                session_token=state.session_token,
            )
            assert first.reason == account_activation.REASON_ACCEPTED
    elif step == "begin_read" or step == "begin_start":
        act = redeem_invited(setting, email)
        state.process_text = act.process_text
    else:
        process_text, authenticator_id, code = started_activation(setting, email)
        state.process_text = process_text
        state.authenticator_id = authenticator_id
        state.code = code
    return state


def call_step(setting, step, state, activation_factory, verifier_factory):
    # The public service function of the step, with the given connections
    env = setting.env
    runtime = env.runtime
    if step == "inspect":
        return account_activation.inspect_invitation(
            state.token, make_source(), new_limiter(), activation_factory
        )
    if step == "redeem_read" or step == "redeem_call":
        return account_activation.redeem_invitation(
            state.token,
            SERVICE_DISPLAY_NAME,
            SERVICE_PASSWORD,
            make_source(),
            new_limiter(),
            activation_factory,
            DEFAULT_BLOCKLIST,
            acknowledgements=acknowledgements(),
            verifier_connect=verifier_factory,
        )
    if step == "accept" or step == "replay":
        return account_activation.accept_invitation(
            state.context,
            state.token,
            make_source(),
            new_limiter(),
            activation_factory,
            acknowledgements=acknowledgements(),
            session_token=state.session_token,
        )
    if step == "begin_read" or step == "begin_start":
        return account_activation.begin_activation_enrollment(
            state.process_text,
            env.auth,
            activation_factory,
            env.mfa,
            env.provider,
            SCOPE_ID,
            runtime.session_policy,
            env.clock,
            verifier_connect=verifier_factory,
            token_limiter=new_limiter(),
            source=make_source(),
        )
    return account_activation.complete_activation(
        state.process_text,
        state.authenticator_id,
        state.code,
        make_source(),
        runtime.mfa_limiter,
        activation_factory,
        env.mfa,
        env.provider,
        SCOPE_ID,
        runtime.recovery_digester,
        runtime.session_policy,
        clock=env.clock,
        verifier_connect=verifier_factory,
        token_limiter=new_limiter(),
    )


def assert_step_succeeded(setting, step, result):
    # The right path: what the step answers with the right logins
    if step == "inspect":
        assert result is not None
        assert result.organization_name == "Lifecycle organization"
    elif step == "redeem_read" or step == "redeem_call":
        assert result.reason == account_activation.REASON_REDEEMED
    elif step == "accept":
        assert result.reason == account_activation.REASON_ACCEPTED
        assert result.organization_id == setting.org
        assert result.replayed is False
    elif step == "replay":
        assert result.reason == account_activation.REASON_ACCEPTED
        assert result.organization_id == setting.org
        assert result.replayed is True
    elif step == "begin_read" or step == "begin_start":
        assert result.reason == account_activation.REASON_STARTED
    else:
        assert result.reason == account_activation.REASON_ACTIVATED


def lock_counters_of(env):
    # The lock counters of the flows: the platform guard, the organization
    # rows and the account fences
    return (
        scalar(env, "SELECT guard_version FROM platform_guard WHERE id = 1"),
        scalar(env, "SELECT COALESCE(SUM(security_version), 0) FROM organizations"),
        scalar(env, "SELECT COALESCE(SUM(fence_version), 0) FROM account_fences"),
    )


def forbidden_words_of(role_names, function_names, table_names):
    # The fixed words (FORBIDDEN_WORDS, group 10) plus the names of the
    # roles, definer functions and tables of the database under test
    words = list(FORBIDDEN_WORDS)
    for name in role_names:
        words.append(name)
    for name in function_names:
        words.append(name)
    for name in table_names:
        words.append(name)
    return words


def forbidden_texts(env, definer_role):
    # Everything that a message to a client must never name
    role_names = [
        env.activation_role,
        env.verifier_role,
        env.auth_role,
        env.rate_role,
        definer_role,
    ]
    function_names = []
    for name, types in definer_function_types(env):
        function_names.append(name)
    return forbidden_words_of(role_names, function_names, public_tables(env))


def assert_no_detail(error, words):
    # No table, function, role or SQL text in the message, its representation
    # or its arguments, and no driver error in the chain of the exception
    texts = [str(error).lower(), repr(error).lower(), str(error.args).lower()]
    for text in texts:
        for word in words:
            assert word.lower() not in text, "The message names a detail"

    pending = [error.__cause__, error.__context__]
    visited = 0
    while len(pending) > 0:
        link = pending.pop()
        if link is None:
            continue
        visited = visited + 1
        assert visited < 20
        assert not isinstance(link, psycopg.Error)
        assert not isinstance(link, AuthStatementError)
        pending.append(link.__cause__)
        pending.append(link.__context__)


# DB-free control of assert_no_detail and of its word list (R03D test review,
# T1): the check must fail for a real detail and must pass for the two real
# generic exceptions of the wrong-login cases.

CONTROL_ROLE_NAMES = ("login_activation_abc123", "login_verifier_abc123")
CONTROL_FUNCTION_NAMES = ("read_invitation_summary", "read_activation_process")
CONTROL_TABLE_NAMES = ("users", "sessions", "invitations", "account_activations")


def control_words():
    return forbidden_words_of(CONTROL_ROLE_NAMES, CONTROL_FUNCTION_NAMES, CONTROL_TABLE_NAMES)


def test_the_forbidden_words_hold_the_intended_words_and_not_the_sql_keywords():
    words = control_words()
    assert FORBIDDEN_WORDS[0] == "carelog_"
    for word in FORBIDDEN_WORDS:
        assert word in words
    for word in (
        "carelog_", "select", "denied", "permission", "privilege", "psycopg",
        "postgres", "sqlstate", "42501", "traceback",
    ):
        assert word in words, word
    # The words of the static body scan are a different constant
    for word in words:
        assert word.upper() not in ("LOCK", "MERGE", "TRUNCATE", "ALTER"), word
    assert "LOCK" in FORBIDDEN_SQL_WORDS
    # The names of the database under test are part of the list
    for name in CONTROL_ROLE_NAMES + CONTROL_FUNCTION_NAMES + CONTROL_TABLE_NAMES:
        assert name in words, name


@pytest.mark.parametrize(
    "message",
    [
        "failure in table invitations",
        "failure in account_activations",
        "failure in read_activation_process",
        "failure of carelog_definer.read_invitation_summary",
        "failure for login_activation_abc123",
        "failure 42501",
        "permission denied for table x",
        "select token_digest failed",
    ],
)
def test_assert_no_detail_fails_for_a_message_that_names_a_detail(message):
    with pytest.raises(AssertionError):
        assert_no_detail(Exception(message), control_words())


def test_assert_no_detail_fails_for_a_driver_error_in_the_chain():
    caused = SessionUnavailableError(UNAVAILABLE_DATABASE)
    caused.__cause__ = psycopg.Error("synthetic driver error")
    with pytest.raises(AssertionError):
        assert_no_detail(caused, control_words())
    contexted = SessionUnavailableError(UNAVAILABLE_DATABASE)
    contexted.__context__ = AuthStatementError("42501")
    with pytest.raises(AssertionError):
        assert_no_detail(contexted, control_words())


def test_assert_no_detail_passes_for_the_two_real_generic_exceptions():
    words = control_words()
    assert_no_detail(SessionUnavailableError(UNAVAILABLE_DATABASE), words)
    assert_no_detail(LifecycleUnavailableError(GUARD_CODE), words)


def wrong_login_cases():
    cases = []
    for step in sorted(STEP_PLANS.keys()):
        right = STEP_PLANS[step][0]
        for label in LOGIN_LABELS:
            if label == right:
                continue
            cases.append(step + ":" + label)
    return cases


def test_only_the_activation_and_the_verifier_login_pass_the_transport_guard(setting):
    # The premise of the matrix below, checked on a fresh connection per login
    # (the guard only reads the session settings, it sends no token)
    env = setting.env
    accepted = []
    for label, connect in runtime_logins(env):
        connection = connect()
        try:
            cursor = connection.cursor()
            try:
                require_safe_token_transport(cursor)
                accepted.append(label)
            except LifecycleUnavailableError:
                pass
        finally:
            connection.close()
    assert accepted == list(GUARD_ACCEPTS)


@pytest.mark.parametrize("case", wrong_login_cases())
def test_a_wrong_login_gets_a_generic_refusal_sends_no_token_where_the_guard_refuses_and_changes_nothing(
    setting, runtime_roles, monkeypatch, case
):
    env = setting.env
    owner, create_role = runtime_roles
    step, separator, wrong_label = case.partition(":")
    side, good_count = STEP_PLANS[step]
    tap = Wiretap(monkeypatch)
    state = prepare_step(setting, step)
    words = forbidden_texts(env, create_role.definer_roles[0])

    wrong = ObservedFactory(connect_of(env, wrong_label), tap)
    good_activation = ObservedFactory(env.connect_activation, tap)
    good_verifier = ObservedFactory(env.connect_verifier, tap)
    activation_factory = good_activation
    verifier_factory = good_verifier
    if side == "activation":
        activation_factory = wrong
    else:
        verifier_factory = SwitchingFactory(good_verifier, wrong, good_count)
    good_activation_opened = good_activation.opened
    snapshot_before = database_snapshot(env.cursor)
    counters_before = lock_counters_of(env)
    commits_before = tap.commits

    with pytest.raises(SessionUnavailableError) as raised:
        call_step(setting, step, state, activation_factory, verifier_factory)

    error = raised.value
    sqlstates = tap.sqlstates_of(wrong.connections)
    if wrong_label in GUARD_ACCEPTS:
        # The login may open a connection and bind the token, but it has no
        # EXECUTE: exactly one definer statement, refused with 42501
        assert type(error) is SessionUnavailableError
        assert error.code == UNAVAILABLE_DATABASE
        assert sqlstates == [INSUFFICIENT_PRIVILEGE]
    else:
        # The guard refuses before the raw token is bound: no definer
        # statement was sent on that connection at all
        assert type(error) is LifecycleUnavailableError
        assert error.code == GUARD_CODE
        assert sqlstates == []
    # No retry: one connection was opened for the refused step
    assert wrong.opened == 1
    if side == "verifier":
        # The right activation login opened exactly the connections of the
        # steps before the verifier call, and each of them sent one definer
        # read that ran (the non-authoritative pre-read)
        expected_reads = GOOD_ACTIVATION_CONNECTIONS.get(step, 0)
        assert good_activation.opened == good_activation_opened + expected_reads
        assert tap.sqlstates_of(good_activation.connections) == [None] * expected_reads
    # Nothing was committed, nothing changed, no lock counter moved
    assert tap.commits == commits_before
    assert changed_tables(snapshot_before, database_snapshot(env.cursor)) == []
    assert lock_counters_of(env) == counters_before
    assert_no_detail(error, words)

    # The right path still works with the same token
    result = call_step(setting, step, state, env.connect_activation, env.connect_verifier)
    assert_step_succeeded(setting, step, result)


# The same wrong logins at the HTTP level. The runtime is reconfigured, so the
# endpoints use the wrong login as the activation connection, or separately as
# the verifier connection.

HTTP_ENDPOINTS = {
    "activation": ("inspect", "redeem", "accept"),
    "verifier": ("redeem", "start", "complete"),
}


class HttpFlow:
    # One lifecycle request and what a success of it looks like
    def __init__(self, endpoint, send, secrets):
        self.endpoint = endpoint
        self.send = send
        self.secrets = secrets
        self.expected_organization = None

    def assert_success(self, response):
        assert response.status_code == 200
        body = response.json()
        if self.endpoint == "inspect":
            assert sorted(body.keys()) == INSPECT_KEYS
        elif self.endpoint == "redeem":
            assert body == {"status": "activation_started"}
        elif self.endpoint == "accept":
            assert body == {"organization_id": self.expected_organization}
        elif self.endpoint == "start":
            assert "authenticator_id" in body
        else:
            assert len(body["recovery_codes"]) == RECOVERY_CODE_COUNT


class PostRequest:
    def __init__(self, browser, path, body):
        self.browser = browser
        self.path = path
        self.body = body

    def __call__(self):
        return self.browser.post(self.path, self.body)


def build_http_flow(setting, endpoint):
    env = setting.env
    email = "http.wrong." + endpoint + ".sec27@example.com"
    if endpoint == "inspect":
        token = invite_by_owner(setting, email)
        send = PostRequest(Browser(), INSPECT_PATH, inspect_body(token))
        return HttpFlow(endpoint, send, (token,))
    if endpoint == "redeem":
        token = invite_by_owner(setting, email)
        send = PostRequest(Browser(), REDEEM_PATH, redeem_body(token))
        return HttpFlow(endpoint, send, (token, NEW_PASSWORD))
    if endpoint == "accept":
        account = seed_account(env, email)
        token = invite_by_owner(setting, email)
        browser = sign_in(env, account)
        send = PostRequest(browser, ACCEPT_PATH, accept_body(token))
        flow = HttpFlow(endpoint, send, (token, browser.session_token))
        flow.expected_organization = setting.org
        return flow
    token = invite_by_owner(setting, email)
    visitor = Browser()
    redeemed = visitor.post(REDEEM_PATH, redeem_body(token))
    assert redeemed.status_code == 200
    if endpoint == "start":
        send = PostRequest(visitor, ACTIVATION_START_PATH, None)
        return HttpFlow(endpoint, send, (token, visitor.cookies[ACTIVATION_COOKIE_NAME]))
    started = visitor.post(ACTIVATION_START_PATH)
    assert started.status_code == 200
    enrollment = started.json()
    body = {
        "authenticator_id": enrollment["authenticator_id"],
        "code": code_at(seed_of(enrollment), env.clock),
    }
    send = PostRequest(visitor, ACTIVATION_COMPLETE_PATH, body)
    return HttpFlow(endpoint, send, (token, visitor.cookies[ACTIVATION_COOKIE_NAME]))


def http_wrong_login_cases():
    cases = []
    for placement in ("activation", "verifier"):
        for endpoint in HTTP_ENDPOINTS[placement]:
            for label in ("auth", "verifier", "activation"):
                if label == placement:
                    continue
                cases.append(placement + ":" + endpoint + ":" + label)
    return cases


@pytest.mark.parametrize("case", http_wrong_login_cases())
def test_a_wrong_login_in_the_runtime_gives_the_generic_503_and_the_same_token_works_after_the_restore(
    setting, monkeypatch, case
):
    env = setting.env
    placement, endpoint, wrong_label = case.split(":")
    tap = Wiretap(monkeypatch)
    flow = build_http_flow(setting, endpoint)
    original_runtime = env.runtime
    wrong = ObservedFactory(connect_of(env, wrong_label), tap)
    snapshot_before = database_snapshot(env.cursor)
    counters_before = lock_counters_of(env)

    if placement == "activation":
        env.reconfigure(activation_connect=wrong)
    else:
        env.reconfigure(activation_verifier_connect=wrong)
    try:
        response = flow.send()
    finally:
        env.install(original_runtime)

    # The generic body, no cookie, nothing internal, no secret of the request
    assert_generic_unavailable(response, flow.secrets)
    assert wrong.opened == 1
    sqlstates = tap.sqlstates_of(wrong.connections)
    if wrong_label in GUARD_ACCEPTS:
        assert sqlstates == [INSUFFICIENT_PRIVILEGE]
    else:
        assert sqlstates == []
    assert tap.commits == 0
    assert changed_tables(snapshot_before, database_snapshot(env.cursor)) == []
    assert lock_counters_of(env) == counters_before

    # After the configuration is restored the same token goes through
    flow.assert_success(flow.send())


def redeem_with(env, token_text, activation_connect, verifier_connect):
    limiter = make_limiter(FakeStore(), policy_value=DEVELOPMENT_LIFECYCLE_TOKEN_POLICY)
    return account_activation.redeem_invitation(
        token_text,
        SERVICE_DISPLAY_NAME,
        SERVICE_PASSWORD,
        make_source(),
        limiter,
        activation_connect,
        DEFAULT_BLOCKLIST,
        acknowledgements=acknowledgements(),
        verifier_connect=verifier_connect,
    )


def test_a_redemption_whose_verifier_connection_logs_in_as_the_activation_role_is_refused(setting):
    # A DIFFERENT factory object, so the wiring check passes, but it logs in as
    # the activation role: the pre-read is allowed, the redemption call is
    # refused by the database (42501), the answer is the generic 503, and
    # nothing is written.
    env = setting.env
    token = invite_by_owner(setting, "wrong.redeem.sec27@example.com")
    before = state_of(env)
    users = env.count("users")

    def activation_login_again():
        return env.connect_activation()

    with pytest.raises(SessionUnavailableError) as raised:
        redeem_with(env, token, env.connect_activation, activation_login_again)

    assert type(raised.value) is SessionUnavailableError
    assert raised.value.code == UNAVAILABLE_DATABASE
    assert state_of(env) == before
    assert env.count("users") == users


def test_a_redemption_with_the_identical_object_for_both_connections_is_a_wiring_error(setting):
    env = setting.env
    token = invite_by_owner(setting, "same.object.sec27@example.com")
    before = state_of(env)
    factory = CountingFactory(env.connect_activation)

    with pytest.raises(LifecycleUnavailableError) as raised:
        redeem_with(env, token, factory, factory)

    assert raised.value.code == "wiring"
    assert factory.connections == 0
    assert state_of(env) == before


def test_the_process_reads_with_a_verifier_connection_of_the_activation_role_are_refused(setting):
    # begin_activation_enrollment and complete_activation read the process on
    # the verifier connection. A factory that logs in as the activation role
    # is refused by the database (42501): the generic 503, nothing written.
    env = setting.env
    act = redeem_invited(setting, "wrong.process.sec27@example.com")
    before = state_of(env)

    def activation_login_again():
        return env.connect_activation()

    with pytest.raises(SessionUnavailableError) as started:
        account_activation.begin_activation_enrollment(
            act.process_text,
            env.auth,
            env.connect_activation,
            env.mfa,
            env.provider,
            SCOPE_ID,
            env.runtime.session_policy,
            env.clock,
            verifier_connect=activation_login_again,
            token_limiter=new_limiter(),
            source=make_source(),
        )
    assert started.value.code == UNAVAILABLE_DATABASE

    with pytest.raises(SessionUnavailableError) as completed:
        account_activation.complete_activation(
            act.process_text,
            1,
            "123456",
            make_source(),
            env.runtime.mfa_limiter,
            env.connect_activation,
            env.mfa,
            env.provider,
            SCOPE_ID,
            env.runtime.recovery_digester,
            env.runtime.session_policy,
            clock=env.clock,
            verifier_connect=activation_login_again,
            token_limiter=new_limiter(),
        )
    assert completed.value.code == UNAVAILABLE_DATABASE
    assert state_of(env) == before


# 11. VALIDATOR MISCONFIGURATION


EXCESS = "Runtime account has excessive privilege"
# case: (grant statement, restore statement, plain substring of the message)
STATEMENT_CASES = {
    "consumptions_table": (
        "GRANT SELECT ON invitation_consumptions TO {activation}",
        "REVOKE SELECT ON invitation_consumptions FROM {activation}",
        EXCESS,
    ),
    "consumptions_column": (
        "GRANT SELECT (user_id) ON invitation_consumptions TO {activation}",
        "REVOKE SELECT (user_id) ON invitation_consumptions FROM {activation}",
        EXCESS,
    ),
    "memberships_table": (
        "GRANT SELECT ON organization_memberships TO {activation}",
        "REVOKE SELECT ON organization_memberships FROM {activation}",
        EXCESS,
    ),
    "digest_column": (
        "GRANT SELECT (token_digest) ON invitations TO {activation}",
        "REVOKE SELECT (token_digest) ON invitations FROM {activation}",
        EXCESS,
    ),
    "activations_table": (
        "GRANT SELECT ON account_activations TO {activation}",
        "REVOKE SELECT ON account_activations FROM {activation}",
        EXCESS,
    ),
    "write_insert": (
        "GRANT INSERT ON invitation_revocations TO {activation}",
        "REVOKE INSERT ON invitation_revocations FROM {activation}",
        EXCESS,
    ),
    "write_update": (
        "GRANT UPDATE (reason) ON invitation_revocations TO {activation}",
        "REVOKE UPDATE (reason) ON invitation_revocations FROM {activation}",
        EXCESS,
    ),
    "write_delete": (
        "GRANT DELETE ON invitation_revocations TO {activation}",
        "REVOKE DELETE ON invitation_revocations FROM {activation}",
        EXCESS,
    ),
    "sequence_usage": (
        "GRANT USAGE ON SEQUENCE invitation_revocations_id_seq TO {activation}",
        "REVOKE USAGE ON SEQUENCE invitation_revocations_id_seq FROM {activation}",
        "Runtime account has privileges on sequence",
    ),
    "verifier_table": (
        "GRANT SELECT ON invitations TO {verifier}",
        "REVOKE SELECT ON invitations FROM {verifier}",
        EXCESS,
    ),
    "activation_process_read": (
        "GRANT EXECUTE ON FUNCTION carelog_definer.read_activation_process(bytea) TO {activation}",
        "REVOKE EXECUTE ON FUNCTION carelog_definer.read_activation_process(bytea) FROM {activation}",
        "has excessive privilege: EXECUTE on",
    ),
    "verifier_summary_read": (
        "GRANT EXECUTE ON FUNCTION carelog_definer.read_invitation_summary(bytea) TO {verifier}",
        "REVOKE EXECUTE ON FUNCTION carelog_definer.read_invitation_summary(bytea) FROM {verifier}",
        "has excessive privilege: EXECUTE on",
    ),
}


def format_statement(candidate, template):
    return sql.SQL(template).format(
        activation=sql.Identifier(candidate.activation_role),
        verifier=sql.Identifier(candidate.verifier_role),
    )


@pytest.mark.parametrize("case", sorted(STATEMENT_CASES.keys()))
def test_a_misconfigured_login_is_refused_by_validate_and_accepted_again_after_the_restore(
    candidate, case
):
    grant, restore, message = STATEMENT_CASES[case]
    candidate.validate()
    candidate.cursor.execute(format_statement(candidate, grant))
    with pytest.raises(RuntimeError, match=message):
        candidate.validate()
    candidate.cursor.execute(format_statement(candidate, restore))
    candidate.validate()


# THE OLD MATRIX GIVEN BACK TO THE ACTIVATION LOGIN (F-R04 requirement)
#
# CHANGED (R03D, F-05): the earlier single test regranted everything with the
# project's grant helper and expected the FUNCTION message ("has excessive
# privilege: EXECUTE on"). The validator really fires the TABLE check first
# ("Runtime account has excessive privilege: SELECT on <table>.<column>"), so
# that one test hid whether each half is refused on its own. The state is now
# attacked in three separate kinds, each with: validate() green before,
# refused during with a plain substring of the real message, green again
# after an exact restore, and REAL statements on a real login connection that
# prove the effect (so the grant is not a metadata-only illusion):
#
# - TABLES ONLY: the v024 matrix granted column by column, function
#   grants untouched (the whole matrix, and each table alone);
# - FUNCTIONS ONLY: one EXECUTE grant added or removed, the table privileges
#   stay empty;
# - BOTH TOGETHER by the project's own helper, then only the tables revoked
#   (validate still refuses, now with the function message), then the
#   functions restored exactly.

TABLE_MESSAGE = "Runtime account has excessive privilege: SELECT on"
EXTRA_EXECUTE_MESSAGE = "has excessive privilege: EXECUTE on"
MISSING_EXECUTE_MESSAGE = "is missing privilege: EXECUTE on"


class LiveCandidate(CandidateEnv):
    # The candidate environment plus the connection factories of its two
    # logins, so a test can run real statements as the login
    def __init__(
        self, cursor, owner, activation_role, verifier_role, definer_role,
        connect_activation, connect_verifier,
    ):
        CandidateEnv.__init__(self, cursor, owner, activation_role, verifier_role, definer_role)
        self.connect_activation = connect_activation
        self.connect_verifier = connect_verifier

    def role_of(self, login):
        if login == "verifier":
            return self.verifier_role
        return self.activation_role

    def connect_of(self, login):
        if login == "verifier":
            return self.connect_verifier
        return self.connect_activation


@pytest.fixture
def live(migrated_cursor, runtime_roles):
    owner, create_role = runtime_roles
    activation_role, connect_activation = create_role("activation")
    verifier_role, connect_verifier = create_role.create_activation_verifier(activation_role)
    return LiveCandidate(
        migrated_cursor, owner, activation_role, verifier_role, create_role.definer_roles[0],
        connect_activation, connect_verifier,
    )


def activation_matrix_tables():
    return sorted(LEGACY_ACTIVATION_PRIVILEGES.keys())


def grant_registered_matrix(live_lab, only_table=None):
    # The v024 table matrix of the activation capability, granted to the
    # activation login column by column with explicit GRANT statements (not
    # with grant_runtime_permissions, which would also touch the functions).
    # Returns the (table, column) pairs that were granted.
    matrix = LEGACY_ACTIVATION_PRIVILEGES
    granted = []
    for table in sorted(matrix.keys()):
        if only_table is not None:
            if table != only_table:
                continue
        for privilege in sorted(matrix[table].keys()):
            assert privilege == "SELECT", table + " " + privilege
            for column in matrix[table][privilege]:
                live_lab.cursor.execute(
                    sql.SQL("GRANT {} ({}) ON public.{} TO {}").format(
                        sql.SQL(privilege),
                        sql.Identifier(column),
                        sql.Identifier(table),
                        sql.Identifier(live_lab.activation_role),
                    )
                )
                granted.append((table, column))
    return granted


def revoke_registered_matrix(live_lab, only_table=None):
    # REVOKE ALL ON TABLE also removes the column privileges of the table
    matrix = LEGACY_ACTIVATION_PRIVILEGES
    for table in sorted(matrix.keys()):
        if only_table is not None:
            if table != only_table:
                continue
        live_lab.cursor.execute(
            sql.SQL("REVOKE ALL ON TABLE public.{} FROM {}").format(
                sql.Identifier(table), sql.Identifier(live_lab.activation_role)
            )
        )


def read_state_of(live_lab, table, column):
    # One real SELECT of one column as the activation login (None: it ran)
    return sqlstate_of(
        live_lab.connect_activation,
        sql.SQL("SELECT {} FROM {} LIMIT 1").format(sql.Identifier(column), sql.Identifier(table)),
    )


def execute_matrix_of(live_lab):
    # {function name: (activation may execute, verifier may execute)} of the
    # definer functions, from the catalog
    live_lab.cursor.execute(
        "SELECT p.proname, has_function_privilege(%s, p.oid, 'EXECUTE'), "
        "has_function_privilege(%s, p.oid, 'EXECUTE') "
        "FROM pg_proc AS p JOIN pg_namespace AS n ON n.oid = p.pronamespace "
        "WHERE n.nspname = 'carelog_definer' ORDER BY p.proname",
        (live_lab.activation_role, live_lab.verifier_role),
    )
    matrix = {}
    for row in live_lab.cursor.fetchall():
        matrix[row[0]] = (row[1], row[2])
    return matrix


def expected_execute_matrix():
    matrix = {}
    for name in EXPECTED_MATRIX:
        matrix[name] = (EXPECTED_MATRIX[name]["activation"], EXPECTED_MATRIX[name]["verifier"])
    return matrix


def assert_table_grants_refused_and_effective(live_lab, only_table):
    # The common body of the two TABLES ONLY kinds
    live_lab.validate()
    assert_no_privilege_on_any_table(live_lab, live_lab.activation_role)
    functions_before = execute_matrix_of(live_lab)
    assert functions_before == expected_execute_matrix()

    granted = grant_registered_matrix(live_lab, only_table)
    assert len(granted) > 0
    try:
        message = TABLE_MESSAGE
        if only_table is not None:
            message = TABLE_MESSAGE + " " + only_table
        with pytest.raises(RuntimeError, match=message):
            live_lab.validate()

        # Non-vacuous: every granted column is really readable by the login
        for table, column in granted:
            assert read_state_of(live_lab, table, column) is None, table + "." + column
        # The function grants are untouched: the three candidate functions
        # are still executable and the whole EXECUTE matrix is unchanged
        assert execute_matrix_of(live_lab) == functions_before
    finally:
        revoke_registered_matrix(live_lab, only_table)

    live_lab.validate()
    for table, column in granted:
        assert read_state_of(live_lab, table, column) == INSUFFICIENT_PRIVILEGE, table + "." + column
    assert_no_privilege_on_any_table(live_lab, live_lab.activation_role)
    assert execute_matrix_of(live_lab) == functions_before


def test_the_registered_table_matrix_given_back_column_by_column_is_refused(live):
    assert_table_grants_refused_and_effective(live, None)


@pytest.mark.parametrize("table", activation_matrix_tables())
def test_one_table_of_the_registered_matrix_given_back_column_by_column_is_refused(live, table):
    assert_table_grants_refused_and_effective(live, table)


def function_cases():
    # case: (login, "extra" or "removed", function (name, argument types))
    cases = {}
    legacy = (
        activation_verifier_candidate.LEGACY_ACCEPTANCE,
        activation_verifier_candidate.LEGACY_COMPLETION,
    )
    for function in legacy:
        cases["activation_extra_" + function[0]] = ("activation", "extra", function)
        cases["verifier_extra_" + function[0]] = ("verifier", "extra", function)
    for function in activation_verifier_candidate.VERIFIER_FUNCTIONS:
        cases["activation_extra_" + function[0]] = ("activation", "extra", function)
        cases["verifier_removed_" + function[0]] = ("verifier", "removed", function)
    for function in activation_verifier_candidate.ACTIVATION_FUNCTIONS:
        cases["verifier_extra_" + function[0]] = ("verifier", "extra", function)
        cases["activation_removed_" + function[0]] = ("activation", "removed", function)
    return cases


FUNCTION_CASES = function_cases()


@pytest.mark.parametrize("case", sorted(FUNCTION_CASES.keys()))
def test_one_function_grant_alone_is_refused_by_validate_and_really_changes_the_call(live, case):
    login, kind, function = FUNCTION_CASES[case]
    role = live.role_of(login)
    connect = live.connect_of(login)
    name, argument_types = function
    signature = postgres_permissions.get_function_signature(name, argument_types)
    types_of = {}
    for function_name, types in definer_function_types(live):
        types_of[function_name] = types
    statement, values = dummy_call(name, types_of[name])
    table_read = "SELECT count(*) FROM invitations"

    live.validate()
    assert_no_privilege_on_any_table(live, role)
    matrix_before = execute_matrix_of(live)
    # The starting call: an extra function is refused by the database, a
    # function that is to be removed still runs (typed non-NULL dummy
    # arguments, so the call really reaches the EXECUTE check)
    starting_state = sqlstate_of(connect, statement, values)
    if kind == "extra":
        assert starting_state == INSUFFICIENT_PRIVILEGE
        change = sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}")
        restore = sql.SQL("REVOKE EXECUTE ON FUNCTION {} FROM {}")
        message = EXTRA_EXECUTE_MESSAGE
        expected_execute = True
    else:
        assert starting_state != INSUFFICIENT_PRIVILEGE
        change = sql.SQL("REVOKE EXECUTE ON FUNCTION {} FROM {}")
        restore = sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}")
        message = MISSING_EXECUTE_MESSAGE + " " + name
        expected_execute = False

    live.cursor.execute(change.format(signature, sql.Identifier(role)))
    try:
        with pytest.raises(RuntimeError, match=message):
            live.validate()
        # The table privileges stay empty, from the catalog and by a real read
        assert_no_privilege_on_any_table(live, role)
        assert sqlstate_of(connect, table_read) == INSUFFICIENT_PRIVILEGE
        # The real call follows the grant
        during_state = sqlstate_of(connect, statement, values)
        if kind == "extra":
            assert during_state != INSUFFICIENT_PRIVILEGE
        else:
            assert during_state == INSUFFICIENT_PRIVILEGE
        function_row = execute_matrix_of(live)[name]
        position = 0
        if login == "verifier":
            position = 1
        assert function_row[position] is expected_execute
    finally:
        live.cursor.execute(restore.format(signature, sql.Identifier(role)))

    live.validate()
    assert execute_matrix_of(live) == matrix_before
    assert sqlstate_of(connect, statement, values) == starting_state


def test_rerunning_the_registered_grant_helper_keeps_f03_and_f05_closed(live):
    # F1 closed by v025: install.sh re-runs grant_runtime_permissions for every
    # capability. The registered matrix of "activation" holds no table and no
    # legacy function, so a re-run leaves the login exactly as validate()
    # requires: no table read, no legacy call, exactly the three functions.
    live.validate()
    postgres_permissions.grant_runtime_permissions(
        live.cursor, live.activation_role, live.owner, "activation"
    )
    live.validate()
    assert sqlstate_of(live.connect_activation, "SELECT count(*) FROM invitations") == (
        INSUFFICIENT_PRIVILEGE
    )
    matrix = execute_matrix_of(live)
    assert matrix["accept_invitation"][0] is False
    assert matrix["accept_documented_invitation"][0] is True
    assert matrix == expected_execute_matrix()
    assert_no_privilege_on_any_table(live, live.activation_role)


def test_the_helper_that_regrants_the_v024_permissions_is_refused_in_both_halves(live):
    # The v024 matrix (tests/legacy_activation_matrix.py) given back by the
    # project's own grant helper re-opens F-05 and F-03: the table privileges
    # AND EXECUTE on the legacy functions. It also revokes every other
    # function privilege of the login first, which removes the three EXECUTE
    # grants of v025. validate() must refuse this state. The first check that
    # fires is the TABLE check, and the function half is refused on its own
    # as well (the tables are revoked and validate still raises).
    live.validate()
    role = sql.Identifier(live.activation_role)
    with legacy_activation_registered():
        postgres_permissions.grant_runtime_permissions(
            live.cursor, live.activation_role, live.owner, LEGACY_ACTIVATION
        )
    with pytest.raises(RuntimeError, match=TABLE_MESSAGE):
        live.validate()
    # Real effects of both halves: a table read and a legacy function call
    assert sqlstate_of(live.connect_activation, "SELECT count(*) FROM invitations") is None
    matrix_during = execute_matrix_of(live)
    assert matrix_during["accept_invitation"][0] is True
    assert matrix_during["accept_documented_invitation"][0] is False

    # Only the tables are revoked: the function half is still refused, now
    # with the function message
    live.cursor.execute(
        sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {}").format(role)
    )
    assert_no_privilege_on_any_table(live, live.activation_role)
    assert sqlstate_of(live.connect_activation, "SELECT count(*) FROM invitations") == (
        INSUFFICIENT_PRIVILEGE
    )
    with pytest.raises(RuntimeError, match="privilege: EXECUTE on"):
        live.validate()

    # Restore: undo the EXECUTE grants of the legacy functions and give back
    # exactly the three EXECUTE grants of the candidate, nothing else
    for name, argument_types in LEGACY_ACTIVATION_FUNCTIONS:
        signature = postgres_permissions.get_function_signature(name, argument_types)
        live.cursor.execute(
            sql.SQL("REVOKE EXECUTE ON FUNCTION {} FROM {}").format(signature, role)
        )
    for name, argument_types in activation_verifier_candidate.ACTIVATION_FUNCTIONS:
        signature = postgres_permissions.get_function_signature(name, argument_types)
        live.cursor.execute(
            sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(signature, role)
        )
    live.validate()
    assert execute_matrix_of(live) == expected_execute_matrix()
    assert_no_privilege_on_any_table(live, live.activation_role)


# The other kinds of privilege on one table each (and a sequence), granted to
# the activation login and separately to the verifier login. The catalog is
# asserted during the grant and after the restore.
# case: (grant, restore, kind of object, object, privilege, message)
KIND_CASES = {
    "insert": (
        "GRANT INSERT ON invitation_revocations TO {login}",
        "REVOKE INSERT ON invitation_revocations FROM {login}",
        "table", "invitation_revocations", "INSERT", EXCESS,
    ),
    "update": (
        "GRANT UPDATE ON account_fences TO {login}",
        "REVOKE UPDATE ON account_fences FROM {login}",
        "table", "account_fences", "UPDATE", EXCESS,
    ),
    "delete": (
        "GRANT DELETE ON invitation_consumptions TO {login}",
        "REVOKE DELETE ON invitation_consumptions FROM {login}",
        "table", "invitation_consumptions", "DELETE", EXCESS,
    ),
    "truncate": (
        "GRANT TRUNCATE ON account_activation_completions TO {login}",
        "REVOKE TRUNCATE ON account_activation_completions FROM {login}",
        "table", "account_activation_completions", "TRUNCATE", EXCESS,
    ),
    "references": (
        "GRANT REFERENCES ON organizations TO {login}",
        "REVOKE REFERENCES ON organizations FROM {login}",
        "table", "organizations", "REFERENCES", EXCESS,
    ),
    "trigger": (
        "GRANT TRIGGER ON users TO {login}",
        "REVOKE TRIGGER ON users FROM {login}",
        "table", "users", "TRIGGER", EXCESS,
    ),
    "sequence_usage": (
        "GRANT USAGE ON SEQUENCE invitation_revocations_id_seq TO {login}",
        "REVOKE USAGE ON SEQUENCE invitation_revocations_id_seq FROM {login}",
        "sequence", "invitation_revocations_id_seq", "USAGE",
        "Runtime account has privileges on sequence",
    ),
}


def object_privilege_of(live_lab, role, kind, name, privilege):
    if kind == "sequence":
        return privilege_of(
            live_lab,
            "SELECT has_sequence_privilege(%s, %s::regclass, %s)",
            (role, "public." + name, privilege),
        )
    return privilege_of(
        live_lab,
        "SELECT has_table_privilege(%s, %s::regclass, %s)",
        (role, "public." + name, privilege),
    )


@pytest.mark.parametrize("login", ["activation", "verifier"])
@pytest.mark.parametrize("case", sorted(KIND_CASES.keys()))
def test_every_kind_of_table_privilege_and_a_sequence_is_refused_for_both_logins(
    live, case, login
):
    grant, restore, kind, name, privilege, message = KIND_CASES[case]
    role = live.role_of(login)
    identifier = sql.Identifier(role)

    live.validate()
    assert object_privilege_of(live, role, kind, name, privilege) is False
    live.cursor.execute(sql.SQL(grant).format(login=identifier))
    try:
        assert object_privilege_of(live, role, kind, name, privilege) is True
        with pytest.raises(RuntimeError, match=message):
            live.validate()
        if kind == "sequence":
            # A real statement: the login can really use the sequence now
            used = sqlstate_of(
                live.connect_of(login), "SELECT nextval('invitation_revocations_id_seq')"
            )
            assert used is None
    finally:
        live.cursor.execute(sql.SQL(restore).format(login=identifier))

    live.validate()
    assert object_privilege_of(live, role, kind, name, privilege) is False
    if kind == "sequence":
        after = sqlstate_of(
            live.connect_of(login), "SELECT nextval('invitation_revocations_id_seq')"
        )
        assert after == INSUFFICIENT_PRIVILEGE


def test_a_definer_column_privilege_beyond_the_pinned_ones_is_refused(candidate):
    candidate.validate()
    columns = []
    candidate.cursor.execute(
        "SELECT attname FROM pg_attribute WHERE attrelid = 'public.organizations'::regclass "
        "AND attnum > 0 AND NOT attisdropped ORDER BY attnum"
    )
    for row in candidate.cursor.fetchall():
        columns.append(row[0])
    extra = None
    for column in columns:
        if column not in ("id", "is_active", "security_version", "name"):
            extra = column
            break
    assert extra is not None
    statement = sql.SQL("{} SELECT ({}) ON organizations {} {}")
    candidate.cursor.execute(
        statement.format(
            sql.SQL("GRANT"), sql.Identifier(extra), sql.SQL("TO"), sql.Identifier(candidate.definer_role)
        )
    )
    # The same check and message as the definer column case of the
    # candidate tests (the exact privilege check of the definer role)
    with pytest.raises(RuntimeError, match=EXCESS):
        candidate.validate()
    candidate.cursor.execute(
        statement.format(
            sql.SQL("REVOKE"), sql.Identifier(extra), sql.SQL("FROM"), sql.Identifier(candidate.definer_role)
        )
    )
    candidate.validate()


@pytest.mark.parametrize("name", [SUMMARY_NAME, PROCESS_NAME])
def test_a_replaced_body_of_a_new_read_function_is_refused(candidate, name):
    candidate.validate()
    for function_name, parameters, arguments, return_type, body in (
        activation_verifier_read_sql.DEFINITIONS
    ):
        if function_name == name:
            statement = build_create_function(
                function_name, parameters, return_type, "\n    SELECT NULL::jsonb;\n"
            )
            candidate.cursor.execute(
                statement.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
            )
    with pytest.raises(RuntimeError, match="Changed definer function body"):
        candidate.validate()


# 12. THE BOUNDED READS BEHAVE


def insert_consumption(env, case):
    invitation_id, digest = stored_invitation(env, case)
    env.cursor.execute(
        "INSERT INTO invitation_consumptions (invitation_id, user_id, mode) "
        "VALUES (%s, %s, 'acceptance')",
        (invitation_id, case.user_id),
    )


SUMMARY_DETAIL_KEYS = (
    "organization_is_active",
    "organization_name",
    "role",
    "expires_at",
    "account_is_active",
)
SUMMARY_DISPLAY_KEYS = ("organization_name", "role", "expires_at", "account_is_active")


def summary_value_of(env, token_raw):
    # The VALIDATED value of the repository function (as the service gets it)
    outcome = summary_of(env, token_raw)
    assert outcome[0] == OUTCOME_VALUE
    return outcome[1]


def summary_value(env, case):
    return summary_value_of(env, case.invitation_raw)


def raw_json_of(connect, statement, token_raw):
    # The jsonb value exactly as the database function returns it, on a
    # connection of the real login. It does not go through the validation of
    # the repository, so a function that disclosed too much could not hide
    # behind a refusal of that validation.
    connection = connect()
    try:
        row = connection.execute(statement, (token_raw,)).fetchone()
    finally:
        connection.close()
    assert row is not None
    return row[0]


def both_summaries(env, token_raw):
    # (the validated value, the raw jsonb) of the same token
    return (
        summary_value_of(env, token_raw),
        raw_json_of(env.connect_activation, SUMMARY_SQL, token_raw),
    )


def assert_closed_summary(env, token_raw, kind):
    # A closed invitation: exactly the seven keys, the right kind, is_open
    # False and ALL five detail fields None (R03D-R1, minimal disclosure)
    for value in both_summaries(env, token_raw):
        assert sorted(value.keys()) == SUMMARY_KEYS
        assert value["kind"] == kind
        assert value["is_open"] is False
        for key in SUMMARY_DETAIL_KEYS:
            assert value[key] is None, key


def assert_open_summary(env, token_raw, kind, account_is_active):
    # An open and usable invitation: every field is shown
    repository, raw = both_summaries(env, token_raw)
    for value in (repository, raw):
        assert sorted(value.keys()) == SUMMARY_KEYS
        assert value["kind"] == kind
        assert value["is_open"] is True
        assert value["expires_at"] is not None
        assert value["account_is_active"] is account_is_active
        if kind == "member":
            assert value["organization_is_active"] is True
            assert value["organization_name"] == "Lifecycle organization"
            assert value["role"] == "worker"
        else:
            # A bootstrap invitation has no organization and no role
            assert value["organization_is_active"] is None
            assert value["organization_name"] is None
            assert value["role"] is None
    assert isinstance(repository["expires_at"], datetime)
    assert isinstance(raw["expires_at"], str)


def assert_inactive_organization_summary(env, token_raw):
    # An open member invitation of a deactivated organization: it shows only
    # that the organization is inactive, the four display fields are None
    for value in both_summaries(env, token_raw):
        assert sorted(value.keys()) == SUMMARY_KEYS
        assert value["kind"] == "member"
        assert value["is_open"] is True
        assert value["organization_is_active"] is False
        for key in SUMMARY_DISPLAY_KEYS:
            assert value[key] is None, key


def close_invitation_by_state(setting, email, event):
    # One change of the state that closes (or, for organization_inactive,
    # makes unusable) the open member invitation of an address
    env = setting.env
    invitation_id = scalar(
        env, "SELECT id FROM invitations WHERE lower(email) = %s", (email,)
    )
    if event == "revoked":
        env.cursor.execute(
            "INSERT INTO invitation_revocations (invitation_id, reason, revoked_by_user_id) "
            "VALUES (%s, 'revoked', %s)",
            (invitation_id, setting.admin.user_id),
        )
    elif event == "expired":
        env.cursor.execute(
            "UPDATE invitations SET issued_at = issued_at - interval '4 days', "
            "expires_at = expires_at - interval '4 days' WHERE id = %s",
            (invitation_id,),
        )
    elif event == "organization_inactive":
        env.cursor.execute(
            "UPDATE organizations SET is_active = FALSE WHERE id = %s", (setting.org,)
        )
    else:
        # inviter_demoted, inviter_removed (the membership is deactivated) or
        # inviter_deactivated (the account is deactivated)
        assert event in INVITER_CASES, event
        change_inviter(env.cursor, event, setting.org, setting.admin.user_id)


SUMMARY_CLOSING_EVENTS = [
    "revoked",
    "consumed_row",
    "consumed_by_acceptance",
    "expired",
    "inviter_removed",
    "inviter_demoted",
    "inviter_deactivated",
]


def apply_closing_event(setting, case, event):
    env = setting.env
    if event == "consumed_row":
        insert_consumption(env, case)
    elif event == "consumed_by_acceptance":
        # The real acceptance of the person of the address
        accept_legitimately(env, case)
    else:
        close_invitation_by_state(setting, case.email, event)


def test_the_summary_of_an_open_member_invitation_has_exactly_the_seven_keys(setting):
    env = setting.env
    case = arrange(setting, "summaryopen")
    value = summary_value(env, case)
    assert sorted(value.keys()) == SUMMARY_KEYS
    assert value["kind"] == "member"
    assert value["is_open"] is True
    assert value["organization_is_active"] is True
    assert value["organization_name"] == "Lifecycle organization"
    assert value["role"] == "worker"
    assert value["account_is_active"] is True
    assert isinstance(value["expires_at"], datetime)
    # The same on the raw jsonb of the function
    assert_open_summary(env, case.invitation_raw, "member", True)


@pytest.mark.parametrize("event", SUMMARY_CLOSING_EVENTS)
def test_the_summary_is_not_open_after_each_closing_event(setting, event):
    # R03D-R1: before the event the full open summary (control); after it the
    # activation login sees only the kind and is_open False, all five detail
    # fields None, on the validated value AND on the raw jsonb
    env = setting.env
    case = arrange(setting, "closed" + event.replace("_", ""))
    assert_open_summary(env, case.invitation_raw, "member", True)

    apply_closing_event(setting, case, event)

    assert_closed_summary(env, case.invitation_raw, "member")


def test_the_summary_of_an_invitation_consumed_by_redemption_shows_only_its_kind(setting):
    env = setting.env
    email = "closedredeemed.sec27@example.com"
    token = invite_by_owner(setting, email)
    raw = decode_token(token)
    # Nobody has the address yet: the open summary says so
    assert_open_summary(env, raw, "member", False)

    response = Browser().post(REDEEM_PATH, redeem_body(token))
    assert response.status_code == 200

    assert_closed_summary(env, raw, "member")


def test_an_open_member_invitation_of_a_deactivated_organization_shows_only_that_it_is_inactive(
    setting,
):
    env = setting.env
    case = arrange(setting, "orginactive")
    assert_open_summary(env, case.invitation_raw, "member", True)

    env.cursor.execute(
        "UPDATE organizations SET is_active = FALSE WHERE id = %s", (setting.org,)
    )
    assert_inactive_organization_summary(env, case.invitation_raw)

    # After the organization is active again the full summary is back
    env.cursor.execute(
        "UPDATE organizations SET is_active = TRUE WHERE id = %s", (setting.org,)
    )
    assert_open_summary(env, case.invitation_raw, "member", True)


def test_the_account_flag_is_true_only_for_an_active_identity_of_the_address(setting):
    env = setting.env
    token = invite_by_owner(setting, "nobody.summary.sec27@example.com")
    from carelog.security.tokens import decode_token

    outcome = summary_of(env, decode_token(token))
    assert outcome[0] == OUTCOME_VALUE
    assert outcome[1]["account_is_active"] is False
    case = arrange(setting, "activeflag")
    assert summary_value(env, case)["account_is_active"] is True
    deactivate_user_row(env.cursor, case.user_id)
    assert summary_value(env, case)["account_is_active"] is False


def insert_bootstrap_invitation(env, email):
    # An open bootstrap invitation of an address. Returns (id, raw token).
    token = generate_token()
    invitation_id, digest = insert_invitation(
        env.cursor,
        "bootstrap",
        None,
        email,
        None,
        None,
        operator_reference="operator-1",
        token_digest=hash_token(token, purpose="invitation"),
    )
    return (invitation_id, decode_token(token))


def test_a_bootstrap_invitation_has_null_organization_fields(setting):
    env = setting.env
    invitation_id, raw = insert_bootstrap_invitation(env, "bootstrap.summary.sec27@example.com")
    outcome = summary_of(env, raw)
    assert outcome[0] == OUTCOME_VALUE
    assert outcome[1]["kind"] == "bootstrap"
    assert outcome[1]["organization_name"] is None
    assert outcome[1]["organization_is_active"] is None
    assert sorted(outcome[1].keys()) == SUMMARY_KEYS
    # Every field of the open bootstrap summary, on the validated value and on
    # the raw jsonb: the organization flag is None, the display fields are
    # present as before (the expiry and the account flag; no organization
    # name and no role exist for a bootstrap invitation)
    assert_open_summary(env, raw, "bootstrap", False)


@pytest.mark.parametrize("event", ["revoked", "expired"])
def test_a_closed_bootstrap_invitation_shows_only_its_kind(setting, event):
    env = setting.env
    invitation_id, raw = insert_bootstrap_invitation(env, "bootstrap.closed.sec27@example.com")
    assert_open_summary(env, raw, "bootstrap", False)

    if event == "revoked":
        revoke_invitation(env.cursor, invitation_id)
    else:
        env.cursor.execute(
            "UPDATE invitations SET issued_at = issued_at - interval '4 days', "
            "expires_at = expires_at - interval '4 days' WHERE id = %s",
            (invitation_id,),
        )

    assert_closed_summary(env, raw, "bootstrap")


@pytest.mark.parametrize("length", [0, 31, 33])
def test_a_token_of_the_wrong_length_and_a_null_token_give_null(setting, length):
    env = setting.env
    assert summary_of(env, b"\x01" * length) == NULL_OUTCOME
    assert process_of(env, b"\x01" * length) == NULL_OUTCOME
    # A NULL token (a bind parameter) gives the NULL outcome: no error and no
    # value. This proves the answer only. It does not prove that the function
    # body ran: PostgreSQL may evaluate a STRICT function with a NULL parameter
    # to NULL at planning time.
    assert summary_of(env, None) == NULL_OUTCOME
    assert process_of(env, None) == NULL_OUTCOME
    # The same on the raw statement: one row with a SQL NULL
    assert raw_json_of(env.connect_activation, SUMMARY_SQL, None) is None
    assert raw_json_of(env.connect_verifier, PROCESS_SQL, None) is None
    assert summary_of(env, generate_token_bytes()) == NULL_OUTCOME


def test_the_process_read_has_exactly_two_keys_and_closes_with_the_process(setting):
    env = setting.env
    act = redeem_invited(setting, "processread.sec27@example.com")
    from carelog.security.tokens import decode_token

    raw = decode_token(act.process_text)
    outcome = process_of(env, raw)
    assert outcome[0] == OUTCOME_VALUE
    assert sorted(outcome[1].keys()) == PROCESS_KEYS
    assert outcome[1]["is_open"] is True
    assert outcome[1]["user_id"] == act.user_id
    assert process_of(env, generate_token_bytes()) == NULL_OUTCOME

    # Both times move back together, so expires_at > issued_at still holds
    env.cursor.execute(
        "UPDATE account_activations SET issued_at = issued_at - interval '30 days', "
        "expires_at = expires_at - interval '30 days' WHERE id = %s",
        (act.activation_id,),
    )
    expired = process_of(env, raw)
    assert expired[0] == OUTCOME_VALUE
    assert expired[1]["is_open"] is False
    assert expired[1]["user_id"] is None


def process_value_of(env, token_raw):
    # The VALIDATED value of the repository function (as the service gets it)
    outcome = process_of(env, token_raw)
    assert outcome[0] == OUTCOME_VALUE
    return outcome[1]


def both_processes(env, token_raw):
    # (the validated value, the raw jsonb) of the same token
    return (
        process_value_of(env, token_raw),
        raw_json_of(env.connect_verifier, PROCESS_SQL, token_raw),
    )


def assert_open_process(env, token_raw, user_id):
    for value in both_processes(env, token_raw):
        assert sorted(value.keys()) == PROCESS_KEYS
        assert value["is_open"] is True
        assert type(value["user_id"]) is int
        assert value["user_id"] == user_id


def assert_closed_process(env, token_raw):
    # R03D-R2: a process that is not open shows no identity
    for value in both_processes(env, token_raw):
        assert sorted(value.keys()) == PROCESS_KEYS
        assert value["is_open"] is False
        assert value["user_id"] is None


PROCESS_CLOSING_EVENTS = [
    "completed",
    "expired",
    "newer_generation",
    "credential_version",
    "identity_not_pending",
    "invitation_revoked",
    "inviter_demoted",
    "inviter_removed",
    "inviter_deactivated",
]


def apply_process_event(setting, act, event):
    env = setting.env
    if event == "completed":
        env.cursor.execute(
            "INSERT INTO account_activation_completions (activation_id) VALUES (%s)",
            (act.activation_id,),
        )
    elif event == "expired":
        # Both times move back together, so expires_at > issued_at still holds
        env.cursor.execute(
            "UPDATE account_activations SET issued_at = issued_at - interval '30 days', "
            "expires_at = expires_at - interval '30 days' WHERE id = %s",
            (act.activation_id,),
        )
    elif event == "newer_generation":
        env.cursor.execute(
            "INSERT INTO account_auth_state (user_id, auth_generation) "
            "SELECT user_id, MAX(auth_generation) + 1 FROM account_auth_state "
            "WHERE user_id = %s GROUP BY user_id",
            (act.user_id,),
        )
    elif event == "credential_version":
        env.cursor.execute(
            "UPDATE password_credentials SET version = version + 1 WHERE user_id = %s",
            (act.user_id,),
        )
    elif event == "identity_not_pending":
        # The identity is no longer pending (here: deactivated)
        deactivate_user_row(env.cursor, act.user_id)
    elif event == "invitation_revoked":
        env.cursor.execute(
            "INSERT INTO invitation_revocations (invitation_id, reason, revoked_by_user_id) "
            "VALUES (%s, 'revoked', %s)",
            (act.invitation_id, setting.admin.user_id),
        )
    else:
        # The inviter is no longer an active admin of the organization
        assert event in INVITER_CASES, event
        change_inviter(env.cursor, event, setting.org, setting.admin.user_id)


@pytest.mark.parametrize("event", PROCESS_CLOSING_EVENTS)
def test_the_process_read_is_not_open_after_each_closing_event(setting, event):
    # R03D-R2: before the event the open process shows the right user id
    # (control); after it only is_open False, the user_id is None, on the
    # validated value AND on the raw jsonb. The earlier tests of the
    # completion, the newer generation and the revoked invitation are part of
    # this test now (their is_open False check is kept, with the user_id).
    env = setting.env
    act = redeem_invited(setting, "processclosed." + event.replace("_", ".") + ".sec27@example.com")
    raw = decode_token(act.process_text)
    assert_open_process(env, raw, act.user_id)

    apply_process_event(setting, act, event)

    assert_closed_process(env, raw)


# 12b. THE SERVICE NEVER DEPENDED ON THE REMOVED FIELDS (R03D-R1, R03D-R2)
#
# The reads now hide every detail of a closed invitation and the user id of a
# closed process. These tests show that the service answers exactly as before.
# Parts that existing tests already prove on the candidate, which are not
# repeated here:
#
# - tests/api/test_lifecycle_api.py::
#   test_every_unusable_invitation_is_refused_with_the_same_answer (inspect: an
#   unknown, an expired, a revoked and a redeemed invitation give one answer),
#   ::test_an_invitation_can_be_redeemed_once (a second redemption is refused),
#   ::test_an_acceptance_replay_is_preceded_by_the_bounded_lock_timeout_and_the_guard
#   (the replay of the accepting person answers the organization),
#   ::test_an_invitation_of_another_address_is_not_accepted
# - tests/api/test_session_proof_http_attacks.py::
#   test_a_signed_in_browser_accepts_and_the_replay_gives_the_same_answer_and_creates_nothing
#   and ::test_a_replay_with_the_session_of_another_user_is_the_uniform_refusal_and_writes_nothing
#   (the replay over HTTP: the accepting person and everybody else)

SERVICE_INVITATION_EVENTS = [
    "revoked",
    "expired",
    "inviter_removed",
    "inviter_demoted",
    "inviter_deactivated",
    "organization_inactive",
]


def service_limiter():
    return make_limiter(FakeStore(), policy_value=DEVELOPMENT_LIFECYCLE_TOKEN_POLICY)


def inspect_by_service(env, token_text):
    return account_activation.inspect_invitation(
        token_text, make_source(), service_limiter(), env.connect_activation
    )


def accept_with(env, context, token_text, session_token):
    return account_activation.accept_invitation(
        context,
        token_text,
        make_source(),
        service_limiter(),
        env.connect_activation,
        acknowledgements=acknowledgements(),
        session_token=session_token,
    )


@pytest.mark.parametrize("event", SERVICE_INVITATION_EVENTS)
def test_a_closed_invitation_is_still_refused_uniformly_by_inspect_and_redeem(setting, event):
    env = setting.env
    email = "service." + event.replace("_", ".") + ".sec27@example.com"
    token = invite_by_owner(setting, email)
    # Control: the open invitation is shown completely by the inspection
    control = inspect_by_service(env, token)
    assert control is not None
    assert control.flow == account_activation.FLOW_NEW_ACCOUNT
    assert control.organization_name == "Lifecycle organization"
    assert control.role == "worker"

    close_invitation_by_state(setting, email, event)
    before = database_snapshot(env.cursor)

    assert inspect_by_service(env, token) is None
    assert inspect_by_service(env, generate_token()) is None
    redeemed = redeem_with(env, token, env.connect_activation, env.connect_verifier)
    assert redeemed.reason == account_activation.REASON_REFUSED
    assert redeemed.process is None
    assert changed_tables(before, database_snapshot(env.cursor)) == []


def test_accept_answers_the_replay_for_the_accepting_user_and_refuses_everybody_else(setting):
    env = setting.env
    email = "service.accept.sec27@example.com"
    session_token = generate_token()
    context = acceptance_context(env, email, session_token)
    token = invite_by_owner(setting, email)
    other_session_token = generate_token()
    other_context = acceptance_context(env, "service.other.sec27@example.com", other_session_token)

    # Before the acceptance: another person cannot accept the invitation
    early = accept_with(env, other_context, token, other_session_token)
    assert early.reason == account_activation.REASON_REFUSED
    assert early.organization_id is None

    first = accept_with(env, context, token, session_token)
    assert first.reason == account_activation.REASON_ACCEPTED
    assert first.organization_id == setting.org
    assert first.replayed is False
    # The consumed invitation shows nothing but its kind
    assert_closed_summary(env, decode_token(token), "member")
    before = database_snapshot(env.cursor)

    # The accepting person gets the same organization again, marked as replay
    replay = accept_with(env, context, token, session_token)
    assert replay.reason == account_activation.REASON_ACCEPTED
    assert replay.organization_id == setting.org
    assert replay.replayed is True

    # Everybody else is refused: another person with a valid session, and the
    # accepting person with the session of the other one
    other = accept_with(env, other_context, token, other_session_token)
    assert other.reason == account_activation.REASON_REFUSED
    assert other.organization_id is None
    crossed = accept_with(env, context, token, other_session_token)
    assert crossed.reason == account_activation.REASON_REFUSED
    assert crossed.organization_id is None

    assert inspect_by_service(env, token) is None
    assert changed_tables(before, database_snapshot(env.cursor)) == []


@pytest.mark.parametrize("event", PROCESS_CLOSING_EVENTS)
def test_a_closed_process_is_still_refused_by_begin_and_complete(setting, event):
    env = setting.env
    # Control: the open process was redeemed and enrolled over HTTP (status
    # 200 in start_enrolled)
    act = start_enrolled(
        setting, "serviceprocess." + event.replace("_", ".") + ".sec27@example.com"
    )
    code = code_at(act.seed, env.clock)
    apply_process_event(setting, act, event)
    before = database_snapshot(env.cursor)

    started = account_activation.begin_activation_enrollment(
        act.process_text,
        env.auth,
        env.connect_activation,
        env.mfa,
        env.provider,
        SCOPE_ID,
        env.runtime.session_policy,
        env.clock,
        verifier_connect=env.connect_verifier,
        token_limiter=new_limiter(),
        source=make_source(),
    )
    assert started.reason == account_activation.START_REFUSED

    completed = account_activation.complete_activation(
        act.process_text,
        act.authenticator_id,
        code,
        make_source(),
        env.runtime.mfa_limiter,
        env.connect_activation,
        env.mfa,
        env.provider,
        SCOPE_ID,
        env.runtime.recovery_digester,
        env.runtime.session_policy,
        clock=env.clock,
        verifier_connect=env.connect_verifier,
        token_limiter=new_limiter(),
    )
    assert completed.reason == account_activation.REASON_REFUSED
    assert completed.code_set is None
    assert changed_tables(before, database_snapshot(env.cursor)) == []


def test_neither_read_changes_a_row_or_a_counter(setting):
    env = setting.env
    case = arrange(setting, "readonly")
    act = redeem_invited(setting, "readonly.process.sec27@example.com")
    from carelog.security.tokens import decode_token

    rows = state_of(env)
    counters = counters_of(env, case)
    summary_of(env, case.invitation_raw)
    summary_of(env, generate_token_bytes())
    process_of(env, decode_token(act.process_text))
    process_of(env, generate_token_bytes())
    assert state_of(env) == rows
    assert counters_of(env, case) == counters


# 13. STATIC CONTRACT


def strip_sql_comments(text):
    lines = []
    for line in text.split("\n"):
        position = line.find("--")
        if position >= 0:
            line = line[:position]
        lines.append(line)
    return "\n".join(lines)


def test_the_hex_prefixes_equal_the_token_contract():
    prefix = b"carelog-token-v1\x00"
    assert (prefix + b"invitation\x00").hex() == INVITATION_PREFIX_HEX
    assert (prefix + b"activation\x00").hex() == ACTIVATION_PREFIX_HEX
    summary = activation_verifier_read_sql.INVITATION_SUMMARY_BODY
    process = activation_verifier_read_sql.ACTIVATION_PROCESS_BODY
    assert INVITATION_PREFIX_HEX in summary.replace("\n", "").replace(" ", "")
    assert ACTIVATION_PREFIX_HEX in process.replace("\n", "").replace(" ", "")
    # The digest of the project's own token function equals SHA-256 of the
    # hex prefix of the SQL bodies followed by the raw token, for both purposes
    sample = generate_token()
    sample_raw = decode_token(sample)
    for purpose, prefix_hex in (
        ("invitation", INVITATION_PREFIX_HEX),
        ("activation", ACTIVATION_PREFIX_HEX),
    ):
        expected = hashlib.sha256(bytes.fromhex(prefix_hex) + sample_raw).digest()
        assert hash_token(sample, purpose=purpose) == expected
        assert len(expected) == 32


def test_the_pinned_fingerprints_equal_the_sha256_of_the_bodies():
    pairs = (
        (SUMMARY_NAME, activation_verifier_read_sql.INVITATION_SUMMARY_BODY),
        (PROCESS_NAME, activation_verifier_read_sql.ACTIVATION_PROCESS_BODY),
    )
    for name, body in pairs:
        pinned = activation_verifier_read_sql.EXPECTED_FUNCTIONS[name][2]
        assert pinned == hashlib.sha256(body.encode("utf-8")).hexdigest()


# The SQL keywords that a read body may not contain. This is a DIFFERENT
# constant from FORBIDDEN_WORDS (the words that a client message may not name,
# defined in group 10): a second definition under the same name once replaced
# the first one, so the wrong-login cases never checked their intended words.
FORBIDDEN_SQL_WORDS = (
    "INSERT",
    "UPDATE",
    "DELETE",
    "TRUNCATE",
    "LOCK",
    "MERGE",
    "COPY",
    "GRANT",
    "REVOKE",
    "CREATE",
    "ALTER",
    "DROP",
    "EXECUTE",
)


def split_words(text):
    # The identifier words (letters, digits and underscore) of an upper-cased
    # text, so that CLOCK or clock_timestamp is never taken for LOCK
    words = []
    current = ""
    for character in text.upper():
        if character.isalnum() or character == "_":
            current = current + character
        else:
            if current != "":
                words.append(current)
            current = ""
    if current != "":
        words.append(current)
    return words


def find_forbidden_words(body):
    words = split_words(strip_sql_comments(body))
    found = []
    position = 0
    while position < len(words):
        word = words[position]
        if word in FORBIDDEN_SQL_WORDS:
            found.append(word)
        if word == "FOR" and position + 1 < len(words):
            if words[position + 1] == "UPDATE" or words[position + 1] == "SHARE":
                found.append("FOR " + words[position + 1])
        position = position + 1
    return found


def test_the_scan_for_forbidden_words_finds_a_lock_and_ignores_a_clock():
    # Control: the scan is not vacuous and does not match inside a word
    assert "LOCK" in find_forbidden_words("SELECT 1; LOCK TABLE x")
    assert "FOR UPDATE" in find_forbidden_words("SELECT 1 FROM t FOR UPDATE")
    assert find_forbidden_words("SELECT pg_catalog.clock_timestamp() AS now_tz") == []
    assert find_forbidden_words("WITH clock AS MATERIALIZED (SELECT 1) -- LOCK in a comment") == []


def test_the_bodies_contain_no_write_and_no_lock():
    for body in (
        activation_verifier_read_sql.INVITATION_SUMMARY_BODY,
        activation_verifier_read_sql.ACTIVATION_PROCESS_BODY,
    ):
        assert find_forbidden_words(body) == []


LEGACY_READS = (
    "select_invitation_by_digest",
    "select_account_activation",
    "select_user_by_email_key",
    "select_invitation_acceptance",
)
# The only production module under carelog/security or carelog/api that
# mentions a legacy read: the operator commands, which still read an account
# by its address (select_user_by_email_key). account_activation.py mentions
# none of the three activation reads.
ALLOWED_LEGACY_IMPORTERS = {
    "select_user_by_email_key": (
        "carelog/security/operator_commands.py",
    ),
}


def production_sources(*folders):
    sources = []
    for folder in folders:
        for path in sorted((REPOSITORY_DIRECTORY / folder).rglob("*.py")):
            relative = str(path.relative_to(REPOSITORY_DIRECTORY))
            sources.append((relative, path.read_text(encoding="utf-8")))
    return sources


def test_no_production_module_imports_the_legacy_reads_except_the_listed_ones():
    found = []
    for relative, text in production_sources("carelog/security", "carelog/api"):
        for name in LEGACY_READS:
            if name in text:
                allowed = ALLOWED_LEGACY_IMPORTERS.get(name, ())
                if relative not in allowed:
                    found.append((relative, name))
    assert found == []


def test_the_candidate_module_is_imported_by_no_production_module():
    importers = []
    for relative, text in production_sources("carelog"):
        if relative.endswith("activation_verifier_candidate.py"):
            continue
        if "activation_verifier_candidate" in text:
            importers.append(relative)
    assert importers == []
