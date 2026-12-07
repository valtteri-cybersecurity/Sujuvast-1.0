import pytest
from starlette.requests import Request

from carelog.api.auth_errors import SecurityRuntimeUnavailableError
from carelog.api.client_source import get_trusted_source
from carelog.api.client_source import load_trusted_proxy_networks
from carelog.api.client_source import parse_trusted_proxy_networks
from carelog.security.rate_limit_source import UNKNOWN_SOURCE


def make_request(peer, forwarded=None, extra_headers=None):
    headers = []
    if forwarded is not None:
        for value in forwarded:
            headers.append((b"x-forwarded-for", value.encode("ascii")))
    if extra_headers is not None:
        for name, value in extra_headers:
            headers.append((name.encode("ascii"), value.encode("ascii")))
    scope = {"type": "http", "method": "POST", "headers": headers}
    if peer is not None:
        scope["client"] = (peer, 50000)
    return Request(scope)


TRUSTED = parse_trusted_proxy_networks("10.0.0.0/8, 192.0.2.0/24")


def test_peer_address_is_the_source_by_default():
    source = get_trusted_source(make_request("203.0.113.9"), ())

    assert source.network == "v4:203.0.113.9"


def test_forwarding_headers_from_an_untrusted_peer_have_no_effect():
    request = make_request(
        "203.0.113.9",
        forwarded=["198.51.100.7"],
        extra_headers=[("forwarded", "for=198.51.100.8"), ("x-real-ip", "198.51.100.9")],
    )

    assert get_trusted_source(request, TRUSTED).network == "v4:203.0.113.9"
    assert get_trusted_source(request, ()).network == "v4:203.0.113.9"


def test_trusted_peer_uses_the_right_most_untrusted_entry():
    # The left entries can be chosen by the client. The right-most entry that
    # is not a trusted proxy is the one that a trusted proxy saw.
    request = make_request("10.1.2.3", forwarded=["1.1.1.1, 198.51.100.7, 10.9.9.9"])

    assert get_trusted_source(request, TRUSTED).network == "v4:198.51.100.7"


def test_trusted_peer_without_header_is_its_own_source():
    request = make_request("10.1.2.3")

    assert get_trusted_source(request, TRUSTED).network == "v4:10.1.2.3"


def test_trusted_peer_with_only_trusted_entries_is_its_own_source():
    request = make_request("10.1.2.3", forwarded=["10.4.4.4, 192.0.2.8"])

    assert get_trusted_source(request, TRUSTED).network == "v4:10.1.2.3"


@pytest.mark.parametrize("entry", ["not-an-address", "", "198.51.100.7, bogus"])
def test_unusable_forwarded_entry_gives_the_unknown_source(entry):
    request = make_request("10.1.2.3", forwarded=[entry])

    assert get_trusted_source(request, TRUSTED).network == UNKNOWN_SOURCE


def test_too_many_forwarded_entries_give_the_unknown_source():
    request = make_request("10.1.2.3", forwarded=[", ".join(["198.51.100.7"] * 40)])

    assert get_trusted_source(request, TRUSTED).network == UNKNOWN_SOURCE


@pytest.mark.parametrize("peer", [None, "testclient", ""])
def test_unusable_peer_gives_the_unknown_source(peer):
    request = make_request(peer, forwarded=["198.51.100.7"])

    assert get_trusted_source(request, TRUSTED).network == UNKNOWN_SOURCE


def test_empty_configuration_trusts_no_proxy():
    assert parse_trusted_proxy_networks(None) == ()
    assert parse_trusted_proxy_networks("") == ()
    assert parse_trusted_proxy_networks("  ") == ()
    assert load_trusted_proxy_networks({}) == ()


@pytest.mark.parametrize(
    "text",
    ["not-a-cidr", "10.0.0.0/8,", "10.0.0.0/33", "10.0.0.0/8, bogus", ",", 5],
)
def test_invalid_configuration_fails_closed(text):
    with pytest.raises(SecurityRuntimeUnavailableError):
        parse_trusted_proxy_networks(text)


def test_configuration_is_read_from_the_variable():
    networks = load_trusted_proxy_networks({"CARELOG_TRUSTED_PROXY_CIDRS": "10.0.0.0/8"})

    assert len(networks) == 1
