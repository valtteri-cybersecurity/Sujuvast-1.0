from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, PlainSerializer


def format_decimal(value: Decimal) -> str:

    # A decimal number as plain text: never an exponent and never a float.
    # Nothing is rounded.

    return format(value, "f")


PlainDecimal = Annotated[Decimal, PlainSerializer(format_decimal, return_type=str)]

PeriodKind = Literal["day", "week", "month", "quarter", "year", "custom"]

# The metrics of the reporting engine (METRIC_REGISTRY)
MetricId = Literal[
    "completed_visit_count",
    "planned_visit_count",
    "cancelled_visit_count",
    "unique_client_count",
    "completed_minutes",
    "planned_minutes",
    "distance_km",
    "service_value",
    "company_expenses",
    "customer_expenses",
    "total_expenses",
    "expense_count",
    "average_visit_minutes",
    "average_visit_value",
    "value_per_visit_hour",
    "distance_per_visit",
    "visit_completion_rate",
    "visit_cancellation_rate",
]

# The service accepts each comparison only for its own period.
ComparisonType = Literal[
    "previous",
    "same_weekday_previous_week",
    "previous_7_days",
    "previous_4_weeks",
    "previous_12_weeks",
    "previous_month_daily_weekly",
    "previous_3_months",
    "previous_6_months",
    "same_month_previous_year",
]


class ReportSummaryQuery(BaseModel):
    # The actor and the organization come from the authentication. Any
    # other query parameter is refused.
    model_config = ConfigDict(extra="forbid")

    period: PeriodKind
    anchor: date | None = None
    start_date: date | None = None
    end_date: date | None = None


class ReportComparisonQuery(ReportSummaryQuery):
    metric: MetricId
    comparison: ComparisonType


class ReportExportQuery(ReportSummaryQuery):
    # A comparison is optional, but its two parameters are required together.
    metric: MetricId | None = None
    comparison: ComparisonType | None = None


class ReportPeriodResponse(BaseModel):
    # Both days are included, in Finnish local time. A period that has not
    # ended is incomplete, and one that has not started is future.
    kind: PeriodKind
    start_date: date
    end_date: date
    status: Literal["completed", "incomplete", "future"]


class ReportTotals(BaseModel):
    # The same totals as in the single reports. Minutes, kilometres and
    # service value are summed only from known values. The visits without
    # one are counted separately.
    completed_visit_count: int
    completed_minutes: int
    completed_visits_without_duration: int
    planned_visit_count: int
    planned_minutes: int
    planned_visits_without_duration: int
    cancelled_visit_count: int
    partial_week_planned_visit_count: int
    partial_week_cancelled_visit_count: int
    completed_visits_without_distance: int
    completed_visits_without_value: int
    distance_km: PlainDecimal
    service_value: PlainDecimal
    expense_count: int
    total_amount: PlainDecimal


class ReportMetric(BaseModel):
    # value is null when the metric cannot be calculated. The record counts
    # and coverage_percent tell how much of the data had a known value.
    # coverage_percent is null when the period has no records.
    value: PlainDecimal | None
    unit: str
    quality_status: Literal["complete", "partial", "unavailable", "no_data"]
    total_record_count: int
    valid_record_count: int
    missing_record_count: int
    coverage_percent: PlainDecimal | None


class ReportMetrics(BaseModel):
    completed_visit_count: ReportMetric
    planned_visit_count: ReportMetric
    cancelled_visit_count: ReportMetric
    unique_client_count: ReportMetric
    completed_minutes: ReportMetric
    planned_minutes: ReportMetric
    distance_km: ReportMetric
    service_value: ReportMetric
    company_expenses: ReportMetric
    customer_expenses: ReportMetric
    total_expenses: ReportMetric
    expense_count: ReportMetric
    average_visit_minutes: ReportMetric
    average_visit_value: ReportMetric
    value_per_visit_hour: ReportMetric
    distance_per_visit: ReportMetric
    visit_completion_rate: ReportMetric
    visit_cancellation_rate: ReportMetric


class ReportSummary(BaseModel):
    # coverage_known is true only when the whole period is known to be
    # covered by the stored data.
    period: ReportPeriodResponse
    coverage_known: bool
    totals: ReportTotals
    metrics: ReportMetrics


class ReportComparison(BaseModel):
    # The values are null unless status is "complete". comparison_periods
    # are listed from the newest to the oldest. truncated tells that an
    # unfinished period was compared only up to today.
    metric: MetricId
    unit: str
    comparison: ComparisonType
    activity: Literal["actual", "planned"]
    status: Literal[
        "complete",
        "insufficient_history",
        "incompatible_metrics",
        "incomplete_data",
        "unavailable",
    ]
    current_period: ReportPeriodResponse
    comparison_periods: list[ReportPeriodResponse]
    current_value: PlainDecimal | None
    baseline_value: PlainDecimal | None
    absolute_change: PlainDecimal | None
    percentage_change: PlainDecimal | None
    percentage_point_change: PlainDecimal | None
    sample_count: int
    truncated: bool
    normalization: Literal["previous_month_daily_to_weekly"] | None
