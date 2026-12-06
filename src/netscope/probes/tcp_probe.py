"""
netscope.probes.tcp_probe

TCP connect-timing measurement using Python's standard library only
(socket) -- no third-party library, per TASK-016's explicit requirement.
Measures TCP connection establishment time, nothing more: this probe
never sends application-level data after the handshake completes, and
always closes the socket immediately once timing is captured, whether
the attempt succeeded or failed.

Unlike icmp_probe.py/dns_probe.py (which predate structured errors and
only ever emit a free-text `error: str`, requiring their adapters to
classify errors from that string after the fact), this is a brand-new
implementation with no legacy behavior to preserve. It classifies
`error_type` directly at the point each real exception is caught, using
the actual exception types Python's socket module raises -- never
string matching. See adapters/probes/tcp_adapter.py for why the
resulting adapter is a pure pass-through with no classification logic
of its own.
"""

from __future__ import annotations

import socket
import time

from netscope.core.models import ProbeErrorType, ProbeType, RawMeasurement, utcnow
from netscope.core.targets import format_host_port


class NameResolutionError(OSError):
    """The target's name could not be turned into an address.

    Either the resolver said no (`socket.gaierror`) or the name is not a
    valid hostname at all -- an over-long or empty label makes the IDNA
    codec raise UnicodeError before any query is sent. Subclasses OSError
    so any `except OSError` written against the old helper keeps working;
    the TCP and TLS probes classify it as DNS_FAILURE, which is what the
    diagnosis engine needs to tell "the name does not resolve" apart from
    "the host refused us"."""


def _resolve_stream_addresses(host: str, port: int) -> list[tuple]:
    """Every `(family, type, proto, canonname, sockaddr)` the resolver
    offers for a TCP connection to (host, port), IPv4 first.

    IPv4-first keeps dual-stack targets measuring exactly as they did
    before v0.24 (the probe was IPv4-only); IPv6 is what lets IPv6-only
    targets -- and IPv6 literals -- be measured at all. Within a family
    the resolver's own order is kept. A numeric host (an IP literal) is
    parsed locally and never touches the network.
    """
    try:
        infos = socket.getaddrinfo(host, port, socket.AF_UNSPEC, socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise NameResolutionError(f"could not resolve {host!r}: {exc}") from exc
    except UnicodeError as exc:
        raise NameResolutionError(f"{host!r} is not a valid hostname: {exc}") from exc
    if not infos:
        raise NameResolutionError(f"could not resolve {host!r}: no addresses returned")
    return sorted(infos, key=lambda info: 0 if info[0] == socket.AF_INET else 1)


def _connect_first(addresses: list[tuple], timeout: float) -> socket.socket:
    """Connect to the first address that accepts, each attempt bounded by
    `timeout`; return the connected, still-open socket (the caller closes
    it). A socket that fails to connect is closed here before the next
    attempt -- the caller never sees it, so it must not leak. If every
    attempt fails, the last attempt's exception is raised unchanged so
    the caller can classify it by type."""
    last_error: OSError | None = None
    for family, socktype, proto, _canonname, sockaddr in addresses:
        sock = socket.socket(family, socktype, proto)
        try:
            sock.settimeout(timeout)
            sock.connect(sockaddr)
        except OSError as exc:
            sock.close()
            last_error = exc
            continue
        except BaseException:
            sock.close()
            raise
        return sock
    assert last_error is not None  # _resolve_stream_addresses never returns an empty list
    raise last_error


def _open_connected_socket(host: str, port: int, timeout: float) -> socket.socket:
    """Resolve (host, port) and connect a TCP socket to it.

    Returns the connected, still-open socket -- the caller is
    responsible for closing it. On failure nothing leaks: every socket
    that could not connect is closed before the exception propagates.

    Raises NameResolutionError when the host does not resolve, otherwise
    whatever socket.socket()/settimeout()/connect() raise for the last
    address tried; does no further classification of its own, so
    connect() (below) and tls_probe.py's handshake() (TASK-017,
    "layered on TASK-016's socket" per future-roadmap.md) share
    identical connection-establishment behavior, each classifying
    failures in its own try/except.
    """
    return _connect_first(_resolve_stream_addresses(host, port), timeout)


def connect(host: str, port: int, timeout: float = 2.0) -> RawMeasurement:
    """Attempt a TCP connection to (host, port) and time how long
    connection establishment takes.

    Uses time.perf_counter() -- a monotonic clock -- for the elapsed
    duration, never datetime (wall-clock time is unsuitable for
    measuring elapsed duration: it can jump backward or forward due to
    NTP adjustments, DST changes, or manual clock changes, which
    time.perf_counter() is immune to).

    The socket is always closed in a `finally` block, whether the
    connection succeeded or failed -- no persistent connection is ever
    left open, and no data is sent after the handshake completes.
    """
    target = format_host_port(host, port)
    # Resolve BEFORE the clock starts: this probe measures connection
    # establishment, nothing more. Timing the lookup too would let a
    # slow resolver masquerade as a slow TCP path -- exactly the
    # confusion the separate DNS check exists to prevent.
    try:
        addresses = _resolve_stream_addresses(host, port)
    except NameResolutionError as exc:
        return RawMeasurement(
            probe_type=ProbeType.TCP,
            target=target,
            timestamp=utcnow(),
            success=False,
            error=str(exc),
            error_type=ProbeErrorType.DNS_FAILURE,
        )
    start = time.perf_counter()
    sock: socket.socket | None = None
    try:
        sock = _connect_first(addresses, timeout)
        elapsed_ms = (time.perf_counter() - start) * 1000
        return RawMeasurement(
            probe_type=ProbeType.TCP,
            target=target,
            timestamp=utcnow(),
            success=True,
            latency_ms=elapsed_ms,
            extra=_address_extra(sock),
        )
    except TimeoutError:
        elapsed_ms = (time.perf_counter() - start) * 1000
        return RawMeasurement(
            probe_type=ProbeType.TCP,
            target=target,
            timestamp=utcnow(),
            success=False,
            latency_ms=elapsed_ms,
            error=f"Connection attempt to {target} timed out after {timeout}s",
            error_type=ProbeErrorType.TIMEOUT,
        )
    except ConnectionRefusedError as exc:
        elapsed_ms = (time.perf_counter() - start) * 1000
        return RawMeasurement(
            probe_type=ProbeType.TCP,
            target=target,
            timestamp=utcnow(),
            success=False,
            latency_ms=elapsed_ms,
            error=str(exc),
            error_type=ProbeErrorType.CONNECTION_REFUSED,
        )
    except PermissionError as exc:
        elapsed_ms = (time.perf_counter() - start) * 1000
        return RawMeasurement(
            probe_type=ProbeType.TCP,
            target=target,
            timestamp=utcnow(),
            success=False,
            latency_ms=elapsed_ms,
            error=str(exc),
            error_type=ProbeErrorType.PERMISSION_DENIED,
        )
    except OSError as exc:
        # Covers everything else socket.connect() can raise (e.g.
        # "Network is unreachable"; name-resolution failures are
        # classified above, before the clock starts). These are
        # intentionally NOT split into finer
        # categories (e.g. a dedicated NETWORK_UNREACHABLE) for this
        # task -- TASK-016 only adds CONNECTION_REFUSED, the one
        # category with a distinct, cleanly-typed builtin exception
        # that's common enough to justify its own bucket. Splitting
        # generic OSError further would need errno inspection for a
        # need not yet concretely justified; UNKNOWN is the deliberate,
        # honest classification for "failed, and not one of the cases
        # above" rather than a guess.
        elapsed_ms = (time.perf_counter() - start) * 1000
        return RawMeasurement(
            probe_type=ProbeType.TCP,
            target=target,
            timestamp=utcnow(),
            success=False,
            latency_ms=elapsed_ms,
            error=str(exc),
            error_type=ProbeErrorType.UNKNOWN,
        )
    finally:
        if sock is not None:
            sock.close()


def _address_extra(sock: socket.socket) -> dict:
    """`{"address": ip}` for the IP the socket actually connected to --
    evidence of which address family answered, and what geo/ASN
    enrichment should look up -- or `{}` when the platform (or a test
    double) cannot say. Absent is absent: never a fabricated value."""
    try:
        peer = sock.getpeername()
    except (OSError, AttributeError):
        return {}
    if isinstance(peer, tuple) and peer and isinstance(peer[0], str):
        return {"address": peer[0]}
    return {}
