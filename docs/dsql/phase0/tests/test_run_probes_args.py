"""Argument validation of run_probes.py: every bad input is refused before any database call."""

import json
import os
import sys

import pytest

import dsql_probe_lib as lib
import run_probes
from probe_test_fakes import ACCOUNT
from probe_test_fakes import ARN_A
from probe_test_fakes import ARN_B
from probe_test_fakes import OTHER_ACCOUNT
from probe_test_fakes import write_approved_ledger

CLUSTER_ID = "abcdefghijklmnop"
ENDPOINT = CLUSTER_ID + ".dsql.eu-north-1.on.aws"


class Recorder:
    """Records the calls of the two network entry points. open_connection must never be called."""

    def __init__(self, account=ACCOUNT):
        self.account = account
        self.aws_calls = []
        self.open_calls = []

    def fake_run_aws(self, arguments, extra_env=None, label="aws"):
        self.aws_calls.append(list(arguments))
        document = {"Account": self.account, "UserId": "AIDAFAKE", "Arn": "arn:aws:iam::" + self.account + ":user/test"}
        return json.dumps(document)

    def fake_open_connection(self, *args, **kwargs):
        self.open_calls.append((args, kwargs))
        raise AssertionError("open_connection was called")


@pytest.fixture
def recorder(monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(lib, "run_aws", rec.fake_run_aws)
    monkeypatch.setattr(lib, "open_connection", rec.fake_open_connection)
    return rec


@pytest.fixture
def env(monkeypatch, tmp_path):
    """A temporary results root, a root certificate file, an approved budget ledger and the valid option set."""
    write_approved_ledger(CLUSTER_ID, "P1")
    results_root = os.path.realpath(os.path.join(str(tmp_path), "results"))
    monkeypatch.setattr(run_probes, "RESULTS_ROOT", results_root)
    cert = os.path.join(str(tmp_path), "root.pem")
    with open(cert, "w", encoding="utf-8") as handle:
        handle.write("not a real certificate")
    options = {
        "--profile": ["phase0"],
        "--region": ["eu-north-1"],
        "--confirm-cluster-id": [CLUSTER_ID],
        "--endpoint": [ENDPOINT],
        "--root-cert": [cert],
        "--confirm-account": [ACCOUNT],
        "--i-have-approval": [],
        "--phase": ["P1"],
        "--suite": ["setup"],
        "--results-dir": [os.path.join(results_root, "run1")],
    }
    return {"options": options, "results_root": results_root, "tmp": str(tmp_path), "cert": cert}


def build_argv(env, changes=None):
    """changes maps an option to a list of values, or to None to remove the option."""
    options = dict(env["options"])
    if changes is not None:
        for key in changes:
            if changes[key] is None:
                options.pop(key, None)
            else:
                options[key] = changes[key]
    argv = ["run_probes.py"]
    for key in options:
        argv.append(key)
        for value in options[key]:
            argv.append(value)
    return argv


def run_main(monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as excinfo:
        run_probes.main()
    return excinfo.value.code


def assert_identity_call_only(rec):
    """At most the one sts get-caller-identity call; no connection at all."""
    assert len(rec.aws_calls) <= 1
    for call in rec.aws_calls:
        assert call[0] == "sts"
        assert call[1] == "get-caller-identity"
    assert rec.open_calls == []


def assert_refused(monkeypatch, capsys, rec, env, changes, expected_text, expected_aws_calls):
    code = run_main(monkeypatch, build_argv(env, changes))
    out = capsys.readouterr().out
    assert code == 2
    assert out.startswith("REFUSED: ")
    assert expected_text in out
    assert len(rec.aws_calls) == expected_aws_calls
    assert_identity_call_only(rec)
    assert not os.path.exists(env["results_root"]), "nothing may be written when the gate refuses"


def test_missing_confirm_account_is_refused_by_the_parser(monkeypatch, recorder, env, capsys):
    code = run_main(monkeypatch, build_argv(env, {"--confirm-account": None}))
    assert code == 2
    assert "--confirm-account" in capsys.readouterr().err
    assert recorder.aws_calls == []
    assert recorder.open_calls == []


def test_missing_approval_flag_is_refused(monkeypatch, recorder, env, capsys):
    assert_refused(monkeypatch, capsys, recorder, env, {"--i-have-approval": None}, "--i-have-approval is required", 0)


def test_wrong_account_is_refused_after_the_identity_call_only(monkeypatch, env, capsys):
    rec = Recorder(account=OTHER_ACCOUNT)
    monkeypatch.setattr(lib, "run_aws", rec.fake_run_aws)
    monkeypatch.setattr(lib, "open_connection", rec.fake_open_connection)
    assert_refused(monkeypatch, capsys, rec, env, None, "does not equal the account", 1)


def test_malformed_account_ids_are_refused_before_any_call(monkeypatch, recorder, env, capsys):
    bad_values = ("12345", "12345678901a", "1234567890123", "", "abcdefghijkl", "123 56789012")
    for value in bad_values:
        assert_refused(monkeypatch, capsys, recorder, env, {"--confirm-account": [value]}, "12 digit", 0)


def test_unicode_digit_account_id_is_still_refused(monkeypatch, recorder, env, capsys):
    # Twelve Arabic-Indic digits: str.isdigit() is true for them, a real account id never looks so.
    value = "١" * 12
    code = run_main(monkeypatch, build_argv(env, {"--confirm-account": [value]}))
    capsys.readouterr()
    assert code == 2
    assert recorder.open_calls == []


def test_unicode_digit_account_id_is_refused_before_any_call(monkeypatch, recorder, env, capsys):
    value = "١" * 12
    run_main(monkeypatch, build_argv(env, {"--confirm-account": [value]}))
    capsys.readouterr()
    assert len(recorder.aws_calls) == 0


def test_bad_region_is_refused_before_any_call(monkeypatch, recorder, env, capsys):
    for value in ("EU-NORTH-1", "eu_north_1", "eu-north-1;ls", "eu north", ""):
        assert_refused(monkeypatch, capsys, recorder, env, {"--region": [value]}, "--region", 0)


def test_region_other_than_eu_north_1_is_refused_before_any_call(monkeypatch, recorder, env, capsys):
    for value in ("eu-west-1", "us-east-1"):
        assert_refused(
            monkeypatch, capsys, recorder, env,
            {"--region": [value], "--endpoint": [CLUSTER_ID + ".dsql." + value + ".on.aws"]},
            "--region must be eu-north-1", 0,
        )


def test_endpoint_of_another_region_than_the_region_is_refused(monkeypatch, recorder, env, capsys):
    assert_refused(
        monkeypatch, capsys, recorder, env,
        {"--endpoint": [CLUSTER_ID + ".dsql.eu-west-1.on.aws"]},
        ".dsql.eu-north-1.on.aws", 0,
    )


def test_setup_without_the_cluster_id_or_with_a_wrong_one_is_refused(monkeypatch, recorder, env, capsys):
    assert_refused(
        monkeypatch, capsys, recorder, env, {"--confirm-cluster-id": None},
        "--confirm-cluster-id is required", 0,
    )
    assert_refused(
        monkeypatch, capsys, recorder, env, {"--confirm-cluster-id": ["zzzzzzzzzzzzzzzz"]},
        "does not equal the cluster id", 0,
    )


def test_role_arn_with_dot_dot_or_a_nested_path_is_refused(monkeypatch, recorder, env, capsys):
    prefix = "arn:aws:iam::" + ACCOUNT + ":role/dsql-phase0/"
    bad_arns = (
        prefix + "..",
        prefix + "../runtime-a",
        prefix + "sub/runtime-a",
        prefix + "sub/deeper/runtime-a",
    )
    for value in bad_arns:
        code = run_main(monkeypatch, build_argv(env, {"--runtime-a-role-arn": [value]}))
        out = capsys.readouterr().out
        assert code == 2, value
        assert out.startswith("REFUSED: "), value
    assert len(recorder.aws_calls) == len(bad_arns)
    assert_all_identity_calls(recorder)
    assert recorder.open_calls == []


def test_identical_role_arns_are_refused(monkeypatch, recorder, env, capsys):
    changes = {"--runtime-a-role-arn": [ARN_A], "--runtime-b-role-arn": [ARN_A]}
    code = run_main(monkeypatch, build_argv(env, changes))
    out = capsys.readouterr().out
    assert code == 2
    assert out.startswith("REFUSED: ")
    assert "must all be different" in out
    assert len(recorder.aws_calls) == 1
    assert_all_identity_calls(recorder)
    assert recorder.open_calls == []
    assert not os.path.exists(env["results_root"])


def test_endpoint_without_the_dsql_suffix_is_refused(monkeypatch, recorder, env, capsys):
    bad_endpoints = (
        "example.com",
        "abc.dsql.eu-north-1.on.aws.evil.com",
        "abc.dsql.eu-north-1.amazonaws.com",
        "abc.dsql.us-east-1.on.aws",
        "abc.dsql.eu-north-1.on.aws/path",
    )
    for value in bad_endpoints:
        code = run_main(monkeypatch, build_argv(env, {"--endpoint": [value]}))
        out = capsys.readouterr().out
        assert code == 2, value
        assert out.startswith("REFUSED: "), value
    assert recorder.aws_calls == []
    assert recorder.open_calls == []


def test_endpoint_without_a_cluster_id_is_refused(monkeypatch, recorder, env, capsys):
    assert_refused(
        monkeypatch, capsys, recorder, env, {"--endpoint": [".dsql.eu-north-1.on.aws"]},
        "no cluster id", 0,
    )


def test_role_arn_outside_the_approved_path_is_refused(monkeypatch, recorder, env, capsys):
    bad_arns = (
        "arn:aws:iam::" + ACCOUNT + ":role/other-path/runtime-a",
        "arn:aws:iam::" + ACCOUNT + ":role/runtime-a",
        "arn:aws:iam::" + ACCOUNT + ":user/dsql-phase0/runtime-a",
        "arn:aws:iam::" + ACCOUNT + ":role/dsql-phase0/",
        "arn:aws:iam::" + ACCOUNT + ":role/dsql-phase0/x'; DROP SCHEMA probe CASCADE; --",
        "not-an-arn",
    )
    for value in bad_arns:
        code = run_main(monkeypatch, build_argv(env, {"--runtime-a-role-arn": [value]}))
        out = capsys.readouterr().out
        assert code == 2, value
        assert out.startswith("REFUSED: "), value
    # The identity call is the only AWS call, once per attempt, and nothing connects.
    assert len(recorder.aws_calls) == len(bad_arns)
    assert_all_identity_calls(recorder)
    assert recorder.open_calls == []


def assert_all_identity_calls(rec):
    for call in rec.aws_calls:
        assert call[0] == "sts"
        assert call[1] == "get-caller-identity"


def test_role_arn_of_another_account_is_refused(monkeypatch, recorder, env, capsys):
    foreign = "arn:aws:iam::" + OTHER_ACCOUNT + ":role/dsql-phase0/runtime-a"
    for option in ("--runtime-a-role-arn", "--runtime-b-role-arn", "--owner-role-arn"):
        code = run_main(monkeypatch, build_argv(env, {option: [foreign]}))
        out = capsys.readouterr().out
        assert code == 2, option
        assert "REFUSED" in out
    assert_all_identity_calls(recorder)
    assert recorder.open_calls == []


def test_kms_and_limits_suites_and_suite_all_are_always_refused(monkeypatch, recorder, env, capsys):
    """RV-11 and LM-01 are removed from the zero-cost plan; no flag brings them back."""
    assert_refused(
        monkeypatch, capsys, recorder, env, {"--suite": ["kms"]},
        "kms suite (RV-11) is removed from the active plan", 0,
    )
    assert_refused(
        monkeypatch, capsys, recorder, env, {"--suite": ["limits"]},
        "limits suite (LM-01) is removed from the active plan", 0,
    )
    assert_refused(
        monkeypatch, capsys, recorder, env, {"--suite": ["all"]},
        "--suite all mixes the phases", 0,
    )


def test_the_old_kms_flags_do_not_exist_any_more(monkeypatch, recorder, env, capsys):
    for option in ("--allow-cluster-outage", "--kms-key-id"):
        changes = {"--suite": ["kms"], option: []}
        if option == "--kms-key-id":
            changes[option] = ["some-key"]
        code = run_main(monkeypatch, build_argv(env, changes))
        captured = capsys.readouterr()
        assert code == 2
        assert "unrecognized arguments" in captured.err
    assert recorder.aws_calls == []
    assert recorder.open_calls == []


def test_results_dir_outside_the_results_root_is_refused(monkeypatch, recorder, env, capsys):
    outside = os.path.join(env["tmp"], "elsewhere")
    sibling = env["results_root"] + "-evil"
    traversal = os.path.join(env["results_root"], "..", "escaped")
    for value in (outside, sibling, traversal, "/tmp", "/"):
        code = run_main(monkeypatch, build_argv(env, {"--results-dir": [value]}))
        out = capsys.readouterr().out
        assert code == 2, value
        assert "--results-dir must be below" in out, value
    assert recorder.aws_calls == []
    assert recorder.open_calls == []


def test_results_dir_symlink_escape_is_refused(monkeypatch, recorder, env, capsys):
    os.makedirs(env["results_root"])
    target = os.path.join(env["tmp"], "real-elsewhere")
    os.makedirs(target)
    link = os.path.join(env["results_root"], "link")
    os.symlink(target, link)
    code = run_main(monkeypatch, build_argv(env, {"--results-dir": [link]}))
    out = capsys.readouterr().out
    assert code == 2
    assert "--results-dir must be below" in out
    assert recorder.aws_calls == []


def test_missing_root_cert_file_is_refused_before_any_call(monkeypatch, recorder, env, capsys):
    missing = os.path.join(env["tmp"], "missing.pem")
    assert_refused(monkeypatch, capsys, recorder, env, {"--root-cert": [missing]}, "--root-cert is not a file", 0)


def test_profile_with_shell_characters_is_refused(monkeypatch, recorder, env, capsys):
    for value in ("p; rm -rf /", "p q", "$(id)", "p|q", ""):
        code = run_main(monkeypatch, build_argv(env, {"--profile": [value]}))
        out = capsys.readouterr().out
        assert code == 2, value
        assert out.startswith("REFUSED: "), value
    assert recorder.aws_calls == []


def test_cloudshell_outside_cloudshell_is_refused_before_any_call(monkeypatch, recorder, env, capsys):
    monkeypatch.delenv("AWS_EXECUTION_ENV", raising=False)
    changes = {"--profile": None, "--cloudshell": []}
    assert_refused(monkeypatch, capsys, recorder, env, changes, "--cloudshell works only in AWS CloudShell", 0)


def test_cloudshell_with_a_profile_is_refused_before_any_call(monkeypatch, recorder, env, capsys):
    monkeypatch.setenv("AWS_EXECUTION_ENV", "CloudShell")
    changes = {"--cloudshell": []}
    assert_refused(monkeypatch, capsys, recorder, env, changes, "cannot be used together", 0)


def test_neither_profile_nor_cloudshell_is_refused_before_any_call(monkeypatch, recorder, env, capsys):
    monkeypatch.setenv("AWS_EXECUTION_ENV", "CloudShell")
    changes = {"--profile": None}
    assert_refused(monkeypatch, capsys, recorder, env, changes, "--profile is empty", 0)


def test_cloudshell_passes_the_gate_with_one_identity_call_without_a_profile(monkeypatch, recorder, env, capsys):
    monkeypatch.setenv("AWS_EXECUTION_ENV", "CloudShell")
    write_approved_ledger(CLUSTER_ID, "P2")
    monkeypatch.setitem(run_probes.SUITE_PROBES, "catalog", ())
    changes = {
        "--profile": None,
        "--cloudshell": [],
        "--runtime-a-role-arn": [ARN_A],
        "--runtime-b-role-arn": [ARN_B],
        "--phase": ["P2"],
        "--suite": ["catalog"],
    }

    def fake_marker_present(ctx):
        return True

    monkeypatch.setattr(lib, "marker_present", fake_marker_present)
    code = run_main(monkeypatch, build_argv(env, changes))
    out = capsys.readouterr().out
    assert code == 0
    assert len(recorder.aws_calls) == 1
    assert_identity_call_only(recorder)
    assert "--profile" not in recorder.aws_calls[0]


def test_results_dir_check_accepts_the_root_and_children(monkeypatch, env):
    run_probes.check_results_dir(env["results_root"])
    run_probes.check_results_dir(os.path.join(env["results_root"], "a", "b"))


def test_valid_arguments_pass_the_gate_with_one_identity_call(monkeypatch, recorder, env, capsys):
    """A complete valid call reaches the probe loop; with no probe registered nothing connects."""
    write_approved_ledger(CLUSTER_ID, "P2")
    monkeypatch.setitem(run_probes.SUITE_PROBES, "catalog", ())
    changes = {
        "--runtime-a-role-arn": [ARN_A],
        "--runtime-b-role-arn": [ARN_B],
        "--phase": ["P2"],
        "--suite": ["catalog"],
    }

    def fake_marker_present(ctx):
        return True

    monkeypatch.setattr(lib, "marker_present", fake_marker_present)
    code = run_main(monkeypatch, build_argv(env, changes))
    out = capsys.readouterr().out
    assert code == 0
    assert "results written to" in out
    assert len(recorder.aws_calls) == 1
    assert_identity_call_only(recorder)
    assert recorder.open_calls == []
    assert ACCOUNT not in out
    assert ARN_A not in out


def test_suite_other_than_setup_refuses_without_the_marker(monkeypatch, recorder, env, capsys):
    def fake_marker_present(ctx):
        return False

    monkeypatch.setattr(lib, "marker_present", fake_marker_present)
    write_approved_ledger(CLUSTER_ID, "P5")
    code = run_main(monkeypatch, build_argv(env, {"--suite": ["revocation"], "--phase": ["P5"]}))
    out = capsys.readouterr().out
    assert code == 2
    assert "needs probe.phase0_marker" in out
    assert recorder.open_calls == []


def test_parse_probe_ids():
    assert run_probes.parse_probe_ids("") == []
    assert run_probes.parse_probe_ids("RV-02, RV-03 ,,") == ["RV-02", "RV-03"]
