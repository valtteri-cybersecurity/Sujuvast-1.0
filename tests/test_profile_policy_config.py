"""Tests for the customer profile policy name (PROFILE-03, P3-01).

They cover carelog/config/profile_policy.py, mostly with environments given
as explicit dictionaries. The tests of the real process environment change it
only through monkeypatch, which restores it. They do not read the .env file,
the database or the network.
"""

import pytest

from carelog.config.errors import ConfigurationError
from carelog.config.profile_policy import ALLOWED_POLICY_NAMES
from carelog.config.profile_policy import POLICY_DEVELOPMENT
from carelog.config.profile_policy import POLICY_NOT_ALLOWED_ERROR
from carelog.config.profile_policy import POLICY_PRODUCTION_V1
from carelog.config.profile_policy import POLICY_REQUIRED_ERROR
from carelog.config.profile_policy import PROFILE_POLICY_VARIABLE
from carelog.config.profile_policy import get_profile_policy_name
from carelog.config.runtime_mode import MODE_INVALID_ERROR
from carelog.config.runtime_mode import MODE_LAMBDA_ERROR
from carelog.config.runtime_mode import MODE_REQUIRED_ERROR
from carelog.industries.industry_types import IndustryId

CANARY = "policycanary-7f3a91"

ALL_MODES = ("production", "staging", "development", "test")

# The only accepted combinations of runtime mode and policy name.
ACCEPTED = (
    ("production", "production-v1"),
    ("staging", "production-v1"),
    ("development", "production-v1"),
    ("development", "development"),
    ("test", "production-v1"),
    ("test", "development"),
)


def environment(mode: str | None, policy: object | None) -> dict:
    values = {}
    if mode is not None:
        values["CARELOG_ENV"] = mode
    if policy is not None:
        values[PROFILE_POLICY_VARIABLE] = policy
    return values


def test_constants_are_exactly_as_designed() -> None:
    assert PROFILE_POLICY_VARIABLE == "CARELOG_CUSTOMER_PROFILE_POLICY"
    assert POLICY_PRODUCTION_V1 == "production-v1"
    assert POLICY_DEVELOPMENT == "development"
    assert dict(ALLOWED_POLICY_NAMES) == {
        "production": ("production-v1",),
        "staging": ("production-v1",),
        "development": ("production-v1", "development"),
        "test": ("production-v1", "development"),
    }


def test_allowed_policy_names_cannot_be_changed() -> None:
    with pytest.raises(TypeError):
        ALLOWED_POLICY_NAMES["production"] = ("development",)
    with pytest.raises(TypeError):
        del ALLOWED_POLICY_NAMES["production"]
    for names in ALLOWED_POLICY_NAMES.values():
        assert type(names) is tuple


@pytest.mark.parametrize("mode", ALL_MODES)
@pytest.mark.parametrize("policy", ("production-v1", "development"))
def test_mode_and_policy_matrix(mode: str, policy: str) -> None:
    if (mode, policy) in ACCEPTED:
        assert get_profile_policy_name(environment(mode, policy)) == policy
    else:
        with pytest.raises(ConfigurationError) as caught:
            get_profile_policy_name(environment(mode, policy))
        assert str(caught.value) == POLICY_NOT_ALLOWED_ERROR


@pytest.mark.parametrize("mode", ("production", "staging"))
def test_production_modes_accept_only_production_v1(mode: str) -> None:
    assert ALLOWED_POLICY_NAMES[mode] == (POLICY_PRODUCTION_V1,)
    with pytest.raises(ConfigurationError):
        get_profile_policy_name(environment(mode, POLICY_DEVELOPMENT))


def test_returned_name_is_the_code_constant() -> None:
    name = get_profile_policy_name(environment("development", "development"))
    assert name is POLICY_DEVELOPMENT
    name = get_profile_policy_name(environment("production", "production-v1"))
    assert name is POLICY_PRODUCTION_V1


@pytest.mark.parametrize("mode", ALL_MODES)
def test_missing_policy_is_refused(mode: str) -> None:
    with pytest.raises(ConfigurationError) as caught:
        get_profile_policy_name(environment(mode, None))
    assert str(caught.value) == POLICY_REQUIRED_ERROR


@pytest.mark.parametrize("mode", ALL_MODES)
def test_empty_policy_is_refused(mode: str) -> None:
    with pytest.raises(ConfigurationError) as caught:
        get_profile_policy_name(environment(mode, ""))
    assert str(caught.value) == POLICY_REQUIRED_ERROR


INVALID_VALUES = (
    "Production-v1",
    "PRODUCTION-V1",
    "production-v1 ",
    " production-v1",
    "production-v1\n",
    "production-v1\x00",
    "Development",
    "development ",
    "production",
    "production-v2",
    "all",
    "alias",
    "person",
    "alias,person",
    "production-v1,development",
    "*",
    " ",
    CANARY,
)


@pytest.mark.parametrize("mode", ALL_MODES)
@pytest.mark.parametrize("value", INVALID_VALUES)
def test_unknown_values_are_refused_without_the_value(mode: str, value: str) -> None:
    with pytest.raises(ConfigurationError) as caught:
        get_profile_policy_name(environment(mode, value))
    message = str(caught.value)
    assert message == POLICY_NOT_ALLOWED_ERROR
    assert CANARY not in message
    assert CANARY not in repr(caught.value)


@pytest.mark.parametrize("value", (None, 1, b"production-v1", ["production-v1"]))
def test_non_text_values_are_refused(value: object) -> None:
    values = {"CARELOG_ENV": "development", PROFILE_POLICY_VARIABLE: value}
    with pytest.raises(ConfigurationError):
        get_profile_policy_name(values)


def test_text_subclass_is_refused() -> None:
    class SneakyText(str):
        pass

    values = environment("development", SneakyText("development"))
    with pytest.raises(ConfigurationError):
        get_profile_policy_name(values)


@pytest.mark.parametrize("industry", list(IndustryId))
def test_industry_values_are_never_policy_names(industry: IndustryId) -> None:
    for mode in ALL_MODES:
        with pytest.raises(ConfigurationError):
            get_profile_policy_name(environment(mode, industry.value))
        with pytest.raises(ConfigurationError):
            get_profile_policy_name(environment(mode, industry))


def test_missing_runtime_mode_error_propagates() -> None:
    with pytest.raises(ConfigurationError) as caught:
        get_profile_policy_name(environment(None, "production-v1"))
    assert str(caught.value) == MODE_REQUIRED_ERROR


def test_invalid_runtime_mode_error_propagates() -> None:
    with pytest.raises(ConfigurationError) as caught:
        get_profile_policy_name(environment("Production", "production-v1"))
    assert str(caught.value) == MODE_INVALID_ERROR


def test_lambda_development_error_propagates() -> None:
    values = environment("development", "development")
    values["AWS_LAMBDA_FUNCTION_NAME"] = "carelog"
    with pytest.raises(ConfigurationError) as caught:
        get_profile_policy_name(values)
    assert str(caught.value) == MODE_LAMBDA_ERROR


def test_lambda_production_accepts_production_v1() -> None:
    values = environment("production", "production-v1")
    values["AWS_LAMBDA_FUNCTION_NAME"] = "carelog"
    assert get_profile_policy_name(values) == POLICY_PRODUCTION_V1


def test_nothing_is_cached_between_calls() -> None:
    first = get_profile_policy_name(environment("development", "development"))
    second = get_profile_policy_name(environment("development", "production-v1"))
    assert first == POLICY_DEVELOPMENT
    assert second == POLICY_PRODUCTION_V1
    with pytest.raises(ConfigurationError):
        get_profile_policy_name(environment("production", "development"))
    third = get_profile_policy_name(environment("development", "development"))
    assert third == POLICY_DEVELOPMENT


def test_only_the_given_environment_is_read() -> None:
    # A valid value under another name, as a .env file or a request could
    # carry it, is never used.
    values = {
        "CARELOG_ENV": "development",
        "carelog_customer_profile_policy": "development",
        "CARELOG_PROFILE_POLICY": "development",
        "HTTP_X_CARELOG_CUSTOMER_PROFILE_POLICY": "development",
    }
    with pytest.raises(ConfigurationError) as caught:
        get_profile_policy_name(values)
    assert str(caught.value) == POLICY_REQUIRED_ERROR


def test_the_given_environment_is_not_changed() -> None:
    values = environment("test", "development")
    before = dict(values)
    get_profile_policy_name(values)
    assert values == before


# The real process environment (environ not given)

LAMBDA_VARIABLES = (
    "AWS_LAMBDA_FUNCTION_NAME",
    "AWS_LAMBDA_RUNTIME_API",
    "LAMBDA_TASK_ROOT",
)


def set_process_environment(
    monkeypatch: pytest.MonkeyPatch, mode: str | None, policy: str | None
) -> None:
    for name in LAMBDA_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    if mode is None:
        monkeypatch.delenv("CARELOG_ENV", raising=False)
    else:
        monkeypatch.setenv("CARELOG_ENV", mode)
    if policy is None:
        monkeypatch.delenv(PROFILE_POLICY_VARIABLE, raising=False)
    else:
        monkeypatch.setenv(PROFILE_POLICY_VARIABLE, policy)


@pytest.mark.parametrize("mode, policy", ACCEPTED)
def test_the_process_environment_is_read_when_none_is_given(
    monkeypatch: pytest.MonkeyPatch, mode: str, policy: str
) -> None:
    set_process_environment(monkeypatch, mode, policy)
    assert get_profile_policy_name() == policy
    assert get_profile_policy_name(None) == policy


def test_missing_process_policy_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    set_process_environment(monkeypatch, "development", None)
    with pytest.raises(ConfigurationError) as caught:
        get_profile_policy_name()
    assert str(caught.value) == POLICY_REQUIRED_ERROR


def test_forbidden_process_policy_is_refused_without_the_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_process_environment(monkeypatch, "production", CANARY)
    with pytest.raises(ConfigurationError) as caught:
        get_profile_policy_name()
    assert str(caught.value) == POLICY_NOT_ALLOWED_ERROR
    assert CANARY not in str(caught.value)


def test_missing_process_mode_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    set_process_environment(monkeypatch, None, "development")
    with pytest.raises(ConfigurationError) as caught:
        get_profile_policy_name()
    assert str(caught.value) == MODE_REQUIRED_ERROR


def test_a_process_environment_change_is_seen_by_the_next_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_process_environment(monkeypatch, "development", "development")
    assert get_profile_policy_name() == POLICY_DEVELOPMENT

    monkeypatch.setenv(PROFILE_POLICY_VARIABLE, "production-v1")
    assert get_profile_policy_name() == POLICY_PRODUCTION_V1

    monkeypatch.setenv("CARELOG_ENV", "production")
    monkeypatch.setenv(PROFILE_POLICY_VARIABLE, "development")
    with pytest.raises(ConfigurationError) as caught:
        get_profile_policy_name()
    assert str(caught.value) == POLICY_NOT_ALLOWED_ERROR

    monkeypatch.delenv(PROFILE_POLICY_VARIABLE)
    with pytest.raises(ConfigurationError) as caught:
        get_profile_policy_name()
    assert str(caught.value) == POLICY_REQUIRED_ERROR

    monkeypatch.setenv("CARELOG_ENV", "development")
    monkeypatch.setenv(PROFILE_POLICY_VARIABLE, "development")
    assert get_profile_policy_name() == POLICY_DEVELOPMENT
