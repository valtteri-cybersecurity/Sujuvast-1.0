"""Whole-transaction OCC retries. No default connection or engine fallback."""

import sys

import psycopg

from carelog.config.errors import DatabaseConnectionError
from carelog.database.database_settings import ENGINE_DSQL
from carelog.database.postgres_connection import get_database_engine
from carelog.database.repositories.auth_statement import AuthStatementError


class CommitOutcomeUnknown(Exception):
    """The operation must be reconciled, never replayed automatically."""


def run_transaction(connect, authorize, work):
    """Both callbacks must use only this cursor, with no external side effects."""
    try:
        engine = get_database_engine()
    except (ValueError, OSError):
        raise DatabaseConnectionError("Database is unavailable") from None
    if engine != ENGINE_DSQL:
        raise DatabaseConnectionError("Database is unavailable")

    for attempt in range(3):
        connection = connect()
        try:
            if connection.autocommit is not False:
                raise ValueError("Explicit DSQL transaction required")
            try:
                with connection.cursor() as cursor:
                    context = authorize(cursor)
                    result = work(cursor, context)
            except (psycopg.Error, AuthStatementError) as error:
                _rollback_quietly(connection)
                if error.sqlstate != "40001" or attempt == 2:
                    raise
                continue
            except Exception:
                _rollback_quietly(connection)
                raise
            try:
                connection.commit()
            except psycopg.errors.SerializationFailure:
                _rollback_quietly(connection)
                if attempt == 2:
                    raise
                continue
            except Exception:
                # A socket loss, timeout or indeterminate reply cannot prove
                # that the database rolled back. Do not retain driver details.
                pass
            else:
                return result
            raise CommitOutcomeUnknown("DSQL commit outcome unknown")
        finally:
            pending = sys.exception()
            try:
                connection.close()
            except Exception:
                if pending is None:
                    # A close failure after a confirmed commit must not
                    # become an invitation to replay successful work.
                    raise CommitOutcomeUnknown("DSQL connection cleanup failed") from None


def _rollback_quietly(connection):
    """Keep the original outcome when rollback cannot reach the server."""
    try:
        connection.rollback()
    except psycopg.Error:
        return
