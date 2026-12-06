"""
netscope.core.targets

Pure parsing of the target strings the check pipeline passes around.

WHY THIS MODULE EXISTS
----------------------
One service check fans a single user-supplied host out to five probes,
and each probe has its own idea of what a target is:

- ICMP and DNS want a bare host (`example.com`, `192.0.2.1`, `2001:db8::1`);
- TCP and TLS want a host *and* a port, and record their measurement under
  `host:port` (`example.com:443`, `[2001:db8::1]:443`);
- HTTP wants a URL, and records its measurement under it
  (`https://example.com`).

Before v0.24 the pipeline handed the raw host to every probe, so the TCP
and TLS adapters -- whose probes require a port -- raised TypeError on
every real run (`netscope check example.com` crashed with the default
check set), and anything that groups measurements by host (the TUI's
services board, geo enrichment) silently split one host into three
unrelated targets. These helpers give every layer the same answer to
"which host, which port" without any of them doing I/O.

Standard library only -- `core` imports nothing else (adr-001).
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

#: The port the TCP and TLS checks use when the target names none.
#: Service checks ask "is this service reachable and does its TLS work?",
#: and HTTPS is the one service every host the pipeline checks is
#: expected to speak -- the same port the HTTP check's https:// default
#: lands on.
DEFAULT_SERVICE_PORT = 443

_SCHEME_DEFAULT_PORTS = {"http": 80, "https": 443}


def _is_ip_literal(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True


def split_host_port(target: str, default_port: int = DEFAULT_SERVICE_PORT) -> tuple[str, int]:
    """Split a check target into `(host, port)`.

    Accepted shapes:

    - `example.com`, `192.0.2.1`, `2001:db8::1` -> the default port
      (a bare IPv6 literal is never split on its colons);
    - `example.com:8443`, `192.0.2.1:8443`, `[2001:db8::1]:8443`;
    - `[2001:db8::1]` -> the default port;
    - a URL (`https://example.com:8443/path`) -> its host, and its port or
      the scheme's well-known one.

    Raises ValueError for a port that is not an integer in 1-65535 or an
    empty host -- a caller error the CLI reports, never a guess.
    """
    text = target.strip()
    if "://" in text:
        parts = urlsplit(text)
        host = parts.hostname or ""
        try:
            explicit = parts.port
        except ValueError as exc:  # urlsplit validates the range lazily
            raise ValueError(f"invalid port in {target!r}") from exc
        port = explicit if explicit is not None else _SCHEME_DEFAULT_PORTS.get(parts.scheme.lower(), default_port)
        if not host:
            raise ValueError(f"no host in {target!r}")
        return host, port

    if text.startswith("["):
        closing = text.find("]")
        if closing < 0:
            raise ValueError(f"unbalanced '[' in {target!r}")
        host = text[1:closing]
        rest = text[closing + 1 :]
        if not rest:
            port = default_port
        elif rest.startswith(":"):
            port = _parse_port(rest[1:], target)
        else:
            raise ValueError(f"unexpected text after ']' in {target!r}")
    elif text.count(":") == 1:
        host, _, port_text = text.partition(":")
        port = _parse_port(port_text, target)
    else:
        # No colon, or several (a bare IPv6 literal): the whole text is the host.
        host, port = text, default_port

    if not host:
        raise ValueError(f"no host in {target!r}")
    return host, port


def _parse_port(text: str, target: str) -> int:
    if not text.isdigit():
        raise ValueError(f"invalid port {text!r} in {target!r}")
    port = int(text)
    if not 1 <= port <= 65535:
        raise ValueError(f"port {port} out of range 1-65535 in {target!r}")
    return port


def host_of(target: str) -> str:
    """The host a measurement target refers to, for grouping and lookups.

    `example.com:443` -> `example.com`, `[2001:db8::1]:443` ->
    `2001:db8::1`, `https://example.com/path` -> `example.com`; a bare host
    or IP literal is returned unchanged. Never raises: a string that does
    not parse is its own host (grouping must not fail on odd history rows).
    """
    try:
        host, _port = split_host_port(target)
    except ValueError:
        return target.strip()
    return host


def format_host_port(host: str, port: int) -> str:
    """`host:port`, bracketing IPv6 literals (`[2001:db8::1]:443`) so the
    result parses back through `split_host_port` unambiguously."""
    if ":" in host and _is_ip_literal(host):
        return f"[{host}]:{port}"
    return f"{host}:{port}"
