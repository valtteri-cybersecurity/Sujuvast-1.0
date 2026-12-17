from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from carelog.services.visits import select_client


@pytest.mark.parametrize("for_update", [False, True])
@pytest.mark.parametrize(
    "row, expected",
    [
        (None, None),
        ((None,), {"archived_at": None}),
        (
            (datetime(2026, 12, 17, tzinfo=timezone.utc),),
            {"archived_at": datetime(2026, 12, 17, tzinfo=timezone.utc)},
        ),
    ],
)
def test_visit_client_reads_only_required_state(
    for_update, row, expected
):
    cursor = Mock()
    cursor.fetchone.return_value = row

    result = select_client(
        cursor,
        organization_id=7,
        client_id=42,
        for_update=for_update,
    )

    assert result == expected

    cursor.execute.assert_called_once()
    sql, params = cursor.execute.call_args.args

    expected_sql = (
        "SELECT archived_at FROM clients "
        "WHERE id = %s AND organization_id = %s"
    )

    if for_update:
        expected_sql += " FOR UPDATE"

    assert " ".join(sql.split()) == expected_sql
    assert params == (42, 7)
    cursor.fetchone.assert_called_once_with()


def test_visit_client_never_hides_database_failure():
    cursor = Mock()
    cursor.execute.side_effect = RuntimeError("Database failure")

    with pytest.raises(RuntimeError, match="Database failure"):
        select_client(cursor, 7, 42, for_update=True)

    cursor.fetchone.assert_not_called()
