from datetime import date, datetime, timezone

import pytest

from carelog.reporting.ai_gateway import PrivacyGateway, ReportingGatewaySource
from carelog.reporting.engine import ReportEngine
from carelog.reporting.models import ReportPeriod, ReportRequest
from carelog.services import reporting_source
from tests.api.test_reports_api import insert_named_service, insert_report_visit
from tests.reporting.test_privacy_gateway_rep06 import Audit, Guard, METRIC, policy


@pytest.fixture
def report_database(migrated_cursor, connect_to_test_postgres, monkeypatch):
    database = migrated_cursor.connection.info.dbname

    def connect():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr(reporting_source, "get_postgres_connection", connect)
    return migrated_cursor


def authorize(context, actor_id):
    return context == actor_id


def verify_origin(context, request, item):
    return context == request.actor_user_id and item.actor_user_id == request.actor_user_id


def clock():
    return datetime(2026, 4, 2, tzinfo=timezone.utc)


class ObservedSource:
    def __init__(self, source):
        self.source = source
        self.counts = []

    def load(self, request):
        result = self.source.load(request)
        self.counts.append((request.actor_user_id, result.report.completed_visit_count))
        return result


def test_postgres_gateway_preserves_ownership_and_blocks_unproven_coverage(report_database, user_ids):
    worker = user_ids["worker"]
    other = user_ids["other_worker"]
    admin = user_ids["admin"]
    service = insert_named_service(report_database, "Gateway synthetic service", worker)
    insert_report_visit(report_database, worker, service, "completed", completed_date=date(2026, 3, 5))
    insert_report_visit(report_database, other, service, "completed", completed_date=date(2026, 3, 6))
    period = ReportPeriod(date(2026, 3, 1), date(2026, 3, 31), False, "month")
    engines = {}
    for role in ("worker", "other_worker", "admin"):
        engines[user_ids[role]] = ReportEngine(
            reporting_source.PostgresReportDataSource(user_ids.access(role))
        )

    class ActorSource:
        def generate(self, request):
            return engines[request.actor_user_id].generate(request)

    source = ObservedSource(ReportingGatewaySource(ActorSource()))
    gateway = PrivacyGateway(source, policy(), authorize, Guard(), Audit(), b"a" * 32,
                             verify_origin, clock)
    for actor in (worker, other, admin):
        decision = gateway.prepare(actor, ReportRequest(actor, period), "business_summary", (METRIC,))
        assert decision.decision == "blocked"
        assert decision.payload is None
        assert decision.reason_codes == ("insufficient_coverage",)
    assert source.counts == [(worker, 1), (other, 1), (admin, 2)]
    decision = gateway.prepare(worker, ReportRequest(other, period), "business_summary", (METRIC,))
    assert decision.decision == "blocked"
    assert decision.reason_codes == ("unauthorized",)
    assert len(source.counts) == 3
