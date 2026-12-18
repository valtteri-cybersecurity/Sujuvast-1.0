"""Operator-only DSQL function definitions derived from the migration contracts."""

from hashlib import sha256

from carelog.database.postgres_migrations import activation_verifier_contract
from carelog.database.postgres_migrations import v024_activation_functions as activation
from carelog.database.postgres_migrations import documented_invitation_sql as documented


GUARD = (
    "lock_organization_profile_guards",
    (("p_organization_id", "bigint"),),
    "bigint",
    "bigint",
    """
    SELECT fence_version FROM public.organization_profile_guards
    WHERE organization_id = p_organization_id FOR UPDATE
""",
)


def definitions():
    """Only identifiers are widened. Durations and versions stay integer."""
    # The v025 raw-session entry remains private. All continuation reads
    # and writes require the ledger proof introduced in the new release.
    legacy_acceptance = activation_verifier_contract.DEFINITIONS[3]
    if legacy_acceptance[0] != "accept_verified_invitation":
        raise ValueError("Unexpected activation verifier contract")
    source = (
        activation.DEFINER_FUNCTIONS + (legacy_acceptance,)
        + documented.REPLACEMENTS + documented.NEW_FUNCTIONS + (GUARD,)
    )
    for name, parameters, signature, result, body in source:
        declarations = []
        arguments = []
        for parameter, kind in parameters:
            if parameter == "p_user_id":
                kind = "bigint"
            arguments.append(kind)
            declarations.append(parameter + " " + kind)
        if result == "integer":
            result = "bigint"
        qualified = activation.DEFINER_SCHEMA + "." + name
        # Pin the complete pg_get_functiondef rendering, including execution
        # context. Differences in engine rendering require release review.
        sql = (
            "CREATE OR REPLACE FUNCTION " + qualified + "(" + ", ".join(declarations) + ")\n"
            " RETURNS " + result + "\n"
            " LANGUAGE sql\n"
            " STRICT SECURITY DEFINER\n"
            " SET search_path TO 'pg_catalog', 'pg_temp'\n"
            "AS $function$" + body + "$function$\n"
        )
        logical = name + "(" + signature + ")"
        actual = qualified + "(" + ", ".join(arguments) + ")"
        yield logical, actual, sql


def function_pins(owner):
    rows = []
    for logical, signature, sql in definitions():
        rows.append((logical, signature, owner, sha256(sql.encode("utf-8")).hexdigest()))
    return tuple(rows)
