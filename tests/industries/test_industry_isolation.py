"""Separation and security tests of the industry engine (INDUSTRY-01).

They check that carelog.industries depends only on the standard library and
its own modules, holds no mutable module state, does no I/O, expresses no
roles, permissions or customer profile operations, stays aligned with the
stored industry values, and never changes what the customer profile policies
allow. The tests do not use the database or the network.
"""

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

from carelog.database.postgres_migrations.v022_organizations import INDUSTRIES
from carelog.industries.errors import IndustryDenialReason
from carelog.industries.errors import IndustryDeniedError
from carelog.industries.industry_types import IndustryCapability
from carelog.industries.industry_types import IndustryDefaultKey
from carelog.industries.industry_types import IndustryId
from carelog.industries.industry_types import IndustryTerm
from carelog.industries.industry_types import parse_industry_id
from carelog.industries.standard import build_standard_registry
from carelog.profiles.definitions import MAXIMUM_OPERATIONS
from carelog.profiles.errors import ProfileDeniedError
from carelog.profiles.policies import DEVELOPMENT_DEPLOYMENT_POLICY
from carelog.profiles.policies import PRODUCTION_V1_DEPLOYMENT_POLICY
from carelog.profiles.policies import DeploymentProfilePolicy
from carelog.profiles.policies import OrganizationProfilePolicy
from carelog.profiles.profile_types import CustomerOperation
from carelog.profiles.profile_types import ProfileType
from carelog.profiles.profile_types import parse_profile_type
from carelog.services.authorization import ALLOWED_ROLES

PROJECT_ROOT = Path(__file__).resolve().parents[2]
INDUSTRIES_DIRECTORY = PROJECT_ROOT / "carelog" / "industries"
PROFILES_DIRECTORY = PROJECT_ROOT / "carelog" / "profiles"
TESTS_DIRECTORY = PROJECT_ROOT / "tests" / "industries"

ALLOWED_STANDARD_IMPORTS = (
    "collections.abc",
    "dataclasses",
    "enum",
    "functools",
    "types",
    "typing",
)
# Names whose use would mean I/O, environment reads or dynamic code.
FORBIDDEN_NAMES = (
    "open",
    "eval",
    "exec",
    "compile",
    "__import__",
    "input",
    "print",
    "breakpoint",
    "globals",
    "environ",
    "getenv",
    "putenv",
)
# Identifier fragments that belong to authorization or the profile engine.
FORBIDDEN_IDENTIFIER_PARTS = (
    "role",
    "permission",
    "authoriz",
    "entitle",
    "grant",
    "admin",
    "profile",
    "operation",
    "route_text",
    "policy",
)
# Python constructs that the project rules forbid.
FORBIDDEN_NODE_TYPES = (
    ast.Lambda,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
    ast.IfExp,
    ast.NamedExpr,
    ast.Global,
    ast.Nonlocal,
)
MUTABLE_CONSTRUCTORS = ("list", "dict", "set", "bytearray")


def python_files(directory: Path) -> list[Path]:
    files = []
    for path in sorted(directory.iterdir()):
        if path.suffix == ".py":
            files.append(path)
    return files


def parse_file(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def imported_modules(tree: ast.Module) -> list[str]:
    modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.append(alias.name)
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0
            modules.append(node.module)
    return modules


def docstring_nodes(tree: ast.Module) -> list[ast.AST]:
    # A docstring is a string expression statement. Other string constants
    # are values that the code uses.
    nodes = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr):
            if isinstance(node.value, ast.Constant):
                if type(node.value.value) is str:
                    nodes.append(node.value)
    return nodes


def string_values(tree: ast.Module) -> list[str]:
    docstrings = docstring_nodes(tree)
    values = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and type(node.value) is str:
            is_docstring = False
            for docstring in docstrings:
                if docstring is node:
                    is_docstring = True
            if not is_docstring:
                values.append(node.value)
    return values


def identifiers(tree: ast.Module) -> list[str]:
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.append(node.id)
        if isinstance(node, ast.Attribute):
            names.append(node.attr)
        if isinstance(node, ast.arg):
            names.append(node.arg)
        if isinstance(node, ast.FunctionDef):
            names.append(node.name)
        if isinstance(node, ast.ClassDef):
            names.append(node.name)
        if isinstance(node, ast.keyword) and node.arg is not None:
            names.append(node.arg)
    return names


def enum_values(enum_type: type) -> list[str]:
    values = []
    for member in enum_type:
        values.append(member.value)
    return values


def engine_values() -> list[str]:
    values = []
    enums = [IndustryId, IndustryTerm, IndustryCapability, IndustryDefaultKey]
    for enum_type in enums:
        for value in enum_values(enum_type):
            values.append(value)
    return values


# Static checks of the source


def test_the_package_has_the_expected_modules() -> None:
    names = []
    for path in python_files(INDUSTRIES_DIRECTORY):
        names.append(path.name)
    assert names == [
        "__init__.py",
        "definitions.py",
        "errors.py",
        "immutability.py",
        "industry_types.py",
        "registry.py",
        "standard.py",
    ]


def test_the_package_imports_only_the_standard_library_and_itself() -> None:
    for path in python_files(INDUSTRIES_DIRECTORY):
        for module in imported_modules(parse_file(path)):
            if module.startswith("carelog"):
                assert module.startswith("carelog.industries."), path.name
            else:
                assert module in ALLOWED_STANDARD_IMPORTS, path.name
                root = module.split(".")[0]
                assert root in sys.stdlib_module_names


def test_the_package_uses_no_io_environment_or_dynamic_code() -> None:
    for path in python_files(INDUSTRIES_DIRECTORY):
        for name in identifiers(parse_file(path)):
            assert name not in FORBIDDEN_NAMES, path.name


def test_the_package_and_its_tests_follow_the_python_rules() -> None:
    paths = []
    for path in python_files(INDUSTRIES_DIRECTORY):
        paths.append(path)
    for path in python_files(TESTS_DIRECTORY):
        paths.append(path)
    for path in paths:
        for node in ast.walk(parse_file(path)):
            assert not isinstance(node, FORBIDDEN_NODE_TYPES), path.name


def test_the_package_holds_no_mutable_module_state() -> None:
    for path in python_files(INDUSTRIES_DIRECTORY):
        tree = parse_file(path)
        for statement in tree.body:
            value = None
            if isinstance(statement, ast.Assign):
                value = statement.value
            if isinstance(statement, ast.AnnAssign):
                value = statement.value
            if value is None:
                continue
            assert not isinstance(value, (ast.List, ast.Dict, ast.Set)), path.name
            if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
                assert value.func.id not in MUTABLE_CONSTRUCTORS, path.name


def test_the_package_expresses_no_roles_permissions_or_profile_operations() -> None:
    forbidden_values = []
    for role in ALLOWED_ROLES:
        forbidden_values.append(role)
    for value in enum_values(CustomerOperation):
        forbidden_values.append(value)
    for value in enum_values(ProfileType):
        forbidden_values.append(value)
    for path in python_files(INDUSTRIES_DIRECTORY):
        tree = parse_file(path)
        for name in identifiers(tree):
            lowered = name.lower()
            for part in FORBIDDEN_IDENTIFIER_PARTS:
                assert part not in lowered, path.name
        for value in string_values(tree):
            assert value not in forbidden_values, path.name


def test_the_profile_engine_does_not_import_the_industry_engine() -> None:
    for path in python_files(PROFILES_DIRECTORY):
        for module in imported_modules(parse_file(path)):
            assert not module.startswith("carelog.industries"), path.name


def test_capability_and_permission_disclaimer_is_documented() -> None:
    for name in ("industry_types.py", "definitions.py"):
        tree = parse_file(INDUSTRIES_DIRECTORY / name)
        docstring = ast.get_docstring(tree)
        assert docstring is not None
        flat = " ".join(docstring.split())
        assert "not a permission or an entitlement" in flat
        assert "profile policy" in flat


# Import isolation in a fresh interpreter

PROBE = """
import json
import sys

before = set(sys.modules)

import carelog.industries
import carelog.industries.definitions
import carelog.industries.errors
import carelog.industries.immutability
import carelog.industries.industry_types
import carelog.industries.registry
import carelog.industries.standard

registry = carelog.industries.standard.build_standard_registry()

loaded = []
for name in sorted(sys.modules):
    if name in before:
        continue
    root = name.split(".")[0]
    if root == "carelog":
        if name != "carelog" and name != "carelog.industries":
            if not name.startswith("carelog.industries."):
                loaded.append(name)
    elif root not in sys.stdlib_module_names:
        loaded.append(name)
print(json.dumps(loaded))
"""


@pytest.mark.parametrize("flags", [["-B"], ["-B", "-S"]])
def test_importing_the_industry_engine_loads_no_other_dependency(
    flags: list[str],
) -> None:
    # With -S no site-packages are on the path, so a third party import would
    # fail. Without it, the new modules must still be standard library only.
    command = [sys.executable]
    for flag in flags:
        command.append(flag)
    command.append("-c")
    command.append(PROBE)
    completed = subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == []


# Alignment with the stored values


def test_industry_ids_match_the_stored_industries_of_v022() -> None:
    assert enum_values(IndustryId) == list(INDUSTRIES)
    for value in INDUSTRIES:
        assert parse_industry_id(value).value == value


# Disjoint vocabularies


def test_engine_values_are_disjoint_from_roles_and_profile_values() -> None:
    other_values = []
    for role in ALLOWED_ROLES:
        other_values.append(role)
    for value in enum_values(CustomerOperation):
        other_values.append(value)
    for value in enum_values(ProfileType):
        other_values.append(value)
    for value in engine_values():
        assert value not in other_values
    for value in enum_values(IndustryCapability):
        assert value not in enum_values(IndustryTerm)
        assert value not in enum_values(IndustryDefaultKey)


def test_engine_values_are_not_accepted_by_the_profile_engine() -> None:
    for value in engine_values():
        with pytest.raises(ProfileDeniedError):
            parse_profile_type(value)


def test_profile_values_and_roles_are_not_industries() -> None:
    values = []
    for role in ALLOWED_ROLES:
        values.append(role)
    for value in enum_values(ProfileType):
        values.append(value)
    for value in enum_values(CustomerOperation):
        values.append(value)
    registry = build_standard_registry()
    for value in values:
        with pytest.raises(IndustryDeniedError) as caught:
            parse_industry_id(value)
        assert caught.value.reason is IndustryDenialReason.UNKNOWN_INDUSTRY
    for profile_type in ProfileType:
        with pytest.raises(IndustryDeniedError) as caught:
            registry.get_definition(profile_type)
        assert caught.value.reason is IndustryDenialReason.UNKNOWN_INDUSTRY


# The industry engine never changes the customer profile policies


def policy_snapshot() -> list[object]:
    snapshot = []
    policies = [PRODUCTION_V1_DEPLOYMENT_POLICY, DEVELOPMENT_DEPLOYMENT_POLICY]
    for policy in policies:
        snapshot.append(policy.allowed_profiles)
        for profile_type in ProfileType:
            snapshot.append(policy.allows(profile_type))
    for profile_type in ProfileType:
        snapshot.append(MAXIMUM_OPERATIONS[profile_type])
    return snapshot


def test_registering_industries_does_not_change_profile_policies() -> None:
    before = policy_snapshot()
    registry = build_standard_registry()
    for definition in registry.definitions:
        registry.get_definition(definition.industry_id)
        for capability in definition.capabilities:
            definition.has_capability(capability)
    after = policy_snapshot()
    assert after == before
    assert PRODUCTION_V1_DEPLOYMENT_POLICY.allowed_profiles == frozenset(
        {ProfileType.ALIAS}
    )
    assert PRODUCTION_V1_DEPLOYMENT_POLICY.allows(ProfileType.PERSON) is False


def test_trip_logging_capability_never_grants_route_text() -> None:
    home = build_standard_registry().get_definition(IndustryId.HOME_ASSISTANCE)
    assert home.has_capability(IndustryCapability.TRIP_LOGGING) is True
    alias_operations = MAXIMUM_OPERATIONS[ProfileType.ALIAS]
    assert CustomerOperation.WRITE_ROUTE_TEXT not in alias_operations
    assert PRODUCTION_V1_DEPLOYMENT_POLICY.allows(ProfileType.PERSON) is False


def test_profile_policies_refuse_industry_values() -> None:
    industry_values = []
    for member in IndustryId:
        industry_values.append(member)
    for member in IndustryCapability:
        industry_values.append(member)
    for value in industry_values:
        assert PRODUCTION_V1_DEPLOYMENT_POLICY.allows(value) is False
        assert DEVELOPMENT_DEPLOYMENT_POLICY.allows(value) is False
        with pytest.raises(TypeError):
            DeploymentProfilePolicy(allowed_profiles=frozenset({value}))
        with pytest.raises(TypeError):
            OrganizationProfilePolicy(
                organization_id=1, allowed_profiles=frozenset({value})
            )
