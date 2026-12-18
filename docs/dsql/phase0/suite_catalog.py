"""Suite `catalog`: CT-01 and CT-02 (start-up validators without pg_proc, controls 12, 13).

The validating runtime role (probe_runtime_a) must be able to read the catalog
sources. A deliberate drift (an extra grant, a changed body, an extra grantee)
must be visible through those sources.
"""

import hashlib

import dsql_probe_lib as lib
import probe_fixtures as fx

NOTES = "probe.notes"
SIGNATURE = "probe.ct02_fn(bytea)"

SOURCES = (
    ("pg_class.relacl", "SELECT c.relname, c.relacl::text FROM pg_catalog.pg_class AS c JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace WHERE n.nspname = 'probe'"),
    ("pg_attribute.attacl", "SELECT a.attname, a.attacl::text FROM pg_catalog.pg_attribute AS a WHERE a.attrelid = 'probe.secrets'::regclass AND a.attnum > 0"),
    ("pg_namespace", "SELECT nspname, nspacl::text FROM pg_catalog.pg_namespace WHERE nspname = 'probe'"),
    ("pg_roles", "SELECT rolname, rolcanlogin, rolinherit, rolsuper FROM pg_catalog.pg_roles WHERE rolname LIKE 'probe_%'"),
    ("pg_auth_members", "SELECT count(*) FROM pg_catalog.pg_auth_members"),
    ("pg_db_role_setting", "SELECT count(*) FROM pg_catalog.pg_db_role_setting"),
    ("pg_default_acl", "SELECT count(*) FROM pg_catalog.pg_default_acl"),
    ("pg_shdepend", "SELECT count(*) FROM pg_catalog.pg_shdepend"),
    ("to_regprocedure", "SELECT to_regprocedure('probe.redeem_invitation(bytea,bigint,bigint)')::text"),
    ("pg_get_functiondef", "SELECT pg_catalog.pg_get_functiondef(to_regprocedure('probe.redeem_invitation(bytea,bigint,bigint)'))"),
    ("has_table_privilege", "SELECT has_table_privilege('probe_runtime_a', 'probe.records', 'SELECT')"),
    ("has_any_column_privilege", "SELECT has_any_column_privilege('probe_runtime_a', 'probe.records', 'SELECT')"),
    ("has_column_privilege", "SELECT has_column_privilege('probe_runtime_a', 'probe.secrets', 'secret_value', 'SELECT')"),
    ("has_schema_privilege", "SELECT has_schema_privilege('probe_runtime_a', 'probe', 'USAGE')"),
    ("has_function_privilege", "SELECT has_function_privilege('probe_runtime_a', 'probe.redeem_invitation(bytea,bigint,bigint)', 'EXECUTE')"),
    ("has_database_privilege", "SELECT has_database_privilege('probe_runtime_a', current_database(), 'CONNECT')"),
    ("has_sequence_privilege (function exists)", "SELECT to_regprocedure('pg_catalog.has_sequence_privilege(name,text,text)')::text"),
    ("has_type_privilege", "SELECT has_type_privilege('probe_runtime_a', 'text', 'USAGE')"),
    ("has_language_privilege", "SELECT has_language_privilege('probe_runtime_a', 'sql', 'USAGE')"),
    ("pg_constraint", "SELECT conname, contype FROM pg_catalog.pg_constraint WHERE conrelid = 'probe.invitation_consumptions'::regclass"),
    ("pg_get_constraintdef", "SELECT pg_catalog.pg_get_constraintdef(c.oid) FROM pg_catalog.pg_constraint AS c WHERE c.conrelid = 'probe.invitation_consumptions'::regclass"),
    ("pg_index.indisvalid", "SELECT i.indexrelid::regclass::text, i.indisvalid, i.indisunique FROM pg_catalog.pg_index AS i WHERE i.indrelid = 'probe.invitation_consumptions'::regclass"),
    ("pg_get_indexdef", "SELECT pg_catalog.pg_get_indexdef(i.indexrelid) FROM pg_catalog.pg_index AS i WHERE i.indrelid = 'probe.invitation_consumptions'::regclass"),
    ("pg_attrdef", "SELECT count(*) FROM pg_catalog.pg_attrdef"),
    ("pg_get_expr", "SELECT pg_catalog.pg_get_expr(d.adbin, d.adrelid) FROM pg_catalog.pg_attrdef AS d WHERE d.adrelid = 'probe.platform_guard'::regclass"),
    ("pg_settings", "SELECT name, setting FROM pg_catalog.pg_settings WHERE name = 'standard_conforming_strings'"),
    ("sys.iam_pg_role_mappings", "SELECT count(*) FROM sys.iam_pg_role_mappings"),
)


def acl_has_privilege(acl_text, grantee, letter):
    """Parse an aclitem array text and tell whether grantee holds a privilege letter."""
    if acl_text is None:
        return False
    cleaned = str(acl_text).strip()
    cleaned = cleaned.strip("{}")
    for entry in cleaned.split(","):
        parts = entry.split("=")
        if len(parts) != 2:
            continue
        name = parts[0].strip().strip('"')
        flags = parts[1].split("/")[0]
        if name == grantee and letter in flags:
            return True
    return False


def read_acl(conn, relation):
    outcome = lib.run_statement(
        conn, "SELECT c.relacl::text FROM pg_catalog.pg_class AS c WHERE c.oid = %s::regclass", (relation,)
    )
    if outcome.ok and len(outcome.rows) > 0:
        return outcome.rows[0][0]
    return None


def read_value_as_a(ctx, sql):
    """First value of a query run by the validating role (None when it fails)."""
    outcome = ctx.run_as(fx.ROLE_A, sql)
    if not outcome.ok:
        return None
    return outcome.first_value()


def check_one_drift(ctx, result, label, apply_sql, undo_sql, read_sql):
    """Apply a change as admin and require the value read by the validating role to change.

    Returns "detected", "not_detected" or "unsupported" (the statement was refused).
    """
    before = read_value_as_a(ctx, read_sql)
    apply_outcome = ctx.admin_run(apply_sql)
    result.step("drift " + label + ": " + lib.label(apply_sql, 70), apply_outcome)
    verdict = "unsupported"
    if apply_outcome.ok:
        after = read_value_as_a(ctx, read_sql)
        verdict = "not_detected"
        if before is not None and after is not None and before != after:
            verdict = "detected"
        result.step("drift " + label + " read", None, "before=" + str(before) + " after=" + str(after))
    undo_outcome = ctx.admin_run(undo_sql)
    if apply_outcome.ok and not undo_outcome.ok:
        result.flag_problem("could not undo drift " + label)
    result.fact("drift_" + label, verdict)
    return verdict


def run_extra_drifts(ctx, result):
    """Drift of IAM mappings, role memberships, the schema ACL and the default ACL."""
    good = True
    arn = "arn:aws:iam::" + ctx.config.account_id + ":role/dsql-phase0/ct01-dummy-never-used"
    ctx.admin_run("CREATE ROLE probe_ct01_dummy WITH LOGIN")
    try:
        mapping = check_one_drift(
            ctx, result, "iam_mapping",
            "AWS IAM GRANT probe_ct01_dummy TO '" + arn + "'",
            "AWS IAM REVOKE probe_ct01_dummy FROM '" + arn + "'",
            "SELECT count(*) FROM sys.iam_pg_role_mappings",
        )
    finally:
        ctx.admin_run("AWS IAM REVOKE probe_ct01_dummy FROM '" + arn + "'")
        ctx.admin_run("DROP ROLE IF EXISTS probe_ct01_dummy")
    membership = check_one_drift(
        ctx, result, "role_membership",
        "GRANT " + fx.ROLE_NOGRANT + " TO " + fx.ROLE_B,
        "REVOKE " + fx.ROLE_NOGRANT + " FROM " + fx.ROLE_B,
        "SELECT count(*) FROM pg_catalog.pg_auth_members",
    )
    schema_acl = check_one_drift(
        ctx, result, "schema_acl",
        "GRANT CREATE ON SCHEMA probe TO " + fx.ROLE_B,
        "REVOKE CREATE ON SCHEMA probe FROM " + fx.ROLE_B,
        "SELECT nspacl::text FROM pg_catalog.pg_namespace WHERE nspname = 'probe'",
    )
    default_acl = check_one_drift(
        ctx, result, "default_acl",
        "ALTER DEFAULT PRIVILEGES IN SCHEMA probe GRANT SELECT ON TABLES TO " + fx.ROLE_B,
        "ALTER DEFAULT PRIVILEGES IN SCHEMA probe REVOKE SELECT ON TABLES FROM " + fx.ROLE_B,
        "SELECT count(*) FROM pg_catalog.pg_default_acl",
    )
    for verdict in (mapping, membership, schema_acl, default_acl):
        if verdict == "not_detected":
            good = False
    return good


def probe_ct01(ctx, result):
    result.set_invariant(
        "Every catalog source needed by the start-up validators is readable by the validating "
        "runtime role, and a deliberate drift (an extra table grant and an extra column grant) "
        "is detected through those sources."
    )
    if fx.apply_baseline_grants(ctx, result) > 0:
        result.error("preparation failed")
        return
    conn = ctx.open_role(fx.ROLE_A)
    unreadable = []
    try:
        for source in SOURCES:
            outcome = lib.run_statement(conn, source[1])
            result.step("read " + source[0], outcome, "rows=" + str(len(outcome.rows)))
            if not outcome.ok:
                unreadable.append(source[0] + ":" + outcome.sqlstate)
    finally:
        lib.close_quietly(conn)
    result.fact("unreadable_sources", unreadable)
    sequence_probe = ctx.run_as(
        fx.ROLE_A,
        "SELECT c.oid::regclass::text, has_sequence_privilege('probe_runtime_a', c.oid, 'USAGE') "
        "FROM pg_catalog.pg_class AS c WHERE c.relkind = 'S' LIMIT 1",
    )
    result.step("has_sequence_privilege on an existing sequence (optional)", sequence_probe, "rows=" + str(len(sequence_probe.rows)))
    result.fact("sequence_privilege_testable", sequence_probe.ok and len(sequence_probe.rows) > 0)

    # Deliberate drift 1: an extra table privilege for role B.
    drift_ok = True
    try:
        before = ctx.run_as(fx.ROLE_A, "SELECT has_table_privilege('probe_runtime_b', 'probe.notes', 'DELETE')")
        result.step("drift 1 baseline: has_table_privilege DELETE", before)
        grant = ctx.admin_run("GRANT DELETE ON TABLE " + NOTES + " TO " + fx.ROLE_B)
        result.step("drift 1: admin grants DELETE to role B", grant)
        after = ctx.run_as(fx.ROLE_A, "SELECT has_table_privilege('probe_runtime_b', 'probe.notes', 'DELETE')")
        result.step("drift 1: has_table_privilege after", after)
        acl_conn = ctx.open_role(fx.ROLE_A)
        acl_text = read_acl(acl_conn, NOTES)
        lib.close_quietly(acl_conn)
        acl_detects = acl_has_privilege(acl_text, fx.ROLE_B, "d")
        result.fact("drift1_detected_by_has_privilege", after.ok and after.first_value() is True)
        result.fact("drift1_detected_by_relacl", acl_detects)
        baseline_clean = before.ok and before.first_value() is False
        drift_ok = baseline_clean and after.ok and after.first_value() is True and acl_detects
        # Drift 2: an extra column privilege.
        col_grant = ctx.admin_run("GRANT SELECT (secret_value) ON TABLE probe.secrets TO " + fx.ROLE_B)
        result.step("drift 2: admin grants a secret column to role B", col_grant)
        result.fact("column_grant_supported", col_grant.ok)
        col_check = ctx.run_as(fx.ROLE_A, "SELECT has_column_privilege('probe_runtime_b', 'probe.secrets', 'secret_value', 'SELECT')")
        result.step("drift 2: has_column_privilege after", col_check)
        col_acl = ctx.run_as(fx.ROLE_A, "SELECT a.attacl::text FROM pg_catalog.pg_attribute AS a WHERE a.attrelid = 'probe.secrets'::regclass AND a.attname = 'secret_value'")
        result.step("drift 2: attacl after", col_acl)
        col_acl_text = col_acl.first_value()
        result.fact("drift2_detected_by_has_privilege", col_check.ok and col_check.first_value() is True)
        result.fact("drift2_detected_by_attacl", acl_has_privilege(col_acl_text, fx.ROLE_B, "r"))
        if col_grant.ok:
            drift_ok = drift_ok and col_check.ok and col_check.first_value() is True
        else:
            # Column GRANT unsupported: record it instead of failing CT-01.
            result.fact("column_privileges_unsupported", col_grant.sqlstate)
    finally:
        ctx.admin_run("REVOKE DELETE ON TABLE " + NOTES + " FROM " + fx.ROLE_B)
        ctx.admin_run("REVOKE SELECT (secret_value) ON TABLE probe.secrets FROM " + fx.ROLE_B)
    restored = ctx.run_as(fx.ROLE_A, "SELECT has_table_privilege('probe_runtime_b', 'probe.notes', 'DELETE')")
    result.step("drift removed: has_table_privilege", restored)
    extra_ok = run_extra_drifts(ctx, result)
    result.decide(
        len(unreadable) == 0 and drift_ok and extra_ok and restored.ok and restored.first_value() is False,
        "all catalog sources are readable and every drift was detected",
        "unreadable=" + ",".join(unreadable) + " drift_detected=" + str(drift_ok) + " extra_drifts=" + str(extra_ok),
    )


def create_ct02_function(ctx, result, body, with_owner):
    """(Re)create probe.ct02_fn(bytea) with the given body. Returns failures."""
    statements = [
        "DROP FUNCTION IF EXISTS probe.ct02_fn(bytea)",
        "CREATE FUNCTION probe.ct02_fn(p bytea) RETURNS integer LANGUAGE sql SECURITY DEFINER "
        "SET search_path = pg_catalog, pg_temp AS $$ " + body + " $$",
        "REVOKE EXECUTE ON FUNCTION probe.ct02_fn(bytea) FROM PUBLIC",
        "GRANT EXECUTE ON FUNCTION probe.ct02_fn(bytea) TO " + fx.ROLE_A,
    ]
    if with_owner:
        statements.append("GRANT CREATE ON SCHEMA probe TO " + fx.ROLE_OWNER)
        statements.append("ALTER FUNCTION probe.ct02_fn(bytea) OWNER TO " + fx.ROLE_OWNER)
        statements.append("REVOKE CREATE ON SCHEMA probe FROM " + fx.ROLE_OWNER)
    failures = 0
    for sql in statements:
        outcome = ctx.admin_run(sql)
        result.step("ct02 setup: " + lib.label(sql, 80), outcome)
        if not outcome.ok:
            failures = failures + 1
    return failures


def definer_hash(ctx):
    """Hash of pg_get_functiondef as the validating role reads it (None if unreadable)."""
    outcome = ctx.run_as(fx.ROLE_A, "SELECT pg_catalog.pg_get_functiondef(to_regprocedure('probe.ct02_fn(bytea)'))")
    if not outcome.ok or outcome.first_value() is None:
        return None
    return hashlib.sha256(str(outcome.first_value()).encode("utf-8")).hexdigest()


def executable_roles(ctx, signature):
    """Roles that can EXECUTE the function, from pg_roles in ONE query, plus PUBLIC.

    Returns (names, public_can_execute). names is None when the query fails.
    public_can_execute is True/False, or None when it could not be tested.
    """
    listing = ctx.run_as(
        fx.ROLE_A,
        "SELECT r.rolname FROM pg_catalog.pg_roles AS r "
        "WHERE has_function_privilege(r.oid, %s::text, 'EXECUTE') ORDER BY r.rolname",
        (signature,),
    )
    if not listing.ok:
        return None, None
    names = []
    for row in listing.rows:
        names.append(row[0])
    public = ctx.run_as(fx.ROLE_A, "SELECT has_function_privilege(0::oid, %s::text, 'EXECUTE')", (signature,))
    if public.ok:
        return names, public.first_value() is True
    fallback = ctx.run_as(
        fx.ROLE_A, "SELECT has_function_privilege(%s, %s::text, 'EXECUTE')", (fx.ROLE_NOGRANT, signature)
    )
    if fallback.ok:
        return names, fallback.first_value() is True
    return names, None


def unexpected_roles(names, allowed):
    unexpected = []
    for name in names:
        if name not in allowed:
            unexpected.append(name)
    return unexpected


def probe_ct02(ctx, result):
    result.set_invariant(
        "The five facts that prove a definer function (body and flags, owner from pg_shdepend, "
        "exact EXECUTE grantees incl. PUBLIC, completeness) are readable by the validating role "
        "and a drift (changed body, extra grantee, overload, new function) is detected."
    )
    if fx.apply_baseline_grants(ctx, result) > 0:
        result.error("preparation failed")
        return
    if create_ct02_function(ctx, result, "SELECT 1", True) > 0:
        result.error("function setup failed")
        return
    facts_ok = {}
    base_hash = definer_hash(ctx)
    facts_ok["fact_1_2_body_and_flags"] = base_hash is not None
    result.step("fact 1+2: hash of pg_get_functiondef", None, "readable=" + str(base_hash is not None))

    owner = ctx.run_as(
        fx.ROLE_A,
        "SELECT (SELECT r.rolname FROM pg_catalog.pg_roles AS r WHERE r.oid = d.refobjid) "
        "FROM pg_catalog.pg_shdepend AS d WHERE d.classid = 'pg_catalog.pg_proc'::regclass "
        "AND d.objid = to_regprocedure('probe.ct02_fn(bytea)')::oid AND d.deptype = 'o'",
    )
    result.step("fact 3: owner from pg_shdepend", owner)
    facts_ok["fact_3_owner"] = owner.ok and owner.first_value() == fx.ROLE_OWNER

    allowed_roles = (fx.ROLE_A, fx.ROLE_OWNER, "admin")
    base_roles, base_public = executable_roles(ctx, SIGNATURE)
    result.step("fact 4: EXECUTE grantees", None, "roles=" + str(base_roles) + " public=" + str(base_public))
    fact_4 = base_roles is not None and fx.ROLE_A in base_roles and base_public is False
    if base_roles is not None:
        fact_4 = fact_4 and len(unexpected_roles(base_roles, allowed_roles)) == 0
    facts_ok["fact_4_grantees"] = fact_4
    result.fact("baseline_executable_roles", base_roles)
    result.fact("baseline_public_can_execute", base_public)

    schema_creators = []
    for role in (fx.ROLE_A, fx.ROLE_B, fx.ROLE_OWNER, fx.ROLE_NOGRANT):
        check = ctx.run_as(fx.ROLE_A, "SELECT has_schema_privilege(%s, 'probe', 'CREATE')", (role,))
        if check.ok and check.first_value() is True:
            schema_creators.append(role)
    result.fact("roles_with_schema_create", schema_creators)
    facts_ok["fact_5_compensation_no_runtime_create"] = len(schema_creators) == 0

    listing = ctx.run_as(
        fx.ROLE_A,
        "SELECT p.proname FROM pg_catalog.pg_proc AS p JOIN pg_catalog.pg_namespace AS n "
        "ON n.oid = p.pronamespace WHERE n.nspname = 'probe'",
    )
    result.step("fact 5: function listing of the schema (overloads, new functions)", listing)
    facts_ok["fact_5_listing_available"] = listing.ok
    result.fact("facts", facts_ok)

    # Drift A: changed body.
    create_ct02_function(ctx, result, "SELECT 2", True)
    changed_hash = definer_hash(ctx)
    body_detected = base_hash is not None and changed_hash is not None and changed_hash != base_hash
    result.fact("drift_changed_body_detected", body_detected)

    # Drift B: extra grantee.
    ctx.admin_run("GRANT EXECUTE ON FUNCTION probe.ct02_fn(bytea) TO " + fx.ROLE_B)
    drift_roles, drift_public = executable_roles(ctx, SIGNATURE)
    grantee_detected = drift_roles is not None and fx.ROLE_B in drift_roles
    ctx.admin_run("GRANT EXECUTE ON FUNCTION probe.ct02_fn(bytea) TO PUBLIC")
    public_roles, public_flag = executable_roles(ctx, SIGNATURE)
    public_detected = public_flag is True
    result.fact("drift_public_grantee_detected", public_detected)
    ctx.admin_run("REVOKE EXECUTE ON FUNCTION probe.ct02_fn(bytea) FROM PUBLIC")
    result.fact("drift_extra_grantee_detected", grantee_detected)
    ctx.admin_run("REVOKE EXECUTE ON FUNCTION probe.ct02_fn(bytea) FROM " + fx.ROLE_B)

    # Drift C and D: an overload and a new function.
    ctx.admin_run("DROP FUNCTION IF EXISTS probe.ct02_fn(bytea, bigint)")
    ctx.admin_run("DROP FUNCTION IF EXISTS probe.ct02_extra_fn()")
    ctx.admin_run(
        "CREATE FUNCTION probe.ct02_fn(p bytea, q bigint) RETURNS integer LANGUAGE sql AS $$ SELECT 3 $$"
    )
    ctx.admin_run("CREATE FUNCTION probe.ct02_extra_fn() RETURNS integer LANGUAGE sql AS $$ SELECT 4 $$")
    after_listing = ctx.run_as(
        fx.ROLE_A,
        "SELECT p.proname || '/' || p.pronargs FROM pg_catalog.pg_proc AS p JOIN "
        "pg_catalog.pg_namespace AS n ON n.oid = p.pronamespace WHERE n.nspname = 'probe'",
    )
    result.step("drift: listing after an overload and a new function", after_listing)
    overload_detected = False
    new_function_detected = False
    if after_listing.ok:
        for row in after_listing.rows:
            if row[0] == "ct02_fn/2":
                overload_detected = True
            if row[0] == "ct02_extra_fn/0":
                new_function_detected = True
    result.fact("drift_overload_detected", overload_detected)
    result.fact("drift_new_function_detected", new_function_detected)
    ctx.admin_run("DROP FUNCTION IF EXISTS probe.ct02_fn(bytea, bigint)")
    ctx.admin_run("DROP FUNCTION IF EXISTS probe.ct02_extra_fn()")

    missing = []
    for key in facts_ok:
        if not facts_ok[key]:
            missing.append(key)
    if not body_detected:
        missing.append("drift_changed_body")
    if not grantee_detected:
        missing.append("drift_extra_grantee")
    if not public_detected:
        missing.append("drift_public_grantee")
    if not overload_detected:
        missing.append("drift_overload")
    if not new_function_detected:
        missing.append("drift_new_function")
    result.fact("not_provable_or_not_detected", missing)
    result.decide(
        len(missing) == 0,
        "all five facts are provable and every drift was detected",
        "NO-GO unless a compensating control is accepted; missing: " + ",".join(missing),
    )


PROBES = (
    ("CT-01", probe_ct01),
    ("CT-02", probe_ct02),
)
