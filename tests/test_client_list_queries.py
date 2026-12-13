"""Client queries name their columns, and the client list can be paged (OPT-02).

No database: a recording cursor keeps the statements. The PostgreSQL
behaviour of the page is tested in tests/test_clients.py.
"""

import pytest

from carelog.database.repositories import select_clients as select_clients_module
from carelog.database.repositories.select_client import select_client
from carelog.database.repositories.select_clients import select_client_page
from carelog.database.repositories.select_clients import select_clients
from carelog.services import clients as clients_service
from carelog.services.clients import CLIENT_PAGE_MAX_LIMIT
from carelog.services.clients import check_client_page
from carelog.services.clients import get_clients

LIST_RESPONSE_FIELDS = (
    "id", "first_name", "last_name", "phone", "email",
    "street_address", "postal_code", "city",
)


class RecordingCursor:
    def __init__(self):
        self.statements = []
        self.description = []

    def execute(self, query, parameters=()):
        self.statements.append((" ".join(query.split()), parameters))

    def fetchall(self):
        return []

    def fetchone(self):
        return None


def selected_columns(query):
    # The text between SELECT and FROM, split at the commas
    start = query.index("SELECT ") + len("SELECT ")
    end = query.index(" FROM ")
    columns = []
    for part in query[start:end].split(","):
        columns.append(part.strip())
    return columns


def call_select_client(cursor):
    select_client(cursor, 1, 2)


def call_select_clients(cursor):
    select_clients(cursor, 1)


def call_select_client_page(cursor):
    select_client_page(cursor, 1, 0, 10)


@pytest.mark.parametrize(
    "call", [call_select_client, call_select_clients, call_select_client_page]
)
def test_client_queries_never_select_every_column(call):
    cursor = RecordingCursor()

    call(cursor)

    query = cursor.statements[0][0]
    assert "*" not in query
    # No alias or future column is read by the person client queries
    for column in selected_columns(query):
        assert not column.startswith("nickname")
        assert column != "profile_type"
        assert column != "alias_lookup_digest"


def test_the_list_reads_exactly_the_fields_of_its_response():
    assert tuple(select_clients_module.CLIENT_LIST_COLUMNS.replace(" ", "").split(",")) == (
        LIST_RESPONSE_FIELDS
    )


def test_a_page_is_ordered_by_id_only_and_bounded():
    cursor = RecordingCursor()

    select_client_page(cursor, 7, 120, 25)

    query, parameters = cursor.statements[0]
    assert query.endswith("AND id > %s ORDER BY id LIMIT %s")
    assert "last_name," not in query.split(" FROM ")[1]
    assert parameters == (7, 120, 25)


def test_the_whole_list_keeps_its_order_for_the_current_callers():
    cursor = RecordingCursor()

    select_clients(cursor, 7)

    query, parameters = cursor.statements[0]
    assert query.endswith("ORDER BY last_name, first_name, id")
    assert parameters == (7,)


def accept_any_access(access):
    return None


@pytest.mark.parametrize(
    "after_id, limit",
    [
        (0, None),
        (None, 10),
        (-1, 10),
        (2147483648, 10),
        (0, 0),
        (0, CLIENT_PAGE_MAX_LIMIT + 1),
        (True, 10),
        (0, True),
        ("0", 10),
        (0, 10.0),
    ],
)
def test_an_invalid_page_is_refused_before_any_connection(monkeypatch, after_id, limit):
    def no_connection():
        pytest.fail("no connection may be opened for an invalid page")

    monkeypatch.setattr(clients_service, "get_postgres_connection", no_connection)
    monkeypatch.setattr(clients_service, "validate_access", accept_any_access)

    with pytest.raises(ValueError, match="Invalid client page"):
        get_clients(object(), after_id=after_id, limit=limit)


@pytest.mark.parametrize("after_id, limit", [(None, None), (0, 1), (2147483647, CLIENT_PAGE_MAX_LIMIT)])
def test_valid_pages_are_accepted(after_id, limit):
    check_client_page(after_id, limit)
