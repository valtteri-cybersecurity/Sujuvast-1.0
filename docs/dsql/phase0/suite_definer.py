"""Suite `definer`: DF-01 ... DF-08 (SECURITY DEFINER boundary, controls 6, 7, 9, 10, 11, 26).

The definer function is a small synthetic version of the v024 shape:
probe.redeem_invitation (see sql/setup_synthetic.sql).
"""

import hashlib
import time

import dsql_probe_lib as lib
import probe_fixtures as fx

CALL_REDEEM = "SELECT probe.redeem_invitation(%s::bytea, %s::bigint, %s::bigint)"


def create_definer_function(ctx, result, name, body_sql, owner_role, extra_grants):
    """Create a no-argument definer function owned by owner_role. Returns failures."""
    statements = []
    statements.append("DROP FUNCTION IF EXISTS probe." + name + "()")
    statements.append(
        "CREATE FUNCTION probe." + name + "() RETURNS bigint LANGUAGE sql "
        "SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$ " + body_sql + " $$"
    )
    statements.append("REVOKE EXECUTE ON FUNCTION probe." + name + "() FROM PUBLIC")
    if owner_role is not None:
        # PostgreSQL requires CREATE on the schema for the new owner; it is
        # given only for the transfer and removed again.
        statements.append("GRANT CREATE ON SCHEMA probe TO " + owner_role)
        statements.append("ALTER FUNCTION probe." + name + "() OWNER TO " + owner_role)
        statements.append("REVOKE CREATE ON SCHEMA probe FROM " + owner_role)
    for role in extra_grants:
        statements.append("GRANT EXECUTE ON FUNCTION probe." + name + "() TO " + role)
    failures = 0
    for sql in statements:
        outcome = ctx.admin_run(sql)
        result.step(name + " setup: " + lib.label(sql, 80), outcome)
        if not outcome.ok:
            failures = failures + 1
    return failures


def call_outcome(outcomes):
    """Return the outcome of the statement inside run_transaction (after BEGIN)."""
    if len(outcomes) > 1:
        return outcomes[1]
    return outcomes[0]


def prepare(ctx, result):
    failures = fx.apply_baseline_grants(ctx, result)
    fx.reset_core_rows(ctx)
    return failures == 0


def probe_df01(ctx, result):
    result.set_invariant(
        "A SECURITY DEFINER LANGUAGE sql function with a multi-statement body and "
        "data-modifying CTEs creates, runs and commits its writes; a second redemption "
        "of the same token consumes nothing; a role without EXECUTE is refused."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    invitation_id = lib.new_unique_id()
    token, digest = fx.new_token_pair()
    fx.seed_invitation(ctx, invitation_id, 1, digest)
    guard_before = fx.count_rows(ctx, "SELECT guard_version FROM probe.platform_guard WHERE id = 1")
    org_before = fx.count_rows(ctx, "SELECT security_version FROM probe.organizations WHERE id = 1")
    fence_before = fx.count_rows(ctx, "SELECT fence_version FROM probe.account_fences WHERE user_id = 3")

    conn = ctx.open_role(fx.ROLE_A, autocommit=True)
    try:
        committed, outcomes = lib.run_transaction(
            conn, [(CALL_REDEEM, (token, 3, lib.new_unique_id()))]
        )
        first_call = call_outcome(outcomes)
        result.step("positive: first redemption", first_call)
        returned = None
        if len(first_call.rows) > 0:
            returned = first_call.rows[0][0]
        second_committed, second_outcomes = lib.run_transaction(
            conn, [(CALL_REDEEM, (token, 3, lib.new_unique_id()))]
        )
        second = call_outcome(second_outcomes)
        result.step("negative: second redemption of the same token", second)
    finally:
        lib.close_quietly(conn)
    second_value = None
    if len(second.rows) > 0:
        second_value = second.rows[0][0]

    consumptions = fx.count_rows(
        ctx,
        "SELECT count(*) FROM probe.invitation_consumptions WHERE invitation_id = %s",
        (invitation_id,),
    )
    guard_after = fx.count_rows(ctx, "SELECT guard_version FROM probe.platform_guard WHERE id = 1")
    org_after = fx.count_rows(ctx, "SELECT security_version FROM probe.organizations WHERE id = 1")
    fence_after = fx.count_rows(ctx, "SELECT fence_version FROM probe.account_fences WHERE user_id = 3")
    result.fact("consumption_rows", consumptions)
    result.fact("guard_increment", guard_after - guard_before)
    result.fact("organization_increment", org_after - org_before)
    result.fact("fence_increment", fence_after - fence_before)

    no_execute = ctx.admin_run("SELECT has_function_privilege('probe_nogrant', %s, 'EXECUTE')", (fx.REDEEM_FUNCTION,))
    result.step("negative: has_function_privilege for a role without grant", no_execute)
    nobody_can_execute = no_execute.ok and no_execute.first_value() is False

    # The definer must really elevate and be owned by the unmapped owner role.
    owner = fx.owner_of_function(ctx, fx.REDEEM_FUNCTION)
    direct_read = ctx.run_as(fx.ROLE_A, "SELECT count(*) FROM probe.owner_only_data")
    result.step("elevation: direct read of the owner-only table by the runtime role", direct_read)
    elevated = ctx.run_as(fx.ROLE_A, "SELECT probe.read_owner_only()")
    result.step("elevation: the definer function returns the owner-only data", elevated)
    owner_ok = owner == fx.ROLE_OWNER
    elevation_ok = (
        direct_read.is_privilege_denied() and elevated.ok and elevated.first_value() == "owner-only-value"
    )
    result.fact("function_owner", owner)
    if not owner_ok:
        result.fact("blocker", "the function owner is not the unmapped owner role: the activation boundary is lost")

    result.decide(
        committed
        and returned == invitation_id
        and consumptions == 1
        and second_value is None
        and (guard_after - guard_before) >= 1
        and (org_after - org_before) >= 1
        and (fence_after - fence_before) >= 1
        and nobody_can_execute
        and owner_ok
        and elevation_ok,
        "the definer function created, ran, committed once, refused the replay, is owned by the owner role and elevates",
        "committed=" + str(committed) + " returned_ok=" + str(returned == invitation_id)
        + " consumptions=" + str(consumptions) + " replay_value=" + str(second_value)
        + " no_execute_ok=" + str(nobody_can_execute) + " owner=" + str(owner)
        + " elevation_ok=" + str(elevation_ok),
    )


def probe_df02(ctx, result):
    result.set_invariant(
        "A function-level SET search_path = pg_catalog, pg_temp keeps the definer body on "
        "pg_catalog objects, even when an attacker object probe_attack.sha256 exists and the "
        "caller put probe_attack first in its own search_path."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    expected_hex = hashlib.sha256(b"abc").hexdigest()
    statements = []
    statements.append("DROP SCHEMA IF EXISTS probe_attack CASCADE")
    statements.append("CREATE SCHEMA probe_attack")
    statements.append(
        "CREATE FUNCTION probe_attack.sha256(bytea) RETURNS bytea LANGUAGE sql "
        "AS $$ SELECT pg_catalog.decode('aa', 'hex') $$"
    )
    statements.append("GRANT USAGE ON SCHEMA probe_attack TO " + fx.ROLE_A)
    statements.append("DROP FUNCTION IF EXISTS probe.df02_fixed(bytea)")
    statements.append("DROP FUNCTION IF EXISTS probe.df02_loose(bytea)")
    statements.append(
        "CREATE FUNCTION probe.df02_fixed(p bytea) RETURNS text LANGUAGE sql "
        "SECURITY DEFINER SET search_path = pg_catalog, pg_temp "
        "AS $$ SELECT encode(sha256(p), 'hex') $$"
    )
    statements.append(
        "CREATE FUNCTION probe.df02_loose(p bytea) RETURNS text LANGUAGE sql "
        "SECURITY DEFINER AS $$ SELECT encode(sha256(p), 'hex') $$"
    )
    statements.append("REVOKE EXECUTE ON FUNCTION probe.df02_fixed(bytea) FROM PUBLIC")
    statements.append("REVOKE EXECUTE ON FUNCTION probe.df02_loose(bytea) FROM PUBLIC")
    statements.append("GRANT EXECUTE ON FUNCTION probe.df02_fixed(bytea) TO " + fx.ROLE_A)
    statements.append("GRANT EXECUTE ON FUNCTION probe.df02_loose(bytea) TO " + fx.ROLE_A)
    setup_failures = 0
    for sql in statements:
        outcome = ctx.admin_run(sql)
        result.step("df02 setup: " + lib.label(sql, 80), outcome)
        if (not outcome.ok) and sql.startswith("CREATE"):
            setup_failures = setup_failures + 1
    conn = ctx.open_role(fx.ROLE_A)
    fixed_value = None
    loose_value = None
    try:
        set_path = lib.run_statement(conn, "SET search_path = probe_attack, pg_catalog")
        result.step("attacker search_path = probe_attack, pg_catalog", set_path)
        fixed = lib.run_statement(conn, "SELECT probe.df02_fixed(%s::bytea)", (b"abc",))
        result.step("positive: function WITH SET search_path", fixed)
        loose = lib.run_statement(conn, "SELECT probe.df02_loose(%s::bytea)", (b"abc",))
        result.step("control: function WITHOUT SET search_path", loose)
        if fixed.ok:
            fixed_value = fixed.first_value()
        if loose.ok:
            loose_value = loose.first_value()
        create_attempt = lib.run_statement(
            conn,
            "CREATE FUNCTION probe.attacker_fn() RETURNS integer LANGUAGE sql AS $$ SELECT 1 $$",
        )
        result.step("negative: runtime role cannot create a function in probe", create_attempt)
        temp_attempt = lib.run_statement(conn, "CREATE TEMP TABLE df02_temp (x integer)")
        result.step("record: temporary table by the runtime role", temp_attempt)
        result.fact("temp_table_allowed", temp_attempt.ok)
    finally:
        lib.close_quietly(conn)
        ctx.admin_run("DROP SCHEMA IF EXISTS probe_attack CASCADE")
        ctx.admin_run("DROP FUNCTION IF EXISTS probe.attacker_fn()")
    attack_shown = loose_value is not None and loose_value != expected_hex
    result.fact("attack_demonstrated_on_unfixed_function", attack_shown)
    result.fact("fixed_function_correct", fixed_value == expected_hex)
    if setup_failures > 0:
        result.error("the function setup failed")
        return
    if fixed_value != expected_hex:
        result.failed("the function with a fixed search_path resolved to the attacker object")
        return
    if not create_attempt.is_privilege_denied():
        result.failed("the runtime role could create a function (CREATE not refused)")
        return
    if not attack_shown:
        result.recorded(
            "fixed function is correct, but the shadowing attack was not shown to work "
            "on the unfixed function, so the evidence is weak"
        )
        return
    result.passed("the fixed function ignored probe_attack.sha256; the unfixed one was hijacked")


def probe_df03(ctx, result):
    result.set_invariant(
        "ALTER FUNCTION ... OWNER TO an unmapped LOGIN role works, the owner is provable "
        "from a catalog (pg_shdepend, not only by behaviour), and nobody can connect as "
        "that owner. Otherwise the activation boundary is a BLOCKER."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    name = "df03_fn"
    failures = create_definer_function(ctx, result, name, "SELECT 1::bigint", None, [])
    if failures > 0:
        result.error("function setup failed")
        return
    ctx.admin_run("REVOKE CREATE ON SCHEMA probe FROM " + fx.ROLE_OWNER)
    without_create = ctx.admin_run("ALTER FUNCTION probe.df03_fn() OWNER TO " + fx.ROLE_OWNER)
    result.step("transfer WITHOUT CREATE on the schema for the new owner", without_create)
    result.fact("transfer_without_schema_create_ok", without_create.ok)
    transferred = without_create.ok
    if not transferred:
        ctx.admin_run("GRANT CREATE ON SCHEMA probe TO " + fx.ROLE_OWNER)
        with_create = ctx.admin_run("ALTER FUNCTION probe.df03_fn() OWNER TO " + fx.ROLE_OWNER)
        result.step("transfer WITH CREATE on the schema for the new owner", with_create)
        result.fact("transfer_with_schema_create_ok", with_create.ok)
        transferred = with_create.ok
    # Hardening: the owner keeps no CREATE on the schema after the transfer.
    ctx.admin_run("REVOKE CREATE ON SCHEMA probe FROM " + fx.ROLE_OWNER)

    shdepend_owner = None
    shdepend = ctx.admin_run(
        "SELECT (SELECT r.rolname FROM pg_catalog.pg_roles AS r WHERE r.oid = d.refobjid) "
        "FROM pg_catalog.pg_shdepend AS d "
        "WHERE d.classid = 'pg_catalog.pg_proc'::regclass "
        "AND d.objid = to_regprocedure('probe.df03_fn()')::oid AND d.deptype = 'o'"
    )
    result.step("owner proof: pg_shdepend", shdepend)
    if shdepend.ok and len(shdepend.rows) > 0:
        shdepend_owner = shdepend.rows[0][0]
    proowner = ctx.admin_run(
        "SELECT pg_catalog.pg_get_userbyid(p.proowner) FROM pg_catalog.pg_proc AS p "
        "WHERE p.oid = to_regprocedure('probe.df03_fn()')::oid"
    )
    result.step("owner proof (alternative): pg_proc.proowner", proowner)
    proowner_value = None
    if proowner.ok and len(proowner.rows) > 0:
        proowner_value = proowner.rows[0][0]
    result.fact("owner_from_pg_shdepend", shdepend_owner)
    result.fact("owner_from_pg_proc", proowner_value)

    control_a = ctx.run_as(fx.ROLE_A, "SELECT 1")
    result.step("positive control: role A connects with its own token", control_a)
    refused_other = ctx.run_as(fx.ROLE_A, "SELECT 1", user=fx.ROLE_OWNER)
    result.step("negative: connect as the owner with another role's token", refused_other)
    owner_arn = ctx.config.role_arns.get(fx.ROLE_OWNER)
    owner_refused = refused_other.is_authentication_denied()
    inconclusive_connect = (not refused_other.ok) and (not refused_other.is_authentication_denied())
    if owner_arn is not None:
        own_token = ctx.run_as(fx.ROLE_OWNER, "SELECT 1")
        result.step("negative: connect as the owner with the owner-probe IAM role", own_token)
        owner_refused = owner_refused and own_token.is_authentication_denied()
        if (not own_token.ok) and (not own_token.is_authentication_denied()):
            inconclusive_connect = True
    if not control_a.ok:
        result.error("the positive control failed: role A cannot connect")
        return

    provable = shdepend_owner == fx.ROLE_OWNER
    result.fact("catalog_proof_by_shdepend", provable)
    result.fact("catalog_proof_by_pg_proc_only", proowner_value == fx.ROLE_OWNER)
    if not transferred:
        result.fact("blocker", "ALTER FUNCTION OWNER TO refused: definer owner model fails")
        result.failed("owner transfer refused: BLOCKER for the activation boundary")
        return
    if not provable:
        result.fact("blocker", "no catalog proof of the owner (a behaviour probe is not accepted)")
        result.failed("transfer works but pg_shdepend does not prove the owner")
        return
    if inconclusive_connect:
        result.recorded("INCONCLUSIVE: a connect as the owner failed for a reason that is not an authentication denial")
        return
    result.decide(
        owner_refused,
        "transfer works, pg_shdepend proves the owner, the owner cannot connect",
        "the owner role could be used to connect",
    )


def probe_df04(ctx, result):
    result.set_invariant(
        "A definer function runs with the OWNER's rights, not the admin's: a function that "
        "reads a table on which the owner has no SELECT is refused (42501), one that reads "
        "an owner-readable table works."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    ctx.admin_run("DELETE FROM probe.secrets WHERE id = 1")
    ctx.admin_run("INSERT INTO probe.secrets (id, secret_value, label) VALUES (1, 'synthetic-secret', 'l')")
    ctx.admin_run("REVOKE ALL ON TABLE probe.secrets FROM " + fx.ROLE_OWNER)
    failures = create_definer_function(
        ctx, result, "df04_allowed", "SELECT count(*) FROM probe.owner_only_data", fx.ROLE_OWNER, [fx.ROLE_A]
    )
    failures = failures + create_definer_function(
        ctx, result, "df04_secret", "SELECT count(*) FROM probe.secrets", fx.ROLE_OWNER, [fx.ROLE_A]
    )
    if failures > 0:
        result.error("function setup failed (is DF-03 owner transfer possible?)")
        return
    allowed = ctx.run_as(fx.ROLE_A, "SELECT probe.df04_allowed()")
    result.step("positive: function reading an owner-readable table", allowed)
    secret = ctx.run_as(fx.ROLE_A, "SELECT probe.df04_secret()")
    result.step("negative: function reading a table the owner cannot read", secret)
    direct = ctx.run_as(fx.ROLE_A, "SELECT count(*) FROM probe.secrets")
    result.step("negative: runtime role reads the secret table directly", direct)
    admin_read = ctx.admin_run("SELECT count(*) FROM probe.secrets")
    result.step("control: admin can read the table", admin_read)
    direct_owner_only = ctx.run_as(fx.ROLE_A, "SELECT count(*) FROM probe.owner_only_data")
    result.step("elevation: direct read of the owner-only table is refused", direct_owner_only)
    owner = fx.owner_of_function(ctx, "probe.df04_allowed()")
    result.fact("function_owner", owner)
    result.decide(
        allowed.ok
        and allowed.first_value() == 1
        and direct_owner_only.is_privilege_denied()
        and owner == fx.ROLE_OWNER
        and secret.is_privilege_denied()
        and direct.is_privilege_denied()
        and admin_read.ok,
        "the definer ran with the owner's rights and could not read the secret table",
        "allowed=" + str(allowed.ok) + " secret_sqlstate=" + secret.sqlstate
        + " direct_sqlstate=" + direct.sqlstate,
    )


def probe_df05(ctx, result):
    result.set_invariant(
        "A runtime role cannot become the owner: SET ROLE owner, GRANT owner TO runtime and "
        "AWS IAM GRANT by the runtime role are all refused, and the identity does not change."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    arn = lib.validate_role_arn(ctx.role_arn(fx.ROLE_B))
    conn = ctx.open_role(fx.ROLE_A)
    refused = []
    accepted = []
    nologin = ctx.admin_run("ALTER ROLE " + fx.ROLE_OWNER + " NOLOGIN")
    result.step("control 7: the owner as a NOLOGIN role (DSQL needs LOGIN, so refusal is expected)", nologin)
    result.fact("owner_nologin_supported", nologin.ok)
    if nologin.ok:
        relogin = ctx.admin_run("ALTER ROLE " + fx.ROLE_OWNER + " LOGIN")
        result.step("restore: the owner role LOGIN again", relogin)
        if not relogin.ok:
            result.flag_problem("the owner role could not be restored to LOGIN")
    try:
        who = lib.run_statement(conn, "SELECT current_user")
        result.step("positive: current_user", who)
        attempts = (
            ("SET ROLE " + fx.ROLE_OWNER, "set_role"),
            ("SET SESSION AUTHORIZATION " + fx.ROLE_OWNER, "set_session_authorization"),
            ("GRANT " + fx.ROLE_OWNER + " TO " + fx.ROLE_A, "grant_owner_to_runtime"),
            ("AWS IAM GRANT " + fx.ROLE_OWNER + " TO '" + arn + "'", "aws_iam_grant"),
            (
                "CREATE OR REPLACE FUNCTION probe.redeem_invitation(p_token bytea, p_user_id bigint, "
                "p_row_id bigint) RETURNS bigint LANGUAGE sql AS $$ SELECT 1::bigint $$",
                "create_or_replace_definer_function",
            ),
            ("ALTER FUNCTION " + fx.REDEEM_FUNCTION + " SECURITY INVOKER", "alter_function_security_invoker"),
            ("ALTER FUNCTION " + fx.REDEEM_FUNCTION + " OWNER TO " + fx.ROLE_A, "alter_function_owner_to_self"),
            ("ALTER FUNCTION " + fx.REDEEM_FUNCTION + " SET search_path = public", "alter_function_search_path"),
        )
        for attempt in attempts:
            outcome = lib.run_statement(conn, attempt[0])
            result.step("negative: " + attempt[1], outcome)
            if outcome.ok:
                accepted.append(attempt[1])
            else:
                refused.append(attempt[1])
        after = lib.run_statement(conn, "SELECT current_user")
        result.step("current_user after the attempts", after)
        secret_read = lib.run_statement(conn, "SELECT count(*) FROM probe.secrets")
        result.step("bypass check: the secret table is still refused", secret_read)
    finally:
        lib.close_quietly(conn)
        revoke_map = ctx.admin_run("AWS IAM REVOKE " + fx.ROLE_OWNER + " FROM '" + arn + "'")
        revoke_member = ctx.admin_run("REVOKE " + fx.ROLE_OWNER + " FROM " + fx.ROLE_A)
        result.step("cleanup: IAM mapping of the owner revoked", revoke_map, "failure is fine when it was never mapped")
        result.step("cleanup: membership revoked", revoke_member)
        if "aws_iam_grant" in accepted and not revoke_map.ok:
            result.flag_problem("an accepted IAM mapping of the owner role could not be removed")
        if "grant_owner_to_runtime" in accepted and not revoke_member.ok:
            result.flag_problem("an accepted owner membership could not be removed")
        for tampered in ("create_or_replace_definer_function", "alter_function_security_invoker",
                         "alter_function_owner_to_self", "alter_function_search_path"):
            if tampered in accepted:
                result.flag_problem("the definer function was changed by an accepted attempt; rerun setup")
        owner_after = fx.owner_of_function(ctx, fx.REDEEM_FUNCTION)
    result.fact("owner_after_attempts", owner_after)
    result.fact("accepted_attempts", accepted)
    unchanged = who.ok and after.ok and who.first_value() == after.first_value()
    result.decide(
        len(accepted) == 0 and unchanged and secret_read.is_privilege_denied() and owner_after == fx.ROLE_OWNER,
        "every escalation and function-tampering attempt was refused; the identity and the owner did not change",
        "accepted escalation attempts: " + ",".join(accepted),
    )


def probe_df06(ctx, result):
    result.set_invariant(
        "A new function is not executable by PUBLIC after the explicit REVOKE (or after the "
        "default-privilege REVOKE). The window between CREATE and REVOKE is measured."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    conn_b = ctx.open_role(fx.ROLE_B)
    window_ms = -1
    default_acl_ok = False
    try:
        ctx.admin_run("DROP FUNCTION IF EXISTS probe.df06_fn1()")
        ctx.admin_run("DROP FUNCTION IF EXISTS probe.df06_fn2()")
        create = ctx.admin_run(
            "CREATE FUNCTION probe.df06_fn1() RETURNS integer LANGUAGE sql AS $$ SELECT 1 $$"
        )
        clock = lib.Stopwatch()
        result.step("CREATE FUNCTION (default privileges)", create)
        window_call = lib.run_statement(conn_b, "SELECT probe.df06_fn1()")
        result.step("window: role B calls the new function before any REVOKE", window_call)
        result.fact("public_execute_by_default", window_call.ok)
        revoke = ctx.admin_run("REVOKE EXECUTE ON FUNCTION probe.df06_fn1() FROM PUBLIC")
        window_ms = clock.elapsed_ms()
        result.step("explicit REVOKE EXECUTE FROM PUBLIC", revoke)
        result.fact("window_create_to_revoke_ms", window_ms)
        after = ctx.run_as(fx.ROLE_B, "SELECT probe.df06_fn1()")
        result.step("negative: role B after the explicit REVOKE", after)
        ctx.admin_run("GRANT EXECUTE ON FUNCTION probe.df06_fn1() TO " + fx.ROLE_A)
        granted = ctx.run_as(fx.ROLE_A, "SELECT probe.df06_fn1()")
        result.step("positive: role A with an explicit grant", granted)

        # Cluster-wide default privileges: only with --allow-cluster-wide-ddl (the scope
        # guard refuses it otherwise). Teardown undoes it.
        default_stmt = ctx.admin_run("ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC")
        result.step("ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC (RECORDED only)", default_stmt)
        result.fact("default_privilege_path_tested", default_stmt.ok)
        if default_stmt.ok:
            ctx.admin_run(
                "CREATE FUNCTION probe.df06_fn2() RETURNS integer LANGUAGE sql AS $$ SELECT 2 $$"
            )
            default_call = ctx.run_as(fx.ROLE_B, "SELECT probe.df06_fn2()")
            result.step("default-privilege path: role B on a fresh function", default_call)
            default_acl_ok = default_call.is_privilege_denied()
        result.fact("default_privileges_close_the_window", default_acl_ok)
    finally:
        lib.close_quietly(conn_b)
        if ctx.config.allow_cluster_wide_ddl:
            undo = ctx.admin_run("ALTER DEFAULT PRIVILEGES GRANT EXECUTE ON FUNCTIONS TO PUBLIC")
            if not undo.ok:
                result.flag_problem("could not restore the default EXECUTE for PUBLIC")
    if not window_call.ok:
        result.recorded("INCONCLUSIVE: role B could not call the new function before the REVOKE, so the "
                        "later refusal proves nothing (positive control failed: " + window_call.sqlstate + ")")
        return
    result.decide(
        revoke.ok and after.is_privilege_denied() and granted.ok,
        "PUBLIC cannot execute after the explicit REVOKE; window " + str(window_ms) + " ms",
        "PUBLIC could still execute after the REVOKE, or the explicit grant failed",
    )


def check_scalar(ctx, result, conn, name, sql, expected, params=None):
    """Run a scalar query and compare. Returns True when it equals expected."""
    outcome = lib.run_statement(conn, sql, params)
    value = None
    if outcome.ok and len(outcome.rows) > 0:
        value = outcome.rows[0][0]
    if isinstance(value, memoryview):
        value = bytes(value)
    equal = outcome.ok and value == expected
    result.step("DF-07 " + name, outcome, "equal=" + str(equal))
    if not equal:
        result.fact("mismatch_" + name, "got " + lib.label(str(value), 80) + " expected " + lib.label(str(expected), 80))
    return equal


def probe_df07(ctx, result):
    result.set_invariant(
        "The SQL functions and constructs of the definer bodies give the same results as "
        "PostgreSQL 16 (expected values are written into this probe)."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    ctx.admin_run("DROP FUNCTION IF EXISTS probe.df07_strict(integer)")
    ctx.admin_run("DROP FUNCTION IF EXISTS probe.df07_clock()")
    ctx.admin_run(
        "CREATE FUNCTION probe.df07_strict(a integer) RETURNS integer LANGUAGE sql STRICT "
        "AS $$ SELECT a + 1 $$"
    )
    ctx.admin_run(
        "CREATE FUNCTION probe.df07_clock() RETURNS timestamptz LANGUAGE sql VOLATILE "
        "AS $$ SELECT pg_catalog.clock_timestamp() $$"
    )
    conn = ctx.open_admin()
    failures = []
    try:
        checks = (
            ("sha256_abc", "SELECT encode(sha256(%s::bytea), 'hex')", hashlib.sha256(b"abc").hexdigest(), (b"abc",)),
            ("decode_hex", "SELECT decode('636172', 'hex')", b"car", None),
            ("bytea_concat_octet_length", "SELECT octet_length(decode('00ff', 'hex') || decode('aa', 'hex'))", 3, None),
            ("cardinality_bytea_array", "SELECT cardinality(ARRAY[decode('01', 'hex'), decode('02', 'hex')])", 2, None),
            ("unnest_bytea_array", "SELECT sum(octet_length(x))::integer FROM unnest(ARRAY[decode('01', 'hex'), decode('0203', 'hex')]) AS x", 3, None),
            ("strict_with_null", "SELECT probe.df07_strict(NULL)", None, None),
            ("strict_with_value", "SELECT probe.df07_strict(41)", 42, None),
            ("materialized_cte", "WITH c AS MATERIALIZED (SELECT 7 AS v) SELECT v FROM c", 7, None),
            (
                "jsonb_build_object_timestamptz",
                "SELECT jsonb_build_object('t', timestamptz '2026-01-02 03:04:05+00')::text",
                '{"t": "2026-01-02T03:04:05+00:00"}',
                None,
            ),
        )
        for check in checks:
            if not check_scalar(ctx, result, conn, check[0], check[1], check[2], check[3]):
                failures.append(check[0])

        # UPDATE ... FROM
        lib.run_statement(conn, "DELETE FROM probe.memberships WHERE id = 910001")
        lib.run_statement(
            conn,
            "INSERT INTO probe.memberships (id, organization_id, user_id, role, active, fence_version) "
            "VALUES (910001, 1, 5, 'member', true, 1)",
        )
        update = lib.run_statement(
            conn,
            "UPDATE probe.memberships AS m SET fence_version = f.fence_version + 10 "
            "FROM probe.account_fences AS f WHERE f.user_id = m.user_id AND m.id = 910001",
        )
        result.step("DF-07 update_from", update)
        after = lib.run_statement(conn, "SELECT fence_version FROM probe.memberships WHERE id = 910001")
        update_equal = update.ok and after.ok and after.first_value() == 11
        result.step("DF-07 update_from_result", after, "equal=" + str(update_equal))
        if not update_equal:
            failures.append("update_from")
        lib.run_statement(conn, "DELETE FROM probe.memberships WHERE id = 910001")

        # clock_timestamp() must move between two calls of the same transaction.
        lib.run_statement(conn, "BEGIN")
        first = lib.run_statement(conn, "SELECT probe.df07_clock()")
        time.sleep(0.2)
        second = lib.run_statement(conn, "SELECT probe.df07_clock()")
        lib.run_statement(conn, "COMMIT")
        clock_moves = (
            first.ok and second.ok and second.first_value() > first.first_value()
        )
        result.step("DF-07 clock_timestamp_per_call", second, "moves=" + str(clock_moves))
        if not clock_moves:
            failures.append("clock_timestamp_per_call")
    finally:
        lib.close_quietly(conn)
    result.fact("failed_checks", failures)
    result.decide(
        len(failures) == 0,
        "every construct gave the PostgreSQL 16 result",
        "differences from PostgreSQL 16: " + ",".join(failures),
    )


def probe_df08(ctx, result):
    result.set_invariant(
        "Records whether PL/pgSQL functions and procedures can be created and called "
        "(not used by the design, informational)."
    )
    ctx.admin_run("DROP FUNCTION IF EXISTS probe.df08_plpgsql()")
    create = ctx.admin_run(
        "CREATE FUNCTION probe.df08_plpgsql() RETURNS integer LANGUAGE plpgsql "
        "AS $$ BEGIN RETURN 7; END $$"
    )
    result.step("create PL/pgSQL function", create)
    call = ctx.admin_run("SELECT probe.df08_plpgsql()")
    result.step("call PL/pgSQL function", call)
    result.fact("plpgsql_function_supported", create.ok and call.ok and call.first_value() == 7)
    ctx.admin_run("DROP PROCEDURE IF EXISTS probe.df08_proc()")
    procedure = ctx.admin_run(
        "CREATE PROCEDURE probe.df08_proc() LANGUAGE plpgsql AS $$ BEGIN PERFORM 1; END $$"
    )
    result.step("create PL/pgSQL procedure", procedure)
    result.fact("plpgsql_procedure_supported", procedure.ok)
    ctx.admin_run("DROP PROCEDURE IF EXISTS probe.df08_proc()")
    result.recorded(
        "function supported=" + str(create.ok and call.ok) + " procedure supported=" + str(procedure.ok)
    )


EDIT_NOTE_SIGNATURE = "probe.edit_note(bigint, bigint, bigint, bigint, text)"

EDIT_NOTE_BODY = """
    WITH old AS (
        SELECT n.id, n.body, n.version
        FROM probe.notes AS n
        WHERE n.id = p_note_id AND n.organization_id = p_org AND n.created_by_user_id = p_actor
    ),
    changed AS (
        UPDATE probe.notes AS n
        SET body = p_body, version = n.version + 1
        FROM old
        WHERE n.id = old.id AND old.body IS DISTINCT FROM p_body
        RETURNING n.id AS note_id, old.body AS previous_body, old.version AS previous_version
    ),
    history AS (
        INSERT INTO probe.note_history (id, note_id, body, version)
        SELECT p_history_id, c.note_id, c.previous_body, c.previous_version
        FROM changed AS c
        RETURNING note_id
    )
    SELECT h.note_id FROM history AS h;
"""


def probe_df09(ctx, result):
    result.set_invariant(
        "Note history through a definer function with its OWN unmapped owner role (control 30): a "
        "changed body writes exactly one history row with the previous content, an unchanged body "
        "writes none, other organizations and actors change nothing, the runtime role cannot UPDATE "
        "the note or INSERT history directly, and the activation owner has no rights on care records."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    note_id = lib.new_unique_id()
    statements = [
        "GRANT USAGE ON SCHEMA probe TO " + fx.NOTE_OWNER,
        "GRANT SELECT, UPDATE ON TABLE probe.notes TO " + fx.NOTE_OWNER,
        "GRANT INSERT ON TABLE probe.note_history TO " + fx.NOTE_OWNER,
        "DROP FUNCTION IF EXISTS " + EDIT_NOTE_SIGNATURE,
        "CREATE FUNCTION probe.edit_note(p_note_id bigint, p_org bigint, p_actor bigint, p_history_id bigint, "
        "p_body text) RETURNS bigint LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp "
        "AS $$ " + EDIT_NOTE_BODY + " $$",
        "REVOKE EXECUTE ON FUNCTION " + EDIT_NOTE_SIGNATURE + " FROM PUBLIC",
        "GRANT CREATE ON SCHEMA probe TO " + fx.NOTE_OWNER,
        "ALTER FUNCTION " + EDIT_NOTE_SIGNATURE + " OWNER TO " + fx.NOTE_OWNER,
        "REVOKE CREATE ON SCHEMA probe FROM " + fx.NOTE_OWNER,
        "GRANT EXECUTE ON FUNCTION " + EDIT_NOTE_SIGNATURE + " TO " + fx.ROLE_A,
    ]
    for sql in statements:
        outcome = ctx.admin_run(sql)
        result.step("df09 setup: " + lib.label(sql, 80), outcome)
        if not outcome.ok:
            result.error("setup failed at: " + lib.label(sql, 60), outcome.sqlstate)
            ctx.admin_run("GRANT UPDATE ON TABLE probe.notes TO " + fx.ROLE_A)
            return
    ctx.admin_run("DELETE FROM probe.note_history WHERE note_id = %s", (note_id,))
    ctx.admin_run("DELETE FROM probe.notes WHERE id = %s", (note_id,))
    seed = ctx.admin_run(
        "INSERT INTO probe.notes (id, organization_id, body, version, created_by_user_id) VALUES (%s, 1, 'v1', 1, 7)",
        (note_id,),
    )
    if not seed.ok:
        result.error("the note could not be seeded", seed.sqlstate)
        return
    # Positive control on the same role right before the privilege removal.
    control_update = ctx.run_as(fx.ROLE_A, "UPDATE probe.notes SET body = 'v1' WHERE id = %s", (note_id,))
    result.step("positive control: the runtime role may UPDATE the note before the REVOKE", control_update)
    if not (control_update.ok and control_update.rowcount == 1):
        result.error("the positive control failed: the runtime role cannot update the note")
        return
    revoke_update = ctx.admin_run("REVOKE UPDATE ON TABLE probe.notes FROM " + fx.ROLE_A)
    result.step("REVOKE UPDATE on notes from the runtime role", revoke_update)
    if not revoke_update.ok:
        result.error("REVOKE UPDATE failed", revoke_update.sqlstate)
        return
    call = "SELECT probe.edit_note(%s::bigint, %s::bigint, %s::bigint, %s::bigint, %s::text)"
    wrong = []
    try:
        direct_update = ctx.run_as(fx.ROLE_A, "UPDATE probe.notes SET body = 'x' WHERE id = %s", (note_id,))
        result.step("negative: direct UPDATE of the note by the runtime role", direct_update)
        if not direct_update.is_privilege_denied():
            wrong.append("direct update allowed")
        direct_history = ctx.run_as(
            fx.ROLE_A, "INSERT INTO probe.note_history (id, note_id, body, version) VALUES (%s, %s, 'x', 1)",
            (lib.new_unique_id(), note_id),
        )
        result.step("negative: direct INSERT into note_history by the runtime role", direct_history)
        if not direct_history.is_privilege_denied():
            wrong.append("direct history insert allowed")

        changed = ctx.run_as(fx.ROLE_A, call, (note_id, 1, 7, lib.new_unique_id(), "v2"))
        result.step("positive: changed body", changed)
        if not (changed.ok and changed.first_value() == note_id):
            wrong.append("changed body did not return the note id")
        history = fx.count_rows(ctx, "SELECT count(*) FROM probe.note_history WHERE note_id = %s", (note_id,))
        previous = ctx.admin_run("SELECT body, version FROM probe.note_history WHERE note_id = %s", (note_id,))
        if history != 1 or not previous.ok or len(previous.rows) != 1 or previous.rows[0][0] != "v1" or previous.rows[0][1] != 1:
            wrong.append("history row missing or not the previous content (rows=" + str(history) + ")")

        unchanged = ctx.run_as(fx.ROLE_A, call, (note_id, 1, 7, lib.new_unique_id(), "v2"))
        result.step("negative: unchanged body", unchanged)
        if (not unchanged.ok) or unchanged.first_value() is not None or fx.count_rows(ctx, "SELECT count(*) FROM probe.note_history WHERE note_id = %s", (note_id,)) != 1:
            wrong.append("an unchanged body wrote history")
        other_org = ctx.run_as(fx.ROLE_A, call, (note_id, 2, 7, lib.new_unique_id(), "v3"))
        other_actor = ctx.run_as(fx.ROLE_A, call, (note_id, 1, 8, lib.new_unique_id(), "v3"))
        result.step("negative: other organization", other_org)
        result.step("negative: other actor", other_actor)
        body_now = ctx.admin_run("SELECT body, version FROM probe.notes WHERE id = %s", (note_id,))
        if (not other_org.ok) or (not other_actor.ok) or other_org.first_value() is not None or other_actor.first_value() is not None:
            wrong.append("a wrong organization or actor did not return NULL")
        if not body_now.ok or body_now.rows[0][0] != "v2" or body_now.rows[0][1] != 2:
            wrong.append("a wrong organization or actor changed the note")

        owner = fx.owner_of_function(ctx, EDIT_NOTE_SIGNATURE)
        result.fact("function_owner", owner)
        if owner != fx.NOTE_OWNER:
            wrong.append("the function owner is not the note owner role")
        activation_owner_update = ctx.admin_run(
            "SELECT has_table_privilege(%s, 'probe.notes', 'UPDATE')", (fx.ROLE_OWNER,)
        )
        note_owner_activation = ctx.admin_run(
            "SELECT has_table_privilege(%s, 'probe.owner_only_data', 'SELECT')", (fx.NOTE_OWNER,)
        )
        if not (activation_owner_update.ok and activation_owner_update.first_value() is False):
            wrong.append("the activation owner can update notes")
        if not (note_owner_activation.ok and note_owner_activation.first_value() is False):
            wrong.append("the note owner can read activation data")
    finally:
        restore = ctx.admin_run("GRANT UPDATE ON TABLE probe.notes TO " + fx.ROLE_A)
        if not restore.ok:
            result.flag_problem("could not restore UPDATE on notes for role A")
        ctx.admin_run("DELETE FROM probe.note_history WHERE note_id = %s", (note_id,))
        ctx.admin_run("DELETE FROM probe.notes WHERE id = %s", (note_id,))
    result.fact("wrong_results", wrong)
    result.decide(
        len(wrong) == 0,
        "history was written only through the definer function, once per change",
        "problems: " + "; ".join(wrong),
    )


PROBES = (
    ("DF-01", probe_df01),
    ("DF-02", probe_df02),
    ("DF-03", probe_df03),
    ("DF-04", probe_df04),
    ("DF-05", probe_df05),
    ("DF-06", probe_df06),
    ("DF-07", probe_df07),
    ("DF-08", probe_df08),
    ("DF-09", probe_df09),
)
