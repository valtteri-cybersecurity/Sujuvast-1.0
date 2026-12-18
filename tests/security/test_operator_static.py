"""Static rules of the operator interface (SEC-V1-04, P3).

No database and no network. The operator command line must not be able to
reset, revoke, remove or replace a factor of an account, and it must not be
reachable from the API. These tests read the source and the grants; they do not
run a command.
"""

import ast
import dataclasses
from pathlib import Path

from carelog.api.security_runtime import SecurityRuntime
from carelog.database import postgres_permissions
from carelog.security import operator_cli as cli

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PACKAGE_ROOT = PROJECT_ROOT / "carelog"

OPERATOR_MODULES = (
    "carelog/security/operator_commands.py",
    "carelog/security/operator_cli.py",
)

EXPECTED_COMMANDS = (
    "bootstrap-platform-user",
    "invite-platform-user",
    "resend-platform-invitation",
    "status-platform-invitation",
    "grant-platform-permission",
    "revoke-platform-permission",
    "deactivate-account",
    "reactivate-account",
    "revoke-invitation",
    "provision-recovery-digest-key",
    "provision-alias-lookup-key",
    "grant-alias-profile",
    "revoke-alias-profile",
    "quarantine-lifecycle-after-restore",
)

# A word of an identifier or of a text that would mean touching a factor.
FACTOR_WORDS = ("authenticator", "factor", "mfa_enrollment", "password_credential")

# Repositories that write or remove a factor. The operator code never imports
# them.
FACTOR_REPOSITORIES = (
    "insert_mfa_authenticator",
    "insert_mfa_authenticator_revocation",
    "insert_password_credential",
    "update_password_credential",
    "delete_password_credential",
    "insert_recovery_set",
    "insert_recovery_code",
    "revoke_older_recovery_sets",
)


def parse_module(relative_path):
    path = PROJECT_ROOT / relative_path
    return ast.parse(path.read_text(encoding="utf-8"), filename=relative_path)


def collect_docstring_ids(tree):
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if len(node.body) > 0 and isinstance(node.body[0], ast.Expr):
                value = node.body[0].value
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    ids.add(id(value))
    return ids


def code_words(tree):
    # Every identifier, attribute, imported name and text of the code, without
    # the docstrings.
    docstrings = collect_docstring_ids(tree)
    words = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            words.append(node.id)
        if isinstance(node, ast.Attribute):
            words.append(node.attr)
        if isinstance(node, ast.alias):
            words.append(node.name)
        if isinstance(node, ast.ImportFrom) and node.module is not None:
            words.append(node.module)
        if isinstance(node, ast.FunctionDef):
            words.append(node.name)
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in docstrings:
                words.append(node.value)
    return words


def test_the_command_line_has_exactly_the_designed_commands():
    assert cli.COMMANDS == EXPECTED_COMMANDS


def test_no_command_can_touch_a_factor():
    for command in cli.COMMANDS:
        for word in ("reset", "factor", "authenticator", "mfa", "password"):
            assert word not in command


def test_the_operator_code_names_no_factor_and_no_factor_repository():
    violations = []
    for relative in OPERATOR_MODULES:
        for word in code_words(parse_module(relative)):
            lowered = word.lower()
            for forbidden in FACTOR_WORDS:
                if forbidden in lowered:
                    violations.append((relative, word))
            for repository in FACTOR_REPOSITORIES:
                if repository in lowered:
                    violations.append((relative, word))

    assert violations == []


def test_the_operator_capability_cannot_write_a_factor():
    privileges = postgres_permissions.RUNTIME_CAPABILITIES["operator"]

    assert "mfa_authenticators" not in privileges
    assert "mfa_authenticator_activations" in privileges
    for table in ("mfa_authenticator_revocations", "mfa_authenticator_activations"):
        assert set(privileges[table]) == {"SELECT"}
    # A credential can be read for its id and format only.
    assert set(privileges["password_credentials"]) == {"SELECT"}
    assert "verifier" not in privileges["password_credentials"]["SELECT"]


def test_the_operator_capability_cannot_invite_a_member():
    columns = postgres_permissions.RUNTIME_CAPABILITIES["operator"]["invitations"]["INSERT"]

    assert "organization_id" not in columns
    assert "role" not in columns
    assert "invited_by_user_id" not in columns


def test_no_api_module_reaches_the_operator_code():
    violations = []
    for path in sorted((PACKAGE_ROOT / "api").rglob("*.py")):
        relative = path.relative_to(PROJECT_ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
        for word in code_words(tree):
            if "operator_cli" in word or "operator_commands" in word:
                violations.append((relative, word))

    assert violations == []


def test_the_operator_code_does_not_import_the_api():
    violations = []
    for relative in OPERATOR_MODULES:
        for word in code_words(parse_module(relative)):
            if word.startswith("carelog.api") or word == "fastapi":
                violations.append((relative, word))

    assert violations == []


def test_the_security_runtime_has_no_operator_connection():
    names = []
    for field in dataclasses.fields(SecurityRuntime):
        names.append(field.name)

    for name in names:
        assert "operator" not in name


def test_the_operator_command_line_lives_in_the_security_package():
    # No module outside carelog/security has to import a security name to run
    # it, and the old package is gone.
    assert not (PACKAGE_ROOT / "operator").exists()
    assert (PACKAGE_ROOT / "security" / "operator_cli.py").is_file()


def test_the_operator_commands_print_no_token_and_no_link():
    # The command line writes only the fixed result line. It has no print and
    # no write of anything but that line.
    tree = parse_module("carelog/security/operator_cli.py")
    printed = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id == "print":
                printed.append(node.lineno)

    assert printed == []
