from fastapi import APIRouter, Depends, Query, status

from carelog.services.planning import (
    get_overdue_planned_visits,
    get_week_plan,
    get_week_report,
    get_week_start,
)
from carelog.api.errors import (
    AuthenticationRequiredResponse,
    ForbiddenResponse,
    InvalidInputResponse,
)
from carelog.api.dependencies import get_current_access
from carelog.services.authorization import OrganizationAccess
from carelog.api.v1.schemas.planning import (
    PlanningVisitResponse,
    WeekPlanResponse,
    WeekSummaryResponse,
)

router = APIRouter()


@router.get(
    "/planning/week",
    response_model=WeekPlanResponse,
    status_code=status.HTTP_200_OK,
    responses={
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
    },
)
def get_weekly_plan(
    year: int = Query(),
    week: int = Query(),
    access: OrganizationAccess = Depends(get_current_access),
):
    # year and week are an ISO year and week. The service validates them.
    week_start = get_week_start(year, week)

    # A worker gets their own visits, an admin the visits of every worker.
    plan = get_week_plan(
        access=access,
        week_start=week_start,
    )

    return plan


@router.get(
    "/planning/week/summary",
    response_model=WeekSummaryResponse,
    status_code=status.HTTP_200_OK,
    responses={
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
    },
)
def get_weekly_summary(
    year: int = Query(),
    week: int = Query(),
    access: OrganizationAccess = Depends(get_current_access),
):
    week_start = get_week_start(year, week)

    summary = get_week_report(
        access=access,
        week_start=week_start,
    )

    return summary


@router.get(
    "/planning/overdue",
    response_model=list[PlanningVisitResponse],
    status_code=status.HTTP_200_OK,
    responses={
        401: {
            "model": AuthenticationRequiredResponse,
            "description": "Authentication required",
        },
        403: {
            "model": ForbiddenResponse,
            "description": "Forbidden",
        },
    },
)
def list_overdue_visits(access: OrganizationAccess = Depends(get_current_access)):
    # Late compared with today in Helsinki. A worker gets their own
    # visits, an admin the visits of every worker.
    visits = get_overdue_planned_visits(access=access)

    return visits
