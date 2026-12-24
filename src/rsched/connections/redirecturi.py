"""Whether an OAuth redirect target is one a provider refuses before it asks for consent: a
host that is, or resolves to, a private address. The verdict is a CAVEAT, never a refusal —
acceptance is the provider's call and resolution here need not match resolution there — so
the flow still hands out its authorize URL and the user decides. A name this machine cannot
resolve says nothing.
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse


def resolve_host(host: str) -> list[str]:
    """Every address `host` resolves to on this machine. Reached through the module, never a
    from-import, so a test can replace it without touching DNS.
    """
    # element 0 of a sockaddr is typed str | int across address families; it is the address
    return sorted({str(info[4][0]) for info in socket.getaddrinfo(host, None)})


def _unroutable(addr: str) -> bool:
    """Private, loopback or link-local, in IPv4 or IPv6. Anything unparseable is not a finding."""
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local


def private_host_caveat(redirect_uri: str) -> str:
    """One sentence naming the host, the cause and the remedy — or "" when there is nothing to
    say (a routable target, an unparseable one, a name this machine cannot resolve).
    """
    host = urlparse(redirect_uri).hostname or ""
    if not host:
        return ""
    try:
        ipaddress.ip_address(host)
        addrs = [host]
    except ValueError:
        try:
            addrs = resolve_host(host)
        except OSError:
            return ""
    bad = [a for a in addrs if _unroutable(a)]
    if not bad:
        return ""
    where = host if bad == [host] else f"{host} ({', '.join(bad)})"
    return (f"The redirect target {where} is a private address (LAN, loopback or link-local). "
            "Google refuses an authorization request whose redirect_uri is a private IP before "
            'it shows any consent screen — its error page reads "device_id and device_name are '
            'required for private IP" — so this consent will almost certainly fail, and no '
            "token is at risk either way. Remedy: set the instance public_url to the external "
            "https base a browser reaches this instance at (a tunnel or reverse-proxy "
            "hostname), and register that exact callback in the provider's OAuth app.")
