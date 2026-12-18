"""The combined validator of the activation verifier boundary (F-R04).

Registered with migration v025 (SEC-V1-04F). The objects come from
v025_activation_verifier, the runtime matrix from activation_verifier_contract
and postgres_permissions.RUNTIME_FUNCTIONS, and install.sh applies and checks
it with the registered checks. This module keeps the provisioning helper of
the verifier login and one validator that runs every check of both logins and
the definer role together:

- activation: exactly the two session-proof functions and the invitation
  summary, and no privilege on any table, view or sequence (F-05); the legacy
  accept_invitation and complete_account_activation of v024 are executable
  by no runtime role (F-03);
- verifier: exactly redemption, the three MFA functions and the process read,
  no table privilege, a NOINHERIT login;
- the definer role owns all ten functions, their ACL names only the owner and
  these two logins, and the binding table has no other privilege.
"""

from psycopg import sql

from carelog.database import postgres_permissions as permissions
from carelog.database.postgres_migrations import activation_verifier_contract as contract
from carelog.database.postgres_migrations import documented_invitation_sql as documented

# The matrix is defined once, in the contract (registered with v025).
VERIFIER_ROLE = contract.VERIFIER_ROLE
VERIFIER_CAPABILITY = "activation_verifier"
REDEMPTION_FUNCTION = documented.signature(documented.REDEMPTION)
LEGACY_COMPLETION = contract.LEGACY_COMPLETION
LEGACY_ACCEPTANCE = contract.LEGACY_ACCEPTANCE
INVITATION_SUMMARY_FUNCTION = contract.INVITATION_SUMMARY_FUNCTION
PROCESS_READ_FUNCTION = contract.PROCESS_READ_FUNCTION
VERIFIER_FUNCTIONS = documented.VERIFIER_FUNCTIONS
ACTIVATION_FUNCTIONS = documented.ACTIVATION_FUNCTIONS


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
    """Validate both logins, the definer role and the v025 objects together."""
    roles = {activation_role, verifier_role, owner, definer_role}
    if len(roles) != 4:
        raise ValueError("The activation verifier requires distinct database roles")

    # The definer role, the ten functions with their ACL (only these two
    # logins besides the owner) and the binding table.
    permissions.check_definer_permissions(
        cursor, definer_role, owner, (activation_role, verifier_role)
    )
    # The production checks take only the production definer role, so the
    # two logins are checked here with the same lower-level checks that
    # check_runtime_permissions uses.
    _check_activation_role(cursor, activation_role, {})
    _check_verifier_role(cursor, verifier_role)
    for role, functions in (
        (activation_role, ACTIVATION_FUNCTIONS),
        (verifier_role, VERIFIER_FUNCTIONS),
    ):
        permissions.check_definer_function_access(cursor, role, functions, "Runtime account")


def _check_activation_role(cursor, role_user, privileges_by_table):
    # privileges_by_table is {} since v025 (F-05). check_exact_table_privileges uses the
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
