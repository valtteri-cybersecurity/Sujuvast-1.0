from psycopg import Cursor


def delete_visit_trip_legs(
    cursor: Cursor,
    organization_id: int,
    visit_id: int
) -> None:

    # Removes the legs of one visit only, so that a new list can
    # replace them in the same transaction.

    sql = """
        DELETE FROM visit_trip_legs
        WHERE visit_id = %s
        AND organization_id = %s
    """

    cursor.execute(sql, (visit_id, organization_id))
