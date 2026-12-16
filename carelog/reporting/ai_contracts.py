"""Strict transport objects for future, explicitly authorized AI processing."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True)
class SafeMetric:
    metric_id: str
    value: Decimal
    unit: str


@dataclass(frozen=True)
class SafeComparison:
    metric_id: str
    percentage_change: Decimal


@dataclass(frozen=True)
class SafeReportPayload:
    period_kind: str
    period_length: str
    metrics: tuple[SafeMetric, ...]
    quality: str
    comparisons: tuple[SafeComparison, ...] = ()


@dataclass(frozen=True)
class DisclosureDecision:
    decision: str
    reason_codes: tuple[str, ...]
    policy_version: str
    removed_count: int
    payload: SafeReportPayload | None = None
    approval: str | None = None


@dataclass(frozen=True)
class AuditEvent:
    decision: str
    purpose: str
    policy_version: str
    reason_code: str
    accepted_count: int
    removed_count: int


@dataclass(frozen=True)
class AIAnalysisRequest:
    purpose: str
    payload: SafeReportPayload
    approval: str


@dataclass(frozen=True)
class AIInterpretation:
    metric_id: str
    interpretation: str


@dataclass(frozen=True)
class AIAnalysisResponse:
    interpretations: tuple[AIInterpretation, ...]


class AIProvider(Protocol):
    def analyze(self, request: AIAnalysisRequest) -> AIAnalysisResponse:
        ...


class DisclosureAudit(Protocol):
    def record(self, event: AuditEvent) -> None:
        ...


class DisclosureGuard(Protocol):
    # Production implementations need durable cross-request disclosure history.
    def allow(self, context, request, metric_ids: tuple[str, ...]) -> bool:
        ...


def validate_ai_response(response, request):
    if type(response) is not AIAnalysisResponse or type(request) is not AIAnalysisRequest:
        raise ValueError("Invalid AI response")
    if type(response.interpretations) is not tuple or len(response.interpretations) > 10:
        raise ValueError("Invalid AI response")
    allowed_metrics = set()
    for metric in request.payload.metrics:
        if type(metric) is not SafeMetric:
            raise ValueError("Invalid AI request")
        allowed_metrics.add(metric.metric_id)
    seen = set()
    for item in response.interpretations:
        if (type(item) is not AIInterpretation or type(item.metric_id) is not str
                or item.metric_id not in allowed_metrics or item.metric_id in seen
                or type(item.interpretation) is not str
                or item.interpretation not in ("notable", "uncertain", "no_interpretation")):
            raise ValueError("Invalid AI response")
        seen.add(item.metric_id)
    return response


class FakeAIProvider:
    """Test adapter: no networking, tools, free text, or side effects."""

    def __init__(self, gateway, provider_allowed, context, actor_user_id, timeout_seconds=5):
        from carelog.reporting.ai_gateway import PrivacyGateway

        if (type(gateway) is not PrivacyGateway or not callable(provider_allowed)
                or type(actor_user_id) is not int or actor_user_id <= 0):
            raise ValueError("Invalid provider configuration")
        if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 30:
            raise ValueError("Invalid timeout")
        self._gateway = gateway
        self._provider_allowed = provider_allowed
        self._context = context
        self._actor_user_id = actor_user_id

    def analyze(self, request):
        if type(request) is not AIAnalysisRequest:
            raise ValueError("Invalid AI request")
        try:
            allowed = self._provider_allowed("fake")
        except Exception:
            raise ValueError("Provider unavailable") from None
        # The provider request carries only minimized data; authorization context
        # and actor must come from trusted server wiring, not from that request.
        if allowed is not True or not self._gateway.verify(
                request.purpose, request.payload, request.approval, self._context, self._actor_user_id):
            raise ValueError("AI request not authorized")
        return validate_ai_response(AIAnalysisResponse(()), request)
