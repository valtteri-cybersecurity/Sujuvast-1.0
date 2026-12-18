import inspect
import logging
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import get_args

import psycopg
import pytest

from fastapi import APIRouter, FastAPI, status
from fastapi.testclient import TestClient

from carelog.api.dependencies import get_current_access
from carelog.api.errors import register_exception_handlers
from carelog.api.main import app
from carelog.api.route_protection import find_unprotected_routes
from carelog.api.v1.routers.report_engine import router as report_engine_router
from carelog.api.v1.schemas import report_engine as report_engine_schemas
from carelog.reporting.metrics import METRIC_REGISTRY
from carelog.reporting.periods import historical_periods, make_period
from carelog.services import report_engine, reporting_source
from carelog.services.exceptions import InputValidationError
from tests.api.test_reports_api import (
    insert_expense_row,
    insert_named_service,
    insert_report_visit,
)
from tests.postgres_helpers import (
    insert_client,
    insert_membership,
    insert_organization,
    insert_service,
    insert_user,
    make_access,
)


SUMMARY_URL = "/api/v1/reports/summary"
COMPARISON_URL = "/api/v1/reports/comparison"

# The server clock of the tests: Wednesday 15 April 2026, 12:00 in Helsinki.
# March 2026 has ended and April 2026 has not.
NOW = datetime(2026, 4, 15, 9, 0, tzinfo=timezone.utc)

SUMMARY_MARCH = {"period": "month", "anchor": "2026-03-15"}
COMPARISON_MARCH = {
    "period": "month",
    "anchor": "2026-03-15",
    "metric": "completed_visit_count",
    "comparison": "previous",
}
ENDPOINT_CASES = [
    (SUMMARY_URL, SUMMARY_MARCH),
    (COMPARISON_URL, COMPARISON_MARCH),
]

MARCH = {"kind": "month", "start_date": "2026-03-01", "end_date": "2026-03-31", "status": "completed"}
FEBRUARY = {"kind": "month", "start_date": "2026-02-01", "end_date": "2026-02-28", "status": "completed"}

SUMMARY_FIELDS = {"period", "coverage_known", "totals", "metrics"}
PERIOD_FIELDS = {"kind", "start_date", "end_date", "status"}
METRIC_FIELDS = {
    "value",
    "unit",
    "quality_status",
    "total_record_count",
    "valid_record_count",
    "missing_record_count",
    "coverage_percent",
}
COMPARISON_FIELDS = {
    "metric",
    "unit",
    "comparison",
    "activity",
    "status",
    "current_period",
    "comparison_periods",
    "current_value",
    "baseline_value",
    "absolute_change",
    "percentage_change",
    "percentage_point_change",
    "sample_count",
    "truncated",
    "normalization",
}
COMPARISON_VALUE_FIELDS = (
    "current_value",
    "baseline_value",
    "absolute_change",
    "percentage_change",
    "percentage_point_change",
)

# No response may hold a field that identifies a person or a place.
FORBIDDEN_FIELDS = {
    "actor_user_id",
    "user_id",
    "organization_id",
    "client_id",
    "service_id",
    "name",
    "client_name",
    "worker_name",
    "first_name",
    "last_name",
    "display_name",
    "email",
    "phone",
    "street_address",
    "postal_code",
    "description",
    "latitude",
    "longitude",
}

# Synthetic private values. None of them may appear in a response or a log.
PRIVATE_VALUES = (
    "Privatefirst",
    "Secretname",
    "Hiddenstreet 7",
    "0401234567",
    "Anna Privateworker",
    "Private synthetic visit detail",
    "Private service name",
    "PrivateProbe",
)

OLD_REPORT_PARAMETERS = {
    "/api/v1/reports/work-hours": ["end_date", "start_date"],
    "/api/v1/reports/mileage": ["end_date", "start_date"],
    "/api/v1/reports/expenses": ["end_date", "start_date"],
    "/api/v1/reports/revenue": ["end_date", "start_date"],
    "/api/v1/reports/clients": ["end_date", "start_date"],
    "/api/v1/reports/monthly-summary": ["month", "year"],
}
OLD_REPORT_SCHEMAS = {
    "/api/v1/reports/work-hours": "WorkHoursReport",
    "/api/v1/reports/mileage": "MileageReport",
    "/api/v1/reports/expenses": "ExpenseReport",
    "/api/v1/reports/revenue": "RevenueReport",
    "/api/v1/reports/clients": "ClientReport",
    "/api/v1/reports/monthly-summary": "MonthlySummary",
}

INVALID_SUMMARY_QUERIES = [
    {},
    {"period": ""},
    {"period": "PrivateProbe"},
    {"period": "rolling_30"},
    {"period": "month", "anchor": "PrivateProbe"},
    {"period": "month", "anchor": "2026-02-30"},
    {"period": "month", "anchor": "2026/03/01"},
    {"period": "month", "start_date": "2026-03-01"},
    {"period": "month", "end_date": "2026-03-31"},
    {"period": "month", "start_date": "2026-03-01", "end_date": "2026-03-31"},
    {"period": "custom"},
    {"period": "custom", "start_date": "2026-03-01"},
    {"period": "custom", "end_date": "2026-03-31"},
    {"period": "custom", "start_date": "PrivateProbe", "end_date": "2026-03-31"},
    {"period": "custom", "start_date": "2026-03-31", "end_date": "2026-03-01"},
    # 367 days: one day over the longest period
    {"period": "custom", "start_date": "2025-03-01", "end_date": "2026-03-02"},
    {"period": "custom", "start_date": "2026-03-01", "end_date": "2026-03-31", "anchor": "2026-03-15"},
    # The week of the last day of the calendar ends outside it
    {"period": "week", "anchor": "9999-12-31"},
    # The actor, the worker and the organization are never query parameters
    {"period": "month", "actor_user_id": "1"},
    {"period": "month", "user_id": "1"},
    {"period": "month", "organization_id": "1"},
    {"period": "month", "role": "admin"},
    {"period": "month", "metric": "completed_visit_count"},
]

INVALID_COMPARISON_QUERIES = [
    {"period": "month"},
    {"period": "month", "metric": "completed_visit_count"},
    {"period": "month", "comparison": "previous"},
    {"metric": "completed_visit_count", "comparison": "previous"},
    {"period": "month", "metric": "PrivateProbe", "comparison": "previous"},
    {"period": "month", "metric": "completed_visit_count", "comparison": "PrivateProbe"},
    # Not part of the API, although the engine knows it
    {"period": "day", "anchor": "2026-03-04", "metric": "completed_visit_count",
     "comparison": "previous_30_days"},
    # A comparison of another kind of period
    {"period": "month", "anchor": "2026-03-15", "metric": "completed_visit_count",
     "comparison": "previous_4_weeks"},
    {"period": "day", "anchor": "2026-03-04", "metric": "completed_visit_count",
     "comparison": "previous_3_months"},
    {"period": "custom", "start_date": "2026-03-01", "end_date": "2026-03-10",
     "metric": "completed_visit_count", "comparison": "previous_7_days"},
    {"period": "quarter", "anchor": "2026-03-04", "metric": "completed_visit_count",
     "comparison": "same_month_previous_year"},
    # Only a plain sum can be normalized from a month to a week
    {"period": "week", "anchor": "2026-03-04", "metric": "unique_client_count",
     "comparison": "previous_month_daily_weekly"},
    {"period": "week", "anchor": "2026-03-04", "metric": "average_visit_minutes",
     "comparison": "previous_month_daily_weekly"},
    # The current week has not ended
    {"period": "week", "metric": "completed_visit_count",
     "comparison": "previous_month_daily_weekly"},
    # An actual metric of a future period
    {"period": "month", "anchor": "2026-06-10", "metric": "completed_visit_count",
     "comparison": "previous"},
    # The history is before the first day of the calendar
    {"period": "day", "anchor": "0001-01-01", "metric": "completed_visit_count",
     "comparison": "previous"},
    # An invalid period is refused here too
    {"period": "custom", "start_date": "2026-03-31", "end_date": "2026-03-01",
     "metric": "completed_visit_count", "comparison": "previous"},
    {"period": "month", "anchor": "2026-03-15", "start_date": "2026-03-01",
     "end_date": "2026-03-31", "metric": "completed_visit_count", "comparison": "previous"},
    {"period": "month", "metric": "completed_visit_count", "comparison": "previous",
     "actor_user_id": "1"},
    {"period": "month", "metric": "completed_visit_count", "comparison": "previous",
     "activity": "planned"},
]

# Each case: the query, the kind of the comparison periods, how many there
# are, the newest and the oldest of them, and the normalization.
COMPARISON_PERIOD_CASES = [
    ({"period": "day", "anchor": "2026-03-04", "comparison": "previous"},
     "day", 1, ("2026-03-03", "2026-03-03"), ("2026-03-03", "2026-03-03"), None),
    ({"period": "day", "anchor": "2026-03-04", "comparison": "same_weekday_previous_week"},
     "day", 1, ("2026-02-25", "2026-02-25"), ("2026-02-25", "2026-02-25"), None),
    ({"period": "day", "anchor": "2026-03-04", "comparison": "previous_7_days"},
     "day", 7, ("2026-03-03", "2026-03-03"), ("2026-02-25", "2026-02-25"), None),
    ({"period": "week", "anchor": "2026-03-04", "comparison": "previous"},
     "week", 1, ("2026-02-23", "2026-03-01"), ("2026-02-23", "2026-03-01"), None),
    ({"period": "week", "anchor": "2026-03-04", "comparison": "previous_4_weeks"},
     "week", 4, ("2026-02-23", "2026-03-01"), ("2026-02-02", "2026-02-08"), None),
    ({"period": "week", "anchor": "2026-03-04", "comparison": "previous_12_weeks"},
     "week", 12, ("2026-02-23", "2026-03-01"), ("2025-12-08", "2025-12-14"), None),
    ({"period": "week", "anchor": "2026-03-04", "comparison": "previous_month_daily_weekly"},
     "month", 1, ("2026-02-01", "2026-02-28"), ("2026-02-01", "2026-02-28"),
     "previous_month_daily_to_weekly"),
    ({"period": "month", "anchor": "2026-03-15", "comparison": "previous"},
     "month", 1, ("2026-02-01", "2026-02-28"), ("2026-02-01", "2026-02-28"), None),
    ({"period": "month", "anchor": "2026-03-15", "comparison": "previous_3_months"},
     "month", 3, ("2026-02-01", "2026-02-28"), ("2025-12-01", "2025-12-31"), None),
    ({"period": "month", "anchor": "2026-03-15", "comparison": "previous_6_months"},
     "month", 6, ("2026-02-01", "2026-02-28"), ("2025-09-01", "2025-09-30"), None),
    ({"period": "month", "anchor": "2026-03-15", "comparison": "same_month_previous_year"},
     "month", 1, ("2025-03-01", "2025-03-31"), ("2025-03-01", "2025-03-31"), None),
    ({"period": "quarter", "anchor": "2026-03-04", "comparison": "previous"},
     "quarter", 1, ("2025-10-01", "2025-12-31"), ("2025-10-01", "2025-12-31"), None),
    ({"period": "year", "anchor": "2025-06-01", "comparison": "previous"},
     "year", 1, ("2024-01-01", "2024-12-31"), ("2024-01-01", "2024-12-31"), None),
    ({"period": "custom", "start_date": "2026-03-01", "end_date": "2026-03-10",
      "comparison": "previous"},
     "custom", 1, ("2026-02-19", "2026-02-28"), ("2026-02-19", "2026-02-28"), None),
]

# Each case: the query and the SQL statements of the request. A request
# sets the transaction, authorizes once and reads two aggregates for each
# period: 2 + 2 * periods.
COMPARISON_STATEMENT_CASES = [
    ({"period": "day", "anchor": "2026-03-04", "comparison": "previous"}, 6),
    ({"period": "day", "anchor": "2026-03-04", "comparison": "same_weekday_previous_week"}, 6),
    ({"period": "day", "anchor": "2026-03-04", "comparison": "previous_7_days"}, 18),
    ({"period": "week", "anchor": "2026-03-04", "comparison": "previous_4_weeks"}, 12),
    ({"period": "week", "anchor": "2026-03-04", "comparison": "previous_12_weeks"}, 28),
    ({"period": "week", "anchor": "2026-03-04", "comparison": "previous_month_daily_weekly"}, 6),
    ({"period": "month", "anchor": "2026-03-15", "comparison": "previous_3_months"}, 10),
    ({"period": "month", "anchor": "2026-03-15", "comparison": "previous_6_months"}, 16),
    ({"period": "month", "anchor": "2026-03-15", "comparison": "same_month_previous_year"}, 6),
    ({"period": "year", "anchor": "2025-06-01", "comparison": "previous"}, 6),
]

# Each case: a UTC time of the server clock and the Helsinki day of it.
# Helsinki is UTC+2 in winter and UTC+3 in summer.
CLOCK_CASES = [
    (datetime(2026, 1, 14, 21, 59, tzinfo=timezone.utc), "2026-01-14"),
    (datetime(2026, 1, 14, 22, 0, tzinfo=timezone.utc), "2026-01-15"),
    (datetime(2026, 3, 31, 20, 59, tzinfo=timezone.utc), "2026-03-31"),
    (datetime(2026, 3, 31, 21, 0, tzinfo=timezone.utc), "2026-04-01"),
]

# Each case: the UTC start time of a completed visit and its Helsinki day
VISIT_DAY_CASES = [
    (datetime(2026, 1, 14, 21, 59), date(2026, 1, 14), date(2026, 1, 15)),
    (datetime(2026, 1, 14, 22, 0), date(2026, 1, 15), date(2026, 1, 14)),
    (datetime(2026, 7, 14, 20, 59), date(2026, 7, 14), date(2026, 7, 15)),
    (datetime(2026, 7, 14, 21, 0), date(2026, 7, 15), date(2026, 7, 14)),
]


TRANSACTION_MODE_QUERY = (
    "SELECT current_setting('transaction_isolation'), "
    "current_setting('transaction_read_only')"
)
READ_ONLY_SNAPSHOT_MODE = "TRANSACTION repeatable read READ ONLY on"


class StatementLog:
    # The connections that the report data source opened and the SQL
    # statements that it ran

    def __init__(self):
        self.connections = 0
        self.statements = []


class CoveredSource(reporting_source.PostgresReportDataSource):
    # The real data source with the real database, but every period is
    # marked as fully covered. The real source never claims coverage, so a
    # comparison through it has no values. This shows how the values are
    # returned when the coverage is known.

    def load_many(self, requests):
        results = []

        for result in super().load_many(requests):
            results.append(replace(result, coverage_known=True))

        return tuple(results)


def make_probe_app():
    # carelog/api/v1/router.py does not include the report engine router
    # yet. This application registers it in the same way, under /api/v1,
    # with the real exception handlers and the real authentication
    # dependencies. It has no middleware, so it does not prove how the
    # routes work in the real application.
    probe = FastAPI()
    register_exception_handlers(probe)
    v1_router = APIRouter(prefix="/api/v1")
    v1_router.include_router(report_engine_router)
    probe.include_router(v1_router)
    return probe


@pytest.fixture
def probe_app():
    return make_probe_app()


@pytest.fixture
def client(probe_app):
    with TestClient(probe_app) as test_client:
        yield test_client


@pytest.fixture
def as_member(probe_app, request):
    # Acts as the given user in the given organization, or in the test
    # organization. Only get_current_access() is replaced: the data source
    # still checks the membership in the database.
    @contextmanager
    def override(user_id, organization_id=None):
        if organization_id is None:
            organization_id = request.getfixturevalue("user_ids").organization_id

        def current_access():
            return make_access(user_id, organization_id)

        with pytest.MonkeyPatch.context() as patch:
            patch.setitem(probe_app.dependency_overrides, get_current_access, current_access)
            yield

    return override


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    set_clock(monkeypatch, NOW)


@pytest.fixture
def statement_log():
    return StatementLog()


@pytest.fixture
def report_db(migrated_cursor, connect_to_test_postgres, monkeypatch, statement_log):
    database = migrated_cursor.connection.info.dbname

    class CountingCursor(psycopg.Cursor):
        def execute(self, query, params=None, **kwargs):
            # At the start of a transaction the server's own report of the
            # transaction mode is logged first: the data source sets it on
            # the connection, so psycopg sends it with BEGIN (F8).
            if self.connection.info.transaction_status == psycopg.pq.TransactionStatus.IDLE:
                super().execute(TRANSACTION_MODE_QUERY)
                isolation, read_only = self.fetchone()
                statement_log.statements.append(
                    "TRANSACTION " + isolation + " READ ONLY " + read_only
                )
            statement_log.statements.append(query)
            return super().execute(query, params, **kwargs)

    def connect():
        statement_log.connections += 1
        connection = connect_to_test_postgres(database=database)
        connection.cursor_factory = CountingCursor
        return connection

    monkeypatch.setattr(reporting_source, "get_postgres_connection", connect)
    return migrated_cursor


@pytest.fixture
def old_reports_db(migrated_cursor, connect_to_test_postgres, monkeypatch):
    database = migrated_cursor.connection.info.dbname

    def connect():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr("carelog.services.reports.get_postgres_connection", connect)


@pytest.fixture
def no_database(monkeypatch):
    def unexpected_connection():
        pytest.fail("The database must not be used")

    monkeypatch.setattr(reporting_source, "get_postgres_connection", unexpected_connection)


@pytest.fixture
def covered_source(monkeypatch):
    monkeypatch.setattr(report_engine, "PostgresReportDataSource", CoveredSource)


def set_clock(monkeypatch, moment):
    def fixed_time():
        return moment

    monkeypatch.setattr(report_engine, "get_current_time", fixed_time)


def get_json(client, url, params):
    response = client.get(url, params=params)
    assert response.status_code == status.HTTP_200_OK
    return response.json()


def with_metric(query, metric):
    params = dict(query)
    params["metric"] = metric
    return params


def collect_field_names(value):
    # Every key of a JSON value, at any depth
    names = set()
    pending = [value]

    while len(pending) > 0:
        current = pending.pop()

        if type(current) is dict:
            for key in current:
                names.add(key)
                pending.append(current[key])
        elif type(current) is list:
            for item in current:
                pending.append(item)

    return names


def read_application_log(caplog):
    # The log of the application only. The HTTP client of the tests may log
    # the request line itself, and that is not a log of the application.
    parts = []

    for record in caplog.records:
        if not record.name.startswith("carelog"):
            continue

        parts.append(record.getMessage())

        if record.exc_text is not None:
            parts.append(record.exc_text)

        if record.exc_info is not None:
            parts.append(repr(record.exc_info[1]))

    return "\n".join(parts)


def assert_plain_decimal_text(value):
    # A decimal number is sent as plain text: never a JSON number, and
    # never with an exponent.
    assert type(value) is str
    assert "e" not in value.lower()
    assert Decimal(value).is_finite()


def read_client_id(cursor, visit_id):
    cursor.execute("SELECT client_id FROM visits WHERE id = %s", (visit_id,))
    return cursor.fetchone()[0]


def insert_march_scenario(cursor, user_ids):
    # March 2026. The worker has four completed visits for two clients, one
    # planned and one cancelled visit and two expenses. The other worker
    # has one completed visit and one expense.
    worker = user_ids["worker"]
    other = user_ids["other_worker"]
    service = insert_named_service(cursor, "Private service name", worker)

    first = insert_report_visit(
        cursor, worker, service, "completed", completed_date=date(2026, 3, 1),
        duration_minutes=60, price=Decimal("60.00"), distance_km=Decimal("0"),
    )
    client = read_client_id(cursor, first)

    # No price: the visit has no value
    insert_report_visit(
        cursor, worker, service, "completed", completed_date=date(2026, 3, 2),
        duration_minutes=30, distance_km=Decimal("4"), client_id=client,
    )

    # No duration and no distance
    third = insert_report_visit(
        cursor, worker, service, "completed", completed_date=date(2026, 3, 3),
        price=Decimal("120.00"),
    )
    other_client = read_client_id(cursor, third)

    insert_report_visit(
        cursor, worker, service, "completed", completed_date=date(2026, 3, 4),
        duration_minutes=30, price=Decimal("120.00"), distance_km=Decimal("2"),
        client_id=other_client,
    )
    insert_report_visit(
        cursor, worker, service, "planned", planned_date=date(2026, 3, 5),
        planned_minutes=45, client_id=client,
    )
    insert_report_visit(
        cursor, worker, service, "cancelled", planned_date=date(2026, 3, 6),
        client_id=client,
    )

    # The value of this visit is 0.005 euros, which is rounded to 0.01
    insert_report_visit(
        cursor, other, service, "completed", completed_date=date(2026, 3, 7),
        duration_minutes=1, price=Decimal("0.30"), distance_km=Decimal("1"),
        client_id=client,
    )

    insert_expense_row(cursor, worker, date(2026, 3, 4), Decimal("2.10"), "company")
    insert_expense_row(cursor, worker, date(2026, 3, 4), Decimal("3.20"), "customer")
    insert_expense_row(cursor, other, date(2026, 3, 4), Decimal("4.30"), "company")

    return {"service": service, "client": client, "other_client": other_client}


def insert_february_history(cursor, user_ids, service):
    # February 2026: the worker has two completed and two cancelled visits
    worker = user_ids["worker"]

    insert_report_visit(
        cursor, worker, service, "completed", completed_date=date(2026, 2, 3),
        duration_minutes=30,
    )
    insert_report_visit(
        cursor, worker, service, "completed", completed_date=date(2026, 2, 4),
        duration_minutes=30,
    )
    insert_report_visit(cursor, worker, service, "cancelled", planned_date=date(2026, 2, 10))
    insert_report_visit(cursor, worker, service, "cancelled", planned_date=date(2026, 2, 11))


def insert_other_organization(cursor):
    # A second organization with its own admin, one completed visit and one
    # expense in March 2026
    organization_id = insert_organization(cursor, "Other report organization")
    admin_id = insert_user(cursor, "other.organization.admin@example.com", "admin")
    insert_membership(cursor, organization_id, admin_id, "admin")
    client_id = insert_client(cursor, admin_id, organization_id)
    service_id = insert_service(cursor, admin_id, organization_id)

    cursor.execute(
        """
        INSERT INTO visits (organization_id,
            client_id, service_id, user_id, created_by_user_id, status,
            completed_date, duration_minutes, distance_km, price
        )
        VALUES (%s, %s, %s, %s, %s, 'completed', %s, %s, %s, %s)
        """,
        (organization_id, client_id, service_id, admin_id, admin_id,
         date(2026, 3, 10), 500, Decimal("77.00"), Decimal("99.00")),
    )
    cursor.execute(
        "INSERT INTO expenses (organization_id, user_id, created_by_user_id, expense_date, amount, category) "
        "VALUES (%s, %s, %s, %s, %s, 'company')",
        (organization_id, admin_id, admin_id, date(2026, 3, 10), Decimal("88.80")),
    )

    return {"organization_id": organization_id, "admin_id": admin_id}


def set_private_details(cursor, user_ids, ids):
    cursor.execute(
        "UPDATE clients SET first_name = 'Privatefirst', last_name = 'Secretname', "
        "street_address = 'Hiddenstreet 7', phone = '0401234567' WHERE id IN (%s, %s)",
        (ids["client"], ids["other_client"]),
    )
    cursor.execute(
        "UPDATE users SET display_name = 'Anna Privateworker' WHERE id = %s",
        (user_ids["worker"],),
    )
    cursor.execute("UPDATE visits SET description = 'Private synthetic visit detail'")


# SUMMARY: CONTENT AND VISIBILITY


def test_summary_worker_sees_only_own_records(client, as_member, report_db, user_ids):
    # Arrange
    insert_march_scenario(report_db, user_ids)

    # Act
    with as_member(user_ids["worker"]):
        body = get_json(client, SUMMARY_URL, SUMMARY_MARCH)

    # Assert
    assert set(body) == SUMMARY_FIELDS
    assert body["period"] == MARCH
    assert body["coverage_known"] is False
    assert body["totals"] == {
        "completed_visit_count": 4,
        "completed_minutes": 120,
        "completed_visits_without_duration": 1,
        "planned_visit_count": 1,
        "planned_minutes": 45,
        "planned_visits_without_duration": 0,
        "cancelled_visit_count": 1,
        "partial_week_planned_visit_count": 0,
        "partial_week_cancelled_visit_count": 0,
        "completed_visits_without_distance": 1,
        "completed_visits_without_value": 2,
        "distance_km": "6.00",
        "service_value": "120.00",
        "expense_count": 2,
        "total_amount": "5.30",
    }

    expected_values = {
        "completed_visit_count": "4",
        "planned_visit_count": "1",
        "cancelled_visit_count": "1",
        "unique_client_count": "2",
        "completed_minutes": "120",
        "planned_minutes": "45",
        "distance_km": "6",
        "service_value": "120",
        "company_expenses": "2.1",
        "customer_expenses": "3.2",
        "total_expenses": "5.3",
        "expense_count": "2",
        "average_visit_minutes": "40",
        "average_visit_value": "60",
        "value_per_visit_hour": "80",
        "distance_per_visit": "2",
        "visit_completion_rate": "80",
        "visit_cancellation_rate": "20",
    }
    metrics = body["metrics"]
    assert set(metrics) == set(METRIC_REGISTRY)
    assert set(metrics) == set(expected_values)

    for identifier in expected_values:
        metric = metrics[identifier]
        assert set(metric) == METRIC_FIELDS, identifier
        assert_plain_decimal_text(metric["value"])
        assert Decimal(metric["value"]) == Decimal(expected_values[identifier]), identifier
        assert metric["unit"] == METRIC_REGISTRY[identifier].unit, identifier


def test_summary_keeps_quality_state_and_coverage(client, as_member, report_db, user_ids):
    insert_march_scenario(report_db, user_ids)

    with as_member(user_ids["worker"]):
        metrics = get_json(client, SUMMARY_URL, SUMMARY_MARCH)["metrics"]

    # One of the four completed visits has no distance
    assert metrics["distance_km"] == {
        "value": "6.00",
        "unit": "km",
        "quality_status": "partial",
        "total_record_count": 4,
        "valid_record_count": 3,
        "missing_record_count": 1,
        "coverage_percent": "75",
    }
    assert metrics["unique_client_count"] == {
        "value": "2",
        "unit": "clients",
        "quality_status": "complete",
        "total_record_count": 4,
        "valid_record_count": 4,
        "missing_record_count": 0,
        "coverage_percent": "100",
    }
    assert metrics["average_visit_minutes"]["quality_status"] == "partial"
    assert metrics["average_visit_minutes"]["valid_record_count"] == 3
    assert metrics["average_visit_value"]["quality_status"] == "partial"
    assert metrics["average_visit_value"]["valid_record_count"] == 2
    assert metrics["planned_minutes"]["quality_status"] == "complete"
    assert metrics["company_expenses"]["quality_status"] == "complete"
    assert metrics["company_expenses"]["total_record_count"] == 2


def test_summary_admin_sees_every_worker(client, as_member, report_db, user_ids):
    insert_march_scenario(report_db, user_ids)

    with as_member(user_ids["admin"]):
        body = get_json(client, SUMMARY_URL, SUMMARY_MARCH)

    totals = body["totals"]
    metrics = body["metrics"]
    assert totals["completed_visit_count"] == 5
    assert totals["completed_minutes"] == 121
    assert totals["distance_km"] == "7.00"
    assert totals["service_value"] == "120.01"
    assert totals["expense_count"] == 3
    assert totals["total_amount"] == "9.60"
    # Both workers visited the same two clients
    assert metrics["unique_client_count"]["value"] == "2"
    assert Decimal(metrics["company_expenses"]["value"]) == Decimal("6.40")
    assert Decimal(metrics["customer_expenses"]["value"]) == Decimal("3.20")
    assert Decimal(metrics["total_expenses"]["value"]) == Decimal("9.60")


def test_summary_other_worker_sees_only_own_records(client, as_member, report_db, user_ids):
    insert_march_scenario(report_db, user_ids)

    with as_member(user_ids["other_worker"]):
        body = get_json(client, SUMMARY_URL, SUMMARY_MARCH)

    assert body["totals"]["completed_visit_count"] == 1
    assert body["totals"]["completed_minutes"] == 1
    assert body["totals"]["planned_visit_count"] == 0
    assert body["totals"]["cancelled_visit_count"] == 0
    assert body["totals"]["distance_km"] == "1.00"
    assert body["totals"]["service_value"] == "0.01"
    assert body["totals"]["expense_count"] == 1
    assert body["totals"]["total_amount"] == "4.30"
    assert body["metrics"]["unique_client_count"]["value"] == "1"


def test_summary_empty_period_returns_zeros_and_no_data(client, as_member, report_db, user_ids):
    with as_member(user_ids["admin"]):
        body = get_json(client, SUMMARY_URL, SUMMARY_MARCH)

    assert body["period"] == MARCH
    assert body["coverage_known"] is False

    for field in report_engine.TOTAL_FIELDS:
        if field in ("distance_km", "service_value", "total_amount"):
            assert body["totals"][field] == "0.00", field
        else:
            assert body["totals"][field] == 0, field

    for identifier in METRIC_REGISTRY:
        metric = body["metrics"][identifier]
        assert metric["quality_status"] == "no_data", identifier
        assert metric["total_record_count"] == 0, identifier
        assert metric["valid_record_count"] == 0, identifier
        assert metric["missing_record_count"] == 0, identifier
        assert metric["coverage_percent"] is None, identifier

        # A count of nothing is zero. A sum or a ratio of nothing is unknown.
        if METRIC_REGISTRY[identifier].data_type == "int":
            assert metric["value"] == "0", identifier
        else:
            assert metric["value"] is None, identifier


def test_summary_missing_values_are_unavailable_not_zero(client, as_member, report_db, user_ids):
    # Arrange: one completed visit without a duration, a price or a distance
    worker = user_ids["worker"]
    service = insert_named_service(report_db, "Missing values", worker)
    insert_report_visit(report_db, worker, service, "completed", completed_date=date(2026, 3, 3))

    # Act
    with as_member(worker):
        metrics = get_json(client, SUMMARY_URL, SUMMARY_MARCH)["metrics"]

    # Assert
    for identifier in ("average_visit_minutes", "average_visit_value",
                       "value_per_visit_hour", "distance_per_visit", "distance_km",
                       "service_value"):
        assert metrics[identifier]["value"] is None, identifier
        assert metrics[identifier]["quality_status"] == "unavailable", identifier
        assert metrics[identifier]["total_record_count"] == 1, identifier
        assert metrics[identifier]["missing_record_count"] == 1, identifier
        assert metrics[identifier]["coverage_percent"] == "0", identifier

    assert metrics["completed_visit_count"]["value"] == "1"
    assert metrics["completed_visit_count"]["quality_status"] == "complete"


def test_summary_counts_partly_included_weeks_separately(client, as_member, report_db, user_ids):
    # Arrange: visits that have only a planned week. The week of 16 March
    # is inside March. The weeks of 23 February and 30 March are only
    # partly inside it.
    worker = user_ids["worker"]
    service = insert_named_service(report_db, "Home help", worker)
    insert_report_visit(
        report_db, worker, service, "planned", planned_week=date(2026, 3, 16),
        planned_minutes=20,
    )
    insert_report_visit(
        report_db, worker, service, "planned", planned_week=date(2026, 2, 23),
        planned_minutes=25,
    )
    insert_report_visit(report_db, worker, service, "cancelled", planned_week=date(2026, 3, 30))

    # Act
    with as_member(worker):
        body = get_json(client, SUMMARY_URL, SUMMARY_MARCH)

    # Assert: a partly included week is never in the planned or cancelled
    # totals of the period
    assert body["totals"]["planned_visit_count"] == 1
    assert body["totals"]["planned_minutes"] == 20
    assert body["totals"]["cancelled_visit_count"] == 0
    assert body["totals"]["partial_week_planned_visit_count"] == 1
    assert body["totals"]["partial_week_cancelled_visit_count"] == 1
    assert body["metrics"]["planned_visit_count"]["value"] == "1"
    assert body["metrics"]["cancelled_visit_count"]["value"] == "0"


# SUMMARY: PERIODS AND TIME ZONE


@pytest.mark.parametrize("params, expected", [
    ({"period": "day", "anchor": "2026-03-04"},
     {"kind": "day", "start_date": "2026-03-04", "end_date": "2026-03-04", "status": "completed"}),
    ({"period": "week", "anchor": "2026-03-04"},
     {"kind": "week", "start_date": "2026-03-02", "end_date": "2026-03-08", "status": "completed"}),
    ({"period": "month", "anchor": "2026-03-15"}, MARCH),
    ({"period": "month", "anchor": "2024-02-29"},
     {"kind": "month", "start_date": "2024-02-01", "end_date": "2024-02-29", "status": "completed"}),
    ({"period": "quarter", "anchor": "2026-03-04"},
     {"kind": "quarter", "start_date": "2026-01-01", "end_date": "2026-03-31", "status": "completed"}),
    ({"period": "year", "anchor": "2026-03-04"},
     {"kind": "year", "start_date": "2026-01-01", "end_date": "2026-12-31", "status": "incomplete"}),
    ({"period": "custom", "start_date": "2026-03-01", "end_date": "2026-03-10"},
     {"kind": "custom", "start_date": "2026-03-01", "end_date": "2026-03-10", "status": "completed"}),
    # Without an anchor the period holds today
    ({"period": "day"},
     {"kind": "day", "start_date": "2026-04-15", "end_date": "2026-04-15", "status": "incomplete"}),
    ({"period": "week"},
     {"kind": "week", "start_date": "2026-04-13", "end_date": "2026-04-19", "status": "incomplete"}),
    ({"period": "month"},
     {"kind": "month", "start_date": "2026-04-01", "end_date": "2026-04-30", "status": "incomplete"}),
    ({"period": "month", "anchor": "2026-06-10"},
     {"kind": "month", "start_date": "2026-06-01", "end_date": "2026-06-30", "status": "future"}),
    # The longest period: 366 days
    ({"period": "custom", "start_date": "2025-03-01", "end_date": "2026-03-01"},
     {"kind": "custom", "start_date": "2025-03-01", "end_date": "2026-03-01", "status": "completed"}),
])
def test_summary_period_limits_and_status(client, as_member, report_db, user_ids, params, expected):
    with as_member(user_ids["worker"]):
        body = get_json(client, SUMMARY_URL, params)

    assert set(body["period"]) == PERIOD_FIELDS
    assert body["period"] == expected


@pytest.mark.parametrize("moment, local_day", CLOCK_CASES)
def test_summary_uses_the_helsinki_day_of_the_server_clock(
    client, as_member, report_db, user_ids, monkeypatch, moment, local_day
):
    set_clock(monkeypatch, moment)

    with as_member(user_ids["worker"]):
        body = get_json(client, SUMMARY_URL, {"period": "day"})

    assert body["period"]["start_date"] == local_day
    assert body["period"]["end_date"] == local_day
    assert body["period"]["status"] == "incomplete"


@pytest.mark.parametrize("utc_time, local_day, other_day", VISIT_DAY_CASES)
def test_summary_counts_a_visit_on_its_helsinki_day(
    client, as_member, report_db, user_ids, utc_time, local_day, other_day
):
    # Arrange
    worker = user_ids["worker"]
    service = insert_named_service(report_db, "Home help", worker)
    insert_report_visit(
        report_db, worker, service, "completed", started_at=utc_time, duration_minutes=30,
    )

    # Act
    with as_member(worker):
        on_day = get_json(client, SUMMARY_URL, {"period": "day", "anchor": local_day.isoformat()})
        on_other_day = get_json(
            client, SUMMARY_URL, {"period": "day", "anchor": other_day.isoformat()}
        )

    # Assert
    assert on_day["totals"]["completed_visit_count"] == 1
    assert on_day["totals"]["completed_minutes"] == 30
    assert on_other_day["totals"]["completed_visit_count"] == 0


def test_summary_period_limits_are_inclusive(client, as_member, report_db, user_ids):
    # Arrange: visits on the last day before, the first, the last and the
    # first day after the period
    worker = user_ids["worker"]
    service = insert_named_service(report_db, "Home help", worker)

    for day in (date(2026, 2, 28), date(2026, 3, 1), date(2026, 3, 31), date(2026, 4, 1)):
        insert_report_visit(
            report_db, worker, service, "completed", completed_date=day, duration_minutes=10,
        )

    # Act
    with as_member(worker):
        body = get_json(client, SUMMARY_URL, SUMMARY_MARCH)

    # Assert
    assert body["totals"]["completed_visit_count"] == 2
    assert body["totals"]["completed_minutes"] == 20


# DECIMAL PRECISION


def test_summary_decimal_sums_are_exact(client, as_member, report_db, user_ids):
    # Arrange: 0.10 + 0.20 is not exactly 0.30 as a binary float
    worker = user_ids["worker"]
    service = insert_named_service(report_db, "Home help", worker)

    for amount in (Decimal("0.10"), Decimal("0.20")):
        insert_report_visit(
            report_db, worker, service, "completed", completed_date=date(2026, 3, 5),
            duration_minutes=60, price=amount, distance_km=amount,
        )
        insert_expense_row(report_db, worker, date(2026, 3, 5), amount, "company")

    # Act
    with as_member(worker):
        response = client.get(SUMMARY_URL, params=SUMMARY_MARCH)

    # Assert
    body = response.json()
    assert response.status_code == status.HTTP_200_OK
    assert body["totals"]["distance_km"] == "0.30"
    assert body["totals"]["service_value"] == "0.30"
    assert body["totals"]["total_amount"] == "0.30"
    assert body["metrics"]["distance_km"]["value"] == "0.30"
    assert body["metrics"]["service_value"]["value"] == "0.30"
    assert body["metrics"]["total_expenses"]["value"] == "0.30"
    assert body["metrics"]["company_expenses"]["value"] == "0.30"
    assert "0.30000000000000004" not in response.text


def test_summary_ratio_keeps_decimal_precision(client, as_member, report_db, user_ids):
    # Arrange: 100 minutes in three visits is 33.333... minutes for a visit
    worker = user_ids["worker"]
    service = insert_named_service(report_db, "Home help", worker)

    for minutes in (50, 25, 25):
        insert_report_visit(
            report_db, worker, service, "completed", completed_date=date(2026, 3, 5),
            duration_minutes=minutes,
        )

    # A completed visit without a duration, and two cancelled visits
    insert_report_visit(report_db, worker, service, "cancelled", planned_date=date(2026, 3, 6))
    insert_report_visit(
        report_db, worker, service, "completed", completed_date=date(2026, 3, 7),
    )
    insert_report_visit(report_db, worker, service, "cancelled", planned_date=date(2026, 3, 8))

    # Act
    with as_member(worker):
        metrics = get_json(client, SUMMARY_URL, SUMMARY_MARCH)["metrics"]

    # Assert: 28 significant digits, the precision of the engine
    average = metrics["average_visit_minutes"]["value"]
    assert average == "33.33333333333333333333333333"
    assert Decimal(average) == Decimal(100) / Decimal(3)

    # Four completed and two cancelled visits
    completion = metrics["visit_completion_rate"]["value"]
    assert_plain_decimal_text(completion)
    assert Decimal(completion) == Decimal(4) * Decimal(100) / Decimal(6)

    # Three of the four completed visits have a duration
    coverage = metrics["average_visit_minutes"]["coverage_percent"]
    assert coverage == "75"


def test_decimal_text_is_never_an_exponent():
    # Decimal("1E+2") and Decimal("0E-10") are valid values of a Decimal
    assert report_engine_schemas.format_decimal(Decimal("1E+2")) == "100"
    assert report_engine_schemas.format_decimal(Decimal("0E-10")) == "0.0000000000"
    assert report_engine_schemas.format_decimal(Decimal("-12.50")) == "-12.50"

    metric = report_engine_schemas.ReportMetric(
        value=Decimal("1E+2"),
        unit="visits",
        quality_status="complete",
        total_record_count=1,
        valid_record_count=1,
        missing_record_count=0,
        coverage_percent=Decimal("1E+2"),
    )
    assert metric.model_dump(mode="json")["value"] == "100"
    assert metric.model_dump(mode="json")["coverage_percent"] == "100"


# ORGANIZATION ISOLATION AND AUTHORIZATION


def test_summary_is_limited_to_the_selected_organization(client, as_member, report_db, user_ids):
    # Arrange
    insert_march_scenario(report_db, user_ids)
    other = insert_other_organization(report_db)

    # Act
    with as_member(user_ids["admin"]):
        own = get_json(client, SUMMARY_URL, SUMMARY_MARCH)

    with as_member(other["admin_id"], other["organization_id"]):
        foreign = get_json(client, SUMMARY_URL, SUMMARY_MARCH)

    # Assert: neither admin sees a record of the other organization
    assert own["totals"]["completed_visit_count"] == 5
    assert own["totals"]["distance_km"] == "7.00"
    assert own["totals"]["total_amount"] == "9.60"
    assert foreign["totals"]["completed_visit_count"] == 1
    assert foreign["totals"]["completed_minutes"] == 500
    assert foreign["totals"]["distance_km"] == "77.00"
    assert foreign["totals"]["service_value"] == "825.00"
    assert foreign["totals"]["expense_count"] == 1
    assert foreign["totals"]["total_amount"] == "88.80"
    assert foreign["metrics"]["unique_client_count"]["value"] == "1"


@pytest.mark.parametrize("url, params", ENDPOINT_CASES)
def test_other_organization_cannot_be_selected(
    client, as_member, report_db, user_ids, statement_log, url, params
):
    insert_march_scenario(report_db, user_ids)
    other = insert_other_organization(report_db)

    with as_member(user_ids["admin"], other["organization_id"]):
        admin_response = client.get(url, params=params)

    with as_member(other["admin_id"], user_ids.organization_id):
        foreign_response = client.get(url, params=params)

    for response in (admin_response, foreign_response):
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.json() == {"detail": "Forbidden"}

    # Each request stopped at the authorization: no report data was read
    assert statement_log.connections == 2
    assert len(statement_log.statements) == 4


def test_role_and_ownership_belong_to_the_selected_organization(
    client, as_member, report_db, user_ids, covered_source
):
    # Arrange: the worker of the test organization is an admin of the other
    insert_march_scenario(report_db, user_ids)
    other = insert_other_organization(report_db)
    worker = user_ids["worker"]
    insert_membership(report_db, other["organization_id"], worker, "admin")

    # Act
    with as_member(worker):
        own_summary = get_json(client, SUMMARY_URL, SUMMARY_MARCH)
        own_comparison = get_json(client, COMPARISON_URL, COMPARISON_MARCH)

    with as_member(worker, other["organization_id"]):
        other_summary = get_json(client, SUMMARY_URL, SUMMARY_MARCH)
        other_comparison = get_json(client, COMPARISON_URL, COMPARISON_MARCH)

    # Assert: own records in one organization, every record in the other,
    # and never a mix of the two
    assert own_summary["totals"]["completed_visit_count"] == 4
    assert own_comparison["current_value"] == "4"
    assert other_summary["totals"]["completed_visit_count"] == 1
    assert other_summary["totals"]["distance_km"] == "77.00"
    assert other_comparison["current_value"] == "1"


@pytest.mark.parametrize("url, params", ENDPOINT_CASES)
def test_inactive_organization_is_refused(client, as_member, report_db, user_ids, url, params):
    other = insert_other_organization(report_db)
    report_db.execute(
        "UPDATE organizations SET is_active = FALSE WHERE id = %s",
        (other["organization_id"],),
    )

    with as_member(other["admin_id"], other["organization_id"]):
        response = client.get(url, params=params)

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json() == {"detail": "Forbidden"}


@pytest.mark.parametrize("url, params", ENDPOINT_CASES)
@pytest.mark.parametrize("role", ["admin", "worker"])
def test_passive_member_is_refused(client, as_member, report_db, user_ids, url, params, role):
    # Arrange: the account is active, but the membership is not
    insert_march_scenario(report_db, user_ids)
    report_db.execute(
        "UPDATE organization_memberships SET is_active = FALSE "
        "WHERE user_id = %s AND organization_id = %s",
        (user_ids[role], user_ids.organization_id),
    )

    # Act
    with as_member(user_ids[role]):
        response = client.get(url, params=params)

    # Assert
    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json() == {"detail": "Forbidden"}


@pytest.mark.parametrize("url, params", ENDPOINT_CASES)
def test_inactive_user_is_refused(client, as_member, report_db, user_ids, url, params):
    insert_march_scenario(report_db, user_ids)

    with as_member(user_ids["inactive"]):
        response = client.get(url, params=params)

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json() == {"detail": "Forbidden"}


@pytest.mark.parametrize("url, params", ENDPOINT_CASES)
def test_unknown_user_is_refused(client, as_member, report_db, user_ids, url, params):
    insert_march_scenario(report_db, user_ids)
    unknown_user_id = max(user_ids.values()) + 1

    with as_member(unknown_user_id):
        response = client.get(url, params=params)

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json() == {"detail": "Authentication required"}


@pytest.mark.parametrize("url, params", ENDPOINT_CASES)
def test_unauthenticated_request_is_refused(client, no_database, monkeypatch, url, params):
    # Arrange: the real authentication dependencies, and no session cookie
    def unexpected_service_call(*args, **kwargs):
        pytest.fail("Service must not be called")

    monkeypatch.setattr(
        "carelog.api.v1.routers.report_engine.get_report_summary", unexpected_service_call
    )
    monkeypatch.setattr(
        "carelog.api.v1.routers.report_engine.get_report_comparison", unexpected_service_call
    )

    # Act: the organization header alone proves nothing
    response = client.get(url, params=params, headers={"x-organization-id": "1"})

    # Assert
    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json() == {"detail": "Authentication required"}


def test_routes_declare_the_authentication_chain(probe_app):
    # All report engine routes depend on get_current_access, so the default
    # deny check of the application accepts them.
    assert find_unprotected_routes(probe_app) == []

    paths = []

    for route in report_engine_router.routes:
        paths.append(route.path)

    assert sorted(paths) == [
        "/reports/comparison",
        "/reports/export",
        "/reports/summary",
    ]


def test_actor_is_always_the_user_of_the_access(
    client, as_member, report_db, user_ids, monkeypatch
):
    # Arrange: record the actor of every request that reaches the source
    actors = []

    class RecordingSource(reporting_source.PostgresReportDataSource):
        def load_many(self, requests):
            for request in requests:
                actors.append(request.actor_user_id)
            return super().load_many(requests)

    monkeypatch.setattr(report_engine, "PostgresReportDataSource", RecordingSource)
    worker = user_ids["worker"]
    params = {
        "period": "week",
        "anchor": "2026-03-04",
        "metric": "completed_visit_count",
        "comparison": "previous_12_weeks",
    }

    # Act
    with as_member(worker):
        get_json(client, SUMMARY_URL, SUMMARY_MARCH)
        get_json(client, COMPARISON_URL, params)

    # Assert: one period of the summary and thirteen of the comparison
    assert len(actors) == 14

    for actor in actors:
        assert actor == worker


def test_service_functions_take_no_actor_parameter():
    summary = list(inspect.signature(report_engine.get_report_summary).parameters)
    comparison = list(inspect.signature(report_engine.get_report_comparison).parameters)

    assert summary == ["access", "period", "anchor", "start_date", "end_date"]
    assert comparison == [
        "access", "period", "metric", "comparison", "anchor", "start_date", "end_date",
    ]


# INPUT VALIDATION AND ERROR RESPONSES


@pytest.mark.parametrize("params", INVALID_SUMMARY_QUERIES)
def test_summary_rejects_invalid_input_before_database_work(
    client, as_member, no_database, caplog, params
):
    with as_member(1, 1):
        response = client.get(SUMMARY_URL, params=params)

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == {"detail": "Invalid input"}
    assert "PrivateProbe" not in response.text
    assert "PrivateProbe" not in read_application_log(caplog)


@pytest.mark.parametrize("params", INVALID_COMPARISON_QUERIES)
def test_comparison_rejects_invalid_input_before_database_work(
    client, as_member, no_database, caplog, params
):
    with as_member(1, 1):
        response = client.get(COMPARISON_URL, params=params)

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == {"detail": "Invalid input"}
    assert "PrivateProbe" not in response.text
    assert "PrivateProbe" not in read_application_log(caplog)


def test_service_validates_input_without_the_api(no_database):
    # The service does not rely on the validation of the API schemas.
    access = make_access(1, 1)
    day = date(2026, 3, 4)

    with pytest.raises(InputValidationError):
        report_engine.get_report_summary(access, "rolling_30")

    with pytest.raises(InputValidationError):
        report_engine.get_report_summary(access, None)

    # A datetime is not a date
    with pytest.raises(InputValidationError):
        report_engine.get_report_summary(access, "day", anchor=datetime(2026, 3, 4, 12, 0))

    with pytest.raises(InputValidationError):
        report_engine.get_report_summary(access, "custom", start_date="2026-03-01", end_date=day)

    with pytest.raises(InputValidationError):
        report_engine.get_report_comparison(
            access, "day", "completed_visit_count", "previous_30_days", anchor=day
        )

    with pytest.raises(InputValidationError):
        report_engine.get_report_comparison(access, "day", "client_name", "previous", anchor=day)

    with pytest.raises(InputValidationError):
        report_engine.get_report_comparison(access, "day", ["completed_visit_count"], "previous")


def test_service_refuses_anything_but_an_access(no_database):
    # An access cannot be replaced by a user ID
    with pytest.raises(ValueError):
        report_engine.get_report_summary(1, "month")

    with pytest.raises(ValueError):
        report_engine.get_report_comparison(1, "month", "completed_visit_count", "previous")


def break_visit_totals(monkeypatch):
    # Makes the visit aggregate inconsistent: more visits without a
    # duration than completed visits
    real_select = reporting_source.select_visit_report_rows

    def inconsistent_select(*args, **kwargs):
        rows = real_select(*args, **kwargs)

        for row in rows:
            row["completed_visits_without_duration"] = row["completed_visit_count"] + 1

        return rows

    monkeypatch.setattr(reporting_source, "select_visit_report_rows", inconsistent_select)


def test_data_integrity_error_is_not_an_input_error(report_db, user_ids, monkeypatch):
    break_visit_totals(monkeypatch)
    access = user_ids.access("worker")

    with pytest.raises(ValueError) as summary_error:
        report_engine.get_report_summary(access, "month", anchor=date(2026, 3, 15))

    with pytest.raises(ValueError) as comparison_error:
        report_engine.get_report_comparison(
            access, "month", "completed_visit_count", "previous", anchor=date(2026, 3, 15)
        )

    assert type(summary_error.value) is ValueError
    assert type(comparison_error.value) is ValueError


@pytest.mark.parametrize("url, params", ENDPOINT_CASES)
def test_data_integrity_error_is_a_server_error(
    probe_app, as_member, report_db, user_ids, monkeypatch, caplog, url, params
):
    # Arrange
    break_visit_totals(monkeypatch)

    # Act: the test client must not raise the error itself
    with TestClient(probe_app, raise_server_exceptions=False) as quiet_client:
        with as_member(user_ids["worker"]):
            response = quiet_client.get(url, params=params)

    # Assert: never a 422, and no detail of the error
    assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
    assert response.json() == {"detail": "Internal server error"}
    assert "Inconsistent" not in caplog.text


# COMPARISON


def test_comparison_without_known_coverage_has_no_values(client, as_member, report_db, user_ids):
    # Arrange
    ids = insert_march_scenario(report_db, user_ids)
    insert_february_history(report_db, user_ids, ids["service"])

    # Act
    with as_member(user_ids["worker"]):
        body = get_json(client, COMPARISON_URL, COMPARISON_MARCH)

    # Assert: the data source does not know that the periods are fully
    # covered, so the engine gives no values
    assert body == {
        "metric": "completed_visit_count",
        "unit": "visits",
        "comparison": "previous",
        "activity": "actual",
        "status": "incomplete_data",
        "current_period": MARCH,
        "comparison_periods": [FEBRUARY],
        "current_value": None,
        "baseline_value": None,
        "absolute_change": None,
        "percentage_change": None,
        "percentage_point_change": None,
        "sample_count": 1,
        "truncated": False,
        "normalization": None,
    }


def test_comparison_values_when_coverage_is_known(
    client, as_member, report_db, user_ids, covered_source
):
    # Arrange
    ids = insert_march_scenario(report_db, user_ids)
    insert_february_history(report_db, user_ids, ids["service"])

    # Act
    with as_member(user_ids["worker"]):
        worker_body = get_json(client, COMPARISON_URL, COMPARISON_MARCH)
        rate_body = get_json(
            client, COMPARISON_URL, with_metric(COMPARISON_MARCH, "visit_completion_rate")
        )

    with as_member(user_ids["admin"]):
        admin_body = get_json(client, COMPARISON_URL, COMPARISON_MARCH)

    # Assert: four completed visits in March and two in February
    assert set(worker_body) == COMPARISON_FIELDS
    assert worker_body["status"] == "complete"
    assert worker_body["current_period"] == MARCH
    assert worker_body["comparison_periods"] == [FEBRUARY]
    assert worker_body["current_value"] == "4"
    assert worker_body["baseline_value"] == "2"
    assert worker_body["absolute_change"] == "2"
    assert worker_body["percentage_change"] == "100"
    assert worker_body["percentage_point_change"] is None
    assert worker_body["sample_count"] == 1

    # 80 percent in March and 50 percent in February
    assert rate_body["status"] == "complete"
    assert rate_body["unit"] == "percent"
    assert Decimal(rate_body["current_value"]) == Decimal("80")
    assert Decimal(rate_body["baseline_value"]) == Decimal("50")
    assert Decimal(rate_body["absolute_change"]) == Decimal("30")
    assert Decimal(rate_body["percentage_change"]) == Decimal("60")
    assert Decimal(rate_body["percentage_point_change"]) == Decimal("30")

    # The admin also sees the visit of the other worker
    assert admin_body["current_value"] == "5"
    assert admin_body["baseline_value"] == "2"

    for body in (worker_body, rate_body, admin_body):
        for field in COMPARISON_VALUE_FIELDS:
            if body[field] is not None:
                assert_plain_decimal_text(body[field])


def test_comparison_average_keeps_decimal_precision(
    client, as_member, report_db, user_ids, covered_source
):
    # Arrange: one visit in the three months before March 2026
    ids = insert_march_scenario(report_db, user_ids)
    insert_report_visit(
        report_db, user_ids["worker"], ids["service"], "completed",
        completed_date=date(2026, 1, 20), duration_minutes=30,
    )
    params = {
        "period": "month",
        "anchor": "2026-03-15",
        "metric": "completed_visit_count",
        "comparison": "previous_3_months",
    }

    # Act
    with as_member(user_ids["worker"]):
        body = get_json(client, COMPARISON_URL, params)

    # Assert: the average of 0, 1 and 0 visits is one third
    baseline = Decimal(1) / Decimal(3)
    assert body["status"] == "complete"
    assert body["sample_count"] == 3
    assert body["current_value"] == "4"
    assert body["baseline_value"] == "0.3333333333333333333333333333"
    assert Decimal(body["baseline_value"]) == baseline
    assert Decimal(body["absolute_change"]) == Decimal(4) - baseline
    assert Decimal(body["percentage_change"]) == (Decimal(4) - baseline) * Decimal(100) / baseline

    for field in ("baseline_value", "absolute_change", "percentage_change"):
        assert_plain_decimal_text(body[field])


def test_comparison_without_history_has_no_percentage(
    client, as_member, report_db, user_ids, covered_source
):
    insert_march_scenario(report_db, user_ids)

    with as_member(user_ids["worker"]):
        body = get_json(client, COMPARISON_URL, COMPARISON_MARCH)

    # February is empty: the change is known, a percentage of zero is not
    assert body["status"] == "complete"
    assert body["current_value"] == "4"
    assert body["baseline_value"] == "0"
    assert body["absolute_change"] == "4"
    assert body["percentage_change"] is None


def test_comparison_of_an_empty_ratio_is_unavailable(
    client, as_member, report_db, user_ids, covered_source
):
    # No visits at all: an average of nothing cannot be compared
    with as_member(user_ids["worker"]):
        body = get_json(
            client, COMPARISON_URL, with_metric(COMPARISON_MARCH, "average_visit_minutes")
        )

    assert body["status"] == "unavailable"

    for field in COMPARISON_VALUE_FIELDS:
        assert body[field] is None, field


@pytest.mark.parametrize(
    "query, kind, count, newest, oldest, normalization", COMPARISON_PERIOD_CASES
)
def test_comparison_periods(
    client, as_member, report_db, user_ids, query, kind, count, newest, oldest, normalization
):
    with as_member(user_ids["worker"]):
        body = get_json(client, COMPARISON_URL, with_metric(query, "completed_visit_count"))

    periods = body["comparison_periods"]
    assert body["comparison"] == query["comparison"]
    assert body["activity"] == "actual"
    assert body["truncated"] is False
    assert body["normalization"] == normalization
    assert body["sample_count"] == count
    assert len(periods) == count
    assert body["current_period"]["kind"] == query["period"]
    assert body["current_period"]["status"] == "completed"

    for period in periods:
        assert set(period) == PERIOD_FIELDS
        assert period["kind"] == kind
        assert period["status"] == "completed"
        assert period["end_date"] < body["current_period"]["start_date"]

    # From the newest to the oldest
    assert (periods[0]["start_date"], periods[0]["end_date"]) == newest
    assert (periods[-1]["start_date"], periods[-1]["end_date"]) == oldest

    for index in range(1, count):
        assert periods[index]["end_date"] < periods[index - 1]["start_date"]


def test_comparison_of_an_unfinished_period_uses_elapsed_days(
    client, as_member, report_db, user_ids
):
    # April 2026 has 15 elapsed days on the clock of the test
    params = {"period": "month", "metric": "completed_visit_count", "comparison": "previous"}

    with as_member(user_ids["worker"]):
        body = get_json(client, COMPARISON_URL, params)

    assert body["activity"] == "actual"
    assert body["truncated"] is True
    assert body["current_period"] == {
        "kind": "custom", "start_date": "2026-04-01", "end_date": "2026-04-15",
        "status": "incomplete",
    }
    assert body["comparison_periods"] == [{
        "kind": "custom", "start_date": "2026-03-01", "end_date": "2026-03-15",
        "status": "completed",
    }]


def test_comparison_of_a_planned_metric_uses_whole_periods(
    client, as_member, report_db, user_ids, covered_source
):
    # Planned work is compared for the whole period, also in the future
    current = {"period": "month", "metric": "planned_visit_count", "comparison": "previous"}
    future = {
        "period": "month", "anchor": "2026-05-10", "metric": "planned_minutes",
        "comparison": "previous",
    }

    with as_member(user_ids["worker"]):
        current_body = get_json(client, COMPARISON_URL, current)
        future_body = get_json(client, COMPARISON_URL, future)

    assert current_body["activity"] == "planned"
    assert current_body["truncated"] is False
    assert current_body["current_period"] == {
        "kind": "month", "start_date": "2026-04-01", "end_date": "2026-04-30",
        "status": "incomplete",
    }
    assert current_body["comparison_periods"] == [MARCH]
    # An unfinished current period is compared as a whole
    assert current_body["status"] == "complete"
    assert current_body["current_value"] == "0"
    assert current_body["baseline_value"] == "0"

    assert future_body["activity"] == "planned"
    assert future_body["unit"] == "minutes"
    assert future_body["current_period"]["status"] == "future"
    assert future_body["comparison_periods"] == [{
        "kind": "month", "start_date": "2026-04-01", "end_date": "2026-04-30",
        "status": "incomplete",
    }]
    # The coverage is known here, but the comparison period has not
    # ended, so there are no values
    assert future_body["status"] == "incomplete_data"
    assert future_body["current_value"] is None


def test_comparison_values_of_an_unfinished_period(
    client, as_member, report_db, user_ids, covered_source
):
    # Arrange: the worker has four completed visits on 1 to 4 March. April
    # has three by today, 15 April, and one after it. A March visit after
    # the 15th is outside the compared days.
    ids = insert_march_scenario(report_db, user_ids)
    worker = user_ids["worker"]

    for day in (date(2026, 4, 2), date(2026, 4, 10), date(2026, 4, 15),
                date(2026, 4, 20), date(2026, 3, 20)):
        insert_report_visit(
            report_db, worker, ids["service"], "completed", completed_date=day,
            duration_minutes=30,
        )

    params = {"period": "month", "metric": "completed_visit_count", "comparison": "previous"}

    # Act
    with as_member(worker):
        body = get_json(client, COMPARISON_URL, params)

    # Assert: three visits against four, a negative change
    assert body["status"] == "complete"
    assert body["truncated"] is True
    assert body["current_period"]["end_date"] == "2026-04-15"
    assert body["comparison_periods"][0]["end_date"] == "2026-03-15"
    assert body["current_value"] == "3"
    assert body["baseline_value"] == "4"
    assert body["absolute_change"] == "-1"
    assert body["percentage_change"] == "-25"


def test_comparison_values_of_week_averages_and_normalization(
    client, as_member, report_db, user_ids, covered_source
):
    # Arrange: the week of 2 to 8 March has three completed visits of the
    # worker. The four weeks before it have 1, 0, 0 and 2, and February has 2.
    ids = insert_march_scenario(report_db, user_ids)
    insert_february_history(report_db, user_ids, ids["service"])
    week = {"period": "week", "anchor": "2026-03-04", "metric": "completed_visit_count"}
    average_params = dict(week)
    average_params["comparison"] = "previous_4_weeks"
    normalized_params = dict(week)
    normalized_params["comparison"] = "previous_month_daily_weekly"

    # Act
    with as_member(user_ids["worker"]):
        average = get_json(client, COMPARISON_URL, average_params)
        normalized = get_json(client, COMPARISON_URL, normalized_params)

    # Assert: the average of four weeks is 0.75 visits
    assert average["status"] == "complete"
    assert average["sample_count"] == 4
    assert average["current_value"] == "3"
    assert Decimal(average["baseline_value"]) == Decimal("0.75")
    assert Decimal(average["absolute_change"]) == Decimal("2.25")
    assert Decimal(average["percentage_change"]) == Decimal("300")

    # Two visits in the 28 days of February are 0.5 visits for a week
    assert normalized["status"] == "complete"
    assert normalized["normalization"] == "previous_month_daily_to_weekly"
    assert normalized["comparison_periods"] == [FEBRUARY]
    assert normalized["current_value"] == "3"
    assert Decimal(normalized["baseline_value"]) == Decimal("0.5")
    assert Decimal(normalized["absolute_change"]) == Decimal("2.5")
    assert Decimal(normalized["percentage_change"]) == Decimal("500")

    for body in (average, normalized):
        for field in ("baseline_value", "absolute_change", "percentage_change"):
            assert_plain_decimal_text(body[field])


@pytest.mark.parametrize("metric", sorted(METRIC_REGISTRY))
def test_comparison_accepts_every_metric(client, as_member, report_db, user_ids, metric):
    with as_member(user_ids["worker"]):
        body = get_json(client, COMPARISON_URL, with_metric(COMPARISON_MARCH, metric))

    expected_activity = "actual"

    if metric in ("planned_visit_count", "planned_minutes"):
        expected_activity = "planned"

    assert set(body) == COMPARISON_FIELDS
    assert body["metric"] == metric
    assert body["unit"] == METRIC_REGISTRY[metric].unit
    assert body["activity"] == expected_activity


# SNAPSHOT CONSISTENCY


def test_summary_reads_one_snapshot(client, as_member, report_db, user_ids, monkeypatch):
    # Arrange: an expense is committed after the visits were read and
    # before the expenses are read
    worker = user_ids["worker"]
    real_select = reporting_source.select_visit_report_rows
    calls = []

    def select_then_commit_expense(*args, **kwargs):
        rows = real_select(*args, **kwargs)
        calls.append(1)

        if len(calls) == 1:
            insert_expense_row(report_db, worker, date(2026, 3, 9), Decimal("9.90"), "company")

        return rows

    monkeypatch.setattr(reporting_source, "select_visit_report_rows", select_then_commit_expense)

    # Act
    with as_member(worker):
        first = get_json(client, SUMMARY_URL, SUMMARY_MARCH)
        second = get_json(client, SUMMARY_URL, SUMMARY_MARCH)

    # Assert: the first report does not hold a part of the later state
    assert first["totals"]["expense_count"] == 0
    assert first["totals"]["total_amount"] == "0.00"
    assert second["totals"]["expense_count"] == 1
    assert second["totals"]["total_amount"] == "9.90"


def test_comparison_reads_all_periods_from_one_snapshot(
    client, as_member, report_db, user_ids, monkeypatch, covered_source
):
    # Arrange: a February visit is committed after the current period was
    # read and before the comparison period is read
    worker = user_ids["worker"]
    service = insert_named_service(report_db, "Home help", worker)
    real_select = reporting_source.select_visit_report_rows
    calls = []

    def select_then_commit_visit(*args, **kwargs):
        rows = real_select(*args, **kwargs)
        calls.append(1)

        if len(calls) == 1:
            insert_report_visit(
                report_db, worker, service, "completed", completed_date=date(2026, 2, 10),
            )

        return rows

    monkeypatch.setattr(reporting_source, "select_visit_report_rows", select_then_commit_visit)

    # Act
    with as_member(worker):
        first = get_json(client, COMPARISON_URL, COMPARISON_MARCH)
        second = get_json(client, COMPARISON_URL, COMPARISON_MARCH)

    # Assert
    assert first["status"] == "complete"
    assert first["baseline_value"] == "0"
    assert second["baseline_value"] == "1"


@pytest.mark.parametrize("url, params", ENDPOINT_CASES)
def test_request_runs_in_one_read_only_snapshot_transaction(
    client, as_member, report_db, user_ids, statement_log, url, params
):
    insert_march_scenario(report_db, user_ids)

    with as_member(user_ids["admin"]):
        get_json(client, url, params)

    assert statement_log.connections == 1
    assert statement_log.statements[0] == READ_ONLY_SNAPSHOT_MODE
    # No SET TRANSACTION statement: Aurora DSQL does not have it
    for statement in statement_log.statements:
        assert "SET TRANSACTION" not in statement.upper()


@pytest.mark.parametrize("url, params", ENDPOINT_CASES)
def test_reading_changes_nothing(client, as_member, report_db, user_ids, url, params):
    insert_march_scenario(report_db, user_ids)
    report_db.execute("SELECT * FROM visits ORDER BY id")
    visits_before = report_db.fetchall()
    report_db.execute("SELECT * FROM expenses ORDER BY id")
    expenses_before = report_db.fetchall()

    with as_member(user_ids["admin"]):
        get_json(client, url, params)

    report_db.execute("SELECT * FROM visits ORDER BY id")
    visits_after = report_db.fetchall()
    report_db.execute("SELECT * FROM expenses ORDER BY id")
    expenses_after = report_db.fetchall()

    assert len(visits_before) == 7
    assert visits_after == visits_before
    assert len(expenses_before) == 3
    assert expenses_after == expenses_before


# QUERY COUNTS


@pytest.mark.parametrize("role", ["admin", "worker"])
def test_summary_statement_count_does_not_grow_with_data(
    client, as_member, report_db, user_ids, statement_log, role
):
    # Arrange: many visits, clients and expenses
    worker = user_ids["worker"]
    service = insert_named_service(report_db, "Home help", worker)

    for index in range(25):
        insert_report_visit(
            report_db, worker, service, "completed", completed_date=date(2026, 3, 10),
            duration_minutes=10,
        )
        insert_expense_row(report_db, worker, date(2026, 3, 10), Decimal("1.00"), "company")

    # Act
    with as_member(user_ids[role]):
        body = get_json(client, SUMMARY_URL, SUMMARY_MARCH)

    # Assert: the transaction mode, the authorization, the visits and the
    # expenses
    assert body["totals"]["completed_visit_count"] == 25
    assert body["metrics"]["unique_client_count"]["value"] == "25"
    assert statement_log.connections == 1
    assert len(statement_log.statements) == 4


def test_longest_summary_uses_the_same_statements(
    client, as_member, report_db, user_ids, statement_log
):
    params = {"period": "custom", "start_date": "2025-03-01", "end_date": "2026-03-01"}

    with as_member(user_ids["admin"]):
        get_json(client, SUMMARY_URL, params)

    assert statement_log.connections == 1
    assert len(statement_log.statements) == 4


@pytest.mark.parametrize("query, statement_count", COMPARISON_STATEMENT_CASES)
def test_comparison_statement_count(
    client, as_member, report_db, user_ids, statement_log, query, statement_count
):
    insert_march_scenario(report_db, user_ids)

    with as_member(user_ids["admin"]):
        get_json(client, COMPARISON_URL, with_metric(query, "completed_visit_count"))

    assert statement_log.connections == 1
    assert len(statement_log.statements) == statement_count


def test_largest_comparison_of_the_api_has_twelve_earlier_periods():
    # The planner of the engine gives the periods of every comparison of
    # the API. The largest one reads the current period and twelve earlier
    # ones. previous_30_days would read 31 periods.
    largest = 0

    for kind in report_engine.API_COMPARISONS:
        if kind == "custom":
            period = make_period(
                "custom", NOW, start_date=date(2026, 3, 1), end_date=date(2026, 3, 10)
            )
        else:
            period = make_period(kind, NOW, anchor=date(2025, 6, 4))

        for comparison in report_engine.API_COMPARISONS[kind]:
            assert comparison != "previous_30_days"
            history = historical_periods(period, comparison, NOW)

            if len(history) > largest:
                largest = len(history)

    assert largest == 12


# PERSONAL DATA


def test_responses_and_logs_hold_no_personal_data(
    client, as_member, report_db, user_ids, caplog, covered_source
):
    # Arrange
    caplog.set_level(logging.DEBUG, logger="carelog")
    ids = insert_march_scenario(report_db, user_ids)
    insert_february_history(report_db, user_ids, ids["service"])
    set_private_details(report_db, user_ids, ids)

    # Act
    with as_member(user_ids["admin"]):
        summary = client.get(SUMMARY_URL, params=SUMMARY_MARCH)
        comparison = client.get(COMPARISON_URL, params=COMPARISON_MARCH)
        invalid = client.get(SUMMARY_URL, params={"period": "PrivateProbe"})

    # Assert
    assert summary.status_code == status.HTTP_200_OK
    assert comparison.status_code == status.HTTP_200_OK
    assert invalid.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    log_text = read_application_log(caplog)
    assert "Request rejected" in log_text

    for private_value in PRIVATE_VALUES:
        assert private_value not in summary.text
        assert private_value not in comparison.text
        assert private_value not in invalid.text
        assert private_value not in log_text

    for response in (summary, comparison):
        names = collect_field_names(response.json())

        for forbidden in FORBIDDEN_FIELDS:
            assert forbidden not in names, forbidden

    assert set(summary.json()) == SUMMARY_FIELDS
    assert set(summary.json()["totals"]) == set(report_engine.TOTAL_FIELDS)
    assert set(summary.json()["metrics"]) == set(METRIC_REGISTRY)
    assert set(comparison.json()) == COMPARISON_FIELDS


@pytest.mark.parametrize("url, params", ENDPOINT_CASES)
def test_error_responses_hold_no_personal_data(
    client, as_member, report_db, user_ids, caplog, url, params
):
    # Arrange
    caplog.set_level(logging.DEBUG, logger="carelog")
    ids = insert_march_scenario(report_db, user_ids)
    set_private_details(report_db, user_ids, ids)
    report_db.execute(
        "UPDATE organization_memberships SET is_active = FALSE WHERE user_id = %s",
        (user_ids["worker"],),
    )

    # Act
    with as_member(user_ids["worker"]):
        response = client.get(url, params=params)

    # Assert
    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json() == {"detail": "Forbidden"}

    log_text = read_application_log(caplog)
    assert "Request rejected" in log_text

    for private_value in PRIVATE_VALUES:
        assert private_value not in response.text
        assert private_value not in log_text

    assert "worker.test@example.com" not in log_text


# API CONTRACT


def resolve_schema(document, schema):
    if "$ref" in schema:
        name = schema["$ref"].split("/")[-1]
        return document["components"]["schemas"][name]

    return schema


def read_parameters(operation):
    parameters = {}

    for parameter in operation["parameters"]:
        parameters[parameter["name"]] = parameter

    return parameters


def assert_error_responses(document, operation):
    responses = operation["responses"]

    schema_401 = responses["401"]["content"]["application/json"]["schema"]
    assert schema_401["$ref"].endswith("/AuthenticationRequiredResponse")

    schema_403 = responses["403"]["content"]["application/json"]["schema"]
    assert schema_403["$ref"].endswith("/ForbiddenResponse")

    schema_422 = responses["422"]["content"]["application/json"]["schema"]
    assert schema_422["$ref"].endswith("/InvalidInputResponse")

    schemas = document["components"]["schemas"]
    assert schemas["AuthenticationRequiredResponse"]["properties"]["detail"]["const"] == (
        "Authentication required"
    )
    assert schemas["ForbiddenResponse"]["properties"]["detail"]["const"] == "Forbidden"
    assert schemas["InvalidInputResponse"]["properties"]["detail"]["const"] == "Invalid input"


def test_summary_openapi_contract(probe_app):
    document = probe_app.openapi()
    operation = document["paths"][SUMMARY_URL]["get"]
    parameters = read_parameters(operation)

    # The actor comes from the authentication, never from a query parameter
    assert sorted(parameters) == ["anchor", "end_date", "period", "start_date"]

    for name in parameters:
        assert parameters[name]["in"] == "query"

    assert parameters["period"]["required"] is True

    for name in ("anchor", "start_date", "end_date"):
        assert parameters[name].get("required", False) is False

    period_schema = resolve_schema(document, parameters["period"]["schema"])
    assert period_schema["enum"] == ["day", "week", "month", "quarter", "year", "custom"]

    success_schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
    assert success_schema["$ref"].endswith("/ReportSummary")
    assert_error_responses(document, operation)

    schemas = document["components"]["schemas"]
    assert set(schemas["ReportSummary"]["properties"]) == SUMMARY_FIELDS
    assert set(schemas["ReportPeriodResponse"]["properties"]) == PERIOD_FIELDS
    assert set(schemas["ReportTotals"]["properties"]) == set(report_engine.TOTAL_FIELDS)
    assert set(schemas["ReportMetrics"]["properties"]) == set(METRIC_REGISTRY)
    assert "unique_client_count" in schemas["ReportMetrics"]["properties"]
    assert set(schemas["ReportMetric"]["properties"]) == METRIC_FIELDS

    # Every field is always present
    assert set(schemas["ReportSummary"]["required"]) == SUMMARY_FIELDS
    assert set(schemas["ReportMetrics"]["required"]) == set(METRIC_REGISTRY)
    assert set(schemas["ReportMetric"]["required"]) == METRIC_FIELDS


def test_comparison_openapi_contract(probe_app):
    document = probe_app.openapi()
    operation = document["paths"][COMPARISON_URL]["get"]
    parameters = read_parameters(operation)

    assert sorted(parameters) == [
        "anchor", "comparison", "end_date", "metric", "period", "start_date",
    ]

    for name in parameters:
        assert parameters[name]["in"] == "query"

    for name in ("period", "metric", "comparison"):
        assert parameters[name]["required"] is True

    metric_schema = resolve_schema(document, parameters["metric"]["schema"])
    assert set(metric_schema["enum"]) == set(METRIC_REGISTRY)

    comparison_schema = resolve_schema(document, parameters["comparison"]["schema"])
    assert "previous_30_days" not in comparison_schema["enum"]
    assert set(comparison_schema["enum"]) == {
        "previous",
        "same_weekday_previous_week",
        "previous_7_days",
        "previous_4_weeks",
        "previous_12_weeks",
        "previous_month_daily_weekly",
        "previous_3_months",
        "previous_6_months",
        "same_month_previous_year",
    }

    success_schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
    assert success_schema["$ref"].endswith("/ReportComparison")
    assert_error_responses(document, operation)

    schemas = document["components"]["schemas"]
    assert set(schemas["ReportComparison"]["properties"]) == COMPARISON_FIELDS
    assert set(schemas["ReportComparison"]["required"]) == COMPARISON_FIELDS


def test_schemas_match_the_engine_and_the_service():
    # A new metric or period of the engine must be added to the API on
    # purpose: these fail until the schemas are updated.
    assert set(get_args(report_engine_schemas.MetricId)) == set(METRIC_REGISTRY)
    assert set(report_engine_schemas.ReportMetrics.model_fields) == set(METRIC_REGISTRY)
    assert set(report_engine_schemas.ReportTotals.model_fields) == set(report_engine.TOTAL_FIELDS)
    assert get_args(report_engine_schemas.PeriodKind) == report_engine.API_PERIOD_KINDS
    assert set(report_engine.API_COMPARISONS) == set(report_engine.API_PERIOD_KINDS)

    service_comparisons = set()

    for kind in report_engine.API_COMPARISONS:
        for comparison in report_engine.API_COMPARISONS[kind]:
            service_comparisons.add(comparison)

    assert set(get_args(report_engine_schemas.ComparisonType)) == service_comparisons
    assert "previous_30_days" not in service_comparisons

    for metric in report_engine.PLANNED_METRICS:
        assert metric in METRIC_REGISTRY


def test_coverage_flag_of_the_source_is_returned(
    client, as_member, report_db, user_ids, covered_source
):
    with as_member(user_ids["worker"]):
        body = get_json(client, SUMMARY_URL, SUMMARY_MARCH)

    assert body["coverage_known"] is True


# INTEGRATION WITH THE APPLICATION AND THE OLD REPORTS


def test_application_registers_the_report_engine_routes(api_client):
    # The routes work in the real application only after
    # carelog/api/v1/router.py includes the router. Until then this test is
    # skipped, and the tests above prove the routes only in a separate
    # test application.
    paths = app.openapi()["paths"]

    if SUMMARY_URL not in paths:
        pytest.skip("carelog/api/v1/router.py does not include the report engine router yet")

    assert COMPARISON_URL in paths
    assert find_unprotected_routes(app) == []

    for url, params in ENDPOINT_CASES:
        response = api_client.get(url, params=params)
        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.json() == {"detail": "Authentication required"}


def test_old_report_routes_are_unchanged():
    document = app.openapi()

    for path in OLD_REPORT_PARAMETERS:
        operation = document["paths"][path]["get"]
        parameters = read_parameters(operation)
        assert sorted(parameters) == OLD_REPORT_PARAMETERS[path], path

        for name in parameters:
            assert parameters[name]["required"] is True, path

        success_schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
        assert success_schema["$ref"].endswith("/" + OLD_REPORT_SCHEMAS[path]), path


@pytest.mark.parametrize("role", ["admin", "worker"])
def test_summary_totals_equal_the_old_monthly_summary(
    client, as_member, api_client, as_user, report_db, old_reports_db, user_ids, role
):
    # Arrange
    insert_march_scenario(report_db, user_ids)

    # Act: the old route in the real application, the new one in the test
    # application, with the same user and the same data
    with as_user(user_ids[role]):
        old_response = api_client.get(
            "/api/v1/reports/monthly-summary", params={"year": 2026, "month": 3}
        )

    with as_member(user_ids[role]):
        totals = get_json(client, SUMMARY_URL, SUMMARY_MARCH)["totals"]

    # Assert
    assert old_response.status_code == status.HTTP_200_OK
    old = old_response.json()

    for field in ("completed_visit_count", "completed_minutes",
                  "completed_visits_without_duration", "planned_visit_count",
                  "planned_minutes", "planned_visits_without_duration",
                  "partial_week_planned_visit_count"):
        assert totals[field] == old["work_hours"][field], field

    assert totals["completed_visits_without_distance"] == (
        old["mileage"]["completed_visits_without_distance"]
    )
    assert Decimal(totals["distance_km"]) == Decimal(old["mileage"]["distance_km"])
    assert totals["completed_visits_without_value"] == (
        old["revenue"]["completed_visits_without_value"]
    )
    assert Decimal(totals["service_value"]) == Decimal(old["revenue"]["service_value"])
    assert totals["expense_count"] == old["expenses"]["expense_count"]
    assert Decimal(totals["total_amount"]) == Decimal(old["expenses"]["total_amount"])
