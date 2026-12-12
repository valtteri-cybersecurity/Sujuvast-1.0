"""Suite `digest`: DG-01 ... DG-06 (indexable digests, controls 17, 18, 27, 38).

DG-01 uses a generated stored column; if DSQL refuses it, DG-02 (app-written hex
with a CHECK constraint) is the fallback and is always run.
"""

import hashlib
import os

import dsql_probe_lib as lib
import probe_fixtures as fx
import suite_occ

GEN_TABLE = "probe.dg_generated"
FALLBACK_TABLE = "probe.dg_fallback"
BIG_TABLE = "probe.dg05_rows"
ROUNDS = 5
CONTROL_ROUNDS = 10
# Zero-cost bound (plan section 17.16): 500 rows and 10 lookups per predicate. The verdict
# comes from the EXPLAIN plan, not from the number of lookups.
BIG_ROWS = 500
LOOKUPS = 10
BIG_CHUNK = 500


def grant_to_runtime(ctx, table):
    for role in fx.RUNTIME_ROLES:
        ctx.admin_run("GRANT SELECT, INSERT ON TABLE " + table + " TO " + role)


def build_unique_index(ctx, result, conn, label, table, column):
    """CREATE UNIQUE INDEX ASYNC and wait. Returns True when the job succeeded."""
    ok, status, state = fx.create_async_index(
        ctx,
        conn,
        result,
        label,
        "CREATE UNIQUE INDEX ASYNC " + table.replace(".", "_") + "_" + column + "_uq ON " + table + " (" + column + ")",
    )
    lowered = status.lower()
    return ok and (lowered == "completed" or lowered == "complete" or lowered == "no-job-id" or lowered == "")


def probe_dg01(ctx, result):
    result.set_invariant(
        "A generated stored column d_hex = encode(d, 'hex') with a plain UNIQUE index is "
        "supported: the hex value is derived correctly and a duplicate digest is refused."
    )
    ctx.admin_run("DROP TABLE IF EXISTS " + GEN_TABLE)
    create = ctx.admin_run(
        "CREATE TABLE " + GEN_TABLE + " (id bigint PRIMARY KEY, d bytea NOT NULL, "
        "d_hex text GENERATED ALWAYS AS (encode(d, 'hex')) STORED)"
    )
    result.step("create table with a generated column", create)
    result.fact("generated_column_supported", create.ok)
    if not create.ok:
        result.fact("fallback", "run DG-02")
        result.failed("generated stored columns are refused; DG-02 fallback applies", create.sqlstate)
        return
    conn = ctx.admin_conn()
    index_ok = build_unique_index(ctx, result, conn, "unique index on d_hex", GEN_TABLE, "d_hex")
    result.fact("unique_index_built", index_ok)
    grant_to_runtime(ctx, GEN_TABLE)
    digest = hashlib.sha256(os.urandom(16)).digest()
    first = ctx.admin_run("INSERT INTO " + GEN_TABLE + " (id, d) VALUES (%s, %s)", (lib.new_unique_id(), digest))
    result.step("positive: insert a digest", first)
    read = ctx.admin_run("SELECT d_hex FROM " + GEN_TABLE + " WHERE d = %s", (digest,))
    result.step("derived hex", read)
    derived_ok = read.ok and read.first_value() == digest.hex()
    duplicate = ctx.admin_run("INSERT INTO " + GEN_TABLE + " (id, d) VALUES (%s, %s)", (lib.new_unique_id(), digest))
    result.step("negative: the same digest again", duplicate)
    other = ctx.admin_run(
        "INSERT INTO " + GEN_TABLE + " (id, d) VALUES (%s, %s)",
        (lib.new_unique_id(), hashlib.sha256(os.urandom(16)).digest()),
    )
    result.step("positive: a different digest", other)
    direct_write = ctx.admin_run(
        "INSERT INTO " + GEN_TABLE + " (id, d, d_hex) VALUES (%s, %s, 'forged')",
        (lib.new_unique_id(), hashlib.sha256(os.urandom(16)).digest()),
    )
    result.step("bypass: write the generated column directly", direct_write)
    result.decide(
        first.ok and derived_ok and index_ok and (not duplicate.ok) and duplicate.sqlstate == lib.SQLSTATE_UNIQUE
        and other.ok and (not direct_write.ok),
        "generated column derived the hex, duplicate refused with 23505, direct write refused",
        "first=" + str(first.ok) + " derived=" + str(derived_ok) + " index=" + str(index_ok)
        + " duplicate_sqlstate=" + duplicate.sqlstate + " direct_write_ok=" + str(direct_write.ok),
    )


def probe_dg02(ctx, result):
    result.set_invariant(
        "Fallback: an app-written hex column with CHECK (d_hex = encode(d, 'hex')) and a plain "
        "UNIQUE keeps the two columns provably equal: a mismatching hex, a NULL digest and a "
        "duplicate are all refused."
    )
    ctx.admin_run("DROP TABLE IF EXISTS " + FALLBACK_TABLE)
    create = ctx.admin_run(
        "CREATE TABLE " + FALLBACK_TABLE + " (id bigint PRIMARY KEY, d bytea NOT NULL, "
        "d_hex text NOT NULL, CONSTRAINT dg_fallback_hex_check CHECK (d_hex = encode(d, 'hex')))"
    )
    result.step("create table with CHECK", create)
    if not create.ok:
        result.error("the fallback table cannot be created", create.sqlstate)
        return
    index_ok = build_unique_index(ctx, result, ctx.admin_conn(), "unique index on d_hex", FALLBACK_TABLE, "d_hex")
    grant_to_runtime(ctx, FALLBACK_TABLE)
    digest = hashlib.sha256(os.urandom(16)).digest()
    sql = "INSERT INTO " + FALLBACK_TABLE + " (id, d, d_hex) VALUES (%s, %s, %s)"
    good = ctx.admin_run(sql, (lib.new_unique_id(), digest, digest.hex()))
    result.step("positive: matching hex", good)
    other = hashlib.sha256(os.urandom(16)).digest()
    mismatch = ctx.admin_run(sql, (lib.new_unique_id(), other, digest.hex()))
    result.step("negative: hex of another digest", mismatch)
    upper = ctx.admin_run(sql, (lib.new_unique_id(), other, other.hex().upper()))
    result.step("negative: upper-case (non-canonical) hex", upper)
    null_digest = ctx.admin_run(sql, (lib.new_unique_id(), None, other.hex()))
    result.step("negative: NULL digest", null_digest)
    null_hex = ctx.admin_run(sql, (lib.new_unique_id(), other, None))
    result.step("negative: NULL hex", null_hex)
    duplicate = ctx.admin_run(sql, (lib.new_unique_id(), digest, digest.hex()))
    result.step("negative: duplicate digest", duplicate)
    result.decide(
        good.ok and index_ok
        and mismatch.sqlstate == lib.SQLSTATE_CHECK
        and upper.sqlstate == lib.SQLSTATE_CHECK
        and null_digest.sqlstate == lib.SQLSTATE_NOT_NULL
        and null_hex.sqlstate == lib.SQLSTATE_NOT_NULL
        and duplicate.sqlstate == lib.SQLSTATE_UNIQUE,
        "CHECK, NOT NULL and UNIQUE refused every wrong or duplicate value",
        "sqlstates mismatch=" + mismatch.sqlstate + " upper=" + upper.sqlstate
        + " null_digest=" + null_digest.sqlstate + " null_hex=" + null_hex.sqlstate
        + " duplicate=" + duplicate.sqlstate + " index=" + str(index_ok),
    )


def insert_statement(table, with_hex, digest):
    """One (sql, params) pair that inserts a digest row."""
    row_id = lib.new_unique_id()
    if with_hex:
        return ("INSERT INTO " + table + " (id, d, d_hex) VALUES (%s, %s, %s)", (row_id, digest, digest.hex()))
    return ("INSERT INTO " + table + " (id, d) VALUES (%s, %s)", (row_id, digest))


def probe_dg03(ctx, result):
    result.set_invariant(
        "Two connections that insert the same digest at the same time: exactly one commits, "
        "the loser gets 40001 or 23505, and only one row exists afterwards. A control with different "
        "digests must show both commits at least once (otherwise the PASS is withdrawn)."
    )
    table = FALLBACK_TABLE
    with_hex = True
    probe_table = ctx.admin_run("SELECT count(*) FROM " + GEN_TABLE)
    if probe_table.ok:
        table = GEN_TABLE
        with_hex = False
    probe_table_two = ctx.admin_run("SELECT count(*) FROM " + table)
    if not probe_table_two.ok:
        result.error("run DG-01 or DG-02 first (no digest table)")
        return
    grant_to_runtime(ctx, table)
    result.fact("table_used", table)
    stats = suite_occ.new_stats()
    bad_rows = 0
    round_number = 0
    while round_number < ROUNDS:
        round_number = round_number + 1
        digest = hashlib.sha256(os.urandom(16)).digest()
        worker_a, worker_b = suite_occ.run_pair(
            ctx,
            fx.ROLE_A, [insert_statement(table, with_hex, digest)],
            fx.ROLE_B, [insert_statement(table, with_hex, digest)],
        )
        info = suite_occ.judge_round(worker_a, worker_b)
        suite_occ.add_round(stats, info)
        rows = fx.count_rows(ctx, "SELECT count(*) FROM " + table + " WHERE d = %s", (digest,))
        result.step("round " + str(round_number), None, "committed=" + str(info["committed"]) + " rows=" + str(rows))
        if rows != 1:
            bad_rows = bad_rows + 1
    control = suite_occ.new_stats()
    round_number = 0
    while round_number < CONTROL_ROUNDS:
        round_number = round_number + 1
        digest_one = hashlib.sha256(os.urandom(16)).digest()
        digest_two = hashlib.sha256(os.urandom(16)).digest()
        worker_a, worker_b = suite_occ.run_pair(
            ctx,
            fx.ROLE_A, [insert_statement(table, with_hex, digest_one)],
            fx.ROLE_B, [insert_statement(table, with_hex, digest_two)],
        )
        suite_occ.add_round(control, suite_occ.judge_round(worker_a, worker_b))
    result.fact("same_digest_stats", stats)
    result.fact("different_digest_control_stats", control)
    suite_occ.require_control_power(result, control, "DG-03")
    result.decide(
        suite_occ.all_exact(stats) and bad_rows == 0,
        "every round: one commit, an OCC or unique loser and exactly one row",
        "stats=" + str(stats) + " rounds_without_one_row=" + str(bad_rows),
    )


def probe_dg04(ctx, result):
    result.set_invariant(
        "A 32-byte digest is exactly 64 lower-case hex characters, so the hex form is "
        "canonical and injective. Also records whether a UNIQUE index on bytea is refused."
    )
    digest = hashlib.sha256(b"dg04").digest()
    check = ctx.admin_run(
        "SELECT length(encode(sha256(%s::bytea), 'hex')), encode(sha256(%s::bytea), 'hex') = lower(encode(sha256(%s::bytea), 'hex')), "
        "encode(sha256(%s::bytea), 'hex')",
        (b"dg04", b"dg04", b"dg04", b"dg04"),
    )
    result.step("length and case of the hex form", check)
    canonical = False
    if check.ok and len(check.rows) > 0:
        row = check.rows[0]
        canonical = row[0] == 64 and row[1] is True and row[2] == digest.hex()
    ctx.admin_run("DROP TABLE IF EXISTS probe.dg04_bytea_unique")
    unique_table = ctx.admin_run(
        "CREATE TABLE probe.dg04_bytea_unique (id bigint PRIMARY KEY, d bytea NOT NULL UNIQUE)"
    )
    result.step("record: UNIQUE on a bytea column at table creation", unique_table)
    ctx.admin_run("DROP TABLE IF EXISTS probe.dg04_bytea_unique")
    ctx.admin_run("CREATE TABLE probe.dg04_bytea_unique (id bigint PRIMARY KEY, d bytea NOT NULL)")
    unique_index = ctx.admin_run("CREATE UNIQUE INDEX ASYNC dg04_bytea_uq ON probe.dg04_bytea_unique (d)")
    result.step("record: CREATE UNIQUE INDEX ASYNC on a bytea column", unique_index)
    result.fact("bytea_unique_in_create_table_refused", not unique_table.ok)
    result.fact("bytea_unique_index_refused", not unique_index.ok)
    result.fact("bytea_unique_refusal_sqlstates", [unique_table.sqlstate, unique_index.sqlstate])
    result.fact("hex_need_confirmed", (not unique_table.ok) and (not unique_index.ok))
    result.decide(
        canonical,
        "the hex form is 64 lower-case characters and equals Python's hex()",
        "the hex form is not canonical: " + str(check.rows),
    )


def seed_big_table(ctx, result):
    """Create probe.dg05_rows with BIG_ROWS rows and an index on d_hex."""
    ctx.admin_run("DROP TABLE IF EXISTS " + BIG_TABLE)
    create = ctx.admin_run(
        "CREATE TABLE " + BIG_TABLE + " (id bigint PRIMARY KEY, d bytea NOT NULL, d_hex text NOT NULL)"
    )
    result.step("create the lookup table", create)
    if not create.ok:
        return False
    start = 1
    while start <= BIG_ROWS:
        last = start + BIG_CHUNK - 1
        if last > BIG_ROWS:
            last = BIG_ROWS
        outcome = ctx.admin_run(
            "INSERT INTO " + BIG_TABLE + " (id, d, d_hex) SELECT g, sha256(convert_to(g::text, 'UTF8')), "
            "encode(sha256(convert_to(g::text, 'UTF8')), 'hex') FROM generate_series(%s::bigint, %s::bigint) AS g",
            (start, last),
        )
        result.step("insert rows " + str(start), outcome)
        if not outcome.ok:
            return False
        start = start + BIG_CHUNK
    ok, status, state = fx.create_async_index(
        ctx, ctx.admin_conn(), result, "index on d_hex", "CREATE INDEX ASYNC dg05_hex_idx ON " + BIG_TABLE + " (d_hex)"
    )
    return ok


def plan_text(ctx, result, label, sql, params):
    outcome = ctx.admin_run(sql, params)
    result.step(label, outcome)
    lines = []
    if outcome.ok:
        for row in outcome.rows:
            lines.append(str(row[0]))
    return "\n".join(lines)


def probe_dg05(ctx, result):
    result.set_invariant(
        "The hex predicate d_hex = encode($1, 'hex') uses the index; the bytea predicate is "
        "recorded for comparison. The cost of 10 lookups of unknown tokens on 500 rows is recorded (small on purpose: DPU cost)."
    )
    if not seed_big_table(ctx, result):
        result.error("could not build the lookup table (generate_series or ASYNC index refused?)")
        return
    token = os.urandom(32)
    hex_sql = "SELECT id FROM " + BIG_TABLE + " WHERE d_hex = encode(%s::bytea, 'hex')"
    bytea_sql = "SELECT id FROM " + BIG_TABLE + " WHERE d = %s::bytea"
    hex_plan = plan_text(ctx, result, "EXPLAIN hex predicate", "EXPLAIN " + hex_sql, (token,))
    bytea_plan = plan_text(ctx, result, "EXPLAIN bytea predicate", "EXPLAIN " + bytea_sql, (token,))
    result.fact("hex_plan", hex_plan[:600])
    result.fact("bytea_plan", bytea_plan[:600])
    hex_indexed = ("Index" in hex_plan) and ("Seq Scan" not in hex_plan) and ("Full Scan" not in hex_plan)
    result.fact("hex_predicate_uses_index", hex_indexed)
    result.fact("bytea_predicate_uses_index", "Index" in bytea_plan)

    for label, sql in (("hex", hex_sql), ("bytea", bytea_sql)):
        verbose = ctx.admin_run("EXPLAIN ANALYZE VERBOSE " + sql, (token,))
        result.step("EXPLAIN ANALYZE VERBOSE " + label, verbose)
        dpu_lines = []
        if verbose.ok:
            for row in verbose.rows:
                if "DPU" in str(row[0]):
                    dpu_lines.append(str(row[0]).strip())
        result.fact("dpu_estimate_" + label, dpu_lines)
        conn = ctx.open_admin()
        clock = lib.Stopwatch()
        found = 0
        count = 0
        while count < LOOKUPS:
            outcome = lib.run_statement(conn, sql, (os.urandom(32),))
            if outcome.ok and len(outcome.rows) > 0:
                found = found + 1
            count = count + 1
        lib.close_quietly(conn)
        result.fact("lookups_" + label + "_total_ms", clock.elapsed_ms())
        result.fact("lookups_" + label + "_unexpected_hits", found)
    result.decide(
        hex_indexed,
        "the hex predicate uses the index; costs recorded in the facts",
        "the hex predicate does not use an index: a forged cookie would scan the table",
    )


def probe_dg06(ctx, result):
    result.set_invariant(
        "email_key (control 38): a lower-cased key with a plain UNIQUE index and an ASCII-only CHECK "
        "(octet_length(email) = char_length(email), no regular expression) makes two addresses that "
        "differ only in case collide, and refuses non-ASCII addresses. A generated column is tried "
        "first; the fallback is an app-written key with CHECK (email_key = lower(email))."
    )
    table = "probe.dg06_users"
    ctx.admin_run("DROP TABLE IF EXISTS " + table)
    create = ctx.admin_run(
        "CREATE TABLE " + table + " (id bigint PRIMARY KEY, email text NOT NULL, "
        "email_key text GENERATED ALWAYS AS (lower(email)) STORED, "
        "CONSTRAINT dg06_ascii_check CHECK (octet_length(email) = char_length(email)))"
    )
    result.step("create with a generated email_key", create)
    generated = create.ok
    result.fact("generated_email_key_supported", generated)
    if not generated:
        ctx.admin_run("DROP TABLE IF EXISTS " + table)
        fallback = ctx.admin_run(
            "CREATE TABLE " + table + " (id bigint PRIMARY KEY, email text NOT NULL, email_key text NOT NULL, "
            "CONSTRAINT dg06_ascii_check CHECK (octet_length(email) = char_length(email)), "
            "CONSTRAINT dg06_key_check CHECK (email_key = lower(email)))"
        )
        result.step("create with an app-written email_key", fallback)
        if not fallback.ok:
            result.error("neither table shape could be created", fallback.sqlstate)
            return
    index_ok = build_unique_index(ctx, result, ctx.admin_conn(), "unique index on email_key", table, "email_key")
    for role in fx.RUNTIME_ROLES:
        ctx.admin_run("GRANT SELECT, INSERT ON TABLE " + table + " TO " + role)
    if generated:
        sql = "INSERT INTO " + table + " (id, email) VALUES (%s, %s)"
    else:
        sql = "INSERT INTO " + table + " (id, email, email_key) VALUES (%s, %s, lower(%s))"

    def build_params(email):
        if generated:
            return (lib.new_unique_id(), email)
        return (lib.new_unique_id(), email, email)

    first = ctx.admin_run(sql, build_params("Person@Example.com"))
    result.step("positive: first address", first)
    same_case = ctx.admin_run(sql, build_params("Person@Example.com"))
    other_case = ctx.admin_run(sql, build_params("PERSON@example.COM"))
    non_ascii = ctx.admin_run(sql, build_params("P\u00e4rson@example.com"))
    result.step("negative: same address again", same_case)
    result.step("negative: only the case differs", other_case)
    result.step("negative: non-ASCII address", non_ascii)
    key_read = ctx.admin_run("SELECT email_key FROM " + table + " WHERE email = 'Person@Example.com'")
    result.step("the stored key", key_read)
    result.decide(
        first.ok
        and index_ok
        and same_case.sqlstate == lib.SQLSTATE_UNIQUE
        and other_case.sqlstate == lib.SQLSTATE_UNIQUE
        and non_ascii.sqlstate == lib.SQLSTATE_CHECK
        and key_read.first_value() == "person@example.com",
        "case variants collide on the key and non-ASCII addresses are refused",
        "first=" + str(first.ok) + " index=" + str(index_ok) + " same=" + same_case.sqlstate
        + " case=" + other_case.sqlstate + " non_ascii=" + non_ascii.sqlstate,
    )


PROBES = (
    ("DG-01", probe_dg01),
    ("DG-02", probe_dg02),
    ("DG-03", probe_dg03),
    ("DG-04", probe_dg04),
    ("DG-05", probe_dg05),
    ("DG-06", probe_dg06),
)
