"""Read-only Profile/Alias ACL probe for an isolated DSQL baseline.

No grants or role mappings are applied here. The catalog and privilege
functions must still be verified on DSQL; this is not the whole Security
Layer validator and cannot authorize activation of the application.
"""

from carelog.database.dsql_baseline import DsqlBaselineError
from carelog.database.dsql_profile_alias_candidate import PROFILE_GRANT_TABLE_COLUMNS
from carelog.database.profile_alias_permissions_candidate import APP_COLUMNS
from carelog.database.profile_alias_permissions_candidate import OPERATOR_COLUMNS


def profile_column_contract():
    runtime = {}
    operator = {}
    for table, columns in APP_COLUMNS.items():
        runtime[table] = {"SELECT": columns}
    for table in PROFILE_GRANT_TABLE_COLUMNS:
        operator[table] = dict(OPERATOR_COLUMNS[table])
    # Incrementing the guard reads its old value as well as writing it.
    operator["organization_profile_guards"]["SELECT"] = ("organization_id", "fence_version")
    return runtime, operator


def require_privilege(cursor, function, parameters, expected):
    queries = {
        "table": "SELECT has_table_privilege(%s, %s, %s)",
        "column": "SELECT has_column_privilege(%s, %s, %s, %s)",
        "sequence": "SELECT has_sequence_privilege(%s, %s, %s)",
    }
    cursor.execute(queries[function], parameters)
    if cursor.fetchone() != (expected,):
        raise DsqlBaselineError("Unexpected DSQL Profile privilege")


def validate_profile_alias_privileges(cursor, runtime_role, operator_role):
    if not runtime_role or not operator_role or runtime_role == operator_role:
        raise DsqlBaselineError("Profile runtime and operator roles must be separate")
    runtime, operator = profile_column_contract()
    for role, contract in ((runtime_role, runtime), (operator_role, operator)):
        for table, columns in PROFILE_GRANT_TABLE_COLUMNS.items():
            for operation in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"):
                require_privilege(cursor, "table", (role, "public." + table, operation), False)
            for column, kind, required in columns:
                for operation in ("SELECT", "INSERT", "UPDATE", "REFERENCES"):
                    expected = column in contract[table].get(operation, ())
                    require_privilege(
                        cursor, "column", (role, "public." + table, column, operation), expected,
                    )

    # Do not use pg_sequences: it is not part of the DSQL catalog contract.
    cursor.execute(
        "SELECT c.relname FROM pg_class AS c "
        "JOIN pg_namespace AS n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind = 'S' ORDER BY c.relname"
    )
    sequences = cursor.fetchall()
    if ("clients_id_seq",) not in sequences:
        raise DsqlBaselineError("Missing DSQL client identity sequence")
    for row in sequences:
        for role in (runtime_role, operator_role):
            for operation in ("USAGE", "SELECT", "UPDATE"):
                expected = role == runtime_role and row[0] == "clients_id_seq" and operation == "USAGE"
                require_privilege(cursor, "sequence", (role, "public." + row[0], operation), expected)
