from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement

# A fixed message: the refused value never appears in it.
BATCH_SIZE_ERROR = "batch_size must be an int of at least 1"

# F36 (Aurora DSQL): at most 3,000 changed rows per transaction, cascaded
# rows included until probe T-LIM-01 shows otherwise. Worst case rows:
#   step-up proof of an expired session   2 (proof, consumption); removed
#                                           first and explicitly, because a
#                                           session can have many proofs
#   session                               2 (session, revocation marker)
#   one-time token                        2 (token, consumption)
# The batch size can only lower these caps. One call: 500 + 300 + 300 rows.
STEP_UP_DRAIN_LIMIT = 250
SESSION_LIMIT = 150
ONE_TIME_TOKEN_LIMIT = 150


def capped(batch_size: int, cap: int) -> int:
    # The limit of one statement: the batch size, never above the cap.
    if batch_size < cap:
        return batch_size
    return cap


def delete_expired_auth_records(cursor: Cursor, batch_size: int) -> dict:

    # Used by the "auth_maintenance" database capability.
    # Removes the sessions and one-time tokens whose expiry time has
    # passed according to the database clock, at most batch_size rows of
    # each kind (the oldest ids first), so every run works in a bounded
    # transaction (F36). batch_size is required: there is no unbounded run.
    # A value that is not an int of at least 1 is refused before any
    # statement is sent.
    # Compare the exact type, because True would otherwise be equal to 1.
    if type(batch_size) is not int:
        raise ValueError(BATCH_SIZE_ERROR)
    if batch_size < 1:
        raise ValueError(BATCH_SIZE_ERROR)

    # F36: the step-up proofs of expired sessions go first, in a bounded
    # batch, and a session is removed only when none of its proofs is left.
    # A proof of a session that has not expired is never matched.
    execute_auth_statement(
        cursor,
        """
        DELETE FROM step_up_proofs
        WHERE id IN (
            SELECT p.id
            FROM step_up_proofs AS p
            JOIN sessions AS s
              ON s.id = p.session_id
            WHERE s.expires_at <= (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
            ORDER BY p.id
            LIMIT %s
        )
        """,
        (capped(batch_size, STEP_UP_DRAIN_LIMIT),)
    )

    execute_auth_statement(
        cursor,
        """
        DELETE FROM sessions
        WHERE id IN (
            SELECT s.id
            FROM sessions AS s
            WHERE s.expires_at <= (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
              AND NOT EXISTS (
                  SELECT 1
                  FROM step_up_proofs AS p
                  WHERE p.session_id = s.id
              )
            ORDER BY s.id
            LIMIT %s
        )
        """,
        (capped(batch_size, SESSION_LIMIT),)
    )

    deleted_sessions = cursor.rowcount

    execute_auth_statement(
        cursor,
        """
        DELETE FROM one_time_tokens
        WHERE id IN (
            SELECT id
            FROM one_time_tokens
            WHERE expires_at <= (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
            ORDER BY id
            LIMIT %s
        )
        """,
        (capped(batch_size, ONE_TIME_TOKEN_LIMIT),)
    )

    deleted_tokens = cursor.rowcount

    return {
        "sessions": deleted_sessions,
        "one_time_tokens": deleted_tokens,
    }
