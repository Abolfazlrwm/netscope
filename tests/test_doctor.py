"""tests/test_doctor.py

The doctor's every verdict, offline and date-immune: the clock, the OS
gateway, the socket privilege, the config location and the home
directory are all injected (run_doctor's documented contract) -- the
same lessons the drift and report suites taught in v0.15. No test here
touches the real network, the real ~/.netscope, or the real OS route
table.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from netscope.adapters.probes.registry import ProbeRegistry
from netscope.app.config import NetScopeConfig
from netscope.app.container import Container
from netscope.app.doctor import GEOIP_REFRESH_DAYS, DoctorReport, run_doctor
from netscope.core.models import ProbeType, RawMeasurement
from netscope.persistence.measurement_repository import MeasurementRepository

_NOW = datetime(2026, 11, 29, 12, 0, 0, tzinfo=UTC)


class _FakeDNSProbe:
    probe_type = ProbeType.DNS

    def __init__(self, *, success: bool = True, latency_ms: float | None = 8.4, error: str | None = None):
        self.success = success
        self.latency_ms = latency_ms
        self.error = error
        self.calls: list[str] = []

    def run(self, target: str, **options) -> RawMeasurement:
        self.calls.append(target)
        return RawMeasurement(
            probe_type=ProbeType.DNS,
            target=target,
            success=self.success,
            latency_ms=self.latency_ms,
            error=self.error,
        )


class _ExplodingDNSProbe:
    probe_type = ProbeType.DNS

    def run(self, target: str, **options) -> RawMeasurement:
        raise RuntimeError("resolver exploded")


def _container(repo: MeasurementRepository | None = None, probes: dict | None = None) -> Container:
    return Container(probe_registry=ProbeRegistry(probes=probes or {}), measurement_repository=repo)


def _run_doctor(
    container: Container,
    tmp_path: Path,
    config: NetScopeConfig | None = None,
    *,
    config_content: str | None = None,
    gateway: str | None = "192.168.1.1",
    raw_icmp: bool = True,
    platform: str = "Linux",
    probes: dict | None = None,
    home_dir: Path | None = None,
    now: datetime | None = None,
) -> DoctorReport:
    """The doctor with every ambient dependency injected: no config
    file, a temporary home, a deterministic gateway, a deterministic
    socket privilege, a pinned platform, a pinned clock."""
    config = config if config is not None else NetScopeConfig()
    config_path = tmp_path / "config.toml"
    if config_content is not None:
        config_path.write_text(config_content)
    return run_doctor(
        container,
        config,
        config_path=config_path,
        home_dir=home_dir if home_dir is not None else tmp_path / "home",
        gateway_lookup=lambda: gateway,
        raw_icmp_test=lambda: raw_icmp,
        platform_name=platform,
        now=now if now is not None else _NOW,
    )


def _check(report: DoctorReport, name: str):
    found = [c for c in report.checks if c.name == name]
    assert len(found) == 1, f"expected exactly one {name} check, got {len(found)}"
    return found[0]


# ---------------------------------------------------------------------------
# environment
# ---------------------------------------------------------------------------


def test_environment_check_names_the_install(tmp_path):
    report = _run_doctor(_container(), tmp_path)
    check = _check(report, "environment")
    assert check.status == "ok"
    assert "netscope" in check.detail and "Python" in check.detail


def test_report_carries_the_environment_fields(tmp_path):
    report = _run_doctor(_container(), tmp_path)
    assert report.version and report.python_version and report.platform_name
    assert report.config_path.endswith("config.toml")


# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------


def test_missing_config_file_is_the_documented_normal(tmp_path):
    report = _run_doctor(_container(), tmp_path)
    check = _check(report, "config")
    assert check.status == "ok"
    assert "no config file" in check.detail
    assert "zero required configuration" in check.detail


def test_parsable_config_with_known_keys_is_ok(tmp_path):
    report = _run_doctor(_container(), tmp_path, config_content='gateway = "10.0.0.1"\npublic_dns_target = "9.9.9.9"\n')
    check = _check(report, "config")
    assert check.status == "ok"
    assert "2 key(s), all recognized" in check.detail


def test_corrupt_config_fails_the_doctor(tmp_path):
    report = _run_doctor(_container(), tmp_path, config_content="this is [ not toml")
    check = _check(report, "config")
    assert check.status == "fail"
    assert report.has_failures and report.overall == "failures"
    assert "not valid TOML" in check.detail


def test_unknown_config_keys_are_surfaced_as_a_warning(tmp_path):
    """load_config ignores a typo'd key by design -- the doctor is the
    surface that makes that silence visible, naming the key."""
    report = _run_doctor(_container(), tmp_path, config_content='gateway = "10.0.0.1"\ngatewyay = "10.0.0.9"\n')
    check = _check(report, "config")
    assert check.status == "warn"
    assert "gatewyay" in check.detail
    assert report.overall == "warnings"


# ---------------------------------------------------------------------------
# database
# ---------------------------------------------------------------------------


def test_healthy_database_names_the_schema(tmp_path):
    repo = MeasurementRepository.open(":memory:")
    try:
        report = _run_doctor(_container(repo), tmp_path)
    finally:
        repo.close()
    check = _check(report, "database")
    assert check.status == "ok"
    assert "schema v" in check.detail and "integrity ok" in check.detail


def test_no_repository_is_disclosed_not_punished(tmp_path):
    report = _run_doctor(_container(), tmp_path)
    check = _check(report, "database")
    assert check.status == "warn"
    assert "in memory" in check.detail
    assert report.overall == "warnings"


def test_schema_mismatch_fails_the_doctor(tmp_path):
    """A file claiming a schema era this program does not own is the
    doctor's headline failure -- everything else in the install can be
    perfect and this alone breaks every command."""
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA user_version = 3")
    repo = MeasurementRepository(conn)
    try:
        report = _run_doctor(_container(repo), tmp_path)
    finally:
        repo.close()
    check = _check(report, "database")
    assert check.status == "fail"
    assert "schema v3" in check.detail and report.overall == "failures"


# ---------------------------------------------------------------------------
# gateway
# ---------------------------------------------------------------------------


def test_gateway_found_from_config_is_cited_with_its_source(tmp_path):
    config = NetScopeConfig(gateway="10.0.0.1")
    report = _run_doctor(_container(), tmp_path, config, gateway="10.0.0.1")  # the fake answers what resolve_gateway would
    check = _check(report, "gateway")
    assert check.status == "ok"
    assert "10.0.0.1" in check.detail and "from config" in check.detail


def test_gateway_found_from_the_os_is_cited_as_detected(tmp_path):
    report = _run_doctor(_container(), tmp_path, NetScopeConfig(gateway=None))
    check = _check(report, "gateway")
    assert check.status == "ok"
    assert "detected from the OS" in check.detail


def test_gateway_absence_warns_and_names_the_honest_consequence(tmp_path):
    report = _run_doctor(_container(), tmp_path, gateway=None)
    check = _check(report, "gateway")
    assert check.status == "warn"
    assert "honestly skip" in check.detail
    assert report.overall == "warnings"


# ---------------------------------------------------------------------------
# icmp capability
# ---------------------------------------------------------------------------


def test_raw_sockets_available_is_ok(tmp_path):
    report = _run_doctor(_container(), tmp_path, raw_icmp=True)
    check = _check(report, "icmp")
    assert check.status == "ok"
    assert "privileged ICMP path" in check.detail


def test_raw_socket_denial_warns_with_the_upgrade_path(tmp_path):
    report = _run_doctor(_container(), tmp_path, raw_icmp=False)
    check = _check(report, "icmp")
    assert check.status == "warn"
    assert "unprivileged UDP fallback" in check.detail
    assert "setcap" in check.detail
    assert report.overall == "warnings"


def test_windows_installs_answer_without_asking_the_socket(tmp_path):
    """The platform is an argument like the clock: pinned to Windows,
    the OS-helper wording answers and the injected socket test is never
    consulted -- the branch the Windows CI runners caught reading live."""
    asked: list[bool] = []
    report = run_doctor(
        _container(),
        NetScopeConfig(),
        config_path=tmp_path / "config.toml",
        home_dir=tmp_path / "home",
        gateway_lookup=lambda: "192.168.1.1",
        raw_icmp_test=lambda: (asked.append(True), False)[1],
        platform_name="Windows",
        now=_NOW,
    )
    assert asked == []  # the injected test never ran, because it was never asked
    check = _check(report, "icmp")
    assert check.status == "ok"
    assert "Windows" in check.detail and "OS helper" in check.detail


# ---------------------------------------------------------------------------
# dns
# ---------------------------------------------------------------------------


def test_dns_success_names_the_domain_and_latency(tmp_path):
    probe = _FakeDNSProbe(success=True, latency_ms=8.4)
    report = _run_doctor(_container(probes={ProbeType.DNS: probe}), tmp_path)
    check = _check(report, "dns")
    assert check.status == "ok"
    assert "resolved example.com" in check.detail
    assert probe.calls == ["example.com"]


def test_dns_failure_is_a_warning_not_a_failure(tmp_path):
    """Offline is a real state a doctor must not punish: the network
    being down is never the install's brokenness."""
    probe = _FakeDNSProbe(success=False, latency_ms=None, error="timeout")
    report = _run_doctor(_container(probes={ProbeType.DNS: probe}), tmp_path)
    check = _check(report, "dns")
    assert check.status == "warn"
    assert "could not resolve example.com" in check.detail
    assert not report.has_failures


def test_dns_exception_is_a_warning_naming_the_exception(tmp_path):
    report = _run_doctor(_container(probes={ProbeType.DNS: _ExplodingDNSProbe()}), tmp_path)
    check = _check(report, "dns")
    assert check.status == "warn"
    assert "RuntimeError" in check.detail


def test_dns_probe_not_wired_is_a_disclosed_skip(tmp_path):
    report = _run_doctor(_container(probes={}), tmp_path)
    check = _check(report, "dns")
    assert check.status == "ok"
    assert "skipped" in check.detail


# ---------------------------------------------------------------------------
# geoip
# ---------------------------------------------------------------------------


def _mkdb(home: Path, name: str, age_days: int) -> Path:
    """A placeholder enrichment file with a backdated mtime -- the
    doctor only reads existence and age, never the bytes (corrupt
    databases are the wiring's graceful-degradation story, not the
    doctor's)."""
    netscope = home / ".netscope"
    netscope.mkdir(parents=True, exist_ok=True)
    path = netscope / name
    path.write_bytes(b"placeholder")
    stamp = (_NOW - timedelta(days=age_days)).timestamp()
    import os

    os.utime(path, (stamp, stamp))
    return path


def test_no_geoip_files_is_the_documented_normal(tmp_path):
    report = _run_doctor(_container(), tmp_path, home_dir=tmp_path / "home")
    check = _check(report, "geoip")
    assert check.status == "ok"
    assert "no enrichment databases installed" in check.detail
    assert "docs/usage/geoip.md" in check.detail


def test_fresh_geoip_file_is_ok_with_its_age_cited(tmp_path):
    home = tmp_path / "home"
    _mkdb(home, "GeoLite2-City.mmdb", age_days=10)
    report = _run_doctor(_container(), tmp_path, home_dir=home)
    check = _check(report, "geoip")
    assert check.status == "ok"
    assert "GeoLite2-City.mmdb 10d old" in check.detail


def test_stale_geoip_file_warns_past_the_refresh_rhythm(tmp_path):
    home = tmp_path / "home"
    _mkdb(home, "GeoLite2-ASN.mmdb", age_days=GEOIP_REFRESH_DAYS + 10)
    report = _run_doctor(_container(), tmp_path, home_dir=home)
    check = _check(report, "geoip")
    assert check.status == "warn"
    assert "GeoLite2-ASN.mmdb" in check.detail and "30-day" in check.detail
    assert report.overall == "warnings"


def test_config_override_moves_the_geoip_path(tmp_path):
    """The doctor follows the same path precedence the wiring does: an
    explicit geo_db_path wins over the home-relative default."""
    custom = tmp_path / "custom" / "city.mmdb"
    custom.parent.mkdir(parents=True)
    custom.write_bytes(b"placeholder")
    _mkdb(tmp_path / "home", "GeoLite2-City.mmdb", age_days=GEOIP_REFRESH_DAYS + 5)  # stale file the config no longer points at
    config = NetScopeConfig(geo_db_path=str(custom))
    report = _run_doctor(_container(), tmp_path, config, home_dir=tmp_path / "home")
    check = _check(report, "geoip")
    assert check.status == "ok"  # the configured file is fresh; the stale one is out of the picture
    assert "GeoLite2-City.mmdb 0d old" in check.detail


# ---------------------------------------------------------------------------
# the overall word
# ---------------------------------------------------------------------------


def test_all_green_is_healthy_end_to_end(tmp_path):
    repo = MeasurementRepository.open(":memory:")
    try:
        report = _run_doctor(_container(repo, probes={ProbeType.DNS: _FakeDNSProbe()}), tmp_path)
    finally:
        repo.close()
    assert [c.status for c in report.checks] == ["ok"] * len(report.checks)
    assert report.overall == "healthy"
    assert not report.has_warnings and not report.has_failures


def test_a_single_failure_takes_the_overall_word(tmp_path):
    report = _run_doctor(_container(), tmp_path, config_content="not [ toml", raw_icmp=False, gateway=None)
    assert report.overall == "failures"
    assert any(c.status == "warn" for c in report.checks)  # the warnings are still reported beside the failure


@pytest.mark.parametrize(
    "statuses,word",
    [
        (["ok", "ok"], "healthy"),
        (["ok", "warn"], "warnings"),
        (["warn", "fail"], "failures"),
    ],
)
def test_overall_precedence_fail_over_warn_over_ok(tmp_path, statuses, word):
    """fail > warn > ok, exercised at the report level through the two
    real knobs that can produce each state (config content and socket
    privilege) rather than a hand-built DoctorReport. The repository is
    wired so 'healthy' can actually be reached."""
    config_content = None
    raw_icmp = True
    if "warn" in statuses:
        raw_icmp = False
    if "fail" in statuses:
        config_content = "not [ toml"
    repo = MeasurementRepository.open(":memory:")
    try:
        report = _run_doctor(_container(repo), tmp_path, config_content=config_content, raw_icmp=raw_icmp)
    finally:
        repo.close()
    assert report.overall == word


# ---------------------------------------------------------------------------
# v0.24: a database that cannot be opened is a failure row, not a crash
# ---------------------------------------------------------------------------


def test_a_database_that_cannot_be_opened_is_a_failure_row(tmp_path):
    report = run_doctor(
        _container(None),
        NetScopeConfig(),
        config_path=tmp_path / "config.toml",
        home_dir=tmp_path,
        gateway_lookup=lambda: "192.168.1.1",
        raw_icmp_test=lambda: True,
        platform_name="Linux",
        now=datetime(2026, 11, 29, tzinfo=UTC),
        database_error="the database was written by a newer netscope (schema v9)",
    )
    database = _check(report, "database")
    assert database.status == "fail"
    assert "schema v9" in database.detail
    assert report.has_failures is True


def test_a_config_value_of_the_wrong_type_is_a_failure_row(tmp_path):
    report = _run_doctor(_container(None), tmp_path, config_content='bandwidth_seconds = "fast"\n')
    config_row = _check(report, "config")
    assert config_row.status == "fail"
    assert "bandwidth_seconds must be a positive number" in config_row.detail
