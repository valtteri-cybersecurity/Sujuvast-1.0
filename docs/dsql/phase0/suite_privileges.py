"""Suite `privileges`: PR-01 ... PR-05 (controls 3, 4, 5, 6, 31, 33).

Every check runs on a NEW connection (ctx.run_as), so the result does not
depend on the propagation question of the revocation suite (H1 against H2).
"""

import dsql_probe_lib as lib
import probe_fixtures as fx


def expect_allowed(ctx, result, role, name, sql, params=None):
    outcome = ctx.run_as(role, sql, params)
    result.step("allowed: " + name, outcome)
    return outcome.ok


def expect_refused(ctx, result, role, name, sql, states, params=None):
    """True only when the statement fails with one of the expected SQLSTATEs."""
    outcome = ctx.run_as(role, sql, params)
    result.step("refused: " + name, outcome)
    if outcome.ok:
        return False
    return outcome.sqlstate in states


def run_admin_list(ctx, result, label, statements):
    """Run admin statements; return the number of failures (steps recorded)."""
    failures = 0
    for sql in statements:
        outcome = ctx.admin_run(sql)
        result.step(label + ": " + lib.label(sql, 80), outcome)
        if (not outcome.ok) and outcome.sqlstate not in lib.ALREADY_EXISTS_STATES:
            failures = failures + 1
    return failures


def prepare(ctx, result):
    return fx.apply_baseline_grants(ctx, result) == 0


PRIVILEGE_ONLY = (lib.SQLSTATE_PRIVILEGE,)


def create_pr01_table(ctx, result):
    statements = [
        "DROP TABLE IF EXISTS probe.pr01_records",
        "CREATE TABLE probe.pr01_records ("
        "id bigint PRIMARY KEY, secret_value text, label text, "
        "created_by_user_id bigint NOT NULL, title text)",
        "INSERT INTO probe.pr01_records (id, secret_value, label, created_by_user_id, title) "
        "VALUES (1, 'synthetic-secret', 'l1', 1, 't1')",
    ]
    return run_admin_list(ctx, result, "pr01 setup", statements)


def probe_pr01(ctx, result):
    result.set_invariant(
        "Column-level GRANT SELECT/UPDATE works: the allowed columns work and every other "
        "column is refused, also through WHERE, ORDER BY, whole-row functions and "
        "UPDATE ... SET a = b. created_by_user_id cannot be updated (control 31)."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    if create_pr01_table(ctx, result) > 0:
        result.error("table setup failed")
        return
    grants = [
        "GRANT SELECT (id, label, title, created_by_user_id) ON probe.pr01_records TO " + fx.ROLE_A,
        "GRANT UPDATE (label, title) ON probe.pr01_records TO " + fx.ROLE_A,
    ]
    for sql in grants:
        outcome = ctx.admin_run(sql)
        result.step("column grant: " + lib.label(sql, 80), outcome)
        if not outcome.ok:
            result.fact("fallback_required", "column GRANT refused: use views or definer functions (C-01, C-16)")
            result.failed("column-level GRANT is refused", outcome.sqlstate)
            return
    table = "probe.pr01_records"
    wrong = []
    allowed_checks = (
        ("select allowed columns", "SELECT id, label, title FROM " + table),
        ("select created_by_user_id (allowed)", "SELECT created_by_user_id FROM " + table),
        ("update label", "UPDATE " + table + " SET label = 'l2' WHERE id = 1"),
        ("update title", "UPDATE " + table + " SET title = 't2' WHERE id = 1"),
    )
    for check in allowed_checks:
        if not expect_allowed(ctx, result, fx.ROLE_A, check[0], check[1]):
            wrong.append(check[0])
    refused_checks = (
        ("select secret_value", "SELECT secret_value FROM " + table),
        ("select star", "SELECT * FROM " + table),
        ("update secret_value", "UPDATE " + table + " SET secret_value = 'x' WHERE id = 1"),
        ("update created_by_user_id", "UPDATE " + table + " SET created_by_user_id = 99 WHERE id = 1"),
        ("bypass: secret in WHERE", "SELECT label FROM " + table + " WHERE secret_value = 'synthetic-secret'"),
        ("bypass: secret in ORDER BY", "SELECT label FROM " + table + " ORDER BY secret_value"),
        ("bypass: whole row as JSON", "SELECT row_to_json(t) FROM " + table + " AS t"),
        ("bypass: copy secret into label", "UPDATE " + table + " SET label = secret_value WHERE id = 1"),
        ("bypass: secret in the UPDATE condition", "UPDATE " + table + " SET title = 'z' WHERE secret_value IS NOT NULL"),
        ("insert without INSERT privilege", "INSERT INTO " + table + " (id, created_by_user_id) VALUES (2, 1)"),
    )
    for check in refused_checks:
        if not expect_refused(ctx, result, fx.ROLE_A, check[0], check[1], PRIVILEGE_ONLY):
            wrong.append(check[0])
    result.fact("wrong_results", wrong)
    result.decide(
        len(wrong) == 0,
        "allowed columns work; every other column and created_by_user_id update is refused",
        "unexpected results: " + "; ".join(wrong),
    )


def probe_pr02(ctx, result):
    result.set_invariant(
        "An auto-updatable view that hides a column works with the view owner's rights; the "
        "caller cannot read or update the hidden column through the view or the base table."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    if create_pr01_table(ctx, result) > 0:
        result.error("table setup failed")
        return
    statements = [
        "DROP VIEW IF EXISTS probe.pr02_view",
        "DROP VIEW IF EXISTS probe.pr02_records_view",
        "DELETE FROM probe.secrets WHERE id = 2",
        "INSERT INTO probe.secrets (id, secret_value, label) VALUES (2, 'synthetic-secret', 'v1')",
        "REVOKE ALL ON TABLE probe.secrets FROM " + fx.ROLE_B,
        "CREATE VIEW probe.pr02_view AS SELECT id, label FROM probe.secrets",
        "GRANT SELECT, UPDATE ON TABLE probe.pr02_view TO " + fx.ROLE_B,
        "CREATE VIEW probe.pr02_records_view AS SELECT id, label, title FROM probe.pr01_records",
        "GRANT SELECT, UPDATE ON TABLE probe.pr02_records_view TO " + fx.ROLE_B,
    ]
    if run_admin_list(ctx, result, "pr02 setup", statements) > 0:
        result.fact("fallback_required", "views are not usable as the column-privilege fallback")
        result.error("view setup failed (are views supported?)")
        return
    view = "probe.pr02_view"
    cb_view = "probe.pr02_records_view"
    hidden_states = ("42703", lib.SQLSTATE_PRIVILEGE)
    wrong = []
    allowed_checks = (
        ("read visible column through the view", "SELECT id, label FROM " + view),
        ("update visible column through the view", "UPDATE " + view + " SET label = 'v2' WHERE id = 2"),
        ("update title through the records view", "UPDATE " + cb_view + " SET title = 'vt' WHERE id = 1"),
    )
    for check in allowed_checks:
        if not expect_allowed(ctx, result, fx.ROLE_B, check[0], check[1]):
            wrong.append(check[0])
    refused_checks = (
        ("hidden column through the view", "SELECT secret_value FROM " + view, hidden_states),
        ("update hidden column through the view", "UPDATE " + view + " SET secret_value = 'x'", hidden_states),
        ("base table read", "SELECT count(*) FROM probe.secrets", PRIVILEGE_ONLY),
        ("whole row of the base table", "SELECT row_to_json(s) FROM probe.secrets AS s", PRIVILEGE_ONLY),
        ("base table update", "UPDATE probe.secrets SET label = 'x'", PRIVILEGE_ONLY),
        ("created_by_user_id through the records view", "UPDATE " + cb_view + " SET created_by_user_id = 99", hidden_states),
        ("insert through the view without INSERT privilege", "INSERT INTO " + view + " (id, label) VALUES (3, 'x')", PRIVILEGE_ONLY),
    )
    for check in refused_checks:
        if not expect_refused(ctx, result, fx.ROLE_B, check[0], check[1], check[2]):
            wrong.append(check[0])
    result.fact("wrong_results", wrong)
    result.decide(
        len(wrong) == 0,
        "the views worked with owner rights and hid the secret and created_by columns",
        "unexpected results: " + "; ".join(wrong),
    )


def probe_pr03(ctx, result):
    result.set_invariant(
        "Table GRANT/REVOKE, REVOKE ALL PRIVILEGES and schema USAGE give exactly what was "
        "granted and nothing more; a runtime role cannot create tables or schemas."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    # Cleanup of an earlier run: failures here are not important.
    for sql in (
        "DROP TABLE IF EXISTS probe.pr03_a",
        "DROP TABLE IF EXISTS probe.pr03_b",
        "DROP TABLE IF EXISTS probe_pr03s.t",
        "DROP SCHEMA IF EXISTS probe_pr03s",
    ):
        result.step("pr03 cleanup: " + sql, ctx.admin_run(sql))
    setup = [
        "CREATE TABLE probe.pr03_a (id bigint PRIMARY KEY)",
        "CREATE TABLE probe.pr03_b (id bigint PRIMARY KEY)",
        "INSERT INTO probe.pr03_a (id) VALUES (1)",
        "INSERT INTO probe.pr03_b (id) VALUES (1)",
        "CREATE SCHEMA probe_pr03s",
        "CREATE TABLE probe_pr03s.t (id bigint PRIMARY KEY)",
        "GRANT SELECT ON TABLE probe_pr03s.t TO " + fx.ROLE_B,
    ]
    if run_admin_list(ctx, result, "pr03 setup", setup) > 0:
        result.error("setup failed")
        return
    wrong = []

    def need_allowed(name, sql, params=None):
        if not expect_allowed(ctx, result, fx.ROLE_B, name, sql, params):
            wrong.append(name)

    def need_refused(name, sql):
        if not expect_refused(ctx, result, fx.ROLE_B, name, sql, PRIVILEGE_ONLY):
            wrong.append(name)

    def admin_do(sql):
        outcome = ctx.admin_run(sql)
        result.step("admin: " + lib.label(sql, 80), outcome)
        if not outcome.ok:
            wrong.append("admin statement failed: " + lib.label(sql, 60))

    admin_do("GRANT SELECT ON TABLE probe.pr03_a TO " + fx.ROLE_B)
    need_allowed("select granted table", "SELECT count(*) FROM probe.pr03_a")
    need_refused("insert without INSERT", "INSERT INTO probe.pr03_a (id) VALUES (50)")
    need_refused("select ungranted table", "SELECT count(*) FROM probe.pr03_b")
    admin_do("GRANT INSERT ON TABLE probe.pr03_a TO " + fx.ROLE_B)
    need_allowed("insert after the grant", "INSERT INTO probe.pr03_a (id) VALUES (51)")
    admin_do("REVOKE ALL PRIVILEGES ON TABLE probe.pr03_a FROM " + fx.ROLE_B)
    need_refused("select after REVOKE ALL PRIVILEGES", "SELECT count(*) FROM probe.pr03_a")
    need_refused("insert after REVOKE ALL PRIVILEGES", "INSERT INTO probe.pr03_a (id) VALUES (52)")

    # Schema USAGE: the table grant alone is not enough.
    need_refused("table in a schema without USAGE", "SELECT count(*) FROM probe_pr03s.t")
    admin_do("GRANT USAGE ON SCHEMA probe_pr03s TO " + fx.ROLE_B)
    need_allowed("table in a schema with USAGE", "SELECT count(*) FROM probe_pr03s.t")
    admin_do("REVOKE USAGE ON SCHEMA probe_pr03s FROM " + fx.ROLE_B)
    need_refused("table after USAGE is revoked", "SELECT count(*) FROM probe_pr03s.t")

    # No CREATE for the runtime role.
    need_refused("create table in probe", "CREATE TABLE probe.rt_made (x integer)")
    need_refused("create schema", "CREATE SCHEMA probe_rt_schema")
    public_attempt = ctx.run_as(fx.ROLE_B, "CREATE TABLE public.rt_made (x integer)")
    result.step("record: create table in public", public_attempt)
    result.fact("create_in_public_allowed", public_attempt.ok)
    # Cleanup outcomes are checked: the probe.* objects pass the scope guard, and the single
    # public.rt_made statement is on its explicit allow-list.
    cleanup_statements = ["DROP TABLE IF EXISTS probe.rt_made", "DROP SCHEMA IF EXISTS probe_rt_schema"]
    if public_attempt.ok:
        cleanup_statements.append("DROP TABLE IF EXISTS public.rt_made")
    for sql in cleanup_statements:
        cleanup = ctx.admin_run(sql)
        result.step("cleanup: " + lib.label(sql, 70), cleanup)
        if not cleanup.ok:
            result.flag_problem("cleanup failed: " + lib.label(sql, 60))
    result.fact("wrong_results", wrong)
    result.decide(
        len(wrong) == 0,
        "every grant gave exactly what it said and nothing more",
        "unexpected results: " + "; ".join(wrong),
    )


def probe_pr04(ctx, result):
    result.set_invariant(
        "No privilege reaches a role through an unintended role chain: without membership "
        "nothing, with a membership chain only while it exists, and after the membership is "
        "revoked nothing again. A NOINHERIT role does not inherit implicitly."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    setup = [
        "CREATE ROLE probe_pr04_parent WITH LOGIN",
        "CREATE ROLE probe_pr04_grandparent WITH LOGIN",
        "DROP TABLE IF EXISTS probe.pr04_t",
        "CREATE TABLE probe.pr04_t (id bigint PRIMARY KEY)",
        "INSERT INTO probe.pr04_t (id) VALUES (1)",
        "GRANT USAGE ON SCHEMA probe TO probe_pr04_grandparent",
        "GRANT SELECT ON TABLE probe.pr04_t TO probe_pr04_grandparent",
    ]
    if run_admin_list(ctx, result, "pr04 setup", setup) > 0:
        result.error("setup failed")
        return
    query = "SELECT count(*) FROM probe.pr04_t"
    wrong = []

    def admin_do(sql):
        outcome = ctx.admin_run(sql)
        result.step("admin: " + lib.label(sql, 80), outcome)
        return outcome.ok

    try:
        if not expect_refused(ctx, result, fx.ROLE_B, "no membership", query, PRIVILEGE_ONLY):
            wrong.append("no membership")
        chain_ok = admin_do("GRANT probe_pr04_grandparent TO probe_pr04_parent")
        chain_ok = admin_do("GRANT probe_pr04_parent TO " + fx.ROLE_B) and chain_ok
        if not chain_ok:
            result.error("role membership GRANT is not supported")
            return
        if not expect_allowed(ctx, result, fx.ROLE_B, "chain B -> parent -> grandparent", query):
            wrong.append("chain positive")
        admin_do("REVOKE probe_pr04_parent FROM " + fx.ROLE_B)
        if not expect_refused(ctx, result, fx.ROLE_B, "after the first link is revoked", query, PRIVILEGE_ONLY):
            wrong.append("after revoking the first link")

        # NOINHERIT: membership alone must not give implicit privileges. The membership is
        # granted AFTER ALTER ROLE ... NOINHERIT (an existing membership may keep its inherit
        # flag), or with GRANT ... WITH INHERIT FALSE. The accepted way is recorded.
        mechanism = "none"
        noinherit = ctx.admin_run("ALTER ROLE " + fx.ROLE_B + " NOINHERIT")
        result.step("ALTER ROLE NOINHERIT", noinherit)
        result.fact("noinherit_supported", noinherit.ok)
        if noinherit.ok:
            if admin_do("GRANT probe_pr04_parent TO " + fx.ROLE_B):
                mechanism = "ALTER ROLE NOINHERIT, then GRANT"
        if mechanism == "none":
            if admin_do("GRANT probe_pr04_parent TO " + fx.ROLE_B + " WITH INHERIT FALSE"):
                mechanism = "GRANT ... WITH INHERIT FALSE"
        result.fact("noinherit_mechanism_accepted_by_dsql", mechanism)
        if mechanism != "none":
            if not expect_refused(ctx, result, fx.ROLE_B, "NOINHERIT member", query, PRIVILEGE_ONLY):
                wrong.append("NOINHERIT member inherits")
            set_role = ctx.run_as(fx.ROLE_B, "SET ROLE probe_pr04_parent")
            result.step("record: SET ROLE to the parent of a member", set_role)
            result.fact("member_can_set_role", set_role.ok)
        admin_do("REVOKE probe_pr04_parent FROM " + fx.ROLE_B)

        # Without any membership SET ROLE must be refused.
        no_member_set = ctx.run_as(fx.ROLE_B, "SET ROLE probe_pr04_parent")
        result.step("negative: SET ROLE without membership", no_member_set)
        if no_member_set.ok:
            wrong.append("SET ROLE without membership")
        if not expect_refused(ctx, result, fx.ROLE_B, "after all memberships are revoked", query, PRIVILEGE_ONLY):
            wrong.append("after revoking all memberships")
    finally:
        for sql in (
            "ALTER ROLE " + fx.ROLE_B + " INHERIT",
            "REVOKE probe_pr04_parent FROM " + fx.ROLE_B,
            "REVOKE probe_pr04_grandparent FROM probe_pr04_parent",
        ):
            cleanup = ctx.admin_run(sql)
            result.step("cleanup: " + lib.label(sql, 70), cleanup)
            if not cleanup.ok:
                result.flag_problem("cleanup failed: " + lib.label(sql, 60))
    result.fact("wrong_results", wrong)
    result.decide(
        len(wrong) == 0,
        "privileges followed the membership chain exactly while it existed",
        "unexpected results: " + "; ".join(wrong),
    )


def probe_pr05(ctx, result):
    result.set_invariant(
        "Foreign keys, including composite keys and ON DELETE CASCADE, are either refused at "
        "creation or enforced. A key that is accepted but not enforced is a failure."
    )
    if not prepare(ctx, result):
        result.error("preparation failed")
        return
    cleanup = [
        "DROP TABLE IF EXISTS probe.pr05_child",
        "DROP TABLE IF EXISTS probe.pr05_composite_child",
        "DROP TABLE IF EXISTS probe.pr05_parent",
        "DROP TABLE IF EXISTS probe.pr05_composite_parent",
    ]
    run_admin_list(ctx, result, "pr05 cleanup", cleanup)
    run_admin_list(
        ctx, result, "pr05 parent", ["CREATE TABLE probe.pr05_parent (id bigint PRIMARY KEY)"]
    )
    simple = ctx.admin_run(
        "CREATE TABLE probe.pr05_child (id bigint PRIMARY KEY, parent_id bigint NOT NULL "
        "REFERENCES probe.pr05_parent (id) ON DELETE CASCADE)"
    )
    result.step("create child with FOREIGN KEY ... ON DELETE CASCADE", simple)
    run_admin_list(
        ctx,
        result,
        "pr05 composite parent",
        ["CREATE TABLE probe.pr05_composite_parent (a bigint NOT NULL, b bigint NOT NULL, PRIMARY KEY (a, b))"],
    )
    composite = ctx.admin_run(
        "CREATE TABLE probe.pr05_composite_child (id bigint PRIMARY KEY, a bigint NOT NULL, "
        "b bigint NOT NULL, FOREIGN KEY (a, b) REFERENCES probe.pr05_composite_parent (a, b))"
    )
    result.step("create child with a composite FOREIGN KEY", composite)
    result.fact("simple_fk_accepted", simple.ok)
    result.fact("composite_fk_accepted", composite.ok)
    result.fact("simple_fk_refusal_sqlstate", simple.sqlstate)
    result.fact("composite_fk_refusal_sqlstate", composite.sqlstate)
    wrong = []
    if simple.ok:
        ctx.admin_run("INSERT INTO probe.pr05_parent (id) VALUES (1)")
        good = ctx.admin_run("INSERT INTO probe.pr05_child (id, parent_id) VALUES (1, 1)")
        result.step("positive: child with an existing parent", good)
        orphan = ctx.admin_run("INSERT INTO probe.pr05_child (id, parent_id) VALUES (2, 999)")
        result.step("negative: child with a missing parent", orphan)
        if not good.ok:
            wrong.append("valid child refused")
        if orphan.ok:
            wrong.append("orphan child accepted (not enforced)")
        delete = ctx.admin_run("DELETE FROM probe.pr05_parent WHERE id = 1")
        result.step("delete the parent (cascade expected)", delete)
        children = fx.count_rows(ctx, "SELECT count(*) FROM probe.pr05_child WHERE parent_id = 1")
        result.fact("children_left_after_parent_delete", children)
        if delete.ok and children != 0:
            wrong.append("cascade did not remove the children")
    if composite.ok:
        ctx.admin_run("INSERT INTO probe.pr05_composite_parent (a, b) VALUES (1, 1)")
        good = ctx.admin_run("INSERT INTO probe.pr05_composite_child (id, a, b) VALUES (1, 1, 1)")
        result.step("positive: composite child with an existing parent", good)
        orphan = ctx.admin_run("INSERT INTO probe.pr05_composite_child (id, a, b) VALUES (2, 1, 2)")
        result.step("negative: composite child with a missing pair", orphan)
        if not good.ok:
            wrong.append("valid composite child refused")
        if orphan.ok:
            wrong.append("composite orphan accepted (not enforced)")
    result.fact("wrong_results", wrong)
    if len(wrong) > 0:
        result.failed("a foreign key was accepted but not enforced: " + "; ".join(wrong))
        return
    if (not simple.ok) or (not composite.ok):
        # Refused foreign keys are not a pass: the schema needs a redesign (control 33).
        result.fact("foreign_keys_refused", True)
        result.recorded(
            "REDESIGN NEEDED (control 33): foreign keys are refused at creation (simple "
            + simple.sqlstate + ", composite " + composite.sqlstate
            + "); every relation must be enforced by the application or by a write of a common row"
        )
        return
    result.passed("accepted foreign keys are enforced")


PROBES = (
    ("PR-01", probe_pr01),
    ("PR-02", probe_pr02),
    ("PR-03", probe_pr03),
    ("PR-04", probe_pr04),
    ("PR-05", probe_pr05),
)
