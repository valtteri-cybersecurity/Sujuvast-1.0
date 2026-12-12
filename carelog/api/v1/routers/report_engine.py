from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import StreamingResponse

from carelog.services.report_engine import (
    EXPORT_MEDIA_TYPE,
    get_report_comparison,
    get_report_export,
    get_report_summary,
)
from carelog.api.errors import (
    AuthenticationRequiredResponse,
    ForbiddenResponse,
    InvalidInputResponse,
)
from carelog.api.dependencies import get_current_access
from carelog.services.authorization import OrganizationAccess
from carelog.api.v1.schemas.report_engine import (
    ReportComparison,
    ReportComparisonQuery,
    ReportExportQuery,
    ReportSummary,
    ReportSummaryQuery,
)

router = APIRouter()

REPORT_ENGINE_RESPONSES = {
    401: {
        "model": AuthenticationRequiredResponse,
        "description": "Authentication required",
    },
    403: {
        "model": ForbiddenResponse,
        "description": "Forbidden",
    },
    422: {
        "model": InvalidInputResponse,
        "description": "Invalid input",
    },
}


@router.get(
    "/reports/summary",
    response_model=ReportSummary,
    status_code=status.HTTP_200_OK,
    responses=REPORT_ENGINE_RESPONSES,
)
def read_report_summary(
    query: Annotated[ReportSummaryQuery, Query()],
    access: OrganizationAccess = Depends(get_current_access),
):
    """The totals and metrics of one report period.

    A day, week, month, quarter or year is the one that holds anchor, or
    today in Finnish local time without it. A custom period needs start_date
    and end_date and takes no anchor. A period is at most 366 days. A worker
    gets the numbers of their own records, an admin those of every worker.
    """
    return get_report_summary(
        access=access,
        period=query.period,
        anchor=query.anchor,
        start_date=query.start_date,
        end_date=query.end_date,
    )


@router.get(
    "/reports/comparison",
    response_model=ReportComparison,
    status_code=status.HTTP_200_OK,
    responses=REPORT_ENGINE_RESPONSES,
)
def read_report_comparison(
    query: Annotated[ReportComparisonQuery, Query()],
    access: OrganizationAccess = Depends(get_current_access),
):
    """One metric of a report period compared with earlier periods.

    The period parameters are those of the summary. "previous" can be used
    with every period. The other comparisons belong to one period:

    - day: same_weekday_previous_week, previous_7_days
    - week: previous_4_weeks, previous_12_weeks, previous_month_daily_weekly
    - month: previous_3_months, previous_6_months, same_month_previous_year

    previous_month_daily_weekly needs a metric that is a plain sum, and for
    an actual metric a week that has ended. A future period can be compared
    only for planned_visit_count and planned_minutes. Any other combination
    is invalid input. An unfinished period of an actual metric is compared
    only up to today, and truncated is then true. The values are null unless
    status is "complete".
    """
    return get_report_comparison(
        access=access,
        period=query.period,
        metric=query.metric,
        comparison=query.comparison,
        anchor=query.anchor,
        start_date=query.start_date,
        end_date=query.end_date,
    )


@router.get(
    "/reports/export",
    status_code=status.HTTP_200_OK,
    responses=REPORT_ENGINE_RESPONSES,
)
def export_report(
    query: Annotated[ReportExportQuery, Query()],
    access: OrganizationAccess = Depends(get_current_access),
):
    """Download a Finnish-language XLSX report without personal data."""
    payload = get_report_export(
        access=access,
        period=query.period,
        anchor=query.anchor,
        start_date=query.start_date,
        end_date=query.end_date,
        metric=query.metric,
        comparison=query.comparison,
    )
    headers = {
        "Content-Disposition": 'attachment; filename="carelog-raportti.xlsx"',
        "Cache-Control": "no-store",
        "Pragma": "no-cache",
    }
    return StreamingResponse(
        iter((payload,)),
        media_type=EXPORT_MEDIA_TYPE,
        headers=headers,
    )
