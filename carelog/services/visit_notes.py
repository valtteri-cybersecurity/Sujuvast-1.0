from datetime import date

from carelog.database.postgres_connection import get_postgres_connection
from carelog.database.repositories.insert_visit_note import insert_visit_note
from carelog.database.repositories.select_client_notes import select_client_notes
from carelog.database.repositories.select_visit import select_visit
from carelog.database.repositories.select_visit_note import select_visit_note
from carelog.database.repositories.select_visit_notes import select_visit_notes
from carelog.database.repositories.select_visit_note_history import select_visit_note_history
from carelog.database.repositories.update_visit_note import update_visit_note_record
from carelog.services.profile_gate import require_plaintext_free_text
from carelog.services.exceptions import InputValidationError, VisitNotFoundError
from carelog.services.authorization import run_protected_transaction
from carelog.services.authorization import authorize_read, authorize_write, validate_access
from carelog.services.user_validation import get_owner_filter
from carelog.services.text_validation import reject_null_character


def validate_note_content(content: str) -> str:

    # Error messages never contain the note itself, because notes can
    # hold sensitive information about the client.

    if not isinstance(content, str):
        raise InputValidationError("Note content must be a string")

    reject_null_character(content, "Note content")

    # strip() removes spaces, tabs and line breaks only from the edges.
    # Line breaks inside the text are kept.
    content = content.strip()

    if not content:
        raise InputValidationError("Note content cannot be empty")

    # CareLog's own upper limit, 65535 bytes. A PostgreSQL TEXT column
    # itself has no practical size limit.
    try:
        encoded_content = content.encode("utf-8")
    except UnicodeEncodeError as error:
        raise InputValidationError("Note content is not valid text") from error

    if len(encoded_content) > 65535:
        raise InputValidationError("Note content is too long")

    return content


def add_visit_note(access, visit_id: int, content: str) -> int:

    # A worker may add notes only to their own visits, an admin to the
    # visits of every worker.

    # Access validation. The user and the organization are checked in the
    # database below, in the same transaction as the rest of the operation.

    validate_access(access)

    # Visit ID validation
    # A note can be added to a visit in any status.

    if type(visit_id) is not int:
        raise InputValidationError("Visit ID must be an integer")

    if visit_id <= 0:
        raise InputValidationError("Visit ID must be positive")

    # Content validation

    content = validate_note_content(content)

    # Database operation

    # One unit of work (N1). run_protected_transaction runs it on a new
    # connection and runs it again from the start only after a certain
    # rollback (SQLSTATE 40001 or 40P01): authorize_write first, then the
    # work. No value of a failed attempt is used by the next one, and an
    # unknown commit result is never retried.
    def work(cursor):
        actor = authorize_write(cursor, access)
        require_plaintext_free_text(actor["organization_id"])
        owner_user_id = get_owner_filter(actor, None)

        # The visit row is locked, so its worker cannot change before the
        # note is saved. A missing visit and another worker's visit give
        # the same error, so the other visit's existence is not revealed.
        visit = select_visit(
            cursor,
            actor["organization_id"],
            visit_id,
            for_update=True,
            owner_user_id=owner_user_id
        )

        if visit is None:
            raise VisitNotFoundError("Visit not found")

        note_id = insert_visit_note(
            cursor,
            actor["organization_id"],
            actor["id"],
            visit_id,
            content
        )

        return note_id

    return run_protected_transaction(get_postgres_connection, work)


def get_visit_notes(access, visit_id: int) -> list[dict]:

    # A worker gets the notes of their own visits only. Another worker's
    # visit gives an empty list, as a missing visit does.

    # Access validation. The user and the organization are checked in the
    # database below, in the same transaction as the rest of the operation.

    validate_access(access)

    # Visit ID validation
    # A visit that does not exist simply has no notes, so the result is
    # an empty list. Notes are returned for visits in any status.

    if type(visit_id) is not int:
        raise InputValidationError("Visit ID must be an integer")

    if visit_id <= 0:
        raise InputValidationError("Visit ID must be positive")

    # Database operation

    connection = None
    cursor = None

    try:
        connection = get_postgres_connection()
        cursor = connection.cursor()

        actor = authorize_read(cursor, access)
        owner_user_id = get_owner_filter(actor, None)

        notes = select_visit_notes(
            cursor,
            actor["organization_id"],
            visit_id,
            owner_user_id
        )

        return notes

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()


def find_visit_notes(access, visit_id: int) -> list[dict] | None:

    # The notes of a visit, oldest first. Unlike get_visit_notes(), a visit
    # without notes is told apart from a missing one: None means that the
    # visit does not exist or belongs to another worker.

    validate_access(access)

    if type(visit_id) is not int:
        raise InputValidationError("Visit ID must be an integer")

    if visit_id <= 0:
        raise InputValidationError("Visit ID must be positive")

    # Database operation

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

        if visit is None:
            return None

        return select_visit_notes(
            cursor,
            actor["organization_id"],
            visit_id,
            owner_user_id
        )

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()


def find_visit_note(access, note_id: int) -> dict | None:

    # One note. None means that the note does not exist or belongs to a
    # visit of another worker.

    validate_access(access)

    if type(note_id) is not int:
        raise InputValidationError("Note ID must be an integer")

    if note_id <= 0:
        raise InputValidationError("Note ID must be positive")

    # Database operation

    connection = None
    cursor = None

    try:
        connection = get_postgres_connection()
        cursor = connection.cursor()

        actor = authorize_read(cursor, access)
        owner_user_id = get_owner_filter(actor, None)

        return select_visit_note(
            cursor,
            actor["organization_id"],
            note_id,
            owner_user_id
        )

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()


def get_client_notes(
    access,
    client_id: int,
    start_date: date | None = None,
    end_date: date | None = None
) -> list[dict]:

    # The note history of a client, oldest first. A worker gets only the
    # notes of their own visits, an admin the notes of every visit. Notes of
    # archived clients are returned too, so history is kept. An unknown
    # client has an empty history, as with the visits of a client.

    validate_access(access)

    if type(client_id) is not int:
        raise InputValidationError("Client ID must be an integer")

    if client_id <= 0:
        raise InputValidationError("Client ID must be positive")

    # A datetime is also a date in Python, so type() is used to reject it.

    if start_date is not None and type(start_date) is not date:
        raise InputValidationError("Start date must be a date")

    if end_date is not None and type(end_date) is not date:
        raise InputValidationError("End date must be a date")

    if start_date is not None and end_date is not None:

        if start_date > end_date:
            raise InputValidationError("Start date cannot be after end date")

    # Database operation

    connection = None
    cursor = None

    try:
        connection = get_postgres_connection()
        cursor = connection.cursor()

        actor = authorize_read(cursor, access)
        owner_user_id = get_owner_filter(actor, None)

        return select_client_notes(
            cursor,
            actor["organization_id"],
            client_id,
            owner_user_id,
            start_date,
            end_date
        )

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()


def get_visit_note_history(access, note_id: int) -> list[dict]:

    # A worker gets only the history of notes of their own visits. A note
    # of another worker's visit gives an empty history, as a missing note
    # does.

    # Access validation. The user and the organization are checked in the
    # database below, in the same transaction as the rest of the operation.

    validate_access(access)

    # Note ID validation
    # The history is saved by a trigger in the database whenever the
    # content of a note changes. A note that was never edited, or does
    # not exist, has an empty history. edited_by_user_id is the user that
    # the application gave for the change.

    if type(note_id) is not int:
        raise ValueError("Note ID must be an integer")

    if note_id <= 0:
        raise ValueError("Note ID must be positive")

    # Database operation

    connection = None
    cursor = None

    try:
        connection = get_postgres_connection()
        cursor = connection.cursor()

        actor = authorize_read(cursor, access)
        owner_user_id = get_owner_filter(actor, None)

        history = select_visit_note_history(
            cursor,
            actor["organization_id"],
            note_id,
            owner_user_id
        )

        return history

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()


def update_visit_note(access, note_id: int, content: str) -> bool:

    # A worker may edit notes of their own visits only. A note of another
    # worker's visit gives False, as a missing note does. The creator of
    # the note does not change.

    # Access validation. The user and the organization are checked in the
    # database below, in the same transaction as the rest of the operation.

    validate_access(access)

    # Note ID validation
    # A note can be corrected for a visit in any status.

    if type(note_id) is not int:
        raise InputValidationError("Note ID must be an integer")

    if note_id <= 0:
        raise InputValidationError("Note ID must be positive")

    # Content validation

    content = validate_note_content(content)

    # Database operation

    # One unit of work (N1). run_protected_transaction runs it on a new
    # connection and runs it again from the start only after a certain
    # rollback (SQLSTATE 40001 or 40P01): authorize_write first, then the
    # work. No value of a failed attempt is used by the next one, and an
    # unknown commit result is never retried.
    def work(cursor):
        actor = authorize_write(cursor, access)
        require_plaintext_free_text(actor["organization_id"])
        owner_user_id = get_owner_filter(actor, None)

        # The history row is written by the trigger in this transaction,
        # so the note and its history are saved or rolled back together.
        updated = update_visit_note_record(
            cursor,
            actor["organization_id"],
            actor["id"],
            note_id,
            content,
            owner_user_id
        )

        return updated

    return run_protected_transaction(get_postgres_connection, work)
