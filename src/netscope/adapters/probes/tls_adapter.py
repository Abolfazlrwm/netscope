"""
Adapter making netscope.probes.tls_probe.handshake() satisfy
netscope.core.ports.Probe.

Mirrors adapters/probes/tcp_adapter.py: TLS has no legacy implementation
to preserve, so tls_probe.py itself classifies errors directly from the
real ssl/socket exception types it catches -- this adapter adds no
classification of its own.

TARGET/OPTIONS CONVENTION: the same as TCP's adapter --
run(target: str, *, port: int | None = None, timeout: float = 2.0). The
port comes from an explicit option, else from the target (`host:8443`,
`[v6]:8443`, a URL), else defaults to 443; see tcp_adapter.py for why
the pre-v0.24 "port is required" rule crashed every real service check.
The host (never the `host:port` string) is what tls_probe uses as the
TLS server_hostname for SNI and certificate verification.
"""

from __future__ import annotations

from typing import Any

from netscope.adapters.probes.tcp_adapter import resolve_host_and_port
from netscope.core.models import ProbeErrorType, ProbeType, RawMeasurement
from netscope.probes import tls_probe


class TLSProbeAdapter:
    """Satisfies netscope.core.ports.Probe by wrapping tls_probe.handshake()."""

    probe_type = ProbeType.TLS

    def run(self, target: str, **options: Any) -> RawMeasurement:
        try:
            host, resolved = resolve_host_and_port(target, options)
        except ValueError as exc:
            return RawMeasurement(probe_type=ProbeType.TLS, target=target, success=False, error=str(exc), error_type=ProbeErrorType.UNKNOWN)
        return tls_probe.handshake(host, **resolved)
