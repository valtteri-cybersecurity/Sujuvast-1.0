import psycopg
import pytest
from psycopg import sql

from carelog.api.session_transport import ACTIVATION_COOKIE_NAME
from carelog.security import account_activation
from carelog.security.passwords import verify_password
from carelog.security.tokens import hash_token
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import assert_generic_unavailable
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import runtime_roles
from tests.api.test_lifecycle_api import assert_failed
from tests.api.test_lifecycle_api import assert_no_cookies_set
from tests.api.test_lifecycle_api import INVALID_INPUT
from tests.api.test_lifecycle_api import INVITATIONS_PATH
from tests.api.test_lifecycle_api import invite_new_address
from tests.api.test_lifecycle_api import NEW_PASSWORD
from tests.api.test_lifecycle_api import redeem_body
from tests.api.test_lifecycle_api import REDEEM_PATH
from tests.api.test_lifecycle_api import setting
from tests.api.test_lifecycle_api import sign_in
from tests.api.test_lifecycle_api import WEAK_PASSWORD
from tests.lifecycle_attack_support import CountingFactory
from tests.lifecycle_attack_support import changed_tables
from tests.lifecycle_attack_support import database_hits
from tests.lifecycle_attack_support import database_snapshot
from tests.lifecycle_attack_support import log_hits
from tests.lifecycle_attack_support import response_hits

FIXTURES = (app_database, http_env, runtime_roles, setting)
DOCUMENTED_REDEEM = "carelog_definer.redeem_documented_invitation(bytea,text,text,bytea,integer,text,text,text,text)"
DOCUMENTED_ACCEPT = "carelog_definer.accept_documented_invitation(bytea,integer,bytea,text,text,text,text)"
REDEEM_SIGNATURE = "carelog_definer.redeem_invitation(bytea,text,text,bytea,integer)"
COMPLETE_SIGNATURE = (
    "carelog_definer.complete_account_activation(bytea,bigint,bigint,integer,bytea[])"
)
# The legacy acceptance proved a session by its stored digest (F-03). After the
# candidate no runtime role can execute it.
ACCEPT_SIGNATURE = "carelog_definer.accept_invitation(bytea,integer,bytea)"
VERIFIED_ACCEPT_SIGNATURE = "carelog_definer.accept_verified_invitation(bytea,integer,bytea)"
READ_ACCEPTANCE_SIGNATURE = "carelog_definer.read_verified_acceptance(bytea,integer,bytea)"
START_SIGNATURE = (
    "carelog_definer.start_activation_enrollment"
    "(bytea,bigint,integer,bytea,text,text,integer,bytea,bytea)"
)
READ_SIGNATURE = "carelog_definer.read_activation_authenticator(bytea,bigint)"
VERIFIED_COMPLETE_SIGNATURE = (
    "carelog_definer.complete_verified_activation(bytea,bigint,integer,bigint,integer,bytea[])"
)
# R03D: the bounded pre-reads that replaced the direct table reads
READ_SUMMARY_SIGNATURE = "carelog_definer.read_invitation_summary(bytea)"
READ_PROCESS_SIGNATURE = "carelog_definer.read_activation_process(bytea)"
ADDRESS = "new.verifier@example.com"

# The calls that the activation login must never be able to run (R03B, R03C):
# the legacy completion, the legacy acceptance and the verifier functions. Every argument is bound
# and not NULL, because the functions are STRICT: a NULL would end the call
# without any decision, so only the privilege check could stop a real call.
FORBIDDEN_ACTIVATION_CALLS = (
    (
        "SELECT carelog_definer.read_activation_process(%s::bytea)",
        (b"\x01" * 32,),
    ),
    (
        "SELECT carelog_definer.accept_invitation(%s::bytea, %s::integer, %s::bytea)",
        (b"\x01" * 32, 1, b"\x02" * 32),
    ),
    (
        "SELECT carelog_definer.complete_account_activation("
        "%s::bytea, %s::bigint, %s::bigint, %s::integer, %s::bytea[])",
        (b"\x01" * 32, 1, 1, 1, [b"\x02" * 32]),
    ),
    (
        "SELECT carelog_definer.start_activation_enrollment("
        "%s::bytea, %s::bigint, %s::integer, %s::bytea, %s::text, "
        "%s::text, %s::integer, %s::bytea, %s::bytea)",
        (b"\x01" * 32, 1, 1, b"\x03" * 16, "test", "test", 1, b"\x04", b"\x05"),
    ),
    (
        "SELECT carelog_definer.read_activation_authenticator(%s::bytea, %s::bigint)",
        (b"\x01" * 32, 1),
    ),
    (
        "SELECT carelog_definer.complete_verified_activation("
        "%s::bytea, %s::bigint, %s::integer, %s::bigint, %s::integer, %s::bytea[])",
        (b"\x01" * 32, 1, 1, 1, 1, [b"\x02" * 32]),
    ),
)


def issue_invitation(setting):
    env = setting.env
    admin = sign_in(env, setting.admin)
    token = invite_new_address(env, admin, setting.org, ADDRESS)
    env.cursor.execute("SELECT id FROM invitations WHERE email_key = %s", (ADDRESS,))
    return admin, token, env.cursor.fetchone()[0]


def assert_no_redemption(env):
    env.cursor.execute("SELECT count(*) FROM users WHERE lower(email) = %s", (ADDRESS,))
    assert env.cursor.fetchone() == (0,)
    assert env.count("invitation_consumptions") == 0
    assert env.count("account_activations") == 0


def test_verifier_and_activation_logins_have_separate_execute_permissions(setting, runtime_roles):
    env = setting.env
    owner, create_role = runtime_roles
    definer_role = create_role.definer_roles[0]
    # redeem, legacy completion, legacy accept, start, read, verified
    # completion, verified accept, verified acceptance read. R03B moved
    # redemption and the whole completion behind the verifier login. R03C
    # removed the legacy acceptance from every login: the activation login
    # keeps exactly the two session verifying functions.
    logins = (
        (
            env.connect_activation,
            env.activation_role,
            env.verifier_role,
            (False, False, False, False, False, False, False, True, True, False, False, True),
        ),
        (
            env.connect_verifier,
            env.verifier_role,
            env.activation_role,
            (False, False, False, True, True, True, False, False, False, True, True, False),
        ),
    )
    for connect, role, peer, expected in logins:
        with connect() as connection:
            row = connection.execute(
                """
                SELECT current_user, session_user,
                       has_function_privilege(current_user, %s, 'EXECUTE'),
                       has_function_privilege(current_user, %s, 'EXECUTE'),
                       has_function_privilege(current_user, %s, 'EXECUTE'),
                       has_function_privilege(current_user, %s, 'EXECUTE'),
                       has_function_privilege(current_user, %s, 'EXECUTE'),
                       has_function_privilege(current_user, %s, 'EXECUTE'),
                       has_function_privilege(current_user, %s, 'EXECUTE'),
                       has_function_privilege(current_user, %s, 'EXECUTE'),
                       has_function_privilege(current_user, %s, 'EXECUTE'),
                       has_function_privilege(current_user, %s, 'EXECUTE'),
                       has_function_privilege(current_user, %s, 'EXECUTE'),
                       has_function_privilege(current_user, %s, 'EXECUTE'),
                       has_any_column_privilege(current_user, 'password_credentials', 'INSERT'),
                       has_any_column_privilege(current_user, 'password_credentials', 'UPDATE'),
                       has_table_privilege(current_user, 'password_credentials', 'DELETE'),
                       current_setting('log_parameter_max_length'),
                       current_setting('log_parameter_max_length_on_error')
                """,
                (
                    REDEEM_SIGNATURE,
                    COMPLETE_SIGNATURE,
                    ACCEPT_SIGNATURE,
                    START_SIGNATURE,
                    READ_SIGNATURE,
                    VERIFIED_COMPLETE_SIGNATURE,
                    VERIFIED_ACCEPT_SIGNATURE,
                    READ_ACCEPTANCE_SIGNATURE,
                    READ_SUMMARY_SIGNATURE,
                    READ_PROCESS_SIGNATURE,
                    DOCUMENTED_REDEEM,
                    DOCUMENTED_ACCEPT,
                ),
            ).fetchone()
            assert row == (role, role, *expected, False, False, False, "0", "0")
            for other in (peer, owner, definer_role):
                with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
                    connection.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(other)))
    before = database_snapshot(env.cursor)
    with env.connect_activation() as connection:
        with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
            connection.execute(
                """
                SELECT carelog_definer.redeem_invitation(
                    %s::bytea, %s::text, %s::text, %s::bytea, %s::integer
                )
                """,
                (b"", "", "", b"", 0),
            )
        for statement, arguments in FORBIDDEN_ACTIVATION_CALLS:
            with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
                connection.execute(statement, arguments)
    assert changed_tables(before, database_snapshot(env.cursor)) == []
    assert_no_redemption(env)


def test_http_redemption_binds_the_original_password_to_the_cookie_process(setting, caplog):
    env = setting.env
    _, token, invitation_id = issue_invitation(setting)
    visitor = Browser()

    response = visitor.post(REDEEM_PATH, redeem_body(token))

    assert response.status_code == 200
    assert response.json() == {"status": "activation_started"}
    process_token = visitor.cookies[ACTIVATION_COOKIE_NAME]
    process_digest = hash_token(process_token, purpose=account_activation.ACTIVATION_TOKEN_PURPOSE)
    env.cursor.execute(
        """
        SELECT u.lifecycle_state, u.is_active, p.invitation_id, p.process_digest,
               p.auth_generation, a.auth_generation, c.verifier, c.verifier_format,
               p.credential_id, c.id, p.credential_version, c.version, i.mode
        FROM users AS u
        JOIN account_activations AS p ON p.user_id = u.id
        JOIN account_auth_state AS a ON a.user_id = u.id
        JOIN password_credentials AS c ON c.user_id = u.id
        JOIN invitation_consumptions AS i ON i.invitation_id = p.invitation_id AND i.user_id = u.id
        WHERE lower(u.email) = %s
        """,
        (ADDRESS,),
    )
    rows = env.cursor.fetchall()
    assert len(rows) == 1
    (
        state,
        active,
        consumed_id,
        digest,
        generation,
        account_generation,
        verifier,
        format_name,
        process_credential_id,
        credential_id,
        process_version,
        credential_version,
        mode,
    ) = rows[0]
    assert (state, active, consumed_id, bytes(digest), mode) == (
        "pending", False, invitation_id, process_digest, "redemption"
    )
    assert generation == account_generation == 1
    assert process_credential_id == credential_id
    assert process_version == credential_version == 1
    assert format_name == "argon2id"
    assert verify_password(NEW_PASSWORD, verifier)

    concealed = {"invitation": token, "password": NEW_PASSWORD, "verifier": verifier}
    assert response_hits(response, concealed) == []
    assert log_hits(caplog, {**concealed, "process": process_token}) == []
    assert database_hits(
        env.cursor, {"invitation": token, "password": NEW_PASSWORD, "process": process_token}
    ) == []


def test_weak_password_leaves_invitation_unspent_without_a_verifier_connection(setting):
    env = setting.env
    _, token, _ = issue_invitation(setting)
    factory = CountingFactory(env.connect_verifier)
    env.reconfigure(activation_verifier_connect=factory)
    visitor = Browser()

    response = visitor.post(REDEEM_PATH, redeem_body(token, password=WEAK_PASSWORD))

    assert response.status_code == 422
    assert response.json() == INVALID_INPUT
    assert_no_cookies_set(response)
    assert factory.connections == 0
    assert_no_redemption(env)
    assert visitor.post(REDEEM_PATH, redeem_body(token)).status_code == 200
    assert factory.connections == 1


@pytest.mark.parametrize("state", ["expired", "revoked"])
def test_unusable_invitation_never_reaches_the_verifier(setting, state):
    env = setting.env
    admin, token, invitation_id = issue_invitation(setting)
    if state == "expired":
        env.cursor.execute(
            "UPDATE invitations SET issued_at = issued_at - interval '2 days', "
            "expires_at = issued_at - interval '1 day' WHERE id = %s",
            (invitation_id,),
        )
    else:
        path = f"{INVITATIONS_PATH}/{invitation_id}"
        assert admin.send("DELETE", path, org=setting.org).status_code == 204
    factory = CountingFactory(env.connect_verifier)
    env.reconfigure(activation_verifier_connect=factory)

    response = Browser().post(REDEEM_PATH, redeem_body(token))

    assert_failed(response)
    assert_no_cookies_set(response)
    assert factory.connections == 0
    assert_no_redemption(env)


def test_verifier_rechecks_invitation_revoked_after_preflight(setting):
    env = setting.env
    _, token, invitation_id = issue_invitation(setting)

    def connect_after_revocation():
        with env.connect_to_test_postgres(database=env.database) as connection:
            connection.execute(
                """
                INSERT INTO invitation_revocations (invitation_id, reason, revoked_by_user_id)
                VALUES (%s, 'revoked', %s)
                """,
                (invitation_id, setting.admin.user_id),
            )
        return env.connect_verifier()

    factory = CountingFactory(connect_after_revocation)
    env.reconfigure(activation_verifier_connect=factory)

    response = Browser().post(REDEEM_PATH, redeem_body(token))

    assert_failed(response)
    assert_no_cookies_set(response)
    assert factory.connections == 1
    assert_no_redemption(env)


def test_redemption_refuses_unsafe_verifier_transport_before_the_database_call(
    setting, monkeypatch, caplog
):
    env = setting.env
    _, token, _ = issue_invitation(setting)

    def connect_with_wrong_search_path():
        connection = env.connect_verifier()
        try:
            connection.autocommit = True
            connection.execute("SET search_path = pg_catalog")
            connection.autocommit = False
        except BaseException:
            connection.close()
            raise
        return connection

    def unexpected_database_call(*args):
        pytest.fail("Redemption must check verifier transport before sending parameters")

    monkeypatch.setattr(account_activation, "call_redeem_invitation", unexpected_database_call)
    env.reconfigure(activation_verifier_connect=connect_with_wrong_search_path)

    response = Browser().post(REDEEM_PATH, redeem_body(token))

    assert_generic_unavailable(response, secrets=(token, NEW_PASSWORD))
    assert log_hits(caplog, {"invitation": token, "password": NEW_PASSWORD}) == []
    assert_no_redemption(env)
