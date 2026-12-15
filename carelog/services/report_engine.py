from datetime import date, datetime, timezone
from decimal import Decimal
from io import BytesIO

from carelog.reporting.engine import ReportEngine
from carelog.reporting.metrics import METRIC_REGISTRY
from carelog.reporting.models import ReportPeriod, ReportRequest, ReportResult
from carelog.reporting.periods import comparison_plan, make_period
from carelog.services.authorization import validate_access
from carelog.services.exceptions import InputValidationError
from carelog.services.reporting_source import PostgresReportDataSource


MAX_EXPORT_BYTES = 4 * 1024 * 1024
EXPORT_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

EXPORT_TOTAL_LABELS = (
    ("completed_visit_count", "Valmistuneet käynnit", "integer"),
    ("completed_minutes", "Toteutunut työaika (min)", "integer"),
    ("planned_visit_count", "Suunnitellut käynnit", "integer"),
    ("planned_minutes", "Suunniteltu työaika (min)", "integer"),
    ("cancelled_visit_count", "Perutut käynnit", "integer"),
    ("distance_km", "Kilometrit", "decimal"),
    ("service_value", "Palvelun arvo", "money"),
    ("expense_count", "Kulujen määrä", "integer"),
    ("total_amount", "Kulut yhteensä", "money"),
)


def _load_xlsxwriter():
    try:
        import xlsxwriter
    except ImportError as error:
        raise RuntimeError("XlsxWriter is required for report export") from error
    return xlsxwriter


class ExportTooLargeError(ValueError):
    pass


class LimitedBytesIO(BytesIO):
    """An in-memory output buffer that refuses to grow past the export cap."""

    def __init__(self, maximum_bytes):
        super().__init__()
        self.maximum_bytes = maximum_bytes
        self.overflowed = False

    def write(self, data):
        if self.overflowed:
            return len(data)
        current_position = self.tell()
        if current_position + len(data) > self.maximum_bytes:
            self.overflowed = True
            raise ExportTooLargeError("Report export is too large")
        return super().write(data)

    def seek(self, offset, whence=0):
        if self.overflowed and self.closed:
            return 0
        return super().seek(offset, whence)

    def tell(self):
        if self.overflowed and self.closed:
            return 0
        return super().tell()

    def flush(self):
        if self.overflowed and self.closed:
            return None
        return super().flush()


def _validate_export_comparison(metric, comparison):
    if (metric is None) != (comparison is None):
        raise InputValidationError("Metric and comparison must be provided together")


def _write_export_value(worksheet, row, column, value, cell_format, kind):
    if value is None:
        worksheet.write_blank(row, column, None, cell_format)
    elif kind == "integer":
        worksheet.write_number(row, column, value, cell_format)
    elif kind in ("decimal", "money"):
        worksheet.write_number(row, column, value, cell_format)
    else:
        raise ValueError("Unknown export value kind")


def build_report_export(summary, comparison=None) -> bytes:
    # Only values already calculated by the reporting engine are exported.
    xlsxwriter = _load_xlsxwriter()
    output = LimitedBytesIO(MAX_EXPORT_BYTES)
    workbook = xlsxwriter.Workbook(
        output,
        {
            "in_memory": True,
            "strings_to_formulas": False,
            "strings_to_urls": False,
        },
    )
    try:
        worksheet = workbook.add_worksheet("Raportti")
        title_format = workbook.add_format({"bold": True, "font_size": 16})
        header_format = workbook.add_format({"bold": True, "bg_color": "#D9EAF7"})
        date_format = workbook.add_format({"num_format": "dd.mm.yyyy"})
        integer_format = workbook.add_format({"num_format": "0"})
        decimal_format = workbook.add_format({"num_format": "0.00"})
        money_format = workbook.add_format({"num_format": '#,##0.00 [$€-fi-FI]'})
        worksheet.hide_gridlines(2)
        worksheet.set_column("A:A", 34)
        worksheet.set_column("B:B", 22)

        worksheet.write(0, 0, "CareLog-raportti", title_format)
        worksheet.write(2, 0, "Raportointijakso", header_format)
        worksheet.write(2, 1, summary["period"]["kind"])
        worksheet.write(3, 0, "Alkupäivä", header_format)
        worksheet.write_datetime(
            3,
            1,
            datetime.combine(summary["period"]["start_date"], datetime.min.time()),
            date_format,
        )
        worksheet.write(4, 0, "Loppupäivä", header_format)
        worksheet.write_datetime(
            4,
            1,
            datetime.combine(summary["period"]["end_date"], datetime.min.time()),
            date_format,
        )
        worksheet.write(5, 0, "Tila", header_format)
        worksheet.write(5, 1, summary["period"]["status"])

        row = 7
        worksheet.write(row, 0, "Yhteenveto", header_format)
        worksheet.write(row, 1, "Arvo", header_format)
        row = row + 1
        for identifier, label, kind in EXPORT_TOTAL_LABELS:
            worksheet.write(row, 0, label)
            value = summary["totals"][identifier]
            cell_format = integer_format
            if kind == "decimal":
                cell_format = decimal_format
            elif kind == "money":
                cell_format = money_format
            _write_export_value(worksheet, row, 1, value, cell_format, kind)
            row = row + 1

        if comparison is not None:
            row = row + 1
            worksheet.write(row, 0, "Vertailu", header_format)
            worksheet.write(row, 1, "Arvo", header_format)
            row = row + 1
            comparison_rows = (
                ("Mittari", comparison["metric"]),
                ("Vertailu", comparison["comparison"]),
                ("Tila", comparison["status"]),
                ("Nykyinen arvo", comparison["current_value"]),
                ("Vertailuarvo", comparison["baseline_value"]),
                ("Muutos", comparison["absolute_change"]),
                ("Muutos prosentteina", comparison["percentage_change"]),
                ("Muutos prosenttiyksikköinä", comparison["percentage_point_change"]),
            )
            for label, value in comparison_rows:
                worksheet.write(row, 0, label)
                if isinstance(value, Decimal):
                    value_format = decimal_format
                    money_labels = ("Nykyinen arvo", "Vertailuarvo", "Muutos")
                    if comparison["unit"] == "EUR" and label in money_labels:
                        value_format = money_format
                    _write_export_value(worksheet, row, 1, value, value_format, "decimal")
                elif type(value) is int:
                    _write_export_value(worksheet, row, 1, value, integer_format, "integer")
                elif value is None:
                    worksheet.write_blank(row, 1, None)
                else:
                    worksheet.write(row, 1, value)
                row = row + 1
        workbook.close()
    except Exception:
        try:
            workbook.close()
        except Exception:
            pass
        output.close()
        raise

    payload = output.getvalue()
    output.close()
    if len(payload) > MAX_EXPORT_BYTES:
        raise ExportTooLargeError("Report export is too large")
    return payload


def get_report_export(
    access,
    period,
    anchor=None,
    start_date=None,
    end_date=None,
    metric=None,
    comparison=None,
) -> bytes:
    _validate_export_comparison(metric, comparison)
    summary = get_report_summary(access, period, anchor, start_date, end_date)
    comparison_result = None
    if metric is not None:
        comparison_result = get_report_comparison(
            access,
            period,
            metric,
            comparison,
            anchor,
            start_date,
            end_date,
        )
    return build_report_export(summary, comparison_result)


# The report periods of the API. The rolling periods of the engine are not
# part of the API.
API_PERIOD_KINDS = ("day", "week", "month", "quarter", "year", "custom")

# The comparisons of the API for each period. previous_30_days of the engine
# is left out: it reads 31 periods in one request.
API_COMPARISONS = {
    "day": ("previous", "same_weekday_previous_week", "previous_7_days"),
    "week": (
        "previous",
        "previous_4_weeks",
        "previous_12_weeks",
        "previous_month_daily_weekly",
    ),
    "month": (
        "previous",
        "previous_3_months",
        "previous_6_months",
        "same_month_previous_year",
    ),
    "quarter": ("previous",),
    "year": ("previous",),
    "custom": ("previous",),
}

# These metrics describe planned work. Every other metric describes actual
# work. The engine needs the activity, and it is never read from the request.
PLANNED_METRICS = ("planned_visit_count", "planned_minutes")

# The base totals of a report, in the order of the response
TOTAL_FIELDS = (
    "completed_visit_count",
    "completed_minutes",
    "completed_visits_without_duration",
    "planned_visit_count",
    "planned_minutes",
    "planned_visits_without_duration",
    "cancelled_visit_count",
    "partial_week_planned_visit_count",
    "partial_week_cancelled_visit_count",
    "completed_visits_without_distance",
    "completed_visits_without_value",
    "distance_km",
    "service_value",
    "expense_count",
    "total_amount",
)


def get_current_time() -> datetime:

    # The clock of the server, never a time of the request. The engine
    # turns it into the Helsinki day.

    return datetime.now(timezone.utc)


def build_report_period(
    period: str,
    anchor: date | None,
    start_date: date | None,
    end_date: date | None,
    now: datetime
) -> ReportPeriod:

    # Validates the period of the request and builds it with the engine.
    # No database work is done here.

    if type(period) is not str:
        raise InputValidationError("Period must be a string")

    if period not in API_PERIOD_KINDS:
        raise InputValidationError("Unknown report period")

    # A datetime is also a date in Python, so type() is used to reject it.

    if anchor is not None:
        if type(anchor) is not date:
            raise InputValidationError("Anchor must be a date")

    if start_date is not None:
        if type(start_date) is not date:
            raise InputValidationError("Start date must be a date")

    if end_date is not None:
        if type(end_date) is not date:
            raise InputValidationError("End date must be a date")

    if period == "custom":
        if start_date is None or end_date is None:
            raise InputValidationError("A custom period needs both limit days")

        if anchor is not None:
            raise InputValidationError("A custom period has no anchor")

    else:
        if start_date is not None or end_date is not None:
            raise InputValidationError("Only a custom period has limit days")

    # The values are valid, so the engine can only refuse the period itself:
    # the limit days are in the wrong order, the period is too long or a day
    # is out of the calendar range.
    try:
        return make_period(period, now, anchor, start_date, end_date)

    except ValueError as error:
        raise InputValidationError("Invalid report period") from error


def load_report_result(
    access,
    period: str,
    anchor: date | None = None,
    start_date: date | None = None,
    end_date: date | None = None
) -> ReportResult:

    # One report of the engine for one period. A worker's report is built
    # only from their own records, an admin's from the records of every
    # worker of the organization. Reading changes nothing.
    #
    # The data source authorizes the access in its own read-only transaction
    # and reads every total from one snapshot. The actor is always the user
    # of the access.

    validate_access(access)
    now = get_current_time()
    report_period = build_report_period(period, anchor, start_date, end_date, now)

    engine = ReportEngine(PostgresReportDataSource(access))
    request = ReportRequest(access.user_id, report_period)

    # A ValueError from here on is not an input error: it means that the
    # data of the report is not consistent. It is not converted.
    return engine.generate(request)


def build_period(period: ReportPeriod) -> dict:

    return {
        "kind": period.kind,
        "start_date": period.start_date,
        "end_date": period.end_date,
        "status": period.status,
    }


def build_report_summary(result: ReportResult) -> dict:

    # Only numbers of the period: no name, ID or address of anyone.

    if result.metrics is None:
        raise ValueError("Report metrics are unavailable")

    totals = {}

    for field in TOTAL_FIELDS:
        totals[field] = getattr(result, field)

    metrics = {}

    for identifier in METRIC_REGISTRY:
        metric = result.metrics[identifier]
        metrics[identifier] = {
            "value": metric.value,
            "unit": metric.unit,
            "quality_status": metric.quality_status,
            "total_record_count": metric.total_record_count,
            "valid_record_count": metric.valid_record_count,
            "missing_record_count": metric.missing_record_count,
            "coverage_percent": metric.coverage_percent,
        }

    return {
        "period": build_period(result.period),
        "coverage_known": result.coverage_known,
        "totals": totals,
        "metrics": metrics,
    }


def get_report_summary(
    access,
    period: str,
    anchor: date | None = None,
    start_date: date | None = None,
    end_date: date | None = None
) -> dict:

    result = load_report_result(access, period, anchor, start_date, end_date)

    return build_report_summary(result)


def validate_comparison(period: str, metric: str, comparison: str) -> str:

    # Returns the activity of the metric: "planned" or "actual".

    if type(metric) is not str:
        raise InputValidationError("Metric must be a string")

    if metric not in METRIC_REGISTRY:
        raise InputValidationError("Unknown metric")

    if type(comparison) is not str:
        raise InputValidationError("Comparison must be a string")

    if comparison not in API_COMPARISONS[period]:
        raise InputValidationError("Unknown comparison")

    # The engine normalizes only a metric that is a plain sum.
    if comparison == "previous_month_daily_weekly":
        if METRIC_REGISTRY[metric].aggregation != "sum":
            raise InputValidationError("Metric cannot be normalized to a weekly level")

    if metric in PLANNED_METRICS:
        return "planned"

    return "actual"


def build_report_comparison(result) -> dict:

    periods = []

    for period in result.comparison_periods:
        periods.append(build_period(period))

    return {
        "metric": result.metric_id,
        "unit": METRIC_REGISTRY[result.metric_id].unit,
        "comparison": result.comparison_type,
        "activity": result.activity,
        "status": result.comparison_status,
        "current_period": build_period(result.current_period),
        "comparison_periods": periods,
        "current_value": result.current_value,
        "baseline_value": result.baseline_value,
        "absolute_change": result.absolute_change,
        "percentage_change": result.percentage_change,
        "percentage_point_change": result.percentage_point_change,
        "sample_count": result.sample_count,
        "truncated": result.truncated,
        "normalization": result.normalization,
    }


def get_report_comparison(
    access,
    period: str,
    metric: str,
    comparison: str,
    anchor: date | None = None,
    start_date: date | None = None,
    end_date: date | None = None
) -> dict:

    # Compares one metric of a period with earlier periods. All periods are
    # read by the data source in one read-only transaction, so from one
    # snapshot, with the same ownership rules as a single report.

    validate_access(access)
    now = get_current_time()
    report_period = build_report_period(period, anchor, start_date, end_date, now)
    activity = validate_comparison(period, metric, comparison)

    # The periods are planned once here, before any database work, with the
    # planner that the engine itself uses. It refuses a request that cannot
    # be compared: a future period of an actual metric, a normalized week
    # that has not ended, or a history that is out of the calendar range.
    try:
        comparison_plan(report_period, comparison, now, activity)

    except ValueError as error:
        raise InputValidationError("Invalid comparison") from error

    engine = ReportEngine(PostgresReportDataSource(access))
    request = ReportRequest(access.user_id, report_period)

    # The request is valid, so a ValueError from here on means that the
    # data of the report is not consistent. It is not converted.
    result = engine.compare(request, metric, comparison, now, activity)

    return build_report_comparison(result)
