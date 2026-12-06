"""
netscope.app.doctor

The doctor (v0.22, TASK-062): one command that inspects NetScope's own
house -- config, database, gateway detection, ICMP capability, one DNS
resolution, the optional GeoIP files -- and answers one question: *is this
install able to do its job, and if not, which part of it can't?*

WHY THIS LIVES IN app
---------------------
It composes concrete adapters and persistence (the gateway detector, the
wired probe registry, the config loader's file) with configuration --
exactly the app-layer role ADR-002 assigns this package. Nothing here
decides what a measurement MEANS: every verdict is about the tool's own
install, never the network's health. The doctor probes the house, not
the road -- for the road there is `netscope diagnose`.

HONESTY RULES
-------------
- "Optional and absent" is the healthy state. The enrichment databases
  (GeoLite2-City, GeoLite2-ASN, the ipasn.dat text table) are the user's
  own optional downloads; the container's own contract calls a missing
  database "the normal state, never an error", and the doctor reports it
  the same way -- named as off, never fabricated as present.
- A failed DNS resolution is a warn, not a fail: being offline is a real
  state a doctor must not punish (when the user actually measures, the
  check command shows the evidence).
- The only fails are things the tool cannot survive: a config file that
  no longer parses, and a database file that is not at the schema this
  program owns -- either of these turns every command into a dead end,
  and the exit code exists precisely to say so.
- Warnings are advice. The exit code is 1 only on failures, so
  `netscope doctor || ...` in a setup script means "broken", never
  "could be nicer".
"""

from __future__ import annotations

import platform as _platform
import socket
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _package_version
from pathlib import Path

from netscope.app import paths
from netscope.app.config import DEFAULT_CONFIG_PATH, NetScopeConfig, validate_config_data
from netscope.app.container import Container
from netscope.app.gateway import AUTO_SENTINEL, resolve_gateway
from netscope.core.models import ProbeType, utcnow
from netscope.persistence.schema import SCHEMA_VERSION

# The ages the GeoLite2 databases are judged against: MaxMind's own
# refresh rhythm is monthly (the EULA's "publish updates at least every
# 30 days"), docs/usage/geoip.md passes that rhythm on to the user, and
# a database older than it is the one enrichment state worth a warning.
GEOIP_REFRESH_DAYS = 30

_STATUS_OK = "ok"
_STATUS_WARN = "warn"
_STATUS_FAIL = "fail"

_IPASN_TABLE_NAME = "ipasn.dat"


@dataclass(frozen=True)
class DoctorCheck:
    """One inspection the doctor performed: `name` is the stable machine
    word the JSON payload and the table's first column share, `status`
    is ok / warn / fail, and `detail` is the one honest sentence behind
    the verdict."""

    name: str
    status: str
    detail: str

    @property
    def is_failure(self) -> bool:
        return self.status == _STATUS_FAIL

    @property
    def is_warning(self) -> bool:
        return self.status == _STATUS_WARN


@dataclass(frozen=True)
class DoctorReport:
    """The doctor's whole answer: every check it ran, the environment it
    ran in, and the overall word derived from them."""

    checks: tuple[DoctorCheck, ...]
    version: str
    python_version: str
    platform_name: str
    config_path: str

    @property
    def has_failures(self) -> bool:
        return any(c.is_failure for c in self.checks)

    @property
    def has_warnings(self) -> bool:
        return any(c.is_warning for c in self.checks)

    @property
    def overall(self) -> str:
        """The one word the summary line and the JSON payload agree on:
        'failures' when the install cannot do its job, 'warnings' when
        it works but could work better, 'healthy' otherwise."""
        if self.has_failures:
            return "failures"
        if self.has_warnings:
            return "warnings"
        return "healthy"


def _default_raw_icmp_test() -> bool:
    """Can this process create a raw ICMP socket? The privileged ICMP
    path's whole precondition, asked without sending a single packet --
    socket() either succeeds or raises, and neither outcome touches the
    network. Every OSError counts as 'no' (PermissionError on
    Linux/macOS, the sandboxed cases elsewhere): the adapter's own
    fallback policy is documented behavior, not something the doctor
    re-derives."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP)
        s.close()
        return True
    except OSError:
        return False


def _enrichment_paths(config: NetScopeConfig, netscope_dir: Path) -> list[tuple[str, Path]]:
    """The optional enrichment files the doctor inspects, with the same
    paths the container's wiring uses: the config's explicit override
    wins, else the data directory (~/.netscope, or $NETSCOPE_HOME).
    `netscope_dir` is injectable so tests point the doctor at a temporary
    directory instead of the developer's real one."""
    city = Path(config.geo_db_path) if config.geo_db_path else netscope_dir / "GeoLite2-City.mmdb"
    asn = Path(config.asn_db_path) if config.asn_db_path else netscope_dir / "GeoLite2-ASN.mmdb"
    return [
        ("GeoLite2-City.mmdb", city),
        ("GeoLite2-ASN.mmdb", asn),
        (_IPASN_TABLE_NAME, netscope_dir / _IPASN_TABLE_NAME),
    ]


def _config_check(config_path: Path) -> DoctorCheck:
    """Re-reads the config FILE the loader already consumed -- on
    purpose. load_config() is silent by design (a missing file is the
    zero-required-configuration normal, unknown keys are ignored rather
    than raising); the doctor's job is to make that silence visible:
    the typo'd key that has been doing nothing, the file that stopped
    being TOML. A check the loader cannot speak is exactly the doctor's
    business."""
    if not config_path.exists():
        return DoctorCheck(
            "config",
            _STATUS_OK,
            f"no config file at {config_path} -- built-in defaults apply (zero required configuration)",
        )
    try:
        with open(config_path, "rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError as exc:
        return DoctorCheck("config", _STATUS_FAIL, f"config file exists but is not valid TOML: {exc}")
    except OSError as exc:
        return DoctorCheck("config", _STATUS_FAIL, f"config file exists but cannot be read: {exc.strerror or exc}")
    problems = validate_config_data(data)
    if problems:
        # v0.24: the loader refuses these values, so every other command
        # stops with this same message until the file is fixed.
        return DoctorCheck("config", _STATUS_FAIL, "config parses, but " + "; ".join(problems) + " -- other commands refuse to run until it is fixed")
    unknown = sorted(set(data) - NetScopeConfig.__dataclass_fields__.keys())
    if unknown:
        return DoctorCheck(
            "config",
            _STATUS_WARN,
            f"config parses, but {len(unknown)} key(s) are not recognized and are silently ignored: "
            + ", ".join(unknown)
            + " -- a typo'd key does nothing",
        )
    return DoctorCheck(
        "config",
        _STATUS_OK,
        f"config parses -- {len(data)} key(s), all recognized",
    )


def _database_check(container: Container, database_error: str | None = None) -> DoctorCheck:
    """The measurement log's health: the schema version the FILE claims
    against the schema version the CODE owns, plus the cheap integrity
    sweep. A repository that is not wired (a test shell, or a future
    caller with persistence deliberately off) is disclosed, not
    punished -- rounds stay in memory and leave no log, which is a
    limitation to know about, not a broken install.

    `database_error` (v0.24) is the reason the database could not even
    be opened -- an unwritable directory, a corrupt file, a schema from a
    newer release. That is the install failing at its job: a failure
    row, reported instead of crashing before the doctor ever runs."""
    if database_error is not None:
        return DoctorCheck("database", _STATUS_FAIL, f"the measurement log cannot be opened: {database_error}")
    repo = container.measurement_repository
    if repo is None:
        return DoctorCheck("database", _STATUS_WARN, "no measurement repository wired -- rounds stay in memory and leave no log")
    try:
        recorded = repo.schema_version()
        integrity = repo.integrity()
    except Exception as exc:  # noqa: BLE001 -- the doctor must diagnose a broken file, not die on it
        return DoctorCheck("database", _STATUS_FAIL, f"the measurement log cannot be opened: {type(exc).__name__}: {exc}")
    if recorded != SCHEMA_VERSION:
        return DoctorCheck(
            "database",
            _STATUS_FAIL,
            f"database is at schema v{recorded} but this program owns v{SCHEMA_VERSION} -- "
            "the file belongs to a different netscope era; do not point this install at it",
        )
    if integrity != "ok":
        return DoctorCheck("database", _STATUS_FAIL, f"SQLite quick_check says: {integrity}")
    return DoctorCheck(
        "database",
        _STATUS_OK,
        f"schema v{SCHEMA_VERSION}, integrity ok",
    )


def _gateway_check(config: NetScopeConfig, gateway_lookup: Callable[[], str | None]) -> DoctorCheck:
    """What would diagnose actually probe? The same resolution policy
    the diagnose pipeline uses (config first, then the OS detector),
    asked once and reported: a gateway that cannot be found is the
    documented honest-absence state -- evidence stays insufficient,
    nothing is fabricated -- so it is a warning about the house, never
    a failure."""
    gateway = gateway_lookup()
    if gateway is None:
        return DoctorCheck(
            "gateway",
            _STATUS_WARN,
            "no gateway detected -- diagnose rounds will honestly skip the gateway check "
            "(attribution to 'your Wi-Fi/router' stays insufficient, never guessed)",
        )
    source = "from config" if config.gateway else "detected from the OS"
    return DoctorCheck("gateway", _STATUS_OK, f"{gateway} ({source}) -- diagnose will probe it first")


def _icmp_check(platform_name: str, raw_icmp_test: Callable[[], bool]) -> DoctorCheck:
    """Can this process take the privileged ICMP path? On Windows the
    OS helper answers without special rights, so there is nothing to
    ask; elsewhere the raw-socket test is the whole question, and a
    'no' is the documented, gracefully-handled state -- unprivileged
    UDP fallback -- that a sudo or setcap line upgrades. The platform
    is an argument, not ambient state (the Windows runners caught the
    first draft reading it live -- the tests pin it like the clock)."""
    if platform_name == "Windows":
        return DoctorCheck("icmp", _STATUS_OK, "Windows -- ICMP runs through the OS helper, no special permission required")
    if raw_icmp_test():
        return DoctorCheck("icmp", _STATUS_OK, "raw sockets available -- the privileged ICMP path")
    return DoctorCheck(
        "icmp",
        _STATUS_WARN,
        "raw sockets unavailable -- the unprivileged UDP fallback will be used; "
        "for the most reliable ICMP results: sudo, or setcap cap_net_raw+ep on the python binary",
    )


def _dns_check(container: Container, config: NetScopeConfig) -> DoctorCheck:
    """One real resolution through the wired DNS probe -- the doctor's
    single deliberate touch of the network, asked of the very adapter a
    check would use. A probe that is not wired (a bare test shell) is a
    skip, worded as what it is; a failure to resolve is a warn, because
    offline is a real state a doctor must not punish."""
    registry = container.probe_registry
    if ProbeType.DNS not in registry.available_types():
        return DoctorCheck("dns", _STATUS_OK, "no DNS probe wired in this session -- skipped")
    probe = registry.get(ProbeType.DNS)
    try:
        measurement = probe.run(config.dns_lookup_domain)
    except Exception as exc:  # noqa: BLE001 -- a resolver that explodes is a finding, not a crash
        return DoctorCheck(
            "dns",
            _STATUS_WARN,
            f"resolving {config.dns_lookup_domain} raised {type(exc).__name__} -- "
            "the network may be offline or DNS broken; netscope check will show the evidence",
        )
    if measurement.success:
        latency = f" in {measurement.latency_ms:.0f}ms" if measurement.latency_ms is not None else ""
        return DoctorCheck("dns", _STATUS_OK, f"resolved {config.dns_lookup_domain}{latency}")
    return DoctorCheck(
        "dns",
        _STATUS_WARN,
        f"could not resolve {config.dns_lookup_domain} -- the network may be offline or DNS broken; netscope check will show the evidence",
    )


def _geoip_check(config: NetScopeConfig, netscope_dir: Path, now: datetime) -> DoctorCheck:
    """The optional enrichment files, judged by the same rules the
    container's wiring follows: absent is the documented normal (named
    as off), present gets its age cited, and only age past MaxMind's
    30-day rhythm warns. Place/distance and ASN ownership degrade
    gracefully everywhere they are wired, so no file state here can
    fail the install."""
    present: list[str] = []
    stale: list[str] = []
    for label, path in _enrichment_paths(config, netscope_dir):
        if not path.exists():
            continue
        age_days = max(0, (now - datetime.fromtimestamp(path.stat().st_mtime, tz=now.tzinfo)).days)
        entry = f"{label} {age_days}d old"
        if age_days > GEOIP_REFRESH_DAYS:
            stale.append(entry)
        else:
            present.append(entry)
    if not present and not stale:
        return DoctorCheck(
            "geoip",
            _STATUS_OK,
            "no enrichment databases installed -- place/distance and ASN ownership stay off "
            "(the documented normal state; setup in docs/usage/geoip.md)",
        )
    detail = ", ".join(present + stale)
    if stale:
        return DoctorCheck(
            "geoip",
            _STATUS_WARN,
            f"{detail} -- past MaxMind's 30-day refresh rhythm; a fresh GeoLite2 download keeps the answers honest",
        )
    return DoctorCheck("geoip", _STATUS_OK, detail)


def run_doctor(
    container: Container,
    config: NetScopeConfig,
    *,
    config_path: Path | None = None,
    home_dir: Path | None = None,
    gateway_lookup: Callable[[], str | None] | None = None,
    raw_icmp_test: Callable[[], bool] | None = None,
    platform_name: str | None = None,
    now: datetime | None = None,
    database_error: str | None = None,
) -> DoctorReport:
    """Inspect the install: config file, measurement database, gateway
    detection, ICMP capability, one DNS resolution, the optional
    GeoIP files.

    Injection points (all with production defaults) exist so the
    doctor's every verdict is testable offline and date-immune -- the
    same lesson the drift suite taught in v0.15: the clock, the OS
    gateway, the socket privilege, the platform, the config location
    and the home directory are arguments, not ambient state. `now`
    pins the age math for the GeoIP files; `gateway_lookup` replaces
    the OS detector; `raw_icmp_test` replaces the socket privilege
    probe; `platform_name` replaces the OS answer (the Windows branch
    of the icmp check keys on it); `home_dir` and `config_path`
    relocate what the doctor reads.
    """
    now = now if now is not None else utcnow()
    # A test's injected home keeps its ~/.netscope layout; otherwise the
    # real data directory, which NETSCOPE_HOME may have moved (v0.24).
    netscope_dir = home_dir / ".netscope" if home_dir is not None else paths.data_dir()
    config_file = config_path if config_path is not None else DEFAULT_CONFIG_PATH
    gateway_lookup = gateway_lookup if gateway_lookup is not None else (lambda: resolve_gateway(AUTO_SENTINEL, config))
    raw_icmp_test = raw_icmp_test if raw_icmp_test is not None else _default_raw_icmp_test
    platform_name = platform_name if platform_name is not None else _platform.system()

    try:
        ns_version = _package_version("netscope")
    except PackageNotFoundError:  # a source tree without an install still deserves a diagnosis
        ns_version = "unknown (package metadata missing)"

    checks: tuple[DoctorCheck, ...] = (
        DoctorCheck(
            "environment",
            _STATUS_OK,
            f"netscope {ns_version} on Python {_platform.python_version()} ({_platform.system()} {_platform.release()}); "
            f"data directory {netscope_dir}" + (" (from NETSCOPE_HOME)" if home_dir is None and paths.data_dir_source() == paths.ENV_VAR else ""),
        ),
        _config_check(config_file),
        _database_check(container, database_error),
        _gateway_check(config, gateway_lookup),
        _icmp_check(platform_name, raw_icmp_test),
        _dns_check(container, config),
        _geoip_check(config, netscope_dir, now),
    )
    return DoctorReport(
        checks=checks,
        version=ns_version,
        python_version=_platform.python_version(),
        platform_name=f"{_platform.system()} {_platform.release()}",
        config_path=str(config_file),
    )
