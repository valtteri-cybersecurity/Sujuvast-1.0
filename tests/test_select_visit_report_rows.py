from datetime import date
from unittest.mock import Mock

from carelog.database.repositories.select_visit_report_rows import (
    select_visit_report_rows,
)


def make_cursor():
    cursor = Mock()
    cursor.description = [
        ("unique_client_count",),
        ("client_id",),
        ("client_name",),
    ]
    cursor.fetchall.return_value = [(1, 42, "Client Example")]
    return cursor


def test_business_report_keeps_client_names_and_name_grouping():
    cursor = make_cursor()

    rows = select_visit_report_rows(
        cursor,
        organization_id=7,
        start_date=date(2026, 1, 1),
        end_date=date(2026, 1, 7),
    )

    sql, values = cursor.execute.call_args.args

    assert rows == [
        {
            "unique_client_count": 1,
            "client_id": 42,
            "client_name": "Client Example",
        }
    ]
    assert "c.first_name || ' ' || c.last_name AS client_name" in sql
    assert "v.client_id, c.first_name, c.last_name, c.archived_at" in sql
    assert values == (7, date(2026, 1, 1), date(2026, 1, 7))


def test_anonymous_report_does_not_read_client_name_columns():
    cursor = make_cursor()

    select_visit_report_rows(
        cursor,
        organization_id=7,
        start_date=date(2026, 1, 1),
        end_date=date(2026, 1, 7),
        with_client_names=False,
    )

    sql, _ = cursor.execute.call_args.args

    assert "NULL::text AS client_name" in sql
    assert "first_name" not in sql
    assert "last_name" not in sql
    assert "v.client_id, c.archived_at" in sql
    assert "GROUP BY" in sql


def test_summary_only_does_not_read_client_names():
    cursor = make_cursor()

    select_visit_report_rows(
        cursor,
        organization_id=7,
        start_date=date(2026, 1, 1),
        end_date=date(2026, 1, 7),
        summary_only=True,
        with_client_names=False,
    )

    sql, _ = cursor.execute.call_args.args

    assert "first_name" not in sql
    assert "last_name" not in sql
    assert "NULL::text AS client_name" not in sql
    assert "GROUP BY" not in sql
