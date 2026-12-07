"""
netscope.ui.cli

NetScope's command-line interface -- a thin presentation layer over the
`app` use cases. Every command follows the same three rules the
architecture has enforced since the first CLI:

1. What the numbers MEAN (scoring, evidence, diagnosis, churn) is
   decided in `app`/`core`, never here.
2. Concrete dependencies (probes, persistence, lookups) arrive via the
   `Container` built by the composition root -- this module never
   imports `netscope.adapters` or `netscope.persistence` directly.
3. This layer only decides how results LOOK: rich panels/tables for
   humans (`ui/render.py`), pure JSON for machines (`app/reports.py`,
   the `--json` flag on every read command).

COMMANDS (v0.2)
---------------
- `netscope diagnose [--gateway auto|IP|none] [--json]`
    One measurement round (gateway / public DNS / DNS lookup / CDN),
    experience score, evidence-based diagnosis. `--gateway auto` (the
    default) detects the default gateway from the OS when no explicit
    address is configured.
- `netscope check <host> [--checks icmp,dns,tcp,tls,http] [--json]`
    Probe one arbitrary target with any subset of the five service
    checks, score and diagnose it.
- `netscope route <target> [--no-resolve] [--json]`
    Traceroute with reverse-DNS hostnames and (when an offline ASN
    database exists at ~/.netscope/ipasn.dat) AS numbers per hop.
- `netscope history [--limit N] [--json]`
    Recent measurement rounds reconstructed from the local log.
- `netscope drift <target> [--days N] [--json]` (v0.15)
    The drift watch: the target's two most recent same-length history
    windows compared vital by vital (latency, loss, jitter, throughput)
    -- the slow leak no single check can flag, because the baseline it
    is judged against rots with the line it watches.
- `netscope doctor [--json]` (v0.22)
    The doctor: inspects the install itself -- config file, database
    schema and integrity, gateway detection, ICMP capability, one DNS
    resolution through the wired probe, the optional GeoIP files' age
    -- and exits 1 only when the install cannot do its job. The doctor
    probes the house, never the road.
- `netscope monitor [--interval S] [--rounds N] [--gateway ...]`
    Continuous rounds with evidence-based incident detection: an
    incident only OPENS after a diagnosis is sustained for 3+ rounds
    (`core.incidents`), and only CLOSES after a sustained-healthy
    stretch -- single noisy samples never flap.
- `netscope speed [--url URL] [--seconds S] [--json]` (v0.3)
    One download-throughput measurement: median Mbps across fixed
    sampling windows, with the peak sample and bytes moved as evidence.
    A standalone command on purpose -- it never runs inside `diagnose`
    rounds (see bandwidth_probe.py's "WHAT THIS PROBE DOES NOT DO").
- `netscope tui`
    The live terminal dashboard (requires the `tui` extra:
    `pip install netscope[tui]`).
- `netscope completions bash|zsh|fish` (v0.11)
    Print a hand-written completion script for the given shell, ready
    to be redirected into that shell's completion directory.
"""

from __future__ import annotations

import argparse
import json
import math
import time
from collections.abc import Callable
from datetime import datetime
from importlib.metadata import PackageNotFoundError, version

from rich.markup import escape
from rich.table import Table
from rich.text import Text

from netscope.app import paths
from netscope.app.config import ConfigError, NetScopeConfig, load_config
from netscope.app.container import Container, StorageUnavailableError, build_container, configure_logging
from netscope.app.doctor import run_doctor
from netscope.app.gateway import AUTO_SENTINEL, resolve_gateway
from netscope.app.monitoring import DriftAlarmKind, DriftAlarmSession, MonitorSession, TransitionType
from netscope.app.reports import (
    build_diagnose_report,
    evidence_report_csv,
    evidence_report_html,
    evidence_report_markdown,
    evidence_report_prometheus,
    history_rounds_csv,
    serialize_evidence_report,
    serialize_experience,
    serialize_measurement,
    serialize_route_change,
    serialize_route_hops,
)
from netscope.app.use_cases import (
    build_evidence_report,
    check_service,
    check_target,
    list_services,
    prune_history,
    recent_rounds,
    record_measurements,
    remove_service,
    run_drift_analysis,
    run_measurement_round,
    run_route_analysis,
    run_speed_test,
    save_service,
)
from netscope.core.models import Diagnosis, ExperienceEvent, ProbeType, RawMeasurement
from netscope.explanation.explainer import explain
from netscope.ui.completions import completion_script, completion_shells
from netscope.ui.output import write_text_atomic
from netscope.ui.render import (
    certificate_warnings,
    console,
    diagnosis_panel,
    format_time,
    measurements_table,
    route_stability_summary,
    route_table,
    sparkline,
    speed_panel,
    truncate,
)

# The five per-service check types, in a stable CLI-friendly order.
_CHECK_CHOICES = ("icmp", "dns", "tcp", "tls", "http")


def _positive_int(text: str) -> int:
    """argparse type: an integer >= 1 (a window of 0 days or a limit of
    -3 rounds is a typo, and used to surface as a raw ValueError
    traceback from deep inside the use case)."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"must be a positive integer, got {text!r}") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be a positive integer, got {text!r}")
    return value


def _non_negative_int(text: str) -> int:
    """argparse type: an integer >= 0 (where 0 means "off" / "forever")."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"must be an integer >= 0, got {text!r}") from None
    if value < 0:
        raise argparse.ArgumentTypeError(f"must be an integer >= 0, got {text!r}")
    return value


def _positive_seconds(text: str) -> float:
    """argparse type: a finite number of seconds > 0 (`--interval -1`
    used to crash `time.sleep`, and `--seconds 0` the speed probe)."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"must be a positive number of seconds, got {text!r}") from None
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError(f"must be a positive number of seconds, got {text!r}")
    return value


def package_version() -> str:
    """Returns netscope's installed version, read from package metadata
    so the number always comes from the single source of truth (the
    pyproject.toml version baked in at install time) -- never a
    hardcoded copy that can drift. A raw, uninstalled checkout reports
    "unknown" instead of pretending to know."""
    try:
        return version("netscope")
    except PackageNotFoundError:
        return "unknown"


def build_arg_parser() -> argparse.ArgumentParser:
    """Builds the CLI's argument parser -- extracted from main() so
    argument-parsing behavior is testable without executing a real
    measurement round.

    `--verbose`/`-v` is defined on a shared, help-suppressed parent
    parser and attached to every subcommand's own parser via
    `parents=` -- not to the top-level parser too, since argparse's
    `parents=` mechanism re-applies a shared option's *default* when
    the subparser runs, silently overwriting a value already parsed at
    the top level. `--verbose` is given after the subcommand name
    (`netscope diagnose -v`).
    """
    global_options = argparse.ArgumentParser(add_help=False)
    global_options.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="enable verbose (INFO-level) logging",
    )

    parser = argparse.ArgumentParser(
        prog="netscope",
        description="NetScope — from raw network measurements to 'what's wrong, and where', with evidence.",
    )
    parser.set_defaults(verbose=False)
    parser.add_argument(
        "--version",
        action="version",
        version=f"netscope {package_version()}",
        help="show netscope's version and exit",
    )
    subparsers = parser.add_subparsers(dest="command")

    diagnose = subparsers.add_parser(
        "diagnose",
        help="run a diagnostic round (gateway/DNS/CDN checks) and report the result",
        parents=[global_options],
    )
    diagnose.add_argument(
        "--gateway",
        default=AUTO_SENTINEL,
        help="gateway to probe: an IP, 'auto' (detect from the OS, default), or 'none' (skip the gateway check)",
    )
    diagnose.add_argument("--json", action="store_true", help="output machine-readable JSON instead of styled text")

    check = subparsers.add_parser(
        "check",
        help="probe one target with any subset of the service checks and report the result",
        parents=[global_options],
    )
    check.add_argument("target", help="hostname or IP address to check")
    check.add_argument(
        "--checks",
        default=",".join(_CHECK_CHOICES),
        help="comma-separated subset of checks to run (default: all five)",
    )
    check.add_argument("--json", action="store_true", help="output machine-readable JSON instead of styled text")

    route = subparsers.add_parser(
        "route",
        help="trace the route to a target and report route stability",
        parents=[global_options],
    )
    route.add_argument("target", help="hostname or IP address to trace the route to")
    route.add_argument("--no-resolve", action="store_true", help="skip reverse-DNS hostname resolution for hops")
    route.add_argument("--json", action="store_true", help="output machine-readable JSON instead of styled text")

    history = subparsers.add_parser(
        "history",
        help="show recent measurement rounds from the local log",
        parents=[global_options],
    )
    history.add_argument("--limit", type=_positive_int, default=20, help="maximum number of rounds to show (default: 20)")
    history.add_argument(
        "--csv",
        default=None,
        metavar="FILE",
        help="write the rounds' measurements as CSV to FILE (UTF-8) instead of the styled table; ignored under --json",
    )
    history.add_argument("--json", action="store_true", help="output machine-readable JSON instead of styled text")

    drift = subparsers.add_parser(
        "drift",
        help="compare the target's recent history window against the one before it, vital by vital",
        parents=[global_options],
    )
    drift.add_argument("target", help="hostname or IP whose stored history to watch")
    drift.add_argument(
        "--days",
        type=_positive_int,
        default=7,
        help="recent window length in days; the comparison window is the same length before it (default: 7)",
    )
    drift.add_argument("--json", action="store_true", help="output machine-readable JSON instead of styled text")
    drift.add_argument(
        "--fail-on-degrading",
        action="store_true",
        help="exit 1 when the overall verdict is degrading, so a cron line or CI job can raise the alarm (default: exit 0 whatever the verdict)",
    )

    doctor = subparsers.add_parser(
        "doctor",
        help="inspect NetScope's own house: config, database, gateway detection, ICMP capability, DNS, GeoIP files",
        parents=[global_options],
    )
    doctor.add_argument("--json", action="store_true", help="output machine-readable JSON instead of styled text")

    monitor = subparsers.add_parser(
        "monitor",
        help="run continuous measurement rounds with incident detection (Ctrl+C to stop)",
        parents=[global_options],
    )
    monitor.add_argument("--interval", type=_positive_seconds, default=30.0, help="seconds between rounds (default: 30)")
    monitor.add_argument("--rounds", type=_non_negative_int, default=0, help="number of rounds before stopping (0 = until Ctrl+C)")
    monitor.add_argument("--gateway", default=AUTO_SENTINEL, help="gateway to probe: an IP, 'auto', or 'none'")
    monitor.add_argument(
        "--drift-every",
        type=_non_negative_int,
        default=0,
        metavar="N",
        help="evaluate the drift watch every N rounds for every target the round measured, and raise alarms on degrading verdicts (default: off)",
    )
    monitor.add_argument(
        "--fail-on-drift",
        action="store_true",
        help="exit 1 when a drift alarm is still active when monitoring stops; needs --drift-every",
    )

    speed = subparsers.add_parser(
        "speed",
        help="measure download throughput (median Mbps over a sampling window)",
        parents=[global_options],
    )
    speed.add_argument("--url", default=None, help="download URL to measure (default: the bandwidth_url config key)")
    speed.add_argument(
        "--seconds",
        type=_positive_seconds,
        default=None,
        help="measurement window in seconds (default: the bandwidth_seconds config key)",
    )
    speed.add_argument("--json", action="store_true", help="output machine-readable JSON instead of styled text")

    report = subparsers.add_parser(
        "report",
        help="export a self-contained evidence report from the local measurement log (markdown, or --json)",
        parents=[global_options],
    )
    report.add_argument("--days", type=_positive_int, default=7, help="window length in days, ending now (default: 7)")
    report.add_argument("--target", default=None, help="restrict the report to one target (default: every target in the window)")
    report.add_argument("--out", default=None, help="write the markdown report to a file (UTF-8) instead of stdout")
    report.add_argument(
        "--html",
        default=None,
        metavar="FILE",
        help="write a self-contained HTML report (dark theme, inline SVG trends) to FILE (UTF-8); ignored under --json",
    )
    report.add_argument(
        "--csv",
        default=None,
        metavar="FILE",
        help="write the evidence table as CSV to FILE (UTF-8); ignored under --json",
    )
    report.add_argument(
        "--prometheus",
        default=None,
        metavar="FILE",
        help="write Prometheus text exposition metrics (textfile-collector format) to FILE (UTF-8); ignored under --json",
    )
    report.add_argument("--json", action="store_true", help="output machine-readable JSON instead of markdown")

    prune = subparsers.add_parser(
        "prune",
        help="delete stored measurements and route snapshots older than N days (learned baselines and saved services are kept)",
        parents=[global_options],
    )
    prune.add_argument(
        "--older-than",
        type=_positive_int,
        required=True,
        metavar="DAYS",
        help="delete history older than this many days (required: nothing is ever pruned by default)",
    )
    prune.add_argument("--dry-run", action="store_true", help="only count what would be deleted; change nothing")
    prune.add_argument("--vacuum", action="store_true", help="afterwards, rebuild the database file so the freed space returns to the disk")
    prune.add_argument("--json", action="store_true", help="output machine-readable JSON instead of styled text")

    service = subparsers.add_parser(
        "service",
        help="manage the saved service list (persisted locally; shared by the CLI and the TUI services board)",
        parents=[global_options],
    )
    service_sub = service.add_subparsers(dest="service_command", required=True)

    svc_add = service_sub.add_parser("add", help="save (or update) a service in the curated list")
    svc_add.add_argument("name", help="label for the service, e.g. 'My VPN' -- the saved list's identity")
    svc_add.add_argument("host", help="hostname or IP the service's checks target")
    svc_add.add_argument(
        "--checks",
        default=",".join(_CHECK_CHOICES),
        help="comma-separated subset of checks to enable (default: all five)",
    )

    svc_list = service_sub.add_parser("list", help="list the saved services")
    svc_list.add_argument("--json", action="store_true", help="output machine-readable JSON instead of styled text")

    svc_remove = service_sub.add_parser("remove", help="remove a service from the saved list")
    svc_remove.add_argument("name", help="exact saved name to remove")

    svc_check = service_sub.add_parser("check", help="run a saved service's checks now and report the result")
    svc_check.add_argument("name", help="exact saved name to check")
    svc_check.add_argument("--json", action="store_true", help="output machine-readable JSON instead of styled text")

    completions = subparsers.add_parser(
        "completions",
        help="print a shell completion script to stdout, ready for the shell's completion directory",
        parents=[global_options],
    )
    completions.add_argument(
        "shell",
        choices=completion_shells(),
        help="the shell to print completions for",
    )

    subparsers.add_parser(
        "tui",
        help='launch the live terminal dashboard (requires: pip install -e ".[tui]")',
        parents=[global_options],
    )

    return parser


# ---------------------------------------------------------------------------
# diagnose
# ---------------------------------------------------------------------------


def run_diagnose_command(
    container: Container,
    config: NetScopeConfig,
    gateway: str | None = None,
    *,
    json_output: bool = False,
) -> int:
    """Runs the `diagnose` command: one measurement round via
    `run_measurement_round` (the canonical diagnosis use case),
    persists the resulting measurements if the container was built with
    a repository, and prints a human-readable (or `--json`) result.

    Gateway handling: an explicit `gateway` argument wins; `None` (the
    function-level default, preserving the pre-0.2 contract for direct
    callers) means "no gateway measurement"; the CLI passes the parsed
    `--gateway` value, whose default `auto` resolves through
    `app.gateway.resolve_gateway` (explicit config -> OS detection ->
    none).

    Returns a process exit code. Always `0` on ordinary completion --
    a completed diagnosis, whether it found a problem or not, is not a
    CLI-level failure.
    """
    resolved_gateway = resolve_gateway(gateway, config) if gateway is not None else config.gateway
    measurements, experience, diagnosis = run_measurement_round(container, config, gateway=resolved_gateway)
    record_measurements(container, measurements)

    if json_output:
        report = build_diagnose_report(measurements, experience, diagnosis, gateway=resolved_gateway)
        console().print_json(json.dumps(report))
        return 0

    c = console()
    c.print()
    c.print(f"Experience score: {experience.score:.0f}/100 ({experience.level.value})")
    c.print(measurements_table(measurements))
    c.print()
    c.print(diagnosis_panel(diagnosis))
    if resolved_gateway is None:
        c.print(
            f"[dim]Tip: no gateway probed -- pass --gateway auto (or set gateway in {escape(str(paths.config_path()))}) "
            "to localize Wi-Fi/router vs. ISP issues.[/dim]"
        )
    c.print()
    return 0


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------


def parse_checks(spec: str) -> set[ProbeType]:
    """Parse a comma-separated check list ('icmp,dns') into ProbeTypes.
    Raises argparse-friendly ValueError on an unknown name."""
    names = [name.strip().lower() for name in spec.split(",") if name.strip()]
    if not names:
        raise ValueError("at least one check must be requested")
    by_value: dict[str, ProbeType] = {p.value: p for p in ProbeType if p.value in _CHECK_CHOICES}
    unknown = [n for n in names if n not in by_value]
    if unknown:
        raise ValueError(f"unknown check(s): {', '.join(unknown)}. Valid checks: {', '.join(_CHECK_CHOICES)}")
    return {by_value[n] for n in names}


def run_check_command(
    container: Container,
    target: str,
    checks: set[ProbeType] | frozenset[ProbeType],
    *,
    json_output: bool = False,
) -> int:
    """Runs the `check` command: the target's checks via `check_target`,
    plus score and diagnosis -- the same pipeline a Service goes
    through, on any target the user names."""
    measurements, experience, diagnosis = check_target(target, container, checks)
    record_measurements(container, measurements)

    if json_output:
        report = build_diagnose_report(measurements, experience, diagnosis, gateway=None)
        report["report"] = "check"
        report["target"] = target
        console().print_json(json.dumps(report))
        return 0

    _print_check_result(measurements, experience, diagnosis, title=f"Checks against {target}")
    return 0


def _print_check_result(measurements: list[RawMeasurement], experience: ExperienceEvent, diagnosis: Diagnosis | None, *, title: str) -> None:
    """The one presentation path for `check`-shaped results -- the
    `netscope check` command and `netscope service check` render through
    here, so the two never drift (same score line, same measurements
    table, same diagnosis panel)."""
    c = console()
    c.print()
    c.print(f"Experience score: {experience.score:.0f}/100 ({experience.level.value})")
    c.print(measurements_table(measurements, title=title))
    for warning in certificate_warnings(measurements):
        c.print(warning)
    c.print()
    c.print(diagnosis_panel(diagnosis))
    c.print()


def _ordered_service_checks(enabled: set[ProbeType]) -> list[ProbeType]:
    """The CLI's fixed display order for service checks (the same order
    `--checks` documents), never storage order -- storage sorts
    alphabetically for byte-stable rows (service_repository.py), display
    keeps the documented icmp,dns,tcp,tls,http order."""
    return [check for check in (ProbeType(choice) for choice in _CHECK_CHOICES) if check in enabled]


# ---------------------------------------------------------------------------
# service (v0.7) -- TASK-032's storage half reaches the CLI
# ---------------------------------------------------------------------------


def run_service_add_command(container: Container, name: str, host: str, checks: set[ProbeType]) -> int:
    """Runs `service add`: validate + upsert via `save_service`, then
    one honest line -- "saved" for a new entry, "updated" for an
    upserted one, with the effective check set spelled out so a typo in
    `--checks` never saves silently."""
    try:
        service, created = save_service(name, host, checks, container)
    except (ValueError, RuntimeError) as exc:
        console().print(f"[red]{escape(str(exc))}[/red]")
        return 1

    checks_text = ", ".join(check.value for check in _ordered_service_checks(service.enabled_checks)) or "none yet"
    if created:
        console().print(f"Saved service [bold]{escape(service.name)}[/] — {escape(service.host)} (checks: {checks_text})")
        console().print(f"[dim]run it anytime:[/] netscope service check {escape(service.name)}")
    else:
        console().print(f"Updated service [bold]{escape(service.name)}[/] — host {escape(service.host)} (checks: {checks_text})")
    return 0


def run_service_list_command(container: Container, *, json_output: bool = False) -> int:
    """Runs `service list`: the curated list exactly as persisted,
    alphabetical by name -- never merged with log-derived targets here
    (the TUI board does that join, visibly; the CLI shows the truth of
    the saved list alone)."""
    services = list_services(container)

    if json_output:
        payload = {
            "tool": "netscope",
            "report": "services",
            "services": [
                {
                    "name": svc.name,
                    "host": svc.host,
                    "checks": [check.value for check in _ordered_service_checks(svc.enabled_checks)],
                }
                for svc in services
            ],
        }
        console().print_json(json.dumps(payload))
        return 0

    c = console()
    if not services:
        c.print("No saved services yet.")
        c.print("[dim]save one:[/] netscope service add NAME HOST [--checks icmp,dns,tcp,tls,http]")
        c.print("[dim]the netscope tui services board also shows every target the log already holds[/]")
        return 0

    table = Table(title="Saved services")
    table.add_column("Name", style="bold")
    table.add_column("Host")
    table.add_column("Checks")
    for svc in services:
        checks_text = ", ".join(check.value for check in _ordered_service_checks(svc.enabled_checks)) or "[dim]none yet[/]"
        # Name and host are user-supplied text: Text() cells are never
        # parsed as markup, so a name like "office [vpn]" renders
        # verbatim and "x[/]" cannot crash the listing.
        table.add_row(Text(svc.name), Text(svc.host), checks_text)
    c.print()
    c.print(table)
    c.print(f"\n[dim]{len(services)} service{'s' if len(services) != 1 else ''} · run one:[/] netscope service check NAME")
    return 0


def run_service_remove_command(container: Container, name: str) -> int:
    """Runs `service remove`: one honest line -- "removed" when the row
    existed, "no such service" (plus what IS saved) when it didn't, so
    a typo'd name is never a silent success."""
    try:
        removed = remove_service(name, container)
    except RuntimeError as exc:
        console().print(f"[red]{escape(str(exc))}[/red]")
        return 1

    if removed:
        console().print(f"Removed service [bold]{escape(name)}[/]")
        return 0

    saved = [svc.name for svc in list_services(container)]
    c = console()
    if saved:
        c.print(f"[red]no saved service named '{escape(name)}'[/] [dim](saved: {escape(', '.join(saved))})[/]")
    else:
        c.print(f"[red]no saved service named '{escape(name)}'[/] [dim](the saved list is empty)[/]")
    return 1


def run_service_check_command(container: Container, name: str, *, json_output: bool = False) -> int:
    """Runs `service check`: the saved Service's own curated checks
    (name, host and check set come from the persisted entry, never
    re-typed), through the same `check_service` pipeline and the same
    presentation as `netscope check` -- one pipeline, two entry points.
    Results persist exactly like `netscope check` does."""
    saved = {svc.name: svc for svc in list_services(container)}
    service = saved.get(name)
    if service is None:
        c = console()
        if saved:
            c.print(f"[red]no saved service named '{escape(name)}'[/] [dim](saved: {escape(', '.join(sorted(saved)))})[/]")
        else:
            c.print(f"[red]no saved service named '{escape(name)}'[/] [dim](the saved list is empty -- add one with netscope service add)[/]")
        return 1

    measurements, experience, diagnosis = check_service(service, container)
    record_measurements(container, measurements)

    if json_output:
        report = build_diagnose_report(measurements, experience, diagnosis, gateway=None)
        report["report"] = "service-check"
        report["service"] = service.name
        report["target"] = service.host
        console().print_json(json.dumps(report))
        return 0

    _print_check_result(measurements, experience, diagnosis, title=f"{service.name} — checks against {service.host}")
    return 0


# ---------------------------------------------------------------------------
# route
# ---------------------------------------------------------------------------


def run_route_command(
    container: Container,
    target: str,
    *,
    resolve_hostnames: bool = True,
    json_output: bool = False,
) -> int:
    """Runs the `route` command: one traceroute + enrichment + churn
    analysis via the `run_route_analysis` use case (never icmplib or
    core.routing re-implemented here), then presentation.

    A failed traceroute (e.g. permission denied, no hops obtained) is
    presented as a clean failure message, never a fabricated empty or
    successful route -- and returns exit code `1`, distinct from the
    diagnose commands' always-`0`: a diagnosis finding a problem still
    completed successfully, but a traceroute that could not produce any
    route data did not complete its job.
    """
    result = run_route_analysis(target, container, resolve_hostnames=resolve_hostnames)

    if json_output:
        churn = result.churn
        payload = {
            "tool": "netscope",
            "report": "route",
            "target": target,
            "success": result.success,
            "error": result.measurement.error,
            "hops": serialize_route_hops(result.snapshot.hops) if result.snapshot is not None else [],
            "stability": {
                "is_stable": churn.is_stable if churn else None,
                "change_count": churn.change_count if churn else None,
                "snapshot_count": churn.snapshot_count if churn else None,
                "prior_runs": result.prior_runs,
                "window_start": churn.window_start.isoformat() if churn is not None and churn.window_start is not None else None,
                "last_change": serialize_route_change(churn.last_change) if churn is not None and churn.last_change is not None else None,
            },
        }
        console().print_json(json.dumps(payload))
        return 0 if result.success else 1

    c = console()
    if not result.success:
        c.print(f"Could not trace the route to {escape(target)}: {escape(result.measurement.error or 'unknown error')}")
        return 1

    snapshot = result.snapshot
    assert snapshot is not None and result.churn is not None
    hop_count = len(snapshot.hops)
    c.print()
    c.print(route_table(snapshot.hops, title=f"Route to {target} ({hop_count} hop{'s' if hop_count != 1 else ''})"))
    c.print(
        f"  [dim]ASN data: {'available' if container.asn_lookup is not None else 'not configured'} "
        f"(drop an ASN database at {escape(str(paths.ipasn_path()))} to enable AS numbers)[/dim]"
    )

    c.print(f"Route stability: {escape(route_stability_summary(result.churn, result.prior_runs))}")
    if not result.churn.is_stable and result.churn.change_count > 1:
        c.print(
            f"  [dim]{result.churn.change_count} path change(s) across the last {result.churn.snapshot_count} runs -- "
            "the latest is shown; --json carries them all[/dim]"
        )
    c.print()
    return 0


# ---------------------------------------------------------------------------
# history
# ---------------------------------------------------------------------------


def run_history_command(
    container: Container,
    *,
    limit: int = 20,
    json_output: bool = False,
    csv_out: str | None = None,
) -> int:
    """Runs the `history` command: recent measurement rounds
    reconstructed from the local SQLite log via `recent_rounds`.

    Renderings: the styled table (default), machine-readable JSON
    (`--json`), and -- v0.17 -- a CSV file export (`--csv FILE`): one
    row per stored measurement with its round denormalized onto every
    row, written with explicit UTF-8 for the same reason every other
    exported file is. Like the report's `--html`, the export is ignored
    under `--json` -- one primary rendering per invocation."""
    rounds = recent_rounds(container, limit=limit)

    if json_output:
        payload = {
            "tool": "netscope",
            "report": "history",
            "rounds": [
                {
                    "timestamp": r.timestamp.isoformat(),
                    "experience": serialize_experience(r.experience) if r.experience else None,
                    "measurements": [serialize_measurement(m) for m in r.measurements],
                }
                for r in rounds
            ],
        }
        console().print_json(json.dumps(payload))
        return 0

    if csv_out is not None:
        # Explicit UTF-8 and newline="": the CSV is an export artifact
        # someone opens in a spreadsheet, and Windows consoles default
        # to legacy code pages just as they always have.
        if not _write_output(csv_out, history_rounds_csv(rounds), newline=""):
            return 1
        measurements = sum(len(r.measurements) for r in rounds)
        tail = " -- the log has no rounds yet, so the file carries the header only" if not rounds else ""
        console().print(f"CSV export ({measurements} measurement(s) in {len(rounds)} round(s)) written to [bold]{escape(csv_out)}[/bold]{tail}")
        return 0

    c = console()
    if not rounds:
        c.print(f"No history yet -- run [bold]netscope diagnose[/bold] first; every round is saved locally in {escape(str(paths.database_path()))}")
        return 0

    from rich.table import Table as RichTable

    table = RichTable(title=f"Recent rounds (last {len(rounds)})", show_header=True, header_style="bold cyan", expand=True)
    table.add_column("When", no_wrap=True)
    table.add_column("Score", justify="right")
    table.add_column("Level")
    table.add_column("Checks", justify="center")
    table.add_column("Detail", style="dim", overflow="fold")
    for r in rounds:
        score = f"{r.experience.score:.0f}" if r.experience else "—"
        level = r.experience.level.value if r.experience else "unknown"
        ok = sum(1 for m in r.measurements if m.success)
        failed = [m for m in r.measurements if not m.success]
        detail = "; ".join(f"{m.probe_type.value}: {truncate(m.error, 40)}" for m in failed) if failed else "all checks ok"
        table.add_row(format_time(r.timestamp), score, level, f"{ok}/{len(r.measurements)}", Text(detail))
    c.print()
    c.print(table)
    scores = [r.experience.score for r in rounds if r.experience]
    trend = sparkline(scores)
    if trend:
        c.print(f"  score trend  [bold cyan]{trend}[/bold cyan]  low {min(scores):.0f} · high {max(scores):.0f} over {len(scores)} scored rounds")
    c.print()
    return 0


# ---------------------------------------------------------------------------
# drift
# ---------------------------------------------------------------------------


# Per-vital display metadata, keyed by the core verdict's vital name:
# the human label (with the window statistic named -- median vs mean is
# part of the honest story) and the unit each number wears. Presentation
# only -- the values and verdicts come from core untouched.
_DRIFT_VITAL_LABELS = {
    "latency": ("Latency (median)", "ms"),
    "packet_loss": ("Packet loss (mean)", "pp"),
    "jitter": ("Jitter (median)", "ms"),
    "throughput": ("Throughput (median)", "Mbps"),
}

_DRIFT_VERDICT_STYLES = {
    "degrading": "bold red",
    "improving": "green",
    "stable": "cyan",
    "insufficient_history": "dim",
}

# The table is the human rendering, so the machine verdict words get
# human words where the machine's word is not already a sentence
# ("degrading" reads fine; "insufficient_history" is JSON vocabulary).
# The JSON payload keeps the canonical words untouched. The label stays
# short enough for the narrowest verdict column it renders in -- a
# wrapped verdict cell would smear the table's borders across the
# collapse of two rows.
_DRIFT_VERDICT_LABELS = {
    "degrading": "degrading",
    "improving": "improving",
    "stable": "stable",
    "insufficient_history": "no data",
}


def _format_drift_change(vital: str, change_abs: float | None, change_pct: float | None) -> str:
    """The Change cell: the absolute move in the vital's own unit plus
    the relative one; loss speaks in percentage points only -- a ratio
    from a 0.2% floor is the meaningless number core/drift.py refuses
    to make a signal, and the table must not dress it up as one. An
    unmeasurable change (either half absent) renders as an em dash --
    absence disclosed, not zero claimed."""
    if change_abs is None:
        return "--"
    unit = _DRIFT_VITAL_LABELS[vital][1]
    absolute = f"{change_abs:+.1f}{unit}"
    if change_pct is None or vital == "packet_loss":
        return absolute
    return f"{absolute} ({change_pct:+.0f}%)"


def run_drift_command(container: Container, target: str, *, days: int = 7, json_output: bool = False, fail_on_degrading: bool = False) -> int:
    """Runs the `drift` command: the target's two history windows
    compared via the `run_drift_analysis` use case (never window math
    re-derived here), then presentation.

    Exit code (v0.20, the night shift's scheduler primitive): `0` when
    the verdict asks nothing of the reader -- stable, improving, or the
    honest "not enough data" (a coverage finding, not a failure, the
    same convention `history` sets for an empty log) -- and `1` only
    under `--fail-on-degrading` when the overall verdict is degrading,
    so a cron line or CI job can act on the watch's one answer:

        netscope drift example.com --fail-on-degrading || mail ..."""
    report = run_drift_analysis(target, container, recent_days=days)

    if json_output:
        payload = {
            "tool": "netscope",
            "report": "drift",
            "target": target,
            "recent_days": report.recent_days,
            "window": {
                "start": report.window_start.isoformat(),
                "boundary": report.boundary.isoformat(),
                "end": report.end.isoformat(),
            },
            "overall": report.overall,
            "vitals": [
                {
                    "vital": v.vital,
                    "verdict": v.verdict,
                    "older": v.older_stat,
                    "recent": v.recent_stat,
                    "change_abs": v.change_abs,
                    "change_pct": v.change_pct,
                    "older_samples": v.older_samples,
                    "recent_samples": v.recent_samples,
                    "detail": v.detail,
                }
                for v in report.vitals
            ],
            "evidence": list(report.evidence),
        }
        console().print_json(json.dumps(payload))
        return 1 if fail_on_degrading and report.overall == "degrading" else 0

    c = console()
    total_samples = sum(v.older_samples + v.recent_samples for v in report.vitals)
    c.print()
    if total_samples == 0:
        c.print(
            f"No stored history for [bold]{escape(target)}[/bold] in the last {2 * days} days -- "
            f"run [bold]netscope check {escape(target)}[/bold] regularly; the watch needs two windows of stored rounds."
        )
        c.print()
        return 0

    c.print(
        f"[bold]Drift watch: {escape(target)}[/bold]  [dim]"
        f"older window {report.window_start:%Y-%m-%d %H:%M} -> {report.boundary:%Y-%m-%d %H:%M} | "
        f"recent window {report.boundary:%Y-%m-%d %H:%M} -> {report.end:%Y-%m-%d %H:%M}[/dim]"
    )

    table = Table(title=None, show_header=True, header_style="bold cyan", expand=True)
    table.add_column("Vital", no_wrap=True)
    table.add_column(f"Older ({days}d)", justify="right")
    table.add_column(f"Recent ({days}d)", justify="right")
    table.add_column("Change", justify="right")
    table.add_column("Verdict")
    for v in report.vitals:
        label, unit = _DRIFT_VITAL_LABELS[v.vital]
        style = _DRIFT_VERDICT_STYLES[v.verdict]
        older = "--" if v.older_stat is None else f"{v.older_stat:.1f}{unit}"
        recent = "--" if v.recent_stat is None else f"{v.recent_stat:.1f}{unit}"
        verdict_label = _DRIFT_VERDICT_LABELS[v.verdict]
        table.add_row(label, older, recent, _format_drift_change(v.vital, v.change_abs, v.change_pct), f"[{style}]{verdict_label}[/]")
    c.print(table)

    overall_style = _DRIFT_VERDICT_STYLES[report.overall]
    overall_label = _DRIFT_VERDICT_LABELS[report.overall]
    c.print(f"Overall: [{overall_style}]{overall_label}[/]")
    for sentence in report.evidence:
        c.print(f"  [dim]{escape(sentence)}[/dim]")
    c.print("  [dim]windows are inclusive on both ends; readings outside them are ignored -- --json carries every sample count[/dim]")
    if fail_on_degrading and report.overall == "degrading":
        c.print("[bold red]drift alarm: exiting 1 — the verdict is degrading[/bold red]")
        return 1
    c.print()
    return 0


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------


# ok/warn/fail for the check rows; healthy/warnings/failures for the
# overall line -- one map, because the words never collide.
_DOCTOR_STATUS_STYLES = {
    "ok": "green",
    "warn": "yellow",
    "fail": "bold red",
    "healthy": "green",
    "warnings": "yellow",
    "failures": "bold red",
}


def run_doctor_command(
    container: Container,
    config: NetScopeConfig,
    *,
    json_output: bool = False,
    config_path=None,
    home_dir=None,
    gateway_lookup=None,
    raw_icmp_test=None,
    platform_name=None,
    now=None,
    database_error: str | None = None,
) -> int:
    """Runs the `doctor` command: the app layer's run_doctor use case
    (the inspection lives there, never here), then presentation.

    Exit code: `0` unless the install cannot do its job -- a config
    file that does not parse, a database at a schema era this program
    does not own, a log it cannot open. Warnings (advice about the
    house: optional databases missing or stale, no gateway detected,
    the unprivileged ICMP fallback, an offline-looking resolver) never
    take the exit code: `netscope doctor || ...` in a setup script
    means broken, never could-be-nicer.

    The injection parameters pass straight through to the use case, so
    tests drive this command with a fake gateway, a fake socket
    privilege, a pinned platform, a temporary home and a pinned clock
    -- the same date-immunity the drift suite set in v0.15."""
    report = run_doctor(
        container,
        config,
        config_path=config_path,
        home_dir=home_dir,
        gateway_lookup=gateway_lookup,
        raw_icmp_test=raw_icmp_test,
        platform_name=platform_name,
        now=now,
        database_error=database_error,
    )

    if json_output:
        payload = {
            "tool": "netscope",
            "report": "doctor",
            "version": report.version,
            "python": report.python_version,
            "platform": report.platform_name,
            "config_path": report.config_path,
            "overall": report.overall,
            "checks": [{"name": check.name, "status": check.status, "detail": check.detail} for check in report.checks],
        }
        console().print_json(json.dumps(payload))
        return 1 if report.has_failures else 0

    c = console()
    c.print()
    c.print(
        f"[bold]Doctor: NetScope's own house[/bold]  [dim]netscope {report.version} · Python {report.python_version} · {report.platform_name}[/dim]"
    )
    table = Table(title=None, show_header=True, header_style="bold cyan", expand=True)
    table.add_column("Check", no_wrap=True)
    table.add_column("Status", no_wrap=True)
    table.add_column("Detail")
    for check in report.checks:
        style = _DOCTOR_STATUS_STYLES[check.status]
        # Details quote file paths and config keys -- user text, never markup.
        table.add_row(check.name, f"[{style}]{check.status}[/]", Text(check.detail))
    c.print(table)

    overall_style = _DOCTOR_STATUS_STYLES[report.overall]
    c.print(f"Overall: [{overall_style}]{report.overall}[/]")
    if report.has_failures:
        c.print("[bold red]doctor: exiting 1 — the install cannot do its job; fix the failing rows above[/bold red]")
        c.print()
        return 1
    if report.has_warnings:
        c.print("  [dim]warnings are advice, not failures -- the exit code stays 0; each row names exactly what is off[/dim]")
    c.print("  [dim]the doctor inspects the install, never the network -- for the network, run netscope diagnose[/dim]")
    c.print()
    return 0


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------


def run_report_command(
    container: Container,
    *,
    days: int = 7,
    target: str | None = None,
    out: str | None = None,
    html_out: str | None = None,
    csv_out: str | None = None,
    prometheus_out: str | None = None,
    json_output: bool = False,
    until: datetime | None = None,
) -> int:
    """Runs the `report` command: rebuilds the persisted measurement
    log into one self-contained evidence document (`build_evidence_report`)
    and emits it as markdown (stdout, or a UTF-8 file via `--out`) or
    machine-readable JSON (`--json`), and -- v0.10 -- as a standalone
    HTML page via `--html FILE`: the same facts, same caps, same
    disclosures, dressed with inline SVG trends and a score gauge, no
    scripts and no external assets.

    v0.17 adds two more export renderings of the same report: `--csv
    FILE` (the evidence tables flattened to one row per shown reading)
    and `--prometheus FILE` (the text exposition format a textfile
    collector or scraper reads). Both are ignored under `--json`, like
    `--html` before them -- one primary rendering per invocation.

    The markdown goes to stdout through plain `print` on purpose: it is
    an export artifact someone pipes, redirects or attaches -- it must
    reach the terminal byte-for-byte, not re-wrapped by the styled
    console. The HTML file is written with explicit UTF-8 for the same
    reason the markdown file is.

    `until` passes straight through to `build_evidence_report`'s own
    injectable clock: the CLI never sets it (the window ends now, as
    always), but the tests seed fixed-date rows and pin the clock to
    match -- seed dates and window end must age TOGETHER, not one
    without the other.
    """
    try:
        report = build_evidence_report(container, days=days, target=target, until=until)
    except ValueError as exc:
        console().print(f"[red]{escape(str(exc))}[/red]")
        return 2

    if json_output:
        console().print_json(json.dumps(serialize_evidence_report(report)))
        return 0

    markdown = evidence_report_markdown(report)
    if out is not None:
        # Explicit UTF-8: the report carries arrows, middle dots and
        # ellipses, and Windows consoles default to legacy code pages.
        if not _write_output(out, markdown):
            return 1
        console().print(f"Evidence report ({report.measurements} measurement(s), {report.failures} failed) written to [bold]{escape(out)}[/bold]")
    else:
        print(markdown)

    if html_out is not None:
        if not _write_output(html_out, evidence_report_html(report)):
            return 1
        console().print(
            f"HTML report ({report.measurements} measurement(s), {report.failures} failed) written to [bold]{escape(html_out)}[/bold] -- open it in any browser, it needs nothing else"
        )

    if csv_out is not None:
        # The truncation the human formats disclose in prose is
        # disclosed here, in the command's own voice: a CSV is data and
        # carries no prose of its own, so the count of rows past the
        # table cap rides on the confirmation line instead.
        truncated = sum(t.truncated for t in report.target_reports)
        note = f" ({truncated} row(s) past the table cap omitted)" if truncated else ""
        if not _write_output(csv_out, evidence_report_csv(report), newline=""):
            return 1
        console().print(
            f"CSV evidence table ({report.measurements} measurement(s), {report.failures} failed) written to [bold]{escape(csv_out)}[/bold]{note}"
        )

    if prometheus_out is not None:
        # Atomic replace matters most here: node_exporter's textfile
        # collector may scrape this path at any moment.
        if not _write_output(prometheus_out, evidence_report_prometheus(report), newline=""):
            return 1
        console().print(
            f"Prometheus metrics ({report.measurements} measurement(s), {report.failures} failed) written to [bold]{escape(prometheus_out)}[/bold] -- text exposition format, ready for a textfile collector or scraper"
        )
    return 0


def _write_output(path: str, content: str, *, newline: str | None = None) -> bool:
    """Write one requested output file atomically (ui/output.py); on
    failure print one clean line naming the path and the reason and
    return False, so the command exits 1 instead of dumping a traceback
    for a missing directory or a read-only destination."""
    try:
        write_text_atomic(path, content, newline=newline)
    except OSError as exc:
        console().print(f"[red]netscope: cannot write {escape(path)}:[/red] {escape(exc.strerror or str(exc))}")
        return False
    return True


# ---------------------------------------------------------------------------
# prune (v0.24)
# ---------------------------------------------------------------------------


def run_prune_command(
    container: Container,
    *,
    older_than_days: int,
    dry_run: bool = False,
    vacuum: bool = False,
    json_output: bool = False,
    now: datetime | None = None,
) -> int:
    """Runs `netscope prune`: the explicit data-retention pass. Exit 0 on
    success (including a dry run or nothing to delete), 1 when no log is
    wired."""
    try:
        result = prune_history(container, older_than_days=older_than_days, dry_run=dry_run, vacuum=vacuum, now=now)
    except RuntimeError as exc:
        console().print(f"[red]{escape(str(exc))}[/red]")
        return 1

    if json_output:
        payload = {
            "tool": "netscope",
            "report": "prune",
            "dry_run": result.dry_run,
            "older_than_days": result.older_than_days,
            "cutoff": result.cutoff.isoformat(),
            "measurements": result.measurements,
            "route_snapshots": result.route_snapshots,
            "bytes_before": result.bytes_before,
            "bytes_after": result.bytes_after,
        }
        console().print_json(json.dumps(payload))
        return 0

    c = console()
    verb = "Would delete" if result.dry_run else "Deleted"
    c.print(
        f"{verb} {result.measurements:,} measurement(s) and {result.route_snapshots:,} route snapshot(s) "
        f"older than {result.cutoff:%Y-%m-%d %H:%M} UTC ({result.older_than_days} day(s))."
    )
    c.print("[dim]learned baselines and saved services are never touched -- your normal survives a prune[/dim]")
    if result.dry_run:
        c.print("[dim]dry run: nothing was changed -- run again without --dry-run to delete[/dim]")
    elif result.bytes_before is not None and result.bytes_after is not None:
        c.print(f"Database compacted: {result.bytes_before / 1e6:,.1f} MB -> {result.bytes_after / 1e6:,.1f} MB")
    elif result.measurements or result.route_snapshots:
        c.print("[dim]the file keeps its size until compacted -- add --vacuum to return the space to the disk[/dim]")
    return 0


# ---------------------------------------------------------------------------
# monitor
# ---------------------------------------------------------------------------


def run_monitor_command(
    container: Container,
    config: NetScopeConfig,
    *,
    interval: float = 30.0,
    rounds: int = 0,
    gateway: str | None = AUTO_SENTINEL,
    drift_every: int = 0,
    fail_on_drift: bool = False,
    sleep: Callable[[float], None] = time.sleep,
    round_runner: Callable[[Container, NetScopeConfig, str | None], tuple] | None = None,
) -> int:
    """Runs the `monitor` command: continuous measurement rounds with
    evidence-based incident detection.

    Every round goes through the same `run_measurement_round` use case
    as `diagnose` (same scoring, same evidence, same diagnosis), then
    the round's Diagnosis feeds a `MonitorSession` (app.monitoring),
    which wraps `core.incidents.detect_incident`: a problem must be
    sustained for `sustain_threshold` (3) consecutive rounds to OPEN an
    incident, and a sustained-healthy stretch to CLOSE one -- single
    noisy samples never flap incident state, and sustained
    INSUFFICIENT_EVIDENCE stretches neither open nor close anything.

    The night shift (v0.20): with `drift_every` set, the drift watch is
    re-asked every Nth round for every target the round measured, and
    a `DriftAlarmSession` per target turns the verdict stream into
    transitions -- one honest line per evaluation: RAISED on the first
    degrading verdict, dim ongoing while it stays, CLEARED when it
    stops. `fail_on_drift` turns an alarm still active at stop into
    exit code 1, so a long-running supervisor can act without parsing
    output; without it the loop keeps the same contract as before
    (0 after a normal run, Ctrl+C included -- stopping a monitor is
    not a failure).

    `sleep` and `round_runner` are injectable so tests can drive the
    loop deterministically without real time or real probes.

    Exit code: 0 after a normal run (Ctrl+C included -- stopping a
    monitor is not a failure), 1 only if a round itself crashes or,
    under `fail_on_drift`, when a drift alarm was still active when
    monitoring stopped.
    """
    resolved_gateway = resolve_gateway(gateway, config) if gateway is not None else config.gateway
    session = MonitorSession()
    alarm_sessions: dict[str, DriftAlarmSession] = {}
    c = console()
    c.print()
    c.print(
        "[bold cyan]NetScope monitor[/bold cyan] [dim]— every {}s{}{} · sustained-problem incident detection · Ctrl+C to stop[/dim]".format(
            f"{interval:g}",
            f", {rounds} rounds" if rounds else "",
            f", drift watch every {drift_every} rounds" if drift_every > 0 else "",
        )
    )
    c.print()

    executed = 0
    try:
        while rounds <= 0 or executed < rounds:
            executed += 1
            try:
                if round_runner is not None:
                    measurements, experience, diagnosis = round_runner(container, config, resolved_gateway)
                else:
                    measurements, experience, diagnosis = run_measurement_round(container, config, gateway=resolved_gateway)
            except KeyboardInterrupt:
                raise
            except Exception as exc:  # noqa: BLE001 -- one bad round must not kill the monitor
                c.print(f"[red]round {executed}: measurement failed: {escape(str(exc))}[/red]")
                if rounds > 0:
                    continue
                sleep(interval)
                continue

            try:
                record_measurements(container, measurements)
            except KeyboardInterrupt:
                raise
            except Exception as exc:  # noqa: BLE001 -- a log that is briefly unwritable must not kill the monitor
                # The round WAS measured -- show it and keep going; only its
                # log entry is lost, and the line says so (v0.24: a locked or
                # full database used to end the whole monitor with a traceback).
                c.print(f"[yellow]round {executed}: measured, but not saved to the log: {escape(str(exc))}[/yellow]")

            failed = sum(1 for m in measurements if not m.success)
            c.print(
                f"  [{format_time(experience.timestamp)}]  score {experience.score:5.1f} ({experience.level.value})  "
                f"checks {len(measurements) - failed}/{len(measurements)} ok"
            )

            transition = session.process(diagnosis)
            if transition.kind is TransitionType.OPENED and transition.incident is not None and transition.incident.diagnosis is not None:
                c.print(f"  [bold red]⚠ incident OPENED[/bold red] — {escape(explain(transition.incident.diagnosis))}")
            elif transition.kind is TransitionType.UPDATED and transition.incident is not None:
                c.print("  [red]• incident ongoing[/red]")
            elif transition.kind is TransitionType.CLOSED and transition.incident is not None:
                c.print(f"  [green]✓ incident CLOSED[/green] — lasted until at least {format_time(experience.timestamp)}")

            # The night shift (v0.20): every Nth round, re-ask the
            # drift watch for every target the round measured and let
            # the per-target alarm session speak exactly one line.
            if drift_every > 0 and executed % drift_every == 0:
                for target in sorted({m.target for m in measurements}):
                    alarm = alarm_sessions.setdefault(target, DriftAlarmSession(target))
                    alarm_transition = alarm.process(run_drift_analysis(target, container))
                    if alarm_transition.kind is DriftAlarmKind.RAISED and alarm_transition.report is not None:
                        evidence = " ".join(alarm_transition.report.evidence[:2])
                        detail = evidence if evidence else f"overall verdict: {alarm_transition.report.overall}"
                        c.print(f"  [bold red]⚠ drift alarm RAISED[/bold red] — {escape(target)}: {escape(detail)}")
                    elif alarm_transition.kind is DriftAlarmKind.ONGOING:
                        c.print(f"  [red]• drift alarm ongoing[/red] — {escape(target)}")
                    elif alarm_transition.kind is DriftAlarmKind.CLEARED:
                        c.print(f"  [green]✓ drift alarm CLEARED[/green] — {escape(target)}")

            if executed < rounds or rounds <= 0:
                sleep(interval)
    except KeyboardInterrupt:
        c.print()
        c.print("[dim]monitor stopped[/dim]")

    if session.incident is not None and session.incident.is_active:
        c.print("[yellow]note: an incident was still open when monitoring stopped[/yellow]")

    active_alarms = sorted(t for t, s in alarm_sessions.items() if s.last_verdict == "degrading")
    if active_alarms:
        c.print("[yellow]note: a drift alarm was still active when monitoring stopped — " + escape(", ".join(active_alarms)) + "[/yellow]")
        if fail_on_drift:
            return 1
    c.print()
    return 0


# ---------------------------------------------------------------------------
# speed (v0.3)
# ---------------------------------------------------------------------------


def run_speed_command(
    container: Container,
    config: NetScopeConfig,
    url: str | None = None,
    seconds: float | None = None,
    *,
    json_output: bool = False,
) -> int:
    """Runs the `speed` command: one download-throughput measurement,
    rendered as a headline panel (or flat JSON). Exit code 0 only for a
    successful measurement -- a failed speed test is a real failure of
    the command's one job, not a soft warning."""
    measurement = run_speed_test(container, config, url=url, seconds=seconds)
    if json_output:
        from netscope.probes.bandwidth_probe import summarize

        console().print_json(json.dumps(summarize(measurement)))
        return 0 if measurement.success else 1
    console().print(speed_panel(measurement))
    if not measurement.success:
        console().print(f"[dim]target: {escape(measurement.target)}[/dim]")
        return 1
    return 0


# ---------------------------------------------------------------------------
# tui
# ---------------------------------------------------------------------------


def run_tui_command(config: NetScopeConfig | None = None) -> int:
    """Runs the `tui` command: the Textual dashboard. The import is
    lazy so `pip install netscope` (without the `tui` extra) never
    breaks, and a missing textual produces an actionable message.

    The shell receives the loaded config (v0.16): enrichment wiring in
    the lazy container build -- geo database path, the user's home,
    the ASN source -- reads the same config.toml every command reads,
    not a default-constructed guess."""
    try:
        from netscope.ui.tui.app import NetScopeTUI
    except ImportError as exc:
        # escape(): "[tui]" is a lowercase bracket pair, which Rich would
        # otherwise swallow as a style tag and print "pip install netscope".
        console().print(f"[red]The TUI requires the 'tui' extra:[/red] {escape('pip install netscope[tui]')}")
        console().print(f"[dim]({escape(str(exc))})[/dim]")
        return 1
    app = NetScopeTUI(config=config if config is not None else load_config())
    try:
        app.run()
    finally:
        # Textual's run() returns only once the thread workers have
        # finished, so no round can still be using the connections the
        # shell opened (v0.24.1).
        app.close_container()
    return 0


# ---------------------------------------------------------------------------
# completions
# ---------------------------------------------------------------------------


def run_completions_command(shell: str) -> int:
    """Runs the `completions` command: prints the requested shell's
    completion script verbatim. Plain print(), never the rich console --
    the output is redirected into a file or sourced by a shell, so a
    single ANSI escape sequence would corrupt it."""
    print(completion_script(shell), end="")
    return 0


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------


def _dispatch(command: str, args: argparse.Namespace, parser: argparse.ArgumentParser, container: Container, config: NetScopeConfig) -> int:
    """Run one subcommand and return its exit code (main() owns the
    process-level concerns: config, container, Ctrl+C)."""
    if command == "diagnose":
        exit_code = run_diagnose_command(
            container,
            config,
            gateway=getattr(args, "gateway", None),
            json_output=getattr(args, "json", False),
        )
    elif command == "check":
        try:
            checks = parse_checks(args.checks)
        except ValueError as exc:
            parser.error(str(exc))
            return 2  # pragma: no cover -- parser.error() already exits
        exit_code = run_check_command(container, args.target, checks, json_output=args.json)
    elif command == "route":
        exit_code = run_route_command(
            container,
            args.target,
            resolve_hostnames=not args.no_resolve,
            json_output=args.json,
        )
    elif command == "history":
        exit_code = run_history_command(container, limit=args.limit, json_output=args.json, csv_out=args.csv)
    elif command == "drift":
        exit_code = run_drift_command(container, args.target, days=args.days, json_output=args.json, fail_on_degrading=args.fail_on_degrading)
    elif command == "doctor":
        exit_code = run_doctor_command(container, config, json_output=args.json)
    elif command == "report":
        exit_code = run_report_command(
            container,
            days=args.days,
            target=args.target,
            out=args.out,
            html_out=args.html,
            csv_out=args.csv,
            prometheus_out=args.prometheus,
            json_output=args.json,
        )
    elif command == "monitor":
        if args.fail_on_drift and args.drift_every <= 0:
            parser.error("--fail-on-drift needs --drift-every N: without the watch being asked, no alarm can ever be active")
        exit_code = run_monitor_command(
            container,
            config,
            interval=args.interval,
            rounds=args.rounds,
            gateway=args.gateway,
            drift_every=args.drift_every,
            fail_on_drift=args.fail_on_drift,
        )
    elif command == "prune":
        exit_code = run_prune_command(
            container,
            older_than_days=args.older_than,
            dry_run=args.dry_run,
            vacuum=args.vacuum,
            json_output=args.json,
        )
    elif command == "speed":
        exit_code = run_speed_command(
            container,
            config,
            url=getattr(args, "url", None),
            seconds=getattr(args, "seconds", None),
            json_output=getattr(args, "json", False),
        )
    elif command == "service":
        sub = args.service_command
        if sub == "add":
            try:
                checks = parse_checks(args.checks)
            except ValueError as exc:
                parser.error(str(exc))
                return 2  # pragma: no cover -- parser.error() already exits
            exit_code = run_service_add_command(container, args.name, args.host, checks)
        elif sub == "list":
            exit_code = run_service_list_command(container, json_output=args.json)
        elif sub == "remove":
            exit_code = run_service_remove_command(container, args.name)
        elif sub == "check":
            exit_code = run_service_check_command(container, args.name, json_output=args.json)
        else:  # pragma: no cover -- argparse rejects unknown subcommands itself
            parser.error(f"unrecognized service command: {sub}")
            return 2
    else:  # pragma: no cover -- argparse rejects unknown commands itself
        parser.error(f"unrecognized command: {command}")
        return 2
    return exit_code


def main() -> None:
    parser = build_arg_parser()
    args = parser.parse_args()
    command = args.command or "diagnose"

    # Completion scripts are pure static text: print them before any
    # logging setup, config read or container build -- none of that
    # belongs in a tab-completion pipeline.
    if command == "completions":
        raise SystemExit(run_completions_command(args.shell))

    configure_logging(verbose=args.verbose)
    try:
        config = load_config()
    except ConfigError as exc:
        if command != "doctor":
            console().print(f"[red]netscope: the configuration file cannot be used:[/red] {escape(str(exc))}")
            console().print("[dim]fix the file (or run [bold]netscope doctor[/bold] for the full picture of the install)[/dim]")
            raise SystemExit(2) from None
        # The doctor names the broken file as a failure row; meanwhile it
        # examines everything else on built-in defaults.
        config = NetScopeConfig()

    # The TUI builds its own container lazily (inside its worker loop),
    # so `netscope tui` never opens a SQLite file it doesn't need.
    if command == "tui":
        raise SystemExit(run_tui_command(config))

    try:
        container = build_container(config=config)
    except StorageUnavailableError as exc:
        if command == "doctor":
            # The doctor exists to diagnose a broken install -- including
            # a broken database -- so it runs without storage and reports
            # the failure as a row, instead of dying before it can speak.
            with build_container(config=config, with_storage=False) as offline_container:
                doctor_exit_code = run_doctor_command(offline_container, config, json_output=args.json, database_error=str(exc))
            raise SystemExit(doctor_exit_code) from None
        console().print(f"[red]netscope: the local measurement database cannot be opened:[/red] {escape(str(exc))}")
        console().print("[dim]run [bold]netscope doctor[/bold] for a full diagnosis of the install[/dim]")
        raise SystemExit(2) from None

    try:
        exit_code = _dispatch(command, args, parser, container, config)
    except KeyboardInterrupt:
        # Ctrl+C mid-round: end the half-printed line and exit with the
        # shell's conventional 128 + SIGINT, not a traceback. (`monitor`
        # catches its own interrupt to print its summary first.)
        console().print()
        raise SystemExit(130) from None
    finally:
        # The database connections are released here -- after a clean
        # run, an error and Ctrl+C alike -- not left to the garbage
        # collector at interpreter exit (v0.24.1).
        container.close()
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
