"""Append one idempotent account-document acknowledgement event."""

from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement
from carelog.security.acceptance_events import AcceptanceEvent


def insert_acceptance_event(cursor: Cursor, event: AcceptanceEvent) -> int:
    """Insert an event without committing; exact replay returns its existing id.

    Reusing the invitation/document/action key with different event data is
    rejected. The caller owns the transaction and user identity binding.
    """
    if type(event) is not AcceptanceEvent:
        raise ValueError("invalid document acknowledgement event")
    execute_auth_statement(
        cursor,
        """
        INSERT INTO account_document_events (
            user_id, invitation_id, document_type, document_version_id,
            document_sha256, event_type
        )
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (invitation_id, document_type, event_type) DO NOTHING
        RETURNING id
        """,
        (
            event.user_id,
            event.invitation_id,
            event.document_type,
            event.document_version_id,
            event.document_sha256,
            event.event_type,
        ),
    )
    row = cursor.fetchone()
    if row is not None:
        return row[0]

    execute_auth_statement(
        cursor,
        """
        SELECT id, user_id, document_version_id, document_sha256
        FROM account_document_events
        WHERE invitation_id = %s
          AND document_type = %s
          AND event_type = %s
        """,
        (event.invitation_id, event.document_type, event.event_type),
    )
    stored = cursor.fetchone()
    if stored is None:
        raise ValueError("document acknowledgement event unavailable")
    if stored[1] != event.user_id:
        raise ValueError("document acknowledgement event conflict")
    if stored[2] != event.document_version_id:
        raise ValueError("document acknowledgement event conflict")
    if stored[3] != event.document_sha256:
        raise ValueError("document acknowledgement event conflict")
    return stored[0]
