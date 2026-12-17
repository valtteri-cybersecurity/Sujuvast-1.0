"""Candidate permission contract for the registered Profile Grant tables.

Alias storage is deliberately not part of this contract.  The contract is
kept inactive until the runtime and operator roles are explicitly enabled.
"""

import hashlib

from carelog.database.dsql_functions import GUARD
from carelog.database.postgres_migrations.v024_activation_functions import (
    build_create_function,
)


TABLES = (
    "organization_profile_guards",
    "organization_profile_grants",
    "organization_profile_revocations",
)

RUNTIME_PRIVILEGES = {
    "organization_profile_guards": {
        "SELECT": ("organization_id", "fence_version"),
    },
    "organization_profile_grants": {
        "SELECT": ("id", "organization_id", "profile_type", "generation"),
    },
    "organization_profile_revocations": {
        "SELECT": ("grant_id",),
    },
}

OPERATOR_PRIVILEGES = {
    "organizations": {"SELECT": ("id",)},
    "organization_profile_guards": {
        "SELECT": ("organization_id", "fence_version"),
        "INSERT": ("organization_id",),
        "UPDATE": ("fence_version",),
    },
    "organization_profile_grants": {
        "SELECT": ("id", "organization_id", "profile_type", "generation"),
        "INSERT": (
            "organization_id",
            "profile_type",
            "generation",
            "operator_reference",
        ),
    },
    "organization_profile_revocations": {
        "SELECT": ("grant_id",),
        "INSERT": ("grant_id", "operator_reference"),
    },
}

GUARD_FUNCTION = ("lock_organization_profile_guards", "bigint", "bigint")
GUARD_FUNCTION_SIGNATURE = (
    "carelog_definer.lock_organization_profile_guards(bigint)"
)
GUARD_OWNER_PRIVILEGES = {
    "organization_profile_guards": {
        "SELECT": ("organization_id", "fence_version"),
        "UPDATE": ("fence_version",),
    },
}


def build_guard_function():
    name, parameters, signature, result, body = GUARD
    return build_create_function(name, parameters, result, body)


def apply_guard_function(cursor):
    """Install the versioned guard in its inert, owner-only state."""
    cursor.execute(build_guard_function())
    cursor.execute(
        "REVOKE ALL ON FUNCTION " + GUARD_FUNCTION_SIGNATURE + " FROM PUBLIC"
    )


def validate_guard_function(cursor, runtime_role, owner_role):
    """Reject a changed, wrongly owned, or over-granted guard function."""
    from carelog.database import postgres_migrate

    if (
        not isinstance(runtime_role, str)
        or not isinstance(owner_role, str)
        or owner_role == ""
    ):
        raise ValueError("Invalid Profile Grant role")
    cursor.execute(
        """
        SELECT l.lanname, p.prokind, p.prosecdef, p.provolatile,
               p.proisstrict, p.proparallel, p.proretset, p.proleakproof,
               p.proconfig, r.rolname, p.prosrc
        FROM pg_proc AS p
        JOIN pg_language AS l ON l.oid = p.prolang
        JOIN pg_roles AS r ON r.oid = p.proowner
        WHERE p.oid = to_regprocedure(%s)
        """,
        (GUARD_FUNCTION_SIGNATURE,),
    )
    row = cursor.fetchone()
    expected_config = ["search_path=pg_catalog, pg_temp"]
    if row is None or row[:10] != (
        "sql",
        "f",
        True,
        "v",
        True,
        "u",
        False,
        False,
        expected_config,
        owner_role,
    ):
        raise RuntimeError("Invalid Profile Grant guard function")
    expected_hash = postgres_migrate.EXPECTED_DEFINER_FUNCTIONS[
        postgres_migrate.PROFILE_GRANT_GUARD_VERSION
    ]["lock_organization_profile_guards"][2]
    if hashlib.sha256(row[10].encode("utf-8")).hexdigest() != expected_hash:
        raise RuntimeError("Changed definer function body: lock_organization_profile_guards")

    cursor.execute(
        """
        SELECT r.rolname, a.privilege_type, a.is_grantable
        FROM pg_proc AS p
        CROSS JOIN LATERAL aclexplode(p.proacl) AS a
        LEFT JOIN pg_roles AS r ON r.oid = a.grantee
        WHERE p.oid = to_regprocedure(%s)
        ORDER BY r.rolname, a.privilege_type
        """,
        (GUARD_FUNCTION_SIGNATURE,),
    )
    actual = []
    for acl_row in cursor.fetchall():
        actual.append(acl_row)
    expected = [
        (owner_role, "EXECUTE", False),
    ]
    expected.sort()
    if actual != expected:
        raise RuntimeError("Invalid Profile Grant guard function ACL")
