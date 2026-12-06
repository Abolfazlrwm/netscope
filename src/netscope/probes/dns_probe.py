"""
DNS probe.

Uses `dnspython` (ISC license) as a library dependency.

Which resolver answers (v0.24): with no explicit `resolver_ip`, the
probe asks the nameservers the system configuration lists, in order,
one at a time, each attempt bounded by `timeout` -- and the first
server that ANSWERS (positively or negatively) is the measurement.
Before v0.24 the probe handed the whole list to one dnspython resolver
whose lifetime equalled the per-server timeout, so only the first
server was ever tried. On Windows dnspython reads every adapter's
registry entries, including virtual ones the OS itself never queries
(a WSL/Hyper-V vEthernet's resolver, a disconnected VPN's), and one dead
entry at the head of the list turned every DNS check into a false
timeout while the OS resolver worked fine. Servers that did not answer
are kept as evidence (`extra["unresponsive_nameservers"]`) rather than
hidden, and the reported latency is the answering server's own.
"""

from __future__ import annotations

import time
from typing import Any

from netscope.core.models import ProbeType, RawMeasurement, utcnow

try:
    import dns.exception
    import dns.resolver

    _DNSPYTHON_AVAILABLE = True
except ImportError:
    _DNSPYTHON_AVAILABLE = False

#: At most this many configured nameservers are tried per lookup, which
#: bounds a fully dead configuration at `timeout * _MAX_NAMESERVERS_TRIED`.
_MAX_NAMESERVERS_TRIED = 3


def resolve(
    hostname: str,
    record_type: str = "A",
    resolver_ip: str | None = None,
    timeout: float = 2.0,
) -> RawMeasurement:
    """Resolve `hostname` and time the query.

    `resolver_ip` pins one nameserver; otherwise the system's configured
    nameservers are tried in order until one answers (see the module
    docstring). A definitive answer -- NXDOMAIN, no record of the
    requested type, an invalid name -- ends the attempt immediately: it
    is the resolver's verdict, not a resolver failure, so asking the
    next server would only hide it.
    """
    resolver_label = resolver_ip or "system default"
    if not _DNSPYTHON_AVAILABLE:
        return RawMeasurement(
            probe_type=ProbeType.DNS,
            target=hostname,
            success=False,
            error="dnspython not installed",
        )

    nameservers: list[Any]
    if resolver_ip:
        nameservers = [resolver_ip]
    else:
        try:
            # dnspython >= 2.4 may hold Nameserver objects (DoH/DoT
            # entries) next to plain IP strings; both are handed back to
            # a resolver as-is, and _label() names them for the evidence.
            nameservers = list(dns.resolver.Resolver().nameservers)
        except Exception as exc:  # noqa: BLE001 -- e.g. NoResolverConfiguration in a minimal container
            return RawMeasurement(
                probe_type=ProbeType.DNS,
                target=hostname,
                timestamp=utcnow(),
                success=False,
                error=f"no usable DNS resolver configuration: {exc}",
                extra={"resolver": resolver_label},
            )
        if not nameservers:
            return RawMeasurement(
                probe_type=ProbeType.DNS,
                target=hostname,
                timestamp=utcnow(),
                success=False,
                error="no DNS nameservers are configured",
                extra={"resolver": resolver_label},
            )

    unresponsive: list[str] = []
    last_error: Exception | None = None
    last_elapsed_ms: float | None = None
    for nameserver in nameservers[:_MAX_NAMESERVERS_TRIED]:
        resolver = dns.resolver.Resolver(configure=False)
        resolver.nameservers = [nameserver]
        resolver.timeout = timeout
        resolver.lifetime = timeout
        start = time.perf_counter()
        try:
            answer = resolver.resolve(hostname, record_type)
        except (dns.exception.Timeout, dns.resolver.NoNameservers) as exc:
            # This server did not answer (timeout, SERVFAIL/REFUSED):
            # a stub resolver moves on to the next one, and so do we.
            last_elapsed_ms = (time.perf_counter() - start) * 1000
            last_error = exc
            unresponsive.append(_label(nameserver))
            continue
        except Exception as exc:  # noqa: BLE001 -- NXDOMAIN, NoAnswer, invalid names: a verdict, not a dead server
            elapsed_ms = (time.perf_counter() - start) * 1000
            return RawMeasurement(
                probe_type=ProbeType.DNS,
                target=hostname,
                timestamp=utcnow(),
                success=False,
                latency_ms=elapsed_ms,
                error=str(exc),
                extra=_extra(resolver_label, _label(nameserver), unresponsive),
            )
        elapsed_ms = (time.perf_counter() - start) * 1000
        extra = _extra(resolver_label, _label(nameserver), unresponsive)
        extra["answers"] = [r.to_text() for r in answer]
        return RawMeasurement(
            probe_type=ProbeType.DNS,
            target=hostname,
            timestamp=utcnow(),
            success=True,
            latency_ms=elapsed_ms,
            extra=extra,
        )

    return RawMeasurement(
        probe_type=ProbeType.DNS,
        target=hostname,
        timestamp=utcnow(),
        success=False,
        latency_ms=last_elapsed_ms,
        error=str(last_error) if last_error is not None else "no nameserver answered",
        extra=_extra(resolver_label, None, unresponsive),
    )


def _extra(resolver_label: str, nameserver: str | None, unresponsive: list[str]) -> dict:
    extra: dict = {"resolver": resolver_label}
    if nameserver is not None:
        extra["nameserver"] = nameserver
    if unresponsive:
        extra["unresponsive_nameservers"] = list(unresponsive)
    return extra


def _label(nameserver: Any) -> str:
    """A readable name for one configured nameserver: the IP string
    itself, or a Nameserver object's address."""
    if isinstance(nameserver, str):
        return nameserver
    address = getattr(nameserver, "address", None)
    return address if isinstance(address, str) else str(nameserver)
