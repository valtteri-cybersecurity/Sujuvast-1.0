"""The retention cleanup of the account lifecycle records (SEC-V1-04 review).

The job runs with the REAL database account of the "auth_maintenance"
capability on a disposable PostgreSQL test database. The cutoff comes from the
database clock, the work is bounded, and a record that is still within its
retention (or still referred to) stays. All data is synthetic.
"""

import io
from secrets import token_bytes

import pytest

from carelog.config.errors import ConfigurationError
from carelog.database.repositories.insert_session import insert_session
from carelog.security import lifecycle_maintenance
from carelog.security.lifecycle_maintenance import run_lifecycle_cleanup
from carelog.security.session_service import SessionUnavailableError
from tests.postgres_helpers import insert_active_identity
from tests.postgres_helpers import insert_invitation
from tests.test_account_lifecycle_repositories import FUTURE
from tests.test_account_lifecycle_repositories import expire
from tests.test_account_lifecycle_repositories import expire_session
from tests.test_account_lifecycle_repositories import new_organization
from tests.test_account_lifecycle_repositories import rows
from tests.test_account_lifecycle_repositories import scalar
from tests.test_auth_runtime_roles import runtime_roles

# Keeps the imported fixture in the namespace of this module
FIXTURES = (runtime_roles,)

ENVIRONMENT = {"CARELOG_ENV": "development"}


def fail_connect():
    raise AssertionError("no connection may be opened")


def make_old_invitation(cursor, organization_id, admin_id, email, days_ago):
    # An invitation that expired about days_ago days ago (a multiple of 10)
    invitation_id, digest = insert_invitation(
        cursor, "member", organization_id, email, "worker", admin_id
    )
    for step in range(days_ago // 10):
        expire(cursor, "invitations", invitation_id)
    return invitation_id


def make_connect(runtime_roles):
    owner, create_role = runtime_roles
    role, connect_as_role = create_role("auth_maintenance")
    return connect_as_role


# THE CLEANUP


def test_expired_records_go_after_their_retention_and_the_others_stay(
    migrated_cursor, runtime_roles
):
    cursor = migrated_cursor
    organization_id, admin_id = new_organization(cursor)
    identity = insert_active_identity(cursor, "cleanup.job@example.com", False)
    user_id = identity["user_id"]

    # A session that ended stays no longer. A live one stays.
    ended_session = insert_session(cursor, user_id, token_bytes(32), 1, "aal2", FUTURE)
    expire_session(cursor, ended_session)
    live_session = insert_session(cursor, user_id, token_bytes(32), 1, "aal2", FUTURE)

    # An invitation about 37 days past its expiry is removed. One that expired
    # about a week ago is still within the retention of 30 days. A fresh one
    # stays.
    old_id = make_old_invitation(cursor, organization_id, admin_id, "old@example.com", 40)
    recent_id = make_old_invitation(cursor, organization_id, admin_id, "recent@example.com", 10)
    fresh_id, fresh_digest = insert_invitation(
        cursor, "member", organization_id, "fresh@example.com", "worker", admin_id
    )

    totals = run_lifecycle_cleanup(make_connect(runtime_roles))

    assert totals["sessions"] == 1
    assert totals["invitations"] == 1
    assert totals["account_activations"] == 0
    assert totals["rounds"] == 1
    assert rows(cursor, "SELECT id FROM sessions ORDER BY id") == [(live_session,)]
    assert rows(cursor, "SELECT id FROM invitations ORDER BY id") == [(recent_id,), (fresh_id,)]
    assert old_id not in (recent_id, fresh_id)


def test_an_invitation_that_an_activation_refers_to_is_not_removed(
    migrated_cursor, runtime_roles
):
    cursor = migrated_cursor
    organization_id, admin_id = new_organization(cursor)
    identity = insert_active_identity(cursor, "cleanup.guarded@example.com", False)
    invitation_id = make_old_invitation(
        cursor, organization_id, admin_id, "guarded@example.com", 40
    )
    # A process that has not expired refers to the old invitation
    cursor.execute(
        "INSERT INTO account_activations (user_id, invitation_id, process_digest, "
        "auth_generation, credential_id, credential_version, expires_at) "
        "VALUES (%s, %s, %s, 1, %s, %s, %s)",
        (
            identity["user_id"],
            invitation_id,
            token_bytes(32),
            identity["credential_id"],
            identity["credential_version"],
            FUTURE,
        ),
    )

    totals = run_lifecycle_cleanup(make_connect(runtime_roles))

    assert totals["invitations"] == 0
    assert totals["account_activations"] == 0
    assert scalar(cursor, "SELECT COUNT(*) FROM invitations") == 1


def test_the_work_is_bounded_per_transaction_and_per_run(migrated_cursor, runtime_roles):
    cursor = migrated_cursor
    organization_id, admin_id = new_organization(cursor)
    for index in range(5):
        make_old_invitation(
            cursor, organization_id, admin_id, "bound" + str(index) + "@example.com", 40
        )
    connect = make_connect(runtime_roles)

    # One round of two rows: the run stops at its bound
    first = run_lifecycle_cleanup(connect, batch_limit=2, max_rounds=1)
    assert first["invitations"] == 2
    assert first["rounds"] == 1
    assert scalar(cursor, "SELECT COUNT(*) FROM invitations") == 3

    # The next run continues until a round removes less than a full batch
    second = run_lifecycle_cleanup(connect, batch_limit=2)
    assert second["invitations"] == 3
    assert second["rounds"] == 2
    assert scalar(cursor, "SELECT COUNT(*) FROM invitations") == 0

    third = run_lifecycle_cleanup(connect, batch_limit=2)
    assert third["invitations"] == 0
    assert third["rounds"] == 1


def test_a_second_run_finds_nothing_more(migrated_cursor, runtime_roles):
    cursor = migrated_cursor
    organization_id, admin_id = new_organization(cursor)
    make_old_invitation(cursor, organization_id, admin_id, "twice@example.com", 40)
    connect = make_connect(runtime_roles)

    first = run_lifecycle_cleanup(connect)
    second = run_lifecycle_cleanup(connect)

    assert first["invitations"] == 1
    assert second["invitations"] == 0


# ARGUMENTS AND POLICY


@pytest.mark.parametrize("batch_limit", [0, -1, 251, 1.5, "10", None, True])
def test_a_bad_batch_limit_is_refused_before_any_connection(batch_limit):
    with pytest.raises(ValueError):
        run_lifecycle_cleanup(fail_connect, batch_limit=batch_limit)


@pytest.mark.parametrize("max_rounds", [0, 41, "1", None])
def test_a_bad_round_limit_is_refused_before_any_connection(max_rounds):
    with pytest.raises(ValueError):
        run_lifecycle_cleanup(fail_connect, max_rounds=max_rounds)


def test_a_connection_factory_is_required():
    with pytest.raises(ValueError):
        run_lifecycle_cleanup("not callable")


@pytest.mark.parametrize("mode", ["production", "staging"])
def test_production_and_staging_do_not_run_the_cleanup(monkeypatch, mode):
    monkeypatch.setenv("CARELOG_ENV", mode)

    with pytest.raises(ConfigurationError):
        run_lifecycle_cleanup(fail_connect)


def test_a_connection_that_cannot_be_made_is_not_hidden(monkeypatch):
    # Only the policy refusal of production comes before any connection as a
    # ConfigurationError (the test above). A connection factory that fails,
    # also with a ConfigurationError (no approved setting), is a database
    # failure like in every other session, MFA and lifecycle transaction: a
    # SessionUnavailableError with a fixed message and no chained detail.
    monkeypatch.setenv("CARELOG_ENV", "development")

    def broken_connect():
        raise ConfigurationError("synthetic-detail")

    with pytest.raises(SessionUnavailableError) as raised:
        run_lifecycle_cleanup(broken_connect)

    assert "synthetic-detail" not in str(raised.value)
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None


# THE COMMAND LINE


def run_main(argv, environ, connect):
    stdout = io.StringIO()
    code = lifecycle_maintenance.main(argv, environ=environ, connect=connect, stdout=stdout)
    return code, stdout.getvalue()


def test_the_command_prints_one_line_of_fixed_names_and_numbers(
    migrated_cursor, runtime_roles
):
    cursor = migrated_cursor
    organization_id, admin_id = new_organization(cursor)
    make_old_invitation(cursor, organization_id, admin_id, "line@example.com", 40)

    code, output = run_main(
        ["cleanup-expired-records"], ENVIRONMENT, make_connect(runtime_roles)
    )

    assert code == 0
    assert output == (
        "result=done sessions=0 one_time_tokens=0 account_activations=0 "
        "invitations=1 password_resets=0 step_up_proofs=0 rounds=1\n"
    )
    assert "line@example.com" not in output


@pytest.mark.parametrize("mode", ["production", "staging"])
def test_the_command_refuses_in_production_and_staging_before_any_connection(mode):
    code, output = run_main(["cleanup-expired-records"], {"CARELOG_ENV": mode}, fail_connect)

    assert code == 4
    assert output == "result=unavailable\n"


def test_the_command_refuses_a_missing_or_unreadable_runtime_mode():
    code, output = run_main(["cleanup-expired-records"], {}, fail_connect)

    assert code == 4
    assert output == "result=unavailable\n"


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["unknown-command"],
        ["cleanup-expired-records", "--batch-limit", "0"],
        ["cleanup-expired-records", "--batch-limit", "251"],
        ["cleanup-expired-records", "--batch-limit", "secret-token-value"],
        ["cleanup-expired-records", "--unknown", "x"],
        ["cleanup-expired-records", "extra"],
    ],
)
def test_a_wrong_argument_gives_the_fixed_line_and_never_echoes_a_value(argv):
    code, output = run_main(argv, ENVIRONMENT, fail_connect)

    assert code == 2
    assert output == "result=invalid-argument\n"


def test_the_command_without_a_password_is_unavailable_and_says_nothing_more():
    # No connection factory is injected and the environment has no password.
    stdout = io.StringIO()

    code = lifecycle_maintenance.main(
        ["cleanup-expired-records"], environ=ENVIRONMENT, stdout=stdout
    )

    assert code == 4
    assert stdout.getvalue() == "result=unavailable\n"


def test_a_database_that_is_down_is_unavailable(monkeypatch):
    def failing_cleanup(connect, batch_limit):
        raise SessionUnavailableError("database")

    monkeypatch.setattr(lifecycle_maintenance, "run_lifecycle_cleanup", failing_cleanup)

    code, output = run_main(["cleanup-expired-records"], ENVIRONMENT, fail_connect)

    assert code == 4
    assert output == "result=unavailable\n"


def test_the_password_variable_name_is_not_a_role_secret_name():
    # The settings of the database refuse an environment that has a variable
    # with one of these words, so the job must not use such a name.
    name = lifecycle_maintenance.CLEANUP_PASSWORD_VARIABLE

    assert "MIGRAT" not in name
    assert "MAINTENANCE" not in name
    assert name.startswith("CARELOG_")
