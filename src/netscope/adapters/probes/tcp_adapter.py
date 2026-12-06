"""
Adapter making netscope.probes.tcp_probe.connect() satisfy
netscope.core.ports.Probe.

Unlike the ICMP/DNS adapters (which classify errors from pre-existing
free-text strings, since icmp_probe.py/dns_probe.py predate structured
errors and only ever emitted `error: str`), TCP has no legacy
implementation to preserve unmodified. tcp_probe.py itself classifies
errors directly from the real socket exception types it catches
(name-resolution failure, TimeoutError/socket.timeout,
ConnectionRefusedError, PermissionError, generic OSError), setting
`error_type` at the exact point where the real exception is available
-- never brittle string matching. This adapter adds no classification
of its own; its one job is turning the pipeline's target string into
the (host, port) pair the probe needs.

TARGET/OPTIONS CONVENTION:

    run(target: str, *, port: int | None = None, timeout: float = 2.0)

- An explicit `port` option wins, and `target` is then the host as-is.
- Otherwise the port is read from the target itself -- `host:8443`,
  `[2001:db8::1]:8443`, or a URL -- via `core.targets.split_host_port`.
- A target that names no port uses `DEFAULT_SERVICE_PORT` (443).

History: TASK-016 made `port` a required option ("guessing a service
port would be presumptuous"). But the service-check pipeline built on
top of it (`netscope check`, `netscope service check`, the TUI board)
always calls `run(host)` with no options -- so with the default check
set, every real `netscope check <host>` raised TypeError before v0.24.
The fake probes in the test suite accepted any call, which is how it
shipped. A check of "is this service up" has exactly one sensible
default port, the HTTPS one the HTTP check also lands on, and anything
else is one `host:port` away.
"""

from __future__ import annotations

from typing import Any

from netscope.core.models import ProbeErrorType, ProbeType, RawMeasurement
from netscope.core.targets import split_host_port
from netscope.probes import tcp_probe


def resolve_host_and_port(target: str, options: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """`(host, options-with-port)` for a TCP/TLS run: an explicit `port`
    option is passed through untouched; otherwise the port comes from
    the target (or the default) and is added to a copy of the options."""
    if options.get("port") is not None:
        return target, options
    host, port = split_host_port(target)
    return host, {**options, "port": port}


class TCPProbeAdapter:
    """Satisfies netscope.core.ports.Probe by wrapping tcp_probe.connect()."""

    probe_type = ProbeType.TCP

    def run(self, target: str, **options: Any) -> RawMeasurement:
        try:
            host, resolved = resolve_host_and_port(target, options)
        except ValueError as exc:
            # A malformed target (bad port, empty host) is reported as a
            # failed measurement like any other unreachable target --
            # one bad row never takes a whole check run down.
            return RawMeasurement(probe_type=ProbeType.TCP, target=target, success=False, error=str(exc), error_type=ProbeErrorType.UNKNOWN)
        return tcp_probe.connect(host, **resolved)
