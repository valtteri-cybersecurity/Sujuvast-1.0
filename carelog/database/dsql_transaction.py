"""Whole-transaction OCC retries. No default connection or engine fallback."""

import sys

import psycopg

from carelog.database.repositories.auth_statement import AuthStatementError


class CommitOutcomeUnknown(Exception):
    """The operation must be reconciled, never replayed automatically."""


def run_transaction(connect, authorize, work):
    """Both callbacks must use only this cursor, with no external side effects."""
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
                connection.rollback()
                if error.sqlstate != "40001" or attempt == 2:
                    raise
                continue
            except Exception:
                connection.rollback()
                raise
            try:
                connection.commit()
            except psycopg.errors.SerializationFailure:
                connection.rollback()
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
