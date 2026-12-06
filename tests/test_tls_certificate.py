"""
tests.test_tls_certificate

TLS certificate-expiry evidence (v0.24): the policy in core/tls.py, the
probe's extraction from the certificate the handshake verified, and the
warning `netscope check` prints for an expiring certificate.
"""

from __future__ import annotations

import ssl

import pytest

from netscope.core.models import ProbeType, RawMeasurement
from netscope.core.tls import CERT_EXPIRED, CERT_EXPIRING, CERT_EXPIRY_WARNING_DAYS, CERT_OK, certificate_note, certificate_status
from netscope.probes import tcp_probe, tls_probe

# ---------------------------------------------------------------------------
# Policy
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("days_left", "status"),
    [(-3, CERT_EXPIRED), (0, CERT_EXPIRING), (CERT_EXPIRY_WARNING_DAYS, CERT_EXPIRING), (CERT_EXPIRY_WARNING_DAYS + 1, CERT_OK), (89, CERT_OK)],
)
def test_certificate_status_boundaries(days_left, status):
    assert certificate_status(days_left) == status


def test_certificate_notes_say_what_to_do():
    assert "renew soon" in certificate_note(5)
    assert "EXPIRED 2 day(s) ago" in certificate_note(-2)
    assert certificate_note(60) == "certificate valid for 60 more days"


# ---------------------------------------------------------------------------
# Probe extraction
# ---------------------------------------------------------------------------

_NOW = 1_800_000_000.0  # a fixed "now" (2027-01-15) so day counts are exact


class _CertSocket:
    def __init__(self, cert):
        self._cert = cert

    def version(self):
        return "TLSv1.3"

    def cipher(self):
        return ("TLS_AES_128_GCM_SHA256", "TLSv1.3", 128)

    def getpeercert(self):
        return self._cert

    def close(self):
        pass


class _Context:
    minimum_version = None

    def __init__(self, tls_socket):
        self._tls_socket = tls_socket

    def load_verify_locations(self, cafile=None, capath=None, cadata=None):
        pass

    def wrap_socket(self, sock, server_hostname=None):
        return self._tls_socket


class _RawSocket:
    def close(self):
        pass


def _handshake_with(monkeypatch, cert):
    monkeypatch.setattr(tcp_probe, "_open_connected_socket", lambda host, port, timeout: _RawSocket())
    monkeypatch.setattr(tls_probe.ssl, "create_default_context", lambda: _Context(_CertSocket(cert)))
    monkeypatch.setattr(tls_probe.time, "time", lambda: _NOW)
    return tls_probe.handshake("example.com", 443)


def _not_after(days_from_now: float) -> str:
    """A notAfter string in the format getpeercert() returns."""
    import time as _time

    return _time.strftime("%b %d %H:%M:%S %Y GMT", _time.gmtime(_NOW + days_from_now * 86400))


def test_the_verified_certificate_s_expiry_is_recorded(monkeypatch):
    cert = {
        "notAfter": _not_after(30.5),
        "issuer": ((("countryName", "US"),), (("organizationName", "Let's Encrypt"),), (("commonName", "R11"),)),
    }
    result = _handshake_with(monkeypatch, cert)
    assert result.success is True
    assert result.extra["cert_days_left"] == 30
    assert result.extra["cert_issuer"] == "Let's Encrypt"
    assert result.extra["cert_not_after"].endswith("+00:00")
    assert ssl.cert_time_to_seconds(cert["notAfter"]) > _NOW


def test_an_issuer_without_an_organization_falls_back_to_its_common_name(monkeypatch):
    result = _handshake_with(monkeypatch, {"notAfter": _not_after(100), "issuer": ((("commonName", "Internal CA"),),)})
    assert result.extra["cert_issuer"] == "Internal CA"


@pytest.mark.parametrize("cert", [{}, {"notAfter": "not a date"}, None])
def test_missing_or_unreadable_certificate_data_is_absent_never_guessed(monkeypatch, cert):
    result = _handshake_with(monkeypatch, cert)
    assert result.success is True
    assert not any(key.startswith("cert_") for key in result.extra)


# ---------------------------------------------------------------------------
# Presentation
# ---------------------------------------------------------------------------


def _tls_measurement(days_left: int) -> RawMeasurement:
    return RawMeasurement(
        probe_type=ProbeType.TLS,
        target="example.com:443",
        success=True,
        latency_ms=40.0,
        extra={"tls_version": "TLSv1.3", "cert_days_left": days_left, "cert_issuer": "Let's Encrypt"},
    )


def test_the_detail_column_carries_the_certificate_note():
    from rich.console import Console

    from netscope.ui.render import measurements_table

    wide = Console(record=True, width=220)  # wide enough that no cell folds
    wide.print(measurements_table([_tls_measurement(45)]))
    assert "certificate valid for 45 more days" in wide.export_text()


def test_check_warns_about_an_expiring_certificate(capsys):
    from netscope.adapters.probes.registry import ProbeRegistry
    from netscope.app.container import Container
    from netscope.ui.cli import run_check_command

    class _TLS:
        probe_type = ProbeType.TLS

        def run(self, target, **options):
            return _tls_measurement(3)

    container = Container(probe_registry=ProbeRegistry(probes={ProbeType.TLS: _TLS()}))
    assert run_check_command(container, "example.com", {ProbeType.TLS}) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "certificate expires in 3 day(s) -- renew soon" in out
    assert "issued by Let's Encrypt" in out


def test_no_warning_for_a_healthy_certificate():
    from netscope.ui.render import certificate_warnings

    assert certificate_warnings([_tls_measurement(60)]) == []
    assert len(certificate_warnings([_tls_measurement(2), _tls_measurement(-1)])) == 2
