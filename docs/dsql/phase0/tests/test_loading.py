"""Loading tests: every module imports, every probe is registered completely, `all` is safe."""

import ast
import importlib
import inspect
import os
import sys

import pytest

import run_probes

MODULE_NAMES = (
    "dsql_probe_lib",
    "probe_fixtures",
    "suite_setup",
    "suite_revocation",
    "suite_definer",
    "suite_privileges",
    "suite_catalog",
    "suite_digest",
    "suite_occ",
    "suite_transport",
    "suite_timeouts",
    "suite_ddl",
    "suite_limits",
    "suite_kms",
    "run_probes",
)

EXPECTED_IDS = {
    "setup": ("SETUP",),
    "revocation": ("RV-01", "RV-01M", "RV-02", "RV-03", "RV-04", "RV-05", "RV-06", "RV-07", "RV-08", "RV-09", "RV-10", "RV-12"),
    "kms": ("RV-11",),
    "limits": ("LM-01",),
    "timeouts": ("TO-01", "TO-02"),
    "transport": ("TT-01", "TLS-01"),
    "ddl": ("MG-01", "MG-02"),
    "teardown": ("TEARDOWN",),
}


def test_every_module_imports():
    for name in MODULE_NAMES:
        module = importlib.import_module(name)
        assert module is not None, name


def test_suite_tables_are_complete():
    assert set(run_probes.SUITE_PROBES.keys()) == set(run_probes.SUITE_ORDER)
    assert len(run_probes.SUITE_ORDER) == len(set(run_probes.SUITE_ORDER))
    assert run_probes.SUITE_ORDER[0] == "setup"


def test_every_registered_probe_has_id_and_callable():
    seen = []
    for suite_name in run_probes.SUITE_ORDER:
        probes = run_probes.SUITE_PROBES[suite_name]
        assert len(probes) > 0, suite_name
        for entry in probes:
            assert len(entry) == 2, suite_name
            probe_id = entry[0]
            function = entry[1]
            assert isinstance(probe_id, str), suite_name
            assert probe_id.strip() == probe_id
            assert len(probe_id) > 0
            assert " " not in probe_id
            assert callable(function), probe_id
            assert probe_id not in seen, "duplicate probe id " + probe_id
            seen.append(probe_id)


def test_expected_probe_ids_are_registered():
    for suite_name in EXPECTED_IDS:
        found = []
        for entry in run_probes.SUITE_PROBES[suite_name]:
            found.append(entry[0])
        for probe_id in EXPECTED_IDS[suite_name]:
            assert probe_id in found, suite_name + ": " + probe_id


def find_function_node(path, function_name):
    with open(path, "r", encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == function_name:
            return node
    return None


def invariant_text(function_node):
    """Return the text given to result.set_invariant(...) at the top level of the function."""
    for statement in function_node.body:
        if not isinstance(statement, ast.Expr):
            continue
        call = statement.value
        if not isinstance(call, ast.Call):
            continue
        if not isinstance(call.func, ast.Attribute):
            continue
        if call.func.attr != "set_invariant":
            continue
        if len(call.args) != 1:
            continue
        argument = call.args[0]
        if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
            return argument.value
    return ""


def test_every_probe_declares_an_invariant_text():
    for suite_name in run_probes.SUITE_ORDER:
        for entry in run_probes.SUITE_PROBES[suite_name]:
            probe_id = entry[0]
            function = entry[1]
            path = inspect.getsourcefile(function)
            node = find_function_node(path, function.__name__)
            assert node is not None, probe_id
            text = invariant_text(node)
            assert len(text) > 40, probe_id + " has no invariant text"


def test_all_excludes_kms_and_teardown():
    names = run_probes.selected_suites("all")
    assert "kms" not in names
    assert "teardown" not in names
    assert run_probes.ALL_EXCLUDES == ("kms", "teardown")
    expected = []
    for name in run_probes.SUITE_ORDER:
        if name != "kms" and name != "teardown":
            expected.append(name)
    assert names == expected
    assert names[0] == "setup"
    assert run_probes.selected_suites("kms") == ["kms"]
    assert run_probes.selected_suites("teardown") == ["teardown"]


def test_parser_accepts_all_and_refuses_unknown_suite():
    parser = run_probes.build_parser()
    base = [
        "--profile", "p", "--region", "eu-north-1", "--endpoint", "x.dsql.eu-north-1.on.aws",
        "--root-cert", "/x", "--confirm-account", "123456789012",
    ]
    args = parser.parse_args(base + ["--suite", "all"])
    assert args.suite == "all"
    assert args.i_have_approval is False
    assert args.allow_cluster_outage is False
    assert args.allow_cluster_wide_ddl is False
    with pytest.raises(SystemExit) as excinfo:
        parser.parse_args(base + ["--suite", "everything"])
    assert excinfo.value.code == 2


def test_suite_all_run_never_reaches_kms_or_teardown(monkeypatch, tmp_path, capsys):
    """Run main() with dummy probes in every suite and record which suites were started."""
    import dsql_probe_lib as lib
    import probe_fixtures

    started = []

    def make_dummy(suite_name):
        def dummy_probe(ctx, result):
            started.append(suite_name)
            result.set_invariant("dummy invariant of the loading test, nothing is checked here")
            result.recorded("dummy")

        return dummy_probe

    for suite_name in run_probes.SUITE_ORDER:
        dummy_entry = ((suite_name.upper() + "-DUMMY", make_dummy(suite_name)),)
        monkeypatch.setitem(run_probes.SUITE_PROBES, suite_name, dummy_entry)

    results_root = os.path.realpath(os.path.join(str(tmp_path), "results"))
    monkeypatch.setattr(run_probes, "RESULTS_ROOT", results_root)
    cert = os.path.join(str(tmp_path), "root.pem")
    with open(cert, "w", encoding="utf-8") as handle:
        handle.write("not a real certificate")

    def fake_run_aws(arguments, extra_env=None, label="aws"):
        return '{"Account": "123456789012"}'

    def fake_marker_present(ctx):
        return True

    def fake_restore(ctx, result):
        return None

    monkeypatch.setattr(lib, "run_aws", fake_run_aws)
    monkeypatch.setattr(lib, "marker_present", fake_marker_present)
    monkeypatch.setattr(probe_fixtures, "restore_everything", fake_restore)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_probes.py", "--profile", "p", "--region", "eu-north-1",
            "--confirm-cluster-id", "abc",
            "--endpoint", "abc.dsql.eu-north-1.on.aws", "--root-cert", cert,
            "--confirm-account", "123456789012", "--i-have-approval", "--suite", "all",
            "--results-dir", os.path.join(results_root, "run1"),
        ],
    )
    with pytest.raises(SystemExit) as excinfo:
        run_probes.main()
    assert excinfo.value.code == 0
    assert "kms" not in started
    assert "teardown" not in started
    assert started == run_probes.selected_suites("all")
    capsys.readouterr()
