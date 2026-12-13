"""Explicit updated_at in the business UPDATE statements (DSQL F15-F24).

Aurora DSQL has no triggers, so every business UPDATE sets updated_at from
the database clock in the statement itself. The value never comes from a
parameter. On PostgreSQL the trigger set_updated_at() still writes the same
clock value; the database tests of each repository cover that path.

These tests need no database: a recording cursor keeps the statements.
"""

from datetime import date
from decimal import Decimal

import pytest

from carelog.database.repositories.archive_client import archive_client_record
from carelog.database.repositories.cancel_visit import cancel_visit_record
from carelog.database.repositories.complete_visit import complete_visit_record
from carelog.database.repositories.update_client import update_client_record
from carelog.database.repositories.update_expense import update_expense_record
from carelog.database.repositories.update_service import update_service_record
from carelog.database.repositories.update_trip import update_trip_record
from carelog.database.repositories.update_visit import update_visit_record
from carelog.database.repositories.update_visit_distance import update_visit_distance
from carelog.database.repositories.update_visit_worker import update_visit_worker_record

CLOCK_ASSIGNMENT = "updated_at = (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')"


class RecordingCursor:
    # Keeps every statement and its parameters and sends nothing. A row
    # lock query finds a planned row, and every UPDATE changes one row.
    def __init__(self):
        self.statements = []
        self.rowcount = 1

    def execute(self, query, parameters=()):
        self.statements.append((query, parameters))

    def fetchone(self):
        return ("planned",)


def call_update_client(cursor):
    return update_client_record(cursor, 1, 2, 3, {"first_name": "Aino"})


def call_archive_client(cursor):
    return archive_client_record(cursor, 1, 2, 3)


def call_update_visit(cursor):
    return update_visit_record(cursor, 1, 2, 3, {"priority": "normal"})


def call_complete_visit(cursor):
    return complete_visit_record(cursor, 1, 2, 3, date(2026, 12, 13), 45, None, None)


def call_cancel_visit(cursor):
    return cancel_visit_record(cursor, 1, 2, 3)


def call_update_visit_distance(cursor):
    return update_visit_distance(cursor, 1, 2, 3, Decimal("12.5"))


def call_update_service(cursor):
    return update_service_record(cursor, 1, 2, 3, {"name": "Siivous"})


def call_update_trip(cursor):
    return update_trip_record(cursor, 1, 2, 3, {"destination": "Tampere"})


def call_update_expense(cursor):
    return update_expense_record(cursor, 1, 2, 3, {"category": "fuel"})


def call_update_visit_worker(cursor):
    return update_visit_worker_record(cursor, 1, 2, 3, 4)


UPDATE_CALLS = (
    ("clients", call_update_client),
    ("clients", call_archive_client),
    ("visits", call_update_visit),
    ("visits", call_complete_visit),
    ("visits", call_cancel_visit),
    ("visits", call_update_visit_distance),
    ("services", call_update_service),
    ("trips", call_update_trip),
    ("expenses", call_update_expense),
    ("visits", call_update_visit_worker),
)


def update_statements(cursor, table):
    # The UPDATE statements of the table, without the row lock queries
    statements = []
    prefix = "UPDATE " + table + " SET"
    for query, parameters in cursor.statements:
        if " ".join(query.split()).startswith(prefix):
            statements.append((query, parameters))
    return statements


@pytest.mark.parametrize("table, call", UPDATE_CALLS)
def test_business_update_sets_updated_at_from_the_database_clock(table, call):
    cursor = RecordingCursor()

    call(cursor)

    statements = update_statements(cursor, table)
    assert len(statements) == 1
    query, parameters = statements[0]
    assert CLOCK_ASSIGNMENT in " ".join(query.split())
    # Set once, and never compared or read in the statement
    assert query.count("updated_at") == 1
    # No parameter can carry a time for it: every placeholder has its own
    # value, and the clock assignment has no placeholder.
    assert query.count("%s") == len(parameters)


DYNAMIC_UPDATES = (
    ("clients", update_client_record),
    ("visits", update_visit_record),
    ("services", update_service_record),
    ("trips", update_trip_record),
    ("expenses", update_expense_record),
)


@pytest.mark.parametrize("table, function", DYNAMIC_UPDATES)
def test_updated_at_is_not_a_caller_field(table, function):
    # A caller can never choose updated_at through the changes of a
    # dynamic update: the field is refused before any UPDATE is sent.
    cursor = RecordingCursor()

    with pytest.raises(ValueError):
        function(cursor, 1, 2, 3, {"updated_at": "2000-01-01 00:00:00"})

    assert update_statements(cursor, table) == []
