"""The trusted network source of an HTTP request.

The rate limiter needs the address of the caller. The only address that is
trusted by default is the address of the peer of the connection (the ASGI
client address). Headers such as X-Forwarded-For, Forwarded and X-Real-IP can
be chosen by an attacker, so they have NO effect unless the immediate peer is
inside the configured trusted proxy networks (CARELOG_TRUSTED_PROXY_CIDRS).

For a trusted peer only X-Forwarded-For is read, and the right-most entry that
is not itself a trusted proxy is the client. An entry that is not an address
gives the shared unknown source, so a bad header never gives a better source.
An invalid configuration raises SecurityRuntimeUnavailableError: it never
means that every peer is trusted.

This holds only if the ASGI client address is the real peer. uvicorn rewrites
the client address and the scheme from the proxy headers before the application
runs, unless it is started with --no-proxy-headers (its default trusts
127.0.0.1 and ::1, and FORWARDED_ALLOW_IPS widens that). Production and staging
must start uvicorn with --no-proxy-headers and --no-server-header and rely only
on CARELOG_TRUSTED_PROXY_CIDRS. The startup check refuses to start when
FORWARDED_ALLOW_IPS is set.
"""

import ipaddress
import os
from collections.abc import Mapping

from fastapi import Request
from starlette.datastructures import Headers

from carelog.api.auth_errors import SecurityRuntimeUnavailableError
from carelog.security.rate_limit_source import TrustedSourceContext
from carelog.security.rate_limit_source import trusted_source_from_ingress_address

TRUSTED_PROXY_VARIABLE = "CARELOG_TRUSTED_PROXY_CIDRS"
FORWARDED_FOR_HEADER = "x-forwarded-for"
FORWARDED_PROTO_HEADER = "x-forwarded-proto"

# Bounds of the work for one request and of the configuration.
MAX_TRUSTED_PROXY_NETWORKS = 64
MAX_FORWARDED_HEADER_LENGTH = 2048
MAX_FORWARDED_ENTRIES = 32
MAX_CONFIG_LENGTH = 4096


def parse_trusted_proxy_networks(text: object) -> tuple:
    """Return the networks of a comma separated list of CIDR values.

    An empty text gives an empty tuple (no proxy is trusted). Any value that is
    not a valid network raises SecurityRuntimeUnavailableError.
    """
    if text is None:
        return ()
    if type(text) is not str:
        raise SecurityRuntimeUnavailableError()
    if len(text) > MAX_CONFIG_LENGTH:
        raise SecurityRuntimeUnavailableError()
    if text.strip() == "":
        return ()

    networks = []
    failed = False
    for part in text.split(","):
        value = part.strip()
        if value == "":
            failed = True
            break
        network = _parse_network(value)
        if network is None:
            failed = True
            break
        networks.append(network)

    if failed:
        raise SecurityRuntimeUnavailableError()
    if len(networks) > MAX_TRUSTED_PROXY_NETWORKS:
        raise SecurityRuntimeUnavailableError()
    return tuple(networks)


def load_trusted_proxy_networks(environ: Mapping | None = None) -> tuple:
    """Read CARELOG_TRUSTED_PROXY_CIDRS. The default is an empty tuple."""
    if environ is None:
        environ = os.environ
    return parse_trusted_proxy_networks(environ.get(TRUSTED_PROXY_VARIABLE))


def is_trusted_proxy_peer(peer: object, trusted_networks: tuple) -> bool:
    """Tell whether a peer address is inside the trusted proxy networks.

    An address that cannot be read is never trusted.
    """
    address = _parse_address(peer)
    if address is None:
        return False
    return _is_trusted(address, trusted_networks)


def is_forwarded_https(scope, trusted_networks: tuple) -> bool:
    """Tell whether a trusted proxy says that the request used HTTPS.

    The X-Forwarded-Proto header counts only when the immediate peer is inside
    the trusted proxy networks and the header has exactly one value "https".
    """
    peer = None
    client = scope.get("client")
    if client is not None:
        peer = client[0]
    if not is_trusted_proxy_peer(peer, trusted_networks):
        return False

    values = Headers(scope=scope).getlist(FORWARDED_PROTO_HEADER)
    if len(values) != 1:
        return False
    if values[0].strip().lower() != "https":
        return False
    return True


def get_trusted_source(request: Request, trusted_networks: tuple) -> TrustedSourceContext:
    """Return the trusted source of a request. See the module text."""
    peer = _get_peer_address(request)
    peer_address = _parse_address(peer)

    if peer_address is None:
        # An unusable peer address gives the shared unknown source.
        return trusted_source_from_ingress_address(None)
    if not _is_trusted(peer_address, trusted_networks):
        return trusted_source_from_ingress_address(peer)

    client = _find_forwarded_client(request, trusted_networks)
    if client is None:
        return trusted_source_from_ingress_address(peer)
    return trusted_source_from_ingress_address(client)


def _get_peer_address(request: Request) -> str | None:
    client = request.client
    if client is None:
        return None
    host = client.host
    if type(host) is not str:
        return None
    return host


def _parse_network(value: str) -> object | None:
    network = None
    try:
        network = ipaddress.ip_network(value, strict=False)
    except ValueError:
        network = None
    return network


def _parse_address(value: object) -> object | None:
    if type(value) is not str:
        return None
    if len(value) == 0:
        return None
    if len(value) > 64:
        return None
    address = None
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        address = None
    if address is None:
        return None
    if address.version == 6:
        mapped = address.ipv4_mapped
        if mapped is not None:
            address = mapped
    return address


def _is_trusted(address: object, trusted_networks: tuple) -> bool:
    for network in trusted_networks:
        if address in network:
            return True
    return False


def _find_forwarded_client(request: Request, trusted_networks: tuple) -> str | None:
    """Return the right-most X-Forwarded-For entry that is not a trusted proxy.

    Returns None when there is no usable header and the peer itself is the
    client. An entry that is not an address gives the text "invalid", which
    trusted_source_from_ingress_address turns into the shared unknown source.
    """
    values = request.headers.getlist(FORWARDED_FOR_HEADER)
    if len(values) == 0:
        return None

    entries = []
    for value in values:
        if len(value) > MAX_FORWARDED_HEADER_LENGTH:
            return "invalid"
        for part in value.split(","):
            entries.append(part.strip())
    if len(entries) > MAX_FORWARDED_ENTRIES:
        return "invalid"

    index = len(entries) - 1
    while index >= 0:
        address = _parse_address(entries[index])
        if address is None:
            return "invalid"
        if not _is_trusted(address, trusted_networks):
            return entries[index]
        index -= 1

    # Every entry is a trusted proxy, so the peer is the best known source.
    return None
