"""Timeouts, interruption (Ctrl-C), restore hooks and the partial result."""

import json
import os
import sys
import threading

import pytest

import dsql_probe_lib as lib
import probe_fixtures as fx
import run_probes
import suite_kms
from probe_test_fakes import FakeCtx
from probe_test_fakes import admin_sql_starting_with
from probe_test_fakes import write_approved_ledger


def make_context():
    return lib.ProbeContext(lib.ProbeConfig())


# ---------------------------------------------------------------------------
# run_probe and the restore hook
# ---------------------------------------------------------------------------


def test_keyboard_interrupt_keeps_a_partial_result_runs_the_restore_and_reraises():
    ctx = make_context()
    hook_calls = []

    def hook(ctx_arg, result):
        hook_calls.append(result)
        result.step("restore ran")

    ctx.shared["restore_hook"] = hook

    def interrupted(ctx_arg, result):
        result.set_invariant("an invariant")
        result.step("step before the interrupt")
        raise KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        lib.run_probe(ctx, "T-1", interrupted)
    partial = ctx.shared["interrupted_result"]
    assert partial.probe_id == "T-1"
    assert partial.outcome == "ERROR"
    assert "interrupted" in partial.note
    assert partial.finished_at != ""
    assert hook_calls == [partial]
    step_names = []
    for step in partial.steps:
        step_names.append(step["name"])
    assert step_names == ["step before the interrupt", "restore ran"]
    assert partial.problems == []
    assert partial.to_dict()["invariant"] == "an invariant"


def test_interrupt_without_a_restore_hook_still_reraises():
    ctx = make_context()

    def interrupted(ctx_arg, result):
        raise KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        lib.run_probe(ctx, "T-2", interrupted)
    assert ctx.shared["interrupted_result"].outcome == "ERROR"


def test_a_failing_restore_is_reported_as_a_problem_and_the_interrupt_still_propagates():
    ctx = make_context()

    def broken_hook(ctx_arg, result):
        raise RuntimeError("cannot restore")

    ctx.shared["restore_hook"] = broken_hook

    def interrupted(ctx_arg, result):
        raise KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        lib.run_probe(ctx, "T-3", interrupted)
    partial = ctx.shared["interrupted_result"]
    assert partial.problems == ["the restore failed: RuntimeError"]
    assert partial.outcome == "ERROR"


def test_an_interrupt_during_the_restore_is_reported_as_a_problem():
    ctx = make_context()

    def hook(ctx_arg, result):
        raise KeyboardInterrupt()

    ctx.shared["restore_hook"] = hook

    def interrupted(ctx_arg, result):
        raise KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        lib.run_probe(ctx, "T-4", interrupted)
    assert ctx.shared["interrupted_result"].problems == ["the restore was interrupted"]


def test_failed_restore_text_has_no_exception_message_with_secrets():
    ctx = make_context()
    lib.register_secret("super-secret-token-value-123")

    def hook(ctx_arg, result):
        raise RuntimeError("super-secret-token-value-123")

    ctx.shared["restore_hook"] = hook

    def interrupted(ctx_arg, result):
        raise KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        lib.run_probe(ctx, "T-5", interrupted)
    text = json.dumps(ctx.shared["interrupted_result"].to_dict())
    assert "super-secret-token-value-123" not in text


def test_a_normal_exception_does_not_run_the_restore_hook():
    ctx = make_context()
    hook_calls = []

    def hook(ctx_arg, result):
        hook_calls.append(1)

    ctx.shared["restore_hook"] = hook

    def failing(ctx_arg, result):
        raise ValueError("broken probe")

    result = lib.run_probe(ctx, "T-6", failing)
    assert result.outcome == "ERROR"
    assert hook_calls == []
    assert "interrupted_result" not in ctx.shared


# ---------------------------------------------------------------------------
# probe_fixtures.restore_everything with a fake context
# ---------------------------------------------------------------------------


def test_restore_everything_regrants_and_clears_the_flags():
    ctx = FakeCtx()
    result = lib.ProbeResult("T-7")
    fx.restore_everything(ctx, result)
    assert result.problems == []
    assert len(admin_sql_starting_with(ctx, "GRANT USAGE ON SCHEMA probe TO probe_runtime_a")) == 1
    assert len(admin_sql_starting_with(ctx, "GRANT USAGE ON SCHEMA probe TO probe_runtime_b")) == 1
    assert "GRANT UPDATE ON TABLE probe.notes TO probe_runtime_a" in ctx.admin_sql
    assert "UPDATE probe.platform_guard SET locked = false WHERE id = 1" in ctx.admin_sql
    assert "ALTER ROLE probe_definer_owner LOGIN" in ctx.admin_sql
    assert len(admin_sql_starting_with(ctx, "AWS IAM GRANT probe_runtime_a TO")) == 1
    assert len(admin_sql_starting_with(ctx, "AWS IAM GRANT probe_runtime_b TO")) == 1


def test_restore_everything_with_failing_statements_flags_problems_and_withdraws_a_pass():
    ctx = FakeCtx()
    ctx.admin_ok = False
    result = lib.ProbeResult("T-8")
    result.passed("looked fine")
    fx.restore_everything(ctx, result)
    assert "restore of the baseline grants for probe_runtime_a failed" in result.problems
    assert "restore of the IAM mapping of probe_runtime_a failed" in result.problems
    found_step_problem = False
    for problem in result.problems:
        if problem.startswith("restore step failed: "):
            found_step_problem = True
    assert found_step_problem
    result.finish()
    assert result.outcome == "ERROR"
    assert result.note.startswith("PASS withdrawn: ")


def test_restore_everything_accepts_a_role_or_table_that_does_not_exist():
    ctx = FakeCtx()
    ctx.fail_rules = [
        ("REVOKE probe_exec_group", "42704"),
        ("REVOKE probe_rv10_group", "42704"),
        ("GRANT UPDATE ON TABLE probe.notes", "42P01"),
    ]
    result = lib.ProbeResult("T-9")
    fx.restore_everything(ctx, result)
    assert result.problems == []


def test_column_grant_refusal_falls_back_to_a_table_grant_and_is_remembered():
    ctx = FakeCtx()
    ctx.fail_rules = [("GRANT SELECT, UPDATE (guard_version) ON probe.platform_guard", "0A000")]
    result = lib.ProbeResult("T-10")
    failures = fx.apply_runtime_grants(ctx, result, fx.ROLE_A, "restore")
    assert failures == 0
    assert ctx.shared["column_grant_unsupported"] is True
    assert "GRANT SELECT, UPDATE ON probe.platform_guard TO probe_runtime_a" in ctx.admin_sql


def test_failed_baseline_restore_flags_a_problem():
    ctx = FakeCtx()
    ctx.fail_rules = [("GRANT USAGE ON SCHEMA probe TO probe_runtime_a", "XX000")]
    result = lib.ProbeResult("T-11")
    failures = fx.restore_runtime_role(ctx, result, fx.ROLE_A)
    assert failures == 1
    assert result.problems == ["restore of the baseline grants for probe_runtime_a failed"]


# ---------------------------------------------------------------------------
# main(): the partial result is written
# ---------------------------------------------------------------------------


def run_interrupted_main(monkeypatch, tmp_path, hook):
    results_root = os.path.realpath(os.path.join(str(tmp_path), "results"))
    run_dir = os.path.join(results_root, "run1")
    monkeypatch.setattr(run_probes, "RESULTS_ROOT", results_root)
    cert = os.path.join(str(tmp_path), "root.pem")
    with open(cert, "w", encoding="utf-8") as handle:
        handle.write("not a certificate")
    ran_after = []

    def interrupted_probe(ctx, result):
        result.set_invariant("invariant of the interrupted probe, long enough to read")
        result.step("a step before the interrupt")
        raise KeyboardInterrupt()

    def later_probe(ctx, result):
        ran_after.append(1)
        result.recorded("must not run")

    def fake_run_aws(arguments, extra_env=None, label="aws"):
        return '{"Account": "123456789012"}'

    def fake_marker_present(ctx):
        return True

    write_approved_ledger("abc", "P2")
    monkeypatch.setitem(run_probes.SUITE_PROBES, "catalog", (("CT-01", interrupted_probe), ("CT-02", later_probe)))
    monkeypatch.setattr(fx, "restore_everything", hook)
    monkeypatch.setattr(lib, "run_aws", fake_run_aws)
    monkeypatch.setattr(lib, "marker_present", fake_marker_present)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_probes.py", "--profile", "p", "--region", "eu-north-1",
            "--confirm-cluster-id", "abc",
            "--endpoint", "abc.dsql.eu-north-1.on.aws", "--root-cert", cert,
            "--confirm-account", "123456789012", "--i-have-approval", "--phase", "P2", "--suite", "catalog",
            "--results-dir", run_dir,
        ],
    )
    with pytest.raises(SystemExit) as excinfo:
        run_probes.main()
    names = os.listdir(run_dir)
    assert len(names) == 1
    with open(os.path.join(run_dir, names[0]), "r", encoding="utf-8") as handle:
        document = json.load(handle)
    return excinfo.value.code, document, ran_after


def test_main_writes_the_partial_result_runs_the_restore_and_exits_130(monkeypatch, tmp_path, capsys):
    hook_calls = []

    def hook(ctx, result):
        hook_calls.append(result.probe_id)

    code, document, ran_after = run_interrupted_main(monkeypatch, tmp_path, hook)
    out = capsys.readouterr().out
    assert code == 130
    assert "interrupted" in out
    assert hook_calls == ["CT-01"]
    assert ran_after == []
    assert len(document["probes"]) == 1
    entry = document["probes"][0]
    assert entry["probe_id"] == "CT-01"
    assert entry["suite"] == "interrupted"
    assert entry["outcome"] == "ERROR"
    assert entry["steps"][0]["name"] == "a step before the interrupt"
    assert entry["problems"] == []


def test_main_reports_a_failed_restore_in_the_partial_result(monkeypatch, tmp_path, capsys):
    def hook(ctx, result):
        raise RuntimeError("restore exploded")

    code, document, ran_after = run_interrupted_main(monkeypatch, tmp_path, hook)
    capsys.readouterr()
    assert code == 130
    entry = document["probes"][0]
    assert entry["problems"] == ["the restore failed: RuntimeError"]
    assert entry["outcome"] == "ERROR"


# ---------------------------------------------------------------------------
# Deadlines
# ---------------------------------------------------------------------------


def test_run_with_deadline_returns_the_value_of_a_fast_function():
    def quick():
        return 42

    done, value = lib.run_with_deadline(quick, 5)
    assert done is True
    assert value == 42


def test_run_with_deadline_gives_up_on_a_hanging_function():
    release = threading.Event()

    def hanging():
        release.wait(10)
        return "late"

    done, value = lib.run_with_deadline(hanging, 0.05)
    release.set()
    assert done is False
    assert value is None


def test_kms_guard_turns_a_hang_into_a_failed_outcome(monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(suite_kms, "STATEMENT_DEADLINE_SECONDS", 0.05)

    def hanging():
        release.wait(10)
        return lib.StatementOutcome()

    outcome = suite_kms.guarded(hanging)
    release.set()
    assert outcome.ok is False
    assert outcome.sqlstate == "HUNG"
    assert outcome.kind() == "other"


def test_kms_guard_passes_a_real_outcome_through():
    def quick():
        outcome = lib.StatementOutcome()
        outcome.ok = True
        return outcome

    assert suite_kms.guarded(quick).ok is True
