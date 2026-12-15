"""Read document acknowledgement history for one trusted user id."""

from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def select_acceptance_events_for_user(cursor: Cursor, user_id: int) -> list[dict]:
    if type(user_id) is not int or user_id < 1:
        raise ValueError("invalid user id")
    execute_auth_statement(
        cursor,
        """
        SELECT id, user_id, invitation_id, document_type, document_version_id,
               document_sha256, event_type, occurred_at
        FROM account_document_events
        WHERE user_id = %s
        ORDER BY id
        """,
        (user_id,),
    )
    rows = cursor.fetchall()
    result = []
    for row in rows:
        result.append(
            {
                "id": row[0],
                "user_id": row[1],
                "invitation_id": row[2],
                "document_type": row[3],
                "document_version_id": row[4],
                "document_sha256": row[5],
                "event_type": row[6],
                "occurred_at": row[7],
            }
        )
    return result
