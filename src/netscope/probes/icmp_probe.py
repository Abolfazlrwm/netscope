"""
ICMP probe.

Uses `icmplib` (LGPL-3.0) as a library dependency. We do not vendor or
modify icmplib's source -- it is installed normally via pip and imported.
"""

from __future__ import annotations

from netscope.core.models import ProbeErrorType, ProbeType, RawMeasurement, utcnow

try:
    import icmplib

    _ICMPLIB_AVAILABLE = True
except ImportError:
    _ICMPLIB_AVAILABLE = False


def ping(target: str, count: int = 4, timeout: float = 2.0, privileged: bool = True) -> RawMeasurement:
    """Run an ICMP ping sweep against `target` and return a RawMeasurement.

    `privileged=False` uses an unprivileged ICMP socket where supported
    (no root/administrator required on most modern OSes), falling back
    to privileged mode on failure.
    """
    if not _ICMPLIB_AVAILABLE:
        return RawMeasurement(
            probe_type=ProbeType.ICMP,
            target=target,
            success=False,
            error="icmplib not installed",
        )

    try:
        host = icmplib.ping(target, count=count, timeout=timeout, privileged=privileged)
    except icmplib.exceptions.SocketPermissionError:
        try:
            host = icmplib.ping(target, count=count, timeout=timeout, privileged=False)
        except Exception as exc:  # noqa: BLE001
            if _is_name_failure(exc):
                return _name_failure(target, exc)
            return RawMeasurement(
                probe_type=ProbeType.ICMP,
                target=target,
                success=False,
                error=f"permission error, unprivileged fallback also failed: {exc}",
            )
    except Exception as exc:  # noqa: BLE001
        if _is_name_failure(exc):
            return _name_failure(target, exc)
        return RawMeasurement(
            probe_type=ProbeType.ICMP,
            target=target,
            success=False,
            error=str(exc),
        )

    received = host.packets_received
    return RawMeasurement(
        probe_type=ProbeType.ICMP,
        target=target,
        timestamp=utcnow(),
        success=host.is_alive,
        latency_ms=host.avg_rtt if host.is_alive else None,
        packet_loss_pct=host.packet_loss * 100,
        # icmplib reports jitter 0.0 whenever fewer than two replies
        # arrived (and min/max 0.0 when none did) -- a fabricated
        # "perfectly steady" reading that would then be learned into the
        # jitter baseline. Fewer than two replies means jitter was not
        # measured, and "missing" is never "healthy": None, not 0.0.
        jitter_ms=getattr(host, "jitter", None) if received >= 2 else None,
        extra={
            "min_rtt_ms": host.min_rtt if received else None,
            "max_rtt_ms": host.max_rtt if received else None,
            "packets_sent": host.packets_sent,
            "packets_received": received,
        },
    )


def _is_name_failure(exc: BaseException) -> bool:
    """The target name did not resolve (icmplib's NameLookupError), or it
    is not a valid hostname at all (an over-long or empty label fails
    IDNA encoding with UnicodeError before any query is sent)."""
    name_lookup_error = getattr(icmplib.exceptions, "NameLookupError", None)
    if name_lookup_error is not None and isinstance(exc, name_lookup_error):
        return True
    return isinstance(exc, UnicodeError)


def _name_failure(target: str, exc: BaseException) -> RawMeasurement:
    """A failed sweep classified as DNS_FAILURE at the point the real
    exception is caught -- the adapter keeps a classification the probe
    already made instead of guessing one from the message text."""
    return RawMeasurement(
        probe_type=ProbeType.ICMP,
        target=target,
        success=False,
        error=f"could not resolve {target!r}: {exc}",
        error_type=ProbeErrorType.DNS_FAILURE,
    )
