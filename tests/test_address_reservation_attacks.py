"""Independent attack tests of the address-reservation attack (SEC-V1-04D-R1B).

Written by the test engineer who did not write the implementation. Threat
model: the attacker holds the "activation" runtime database credential and has
a direct SQL connection. Until SEC-V1-04D-R1B that credential could INSERT a
users row (email, display_name, role). An uncommitted insert of an invited
address reserved the address in the unique index uq_users_email: a legitimate
redemption of that address waited for it while it held the platform guard and
the organization row, and every request that needed a held row queued behind
it (finding F-04D-5, group P3 of tests/test_definer_race_attacks.py).

The fix removed the grant. These tests show, as a real login role with
exactly the activation grants (fixture runtime_roles), that:

- every INSERT into users, every COPY into users and every INSERT ... ON
  CONFLICT is refused with 42501, for every column subset, and nothing is
  written (row counts and database_snapshot are unchanged);
- the role cannot obtain the privilege in another way: it holds no INSERT
  privilege on any column of users, no grant option anywhere, no membership of
  another role and no role attribute; it cannot SET ROLE to the owner of the
  definer functions or to the table owner; it cannot grant the privilege to
  itself, create a function or take over the table; and the only SECURITY
  DEFINER functions it may call (the three of carelog_definer) write nothing
  for a token that no record holds;
- an attempt cannot hold an address: after the refused insert (the open
  transaction is aborted by the error) a legitimate redemption of the address
  succeeds at once, over HTTP with the real runtime;
- the legitimate activation still works for a new address (redeem, start,
  complete, sign in), and a historical inert row of an older installation
  (seeded by the table owner) is still adopted and reset by a valid
  redemption;
- check_runtime_permissions refuses the old grant when an administrator
  adds it again, and a reapply of the permissions removes it.

A test that fails here shows a real weakness: do not weaken it. All data is
synthetic.
"""

import psycopg
import pytest
from psycopg import sql

from carelog.api.session_transport import ACTIVATION_COOKIE_NAME
from carelog.api.session_transport import SESSION_COOKIE_NAME
from carelog.database import postgres_permissions
from tests.api.auth_http_support import SESSION_PATH
from tests.api.auth_http_support import Account
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import runtime_roles
from tests.api.test_lifecycle_api import ACTIVATION_COMPLETE_PATH
from tests.api.test_lifecycle_api import ACTIVATION_START_PATH
from tests.api.test_lifecycle_api import MEMBERSHIPS_PATH
from tests.api.test_lifecycle_api import NEW_PASSWORD
from tests.api.test_lifecycle_api import REDEEM_PATH
from tests.api.test_lifecycle_api import invite_by_owner
from tests.api.test_lifecycle_api import redeem_body
from tests.api.test_lifecycle_api import seed_of
from tests.api.test_lifecycle_api import setting
from tests.api.test_lifecycle_api import sign_in
from tests.lifecycle_attack_support import OUTCOME_NULL
from tests.lifecycle_attack_support import RoleSession
from tests.lifecycle_attack_support import call_outcome
from tests.lifecycle_attack_support import changed_tables
from tests.lifecycle_attack_support import database_snapshot
from tests.lifecycle_attack_support import definer_lab
from tests.postgres_helpers import insert_user
from tests.test_account_lifecycle_repositories import insert_inert_pending_row
from tests.test_account_lifecycle_repositories import rows
from tests.test_account_lifecycle_repositories import scalar
from tests.test_account_lifecycle_repositories import user_id_of
from tests.test_auth_runtime_roles import check_capability_permissions
from tests.test_definer_boundary_attacks import arrange_call
from tests.test_definer_boundary_attacks import with_argument
from tests.test_mfa_flow import code_at

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, definer_lab, http_env, runtime_roles, setting)

INSUFFICIENT_PRIVILEGE = "42501"

RESERVED_EMAIL = "reserved.address@example.com"
RESERVED_SPELLING = "Reserved.Address@Example.com"
EXISTING_EMAIL = "existing.reserved@example.com"
SQUATTER_NAME = "Squatter"

# Every way that an INSERT into users can be written. The activation role may
# do none of them. (label, statement, values)
INSERT_ATTACKS = (
    ("email only", "INSERT INTO users (email) VALUES (%s)", (RESERVED_SPELLING,)),
    (
        "email and name",
        "INSERT INTO users (email, display_name) VALUES (%s, 'Squatter')",
        (RESERVED_SPELLING,),
    ),
    (
        "the former three columns",
        "INSERT INTO users (email, display_name, role) VALUES (%s, 'Squatter', 'admin')",
        (RESERVED_SPELLING,),
    ),
    (
        "with the active flag",
        "INSERT INTO users (email, display_name, role, is_active) "
        "VALUES (%s, 'Squatter', 'admin', TRUE)",
        (RESERVED_SPELLING,),
    ),
    (
        "with the lifecycle state",
        "INSERT INTO users (email, display_name, role, lifecycle_state) "
        "VALUES (%s, 'Squatter', 'admin', 'pending')",
        (RESERVED_SPELLING,),
    ),
    (
        "with both state columns",
        "INSERT INTO users (email, display_name, role, is_active, lifecycle_state) "
        "VALUES (%s, 'Squatter', 'admin', FALSE, 'pending')",
        (RESERVED_SPELLING,),
    ),
    (
        "with an id",
        "INSERT INTO users (id, email, display_name) VALUES (987654, %s, 'Squatter')",
        (RESERVED_SPELLING,),
    ),
    (
        "with the times",
        "INSERT INTO users (email, display_name, created_at) "
        "VALUES (%s, 'Squatter', CURRENT_TIMESTAMP)",
        (RESERVED_SPELLING,),
    ),
    ("default values", "INSERT INTO users DEFAULT VALUES", ()),
    (
        "on conflict do nothing",
        "INSERT INTO users (email, display_name, role) VALUES (%s, 'Squatter', 'admin') "
        "ON CONFLICT DO NOTHING",
        (RESERVED_SPELLING,),
    ),
    (
        "on conflict of the lower case address",
        "INSERT INTO users (email, display_name, role) VALUES (%s, 'Squatter', 'admin') "
        "ON CONFLICT ((lower(email))) DO NOTHING",
        (RESERVED_SPELLING,),
    ),
    (
        "on conflict do update of an existing address",
        "INSERT INTO users (email, display_name, role) VALUES ('Existing.Reserved@Example.com', "
        "'Squatter', 'admin') ON CONFLICT ((lower(email))) DO UPDATE SET is_active = TRUE",
        (),
    ),
    (
        "an existing address (no oracle)",
        "INSERT INTO users (email, display_name, role) VALUES ('Existing.Reserved@Example.com', "
        "'Squatter', 'admin')",
        (),
    ),
    (
        "from a select",
        "INSERT INTO users (email, display_name, role) "
        "SELECT %s::text, 'Squatter', 'admin' WHERE NOT EXISTS "
        "(SELECT 1 FROM users WHERE lower(email) = lower(%s::text))",
        (RESERVED_SPELLING, RESERVED_SPELLING),
    ),
    (
        "in a data-modifying CTE",
        "WITH reserved AS (INSERT INTO users (email, display_name, role) "
        "VALUES (%s, 'Squatter', 'admin') RETURNING id) SELECT id FROM reserved",
        (RESERVED_SPELLING,),
    ),
    (
        "in an anonymous code block",
        "DO $block$ BEGIN INSERT INTO users (email, display_name, role) "
        "VALUES ('block.address@example.com', 'Squatter', 'admin'); END $block$",
        (),
    ),
)

# Every way that a COPY into users can be written
COPY_ATTACKS = (
    ("email only", "COPY users (email) FROM STDIN"),
    ("the former three columns", "COPY users (email, display_name, role) FROM STDIN"),
    (
        "with both state columns",
        "COPY users (email, display_name, role, is_active, lifecycle_state) FROM STDIN",
    ),
    ("with an id", "COPY users (id, email) FROM STDIN"),
    ("without a column list", "COPY users FROM STDIN"),
    ("binary format", "COPY users (email) FROM STDIN (FORMAT BINARY)"),
)

# The SECURITY DEFINER functions that the activation role may call (not
# trigger functions, which no role can call). Since v025 (F-R04, F-03) the
# legacy accept_invitation and complete_account_activation are callable by no
# runtime role, and redeem_invitation only by the activation verifier.
ALLOWED_DEFINER_FUNCTIONS = [
    "carelog_definer.accept_verified_invitation",
    "carelog_definer.read_invitation_summary",
    "carelog_definer.read_verified_acceptance",
]

# The grants that an administrator could add again (the old grant and
# variants of it)
REINTRODUCED_GRANTS = (
    "GRANT INSERT (email, display_name, role) ON users TO {}",
    "GRANT INSERT (email) ON users TO {}",
    "GRANT INSERT (id) ON users TO {}",
    "GRANT INSERT ON users TO {}",
)


# HELPERS


def users_count(cursor):
    return scalar(cursor, "SELECT COUNT(*) FROM users")


def role_oid_sql():
    # The oid of the role that a query binds as its first parameter
    return "(SELECT oid FROM pg_roles WHERE rolname = %s)"


def can_insert_into_users(cursor, role):
    # True if the role holds the INSERT privilege on the table or on any
    # column of users (the catalog, as the table owner)
    return scalar(cursor, "SELECT has_any_column_privilege(%s, 'users', 'INSERT')", (role,))


def run_refused(session, statement, values):
    # One statement on the attacker's session: it must be refused with 42501.
    # The error aborts the open transaction; the session rolls it back.
    with pytest.raises(psycopg.errors.InsufficientPrivilege) as error:
        session.cursor.execute(statement, values)
    session.rollback()
    return error.value.sqlstate


# A. EVERY INSERT AND EVERY COPY IS REFUSED


@pytest.mark.parametrize("label, statement, values", INSERT_ATTACKS)
def test_every_insert_into_users_by_the_activation_role_is_refused_and_writes_nothing(
    definer_lab, label, statement, values
):
    lab = definer_lab
    cursor = lab.cursor
    insert_user(cursor, EXISTING_EMAIL)
    users_before = users_count(cursor)
    before = database_snapshot(cursor)

    session = lab.session("activation")
    try:
        sqlstate = run_refused(session, statement, values)
    finally:
        session.close()

    assert sqlstate == INSUFFICIENT_PRIVILEGE
    assert users_count(cursor) == users_before
    assert changed_tables(before, database_snapshot(cursor)) == []


@pytest.mark.parametrize("label, statement", COPY_ATTACKS)
def test_every_copy_into_users_by_the_activation_role_is_refused_and_writes_nothing(
    definer_lab, label, statement
):
    lab = definer_lab
    cursor = lab.cursor
    users_before = users_count(cursor)
    before = database_snapshot(cursor)

    session = lab.session("activation")
    try:
        # The privilege is checked when the COPY starts, before any data
        with pytest.raises(psycopg.errors.InsufficientPrivilege) as error:
            with session.cursor.copy(statement) as copy:
                copy.write(b"")
        session.rollback()
    finally:
        session.close()

    assert error.value.sqlstate == INSUFFICIENT_PRIVILEGE
    assert users_count(cursor) == users_before
    assert changed_tables(before, database_snapshot(cursor)) == []


def test_the_refusal_is_the_same_for_a_free_and_for_an_existing_address(definer_lab):
    # No oracle: the insert of an address that has an account and of one that
    # has none fail alike (before the unique index is consulted), so the role
    # cannot learn which addresses exist from the error.
    lab = definer_lab
    cursor = lab.cursor
    insert_user(cursor, EXISTING_EMAIL)
    statement = "INSERT INTO users (email, display_name, role) VALUES (%s, 'Squatter', 'admin')"

    session = lab.session("activation")
    try:
        existing = run_refused(session, statement, (EXISTING_EMAIL,))
        free = run_refused(session, statement, (RESERVED_EMAIL,))
    finally:
        session.close()

    assert existing == INSUFFICIENT_PRIVILEGE
    assert free == INSUFFICIENT_PRIVILEGE


# B. NO INDIRECT WAY TO THE PRIVILEGE


def test_the_activation_role_holds_no_insert_privilege_on_users_in_any_form(definer_lab):
    lab = definer_lab
    cursor = lab.cursor
    role = lab.roles.name("activation")

    assert can_insert_into_users(cursor, role) is False
    assert scalar(
        cursor, "SELECT has_table_privilege(%s, 'users', 'INSERT WITH GRANT OPTION')", (role,)
    ) is False
    # Every column, with and without the grant option
    columns = rows(
        cursor,
        "SELECT attname FROM pg_attribute WHERE attrelid = 'users'::regclass "
        "AND attnum > 0 AND NOT attisdropped ORDER BY attnum",
    )
    assert len(columns) > 0
    for column in columns:
        assert scalar(
            cursor,
            "SELECT has_column_privilege(%s, 'users', %s, 'INSERT')",
            (role, column[0]),
        ) is False
        assert scalar(
            cursor,
            "SELECT has_column_privilege(%s, 'users', %s, 'INSERT WITH GRANT OPTION')",
            (role, column[0]),
        ) is False


def test_the_activation_role_holds_no_grant_option_membership_or_attribute(definer_lab):
    lab = definer_lab
    cursor = lab.cursor
    role = lab.roles.name("activation")
    definer = lab.create_role.definer_roles[0]
    grant_option_queries = (
        (
            "table or sequence",
            "SELECT c.relname FROM pg_class AS c CROSS JOIN LATERAL aclexplode(c.relacl) AS a "
            "WHERE a.is_grantable AND a.grantee = " + role_oid_sql() + " ORDER BY 1",
        ),
        (
            "column",
            "SELECT c.relname || '.' || t.attname FROM pg_attribute AS t "
            "JOIN pg_class AS c ON c.oid = t.attrelid "
            "CROSS JOIN LATERAL aclexplode(t.attacl) AS a "
            "WHERE t.attacl IS NOT NULL AND a.is_grantable AND a.grantee = "
            + role_oid_sql()
            + " ORDER BY 1",
        ),
        (
            "function",
            "SELECT p.proname FROM pg_proc AS p CROSS JOIN LATERAL aclexplode(p.proacl) AS a "
            "WHERE a.is_grantable AND a.grantee = " + role_oid_sql() + " ORDER BY 1",
        ),
        (
            "schema",
            "SELECT n.nspname FROM pg_namespace AS n CROSS JOIN LATERAL aclexplode(n.nspacl) AS a "
            "WHERE a.is_grantable AND a.grantee = " + role_oid_sql() + " ORDER BY 1",
        ),
        (
            "database",
            "SELECT d.datname FROM pg_database AS d CROSS JOIN LATERAL aclexplode(d.datacl) AS a "
            "WHERE a.is_grantable AND a.grantee = " + role_oid_sql() + " ORDER BY 1",
        ),
    )

    for label, query in grant_option_queries:
        assert rows(cursor, query, (role,)) == [], label

    # No membership in or of any role, so nothing is inherited or granted on
    assert scalar(
        cursor,
        "SELECT COUNT(*) FROM pg_auth_members WHERE member = " + role_oid_sql()
        + " OR roleid = " + role_oid_sql(),
        (role, role),
    ) == 0
    assert scalar(cursor, "SELECT pg_has_role(%s, %s, 'USAGE')", (role, definer)) is False
    assert scalar(cursor, "SELECT pg_has_role(%s, %s, 'USAGE')", (role, lab.owner)) is False
    # No role attribute that gives more than a login
    assert rows(
        cursor,
        "SELECT rolsuper, rolcreaterole, rolcreatedb, rolbypassrls, rolreplication "
        "FROM pg_roles WHERE rolname = %s",
        (role,),
    ) == [(False, False, False, False, False)]


def test_the_activation_role_cannot_become_the_definer_owner_or_the_table_owner(definer_lab):
    lab = definer_lab
    cursor = lab.cursor
    role = lab.roles.name("activation")
    definer = lab.create_role.definer_roles[0]
    statements = []
    for target in (definer, lab.owner):
        statements.append(sql.SQL("SET ROLE {}").format(sql.Identifier(target)))
        statements.append(sql.SQL("SET SESSION AUTHORIZATION {}").format(sql.Identifier(target)))

    users_before = users_count(cursor)
    connection = lab.roles.connect("activation")()
    connection.autocommit = True
    try:
        for statement in statements:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                connection.execute(statement)
        # Still the activation role, and still no way to insert a users row
        assert connection.execute("SELECT current_user").fetchone()[0] == role
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute(
                "INSERT INTO users (email, display_name, role) VALUES (%s, 'Squatter', 'admin')",
                (RESERVED_SPELLING,),
            )
    finally:
        connection.close()

    assert users_count(cursor) == users_before


def test_the_activation_role_cannot_give_itself_the_privilege_or_take_over_the_table(
    definer_lab,
):
    lab = definer_lab
    cursor = lab.cursor
    role = lab.roles.name("activation")
    functions_before = scalar(
        cursor,
        "SELECT COUNT(*) FROM pg_proc AS p JOIN pg_namespace AS n ON n.oid = p.pronamespace "
        "WHERE n.nspname = 'public'",
    )
    # A grant by a role without a grant option is refused or ignored (a
    # warning only, because the role holds some column privileges); the effect
    # is what counts. The other statements are refused.
    grants = (
        sql.SQL("GRANT INSERT ON users TO {}").format(sql.Identifier(role)),
        sql.SQL("GRANT INSERT (email, display_name, role) ON users TO {}").format(
            sql.Identifier(role)
        ),
    )
    refused = (
        sql.SQL("ALTER TABLE users OWNER TO {}").format(sql.Identifier(role)),
        sql.SQL("ALTER TABLE users DISABLE TRIGGER ALL"),
        "CREATE FUNCTION public.reserve_address() RETURNS void LANGUAGE sql AS 'SELECT 1'",
        "CREATE TABLE public.reserved_addresses (email text)",
    )

    connection = lab.roles.connect("activation")()
    connection.autocommit = True
    try:
        for grant in grants:
            try:
                connection.execute(grant)
            except psycopg.errors.InsufficientPrivilege:
                pass
        for statement in refused:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                connection.execute(statement)
    finally:
        connection.close()

    assert can_insert_into_users(cursor, role) is False
    assert scalar(
        cursor,
        "SELECT COUNT(*) FROM pg_proc AS p JOIN pg_namespace AS n ON n.oid = p.pronamespace "
        "WHERE n.nspname = 'public'",
    ) == functions_before
    assert scalar(cursor, "SELECT to_regclass('public.reserved_addresses') IS NULL") is True
    assert scalar(
        cursor,
        "SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid = 'users'::regclass",
    ) == lab.owner


@pytest.mark.parametrize("mode", ["SHARE", "ACCESS EXCLUSIVE"])
def test_the_activation_role_cannot_lock_the_users_table(definer_lab, mode):
    # A table lock needs a TABLE privilege (SHARE and the stronger modes need
    # UPDATE, DELETE or TRUNCATE on the table; column privileges do not
    # count). The role holds only SELECT on a few columns of users, so a lock
    # in these modes is refused with 42501. Otherwise it could stall every
    # statement on users.
    lab = definer_lab
    statement = "LOCK TABLE users IN " + mode + " MODE"

    session = lab.session("activation")
    try:
        sqlstate = run_refused(session, statement, ())
    finally:
        session.close()

    assert sqlstate == INSUFFICIENT_PRIVILEGE


def test_only_the_three_definer_functions_are_callable_security_definer_functions(
    definer_lab,
):
    # A function that is not SECURITY DEFINER runs with the privileges of its
    # caller, so it can insert nothing. The role may call exactly its three
    # v025 functions of carelog_definer (trigger functions cannot be called).
    lab = definer_lab
    cursor = lab.cursor
    role = lab.roles.name("activation")

    found = rows(
        cursor,
        "SELECT n.nspname || '.' || p.proname FROM pg_proc AS p "
        "JOIN pg_namespace AS n ON n.oid = p.pronamespace "
        "WHERE p.prosecdef AND p.prorettype <> 'pg_catalog.trigger'::regtype "
        "AND n.nspname NOT IN ('pg_catalog', 'information_schema') "
        "AND has_function_privilege(%s, p.oid, 'EXECUTE') ORDER BY 1",
        (role,),
    )

    names = []
    for row in found:
        names.append(row[0])
    assert names == ALLOWED_DEFINER_FUNCTIONS


@pytest.mark.parametrize("function_name", ["redeem", "accept", "complete"])
def test_a_definer_function_called_with_an_unknown_token_writes_no_users_row(
    definer_lab, function_name
):
    # The three functions need a token that a record holds. A token that no
    # record holds is refused (NULL) and, committed as an attacker would
    # commit it, writes nothing at all: not a users row, not a counter.
    lab = definer_lab
    cursor = lab.cursor
    setup = arrange_call(lab, function_name)
    unknown_token = bytes(range(32))
    arguments = with_argument(setup["arguments"], 0, unknown_token)
    users_before = users_count(cursor)
    before = database_snapshot(cursor)

    session = lab.session()
    try:
        outcome = call_outcome(setup["function"], session.cursor, arguments)
        session.commit()
    finally:
        session.close()

    assert outcome == (OUTCOME_NULL, None)
    assert users_count(cursor) == users_before
    assert changed_tables(before, database_snapshot(cursor)) == []


# C. THE RUNTIME CHECK REFUSES THE OLD GRANT


@pytest.mark.parametrize("grant", REINTRODUCED_GRANTS)
def test_the_runtime_check_refuses_the_old_insert_grant_and_a_reapply_removes_it(
    definer_lab, grant
):
    lab = definer_lab
    cursor = lab.cursor
    role = lab.roles.name("activation")
    check_capability_permissions(cursor, lab.create_role, role, "activation")
    assert can_insert_into_users(cursor, role) is False

    # An administrator adds the grant again: the check names it
    cursor.execute(sql.SQL(grant).format(sql.Identifier(role)))
    assert can_insert_into_users(cursor, role) is True
    with pytest.raises(RuntimeError) as error:
        check_capability_permissions(cursor, lab.create_role, role, "activation")
    assert "excessive privilege: INSERT on users" in str(error.value)

    # The reapply of the permissions revokes everything first, so it removes
    # the grant, and the check passes again
    postgres_permissions.grant_runtime_permissions(cursor, role, lab.owner, "activation")
    assert can_insert_into_users(cursor, role) is False
    check_capability_permissions(cursor, lab.create_role, role, "activation")
    session = lab.session("activation")
    try:
        sqlstate = run_refused(
            session,
            "INSERT INTO users (email, display_name, role) VALUES (%s, 'Squatter', 'admin')",
            (RESERVED_SPELLING,),
        )
    finally:
        session.close()
    assert sqlstate == INSUFFICIENT_PRIVILEGE


# D. AN ATTEMPT CANNOT HOLD AN ADDRESS, AND THE ACTIVATION STILL WORKS (HTTP)


def start_and_complete(env, visitor):
    # The activation steps after the redemption. Returns the seed.
    started = visitor.post(ACTIVATION_START_PATH)
    assert started.status_code == 200
    enrollment = started.json()
    seed = seed_of(enrollment)
    completed = visitor.post(
        ACTIVATION_COMPLETE_PATH,
        {"authenticator_id": enrollment["authenticator_id"], "code": code_at(seed, env.clock)},
    )
    assert completed.status_code == 200
    assert len(completed.json()["recovery_codes"]) > 0
    return seed


def test_a_refused_reservation_attempt_does_not_stop_the_activation_of_the_address(setting):
    # The attacker's connection stays open, in the transaction that the error
    # aborted, for the whole activation. The redemption of the address is not
    # a 503: it holds no lock and waits for nothing.
    env = setting.env
    email = "reserved.activation.r1b@example.com"
    token = invite_by_owner(setting, email)
    users_before = scalar(env.cursor, "SELECT COUNT(*) FROM users")

    attacker = RoleSession(env.connect_activation)
    try:
        sqlstate = None
        try:
            attacker.cursor.execute(
                "INSERT INTO users (email, display_name, role) VALUES (%s, %s, 'admin')",
                (email.upper(), SQUATTER_NAME),
            )
        except psycopg.errors.InsufficientPrivilege as error:
            sqlstate = error.sqlstate
        assert sqlstate == INSUFFICIENT_PRIVILEGE
        assert scalar(env.cursor, "SELECT COUNT(*) FROM users") == users_before

        visitor = Browser()
        redeemed = visitor.post(REDEEM_PATH, redeem_body(token))

        assert redeemed.status_code == 200
        assert redeemed.json() == {"status": "activation_started"}
        assert ACTIVATION_COOKIE_NAME in visitor.cookies
        seed = start_and_complete(env, visitor)
    finally:
        attacker.close()

    # The address has one account with the data of the invitation and of the
    # redemption, and nothing of the attacker
    assert rows(
        env.cursor,
        "SELECT display_name, role, is_active, lifecycle_state FROM users "
        "WHERE lower(email) = %s",
        (email,),
    ) == [("New Person", "worker", True, "active")]
    assert scalar(
        env.cursor, "SELECT COUNT(*) FROM users WHERE display_name = %s", (SQUATTER_NAME,)
    ) == 0
    assert scalar(env.cursor, "SELECT COUNT(*) FROM users") == users_before + 1

    # The new person signs in and holds the role of the invitation
    newcomer = sign_in(env, Account(None, email, NEW_PASSWORD, seed))
    assert SESSION_COOKIE_NAME in newcomer.cookies
    assert newcomer.get(SESSION_PATH).status_code == 200
    memberships = newcomer.get(MEMBERSHIPS_PATH)
    assert memberships.status_code == 200
    assert len(memberships.json()) == 1
    assert memberships.json()[0]["role"] == "worker"


def test_a_historical_inert_row_is_still_adopted_and_reset_by_a_valid_redemption(setting):
    # Positive control for rows of an older installation: the table owner seeds
    # the pending inactive row (the activation role cannot write one any more).
    # A valid redemption adopts it: the same row, its fence and generation
    # appear, the name and the role come from the redemption. The activation
    # then completes and the person signs in.
    env = setting.env
    email = "historical.inert.r1b@example.com"
    insert_inert_pending_row(env.cursor, "Historical.Inert.R1B@Example.com", SQUATTER_NAME, "admin")
    inert_id = user_id_of(env.cursor, email)
    assert rows(
        env.cursor,
        "SELECT (SELECT COUNT(*) FROM account_fences WHERE user_id = %s), "
        "(SELECT COUNT(*) FROM account_auth_state WHERE user_id = %s)",
        (inert_id, inert_id),
    ) == [(0, 0)]
    token = invite_by_owner(setting, email)
    users_before = scalar(env.cursor, "SELECT COUNT(*) FROM users")

    visitor = Browser()
    redeemed = visitor.post(REDEEM_PATH, redeem_body(token))

    assert redeemed.status_code == 200
    # Adopted and reset, not replaced
    assert scalar(env.cursor, "SELECT COUNT(*) FROM users") == users_before
    assert rows(
        env.cursor,
        "SELECT id, email, display_name, role, is_active, lifecycle_state FROM users "
        "WHERE lower(email) = %s",
        (email,),
    ) == [(inert_id, email, "New Person", "worker", False, "pending")]
    fence_rows = scalar(
        env.cursor, "SELECT COUNT(*) FROM account_fences WHERE user_id = %s", (inert_id,)
    )
    generations = scalar(
        env.cursor, "SELECT COUNT(*) FROM account_auth_state WHERE user_id = %s", (inert_id,)
    )
    assert fence_rows == 1
    assert generations >= 1

    seed = start_and_complete(env, visitor)

    assert rows(
        env.cursor,
        "SELECT id, is_active, lifecycle_state FROM users WHERE lower(email) = %s",
        (email,),
    ) == [(inert_id, True, "active")]
    newcomer = sign_in(env, Account(inert_id, email, NEW_PASSWORD, seed))
    assert newcomer.get(SESSION_PATH).status_code == 200
