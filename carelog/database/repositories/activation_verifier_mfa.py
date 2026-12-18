"""Parameterized calls to the candidate's bound activation MFA operations."""

from datetime import datetime
from datetime import timezone

from psycopg import Cursor

from carelog.database.repositories.auth_statement import AuthStatementError
from carelog.database.repositories.auth_statement import execute_auth_statement


def start_activation_enrollment(
    cursor: Cursor, token: bytes, authenticator_id: int, envelope: object
) -> object:
    execute_auth_statement(
        cursor,
        """
        SELECT carelog_definer.start_activation_enrollment(
            %s::bytea, %s::bigint, %s::integer, %s::bytea, %s::text,
            %s::text, %s::integer, %s::bytea, %s::bytea
        )
        """,
        (
            token, authenticator_id, envelope.aad_version, envelope.dek_id,
            envelope.wrapped.provider_id, envelope.wrapped.kek_id,
            envelope.wrapped.kek_version, envelope.wrapped.wrapped_key, envelope.payload,
        ),
    )
    row = cursor.fetchone()
    if row is None or len(row) != 1:
        raise AuthStatementError(None)
    if row[0] is None:
        return None
    if type(row[0]) is not datetime or row[0] == datetime.min:
        raise AuthStatementError(None)
    return row[0].replace(tzinfo=timezone.utc)


def read_activation_authenticator(
    cursor: Cursor, token: bytes, authenticator_id: int
) -> dict | None:
    execute_auth_statement(
        cursor,
        "SELECT carelog_definer.read_activation_authenticator(%s::bytea, %s::bigint)",
        (token, authenticator_id),
    )
    row = cursor.fetchone()
    if row is None or row[0] is None:
        return None
    stored = row[0]
    for column in ("dek_id", "wrapped_key", "payload"):
        stored[column] = bytes.fromhex(stored[column])
    return stored


def complete_verified_activation(
    cursor: Cursor,
    token: bytes,
    authenticator_id: int,
    authenticator_version: int,
    time_step: int,
    material_version: int,
    code_digests: list[bytes],
) -> int | None:
    execute_auth_statement(
        cursor,
        """
        SELECT carelog_definer.complete_verified_activation(
            %s::bytea, %s::bigint, %s::integer, %s::bigint, %s::integer, %s::bytea[]
        )
        """,
        (token, authenticator_id, authenticator_version, time_step, material_version, code_digests),
    )
    row = cursor.fetchone()
    if row is None or len(row) != 1:
        raise AuthStatementError(None)
    if row[0] is not None and (type(row[0]) is not int or row[0] < 1):
        raise AuthStatementError(None)
    return row[0]
