"""F-R04: the activation verifier boundary as a numbered migration (v026).

NOT REGISTERED. postgres_migrate.py does not run this file. Registration is a
separate, approved step (DSQL-LITE-02A) and needs, in the same release:

- version 25 (PROFILE) registered first: the migration history must have no
  missing version, so v026 cannot be applied while v025 is not;
- the candidate functions in the expected definer functions and their extra
  column privileges in the definer privileges (today only the checks with
  verifier_mfa=True know them; the registered check refuses this state);
- the runtime matrices of the activation and verifier capabilities (the
  ACTIVATION_FUNCTIONS and VERIFIER_FUNCTIONS of the unregistered candidate,
  no table privilege for either) and their provisioning in install.sh.

What upgrade() creates (the objects of R03B, R03C and R03D, nothing else):
the table activation_authenticator_bindings with its index, and the definer
functions of activation_verifier_contract in schema carelog_definer. No
v024 function, no row and no runtime role is changed, and nobody is granted
EXECUTE here: install.sh grants the runtime roles after registration.

The new functions get the owner of the v024 functions, so the schema keeps
one owner for all its functions:

- the owner of the tables (the inert state right after v024): the functions
  stay inert, no one but that owner may execute them;
- the definer role of an installation (a NOLOGIN role on PostgreSQL; the
  migration account is a member of it): the role gets CREATE on the schema
  for the moment of the owner change, and the extra column privileges that
  the functions need.

Any other owner, a missing v024 function or an existing binding table stops
the migration. It runs in the transaction of its migration, so a failure
leaves nothing behind.

Aurora DSQL: the definer owner there is a LOGIN role without an IAM mapping;
that model waits for the evidence of DF-03 and DF-05 and is not part of this
file.

Nothing here imports postgres_migrate or postgres_permissions, so the
registration cannot create an import cycle.
"""

from psycopg import sql

from carelog.database.postgres_migrations import activation_verifier_contract as contract
from carelog.database.postgres_migrations.v024_activation_functions import DEFINER_SCHEMA
from carelog.database.postgres_migrations.v024_activation_functions import (
    build_create_function,
)

# The v024 function whose owner decides the owner of the new functions.
OWNER_REFERENCE_FUNCTION = ("redeem_invitation", "bytea, text, text, bytea, integer")

OWNER_MISSING_ERROR = "The v024 definer functions are missing. Run v024 first"
OWNER_UNKNOWN_ERROR = (
    "The v024 definer functions belong to an unexpected role. Manual review required"
)
BINDINGS_EXIST_ERROR = "activation_authenticator_bindings exists already"


def function_signature(name, argument_types):
    # The name and the types come only from the constants of the contract.
    return sql.SQL("{}.{}(" + argument_types + ")").format(
        sql.Identifier(DEFINER_SCHEMA), sql.Identifier(name)
    )


def upgrade(cursor):
    owner, inert = _read_function_owner(cursor)

    cursor.execute("SELECT to_regclass('public.activation_authenticator_bindings')")
    if cursor.fetchone()[0] is not None:
        raise RuntimeError(BINDINGS_EXIST_ERROR)

    definer = None
    if not inert:
        definer = sql.Identifier(owner)
    install_verifier_objects(cursor, definer)


def install_verifier_objects(cursor, definer):
    """Create the binding table and the candidate definer functions.

    definer is the sql.Identifier of the definer role, or None for the inert
    state (the functions keep the owner of the tables). A new function can be
    executed by PUBLIC, so the grant is revoked in the same transaction: no
    other session ever sees it executable.
    """
    schema = sql.Identifier(DEFINER_SCHEMA)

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

    if definer is not None:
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
        signature = function_signature(name, argument_types)
        cursor.execute(sql.SQL("REVOKE ALL ON FUNCTION {} FROM PUBLIC").format(signature))
        if definer is not None:
            cursor.execute(sql.SQL("ALTER FUNCTION {} OWNER TO {}").format(signature, definer))

    if definer is not None:
        cursor.execute(sql.SQL("REVOKE CREATE ON SCHEMA {} FROM {}").format(schema, definer))


def _read_function_owner(cursor):
    # Returns (owner name, True if the owner is the owner of the tables).
    # to_regprocedure gives NULL (no row) for a missing function.
    cursor.execute("""
        SELECT o.rolname,
               p.proowner = (SELECT relowner FROM pg_catalog.pg_class
                             WHERE oid = 'public.users'::regclass),
               o.rolcanlogin,
               o.rolsuper OR o.rolcreatedb OR o.rolcreaterole
                   OR o.rolreplication OR o.rolbypassrls
        FROM pg_catalog.pg_proc AS p
        JOIN pg_catalog.pg_roles AS o ON o.oid = p.proowner
        WHERE p.oid = to_regprocedure(%s)
    """, (_signature_text(*OWNER_REFERENCE_FUNCTION),))
    row = cursor.fetchone()
    if row is None:
        raise RuntimeError(OWNER_MISSING_ERROR)

    owner, inert, can_login, has_attributes = row
    if inert:
        return owner, True

    # On PostgreSQL the definer role never logs in and has no attribute. The
    # validator checks its full shape after the migration; a login owner or
    # one with an attribute is refused here already, before any grant.
    if can_login or has_attributes:
        raise RuntimeError(OWNER_UNKNOWN_ERROR)
    return owner, False


def _signature_text(name, argument_types):
    return DEFINER_SCHEMA + "." + name + "(" + argument_types + ")"
