import pytest

from carelog.config import http_settings
from carelog.config.errors import ConfigurationError
from carelog.config.http_settings import load_http_limits
from carelog.config.http_settings import normalize_request_host
from carelog.config.http_settings import parse_allowed_hosts
from carelog.config.http_settings import resolve_allowed_hosts


def test_hosts_are_parsed_exactly():
    hosts = parse_allowed_hosts(" api.example.test , localhost,127.0.0.1 ")

    assert hosts == ("api.example.test", "localhost", "127.0.0.1")


@pytest.mark.parametrize("text", [None, "", "   "])
def test_empty_host_list_gives_no_hosts(text):
    assert parse_allowed_hosts(text) == ()


@pytest.mark.parametrize(
    "text",
    [
        "*",
        "*.example.test",
        "api.example.test,*",
        "api.example.test,",
        "Api.Example.Test",
        "api.example.test:8443",
        "https://api.example.test",
        "api.example.test/path",
        "-bad.example.test",
        "bad-.example.test",
        "bad..example.test",
        ".example.test",
        "ex ample.test",
        "exämple.test",
        "[::1]",
    ],
)
def test_invalid_host_list_raises(text):
    with pytest.raises(ConfigurationError):
        parse_allowed_hosts(text)


def test_too_many_hosts_raise():
    names = []
    for number in range(http_settings.MAX_ALLOWED_HOSTS + 1):
        names.append("h" + str(number) + ".example.test")

    with pytest.raises(ConfigurationError):
        parse_allowed_hosts(",".join(names))


def test_non_text_host_list_raises():
    with pytest.raises(ConfigurationError):
        parse_allowed_hosts(5)


def test_error_message_holds_no_value():
    with pytest.raises(ConfigurationError) as exc:
        parse_allowed_hosts("secret-value.example.test,*")

    assert "secret-value" not in str(exc.value)


def test_development_uses_the_local_hosts_when_unset():
    hosts = resolve_allowed_hosts(False, {})

    assert hosts == ("localhost", "127.0.0.1", "testserver")


def test_development_uses_the_configured_hosts():
    environ = {"CARELOG_ALLOWED_HOSTS": "only.example.test"}

    assert resolve_allowed_hosts(False, environ) == ("only.example.test",)


def test_production_needs_configured_hosts():
    with pytest.raises(ConfigurationError):
        resolve_allowed_hosts(True, {})
    with pytest.raises(ConfigurationError):
        resolve_allowed_hosts(True, {"CARELOG_ALLOWED_HOSTS": " "})


def test_production_uses_the_configured_hosts():
    environ = {"CARELOG_ALLOWED_HOSTS": "api.example.test"}

    assert resolve_allowed_hosts(True, environ) == ("api.example.test",)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("api.example.test", "api.example.test"),
        ("API.Example.Test", "api.example.test"),
        ("api.example.test:8443", "api.example.test"),
        ("localhost:80", "localhost"),
    ],
)
def test_request_host_is_normalized(value, expected):
    assert normalize_request_host(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        ":80",
        "api.example.test:",
        "api.example.test:abc",
        "api.example.test:0",
        "api.example.test:70000",
        "api.example.test:1:2",
        "[::1]:80",
        "exämple.test",
        "a" * 400,
    ],
)
def test_bad_request_host_gives_none(value):
    assert normalize_request_host(value) is None


def test_limits_have_bounded_defaults():
    limits = load_http_limits({})

    assert limits.max_body_bytes == 262144
    assert limits.request_timeout_seconds == 30
    assert limits.threadpool_size == 40


def test_limits_are_read_from_the_environment():
    environ = {
        "CARELOG_MAX_BODY_BYTES": "2048",
        "CARELOG_REQUEST_TIMEOUT_SECONDS": "5",
        "CARELOG_THREADPOOL_SIZE": "8",
    }

    limits = load_http_limits(environ)

    assert limits.max_body_bytes == 2048
    assert limits.request_timeout_seconds == 5
    assert limits.threadpool_size == 8


@pytest.mark.parametrize(
    "name,value",
    [
        ("CARELOG_MAX_BODY_BYTES", "1023"),
        ("CARELOG_MAX_BODY_BYTES", "1048577"),
        ("CARELOG_MAX_BODY_BYTES", "abc"),
        ("CARELOG_MAX_BODY_BYTES", "-1"),
        ("CARELOG_MAX_BODY_BYTES", ""),
        ("CARELOG_MAX_BODY_BYTES", "99999999999"),
        ("CARELOG_REQUEST_TIMEOUT_SECONDS", "0"),
        ("CARELOG_REQUEST_TIMEOUT_SECONDS", "121"),
        ("CARELOG_REQUEST_TIMEOUT_SECONDS", "1.5"),
        ("CARELOG_THREADPOOL_SIZE", "3"),
        ("CARELOG_THREADPOOL_SIZE", "201"),
        ("CARELOG_THREADPOOL_SIZE", "٤٠"),
    ],
)
def test_limit_outside_the_bounds_raises(name, value):
    with pytest.raises(ConfigurationError):
        load_http_limits({name: value})
