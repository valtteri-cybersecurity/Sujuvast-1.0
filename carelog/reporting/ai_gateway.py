"""Fail-closed preparation of minimized, explicitly approved AI input."""

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN
from hashlib import sha256
import hmac
import json

from carelog.reporting.ai_contracts import AuditEvent, DisclosureDecision, SafeComparison, SafeMetric, SafeReportPayload
from carelog.reporting.comparisons import ComparisonObservation, compare_observations
from carelog.reporting.disclosure_policy import DisclosurePolicy, PURPOSES
from carelog.reporting.metrics import METRIC_REGISTRY
from carelog.reporting.models import ReportRequest, ReportResult
from carelog.reporting.periods import make_period
from carelog.reporting.privacy import classify_metric


ELIGIBLE_METRICS = ("completed_visit_count", "completed_minutes", "distance_km", "service_value",
                    "company_expenses", "total_expenses")
MAX_VALUE = Decimal("1000000000000")


class GatewayError(Exception):
    pass


@dataclass(frozen=True)
class MetricGroupEvidence:
    # Trusted source attests that both counts cover this metric's contributing
    # records in the same authorized snapshot, rather than all report records.
    metric_id: str
    distinct_clients: int | None
    distinct_workers: int | None
    coverage_verified: bool
    rare: bool


@dataclass(frozen=True)
class AuthorizedHistory:
    # Trusted source and origin verifier attest the same actor and snapshot.
    report: ReportResult
    groups: tuple[MetricGroupEvidence, ...] = ()


@dataclass(frozen=True)
class AuthorizedReport:
    actor_user_id: int
    report: ReportResult
    groups: tuple[MetricGroupEvidence, ...] = ()
    history: tuple[AuthorizedHistory, ...] = ()


class ReportingGatewaySource:
    """Trusted adapter; current PostgreSQL reports have no releasable group proof."""

    def __init__(self, engine):
        self._engine = engine

    def load(self, request):
        return AuthorizedReport(request.actor_user_id, self._engine.generate(request))


class DenyDisclosureGuard:
    def allow(self, context, request, metric_ids):
        return False


def _utc_now():
    return datetime.now(timezone.utc)


def _period_length(days):
    if days < 14:
        return "7_13"
    if days < 28:
        return "14_27"
    if days <= 31:
        return "28_31"
    if days <= 92:
        return "32_92"
    return "93_366"


def _payload_bytes(payload, purpose, policy):
    metrics = []
    for metric in payload.metrics:
        metrics.append({"metric_id": metric.metric_id, "value": str(metric.value), "unit": metric.unit})
    comparisons = []
    for comparison in payload.comparisons:
        comparisons.append({"metric_id": comparison.metric_id,
                            "percentage_change": str(comparison.percentage_change)})
    data = {"purpose": purpose, "policy_version": policy.version,
            "allowed_purposes": policy.allowed_purposes, "allowed_metrics": policy.allowed_metrics,
            "allowed_classifications": policy.allowed_classifications,
            "minimum_group_size": policy.minimum_group_size, "minimum_period_days": policy.minimum_period_days,
            "temporal_precision": policy.temporal_precision, "max_metrics": policy.max_metrics,
            "max_comparisons": policy.max_comparisons, "max_history": policy.max_history,
            "max_payload_bytes": policy.max_payload_bytes, "decimal_places": policy.decimal_places,
            "external_enabled": policy.external_enabled,
            "period_kind": payload.period_kind, "period_length": payload.period_length,
            "quality": payload.quality, "metrics": metrics, "comparisons": comparisons}
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _approval_bytes(payload, purpose, policy, actor_user_id):
    return _payload_bytes(payload, purpose, policy) + b"|actor:" + str(actor_user_id).encode("ascii")


def validate_payload(payload, purpose, policy):
    if type(policy) is not DisclosurePolicy:
        raise ValueError("Invalid disclosure policy")
    policy.__post_init__()
    if not policy.external_enabled or type(purpose) is not str or purpose not in policy.allowed_purposes:
        raise ValueError("Disclosure is not authorized")
    if (type(payload) is not SafeReportPayload or type(payload.period_kind) is not str
            or payload.period_kind not in ("week", "month", "quarter", "year", "custom", "rolling_7", "rolling_30", "rolling_90")):
        raise ValueError("Invalid safe payload")
    if type(payload.period_length) is not str or payload.period_length not in ("7_13", "14_27", "28_31", "32_92", "93_366"):
        raise ValueError("Invalid safe payload")
    expected_lengths = {"week": "7_13", "month": "28_31", "quarter": "32_92",
                        "year": "93_366", "rolling_7": "7_13", "rolling_30": "28_31",
                        "rolling_90": "32_92"}
    if payload.period_kind in expected_lengths and payload.period_length != expected_lengths[payload.period_kind]:
        raise ValueError("Invalid safe payload")
    minimum_days = {"7_13": 7, "14_27": 14, "28_31": 28, "32_92": 32, "93_366": 93}
    if minimum_days[payload.period_length] < policy.minimum_period_days:
        raise ValueError("Invalid safe payload")
    if type(payload.quality) is not str or payload.quality != "complete" or type(payload.metrics) is not tuple:
        raise ValueError("Invalid safe payload")
    if not 1 <= len(payload.metrics) <= policy.max_metrics:
        raise ValueError("Invalid safe payload")
    seen = set()
    for metric in payload.metrics:
        if type(metric) is not SafeMetric or type(metric.metric_id) is not str:
            raise ValueError("Invalid safe metric")
        if (metric.metric_id in seen or metric.metric_id not in ELIGIBLE_METRICS
                or metric.metric_id not in policy.allowed_metrics
                or classify_metric(metric.metric_id) not in policy.allowed_classifications):
            raise ValueError("Invalid safe metric")
        seen.add(metric.metric_id)
        if type(metric.unit) is not str or metric.unit != METRIC_REGISTRY[metric.metric_id].unit:
            raise ValueError("Invalid safe metric")
        if type(metric.value) is not Decimal or not metric.value.is_finite() or not 0 <= metric.value <= MAX_VALUE:
            raise ValueError("Invalid safe metric")
        if metric.value.as_tuple().exponent != -policy.decimal_places:
            raise ValueError("Invalid safe metric precision")
    if type(payload.comparisons) is not tuple or len(payload.comparisons) > policy.max_comparisons:
        raise ValueError("Invalid safe comparison")
    for comparison in payload.comparisons:
        if (type(comparison) is not SafeComparison or type(comparison.metric_id) is not str
                or comparison.metric_id not in seen or type(comparison.percentage_change) is not Decimal
                or not comparison.percentage_change.is_finite()
                or abs(comparison.percentage_change) > Decimal("1000000")
                or comparison.percentage_change.as_tuple().exponent != -policy.decimal_places):
            raise ValueError("Invalid safe comparison")
    if len(_payload_bytes(payload, purpose, policy)) > policy.max_payload_bytes:
        raise ValueError("Safe payload exceeds limit")


class PrivacyGateway:
    # Dependencies are installed by trusted server wiring, never by a request.
    def __init__(self, source, policy, authorize, guard, audit, approval_secret, origin_verifier, clock=None):
        if type(policy) is not DisclosurePolicy or not callable(authorize):
            raise ValueError("Invalid gateway configuration")
        policy.__post_init__()
        if type(approval_secret) is not bytes or not 32 <= len(approval_secret) <= 1024:
            raise ValueError("Invalid approval key")
        if not callable(origin_verifier):
            raise ValueError("An origin verifier is required")
        if not callable(getattr(source, "load", None)) or not callable(getattr(guard, "allow", None)):
            raise ValueError("Invalid gateway configuration")
        if not callable(getattr(audit, "record", None)):
            raise ValueError("Invalid gateway configuration")
        self._source = source
        self._policy = policy
        self._authorize = authorize
        self._guard = guard
        self._audit = audit
        self._secret = approval_secret
        self._origin_verifier = origin_verifier
        if clock is None:
            clock = _utc_now
        if not callable(clock):
            raise ValueError("Invalid gateway clock")
        self._clock = clock

    def _record(self, decision, purpose, reason, accepted, removed):
        safe_purpose = "invalid"
        if type(purpose) is str and purpose in PURPOSES:
            safe_purpose = purpose
        event = AuditEvent(decision, safe_purpose, self._policy.version, reason, accepted, removed)
        try:
            self._audit.record(event)
        except Exception:
            raise GatewayError("Disclosure audit unavailable") from None

    def _block(self, purpose, reason, removed=0):
        self._record("blocked", purpose, reason, 0, removed)
        return DisclosureDecision("blocked", (reason,), self._policy.version, removed)

    def prepare(self, context, request, purpose, metric_ids, include_comparison=False):
        if not self._policy.external_enabled:
            return self._block(purpose, "external_disabled")
        if type(purpose) is not str or purpose not in self._policy.allowed_purposes:
            return self._block(purpose, "purpose_denied")
        if type(request) is not ReportRequest or type(request.actor_user_id) is not int or request.actor_user_id <= 0:
            return self._block(purpose, "invalid_request")
        try:
            now = self._clock()
            period = request.period
            anchor = period.start_date
            if period.kind in ("rolling_7", "rolling_30", "rolling_90"):
                anchor = period.end_date
            canonical = make_period(period.kind, now, anchor=anchor,
                                    start_date=period.start_date, end_date=period.end_date)
            if canonical != period:
                return self._block(purpose, "invalid_request")
        except GatewayError:
            raise
        except Exception:
            return self._block(purpose, "invalid_request")
        if type(metric_ids) is not tuple or not metric_ids or len(metric_ids) > len(METRIC_REGISTRY):
            return self._block(purpose, "invalid_selection")
        if type(include_comparison) is not bool:
            return self._block(purpose, "invalid_selection")
        seen = set()
        for metric_id in metric_ids:
            if type(metric_id) is not str or metric_id not in METRIC_REGISTRY or metric_id in seen:
                return self._block(purpose, "invalid_selection")
            seen.add(metric_id)
        try:
            if self._authorize(context, request.actor_user_id) is not True:
                return self._block(purpose, "unauthorized")
            source = self._source.load(request)
        except GatewayError:
            raise
        except Exception:
            return self._block(purpose, "source_unavailable")
        if (type(source) is not AuthorizedReport or source.actor_user_id != request.actor_user_id
                or type(source.report) is not ReportResult or source.report.period != request.period
                or type(source.groups) is not tuple or len(source.groups) > len(METRIC_REGISTRY)
                or type(source.history) is not tuple or len(source.history) > 30):
            return self._block(purpose, "unverified_origin")
        try:
            if self._origin_verifier(context, request, source) is not True:
                return self._block(purpose, "unverified_origin")
        except GatewayError:
            raise
        except Exception:
            return self._block(purpose, "unverified_origin")
        report = source.report
        try:
            report.validate()
            days = (report.period.end_date - report.period.start_date).days + 1
        except Exception:
            return self._block(purpose, "invalid_report")
        if (not report.coverage_known or report.metrics is None or report.metric_versions is None
                or report.period.status != "completed" or not self._policy.minimum_period_days <= days <= 366):
            return self._block(purpose, "insufficient_coverage")
        groups = {}
        for evidence in source.groups:
            if (type(evidence) is not MetricGroupEvidence or type(evidence.metric_id) is not str
                    or evidence.metric_id not in METRIC_REGISTRY or evidence.metric_id in groups
                    or type(evidence.coverage_verified) is not bool or type(evidence.rare) is not bool):
                return self._block(purpose, "invalid_group_evidence")
            for count in (evidence.distinct_clients, evidence.distinct_workers):
                if count is not None and (type(count) is not int or count < 0 or count > 1000000000):
                    return self._block(purpose, "invalid_group_evidence")
            groups[evidence.metric_id] = evidence
        accepted = []
        removed = 0
        quantum = Decimal(1).scaleb(-self._policy.decimal_places)
        for metric_id in metric_ids:
            metric = report.metrics[metric_id]
            evidence = groups.get(metric_id)
            if (metric_id not in ELIGIBLE_METRICS or metric_id not in self._policy.allowed_metrics
                    or classify_metric(metric_id) not in self._policy.allowed_classifications
                    or report.metric_versions[metric_id] != METRIC_REGISTRY[metric_id].calculation_version
                    or metric.quality_status != "complete" or metric.value is None
                    or evidence is None or not evidence.coverage_verified or evidence.rare
                    or evidence.distinct_clients is None or evidence.distinct_workers is None
                    or evidence.distinct_clients < self._policy.minimum_group_size
                    or evidence.distinct_workers < self._policy.minimum_group_size
                    or len(accepted) >= self._policy.max_metrics):
                removed += 1
                continue
            if metric_id in ("completed_visit_count", "completed_minutes", "distance_km", "service_value"):
                distinct = report.metrics["unique_client_count"]
                if (distinct.quality_status != "complete" or distinct.value is None
                        or report.metric_versions["unique_client_count"] != METRIC_REGISTRY["unique_client_count"].calculation_version
                        or evidence.distinct_clients > distinct.value
                        or evidence.distinct_workers > report.completed_visit_count):
                    removed += 1
                    continue
            value = Decimal(metric.value)
            if not value.is_finite() or value < 0 or value > MAX_VALUE:
                return self._block(purpose, "invalid_metric", len(metric_ids))
            try:
                value = value.quantize(quantum, rounding=ROUND_HALF_EVEN)
            except InvalidOperation:
                return self._block(purpose, "invalid_metric", len(metric_ids))
            accepted.append(SafeMetric(metric_id, value, metric.unit))
        if not accepted:
            return self._block(purpose, "no_disclosable_metrics", removed)
        try:
            if self._guard.allow(context, request, tuple(metric_ids)) is not True:
                return self._block(purpose, "disclosure_guard_denied", len(metric_ids))
        except GatewayError:
            raise
        except Exception:
            return self._block(purpose, "disclosure_guard_unavailable", len(metric_ids))
        comparisons = ()
        if include_comparison:
            try:
                comparison = self._prepare_comparison(context, request, source, accepted[0].metric_id, now, quantum)
            except GatewayError:
                return self._block(purpose, "history_guard_unavailable", len(metric_ids) + 1)
            if comparison is None:
                removed += 1
            else:
                comparisons = (comparison,)
        payload = SafeReportPayload(report.period.kind, _period_length(days), tuple(accepted), "complete", comparisons)
        try:
            validate_payload(payload, purpose, self._policy)
        except Exception:
            return self._block(purpose, "payload_rejected", len(metric_ids))
        decision = "allowed"
        reason = "approved"
        if removed:
            decision = "partially_allowed"
            reason = "minimized"
        self._record(decision, purpose, reason, len(accepted) + len(comparisons), removed)
        approval = hmac.new(self._secret, _approval_bytes(payload, purpose, self._policy,
                            request.actor_user_id), sha256).hexdigest()
        return DisclosureDecision(decision, (reason,), self._policy.version, removed, payload, approval)

    def _prepare_comparison(self, context, request, source, metric_id, now, quantum):
        if self._policy.max_comparisons < 1 or not 1 <= len(source.history) <= self._policy.max_history:
            return None
        if not callable(getattr(self._guard, "allow_history", None)):
            return None
        previous = source.history[-1]
        if type(previous) is not AuthorizedHistory or type(previous.report) is not ReportResult:
            return None
        if type(previous.groups) is not tuple or len(previous.groups) > len(METRIC_REGISTRY):
            return None
        old = previous.report
        try:
            old.validate()
            period = old.period
            anchor = period.start_date
            if period.kind in ("rolling_7", "rolling_30", "rolling_90"):
                anchor = period.end_date
            canonical = make_period(period.kind, now, anchor=anchor,
                                    start_date=period.start_date, end_date=period.end_date)
            days = (period.end_date - period.start_date).days + 1
            if (canonical != period or period.status != "completed" or not old.coverage_known
                    or old.metrics is None or old.metric_versions is None
                    or period.kind != request.period.kind
                    or (request.period.start_date - period.end_date).days != 1
                    or not self._policy.minimum_period_days <= days <= 366):
                return None
            if period.kind not in ("month", "quarter", "year"):
                if period.end_date - period.start_date != request.period.end_date - request.period.start_date:
                    return None
            matches = []
            for evidence in previous.groups:
                if type(evidence) is not MetricGroupEvidence:
                    return None
                if evidence.metric_id == metric_id:
                    matches.append(evidence)
            if len(matches) != 1:
                return None
            evidence = matches[0]
            if (type(evidence.coverage_verified) is not bool or not evidence.coverage_verified
                    or type(evidence.rare) is not bool or evidence.rare
                    or type(evidence.distinct_clients) is not int or type(evidence.distinct_workers) is not int
                    or evidence.distinct_clients < self._policy.minimum_group_size
                    or evidence.distinct_workers < self._policy.minimum_group_size
                    or evidence.distinct_clients > 1000000000 or evidence.distinct_workers > 1000000000):
                return None
            if metric_id in ("completed_visit_count", "completed_minutes", "distance_km", "service_value"):
                distinct = old.metrics["unique_client_count"]
                if (distinct.quality_status != "complete" or distinct.value is None
                        or old.metric_versions["unique_client_count"] != METRIC_REGISTRY["unique_client_count"].calculation_version
                        or evidence.distinct_clients > distinct.value
                        or evidence.distinct_workers > old.completed_visit_count):
                    return None
            try:
                history_allowed = self._guard.allow_history(context, request, metric_id, (period,))
            except Exception:
                raise GatewayError("History disclosure guard unavailable") from None
            if history_allowed is not True:
                return None
            current_observation = ComparisonObservation(metric_id, source.report.metric_versions[metric_id],
                                                        source.report.period, source.report.metrics[metric_id], True)
            old_observation = ComparisonObservation(metric_id, old.metric_versions[metric_id], period,
                                                    old.metrics[metric_id], True)
            result = compare_observations(current_observation, (old_observation,), "previous", 1)
            if result.comparison_status != "complete" or result.percentage_change is None:
                return None
            if not result.percentage_change.is_finite() or abs(result.percentage_change) > Decimal("1000000"):
                return None
            change = result.percentage_change.quantize(quantum, rounding=ROUND_HALF_EVEN)
            return SafeComparison(metric_id, change)
        except GatewayError:
            raise
        except Exception:
            return None

    def verify(self, purpose, payload, approval, context, actor_user_id):
        try:
            validate_payload(payload, purpose, self._policy)
            if (type(actor_user_id) is not int or actor_user_id <= 0
                    or self._authorize(context, actor_user_id) is not True):
                return False
            if type(approval) is not str or len(approval) != 64:
                return False
            expected = hmac.new(self._secret, _approval_bytes(payload, purpose, self._policy,
                                actor_user_id), sha256).hexdigest()
            return hmac.compare_digest(expected, approval)
        except Exception:
            return False
