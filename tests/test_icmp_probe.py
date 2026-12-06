"""
tests.test_icmp_probe

icmp_probe.ping through the real ICMP adapter, with only icmplib faked
(v0.24): fewer than two replies is "jitter not measured", never a
perfectly steady 0.0 reading; no reply fabricates no RTT bounds; and an
unresolvable or invalid name is DNS evidence, classified where the real
exception is caught.
"""

from __future__ import annotations

from netscope.adapters.probes.icmp_adapter import ICMPProbeAdapter
from netscope.core.models import ProbeErrorType
from netscope.probes import icmp_probe


class _Host:
    def __init__(self, rtts: list[float], sent: int = 4):
        self._rtts = rtts
        self.packets_sent = sent
        self.packets_received = len(rtts)
        self.is_alive = bool(rtts)
        self.packet_loss = 1 - len(rtts) / sent
        self.avg_rtt = sum(rtts) / len(rtts) if rtts else 0.0
        self.min_rtt = min(rtts) if rtts else 0.0  # icmplib's own placeholder for "no reply"
        self.max_rtt = max(rtts) if rtts else 0.0
        self.jitter = 0.0 if len(rtts) < 2 else 1.5  # icmplib reports 0.0 below two replies


def test_one_reply_is_not_a_perfectly_steady_jitter_reading(monkeypatch):
    monkeypatch.setattr(icmp_probe.icmplib, "ping", lambda *a, **k: _Host([12.0]))
    result = ICMPProbeAdapter().run("192.0.2.60")
    assert result.success is True
    assert result.jitter_ms is None  # not 0.0: jitter needs two replies
    assert result.extra["min_rtt_ms"] == 12.0


def test_no_reply_fabricates_no_rtt_bounds(monkeypatch):
    monkeypatch.setattr(icmp_probe.icmplib, "ping", lambda *a, **k: _Host([]))
    result = ICMPProbeAdapter().run("192.0.2.61")
    assert result.success is False
    assert result.jitter_ms is None
    assert result.extra["min_rtt_ms"] is None and result.extra["max_rtt_ms"] is None
    assert result.error_type is ProbeErrorType.TIMEOUT


def test_two_or_more_replies_keep_the_measured_jitter(monkeypatch):
    monkeypatch.setattr(icmp_probe.icmplib, "ping", lambda *a, **k: _Host([10.0, 11.5, 10.2]))
    assert ICMPProbeAdapter().run("192.0.2.62").jitter_ms == 1.5


def test_an_unresolvable_ping_target_is_dns_failure(monkeypatch):
    def raise_lookup(*args, **kwargs):
        raise icmp_probe.icmplib.exceptions.NameLookupError("no-such-host.invalid")

    monkeypatch.setattr(icmp_probe.icmplib, "ping", raise_lookup)
    result = ICMPProbeAdapter().run("no-such-host.invalid")
    assert result.error_type is ProbeErrorType.DNS_FAILURE


def test_an_invalid_ping_hostname_is_dns_failure(monkeypatch):
    def raise_idna(*args, **kwargs):
        raise UnicodeError("label too long")

    monkeypatch.setattr(icmp_probe.icmplib, "ping", raise_idna)
    assert ICMPProbeAdapter().run("a" * 64 + ".com").error_type is ProbeErrorType.DNS_FAILURE
