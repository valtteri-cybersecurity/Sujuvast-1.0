"""Secret minimisation: scrubbing, masked results, token only as the connection password, KMS prints only."""

import ast
import builtins
import json
import os
import stat
import sys

import psycopg
import pytest

import dsql_probe_lib as lib
import run_probes
import suite_kms
from probe_test_fakes import ACCOUNT
from probe_test_fakes import ARN_A
from probe_test_fakes import ARN_B
from probe_test_fakes import ENDPOINT
from probe_test_fakes import FAKE_TOKEN
from probe_test_fakes import FakeCtx
from probe_test_fakes import FakeStopwatch
from probe_test_fakes import PROFILE
from probe_test_fakes import REGION
from probe_test_fakes import ScriptConn
from probe_test_fakes import error_item
from probe_test_fakes import failed_outcome
from probe_test_fakes import ok_item
from probe_test_fakes import ok_outcome

PHASE0_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KMS_KEY = "1234abcd-12ab-34cd-56ef-1234567890ab"


# ---------------------------------------------------------------------------
# scrub_text, register_secret, to_jsonable
# ---------------------------------------------------------------------------


def test_registered_secrets_are_replaced_everywhere():
    lib.register_secret(FAKE_TOKEN)
    lib.register_secret(ARN_A, "[role-arn]")
    text = "token=" + FAKE_TOKEN + " arn=" + ARN_A + " again " + FAKE_TOKEN
    cleaned = lib.scrub_text(text)
    assert FAKE_TOKEN not in cleaned
    assert ARN_A not in cleaned
    assert cleaned == "token=[removed] arn=[role-arn] again [removed]"


def test_short_values_and_none_are_not_registered():
    lib.register_secret(None)
    lib.register_secret("short")
    assert lib.scrub_text("this is short text") == "this is short text"


def test_label_scrubs_before_it_shortens():
    lib.register_secret(FAKE_TOKEN)
    text = "x" * 10 + FAKE_TOKEN
    cut_inside_the_secret = lib.label(text, 20)
    assert FAKE_TOKEN[:5] not in cut_inside_the_secret
    assert cut_inside_the_secret == "xxxxxxxxxx[removed]"


def test_to_jsonable_scrubs_nested_values_and_summarises_bytes():
    lib.register_secret(FAKE_TOKEN)
    value = {
        "list": [FAKE_TOKEN, {"inner": "has " + FAKE_TOKEN}],
        "bytes": b"secret bytes " + FAKE_TOKEN.encode("ascii"),
        "none": None,
        "number": 7,
    }
    converted = lib.to_jsonable(value)
    text = json.dumps(converted)
    assert FAKE_TOKEN not in text
    assert converted["bytes"].startswith("<bytes:")


def test_probe_result_dictionary_has_no_token():
    lib.register_secret(FAKE_TOKEN)
    result = lib.ProbeResult("T-1")
    result.set_invariant("invariant " + FAKE_TOKEN)
    result.step("step " + FAKE_TOKEN, None, "note " + FAKE_TOKEN)
    outcome = failed_outcome("28000", "message with " + FAKE_TOKEN)
    result.step("with outcome", outcome)
    result.fact("fact", FAKE_TOKEN)
    result.passed("note " + FAKE_TOKEN)
    result.flag_problem("problem " + FAKE_TOKEN)
    result.finish()
    text = json.dumps(result.to_dict())
    assert FAKE_TOKEN not in text
    # The outcome message was scrubbed when the outcome was built by run_statement; here it
    # was built by hand, so only to_jsonable protects it.
    assert "[removed]" in text


def test_errors_text_of_the_tool_is_scrubbed_in_the_result():
    lib.register_secret(FAKE_TOKEN)
    ctx = lib.ProbeContext(lib.ProbeConfig())

    def failing(ctx_arg, result):
        raise lib.ProbeToolError("could not use " + FAKE_TOKEN)

    result = lib.run_probe(ctx, "T-2", failing)
    assert result.outcome == "ERROR"
    assert FAKE_TOKEN not in result.note


def test_refuse_message_is_scrubbed(capsys):
    lib.register_secret(FAKE_TOKEN)
    with pytest.raises(SystemExit) as excinfo:
        run_probes.refuse("bad value " + FAKE_TOKEN)
    assert excinfo.value.code == 2
    out = capsys.readouterr().out
    assert FAKE_TOKEN not in out
    assert out.startswith("REFUSED: bad value ")


# ---------------------------------------------------------------------------
# build_config masks the ARNs and the account id
# ---------------------------------------------------------------------------


def parse_args(extra):
    parser = run_probes.build_parser()
    argv = [
        "--profile", PROFILE, "--region", REGION, "--endpoint", ENDPOINT, "--root-cert", "/x",
        "--confirm-cluster-id", ENDPOINT.split(".")[0],
        "--confirm-account", ACCOUNT, "--i-have-approval", "--phase", "P1", "--suite", "setup",
    ]
    for item in extra:
        argv.append(item)
    return parser.parse_args(argv)


def test_build_config_registers_arns_and_account_for_masking():
    args = parse_args(["--runtime-a-role-arn", ARN_A, "--runtime-b-role-arn", ARN_B])
    config = run_probes.build_config(args)
    assert config.role_arns["probe_runtime_a"] == ARN_A
    assert config.role_arns["probe_runtime_b"] == ARN_B
    masked = lib.scrub_text("assume " + ARN_A + " in account " + ACCOUNT + " and arn:aws:sts::" + ACCOUNT + ":x")
    assert ARN_A not in masked
    assert ACCOUNT not in masked
    assert "[role-arn]" in masked
    assert "[account]" in masked


# ---------------------------------------------------------------------------
# The result writer
# ---------------------------------------------------------------------------


def make_writer_config(tmp_path, monkeypatch):
    results_root = os.path.realpath(os.path.join(str(tmp_path), "results"))
    monkeypatch.setattr(run_probes, "RESULTS_ROOT", results_root)
    config = lib.ProbeConfig()
    config.region = REGION
    config.results_dir = os.path.join(results_root, "w1")
    return config


def test_result_writer_masks_everything_and_writes_with_owner_only_rights(tmp_path, monkeypatch):
    config = make_writer_config(tmp_path, monkeypatch)
    lib.register_secret(FAKE_TOKEN)
    lib.register_secret(ARN_A, "[role-arn]")
    lib.register_secret(ACCOUNT, "[account]")
    result = lib.ProbeResult("T-3")
    result.set_invariant("invariant for " + ARN_A)
    result.step("assumed arn:aws:sts::" + ACCOUNT + ":assumed-role/dsql-phase0/runtime-a/s", None, "token " + FAKE_TOKEN)
    result.fact("arn", ARN_A)
    result.fact("nested", {"k": [FAKE_TOKEN, ARN_B]})
    result.passed("done for " + ARN_A + " in " + ACCOUNT + " with " + FAKE_TOKEN)
    result.finish()
    path = run_probes.write_results(config, "limits", [result.to_dict()])
    assert path.startswith(config.results_dir)
    with open(path, "r", encoding="utf-8") as handle:
        text = handle.read()
    assert FAKE_TOKEN not in text
    assert ARN_A not in text
    assert ARN_B not in text
    assert ACCOUNT not in text
    assert "[role-arn]" in text
    assert "[account]" in text
    document = json.loads(text)
    assert document["suite"] == "limits"
    assert "not production verification" in document["note"]
    mode = stat.S_IMODE(os.stat(path).st_mode)
    assert mode == 0o600


def test_result_writer_scrubs_secrets_that_are_dictionary_keys(tmp_path, monkeypatch):
    config = make_writer_config(tmp_path, monkeypatch)
    lib.register_secret(FAKE_TOKEN)
    entry = {"probe_id": "T-4", "facts": {FAKE_TOKEN: "a secret used as a key"}}
    path = run_probes.write_results(config, "limits", [entry])
    with open(path, "r", encoding="utf-8") as handle:
        text = handle.read()
    assert FAKE_TOKEN not in text


def test_result_writer_never_overwrites_an_existing_file(tmp_path, monkeypatch):
    config = make_writer_config(tmp_path, monkeypatch)

    def fixed_time():
        return "2026-01-01T00:00:00.000Z"

    monkeypatch.setattr(lib, "utc_now_text", fixed_time)
    first = run_probes.write_results(config, "limits", [])
    assert os.path.isfile(first)
    with open(first, "r", encoding="utf-8") as handle:
        before = handle.read()
    with pytest.raises(FileExistsError):
        run_probes.write_results(config, "limits", [{"probe_id": "other"}])
    with open(first, "r", encoding="utf-8") as handle:
        assert handle.read() == before


def test_result_writer_refuses_a_directory_outside_the_root(tmp_path, monkeypatch):
    config = make_writer_config(tmp_path, monkeypatch)
    first = run_probes.write_results(config, "limits", [])
    assert os.path.isfile(first)
    outside = lib.ProbeConfig()
    outside.region = REGION
    outside.results_dir = os.path.join(str(tmp_path), "elsewhere")
    with pytest.raises(SystemExit) as excinfo:
        run_probes.write_results(outside, "limits", [])
    assert excinfo.value.code == 2
    assert not os.path.exists(outside.results_dir)


def test_main_masks_secrets_in_the_results_file_and_in_the_output(tmp_path, monkeypatch, capsys):
    results_root = os.path.realpath(os.path.join(str(tmp_path), "results"))
    run_dir = os.path.join(results_root, "run1")
    monkeypatch.setattr(run_probes, "RESULTS_ROOT", results_root)
    cert = os.path.join(str(tmp_path), "root.pem")
    with open(cert, "w", encoding="utf-8") as handle:
        handle.write("not a certificate")

    def leaky_probe(ctx, result):
        lib.register_secret(FAKE_TOKEN)
        result.set_invariant("An invariant that mentions " + ARN_A + " and the account " + ACCOUNT)
        result.step("assumed " + ARN_B, None, "token " + FAKE_TOKEN)
        result.fact("arn", ARN_A)
        result.fact("raw", b"bytes " + FAKE_TOKEN.encode("ascii"))
        result.passed("ok for " + ARN_A + " " + ACCOUNT + " " + FAKE_TOKEN)

    def fake_run_aws(arguments, extra_env=None, label="aws"):
        return json.dumps({"Account": ACCOUNT})

    def fake_marker_present(ctx):
        return True

    from probe_test_fakes import write_approved_ledger

    write_approved_ledger(ENDPOINT.split(".")[0], "P2")
    monkeypatch.setitem(run_probes.SUITE_PROBES, "catalog", (("CT-01", leaky_probe),))
    monkeypatch.setattr(lib, "run_aws", fake_run_aws)
    monkeypatch.setattr(lib, "marker_present", fake_marker_present)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_probes.py", "--profile", PROFILE, "--region", REGION, "--endpoint", ENDPOINT,
            "--root-cert", cert, "--confirm-account", ACCOUNT, "--i-have-approval",
            "--confirm-cluster-id", ENDPOINT.split(".")[0], "--phase", "P2", "--suite", "catalog",
            "--runtime-a-role-arn", ARN_A, "--runtime-b-role-arn", ARN_B, "--results-dir", run_dir,
        ],
    )
    with pytest.raises(SystemExit) as excinfo:
        run_probes.main()
    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    names = os.listdir(run_dir)
    assert len(names) == 1
    with open(os.path.join(run_dir, names[0]), "r", encoding="utf-8") as handle:
        text = handle.read()
    for secret in (FAKE_TOKEN, ARN_A, ARN_B, ACCOUNT):
        assert secret not in text
        assert secret not in out
    assert "[role-arn]" in text
    assert "<bytes:" in text


# ---------------------------------------------------------------------------
# The token only goes to the connection password
# ---------------------------------------------------------------------------


def test_open_connection_settings(monkeypatch):
    calls = []

    def fake_connect(**settings):
        calls.append(settings)
        return "connection-object"

    monkeypatch.setattr(psycopg, "connect", fake_connect)
    conn = lib.open_connection(ENDPOINT, "/root.pem", "probe_runtime_a", FAKE_TOKEN)
    assert conn == "connection-object"
    settings = calls[0]
    assert settings["host"] == ENDPOINT
    assert settings["dbname"] == "postgres"
    assert settings["user"] == "probe_runtime_a"
    assert settings["password"] == FAKE_TOKEN
    assert settings["sslmode"] == "verify-full"
    assert settings["sslrootcert"] == "/root.pem"
    assert settings["connect_timeout"] == lib.CONNECT_TIMEOUT_SECONDS
    assert settings["autocommit"] is True
    assert settings["prepare_threshold"] is None
    assert "hostaddr" not in settings
    assert "options" not in settings
    lib.open_connection(ENDPOINT, "/root.pem", "u", "t", options="-c timezone=UTC", hostaddr="10.0.0.1", sslmode="disable")
    second = calls[1]
    assert second["options"] == "-c timezone=UTC"
    assert second["hostaddr"] == "10.0.0.1"
    assert second["sslmode"] == "disable"


def test_the_library_never_prints_or_logs():
    path = os.path.join(PHASE0_DIR, "dsql_probe_lib.py")
    with open(path, "r", encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
            pytest.fail("print call at line " + str(node.lineno))
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name != "logging"
        if isinstance(node, ast.ImportFrom):
            assert node.module != "logging"


# ---------------------------------------------------------------------------
# The KMS suite only prints commands
# ---------------------------------------------------------------------------


class FakeStdin:
    def isatty(self):
        return True


class NoAws:
    def __init__(self):
        self.calls = []

    def run_aws(self, arguments, extra_env=None, label="aws"):
        self.calls.append(arguments)
        raise AssertionError("the KMS suite must not call the AWS CLI")


def make_kms_ctx():
    ctx = FakeCtx()
    ctx.config.kms_key_id = KMS_KEY
    ctx.config.kms_wait_seconds = 3
    return ctx


def test_kms_key_id_validation():
    assert suite_kms.validate_key_id(KMS_KEY) == KMS_KEY
    assert suite_kms.validate_key_id("arn-like/alias:ok_1") == "arn-like/alias:ok_1"
    for bad in ("", "key; rm -rf /", "key id", "x" * 201, "key$(id)", "key'quote"):
        with pytest.raises(lib.ProbeToolError):
            suite_kms.validate_key_id(bad)


def test_kms_suite_refuses_without_a_terminal_and_prints_nothing(monkeypatch, capsys):
    class NoTerminal:
        def isatty(self):
            return False

    monkeypatch.setattr(sys, "stdin", NoTerminal())
    ctx = make_kms_ctx()
    result = lib.run_probe(ctx, "RV-11", suite_kms.probe_rv11)
    out = capsys.readouterr().out
    assert result.outcome == "ERROR"
    assert "interactive terminal" in result.note
    assert "aws kms" not in out
    assert ctx.admin_sql == []


def test_kms_suite_prints_the_commands_and_runs_no_aws_command(monkeypatch, capsys):
    no_aws = NoAws()
    monkeypatch.setattr(lib, "run_aws", no_aws.run_aws)
    monkeypatch.setattr(lib, "Stopwatch", FakeStopwatch)
    monkeypatch.setattr(sys, "stdin", FakeStdin())
    prompts = []

    def fake_input(prompt=""):
        prompts.append(prompt)
        return ""

    monkeypatch.setattr(builtins, "input", fake_input)
    ctx = make_kms_ctx()
    ctx.open_role_queue = [
        ScriptConn([ok_item(), error_item("XX000", "key disabled")]),
        ScriptConn([ok_item(None), ok_item(None), error_item("XX000", "key disabled")]),
    ]
    state = {"calls": 0}

    def role_handler(ctx_arg, db_role, user, options):
        state["calls"] = state["calls"] + 1
        if state["calls"] == 1:
            return None, failed_outcome("XX000", "key disabled", connection_lost=True)
        conn = ScriptConn([ok_item()])
        ctx_arg.opened.append(conn)
        return conn, ok_outcome()

    ctx.role_handler = role_handler
    result = lib.run_probe(ctx, "RV-11", suite_kms.probe_rv11)
    out = capsys.readouterr().out
    assert result.outcome == "RECORDED", result.note
    disable = "aws kms disable-key --profile " + PROFILE + " --region " + REGION + " --key-id " + KMS_KEY
    enable = "aws kms enable-key --profile " + PROFILE + " --region " + REGION + " --key-id " + KMS_KEY
    assert disable in out
    assert enable in out
    assert out.index(disable) < out.index(enable)
    assert len(prompts) == 2
    assert no_aws.calls == []
    assert ctx.token_requests == []
    for sql in ctx.admin_sql:
        assert "kms" not in sql.lower()
    assert result.facts["recovered"] is True


def test_kms_enable_command_is_printed_only_after_the_disable_step(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", FakeStdin())

    def interrupted_input(prompt=""):
        raise KeyboardInterrupt()

    monkeypatch.setattr(builtins, "input", interrupted_input)
    ctx = make_kms_ctx()
    ctx.open_role_queue = [
        ScriptConn([ok_item()]),
        ScriptConn([ok_item(None), ok_item(None)]),
    ]
    with pytest.raises(KeyboardInterrupt):
        lib.run_probe(ctx, "RV-11", suite_kms.probe_rv11)
    out = capsys.readouterr().out
    assert "aws kms disable-key" in out
    assert "aws kms enable-key" not in out
