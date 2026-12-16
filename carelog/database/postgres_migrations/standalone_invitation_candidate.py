"""Unregistered candidate for the standalone invitation kind.

ONBOARDING-03 only. This file is deliberately not imported by
postgres_migrate.py. Migration v026 is reserved by the profile candidate and
v027 is reserved by the Alias storage candidate; Agent A must allocate the
next number and register the final PostgreSQL and DSQL-compatible migration.

The candidate is additive. It does not reclassify historical invitations. A
standalone invitation has the same null organization fields as bootstrap, but
its activation receives only the standalone organization-provisioning
permission. The bootstrap permission and the one-time platform guard remain
bootstrap-only.
"""

from carelog.database.postgres_migrations import activation_verifier_read_sql
from carelog.database.postgres_migrations import v024_activation_functions

STANDALONE_KIND = "standalone"
STANDALONE_PERMISSION = "standalone-organization-provisioning"

INVITATION_KIND_CHECK = "kind IN ('member', 'bootstrap', 'standalone')"
INVITATION_FIELDS_CHECK = (
    "(kind = 'member' AND organization_id IS NOT NULL AND role IS NOT NULL "
    "AND invited_by_user_id IS NOT NULL AND operator_reference IS NULL) "
    "OR (kind IN ('bootstrap', 'standalone') AND organization_id IS NULL "
    "AND role IS NULL AND invited_by_user_id IS NULL "
    "AND operator_reference IS NOT NULL)"
)
PLATFORM_PERMISSION_CHECK = (
    "permission IN ('organization-provisioning', "
    "'standalone-organization-provisioning')"
)


def _replace_once(body: str, old: str, new: str) -> str:
    if body.count(old) != 1:
        raise RuntimeError("The source function body changed; review the candidate")
    return body.replace(old, new)


def _activation_guard(body: str) -> str:
    guard_old = (
        "      AND EXISTS (\n"
        "          SELECT 1\n"
        "          FROM public.account_activations AS a\n"
        "          WHERE a.process_digest = pg_catalog.sha256(\n"
        "                    pg_catalog.decode('636172656c6f672d746f6b656e2d76310061637469766174696f6e00', 'hex')\n"
        "                    || p_process_token)\n"
        "      );"
    )
    guard_new = (
        "      AND EXISTS (\n"
        "          SELECT 1\n"
        "          FROM public.account_activations AS a\n"
        "          WHERE a.process_digest = pg_catalog.sha256(\n"
        "                    pg_catalog.decode('636172656c6f672d746f6b656e2d76310061637469766174696f6e00', 'hex')\n"
        "                    || p_process_token)\n"
        "            AND NOT EXISTS (\n"
        "                SELECT 1\n"
        "                FROM public.account_activations AS standalone_a\n"
        "                JOIN public.invitations AS standalone_i\n"
        "                  ON standalone_i.id = standalone_a.invitation_id\n"
        "                WHERE standalone_a.process_digest = pg_catalog.sha256(\n"
        "                          pg_catalog.decode('636172656c6f672d746f6b656e2d76310061637469766174696f6e00', 'hex')\n"
        "                          || p_process_token)\n"
        "                  AND standalone_i.kind = 'standalone'\n"
        "            )\n"
        "      );\n"
        "\n"
        "    SELECT g.guard_version\n"
        "    FROM public.platform_guard AS g\n"
        "    WHERE g.id = 1\n"
        "      AND EXISTS (\n"
        "          SELECT 1\n"
        "          FROM public.account_activations AS a\n"
        "          JOIN public.invitations AS i\n"
        "            ON i.id = a.invitation_id\n"
        "          WHERE a.process_digest = pg_catalog.sha256(\n"
        "                    pg_catalog.decode('636172656c6f672d746f6b656e2d76310061637469766174696f6e00', 'hex')\n"
        "                    || p_process_token)\n"
        "            AND i.kind = 'standalone'\n"
        "      )\n"
        "    FOR UPDATE;"
    )
    return _replace_once(body, guard_old, guard_new)


def _standalone_v024_body(name: str, body: str) -> str:
    if name == "redeem_invitation":
        guard_old = "                    || p_invitation_token)\n      );"
        guard_new = (
            "                    || p_invitation_token)\n"
            "            AND i.kind <> 'standalone'\n"
            "      );\n"
            "\n"
            "    SELECT g.guard_version\n"
            "    FROM public.platform_guard AS g\n"
            "    WHERE g.id = 1\n"
            "      AND EXISTS (\n"
            "          SELECT 1\n"
            "          FROM public.invitations AS i\n"
            "          WHERE i.token_digest = pg_catalog.sha256(\n"
            "                    pg_catalog.decode('636172656c6f672d746f6b656e2d763100696e7669746174696f6e00', 'hex')\n"
            "                    || p_invitation_token)\n"
            "            AND i.kind = 'standalone'\n"
            "      )\n"
            "    FOR UPDATE;"
        )
        body = _replace_once(body, guard_old, guard_new)
        old = """              i.kind = 'bootstrap'
              OR ("""
        new = """              i.kind IN ('bootstrap', 'standalone')
              OR ("""
        return _replace_once(body, old, new)

    if name in ("complete_account_activation", "complete_verified_activation", "start_activation_enrollment"):
        body = _activation_guard(body)

    if name in ("complete_account_activation", "complete_verified_activation", "start_activation_enrollment", "read_activation_authenticator"):
        old = """              OR (
                  i.kind = 'bootstrap'
                  AND NOT EXISTS ("""
        new = """              OR (
                  i.kind = 'standalone'
              )
              OR (
                  i.kind = 'bootstrap'
                  AND NOT EXISTS ("""
        body = _replace_once(body, old, new)
        if name in ("start_activation_enrollment", "read_activation_authenticator"):
            return body
        permission_old = (
            "        SELECT v.user_id, 'organization-provisioning', 1, e.operator_reference\n"
            "        FROM evidence AS e\n"
            "        JOIN activated AS v\n"
            "          ON v.user_id = e.user_id\n"
            "        WHERE e.kind = 'bootstrap'"
        )
        permission_new = (
            "        SELECT v.user_id,\n"
            "               CASE\n"
            "                   WHEN e.kind = 'bootstrap'\n"
            "                       THEN 'organization-provisioning'\n"
            "                   ELSE 'standalone-organization-provisioning'\n"
            "               END,\n"
            "               1,\n"
            "               e.operator_reference\n"
            "        FROM evidence AS e\n"
            "        JOIN activated AS v\n"
            "          ON v.user_id = e.user_id\n"
            "        WHERE e.kind IN ('bootstrap', 'standalone')"
        )
        return _replace_once(body, permission_old, permission_new)

    return body


def _standalone_read_body(body: str) -> str:
    result = body
    result = result.replace(
        "i.kind = 'bootstrap'", "i.kind IN ('bootstrap', 'standalone')"
    )
    result = result.replace(
        "f.kind = 'bootstrap'", "f.kind IN ('bootstrap', 'standalone')"
    )
    return result


def _create_or_replace_function(statement: str) -> str:
    prefix = "CREATE FUNCTION "
    if not statement.startswith(prefix):
        raise RuntimeError("Unexpected definer function statement")
    return "CREATE OR REPLACE FUNCTION " + statement[len(prefix):]


def _alter_invitation_constraints(cursor: object) -> None:
    cursor.execute(
        "SELECT COUNT(*) FROM public.invitations "
        "WHERE kind NOT IN ('member', 'bootstrap')"
    )
    if cursor.fetchone()[0] != 0:
        raise RuntimeError("Unknown invitation kind requires manual review")

    cursor.execute(
        "ALTER TABLE public.invitations "
        "DROP CONSTRAINT chk_invitations_kind_fields, "
        "DROP CONSTRAINT chk_invitations_kind"
    )
    cursor.execute(
        "ALTER TABLE public.invitations "
        "ADD CONSTRAINT chk_invitations_kind CHECK ("
        + INVITATION_KIND_CHECK
        + "), ADD CONSTRAINT chk_invitations_kind_fields CHECK ("
        + INVITATION_FIELDS_CHECK
        + ")"
    )

    cursor.execute(
        "ALTER TABLE public.platform_permissions "
        "DROP CONSTRAINT chk_platform_permissions_permission"
    )
    cursor.execute(
        "ALTER TABLE public.platform_permissions "
        "ADD CONSTRAINT chk_platform_permissions_permission CHECK ("
        + PLATFORM_PERMISSION_CHECK
        + ")"
    )


def _replace_definer_functions(cursor: object) -> None:
    for name, parameters, argument_types, return_type, body in (
        v024_activation_functions.DEFINER_FUNCTIONS
    ):
        statement = v024_activation_functions.build_create_function(
            name,
            parameters,
            return_type,
            _standalone_v024_body(name, body),
        )
        cursor.execute(_create_or_replace_function(statement))
        cursor.execute(
            "REVOKE ALL ON FUNCTION "
            + v024_activation_functions.DEFINER_SCHEMA
            + "."
            + name
            + "("
            + argument_types
            + ") FROM PUBLIC"
        )

    for name, parameters, argument_types, return_type, body in (
        activation_verifier_read_sql.DEFINITIONS
    ):
        statement = v024_activation_functions.build_create_function(
            name,
            parameters,
            return_type,
            _standalone_read_body(body),
        )
        cursor.execute(_create_or_replace_function(statement))
        cursor.execute(
            "REVOKE ALL ON FUNCTION "
            + v024_activation_functions.DEFINER_SCHEMA
            + "."
            + name
            + "("
            + argument_types
            + ") FROM PUBLIC"
        )


def upgrade(cursor: object) -> None:
    """Apply the candidate in an explicitly reviewed migration transaction."""
    _alter_invitation_constraints(cursor)
    _replace_definer_functions(cursor)
