"""Centralized organization authorization on real PostgreSQL (SEC-V1-02).

authorize_read() and authorize_write() run with the real application account
and the real grants. Two organizations, a user in both with different roles,
real session rows and real SecurityContext values.

The concurrency tests are deterministic: one transaction holds a row lock and
the test waits until the other transaction is seen waiting for it in
pg_stat_activity, then decides the order by committing. No sleep decides an
order.
"""

from datetime import datetime
from datetime import timedelta
from datetime import timezone
from secrets import token_bytes

import psycopg
import pytest

from carelog.database import postgres_permissions
from carelog.database.repositories.bump_user_authorization_fences import (
    bump_user_authorization_fences,
)
from carelog.database.repositories.insert_account_auth_state import (
    insert_account_auth_state,
)
from carelog.database.repositories.insert_session import insert_session
from carelog.security import security_context
from carelog.security.session_policy import ASSURANCE_AAL2
from carelog.services import authorization
from carelog.services.authorization import DevelopmentPrincipal
from carelog.services.authorization import OrganizationAccess
from carelog.services.authorization import authorize_read
from carelog.services.authorization import authorize_write
from carelog.services.exceptions import InactiveUserError
from carelog.services.exceptions import OrganizationAccessDeniedError
from carelog.services.exceptions import TransactionRolledBackError
from tests.postgres_helpers import insert_user
from tests.postgres_helpers import start_in_thread
from tests.postgres_helpers import wait_until_waiting_for_lock
from tests.test_postgres_permissions import app_database
from tests.test_postgres_permissions import get_table_owner

FUTURE = datetime(2099, 1, 1)
UNKNOWN_ORGANIZATION = 2_000_000


@pytest.fixture
def world(app_database):
    # Organization A and B. "multi" is admin in A and worker in B,
    # "worker_a" is only in A, "outsider" only in B.
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    users = {}
    for name in ("multi", "worker_a", "outsider"):
        user_id = insert_user(cursor, f"{name}.org@example.com", "worker")
        insert_account_auth_state(cursor, user_id)
        users[name] = user_id

    organizations = {}
    for name in ("A", "B"):
        cursor.execute(
            "INSERT INTO organizations (name, industry) VALUES (%s, 'home_assistance') "
            "RETURNING id",
            (f"Organization {name}",),
        )
        organizations[name] = cursor.fetchone()[0]

    memberships = [
        ("A", "multi", "admin"),
        ("B", "multi", "worker"),
        ("A", "worker_a", "worker"),
        ("B", "outsider", "admin"),
    ]
    for organization, user, role in memberships:
        cursor.execute(
            "INSERT INTO organization_memberships (organization_id, user_id, role) "
            "VALUES (%s, %s, %s)",
            (organizations[organization], users[user], role),
        )

    return {
        "cursor": cursor,
        "connect_as_app": connect_as_app,
        "users": users,
        "organizations": organizations,
    }


def make_context(cursor, user_id, expires_at=None):
    # authenticated_at is always before expires_at, as in a real context
    # A real session row and the context that an accepted validation of it
    # would give.
    session_digest = token_bytes(32)
    session_id = insert_session(cursor, user_id, session_digest, 1, ASSURANCE_AAL2, FUTURE)
    assert session_id is not None

    if expires_at is None:
        expires_at = datetime.now(timezone.utc) + timedelta(hours=1)

    authenticated_at = expires_at - timedelta(hours=2)

    return security_context.SecurityContext(
        security_context._CONTEXT_KEY,
        user_id,
        session_id,
        1,
        ASSURANCE_AAL2,
        authenticated_at,
        expires_at,
        session_digest,
    )


def access_for(world, user, organization, expires_at=None):
    context = make_context(world["cursor"], world["users"][user], expires_at)
    return OrganizationAccess(context, world["organizations"][organization])


def run_as_app(world, function, access):
    connection = world["connect_as_app"]()
    try:
        with connection.cursor() as cursor:
            result = function(cursor, access)
        connection.commit()
        return result
    finally:
        connection.close()


def get_fence(cursor, organization_id, user_id):
    cursor.execute(
        "SELECT fence_version FROM organization_memberships "
        "WHERE organization_id = %s AND user_id = %s",
        (organization_id, user_id),
    )
    return cursor.fetchone()[0]


# 1. ROLES ARE PER ORGANIZATION


def test_member_gets_the_role_of_the_selected_organization(world):
    actor_a = run_as_app(world, authorize_read, access_for(world, "multi", "A"))
    actor_b = run_as_app(world, authorize_read, access_for(world, "multi", "B"))

    assert actor_a["role"] == "admin"
    assert actor_a["organization_id"] == world["organizations"]["A"]
    assert actor_b["role"] == "worker"
    assert actor_b["organization_id"] == world["organizations"]["B"]


def test_admin_of_one_organization_has_no_rights_in_another(world):
    # outsider is admin in B only
    with pytest.raises(OrganizationAccessDeniedError):
        run_as_app(world, authorize_read, access_for(world, "outsider", "A"))

    with pytest.raises(OrganizationAccessDeniedError):
        run_as_app(world, authorize_write, access_for(world, "outsider", "A"))


def test_unknown_and_foreign_organizations_give_the_same_answer(world):
    context = make_context(world["cursor"], world["users"]["worker_a"])
    errors = []

    for organization_id in (world["organizations"]["B"], UNKNOWN_ORGANIZATION):
        access = OrganizationAccess(context, organization_id)
        for function in (authorize_read, authorize_write):
            with pytest.raises(OrganizationAccessDeniedError) as caught:
                run_as_app(world, function, access)
            errors.append((type(caught.value), str(caught.value)))

    assert len(set(errors)) == 1


# 2. DENY BY DEFAULT


def test_inactive_membership_is_denied(world):
    world["cursor"].execute(
        "UPDATE organization_memberships SET is_active = FALSE "
        "WHERE organization_id = %s AND user_id = %s",
        (world["organizations"]["A"], world["users"]["worker_a"]),
    )

    for function in (authorize_read, authorize_write):
        with pytest.raises(OrganizationAccessDeniedError):
            run_as_app(world, function, access_for(world, "worker_a", "A"))


def test_inactive_organization_is_denied_but_other_organizations_work(world):
    world["cursor"].execute(
        "UPDATE organizations SET is_active = FALSE WHERE id = %s",
        (world["organizations"]["B"],),
    )

    with pytest.raises(OrganizationAccessDeniedError):
        run_as_app(world, authorize_write, access_for(world, "multi", "B"))

    actor = run_as_app(world, authorize_write, access_for(world, "multi", "A"))
    assert actor["role"] == "admin"


def test_inactive_account_is_denied_in_every_organization(world):
    access = access_for(world, "multi", "A")
    world["cursor"].execute(
        "UPDATE users SET is_active = FALSE, lifecycle_state = 'deactivated' WHERE id = %s", (world["users"]["multi"],)
    )

    with pytest.raises(InactiveUserError):
        run_as_app(world, authorize_read, access)


def test_revoked_session_is_denied(world):
    access = access_for(world, "multi", "A")
    world["cursor"].execute(
        "INSERT INTO session_revocations (session_id) VALUES (%s)",
        (access.principal.session_id,),
    )

    for function in (authorize_read, authorize_write):
        with pytest.raises(OrganizationAccessDeniedError):
            run_as_app(world, function, access)


def test_session_of_an_older_generation_is_denied(world):
    access = access_for(world, "multi", "A")
    world["cursor"].execute(
        "INSERT INTO account_auth_state (user_id, auth_generation) VALUES (%s, 2)",
        (world["users"]["multi"],),
    )

    with pytest.raises(OrganizationAccessDeniedError):
        run_as_app(world, authorize_write, access)


def test_expired_context_is_denied(world):
    past = datetime.now(timezone.utc) - timedelta(seconds=1)
    access = access_for(world, "multi", "A", expires_at=past)

    with pytest.raises(OrganizationAccessDeniedError):
        run_as_app(world, authorize_read, access)


def test_expired_session_row_is_denied(world):
    access = access_for(world, "multi", "A")
    world["cursor"].execute(
        "UPDATE sessions SET created_at = TIMESTAMP '1999-12-31', "
        "expires_at = TIMESTAMP '2000-01-01' WHERE id = %s",
        (access.principal.session_id,),
    )

    with pytest.raises(OrganizationAccessDeniedError):
        run_as_app(world, authorize_read, access)


def test_session_of_another_user_is_denied(world):
    # A context that claims a user with the session of someone else
    other_session = make_context(world["cursor"], world["users"]["worker_a"])
    forged = security_context.SecurityContext(
        security_context._CONTEXT_KEY,
        world["users"]["multi"],
        other_session.session_id,
        1,
        ASSURANCE_AAL2,
        datetime.now(timezone.utc),
        datetime.now(timezone.utc) + timedelta(hours=1),
        token_bytes(32),
    )
    access = OrganizationAccess(forged, world["organizations"]["A"])

    with pytest.raises(OrganizationAccessDeniedError):
        run_as_app(world, authorize_read, access)


# 3. FORGERY


@pytest.mark.parametrize("principal", [1, "1", {"user_id": 1}, None, object()])
def test_access_needs_a_trusted_principal(principal):
    with pytest.raises(ValueError):
        OrganizationAccess(principal, 1)


@pytest.mark.parametrize("organization_id", [0, -1, "1", 1.0, True, None])
def test_access_needs_a_valid_organization_id(organization_id):
    with pytest.raises(ValueError):
        OrganizationAccess(DevelopmentPrincipal(1), organization_id)


def test_subclass_of_a_principal_is_refused():
    class FakePrincipal(DevelopmentPrincipal):
        pass

    with pytest.raises(ValueError):
        OrganizationAccess(FakePrincipal(1), 1)


def test_access_values_cannot_be_changed():
    access = OrganizationAccess(DevelopmentPrincipal(1), 1)

    with pytest.raises(AttributeError):
        access._organization_id = 2

    with pytest.raises(AttributeError):
        access.principal._user_id = 2


@pytest.mark.parametrize("value", [None, 1, {"organization_id": 1, "user_id": 1}])
def test_authorize_refuses_anything_but_an_access(value):
    with pytest.raises(ValueError):
        authorize_read(None, value)


def test_development_principal_is_refused_outside_development(monkeypatch):
    monkeypatch.setenv("CARELOG_ENV", "production")

    with pytest.raises(PermissionError):
        DevelopmentPrincipal(1)


def test_development_access_is_refused_if_the_mode_changes(world, monkeypatch):
    access = OrganizationAccess(
        DevelopmentPrincipal(world["users"]["multi"]), world["organizations"]["A"]
    )
    monkeypatch.setenv("CARELOG_ENV", "production")

    with pytest.raises(OrganizationAccessDeniedError):
        run_as_app(world, authorize_read, access)


# 4. TRANSACTIONAL AUTHORIZATION (SEC-18)


def test_authorize_write_writes_the_fence_and_read_does_not(world):
    organization_id = world["organizations"]["A"]
    user_id = world["users"]["multi"]
    before = get_fence(world["cursor"], organization_id, user_id)

    run_as_app(world, authorize_read, access_for(world, "multi", "A"))
    assert get_fence(world["cursor"], organization_id, user_id) == before

    run_as_app(world, authorize_write, access_for(world, "multi", "A"))
    assert get_fence(world["cursor"], organization_id, user_id) == before + 1


def test_failed_authorization_leaves_no_fence_write(world):
    organization_id = world["organizations"]["A"]
    user_id = world["users"]["multi"]
    access = access_for(world, "multi", "A")
    world["cursor"].execute(
        "INSERT INTO session_revocations (session_id) VALUES (%s)",
        (access.principal.session_id,),
    )
    before = get_fence(world["cursor"], organization_id, user_id)

    connection = world["connect_as_app"]()
    try:
        with connection.cursor() as cursor:
            with pytest.raises(OrganizationAccessDeniedError):
                authorize_write(cursor, access)
        connection.rollback()
    finally:
        connection.close()

    assert get_fence(world["cursor"], organization_id, user_id) == before


def test_write_after_a_committed_revocation_is_refused(world, connect_to_test_postgres):
    # The revocation holds the fence first. The write starts while it is
    # running, waits for the fence, and sees the revocation after it
    # commits.
    access = access_for(world, "multi", "A")
    database = world["cursor"].connection.info.dbname
    revoker = connect_to_test_postgres(database=database)

    try:
        with revoker.cursor() as revoke_cursor:
            bump_user_authorization_fences(revoke_cursor, world["users"]["multi"])
            revoke_cursor.execute(
                "INSERT INTO session_revocations (session_id) VALUES (%s)",
                (access.principal.session_id,),
            )

            thread, done, outcome = start_in_thread(
                run_as_app, world, authorize_write, access
            )
            wait_until_waiting_for_lock(world["cursor"])
            assert not done.is_set()

            revoker.commit()
    finally:
        revoker.close()

    thread.join(10)
    assert done.is_set()
    assert isinstance(outcome.get("error"), OrganizationAccessDeniedError)


def test_revocation_waits_for_a_write_that_holds_the_fence(world, connect_to_test_postgres):
    # The write is authorized first and holds the fence. The revocation
    # waits until the write commits: the write is ordered before it.
    access = access_for(world, "multi", "A")
    database = world["cursor"].connection.info.dbname
    writer = world["connect_as_app"]()

    def revoke():
        connection = connect_to_test_postgres(database=database)
        try:
            with connection.cursor() as cursor:
                bump_user_authorization_fences(cursor, world["users"]["multi"])
                cursor.execute(
                    "INSERT INTO session_revocations (session_id) VALUES (%s)",
                    (access.principal.session_id,),
                )
            connection.commit()
        finally:
            connection.close()

    try:
        with writer.cursor() as cursor:
            authorize_write(cursor, access)

            thread, done, outcome = start_in_thread(revoke)
            wait_until_waiting_for_lock(world["cursor"])
            assert not done.is_set()

            writer.commit()
    finally:
        writer.close()

    thread.join(10)
    assert done.is_set()
    assert "error" not in outcome

    # After the revocation, the next write is refused
    with pytest.raises(OrganizationAccessDeniedError):
        run_as_app(world, authorize_write, access)


def test_stale_write_passes_without_the_fence(world, connect_to_test_postgres, monkeypatch):
    # Removal check: without the fence write, the write does not wait for
    # the open revocation and is authorized on the old state. This is the
    # write skew that the fence prevents (see the test above).
    access = access_for(world, "multi", "A")
    database = world["cursor"].connection.info.dbname

    def no_fence(cursor, organization_id, user_id):
        return True

    monkeypatch.setattr(authorization, "lock_membership_fence", no_fence)
    revoker = connect_to_test_postgres(database=database)

    try:
        with revoker.cursor() as revoke_cursor:
            bump_user_authorization_fences(revoke_cursor, world["users"]["multi"])
            revoke_cursor.execute(
                "INSERT INTO session_revocations (session_id) VALUES (%s)",
                (access.principal.session_id,),
            )

            actor = run_as_app(world, authorize_write, access)
            assert actor["role"] == "admin"

            revoker.commit()
    finally:
        revoker.close()


def test_fences_do_not_block_other_organizations(world, connect_to_test_postgres):
    # A write of "multi" in A holds its fence; "outsider" in B is not
    # affected, and neither is "multi" in B for a read.
    writer = world["connect_as_app"]()

    try:
        with writer.cursor() as cursor:
            authorize_write(cursor, access_for(world, "multi", "A"))

            actor = run_as_app(world, authorize_write, access_for(world, "outsider", "B"))
            assert actor["role"] == "admin"

            actor = run_as_app(world, authorize_read, access_for(world, "multi", "B"))
            assert actor["role"] == "worker"

        writer.commit()
    finally:
        writer.close()


# 5. BOUNDED RETRIES


class NoopCursor:
    # The cursor of the fake connections below. Since SEC-V1-04D-R4B every
    # attempt starts with one statement that sets the business statement
    # timeout, so a cursor must take it. The statements are kept.
    def __init__(self):
        self.statements = []

    def execute(self, query, params=()):
        self.statements.append((query, params))


def test_every_attempt_sets_the_business_statement_timeout_first():
    # SEC-V1-04D-R4B (H1): the statement before the work of every attempt
    # bounds the statements of the transaction, below the 5 s fence wait of
    # the revocation
    cursors = []

    class FakeConnection:
        def cursor(self):
            cursor = NoopCursor()
            cursors.append(cursor)
            return cursor

        def rollback(self):
            pass

        def commit(self):
            pass

        def close(self):
            pass

    def work(cursor):
        # The timeout was set before the work and nothing else ran
        assert len(cursor.statements) == 1
        raise psycopg.errors.SerializationFailure()

    def no_sleep(seconds):
        pass

    # The last attempt fails with a certain rollback: no retry is left, so the
    # runner raises its own rolled-back error (SEC-V1-04D-R4B, H3)
    with pytest.raises(TransactionRolledBackError):
        authorization.run_protected_transaction(FakeConnection, work, 3, no_sleep)

    assert len(cursors) == 3
    for cursor in cursors:
        query, params = cursor.statements[0]
        assert "set_config('statement_timeout'" in query
        assert params == ("4000ms",)


def test_retry_runs_the_whole_work_again_and_stops():
    calls = []
    delays = []

    class FakeConnection:
        def cursor(self):
            return NoopCursor()

        def rollback(self):
            calls.append("rollback")

        def commit(self):
            calls.append("commit")

        def close(self):
            calls.append("close")

    def connect():
        return FakeConnection()

    def work(cursor):
        calls.append("work")
        raise psycopg.errors.SerializationFailure()

    def record_delay(seconds):
        delays.append(seconds)

    def half():
        return 0.5

    with pytest.raises(TransactionRolledBackError):
        authorization.run_protected_transaction(connect, work, 3, record_delay, half)

    assert calls.count("work") == 3
    assert "commit" not in calls
    assert len(delays) == 2
    assert delays[0] < delays[1]


def test_failed_commit_is_never_retried():
    calls = []

    class FakeConnection:
        def cursor(self):
            return NoopCursor()

        def rollback(self):
            calls.append("rollback")

        def commit(self):
            calls.append("commit")
            raise psycopg.OperationalError("connection lost")

        def close(self):
            calls.append("close")

    def connect():
        return FakeConnection()

    def work(cursor):
        calls.append("work")
        return 1

    def no_sleep(seconds):
        calls.append("sleep")

    with pytest.raises(authorization.CommitUnknownError):
        authorization.run_protected_transaction(connect, work, 3, no_sleep)

    assert calls.count("work") == 1
    assert "sleep" not in calls


def test_commit_serialization_failure_is_retried_as_a_definite_rollback():
    # Aurora DSQL reports an optimistic conflict at commit (40001): the
    # transaction was not saved, so the whole work runs again.
    calls = []

    class FakeConnection:
        def cursor(self):
            return NoopCursor()

        def rollback(self):
            calls.append("rollback")

        def commit(self):
            calls.append("commit")
            if calls.count("commit") == 1:
                raise psycopg.errors.SerializationFailure()

        def close(self):
            calls.append("close")

    def connect():
        return FakeConnection()

    def work(cursor):
        calls.append("work")
        return "saved"

    def no_sleep(seconds):
        calls.append("sleep")

    result = authorization.run_protected_transaction(connect, work, 3, no_sleep)

    assert result == "saved"
    assert calls.count("work") == 2
    assert calls.count("sleep") == 1


def test_auth_statement_conflict_is_retried():
    # The fence repositories keep only the SQLSTATE of a database error
    from carelog.database.repositories.auth_statement import AuthStatementError

    calls = []

    class FakeConnection:
        def cursor(self):
            return NoopCursor()

        def rollback(self):
            calls.append("rollback")

        def commit(self):
            calls.append("commit")

        def close(self):
            calls.append("close")

    def connect():
        return FakeConnection()

    def work(cursor):
        calls.append("work")
        if calls.count("work") == 1:
            raise AuthStatementError("40P01")
        return 1

    def no_sleep(seconds):
        calls.append("sleep")

    assert authorization.run_protected_transaction(connect, work, 3, no_sleep) == 1
    assert calls.count("work") == 2


def test_other_errors_are_not_retried():
    calls = []

    class FakeConnection:
        def cursor(self):
            return NoopCursor()

        def rollback(self):
            calls.append("rollback")

        def commit(self):
            calls.append("commit")

        def close(self):
            calls.append("close")

    def connect():
        return FakeConnection()

    def work(cursor):
        calls.append("work")
        raise OrganizationAccessDeniedError("denied")

    def no_sleep(seconds):
        calls.append("sleep")

    with pytest.raises(OrganizationAccessDeniedError):
        authorization.run_protected_transaction(connect, work, 3, no_sleep)

    assert calls == ["work", "rollback", "close"]


def test_protected_adapter_authorizes_on_same_cursor_before_each_retry(monkeypatch):
    monkeypatch.setattr(authorization, "get_database_engine", lambda: authorization.ENGINE_POSTGRES)
    events = []

    class FakeConnection:
        def cursor(self):
            return NoopCursor()

        def rollback(self):
            events.append("rollback")

        def commit(self):
            events.append("commit")

        def close(self):
            pass

    def authorize(cursor):
        events.append(("authorize", cursor))
        return {"attempt": events.count("rollback") + 1}

    def work(cursor, actor):
        events.append(("work", cursor, actor))
        if actor["attempt"] == 1:
            raise psycopg.errors.SerializationFailure()
        return "ok"

    def no_sleep(seconds):
        pass

    assert authorization.run_protected_transaction(
        FakeConnection, work, 2, no_sleep, authorize=authorize
    ) == "ok"
    authorized = [event for event in events if isinstance(event, tuple) and event[0] == "authorize"]
    worked = [event for event in events if isinstance(event, tuple) and event[0] == "work"]
    assert len(authorized) == 2
    assert len(worked) == 2
    assert authorized[0][1] is worked[0][1]
    assert authorized[1][1] is worked[1][1]
    assert events.index(authorized[0]) < events.index(worked[0])
    assert events.index(authorized[1]) < events.index(worked[1])


def test_protected_adapter_fails_closed_for_dsql_without_approval(monkeypatch):
    monkeypatch.setattr(authorization, "get_database_engine", lambda: authorization.ENGINE_DSQL)
    calls = []

    def connect():
        calls.append("connect")

    with pytest.raises(authorization.DatabaseConnectionError):
        authorization.run_protected_transaction(connect, lambda cursor, actor: None,
                                                authorize=lambda cursor: None)
    assert calls == []


# 6. SECURITY CHANGES IN ONE ORGANIZATION STOP WRITES IN ANOTHER


def use_app_account_for_users(world, monkeypatch):
    from carelog.services import users

    monkeypatch.setattr(users, "get_postgres_connection", world["connect_as_app"])
    return users


def test_role_change_in_a_waits_for_a_write_of_the_member_in_b(world, monkeypatch):
    # worker_a is also a worker in B. A role change by the admin of A signs
    # the account out everywhere, so it must also write the fence of the B
    # membership: it waits while worker_a's write in B holds that fence.
    users = use_app_account_for_users(world, monkeypatch)
    world["cursor"].execute(
        "INSERT INTO organization_memberships (organization_id, user_id, role) "
        "VALUES (%s, %s, 'worker')",
        (world["organizations"]["B"], world["users"]["worker_a"]),
    )
    admin_access = OrganizationAccess(
        DevelopmentPrincipal(world["users"]["multi"]), world["organizations"]["A"]
    )
    writer_access = access_for(world, "worker_a", "B")
    writer = world["connect_as_app"]()

    try:
        with writer.cursor() as cursor:
            authorize_write(cursor, writer_access)

            thread, done, outcome = start_in_thread(
                users.update_user, admin_access, world["users"]["worker_a"], {"role": "admin"}
            )
            wait_until_waiting_for_lock(world["cursor"])
            assert not done.is_set()

            writer.commit()
    finally:
        writer.close()

    thread.join(10)
    assert done.is_set()
    assert outcome.get("result") is True

    # The session of worker_a is now of an older generation
    with pytest.raises(OrganizationAccessDeniedError):
        run_as_app(world, authorize_write, writer_access)


def test_membership_deactivation_in_a_moves_the_fence_in_b(world, monkeypatch):
    users = use_app_account_for_users(world, monkeypatch)
    organization_b = world["organizations"]["B"]
    worker_id = world["users"]["worker_a"]
    world["cursor"].execute(
        "INSERT INTO organization_memberships (organization_id, user_id, role, is_active) "
        "VALUES (%s, %s, 'worker', FALSE)",
        (organization_b, worker_id),
    )
    before = get_fence(world["cursor"], organization_b, worker_id)
    admin_access = OrganizationAccess(
        DevelopmentPrincipal(world["users"]["multi"]), world["organizations"]["A"]
    )

    assert users.deactivate_user(admin_access, worker_id) is True

    assert get_fence(world["cursor"], organization_b, worker_id) == before + 1

    # SEC-V1-04: only the membership in A ends. The identity stays active.
    world["cursor"].execute("SELECT is_active FROM users WHERE id = %s", (worker_id,))
    assert world["cursor"].fetchone() == (True,)
