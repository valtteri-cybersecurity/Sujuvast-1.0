from psycopg import Cursor


ALLOWED_FIELDS = (
    "name",
    "description",
    "default_hourly_rate"
)


def update_service_record(
    cursor: Cursor,
    organization_id: int,
    updated_by_user_id: int,
    service_id: int,
    changes: dict
) -> bool:

    # Check if service exists

    cursor.execute(
        """
        SELECT id
        FROM services
        WHERE id = %s AND organization_id = %s
        FOR UPDATE
        """,
        (service_id, organization_id)
    )

    if cursor.fetchone() is None:
        return False

    # Build UPDATE query

    updates = []
    values = []

    for field, value in changes.items():
        if field not in ALLOWED_FIELDS:
            raise ValueError("Invalid service field")

        updates.append(f"{field} = %s")
        values.append(value)

    if not updates:
        raise ValueError("No fields to update")

    # The latest editor is not one of ALLOWED_FIELDS: it always comes
    # from the user who performs the update.
    updates.append("updated_by_user_id = %s")
    values.append(updated_by_user_id)
    # updated_at is set from the database clock in the statement (F15-F24):
    # Aurora DSQL has no trigger. On PostgreSQL the trigger
    # set_updated_at() writes the same clock value.
    updates.append("updated_at = (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')")

    sql = "UPDATE services SET "
    sql += ", ".join(updates)
    sql += " WHERE id = %s AND organization_id = %s"

    values.append(service_id)
    values.append(organization_id)

    cursor.execute(sql, tuple(values))

    return True
