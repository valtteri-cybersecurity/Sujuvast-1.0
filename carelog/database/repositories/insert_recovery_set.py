from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def insert_recovery_set(
    cursor: Cursor,
    user_id: int,
    code_count: int,
    material_version: int
) -> tuple[int, int] | None:

    # Used by the "auth_state" database capability (the recovery sets moved
    # from the "mfa" capability in SEC-V1-04). The first set of an activation
    # is stored by carelog_definer.complete_account_activation (v024).
    # ONE statement adds a new recovery code set for the user (a fresh, strong
    # session of an active account has been validated by the service). The
    # set gets the next sequence number of the user and the material version
    # of the recovery digest key that made its digests: the caller wrote the
    # platform guard and checked that this version is the current one in the
    # same transaction (see lock_platform_guard and
    # select_current_recovery_key_version), so no set is ever written under a
    # key that a rotation has replaced. Two concurrent
    # statements compute the same number, so the unique constraint on
    # (user, sequence) lets only one of them insert: a user never gets two
    # sets from a race.
    # Returns (set id, sequence), or None if a concurrent statement was first.
    execute_auth_statement(
        cursor,
        """
        INSERT INTO mfa_recovery_sets (user_id, sequence, code_count, material_version)
        SELECT %s, n.next_sequence, %s, %s
        FROM (
            SELECT COALESCE(MAX(s.sequence), 0) + 1 AS next_sequence
            FROM mfa_recovery_sets AS s
            WHERE s.user_id = %s
        ) AS n
        ON CONFLICT DO NOTHING
        RETURNING id, sequence
        """,
        (user_id, code_count, material_version, user_id)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return (result[0], result[1])
