"""
Tests for the v0.2 adapters: default-gateway detection (platform
parsers + policy) and bounded concurrent hostname resolution.
"""

from __future__ import annotations

from netscope.adapters.discovery.gateway_detector import (
    GatewayDetector,
    _detect_linux,
    _detect_macos,
    _detect_windows,
    detect_default_gateway,
)
from netscope.adapters.discovery.hostname_resolver import HostnameResolver

# ---------------------------------------------------------------------------
# Gateway detection -- parser-level tests (no real OS calls)
# ---------------------------------------------------------------------------


def test_linux_parser_extracts_default_gateway(monkeypatch, tmp_path):
    proc = tmp_path / "route"
    proc.write_text(
        "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\tMTU\tWindow\tIRTT\n"
        "wlan0\t00000000\t0101A8C0\t0003\t0\t0\t600\t00000000\t0\t0\t0\n"
        "wlan0\t0001A8C0\t00000000\t0003\t0\t0\t600\tFFF00000\t0\t0\t0\n"
    )
    import netscope.adapters.discovery.gateway_detector as gd

    monkeypatch.setattr(gd, "_PROC_NET_ROUTE", proc)
    assert _detect_linux() == "192.168.1.1"


def test_linux_parser_returns_none_without_default_route(monkeypatch, tmp_path):
    proc = tmp_path / "route"
    proc.write_text("Iface\tDestination\tGateway\tFlags\nwlan0\t0001A8C0\t00000000\t0003\n")
    import netscope.adapters.discovery.gateway_detector as gd

    monkeypatch.setattr(gd, "_PROC_NET_ROUTE", proc)
    assert _detect_linux() is None


def test_linux_parser_survives_missing_proc_file(monkeypatch, tmp_path):
    import netscope.adapters.discovery.gateway_detector as gd

    monkeypatch.setattr(gd, "_PROC_NET_ROUTE", tmp_path / "does-not-exist")
    assert _detect_linux() is None


def test_macos_parser_extracts_gateway(monkeypatch):
    import netscope.adapters.discovery.gateway_detector as gd

    class FakeCompleted:
        stdout = "   route to: default\ndestination: default\n    gateway: 192.168.1.254\n  interface: en0\n"

    monkeypatch.setattr(gd.shutil, "which", lambda name: "/sbin/route")
    monkeypatch.setattr(gd.subprocess, "run", lambda *a, **kw: FakeCompleted())
    assert _detect_macos() == "192.168.1.254"


def test_windows_parser_extracts_gateway(monkeypatch):
    import netscope.adapters.discovery.gateway_detector as gd

    class FakeCompleted:
        stdout = (
            "Active Routes:\n"
            "Network Destination        Netmask          Gateway       Interface  Metric\n"
            "          0.0.0.0          0.0.0.0      192.168.1.1    192.168.1.100     25\n"
            "     192.168.1.0  255.255.255.0        On-link         192.168.1.100    281\n"
        )

    monkeypatch.setattr(gd.shutil, "which", lambda name: "C:\\Windows\\route.exe")
    monkeypatch.setattr(gd.subprocess, "run", lambda *a, **kw: FakeCompleted())
    assert _detect_windows() == "192.168.1.1"


def test_detector_injected_strategy_short_circuits_platform_detection():
    detector = GatewayDetector(strategy=lambda: "10.9.9.9")
    assert detector.detect() == "10.9.9.9"


def test_detect_default_gateway_never_raises():
    # Whatever the sandbox platform reports (or fails to), the contract
    # is a str-or-None, never an exception.
    result = detect_default_gateway()
    assert result is None or isinstance(result, str)


# ---------------------------------------------------------------------------
# Hostname resolution -- bounded, concurrent, never raising
# ---------------------------------------------------------------------------


def test_resolver_resolves_localhost_addresses(monkeypatch):
    import socket

    def localhost_ptr(addr):
        return ("localhost", [], [addr])

    # macOS runners may legitimately report no PTR record for 127.0.0.1 —
    # patch the resolver's real dependency so the test stays deterministic
    # and fully offline on every platform.
    monkeypatch.setattr(socket, "gethostbyaddr", localhost_ptr)
    resolver = HostnameResolver(timeout=3.0)
    results = resolver.resolve_all(["127.0.0.1"])
    assert results["127.0.0.1"] == "localhost"


def test_resolver_handles_unresolvable_and_none_addresses(monkeypatch):
    import socket

    def no_ptr(addr):
        raise socket.herror(1, "Unknown host")

    # TEST-NET-3 (RFC 5737) has no reverse DNS. The OS resolver's real
    # answer is simulated so the suite stays offline (it used to wait
    # ~4.5 s on a live lookup); None addresses are skipped.
    monkeypatch.setattr(socket, "gethostbyaddr", no_ptr)
    resolver = HostnameResolver(timeout=2.0)
    results = resolver.resolve_all([None, "203.0.113.1"])
    assert results["203.0.113.1"] is None
    assert all(k != "None" for k in results)


def test_resolver_deduplicates_addresses():
    resolver = HostnameResolver(timeout=3.0)
    results = resolver.resolve_all(["127.0.0.1", "127.0.0.1", "127.0.0.1"])
    assert list(results.keys()) == ["127.0.0.1"]


def test_resolver_empty_input_returns_empty_mapping():
    resolver = HostnameResolver()
    assert resolver.resolve_all([]) == {}
    assert resolver.resolve_all([None, None]) == {}


def test_resolver_never_raises_on_socket_errors(monkeypatch):
    import netscope.adapters.discovery.hostname_resolver as hr

    def boom(addr):
        raise OSError("no network")

    monkeypatch.setattr(hr, "_resolve_one", boom)
    resolver = HostnameResolver(timeout=2.0)
    assert resolver.resolve_all(["127.0.0.1"]) == {"127.0.0.1": None}


# ---------------------------------------------------------------------------
# v0.24: the default route the OS would actually use
# ---------------------------------------------------------------------------


def test_linux_picks_the_lowest_metric_default_route(monkeypatch, tmp_path):
    """A docked laptop: Wi-Fi listed first (metric 600), Ethernet second
    (metric 100). The kernel routes via Ethernet, and so must diagnose."""
    import netscope.adapters.discovery.gateway_detector as gd

    proc = tmp_path / "route"
    proc.write_text(
        "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\tMTU\tWindow\tIRTT\n"
        "wlan0\t00000000\t0101A8C0\t0003\t0\t0\t600\t00000000\t0\t0\t0\n"
        "eth0\t00000000\t0100000A\t0003\t0\t0\t100\t00000000\t0\t0\t0\n"
    )
    monkeypatch.setattr(gd, "_PROC_NET_ROUTE", proc)
    assert _detect_linux() == "10.0.0.1"


def test_linux_skips_routes_that_are_down_or_have_no_gateway_flag(monkeypatch, tmp_path):
    import netscope.adapters.discovery.gateway_detector as gd

    proc = tmp_path / "route"
    proc.write_text(
        "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\tMTU\tWindow\tIRTT\n"
        "eth0\t00000000\t0100000A\t0002\t0\t0\t10\t00000000\t0\t0\t0\n"  # RTF_UP missing: down
        "wlan0\t00000000\t0101A8C0\t0003\t0\t0\t600\t00000000\t0\t0\t0\n"
    )
    monkeypatch.setattr(gd, "_PROC_NET_ROUTE", proc)
    assert _detect_linux() == "192.168.1.1"


_ROUTE_PRINT_TWO_DEFAULTS = """\
===========================================================================
IPv4 Route Table
===========================================================================
Active Routes:
Network Destination        Netmask          Gateway       Interface  Metric
          0.0.0.0          0.0.0.0      192.168.1.1    192.168.1.100     55
          0.0.0.0          0.0.0.0       10.8.0.1        10.8.0.6       5
===========================================================================
Persistent Routes:
  Network Address          Netmask  Gateway Address  Metric
          0.0.0.0          0.0.0.0      172.16.0.1  Default
===========================================================================
"""


def test_windows_picks_the_lowest_metric_active_route_and_ignores_persistent_ones():
    from netscope.adapters.discovery.gateway_detector import _lowest_metric_active_gateway

    assert _lowest_metric_active_gateway(_ROUTE_PRINT_TWO_DEFAULTS) == "10.8.0.1"  # the VPN wins on metric
    persistent_only = _ROUTE_PRINT_TWO_DEFAULTS.split("Persistent Routes:")[1]
    assert _lowest_metric_active_gateway(persistent_only) is None  # a persistent route is not "in use"


def test_windows_parsing_does_not_depend_on_english_section_headers():
    from netscope.adapters.discovery.gateway_detector import _lowest_metric_active_gateway

    german = _ROUTE_PRINT_TWO_DEFAULTS.replace("Active Routes:", "Aktive Routen:").replace("Persistent Routes:", "Ständige Routen:")
    assert _lowest_metric_active_gateway(german) == "10.8.0.1"


def test_windows_route_print_is_decoded_leniently(monkeypatch):
    """`route print` speaks the console's OEM code page; strict decoding
    could raise UnicodeDecodeError out of `netscope diagnose`."""
    import netscope.adapters.discovery.gateway_detector as gd

    captured = {}

    class FakeCompleted:
        stdout = _ROUTE_PRINT_TWO_DEFAULTS

    def fake_run(*args, **kwargs):
        captured.update(kwargs)
        return FakeCompleted()

    monkeypatch.setattr(gd.shutil, "which", lambda name: "C:\\Windows\\route.exe")
    monkeypatch.setattr(gd.subprocess, "run", fake_run)
    assert _detect_windows() == "10.8.0.1"
    assert captured.get("errors") == "replace"


def test_resolver_returns_at_its_deadline_even_when_a_lookup_hangs():
    """v0.24: one black-holed reverse lookup used to hold `netscope route`
    for as long as the OS resolver took -- the executor's `with` exit
    waited for every lookup, whatever `timeout` said."""
    import threading
    import time

    release = threading.Event()

    def resolve(address):
        if address == "198.51.100.1":
            release.wait(10)  # a lookup the OS resolver never answers in time
            return "too-late.example"
        return "fast.example"

    resolver = HostnameResolver(timeout=0.3, resolve=resolve)
    started = time.monotonic()
    try:
        results = resolver.resolve_all(["192.0.2.1", "198.51.100.1"])
        elapsed = time.monotonic() - started
    finally:
        release.set()
    assert elapsed < 2.0
    assert results == {"192.0.2.1": "fast.example", "198.51.100.1": None}


def test_a_late_answer_never_mutates_the_returned_mapping():
    import threading
    import time

    release = threading.Event()
    finished = threading.Event()

    def resolve(address):
        release.wait(10)
        finished.set()
        return "late.example"

    results = HostnameResolver(timeout=0.1, resolve=resolve).resolve_all(["192.0.2.9"])
    release.set()
    finished.wait(5)
    time.sleep(0.05)
    assert results == {"192.0.2.9": None}


def test_a_resolver_function_that_raises_reads_as_no_hostname():
    def broken(address):
        raise RuntimeError("resolver bug")

    assert HostnameResolver(timeout=1.0, resolve=broken).resolve_all(["192.0.2.1"]) == {"192.0.2.1": None}
