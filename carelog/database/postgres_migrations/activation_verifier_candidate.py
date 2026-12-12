"""Unregistered R03A/B/C/D activation verifier candidate for the v024 contract.

R03A moves redemption to a separate verifier login. R03B adds the bound MFA
enrollment and completion functions for the verifier. R03C (finding F-03)
replaces the session proof of the acceptance: the activation login executes
accept_verified_invitation and read_verified_acceptance, which verify the RAW
session token inside the database, and the legacy accept_invitation (which
accepted the stored digest) is executable by no runtime role.

R03D (finding F-05) removes every table privilege of the activation login.
Its non-authoritative pre-reads become the bounded definer reads
read_invitation_summary (activation) and read_activation_process (verifier,
which already holds the raw process token). Both require the raw token and
return only what the service needs. After the upgrade the activation login,
like the verifier, holds no privilege on any table, view or sequence of the
public schema, and the protected replay answer of an acceptance is available
only through read_verified_acceptance.

The caller supplies separately provisioned login identities and a transactional
cursor. No v024 function body or migration record is changed.
"""

from psycopg import sql

from carelog.database import postgres_permissions as permissions
from carelog.database.postgres_migrations import activation_verifier_contract as contract
from carelog.database.postgres_migrations import activation_verifier_mfa_sql as mfa_sql
from carelog.database.postgres_migrations import activation_verifier_read_sql as read_sql
from carelog.database.postgres_migrations import activation_verifier_session_sql as session_sql
from carelog.database.postgres_migrations.v024_activation_functions import build_create_function

VERIFIER_ROLE = "carelog_activation_verifier"
REDEMPTION_FUNCTION = ("redeem_invitation", "bytea, text, text, bytea, integer")
LEGACY_COMPLETION = ("complete_account_activation", "bytea, bigint, bigint, integer, bytea[]")
LEGACY_ACCEPTANCE = ("accept_invitation", "bytea, integer, bytea")
INVITATION_SUMMARY_FUNCTION = ("read_invitation_summary", "bytea")
PROCESS_READ_FUNCTION = ("read_activation_process", "bytea")
if read_sql.FUNCTIONS != (INVITATION_SUMMARY_FUNCTION, PROCESS_READ_FUNCTION):
    raise RuntimeError("Unexpected activation verifier read functions")
# The process pre-read belongs to the verifier, which already carries the raw
# process token. The activation login never receives a process token.
VERIFIER_FUNCTIONS = (REDEMPTION_FUNCTION,) + mfa_sql.FUNCTIONS + (PROCESS_READ_FUNCTION,)
# Acceptance stays an activation capability: the database verifies the raw
# invitation and session tokens itself, so no verifier trust is needed. The
# invitation pre-read needs the raw invitation token.
ACTIVATION_FUNCTIONS = session_sql.FUNCTIONS + (INVITATION_SUMMARY_FUNCTION,)


def create_verifier_role(cursor, role_user=VERIFIER_ROLE):
    """Provision the login without a password. Authentication is configured separately."""
    role = sql.Identifier(role_user)
    cursor.execute(
        sql.SQL(
            "CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB "
            "NOCREATEROLE NOREPLICATION NOBYPASSRLS"
        ).format(role)
    )
    for setting in permissions.TOKEN_LOGGING_SETTINGS:
        cursor.execute(
            sql.SQL("ALTER ROLE {} SET {} = 0").format(role, sql.Identifier(setting))
        )


def validate(cursor, *, activation_role, verifier_role, owner, definer_role):
    """Validate the v024 objects and the candidate's exact EXECUTE matrix.

    Activation: exactly the two session-proof functions and the invitation
    summary, and no privilege on any table, view or sequence. Verifier:
    exactly redemption, the three MFA functions and the process read, and no
    table privilege either. The legacy acceptance and completion are
    executable by neither, and the ACL check of check_definer_permissions
    allows no other runtime role.
    """
    roles = {activation_role, verifier_role, owner, definer_role}
    if len(roles) != 4:
        raise ValueError("The activation verifier requires distinct database roles")

    permissions.check_definer_permissions(
        cursor, definer_role, owner, (activation_role, verifier_role), verifier_mfa=True
    )
    _check_bindings(cursor, owner, definer_role)

    _check_activation_role(cursor, activation_role, {})
    _check_verifier_role(cursor, verifier_role)

    for role, functions in (
        (activation_role, ACTIVATION_FUNCTIONS),
        (verifier_role, VERIFIER_FUNCTIONS),
    ):
        permissions.check_definer_function_access(cursor, role, functions, "Runtime account")


def upgrade(cursor, *, activation_role, verifier_role, owner, definer_role):
    """Install the independent verifier boundary over a validated v024."""
    roles = {activation_role, verifier_role, owner, definer_role}
    if len(roles) != 4:
        raise ValueError("The activation verifier requires distinct database roles")

    with cursor.connection.transaction():
        permissions.check_definer_permissions(
            cursor, definer_role, owner, (activation_role, verifier_role)
        )
        # The baseline v024 (or R03A staged) state: the activation login still
        # holds exactly the table privileges of the registered matrix.
        baseline_privileges = permissions.get_runtime_privileges("activation")
        _check_activation_role(cursor, activation_role, baseline_privileges)
        _check_verifier_role(cursor, verifier_role)

        schema = sql.Identifier(permissions.DEFINER_SCHEMA)
        activation = sql.Identifier(activation_role)
        verifier = sql.Identifier(verifier_role)
        definer = sql.Identifier(definer_role)
        signature = permissions.get_function_signature(*REDEMPTION_FUNCTION)

        cursor.execute(
            "SELECT has_function_privilege(%s, %s, 'EXECUTE')",
            (verifier_role, signature.as_string(cursor)),
        )
        staged = cursor.fetchone()[0]
        activation_functions = (LEGACY_ACCEPTANCE, LEGACY_COMPLETION)
        verifier_functions = ()
        if staged:
            verifier_functions = (REDEMPTION_FUNCTION,)
        else:
            activation_functions += (REDEMPTION_FUNCTION,)
        permissions.check_definer_function_access(
            cursor, activation_role, activation_functions, "Activation account"
        )
        permissions.check_definer_function_access(
            cursor, verifier_role, verifier_functions, "Verifier account"
        )
        _install_mfa_objects(cursor, schema, definer)

        cursor.execute(sql.SQL("REVOKE ALL ON FUNCTION {} FROM {}").format(signature, activation))
        # F-05: the activation login loses every table privilege. The check
        # above proved that it holds none outside the baseline matrix. A
        # table-level REVOKE also removes the column privileges. No CASCADE:
        # the login holds no grant option (check_runtime_grant_options).
        for table in baseline_privileges:
            cursor.execute(
                sql.SQL("REVOKE ALL PRIVILEGES ON TABLE public.{} FROM {}").format(
                    sql.Identifier(table), activation
                )
            )
        for function in (LEGACY_COMPLETION, LEGACY_ACCEPTANCE):
            cursor.execute(
                sql.SQL("REVOKE ALL ON FUNCTION {} FROM {}").format(
                    permissions.get_function_signature(*function), activation
                )
            )
        for function in ACTIVATION_FUNCTIONS:
            cursor.execute(
                sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(
                    permissions.get_function_signature(*function), activation
                )
            )
        cursor.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(schema, verifier))
        for function in VERIFIER_FUNCTIONS:
            cursor.execute(
                sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(
                    permissions.get_function_signature(*function), verifier
                )
            )

        validate(
            cursor,
            activation_role=activation_role,
            verifier_role=verifier_role,
            owner=owner,
            definer_role=definer_role,
        )


def _install_mfa_objects(cursor, schema, definer):
    cursor.execute("""
        CREATE TABLE public.activation_authenticator_bindings (
            activation_id bigint NOT NULL REFERENCES public.account_activations(id)
                ON DELETE CASCADE,
            authenticator_id bigint PRIMARY KEY REFERENCES public.mfa_authenticators(id)
                ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE INDEX idx_activation_authenticator_bindings_process
        ON public.activation_authenticator_bindings (activation_id)
    """)
    # The extra column privileges of the MFA functions (R03B) and of the
    # bounded reads (R03D), from the one combined contract.
    for source in contract.ADDITIONAL_PRIVILEGES_SOURCES:
        for table, operations in source.items():
            for operation, columns in operations.items():
                identifiers = []
                for name in columns:
                    identifiers.append(sql.Identifier(name))
                cursor.execute(
                    sql.SQL("GRANT {} ({}) ON public.{} TO {}").format(
                        sql.SQL(operation), sql.SQL(", ").join(identifiers),
                        sql.Identifier(table), definer,
                    )
                )

    cursor.execute(sql.SQL("GRANT CREATE ON SCHEMA {} TO {}").format(schema, definer))
    # The MFA functions (R03B), the session-proof functions (R03C) and the
    # bounded reads (R03D).
    for name, parameters, argument_types, return_type, body in contract.DEFINITIONS:
        cursor.execute(build_create_function(name, parameters, return_type, body))
        signature = permissions.get_function_signature(name, argument_types)
        cursor.execute(sql.SQL("REVOKE ALL ON FUNCTION {} FROM PUBLIC").format(signature))
        cursor.execute(sql.SQL("ALTER FUNCTION {} OWNER TO {}").format(signature, definer))
    cursor.execute(sql.SQL("REVOKE CREATE ON SCHEMA {} FROM {}").format(schema, definer))


def _check_bindings(cursor, owner, definer_role):
    cursor.execute("""
        SELECT c.relkind = 'r' AND NOT c.relrowsecurity AND NOT c.relforcerowsecurity
               AND c.relowner = (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = %s)
               AND NOT EXISTS (
                   SELECT 1 FROM pg_catalog.aclexplode(c.relacl) AS acl
                   WHERE acl.grantee <> c.relowner
               )
               AND NOT EXISTS (
                   SELECT 1 FROM pg_catalog.pg_trigger AS t
                   WHERE t.tgrelid = c.oid AND NOT t.tgisinternal
               )
               AND NOT EXISTS (
                   SELECT 1 FROM pg_catalog.pg_attribute AS a
                   CROSS JOIN LATERAL pg_catalog.aclexplode(a.attacl) AS acl
                   WHERE a.attrelid = c.oid AND acl.grantee <> c.relowner
                     AND acl.grantee <> (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = %s)
               )
        FROM pg_catalog.pg_class AS c
        WHERE c.oid = 'public.activation_authenticator_bindings'::regclass
    """, (owner, definer_role))
    if cursor.fetchone() != (True,):
        raise RuntimeError("Invalid activation authenticator binding relation")

    cursor.execute("""
        SELECT attname, atttypid = 'pg_catalog.int8'::regtype, attnotnull
        FROM pg_catalog.pg_attribute
        WHERE attrelid = 'public.activation_authenticator_bindings'::regclass
          AND attnum > 0 AND NOT attisdropped
        ORDER BY attname
    """)
    if cursor.fetchall() != [("activation_id", True, True), ("authenticator_id", True, True)]:
        raise RuntimeError("Invalid activation authenticator binding columns")

    cursor.execute("""
        SELECT c.contype, a.attname,
               c.confrelid = 'public.account_activations'::regclass,
               c.confrelid = 'public.mfa_authenticators'::regclass,
               x.attname,
               CASE WHEN c.contype = 'f' THEN
                   c.confdeltype = 'c' AND c.confupdtype = 'a' AND c.confmatchtype = 's'
               END,
               c.convalidated AND NOT c.condeferrable
        FROM pg_catalog.pg_constraint AS c
        LEFT JOIN pg_catalog.pg_attribute AS a ON a.attrelid = c.conrelid
          AND c.conkey = ARRAY[a.attnum]
        LEFT JOIN pg_catalog.pg_attribute AS x ON x.attrelid = c.confrelid
          AND c.confkey = ARRAY[x.attnum]
        WHERE c.conrelid = 'public.activation_authenticator_bindings'::regclass
        ORDER BY c.contype, a.attname
    """)
    expected = [
        ("f", "activation_id", True, False, "id", True, True),
        ("f", "authenticator_id", False, True, "id", True, True),
        ("p", "authenticator_id", False, False, None, None, True),
    ]
    if cursor.fetchall() != expected:
        raise RuntimeError("Invalid activation authenticator binding constraints")


def _check_activation_role(cursor, role_user, privileges_by_table):
    # privileges_by_table is the baseline activation matrix before the
    # upgrade and {} after it (F-05). check_exact_table_privileges uses the
    # effective privileges (has_table_privilege and friends), so a grant to
    # PUBLIC is found too; it also covers the views and materialized views of
    # every non-system schema and the sequences of the public schema.
    permissions.check_runtime_role(cursor, role_user)
    permissions.check_large_object_functions(cursor, role_user, "Activation account")
    permissions.check_runtime_default_privileges(cursor, role_user)
    permissions.check_token_logging_settings(cursor, role_user)
    permissions.check_exact_table_privileges(cursor, role_user, privileges_by_table)


def _check_verifier_role(cursor, role_user):
    permissions.check_runtime_role(cursor, role_user)
    cursor.execute(
        "SELECT rolcanlogin AND NOT rolinherit FROM pg_catalog.pg_roles WHERE rolname = %s",
        (role_user,),
    )
    if cursor.fetchone() != (True,):
        raise RuntimeError("The verifier must be a NOINHERIT login")
    permissions.check_large_object_functions(cursor, role_user, "Verifier account")
    permissions.check_runtime_default_privileges(cursor, role_user)
    permissions.check_exact_table_privileges(cursor, role_user, {})
    permissions.check_token_logging_settings(cursor, role_user)
