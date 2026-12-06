from psycopg import Cursor


def select_services(cursor: Cursor, organization_id: int) -> list[dict]:

    sql = """
        SELECT id, name, description, default_hourly_rate,
               created_by_user_id, updated_by_user_id, updated_at
        FROM services
        WHERE organization_id = %s
        ORDER BY name, id
    """

    cursor.execute(sql, (organization_id,))

    results = cursor.fetchall()
    services = []

    for result in results:
        service = {}

        for index, column in enumerate(cursor.description):
            column_name = column[0]
            service[column_name] = result[index]

        services.append(service)

    return services
