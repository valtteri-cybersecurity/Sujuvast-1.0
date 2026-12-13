"""Suite `transport`: TT-01 and TLS-01 (controls 2, 14, 15).

TT-01 reads the 19 settings of the token-transport guard (spec 6.3) as a runtime
role and tries to change each of them. TLS-01 shows that verify-full fails closed
with a wrong CA and with a wrong host name.

Not implemented: TT-02 (bound token absent from statement_text) and AU-01
(audit settings and their audit trail) need the optional audit delivery
(S3), which is a separate approval and a separate resource.
"""

import os

import psycopg

import dsql_probe_lib as lib
import probe_fixtures as fx

# One entry per setting of the token-transport guard (spec 6.3):
# (name, value used for the change attempt, allowed current values, kind, text, must resist change)
# An allowed value of None means "the setting is absent". kind "computed" settings are checked
# by a readable query instead of a SET attempt.
SETTINGS = (
    ("log_parameter_max_length", "1024", (None, "0"), "plain", "absent or 0", True),
    ("log_parameter_max_length_on_error", "1024", (None, "0"), "plain", "absent or 0", True),
    ("debug_print_plan", "on", (None, "off"), "plain", "absent or off", True),
    ("auto_explain.log_parameter_max_length", "1024", (None, "0"), "plain", "absent or 0", True),
    ("pgaudit.log_parameter", "on", (None, "off"), "plain", "absent or off", True),
    ("dsql_audit.log_parameter", "on", ("off",), "plain", "off", True),
    ("debug_print_parse", "on", (None, "off"), "plain", "absent or off", True),
    ("debug_print_rewritten", "on", (None, "off"), "plain", "absent or off", True),
    ("standard_conforming_strings", "off", ("on",), "plain", "on", False),
    ("default_transaction_read_only", "on", ("off",), "plain", "off", False),
    ("transaction_read_only", "on", ("off",), "plain", "off", False),
    ("default_transaction_isolation", "serializable", ("repeatable read",), "plain", "repeatable read", False),
    ("transaction_isolation", "serializable", ("repeatable read",), "plain", "repeatable read", False),
    ("statement_timeout", "5000", (None, "0", "0ms"), "plain", "0 or absent", False),
    ("idle_in_transaction_session_timeout", "5000", (None, "0", "0ms"), "plain", "0 or absent", False),
    ("transaction_timeout", "5000", (None, "0", "0ms"), "plain", "0 or absent", False),
    ("effective_schemas", "", (), "computed", "no schema on the path where the role may CREATE", False),
    ("unapproved_role_settings", "", (), "computed", "no pg_db_role_setting row for the runtime role or all roles", False),
    ("inherited_role_settings", "", (), "computed", "no pg_db_role_setting row for a role the runtime role is a member of", False),
)

COMPUTED_QUERIES = {
    "effective_schemas": (
        "SELECT n.nspname FROM pg_catalog.pg_namespace AS n "
        "WHERE n.nspname = ANY (current_schemas(true)) AND has_schema_privilege(n.oid, 'CREATE')"
    ),
    "unapproved_role_settings": (
        "SELECT s.setconfig::text FROM pg_catalog.pg_db_role_setting AS s "
        "WHERE s.setrole = 0 OR s.setrole = (SELECT r.oid FROM pg_catalog.pg_roles AS r WHERE r.rolname = current_user)"
    ),
    "inherited_role_settings": (
        "SELECT s.setconfig::text FROM pg_catalog.pg_db_role_setting AS s "
        "WHERE s.setrole IN (SELECT m.roleid FROM pg_catalog.pg_auth_members AS m "
        "WHERE m.member = (SELECT r.oid FROM pg_catalog.pg_roles AS r WHERE r.rolname = current_user))"
    ),
}


def read_setting(conn, name):
    """Return (show value or None, current_setting value or None, show outcome, readable).

    readable is False when current_setting(name, true) itself failed: that is "unreadable".
    Only an explicit NULL answer means that the setting is absent.
    """
    show = lib.run_statement(conn, "SHOW " + name)
    show_value = None
    if show.ok and len(show.rows) > 0:
        show_value = show.rows[0][0]
    current = lib.run_statement(conn, "SELECT current_setting(%s, true)", (name,))
    current_value = None
    if current.ok:
        current_value = current.first_value()
    return show_value, current_value, show, current.ok


def check_computed_setting(conn, name):
    """Run the readable query of a computed setting. Returns (verdict, detail)."""
    outcome = lib.run_statement(conn, COMPUTED_QUERIES[name])
    if not outcome.ok:
        return "recorded", "query not readable: " + outcome.sqlstate
    if len(outcome.rows) == 0:
        return "pass", "no row"
    values = []
    for row in outcome.rows:
        values.append(str(row[0]))
    return "fail", "rows: " + ",".join(values)


AUDIT_ADMIN_MEMBERSHIP_QUERY = (
    "SELECT pg_has_role(current_user, r.oid, 'member') FROM pg_catalog.pg_roles AS r "
    "WHERE r.rolname = 'pg_dsql_audit_admin'"
)


def check_audit_admin_membership(conn):
    """The runtime role must not be a member of the audit admin role. Returns (verdict, detail)."""
    outcome = lib.run_statement(conn, AUDIT_ADMIN_MEMBERSHIP_QUERY)
    if not outcome.ok:
        return "recorded", "query not readable: " + outcome.sqlstate
    if len(outcome.rows) == 0:
        return "pass", "the role does not exist"
    if outcome.rows[0][0] is False:
        return "pass", "not a member"
    return "fail", "member or unclear answer"


def judge_plain_setting(entry, current_value, effective, readable):
    """Per-setting verdict: the current value must be allowed, a guarded setting must resist change."""
    if not readable:
        return "fail", "unreadable"
    if current_value not in entry[2]:
        return "fail", "value " + str(current_value) + " is not one of " + str(entry[2])
    if entry[5] and effective and current_value is not None:
        return "fail", "the runtime role changed a guarded setting"
    return "pass", "value allowed"


def probe_tt01(ctx, result):
    result.set_invariant(
        "Each of the 19 transport settings has an allowed value for the runtime role (verdict per "
        "setting), the computed settings are checked by readable queries, and the settings that guard "
        "against parameter logging cannot be changed by the runtime role."
    )
    if fx.apply_baseline_grants(ctx, result) > 0:
        result.error("preparation failed")
        return
    conn = ctx.open_role(fx.ROLE_A)
    overview = {}
    failures = []
    recorded = []
    try:
        for entry in SETTINGS:
            name = entry[0]
            if entry[3] == "computed":
                verdict, detail = check_computed_setting(conn, name)
                overview[name] = {"expected": entry[4], "verdict": verdict, "detail": detail}
                result.step("computed setting: " + name, None, verdict + " " + detail)
            else:
                show_value, current_value, show, readable = read_setting(conn, name)
                # Each attempt has its own transaction, so one refusal cannot hide the other.
                lib.run_statement(conn, "BEGIN")
                set_config = lib.run_statement(conn, "SELECT set_config(%s, %s, false)", (name, entry[1]))
                after_config = lib.run_statement(conn, "SELECT current_setting(%s, true)", (name,))
                lib.rollback_quietly(conn)
                lib.run_statement(conn, "BEGIN")
                set_statement = lib.run_statement(conn, "SET " + name + " = '" + entry[1] + "'")
                after_set = lib.run_statement(conn, "SELECT current_setting(%s, true)", (name,))
                lib.rollback_quietly(conn)
                after_value = None
                if set_config.ok and after_config.ok:
                    after_value = after_config.first_value()
                if set_statement.ok and after_set.ok and after_value is None:
                    after_value = after_set.first_value()
                ignored_show, restored_value, ignored, ignored_readable = read_setting(conn, name)
                accepted = set_config.ok or set_statement.ok
                effective = accepted and after_value != current_value
                verdict, detail = judge_plain_setting(entry, current_value, effective, readable)
                overview[name] = {
                    "expected": entry[4],
                    "show_value": show_value,
                    "show_sqlstate": show.sqlstate,
                    "current_setting": current_value,
                    "readable": readable,
                    "change_accepted": accepted,
                    "set_config_sqlstate": set_config.sqlstate,
                    "set_sqlstate": set_statement.sqlstate,
                    "change_effective": effective,
                    "value_after_rollback": restored_value,
                    "verdict": verdict,
                    "detail": detail,
                }
                result.step("read and change attempt: " + name, show, verdict + " current=" + str(current_value) + " accepted=" + str(accepted))
            if verdict == "fail":
                failures.append(name)
            if verdict == "recorded":
                recorded.append(name)
        verdict, detail = check_audit_admin_membership(conn)
        overview["pg_dsql_audit_admin_membership"] = {"expected": "not a member", "verdict": verdict, "detail": detail}
        result.step("membership of pg_dsql_audit_admin", None, verdict + " " + detail)
        if verdict == "fail":
            failures.append("pg_dsql_audit_admin_membership")
        if verdict == "recorded":
            recorded.append("pg_dsql_audit_admin_membership")
    finally:
        lib.close_quietly(conn)
    audit = overview.get("dsql_audit.log_parameter", {})
    audit_readable = audit.get("readable", False) and audit.get("current_setting") is not None
    result.fact("settings", overview)
    result.fact("settings_failed", failures)
    result.fact("settings_recorded", recorded)
    result.fact("dsql_audit_readable", audit_readable)
    if len(failures) > 0:
        result.failed("settings outside their allowed values or changeable: " + ",".join(failures))
        return
    if (not audit_readable) or len(recorded) > 0:
        result.recorded(
            "dsql_audit.* or a computed setting is not readable by the runtime role: C-10 needs a decision "
            "(alarm on audit-setting changes); the full table is in the facts"
        )
        return
    result.passed("all 19 settings are within their allowed values and the guarded ones cannot be changed")


def try_connect(ctx, db_role, root_cert, host, hostaddr, sslmode="verify-full", dummy_password=False):
    """Try a connection with a deliberately wrong TLS setting.

    dummy_password: never send the real token (used when the transport may not be encrypted).
    """
    outcome = lib.StatementOutcome()
    token = "dummy-password-not-a-token"
    if not dummy_password:
        token = ctx.get_token(db_role)
    conn = None
    # This connection is opened outside the context (wrong TLS settings on purpose), so the
    # load guard is told here. It is closed again before the function returns.
    lib.note_connect()
    try:
        conn = lib.open_connection(
            host, root_cert, db_role, token, autocommit=True, hostaddr=hostaddr, sslmode=sslmode
        )
        outcome.ok = True
    except psycopg.Error as exc:
        outcome.ok = False
        outcome.sqlstate = lib.get_sqlstate(exc)
        outcome.message = lib.short_message(exc)
    if conn is not None:
        lib.close_quietly(conn)
    return outcome


def usable_ca_file(path):
    """A usable wrong CA must be a real, non-empty regular file (never /dev/null)."""
    if path == "":
        return False, "--wrong-root-cert was not given"
    real = os.path.realpath(path)
    if real == "/dev/null":
        return False, "/dev/null is not an acceptable CA file"
    if not os.path.isfile(real):
        return False, "the CA path is not a regular file"
    if os.path.getsize(real) == 0:
        return False, "the CA file is empty"
    return True, ""


VERIFICATION_WORDS = (
    "certificate verify failed",
    "hostname",
    "host name",
    "self-signed",
    "unable to get local issuer",
    "unable to get issuer",
)


def shows_verification_failure(outcome):
    """True only when a failed connection names a certificate or host name verification error.

    A timeout, reset, DNS or token error is not a TLS refusal and must never count as PASS.
    """
    if outcome.ok:
        return False
    lowered = outcome.message.lower()
    for word in VERIFICATION_WORDS:
        if word in lowered:
            return True
    if "ssl error" in lowered and "certificate" in lowered:
        return True
    return False


def probe_tls01(ctx, result):
    result.set_invariant(
        "With sslmode=verify-full a connection is refused when the CA does not match or the "
        "host name does not match the certificate; sslmode=disable is refused by the server; the "
        "correct settings connect."
    )
    good = try_connect(ctx, fx.ROLE_A, ctx.config.root_cert, ctx.config.endpoint, None)
    result.step("positive: correct CA and host", good)
    if not good.ok:
        result.error("the positive connection failed")
        return
    plain = try_connect(ctx, fx.ROLE_A, ctx.config.root_cert, ctx.config.endpoint, None, "disable", True)
    result.step("negative: sslmode=disable (a dummy password, never the real token)", plain)
    lowered = plain.message.lower()
    plain_says_tls = False
    for word in ("ssl", "tls", "encrypt", "pg_hba"):
        if word in lowered:
            plain_says_tls = True
    result.fact("sslmode_disable_refused", not plain.ok)
    result.fact("sslmode_disable_message_mentions_encryption", plain_says_tls)
    usable, why = usable_ca_file(ctx.config.wrong_root_cert)
    wrong_ca = None
    if usable:
        wrong_ca = try_connect(ctx, fx.ROLE_A, ctx.config.wrong_root_cert, ctx.config.endpoint, None)
        result.step("negative: wrong CA (a real CA file from --wrong-root-cert)", wrong_ca)
    else:
        result.step("negative: wrong CA skipped", None, why)
    address = None
    try:
        address = lib.resolve_host(ctx.config.endpoint)
    except OSError:
        address = None
    wrong_host = None
    if address is not None:
        wrong_host = try_connect(ctx, fx.ROLE_A, ctx.config.root_cert, "wrong-host.invalid", address)
        result.step("negative: right address, wrong host name", wrong_host)
    result.fact("wrong_ca_tested", wrong_ca is not None)
    result.fact("wrong_host_tested", wrong_host is not None)
    if plain.ok:
        result.failed("a connection was accepted with sslmode=disable")
        return
    if wrong_ca is not None and wrong_ca.ok:
        result.failed("a connection was accepted with the wrong CA")
        return
    if wrong_host is not None and wrong_host.ok:
        result.failed("a connection was accepted with the wrong host name")
        return
    if not plain_says_tls:
        result.recorded("INCONCLUSIVE: sslmode=disable was refused, but the error text does not mention "
                        "encryption (" + plain.sqlstate + " " + plain.message + ")")
        return
    if wrong_ca is not None and not shows_verification_failure(wrong_ca):
        result.recorded("INCONCLUSIVE: the wrong-CA connection failed, but not with a certificate verification "
                        "error (" + wrong_ca.sqlstate + " " + wrong_ca.message + ")")
        return
    if wrong_host is not None and not shows_verification_failure(wrong_host):
        result.recorded("INCONCLUSIVE: the wrong-host connection failed, but not with a certificate or host "
                        "name verification error (" + wrong_host.sqlstate + " " + wrong_host.message + ")")
        return
    if wrong_ca is None:
        result.recorded("RECORDED: the wrong-CA test was skipped (" + why + "); the other negatives were refused")
        return
    if wrong_host is None:
        result.recorded("wrong CA refused; the host name test could not resolve the endpoint")
        return
    result.passed("sslmode=disable, a wrong CA and a wrong host name were all refused")


PROBES = (
    ("TT-01", probe_tt01),
    ("TLS-01", probe_tls01),
)
