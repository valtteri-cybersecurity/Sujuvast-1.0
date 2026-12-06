from psycopg import Cursor


def lock_organization(cursor: Cursor, organization_id: int) -> bool | None:

    # Used by the application account before a change of the memberships or
    # roles of an organization. Writes the organization row (its
    # security_version), so two such changes of the SAME organization run one
    # after the other (PostgreSQL row lock; Aurora DSQL: write conflict at
    # commit). Other organizations are not affected. The caller reads the
    # memberships only after this statement.
    # Returns the active flag of the organization, or None if it does not
    # exist.
    cursor.execute(
        """
        UPDATE organizations
        SET security_version = security_version + 1,
            updated_at = (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
        WHERE id = %s
        RETURNING is_active
        """,
        (organization_id,)
    )

    result = cursor.fetchone()

    if result is None:
        return None

    return result[0]
