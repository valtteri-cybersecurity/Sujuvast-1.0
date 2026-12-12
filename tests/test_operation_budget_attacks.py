"""Independent attack tests of the per-operation time budget (SEC-V1-04D-R4B, H2).

The finding: the transaction runners bounded each lock wait only. Unbounded
were the number of waits of one transaction, a slow statement, the connect of
every attempt (10 s times 3), the pause between attempts and the number of
transactions of one request. The remediation is ONE budget per operation on
the monotonic clock (carelog/config/operation_budget.py). It decides the
connect timeout, whether a new attempt may start, whether a pause may be slept,
a transaction-local statement_timeout that the runner arms first and the
repository arms again after 250 ms, and whether the COMMIT may be sent.

Each test says what it is:

[real DB]          the real application roles and a real lock, with an injected
                   short budget (the constants of the budget are shortened by
                   monkeypatch so that a test runs in about two seconds), or the
                   production constants where the test says so.
[fault injection]  a recording fake connection and an injected monotonic clock
                   (FakeMonotonic), so the time of the budget is moved without
                   waiting for it. All fake times are binary fractions, so the
                   arithmetic is exact.

The tests assert the real final database state wherever a database is used.
Not testable here: the timing of a real TCP black hole in the kernel (the
keepalive and tcp_user_timeout arguments are asserted, their effect on a
black-holed socket is an unverified infrastructure requirement).

A test that fails here shows a real weakness: do not weaken the test.
"""

import time
from pathlib import Path

import psycopg
import pytest

from carelog.config import operation_budget
from carelog.config.operation_budget import OperationBudget
from carelog.config.operation_budget import OperationBudgetExceededError
from carelog.config.operation_budget import get_current_budget
from carelog.config.operation_budget import get_request_budget_seconds
from carelog.config.operation_budget import install_budget
from carelog.config.operation_budget import remove_budget
from carelog.database import postgres_connection
from carelog.database.repositories import auth_statement
from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.database.repositories.auth_statement import execute_auth_statement
from carelog.database.repositories.bump_account_fence import bump_account_fence
from carelog.database.repositories.bump_user_authorization_fences import (
    bump_user_authorization_fences,
)
from carelog.database.repositories.lock_membership_fence import lock_membership_fence
from carelog.database.repositories.revoke_session_by_digest import revoke_session_by_digest
from carelog.database.repositories.set_local_lock_timeout import set_local_lock_timeout
from carelog.database.repositories.set_local_statement_timeout import (
    set_local_statement_timeout,
)
from carelog.security import account_activation
from carelog.security import password_authentication
from carelog.security import postgres_rate_limit_store
from carelog.security import rate_limit_policy
from carelog.security import session_service
from carelog.security.lifecycle_support import LifecycleUnavailableError
from carelog.security.operator_commands import OperatorCommands
from carelog.security.password_authentication import AuthenticationUnavailableError
from carelog.security.rate_limiter import StoreUnavailableError
from carelog.security.session_service import SessionCommitUnknownError
from carelog.security.session_service import SessionUnavailableError
from carelog.security.token_transport import require_safe_token_transport
from carelog.security.tokens import hash_token
from carelog.services import authorization
from carelog.services.exceptions import OrganizationAccessDeniedError
from carelog.services.exceptions import TransactionRolledBackError
from tests.api.auth_http_support import Browser
from tests.api.auth_http_support import app_database
from tests.api.auth_http_support import http_env
from tests.api.auth_http_support import runtime_roles
from tests.api.test_lifecycle_api import REDEEM_PATH
from tests.api.test_lifecycle_api import invite_new_address
from tests.api.test_lifecycle_api import redeem_body
from tests.api.test_lifecycle_api import setting
from tests.api.test_lifecycle_api import sign_in
from tests.budget_attack_support import LONG_BOUND_MS
from tests.budget_attack_support import FakeMonotonic
from tests.budget_attack_support import get_session_id
from tests.lifecycle_attack_support import changed_tables
from tests.lifecycle_attack_support import database_snapshot
from tests.lifecycle_attack_support import definer_lab
from tests.lifecycle_attack_support import hold_account_fence
from tests.lifecycle_attack_support import join_workers
from tests.lifecycle_attack_support import start_worker
from tests.test_account_lifecycle_repositories import scalar
from tests.test_rate_limit_store import END_OF_HOUR
from tests.test_rate_limit_store import make_counter
from tests.test_rate_limit_store import make_request
from tests.test_production_config import install_connect_recorder
from tests.test_production_config import use_development_env_file
from tests.test_auth_fresh_clock_attacks import MembershipFenceHolder
from tests.test_auth_lock_bound_attacks import DEADLOCK_DETECTED
from tests.test_auth_lock_bound_attacks import LOCK_NOT_AVAILABLE
from tests.test_auth_lock_bound_attacks import SERIALIZATION_FAILURE
from tests.test_auth_lock_bound_attacks import HolderStatement
from tests.test_auth_lock_bound_attacks import assert_backends_gone
from tests.test_auth_lock_bound_attacks import trace_wrap
from tests.test_auth_lock_bound_attacks import wait_for_waiters

# Keeps the imported fixtures in the namespace of this module
FIXTURES = (app_database, definer_lab, http_env, runtime_roles, setting)

QUERY_CANCELED = "57014"

# The shortened constants of the [real DB] tests
SHORT_RESERVE_MS = 200
SHORT_MINIMUM_ATTEMPT_MS = 500


# HELPERS: THE RECORDING FAKE DATABASE [fault injection]


class RecordingCursor:
    def __init__(self, connection):
        self.connection = connection

    def __enter__(self):
        return self

    def __exit__(self, error_type, error, traceback):
        return False

    def execute(self, query, params=()):
        self.connection.statements.append((str(query), params))
        if self.connection.fail_at is not None:
            if len(self.connection.statements) == self.connection.fail_at:
                raise self.connection.statement_error

    def fetchone(self):
        return None


class RecordingConnection:
    def __init__(self, factory):
        self.factory = factory
        self.fail_at = factory.fail_at
        self.statement_error = factory.statement_error
        self.statements = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def cursor(self):
        return RecordingCursor(self)

    def commit(self):
        self.commits += 1
        if self.factory.clock is not None:
            self.factory.clock.advance(self.factory.commit_cost)
        if self.factory.commit_error is not None:
            raise self.factory.commit_error

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


class RecordingFactory:
    # A connection factory. attempts counts every call, also a failed connect.
    # connect_cost moves the injected clock like a slow connect.
    def __init__(
        self,
        clock=None,
        connect_cost=0,
        connect_error=None,
        commit_error=None,
        commit_cost=0,
        fail_at=None,
        statement_error=None,
    ):
        self.clock = clock
        self.connect_cost = connect_cost
        self.connect_error = connect_error
        self.commit_error = commit_error
        self.commit_cost = commit_cost
        self.fail_at = fail_at
        self.statement_error = statement_error
        self.attempts = 0
        self.connections = []

    def __call__(self):
        self.attempts += 1
        if self.clock is not None:
            self.clock.advance(self.connect_cost)
        if self.connect_error is not None:
            raise self.connect_error
        connection = RecordingConnection(self)
        self.connections.append(connection)
        return connection

    def all_closed(self):
        for connection in self.connections:
            if not connection.closed:
                return False
        return True


def new_budget(seconds, clock):
    return OperationBudget(seconds, monotonic=clock)


def advancing_work(clock, seconds, commit=True):
    # A work function that uses up time and then asks for the commit
    def work(cursor):
        clock.advance(seconds)
        return ("done", commit)

    return work


def plain_work(clock, seconds):
    # A work function of the business runner: it returns the result only, the
    # runner always commits
    def work(cursor):
        clock.advance(seconds)
        return "done"

    return work


def failing_work(clock, seconds, error):
    # A work function that uses up time and then fails with a database error
    def work(cursor):
        clock.advance(seconds)
        raise error

    return work


def full_fraction():
    return 1.0


def run_runner(factory, work, attempts=3, pauses=None):
    # The real transaction runner of the session service. The pauses are
    # recorded and not slept.
    if pauses is None:
        pauses = []

    def record_pause(seconds):
        pauses.append(seconds)

    return session_service._run_with_retries(
        factory, work, attempts, sleep=record_pause, random_fraction=full_fraction
    )


def run_under_budget(budget, function, *arguments, **keywords):
    # The budget is installed in the calling context and removed in every case
    token = install_budget(budget)
    try:
        return function(*arguments, **keywords)
    finally:
        remove_budget(token)


def armed_values(connection):
    # The statement timeouts (in ms) that the runner or a repository armed on
    # a connection, in order
    values = []
    for query, params in connection.statements:
        if "set_config('statement_timeout'" in query:
            text = params[0]
            assert text.endswith("ms")
            values.append(int(text[: len(text) - 2]))
    return values


# A. THE BUDGET ITSELF [fault injection]


def test_the_constants_of_the_budget_and_their_relations():
    assert operation_budget.USER_OPERATION_BUDGET_SECONDS == 20
    assert operation_budget.HTTP_RESPONSE_MARGIN_SECONDS == 10
    assert operation_budget.DEFAULT_OPERATION_BUDGET_SECONDS == 20
    assert operation_budget.OPERATOR_OPERATION_BUDGET_SECONDS == 30
    assert operation_budget.COMMIT_RESERVE_MS == 2000
    assert operation_budget.MINIMUM_ATTEMPT_MS == 4000
    assert operation_budget.MINIMUM_REQUEST_BUDGET_SECONDS == 5
    assert operation_budget.STATEMENT_REARM_AFTER_MS == 250
    assert operation_budget.BUSINESS_STATEMENT_TIMEOUT_MS == 4000
    assert operation_budget.CONNECT_WORK_MS == 1000
    assert operation_budget.MINIMUM_CONNECT_TIMEOUT_SECONDS == 2
    # A new attempt needs the libpq connect floor and the commit reserve (the
    # work of the connect is not added): admitted with exactly this much it
    # may get no statement time and then ends as a certain rollback
    least = (
        operation_budget.MINIMUM_CONNECT_TIMEOUT_SECONDS * 1000
        + operation_budget.COMMIT_RESERVE_MS
    )
    assert operation_budget.MINIMUM_ATTEMPT_MS == least
    # The smallest request budget is larger than the attempt minimum, so the
    # first attempt of a request always has time left for its work
    assert (
        operation_budget.MINIMUM_REQUEST_BUDGET_SECONDS * 1000
        > operation_budget.MINIMUM_ATTEMPT_MS
    )
    assert (
        get_request_budget_seconds(15) == operation_budget.MINIMUM_REQUEST_BUDGET_SECONDS
    )
    # A business statement ends before a revocation gives up waiting for it
    assert (
        operation_budget.BUSINESS_STATEMENT_TIMEOUT_MS < session_service.FENCE_LOCK_TIMEOUT_MS
    )
    # The budget of a request ends before its HTTP deadline by the margin
    assert get_request_budget_seconds(30) + operation_budget.HTTP_RESPONSE_MARGIN_SECONDS <= 30


@pytest.mark.parametrize(
    "http_timeout, expected",
    [
        (120, 20),
        (30, 20),
        (30 - 1, 19),
        (25, 15),
        (16, 6),
        (15, 5),
        # Below the smallest request budget the result is 0: the request is
        # refused before any connection
        (14, 0),
        (11, 0),
        (10, 0),
        (5, 0),
        (1, 0),
    ],
)
def test_the_budget_of_a_request_is_the_http_timeout_minus_the_margin(http_timeout, expected):
    assert get_request_budget_seconds(http_timeout) == expected


def test_a_budget_only_shrinks():
    clock = FakeMonotonic()
    budget = new_budget(20, clock)
    assert budget.remaining_ms() == 20000

    clock.advance(4)
    assert budget.remaining_ms() == 16000
    budget.expire()
    assert budget.remaining_ms() == 0
    # Nothing makes it longer again
    assert budget.allows_new_attempt() is False
    with pytest.raises(OperationBudgetExceededError):
        budget.get_statement_timeout_ms()
    with pytest.raises(OperationBudgetExceededError):
        budget.require_time_for_commit()
    clock.now = 0.0
    assert budget.remaining_ms() == 0


def test_a_new_attempt_needs_the_minimum_and_a_statement_needs_more_than_the_reserve():
    clock = FakeMonotonic()
    minimum_seconds = operation_budget.MINIMUM_ATTEMPT_MS / 1000
    budget = new_budget(minimum_seconds, clock)
    assert budget.allows_new_attempt() is True
    # The statement time is the time left minus the commit reserve
    assert (
        budget.get_statement_timeout_ms()
        == operation_budget.MINIMUM_ATTEMPT_MS - operation_budget.COMMIT_RESERVE_MS
    )

    clock.advance(0.0078125)
    assert budget.allows_new_attempt() is False

    clock.now = 1000.0
    short = new_budget(2, clock)
    with pytest.raises(OperationBudgetExceededError):
        short.get_statement_timeout_ms()
    assert short.remaining_ms() == 2000
    # The commit may still be sent while any time is left
    short.require_time_for_commit()


@pytest.mark.parametrize(
    "seconds, expected",
    [(20, 10), (12, 9), (6, 3), (3.5, 2), (0, 2)],
)
def test_the_connect_timeout_is_derived_from_the_budget_with_a_floor_of_two_seconds(
    seconds, expected
):
    budget = new_budget(seconds, FakeMonotonic())

    assert budget.get_connect_timeout_seconds(10) == expected


def test_the_budget_validates_its_arguments():
    for bad in (-1, True, "20", None, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            OperationBudget(bad)
    with pytest.raises(ValueError):
        OperationBudget(5, monotonic=None)
    with pytest.raises(TypeError):
        install_budget("not a budget")


def test_the_statement_timeout_is_armed_again_only_after_250_ms_and_only_on_its_cursor():
    clock = FakeMonotonic()
    budget = new_budget(20, clock)
    cursor = object()
    other_cursor = object()
    token = install_budget(budget)
    guard_token = operation_budget.install_statement_guard()
    try:
        # Not armed yet, other cursor, and no re-arm inside the limit
        assert operation_budget.get_rearm_timeout_ms(cursor) is None
        operation_budget.note_statement_timeout_armed(cursor)
        assert operation_budget.get_rearm_timeout_ms(cursor) is None
        clock.advance(0.25)
        assert operation_budget.get_rearm_timeout_ms(cursor) is None
        # Past the limit: the new value is the time that is left minus the
        # reserve, and the cursor of the arming only
        clock.advance(0.125)
        assert operation_budget.get_rearm_timeout_ms(cursor) == 17625
        assert operation_budget.get_rearm_timeout_ms(other_cursor) is None
        # With no time left it raises instead of arming
        clock.advance(19)
        with pytest.raises(OperationBudgetExceededError):
            operation_budget.get_rearm_timeout_ms(cursor)
    finally:
        operation_budget.remove_statement_guard(guard_token)
        remove_budget(token)

    assert get_current_budget() is None
    assert operation_budget.get_rearm_timeout_ms(cursor) is None


# B. THE RUNNER UNDER AN INJECTED BUDGET [fault injection]


def test_the_runner_arms_the_statement_timeout_first_from_the_budget():
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)

    def work(cursor):
        execute_auth_statement(cursor, "SELECT 1", ())
        return ("done", True)

    value = run_under_budget(new_budget(20, clock), run_runner, factory, work)

    assert value == "done"
    statements = factory.connections[0].statements
    assert len(statements) == 2
    assert "set_config('statement_timeout'" in statements[0][0]
    assert statements[0][1] == ("18000ms",)
    assert statements[1][0] == "SELECT 1"
    assert factory.connections[0].commits == 1
    assert factory.all_closed()


def test_the_connect_time_is_taken_from_the_statement_timeout():
    clock = FakeMonotonic()
    factory = RecordingFactory(clock, connect_cost=3)

    run_under_budget(new_budget(20, clock), run_runner, factory, advancing_work(clock, 0))

    assert armed_values(factory.connections[0]) == [15000]


def test_a_runner_without_an_ambient_budget_makes_its_own_and_removes_it():
    factory = RecordingFactory()
    seen = []

    def work(cursor):
        seen.append(get_current_budget())
        return ("done", False)

    assert get_current_budget() is None
    run_runner(factory, work)

    assert get_current_budget() is None
    assert len(seen) == 1
    assert seen[0] is not None
    # The default budget is 20 s: the arming is close to 18 s
    armed = armed_values(factory.connections[0])
    assert len(armed) == 1
    assert 17000 <= armed[0] <= 18000


def test_a_failed_call_leaves_no_budget_behind():
    factory = RecordingFactory(connect_error=psycopg.OperationalError("synthetic"))

    with pytest.raises(SessionUnavailableError):
        run_runner(factory, advancing_work(FakeMonotonic(), 0))

    assert get_current_budget() is None


@pytest.mark.parametrize("advance, statements", [(0.125, 3), (0.25, 3), (0.375, 4)])
def test_the_statement_timeout_is_armed_again_by_the_repository_after_250_ms(
    advance, statements
):
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)

    def work(cursor):
        execute_auth_statement(cursor, "SELECT 1", ())
        clock.advance(advance)
        execute_auth_statement(cursor, "SELECT 2", ())
        return ("done", True)

    run_under_budget(new_budget(20, clock), run_runner, factory, work)

    recorded = factory.connections[0].statements
    assert len(recorded) == statements
    if statements == 4:
        # arm, SELECT 1, arm again with the shorter time, SELECT 2
        assert armed_values(factory.connections[0]) == [18000, 17625]
        assert recorded[2][1] == ("17625ms",)
        assert recorded[3][0] == "SELECT 2"
    else:
        # arm, SELECT 1, SELECT 2: the arming is younger than the limit
        assert armed_values(factory.connections[0]) == [18000]


def test_no_statement_is_sent_when_only_the_commit_reserve_is_left():
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)

    def work(cursor):
        clock.advance(18.5)
        execute_auth_statement(cursor, "SELECT must_not_be_sent", ())
        return ("done", True)

    with pytest.raises(SessionUnavailableError) as raised:
        run_under_budget(new_budget(20, clock), run_runner, factory, work)

    # A certain rollback: nothing was committed, and the statement was not sent
    assert raised.value.code == session_service.UNAVAILABLE_BUDGET
    connection = factory.connections[0]
    assert len(connection.statements) == 1
    assert "set_config('statement_timeout'" in connection.statements[0][0]
    assert connection.commits == 0
    assert factory.all_closed()
    assert factory.attempts == 1


def test_no_commit_is_sent_when_the_budget_is_used_up():
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)

    with pytest.raises(SessionUnavailableError) as raised:
        run_under_budget(
            new_budget(20, clock), run_runner, factory, advancing_work(clock, 25)
        )

    assert raised.value.code == session_service.UNAVAILABLE_BUDGET
    assert factory.connections[0].commits == 0
    assert factory.all_closed()
    # The work is not run again: this is no definite rollback to retry
    assert factory.attempts == 1


def test_the_commit_is_sent_while_time_is_left_even_inside_the_reserve():
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)

    value = run_under_budget(
        new_budget(20, clock), run_runner, factory, advancing_work(clock, 19)
    )

    assert value == "done"
    assert factory.connections[0].commits == 1


def test_a_commit_that_returns_is_a_success_even_if_the_deadline_passed_meanwhile():
    clock = FakeMonotonic()
    factory = RecordingFactory(clock, commit_cost=30)

    value = run_under_budget(
        new_budget(20, clock), run_runner, factory, advancing_work(clock, 1)
    )

    assert value == "done"
    assert factory.connections[0].commits == 1


@pytest.mark.parametrize("case", ["too little time", "expired", "zero"])
def test_a_new_attempt_is_refused_without_a_connection_when_less_than_the_minimum_is_left(
    case
):
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)
    if case == "too little time":
        # A quarter of a second below the minimum attempt time
        budget = new_budget(operation_budget.MINIMUM_ATTEMPT_MS / 1000 - 0.25, clock)
    elif case == "expired":
        budget = new_budget(20, clock)
        budget.expire()
    else:
        budget = new_budget(0, clock)

    with pytest.raises(SessionUnavailableError) as raised:
        run_under_budget(budget, run_runner, factory, advancing_work(clock, 0))

    assert raised.value.code == session_service.UNAVAILABLE_BUDGET
    # State 1 of the outcome model: nothing was started
    assert factory.attempts == 0


def test_exactly_the_minimum_attempt_time_still_starts_an_attempt():
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)
    minimum = operation_budget.MINIMUM_ATTEMPT_MS
    reserve = operation_budget.COMMIT_RESERVE_MS

    value = run_under_budget(
        new_budget(minimum / 1000, clock), run_runner, factory, advancing_work(clock, 0)
    )

    assert value == "done"
    assert factory.attempts == 1
    assert armed_values(factory.connections[0]) == [minimum - reserve]


def test_the_smallest_budget_of_a_request_starts_an_attempt_with_time_for_its_statements():
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)
    seconds = operation_budget.MINIMUM_REQUEST_BUDGET_SECONDS

    value = run_under_budget(
        new_budget(seconds, clock), run_runner, factory, advancing_work(clock, 0)
    )

    assert value == "done"
    assert factory.attempts == 1
    # The time left minus the commit reserve: more than the attempt minimum
    # alone would leave
    assert armed_values(factory.connections[0]) == [
        seconds * 1000 - operation_budget.COMMIT_RESERVE_MS
    ]
    assert armed_values(factory.connections[0])[0] > (
        operation_budget.MINIMUM_ATTEMPT_MS - operation_budget.COMMIT_RESERVE_MS
    )


def test_retries_share_one_budget_and_stop_when_it_is_used_up():
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)
    pauses = []
    budgets = []

    def work(cursor):
        budgets.append(get_current_budget())
        clock.advance(3)
        raise psycopg.errors.SerializationFailure("synthetic")

    with pytest.raises(SessionUnavailableError) as raised:
        run_under_budget(new_budget(12, clock), run_runner, factory, work, 5, pauses)

    # Three attempts of 3 s each: the fourth would start with 3 s left
    assert raised.value.code == session_service.UNAVAILABLE_BUDGET
    assert factory.attempts == 3
    assert pauses == pytest.approx([0.02, 0.04])
    # One budget object for all attempts (a retry never resets it), and each
    # attempt armed less time than the one before
    assert budgets[0] is budgets[1]
    assert budgets[1] is budgets[2]
    values = []
    for connection in factory.connections:
        values.extend(armed_values(connection))
    assert values == [10000, 7000, 4000]


def test_the_budget_can_be_used_up_between_two_attempts_and_no_second_connection_is_made():
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)
    pauses = []
    error = psycopg.errors.DeadlockDetected("synthetic")
    # The first attempt works for 2 s and leaves one second less than the
    # attempt minimum, before any pause
    seconds = operation_budget.MINIMUM_ATTEMPT_MS / 1000 + 1

    with pytest.raises(SessionUnavailableError) as raised:
        run_under_budget(
            new_budget(seconds, clock),
            run_runner,
            factory,
            failing_work(clock, 2, error),
            5,
            pauses,
        )

    assert raised.value.code == session_service.UNAVAILABLE_BUDGET
    assert factory.attempts == 1
    assert pauses == []


def test_a_pause_that_would_cross_the_minimum_is_not_slept_and_a_pause_that_fits_is():
    error = psycopg.errors.SerializationFailure("synthetic")

    # The pause of the first retry is 20 ms: a budget of the attempt minimum
    # plus 0.0078125 s minus it is below the minimum
    minimum_seconds = operation_budget.MINIMUM_ATTEMPT_MS / 1000
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)
    pauses = []
    with pytest.raises(SessionUnavailableError) as crossing:
        run_under_budget(
            new_budget(minimum_seconds + 0.0078125, clock),
            run_runner,
            factory,
            failing_work(clock, 0, error),
            3,
            pauses,
        )
    assert crossing.value.code == session_service.UNAVAILABLE_BUDGET
    assert pauses == []
    assert factory.attempts == 1

    # With room the pause is slept and the next attempt runs
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)
    pauses = []
    with pytest.raises(SessionUnavailableError) as fitting:
        run_under_budget(
            new_budget(minimum_seconds + 1.5, clock),
            run_runner,
            factory,
            failing_work(clock, 0, error),
            3,
            pauses,
        )
    # The clock does not move (the pauses are recorded, not slept), so every
    # attempt fits: three attempts, two pauses, and the end is the conflict
    # of an attempt limit, not a budget failure
    assert fitting.value.code == session_service.UNAVAILABLE_CONFLICT
    assert len(pauses) == 2
    assert factory.attempts == 3


@pytest.mark.parametrize(
    "error, retried",
    [
        (psycopg.errors.SerializationFailure("synthetic"), True),
        (psycopg.errors.DeadlockDetected("synthetic"), True),
        (psycopg.errors.LockNotAvailable("synthetic"), False),
        (psycopg.errors.QueryCanceled("synthetic"), False),
        (AuthStatementError("40001"), True),
        (AuthStatementError("40P01"), True),
        (AuthStatementError("55P03"), False),
        (AuthStatementError("57014"), False),
    ],
)
def test_only_a_serialization_failure_and_a_deadlock_are_retried(error, retried):
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)
    pauses = []

    with pytest.raises(SessionUnavailableError) as raised:
        run_under_budget(
            new_budget(20, clock), run_runner, factory, failing_work(clock, 0, error), 3, pauses
        )

    if retried:
        assert factory.attempts == 3
        assert len(pauses) == 2
        assert raised.value.code == session_service.UNAVAILABLE_CONFLICT
    else:
        # A lock timeout and a statement timeout are confirmed rollbacks that
        # are never repeated
        assert factory.attempts == 1
        assert pauses == []
        assert raised.value.code == session_service.UNAVAILABLE_DATABASE
    assert factory.all_closed()
    for connection in factory.connections:
        assert connection.commits == 0


def test_a_connect_failure_is_not_retried_and_a_slow_connect_can_use_up_the_budget():
    clock = FakeMonotonic()
    refused = RecordingFactory(clock, connect_error=psycopg.OperationalError("synthetic"))
    with pytest.raises(SessionUnavailableError) as failure:
        run_under_budget(
            new_budget(20, clock), run_runner, refused, advancing_work(clock, 0)
        )
    assert failure.value.code == session_service.UNAVAILABLE_DATABASE
    assert refused.attempts == 1

    # A connect that takes all the time: nothing is sent on the connection
    clock = FakeMonotonic()
    slow = RecordingFactory(clock, connect_cost=25)
    with pytest.raises(SessionUnavailableError) as used_up:
        run_under_budget(new_budget(20, clock), run_runner, slow, advancing_work(clock, 0))
    assert used_up.value.code == session_service.UNAVAILABLE_BUDGET
    assert slow.attempts == 1
    assert slow.connections[0].statements == []
    assert slow.connections[0].commits == 0
    assert slow.all_closed()


def test_a_network_fault_closes_the_connection_and_is_unknown_only_in_the_commit():
    clock = FakeMonotonic()

    # A fault during a statement: confirmed rollback, one connection, closed
    during = RecordingFactory(
        clock, fail_at=2, statement_error=psycopg.OperationalError("synthetic network fault")
    )

    def work(cursor):
        execute_auth_statement(cursor, "SELECT 1", ())
        return ("done", True)

    with pytest.raises(SessionUnavailableError) as statement:
        run_under_budget(new_budget(20, clock), run_runner, during, work)
    assert type(statement.value) is SessionUnavailableError
    assert statement.value.code == session_service.UNAVAILABLE_DATABASE
    assert during.attempts == 1
    assert during.connections[0].commits == 0
    assert during.all_closed()

    # A fault during the commit: an unknown result, never retried
    in_commit = RecordingFactory(clock, commit_error=psycopg.OperationalError("synthetic"))
    with pytest.raises(SessionCommitUnknownError) as commit:
        run_under_budget(new_budget(20, clock), run_runner, in_commit, work)
    assert commit.value.code == session_service.UNAVAILABLE_COMMIT_UNKNOWN
    assert in_commit.attempts == 1
    assert in_commit.connections[0].commits == 1
    assert in_commit.all_closed()

    # The connection is never reused: two calls, two connections
    clock = FakeMonotonic()
    plain = RecordingFactory(clock)
    for index in range(2):
        run_under_budget(new_budget(20, clock), run_runner, plain, work)
    assert plain.attempts == 2
    assert plain.connections[0] is not plain.connections[1]
    assert plain.all_closed()


def test_the_budget_holds_across_layers_and_a_late_layer_is_refused_without_a_connection():
    clock = FakeMonotonic()
    budget = new_budget(20, clock)
    token = install_budget(budget)
    try:
        # Layer 1: an authentication runner that works for 8 s
        first = RecordingFactory(clock)
        run_runner(first, advancing_work(clock, 8))
        assert armed_values(first.connections[0]) == [18000]
        assert get_current_budget() is budget

        # Layer 2: the business runner of the services. 12 s are left, and the
        # business cap is below that: 4000 ms. It works for 6.75 s.
        second = RecordingFactory(clock)
        authorization.run_protected_transaction(
            second, plain_work(clock, 6.75), 3, time.sleep, full_fraction
        )
        assert second.connections[0].statements[0][1] == ("4000ms",)

        # 5.25 s are left: a new attempt may start, the statement timeout is
        # the time that is left minus the reserve, below the business cap
        third = RecordingFactory(clock)
        authorization.run_protected_transaction(
            third, plain_work(clock, 1.5), 3, time.sleep, full_fraction
        )
        assert third.connections[0].statements[0][1] == ("3250ms",)

        # 3.75 s are left: no layer may start
        refused = RecordingFactory(clock)
        with pytest.raises(SessionUnavailableError) as raised:
            run_runner(refused, advancing_work(clock, 0))
        assert raised.value.code == session_service.UNAVAILABLE_BUDGET
        with pytest.raises(OperationBudgetExceededError):
            authorization.run_protected_transaction(
                refused, plain_work(clock, 0), 3, time.sleep, full_fraction
            )
        assert refused.attempts == 0
        assert get_current_budget() is budget
    finally:
        remove_budget(token)

    assert get_current_budget() is None


def test_the_business_runner_shares_the_budget_between_its_retries():
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)
    pauses = []

    def record_pause(seconds):
        pauses.append(seconds)

    error = psycopg.errors.SerializationFailure("synthetic")

    with pytest.raises(OperationBudgetExceededError):
        run_under_budget(
            new_budget(12, clock),
            authorization.run_protected_transaction,
            factory,
            failing_work(clock, 3, error),
            5,
            record_pause,
            full_fraction,
        )

    # Three attempts, two pauses, then the budget refuses the pause
    assert factory.attempts == 3
    assert len(pauses) == 2
    assert factory.all_closed()
    for connection in factory.connections:
        assert connection.commits == 0


def test_an_operator_command_runs_under_its_own_budget_of_thirty_seconds():
    factory = RecordingFactory()
    seen = []

    def work(cursor):
        seen.append(get_current_budget())
        return ("done", False)

    commands = OperatorCommands(factory)
    value, failure = commands._execute(work)

    assert value == "done"
    assert failure is None
    assert get_current_budget() is None
    assert len(seen) == 1
    armed = armed_values(factory.connections[0])
    assert 27000 <= armed[0] <= 28000


# B2. THE BUSINESS RUNNER, THE READ STEP AND THE RATE LIMIT STORE [fault injection]
#
# Review findings of SEC-V1-04D-R4B: the business runner sends its COMMIT only
# while time is left (m2), and the read step of the password authentication and
# the transaction of the rate limit store start only while a new attempt fits
# into the budget of the operation, else without any connection (m1).


def make_short_budget(case, clock):
    # A budget that cannot admit a new attempt
    if case == "too little time":
        # A quarter of a second below the minimum attempt time
        return new_budget(operation_budget.MINIMUM_ATTEMPT_MS / 1000 - 0.25, clock)
    if case == "expired":
        budget = new_budget(20, clock)
        budget.expire()
        return budget
    return new_budget(0, clock)


def run_business_runner(factory, work, attempts=3, pauses=None):
    # The real business runner of the services. The pauses are recorded and
    # not slept.
    if pauses is None:
        pauses = []

    def record_pause(seconds):
        pauses.append(seconds)

    return authorization.run_protected_transaction(
        factory, work, attempts, record_pause, full_fraction
    )


class RollbackFailingConnection(RecordingConnection):
    # A recording connection whose ROLLBACK fails, as a dead connection does
    def rollback(self):
        self.rollbacks += 1
        raise psycopg.OperationalError("synthetic rollback failure")


class RollbackFailingFactory(RecordingFactory):
    def __call__(self):
        self.attempts += 1
        connection = RollbackFailingConnection(self)
        self.connections.append(connection)
        return connection


def get_membership_fence(cursor, organization_id, user_id):
    return scalar(
        cursor,
        "SELECT fence_version FROM organization_memberships "
        "WHERE organization_id = %s AND user_id = %s",
        (organization_id, user_id),
    )


def test_no_commit_is_sent_by_the_business_runner_when_the_budget_is_used_up():
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)

    with pytest.raises(OperationBudgetExceededError) as raised:
        run_under_budget(
            new_budget(20, clock), run_business_runner, factory, plain_work(clock, 25)
        )

    # A certain rollback: no COMMIT was sent, the transaction was rolled back
    # and the connection was closed. It is never an unknown commit result.
    assert type(raised.value) is OperationBudgetExceededError
    assert not isinstance(raised.value, authorization.CommitUnknownError)
    connection = factory.connections[0]
    assert connection.commits == 0
    assert connection.rollbacks == 1
    assert connection.closed is True
    # The work is not run again: this is no definite rollback to retry
    assert factory.attempts == 1


@pytest.mark.parametrize("ended_by", ["time", "deadline"])
def test_the_business_runner_never_sends_a_commit_after_the_budget_ended(ended_by):
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)
    budget = new_budget(20, clock)

    def work(cursor):
        if ended_by == "time":
            # Exactly the whole budget: nothing is left for the COMMIT
            clock.advance(20)
        else:
            # The HTTP deadline of the request: the middleware ends the budget
            budget.expire()
        return "done"

    with pytest.raises(OperationBudgetExceededError):
        run_under_budget(budget, run_business_runner, factory, work)

    connection = factory.connections[0]
    assert connection.commits == 0
    assert connection.rollbacks == 1
    assert connection.closed is True
    assert factory.attempts == 1


def test_the_business_runner_sends_the_commit_while_time_is_left_even_inside_the_reserve():
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)

    value = run_under_budget(
        new_budget(20, clock), run_business_runner, factory, plain_work(clock, 19)
    )

    assert value == "done"
    assert factory.connections[0].commits == 1
    assert factory.connections[0].rollbacks == 0
    assert factory.all_closed()


def test_a_failed_commit_of_the_business_runner_with_time_left_is_still_an_unknown_outcome():
    # The control of the budget check: a COMMIT that was sent and failed is not
    # a budget failure
    clock = FakeMonotonic()
    factory = RecordingFactory(clock, commit_error=psycopg.OperationalError("synthetic"))

    with pytest.raises(authorization.CommitUnknownError):
        run_under_budget(
            new_budget(20, clock), run_business_runner, factory, plain_work(clock, 1)
        )

    assert factory.attempts == 1
    assert factory.connections[0].commits == 1
    assert factory.all_closed()


def test_a_failing_rollback_does_not_hide_the_budget_error_and_no_commit_is_sent():
    clock = FakeMonotonic()
    factory = RollbackFailingFactory(clock)

    with pytest.raises(OperationBudgetExceededError):
        run_under_budget(
            new_budget(20, clock), run_business_runner, factory, plain_work(clock, 25)
        )

    connection = factory.connections[0]
    assert connection.commits == 0
    assert connection.rollbacks == 1
    assert connection.closed is True
    assert factory.attempts == 1


def test_the_business_runner_rolls_back_a_real_write_when_the_budget_ends_before_the_commit(
    setting
):
    # [real DB] The membership fence is written for real, the budget is used up
    # before the COMMIT: the write is rolled back and the fence is unchanged.
    env = setting.env
    cursor = env.cursor
    organization_id = setting.org
    user_id = setting.member.user_id
    clock = FakeMonotonic()
    before = get_membership_fence(cursor, organization_id, user_id)

    def work(db_cursor):
        assert lock_membership_fence(db_cursor, organization_id, user_id) is True
        # The budget is used up while the transaction is open
        clock.advance(25)
        return "done"

    with pytest.raises(OperationBudgetExceededError):
        run_under_budget(new_budget(20, clock), run_business_runner, env.connect_app, work)

    assert get_membership_fence(cursor, organization_id, user_id) == before

    # The same write with a budget that lasts is committed
    def good_work(db_cursor):
        assert lock_membership_fence(db_cursor, organization_id, user_id) is True
        return "done"

    value = run_under_budget(
        new_budget(20, FakeMonotonic()), run_business_runner, env.connect_app, good_work
    )

    assert value == "done"
    assert get_membership_fence(cursor, organization_id, user_id) == before + 1


@pytest.mark.parametrize("case", ["too little time", "expired", "zero"])
def test_a_read_step_is_refused_without_a_connection_when_less_than_the_minimum_is_left(case):
    # The directory read and the snapshot reads of the password login
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)
    calls = []

    def reader(cursor, argument):
        calls.append(argument)
        return "row"

    with pytest.raises(AuthenticationUnavailableError) as raised:
        run_under_budget(
            make_short_budget(case, clock),
            password_authentication._read_step,
            factory,
            reader,
            "argument",
        )

    # The same generic database failure as every other failure of the read
    assert raised.value.code == password_authentication.UNAVAILABLE_DATABASE
    assert factory.attempts == 0
    assert calls == []
    assert get_current_budget() is None


def test_a_read_step_with_exactly_the_minimum_attempt_time_still_connects_and_arms_its_timeout():
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)
    calls = []
    minimum = operation_budget.MINIMUM_ATTEMPT_MS
    reserve = operation_budget.COMMIT_RESERVE_MS

    def reader(cursor, argument):
        calls.append(argument)
        return "row"

    value = run_under_budget(
        new_budget(minimum / 1000, clock),
        password_authentication._read_step,
        factory,
        reader,
        "argument",
    )

    assert value == "row"
    assert calls == ["argument"]
    assert factory.attempts == 1
    connection = factory.connections[0]
    assert armed_values(connection) == [minimum - reserve]
    # A read writes nothing: it is rolled back, never committed
    assert connection.commits == 0
    assert connection.rollbacks == 1
    assert factory.all_closed()


def test_a_read_step_without_an_ambient_budget_makes_its_own_and_removes_it():
    factory = RecordingFactory()

    def reader(cursor, argument):
        return "row"

    assert get_current_budget() is None
    value = password_authentication._read_step(factory, reader, "argument")

    assert value == "row"
    assert get_current_budget() is None
    assert factory.attempts == 1
    # The default budget is 20 s: the arming is close to 18 s
    armed = armed_values(factory.connections[0])
    assert len(armed) == 1
    assert 17000 <= armed[0] <= 18000


@pytest.mark.parametrize("case", ["too little time", "expired", "zero"])
def test_the_rate_limit_store_is_refused_without_a_connection_when_less_than_the_minimum_is_left(
    case
):
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)
    calls = []

    def work(cursor):
        calls.append("work")
        return ("value", True)

    with pytest.raises(StoreUnavailableError):
        run_under_budget(
            make_short_budget(case, clock),
            postgres_rate_limit_store._run_transaction,
            factory,
            work,
        )

    # Fail closed: no connection, no statement, no work
    assert factory.attempts == 0
    assert calls == []
    assert get_current_budget() is None


def test_the_rate_limit_store_with_exactly_the_minimum_attempt_time_still_connects():
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)

    def work(cursor):
        return ("value", True)

    value = run_under_budget(
        new_budget(operation_budget.MINIMUM_ATTEMPT_MS / 1000, clock),
        postgres_rate_limit_store._run_transaction,
        factory,
        work,
    )

    assert value == "value"
    assert factory.attempts == 1
    assert factory.connections[0].commits == 1
    assert factory.all_closed()


def test_the_rate_limit_store_without_an_installed_budget_behaves_as_before():
    # No default budget is installed for the store: outside of a budgeted
    # operation it opens its connection as it always did.
    factory = RecordingFactory()
    seen = []

    def work(cursor):
        seen.append(get_current_budget())
        return ("value", True)

    assert get_current_budget() is None
    value = postgres_rate_limit_store._run_transaction(factory, work)

    assert value == "value"
    assert seen == [None]
    assert get_current_budget() is None
    assert factory.attempts == 1
    assert factory.connections[0].commits == 1
    assert factory.all_closed()

    # A connect failure is the unavailable error of the store, as before
    refused = RecordingFactory(connect_error=psycopg.OperationalError("synthetic"))
    with pytest.raises(StoreUnavailableError):
        postgres_rate_limit_store._run_transaction(refused, work)
    assert refused.attempts == 1


# B3. THE CERTAIN ROLLBACK OF THE BUSINESS RUNNER [fault injection]
#
# Review finding r1 of SEC-V1-04D-R4B (H3). run_protected_transaction commits
# once, so a database error of its work, or a 40001 or 40P01 of its COMMIT
# after the last attempt, is a certain rollback: nothing was saved. It ends as
# TransactionRolledBackError (API: 503 "Service unavailable"), never as the raw
# driver error (API: "Outcome unknown" for an unsafe request). The error has a
# fixed message and no chained driver error. The same holds for the
# AuthStatementError of the work (a fence write of an authentication
# repository, any SQLSTATE; 40001 and 40P01 are retried while an attempt is
# left). An IntegrityError, every other error and every business error come
# through unchanged. A COMMIT that failed in any other way stays an unknown
# commit result.

# Everything that must never reach the error: SQL, a SQLSTATE and a marker
SECRET_DRIVER_DETAIL = "synthetic detail INSERT INTO users SQLSTATE 57014 SECRET-4417"

# Errors of the work that are never retried: a certain rollback at once
NOT_RETRIED_ERRORS = [
    pytest.param(psycopg.OperationalError, id="OperationalError"),
    pytest.param(psycopg.errors.QueryCanceled, id="QueryCanceled"),
    pytest.param(psycopg.errors.LockNotAvailable, id="LockNotAvailable"),
]

# Definite conflicts: retried, and a certain rollback on the last attempt
CONFLICT_ERRORS = [
    pytest.param(psycopg.errors.SerializationFailure, id="SerializationFailure"),
    pytest.param(psycopg.errors.DeadlockDetected, id="DeadlockDetected"),
]

# The SQLSTATE of an AuthStatementError (the error of an authentication
# repository, which keeps only the SQLSTATE) that is never retried
AUTH_NOT_RETRIED_SQLSTATES = [
    pytest.param("57014", id="57014"),
    pytest.param("55P03", id="55P03"),
    pytest.param("23505", id="23505"),
    pytest.param(None, id="no_sqlstate"),
]

# The SQLSTATE of an AuthStatementError that is a definite conflict: retried
AUTH_CONFLICT_SQLSTATES = [
    pytest.param("40001", id="40001"),
    pytest.param("40P01", id="40P01"),
]

# Errors that the runner re-raises as they are, with the arguments of the error
UNCHANGED_ERRORS = [
    pytest.param(psycopg.errors.UniqueViolation, (SECRET_DRIVER_DETAIL,), id="UniqueViolation"),
    pytest.param(
        psycopg.errors.ForeignKeyViolation, (SECRET_DRIVER_DETAIL,), id="ForeignKeyViolation"
    ),
    pytest.param(psycopg.errors.DataError, (SECRET_DRIVER_DETAIL,), id="DataError"),
    pytest.param(psycopg.errors.SyntaxError, (SECRET_DRIVER_DETAIL,), id="SyntaxError"),
    pytest.param(psycopg.InterfaceError, (SECRET_DRIVER_DETAIL,), id="InterfaceError"),
    pytest.param(OrganizationAccessDeniedError, ("denied",), id="OrganizationAccessDenied"),
    pytest.param(RuntimeError, ("A business error",), id="RuntimeError"),
]


def get_runner_error(clock, factory, work, attempts=3, pauses=None):
    # Runs the business runner under a fresh budget and returns the error that
    # it raises. A runner that returns fails the test.
    try:
        run_under_budget(
            new_budget(20, clock), run_business_runner, factory, work, attempts, pauses
        )
    except Exception as error:
        return error
    pytest.fail("The runner did not raise an error")


def assert_clean_rollback_error(error):
    # The fixed message, and nothing chained: no driver text, SQL or SQLSTATE
    assert type(error) is TransactionRolledBackError
    assert str(error) == authorization.TRANSACTION_ROLLED_BACK
    assert error.args == (authorization.TRANSACTION_ROLLED_BACK,)
    assert error.__cause__ is None
    assert error.__context__ is None
    assert "SECRET-4417" not in repr(error)
    assert QUERY_CANCELED not in repr(error)


def assert_rolled_back_without_commit(connection):
    assert connection.commits == 0
    assert connection.rollbacks == 1
    assert connection.closed is True


def test_the_rolled_back_error_is_its_own_type_that_no_driver_handler_can_take():
    # The API chooses a handler by the class of the error: this one must be
    # neither a driver error (an "Outcome unknown" handler) nor an unknown
    # commit result, and the unknown commit result must not be this one
    assert not issubclass(TransactionRolledBackError, psycopg.Error)
    assert not issubclass(TransactionRolledBackError, authorization.CommitUnknownError)
    assert not issubclass(authorization.CommitUnknownError, TransactionRolledBackError)


@pytest.mark.parametrize("error_type", NOT_RETRIED_ERRORS)
def test_a_database_error_of_the_work_is_a_certain_rollback_with_a_clean_error(error_type):
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)
    pauses = []
    work = failing_work(clock, 0, error_type(SECRET_DRIVER_DETAIL))

    error = get_runner_error(clock, factory, work, pauses=pauses)

    assert_clean_rollback_error(error)
    # Not a definite conflict: no retry and no pause. No COMMIT was sent.
    assert factory.attempts == 1
    assert pauses == []
    assert_rolled_back_without_commit(factory.connections[0])


@pytest.mark.parametrize("attempts", [1, 3])
@pytest.mark.parametrize("error_type", CONFLICT_ERRORS)
def test_a_conflict_of_the_work_on_the_last_attempt_is_a_certain_rollback_with_a_clean_error(
    error_type, attempts
):
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)
    pauses = []
    calls = []

    def work(cursor):
        calls.append("work")
        raise error_type(SECRET_DRIVER_DETAIL)

    error = get_runner_error(clock, factory, work, attempts, pauses)

    assert_clean_rollback_error(error)
    # Every attempt ran the work, the attempt count is the last one, and the
    # pause is slept between attempts only
    assert len(calls) == attempts
    assert factory.attempts == attempts
    assert len(pauses) == attempts - 1
    for connection in factory.connections:
        assert_rolled_back_without_commit(connection)


def test_a_retry_that_ends_in_a_statement_timeout_is_a_certain_rollback_with_a_clean_error():
    # The first attempt is a conflict (retried), the second one is cut by the
    # statement timeout (57014, never retried)
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)
    pauses = []
    calls = []

    def work(cursor):
        calls.append("work")
        if len(calls) == 1:
            raise psycopg.errors.SerializationFailure(SECRET_DRIVER_DETAIL)
        raise psycopg.errors.QueryCanceled(SECRET_DRIVER_DETAIL)

    error = get_runner_error(clock, factory, work, 3, pauses)

    assert_clean_rollback_error(error)
    assert len(calls) == 2
    assert factory.attempts == 2
    assert len(pauses) == 1
    for connection in factory.connections:
        assert_rolled_back_without_commit(connection)


@pytest.mark.parametrize("attempts", [1, 3])
@pytest.mark.parametrize("error_type", CONFLICT_ERRORS)
def test_a_conflict_at_the_commit_of_the_last_attempt_is_a_certain_rollback_with_a_clean_error(
    error_type, attempts
):
    # The server refused the COMMIT with a definite conflict: it is a certain
    # rollback, and no retry is left
    clock = FakeMonotonic()
    factory = RecordingFactory(clock, commit_error=error_type(SECRET_DRIVER_DETAIL))
    pauses = []
    calls = []

    def work(cursor):
        calls.append("work")
        return "done"

    error = get_runner_error(clock, factory, work, attempts, pauses)

    assert_clean_rollback_error(error)
    assert not isinstance(error, authorization.CommitUnknownError)
    assert len(calls) == attempts
    assert factory.attempts == attempts
    assert len(pauses) == attempts - 1
    for connection in factory.connections:
        # One COMMIT per attempt, each refused
        assert connection.commits == 1
        assert connection.closed is True


@pytest.mark.parametrize("error_type", NOT_RETRIED_ERRORS)
def test_a_failed_commit_that_is_no_definite_conflict_stays_an_unknown_commit_result(
    error_type
):
    # Control of the test above: only 40001 and 40P01 of a COMMIT are a certain
    # rollback. Any other failure of the COMMIT may have been saved.
    clock = FakeMonotonic()
    factory = RecordingFactory(clock, commit_error=error_type(SECRET_DRIVER_DETAIL))
    pauses = []

    error = get_runner_error(clock, factory, plain_work(clock, 0), pauses=pauses)

    assert type(error) is authorization.CommitUnknownError
    assert not isinstance(error, TransactionRolledBackError)
    assert str(error) == authorization.COMMIT_UNKNOWN
    assert factory.attempts == 1
    assert pauses == []
    assert factory.connections[0].commits == 1
    assert factory.all_closed()


@pytest.mark.parametrize("error_type, arguments", UNCHANGED_ERRORS)
def test_any_other_error_of_the_work_comes_through_unchanged(error_type, arguments):
    # An IntegrityError and the other psycopg errors that are no
    # OperationalError, and every business error: the same object, after the
    # rollback
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)
    pauses = []
    original = error_type(*arguments)

    error = get_runner_error(
        clock, factory, failing_work(clock, 0, original), pauses=pauses
    )

    assert error is original
    assert not isinstance(error, TransactionRolledBackError)
    assert factory.attempts == 1
    assert pauses == []
    assert_rolled_back_without_commit(factory.connections[0])


@pytest.mark.parametrize("sqlstate", AUTH_NOT_RETRIED_SQLSTATES)
def test_an_auth_statement_error_that_is_not_retried_is_a_certain_rollback_with_a_clean_error(
    sqlstate
):
    # A fence write of an authentication repository failed (for example a lock
    # wait cut by the statement timeout): no COMMIT was sent, so nothing was
    # saved, whatever the SQLSTATE that the error kept
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)
    pauses = []
    work = failing_work(clock, 0, AuthStatementError(sqlstate))

    error = get_runner_error(clock, factory, work, pauses=pauses)

    assert_clean_rollback_error(error)
    assert not isinstance(error, AuthStatementError)
    assert factory.attempts == 1
    assert pauses == []
    assert_rolled_back_without_commit(factory.connections[0])


@pytest.mark.parametrize("attempts", [1, 3])
@pytest.mark.parametrize("sqlstate", AUTH_CONFLICT_SQLSTATES)
def test_an_auth_statement_conflict_on_every_attempt_is_a_certain_rollback_with_a_clean_error(
    sqlstate, attempts
):
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)
    pauses = []
    calls = []

    def work(cursor):
        calls.append("work")
        raise AuthStatementError(sqlstate)

    error = get_runner_error(clock, factory, work, attempts, pauses)

    assert_clean_rollback_error(error)
    assert not isinstance(error, AuthStatementError)
    assert len(calls) == attempts
    assert factory.attempts == attempts
    assert len(pauses) == attempts - 1
    for connection in factory.connections:
        assert_rolled_back_without_commit(connection)


@pytest.mark.parametrize("sqlstate", AUTH_CONFLICT_SQLSTATES)
def test_an_auth_statement_conflict_before_the_last_attempt_is_still_retried(sqlstate):
    # Control of the test above: with an attempt left the conflict is retried
    # and the second attempt commits
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)
    pauses = []
    calls = []

    def work(cursor):
        calls.append("work")
        if len(calls) == 1:
            raise AuthStatementError(sqlstate)
        return "done"

    value = run_under_budget(
        new_budget(20, clock), run_business_runner, factory, work, 3, pauses
    )

    assert value == "done"
    assert factory.attempts == 2
    assert len(pauses) == 1
    assert factory.connections[0].commits == 0
    assert factory.connections[1].commits == 1
    assert factory.all_closed()


def test_a_retried_auth_statement_conflict_that_ends_in_a_lock_timeout_is_a_certain_rollback():
    # The first attempt is a conflict (retried), the second one is a lock wait
    # that the statement timeout cut (never retried)
    clock = FakeMonotonic()
    factory = RecordingFactory(clock)
    pauses = []
    calls = []

    def work(cursor):
        calls.append("work")
        if len(calls) == 1:
            raise AuthStatementError("40001")
        raise AuthStatementError("55P03")

    error = get_runner_error(clock, factory, work, 3, pauses)

    assert_clean_rollback_error(error)
    assert len(calls) == 2
    assert factory.attempts == 2
    assert len(pauses) == 1
    for connection in factory.connections:
        assert_rolled_back_without_commit(connection)


@pytest.mark.parametrize("error_type", NOT_RETRIED_ERRORS)
def test_a_failing_rollback_after_a_database_error_still_gives_the_clean_rolled_back_error(
    error_type
):
    # The rollback of a dead connection fails too. Its error is neither raised
    # nor chained: no COMMIT was sent, so nothing was saved.
    clock = FakeMonotonic()
    factory = RollbackFailingFactory(clock)
    work = failing_work(clock, 0, error_type(SECRET_DRIVER_DETAIL))

    error = get_runner_error(clock, factory, work)

    assert_clean_rollback_error(error)
    assert factory.attempts == 1
    assert_rolled_back_without_commit(factory.connections[0])


def test_a_failing_rollback_does_not_hide_an_error_of_the_business_work():
    clock = FakeMonotonic()
    factory = RollbackFailingFactory(clock)
    original = OrganizationAccessDeniedError("denied")

    error = get_runner_error(clock, factory, failing_work(clock, 0, original))

    assert error is original
    assert factory.attempts == 1
    assert_rolled_back_without_commit(factory.connections[0])


def test_a_failing_rollback_does_not_stop_the_retry_of_a_conflict():
    clock = FakeMonotonic()
    factory = RollbackFailingFactory(clock)
    pauses = []
    calls = []

    def work(cursor):
        calls.append("work")
        if len(calls) == 1:
            raise psycopg.errors.SerializationFailure(SECRET_DRIVER_DETAIL)
        return "done"

    value = run_under_budget(
        new_budget(20, clock), run_business_runner, factory, work, 3, pauses
    )

    assert value == "done"
    assert factory.attempts == 2
    assert len(pauses) == 1
    assert factory.connections[0].commits == 0
    assert factory.connections[1].commits == 1
    assert factory.all_closed()


# B4. THE RELEASE OF THE RATE LIMIT STORE IS NOT REFUSED BY THE BUDGET [fault injection]
#
# Review finding r2 of SEC-V1-04D-R4B: giving back a slot only frees capacity,
# and a refused release keeps the slot leased until its lease ends. So release
# is exempt from the admission check of the budget (admit=False) and runs under
# its own budget of RELEASE_OPERATION_BUDGET_SECONDS, installed for that
# transaction only (the budget of the request is hidden, not changed, and is
# current again afterwards), while reserve and purge_expired are still refused
# without a connection when the budget cannot admit an attempt.


class RowCountCursor(RecordingCursor):
    # The slot statements of the store read the row count of the cursor
    rowcount = 1


class RowCountConnection(RecordingConnection):
    def cursor(self):
        return RowCountCursor(self)


class RowCountFactory(RecordingFactory):
    def __call__(self):
        self.attempts += 1
        if self.connect_error is not None:
            raise self.connect_error
        connection = RowCountConnection(self)
        self.connections.append(connection)
        return connection


LEASE_ID = b"\x07" * 16


def make_account_request():
    counter = make_counter(
        "budget-account", rate_limit_policy.DIMENSION_ACCOUNT, 5, END_OF_HOUR
    )
    return make_request([counter])


def assert_slot_given_back(factory):
    # One connection, the timeouts of the transaction, the statement that gives
    # the slot back, and the COMMIT
    assert factory.attempts == 1
    connection = factory.connections[0]
    assert len(connection.statements) == 2
    assert "set_config('lock_timeout'" in connection.statements[0][0]
    assert "UPDATE auth_capacity_slots" in connection.statements[1][0]
    assert connection.statements[1][1] == (rate_limit_policy.POOL_ARGON2ID_STANDARD, LEASE_ID)
    assert connection.commits == 1
    assert connection.closed is True


def make_release_ambient_budget(case, clock):
    # The budget of the request that a release runs inside of
    if case == "plenty of time":
        return new_budget(20, clock)
    return make_short_budget(case, clock)


def release_and_look_at_the_budget(store, budget):
    # Runs one release under the ambient budget. Returns the error of the call
    # (None when it returned), the budget that is current after the call, and
    # the time that the ambient budget had left before and after the call.
    token = install_budget(budget)
    error = None
    try:
        before = budget.remaining_ms()
        try:
            store.release(rate_limit_policy.POOL_ARGON2ID_STANDARD, LEASE_ID)
        except Exception as raised:
            error = raised
        current = get_current_budget()
        after = budget.remaining_ms()
    finally:
        remove_budget(token)
    return (error, current, before, after)


def test_a_release_with_less_than_the_minimum_attempt_time_still_connects_and_commits():
    clock = FakeMonotonic()
    factory = RowCountFactory(clock)
    store = postgres_rate_limit_store.PostgresRateLimitStore(factory)
    ambient = make_short_budget("too little time", clock)

    error, current, before, after = release_and_look_at_the_budget(store, ambient)

    assert error is None
    assert_slot_given_back(factory)
    # The ambient budget is the current one again, and the release did not
    # use any of its time
    assert current is ambient
    assert after == before
    assert get_current_budget() is None


@pytest.mark.parametrize("case", ["expired", "zero"])
def test_a_release_with_an_expired_budget_still_connects_and_commits(case):
    # The HTTP deadline ended the budget, and the slot must still be given
    # back: the release runs under its own budget, so its statements and its
    # COMMIT are not refused by the budget that is used up.
    clock = FakeMonotonic()
    factory = RowCountFactory(clock)
    store = postgres_rate_limit_store.PostgresRateLimitStore(factory)
    ambient = make_short_budget(case, clock)

    error, current, before, after = release_and_look_at_the_budget(store, ambient)

    assert error is None
    assert_slot_given_back(factory)
    # The ambient budget is not changed: it is still used up, and not revived
    assert current is ambient
    assert before == 0
    assert after == 0
    assert get_current_budget() is None


def test_a_release_without_an_installed_budget_behaves_as_before():
    factory = RowCountFactory()
    store = postgres_rate_limit_store.PostgresRateLimitStore(factory)

    assert get_current_budget() is None
    store.release(rate_limit_policy.POOL_ARGON2ID_STANDARD, LEASE_ID)

    # No budget stays behind: the own budget of the release was removed
    assert get_current_budget() is None
    assert_slot_given_back(factory)


def test_a_failed_release_restores_the_ambient_budget():
    # The connect of the release fails: the store answers as always, and the
    # own budget of the release is removed in every case
    clock = FakeMonotonic()
    factory = RowCountFactory(clock, connect_error=psycopg.OperationalError("synthetic"))
    store = postgres_rate_limit_store.PostgresRateLimitStore(factory)
    ambient = make_short_budget("expired", clock)

    error, current, before, after = release_and_look_at_the_budget(store, ambient)

    assert type(error) is StoreUnavailableError
    assert factory.attempts == 1
    assert current is ambient
    assert after == before
    assert get_current_budget() is None


class BudgetSpyFactory(RowCountFactory):
    # Keeps what the budget of the release looks like at the moment of the
    # connect: the budget object, its time left and the connect timeout that
    # it gives for a configured timeout of 10 s and of 3 s
    def __init__(self, clock):
        RowCountFactory.__init__(self, clock)
        self.budgets = []
        self.remaining = []
        self.connect_timeouts = []
        self.short_connect_timeouts = []

    def __call__(self):
        budget = get_current_budget()
        self.budgets.append(budget)
        if budget is not None:
            self.remaining.append(budget.remaining_ms())
            self.connect_timeouts.append(budget.get_connect_timeout_seconds(10))
            self.short_connect_timeouts.append(budget.get_connect_timeout_seconds(3))
        return RowCountFactory.__call__(self)


def use_clock_for_the_release_budget(monkeypatch, clock):
    # The own budget of a release runs on the clock of the test, so its time
    # left is exact. It is still a real OperationBudget.
    def make_release_budget(seconds):
        return OperationBudget(seconds, monotonic=clock)

    monkeypatch.setattr(postgres_rate_limit_store, "OperationBudget", make_release_budget)


@pytest.mark.parametrize("case", ["plenty of time", "too little time", "expired", "zero"])
def test_a_release_runs_under_its_own_budget_and_the_ambient_budget_is_only_hidden(
    monkeypatch, case
):
    clock = FakeMonotonic()
    use_clock_for_the_release_budget(monkeypatch, clock)
    factory = BudgetSpyFactory(clock)
    store = postgres_rate_limit_store.PostgresRateLimitStore(factory)
    ambient = make_release_ambient_budget(case, clock)

    error, current, before, after = release_and_look_at_the_budget(store, ambient)

    assert error is None
    assert_slot_given_back(factory)
    # At the connect another budget was current: not the ambient one, with the
    # whole own time of the release left (10 s)
    assert postgres_rate_limit_store.RELEASE_OPERATION_BUDGET_SECONDS == 10
    assert len(factory.budgets) == 1
    assert factory.budgets[0] is not None
    assert factory.budgets[0] is not ambient
    assert factory.remaining == [10000]
    # The connect timeout is the time left minus the commit reserve (2 s) and
    # the connect work (1 s), and never more than the configured one: 7 s
    assert factory.connect_timeouts == [7]
    assert factory.short_connect_timeouts == [3]
    # After the call the ambient budget is current again, unchanged
    assert current is ambient
    assert after == before
    assert get_current_budget() is None


@pytest.mark.parametrize("case", ["plenty of time", "expired", "zero"])
def test_the_connect_timeout_of_a_release_does_not_come_from_the_ambient_budget(
    monkeypatch, tmp_path, case
):
    # The real get_postgres_connection with a recorder in place of
    # psycopg.connect. An ambient budget that is used up would give the floor of
    # 2 s, and one of 20 s the configured 10 s: the release always gets 7 s.
    clock = FakeMonotonic()
    use_clock_for_the_release_budget(monkeypatch, clock)
    recorder = capture_connection_arguments(monkeypatch, tmp_path)

    class RealConnectFactory(RowCountFactory):
        def __call__(self):
            postgres_connection.get_postgres_connection()
            return RowCountFactory.__call__(self)

    factory = RealConnectFactory(clock)
    store = postgres_rate_limit_store.PostgresRateLimitStore(factory)
    ambient = make_release_ambient_budget(case, clock)

    error, current, before, after = release_and_look_at_the_budget(store, ambient)

    assert error is None
    assert_slot_given_back(factory)
    assert len(recorder.calls) == 1
    assert recorder.calls[0]["connect_timeout"] == 7
    assert current is ambient
    assert after == before


@pytest.mark.parametrize("case", ["too little time", "expired", "zero"])
def test_a_reserve_is_refused_without_a_connection_when_the_budget_cannot_admit_an_attempt(
    case
):
    # The control of the release exemption: reserve is still fail closed
    clock = FakeMonotonic()
    factory = RowCountFactory(clock)
    store = postgres_rate_limit_store.PostgresRateLimitStore(factory)

    with pytest.raises(StoreUnavailableError):
        run_under_budget(
            make_short_budget(case, clock), store.reserve, make_account_request()
        )

    assert factory.attempts == 0
    assert get_current_budget() is None


@pytest.mark.parametrize("case", ["too little time", "expired", "zero"])
def test_a_purge_is_refused_without_a_connection_when_the_budget_cannot_admit_an_attempt(
    case
):
    clock = FakeMonotonic()
    factory = RowCountFactory(clock)
    maintenance = postgres_rate_limit_store.PostgresRateLimitMaintenance(
        factory, grace_seconds=rate_limit_policy.MIN_RETENTION_GRACE_SECONDS
    )

    with pytest.raises(StoreUnavailableError):
        run_under_budget(make_short_budget(case, clock), maintenance.purge_expired, 10)

    assert factory.attempts == 0
    assert get_current_budget() is None


# C. THE CONNECTION ARGUMENTS [fault injection]


def capture_connection_arguments(monkeypatch, tmp_path):
    # The real get_postgres_connection with a development settings file and a
    # recorder in place of psycopg.connect. Nothing connects.
    monkeypatch.setenv("CARELOG_ENV", "development")
    use_development_env_file(monkeypatch, tmp_path)
    recorder = install_connect_recorder(monkeypatch)
    return recorder


def test_every_connection_has_the_keepalive_arguments(monkeypatch, tmp_path):
    recorder = capture_connection_arguments(monkeypatch, tmp_path)

    postgres_connection.get_postgres_connection()

    assert len(recorder.calls) == 1
    received = recorder.calls[0]

    assert postgres_connection.KEEPALIVES == 1
    assert postgres_connection.KEEPALIVES_IDLE_SECONDS == 2
    assert postgres_connection.KEEPALIVES_INTERVAL_SECONDS == 1
    assert postgres_connection.KEEPALIVES_COUNT == 2
    assert postgres_connection.TCP_USER_TIMEOUT_MS == 4000
    assert received["keepalives"] == 1
    assert received["keepalives_idle"] == 2
    assert received["keepalives_interval"] == 1
    assert received["keepalives_count"] == 2
    assert received["tcp_user_timeout"] == 4000
    # A dead peer is detected after idle + interval * count seconds, a stall
    # of data after the user timeout: both are a few seconds
    assert received["keepalives_idle"] + received["keepalives_interval"] * received[
        "keepalives_count"
    ] <= 5
    # Without a budget the configured connect timeout is used as it is
    assert received["connect_timeout"] == 10


@pytest.mark.parametrize(
    "seconds, expected", [(20, 10), (12, 9), (6, 3), (3.5, 2), (0, 2)]
)
def test_the_connect_timeout_of_a_connection_comes_from_the_budget(
    monkeypatch, tmp_path, seconds, expected
):
    recorder = capture_connection_arguments(monkeypatch, tmp_path)

    run_under_budget(
        new_budget(seconds, FakeMonotonic()), postgres_connection.get_postgres_connection
    )

    assert len(recorder.calls) == 1
    received = recorder.calls[0]
    assert received["connect_timeout"] == expected
    assert received["connect_timeout"] <= 10
    assert received["keepalives"] == 1
    assert received["tcp_user_timeout"] == 4000


# D. REAL LOCKS UNDER A REAL BUDGET [real DB]


class BudgetedCall:
    # A call for a thread under its own budget. A context variable does not
    # pass into a new thread, so the budget is installed inside it. Like the
    # services the call turns a SessionUnavailableError into a value. The time
    # of the call is kept.
    def __init__(self, budget, function, *arguments):
        self.budget = budget
        self.function = function
        self.arguments = arguments
        self.elapsed = None

    def __call__(self):
        token = install_budget(self.budget)
        started = time.monotonic()
        try:
            try:
                value = self.function(*self.arguments)
            except SessionUnavailableError as error:
                return ("unavailable", error.code)
            return ("ok", value)
        finally:
            self.elapsed = time.monotonic() - started
            remove_budget(token)


def shorten_budget_constants(monkeypatch):
    # The same arithmetic with a shorter reserve and a shorter minimum attempt,
    # so a test that has to reach the end of a budget runs in about two seconds
    monkeypatch.setattr(operation_budget, "COMMIT_RESERVE_MS", SHORT_RESERVE_MS)
    monkeypatch.setattr(operation_budget, "MINIMUM_ATTEMPT_MS", SHORT_MINIMUM_ATTEMPT_MS)
    monkeypatch.setattr(auth_statement, "COMMIT_RESERVE_MS", SHORT_RESERVE_MS)
    monkeypatch.setattr(session_service, "MINIMUM_ATTEMPT_MS", SHORT_MINIMUM_ATTEMPT_MS)
    monkeypatch.setattr(authorization, "MINIMUM_ATTEMPT_MS", SHORT_MINIMUM_ATTEMPT_MS)


def failed_sqlstates(factory):
    # The SQLSTATE of every statement that failed, over all connections
    found = []
    for trace in factory.traces:
        for sqlstate in trace.errors:
            found.append(sqlstate)
    return found


def wait_until_elapsed(started, seconds):
    # Lets budget time pass: a bounded wait on the monotonic clock. It decides
    # no order, the lock waits are seen in the database first.
    while time.monotonic() - started < seconds:
        time.sleep(0.01)


def get_marker_count(cursor):
    return scalar(cursor, "SELECT COUNT(*) FROM session_revocations")


def test_a_single_long_lock_wait_is_cut_by_the_budget_with_a_statement_timeout(
    setting, monkeypatch
):
    # The lock bound (20 s) is far above the budget (2 s): only the budget can
    # end the wait. The decision of the revocation (phase 1) needs no lock and
    # stays; the drain (phase 2) is cut by the statement timeout (57014).
    shorten_budget_constants(monkeypatch)
    monkeypatch.setattr(session_service, "FENCE_LOCK_TIMEOUT_MS", LONG_BOUND_MS)
    env = setting.env
    cursor = env.cursor
    user_id = setting.member.user_id
    sign_in(env, setting.member)
    fence_before = scalar(
        cursor, "SELECT fence_version FROM account_fences WHERE user_id = %s", (user_id,)
    )
    factory = trace_wrap(env.state)
    holder = hold_account_fence(env, user_id)
    call = BudgetedCall(
        OperationBudget(2.0),
        session_service.revoke_all_sessions,
        user_id,
        factory,
        env.runtime.session_policy,
    )
    worker = None
    pids = []
    try:
        worker = start_worker(call)
        pids = wait_for_waiters(cursor, holder.backend_pid)
        # The lock is NOT released: the wait must end by itself
        join_workers([worker])
    finally:
        holder.abandon()
        if worker is not None:
            join_workers([worker])
    outcome = worker.finish()

    assert outcome == ("unavailable", session_service.UNAVAILABLE_DATABASE)
    assert failed_sqlstates(factory) == [QUERY_CANCELED]
    assert 1.0 <= call.elapsed < 3.5
    assert get_marker_count(cursor) == 1
    assert scalar(
        cursor, "SELECT fence_version FROM account_fences WHERE user_id = %s", (user_id,)
    ) == fence_before
    assert_backends_gone(cursor, pids)


def test_a_single_long_lock_wait_is_cut_by_the_budget_with_the_production_constants(
    setting, monkeypatch
):
    # The production reserve of 2 s and minimum attempt of 4 s: a budget of
    # 7 s arms about 5 s for the drain
    monkeypatch.setattr(session_service, "FENCE_LOCK_TIMEOUT_MS", LONG_BOUND_MS)
    env = setting.env
    cursor = env.cursor
    user_id = setting.member.user_id
    sign_in(env, setting.member)
    factory = trace_wrap(env.state)
    holder = hold_account_fence(env, user_id)
    call = BudgetedCall(
        OperationBudget(7.0),
        session_service.revoke_all_sessions,
        user_id,
        factory,
        env.runtime.session_policy,
    )
    worker = None
    pids = []
    try:
        worker = start_worker(call)
        pids = wait_for_waiters(cursor, holder.backend_pid)
        join_workers([worker])
    finally:
        holder.abandon()
        if worker is not None:
            join_workers([worker])
    outcome = worker.finish()

    assert outcome == ("unavailable", session_service.UNAVAILABLE_DATABASE)
    assert failed_sqlstates(factory) == [QUERY_CANCELED]
    # About 7 s minus the 2 s reserve, and always inside the budget
    assert 3.5 <= call.elapsed < 7.0
    assert_backends_gone(cursor, pids)


def test_consecutive_lock_waits_that_end_in_time_are_all_served_inside_the_budget(
    setting, monkeypatch
):
    shorten_budget_constants(monkeypatch)
    env = setting.env
    cursor = env.cursor
    user_id = setting.member.user_id
    other_id = setting.admin.user_id
    factory = trace_wrap(env.state)

    def work(cursor):
        set_local_lock_timeout(cursor, LONG_BOUND_MS)
        bump_account_fence(cursor, user_id)
        bump_user_authorization_fences(cursor, user_id)
        bump_account_fence(cursor, other_id)
        return (True, True)

    holders = [
        hold_account_fence(env, user_id),
        MembershipFenceHolder(env, setting.org, user_id)(),
        hold_account_fence(env, other_id),
    ]
    call = BudgetedCall(
        OperationBudget(5.0), session_service._run_with_retries, factory, work, 3
    )
    worker = None
    try:
        worker = start_worker(call)
        # The three waits are seen one after the other, and each holder lets go
        # only after its wait was seen
        for holder in holders:
            wait_for_waiters(cursor, holder.backend_pid)
            holder.abandon()
        join_workers([worker])
    finally:
        for holder in holders:
            holder.abandon()
        if worker is not None:
            join_workers([worker])
    outcome = worker.finish()

    assert outcome == ("ok", True)
    assert call.elapsed < 5.0
    assert failed_sqlstates(factory) == []


def test_several_consecutive_lock_waits_together_cannot_exceed_the_budget(
    setting, monkeypatch
):
    # Three waits, each of which the lock bound (20 s) would allow. The first
    # two end after 0.7 s each, the third never ends by itself. The statement
    # timeout is armed again before every statement, from the time that is
    # left, so the whole call ends inside the budget of 2.4 s.
    shorten_budget_constants(monkeypatch)
    env = setting.env
    cursor = env.cursor
    user_id = setting.member.user_id
    other_id = setting.admin.user_id
    factory = trace_wrap(env.state)

    def work(cursor):
        set_local_lock_timeout(cursor, LONG_BOUND_MS)
        bump_account_fence(cursor, user_id)
        bump_user_authorization_fences(cursor, user_id)
        bump_account_fence(cursor, other_id)
        return (True, True)

    first = hold_account_fence(env, user_id)
    second = MembershipFenceHolder(env, setting.org, user_id)()
    third = hold_account_fence(env, other_id)
    budget = OperationBudget(2.4)
    started = time.monotonic()
    call = BudgetedCall(budget, session_service._run_with_retries, factory, work, 3)
    worker = None
    pids = []
    try:
        worker = start_worker(call)
        wait_for_waiters(cursor, first.backend_pid)
        wait_until_elapsed(started, 0.7)
        first.abandon()
        wait_for_waiters(cursor, second.backend_pid)
        wait_until_elapsed(started, 1.4)
        second.abandon()
        pids = wait_for_waiters(cursor, third.backend_pid)
        join_workers([worker])
    finally:
        first.abandon()
        second.abandon()
        third.abandon()
        if worker is not None:
            join_workers([worker])
    outcome = worker.finish()

    assert outcome == ("unavailable", session_service.UNAVAILABLE_DATABASE)
    assert failed_sqlstates(factory) == [QUERY_CANCELED]
    assert call.elapsed < 2.4 + 1.0
    assert call.elapsed >= 1.8
    # The statement timeout was armed again with less time every time
    armed = []
    for connection_trace in factory.traces:
        for text, parameters in connection_trace.statements:
            if "set_config('statement_timeout'" in text:
                armed.append(int(parameters[0][: len(parameters[0]) - 2]))
    assert len(armed) >= 3
    for index in range(len(armed) - 1):
        assert armed[index] > armed[index + 1]
    assert_backends_gone(cursor, pids)


def test_a_long_statement_ends_with_57014_and_leaves_no_backend_or_lock(setting, monkeypatch):
    shorten_budget_constants(monkeypatch)
    env = setting.env
    cursor = env.cursor
    factory = trace_wrap(env.auth)
    pid_list = []
    before = database_snapshot(cursor)

    def work(db_cursor):
        execute_auth_statement(db_cursor, "SELECT pg_backend_pid()", ())
        pid_list.append(db_cursor.fetchone()[0])
        execute_auth_statement(db_cursor, "SELECT pg_sleep(30)", ())
        return (True, True)

    call = BudgetedCall(OperationBudget(2.0), session_service._run_with_retries, factory, work, 3)

    outcome = call()

    assert outcome == ("unavailable", session_service.UNAVAILABLE_DATABASE)
    assert failed_sqlstates(factory) == [QUERY_CANCELED]
    assert 1.0 <= call.elapsed < 3.5
    assert len(pid_list) == 1
    assert_backends_gone(cursor, pid_list)
    assert changed_tables(before, database_snapshot(cursor)) == []


def test_no_commit_is_sent_when_the_budget_ends_before_it_and_the_evidence_stays_unused(
    setting
):
    # A real write (the revocation marker of a real session) in a transaction
    # whose budget is used up before the commit: the transaction is rolled
    # back, the marker does not exist and the snapshot of the database is equal
    env = setting.env
    cursor = env.cursor
    browser = sign_in(env, setting.member)
    digest = hash_token(browser.session_token, purpose="session")
    clock = FakeMonotonic()
    budget = new_budget(20, clock)
    before = database_snapshot(cursor)

    def work(db_cursor):
        assert revoke_session_by_digest(db_cursor, digest) is True
        # The budget is used up while the transaction is open
        clock.advance(25)
        return (True, True)

    with pytest.raises(SessionUnavailableError) as raised:
        run_under_budget(budget, session_service._run_with_retries, env.auth, work, 3)

    assert raised.value.code == session_service.UNAVAILABLE_BUDGET
    assert get_marker_count(cursor) == 0
    assert changed_tables(before, database_snapshot(cursor)) == []
    # The session is valid, and the same work with a budget that lasts commits
    assert get_session_id(cursor, browser.session_token) is not None
    assert browser.get("/api/v1/auth/session").status_code == 200

    def good_work(db_cursor):
        assert revoke_session_by_digest(db_cursor, digest) is True
        return (True, True)

    run_under_budget(
        new_budget(20, FakeMonotonic()), session_service._run_with_retries, env.auth, good_work, 3
    )
    assert get_marker_count(cursor) == 1


def test_a_real_deadlock_is_retried_inside_one_budget_and_is_never_a_lock_timeout(
    setting, monkeypatch
):
    # The holder keeps the membership fence of the user. The drain of a
    # revoke-all takes the account fence and waits for the membership fence.
    # The holder then asks for the account fence: a cycle, ended by
    # PostgreSQL with 40P01 for one of the two. Either way no 55P03 is made,
    # the call ends normally inside its budget (a retry shares the budget),
    # and when the call was the victim it ran its drain again.
    monkeypatch.setattr(session_service, "FENCE_LOCK_TIMEOUT_MS", LONG_BOUND_MS)
    env = setting.env
    cursor = env.cursor
    user_id = setting.member.user_id
    sign_in(env, setting.member)
    factory = trace_wrap(env.state)
    holder = MembershipFenceHolder(env, setting.org, user_id)()
    budget = OperationBudget(20.0)
    remaining_before = budget.remaining_ms()
    call = BudgetedCall(
        budget,
        session_service.revoke_all_sessions,
        user_id,
        factory,
        env.runtime.session_policy,
    )
    service_worker = None
    holder_worker = None
    try:
        service_worker = start_worker(call)
        wait_for_waiters(cursor, holder.backend_pid)
        holder_worker = start_worker(
            HolderStatement(
                holder,
                "UPDATE account_fences SET fence_version = fence_version + 1 "
                "WHERE user_id = %s",
                (user_id,),
            )
        )
        join_workers([holder_worker])
    finally:
        holder.abandon()
        if holder_worker is not None:
            join_workers([holder_worker])
        if service_worker is not None:
            join_workers([service_worker])
    holder_outcome = holder_worker.finish()
    outcome = service_worker.finish()

    assert outcome[0] == "ok"
    assert outcome[1] >= 1
    sqlstates = failed_sqlstates(factory)
    assert LOCK_NOT_AVAILABLE not in sqlstates
    service_deadlocked = DEADLOCK_DETECTED in sqlstates
    holder_deadlocked = holder_outcome == "deadlock"
    assert service_deadlocked or holder_deadlocked
    assert not (service_deadlocked and holder_deadlocked)
    # One budget for the whole call, including every retry
    assert budget.remaining_ms() < remaining_before
    assert call.elapsed < 20.0


def test_a_forced_serialization_failure_is_retried_with_the_budget_armed_every_time(
    setting
):
    # [fault injection on a real connection] The first two attempts of the
    # decision fail with 40001 on their second statement and are run again.
    env = setting.env
    cursor = env.cursor
    user_id = setting.member.user_id
    sign_in(env, setting.member)
    factory = trace_wrap(env.state)
    factory.force(SERIALIZATION_FAILURE, 2)
    budget = OperationBudget(20.0)
    call = BudgetedCall(
        budget,
        session_service.revoke_all_sessions,
        user_id,
        factory,
        env.runtime.session_policy,
    )

    outcome = call()

    assert outcome[0] == "ok"
    assert failed_sqlstates(factory) == [SERIALIZATION_FAILURE, SERIALIZATION_FAILURE]
    # Every attempt, also a retried one, armed the statement timeout first
    arming_first = 0
    for trace in factory.traces:
        assert "set_config('statement_timeout'" in trace.statements[0][0]
        arming_first += 1
    assert arming_first == len(factory.traces)
    assert get_marker_count(cursor) == 1


# E. THE SETTINGS NEVER OUTLIVE THEIR TRANSACTION [real DB]


def show_setting(cursor, name):
    cursor.execute("SELECT current_setting(%s)", (name,))
    return cursor.fetchone()[0]


def test_the_statement_timeout_and_the_lock_timeout_end_with_every_kind_of_transaction_end(
    setting
):
    env = setting.env
    user_id = setting.member.user_id
    owner = None
    connection = None
    holder = None
    try:
        owner = env.connect_to_test_postgres(database=env.database)
        connection = env.auth()
        cursor = connection.cursor()
        default_statement = show_setting(cursor, "statement_timeout")
        default_lock = show_setting(cursor, "lock_timeout")
        connection.rollback()

        # A commit
        set_local_statement_timeout(cursor, 5000)
        set_local_lock_timeout(cursor, 4000)
        assert show_setting(cursor, "statement_timeout") == "5s"
        assert show_setting(cursor, "lock_timeout") == "4s"
        connection.commit()
        assert show_setting(cursor, "statement_timeout") == default_statement
        assert show_setting(cursor, "lock_timeout") == default_lock
        connection.rollback()

        # A rollback
        set_local_statement_timeout(cursor, 5000)
        set_local_lock_timeout(cursor, 4000)
        connection.rollback()
        assert show_setting(cursor, "statement_timeout") == default_statement
        assert show_setting(cursor, "lock_timeout") == default_lock
        connection.rollback()

        # A lock timeout (55P03) on the connection of the table owner
        holder = hold_account_fence(env, user_id)
        owner_cursor = owner.cursor()
        owner_statement = show_setting(owner_cursor, "statement_timeout")
        owner_lock = show_setting(owner_cursor, "lock_timeout")
        owner.rollback()
        set_local_statement_timeout(owner_cursor, 5000)
        set_local_lock_timeout(owner_cursor, 300)
        failed = None
        try:
            owner_cursor.execute(
                "UPDATE account_fences SET fence_version = fence_version + 1 "
                "WHERE user_id = %s",
                (user_id,),
            )
        except psycopg.errors.LockNotAvailable:
            failed = "55P03"
        assert failed == "55P03"
        owner.rollback()
        assert show_setting(owner_cursor, "statement_timeout") == owner_statement
        assert show_setting(owner_cursor, "lock_timeout") == owner_lock
        owner.rollback()

        # A statement timeout (57014)
        set_local_statement_timeout(owner_cursor, 300)
        set_local_lock_timeout(owner_cursor, 4000)
        failed = None
        try:
            owner_cursor.execute("SELECT pg_sleep(5)")
        except psycopg.errors.QueryCanceled:
            failed = "57014"
        assert failed == "57014"
        owner.rollback()
        assert show_setting(owner_cursor, "statement_timeout") == owner_statement
        assert show_setting(owner_cursor, "lock_timeout") == owner_lock
        owner.rollback()
    finally:
        if holder is not None:
            holder.abandon()
        if connection is not None:
            connection.close()
        if owner is not None:
            owner.close()


def read_server_defaults(env):
    # The statement timeout and the lock timeout that a NEW connection of the
    # authentication role starts with
    connection = env.auth()
    try:
        cursor = connection.cursor()
        statement = show_setting(cursor, "statement_timeout")
        lock = show_setting(cursor, "lock_timeout")
        connection.rollback()
    finally:
        connection.close()
    return (statement, lock)


def test_a_connection_after_a_cut_call_has_the_server_defaults(setting, monkeypatch):
    shorten_budget_constants(monkeypatch)
    env = setting.env
    defaults_before = read_server_defaults(env)
    factory = trace_wrap(env.auth)

    def work(db_cursor):
        execute_auth_statement(db_cursor, "SELECT pg_sleep(30)", ())
        return (True, True)

    call = BudgetedCall(OperationBudget(2.0), session_service._run_with_retries, factory, work, 3)
    assert call()[0] == "unavailable"
    assert failed_sqlstates(factory) == [QUERY_CANCELED]

    # A new connection of the same role: nothing of the call is left on it
    assert read_server_defaults(env) == defaults_before


# F. THE DEFINER TRANSACTIONS: LOCK BOUND, GUARD, ARMING, CALL [real DB]


def test_a_real_redemption_runs_lock_bound_guard_arming_and_call_in_this_order(
    setting, monkeypatch
):
    env = setting.env
    admin_browser = sign_in(env, setting.admin)
    token = invite_new_address(env, admin_browser, setting.org, "order.redeem.r4b@example.com")
    events = []

    def recording(name, function):
        def wrapper(*arguments, **keywords):
            events.append(name)
            return function(*arguments, **keywords)

        return wrapper

    monkeypatch.setattr(
        account_activation,
        "set_local_lock_timeout",
        recording("lock", account_activation.set_local_lock_timeout),
    )
    monkeypatch.setattr(
        account_activation,
        "require_safe_token_transport",
        recording("guard", account_activation.require_safe_token_transport),
    )
    monkeypatch.setattr(
        session_service,
        "set_local_statement_timeout",
        recording("arm", session_service.set_local_statement_timeout),
    )
    monkeypatch.setattr(
        account_activation,
        "call_redeem_invitation",
        recording("call", account_activation.call_redeem_invitation),
    )

    response = Browser().post(REDEEM_PATH, redeem_body(token))

    assert response.status_code == 200
    # The read before Argon2id arms by itself; the definer transaction arms
    # after the guard (the guard demands statement_timeout 0) and before the call
    assert events.count("call") == 1
    position = events.index("call")
    assert events[position - 3 : position + 1] == ["lock", "guard", "arm", "call"]


def test_the_guard_still_demands_a_zero_statement_timeout_so_the_arming_must_follow_it(
    definer_lab
):
    # The R3 guard is unchanged. With the default (0) it passes; after the
    # arming it would refuse, which is why the activation arms AFTER it; and a
    # session-level SET statement_timeout is refused as before.
    lab = definer_lab
    budget = OperationBudget(20.0)
    session = lab.session()
    token = install_budget(budget)
    try:
        set_local_lock_timeout(session.cursor, 5000)
        require_safe_token_transport(session.cursor)
        assert session.scalar("SELECT current_setting('statement_timeout')") == "0"

        session_service.arm_statement_timeout(session.cursor)
        armed = session.scalar("SELECT current_setting('statement_timeout')")
        assert armed != "0"
        with pytest.raises(LifecycleUnavailableError):
            require_safe_token_transport(session.cursor)
        session.rollback()
        assert session.scalar("SELECT current_setting('statement_timeout')") == "0"
        session.rollback()

        session.cursor.execute("SET statement_timeout = '5s'")
        with pytest.raises(LifecycleUnavailableError):
            require_safe_token_transport(session.cursor)
        session.rollback()
    finally:
        session.close()
        remove_budget(token)


# G. WHAT THE REMEDIATION MUST NOT USE (static tripwire)


TOUCHED_SOURCES = (
    "carelog/config/operation_budget.py",
    "carelog/database/repositories/auth_statement.py",
    "carelog/database/repositories/set_local_statement_timeout.py",
    "carelog/database/repositories/set_business_statement_timeout.py",
    "carelog/database/postgres_connection.py",
    "carelog/security/session_service.py",
    "carelog/services/authorization.py",
    "carelog/api/http_security.py",
)

FORBIDDEN_FRAGMENTS = (
    "skip locked",
    "nowait",
    "set statement_timeout",
    "set lock_timeout",
    "set session",
    "psycopg_pool",
    "connectionpool",
    "threading",
    "lru_cache",
)


def test_the_remediation_uses_no_session_level_setting_no_pool_no_thread_and_no_lock_skipping():
    root = Path(__file__).resolve().parent.parent
    problems = []
    for name in TOUCHED_SOURCES:
        text = (root / name).read_text(encoding="utf-8").lower()
        for fragment in FORBIDDEN_FRAGMENTS:
            if fragment in text:
                problems.append(name + ": " + fragment)

    assert problems == []
