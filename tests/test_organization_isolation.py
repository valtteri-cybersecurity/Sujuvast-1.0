"""Organization isolation on real PostgreSQL (SEC-V1-02).

Every service call runs with the REAL application account and its real grants,
never with the account that owns the tables. Two organizations A and B hold
business data that was created through the services:

- A: admin_a, worker_a and "dual" (a worker in A)
- B: admin_b, worker_b and "dual" (an admin in B)

The rule that is tested everywhere: a record of another organization must
behave exactly like a record that does not exist (the same exception type and
message, None, False or an empty list), and a rejected call must leave every
row unchanged. The owner connection of the test reads the rows back.

The concurrency tests are deterministic: one transaction holds a row lock and
the test waits until the other transactions are seen waiting for it in
pg_stat_activity, then decides the order by committing. No sleep decides an
order.
"""

import time
from datetime import date
from decimal import Decimal

import psycopg
import pytest
from psycopg import sql

from carelog.database import postgres_permissions
from carelog.database.repositories.insert_account_auth_state import (
    insert_account_auth_state,
)
from carelog.reporting.models import ReportPeriod
from carelog.reporting.models import ReportRequest
from carelog.services.authorization import DevelopmentPrincipal
from carelog.services.authorization import OrganizationAccess
from carelog.services.clients import add_client
from carelog.services.clients import archive_client
from carelog.services.clients import get_client
from carelog.services.clients import get_clients
from carelog.services.clients import update_client
from carelog.services.exceptions import AdminRequiredError
from carelog.services.exceptions import DuplicateEmailError
from carelog.services.exceptions import InactiveUserError
from carelog.services.exceptions import LastActiveAdminError
from carelog.services.exceptions import OrganizationAccessDeniedError
from carelog.services.expenses import add_expense
from carelog.services.expenses import get_expense
from carelog.services.expenses import get_expenses
from carelog.services.expenses import get_visit_expenses
from carelog.services.expenses import update_expense
from carelog.services.organizations import get_organization
from carelog.services.organizations import set_organization_active
from carelog.services.reporting_source import PostgresReportDataSource
from carelog.services.reports import get_client_report
from carelog.services.reports import get_expense_report
from carelog.services.reports import get_mileage_report
from carelog.services.reports import get_monthly_summary
from carelog.services.reports import get_revenue_report
from carelog.services.reports import get_work_hours_report
from carelog.services.services import add_service
from carelog.services.services import get_service
from carelog.services.services import get_services
from carelog.services.services import update_service
from carelog.services.trips import add_trip
from carelog.services.trips import delete_trip
from carelog.services.trips import get_trip
from carelog.services.trips import get_trips
from carelog.services.trips import update_trip
from carelog.services.users import add_user
from carelog.services.users import deactivate_user
from carelog.services.users import get_user
from carelog.services.users import get_users
from carelog.services.users import update_user
from carelog.services.visit_notes import add_visit_note
from carelog.services.visit_notes import find_visit_note
from carelog.services.visit_notes import find_visit_notes
from carelog.services.visit_notes import get_client_notes
from carelog.services.visit_notes import get_visit_note_history
from carelog.services.visit_notes import get_visit_notes
from carelog.services.visit_notes import update_visit_note
from carelog.services.visit_trips import get_visit_trip
from carelog.services.visit_trips import get_visit_trip_details
from carelog.services.visit_trips import save_visit_trip
from carelog.services.visits import add_planned_visit
from carelog.services.visits import cancel_visit
from carelog.services.visits import change_visit_worker
from carelog.services.visits import complete_visit
from carelog.services.visits import get_client_visits
from carelog.services.visits import get_planned_visits
from carelog.services.visits import get_visit
from carelog.services.visits import get_week_visits
from carelog.services.visits import update_visit
from tests.postgres_helpers import insert_membership
from tests.postgres_helpers import insert_organization
from tests.postgres_helpers import insert_user
from tests.postgres_helpers import make_access
from tests.postgres_helpers import start_in_thread
from tests.postgres_helpers import wait_until_waiting_for_lock
from tests.test_postgres_permissions import SERVICE_MODULES
from tests.test_postgres_permissions import app_database
from tests.test_postgres_permissions import get_table_owner


# The service modules that open their own database connection. All of them
# are given the application account.
APP_MODULES = SERVICE_MODULES + (
    "carelog.services.users",
    "carelog.services.organizations",
    "carelog.services.reports",
    "carelog.services.reporting_source",
)

# An id that no row has
MISSING_ID = 9_999_999
UNKNOWN_ORGANIZATION = 2_000_000

# Visits that are completed lie in the past, planned ones in the future
PAST_DATE = date(2025, 3, 10)
PLANNED_DATE = date(2030, 1, 8)
PLANNED_WEEK_START = date(2030, 1, 7)
PERIOD_START = date(2025, 3, 1)
PERIOD_END = date(2025, 3, 31)

# The tables whose rows must stay the same after a rejected call
SNAPSHOT_TABLES = (
    "clients",
    "services",
    "trips",
    "visits",
    "visit_notes",
    "visit_note_history",
    "expenses",
    "visit_trip_legs",
)

# user name, global role of the account (the role of the membership decides)
USERS = (
    ("admin_a", "admin"),
    ("worker_a", "worker"),
    ("admin_b", "admin"),
    ("worker_b", "worker"),
    # The global role is admin on purpose: a service that used it instead of
    # the role of the membership would make "dual" an admin in A.
    ("dual", "admin"),
)

# organization, user name, role of the membership
MEMBERSHIPS = (
    ("A", "admin_a", "admin"),
    ("A", "worker_a", "worker"),
    ("A", "dual", "worker"),
    ("B", "admin_b", "admin"),
    ("B", "worker_b", "worker"),
    ("B", "dual", "admin"),
)

ADMIN_OF = {"A": "admin_a", "B": "admin_b"}
WORKER_OF = {"A": "worker_a", "B": "worker_b"}

# own organization, other organization, the actors of the own organization
DIRECTIONS = (
    ("A", "B", ("admin_a", "worker_a", "dual")),
    ("B", "A", ("admin_b", "worker_b", "dual")),
)


# WORLD


class World:
    # The two organizations and everything the tests need to reach them.

    def __init__(self, cursor, connect_as_app, connect_to_test_postgres):
        self.cursor = cursor
        self.connect_as_app = connect_as_app
        self.connect_to_test_postgres = connect_to_test_postgres
        self.database = cursor.connection.info.dbname
        self.user = {}
        self.org = {}
        self.data = {}

    def access(self, user_name, org_name):
        return make_access(self.user[user_name], self.org[org_name])

    def ids(self, org_name, kind):
        # Every id of one kind of business row of an organization
        return set(self.data[org_name]["ids"][kind])


def create_organization_data(world, org_name, rate, leg_km, expense_amount):
    # The business data of one organization, created through the services by
    # its own admin and worker.
    admin = ADMIN_OF[org_name]
    worker = WORKER_OF[org_name]
    admin_access = world.access(admin, org_name)
    worker_access = world.access(worker, org_name)
    worker_id = world.user[worker]

    data = {}
    data["client"] = add_client(admin_access, "Client", "Of" + org_name)
    data["service"] = add_service(
        admin_access, "Service " + org_name, default_hourly_rate=rate
    )
    data["trip"] = add_trip(
        worker_access, data["client"], "Home", "Shop", Decimal("3.20")
    )

    # A planned visit of the worker with an edited note, so a history exists
    data["visit"] = add_planned_visit(
        admin_access,
        data["client"],
        data["service"],
        planned_date=PLANNED_DATE,
        user_id=worker_id,
    )
    data["note"] = add_visit_note(worker_access, data["visit"], "Note of " + org_name)
    assert update_visit_note(admin_access, data["note"], "Edited note of " + org_name)

    # A completed visit with legs and an expense
    data["done_visit"] = add_planned_visit(
        admin_access,
        data["client"],
        data["service"],
        planned_date=PAST_DATE,
        user_id=worker_id,
    )
    assert save_visit_trip(worker_access, data["done_visit"], [make_leg(leg_km)])
    assert complete_visit(
        worker_access, data["done_visit"], completed_date=PAST_DATE, duration_minutes=60
    )
    data["expense"] = add_expense(
        worker_access, PAST_DATE, expense_amount, "customer", visit_id=data["done_visit"]
    )

    data["ids"] = {
        "client": [data["client"]],
        "service": [data["service"]],
        "trip": [data["trip"]],
        "visit": [data["visit"], data["done_visit"]],
        "note": [data["note"]],
        "expense": [data["expense"]],
    }
    return data


def create_dual_data_in_a(world):
    # "dual" is only a worker in A: a planned visit, a completed visit and a
    # company expense of its own.
    data = world.data["A"]
    admin_access = world.access("admin_a", "A")
    dual_access = world.access("dual", "A")
    dual_id = world.user["dual"]

    data["dual_visit"] = add_planned_visit(
        admin_access,
        data["client"],
        data["service"],
        planned_date=PLANNED_DATE,
        user_id=dual_id,
    )
    data["dual_done_visit"] = add_planned_visit(
        admin_access,
        data["client"],
        data["service"],
        planned_date=PAST_DATE,
        user_id=dual_id,
    )
    assert complete_visit(
        dual_access, data["dual_done_visit"], completed_date=PAST_DATE, duration_minutes=30
    )
    data["dual_expense"] = add_expense(dual_access, PAST_DATE, Decimal("5.00"), "company")

    data["ids"]["visit"].append(data["dual_visit"])
    data["ids"]["visit"].append(data["dual_done_visit"])
    data["ids"]["expense"].append(data["dual_expense"])


@pytest.fixture
def world(app_database, connect_to_test_postgres, monkeypatch):
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    for module in APP_MODULES:
        monkeypatch.setattr(f"{module}.get_postgres_connection", connect_as_app)

    world = World(cursor, connect_as_app, connect_to_test_postgres)

    # The application account cannot add organizations or memberships by
    # direct SQL here, so the owner of the tables sets the identities up.
    for name, global_role in USERS:
        user_id = insert_user(cursor, f"{name}.isolation@example.com", global_role)
        insert_account_auth_state(cursor, user_id)
        world.user[name] = user_id

    world.org["A"] = insert_organization(cursor, "Organization A")
    world.org["B"] = insert_organization(cursor, "Organization B")

    for org_name, user_name, role in MEMBERSHIPS:
        insert_membership(cursor, world.org[org_name], world.user[user_name], role)

    world.data["A"] = create_organization_data(
        world, "A", Decimal("30.00"), Decimal("3.50"), Decimal("12.50")
    )
    world.data["B"] = create_organization_data(
        world, "B", Decimal("100.00"), Decimal("7.00"), Decimal("200.00")
    )
    create_dual_data_in_a(world)

    return world


# HELPERS


def make_leg(distance_km):
    return {"start_location": "Home", "destination": "Shop", "distance_km": distance_km}


def outcome_of(function, *args, **kwargs):
    # What a call gives, as a value that can be compared: the result, or the
    # type and the message of the error. A record of another organization
    # must give the same outcome as a record that does not exist.
    try:
        result = function(*args, **kwargs)
    except Exception as error:
        return ("error", type(error).__name__, str(error))
    return ("result", result)


def ids_of(rows):
    ids = set()
    for row in rows:
        ids.add(row["id"])
    return ids


def snapshot(cursor):
    # Every row of the business tables and of the identity tables, read with
    # the owner connection. Fence and security versions are left out: every
    # protected write changes them.
    rows = {}
    for table in SNAPSHOT_TABLES:
        cursor.execute(sql.SQL("SELECT * FROM {} ORDER BY id").format(sql.Identifier(table)))
        rows[table] = cursor.fetchall()

    cursor.execute("SELECT id, email, display_name, role, is_active FROM users ORDER BY id")
    rows["users"] = cursor.fetchall()
    cursor.execute(
        "SELECT organization_id, user_id, role, is_active "
        "FROM organization_memberships ORDER BY id"
    )
    rows["memberships"] = cursor.fetchall()
    cursor.execute("SELECT id, name, is_active FROM organizations ORDER BY id")
    rows["organizations"] = cursor.fetchall()
    return rows


def get_active_admin_ids(cursor, organization_id):
    cursor.execute(
        "SELECT u.id FROM organization_memberships AS m "
        "JOIN users AS u ON u.id = m.user_id "
        "WHERE m.organization_id = %s AND m.role = 'admin' "
        "AND m.is_active AND u.is_active ORDER BY u.id",
        (organization_id,),
    )
    ids = []
    for row in cursor.fetchall():
        ids.append(row[0])
    return ids


def add_second_admin_to_a(world):
    # A second admin of A, for the tests where the admins race each other
    cursor = world.cursor
    user_id = insert_user(cursor, "admin_a2.isolation@example.com", "admin")
    insert_account_auth_state(cursor, user_id)
    insert_membership(cursor, world.org["A"], user_id, "admin")
    world.user["admin_a2"] = user_id


def wait_until_sessions_wait_for_locks(cursor, expected_count, timeout_seconds=10):
    # Like wait_until_waiting_for_lock(), but for several waiting sessions.
    # The sleep only paces the polling; the time limit stops the test
    # instead of hanging.
    deadline = time.monotonic() + timeout_seconds

    while time.monotonic() < deadline:
        cursor.execute(
            "SELECT COUNT(*) FROM pg_stat_activity "
            "WHERE datname = current_database() AND wait_event_type = 'Lock'"
        )

        if cursor.fetchone()[0] >= expected_count:
            return

        time.sleep(0.02)

    pytest.fail("The service calls did not wait for the row lock")


def run_two_calls_on_held_organization_lock(world, org_name, first, second):
    # An open owner transaction holds the row of the organization, as a
    # running change of its memberships does. Both calls are started and are
    # seen waiting for that row before the owner commits. first and second
    # are (function, args) tuples. Returns the two outcomes.
    holder = world.connect_to_test_postgres(database=world.database)

    try:
        with holder.cursor() as holder_cursor:
            holder_cursor.execute(
                "UPDATE organizations SET security_version = security_version + 1 "
                "WHERE id = %s",
                (world.org[org_name],),
            )

            thread_1, done_1, outcome_1 = start_in_thread(first[0], *first[1])
            wait_until_waiting_for_lock(world.cursor)
            thread_2, done_2, outcome_2 = start_in_thread(second[0], *second[1])
            wait_until_sessions_wait_for_locks(world.cursor, 2)

            assert not done_1.is_set()
            assert not done_2.is_set()

            holder.commit()
    finally:
        holder.close()

    thread_1.join(10)
    thread_2.join(10)
    assert done_1.is_set()
    assert done_2.is_set()

    return outcome_1, outcome_2


def split_outcomes(outcome_1, outcome_2):
    results = []
    errors = []
    for outcome in (outcome_1, outcome_2):
        if "error" in outcome:
            errors.append(outcome["error"])
        else:
            results.append(outcome["result"])
    return results, errors


# 1. IDOR: READING THE RECORDS OF ANOTHER ORGANIZATION

# label, function(access, id), key of the record in the data of the victim
READ_CASES = (
    ("client", get_client, "client"),
    ("service", get_service, "service"),
    ("trip", get_trip, "trip"),
    ("visit", get_visit, "visit"),
    ("note", find_visit_note, "note"),
    ("note history", get_visit_note_history, "note"),
    ("expense", get_expense, "expense"),
    ("visit trip details", get_visit_trip_details, "done_visit"),
    ("visit trip legs", get_visit_trip, "done_visit"),
    ("visit notes", get_visit_notes, "visit"),
    ("visit notes lookup", find_visit_notes, "visit"),
    ("visit expenses", get_visit_expenses, "done_visit"),
    ("client visits", get_client_visits, "client"),
    ("client notes", get_client_notes, "client"),
    ("client trips", get_trips, "client"),
)


def test_actors_cannot_read_records_of_another_organization(world):
    for own_org, other_org, actors in DIRECTIONS:
        victim = world.data[other_org]
        owner_access = world.access(ADMIN_OF[other_org], other_org)

        for label, function, key in READ_CASES:
            record_id = victim[key]

            # Control: the admin of the owning organization does see the
            # record, so the comparison below is not an empty one.
            seen = outcome_of(function, owner_access, record_id)
            missing_for_owner = outcome_of(function, owner_access, MISSING_ID)
            assert seen != missing_for_owner, label

            for actor in actors:
                access = world.access(actor, own_org)
                foreign = outcome_of(function, access, record_id)
                missing = outcome_of(function, access, MISSING_ID)

                assert foreign == missing, (label, actor, own_org)


def test_lists_never_return_rows_of_another_organization(world):
    for own_org, other_org, actors in DIRECTIONS:
        forbidden_clients = world.ids(other_org, "client")
        forbidden_services = world.ids(other_org, "service")
        forbidden_visits = world.ids(other_org, "visit")
        forbidden_expenses = world.ids(other_org, "expense")

        for actor in actors:
            access = world.access(actor, own_org)

            assert ids_of(get_clients(access)).isdisjoint(forbidden_clients)
            assert ids_of(get_services(access)).isdisjoint(forbidden_services)
            assert ids_of(get_planned_visits(access)).isdisjoint(forbidden_visits)
            assert ids_of(get_expenses(access)).isdisjoint(forbidden_expenses)
            assert ids_of(get_week_visits(access, PLANNED_WEEK_START)).isdisjoint(
                forbidden_visits
            )


def test_lists_hold_exactly_the_rows_the_actor_may_see(world):
    a = world.data["A"]
    expected = {
        "admin_a": {
            "visits": {a["visit"], a["dual_visit"]},
            "expenses": {a["expense"], a["dual_expense"]},
        },
        "worker_a": {
            "visits": {a["visit"]},
            "expenses": {a["expense"]},
        },
        "dual": {
            "visits": {a["dual_visit"]},
            "expenses": {a["dual_expense"]},
        },
    }

    for actor in ("admin_a", "worker_a", "dual"):
        access = world.access(actor, "A")

        assert ids_of(get_clients(access)) == {a["client"]}
        assert ids_of(get_services(access)) == {a["service"]}
        assert ids_of(get_planned_visits(access)) == expected[actor]["visits"]
        assert ids_of(get_week_visits(access, PLANNED_WEEK_START)) == expected[actor]["visits"]
        assert ids_of(get_expenses(access)) == expected[actor]["expenses"]

    b = world.data["B"]
    admin_b = world.access("admin_b", "B")
    assert ids_of(get_clients(admin_b)) == {b["client"]}
    assert ids_of(get_planned_visits(admin_b)) == {b["visit"]}
    assert ids_of(get_expenses(admin_b)) == {b["expense"]}


def test_admin_searches_for_rows_of_another_organization_are_empty(world):
    # An admin may search by client and by worker, but only inside the
    # organization: the ids of another organization find nothing.
    for own_org, other_org, actors in DIRECTIONS:
        victim = world.data[other_org]
        victim_worker_id = world.user[WORKER_OF[other_org]]
        access = world.access(ADMIN_OF[own_org], own_org)
        owner_access = world.access(ADMIN_OF[other_org], other_org)

        searches = (
            (get_client_visits, (victim["client"],), {}),
            (get_client_notes, (victim["client"],), {}),
            (get_trips, (victim["client"],), {}),
            (get_expenses, (), {"client_id": victim["client"]}),
            (get_expenses, (), {"user_id": victim_worker_id}),
            (get_planned_visits, (), {"user_id": victim_worker_id}),
            (get_week_visits, (PLANNED_WEEK_START,), {"user_id": victim_worker_id}),
        )

        for function, args, kwargs in searches:
            assert function(access, *args, **kwargs) == []

            # Control: the same search finds rows in the own organization
            assert len(function(owner_access, *args, **kwargs)) > 0


def test_user_lists_hold_only_the_members_of_the_organization(world):
    members_a = {world.user["admin_a"], world.user["worker_a"], world.user["dual"]}
    members_b = {world.user["admin_b"], world.user["worker_b"], world.user["dual"]}

    assert ids_of(get_users(world.access("admin_a", "A"))) == members_a
    assert ids_of(get_users(world.access("admin_b", "B"))) == members_b
    # The same account is a member of both, with the role of each membership
    assert ids_of(get_users(world.access("dual", "B"))) == members_b


# 2. IDOR: CHANGING THE RECORDS OF ANOTHER ORGANIZATION


def write_cases():
    # label, function(access, id, ...), key of the record in the data of the
    # victim, further arguments and keyword arguments.
    return (
        ("update client", update_client, "client", ({"city": "Hacked"},), {}),
        ("archive client", archive_client, "client", (), {}),
        ("rename service", update_service, "service", ({"name": "Hacked"},), {}),
        (
            "change hourly rate",
            update_service,
            "service",
            ({"default_hourly_rate": Decimal("1.00")},),
            {},
        ),
        ("update trip", update_trip, "trip", ({"destination": "Hacked"},), {}),
        ("delete trip", delete_trip, "trip", (), {}),
        ("update visit", update_visit, "visit", ({"priority": 1},), {}),
        ("cancel visit", cancel_visit, "visit", (), {}),
        (
            "complete visit",
            complete_visit,
            "visit",
            (),
            {"completed_date": PAST_DATE, "duration_minutes": 30},
        ),
        ("update note", update_visit_note, "note", ("Hacked",), {}),
        ("update expense", update_expense, "expense", ({"amount": Decimal("1.00")},), {}),
        ("save trip legs", save_visit_trip, "done_visit", ([make_leg(Decimal("9.00"))],), {}),
    )


def test_actors_cannot_change_records_of_another_organization(world):
    for own_org, other_org, actors in DIRECTIONS:
        victim = world.data[other_org]
        own_worker_id = world.user[WORKER_OF[own_org]]
        before = snapshot(world.cursor)

        # A worker of the own organization is a valid new worker for it
        cases = write_cases() + (
            ("change visit worker", change_visit_worker, "visit", (own_worker_id,), {}),
        )

        for actor in actors:
            access = world.access(actor, own_org)

            for label, function, key, args, kwargs in cases:
                foreign = outcome_of(function, access, victim[key], *args, **kwargs)
                missing = outcome_of(function, access, MISSING_ID, *args, **kwargs)

                assert foreign == missing, (label, actor, own_org)
                assert foreign != ("result", True), (label, actor, own_org)

            # Not a single row, in either organization, has changed
            assert snapshot(world.cursor) == before, (actor, own_org)


def test_notes_of_another_organization_cannot_be_added(world):
    # A note on a visit of another organization looks like a note on a
    # visit that does not exist
    before = snapshot(world.cursor)

    for own_org, other_org, actors in DIRECTIONS:
        victim_visit = world.data[other_org]["visit"]

        for actor in actors:
            access = world.access(actor, own_org)
            foreign = outcome_of(add_visit_note, access, victim_visit, "Forged note")
            missing = outcome_of(add_visit_note, access, MISSING_ID, "Forged note")

            assert foreign == missing
            assert foreign[0] == "error"
            assert foreign[1] == "VisitNotFoundError"

    assert snapshot(world.cursor) == before


# 3. WRONG REFERENCES


def reference_cases(world):
    # label, function(access, ...), the call with a reference to the other
    # organization and the call with a reference that does not exist. A call
    # is (args, kwargs). The actor acts in A, the reference points to B.
    a = world.data["A"]
    b = world.data["B"]
    worker_b_id = world.user["worker_b"]
    visit_args = (a["service"],)
    expense_args = (PAST_DATE, Decimal("1.00"), "customer")
    company_args = (PAST_DATE, Decimal("1.00"), "company")
    trip_args = ("Home", "Shop", Decimal("1.00"))

    return (
        (
            "visit with a client of B",
            add_planned_visit,
            ((b["client"],) + visit_args, {"planned_date": PLANNED_DATE}),
            ((MISSING_ID,) + visit_args, {"planned_date": PLANNED_DATE}),
        ),
        (
            "visit with a service of B",
            add_planned_visit,
            ((a["client"], b["service"]), {"planned_date": PLANNED_DATE}),
            ((a["client"], MISSING_ID), {"planned_date": PLANNED_DATE}),
        ),
        (
            "visit with a service of B and a given price",
            add_planned_visit,
            (
                (a["client"], b["service"]),
                {"planned_date": PLANNED_DATE, "price": Decimal("10.00")},
            ),
            (
                (a["client"], MISSING_ID),
                {"planned_date": PLANNED_DATE, "price": Decimal("10.00")},
            ),
        ),
        (
            "visit for a worker of B",
            add_planned_visit,
            ((a["client"], a["service"]), {"planned_date": PLANNED_DATE, "user_id": worker_b_id}),
            ((a["client"], a["service"]), {"planned_date": PLANNED_DATE, "user_id": MISSING_ID}),
        ),
        (
            "visit changed to a service of B",
            update_visit,
            ((a["visit"], {"service_id": b["service"]}), {}),
            ((a["visit"], {"service_id": MISSING_ID}), {}),
        ),
        (
            "visit given to a worker of B",
            change_visit_worker,
            ((a["visit"], worker_b_id), {}),
            ((a["visit"], MISSING_ID), {}),
        ),
        (
            "note on a visit of B",
            add_visit_note,
            ((b["visit"], "Forged note"), {}),
            ((MISSING_ID, "Forged note"), {}),
        ),
        (
            "expense on a visit of B",
            add_expense,
            (expense_args, {"visit_id": b["done_visit"]}),
            (expense_args, {"visit_id": MISSING_ID}),
        ),
        (
            "expense of a worker of B",
            add_expense,
            (company_args, {"user_id": worker_b_id}),
            (company_args, {"user_id": MISSING_ID}),
        ),
        (
            "expense moved to a visit of B",
            update_expense,
            ((a["expense"], {"visit_id": b["done_visit"]}), {}),
            ((a["expense"], {"visit_id": MISSING_ID}), {}),
        ),
        (
            "trip for a client of B",
            add_trip,
            ((b["client"],) + trip_args, {}),
            ((MISSING_ID,) + trip_args, {}),
        ),
        (
            "trip legs on a visit of B",
            save_visit_trip,
            ((b["visit"], [make_leg(Decimal("1.00"))]), {}),
            ((MISSING_ID, [make_leg(Decimal("1.00"))]), {}),
        ),
    )


def test_references_to_another_organization_look_like_missing_records(world):
    before = snapshot(world.cursor)

    for actor in ("admin_a", "worker_a", "dual"):
        access = world.access(actor, "A")

        for label, function, wrong_call, missing_call in reference_cases(world):
            wrong = outcome_of(function, access, *wrong_call[0], **wrong_call[1])
            missing = outcome_of(function, access, *missing_call[0], **missing_call[1])

            assert wrong == missing, (label, actor)

            # Rejected: an error, or False, never a new id or True
            assert wrong[0] == "error" or wrong[1] is False, (label, actor)

    # Nothing was inserted or changed
    assert snapshot(world.cursor) == before


def test_wrong_references_give_the_not_found_errors(world):
    # The exact errors that the admin of A gets, so the API can answer
    # "not found" for them
    expected = {
        "visit with a client of B": "ClientNotFoundError",
        "visit with a service of B": "ServiceNotFoundError",
        "visit with a service of B and a given price": "ServiceNotFoundError",
        "visit for a worker of B": "UserNotFoundError",
        "visit changed to a service of B": "ServiceNotFoundError",
        "visit given to a worker of B": "InvalidTargetUserError",
        "note on a visit of B": "VisitNotFoundError",
        "expense on a visit of B": "VisitNotFoundError",
        "expense of a worker of B": "UserNotFoundError",
        "expense moved to a visit of B": "VisitNotFoundError",
        "trip for a client of B": "ClientNotFoundError",
    }
    access = world.access("admin_a", "A")

    for label, function, wrong_call, missing_call in reference_cases(world):
        wrong = outcome_of(function, access, *wrong_call[0], **wrong_call[1])

        if label in expected:
            assert wrong[0] == "error", label
            assert wrong[1] == expected[label], label
        else:
            # Trip legs on a visit of B: False, as for a missing visit
            assert wrong == ("result", False), label


def test_references_inside_one_organization_still_work(world):
    # Control for the tests above: the same calls with references of the own
    # organization succeed, so the rejections are about the organization.
    a = world.data["A"]
    access = world.access("admin_a", "A")
    dual_id = world.user["dual"]

    visit_id = add_planned_visit(
        access, a["client"], a["service"], planned_date=PLANNED_DATE, user_id=dual_id
    )
    assert type(visit_id) is int
    assert update_visit(access, a["visit"], {"service_id": a["service"]})
    assert change_visit_worker(access, a["visit"], dual_id)
    assert type(add_visit_note(access, a["visit"], "Own note")) is int
    assert type(add_expense(access, PAST_DATE, Decimal("1.00"), "customer", visit_id=visit_id)) is int
    assert type(add_expense(access, PAST_DATE, Decimal("1.00"), "company", user_id=dual_id)) is int
    assert type(add_trip(access, a["client"], "Home", "Shop", Decimal("1.00"))) is int


# 4. FORGERY: A SELECTED ORGANIZATION IS NEVER PROOF


def forged_calls(world):
    # Calls without the access argument, for the organization B. Every one of
    # them reads or writes inside the organization of the access.
    b = world.data["B"]
    return (
        ("get_clients", get_clients, ()),
        ("get_client", get_client, (b["client"],)),
        ("get_planned_visits", get_planned_visits, ()),
        ("get_expenses", get_expenses, ()),
        ("get_users", get_users, ()),
        ("get_organization", get_organization, ()),
        ("add_client", add_client, ("Forged", "Client")),
        ("update_client", update_client, (b["client"], {"city": "Forged"})),
        ("add_trip", add_trip, (b["client"], "Forged", "Forged", Decimal("1.00"))),
        ("add_expense", add_expense, (PAST_DATE, Decimal("1.00"), "company")),
        ("add_user", add_user, ("forged.user@example.com", "Forged", "admin")),
        ("deactivate_user", deactivate_user, (world.user["worker_b"],)),
    )


def test_selected_organization_without_membership_is_denied(world):
    # admin_a and worker_a have no membership in B: selecting B proves nothing
    before = snapshot(world.cursor)

    for actor in ("admin_a", "worker_a"):
        access = world.access(actor, "B")

        for label, function, args in forged_calls(world):
            with pytest.raises(OrganizationAccessDeniedError):
                function(access, *args)

    assert snapshot(world.cursor) == before


def test_unknown_organization_gives_the_same_answer_as_a_foreign_one(world):
    for actor in ("admin_a", "worker_a"):
        foreign_access = world.access(actor, "B")
        unknown_access = OrganizationAccess(
            DevelopmentPrincipal(world.user[actor]), UNKNOWN_ORGANIZATION
        )

        for label, function, args in forged_calls(world):
            foreign = outcome_of(function, foreign_access, *args)
            unknown = outcome_of(function, unknown_access, *args)

            assert foreign == unknown, (label, actor)
            assert foreign[1] == "OrganizationAccessDeniedError", (label, actor)


def test_plain_values_are_refused_as_access(world):
    before = snapshot(world.cursor)
    forged_values = (
        world.user["admin_a"],
        {"user_id": world.user["admin_a"], "organization_id": world.org["B"]},
        (world.user["admin_a"], world.org["B"]),
        None,
        "admin_a",
    )

    for value in forged_values:
        for label, function, args in forged_calls(world):
            with pytest.raises(ValueError):
                function(value, *args)

    assert snapshot(world.cursor) == before


# 5. HORIZONTAL AND VERTICAL ESCALATION


def admin_only_calls(world):
    # Calls without the access argument that only an admin of A may make
    a = world.data["A"]
    worker_a_id = world.user["worker_a"]
    return (
        ("add_client", add_client, ("Forged", "Client")),
        ("add_service", add_service, ("Forged service",)),
        ("update_client", update_client, (a["client"], {"city": "Forged"})),
        ("archive_client", archive_client, (a["client"],)),
        (
            "change hourly rate",
            update_service,
            (a["service"], {"default_hourly_rate": Decimal("1.00")}),
        ),
        ("change_visit_worker", change_visit_worker, (a["visit"], world.user["dual"])),
        ("get_users", get_users, ()),
        ("add_user", add_user, ("forged.user@example.com", "Forged", "admin")),
        ("update_user", update_user, (worker_a_id, {"role": "admin"})),
        ("deactivate_user", deactivate_user, (worker_a_id,)),
    )


def test_admin_of_another_organization_is_only_a_worker_here(world):
    # "dual" is an admin in B, but in A the role of its membership counts
    before = snapshot(world.cursor)
    access = world.access("dual", "A")

    for label, function, args in admin_only_calls(world):
        with pytest.raises(AdminRequiredError):
            function(access, *args)

    assert snapshot(world.cursor) == before


def test_worker_of_a_cannot_use_admin_calls_either(world):
    before = snapshot(world.cursor)
    access = world.access("worker_a", "A")

    for label, function, args in admin_only_calls(world):
        with pytest.raises(AdminRequiredError):
            function(access, *args)

    assert snapshot(world.cursor) == before


def test_dual_member_sees_only_its_own_rows_in_a(world):
    a = world.data["A"]
    access = world.access("dual", "A")

    # Own rows are visible
    assert get_visit(access, a["dual_visit"]) is not None
    assert get_expense(access, a["dual_expense"]) is not None

    # The rows of the other worker of A are missing for it
    assert get_visit(access, a["visit"]) is None
    assert get_visit(access, a["done_visit"]) is None
    assert get_expense(access, a["expense"]) is None
    assert get_visit_notes(access, a["visit"]) == []
    assert get_visit_note_history(access, a["note"]) == []
    assert get_visit_expenses(access, a["done_visit"]) == []
    assert get_visit_trip(access, a["done_visit"]) == []
    assert get_visit_trip_details(access, a["done_visit"]) is None
    assert find_visit_notes(access, a["visit"]) is None
    assert find_visit_note(access, a["note"]) is None
    assert ids_of(get_client_visits(access, a["client"], status="completed")) == {
        a["dual_done_visit"]
    }
    assert ids_of(get_client_visits(access, a["client"])) == {
        a["dual_visit"],
        a["dual_done_visit"],
    }

    # Asking for the other worker by id does not help
    with pytest.raises(PermissionError):
        get_planned_visits(access, user_id=world.user["worker_a"])
    with pytest.raises(PermissionError):
        get_expenses(access, user_id=world.user["worker_a"])

    # It may read itself in the user list, not the others
    own = get_user(access, world.user["dual"])
    assert own["role"] == "worker"
    assert get_user(access, world.user["worker_a"]) is None
    assert get_user(access, world.user["admin_a"]) is None


def test_dual_member_has_the_role_of_each_organization(world):
    admin_access_b = world.access("dual", "B")
    client_id = add_client(admin_access_b, "Dual", "Client")

    assert type(client_id) is int
    assert client_id in ids_of(get_clients(admin_access_b))
    assert client_id not in ids_of(get_clients(world.access("dual", "A")))
    assert get_user(admin_access_b, world.user["dual"])["role"] == "admin"
    assert get_user(world.access("dual", "A"), world.user["dual"])["role"] == "worker"


def test_admin_of_another_organization_cannot_manage_these_users(world):
    admin_b = world.access("admin_b", "B")
    before = snapshot(world.cursor)

    for name in ("admin_a", "worker_a"):
        user_id = world.user[name]

        assert get_user(admin_b, user_id) is None
        assert get_user(admin_b, MISSING_ID) is None

        changes = (
            {"display_name": "Hacked"},
            {"email": "hacked.isolation@example.com"},
            {"role": "worker"},
            {"role": "admin"},
        )
        for change in changes:
            foreign = outcome_of(update_user, admin_b, user_id, change)
            missing = outcome_of(update_user, admin_b, MISSING_ID, change)
            assert foreign == missing == ("result", False), (name, change)

        foreign = outcome_of(deactivate_user, admin_b, user_id)
        missing = outcome_of(deactivate_user, admin_b, MISSING_ID)
        assert foreign == missing == ("result", False), name

    # The accounts and the memberships of A are untouched
    assert snapshot(world.cursor) == before


def test_admin_of_a_cannot_manage_users_of_b_either(world):
    admin_a = world.access("admin_a", "A")
    before = snapshot(world.cursor)

    assert get_user(admin_a, world.user["admin_b"]) is None
    assert get_user(admin_a, world.user["worker_b"]) is None
    assert update_user(admin_a, world.user["worker_b"], {"role": "admin"}) is False
    assert deactivate_user(admin_a, world.user["worker_b"]) is False
    assert world.user["worker_b"] not in ids_of(get_users(admin_a))

    assert snapshot(world.cursor) == before


def test_admin_of_another_organization_cannot_add_an_existing_user(world):
    # An existing account of A cannot be given a membership in B through the
    # users service: the address is taken, and nothing is added.
    admin_b = world.access("admin_b", "B")
    before = snapshot(world.cursor)

    with pytest.raises(DuplicateEmailError):
        add_user(admin_b, "worker_a.isolation@example.com", "Taken", "admin")

    assert world.user["worker_a"] not in ids_of(get_users(admin_b))
    assert snapshot(world.cursor) == before


def test_shared_account_data_cannot_be_changed_from_one_organization(world):
    # "dual" belongs to A too: its name and address are shared, so the admin
    # of B cannot change them
    admin_b = world.access("admin_b", "B")
    before = snapshot(world.cursor)

    with pytest.raises(OrganizationAccessDeniedError):
        update_user(admin_b, world.user["dual"], {"display_name": "Renamed"})

    with pytest.raises(OrganizationAccessDeniedError):
        update_user(admin_b, world.user["dual"], {"email": "renamed.isolation@example.com"})

    assert snapshot(world.cursor) == before


def test_role_change_in_one_organization_leaves_the_other_membership(world):
    admin_b = world.access("admin_b", "B")
    dual_id = world.user["dual"]

    assert update_user(admin_b, dual_id, {"role": "worker"}) is True

    assert get_user(admin_b, dual_id)["role"] == "worker"
    assert get_user(world.access("dual", "A"), dual_id)["role"] == "worker"

    # The membership in A is still an active worker membership
    world.cursor.execute(
        "SELECT role, is_active FROM organization_memberships "
        "WHERE organization_id = %s AND user_id = %s",
        (world.org["A"], dual_id),
    )
    assert world.cursor.fetchone() == ("worker", True)


# 6. REPORTS


def test_admin_reports_hold_only_the_rows_of_the_organization(world):
    a = world.data["A"]
    access = world.access("admin_a", "A")

    work_hours = get_work_hours_report(access, PERIOD_START, PERIOD_END)
    assert work_hours["completed_visit_count"] == 2
    assert work_hours["completed_minutes"] == 90
    assert work_hours["planned_visit_count"] == 0
    worker_ids = set()
    for worker in work_hours["workers"]:
        worker_ids.add(worker["user_id"])
    assert worker_ids == {world.user["worker_a"], world.user["dual"]}
    service_ids = set()
    for service in work_hours["services"]:
        service_ids.add(service["service_id"])
    assert service_ids == {a["service"]}

    mileage = get_mileage_report(access, PERIOD_START, PERIOD_END)
    assert mileage["distance_km"] == Decimal("3.50")

    # The value of A is 30.00 + 15.00. The 100.00 of B is not in it.
    revenue = get_revenue_report(access, PERIOD_START, PERIOD_END)
    assert revenue["service_value"] == Decimal("45.00")
    client_ids = set()
    for client in revenue["clients"]:
        client_ids.add(client["client_id"])
    assert client_ids == {a["client"]}

    # The expenses of A are 12.50 + 5.00. The 200.00 of B is not in it.
    expenses = get_expense_report(access, PERIOD_START, PERIOD_END)
    assert expenses["expense_count"] == 2
    assert expenses["total_amount"] == Decimal("17.50")

    client_report = get_client_report(access, PERIOD_START, PERIOD_END)
    reported_clients = set()
    for client in client_report["clients"]:
        reported_clients.add(client["client_id"])
    assert reported_clients == {a["client"]}

    summary = get_monthly_summary(access, 2025, 3)
    assert summary["expenses"]["total_amount"] == Decimal("17.50")
    assert summary["revenue"]["service_value"] == Decimal("45.00")
    assert summary["mileage"]["distance_km"] == Decimal("3.50")
    assert summary["work_hours"]["completed_visit_count"] == 2


def test_reports_of_b_do_not_contain_the_rows_of_a(world):
    b = world.data["B"]

    # The admin of B and "dual" (an admin in B) get the same report: dual has
    # no visits in B, and its work in A is not part of it.
    for actor in ("admin_b", "dual"):
        access = world.access(actor, "B")

        revenue = get_revenue_report(access, PERIOD_START, PERIOD_END)
        assert revenue["service_value"] == Decimal("100.00")
        assert get_mileage_report(access, PERIOD_START, PERIOD_END)["distance_km"] == Decimal(
            "7.00"
        )

        expenses = get_expense_report(access, PERIOD_START, PERIOD_END)
        assert expenses["expense_count"] == 1
        assert expenses["total_amount"] == Decimal("200.00")

        work_hours = get_work_hours_report(access, PERIOD_START, PERIOD_END)
        assert work_hours["completed_visit_count"] == 1
        assert work_hours["completed_minutes"] == 60
        worker_ids = set()
        for worker in work_hours["workers"]:
            worker_ids.add(worker["user_id"])
        assert worker_ids == {world.user["worker_b"]}
        service_ids = set()
        for service in work_hours["services"]:
            service_ids.add(service["service_id"])
        assert service_ids == {b["service"]}


def test_worker_reports_hold_only_the_own_rows(world):
    expected = {
        # actor: visits, minutes, distance, value, expense count, expense total
        "worker_a": (1, 60, Decimal("3.50"), Decimal("30.00"), 1, Decimal("12.50")),
        "dual": (1, 30, Decimal("0.00"), Decimal("15.00"), 1, Decimal("5.00")),
    }

    for actor, values in expected.items():
        access = world.access(actor, "A")
        visits, minutes, distance, value, expense_count, expense_total = values

        work_hours = get_work_hours_report(access, PERIOD_START, PERIOD_END)
        assert work_hours["completed_visit_count"] == visits, actor
        assert work_hours["completed_minutes"] == minutes, actor
        assert len(work_hours["workers"]) == 1, actor
        assert work_hours["workers"][0]["user_id"] == world.user[actor], actor

        assert get_mileage_report(access, PERIOD_START, PERIOD_END)["distance_km"] == distance
        assert get_revenue_report(access, PERIOD_START, PERIOD_END)["service_value"] == value

        expenses = get_expense_report(access, PERIOD_START, PERIOD_END)
        assert expenses["expense_count"] == expense_count, actor
        assert expenses["total_amount"] == expense_total, actor


def load_report_result(world, user_name, org_name):
    access = world.access(user_name, org_name)
    source = PostgresReportDataSource(access)
    period = ReportPeriod(PERIOD_START, PERIOD_END, False)
    request = ReportRequest(world.user[user_name], period)
    return source.load(request)


def test_report_data_source_is_limited_to_the_organization(world):
    admin_a = load_report_result(world, "admin_a", "A")
    assert admin_a.completed_visit_count == 2
    assert admin_a.completed_minutes == 90
    assert admin_a.service_value == Decimal("45.00")
    assert admin_a.expense_count == 2
    assert admin_a.total_amount == Decimal("17.50")

    worker_a = load_report_result(world, "worker_a", "A")
    assert worker_a.completed_visit_count == 1
    assert worker_a.service_value == Decimal("30.00")
    assert worker_a.total_amount == Decimal("12.50")

    admin_b = load_report_result(world, "admin_b", "B")
    assert admin_b.completed_visit_count == 1
    assert admin_b.service_value == Decimal("100.00")
    assert admin_b.total_amount == Decimal("200.00")


def test_report_data_source_refuses_a_foreign_organization_and_a_foreign_actor(world):
    # No membership in B
    with pytest.raises(OrganizationAccessDeniedError):
        load_report_result(world, "admin_a", "B")

    with pytest.raises(OrganizationAccessDeniedError):
        get_work_hours_report(world.access("admin_a", "B"), PERIOD_START, PERIOD_END)

    with pytest.raises(OrganizationAccessDeniedError):
        get_expense_report(world.access("worker_a", "B"), PERIOD_START, PERIOD_END)

    # The actor of a request must be the user of the access: a worker cannot
    # ask for the report of an admin
    source = PostgresReportDataSource(world.access("worker_a", "A"))
    period = ReportPeriod(PERIOD_START, PERIOD_END, False)

    with pytest.raises(ValueError):
        source.load(ReportRequest(world.user["admin_a"], period))


# 7. INACTIVE ORGANIZATION AND INACTIVE MEMBERSHIP


def test_inactive_organization_denies_every_member_but_not_other_organizations(world):
    b = world.data["B"]
    assert set_organization_active(world.org["B"], False) is True

    for actor in ("admin_b", "worker_b", "dual"):
        access = world.access(actor, "B")

        with pytest.raises(OrganizationAccessDeniedError):
            get_clients(access)

        with pytest.raises(OrganizationAccessDeniedError):
            get_organization(access)

        with pytest.raises(OrganizationAccessDeniedError):
            add_trip(access, b["client"], "Home", "Shop", Decimal("1.00"))

        with pytest.raises(OrganizationAccessDeniedError):
            add_expense(access, PAST_DATE, Decimal("1.00"), "company")

    # Organization A, where "dual" is also a member, is not affected
    for actor in ("admin_a", "worker_a", "dual"):
        access = world.access(actor, "A")
        assert ids_of(get_clients(access)) == {world.data["A"]["client"]}

    worker_a = world.access("worker_a", "A")
    assert type(add_trip(worker_a, world.data["A"]["client"], "Home", "Shop", Decimal("1.00"))) is int

    # Activating the organization again gives the access back
    assert set_organization_active(world.org["B"], True) is True
    assert ids_of(get_clients(world.access("worker_b", "B"))) == {b["client"]}


def test_deactivated_membership_is_denied_only_in_that_organization(world):
    a = world.data["A"]
    b = world.data["B"]
    dual_id = world.user["dual"]

    assert deactivate_user(world.access("admin_a", "A"), dual_id) is True

    dual_in_a = world.access("dual", "A")
    with pytest.raises(OrganizationAccessDeniedError):
        get_clients(dual_in_a)
    with pytest.raises(OrganizationAccessDeniedError):
        add_trip(dual_in_a, a["client"], "Home", "Shop", Decimal("1.00"))

    # The account has another active membership, so it works there
    world.cursor.execute("SELECT is_active FROM users WHERE id = %s", (dual_id,))
    assert world.cursor.fetchone() == (True,)

    dual_in_b = world.access("dual", "B")
    assert ids_of(get_clients(dual_in_b)) == {b["client"]}
    assert type(add_trip(dual_in_b, b["client"], "Home", "Shop", Decimal("1.00"))) is int

    # Everyone else of A still works
    assert ids_of(get_clients(world.access("worker_a", "A"))) == {a["client"]}


def test_deactivated_only_membership_denies_the_account(world):
    a = world.data["A"]
    worker_id = world.user["worker_a"]
    before = snapshot(world.cursor)

    assert deactivate_user(world.access("admin_a", "A"), worker_id) is True

    worker_in_a = world.access("worker_a", "A")
    for function, args in (
        (get_clients, ()),
        (add_trip, (a["client"], "Home", "Shop", Decimal("1.00"))),
    ):
        # The account ends with its last membership, so the answer is the
        # one of an inactive account or of a denied membership
        with pytest.raises((OrganizationAccessDeniedError, InactiveUserError)):
            function(worker_in_a, *args)

    # The admin still works, and no business row was removed or changed
    assert ids_of(get_clients(world.access("admin_a", "A"))) == {a["client"]}
    after = snapshot(world.cursor)
    for table in SNAPSHOT_TABLES:
        assert after[table] == before[table], table


# 8. CONCURRENCY


def test_admins_demoting_each_other_concurrently_leave_one_admin(world):
    add_second_admin_to_a(world)
    admin_id = world.user["admin_a"]
    second_id = world.user["admin_a2"]
    admin_access = world.access("admin_a", "A")
    second_access = world.access("admin_a2", "A")

    outcome_1, outcome_2 = run_two_calls_on_held_organization_lock(
        world,
        "A",
        (update_user, (admin_access, second_id, {"role": "worker"})),
        (update_user, (second_access, admin_id, {"role": "worker"})),
    )

    # Both waited for the organization row. The first one demoted the other
    # admin, so the second one is no admin any more when it gets the row.
    results, errors = split_outcomes(outcome_1, outcome_2)
    assert results == [True]
    assert len(errors) == 1
    assert isinstance(errors[0], (AdminRequiredError, LastActiveAdminError))

    # Exactly one admin is left
    admins = get_active_admin_ids(world.cursor, world.org["A"])
    assert len(admins) == 1
    assert admins[0] in (admin_id, second_id)


def test_admins_demoting_themselves_concurrently_fail_with_last_active_admin(world):
    add_second_admin_to_a(world)
    admin_id = world.user["admin_a"]
    second_id = world.user["admin_a2"]

    outcome_1, outcome_2 = run_two_calls_on_held_organization_lock(
        world,
        "A",
        (update_user, (world.access("admin_a", "A"), admin_id, {"role": "worker"})),
        (update_user, (world.access("admin_a2", "A"), second_id, {"role": "worker"})),
    )

    # The second one finds that the first one has already left the role, so
    # it would be the last active admin.
    results, errors = split_outcomes(outcome_1, outcome_2)
    assert results == [True]
    assert len(errors) == 1
    assert isinstance(errors[0], LastActiveAdminError)

    # The admin whose call failed is the one that is left
    if "error" in outcome_1:
        remaining = admin_id
    else:
        remaining = second_id
    assert get_active_admin_ids(world.cursor, world.org["A"]) == [remaining]


def test_admins_deactivating_each_other_concurrently_leave_one_admin(world):
    add_second_admin_to_a(world)
    admin_id = world.user["admin_a"]
    second_id = world.user["admin_a2"]

    outcome_1, outcome_2 = run_two_calls_on_held_organization_lock(
        world,
        "A",
        (deactivate_user, (world.access("admin_a", "A"), second_id)),
        (deactivate_user, (world.access("admin_a2", "A"), admin_id)),
    )

    # The first one ended the membership and the account of the other admin,
    # so the second one is refused as an inactive account or member.
    results, errors = split_outcomes(outcome_1, outcome_2)
    assert results == [True]
    assert len(errors) == 1
    assert isinstance(errors[0], (InactiveUserError, OrganizationAccessDeniedError))

    admins = get_active_admin_ids(world.cursor, world.org["A"])
    assert len(admins) == 1


def run_write_while_membership_is_deactivated(world, member, org_name, function, *args):
    # An open owner transaction deactivates the membership of the member and
    # writes its fence row, as users.deactivate_user does. The write of the
    # member is started, seen waiting for the fence row, and only then is the
    # deactivation committed. Returns the outcome of the write.
    access = world.access(member, org_name)
    holder = world.connect_to_test_postgres(database=world.database)

    try:
        with holder.cursor() as holder_cursor:
            holder_cursor.execute(
                "UPDATE organization_memberships "
                "SET is_active = FALSE, fence_version = fence_version + 1 "
                "WHERE organization_id = %s AND user_id = %s",
                (world.org[org_name], world.user[member]),
            )

            thread, done, outcome = start_in_thread(function, access, *args)
            wait_until_waiting_for_lock(world.cursor)
            assert not done.is_set()

            holder.commit()
    finally:
        holder.close()

    thread.join(10)
    assert done.is_set()

    return outcome


@pytest.mark.parametrize("case", ["add_trip", "update_client", "add_expense", "add_note"])
def test_write_waiting_for_the_fence_is_refused_after_the_membership_ends(world, case):
    a = world.data["A"]
    before = snapshot(world.cursor)

    if case == "add_trip":
        member = "worker_a"
        function = add_trip
        args = (a["client"], "Ghost", "Ghost", Decimal("1.00"))
    elif case == "update_client":
        member = "admin_a"
        function = update_client
        args = (a["client"], {"city": "Ghost"})
    elif case == "add_expense":
        member = "worker_a"
        function = add_expense
        args = (PAST_DATE, Decimal("1.00"), "company")
    else:
        member = "worker_a"
        function = add_visit_note
        args = (a["visit"], "Ghost note")

    outcome = run_write_while_membership_is_deactivated(world, member, "A", function, *args)

    assert "result" not in outcome
    assert isinstance(outcome.get("error"), OrganizationAccessDeniedError)

    # Nothing was written: the business rows are the same as before
    after = snapshot(world.cursor)
    for table in SNAPSHOT_TABLES:
        assert after[table] == before[table], table

    # The membership of the member is the only change
    world.cursor.execute(
        "SELECT is_active FROM organization_memberships "
        "WHERE organization_id = %s AND user_id = %s",
        (world.org["A"], world.user[member]),
    )
    assert world.cursor.fetchone() == (False,)


# 9. THE DATABASE KEEPS REFERENCES INSIDE ONE ORGANIZATION


def direct_insert_cases(world):
    # constraint, statement, values that cross the organizations (a row of A
    # that points to B), values of the same statement that stay in one
    # organization. The statements are run by the application account
    # itself, so no service check is in between.
    a = world.data["A"]
    b = world.data["B"]
    org_a = world.org["A"]
    org_b = world.org["B"]
    admin_a = world.user["admin_a"]
    admin_b = world.user["admin_b"]
    worker_a = world.user["worker_a"]
    worker_b = world.user["worker_b"]

    visit_sql = (
        "INSERT INTO visits "
        "(organization_id, client_id, service_id, user_id, created_by_user_id) "
        "VALUES (%s, %s, %s, %s, %s)"
    )
    expense_sql = (
        "INSERT INTO expenses "
        "(organization_id, visit_id, expense_date, amount, category, user_id, "
        "created_by_user_id) VALUES (%s, %s, %s, %s, %s, %s, %s)"
    )

    return (
        (
            "fk_visit_notes_organization_visit",
            "INSERT INTO visit_notes (organization_id, visit_id, content, "
            "created_by_user_id) VALUES (%s, %s, 'Forged note', %s)",
            (org_a, b["visit"], admin_a),
            (org_b, b["visit"], admin_b),
        ),
        (
            "fk_trips_organization_client",
            "INSERT INTO trips (organization_id, client_id, start_location, "
            "destination, created_by_user_id) VALUES (%s, %s, 'Home', 'Shop', %s)",
            (org_a, b["client"], admin_a),
            (org_b, b["client"], admin_b),
        ),
        (
            "fk_visits_organization_client",
            visit_sql,
            (org_a, b["client"], a["service"], worker_a, admin_a),
            (org_a, a["client"], a["service"], worker_a, admin_a),
        ),
        (
            "fk_visits_organization_service",
            visit_sql,
            (org_a, a["client"], b["service"], worker_a, admin_a),
            (org_a, a["client"], a["service"], worker_a, admin_a),
        ),
        (
            "fk_visits_organization_member",
            visit_sql,
            (org_a, a["client"], a["service"], worker_b, admin_a),
            (org_a, a["client"], a["service"], worker_a, admin_a),
        ),
        (
            "fk_expenses_organization_visit",
            expense_sql,
            (org_a, b["done_visit"], PAST_DATE, Decimal("1.00"), "customer", worker_a, admin_a),
            (org_a, a["done_visit"], PAST_DATE, Decimal("1.00"), "customer", worker_a, admin_a),
        ),
        (
            "fk_expenses_organization_member",
            expense_sql,
            (org_a, None, PAST_DATE, Decimal("1.00"), "company", worker_b, admin_a),
            (org_a, None, PAST_DATE, Decimal("1.00"), "company", worker_a, admin_a),
        ),
        (
            "fk_visit_trip_legs_organization_visit",
            "INSERT INTO visit_trip_legs (organization_id, visit_id, position, "
            "start_location, destination, created_by_user_id) "
            "VALUES (%s, %s, 99, 'Home', 'Shop', %s)",
            (org_a, b["done_visit"], admin_a),
            (org_b, b["done_visit"], admin_b),
        ),
    )


def test_composite_foreign_keys_stop_cross_organization_rows_in_direct_sql(world):
    # Removal check: if a service forgot its organization check, the
    # database would still refuse a row of A that points to a row of B. This
    # is the last line of defence for references; it does not stop the
    # shared application account from reading or changing rows (see the
    # trust boundary in carelog/services/authorization.py).
    before = snapshot(world.cursor)

    for constraint, statement, crossing, same in direct_insert_cases(world):
        # The statement itself is valid: inside one organization it works
        # (the transaction is rolled back at once)
        connection = world.connect_as_app()
        try:
            with connection.cursor() as cursor:
                cursor.execute(statement, same)
            connection.rollback()
        finally:
            connection.close()

        # Crossing the organizations is refused by the named foreign key
        connection = world.connect_as_app()
        try:
            with connection.cursor() as cursor:
                with pytest.raises(psycopg.errors.ForeignKeyViolation) as caught:
                    cursor.execute(statement, crossing)
                assert caught.value.diag.constraint_name == constraint
            connection.rollback()
        finally:
            connection.close()

    assert snapshot(world.cursor) == before
