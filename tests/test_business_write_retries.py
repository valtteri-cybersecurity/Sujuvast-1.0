"""N1: every business write runs as one unit of work with bounded retries.

The seven business services (clients, services, trips, expenses, visit notes,
visit trips and visits) commit through run_protected_transaction. These tests
inject database errors at a statement and at COMMIT and check, for each write
function:

    - a certain rollback (SQLSTATE 40001 or 40P01) runs the whole unit again
      on a new connection, starting with authorize_write;
    - no value of a failed attempt is used by the next attempt;
    - an unknown commit result is never retried and stays "outcome unknown";
    - a business error is raised unchanged after a rollback, without a retry.

No database and no network: the connection and the repositories are fakes,
and the pause between attempts is real but short (at most 20 ms).
"""

from datetime import date
from decimal import Decimal

import psycopg
import pytest

from carelog.services import clients
from carelog.services import expenses
from carelog.services import services
from carelog.services import trips
from carelog.services import visit_notes
from carelog.services import visit_trips
from carelog.services import visits
from carelog.services.authorization import CommitUnknownError
from carelog.services.exceptions import AdminRequiredError
from carelog.services.exceptions import InputValidationError
from carelog.services.exceptions import OrganizationAccessDeniedError
from carelog.services.exceptions import TransactionRolledBackError
from tests.postgres_helpers import make_access

ACCESS = make_access(1, 1)

THREE_LEGS = [
    {"start_location": "Hilman koti", "destination": "Ruokakauppa", "distance_km": Decimal("3.20")},
    {"start_location": "Ruokakauppa", "destination": "Apteekki", "distance_km": Decimal("1.50")},
    {"start_location": "Apteekki", "destination": "Hilman koti", "distance_km": Decimal("4.10")},
]


class StopAfterRetry(Exception):
    """Raised by the fake authorization to end a test after a retry."""


class FakeCursor:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, query, params=None):
        # The runner sets the statement timeout first. Nothing else runs SQL,
        # because the repositories are replaced.
        self.connection.statements.append(query)

    def close(self):
        return None


class FakeConnection:
    def __init__(self, number, commit_error):
        self.number = number
        self.commit_error = commit_error
        self.statements = []
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        if self.commit_error is not None:
            raise self.commit_error
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


class ConnectionFactory:
    """Gives a new fake connection for every attempt.

    commit_errors[n] is raised by the COMMIT of attempt n + 1; a missing entry
    means a successful COMMIT.
    """

    def __init__(self, commit_errors=None):
        self.connections = []
        self.commit_errors = []
        if commit_errors is not None:
            for error in commit_errors:
                self.commit_errors.append(error)

    def connect(self):
        number = len(self.connections) + 1
        error = None
        if number <= len(self.commit_errors):
            error = self.commit_errors[number - 1]
        connection = FakeConnection(number, error)
        self.connections.append(connection)
        return connection


class FakeAuthorization:
    """Replaces authorize_write. Each entry of outcomes is used by one call:
    an exception is raised, anything else means "authorized"."""

    def __init__(self, outcomes, role="admin"):
        self.outcomes = []
        for outcome in outcomes:
            self.outcomes.append(outcome)
        self.role = role
        self.cursors = []

    def authorize(self, cursor, access):
        self.cursors.append(cursor)
        index = len(self.cursors) - 1
        outcome = None
        if index < len(self.outcomes):
            outcome = self.outcomes[index]
        if isinstance(outcome, BaseException):
            raise outcome
        return {
            "id": access.user_id,
            "role": self.role,
            "is_active": True,
            "organization_id": access.organization_id,
            "membership_id": 1,
        }


class CallRecorder:
    """A repository replacement that returns or raises per call."""

    def __init__(self, outcomes):
        self.outcomes = []
        for outcome in outcomes:
            self.outcomes.append(outcome)
        self.calls = []

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        index = len(self.calls) - 1
        outcome = None
        if index < len(self.outcomes):
            outcome = self.outcomes[index]
        else:
            outcome = self.outcomes[-1]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def serialization_failure():
    return psycopg.errors.SerializationFailure("synthetic conflict")


def deadlock():
    return psycopg.errors.DeadlockDetected("synthetic deadlock")


def unknown_commit_error():
    # A lost connection during COMMIT: no SQLSTATE, so the result is unknown.
    return psycopg.OperationalError("synthetic lost connection")


def install(monkeypatch, module, factory, authorization):
    monkeypatch.setattr(module, "get_postgres_connection", factory.connect)
    monkeypatch.setattr(module, "authorize_write", authorization.authorize)


# ---------------------------------------------------------------------------
# All 19 write functions: retries start again from authorize_write
# ---------------------------------------------------------------------------


WRITE_CALLS = [
    ("clients.add_client", clients, clients.add_client, (ACCESS, "Hilma", "Virtanen"), {}),
    ("clients.update_client", clients, clients.update_client, (ACCESS, 1, {"city": "Tampere"}), {}),
    ("clients.archive_client", clients, clients.archive_client, (ACCESS, 1), {}),
    ("services.add_service", services, services.add_service, (ACCESS, "Ulkoilu"), {}),
    ("services.update_service", services, services.update_service, (ACCESS, 1, {"name": "Ulkoilu"}), {}),
    ("trips.add_trip", trips, trips.add_trip, (ACCESS, 1, "Koti", "Kauppa"), {}),
    ("trips.update_trip", trips, trips.update_trip, (ACCESS, 1, {"destination": "Kauppa"}), {}),
    ("trips.delete_trip", trips, trips.delete_trip, (ACCESS, 1), {}),
    (
        "expenses.add_expense",
        expenses,
        expenses.add_expense,
        (ACCESS, date(2026, 11, 18), Decimal("35.80"), "company"),
        {},
    ),
    (
        "expenses.update_expense",
        expenses,
        expenses.update_expense,
        (ACCESS, 1, {"amount": Decimal("10.00")}),
        {},
    ),
    ("visit_notes.add_visit_note", visit_notes, visit_notes.add_visit_note, (ACCESS, 1, "Kaupassa käyty"), {}),
    (
        "visit_notes.update_visit_note",
        visit_notes,
        visit_notes.update_visit_note,
        (ACCESS, 1, "Korjattu muistiinpano"),
        {},
    ),
    ("visit_trips.save_visit_trip", visit_trips, visit_trips.save_visit_trip, (ACCESS, 1, THREE_LEGS), {}),
    (
        "visits.add_planned_visit",
        visits,
        visits.add_planned_visit,
        (ACCESS, 1, 1),
        {"planned_week": date(2026, 11, 23)},
    ),
    (
        "visits.add_completed_visit",
        visits,
        visits.add_completed_visit,
        (ACCESS, 1, 1),
        {"completed_date": date(2026, 11, 18)},
    ),
    ("visits.update_visit", visits, visits.update_visit, (ACCESS, 1, {"priority": 1}), {}),
    ("visits.complete_visit", visits, visits.complete_visit, (ACCESS, 1), {}),
    ("visits.cancel_visit", visits, visits.cancel_visit, (ACCESS, 1), {}),
    ("visits.change_visit_worker", visits, visits.change_visit_worker, (ACCESS, 1, 2), {}),
]


def write_call_ids():
    names = []
    for entry in WRITE_CALLS:
        names.append(entry[0])
    return names


@pytest.mark.parametrize("entry", WRITE_CALLS, ids=write_call_ids())
@pytest.mark.parametrize("make_error", [serialization_failure, deadlock])
def test_certain_rollback_runs_the_unit_again_from_authorization(monkeypatch, entry, make_error):
    name, module, function, args, kwargs = entry
    factory = ConnectionFactory()
    authorization = FakeAuthorization([make_error(), StopAfterRetry("second attempt")])
    install(monkeypatch, module, factory, authorization)

    with pytest.raises(StopAfterRetry):
        function(*args, **kwargs)

    # Two attempts, each on its own connection, each starting with the
    # authorization of the actor.
    assert len(factory.connections) == 2
    assert len(authorization.cursors) == 2
    assert authorization.cursors[0].connection is factory.connections[0]
    assert authorization.cursors[1].connection is factory.connections[1]
    for connection in factory.connections:
        assert connection.rolled_back is True
        assert connection.committed is False
        assert connection.closed is True
        # The statement timeout is set before the authorization.
        assert len(connection.statements) == 1
        assert "statement_timeout" in connection.statements[0]


@pytest.mark.parametrize("entry", WRITE_CALLS, ids=write_call_ids())
def test_rollback_on_every_attempt_ends_as_a_certain_rollback(monkeypatch, entry):
    name, module, function, args, kwargs = entry
    factory = ConnectionFactory()
    authorization = FakeAuthorization(
        [serialization_failure(), serialization_failure(), serialization_failure()]
    )
    install(monkeypatch, module, factory, authorization)

    with pytest.raises(TransactionRolledBackError) as caught:
        function(*args, **kwargs)

    # The attempts are bounded, and no driver detail is chained.
    assert len(factory.connections) == 3
    assert caught.value.__cause__ is None
    for connection in factory.connections:
        assert connection.committed is False
        assert connection.closed is True


@pytest.mark.parametrize("entry", WRITE_CALLS, ids=write_call_ids())
def test_other_statement_failure_is_a_rollback_without_retry(monkeypatch, entry):
    name, module, function, args, kwargs = entry
    factory = ConnectionFactory()
    authorization = FakeAuthorization([unknown_commit_error()])
    install(monkeypatch, module, factory, authorization)

    # No COMMIT was sent, so the result is certain: nothing was saved.
    with pytest.raises(TransactionRolledBackError):
        function(*args, **kwargs)

    assert len(factory.connections) == 1
    assert factory.connections[0].rolled_back is True
    assert factory.connections[0].closed is True


@pytest.mark.parametrize("entry", WRITE_CALLS, ids=write_call_ids())
def test_business_error_is_raised_unchanged_without_retry(monkeypatch, entry):
    name, module, function, args, kwargs = entry
    factory = ConnectionFactory()
    denied = OrganizationAccessDeniedError("synthetic denial")
    authorization = FakeAuthorization([denied])
    install(monkeypatch, module, factory, authorization)

    with pytest.raises(OrganizationAccessDeniedError) as caught:
        function(*args, **kwargs)

    assert caught.value is denied
    assert len(factory.connections) == 1
    assert factory.connections[0].rolled_back is True
    assert factory.connections[0].committed is False
    assert factory.connections[0].closed is True


def test_every_direct_commit_of_the_business_services_is_gone():
    # The 19 former commit sites now go through run_protected_transaction.
    for module in (clients, services, trips, expenses, visit_notes, visit_trips, visits):
        with open(module.__file__, encoding="utf-8") as handle:
            source = handle.read()
        assert "connection.commit()" not in source, module.__name__
        assert "connection.rollback()" not in source, module.__name__


# ---------------------------------------------------------------------------
# COMMIT failures: one complete write per service
# ---------------------------------------------------------------------------


def prepare_add_service(monkeypatch):
    insert = CallRecorder([7])
    monkeypatch.setattr(services, "insert_service", insert)
    return services, services.add_service, (ACCESS, "Ulkoilu"), {}, insert, 7


def prepare_archive_client(monkeypatch):
    archive = CallRecorder([True])
    monkeypatch.setattr(clients, "archive_client_record", archive)
    return clients, clients.archive_client, (ACCESS, 1), {}, archive, True


def prepare_delete_trip(monkeypatch):
    delete = CallRecorder([True])
    monkeypatch.setattr(trips, "delete_trip_record", delete)
    return trips, trips.delete_trip, (ACCESS, 1), {}, delete, True


def prepare_add_expense(monkeypatch):
    insert = CallRecorder([11])
    monkeypatch.setattr(expenses, "resolve_owner_id", CallRecorder([1]))
    monkeypatch.setattr(expenses, "insert_expense", insert)
    args = (ACCESS, date(2026, 11, 18), Decimal("35.80"), "company")
    return expenses, expenses.add_expense, args, {}, insert, 11


def prepare_update_visit_note(monkeypatch):
    update = CallRecorder([True])
    monkeypatch.setattr(visit_notes, "update_visit_note_record", update)
    args = (ACCESS, 1, "Korjattu muistiinpano")
    return visit_notes, visit_notes.update_visit_note, args, {}, update, True


def prepare_save_visit_trip(monkeypatch):
    update = CallRecorder([None])
    monkeypatch.setattr(visit_trips, "select_visit_status_for_update", CallRecorder(["planned"]))
    monkeypatch.setattr(visit_trips, "delete_visit_trip_legs", CallRecorder([None]))
    monkeypatch.setattr(visit_trips, "insert_visit_trip_leg", CallRecorder([None]))
    monkeypatch.setattr(visit_trips, "update_visit_distance", update)
    return visit_trips, visit_trips.save_visit_trip, (ACCESS, 1, THREE_LEGS), {}, update, True


def prepare_cancel_visit(monkeypatch):
    cancel = CallRecorder([True])
    monkeypatch.setattr(visits, "cancel_visit_record", cancel)
    return visits, visits.cancel_visit, (ACCESS, 1), {}, cancel, True


COMPLETE_WRITES = [
    prepare_add_service,
    prepare_archive_client,
    prepare_delete_trip,
    prepare_add_expense,
    prepare_update_visit_note,
    prepare_save_visit_trip,
    prepare_cancel_visit,
]


def complete_write_ids():
    names = []
    for prepare in COMPLETE_WRITES:
        names.append(prepare.__name__[len("prepare_"):])
    return names


@pytest.mark.parametrize("prepare", COMPLETE_WRITES, ids=complete_write_ids())
def test_write_commits_once_and_returns_the_result(monkeypatch, prepare):
    module, function, args, kwargs, last_write, expected = prepare(monkeypatch)
    factory = ConnectionFactory()
    authorization = FakeAuthorization([])
    install(monkeypatch, module, factory, authorization)

    assert function(*args, **kwargs) == expected

    assert len(factory.connections) == 1
    assert factory.connections[0].committed is True
    assert factory.connections[0].closed is True
    assert len(last_write.calls) == 1


@pytest.mark.parametrize("prepare", COMPLETE_WRITES, ids=complete_write_ids())
@pytest.mark.parametrize("make_error", [serialization_failure, deadlock])
def test_conflict_at_commit_runs_the_whole_unit_again(monkeypatch, prepare, make_error):
    module, function, args, kwargs, last_write, expected = prepare(monkeypatch)
    factory = ConnectionFactory(commit_errors=[make_error()])
    authorization = FakeAuthorization([])
    install(monkeypatch, module, factory, authorization)

    assert function(*args, **kwargs) == expected

    # The conflict of the first COMMIT is a certain rollback: the second
    # attempt authorizes again and repeats every write on a new connection.
    assert len(factory.connections) == 2
    assert factory.connections[0].committed is False
    assert factory.connections[1].committed is True
    assert len(authorization.cursors) == 2
    assert authorization.cursors[1].connection is factory.connections[1]
    assert len(last_write.calls) == 2
    for connection in factory.connections:
        assert connection.closed is True


@pytest.mark.parametrize("prepare", COMPLETE_WRITES, ids=complete_write_ids())
def test_unknown_commit_result_is_never_retried(monkeypatch, prepare):
    module, function, args, kwargs, last_write, expected = prepare(monkeypatch)
    factory = ConnectionFactory(commit_errors=[unknown_commit_error()])
    authorization = FakeAuthorization([])
    install(monkeypatch, module, factory, authorization)

    with pytest.raises(CommitUnknownError) as caught:
        function(*args, **kwargs)

    # The transaction may have been saved: no second attempt, no second
    # COMMIT, and the error stays "outcome unknown" without driver detail.
    assert len(factory.connections) == 1
    assert len(authorization.cursors) == 1
    assert len(last_write.calls) == 1
    assert factory.connections[0].closed is True
    assert caught.value.__cause__ is None


@pytest.mark.parametrize("prepare", COMPLETE_WRITES, ids=complete_write_ids())
def test_conflict_at_every_commit_ends_as_a_certain_rollback(monkeypatch, prepare):
    module, function, args, kwargs, last_write, expected = prepare(monkeypatch)
    errors = [serialization_failure(), serialization_failure(), serialization_failure()]
    factory = ConnectionFactory(commit_errors=errors)
    authorization = FakeAuthorization([])
    install(monkeypatch, module, factory, authorization)

    with pytest.raises(TransactionRolledBackError):
        function(*args, **kwargs)

    assert len(factory.connections) == 3
    for connection in factory.connections:
        assert connection.committed is False


# ---------------------------------------------------------------------------
# Values read in a failed attempt are never used by the next attempt
# ---------------------------------------------------------------------------


def patch_new_visit_reads(monkeypatch, service_rates):
    monkeypatch.setattr(visits, "resolve_owner_id", CallRecorder([1]))
    monkeypatch.setattr(visits, "select_client", CallRecorder([{"archived_at": None}]))
    rates = []
    for rate in service_rates:
        rates.append({"default_hourly_rate": rate})
    select = CallRecorder(rates)
    monkeypatch.setattr(visits, "select_service", select)
    return select


@pytest.mark.parametrize(
    "function, kwargs",
    [
        (visits.add_planned_visit, {"planned_week": date(2026, 11, 23)}),
        (visits.add_completed_visit, {"completed_date": date(2026, 11, 18)}),
    ],
)
def test_new_visit_rate_is_read_again_in_every_attempt(monkeypatch, function, kwargs):
    select = patch_new_visit_reads(monkeypatch, [Decimal("30.00"), Decimal("45.00")])
    insert = CallRecorder([serialization_failure(), 5])
    monkeypatch.setattr(visits, "insert_visit", insert)
    factory = ConnectionFactory()
    install(monkeypatch, visits, factory, FakeAuthorization([]))

    assert function(ACCESS, 1, 1, **kwargs) == 5

    # The rate read in the failed attempt (30.00) is not kept: the second
    # attempt reads the service again and stores the current rate.
    assert len(select.calls) == 2
    assert insert.calls[0][1]["price"] == Decimal("30.00")
    assert insert.calls[1][1]["price"] == Decimal("45.00")


def test_given_visit_rate_is_used_in_every_attempt_without_a_read(monkeypatch):
    select = patch_new_visit_reads(monkeypatch, [Decimal("30.00")])
    insert = CallRecorder([serialization_failure(), 5])
    monkeypatch.setattr(visits, "insert_visit", insert)
    install(monkeypatch, visits, ConnectionFactory(), FakeAuthorization([]))

    visits.add_planned_visit(
        ACCESS, 1, 1, planned_week=date(2026, 11, 23), price=Decimal("50.00")
    )

    assert select.calls == []
    assert insert.calls[0][1]["price"] == Decimal("50.00")
    assert insert.calls[1][1]["price"] == Decimal("50.00")


def test_completion_day_is_chosen_again_in_every_attempt(monkeypatch):
    first_visit = {"status": "planned", "planned_date": date(2020, 1, 20), "planned_at": None}
    second_visit = {"status": "planned", "planned_date": date(2020, 1, 21), "planned_at": None}
    monkeypatch.setattr(visits, "select_visit", CallRecorder([first_visit, second_visit]))
    record = CallRecorder([serialization_failure(), True])
    monkeypatch.setattr(visits, "complete_visit_record", record)
    install(monkeypatch, visits, ConnectionFactory(), FakeAuthorization([]))

    assert visits.complete_visit(ACCESS, 1) is True

    # Positional argument 4 is the completion day. The days are in the past,
    # so the test does not depend on the clock.
    assert record.calls[0][0][4] == date(2020, 1, 20)
    assert record.calls[1][0][4] == date(2020, 1, 21)


def test_schedule_changes_of_a_failed_attempt_are_not_kept(monkeypatch):
    planned_visit = {"status": "planned"}
    monkeypatch.setattr(visits, "select_visit", CallRecorder([planned_visit]))
    first_schedule = (date(2026, 12, 14), date(2026, 12, 15), None)
    second_schedule = (date(2026, 12, 21), date(2026, 12, 22), None)
    monkeypatch.setattr(
        visits, "resolve_planned_schedule", CallRecorder([first_schedule, second_schedule])
    )
    record = CallRecorder([serialization_failure(), True])
    monkeypatch.setattr(visits, "update_visit_record", record)
    install(monkeypatch, visits, ConnectionFactory(), FakeAuthorization([]))

    changes = {"priority": 1, "planned_date": date(2026, 12, 15)}
    assert visits.update_visit(ACCESS, 1, changes) is True

    # Argument 4 is the dictionary of changes of the attempt. Each attempt
    # gets its own copy with its own schedule.
    first_changes = record.calls[0][0][4]
    second_changes = record.calls[1][0][4]
    assert first_changes is not second_changes
    assert first_changes["planned_date"] == date(2026, 12, 15)
    assert second_changes["planned_date"] == date(2026, 12, 22)
    assert second_changes["planned_week"] == date(2026, 12, 21)
    assert second_changes["priority"] == 1
    # The caller's dictionary is never changed.
    assert changes == {"priority": 1, "planned_date": date(2026, 12, 15)}


# ---------------------------------------------------------------------------
# Business errors after the authorization, and an early "not found" return
# ---------------------------------------------------------------------------


def test_admin_check_after_authorization_is_raised_unchanged_without_retry(monkeypatch):
    insert = CallRecorder([7])
    monkeypatch.setattr(services, "insert_service", insert)
    factory = ConnectionFactory()
    authorization = FakeAuthorization([], role="worker")
    install(monkeypatch, services, factory, authorization)

    with pytest.raises(AdminRequiredError):
        services.add_service(ACCESS, "Ulkoilu")

    assert len(factory.connections) == 1
    assert factory.connections[0].rolled_back is True
    assert factory.connections[0].committed is False
    assert insert.calls == []


def test_validation_error_inside_the_unit_rolls_back_the_earlier_writes(monkeypatch):
    # The status check fails after the authorization: nothing of the unit is
    # committed and the error reaches the caller unchanged.
    monkeypatch.setattr(visit_trips, "select_visit_status_for_update", CallRecorder(["cancelled"]))
    delete = CallRecorder([None])
    monkeypatch.setattr(visit_trips, "delete_visit_trip_legs", delete)
    factory = ConnectionFactory()
    install(monkeypatch, visit_trips, factory, FakeAuthorization([]))

    with pytest.raises(InputValidationError):
        visit_trips.save_visit_trip(ACCESS, 1, THREE_LEGS)

    assert len(factory.connections) == 1
    assert factory.connections[0].rolled_back is True
    assert factory.connections[0].committed is False
    assert delete.calls == []


def test_error_of_a_later_write_is_raised_unchanged_after_a_rollback(monkeypatch):
    error = RuntimeError("synthetic repository failure")
    monkeypatch.setattr(visits, "cancel_visit_record", CallRecorder([error]))
    factory = ConnectionFactory()
    install(monkeypatch, visits, factory, FakeAuthorization([]))

    with pytest.raises(RuntimeError) as caught:
        visits.cancel_visit(ACCESS, 1)

    assert caught.value is error
    assert len(factory.connections) == 1
    assert factory.connections[0].rolled_back is True
    assert factory.connections[0].committed is False


def test_early_not_found_return_commits_the_unit(monkeypatch):
    # The unit ends normally, so the runner commits it (with the fence write
    # of the authorization). Nothing else was written.
    monkeypatch.setattr(expenses, "select_expense_for_update", CallRecorder([None]))
    update = CallRecorder([True])
    monkeypatch.setattr(expenses, "update_expense_record", update)
    factory = ConnectionFactory()
    install(monkeypatch, expenses, factory, FakeAuthorization([]))

    assert expenses.update_expense(ACCESS, 1, {"amount": Decimal("10.00")}) is False

    assert len(factory.connections) == 1
    assert factory.connections[0].committed is True
    assert update.calls == []
