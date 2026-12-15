"""Offline regression checks. No AWS credentials or database connections."""

from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import psycopg
import pytest

from carelog.database import dsql_transaction as tx
from carelog.database import postgres_connection as db
from devtools import dsql_isolation as isolation
from devtools import dsql_live_smoke as smoke


def test_every_required_smoke_result_must_pass_once():
    results = []
    for key in smoke.REQUIRED_CHECKS:
        results.append((key, smoke.OUTCOME_PASS, "ok"))
    for key, expression in smoke.DENIED_PRIVILEGES:
        results.append((key, smoke.OUTCOME_PASS, "ok"))
    assert smoke.complete_results(results)
    for index, row in enumerate(results):
        partial = results.copy()
        partial.pop(index)
        assert not smoke.complete_results(partial)
        assert not smoke.complete_results(results + [row])
        for status in ("FAIL", "ERROR", "SKIPPED", "RECORDED"):
            assert not smoke.complete_results(partial + [(row[0], status, "")])


def connection():
    item = MagicMock(autocommit=False)
    item.pgconn = SimpleNamespace(ssl_in_use=True)
    return item


@pytest.fixture(autouse=True)
def dsql_transaction_engine(monkeypatch):
    monkeypatch.setattr(tx, "get_database_engine", Mock(return_value=tx.ENGINE_DSQL))


@pytest.mark.parametrize("engine", ("postgres", None))
def test_transaction_refuses_wrong_or_missing_engine_before_connect(monkeypatch, engine):
    monkeypatch.setattr(tx, "get_database_engine", Mock(return_value=engine))
    connect = Mock()
    with pytest.raises(db.DatabaseConnectionError, match="Database is unavailable"):
        tx.run_transaction(connect, Mock(), Mock())
    connect.assert_not_called()


def test_transaction_refuses_unreadable_engine_before_connect(monkeypatch):
    monkeypatch.setattr(tx, "get_database_engine", Mock(side_effect=ValueError()))
    connect = Mock()
    with pytest.raises(db.DatabaseConnectionError, match="Database is unavailable"):
        tx.run_transaction(connect, Mock(), Mock())
    connect.assert_not_called()


@pytest.mark.parametrize("outcome", ("ok", "residual", "lost", "read_error"))
def test_cleanup_needs_an_independent_postcondition(outcome):
    first, second = connection(), connection()
    run = Mock()
    run.connect.side_effect = [first, second]
    run.execute.return_value.rowcount = 1
    run.execute.return_value.fetchall.return_value = [(0,)]
    if outcome == "residual":
        run.execute.return_value.fetchall.return_value = [(1,)]
    if outcome == "lost":
        first.commit.side_effect = psycopg.OperationalError()
    if outcome == "read_error":
        run.execute.return_value.fetchall.side_effect = psycopg.OperationalError()
    if outcome in ("lost", "read_error"):
        with pytest.raises(psycopg.OperationalError):
            smoke.clean_up(run, "id")
    else:
        smoke.clean_up(run, "id")
    run.record.assert_called_once()
    assert run.record.call_args.args[0] == "CLEAN-01"
    assert (run.record.call_args.args[1] == "PASS") is (outcome == "ok")
    if outcome != "lost":
        assert run.execute.call_args.args[0] is second
        second.close.assert_called_once()
    first.close.assert_called_once()


@pytest.mark.parametrize("failure", ("auth", "network", "tls", "fresh", "accepted"))
def test_expiry_requires_both_controls_and_authentication_error(monkeypatch, failure):
    monkeypatch.setattr(smoke, "sign_short_token", Mock(return_value="fixture"))
    monkeypatch.setattr(smoke.time, "sleep", Mock())
    run = Mock()
    run.execute.return_value.fetchone.return_value = (1, smoke.RUNTIME_DB_USER, smoke.RUNTIME_DB_USER)
    refused = db.DatabaseAuthenticationError()
    fresh = connection()
    if failure == "network":
        refused = db.DatabaseConnectionError()
    elif failure == "tls":
        refused = db.DatabaseCertificateError()
    elif failure == "fresh":
        fresh = db.DatabaseConnectionError()
    elif failure == "accepted":
        refused = connection()
    run.connect.side_effect = [connection(), refused, fresh]
    if failure in ("network", "tls", "fresh"):
        with pytest.raises(db.DatabaseConnectionError):
            smoke.check_token_expiry(run)
        run.record.assert_not_called()
        return
    smoke.check_token_expiry(run)
    assert run.connect.call_args_list[0].kwargs == run.connect.call_args_list[1].kwargs
    if failure == "accepted":
        assert run.record.call_args.args[:2] == ("TOKEN-01", "FAIL")
    else:
        assert run.record.call_args_list[0].args[:2] == ("TOKEN-01", "PASS")
        assert run.execute.call_count == 3


@pytest.mark.parametrize("message, expected", (
    ('FATAL:  IAM authentication failed for user "fixture"', db.DatabaseAuthenticationError),
    ("certificate verify failed", db.DatabaseCertificateError),
    ("timeout", db.DatabaseConnectionError),
    ('timeout\nFATAL:  IAM authentication failed for user "fixture"', db.DatabaseConnectionError),
))
def test_connection_error_classification_hides_driver_details(monkeypatch, message, expected):
    monkeypatch.setattr(db.psycopg, "connect", Mock(side_effect=psycopg.OperationalError(message)))
    args = {"password": "sensitive"}
    with pytest.raises(db.DatabaseConnectionError) as caught:
        db._connect_with_fixed_error(args)
    assert type(caught.value) is expected
    assert caught.value.__context__ is None and not args
    assert message not in str(caught.value)


def test_signing_session_is_bound_to_runtime_account(monkeypatch):
    arn = "arn:aws:sts::123456789012:assumed-role/" + smoke.RUNTIME_ROLE_NAME + "/run"
    monkeypatch.setattr(smoke, "read_caller_arn", Mock(return_value=arn))
    values = {smoke.ACCESS_KEY_VARIABLE: "id", smoke.SECRET_KEY_VARIABLE: "key",
              smoke.SESSION_TOKEN_VARIABLE: "token"}
    smoke.verify_signing_identity(values, "123456789012", "run")
    with pytest.raises(smoke.RefusedError):
        smoke.verify_signing_identity(values, "999999999999", "run")
    with pytest.raises(smoke.RefusedError):
        smoke.verify_signing_identity(values, "123456789012", "other")


def test_connection_control_uses_psycopg_public_tls_flag():
    run = Mock()
    run.connect.return_value = connection()
    run.execute.return_value.fetchone.return_value = (1, smoke.RUNTIME_DB_USER, smoke.RUNTIME_DB_USER)
    smoke.check_connection(run)
    assert run.record.call_args.args[:2] == ("CONN-01", "PASS")
    run.connect.return_value.autocommit = True
    smoke.check_connection(run)
    assert run.record.call_args.args[:2] == ("CONN-01", "FAIL")


@pytest.mark.parametrize("phase", ("auth", "write", "commit"))
def test_whole_transaction_retries_require_new_authorization(phase):
    first, second = connection(), connection()
    connect = Mock(side_effect=[first, second])
    authorize = Mock(side_effect=["old", "new"])
    work = Mock(return_value="done")
    if phase == "auth":
        authorize.side_effect = [tx.AuthStatementError("40001"), "new"]
    elif phase == "write":
        work.side_effect = [psycopg.errors.SerializationFailure(), "done"]
    else:
        first.commit.side_effect = psycopg.errors.SerializationFailure()
    assert tx.run_transaction(connect, authorize, work) == "done"
    first.rollback.assert_called_once()
    first.close.assert_called_once()
    second.commit.assert_called_once()
    second.close.assert_called_once()
    assert authorize.call_count == 2
    assert work.call_args.args[1] == "new"


def test_occ_retry_survives_failed_rollback():
    first, second = connection(), connection()
    first.rollback.side_effect = psycopg.OperationalError()
    authorize = Mock(side_effect=["old", "new"])
    work = Mock(side_effect=[psycopg.errors.SerializationFailure(), "done"])
    assert tx.run_transaction(Mock(side_effect=[first, second]), authorize, work) == "done"
    assert authorize.call_count == 2
    second.commit.assert_called_once()


def test_revoked_context_stops_retry_before_work():
    first, second = connection(), connection()
    first.commit.side_effect = psycopg.errors.SerializationFailure()
    authorize = Mock(side_effect=["ok", PermissionError()])
    work = Mock()
    with pytest.raises(PermissionError):
        tx.run_transaction(Mock(side_effect=[first, second]), authorize, work)
    work.assert_called_once()
    second.commit.assert_not_called()


def test_no_retry_after_unknown_commit():
    first = connection()
    first.commit.side_effect = psycopg.OperationalError("sensitive")
    connect = Mock(return_value=first)
    with pytest.raises(tx.CommitOutcomeUnknown) as caught:
        tx.run_transaction(connect, Mock(), Mock())
    assert caught.value.__context__ is None
    connect.assert_called_once()
    first.close.assert_called_once()


def test_retry_limit_is_three_attempts():
    sessions = []
    for index in range(3):
        session = connection()
        session.commit.side_effect = psycopg.errors.SerializationFailure()
        sessions.append(session)
    connect = Mock(side_effect=sessions)
    with pytest.raises(psycopg.errors.SerializationFailure):
        tx.run_transaction(connect, Mock(), Mock())
    assert connect.call_count == 3


def test_isolation_refuses_non_dedicated_tenant_or_reused_identity():
    cursor = Mock()
    cursor.fetchall.return_value = [(3,)]
    with pytest.raises(ValueError):
        isolation.load_pair(cursor, "f" * 32)
    cursor.fetchall.side_effect = [[(2,)], [(2,)], [(2,)], [(2,)], [(1, 2, 3)], [(1, 4, 5)]]
    with pytest.raises(ValueError):
        isolation.load_pair(cursor, "f" * 32)


def test_only_access_denial_counts_as_organization_refusal():
    isolation.denied(Mock(side_effect=isolation.authorization.OrganizationAccessDeniedError()))
    with pytest.raises(ValueError):
        isolation.denied(Mock(return_value=None))
    with pytest.raises(psycopg.OperationalError):
        isolation.denied(Mock(side_effect=psycopg.OperationalError()))


def test_unknown_commit_is_not_masked_by_failed_close():
    session = connection()
    session.commit.side_effect = psycopg.OperationalError()
    session.close.side_effect = RuntimeError()
    connect = Mock(return_value=session)
    with pytest.raises(tx.CommitOutcomeUnknown) as caught:
        tx.run_transaction(connect, Mock(), Mock())
    assert str(caught.value) == "DSQL commit outcome unknown"
    connect.assert_called_once()


@pytest.mark.parametrize("failure", ("none", "foreign_read", "foreign_write", "wrong_org", "control"))
def test_application_boundaries_check_both_directions_and_rollback(monkeypatch, failure):
    monkeypatch.setenv("CARELOG_ENV", "development")
    pair = [(1, 21, 31), (2, 22, 32)]
    session = connection()
    load = Mock(return_value=pair)
    monkeypatch.setattr(isolation, "load_pair", load)
    values = {31: "Synthetic", 32: "Synthetic"}

    def check(access):
        if access.organization_id != 20 + access.user_id and failure != "wrong_org":
            raise isolation.authorization.OrganizationAccessDeniedError()

    def read(cursor, access, client):
        check(access)
        if client != 30 + access.user_id and failure != "foreign_read":
            return None
        return {"first_name": values[client]}

    def write(cursor, access, client, changes):
        check(access)
        if client != 30 + access.user_id and failure != "foreign_write":
            return False
        if failure != "control":
            values[client] = changes["first_name"]
        return True

    monkeypatch.setattr(isolation.clients, "_read_authorized_client", read)
    monkeypatch.setattr(isolation.clients, "_update_authorized_client", write)
    if failure == "none":
        assert isolation.check_boundaries(session, "fixture") == pair
        assert values == {31: "Control", 32: "Control"}
        assert load.call_count == 2
    else:
        with pytest.raises(ValueError):
            isolation.check_boundaries(session, "fixture")
    session.commit.assert_not_called()
    assert session.rollback.called


@pytest.mark.parametrize("revoke_first", (True, False))
@pytest.mark.parametrize("kind", ("membership", "session"))
def test_both_race_orders_recheck_and_only_replay_loser(monkeypatch, revoke_first, kind):
    from datetime import UTC, datetime, timedelta

    monkeypatch.setenv("CARELOG_ENV", "development")
    reader, writer = connection(), connection()
    business = reader.cursor.return_value.__enter__.return_value
    before, after = "Synthetic", "Session"
    session = None
    if kind == "session":
        session = (b"x" * 32, 99)
    else:
        after = "Membership"
        if not revoke_first:
            before = "Session"
    observed = after
    if revoke_first:
        observed = before
    business.fetchall.return_value = [(observed,)]
    read = Mock(return_value={"first_name": before})
    monkeypatch.setattr(isolation.clients, "_read_authorized_client", read)
    monkeypatch.setattr(isolation.clients, "_update_authorized_client", Mock(return_value=True))
    denial = isolation.authorization.OrganizationAccessDeniedError()
    monkeypatch.setattr(isolation.authorization, "authorize_write", Mock(side_effect=[{}, denial]))
    monkeypatch.setattr(isolation.authorization, "authorize_read", Mock(side_effect=denial))
    change = Mock(return_value=True)
    monkeypatch.setattr(isolation, "update_membership", change)
    monkeypatch.setattr(isolation, "stage_revocation", change)
    state = {
        "session_id": 99, "session_not_expired": True, "session_revoked": False,
        "current_generation": 1, "session_generation": 1,
    }
    current = {
        "id": 99, "user_id": 1, "auth_generation": 1, "assurance_level": "aal1",
        "expires_at": datetime.now(UTC) + timedelta(minutes=5),
    }
    monkeypatch.setattr(isolation, "select_session_state", Mock(side_effect=[current, {"revoked_at": 1}]))
    monkeypatch.setattr(isolation, "select_authorization_state", Mock(
        side_effect=[state, dict(state, session_revoked=True)]
    ))
    conflict = Mock()
    isolation.check_race(reader, writer, (1, 21, 31), revoke_first, conflict, session)
    if revoke_first:
        conflict.assert_called_once_with(reader)
        change.assert_called_once()
        reader.commit.assert_not_called()
    else:
        conflict.assert_called_once_with(writer)
        assert change.call_count == 2
        reader.commit.assert_called_once()
    writer.commit.assert_called_once()
