from datetime import date, datetime, timedelta, timezone

import pytest

from tests.postgres_helpers import (
    insert_client,
    insert_membership,
    insert_organization,
    insert_service,
)


SEARCH_URL = "/api/v1/visits"
DECEMBER = {"start_date": "2026-12-01", "end_date": "2026-12-31"}
PRIVATE_TEXT = "Private synthetic visit detail"


@pytest.fixture
def visit_db(migrated_cursor, connect_to_test_postgres, monkeypatch):
    database = migrated_cursor.connection.info.dbname

    def connect():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr("carelog.services.visits.get_postgres_connection", connect)
    return migrated_cursor


def add_visit(cursor, organization_id, user_id, client_id, service_id, *,
              status="planned", planned_date=None, planned_week=None,
              planned_at=None, completed_date=None, started_at=None):
    # All rows have the same creation time so equal schedules test the id tie-breaker.
    cursor.execute(
        """
        INSERT INTO visits (
            organization_id, user_id, created_by_user_id, client_id, service_id,
            status, planned_date, planned_week, planned_at, completed_date, started_at,
            planned_duration_minutes, duration_minutes, created_at, description
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                  30, 25, '2026-01-01 09:00:00', %s)
        RETURNING id
        """,
        (organization_id, user_id, user_id, client_id, service_id, status,
         planned_date, planned_week, planned_at, completed_date, started_at, PRIVATE_TEXT),
    )
    return cursor.fetchone()[0]


def search(api_client, **params):
    response = api_client.get(SEARCH_URL, params=params)
    assert response.status_code == 200
    return response.json()


def visit_ids(rows):
    ids = []
    for row in rows:
        ids.append(row["id"])
    return ids


def test_search_filters_and_minimal_response(api_client, as_user, visit_db, user_ids):
    worker = user_ids["worker"]
    org = user_ids.organization_id
    archived = insert_client(visit_db, worker)
    active = insert_client(visit_db, worker)
    service = insert_service(visit_db, worker)
    completed = add_visit(visit_db, org, worker, archived, service,
                          status="completed", completed_date=date(2026, 12, 14))
    visit_db.execute(
        """
        UPDATE visits SET planned_at = %s, started_at = %s, ended_at = %s,
                          price = %s, distance_km = %s
        WHERE id = %s
        """,
        (datetime(2026, 12, 14, 8), datetime(2026, 12, 14, 8, 5),
         datetime(2026, 12, 14, 8, 30), "42.50", "7.25", completed),
    )
    cancelled = add_visit(visit_db, org, worker, archived, service,
                          status="cancelled", planned_date=date(2026, 12, 12))
    planned = add_visit(visit_db, org, worker, active, service, planned_date=date(2026, 12, 10))
    visit_db.execute("UPDATE clients SET archived_at = CURRENT_TIMESTAMP WHERE id = %s", (archived,))

    with as_user(worker):
        all_rows = search(api_client, **DECEMBER)
        assert visit_ids(all_rows) == [completed, cancelled, planned]
        assert visit_ids(search(api_client, client_id=archived, **DECEMBER)) == [completed, cancelled]
        assert visit_ids(search(api_client, status="planned", **DECEMBER)) == [planned]
        day = {"start_date": "2026-12-12", "end_date": "2026-12-12"}
        assert visit_ids(search(api_client, **day)) == [cancelled]
        assert visit_ids(search(api_client, client_id=archived, status="cancelled", **day)) == [cancelled]
        assert search(api_client, client_id=active, status="cancelled", **day) == []

    assert all_rows[0] == {
        "id": completed, "client_id": archived, "service_id": service, "status": "completed",
        "planned_week": None, "visit_date": "2026-12-14",
        "planned_duration_minutes": 30, "duration_minutes": 25,
        "planned_at": "2026-12-14T08:00:00Z", "started_at": "2026-12-14T08:05:00Z",
        "ended_at": "2026-12-14T08:30:00Z", "price": "42.50", "distance_km": "7.25",
    }
    for field in ("planned_at", "started_at", "ended_at", "price", "distance_km"):
        assert all_rows[1][field] is None
    for row in all_rows:
        assert set(row) == set(all_rows[0])


def test_service_filter_includes_history_and_combines_with_other_filters(
    api_client, as_user, visit_db, user_ids
):
    worker = user_ids["worker"]
    organization_id = user_ids.organization_id
    archived_client = insert_client(visit_db, worker)
    active_client = insert_client(visit_db, worker)
    first_service = insert_service(visit_db, worker)
    second_service = insert_service(visit_db, worker)
    foreign_organization = insert_organization(visit_db, "Other service org")
    insert_membership(visit_db, foreign_organization, worker)
    foreign_client = insert_client(visit_db, worker, foreign_organization)
    foreign_service = insert_service(visit_db, worker, foreign_organization)

    first_history = add_visit(
        visit_db, organization_id, worker, archived_client, first_service,
        status="completed", completed_date=date(2026, 12, 14),
    )
    first_planned = add_visit(
        visit_db, organization_id, worker, active_client, first_service,
        planned_date=date(2026, 12, 12),
    )
    second_history = add_visit(
        visit_db, organization_id, worker, active_client, second_service,
        status="completed", completed_date=date(2026, 12, 10),
    )
    add_visit(
        visit_db, foreign_organization, worker, foreign_client, foreign_service,
        planned_date=date(2026, 12, 11),
    )
    visit_db.execute(
        "UPDATE clients SET archived_at = CURRENT_TIMESTAMP WHERE id = %s",
        (archived_client,),
    )

    with as_user(worker):
        assert visit_ids(search(api_client, service_id=first_service, **DECEMBER)) == [
            first_history, first_planned,
        ]
        assert visit_ids(search(api_client, client_id=active_client, service_id=first_service,
                                **DECEMBER)) == [first_planned]
        assert visit_ids(search(api_client, status="completed", service_id=second_service,
                                **DECEMBER)) == [second_history]
        assert search(api_client, service_id=foreign_service, **DECEMBER) == []
        assert search(api_client, client_id=active_client, service_id=foreign_service, **DECEMBER) == []
        assert search(api_client, client_id=foreign_client, service_id=first_service, **DECEMBER) == []
        missing_service = max(first_service, second_service, foreign_service) + 1
        assert search(api_client, service_id=missing_service, **DECEMBER) == []
        response = api_client.get(
            f"/api/v1/clients/{active_client}/visits", params={"service_id": first_service}
        )
        assert response.status_code == 200
        assert visit_ids(response.json()) == [first_planned]
        response = api_client.get(
            f"/api/v1/clients/{active_client}/visits", params={"service_id": foreign_service}
        )
        assert response.status_code == 200
        assert response.json() == []
        for invalid_service in ("0", "2147483648", "PrivateProbe"):
            response = api_client.get(
                f"/api/v1/clients/{active_client}/visits",
                params={"service_id": invalid_service},
            )
            assert response.status_code == 422
            assert response.json() == {"detail": "Invalid input"}


def test_service_filter_is_applied_before_pagination(api_client, as_user, visit_db, user_ids):
    worker = user_ids["worker"]
    organization_id = user_ids.organization_id
    client_id = insert_client(visit_db, worker)
    selected_service = insert_service(visit_db, worker)
    other_service = insert_service(visit_db, worker)
    selected_ids = []
    for day in (10, 12, 14):
        visit_id = add_visit(
            visit_db, organization_id, worker, client_id, selected_service,
            planned_date=date(2026, 12, day),
        )
        selected_ids.append(visit_id)
    add_visit(
        visit_db, organization_id, worker, client_id, other_service,
        planned_date=date(2026, 12, 11),
    )

    with as_user(worker):
        first_page = search(api_client, service_id=selected_service, limit=2, **DECEMBER)
        second_page = search(api_client, service_id=selected_service, limit=2, offset=2,
                             **DECEMBER)
        assert visit_ids(first_page) == selected_ids[2:0:-1]
        assert visit_ids(second_page) == selected_ids[:1]
        assert search(api_client, service_id=selected_service, limit=2, offset=3,
                      **DECEMBER) == []


def test_date_filters_use_local_time_and_week_overlap(api_client, as_user, visit_db, user_ids):
    worker = user_ids["worker"]
    common = (visit_db, user_ids.organization_id, worker,
              insert_client(visit_db, worker), insert_service(visit_db, worker))
    week = add_visit(*common, planned_week=date(2026, 12, 7))
    planned = add_visit(*common, planned_at=datetime(2026, 12, 12, 22, 30))
    actual = add_visit(*common, status="completed", started_at=datetime(2026, 12, 12, 22, 5))
    add_visit(*common, status="completed", planned_week=date(2026, 12, 7))
    add_visit(*common, planned_date=date(2026, 12, 12))
    add_visit(*common)

    with as_user(worker):
        rows = search(api_client, start_date="2026-12-13", end_date="2026-12-13")
        assert search(api_client, start_date="2026-12-14", end_date="2026-12-14") == []

    assert set(visit_ids(rows)) == {week, planned, actual}
    for row in rows:
        if row["id"] == week:
            assert row["planned_week"] == "2026-12-07"
            assert row["visit_date"] is None
        else:
            assert row["visit_date"] == "2026-12-13"


def test_default_and_single_bound_date_windows(api_client, as_user, visit_db, user_ids, monkeypatch):
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            # At this UTC instant it is already February in Helsinki.
            instant = datetime(2024, 1, 31, 22, 30, tzinfo=timezone.utc)
            if tz is None:
                return instant.replace(tzinfo=None)
            return instant.astimezone(tz)

    monkeypatch.setattr("carelog.services.visits.datetime", FixedClock)
    first = date(2024, 2, 1)
    last = date(2024, 2, 29)
    worker = user_ids["worker"]
    common = (visit_db, user_ids.organization_id, worker,
              insert_client(visit_db, worker), insert_service(visit_db, worker))
    first_id = add_visit(*common, planned_date=first)
    last_id = add_visit(*common, planned_date=last)
    add_visit(*common, planned_date=first - timedelta(days=1))
    add_visit(*common, planned_date=last + timedelta(days=1))

    with as_user(worker):
        assert visit_ids(search(api_client)) == [last_id, first_id]

        # A one-sided search includes its anchor and day 30 on the other side.
        anchor = date(2040, 4, 1)
        day_30 = anchor + timedelta(days=30)
        anchor_id = add_visit(*common, planned_date=anchor)
        boundary_id = add_visit(*common, planned_date=day_30)
        add_visit(*common, planned_date=anchor - timedelta(days=1))
        add_visit(*common, planned_date=day_30 + timedelta(days=1))
        assert visit_ids(search(api_client, start_date=anchor.isoformat())) == [boundary_id, anchor_id]
        assert visit_ids(search(api_client, end_date=day_30.isoformat())) == [boundary_id, anchor_id]


def test_search_pagination_has_a_stable_tie_breaker(api_client, as_user, visit_db, user_ids):
    worker = user_ids["worker"]
    common = (visit_db, user_ids.organization_id, worker,
              insert_client(visit_db, worker), insert_service(visit_db, worker))
    older = add_visit(*common, planned_date=date(2026, 12, 1))
    middle = add_visit(*common, planned_date=date(2026, 12, 2))
    newer = add_visit(*common, planned_date=date(2026, 12, 2))

    with as_user(worker):
        assert visit_ids(search(api_client, **DECEMBER)) == [newer, middle, older]
        assert visit_ids(search(api_client, sort="oldest", **DECEMBER)) == [older, middle, newer]
        first_page = search(api_client, sort="newest", limit=2, **DECEMBER)
        second_page = search(api_client, limit=2, offset=2, **DECEMBER)
        assert visit_ids(first_page) == [newer, middle]
        assert visit_ids(second_page) == [older]
        assert search(api_client, limit=2, offset=3, **DECEMBER) == []


def test_organization_and_worker_visibility(api_client, as_user, visit_db, user_ids):
    first_org = user_ids.organization_id
    other_org = insert_organization(visit_db, "Other search organization")
    worker = user_ids["worker"]
    admin = user_ids["admin"]
    insert_membership(visit_db, other_org, worker)
    local_client = insert_client(visit_db, worker, first_org)
    local_service = insert_service(visit_db, worker, first_org)
    foreign_client = insert_client(visit_db, worker, other_org)
    foreign_service = insert_service(visit_db, worker, other_org)
    own = add_visit(visit_db, first_org, worker, local_client, local_service,
                    planned_date=date(2026, 12, 1))
    coworker = add_visit(visit_db, first_org, user_ids["other_worker"], local_client, local_service,
                         planned_date=date(2026, 12, 2))
    foreign = add_visit(visit_db, other_org, worker, foreign_client, foreign_service,
                        planned_date=date(2026, 12, 3))

    with as_user(worker, other_org):
        assert visit_ids(search(api_client, **DECEMBER)) == [foreign]
    with as_user(worker, first_org):
        assert visit_ids(search(api_client, **DECEMBER)) == [own]
        assert visit_ids(search(api_client, client_id=local_client, **DECEMBER)) == [own]
        assert visit_ids(search(api_client, service_id=local_service, **DECEMBER)) == [own]
        response = api_client.get(
            f"/api/v1/clients/{local_client}/visits", params={"service_id": local_service}
        )
        assert response.status_code == 200
        assert visit_ids(response.json()) == [own]
    with as_user(admin, first_org):
        assert visit_ids(search(api_client, **DECEMBER)) == [coworker, own]
        assert visit_ids(search(api_client, service_id=local_service, **DECEMBER)) == [coworker, own]
        assert search(api_client, service_id=foreign_service, **DECEMBER) == []
        response = api_client.get(
            f"/api/v1/clients/{local_client}/visits", params={"service_id": local_service}
        )
        assert response.status_code == 200
        assert visit_ids(response.json()) == [coworker, own]
        response = api_client.get(
            f"/api/v1/clients/{local_client}/visits", params={"service_id": foreign_service}
        )
        assert response.status_code == 200
        assert response.json() == []
        missing = max(local_client, foreign_client) + 1
        assert search(api_client, client_id=foreign_client, **DECEMBER) == []
        assert search(api_client, client_id=missing, **DECEMBER) == []
    with as_user(admin, other_org):
        response = api_client.get(SEARCH_URL, params=DECEMBER)
    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}


def test_inactive_member_cannot_search(api_client, as_user, visit_db, user_ids):
    worker = user_ids["worker"]
    visit_db.execute(
        "UPDATE organization_memberships SET is_active = FALSE WHERE user_id = %s AND organization_id = %s",
        (worker, user_ids.organization_id),
    )
    with as_user(worker):
        response = api_client.get(SEARCH_URL)
    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}


def test_search_requires_authentication(api_client):
    response = api_client.get(SEARCH_URL, headers={"x-organization-id": "1"})
    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication required"}


@pytest.mark.parametrize("params", [
    {"client_id": "0"}, {"client_id": "2147483648"},
    {"service_id": "0"}, {"service_id": "2147483648"},
    {"service_id": "PrivateProbe"},
    {"status": "PrivateProbe"}, {"start_date": "PrivateProbe"},
    {"start_date": "2026-12-02", "end_date": "2026-12-01"},
    {"start_date": "2024-01-01", "end_date": "2025-01-01"},
    {"limit": 0}, {"limit": 101}, {"offset": -1}, {"offset": 10001},
    {"sort": "PrivateProbe"}, {"user_id": 1}, {"role": "admin"}, {"organization_id": 1},
])
def test_invalid_search_is_rejected_without_echo(api_client, as_user, params, caplog):
    with as_user(1):
        response = api_client.get(SEARCH_URL, params=params)
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid input"}
    assert "PrivateProbe" not in caplog.text


def test_maximum_interval_and_default_page_size(api_client, as_user, visit_db, user_ids):
    worker = user_ids["worker"]
    common = (visit_db, user_ids.organization_id, worker,
              insert_client(visit_db, worker), insert_service(visit_db, worker))
    window = {"start_date": "2024-01-01", "end_date": "2024-12-31"}
    expected = []
    for _ in range(50):
        expected.append(add_visit(*common, planned_date=date(2024, 1, 1)))
    expected.append(add_visit(*common, planned_date=date(2024, 12, 31)))
    expected.reverse()

    with as_user(worker):
        assert visit_ids(search(api_client, **window)) == expected[:50]
        assert visit_ids(search(api_client, limit=100, **window)) == expected
        assert visit_ids(search(api_client, offset=50, **window)) == expected[50:]


def test_summer_time_and_dst_transition_days(api_client, as_user, visit_db, user_ids):
    # Naive values are UTC. Helsinki is UTC+3 in summer and UTC+2 in winter;
    # the clocks change on 2026-03-29 and 2026-10-25.
    worker = user_ids["worker"]
    common = (visit_db, user_ids.organization_id, worker,
              insert_client(visit_db, worker), insert_service(visit_db, worker))
    july_first = add_visit(*common, planned_at=datetime(2026, 6, 30, 21, 30))
    june_last = add_visit(*common, status="completed", started_at=datetime(2026, 6, 30, 20, 59))
    march_start = add_visit(*common, planned_at=datetime(2026, 3, 28, 22, 30))
    march_next = add_visit(*common, planned_at=datetime(2026, 3, 29, 21, 30))
    october_start = add_visit(*common, planned_at=datetime(2026, 10, 24, 21, 30))
    october_late = add_visit(*common, planned_at=datetime(2026, 10, 25, 21, 30))
    october_next = add_visit(*common, planned_at=datetime(2026, 10, 25, 22, 30))

    def day(value):
        return set(visit_ids(search(api_client, start_date=value, end_date=value)))

    with as_user(worker):
        assert day("2026-06-30") == {june_last}
        assert day("2026-07-01") == {july_first}
        assert day("2026-03-29") == {march_start}
        assert day("2026-03-30") == {march_next}
        assert day("2026-10-25") == {october_start, october_late}
        assert day("2026-10-26") == {october_next}


def test_visits_without_a_time_come_last_in_both_orders(api_client, as_user, visit_db, user_ids):
    worker = user_ids["worker"]
    common = (visit_db, user_ids.organization_id, worker,
              insert_client(visit_db, worker), insert_service(visit_db, worker))
    started = add_visit(*common, status="completed", completed_date=date(2026, 12, 5),
                        started_at=datetime(2026, 12, 5, 10))
    planned = add_visit(*common, planned_date=date(2026, 12, 5),
                        planned_at=datetime(2026, 12, 5, 8))
    untimed = add_visit(*common, planned_date=date(2026, 12, 5))

    with as_user(worker):
        assert visit_ids(search(api_client, **DECEMBER)) == [started, planned, untimed]
        assert visit_ids(search(api_client, sort="oldest", **DECEMBER)) == [planned, started, untimed]
        walked = []
        for offset in range(4):
            walked.extend(visit_ids(search(api_client, limit=1, offset=offset, **DECEMBER)))
        assert walked == [started, planned, untimed]


def test_week_only_plan_boundaries_and_position(api_client, as_user, visit_db, user_ids):
    worker = user_ids["worker"]
    common = (visit_db, user_ids.organization_id, worker,
              insert_client(visit_db, worker), insert_service(visit_db, worker))
    week = add_visit(*common, planned_week=date(2026, 12, 7))
    cancelled_week = add_visit(*common, status="cancelled", planned_week=date(2026, 12, 7))
    after = add_visit(*common, planned_date=date(2026, 12, 8))
    before = add_visit(*common, planned_date=date(2026, 12, 6))

    with as_user(worker):
        monday = search(api_client, start_date="2026-12-01", end_date="2026-12-07")
        assert set(visit_ids(monday)) == {week, cancelled_week, before}
        sunday_before = search(api_client, start_date="2026-12-01", end_date="2026-12-06")
        assert visit_ids(sunday_before) == [before]
        assert visit_ids(search(api_client, **DECEMBER)) == [after, cancelled_week, week, before]


def test_empty_results_and_largest_offset(api_client, as_user, visit_db, user_ids):
    first_org = user_ids.organization_id
    other_org = insert_organization(visit_db, "Other empty organization")
    worker = user_ids["worker"]
    foreign_client = insert_client(visit_db, worker, other_org)
    foreign_service = insert_service(visit_db, worker, other_org)
    insert_membership(visit_db, other_org, worker)
    add_visit(visit_db, other_org, worker, foreign_client, foreign_service,
              planned_date=date(2026, 12, 3))

    with as_user(user_ids["admin"], first_org):
        assert search(api_client, **DECEMBER) == []
        assert search(api_client, offset=10000, **DECEMBER) == []
    with as_user(worker, first_org):
        assert search(api_client, client_id=foreign_client, **DECEMBER) == []


@pytest.mark.parametrize("params", [
    {"limit": "many"}, {"offset": "PrivateProbe"}, {"end_date": "PrivateProbe"},
    {"end_date": "2026-02-30"},
])
def test_non_numeric_and_invalid_values_are_rejected(api_client, as_user, params, caplog):
    with as_user(1):
        response = api_client.get(SEARCH_URL, params=params)
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid input"}
    assert "PrivateProbe" not in caplog.text
