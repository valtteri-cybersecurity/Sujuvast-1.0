"""Separation and security tests of the industry engine (INDUSTRY-01).

They check that carelog.industries depends only on the standard library and
its own modules, holds no mutable module state, does no I/O, has no write
API, expresses no roles or permissions, names no personal data and stays
aligned with the stored industry values. The tests do not use the database or
the network.

These tests never import the customer profile engine, so the industry engine
and its tests also work on a branch without it. The checks between the two
engines are in tests/profiles/test_profile_industry_integration.py.
"""

import ast
import importlib
import json
import os
import subprocess
import sys
from enum import Enum
from pathlib import Path
from types import FunctionType
from types import MappingProxyType
from types import ModuleType

import pytest

from carelog.database.postgres_migrations.v022_organizations import INDUSTRIES
from carelog.industries.definitions import IndustryDefinition
from carelog.industries.errors import IndustryDenialReason
from carelog.industries.errors import IndustryDeniedError
from carelog.industries.industry_types import IndustryCapability
from carelog.industries.industry_types import IndustryDefaultKey
from carelog.industries.industry_types import IndustryId
from carelog.industries.industry_types import IndustryTerm
from carelog.industries.industry_types import parse_industry_id
from carelog.industries.registry import IndustryRegistry
from carelog.industries.standard import build_standard_registry
from carelog.services.authorization import ALLOWED_ROLES

PROJECT_ROOT = Path(__file__).resolve().parents[2]
INDUSTRIES_DIRECTORY = PROJECT_ROOT / "carelog" / "industries"
TESTS_DIRECTORY = PROJECT_ROOT / "tests" / "industries"

PACKAGE_MODULES = (
    "carelog.industries",
    "carelog.industries.definitions",
    "carelog.industries.errors",
    "carelog.industries.immutability",
    "carelog.industries.industry_types",
    "carelog.industries.registry",
    "carelog.industries.standard",
)
ALLOWED_STANDARD_IMPORTS = (
    "collections.abc",
    "dataclasses",
    "enum",
    "functools",
    "types",
    "typing",
    "unicodedata",
)
# The package that the industry engine and its tests must never import.
PROFILE_PACKAGE = "carelog.profiles"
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
    "organization",
    "tenant",
)
# Name prefixes of functions or methods that would write or change data.
WRITE_NAME_PREFIXES = (
    "set",
    "apply",
    "update",
    "save",
    "store",
    "write",
    "persist",
    "put",
    "delete",
    "remove",
    "change",
    "modify",
    "register",
    "overwrite",
    "reset",
)
# Fragments that would name personal data of a customer or an employee.
PERSONAL_DATA_FRAGMENTS = (
    "name",
    "nimi",
    "address",
    "osoite",
    "phone",
    "puhelin",
    "email",
    "sähköposti",
    "ssn",
    "henkilötunnus",
    "hetu",
    "birth",
    "syntymä",
    "location",
    "sijainti",
    "gps",
    "coordinate",
    "koordinaat",
    "route_text",
    "health",
    "terveys",
    "diagnos",
)
# Immutable value types that a module level name may hold.
IMMUTABLE_VALUE_TYPES = (str, int, bool, tuple, frozenset, MappingProxyType)
MAPPING_ITEM_TYPES = (type, tuple, frozenset, IndustryCapability)
# Immutable leaf values that may sit inside an immutable container.
IMMUTABLE_LEAF_TYPES = (str, int, float, bytes)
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


def is_mutable_value_node(node: ast.AST) -> bool:
    # A list, dict or set literal, or a call of a mutable constructor.
    if isinstance(node, (ast.List, ast.Dict, ast.Set)):
        return True
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        if node.func.id in MUTABLE_CONSTRUCTORS:
            return True
    return False


def module_and_class_bodies(tree: ast.Module) -> list[list[ast.stmt]]:
    bodies = [tree.body]
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            bodies.append(node.body)
    return bodies


def test_the_package_holds_no_mutable_module_or_class_state() -> None:
    for path in python_files(INDUSTRIES_DIRECTORY):
        tree = parse_file(path)
        for body in module_and_class_bodies(tree):
            for statement in body:
                value = None
                if isinstance(statement, ast.Assign):
                    value = statement.value
                if isinstance(statement, ast.AnnAssign):
                    value = statement.value
                if value is None:
                    continue
                assert not is_mutable_value_node(value), (path.name, value.lineno)
        # A mutable default argument is shared between calls.
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            defaults = []
            for default in node.args.defaults:
                defaults.append(default)
            for default in node.args.kw_defaults:
                if default is not None:
                    defaults.append(default)
            for default in defaults:
                assert not is_mutable_value_node(default), (path.name, node.name)


def test_the_package_expresses_no_roles_or_permissions() -> None:
    forbidden_values = []
    for role in ALLOWED_ROLES:
        forbidden_values.append(role)
    for path in python_files(INDUSTRIES_DIRECTORY):
        tree = parse_file(path)
        for name in identifiers(tree):
            lowered = name.lower()
            for part in FORBIDDEN_IDENTIFIER_PARTS:
                assert part not in lowered, path.name
        for value in string_values(tree):
            assert value not in forbidden_values, path.name


def test_neither_the_package_nor_its_tests_import_the_profile_engine() -> None:
    paths = []
    for path in python_files(INDUSTRIES_DIRECTORY):
        paths.append(path)
    for path in python_files(TESTS_DIRECTORY):
        paths.append(path)
    assert len(paths) > 0
    for path in paths:
        for module in imported_modules(parse_file(path)):
            assert module != PROFILE_PACKAGE, path.name
            assert not module.startswith(PROFILE_PACKAGE + "."), path.name


def test_the_package_has_no_write_api() -> None:
    names = []
    for module_name in PACKAGE_MODULES:
        module = importlib.import_module(module_name)
        for name in vars(module):
            if not name.startswith("_"):
                names.append(name)
    for engine_class in (IndustryDefinition, IndustryRegistry):
        for name in dir(engine_class):
            if not name.startswith("_"):
                names.append(name)
    assert "get_definition" in names
    for name in names:
        lowered = name.lower()
        for prefix in WRITE_NAME_PREFIXES:
            assert not lowered.startswith(prefix), name


def assert_deeply_immutable(value: object, label: str) -> None:
    # Walk into tuples, frozensets, read-only mappings and enum values, so a
    # mutable object cannot hide inside an immutable container.
    pending = [value]
    while len(pending) > 0:
        item = pending.pop()
        if isinstance(item, Enum):
            pending.append(item.value)
            continue
        if isinstance(item, (tuple, frozenset)):
            for element in item:
                pending.append(element)
            continue
        if type(item) is MappingProxyType:
            for key in item:
                pending.append(key)
                pending.append(item[key])
            continue
        if isinstance(item, (ModuleType, type, FunctionType)):
            continue
        if item is None:
            continue
        assert isinstance(item, IMMUTABLE_LEAF_TYPES), (label, type(item))


def package_classes() -> list[type]:
    # The classes defined in the package, found through its modules.
    classes = []
    for module_name in PACKAGE_MODULES:
        module = importlib.import_module(module_name)
        for name in vars(module):
            value = vars(module)[name]
            if not isinstance(value, type):
                continue
            if value.__module__ not in PACKAGE_MODULES:
                continue
            if value not in classes:
                classes.append(value)
    return classes


def is_dunder(name: str) -> bool:
    return name.startswith("__") and name.endswith("__")


def is_enum_internal(owner: type, name: str) -> bool:
    # The _sunder_ attributes that the enum machinery keeps on the class.
    if not issubclass(owner, Enum):
        return False
    if len(name) < 3:
        return False
    return name.startswith("_") and name.endswith("_") and name[1] != "_"


def test_the_package_holds_no_mutable_state_at_runtime() -> None:
    # Organization specific data can never be kept in module memory: every
    # module level value is a module, a class, a function or immutable.
    for module_name in PACKAGE_MODULES:
        module = importlib.import_module(module_name)
        for name in vars(module):
            if name.startswith("__"):
                continue
            value = vars(module)[name]
            if isinstance(value, (ModuleType, type, FunctionType)):
                continue
            if type(value).__module__ == "typing":
                continue
            assert isinstance(value, IMMUTABLE_VALUE_TYPES), name
            if type(value) is MappingProxyType:
                for item in value.values():
                    assert isinstance(item, MAPPING_ITEM_TYPES), name
            assert_deeply_immutable(value, module_name + "." + name)


def test_the_package_classes_hold_no_mutable_state_at_runtime() -> None:
    # Organization specific data can never be kept in class memory either:
    # every class attribute other than methods, descriptors, dunders and
    # enum members and internals is immutable.
    classes = package_classes()
    assert IndustryRegistry in classes
    assert IndustryDefinition in classes
    for owner in classes:
        attributes = vars(owner)
        for name in attributes:
            if is_dunder(name):
                continue
            if is_enum_internal(owner, name):
                continue
            value = attributes[name]
            if isinstance(value, owner) and issubclass(owner, Enum):
                assert_deeply_immutable(value.value, owner.__name__ + "." + name)
                continue
            if hasattr(type(value), "__get__"):
                continue
            assert_deeply_immutable(value, owner.__name__ + "." + name)


def test_no_industry_value_names_personal_data() -> None:
    texts = []
    enums = [IndustryId, IndustryTerm, IndustryCapability, IndustryDefaultKey]
    for enum_type in enums:
        for member in enum_type:
            texts.append(member.name)
            texts.append(member.value)
    for definition in build_standard_registry().definitions:
        texts.append(definition.display_name)
        for term in IndustryTerm:
            texts.append(definition.term(term))
    for text in texts:
        lowered = text.lower()
        for fragment in PERSONAL_DATA_FRAGMENTS:
            assert fragment not in lowered, text


def test_a_definition_holds_no_personal_data_field() -> None:
    names = []
    for name in IndustryDefinition.__dataclass_fields__:
        names.append(name)
    assert names == [
        "industry_id",
        "display_name",
        "terminology",
        "capabilities",
        "defaults",
    ]
    for key in IndustryDefaultKey:
        for fragment in PERSONAL_DATA_FRAGMENTS:
            assert fragment not in key.value


def test_capability_and_permission_disclaimer_is_documented() -> None:
    for name in ("industry_types.py", "definitions.py"):
        tree = parse_file(INDUSTRIES_DIRECTORY / name)
        docstring = ast.get_docstring(tree)
        assert docstring is not None
        flat = " ".join(docstring.split())
        assert "not a permission or an entitlement" in flat
        assert "profile policy" in flat


def test_defaults_and_read_only_rules_are_documented() -> None:
    for name in ("__init__.py", "definitions.py"):
        docstring = ast.get_docstring(parse_file(INDUSTRIES_DIRECTORY / name))
        assert docstring is not None
        flat = " ".join(docstring.split())
        assert "no write API" in flat
        assert "new setting or a new visit" in flat
    definitions_doc = ast.get_docstring(
        parse_file(INDUSTRIES_DIRECTORY / "definitions.py")
    )
    flat = " ".join(definitions_doc.split())
    assert "never overwrite an existing user setting or a historical visit" in flat
    assert "not hashable, not picklable and not deep copyable" in flat
    immutability_doc = ast.get_docstring(
        parse_file(INDUSTRIES_DIRECTORY / "immutability.py")
    )
    flat = " ".join(immutability_doc.split())
    assert "intentional copy" in flat
    assert "independent" in flat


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


# Import isolation with every other carelog package blocked

BLOCKED_PROBE = """
import importlib
import json
import sys

# Every carelog and tests module is refused unless it is listed here.
ALLOWED_PROJECT_MODULES = (
    "carelog",
    "carelog.industries",
    "tests",
    "tests.industries",
    "tests.industries.test_industry_engine",
)
ALLOWED_PROJECT_PREFIX = "carelog.industries."
PROJECT_ROOTS = ("carelog", "tests")
BLOCKED_THIRD_PARTY = ("psycopg", "fastapi", "pydantic")


def is_blocked(name):
    root = name.split(".")[0]
    if root in BLOCKED_THIRD_PARTY:
        return True
    if root not in PROJECT_ROOTS:
        return False
    if name in ALLOWED_PROJECT_MODULES:
        return False
    if name.startswith(ALLOWED_PROJECT_PREFIX):
        return False
    return True


class BlockingFinder:
    def find_spec(self, name, path=None, target=None):
        if is_blocked(name):
            raise ModuleNotFoundError("blocked")
        return None


preloaded = []
for name in sys.modules:
    if is_blocked(name):
        preloaded.append(name)
sys.meta_path.insert(0, BlockingFinder())

blocker_works = True
for probe_name in (
    "carelog.profiles",
    "carelog.reporting",
    "carelog.services",
    "carelog.unknown_future_package",
    "tests.profiles",
    "pydantic",
):
    try:
        importlib.import_module(probe_name)
        blocker_works = False
    except ModuleNotFoundError:
        pass

for module_name in sys.argv[1:]:
    importlib.import_module(module_name)

from carelog.industries.industry_types import IndustryId
from carelog.industries.industry_types import parse_industry_id
from carelog.industries.standard import build_standard_registry

registry = build_standard_registry()
resolved = []
for member in IndustryId:
    definition = registry.get_definition(parse_industry_id(member.value))
    if definition.industry_id is member:
        resolved.append(member.value)

importlib.import_module("tests.industries.test_industry_engine")

loaded = []
for name in sorted(sys.modules):
    if is_blocked(name):
        loaded.append(name)
print(
    json.dumps(
        {
            "blocker_works": blocker_works,
            "preloaded": preloaded,
            "resolved": resolved,
            "engine_tests_imported": True,
            "blocked_loaded": loaded,
        }
    )
)
"""


def clean_environment() -> dict:
    # A copy of the environment without variables that would change the
    # module search path or run extra code at start up.
    environment = {}
    for key in os.environ:
        if key == "PYTHONPATH" or key == "PYTHONSTARTUP":
            continue
        environment[key] = os.environ[key]
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return environment


def test_the_engine_and_its_engine_tests_need_no_other_carelog_package() -> None:
    """The engine and its engine tests need no other carelog package.

    Before it imports anything of carelog, the probe refuses every carelog
    and tests module except carelog, carelog.industries and its submodules,
    tests, tests.industries and tests.industries.test_industry_engine, and
    the third party packages psycopg, fastapi and pydantic. It then imports
    the engine, resolves every industry and imports the engine tests.

    This claim covers only the engine and test_industry_engine.py. This file,
    test_industry_isolation.py, deliberately imports
    carelog.database.postgres_migrations.v022_organizations and
    carelog.services.authorization for its alignment checks; both exist on
    the development branch.
    """
    # -I cannot be used, because carelog must be importable from the project
    # root.
    command = [sys.executable, "-B", "-c", BLOCKED_PROBE]
    for module_name in PACKAGE_MODULES:
        command.append(module_name)
    completed = subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        env=clean_environment(),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    report = json.loads(completed.stdout)
    assert report["blocker_works"] is True
    assert report["preloaded"] == []
    assert report["resolved"] == enum_values(IndustryId)
    assert report["engine_tests_imported"] is True
    assert report["blocked_loaded"] == []


# Alignment with the stored values


def test_industry_ids_match_the_stored_industries_of_v022() -> None:
    assert enum_values(IndustryId) == list(INDUSTRIES)
    for value in INDUSTRIES:
        assert parse_industry_id(value).value == value


def test_every_stored_industry_resolves_in_the_standard_registry() -> None:
    registry = build_standard_registry()
    registered = []
    for definition in registry.definitions:
        registered.append(definition.industry_id.value)
    assert sorted(registered) == sorted(INDUSTRIES)
    assert sorted(registered) == sorted(enum_values(IndustryId))
    for value in INDUSTRIES:
        definition = registry.get_definition(parse_industry_id(value))
        assert definition.industry_id.value == value


# Disjoint vocabularies


def test_engine_values_are_disjoint_from_roles() -> None:
    for value in engine_values():
        assert value not in ALLOWED_ROLES
    for value in enum_values(IndustryCapability):
        assert value not in enum_values(IndustryTerm)
        assert value not in enum_values(IndustryDefaultKey)


def test_roles_are_not_industries() -> None:
    registry = build_standard_registry()
    for role in ALLOWED_ROLES:
        with pytest.raises(IndustryDeniedError) as caught:
            parse_industry_id(role)
        assert caught.value.reason is IndustryDenialReason.UNKNOWN_INDUSTRY
        with pytest.raises(IndustryDeniedError) as caught:
            registry.get_definition(role)
        assert caught.value.reason is IndustryDenialReason.UNKNOWN_INDUSTRY


def test_no_definition_carries_a_role() -> None:
    for definition in build_standard_registry().definitions:
        values = [definition.industry_id.value, definition.display_name]
        for term in IndustryTerm:
            values.append(definition.term(term))
        for capability in definition.capabilities:
            values.append(capability.value)
        for key in IndustryDefaultKey:
            values.append(key.value)
        for value in values:
            assert value not in ALLOWED_ROLES
