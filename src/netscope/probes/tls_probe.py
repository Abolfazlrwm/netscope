"""
netscope.probes.tls_probe

TLS handshake-timing measurement using Python's standard library only
(ssl, layered on tcp_probe's socket), per TASK-017's explicit
requirement. Like tcp_probe.py, this is a brand-new implementation with
no legacy behavior to preserve, so it classifies `error_type` directly
at the point each real exception is caught -- never string matching.

"Layered on TASK-016's socket" (future-roadmap.md's own phrasing for
this task) means: this probe reuses tcp_probe._open_connected_socket()
to establish the underlying TCP connection, rather than re-implementing
TCP connection logic here -- exactly the sharing that helper exists for.

DESIGN DECISION -- what "handshake timing" measures (documented here
since the roadmap doesn't specify this precisely): `latency_ms` on a
successful measurement represents the TLS handshake duration ALONE,
not TCP-connect-plus-handshake combined. TCP connection time is already
tcp_probe.py's own metric (TASK-016); giving this probe a separate,
handshake-only timing makes it a genuinely distinct diagnostic signal --
e.g. it lets a slow network path (TCP-layer symptom) be distinguished
from slow/expensive TLS negotiation (this probe's symptom) when
diagnosing a connection, rather than conflating the two into one number.
"""

from __future__ import annotations

import math
import ssl
import time
from datetime import UTC, datetime

from netscope.core.models import ProbeErrorType, ProbeType, RawMeasurement, utcnow
from netscope.core.targets import format_host_port
from netscope.probes import tcp_probe


def handshake(host: str, port: int, timeout: float = 2.0) -> RawMeasurement:
    """Establish a TCP connection to (host, port) via tcp_probe's shared
    connection helper, then perform a TLS handshake over it and time
    only the handshake portion, using time.perf_counter() (monotonic,
    matching tcp_probe.connect()'s own convention -- never datetime).

    The TLS/TCP socket is always closed before returning, whether the
    handshake succeeded or failed -- no persistent connection is ever
    left open, and no application data is sent after the handshake
    completes (this probe's responsibility ends at the handshake).
    """
    target = format_host_port(host, port)

    try:
        sock = tcp_probe._open_connected_socket(host, port, timeout)
    except tcp_probe.NameResolutionError as exc:
        # Checked before the generic OSError branch below: a name that
        # does not resolve is DNS evidence, not an unknown socket error.
        return RawMeasurement(
            probe_type=ProbeType.TLS,
            target=target,
            timestamp=utcnow(),
            success=False,
            error=str(exc),
            error_type=ProbeErrorType.DNS_FAILURE,
        )
    except TimeoutError:
        return RawMeasurement(
            probe_type=ProbeType.TLS,
            target=target,
            timestamp=utcnow(),
            success=False,
            error=f"TCP connection to {target} timed out before the TLS handshake could start",
            error_type=ProbeErrorType.TIMEOUT,
        )
    except ConnectionRefusedError as exc:
        return RawMeasurement(
            probe_type=ProbeType.TLS,
            target=target,
            timestamp=utcnow(),
            success=False,
            error=str(exc),
            error_type=ProbeErrorType.CONNECTION_REFUSED,
        )
    except PermissionError as exc:
        return RawMeasurement(
            probe_type=ProbeType.TLS,
            target=target,
            timestamp=utcnow(),
            success=False,
            error=str(exc),
            error_type=ProbeErrorType.PERMISSION_DENIED,
        )
    except OSError as exc:
        return RawMeasurement(
            probe_type=ProbeType.TLS,
            target=target,
            timestamp=utcnow(),
            success=False,
            error=str(exc),
            error_type=ProbeErrorType.UNKNOWN,
        )

    tls_sock: ssl.SSLSocket | None = None
    # Built before the clock starts: loading trust anchors costs tens of
    # milliseconds on some platforms, and this probe times the handshake,
    # not the local CA-store read.
    context = _verifying_context()
    start = time.perf_counter()
    try:
        # server_hostname is required by ssl.create_default_context()'s
        # default check_hostname=True / verify_mode=CERT_REQUIRED for
        # certificate hostname verification to work at all.
        tls_sock = context.wrap_socket(sock, server_hostname=host)
        elapsed_ms = (time.perf_counter() - start) * 1000
        cipher = tls_sock.cipher()
        extra: dict = {
            "tls_version": tls_sock.version(),
            "cipher": cipher[0] if cipher else None,
        }
        extra.update(_certificate_facts(tls_sock))
        return RawMeasurement(
            probe_type=ProbeType.TLS,
            target=target,
            timestamp=utcnow(),
            success=True,
            latency_ms=elapsed_ms,
            extra=extra,
        )
    except TimeoutError:
        elapsed_ms = (time.perf_counter() - start) * 1000
        return RawMeasurement(
            probe_type=ProbeType.TLS,
            target=target,
            timestamp=utcnow(),
            success=False,
            latency_ms=elapsed_ms,
            error=f"TLS handshake with {target} timed out",
            error_type=ProbeErrorType.TIMEOUT,
        )
    except ssl.SSLError as exc:
        # Covers both generic SSLError and its subclass
        # SSLCertVerificationError (certificate hostname/chain/expiry
        # failures) -- both are TLS-specific negotiation failures, kept
        # in one TLS_FAILURE bucket rather than splitting into a second
        # new enum value not required by this task.
        elapsed_ms = (time.perf_counter() - start) * 1000
        return RawMeasurement(
            probe_type=ProbeType.TLS,
            target=target,
            timestamp=utcnow(),
            success=False,
            latency_ms=elapsed_ms,
            error=str(exc),
            error_type=ProbeErrorType.TLS_FAILURE,
        )
    except OSError as exc:
        # Defensive fallback mirroring _open_connected_socket's own
        # generic OSError handling: ssl.SSLError is itself an OSError
        # subclass and is already caught above, but wrap_socket() can
        # in principle raise a plain OSError not specific to TLS
        # negotiation (e.g. the underlying socket dropping mid-handshake).
        # Classified as UNKNOWN rather than TLS_FAILURE, since it isn't
        # actually a TLS-specific failure.
        elapsed_ms = (time.perf_counter() - start) * 1000
        return RawMeasurement(
            probe_type=ProbeType.TLS,
            target=target,
            timestamp=utcnow(),
            success=False,
            latency_ms=elapsed_ms,
            error=str(exc),
            error_type=ProbeErrorType.UNKNOWN,
        )
    finally:
        if tls_sock is not None:
            tls_sock.close()
        else:
            sock.close()


def _verifying_context() -> ssl.SSLContext:
    """A certificate-verifying client context trusting the system store
    PLUS the certifi bundle, with a TLS 1.2 floor.

    Why both (v0.24): on Windows, Python's `load_default_certs()` sees
    only the root certificates already present in the local store, but
    Windows installs roots lazily, on first use, through its own TLS
    stack -- which OpenSSL never triggers. So a perfectly healthy server
    whose root the machine had not happened to fetch yet failed this
    check with CERTIFICATE_VERIFY_FAILED, while the HTTP check (httpx
    trusts certifi) succeeded against the same host. Adding certifi's
    Mozilla bundle closes that gap; keeping the system store keeps
    corporate and locally-installed CAs trusted. Verification itself is
    never relaxed. certifi ships with httpx; if it is somehow absent, the
    system store alone is used, exactly as before.
    """
    context = ssl.create_default_context()
    # Pin a modern protocol floor explicitly: don't rely on the OpenSSL
    # build's default in case it still permits TLSv1/TLSv1.1.
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        import certifi
    except ImportError:
        return context
    try:
        context.load_verify_locations(cafile=certifi.where())
    except (OSError, ssl.SSLError):
        pass  # an unreadable bundle leaves the system store in force
    return context


def _certificate_facts(tls_sock: ssl.SSLSocket) -> dict:
    """Expiry evidence from the certificate the handshake just verified
    (v0.24): `cert_not_after` (ISO 8601, UTC), `cert_days_left` (whole
    days, negative once expired) and `cert_issuer` (the issuing CA's
    organization or common name). Computed after the clock stopped, from
    data the handshake already received -- no extra network traffic.
    Returns {} when the certificate or its fields are unavailable (absent
    is absent: nothing is guessed)."""
    try:
        cert = tls_sock.getpeercert()
    except (AttributeError, ValueError, ssl.SSLError):
        return {}
    if not isinstance(cert, dict):
        return {}
    not_after = cert.get("notAfter")
    if not isinstance(not_after, str):
        return {}
    try:
        expires_at = ssl.cert_time_to_seconds(not_after)
    except ValueError:
        return {}
    facts: dict = {
        "cert_not_after": datetime.fromtimestamp(expires_at, tz=UTC).isoformat(),
        "cert_days_left": math.floor((expires_at - time.time()) / 86400),
    }
    issuer = _issuer_name(cert.get("issuer"))
    if issuer is not None:
        facts["cert_issuer"] = issuer
    return facts


def _issuer_name(issuer: object) -> str | None:
    """The issuer's organizationName, else its commonName, from the
    nested RDN tuples `getpeercert()` returns."""
    if not isinstance(issuer, tuple):
        return None
    fields: dict[str, str] = {}
    for rdn in issuer:
        if not isinstance(rdn, tuple):
            continue
        for pair in rdn:
            if isinstance(pair, tuple) and len(pair) == 2 and isinstance(pair[1], str):
                fields.setdefault(pair[0], pair[1])
    return fields.get("organizationName") or fields.get("commonName")
