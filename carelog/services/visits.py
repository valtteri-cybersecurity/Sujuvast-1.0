from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from psycopg.errors import ForeignKeyViolation

from carelog.database.postgres_connection import get_postgres_connection
from carelog.database.repositories.cancel_visit import cancel_visit_record
from carelog.database.repositories.complete_visit import complete_visit_record
from carelog.database.repositories.insert_visit import insert_visit
from carelog.database.repositories.insert_visit_note import insert_visit_note
from carelog.database.repositories.select_client_visits import (
    VISIT_SORT_DIRECTIONS,
    select_client_visits,
    select_visit_summaries,
)
from carelog.database.repositories.select_planned_visits import select_planned_visits
from carelog.database.repositories.select_service import select_service
from carelog.database.repositories.select_visit import select_visit
from carelog.database.repositories.select_visit_client_state import (
    select_visit_client_state,
)
from carelog.database.repositories.select_week_visits import select_week_visits
from carelog.database.repositories.update_visit_worker import update_visit_worker_record
from carelog.database.repositories.update_visit import (
    ALLOWED_FIELDS,
    update_visit_record,
)
from carelog.profiles.profile_types import CustomerOperation, ProfileType
from carelog.services.profile_gate import require_business_profile
from carelog.services.profile_gate import require_alias_profile
from carelog.services.profile_gate import require_plaintext_free_text
from carelog.services.exceptions import (
    AdminRequiredError,
    ClientNotFoundError,
    CustomerProfileRefusedError,
    InactiveUserError,
    InputValidationError,
    InvalidTargetUserError,
    InvalidUserRoleError,
    ServiceNotFoundError,
    UserNotFoundError,
)
from carelog.services.price_validation import validate_price
from carelog.services.trips import validate_distance_km
from carelog.services.text_validation import reject_null_character
from carelog.services.authorization import run_protected_transaction
from carelog.services.authorization import authorize_read, authorize_write, validate_access
from carelog.services.user_validation import (
    get_owner_filter,
    is_admin,
    resolve_owner_id,
    validate_user_id,
)
from carelog.services.visit_notes import validate_note_content


# DATE columns hold the user's local calendar day.
# TIMESTAMP columns are stored in UTC.
LOCAL_TIMEZONE = ZoneInfo("Europe/Helsinki")

# Largest value of an INT column.
MAX_INT_VALUE = 2147483647

# The statuses of the visits table (CHECK constraint chk_visits_status)
VISIT_STATUSES = ("planned", "completed", "cancelled")

MAX_SEARCH_DAYS = 366
MAX_SEARCH_LIMIT = 100
MAX_SEARCH_OFFSET = 10_000
DEFAULT_SEARCH_LIMIT = 50

# The foreign keys of visits.service_id: to services.id, and the one that
# keeps the visit in the organization of its service. A service of another
# organization violates the second one and looks like a missing service.
VISIT_SERVICE_CONSTRAINTS = ("visits_service_id_fkey", "fk_visits_organization_service")


def select_client(
    cursor,
    organization_id: int,
    client_id: int,
    for_update: bool = False,
) -> dict | None:
    """Read only the client state required for visit creation."""
    sql = """
        SELECT archived_at
        FROM clients
        WHERE id = %s AND organization_id = %s
    """

    if for_update:
        sql += " FOR UPDATE"

    cursor.execute(sql, (client_id, organization_id))
    row = cursor.fetchone()

    if row is None:
        return None

    return {"archived_at": row[0]}


def _authorize_alias_visit_client(
    cursor,
    organization_id: int,
    client_id: int,
) -> dict:
    """Authorize one Alias client for a visit operation.

    The caller owns the transaction. The profile guard is checked with the
    same cursor as the organization-scoped, locked client read, so neither
    authorization decision can outlive this transaction.
    """
    require_alias_profile(cursor, organization_id, CustomerOperation.UPDATE)

    client = select_visit_client_state(
        cursor,
        organization_id,
        client_id,
        for_update=True,
    )

    if client is None:
        raise ClientNotFoundError("Client not found")

    if client["profile_type"] is not ProfileType.ALIAS:
        raise CustomerProfileRefusedError("Customer profile is not available")

    if client["archived_at"] is not None:
        raise InputValidationError("Cannot use an archived client for a visit")

    return client


def validate_duration_minutes(duration_minutes: int | None) -> int | None:

    if duration_minutes is None:
        return None

    if type(duration_minutes) is not int:
        raise InputValidationError("Duration must be an integer")

    if duration_minutes <= 0:
        raise InputValidationError("Duration must be positive")

    if duration_minutes > MAX_INT_VALUE:
        raise InputValidationError("Duration exceeds database limit")

    return duration_minutes


def validate_description(description: str | None) -> str | None:

    if description is None:
        return None

    if not isinstance(description, str):
        raise InputValidationError("Description must be a string")

    reject_null_character(description, "Description")

    description = description.strip()

    if not description:
        return None

    # CareLog's own upper limit, 65535 bytes. A PostgreSQL TEXT column
    # itself has no practical size limit.
    try:
        encoded_description = description.encode("utf-8")
    except UnicodeEncodeError as error:
        raise InputValidationError("Description is not valid text") from error

    if len(encoded_description) > 65535:
        raise InputValidationError("Description is too long")

    return description


def validate_optional_note(note: str | None) -> str | None:

    # The note field of a visit is optional: None or text with only
    # spaces or line breaks means that no note is saved. Real text
    # follows the same rules as add_visit_note().

    if note is None:
        return None

    if not isinstance(note, str):
        raise InputValidationError("Note must be a string")

    if not note.strip():
        return None

    return validate_note_content(note)


def validate_completed_times(
    completed_date: date | None,
    duration_minutes: int | None,
    started_at: datetime | None,
    ended_at: datetime | None
) -> tuple:

    # Validates the actual day, duration and times of a completed visit.
    # Times are compared in UTC, so daylight saving time changes do not
    # affect the order or the duration. If a start time is given, the
    # day is taken from it. If both times are given, the duration is
    # calculated from them.
    # Returns (completed_date, duration_minutes, started_at, ended_at)
    # with the times in UTC without time zone.

    if completed_date is not None:

        if type(completed_date) is not date:
            raise InputValidationError("Completed date must be a date")

    if ended_at is not None and started_at is None:
        raise InputValidationError("End time requires a start time")

    now = datetime.now(timezone.utc).replace(tzinfo=None)

    if started_at is not None:

        if not isinstance(started_at, datetime):
            raise InputValidationError("Start time must be a datetime")

        if started_at.tzinfo is None or started_at.utcoffset() is None:
            raise InputValidationError("Start time must include a time zone")

        # The local calendar day of the start time. A time at the very
        # edge of the supported years cannot be converted.
        try:
            local_date = started_at.astimezone(LOCAL_TIMEZONE).date()
            utc_start = started_at.astimezone(timezone.utc)
        except OverflowError as error:
            raise InputValidationError("Start time is out of range") from error

        if completed_date is not None and completed_date != local_date:
            raise InputValidationError("Completed date does not match start time")

        completed_date = local_date

        # Store in UTC with minute precision, so the times and the
        # duration always match.
        started_at = utc_start.replace(tzinfo=None, second=0, microsecond=0)

        if started_at > now:
            raise InputValidationError("Start time cannot be in the future")

    if ended_at is not None:

        if not isinstance(ended_at, datetime):
            raise InputValidationError("End time must be a datetime")

        if ended_at.tzinfo is None or ended_at.utcoffset() is None:
            raise InputValidationError("End time must include a time zone")

        try:
            ended_at = ended_at.astimezone(timezone.utc)
        except OverflowError as error:
            raise InputValidationError("End time is out of range") from error

        ended_at = ended_at.replace(tzinfo=None, second=0, microsecond=0)

        if ended_at <= started_at:
            raise InputValidationError("End time must be after start time")

        if ended_at > now:
            raise InputValidationError("End time cannot be in the future")

    today = datetime.now(LOCAL_TIMEZONE).date()

    if completed_date is not None and completed_date > today:
        raise InputValidationError("Completed date cannot be in the future")

    duration_minutes = validate_duration_minutes(duration_minutes)

    if ended_at is not None:

        # Both times are whole minutes, so this is a whole number.
        time_difference = ended_at - started_at
        calculated_minutes = int(time_difference.total_seconds() // 60)

        if duration_minutes is not None and duration_minutes != calculated_minutes:
            raise InputValidationError("Duration does not match start and end time")

        duration_minutes = calculated_minutes

    return completed_date, duration_minutes, started_at, ended_at


def add_planned_visit(
    access,
    client_id: int,
    service_id: int,
    planned_week: date | None = None,
    planned_date: date | None = None,
    planned_at: datetime | None = None,
    planned_duration_minutes: int | None = None,
    priority: int = 2,
    description: str | None = None,
    note: str | None = None,
    price: Decimal | int | float | None = None,
    user_id: int | None = None
) -> int:

    # Access and worker validation. The worker is the actor unless an
    # admin gives user_id. The users are checked in the database below.

    validate_access(access)

    if user_id is not None:
        validate_user_id(user_id)

    # Client and service ID validation
    # The service foreign key checks that the service exists.

    if type(client_id) is not int:
        raise InputValidationError("Client ID must be an integer")

    if client_id <= 0:
        raise InputValidationError("Client ID must be positive")

    if type(service_id) is not int:
        raise InputValidationError("Service ID must be an integer")

    if service_id <= 0:
        raise InputValidationError("Service ID must be positive")

    # Schedule validation
    # A datetime is also a date in Python, so type() is used to reject it.

    if planned_week is None and planned_date is None and planned_at is None:
        raise InputValidationError("Planned week, date or time is required")

    if planned_week is not None:

        if type(planned_week) is not date:
            raise InputValidationError("Planned week must be a date")

        if planned_week.weekday() != 0:
            raise InputValidationError("Planned week must be a Monday")

    if planned_date is not None:

        if type(planned_date) is not date:
            raise InputValidationError("Planned date must be a date")

    if planned_at is not None:

        if not isinstance(planned_at, datetime):
            raise InputValidationError("Planned time must be a datetime")

        if planned_at.tzinfo is None or planned_at.utcoffset() is None:
            raise InputValidationError("Planned time must include a time zone")

        # The local calendar day of the planned time. A time at the very
        # edge of the supported years cannot be converted.
        try:
            local_date = planned_at.astimezone(LOCAL_TIMEZONE).date()
            utc_time = planned_at.astimezone(timezone.utc)
        except OverflowError as error:
            raise InputValidationError("Planned time is out of range") from error

        if planned_date is not None and planned_date != local_date:
            raise InputValidationError("Planned date does not match planned time")

        planned_date = local_date

        # Store in UTC without time zone and seconds fractions.
        # A planned time does not need fractions of a second.
        planned_at = utc_time.replace(tzinfo=None, microsecond=0)

    if planned_date is not None:

        # Monday of the planned date's week
        week_start = planned_date - timedelta(days=planned_date.weekday())

        if planned_week is not None and planned_week != week_start:
            raise InputValidationError("Planned week does not match planned date")

        planned_week = week_start

    # Planned duration validation

    planned_duration_minutes = validate_duration_minutes(
        planned_duration_minutes
    )

    # Priority validation: 1 = urgent, 2 = normal, 3 = low

    if type(priority) is not int:
        raise InputValidationError("Priority must be an integer")

    if priority < 1 or priority > 3:
        raise InputValidationError("Priority must be between 1 and 3")

    # Description, hourly rate and note validation

    description = validate_description(description)
    price = validate_price(price)
    note = validate_optional_note(note)

    # Database operation

    # One unit of work (N1). run_protected_transaction runs it on a new
    # connection and runs it again from the start only after a certain
    # rollback (SQLSTATE 40001 or 40P01): authorize_write first, then the
    # work. No value of a failed attempt is used by the next one, and an
    # unknown commit result is never retried.
    def work(cursor):
        # The users are checked first, then the client row is locked, in
        # the same order in every visit function.
        actor = authorize_write(cursor, access)
        if description is not None or note is not None:
            require_plaintext_free_text(actor["organization_id"])
        worker_id = resolve_owner_id(cursor, actor, user_id)

        # New visits are not allowed for missing or archived clients.
        # The client row is locked until commit or rollback, so the client
        # cannot be archived between this check and the insert below.
        client = select_client(
            cursor,
            actor["organization_id"],
            client_id,
            for_update=True
        )

        if client is None:
            raise ClientNotFoundError("Client not found")

        if client["archived_at"] is not None:
            raise InputValidationError("Cannot add a visit for an archived client")

        # visits.price is the hourly rate of this visit. Without a given
        # rate, the current default rate of the service is copied, so a
        # later change of the service does not change this visit. A
        # missing service is rejected by the foreign key below.
        # A local name: the rate read in one attempt is never used by the next.
        visit_price = price
        if visit_price is None:
            service = select_service(cursor, actor["organization_id"], service_id)

            if service is not None:
                visit_price = service["default_hourly_rate"]

        try:
            visit_id = insert_visit(
                cursor,
                actor["organization_id"],
                worker_id,
                actor["id"],
                client_id,
                service_id,
                "planned",
                priority,
                planned_week,
                planned_date,
                planned_at,
                planned_duration_minutes,
                description,
                price=visit_price
            )
        except ForeignKeyViolation as error:
            # Only a missing service is translated. Every other database
            # error is passed on unchanged.
            if error.diag.constraint_name not in VISIT_SERVICE_CONSTRAINTS:
                raise

            raise ServiceNotFoundError("Service not found") from error

        # The note is saved in the same transaction, so the visit and
        # the note are either both saved or both rolled back.
        if note is not None:
            insert_visit_note(
                cursor,
                actor["organization_id"],
                actor["id"],
                visit_id,
                note
            )

        return visit_id

    return run_protected_transaction(get_postgres_connection, work)


def add_completed_visit(
    access,
    client_id: int,
    service_id: int,
    completed_date: date | None = None,
    duration_minutes: int | None = None,
    started_at: datetime | None = None,
    ended_at: datetime | None = None,
    description: str | None = None,
    distance_km: Decimal | int | float | None = None,
    price: Decimal | int | float | None = None,
    note: str | None = None,
    user_id: int | None = None
) -> int:

    # Access and worker validation, as in add_planned_visit()

    validate_access(access)

    if user_id is not None:
        validate_user_id(user_id)

    # Client and service ID validation
    # The service foreign key checks that the service exists.

    if type(client_id) is not int:
        raise InputValidationError("Client ID must be an integer")

    if client_id <= 0:
        raise InputValidationError("Client ID must be positive")

    if type(service_id) is not int:
        raise InputValidationError("Service ID must be an integer")

    if service_id <= 0:
        raise InputValidationError("Service ID must be positive")

    # Date, time and duration validation

    if completed_date is None and started_at is None:
        raise InputValidationError("Completed date or start time is required")

    completed_date, duration_minutes, started_at, ended_at = validate_completed_times(
        completed_date,
        duration_minutes,
        started_at,
        ended_at
    )

    # Description, distance, price and note validation

    description = validate_description(description)
    distance_km = validate_distance_km(distance_km)
    price = validate_price(price)
    note = validate_optional_note(note)

    # Database operation

    # One unit of work (N1). run_protected_transaction runs it on a new
    # connection and runs it again from the start only after a certain
    # rollback (SQLSTATE 40001 or 40P01): authorize_write first, then the
    # work. No value of a failed attempt is used by the next one, and an
    # unknown commit result is never retried.
    def work(cursor):
        actor = authorize_write(cursor, access)
        if description is not None or note is not None:
            require_plaintext_free_text(actor["organization_id"])
        worker_id = resolve_owner_id(cursor, actor, user_id)

        # New visits are not allowed for missing or archived clients.
        # The client row is locked until commit or rollback, so the client
        # cannot be archived between this check and the insert below.
        client = select_client(
            cursor,
            actor["organization_id"],
            client_id,
            for_update=True
        )

        if client is None:
            raise ClientNotFoundError("Client not found")

        if client["archived_at"] is not None:
            raise InputValidationError("Cannot add a visit for an archived client")

        # Without a given hourly rate, the current default rate of the
        # service is copied to the visit, as in add_planned_visit().
        # A local name: the rate read in one attempt is never used by the next.
        visit_price = price
        if visit_price is None:
            service = select_service(cursor, actor["organization_id"], service_id)

            if service is not None:
                visit_price = service["default_hourly_rate"]

        # Planning fields stay NULL. Priority only matters for planning,
        # so the normal priority is stored.
        try:
            visit_id = insert_visit(
                cursor,
                actor["organization_id"],
                worker_id,
                actor["id"],
                client_id,
                service_id,
                "completed",
                2,
                description=description,
                completed_date=completed_date,
                started_at=started_at,
                ended_at=ended_at,
                duration_minutes=duration_minutes,
                distance_km=distance_km,
                price=visit_price
            )
        except ForeignKeyViolation as error:
            # Only a missing service is translated. Every other database
            # error is passed on unchanged.
            if error.diag.constraint_name not in VISIT_SERVICE_CONSTRAINTS:
                raise

            raise ServiceNotFoundError("Service not found") from error

        # The note is saved in the same transaction as the visit.
        if note is not None:
            insert_visit_note(
                cursor,
                actor["organization_id"],
                actor["id"],
                visit_id,
                note
            )

        return visit_id

    return run_protected_transaction(get_postgres_connection, work)


def get_visit(access, visit_id: int) -> dict | None:

    # A worker gets only their own visits. Another worker's visit gives
    # None, as a missing visit does, so its existence is not revealed.

    # Access validation. The user and the organization are checked in the
    # database below, in the same transaction as the rest of the operation.

    validate_access(access)

    # Visit ID validation

    if type(visit_id) is not int:
        raise ValueError("Visit ID must be an integer")

    if visit_id <= 0:
        raise ValueError("Visit ID must be positive")

    # Database operation
    # TIMESTAMP values are returned in UTC as they are stored.

    connection = None
    cursor = None

    try:
        connection = get_postgres_connection()
        cursor = connection.cursor()

        actor = authorize_read(cursor, access)
        owner_user_id = get_owner_filter(actor, None)

        visit = select_visit(
            cursor,
            actor["organization_id"],
            visit_id,
            owner_user_id=owner_user_id
        )

        return visit

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()


def _validate_visit_filters(
    status: str | None, start_date: date | None, end_date: date | None,
) -> None:
    # A datetime is also a date in Python, so type() is used to reject it.

    if status is not None and status not in VISIT_STATUSES:
        raise InputValidationError("Invalid visit status")

    if start_date is not None and type(start_date) is not date:
        raise InputValidationError("Start date must be a date")

    if end_date is not None and type(end_date) is not date:
        raise InputValidationError("End date must be a date")

    if start_date is not None and end_date is not None:
        if start_date > end_date:
            raise InputValidationError("Start date cannot be after end date")


def _search_dates(start_date: date | None, end_date: date | None) -> tuple[date, date]:
    if start_date is None and end_date is None:
        today = datetime.now(LOCAL_TIMEZONE).date()
        last_day = monthrange(today.year, today.month)[1]
        return today.replace(day=1), today.replace(day=last_day)

    # One supplied boundary selects 31 inclusive days, within the date domain.
    if start_date is None:
        start_date = date.fromordinal(max(date.min.toordinal(), end_date.toordinal() - 30))
    if end_date is None:
        end_date = date.fromordinal(min(date.max.toordinal(), start_date.toordinal() + 30))
    if (end_date - start_date).days >= MAX_SEARCH_DAYS:
        raise InputValidationError("Visit search period is too long")
    return start_date, end_date


def search_visits(
    access, *, client_id: int | None = None, service_id: int | None = None, status: str | None = None,
    start_date: date | None = None, end_date: date | None = None,
    sort: str = "newest", limit: int = DEFAULT_SEARCH_LIMIT, offset: int = 0,
) -> list[dict]:
    validate_access(access)
    if client_id is not None:
        if type(client_id) is not int or not 1 <= client_id <= MAX_INT_VALUE:
            raise InputValidationError("Invalid client ID")
    if service_id is not None:
        if type(service_id) is not int or not 1 <= service_id <= MAX_INT_VALUE:
            raise InputValidationError("Invalid service ID")
    _validate_visit_filters(status, start_date, end_date)
    start_date, end_date = _search_dates(start_date, end_date)
    if type(sort) is not str or sort not in VISIT_SORT_DIRECTIONS:
        raise InputValidationError("Invalid visit order")
    if type(limit) is not int or not 1 <= limit <= MAX_SEARCH_LIMIT:
        raise InputValidationError("Invalid visit limit")
    if type(offset) is not int or not 0 <= offset <= MAX_SEARCH_OFFSET:
        raise InputValidationError("Invalid visit offset")

    # Database operation. A read only search: nothing is committed.
    connection = None
    cursor = None

    try:
        connection = get_postgres_connection()
        cursor = connection.cursor()

        actor = authorize_read(cursor, access)
        owner_user_id = get_owner_filter(actor, None)

        return select_visit_summaries(
            cursor, actor["organization_id"], owner_user_id,
            client_id=client_id, service_id=service_id, status=status, start_date=start_date,
            end_date=end_date, sort=sort, limit=limit, offset=offset,
        )

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()


def get_client_visits(
    access,
    client_id: int,
    user_id: int | None = None,
    status: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    service_id: int | None = None,
) -> list[dict]:

    # A worker gets only their own visits of the client. An admin gets
    # the visits of every worker, or of the worker user_id.

    # Access validation. The user and the organization are checked in the
    # database below, in the same transaction as the rest of the operation.

    validate_access(access)

    if user_id is not None:
        validate_user_id(user_id)

    # Client ID validation
    # Visits of archived clients are returned too, so history is kept.

    if type(client_id) is not int:
        raise InputValidationError("Client ID must be an integer")

    if client_id <= 0:
        raise InputValidationError("Client ID must be positive")

    if service_id is not None:
        if type(service_id) is not int or not 1 <= service_id <= MAX_INT_VALUE:
            raise InputValidationError("Invalid service ID")

    _validate_visit_filters(status, start_date, end_date)

    filters = {}

    if service_id is not None:
        filters["service_id"] = service_id

    if status is not None:
        filters["status"] = status

    if start_date is not None:
        filters["start_date"] = start_date

    if end_date is not None:
        filters["end_date"] = end_date

    # Database operation

    connection = None
    cursor = None

    try:
        connection = get_postgres_connection()
        cursor = connection.cursor()

        actor = authorize_read(cursor, access)
        owner_user_id = get_owner_filter(actor, user_id)

        visits = select_client_visits(
            cursor,
            actor["organization_id"],
            client_id,
            owner_user_id,
            **filters
        )

        return visits

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()


def get_planned_visits(access, user_id: int | None = None) -> list[dict]:

    # All planned visits, also the ones left in past weeks, so that
    # they can be noticed later. A worker gets only their own visits, an
    # admin the visits of every worker, or of the worker user_id.

    # Access validation. The user and the organization are checked in the
    # database below, in the same transaction as the rest of the operation.

    validate_access(access)

    if user_id is not None:
        validate_user_id(user_id)

    connection = None
    cursor = None

    try:
        connection = get_postgres_connection()
        cursor = connection.cursor()

        actor = authorize_read(cursor, access)
        require_business_profile(actor["organization_id"], CustomerOperation.READ)
        owner_user_id = get_owner_filter(actor, user_id)

        visits = select_planned_visits(
            cursor,
            actor["organization_id"],
            owner_user_id
        )

        return visits

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()


def get_week_visits(
    access,
    week_start: date,
    user_id: int | None = None,
    include_cancelled: bool = False
) -> list[dict]:

    # A worker gets only their own visits, an admin the visits of every
    # worker, or of the worker user_id.

    # Access validation. The user and the organization are checked in the
    # database below, in the same transaction as the rest of the operation.

    validate_access(access)

    if user_id is not None:
        validate_user_id(user_id)

    # Week start validation
    # A datetime is also a date in Python, so type() is used to reject it.

    if type(week_start) is not date:
        raise ValueError("Week start must be a date")

    if week_start.weekday() != 0:
        raise ValueError("Week start must be a Monday")

    next_week_start = week_start + timedelta(days=7)

    # Limits of the local week in UTC. The week starts on Monday at
    # 00.00 in Helsinki. A week with a daylight saving time change is
    # not exactly 168 hours long, so both limits are converted separately.
    local_week_start = datetime(
        week_start.year,
        week_start.month,
        week_start.day,
        tzinfo=LOCAL_TIMEZONE
    )

    local_next_week_start = datetime(
        next_week_start.year,
        next_week_start.month,
        next_week_start.day,
        tzinfo=LOCAL_TIMEZONE
    )

    week_start_utc = local_week_start.astimezone(timezone.utc)
    week_start_utc = week_start_utc.replace(tzinfo=None)

    next_week_start_utc = local_next_week_start.astimezone(timezone.utc)
    next_week_start_utc = next_week_start_utc.replace(tzinfo=None)

    # Database operation

    connection = None
    cursor = None

    try:
        connection = get_postgres_connection()
        cursor = connection.cursor()

        actor = authorize_read(cursor, access)
        require_business_profile(actor["organization_id"], CustomerOperation.READ)
        owner_user_id = get_owner_filter(actor, user_id)

        # Cancelled visits are asked for only when they are needed.
        options = {}

        if include_cancelled:
            options["include_cancelled"] = True

        visits = select_week_visits(
            cursor,
            actor["organization_id"],
            week_start,
            next_week_start,
            week_start_utc,
            next_week_start_utc,
            owner_user_id,
            **options
        )

        return visits

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()


def resolve_planned_schedule(visit: dict, changes: dict) -> tuple:

    # Starts from the stored schedule and applies the changes. The exact
    # time decides the day, and the day decides the week. Nothing is
    # changed silently: conflicting values raise InputValidationError.
    # Returns (planned_week, planned_date, planned_at).

    planned_week = visit["planned_week"]
    planned_date = visit["planned_date"]
    planned_at = visit["planned_at"]

    if "planned_at" in changes and changes["planned_at"] is not None:

        # A new exact time: the day and the week follow it.
        new_time = changes["planned_at"]
        local_date = new_time.astimezone(LOCAL_TIMEZONE).date()

        if "planned_date" in changes and changes["planned_date"] != local_date:
            raise InputValidationError("Planned date does not match planned time")

        planned_at = new_time.astimezone(timezone.utc)
        planned_at = planned_at.replace(tzinfo=None, microsecond=0)
        planned_date = local_date

        week_start = planned_date - timedelta(days=planned_date.weekday())

        if "planned_week" in changes and changes["planned_week"] != week_start:
            raise InputValidationError("Planned week does not match planned time")

        planned_week = week_start

    elif "planned_date" in changes and changes["planned_date"] is not None:

        # A new day: the old exact time would be on another day,
        # so it must be changed or cleared in the same update.
        new_date = changes["planned_date"]

        if "planned_at" in changes:
            planned_at = None

        if planned_at is not None and new_date != planned_date:
            raise InputValidationError("Change or clear the planned time with the date")

        planned_date = new_date

        week_start = planned_date - timedelta(days=planned_date.weekday())

        if "planned_week" in changes and changes["planned_week"] != week_start:
            raise InputValidationError("Planned week does not match planned date")

        planned_week = week_start

    else:

        # Only clearing the time or the day, or changing the week.
        if "planned_at" in changes:
            planned_at = None

        if "planned_date" in changes:

            if planned_at is not None:
                raise InputValidationError("Clear the planned time with the date")

            planned_date = None

        if "planned_week" in changes:
            planned_week = changes["planned_week"]

            if planned_date is not None:
                week_start = planned_date - timedelta(days=planned_date.weekday())

                if planned_week != week_start:
                    raise InputValidationError("Planned week does not match planned date")

    if planned_week is None:
        raise InputValidationError("Planned week, date or time is required")

    return planned_week, planned_date, planned_at


def _validate_visit_changes(changes: dict) -> dict:

    # Changes validation
    # Client, status and completed fields cannot be changed here.

    if not isinstance(changes, dict):
        raise InputValidationError("Changes must be a dictionary")

    if not changes:
        raise InputValidationError("No fields to update")

    for field in changes:
        if field not in ALLOWED_FIELDS:
            raise InputValidationError("Invalid visit field")

    validated_changes = {}

    # Service ID validation
    # The service foreign key checks that the service exists.

    if "service_id" in changes:
        service_id = changes["service_id"]

        if type(service_id) is not int:
            raise InputValidationError("Service ID must be an integer")

        if service_id <= 0:
            raise InputValidationError("Service ID must be positive")

        validated_changes["service_id"] = service_id

    # Priority validation: 1 = urgent, 2 = normal, 3 = low

    if "priority" in changes:
        priority = changes["priority"]

        if type(priority) is not int:
            raise InputValidationError("Priority must be an integer")

        if priority < 1 or priority > 3:
            raise InputValidationError("Priority must be between 1 and 3")

        validated_changes["priority"] = priority

    # Planned duration and description validation

    if "planned_duration_minutes" in changes:
        validated_changes["planned_duration_minutes"] = validate_duration_minutes(
            changes["planned_duration_minutes"]
        )

    if "description" in changes:
        validated_changes["description"] = validate_description(
            changes["description"]
        )

    return validated_changes


def _validate_visit_schedule_changes(changes: dict) -> None:
    # None clears a value. How the values fit together is checked
    # against the stored visit below.

    if "planned_week" in changes:
        planned_week = changes["planned_week"]

        if planned_week is not None:

            if type(planned_week) is not date:
                raise InputValidationError("Planned week must be a date")

            if planned_week.weekday() != 0:
                raise InputValidationError("Planned week must be a Monday")

    if "planned_date" in changes:
        planned_date = changes["planned_date"]

        if planned_date is not None and type(planned_date) is not date:
            raise InputValidationError("Planned date must be a date")

    if "planned_at" in changes:
        planned_at = changes["planned_at"]

        if planned_at is not None:

            if not isinstance(planned_at, datetime):
                raise InputValidationError("Planned time must be a datetime")

            if planned_at.tzinfo is None or planned_at.utcoffset() is None:
                raise InputValidationError("Planned time must include a time zone")

            # A time at the very edge of the supported years cannot be
            # converted.
            try:
                planned_at.astimezone(LOCAL_TIMEZONE)
                planned_at.astimezone(timezone.utc)
            except OverflowError as error:
                raise InputValidationError("Planned time is out of range") from error


def update_visit(access, visit_id: int, changes: dict) -> bool:

    # A worker may update only their own visits. The worker of a visit is
    # not one of ALLOWED_FIELDS: change_visit_worker() changes it.
    validate_access(access)

    if type(visit_id) is not int:
        raise InputValidationError("Visit ID must be an integer")

    if visit_id <= 0:
        raise InputValidationError("Visit ID must be positive")

    validated_changes = _validate_visit_changes(changes)
    _validate_visit_schedule_changes(changes)

    schedule_changed = False

    if "planned_week" in changes or "planned_date" in changes:
        schedule_changed = True

    if "planned_at" in changes:
        schedule_changed = True

    # Database operation

    # One unit of work (N1). run_protected_transaction runs it on a new
    # connection and runs it again from the start only after a certain
    # rollback (SQLSTATE 40001 or 40P01): authorize_write first, then the
    # work. No value of a failed attempt is used by the next one, and an
    # unknown commit result is never retried.
    def work(cursor):
        # A copy for this attempt: the schedule of a failed attempt is never
        # kept in the validated changes.
        attempt_changes = dict(validated_changes)

        actor = authorize_write(cursor, access)
        if attempt_changes.get("description") is not None:
            require_plaintext_free_text(actor["organization_id"])
        owner_user_id = get_owner_filter(actor, None)

        # The visit is read and locked before anything is calculated from
        # it, so the schedule is based on the current values and no other
        # update can change the row before this transaction ends. Another
        # worker's visit is not found.
        visit = select_visit(
            cursor,
            actor["organization_id"],
            visit_id,
            for_update=True,
            owner_user_id=owner_user_id
        )

        if visit is None:
            return False

        if visit["status"] != "planned":
            raise InputValidationError("Only planned visits can be updated")

        # All three schedule fields are saved together, so they never
        # disagree with each other.
        if schedule_changed:
            planned_week, planned_date, planned_at = resolve_planned_schedule(
                visit,
                changes
            )

            attempt_changes["planned_week"] = planned_week
            attempt_changes["planned_date"] = planned_date
            attempt_changes["planned_at"] = planned_at

        # The record function checks the status again. The row is already
        # locked by this transaction, so locking it again does not wait.
        try:
            updated = update_visit_record(
                cursor,
                actor["organization_id"],
                actor["id"],
                visit_id,
                attempt_changes
            )
        except ForeignKeyViolation as error:
            # Only a missing service is translated. Every other database
            # error is passed on unchanged.
            if error.diag.constraint_name not in VISIT_SERVICE_CONSTRAINTS:
                raise

            raise ServiceNotFoundError("Service not found") from error

        return updated

    return run_protected_transaction(get_postgres_connection, work)


def complete_visit(
    access,
    visit_id: int,
    completed_date: date | None = None,
    duration_minutes: int | None = None,
    started_at: datetime | None = None,
    ended_at: datetime | None = None,
    note: str | None = None
) -> bool:

    # Marks a planned visit as completed. The plan provides a default
    # calendar day only. Missing actual times and duration stay unknown.
    # A worker may complete only their own visits.

    # Access validation. The user and the organization are checked in the
    # database below, in the same transaction as the rest of the operation.

    validate_access(access)

    # Visit ID validation

    if type(visit_id) is not int:
        raise InputValidationError("Visit ID must be an integer")

    if visit_id <= 0:
        raise InputValidationError("Visit ID must be positive")

    # Values given by the user follow the same rules as in
    # add_completed_visit(). Times are returned in UTC.

    completed_date, duration_minutes, started_at, ended_at = validate_completed_times(
        completed_date,
        duration_minutes,
        started_at,
        ended_at
    )

    note = validate_optional_note(note)

    # Database operation

    # One unit of work (N1). run_protected_transaction runs it on a new
    # connection and runs it again from the start only after a certain
    # rollback (SQLSTATE 40001 or 40P01): authorize_write first, then the
    # work. No value of a failed attempt is used by the next one, and an
    # unknown commit result is never retried.
    def work(cursor):
        actor = authorize_write(cursor, access)
        if note is not None:
            require_plaintext_free_text(actor["organization_id"])
        owner_user_id = get_owner_filter(actor, None)

        # Lock the visit so its status and worker stay fixed until commit.
        # Another worker's visit is not found.
        visit = select_visit(
            cursor,
            actor["organization_id"],
            visit_id,
            for_update=True,
            owner_user_id=owner_user_id
        )

        if visit is None:
            return False

        if visit["status"] != "planned":
            raise InputValidationError("Only planned visits can be completed")

        # Default day: the planned day, then the day of the planned time,
        # and for a visit planned only for a week, today.

        # A local name: the day chosen in one attempt is never used by the
        # next one, which reads the visit again.
        visit_completed_date = completed_date
        if visit_completed_date is None:
            today = datetime.now(LOCAL_TIMEZONE).date()

            if visit["planned_date"] is not None:
                visit_completed_date = visit["planned_date"]
            elif visit["planned_at"] is not None:
                planned_at = visit["planned_at"].replace(tzinfo=timezone.utc)
                visit_completed_date = planned_at.astimezone(LOCAL_TIMEZONE).date()
            else:
                visit_completed_date = today

            if visit_completed_date > today:
                raise InputValidationError("Completed date cannot be in the future")

        completed = complete_visit_record(
            cursor,
            actor["organization_id"],
            actor["id"],
            visit_id,
            visit_completed_date,
            duration_minutes,
            started_at,
            ended_at
        )

        # The note is added only after a successful completion, in the
        # same transaction as the status change.
        if completed and note is not None:
            insert_visit_note(
                cursor,
                actor["organization_id"],
                actor["id"],
                visit_id,
                note
            )

        return completed

    return run_protected_transaction(get_postgres_connection, work)


def cancel_visit(access, visit_id: int) -> bool:

    # A cancelled visit is not deleted. Only its status changes, so it
    # stays in the client's history. A worker may cancel only their own
    # visits.

    # Access validation. The user and the organization are checked in the
    # database below, in the same transaction as the rest of the operation.

    validate_access(access)

    # Visit ID validation

    if type(visit_id) is not int:
        raise InputValidationError("Visit ID must be an integer")

    if visit_id <= 0:
        raise InputValidationError("Visit ID must be positive")

    # Database operation
    # The record function locks the row, checks the worker and that the
    # visit is planned, and changes the status in the same transaction.

    # One unit of work (N1). run_protected_transaction runs it on a new
    # connection and runs it again from the start only after a certain
    # rollback (SQLSTATE 40001 or 40P01): authorize_write first, then the
    # work. No value of a failed attempt is used by the next one, and an
    # unknown commit result is never retried.
    def work(cursor):
        actor = authorize_write(cursor, access)
        owner_user_id = get_owner_filter(actor, None)

        # The record function raises ValueError only when the status of
        # the visit does not allow cancelling it.
        try:
            cancelled = cancel_visit_record(
                cursor,
                actor["organization_id"],
                actor["id"],
                visit_id,
                owner_user_id
            )
        except ValueError as error:
            raise InputValidationError(str(error)) from error

        return cancelled

    return run_protected_transaction(get_postgres_connection, work)


def change_visit_worker(access, visit_id: int, user_id: int) -> bool:

    # Gives a planned visit to another worker. Only an admin may do this,
    # and only while the visit is planned: the worker of a completed or
    # cancelled visit never changes. The role is read from the database.
    # The database itself cannot check the role, because the application
    # uses one shared database account.
    #
    # The creator of the visit and the user_id of its expenses do not
    # change. Returns False if the visit does not exist.

    # Access, visit and worker ID validation

    validate_access(access)

    if type(visit_id) is not int:
        raise InputValidationError("Visit ID must be an integer")

    if visit_id <= 0:
        raise InputValidationError("Visit ID must be positive")

    try:
        validate_user_id(user_id)
    except ValueError as error:
        raise InvalidTargetUserError(str(error)) from error

    # Database operation

    # One unit of work (N1). run_protected_transaction runs it on a new
    # connection and runs it again from the start only after a certain
    # rollback (SQLSTATE 40001 or 40P01): authorize_write first, then the
    # work. No value of a failed attempt is used by the next one, and an
    # unknown commit result is never retried.
    def work(cursor):
        # The users are checked first, then the visit row is locked, as
        # in the other visit functions.
        actor = authorize_write(cursor, access)

        if not is_admin(actor):
            raise AdminRequiredError("Only an admin can change the worker of a visit")

        # The actor is already checked, so these errors are about the new
        # worker and must not look like a failed login of the actor.
        try:
            worker_id = resolve_owner_id(cursor, actor, user_id)
        except (UserNotFoundError, InactiveUserError, InvalidUserRoleError) as error:
            raise InvalidTargetUserError(str(error)) from error

        # The status is checked from the locked row. A completion that
        # started earlier has to finish first, and a completion that
        # starts later waits until this transaction ends.
        visit = select_visit(
            cursor,
            actor["organization_id"],
            visit_id,
            for_update=True
        )

        if visit is None:
            return False

        if visit["status"] != "planned":
            raise InputValidationError("Only the worker of a planned visit can be changed")

        changed = update_visit_worker_record(
            cursor,
            actor["organization_id"],
            actor["id"],
            visit_id,
            worker_id
        )

        return changed

    return run_protected_transaction(get_postgres_connection, work)
