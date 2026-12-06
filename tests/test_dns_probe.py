"""
tests.test_dns_probe

dns_probe.resolve with only dnspython's Resolver faked (v0.24).

Reproduced on a real Windows machine before this change: dnspython read
a WSL/Hyper-V vEthernet adapter's resolver (172.18.0.2) from the
registry and listed it first; it never answers, the single-resolver
lifetime equalled the per-server timeout, so every DNS check read as a
timeout while the OS resolver worked fine. The probe now walks the
configured servers in order and keeps the dead ones as evidence.
"""

from __future__ import annotations

from netscope.core.models import ProbeErrorType


class _Answer(list):
    pass


class _Rdata:
    def __init__(self, text: str):
        self._text = text

    def to_text(self) -> str:
        return self._text


def _fake_resolver_factory(system_nameservers: list[str], behaviour: dict[str, object], asked: list[str]):
    """A dnspython Resolver double. `behaviour` maps a nameserver to an
    exception instance (raised) or a list of answer strings (returned)."""

    class _Resolver:
        def __init__(self, configure: bool = True):
            self.nameservers = list(system_nameservers) if configure else []
            self.timeout = None
            self.lifetime = None

        def resolve(self, hostname, record_type):
            (nameserver,) = self.nameservers
            asked.append(nameserver)
            outcome = behaviour[nameserver]
            if isinstance(outcome, Exception):
                raise outcome
            return _Answer(_Rdata(a) for a in outcome)

    return _Resolver


def test_a_dead_first_nameserver_no_longer_fails_the_dns_check(monkeypatch):
    """Reproduced on Windows: dnspython listed a WSL vEthernet resolver
    first, it never answered, and every DNS check read as a timeout."""
    import dns.exception
    import dns.resolver

    from netscope.probes import dns_probe

    asked: list[str] = []
    behaviour = {"172.18.0.2": dns.exception.Timeout(), "192.168.199.10": ["93.184.215.14"]}
    monkeypatch.setattr(dns.resolver, "Resolver", _fake_resolver_factory(["172.18.0.2", "192.168.199.10"], behaviour, asked))
    result = dns_probe.resolve("example.com")
    assert result.success is True
    assert asked == ["172.18.0.2", "192.168.199.10"]
    assert result.extra["answers"] == ["93.184.215.14"]
    assert result.extra["nameserver"] == "192.168.199.10"
    assert result.extra["unresponsive_nameservers"] == ["172.18.0.2"]  # kept as evidence, never hidden


def test_nxdomain_is_a_verdict_and_is_not_retried_elsewhere(monkeypatch):
    import dns.resolver

    from netscope.probes import dns_probe

    asked: list[str] = []
    behaviour = {"192.0.2.53": dns.resolver.NXDOMAIN(), "198.51.100.53": ["192.0.2.1"]}
    monkeypatch.setattr(dns.resolver, "Resolver", _fake_resolver_factory(["192.0.2.53", "198.51.100.53"], behaviour, asked))
    result = dns_probe.resolve("no-such-name.example")
    assert result.success is False
    assert asked == ["192.0.2.53"]  # asking another server would only hide the answer


def test_every_nameserver_dead_is_a_timeout_listing_them_all(monkeypatch):
    import dns.exception
    import dns.resolver

    from netscope.adapters.probes.dns_adapter import DNSProbeAdapter

    asked: list[str] = []
    servers = ["192.0.2.53", "198.51.100.53"]
    behaviour = {s: dns.exception.Timeout("The DNS operation timed out.") for s in servers}
    monkeypatch.setattr(dns.resolver, "Resolver", _fake_resolver_factory(servers, behaviour, asked))
    result = DNSProbeAdapter().run("example.com")
    assert result.success is False
    assert result.error_type is ProbeErrorType.TIMEOUT
    assert result.extra["unresponsive_nameservers"] == servers


def test_no_resolver_configuration_is_a_failed_check_not_a_crash(monkeypatch):
    import dns.resolver

    from netscope.probes import dns_probe

    class _Unconfigured:
        def __init__(self, configure: bool = True):
            raise dns.resolver.NoResolverConfiguration("no /etc/resolv.conf")

    monkeypatch.setattr(dns.resolver, "Resolver", _Unconfigured)
    result = dns_probe.resolve("example.com")
    assert result.success is False
    assert "no usable DNS resolver configuration" in (result.error or "")


def test_an_explicit_resolver_ip_is_the_only_server_asked(monkeypatch):
    import dns.resolver

    from netscope.probes import dns_probe

    asked: list[str] = []
    behaviour = {"9.9.9.9": ["192.0.2.2"]}
    monkeypatch.setattr(dns.resolver, "Resolver", _fake_resolver_factory(["172.18.0.2"], behaviour, asked))
    result = dns_probe.resolve("example.com", resolver_ip="9.9.9.9")
    assert result.success is True
    assert asked == ["9.9.9.9"]
    assert result.extra["resolver"] == "9.9.9.9"
