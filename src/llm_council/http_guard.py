"""Who may drive `serve` when it has no API token (GHSA-8cv5-m2vr-jq7w).

A server with no `LLM_COUNCIL_API_TOKEN` trusts whoever reaches the port. A
browser on the same machine reaches it too, on behalf of any page the operator
visits: a cross-site GET spends the server's key, and DNS rebinding makes the
answer readable. So such a server takes council requests only when:

- `Host` is listed in `LLM_COUNCIL_SERVE_ALLOWED_HOSTS`, or is loopback AND the
  connection comes from a loopback address. A rebound page still sends the
  attacker's name as Host, so this stops rebinding; a program on another
  machine that forges `Host: localhost` is not on a loopback connection.
- The browser does not mark the request cross-site (`Sec-Fetch-Site`, sent even
  when there is no `Origin`, as for an `<img>` GET), nor same-site on an
  allowlisted name (a sibling subdomain), and any `Origin` is loopback, an
  allowed host, or listed in `LLM_COUNCIL_SERVE_ALLOWED_ORIGINS`.

Pure: headers and settings in, a refusal reason or None out. A server WITH a
token never calls this; the token is the control there.
"""

import ipaddress
import re
from typing import FrozenSet, Mapping, Optional, Tuple
from urllib.parse import urlsplit

ALLOWED_HOSTS_ENV = "LLM_COUNCIL_SERVE_ALLOWED_HOSTS"
ALLOWED_ORIGINS_ENV = "LLM_COUNCIL_SERVE_ALLOWED_ORIGINS"

_HOST = re.compile(r"^(?:\[([0-9a-f:.]+)\]|([a-z0-9._-]+))(?::\d+)?$")

_HOW_TO_ALLOW = (
    "This server has no API token, so it only accepts requests made on this "
    f"machine and addressed to localhost. Set LLM_COUNCIL_API_TOKEN, or list this host in {ALLOWED_HOSTS_ENV}."
)
_HOW_TO_ALLOW_ORIGIN = (
    "This server has no API token, so it refuses requests made by another "
    f"website. Set LLM_COUNCIL_API_TOKEN, or list the site in {ALLOWED_ORIGINS_ENV}."
)


def hostname(host_header: Optional[str]) -> Optional[str]:
    """The name in a `Host` header: no port, no brackets, lowercase, no trailing
    dot. None when the header is missing or is not a plain host."""
    if not host_header:
        return None
    match = _HOST.match(host_header.strip().lower())
    if match is None:
        return None
    name = (match.group(1) or match.group(2)).rstrip(".")
    return name or None


def _is_loopback_address(address: Optional[str]) -> bool:
    """True for a loopback IP address, including an IPv4 one mapped into IPv6."""
    try:
        ip = ipaddress.ip_address(address or "")
    except ValueError:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    return (mapped or ip).is_loopback


def _is_loopback(name: str) -> bool:
    return name == "localhost" or _is_loopback_address(name)


def allowed_from_env(environ: Mapping[str, str]) -> Tuple[FrozenSet[str], FrozenSet[str]]:
    """The operator's allowed hosts and origins, normalised for comparison."""
    hosts = frozenset(
        name
        for item in environ.get(ALLOWED_HOSTS_ENV, "").split(",")
        if (name := hostname(item.strip()))
    )
    origins = frozenset(
        origin
        for item in environ.get(ALLOWED_ORIGINS_ENV, "").split(",")
        if (origin := item.strip().lower().rstrip("/"))
    )
    return hosts, origins


def refusal(
    *,
    peer: Optional[str],
    host: Optional[str],
    origin: Optional[str],
    sec_fetch_site: Optional[str],
    allowed_hosts: FrozenSet[str],
    allowed_origins: FrozenSet[str],
) -> Optional[str]:
    """Why this request is refused on a server with no token, or None.

    The reason names the setting to change and never echoes a header value.
    """
    name = hostname(host)
    if name is None:
        return _HOW_TO_ALLOW
    if name not in allowed_hosts:
        # Any program can send `Host: localhost`; believe it only when the
        # connection itself (`peer`, the client's address) is loopback too.
        if not (_is_loopback(name) and _is_loopback_address(peer)):
            return _HOW_TO_ALLOW

    # An Origin, when present, must be this machine, an allowed host, or an
    # allowed origin. `null` (a sandboxed frame, a file) is none of those.
    origin_trusted = False
    if origin is not None:
        normalised = origin.strip().lower().rstrip("/")
        try:
            parts = urlsplit(normalised)
            # Browsers send `http(s)://host[:port]`; no other scheme is trusted
            # by its host name.
            origin_name = hostname(parts.netloc) if parts.scheme in ("http", "https") else None
        except ValueError:  # a malformed bracketed host: refuse, do not crash
            origin_name = None
        origin_trusted = normalised in allowed_origins or (
            origin_name is not None and (_is_loopback(origin_name) or origin_name in allowed_hosts)
        )
        if not origin_trusted:
            return _HOW_TO_ALLOW_ORIGIN

    # A cross-site request with no Origin (an `<img>` GET) is refused outright.
    # So is a same-site one on an allowlisted name: there, a sibling subdomain
    # is someone else's page. On loopback, same-site is another local port.
    site = (sec_fetch_site or "").strip().lower()
    foreign = site == "cross-site" or (site == "same-site" and not _is_loopback(name))
    if foreign and not origin_trusted:
        return _HOW_TO_ALLOW_ORIGIN
    return None
