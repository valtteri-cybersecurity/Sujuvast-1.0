"""Tests for the alias adapter, the raw input bound and the package isolation."""

import ast
from pathlib import Path

import pytest

from carelog.profiles.alias.adapter import DISPLAY_NAME_ERROR
from carelog.profiles.alias.adapter import PERSON_COLUMNS_REFUSED
from carelog.profiles.alias.adapter import AliasProfileAdapter
from carelog.profiles.alias.alias_rules import NICKNAME_LENGTH_ERROR
from carelog.profiles.alias.alias_rules import NICKNAME_MAX_INPUT_LENGTH
from carelog.profiles.alias.alias_rules import validate_nickname
from carelog.profiles.business.person_profile import PERSON_FIELDS
from carelog.profiles.errors import ProfileFieldError
from carelog.profiles.profile_types import ProfileType

PROFILES_DIRECTORY = Path(__file__).resolve().parents[2] / "carelog" / "profiles"

CANARY = "adaptercanary-7f"


def test_adapter_serves_the_alias_profile() -> None:
    assert AliasProfileAdapter().profile_type is ProfileType.ALIAS


def test_adapter_returns_the_opened_nickname() -> None:
    row = {"id": 1, "nickname": CANARY, "first_name": None, "city": None}
    assert AliasProfileAdapter().resolve_display_name(row) == CANARY


def test_adapter_refuses_exactly_the_person_fields() -> None:
    assert PERSON_COLUMNS_REFUSED == PERSON_FIELDS


@pytest.mark.parametrize("column", PERSON_COLUMNS_REFUSED)
def test_adapter_refuses_a_row_with_a_person_field(column: str) -> None:
    row = {"nickname": CANARY, column: "value"}
    with pytest.raises(ValueError) as caught:
        AliasProfileAdapter().resolve_display_name(row)
    assert str(caught.value) == DISPLAY_NAME_ERROR


@pytest.mark.parametrize(
    "row",
    [
        {},
        {"nickname": None},
        {"nickname": b"ciphertext-bytes"},
        {"nickname": " padded "},
        {"nickname": "a@b"},
        {"nickname": "Koti"},
        None,
        [("nickname", CANARY)],
    ],
)
def test_adapter_refuses_an_unusable_row(row: object) -> None:
    with pytest.raises(ValueError) as caught:
        AliasProfileAdapter().resolve_display_name(row)
    assert str(caught.value) == DISPLAY_NAME_ERROR
    assert caught.value.__cause__ is None


def test_adapter_cannot_be_changed() -> None:
    with pytest.raises(AttributeError):
        AliasProfileAdapter().profile_type = ProfileType.PERSON


def test_raw_input_over_the_bound_is_refused_before_it_is_read() -> None:
    value = " " * NICKNAME_MAX_INPUT_LENGTH + "a"
    with pytest.raises(ProfileFieldError) as caught:
        validate_nickname(value)
    assert str(caught.value) == NICKNAME_LENGTH_ERROR


def test_long_run_of_combining_marks_is_refused_by_length() -> None:
    with pytest.raises(ProfileFieldError) as caught:
        validate_nickname("a" + "̧́" * 100000)
    assert str(caught.value) == NICKNAME_LENGTH_ERROR


def test_raw_input_at_the_bound_is_still_checked_normally() -> None:
    value = "a" + " " * (NICKNAME_MAX_INPUT_LENGTH - 1)
    assert validate_nickname(value) == "a"


def imported_carelog_modules(path: Path) -> list:
    names = []
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.append(alias.name)
        if isinstance(node, ast.ImportFrom):
            # A relative import could reach the other package unnoticed.
            assert node.level == 0, path.name
            names.append(node.module)
    return names


@pytest.mark.parametrize(
    ("package", "forbidden"),
    [("alias", "carelog.profiles.business"), ("business", "carelog.profiles.alias")],
)
def test_alias_and_business_packages_never_import_each_other(
    package: str, forbidden: str
) -> None:
    paths = sorted((PROFILES_DIRECTORY / package).glob("*.py"))
    assert len(paths) > 1
    for path in paths:
        for name in imported_carelog_modules(path):
            assert not name.startswith(forbidden), (path.name, name)
