from decimal import Decimal

from carelog.database.postgres_connection import get_postgres_connection
from carelog.database.repositories.insert_service import insert_service
from carelog.database.repositories.select_service import select_service
from carelog.database.repositories.select_services import select_services
from carelog.database.repositories.update_service import (
    ALLOWED_FIELDS,
    update_service_record,
)
from carelog.services.price_validation import validate_price
from carelog.services.authorization import run_protected_transaction
from carelog.services.authorization import authorize_read, authorize_write, validate_access
from carelog.services.user_validation import is_admin
from carelog.services.text_validation import reject_null_character
from carelog.services.exceptions import InputValidationError, AdminRequiredError


def add_service(
    access,
    name: str,
    description: str | None = None,
    default_hourly_rate: Decimal | int | float | None = None
) -> int:

    # Access validation. The user and the organization are checked in the
    # database below, in the same transaction as the rest of the operation.

    validate_access(access)

    # Name validation

    if not isinstance(name, str):
        raise InputValidationError("Service name must be a string")

    reject_null_character(name, "Service name")

    name = name.strip()

    if not name:
        raise InputValidationError("Service name cannot be empty")

    if len(name) > 150:
        raise InputValidationError("Service name cannot exceed 150 characters")

    # Description validation

    if description is not None:

        if not isinstance(description, str):
            raise InputValidationError("Description must be a string")

        reject_null_character(description, "Description")

        description = description.strip()

        if not description:
            description = None

        # CareLog's own upper limit, 65535 bytes. A PostgreSQL TEXT
        # column itself has no practical size limit.
        elif len(description.encode("utf-8")) > 65535:
            raise InputValidationError("Description is too long")

    # Hourly rate validation

    default_hourly_rate = validate_price(default_hourly_rate, "Hourly rate")

    # Database operation

    # One unit of work (N1). run_protected_transaction runs it on a new
    # connection and runs it again from the start only after a certain
    # rollback (SQLSTATE 40001 or 40P01): authorize_write first, then the
    # work. No value of a failed attempt is used by the next one, and an
    # unknown commit result is never retried.
    def work(cursor):
        actor = authorize_write(cursor, access)

        if not is_admin(actor):
            raise AdminRequiredError("Only an admin can create services")
        

        service_id = insert_service(
            cursor,
            actor["organization_id"],
            actor["id"],
            name,
            description,
            default_hourly_rate
        )

        return service_id

    return run_protected_transaction(get_postgres_connection, work)


def get_service(access, service_id: int) -> dict | None:

    # Services and their prices are shared: every active admin and
    # worker may read them. The actor is validated before the database
    # is opened, and checked in the database before any service data is
    # read.

    # Access validation

    validate_access(access)

    # Service ID validation

    if type(service_id) is not int:
        raise ValueError("Service ID must be an integer")

    if service_id <= 0:
        raise ValueError("Service ID must be positive")

    # Database operation

    connection = None
    cursor = None

    try:
        connection = get_postgres_connection()
        cursor = connection.cursor()

        # Authorization, with the same cursor as the read below

        actor = authorize_read(cursor, access)

        service = select_service(cursor, actor["organization_id"], service_id)

        return service

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()



def get_services(access) -> list[dict]:

    # Services are shared: every active admin and worker may read them.

    # Access validation

    validate_access(access)

    connection = None
    cursor = None

    try:
        connection = get_postgres_connection()
        cursor = connection.cursor()

        # Authorization, with the same cursor as the read below

        actor = authorize_read(cursor, access)

        services = select_services(cursor, actor["organization_id"])

        return services

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()



def update_service(access, service_id: int, changes: dict) -> bool:

    # Access validation. The user and the organization are checked in the
    # database below, in the same transaction as the rest of the operation.

    validate_access(access)

    # Service ID validation

    if type(service_id) is not int:
        raise ValueError("Service ID must be an integer")

    if service_id <= 0:
        raise ValueError("Service ID must be positive")

    # Changes validation

    if not isinstance(changes, dict):
        raise InputValidationError("Changes must be a dictionary")

    if not changes:
        raise InputValidationError("No fields to update")

    validated_changes = {}

    for field, value in changes.items():

        if field not in ALLOWED_FIELDS:
            raise InputValidationError("Invalid service field")

        # Name validation

        if field == "name":

            if not isinstance(value, str):
                raise InputValidationError("Service name must be a string")

            reject_null_character(value, "Service name")

            value = value.strip()

            if not value:
                raise InputValidationError("Service name cannot be empty")

            if len(value) > 150:
                raise InputValidationError("Service name cannot exceed 150 characters")

            validated_changes[field] = value
            continue

        # Description validation

        if field == "description":

            if value is not None:

                if not isinstance(value, str):
                    raise InputValidationError("Description must be a string")

                reject_null_character(value, "Description")

                value = value.strip()

                if not value:
                    value = None

                # CareLog's own upper limit, as in add_service()
                elif len(value.encode("utf-8")) > 65535:
                    raise InputValidationError("Description is too long")

            validated_changes[field] = value
            continue

        # Hourly rate validation

        if field == "default_hourly_rate":
            validated_changes[field] = validate_price(value, "Hourly rate")
            continue

    # Database operation

    # One unit of work (N1). run_protected_transaction runs it on a new
    # connection and runs it again from the start only after a certain
    # rollback (SQLSTATE 40001 or 40P01): authorize_write first, then the
    # work. No value of a failed attempt is used by the next one, and an
    # unknown commit result is never retried.
    def work(cursor):
        actor = authorize_write(cursor, access)

        if "default_hourly_rate" in validated_changes and not is_admin(actor):
            raise AdminRequiredError("Only an admin can change the hourly rate")

        updated = update_service_record(
            cursor,
            actor["organization_id"],
            actor["id"],
            service_id,
            validated_changes
        )

        return updated

    return run_protected_transaction(get_postgres_connection, work)
