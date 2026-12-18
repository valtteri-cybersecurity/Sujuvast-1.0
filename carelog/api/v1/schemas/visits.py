from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictInt

from carelog.services.visits import DEFAULT_SEARCH_LIMIT, MAX_SEARCH_LIMIT, MAX_SEARCH_OFFSET


# Largest value of an INT column.
MAX_INT_VALUE = 2147483647


class PlannedVisitCreate(BaseModel):
    # The creator and the worker of the visit come from the actor.
    model_config = ConfigDict(extra="forbid")

    client_id: StrictInt = Field(gt=0, le=MAX_INT_VALUE)
    service_id: StrictInt = Field(gt=0, le=MAX_INT_VALUE)
    planned_week: date | None = None
    planned_date: date | None = None
    planned_at: datetime | None = None
    planned_duration_minutes: StrictInt | None = None
    priority: StrictInt = 2
    description: str | None = None
    note: str | None = None
    price: Decimal | None = None


class CompletedVisitCreate(BaseModel):
    # The creator and the worker of the visit come from the actor.
    model_config = ConfigDict(extra="forbid")

    client_id: StrictInt = Field(gt=0, le=MAX_INT_VALUE)
    service_id: StrictInt = Field(gt=0, le=MAX_INT_VALUE)
    completed_date: date | None = None
    duration_minutes: StrictInt | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    description: str | None = None
    distance_km: Decimal | None = None
    price: Decimal | None = None
    note: str | None = None


class VisitUpdate(BaseModel):
    # PATCH semantics: only the fields the request actually gives are
    # updated. An explicit null clears a schedule value, the planned
    # duration or the description, and a null service or priority is
    # rejected by the service layer. Unknown fields are rejected.
    model_config = ConfigDict(extra="forbid")

    service_id: StrictInt | None = Field(default=None, gt=0, le=MAX_INT_VALUE)
    priority: StrictInt | None = None
    planned_week: date | None = None
    planned_date: date | None = None
    planned_at: datetime | None = None
    planned_duration_minutes: StrictInt | None = None
    description: str | None = None


class VisitComplete(BaseModel):
    # Only the actual day, times, duration and a note can be given. The
    # plan, the price and the worker of the visit stay as they were.
    model_config = ConfigDict(extra="forbid")

    completed_date: date | None = None
    duration_minutes: StrictInt | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    note: str | None = None


class VisitCancel(BaseModel):
    # A cancellation has no details to save. A body is not needed, and any
    # field in one is rejected instead of being silently ignored.
    model_config = ConfigDict(extra="forbid")


class VisitWorkerUpdate(BaseModel):
    # user_id is the new worker of the visit, never the caller.
    model_config = ConfigDict(extra="forbid")

    user_id: StrictInt = Field(gt=0, le=MAX_INT_VALUE)


class VisitCreateResponse(BaseModel):
    id: int


class VisitSearchQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: int | None = Field(default=None, gt=0, le=MAX_INT_VALUE)
    service_id: int | None = Field(default=None, gt=0, le=MAX_INT_VALUE)
    status: Literal["planned", "completed", "cancelled"] | None = None
    start_date: date | None = None
    end_date: date | None = None
    sort: Literal["newest", "oldest"] = "newest"
    limit: int = Field(default=DEFAULT_SEARCH_LIMIT, ge=1, le=MAX_SEARCH_LIMIT)
    offset: int = Field(default=0, ge=0, le=MAX_SEARCH_OFFSET)


def _mark_as_utc(value: datetime) -> datetime:
    # Visit timestamp columns hold UTC without a time zone.
    return value.replace(tzinfo=timezone.utc)


VisitTimestamp = Annotated[datetime, AfterValidator(_mark_as_utc)]


class VisitSearchResult(BaseModel):
    id: int
    client_id: int
    service_id: int
    status: Literal["planned", "completed", "cancelled"]
    planned_week: date | None
    visit_date: date | None
    planned_at: VisitTimestamp | None
    started_at: VisitTimestamp | None
    ended_at: VisitTimestamp | None
    price: Decimal | None
    distance_km: Decimal | None
    planned_duration_minutes: int | None
    duration_minutes: int | None


class PlannedVisitResponse(BaseModel):
    # Only these fields are returned; user IDs and audit columns of the row
    # are left out.
    id: int
    client_id: int
    service_id: int
    status: Literal["planned"]
    priority: int
    planned_week: date | None
    planned_date: date | None
    planned_at: VisitTimestamp | None
    planned_duration_minutes: int | None
    description: str | None
    price: Decimal | None


class VisitResponse(PlannedVisitResponse):
    # A single visit in any state, with the fields of the actual visit.
    status: Literal["planned", "completed", "cancelled"]
    completed_date: date | None
    duration_minutes: int | None
    started_at: VisitTimestamp | None
    ended_at: VisitTimestamp | None
    distance_km: Decimal | None


class VisitNotFoundResponse(BaseModel):
    detail: Literal["Visit not found"]
