from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def revoke_all_recovery_sets(cursor: Cursor) -> int:

    # Used by the "operator" database capability, in the transaction that
    # provisions a NEW material version of the recovery digest key (an
    # incident command). Every recovery code set of every account gets a
    # revocation marker, because the old digests cannot be checked with the
    # new key. An authenticator is never touched: the people regenerate their
    # codes with a step-up proof. A set that is revoked already inserts
    # nothing.
    # Returns the number of sets that were revoked.
    execute_auth_statement(
        cursor,
        """
        INSERT INTO mfa_recovery_set_revocations (set_id)
        SELECT s.id
        FROM mfa_recovery_sets AS s
        WHERE NOT EXISTS (
            SELECT 1
            FROM mfa_recovery_set_revocations AS r
            WHERE r.set_id = s.id
        )
        ON CONFLICT (set_id) DO NOTHING
        """,
        ()
    )

    return cursor.rowcount
