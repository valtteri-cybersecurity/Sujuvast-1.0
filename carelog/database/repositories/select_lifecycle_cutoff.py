from datetime import datetime

from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def select_lifecycle_cutoff(cursor: Cursor, retention_seconds: int) -> datetime:

    # Used by the "auth_maintenance" database capability. Returns the time
    # that lies retention_seconds before NOW ACCORDING TO THE DATABASE CLOCK
    # (UTC, without a zone, like every stored expiry time). The retention
    # cutoff of the cleanup comes from here and not from the clock of the
    # machine that runs the job, so a wrong clock of that machine can never
    # make the job remove a record that is still within its retention. The
    # statement reads no table, so it needs no privilege.
    execute_auth_statement(
        cursor,
        """
        SELECT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
               - (%s * INTERVAL '1 second')
        """,
        (retention_seconds,)
    )

    return cursor.fetchone()[0]
