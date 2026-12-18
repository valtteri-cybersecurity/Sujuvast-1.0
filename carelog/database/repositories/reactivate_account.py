from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def reactivate_account(cursor: Cursor, user_id: int) -> bool:

    # Used by the "operator" database capability (L6 of the life cycle). The
    # second of the two statements that move an identity to 'active'. ONE
    # statement checks everything: the account is deactivated, it still has a
    # password credential with an argon2id verifier, and it has an activated
    # authenticator that was not revoked. No factor is created, revoked or
    # replaced here, and the statement reads only the id and the format of
    # the credential, never the verifier. The caller writes the fences first
    # and appends a generation in the same transaction, so the sessions and
    # proofs from before stay invalid.
    # updated_at is set from the database clock in the statement, never from
    # a parameter (F34): Aurora DSQL has no trigger. On PostgreSQL the
    # trigger trg_users_updated_at writes the same clock value.
    # Returns False if any check failed, and nothing is changed.
    execute_auth_statement(
        cursor,
        """
        UPDATE users
        SET lifecycle_state = 'active',
            is_active = TRUE,
            updated_at = (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
        WHERE id = %s
          AND lifecycle_state = 'deactivated'
          AND EXISTS (
              SELECT 1
              FROM password_credentials AS c
              WHERE c.user_id = users.id
                AND c.verifier_format = 'argon2id'
          )
          AND EXISTS (
              SELECT 1
              FROM mfa_authenticator_activations AS act
              WHERE act.user_id = users.id
                AND NOT EXISTS (
                    SELECT 1
                    FROM mfa_authenticator_revocations AS r
                    WHERE r.authenticator_id = act.authenticator_id
                )
          )
        """,
        (user_id,)
    )

    return cursor.rowcount == 1
