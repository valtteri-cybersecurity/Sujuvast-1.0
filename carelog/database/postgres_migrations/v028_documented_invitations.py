"""Install mandatory document history and standalone invitations on PostgreSQL."""

from psycopg import sql

from carelog.database.postgres_migrations import acceptance_history_candidate as history
from carelog.database.postgres_migrations import activation_verifier_contract as activation
from carelog.database.postgres_migrations import documented_invitation_sql as contract
from carelog.database.postgres_migrations import standalone_invitation_candidate as standalone
from carelog.database.postgres_migrations import v024_activation_functions as original
from carelog.database.postgres_migrations import v025_activation_verifier as verifier

TABLES = (history.TABLE_NAME, "account_document_policy")
PRIVATE_FUNCTIONS = {
    "redeem_invitation": activation.REDEMPTION_FUNCTION[1],
    "accept_invitation": activation.LEGACY_ACCEPTANCE[1],
    "accept_verified_invitation": "bytea, integer, bytea",
    "complete_account_activation": activation.LEGACY_COMPLETION[1],
}


def _retire_grants(cursor):
    # v025 installations may already have live grants. Close every path in
    # the upgrade transaction, including during the gap before reprovisioning.
    cursor.execute("""
        SELECT p.proname, pg_catalog.oidvectortypes(p.proargtypes), r.rolname
        FROM pg_catalog.pg_proc AS p
        JOIN pg_catalog.pg_namespace AS n ON n.oid = p.pronamespace
        CROSS JOIN LATERAL pg_catalog.aclexplode(p.proacl) AS a
        JOIN pg_catalog.pg_roles AS r ON r.oid = a.grantee
        WHERE n.nspname = 'carelog_definer' AND a.grantee <> p.proowner
          AND p.proname = ANY (%s)
    """, (list(PRIVATE_FUNCTIONS),))
    for name, arguments, role in cursor.fetchall():
        if PRIVATE_FUNCTIONS.get(name) != arguments:
            raise RuntimeError("Unexpected legacy activation signature")
        cursor.execute(
            sql.SQL("REVOKE ALL ON FUNCTION {} FROM {}").format(
                verifier.function_signature(name, PRIVATE_FUNCTIONS[name]), sql.Identifier(role),
            )
        )


# Only the deployment owner can provision a reviewed pair. There is no
# default or backfill. Missing legal documents disable both decisions.
POLICY_SQL = """
CREATE TABLE account_document_policy (
    release_key INTEGER PRIMARY KEY,
    terms_id VARCHAR(200) NOT NULL,
    terms_hash VARCHAR(64) NOT NULL,
    privacy_id VARCHAR(200) NOT NULL,
    privacy_hash VARCHAR(64) NOT NULL,
    effective_at TIMESTAMP NOT NULL,
    CONSTRAINT chk_document_single_release CHECK (release_key = 1),
    CONSTRAINT chk_document_distinct_ids CHECK (
        terms_id <> privacy_id AND char_length(btrim(terms_id)) > 0
        AND char_length(btrim(privacy_id)) > 0
    ),
    CONSTRAINT chk_document_release_hashes CHECK (
        char_length(terms_hash) = 64 AND char_length(privacy_hash) = 64
        AND translate(terms_hash, '0123456789abcdef', '') = ''
        AND translate(privacy_hash, '0123456789abcdef', '') = ''
    )
)
"""


def _grant_columns(cursor, role):
    for table, operations in contract.ADDITIONAL_PRIVILEGES.items():
        for operation, columns in operations.items():
            identifiers = []
            for name in columns:
                identifiers.append(sql.Identifier(name))
            cursor.execute(
                sql.SQL("GRANT {} ({}) ON public.{} TO {}").format(
                    sql.SQL(operation), sql.SQL(", ").join(identifiers),
                    sql.Identifier(table), role,
                )
            )


def upgrade(cursor):
    owner, inert = verifier._read_function_owner(cursor)
    _retire_grants(cursor)
    standalone._alter_invitation_constraints(cursor)
    history.upgrade(cursor)
    cursor.execute(POLICY_SQL)
    role = sql.Identifier(owner)
    if not inert:
        _grant_columns(cursor, role)
        cursor.execute(sql.SQL("GRANT CREATE ON SCHEMA carelog_definer TO {}").format(role))

    for definition in contract.NEW_FUNCTIONS + contract.REPLACEMENTS:
        name, parameters, arguments, result_type, body = definition
        statement = original.build_create_function(name, parameters, result_type, body)
        if definition in contract.REPLACEMENTS:
            statement = standalone._create_or_replace_function(statement)
        cursor.execute(statement)
        signature = verifier.function_signature(name, arguments)
        cursor.execute(sql.SQL("REVOKE ALL ON FUNCTION {} FROM PUBLIC").format(signature))
        if not inert and definition in contract.NEW_FUNCTIONS:
            cursor.execute(sql.SQL("ALTER FUNCTION {} OWNER TO {}").format(signature, role))

    if not inert:
        cursor.execute(sql.SQL("REVOKE CREATE ON SCHEMA carelog_definer FROM {}").format(role))
