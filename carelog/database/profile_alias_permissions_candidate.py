"""Unregistered PostgreSQL grants for the isolated Profile/Alias candidates.

Run only after both candidate schemas in a disposable database. Production
permission matrices must be updated with the final migration registration.
"""

from psycopg import sql

from carelog.database import postgres_migrate
from carelog.database import profile_grant_permissions_candidate


APP_COLUMNS = {
    "organization_profile_guards": ("organization_id", "fence_version"),
    "organization_profile_grants": ("id", "organization_id", "profile_type"),
    "organization_profile_revocations": ("grant_id",),
    "alias_lookup_keys": (
        "organization_id", "provider_id", "kek_id", "kek_version", "wrapped_key"
    ),
}
OPERATOR_COLUMNS = {
    "organizations": {"SELECT": ("id",)},
    "organization_profile_guards": {
        "SELECT": ("organization_id", "fence_version"),
        "INSERT": ("organization_id",),
        "UPDATE": ("fence_version",),
    },
    "organization_profile_grants": {
        "SELECT": ("id", "organization_id", "profile_type", "generation"),
        "INSERT": (
            "organization_id", "profile_type", "generation", "operator_reference"
        ),
    },
    "organization_profile_revocations": {
        "SELECT": ("grant_id",),
        "INSERT": ("grant_id", "operator_reference"),
    },
    "alias_lookup_keys": {
        "SELECT": ("organization_id",),
        "INSERT": (
            "organization_id", "provider_id", "kek_id", "kek_version",
            "wrapped_key", "operator_reference"
        ),
    },
}


def _grant_columns(cursor, role: str, table: str, privilege: str, columns: tuple):
    identifiers = []
    for column in columns:
        identifiers.append(sql.Identifier(column))
    query = sql.SQL("GRANT {} ({}) ON TABLE {} TO {}").format(
        sql.SQL(privilege),
        sql.SQL(", ").join(identifiers),
        sql.Identifier(table),
        sql.Identifier(role),
    )
    cursor.execute(query)


def apply(cursor, app_role: str, operator_role: str):
    if app_role == operator_role:
        raise ValueError("Profile roles must be separate")
    # v029 installs and validates the inert guard. This helper only applies
    # the candidate table grants and never creates or activates that function.
    profile_grant_permissions_candidate.validate_guard_function(
        cursor,
        app_role,
        postgres_migrate.get_table_owner_name(cursor),
    )
    for table in APP_COLUMNS:
        cursor.execute(
            sql.SQL("REVOKE ALL ON TABLE {} FROM {} ").format(
                sql.Identifier(table), sql.Identifier(app_role)
            )
        )
    for table in OPERATOR_COLUMNS:
        cursor.execute(
            sql.SQL("REVOKE ALL ON TABLE {} FROM {} ").format(
                sql.Identifier(table), sql.Identifier(operator_role)
            )
        )
    cursor.execute(
        sql.SQL("REVOKE ALL ON SEQUENCE clients_id_seq FROM {} ").format(
            sql.Identifier(app_role)
        )
    )
    cursor.execute(
        sql.SQL("REVOKE ALL ON SEQUENCE clients_id_seq FROM {} ").format(
            sql.Identifier(operator_role)
        )
    )
    for table, columns in APP_COLUMNS.items():
        _grant_columns(cursor, app_role, table, "SELECT", columns)
    for table, privileges in OPERATOR_COLUMNS.items():
        for privilege, columns in privileges.items():
            _grant_columns(cursor, operator_role, table, privilege, columns)
    cursor.execute(
        sql.SQL("GRANT USAGE ON SEQUENCE clients_id_seq TO {}").format(
            sql.Identifier(app_role)
        )
    )


def validate(cursor, app_role: str, operator_role: str):
    if app_role == operator_role:
        raise ValueError("Profile roles must be separate")
    for table, columns in APP_COLUMNS.items():
        _check_exact_new_table(cursor, app_role, table, {"SELECT": columns})
    for table, privileges in OPERATOR_COLUMNS.items():
        for privilege, columns in privileges.items():
            for column in columns:
                cursor.execute(
                    "SELECT has_column_privilege(%s, %s, %s, %s)",
                    (operator_role, table, column, privilege),
                )
                if cursor.fetchone() != (True,):
                    raise RuntimeError("Invalid Profile operator privilege")
        if table != "organizations":
            _check_exact_new_table(cursor, operator_role, table, privileges)
    for role, expected in ((app_role, True), (operator_role, False)):
        cursor.execute(
            "SELECT has_sequence_privilege(%s, 'clients_id_seq', 'USAGE')",
            (role,),
        )
        if cursor.fetchone() != (expected,):
            raise RuntimeError("Invalid client ID privilege")
        for privilege in ("SELECT", "UPDATE"):
            cursor.execute(
                "SELECT has_sequence_privilege(%s, 'clients_id_seq', %s)",
                (role, privilege),
            )
            if cursor.fetchone() != (False,):
                raise RuntimeError("Excess client ID privilege")


def _check_exact_new_table(cursor, role: str, table: str, privileges: dict):
    cursor.execute(
        """
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = %s
        """,
        (table,),
    )
    columns = []
    for row in cursor.fetchall():
        columns.append(row[0])
    if not columns:
        raise RuntimeError("Missing Profile table")
    for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"):
        cursor.execute(
            "SELECT has_table_privilege(%s, %s, %s)",
            (role, table, privilege),
        )
        if cursor.fetchone() != (False,):
            raise RuntimeError("Excess Profile table privilege")
    for column in columns:
        for privilege in ("SELECT", "INSERT", "UPDATE", "REFERENCES"):
            expected = column in privileges.get(privilege, ())
            cursor.execute(
                "SELECT has_column_privilege(%s, %s, %s, %s)",
                (role, table, column, privilege),
            )
            if cursor.fetchone() != (expected,):
                raise RuntimeError("Invalid Profile column privilege")
