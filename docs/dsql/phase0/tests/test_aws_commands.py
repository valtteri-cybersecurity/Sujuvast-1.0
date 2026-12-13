"""AWS CLI command construction: lists only, no shell, four read-only subcommands, secrets only in the child env."""

import ast
import json
import os
import subprocess

import pytest

import dsql_probe_lib as lib
from probe_test_fakes import ACCOUNT
from probe_test_fakes import ARN_A
from probe_test_fakes import ENDPOINT
from probe_test_fakes import FAKE_ACCESS_KEY
from probe_test_fakes import FAKE_SECRET_KEY
from probe_test_fakes import FAKE_SESSION_TOKEN
from probe_test_fakes import FAKE_TOKEN
from probe_test_fakes import PROFILE
from probe_test_fakes import REGION
from probe_test_fakes import make_config

PHASE0_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

ALLOWED_SUBCOMMANDS = (
    ("sts", "get-caller-identity"),
    ("sts", "assume-role"),
    ("dsql", "generate-db-connect-auth-token"),
    ("dsql", "generate-db-connect-admin-auth-token"),
)
MUTATING_WORDS = ("create-", "delete-", "disable-", "enable-", "put-", "attach-", "schedule-")


class FakeCompleted:
    def __init__(self, stdout):
        self.stdout = stdout
        self.stderr = ""
        self.returncode = 0


class FakeSubprocess:
    """Recording replacement of subprocess.run that answers like the AWS CLI."""

    def __init__(self):
        self.calls = []

    def run(self, command, **kwargs):
        self.calls.append((command, kwargs))
        service = command[1]
        action = command[2]
        if service == "sts" and action == "get-caller-identity":
            return FakeCompleted(json.dumps({"Account": ACCOUNT, "Arn": "arn:aws:iam::" + ACCOUNT + ":user/t"}) + "\n")
        if service == "sts" and action == "assume-role":
            credentials = {
                "Credentials": {
                    "AccessKeyId": FAKE_ACCESS_KEY,
                    "SecretAccessKey": FAKE_SECRET_KEY,
                    "SessionToken": FAKE_SESSION_TOKEN,
                }
            }
            return FakeCompleted(json.dumps(credentials) + "\n")
        if service == "dsql":
            return FakeCompleted(FAKE_TOKEN + "\n")
        raise AssertionError("unexpected AWS subcommand: " + service + " " + action)


@pytest.fixture
def fake_subprocess(monkeypatch):
    fake = FakeSubprocess()
    monkeypatch.setattr(subprocess, "run", fake.run)
    return fake


def value_after(command, option):
    index = command.index(option)
    return command[index + 1]


def check_common_rules(call):
    command = call[0]
    kwargs = call[1]
    assert isinstance(command, list), "the command must be a list, never a string"
    for part in command:
        assert isinstance(part, str)
    assert command[0] == "aws"
    assert kwargs.get("shell", False) is False
    assert kwargs.get("check") is True
    assert kwargs.get("capture_output") is True
    assert kwargs.get("text") is True
    assert isinstance(kwargs.get("env"), dict)
    assert "AWS_PROFILE" not in kwargs["env"]
    assert "AWS_DEFAULT_PROFILE" not in kwargs["env"]
    assert (command[1], command[2]) in ALLOWED_SUBCOMMANDS


# ---------------------------------------------------------------------------
# Runtime recording of the commands
# ---------------------------------------------------------------------------


def test_caller_identity_command(fake_subprocess):
    account = lib.get_caller_account(PROFILE)
    assert account == ACCOUNT
    assert len(fake_subprocess.calls) == 1
    call = fake_subprocess.calls[0]
    check_common_rules(call)
    command = call[0]
    assert command[1:3] == ["sts", "get-caller-identity"]
    assert value_after(command, "--profile") == PROFILE
    assert value_after(command, "--output") == "json"


def test_assume_role_command_is_a_list_with_profile_region_and_arn(fake_subprocess):
    environment = lib.assume_role_environment(PROFILE, REGION, ARN_A)
    call = fake_subprocess.calls[0]
    check_common_rules(call)
    command = call[0]
    assert command[1:3] == ["sts", "assume-role"]
    assert value_after(command, "--profile") == PROFILE
    assert value_after(command, "--region") == REGION
    assert value_after(command, "--role-arn") == ARN_A
    assert value_after(command, "--duration-seconds") == str(lib.ASSUME_ROLE_SECONDS)
    assert environment["AWS_ACCESS_KEY_ID"] == FAKE_ACCESS_KEY
    assert environment["AWS_SECRET_ACCESS_KEY"] == FAKE_SECRET_KEY
    assert environment["AWS_SESSION_TOKEN"] == FAKE_SESSION_TOKEN
    assert environment["AWS_REGION"] == REGION
    # The returned credentials are secrets from now on.
    assert FAKE_SECRET_KEY not in lib.scrub_text("x " + FAKE_SECRET_KEY)
    assert FAKE_SESSION_TOKEN not in lib.scrub_text("x " + FAKE_SESSION_TOKEN)


def test_admin_token_command_uses_the_profile(fake_subprocess):
    token = lib.generate_token(PROFILE, REGION, ENDPOINT, None)
    assert token == FAKE_TOKEN
    call = fake_subprocess.calls[0]
    check_common_rules(call)
    command = call[0]
    assert command[1:3] == ["dsql", "generate-db-connect-admin-auth-token"]
    assert value_after(command, "--hostname") == ENDPOINT
    assert value_after(command, "--region") == REGION
    assert value_after(command, "--expires-in") == str(lib.ADMIN_TOKEN_EXPIRES_SECONDS)
    assert value_after(command, "--profile") == PROFILE


def test_admin_token_lives_at_most_five_minutes_and_is_cached_for_less():
    """Agent C, CloudShell condition: admin tokens live 300 s at most."""
    assert lib.ADMIN_TOKEN_EXPIRES_SECONDS <= 300
    assert lib.ADMIN_TOKEN_CACHE_SECONDS < lib.ADMIN_TOKEN_EXPIRES_SECONDS


def test_cloudshell_commands_use_the_console_identity_without_a_profile(fake_subprocess):
    """An empty profile means CloudShell: no --profile anywhere, the rest is unchanged."""
    assert lib.get_caller_account("") == ACCOUNT
    environment = lib.assume_role_environment("", REGION, ARN_A)
    assert environment["AWS_SESSION_TOKEN"] == FAKE_SESSION_TOKEN
    lib.generate_token("", REGION, ENDPOINT, None)
    assert len(fake_subprocess.calls) == 3
    subcommands = []
    for call in fake_subprocess.calls:
        check_common_rules(call)
        assert "--profile" not in call[0]
        subcommands.append((call[0][1], call[0][2]))
    assert subcommands == [
        ("sts", "get-caller-identity"),
        ("sts", "assume-role"),
        ("dsql", "generate-db-connect-admin-auth-token"),
    ]
    assert value_after(fake_subprocess.calls[1][0], "--role-arn") == ARN_A
    assert value_after(fake_subprocess.calls[2][0], "--expires-in") == "300"


def test_role_token_command_gets_the_credentials_only_through_the_child_environment(fake_subprocess):
    role_environment = {
        "AWS_ACCESS_KEY_ID": FAKE_ACCESS_KEY,
        "AWS_SECRET_ACCESS_KEY": FAKE_SECRET_KEY,
        "AWS_SESSION_TOKEN": FAKE_SESSION_TOKEN,
        "AWS_REGION": REGION,
    }
    token = lib.generate_token(PROFILE, REGION, ENDPOINT, role_environment)
    assert token == FAKE_TOKEN
    call = fake_subprocess.calls[0]
    check_common_rules(call)
    command = call[0]
    assert command[1:3] == ["dsql", "generate-db-connect-auth-token"]
    assert value_after(command, "--hostname") == ENDPOINT
    assert value_after(command, "--region") == REGION
    assert value_after(command, "--expires-in") == "900"
    assert "--profile" not in command, "the role token must not fall back to the operator profile"
    for secret in (FAKE_ACCESS_KEY, FAKE_SECRET_KEY, FAKE_SESSION_TOKEN):
        for part in command:
            assert secret not in part
    child_env = call[1]["env"]
    assert child_env["AWS_ACCESS_KEY_ID"] == FAKE_ACCESS_KEY
    assert child_env["AWS_SECRET_ACCESS_KEY"] == FAKE_SECRET_KEY
    assert child_env["AWS_SESSION_TOKEN"] == FAKE_SESSION_TOKEN
    # The parent process environment is untouched.
    assert "AWS_ACCESS_KEY_ID" not in os.environ
    assert "AWS_SECRET_ACCESS_KEY" not in os.environ
    assert "AWS_SESSION_TOKEN" not in os.environ


def test_the_token_is_registered_as_a_secret(fake_subprocess):
    lib.generate_token(PROFILE, REGION, ENDPOINT, None)
    assert FAKE_TOKEN not in lib.scrub_text("leak " + FAKE_TOKEN)


def test_profile_variables_are_removed_from_the_child_environment(monkeypatch, fake_subprocess):
    monkeypatch.setenv("AWS_PROFILE", "operator-profile")
    monkeypatch.setenv("AWS_DEFAULT_PROFILE", "operator-default")
    lib.get_caller_account(PROFILE)
    child_env = fake_subprocess.calls[0][1]["env"]
    assert "AWS_PROFILE" not in child_env
    assert "AWS_DEFAULT_PROFILE" not in child_env
    assert os.environ["AWS_PROFILE"] == "operator-profile"


def test_context_makes_exactly_the_expected_calls_and_caches_tokens(fake_subprocess):
    config = make_config()
    ctx = lib.ProbeContext(config)
    first = ctx.get_token("probe_runtime_a")
    second = ctx.get_token("probe_runtime_a")
    assert first == FAKE_TOKEN
    assert second == FAKE_TOKEN
    assert len(fake_subprocess.calls) == 2
    ctx.get_token(None)
    assert len(fake_subprocess.calls) == 3
    subcommands = []
    for call in fake_subprocess.calls:
        check_common_rules(call)
        subcommands.append((call[0][1], call[0][2]))
    assert subcommands == [
        ("sts", "assume-role"),
        ("dsql", "generate-db-connect-auth-token"),
        ("dsql", "generate-db-connect-admin-auth-token"),
    ]
    # mint_token never uses the token cache but reuses the assumed credentials.
    token, minted_at = ctx.mint_token("probe_runtime_a")
    assert token == FAKE_TOKEN
    assert len(fake_subprocess.calls) == 4
    assert fake_subprocess.calls[3][0][2] == "generate-db-connect-auth-token"


def test_run_aws_failure_text_has_no_secret_and_no_traceback_text(monkeypatch):
    lib.register_secret(FAKE_TOKEN)

    def failing_run(command, **kwargs):
        raise subprocess.CalledProcessError(255, command, output="", stderr="denied for " + FAKE_TOKEN + "\nsecond line")

    monkeypatch.setattr(subprocess, "run", failing_run)
    with pytest.raises(lib.ProbeToolError) as excinfo:
        lib.run_aws(["sts", "get-caller-identity"], label="sts get-caller-identity")
    text = str(excinfo.value)
    assert FAKE_TOKEN not in text
    assert "exit code 255" in text
    assert "second line" not in text


def test_run_aws_reports_a_missing_cli(monkeypatch):
    def missing(command, **kwargs):
        raise FileNotFoundError("aws")

    monkeypatch.setattr(subprocess, "run", missing)
    with pytest.raises(lib.ProbeToolError) as excinfo:
        lib.run_aws(["sts", "get-caller-identity"])
    assert "was not found" in str(excinfo.value)


def test_malformed_cli_answers_become_tool_errors(monkeypatch):
    class Garbage:
        def __init__(self, text):
            self.stdout = text

    def make_run(text):
        def fake_run(command, **kwargs):
            return Garbage(text)

        return fake_run

    monkeypatch.setattr(subprocess, "run", make_run("not json"))
    with pytest.raises(lib.ProbeToolError):
        lib.get_caller_account(PROFILE)
    monkeypatch.setattr(subprocess, "run", make_run("{}"))
    with pytest.raises(lib.ProbeToolError):
        lib.assume_role_environment(PROFILE, REGION, ARN_A)
    monkeypatch.setattr(subprocess, "run", make_run(""))
    with pytest.raises(lib.ProbeToolError):
        lib.generate_token(PROFILE, REGION, ENDPOINT, None)


# ---------------------------------------------------------------------------
# Static scan of the source files with ast
# ---------------------------------------------------------------------------


def suite_source_files():
    names = []
    for name in sorted(os.listdir(PHASE0_DIR)):
        if name.endswith(".py"):
            names.append(name)
    return names


def parse_source(name):
    path = os.path.join(PHASE0_DIR, name)
    with open(path, "r", encoding="utf-8") as handle:
        return ast.parse(handle.read(), filename=name)


def test_the_source_files_are_found():
    names = suite_source_files()
    assert "dsql_probe_lib.py" in names
    assert "run_probes.py" in names
    assert "suite_kms.py" in names
    assert len(names) >= 14


def test_only_the_library_imports_subprocess():
    for name in suite_source_files():
        tree = parse_source(name)
        importers = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] in ("subprocess", "pty", "shlex"):
                        importers.append(alias.name)
            if isinstance(node, ast.ImportFrom):
                if node.module is not None and node.module.split(".")[0] in ("subprocess", "pty"):
                    importers.append(node.module)
        if name == "dsql_probe_lib.py":
            assert importers == ["subprocess"]
        else:
            assert importers == [], name


def test_exactly_one_subprocess_call_exists_and_it_is_run_aws():
    found = []
    for name in suite_source_files():
        tree = parse_source(name)
        for function in ast.walk(tree):
            if not isinstance(function, ast.FunctionDef):
                continue
            for node in ast.walk(function):
                if not isinstance(node, ast.Call):
                    continue
                target = node.func
                if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
                    if target.value.id == "subprocess":
                        found.append((name, function.name, target.attr))
    unique = []
    for entry in found:
        if entry not in unique:
            unique.append(entry)
    assert unique == [("dsql_probe_lib.py", "run_aws", "run")]


def test_no_shell_execution_helpers_anywhere():
    forbidden_attributes = ("system", "popen", "execv", "execvp", "execl", "execlp", "spawnl", "spawnv", "Popen", "check_output", "check_call")
    for name in suite_source_files():
        tree = parse_source(name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Attribute) and node.func.attr in forbidden_attributes:
                    pytest.fail(name + ": call of " + node.func.attr)
                if isinstance(node.func, ast.Name) and node.func.id in ("eval", "exec", "__import__", "compile", "system"):
                    pytest.fail(name + ": call of " + node.func.id)
                for keyword in node.keywords:
                    if keyword.arg == "shell":
                        pytest.fail(name + ": a shell= argument")


def test_run_aws_is_only_called_inside_the_library():
    for name in suite_source_files():
        if name == "dsql_probe_lib.py":
            continue
        tree = parse_source(name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id == "run_aws":
                pytest.fail(name + " uses run_aws directly")
            if isinstance(node, ast.Attribute) and node.attr == "run_aws":
                pytest.fail(name + " uses run_aws directly")


def test_aws_argument_lists_use_only_the_four_read_only_subcommands():
    tree = parse_source("dsql_probe_lib.py")
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.List):
            continue
        if len(node.elts) < 2:
            continue
        first = node.elts[0]
        second = node.elts[1]
        if not (isinstance(first, ast.Constant) and isinstance(second, ast.Constant)):
            continue
        if first.value in ("sts", "dsql", "kms", "iam", "ec2", "s3", "rds", "secretsmanager"):
            pair = (first.value, second.value)
            if pair not in found:
                found.append(pair)
    assert sorted(found) == sorted(ALLOWED_SUBCOMMANDS)


def test_no_mutating_aws_subcommand_text_exists():
    for name in suite_source_files():
        if name == "suite_kms.py":
            continue
        tree = parse_source(name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                lowered = node.value.lower()
                for word in MUTATING_WORDS:
                    if word in lowered:
                        pytest.fail(name + ": text with " + word + " at line " + str(node.lineno))


def test_aws_command_texts_exist_only_in_the_kms_suite_and_are_never_executed():
    kms_commands = []
    for name in suite_source_files():
        tree = parse_source(name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if node.value.strip().startswith("aws "):
                    kms_commands.append((name, node.value.strip()))
    names = []
    for entry in kms_commands:
        names.append(entry[0])
    assert set(names) == {"suite_kms.py"}
    texts = []
    for entry in kms_commands:
        texts.append(entry[1])
    assert sorted(texts) == ["aws kms disable-key --profile", "aws kms enable-key --profile"]
    kms_tree = parse_source("suite_kms.py")
    for node in ast.walk(kms_tree):
        if isinstance(node, ast.Attribute) and node.attr in ("run_aws", "get_caller_account", "assume_role_environment", "generate_token"):
            pytest.fail("suite_kms.py calls " + node.attr)
