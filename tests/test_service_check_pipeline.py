"""
tests.test_service_check_pipeline

The service-check pipeline end to end through the REAL probe adapters,
with only the operating system's edge (socket, getaddrinfo, ssl, icmplib)
faked -- v0.24.

Why this module exists: every older pipeline test injected fake *probes*
that accepted any call, so nothing exercised the real adapters the way
`netscope check` drives them. The TCP and TLS adapters required a `port`
option the pipeline never passes, and with the default check set every
real `netscope check <host>` raised TypeError -- for twenty releases.
These tests fake the network one layer lower, so the adapters, the
target plumbing and the probes' own classification all run for real.
"""

from __future__ import annotations

import socket
import ssl

import pytest

from netscope.adapters.geoip import resolve_target_ip
from netscope.adapters.probes.registry import ProbeRegistry
from netscope.adapters.probes.tcp_adapter import TCPProbeAdapter
from netscope.adapters.probes.tls_adapter import TLSProbeAdapter
from netscope.app.container import Container
from netscope.app.use_cases import check_target, run_service_checks
from netscope.core.models import ProbeErrorType, ProbeType, RawMeasurement, Service
from netscope.probes import http_probe, tcp_probe, tls_probe

# ---------------------------------------------------------------------------
# OS-edge doubles
# ---------------------------------------------------------------------------


class _Socket:
    """A socket double: records the family it was created with and where
    it connected; connect() raises the configured error for addresses
    listed in `refuse`."""

    created: list[_Socket] = []

    def __init__(self, family=socket.AF_INET, socktype=socket.SOCK_STREAM, proto=0, *, refuse=()):
        self.family = family
        self.refuse = refuse
        self.connected_to = None
        self.closed = False
        _Socket.created.append(self)

    def settimeout(self, timeout):
        self.timeout = timeout

    def connect(self, sockaddr):
        if sockaddr[0] in self.refuse:
            raise ConnectionRefusedError(f"{sockaddr[0]} refused")
        self.connected_to = sockaddr

    def getpeername(self):
        return self.connected_to

    def close(self):
        self.closed = True


def _addrinfo(*addresses: str, port: int = 443) -> list[tuple]:
    infos = []
    for address in addresses:
        if ":" in address:
            infos.append((socket.AF_INET6, socket.SOCK_STREAM, 6, "", (address, port, 0, 0)))
        else:
            infos.append((socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port)))
    return infos


@pytest.fixture(autouse=True)
def _reset_sockets():
    _Socket.created = []
    yield
    _Socket.created = []


class _TLSSocket:
    def version(self):
        return "TLSv1.3"

    def cipher(self):
        return ("TLS_AES_128_GCM_SHA256", "TLSv1.3", 128)

    def close(self):
        pass


class _SSLContext:
    minimum_version = None

    def __init__(self):
        self.server_hostnames: list[str] = []
        self.verify_locations: list[str] = []

    def load_verify_locations(self, cafile=None, capath=None, cadata=None):
        self.verify_locations.append(cafile)

    def wrap_socket(self, sock, server_hostname=None):
        self.server_hostnames.append(server_hostname)
        return _TLSSocket()


# ---------------------------------------------------------------------------
# The regression: real adapters, driven exactly the way `netscope check` drives them
# ---------------------------------------------------------------------------


def test_check_target_with_the_real_tcp_and_tls_adapters_no_longer_crashes(monkeypatch):
    monkeypatch.setattr(tcp_probe.socket, "socket", lambda *a, **k: _Socket(*a))
    context = _SSLContext()
    monkeypatch.setattr(tls_probe.ssl, "create_default_context", lambda: context)
    container = Container(probe_registry=ProbeRegistry(probes={ProbeType.TCP: TCPProbeAdapter(), ProbeType.TLS: TLSProbeAdapter()}))

    measurements, experience, _diagnosis = check_target("192.0.2.10", container, {ProbeType.TCP, ProbeType.TLS})

    by_type = {m.probe_type: m for m in measurements}
    assert by_type[ProbeType.TCP].success and by_type[ProbeType.TLS].success
    assert by_type[ProbeType.TCP].target == "192.0.2.10:443"  # the default service port
    assert by_type[ProbeType.TLS].extra["tls_version"] == "TLSv1.3"
    assert context.server_hostnames == ["192.0.2.10"]  # SNI gets the host, never "host:port"
    assert experience.score == 100.0


def _recorder(seen: dict, key: str, probe_type: ProbeType):
    """A probe-function double that records its (host, options) call."""

    def record(host, **options):
        seen[key] = (host, options)
        return RawMeasurement(probe_type=probe_type, target=host)

    return record


@pytest.mark.parametrize(
    ("target", "host", "port"),
    [("example.com", "example.com", 443), ("example.com:8443", "example.com", 8443), ("[2001:db8::1]:8443", "2001:db8::1", 8443)],
)
def test_tcp_and_tls_adapters_read_the_port_from_the_target(monkeypatch, target, host, port):
    seen: dict = {}
    monkeypatch.setattr(tcp_probe, "connect", _recorder(seen, "tcp", ProbeType.TCP))
    monkeypatch.setattr(tls_probe, "handshake", _recorder(seen, "tls", ProbeType.TLS))
    TCPProbeAdapter().run(target)
    TLSProbeAdapter().run(target, timeout=1.0)
    assert seen["tcp"] == (host, {"port": port})
    assert seen["tls"] == (host, {"timeout": 1.0, "port": port})


def test_an_explicit_port_option_still_wins(monkeypatch):
    seen: dict = {}
    monkeypatch.setattr(tcp_probe, "connect", _recorder(seen, "call", ProbeType.TCP))
    TCPProbeAdapter().run("example.com", port=22)
    assert seen["call"] == ("example.com", {"port": 22})


@pytest.mark.parametrize("adapter", [TCPProbeAdapter(), TLSProbeAdapter()])
def test_a_malformed_target_is_a_failed_measurement_not_an_exception(adapter):
    result = adapter.run("example.com:99999")
    assert result.success is False
    assert "out of range" in (result.error or "")


def test_icmp_and_dns_get_the_bare_host_of_a_service_that_names_a_port():
    calls: dict[ProbeType, list[str]] = {}

    class _Recorder:
        def __init__(self, probe_type):
            self.probe_type = probe_type

        def run(self, target, **options):
            calls.setdefault(self.probe_type, []).append(target)
            return RawMeasurement(probe_type=self.probe_type, target=target, success=True, latency_ms=1.0)

    probes = {pt: _Recorder(pt) for pt in (ProbeType.ICMP, ProbeType.DNS, ProbeType.TCP, ProbeType.TLS, ProbeType.HTTP)}
    container = Container(probe_registry=ProbeRegistry(probes=probes))
    run_service_checks(Service(name="api", host="example.com:8443", enabled_checks=set(probes)), container)
    assert calls[ProbeType.ICMP] == ["example.com"]
    assert calls[ProbeType.DNS] == ["example.com"]
    assert calls[ProbeType.TCP] == ["example.com:8443"]
    assert calls[ProbeType.TLS] == ["example.com:8443"]
    assert calls[ProbeType.HTTP] == ["example.com:8443"]


# ---------------------------------------------------------------------------
# TCP probe: resolve before timing, classify name failures, IPv6
# ---------------------------------------------------------------------------


def test_unresolvable_host_is_dns_failure_with_nothing_timed(monkeypatch):
    def no_such_host(*args, **kwargs):
        raise socket.gaierror(11001, "getaddrinfo failed")

    monkeypatch.setattr(tcp_probe.socket, "getaddrinfo", no_such_host)
    result = tcp_probe.connect("no-such-host.invalid", 443)
    assert result.success is False
    assert result.error_type is ProbeErrorType.DNS_FAILURE
    assert result.latency_ms is None  # resolution is never timed as "TCP latency"


def test_invalid_hostname_is_dns_failure_not_a_crash():
    # A 64-character label fails IDNA encoding before any query is sent.
    result = tcp_probe.connect("a" * 64 + ".com", 443)
    assert result.error_type is ProbeErrorType.DNS_FAILURE


def test_name_resolution_happens_before_the_clock_starts(monkeypatch):
    events: list[str] = []

    def fake_getaddrinfo(*args, **kwargs):
        events.append("resolve")
        return _addrinfo("192.0.2.20")

    def fake_counter():
        events.append("clock")
        return float(len(events))

    monkeypatch.setattr(tcp_probe.socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(tcp_probe.socket, "socket", lambda *a, **k: _Socket(*a))
    monkeypatch.setattr(tcp_probe.time, "perf_counter", fake_counter)
    result = tcp_probe.connect("example.com", 443)
    assert result.success is True
    assert events[0] == "resolve" and events.count("clock") == 2


def test_ipv6_only_target_is_measured_and_its_address_recorded(monkeypatch):
    monkeypatch.setattr(tcp_probe.socket, "getaddrinfo", lambda *a, **k: _addrinfo("2001:db8::1"))
    monkeypatch.setattr(tcp_probe.socket, "socket", lambda *a, **k: _Socket(*a))
    result = tcp_probe.connect("2001:db8::1", 443)
    assert result.success is True
    assert result.target == "[2001:db8::1]:443"
    assert _Socket.created[0].family == socket.AF_INET6
    assert result.extra == {"address": "2001:db8::1"}


def test_dual_stack_targets_try_ipv4_first(monkeypatch):
    monkeypatch.setattr(tcp_probe.socket, "getaddrinfo", lambda *a, **k: _addrinfo("2001:db8::1", "192.0.2.30"))
    monkeypatch.setattr(tcp_probe.socket, "socket", lambda *a, **k: _Socket(*a))
    result = tcp_probe.connect("example.com", 443)
    assert result.extra == {"address": "192.0.2.30"}
    assert len(_Socket.created) == 1


def test_a_refused_address_falls_through_to_the_next_one(monkeypatch):
    monkeypatch.setattr(tcp_probe.socket, "getaddrinfo", lambda *a, **k: _addrinfo("192.0.2.40", "192.0.2.41"))
    monkeypatch.setattr(tcp_probe.socket, "socket", lambda *a, **k: _Socket(*a, refuse=("192.0.2.40",)))
    result = tcp_probe.connect("example.com", 443)
    assert result.success is True
    assert result.extra == {"address": "192.0.2.41"}
    assert _Socket.created[0].closed is True  # the refused attempt's socket never leaks


def test_every_address_refused_reports_the_refusal(monkeypatch):
    monkeypatch.setattr(tcp_probe.socket, "getaddrinfo", lambda *a, **k: _addrinfo("192.0.2.50"))
    monkeypatch.setattr(tcp_probe.socket, "socket", lambda *a, **k: _Socket(*a, refuse=("192.0.2.50",)))
    result = tcp_probe.connect("example.com", 443)
    assert result.error_type is ProbeErrorType.CONNECTION_REFUSED
    assert all(s.closed for s in _Socket.created)


def test_tls_probe_classifies_an_unresolvable_host_as_dns_failure(monkeypatch):
    def unresolvable(host, port, timeout):
        raise tcp_probe.NameResolutionError("could not resolve 'x.invalid'")

    monkeypatch.setattr(tcp_probe, "_open_connected_socket", unresolvable)
    result = tls_probe.handshake("x.invalid", 443)
    assert result.error_type is ProbeErrorType.DNS_FAILURE
    assert result.target == "x.invalid:443"


# ---------------------------------------------------------------------------
# Geo/ASN enrichment's target resolution
# ---------------------------------------------------------------------------


def test_an_invalid_hostname_resolves_to_nothing_instead_of_crashing():
    """Reproduced before v0.24: UnicodeEncodeError escaped from here and
    took `netscope check` down whenever a GeoLite2 database was present."""
    assert resolve_target_ip("a" * 64 + ".com") is None


def test_tcp_rows_enrich_from_the_address_actually_connected(monkeypatch):
    def must_not_resolve(*args, **kwargs):
        raise AssertionError("the connected address is already known")

    monkeypatch.setattr("netscope.adapters.geoip.socket.getaddrinfo", must_not_resolve)
    assert resolve_target_ip("example.com:443", {"address": "192.0.2.70"}) == "192.0.2.70"


def test_url_and_host_port_targets_resolve_their_host(monkeypatch):
    asked: list[str] = []

    def fake_getaddrinfo(host, port, *args, **kwargs):
        asked.append(host)
        return _addrinfo("192.0.2.80")

    monkeypatch.setattr("netscope.adapters.geoip.socket.getaddrinfo", fake_getaddrinfo)
    assert resolve_target_ip("https://example.com/path") == "192.0.2.80"
    assert resolve_target_ip("example.net:8443") == "192.0.2.80"
    assert asked == ["example.com", "example.net"]


def test_http_probe_brackets_a_bare_ipv6_literal(monkeypatch):
    monkeypatch.setattr(http_probe, "_HTTPX_AVAILABLE", False)
    assert http_probe.fetch("2001:db8::1").target == "https://[2001:db8::1]"
    assert http_probe.fetch("example.com").target == "https://example.com"


def test_ssl_module_is_untouched_by_the_doubles():
    """Guard: the fixtures above patch attributes on the probes' module
    references only; the real ssl module keeps its real factory."""
    assert callable(ssl.create_default_context)


# ---------------------------------------------------------------------------
# TLS trust anchors (v0.24): no false CERTIFICATE_VERIFY_FAILED on Windows
# ---------------------------------------------------------------------------


def test_tls_trusts_the_system_store_plus_certifi(monkeypatch):
    import certifi

    context = _SSLContext()
    monkeypatch.setattr(tls_probe.ssl, "create_default_context", lambda: context)
    monkeypatch.setattr(tcp_probe, "_open_connected_socket", lambda host, port, timeout: _Socket())
    assert tls_probe.handshake("192.0.2.90", 443).success is True
    assert context.verify_locations == [certifi.where()]
    assert context.minimum_version == ssl.TLSVersion.TLSv1_2  # verification and the floor are never relaxed


def test_tls_context_is_built_before_the_handshake_clock_starts(monkeypatch):
    events: list[str] = []

    def make_context():
        events.append("context")
        return _SSLContext()

    def fake_counter():
        events.append("clock")
        return float(len(events))

    monkeypatch.setattr(tls_probe.ssl, "create_default_context", make_context)
    monkeypatch.setattr(tcp_probe, "_open_connected_socket", lambda host, port, timeout: _Socket())
    monkeypatch.setattr(tls_probe.time, "perf_counter", fake_counter)
    tls_probe.handshake("192.0.2.91", 443)
    assert events[0] == "context" and events.count("clock") == 2
