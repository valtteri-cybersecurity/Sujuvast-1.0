from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def consume_recovery_code(
    cursor: Cursor,
    code_digest: bytes,
    user_id: int,
    material_version: int
) -> int | None:

    # Used by the "auth" and "recovery" database capabilities.
    # ONE statement uses up a recovery code: the digest belongs to a code of
    # this user, the set of the code has no revocation marker (a newer set
    # revokes the older ones), the set was made with the recovery digest key
    # of the given material version AND that version is the current one of
    # the database, and the account is active. A set of any other version
    # fails closed: it counts as revoked (a rotation of the key revokes every
    # set, and the version also protects against a lost marker, for example
    # after a restore). The consumption
    # marker has a unique constraint, so a code can be used only once, also
    # when two requests send it at the same moment: the second one waits for
    # the first and then inserts nothing. A marker can never be removed.
    # The statement reads the revocation markers in its own snapshot, so a
    # set that is revoked by a transaction that commits at the same moment can
    # still give this one code. It is one more use of a code that was valid
    # a moment before, never a second use of any code.
    # Returns the id of the used code, or None if any check failed.
    execute_auth_statement(
        cursor,
        """
        INSERT INTO mfa_recovery_code_consumptions (code_id)
        SELECT c.id
        FROM mfa_recovery_codes AS c
        JOIN mfa_recovery_sets AS s
          ON s.id = c.set_id
        WHERE c.code_digest = %s
          AND c.user_id = %s
          AND s.material_version = %s
          AND s.material_version = (
              SELECT MAX(k.material_version)
              FROM recovery_digest_keys AS k
          )
          AND NOT EXISTS (
              SELECT 1
              FROM mfa_recovery_set_revocations AS r
              WHERE r.set_id = c.set_id
          )
          AND EXISTS (
              SELECT 1
              FROM users AS u
              WHERE u.id = c.user_id
                AND u.is_active
          )
        ON CONFLICT (code_id) DO NOTHING
        RETURNING code_id
        """,
        (code_digest, user_id, material_version)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return result[0]
