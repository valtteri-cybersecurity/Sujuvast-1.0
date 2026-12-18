from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status

from carelog.services.visit_trips import get_visit_trip_details, save_visit_trip
from carelog.services.visits import (
    add_completed_visit,
    add_planned_visit,
    cancel_visit,
    change_visit_worker,
    complete_visit,
    get_client_visits,
    get_planned_visits,
    get_visit,
    search_visits,
    update_visit,
)
from carelog.api.errors import (
    AuthenticationRequiredResponse,
    ForbiddenResponse,
    InvalidInputResponse,
)
from carelog.api.dependencies import get_current_access
from carelog.services.authorization import OrganizationAccess
from carelog.api.v1.schemas.clients import ClientNotFoundResponse
from carelog.api.v1.schemas.services import ServiceNotFoundResponse
from carelog.api.v1.schemas.trips import VisitTripResponse, VisitTripUpdate
from carelog.api.v1.schemas.visits import (
    CompletedVisitCreate,
    PlannedVisitCreate,
    PlannedVisitResponse,
    VisitCancel,
    VisitComplete,
    VisitCreateResponse,
    VisitNotFoundResponse,
    VisitResponse,
    VisitSearchQuery,
    VisitSearchResult,
    VisitUpdate,
    VisitWorkerUpdate,
)

router = APIRouter()


@router.get(
    "/visits",
    response_model=list[VisitSearchResult],
    responses={
        401: {"model": AuthenticationRequiredResponse, "description": "Authentication required"},
        403: {"model": ForbiddenResponse, "description": "Forbidden"},
        422: {"model": InvalidInputResponse, "description": "Invalid input"},
    },
)
def list_visits(
    filters: Annotated[VisitSearchQuery, Query()],
    access: OrganizationAccess = Depends(get_current_access),
):
    """Search visible visits by Helsinki calendar day, including both boundaries.

    The default range is the current month. One boundary selects up to 31 days
    starting or ending there. An explicit range may cover up to 366 days.
    A week-only plan matches when its week overlaps the range. It has a null
    visit_date. Rows with neither a visit day nor an applicable week do not match.
    An empty page is returned as []. Times are UTC and distances are kilometres.
    Order is by visit day (or planned week), time, creation time and visit ID.
    Within a day, visits without a time come last in both sort orders.
    """
    return search_visits(access, **filters.model_dump())


@router.get(
    "/visits/planned",
    response_model=list[PlannedVisitResponse],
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
def list_planned_visits(access: OrganizationAccess = Depends(get_current_access)):
    # A worker gets their own visits, an admin the visits of every worker.
    visits = get_planned_visits(access=access)

    return visits


@router.post(
    "/visits/planned",
    response_model=VisitCreateResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        401: {
            "model": AuthenticationRequiredResponse,
            "description": "Authentication required",
        },
        403: {
            "model": ForbiddenResponse,
            "description": "Forbidden",
        },
        404: {
            "model": ClientNotFoundResponse | ServiceNotFoundResponse,
            "description": "Client or service not found",
        },
        422: {
            "model": InvalidInputResponse,
            "description": "Invalid input",
        },
    },
)
def create_planned_visit(
    visit: PlannedVisitCreate,
    access: OrganizationAccess = Depends(get_current_access),
):
    visit_data = visit.model_dump()

    visit_id = add_planned_visit(
        access=access,
        **visit_data,
    )

    return {"id": visit_id}


@router.post(
    "/visits/completed",
    response_model=VisitCreateResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        401: {
            "model": AuthenticationRequiredResponse,
            "description": "Authentication required",
        },
        403: {
            "model": ForbiddenResponse,
            "description": "Forbidden",
        },
        404: {
            "model": ClientNotFoundResponse | ServiceNotFoundResponse,
            "description": "Client or service not found",
        },
        422: {
            "model": InvalidInputResponse,
            "description": "Invalid input",
        },
    },
)
def create_completed_visit(
    visit: CompletedVisitCreate,
    access: OrganizationAccess = Depends(get_current_access),
):
    visit_data = visit.model_dump()

    visit_id = add_completed_visit(
        access=access,
        **visit_data,
    )

    return {"id": visit_id}


# The routes with a visit ID are declared after the fixed paths above, so
# that "planned" is never read as a visit ID.
@router.get(
    "/visits/{visit_id}",
    response_model=VisitResponse,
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
        404: {
            "model": VisitNotFoundResponse,
            "description": "Visit not found",
        },
        422: {
            "model": InvalidInputResponse,
            "description": "Invalid input",
        },
    },
)
def get_visit_by_id(
    visit_id: int = Path(gt=0, le=2147483647),
    access: OrganizationAccess = Depends(get_current_access),
):
    # Another worker's visit gives the same 404 as a missing one.
    visit = get_visit(
        access=access,
        visit_id=visit_id,
    )

    if visit is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Visit not found",
        )

    return visit


@router.patch(
    "/visits/{visit_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        401: {
            "model": AuthenticationRequiredResponse,
            "description": "Authentication required",
        },
        403: {
            "model": ForbiddenResponse,
            "description": "Forbidden",
        },
        404: {
            "model": VisitNotFoundResponse | ServiceNotFoundResponse,
            "description": "Visit or service not found",
        },
        422: {
            "model": InvalidInputResponse,
            "description": "Invalid input",
        },
    },
)
def update_visit_by_id(
    changes: VisitUpdate,
    visit_id: int = Path(gt=0, le=2147483647),
    access: OrganizationAccess = Depends(get_current_access),
):
    # A field left out keeps its value; only the given fields are updated.
    update_data = changes.model_dump(exclude_unset=True)

    updated = update_visit(
        access=access,
        visit_id=visit_id,
        changes=update_data,
    )

    if updated is False:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Visit not found",
        )

    return None


@router.post(
    "/visits/{visit_id}/complete",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        401: {
            "model": AuthenticationRequiredResponse,
            "description": "Authentication required",
        },
        403: {
            "model": ForbiddenResponse,
            "description": "Forbidden",
        },
        404: {
            "model": VisitNotFoundResponse,
            "description": "Visit not found",
        },
        422: {
            "model": InvalidInputResponse,
            "description": "Invalid input",
        },
    },
)
def complete_visit_by_id(
    completion: VisitComplete,
    visit_id: int = Path(gt=0, le=2147483647),
    access: OrganizationAccess = Depends(get_current_access),
):
    completion_data = completion.model_dump()

    completed = complete_visit(
        access=access,
        visit_id=visit_id,
        **completion_data,
    )

    if completed is False:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Visit not found",
        )

    return None


@router.post(
    "/visits/{visit_id}/cancel",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        401: {
            "model": AuthenticationRequiredResponse,
            "description": "Authentication required",
        },
        403: {
            "model": ForbiddenResponse,
            "description": "Forbidden",
        },
        404: {
            "model": VisitNotFoundResponse,
            "description": "Visit not found",
        },
        422: {
            "model": InvalidInputResponse,
            "description": "Invalid input",
        },
    },
)
def cancel_visit_by_id(
    cancellation: VisitCancel | None = None,
    visit_id: int = Path(gt=0, le=2147483647),
    access: OrganizationAccess = Depends(get_current_access),
):
    # The visit is not deleted, only its status changes.
    cancelled = cancel_visit(
        access=access,
        visit_id=visit_id,
    )

    if cancelled is False:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Visit not found",
        )

    return None


@router.patch(
    "/visits/{visit_id}/worker",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        401: {
            "model": AuthenticationRequiredResponse,
            "description": "Authentication required",
        },
        403: {
            "model": ForbiddenResponse,
            "description": "Forbidden",
        },
        404: {
            "model": VisitNotFoundResponse,
            "description": "Visit not found",
        },
        422: {
            "model": InvalidInputResponse,
            "description": "Invalid input",
        },
    },
)
def change_worker_of_visit(
    change: VisitWorkerUpdate,
    visit_id: int = Path(gt=0, le=2147483647),
    access: OrganizationAccess = Depends(get_current_access),
):
    # Only an admin may do this; the service checks the role.
    changed = change_visit_worker(
        access=access,
        visit_id=visit_id,
        user_id=change.user_id,
    )

    if changed is False:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Visit not found",
        )

    return None


@router.get(
    "/clients/{client_id}/visits",
    response_model=list[VisitResponse],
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
def list_client_visits(
    client_id: int = Path(gt=0, le=2147483647),
    service_id: int | None = Query(default=None, gt=0, le=2147483647),
    visit_status: str | None = Query(default=None, alias="status"),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    access: OrganizationAccess = Depends(get_current_access),
):
    # A worker gets only their own visits of the client, an admin every
    # worker's. As with the trips, an unknown client gives an empty list.
    visits = get_client_visits(
        access=access,
        client_id=client_id,
        service_id=service_id,
        status=visit_status,
        start_date=start_date,
        end_date=end_date,
    )

    return visits


@router.get(
    "/visits/{visit_id}/trip",
    response_model=VisitTripResponse,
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
        404: {
            "model": VisitNotFoundResponse,
            "description": "Visit not found",
        },
        422: {
            "model": InvalidInputResponse,
            "description": "Invalid input",
        },
    },
)
def get_trip_of_visit(
    visit_id: int = Path(gt=0, le=2147483647),
    access: OrganizationAccess = Depends(get_current_access),
):
    # A visit without a saved trip has an empty list of legs. Another
    # worker's visit gives the same 404 as a missing one.
    trip = get_visit_trip_details(
        access=access,
        visit_id=visit_id,
    )

    if trip is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Visit not found",
        )

    return trip


@router.put(
    "/visits/{visit_id}/trip",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        401: {
            "model": AuthenticationRequiredResponse,
            "description": "Authentication required",
        },
        403: {
            "model": ForbiddenResponse,
            "description": "Forbidden",
        },
        404: {
            "model": VisitNotFoundResponse,
            "description": "Visit not found",
        },
        422: {
            "model": InvalidInputResponse,
            "description": "Invalid input",
        },
    },
)
def save_trip_of_visit(
    trip: VisitTripUpdate,
    visit_id: int = Path(gt=0, le=2147483647),
    access: OrganizationAccess = Depends(get_current_access),
):
    # Creates the trip or replaces it. Repeating the same request leaves
    # the same legs and total.
    trip_data = trip.model_dump()

    saved = save_visit_trip(
        access=access,
        visit_id=visit_id,
        legs=trip_data["legs"],
    )

    if saved is False:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Visit not found",
        )

    return None
