"""
TUI smoke + behavior tests (tests/test_tui.py).

The TUI is tested fully offline: a fake round_fn returns scripted
measurements/experience/diagnosis, so no real probe ever runs and no
wall-clock interval matters (interval is set to an hour; the test
calls request_round() directly and waits for the RoundDone message to
land). Since v0.6 the same offline pattern drives every SCREEN:
navigation keys, the network/route/history/services views (with fake
discovery, fake traceroute, and an in-memory log), and the shell's
replay-the-latest-round delivery. Requires textual (installed with the
dev extra) -- skipped cleanly otherwise.
"""

from __future__ import annotations

import asyncio
import re
import threading
import time
from datetime import timedelta

import pytest

from netscope.adapters.probes.registry import ProbeRegistry
from netscope.app.config import NetScopeConfig
from netscope.app.container import Container
from netscope.app.gateway import resolve_gateway
from netscope.core.models import (
    SERVICE_CHECK_TYPES,
    Diagnosis,
    Evidence,
    ExperienceEvent,
    ExperienceLevel,
    Hypothesis,
    NetworkInterface,
    NetworkSnapshot,
    ProbeType,
    RawMeasurement,
    RouteHop,
    RouteSnapshot,
    Service,
    Severity,
    utcnow,
)
from tests.resources import close_after_test


def _contains_word(text: str, needle: str) -> bool:
    """Word-boundary containment for host assertions (see test_cli._contains_word).

    Used instead of plain ``needle in text`` so a host token cannot match as
    an arbitrary substring inside a larger URL/path.
    """
    return re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", text) is not None


class _FakeProbe:
    """Never actually called (round_fn is faked); satisfies the registry."""

    def __init__(self, probe_type: ProbeType):
        self.probe_type = probe_type
        self.calls: list[str] = []

    def run(self, target: str, **options) -> RawMeasurement:
        self.calls.append(target)
        return RawMeasurement(probe_type=self.probe_type, target=target, success=True, latency_ms=1.0)


def _fake_container(
    discovery: _FakeDiscovery | None = None,
    repository: _FakeRepo | None = None,
    service_repository: ServiceRepository | None = None,
) -> Container:
    probes = {p: _FakeProbe(p) for p in (ProbeType.ICMP, ProbeType.DNS, ProbeType.HTTP, ProbeType.TCP, ProbeType.TLS, ProbeType.TRACEROUTE)}
    kwargs: dict = {}
    if discovery is not None:
        kwargs["discovery_provider"] = discovery
    if repository is not None:
        kwargs["measurement_repository"] = repository
    if service_repository is not None:
        kwargs["service_repository"] = service_repository
    return Container(probe_registry=ProbeRegistry(probes=probes), **kwargs)


class _ScriptedTraceroute:
    """Traceroute adapter double: returns a canned RouteSnapshot (or a
    canned failure) without touching the network."""

    probe_type = ProbeType.TRACEROUTE

    def __init__(self, hops: list[RouteHop] | None = None, error: str | None = None):
        self.hops = hops
        self.error = error

    def run(self, target: str, **options) -> RawMeasurement:
        if self.error is not None:
            return RawMeasurement(probe_type=ProbeType.TRACEROUTE, target=target, success=False, error=self.error)
        assert self.hops is not None
        return RawMeasurement(
            probe_type=ProbeType.TRACEROUTE,
            target=target,
            success=True,
            latency_ms=None,
            extra={"route": RouteSnapshot(target=target, hops=list(self.hops))},
        )


class _FakeDiscovery:
    """Discovery adapter double: returns one canned NetworkSnapshot."""

    def __init__(self, snapshot: NetworkSnapshot):
        self.snapshot = snapshot

    def discover(self) -> NetworkSnapshot:
        return self.snapshot


class _FakeRepo:
    """In-memory stand-in for MeasurementRepository: latest() returns
    rows newest-first, save() records them -- enough for the history
    and services screens, fully offline."""

    def __init__(self, rows: list[RawMeasurement] | None = None):
        self.rows: list[RawMeasurement] = list(rows or [])

    def latest(self, limit: int = 200) -> list[RawMeasurement]:
        return self.rows[:limit]

    def save(self, measurement: RawMeasurement) -> None:
        self.rows.insert(0, measurement)


textual = pytest.importorskip("textual")

from netscope.core.asn import AsnInfo  # noqa: E402
from netscope.core.geo import GeoInfo, Place  # noqa: E402
from netscope.persistence.service_repository import ServiceRepository  # noqa: E402
from netscope.ui.cli import run_tui_command  # noqa: E402
from netscope.ui.tui.app import NetScopeTUI  # noqa: E402 -- after importorskip
from netscope.ui.tui.screens.dashboard import DashboardScreen  # noqa: E402
from netscope.ui.tui.screens.diagnostics import DiagnosticsScreen  # noqa: E402
from netscope.ui.tui.screens.history import HistoryScreen  # noqa: E402
from netscope.ui.tui.screens.network import NetworkScreen  # noqa: E402
from netscope.ui.tui.screens.route import RouteScreen  # noqa: E402
from netscope.ui.tui.screens.services import ServicesScreen  # noqa: E402


def _ok_measurement(
    probe: ProbeType,
    target: str,
    latency: float,
    jitter_ms: float | None = None,
    extra: dict | None = None,
) -> RawMeasurement:
    return RawMeasurement(probe_type=probe, target=target, success=True, latency_ms=latency, jitter_ms=jitter_ms, extra=extra or {})


def _experience(score: float = 88.0, level: ExperienceLevel = ExperienceLevel.GOOD) -> ExperienceEvent:
    return ExperienceEvent(timestamp=utcnow(), score=score, level=level)


def _fake_round_fn(rounds: list[tuple]):
    """Build a round_fn that replays `rounds` (one tuple per call,
    repeating the last one forever)."""
    calls = {"n": 0}

    def round_fn(container, config, gateway):
        index = min(calls["n"], len(rounds) - 1)
        calls["n"] += 1
        return rounds[index]

    return round_fn


def _healthy_round(score: float = 88.0):
    measurements = [
        _ok_measurement(ProbeType.ICMP, "192.168.1.1", 2.0),
        _ok_measurement(ProbeType.ICMP, "1.1.1.1", 9.0),
        _ok_measurement(ProbeType.DNS, "example.com", 12.0),
        _ok_measurement(ProbeType.HTTP, "https://www.cloudflare.com/", 30.0),
    ]
    return measurements, _experience(score), None


def _failing_round():
    measurements = [
        RawMeasurement(probe_type=ProbeType.ICMP, target="1.1.1.1", success=False, error="timeout"),
        _ok_measurement(ProbeType.DNS, "example.com", 12.0),
        RawMeasurement(probe_type=ProbeType.HTTP, target="https://www.cloudflare.com/", success=False, error="connection refused"),
    ]
    diagnosis = Diagnosis(
        classification=Hypothesis.DESTINATION_ISSUE,
        evidence=[Evidence(metric="destination_latency", tested=True, severity=Severity.CRITICAL)],
        confidence=0.9,
    )
    return measurements, _experience(20.0, ExperienceLevel.POOR), diagnosis


def _make_app(rounds: list[tuple]) -> NetScopeTUI:
    container = _fake_container()  # fake probes + no repositories: fully offline
    config = NetScopeConfig()
    return NetScopeTUI(container=container, config=config, interval=3600.0, round_fn=_fake_round_fn(rounds))


async def _wait_for_rounds(pilot, app: NetScopeTUI, count: int, timeout: float = 5.0) -> bool:
    """Pump the message loop until `count` rounds have landed (or
    timeout) -- the round runs on a worker thread, so determinism comes
    from polling app state with pauses, never sleeps."""
    waited = 0.0
    while app._round_count < count and waited < timeout:
        await pilot.pause(0.05)
        waited += 0.05
    await pilot.pause()
    return app._round_count >= count


async def test_tui_boots_and_renders_first_round():
    app = _make_app([_healthy_round()])
    async with app.run_test(size=(120, 40)) as pilot:
        assert await _wait_for_rounds(pilot, app, 1)
        score_card = str(app.query_one("#score_card").render())
        assert "88" in score_card
        assert "GOOD" in score_card.upper()
        checks = app.query_one("#checks_table")
        assert checks.row_count == 4


async def test_tui_updates_score_history_across_rounds():
    app = _make_app([_healthy_round(88.0), _healthy_round(72.0)])
    async with app.run_test(size=(120, 40)) as pilot:
        assert await _wait_for_rounds(pilot, app, 1)
        app.request_round()  # the interval is an hour: trigger round 2 explicitly
        assert await _wait_for_rounds(pilot, app, 2)
        assert app._round_count == 2
        assert app._score_history[-1] == 72.0
        assert len(app._score_history) == 2


def _log_text(app: NetScopeTUI, selector: str) -> str:
    """The full written text of a RichLog panel (render() returns the
    panel object, not the lines)."""
    from textual.widgets import RichLog

    log = app.query_one(selector, RichLog)
    return "\n".join(strip.text for strip in log.lines)


async def test_tui_shows_diagnosis_for_a_failing_round():
    app = _make_app([_failing_round()])
    async with app.run_test(size=(120, 40)) as pilot:
        assert await _wait_for_rounds(pilot, app, 1)
        diagnosis_text = _log_text(app, "#diagnosis_card")
        assert "Destination-specific issue" in diagnosis_text
        assert "destination_latency" in diagnosis_text


async def test_tui_survives_a_crashing_round_fn():
    def exploding_round_fn(container, config, gateway):
        raise RuntimeError("boom")

    app = NetScopeTUI(container=_fake_container(), config=NetScopeConfig(), interval=3600.0, round_fn=exploding_round_fn)
    async with app.run_test(size=(120, 40)) as pilot:
        await _wait_for_rounds(pilot, app, 0)
        log_text = _log_text(app, "#log")
        assert "boom" in log_text or "round failed" in log_text
        assert app._round_count == 0  # no fabricated round


def test_resolve_gateway_none_sentinel_disables_detection():
    """'none' must short-circuit even when config/detector would answer."""
    config = NetScopeConfig(gateway="10.9.9.9")
    assert resolve_gateway("none", config) is None
    assert resolve_gateway("192.168.0.254", config) == "192.168.0.254"
    assert resolve_gateway(None, config) == "10.9.9.9"


# ---------------------------------------------------------------------------
# v0.6: the six screens
# ---------------------------------------------------------------------------


async def _wait_active(pilot, app: NetScopeTUI, screen_type: type) -> None:
    """Wait until `screen_type` is the active screen (screen pushes
    resolve across message-loop cycles)."""
    waited = 0.0
    while not isinstance(app.screen, screen_type) and waited < 5.0:
        await pilot.pause(0.05)
        waited += 0.05
    await pilot.pause()
    assert isinstance(app.screen, screen_type), f"expected {screen_type.__name__}, got {type(app.screen).__name__}"


async def _wait_for(predicate, pilot, timeout: float = 5.0) -> None:
    """Pump the message loop until `predicate()` holds (screen workers
    post their results across cycles; never sleep for real)."""
    waited = 0.0
    while not predicate() and waited < timeout:
        await pilot.pause(0.05)
        waited += 0.05
    await pilot.pause()
    assert predicate(), "condition never became true"


async def test_screen_keys_visit_all_six_screens():
    app = _make_app([_healthy_round()])
    async with app.run_test(size=(120, 40)) as pilot:
        assert await _wait_for_rounds(pilot, app, 1)
        for key, screen_type in [
            ("n", NetworkScreen),
            ("p", RouteScreen),
            ("e", DiagnosticsScreen),
            ("h", HistoryScreen),
            ("s", ServicesScreen),
            ("d", DashboardScreen),
        ]:
            await pilot.press(key)
            await _wait_active(pilot, app, screen_type)


async def test_network_screen_lists_interfaces_and_gateway():
    snapshot = NetworkSnapshot(
        timestamp=utcnow(),
        interfaces=[
            NetworkInterface(name="lo", is_up=True, addresses=["127.0.0.1"], is_loopback=True),
            NetworkInterface(name="eth0", is_up=True, addresses=["192.168.1.10", "fd00::5"]),
        ],
    )
    app = NetScopeTUI(
        container=_fake_container(discovery=_FakeDiscovery(snapshot)),
        config=NetScopeConfig(),
        interval=3600.0,
        round_fn=_fake_round_fn([_healthy_round()]),
    )
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.press("n")
        await _wait_active(pilot, app, NetworkScreen)
        screen = app.screen
        table = screen.query_one("#ifaces_table")
        await _wait_for(lambda: table.row_count == 2, pilot)
        card = str(screen.query_one("#context_card").render())
        assert "gateway:" in card
        assert "eth0" in card


def _route_app(hops: list[RouteHop] | None, error: str | None, *, route_repository=None) -> NetScopeTUI:
    probes = {p: _FakeProbe(p) for p in (ProbeType.ICMP, ProbeType.DNS, ProbeType.HTTP, ProbeType.TCP, ProbeType.TLS)}
    probes[ProbeType.TRACEROUTE] = _ScriptedTraceroute(hops=hops, error=error)
    container = Container(probe_registry=ProbeRegistry(probes=probes))
    if route_repository is not None:
        container.route_repository = route_repository
    return NetScopeTUI(
        container=container,
        config=NetScopeConfig(),
        interval=3600.0,
        round_fn=_fake_round_fn([_healthy_round()]),
    )


async def test_route_screen_traces_and_renders_hops():
    hops = [
        RouteHop(ttl=1, address="192.168.1.1", hostname="fritz.box", avg_rtt_ms=2.1, packet_loss_pct=0.0),
        RouteHop(ttl=2, address="81.19.104.1", hostname=None, avg_rtt_ms=9.8, packet_loss_pct=0.0, asn="AS6830"),
    ]
    app = _route_app(hops=hops, error=None)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.press("p")
        await _wait_active(pilot, app, RouteScreen)
        screen = app.screen
        await _wait_for(lambda: screen.query_one("#hops_table").row_count == 2, pilot)
        status = str(screen.query_one("#route_status").render())
        assert "1.1.1.1" in status  # the default target (config.public_dns_target)
        # v0.8 route memory: this test's container wires no RouteRepository,
        # so the honest verdict for a single in-memory snapshot is a first
        # observation -- "stable" would claim a certainty the evidence
        # does not support.
        assert "first observation" in status


async def test_route_screen_reports_stability_across_a_stored_history():
    """With route memory wired, the status tail carries the cross-run
    verdict -- compact density, run count included."""
    from datetime import UTC, datetime

    class _RememberingRepo:
        def save(self, snapshot: RouteSnapshot) -> None: ...

        def load_recent(self, target: str, limit: int = 20) -> list[RouteSnapshot]:
            return [
                RouteSnapshot(
                    target=target,
                    timestamp=datetime(2026, 11, 10, 8, 0, tzinfo=UTC),
                    hops=[
                        RouteHop(ttl=1, address="192.168.1.1", hostname="fritz.box", avg_rtt_ms=2.1, packet_loss_pct=0.0),
                        RouteHop(ttl=2, address="81.19.104.1", hostname=None, avg_rtt_ms=9.8, packet_loss_pct=0.0),
                    ],
                )
            ]

    hops = [
        RouteHop(ttl=1, address="192.168.1.1", hostname="fritz.box", avg_rtt_ms=2.1, packet_loss_pct=0.0),
        RouteHop(ttl=2, address="81.19.104.1", hostname=None, avg_rtt_ms=9.8, packet_loss_pct=0.0),
    ]
    app = _route_app(hops=hops, error=None, route_repository=_RememberingRepo())
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.press("p")
        await _wait_active(pilot, app, RouteScreen)
        screen = app.screen
        await _wait_for(lambda: screen.query_one("#hops_table").row_count == 2, pilot)
        status = str(screen.query_one("#route_status").render())
        assert "stable across 2 runs" in status


async def test_route_screen_reports_a_failed_traceroute_honestly():
    app = _route_app(hops=None, error="probe timed out")
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.press("p")
        await _wait_active(pilot, app, RouteScreen)
        screen = app.screen
        await _wait_for(lambda: "failed" in str(screen.query_one("#route_status").render()), pilot)
        assert screen.query_one("#hops_table").row_count == 0  # never an empty fabricated route


async def test_diagnostics_screen_replays_the_latest_round_in_full():
    app = _make_app([_failing_round()])
    async with app.run_test(size=(130, 40)) as pilot:
        assert await _wait_for_rounds(pilot, app, 1)
        await pilot.press("e")
        await _wait_active(pilot, app, DiagnosticsScreen)
        screen = app.screen
        headline = str(screen.query_one("#diag_headline").render())
        assert "20" in headline and "POOR" in headline
        assert screen.query_one("#evidence_table").row_count >= 1
        from textual.widgets import RichLog

        explanation = "\n".join(strip.text for strip in screen.query_one("#explanation_log", RichLog).lines)
        assert "Likely cause" in explanation


async def test_history_screen_without_a_log_says_so():
    app = _make_app([_healthy_round()])
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.press("h")
        await _wait_active(pilot, app, HistoryScreen)
        screen = app.screen
        await _wait_for(lambda: "no rounds recorded yet" in str(screen.query_one("#history_status").render()), pilot)


async def test_history_screen_lists_rounds_and_shows_detail():
    now = utcnow()
    rows: list[RawMeasurement] = []
    for offset in range(2):
        start = now - timedelta(minutes=6 - offset * 3)
        rows.append(RawMeasurement(probe_type=ProbeType.ICMP, target="1.1.1.1", timestamp=start, success=True, latency_ms=9.0))
        rows.append(
            RawMeasurement(
                probe_type=ProbeType.DNS,
                target="example.com",
                timestamp=start + timedelta(seconds=1),
                success=True,
                latency_ms=12.0,
            )
        )
    app = NetScopeTUI(
        container=_fake_container(repository=_FakeRepo(rows)),
        config=NetScopeConfig(),
        interval=3600.0,
        round_fn=_fake_round_fn([_healthy_round()]),
    )
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.press("h")
        await _wait_active(pilot, app, HistoryScreen)
        screen = app.screen
        table = screen.query_one("#rounds_table")
        await _wait_for(lambda: table.row_count == 2, pilot)
        table.focus()
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause(0.2)
        from textual.widgets import RichLog

        detail = "\n".join(strip.text for strip in screen.query_one("#round_detail", RichLog).lines)
        assert "1.1.1.1" in detail


async def test_services_screen_builds_the_status_board_from_the_log():
    now = utcnow()
    rows = [
        RawMeasurement(probe_type=ProbeType.ICMP, target="192.168.1.1", timestamp=now - timedelta(minutes=2), success=True, latency_ms=2.1),
        RawMeasurement(probe_type=ProbeType.DNS, target="example.com", timestamp=now - timedelta(minutes=1), success=False, error="timeout"),
        RawMeasurement(
            probe_type=ProbeType.HTTP, target="https://www.cloudflare.com/", timestamp=now - timedelta(minutes=1), success=True, latency_ms=30.5
        ),
        # A bandwidth row is throughput evidence, never a service-check cell.
        RawMeasurement(probe_type=ProbeType.BANDWIDTH, target="https://speed.cloudflare.com/", timestamp=now - timedelta(minutes=3), success=True),
    ]
    app = NetScopeTUI(
        container=_fake_container(repository=_FakeRepo(rows)),
        config=NetScopeConfig(),
        interval=3600.0,
        round_fn=_fake_round_fn([_healthy_round()]),
    )
    async with app.run_test(size=(130, 40)) as pilot:
        await pilot.press("s")
        await _wait_active(pilot, app, ServicesScreen)
        screen = app.screen
        table = screen.query_one("#services_table")
        await _wait_for(lambda: table.row_count == 4, pilot)  # 4 targets, incl. the bandwidth-only one
        rows_by_target = {str(table.get_row_at(i)[0]): table.get_row_at(i) for i in range(table.row_count)}
        assert "✓" in str(rows_by_target["https://www.cloudflare.com/"][5])  # HTTP cell healthy
        assert "✗" in str(rows_by_target["example.com"][2])  # DNS cell failed
        bandwidth_cells = rows_by_target["https://speed.cloudflare.com/"]
        assert all(str(cell) == "[dim]—[/]" for cell in bandwidth_cells[1:6])  # no fabricated check cells


async def test_services_screen_checks_a_host_on_demand_and_persists():
    repo = _FakeRepo()
    app = NetScopeTUI(
        container=_fake_container(repository=repo),
        config=NetScopeConfig(),
        interval=3600.0,
        round_fn=_fake_round_fn([_healthy_round()]),
    )
    async with app.run_test(size=(130, 40)) as pilot:
        await pilot.press("s")
        await _wait_active(pilot, app, ServicesScreen)
        screen = app.screen
        box = screen.query_one("#service_input")
        box.focus()
        await pilot.pause()
        for char in "example.com":
            await pilot.press(char)
        await pilot.press("enter")
        await _wait_for(lambda: len(repo.rows) == 5, pilot)  # the five checks, persisted like the CLI
        from textual.widgets import RichLog

        log_text = "\n".join(strip.text for strip in screen.query_one("#check_log", RichLog).lines)
        assert _contains_word(log_text, "example.com") and "score" in log_text
        table = screen.query_one("#services_table")
        await _wait_for(lambda: table.row_count == 1, pilot)  # the board grew to include the new target


# ---------------------------------------------------------------------------
# v0.7 -- saved services on the board (TASK-032's storage half)
# ---------------------------------------------------------------------------


async def test_services_screen_pins_a_saved_service_before_its_first_check(tmp_path):
    """The whole point of the curated list: a saved entry is on the
    board immediately -- dashes for never-measured cells, 'never' for
    last seen -- even with an empty log."""
    service_repo = close_after_test(ServiceRepository.open(tmp_path / "services.db"))
    service_repo.save(Service(name="My VPN", host="vpn.example.net", enabled_checks={ProbeType.ICMP}))
    app = NetScopeTUI(
        container=_fake_container(service_repository=service_repo),
        config=NetScopeConfig(),
        interval=3600.0,
        round_fn=_fake_round_fn([_healthy_round()]),
    )
    async with app.run_test(size=(130, 40)) as pilot:
        await pilot.press("s")
        await _wait_active(pilot, app, ServicesScreen)
        screen = app.screen
        table = screen.query_one("#services_table")
        await _wait_for(lambda: table.row_count == 1, pilot)
        row = table.get_row_at(0)
        assert "My VPN" in str(row[0]) and _contains_word(str(row[0]), "vpn.example.net")
        # DataTable cells keep the raw markup string (same convention
        # the v0.6 board tests assert against).
        assert all(str(cell) == "[dim]—[/]" for cell in row[1:6])  # absent evidence shown as absent
        assert str(row[6]) == "[dim]never[/]"


async def test_services_screen_joins_saved_and_logged_targets_without_duplicating(tmp_path):
    """A host that is both saved and logged shows exactly once -- the
    pinned row, with the host's real evidence -- never twice."""
    service_repo = close_after_test(ServiceRepository.open(tmp_path / "services.db"))
    service_repo.save(Service(name="My VPN", host="vpn.example.net", enabled_checks={ProbeType.ICMP}))
    now = utcnow()
    rows = [
        RawMeasurement(probe_type=ProbeType.ICMP, target="vpn.example.net", timestamp=now, success=True, latency_ms=3.0),
        RawMeasurement(probe_type=ProbeType.ICMP, target="other.example.net", timestamp=now, success=True, latency_ms=4.0),
    ]
    app = NetScopeTUI(
        container=_fake_container(repository=_FakeRepo(rows), service_repository=service_repo),
        config=NetScopeConfig(),
        interval=3600.0,
        round_fn=_fake_round_fn([_healthy_round()]),
    )
    async with app.run_test(size=(130, 40)) as pilot:
        await pilot.press("s")
        await _wait_active(pilot, app, ServicesScreen)
        screen = app.screen
        table = screen.query_one("#services_table")
        await _wait_for(lambda: table.row_count == 2, pilot)
        first = str(table.get_row_at(0)[0])
        assert "My VPN" in first  # saved services render first
        targets = [str(table.get_row_at(i)[0]) for i in range(table.row_count)]
        assert sum(_contains_word(target, "vpn.example.net") for target in targets) == 1
        assert "✓" in str(table.get_row_at(0)[1])  # the pinned row carries the host's evidence


async def test_services_screen_saves_a_service_from_the_input(tmp_path):
    """'name host' in the input saves through the same use case as
    `netscope service add` (all five checks) and pins the row."""
    service_repo = close_after_test(ServiceRepository.open(tmp_path / "services.db"))
    app = NetScopeTUI(
        container=_fake_container(service_repository=service_repo),
        config=NetScopeConfig(),
        interval=3600.0,
        round_fn=_fake_round_fn([_healthy_round()]),
    )
    async with app.run_test(size=(130, 40)) as pilot:
        await pilot.press("s")
        await _wait_active(pilot, app, ServicesScreen)
        screen = app.screen
        box = screen.query_one("#service_input")
        box.focus()
        await pilot.pause()
        box.value = "My VPN vpn.example.net"
        await pilot.press("enter")
        await _wait_for(lambda: len(service_repo.load_all()) == 1, pilot)
        saved = service_repo.load_all()[0]
        assert saved.name == "My VPN" and saved.host == "vpn.example.net"
        assert saved.enabled_checks == SERVICE_CHECK_TYPES  # all five, as the placeholder promises

        table = screen.query_one("#services_table")
        await _wait_for(lambda: table.row_count == 1, pilot)
        assert "My VPN" in str(table.get_row_at(0)[0])


async def test_services_screen_saves_a_multi_word_name_last_word_is_host(tmp_path):
    """Hosts never contain spaces, so the board's grammar is: the last
    word is the host, everything before it is the curated name -- 'My
    VPN vpn.example.net' saves as name 'My VPN'."""
    service_repo = close_after_test(ServiceRepository.open(tmp_path / "services.db"))
    app = NetScopeTUI(
        container=_fake_container(service_repository=service_repo),
        config=NetScopeConfig(),
        interval=3600.0,
        round_fn=_fake_round_fn([_healthy_round()]),
    )
    async with app.run_test(size=(130, 40)) as pilot:
        await pilot.press("s")
        await _wait_active(pilot, app, ServicesScreen)
        screen = app.screen
        box = screen.query_one("#service_input")
        box.focus()
        await pilot.pause()
        box.value = "Home Router 192.168.1.1"
        await pilot.press("enter")
        await _wait_for(lambda: len(service_repo.load_all()) == 1, pilot)
        saved = service_repo.load_all()[0]
        assert saved.name == "Home Router"
        assert saved.host == "192.168.1.1"


async def test_services_screen_save_failure_is_honest_when_no_repository_is_wired():
    """Saving without a ServiceRepository fails loudly on the board --
    never a silent drop (the use case's own RuntimeError, relayed)."""
    app = NetScopeTUI(
        container=_fake_container(),
        config=NetScopeConfig(),
        interval=3600.0,
        round_fn=_fake_round_fn([_healthy_round()]),
    )
    async with app.run_test(size=(130, 40)) as pilot:
        await pilot.press("s")
        await _wait_active(pilot, app, ServicesScreen)
        screen = app.screen
        box = screen.query_one("#service_input")
        box.focus()
        await pilot.pause()
        box.value = "My VPN vpn.example.net"
        await pilot.press("enter")
        await pilot.pause(0.3)
        from textual.widgets import RichLog

        log_text = "\n".join(strip.text for strip in screen.query_one("#check_log", RichLog).lines)
        assert "ServiceRepository" in log_text


async def test_tui_checks_table_shows_jitter_per_measurement():
    """v0.13: the dashboard's checks table carries the third vital sign
    alongside latency and loss -- a real reading where the probe reports
    one, an honest dash where it never will."""
    measurements = [
        _ok_measurement(ProbeType.ICMP, "192.168.1.1", 2.0, jitter_ms=2.4),
        _ok_measurement(ProbeType.HTTP, "https://www.cloudflare.com/", 30.0),
    ]
    app = _make_app([(measurements, _experience(), None)])
    async with app.run_test(size=(120, 40)) as pilot:
        assert await _wait_for_rounds(pilot, app, 1)
        checks = app.query_one("#checks_table")
        labels = [str(c.label) for c in checks.columns.values()]
        assert labels == ["Check", "Target", "Where", "Status", "Latency", "Loss", "Jitter", "Detail"]
        gateway_row = checks.get_row_at(0)
        assert gateway_row[6] == "2.4 ms"
        http_row = checks.get_row_at(1)
        assert http_row[6] == "—"


async def test_shell_lazy_container_build_honors_the_loaded_config(monkeypatch):
    """v0.16: the shell's lazy build is not a config-free default
    container -- build_container receives the shell's own config, so
    the TUI's geo/ASN wiring reads the same config.toml every CLI
    command reads. Before this release `netscope tui` ignored
    config.toml for wiring entirely: the geo database path, the user's
    home, the ASN source were all default-constructed guesses."""
    cfg = NetScopeConfig(home_ip="5.202.100.1")
    calls: list[dict] = []

    def _recorder(**kwargs):
        calls.append(kwargs)
        return _fake_container()

    monkeypatch.setattr("netscope.ui.tui.app.build_container", _recorder)
    app = NetScopeTUI(config=cfg)
    container = app.container
    assert calls == [{"config": cfg}]
    assert app.container is container  # cached -- built exactly once


def test_tui_command_passes_the_loaded_config(monkeypatch):
    """`netscope tui` boots the shell with the loaded config, the same
    load every other command performs -- the shell's enrichment wiring
    is never a second, config-free guess."""
    cfg = NetScopeConfig(public_dns_target="9.9.9.9")
    handed: dict = {}

    class _FakeTUI:
        def __init__(self, **kwargs):
            handed.update(kwargs)

        def run(self):
            handed["ran"] = True

        def close_container(self):
            handed["closed"] = True  # v0.24.1: the command closes what the shell opened

    monkeypatch.setattr("netscope.ui.cli.load_config", lambda: cfg)
    monkeypatch.setattr("netscope.ui.tui.app.NetScopeTUI", _FakeTUI)
    assert run_tui_command() == 0
    assert handed == {"config": cfg, "ran": True, "closed": True}


async def test_tui_checks_table_shows_where_the_target_lives():
    """v0.16: the dashboard's checks table carries the Where column --
    the same place/distance/ownership facts the evidence reports cite,
    read from the measurement's canonical `extra` block, with an
    honest dash for rows the enrichment never reached (the private
    gateway gets no geo record, and none is invented)."""
    measurements = [
        _ok_measurement(ProbeType.ICMP, "192.168.1.1", 2.0),
        _ok_measurement(
            ProbeType.HTTP,
            "https://www.cloudflare.com/",
            30.0,
            extra={
                "status_code": 200,
                "geo": {
                    "ip": "104.16.132.229",
                    "country": "United States",
                    "country_code": "US",
                    "city": "San Francisco",
                    "distance_km": 9821.4,
                    "db": "GeoLite2-City",
                    "db_age_days": 9,
                    "stale_db": False,
                },
                "asn": {
                    "ip": "104.16.132.229",
                    "asn": 13335,
                    "organization": "Cloudflare, Inc.",
                    "db": "GeoLite2-ASN",
                    "db_age_days": 9,
                    "stale_db": False,
                },
            },
        ),
    ]
    app = _make_app([(measurements, _experience(), None)])
    async with app.run_test(size=(140, 40)) as pilot:
        assert await _wait_for_rounds(pilot, app, 1)
        checks = app.query_one("#checks_table")
        gateway_row = checks.get_row_at(0)
        assert str(gateway_row[2]) == "—"  # a private address is nowhere: the dash is the honest cell
        cloudflare_row = checks.get_row_at(1)
        where = str(cloudflare_row[2])
        assert "San Francisco, United States" in where
        assert "9,821 km" in where
        assert "AS13335" in where
        # the organization deliberately stays off the compact cell --
        # the reports and --json carry the name; the table keeps the
        # number that fits a glance
        assert "Cloudflare" not in where


async def test_route_screen_names_the_network_and_the_country():
    """v0.16: the route screen's hops table carries the SAME ownership
    wording the CLI's shared route table renders -- organization after
    the AS number when the source can name one, bare number when it
    cannot, and the hop's country -- so a hop no longer loses its
    ownership and its place by moving from the CLI to the TUI."""
    hops = [
        RouteHop(ttl=1, address="192.168.1.1", hostname="fritz.box", avg_rtt_ms=2.1, packet_loss_pct=0.0),
        RouteHop(
            ttl=2,
            address="81.19.104.1",
            hostname=None,
            avg_rtt_ms=9.8,
            packet_loss_pct=0.0,
            asn="AS6830",
            organization="Turkcell Superonline",
            country="Türkiye",
        ),
        RouteHop(ttl=3, address="104.16.1.1", hostname=None, avg_rtt_ms=None, packet_loss_pct=100.0, asn="AS13335"),
    ]
    app = _route_app(hops=hops, error=None)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.press("p")
        await _wait_active(pilot, app, RouteScreen)
        screen = app.screen
        await _wait_for(lambda: screen.query_one("#hops_table").row_count == 3, pilot)
        table = screen.query_one("#hops_table")
        labels = [str(c.label) for c in table.columns.values()]
        assert labels == ["TTL", "Host", "Address", "Network", "Country", "Loss", "Avg RTT"]
        gateway_row = table.get_row_at(0)
        assert "—" in str(gateway_row[3])  # a private hop is owned by nobody in the database
        assert str(gateway_row[4]) == "—"
        named_row = table.get_row_at(1)
        assert "AS6830" in str(named_row[3]) and "Turkcell Superonline" in str(named_row[3])
        assert str(named_row[4]) == "Türkiye"
        bare_row = table.get_row_at(2)
        bare_network = str(bare_row[3])
        assert "AS13335" in bare_network
        assert "—" not in bare_network  # a number-only source answers bare, never a dash or a placeholder name


class _FakeGeoLookup:
    """GeoLookup double: answers one canned GeoInfo for any IP."""

    def __init__(self, info: GeoInfo):
        self.info = info

    def lookup(self, ip: str) -> GeoInfo | None:
        return self.info


class _FakeAsnLookup:
    """AsnLookup double: answers one canned AsnInfo for any IP."""

    def __init__(self, info: AsnInfo):
        self.info = info

    def lookup(self, ip: str) -> AsnInfo | None:
        return self.info


def _net_app(container: Container, config: NetScopeConfig | None = None) -> NetScopeTUI:
    return NetScopeTUI(
        container=container,
        config=config if config is not None else NetScopeConfig(),
        interval=3600.0,
        round_fn=_fake_round_fn([_healthy_round()]),
    )


async def test_network_screen_answers_where_am_i_and_whose_road():
    """v0.16: the network screen's "your line" block answers the
    question the CLI answered since v0.12/v0.14 and the TUI never did
    -- the user's own IP looked up in the same databases, rendered
    with the same shared summaries, database-age disclosures included."""
    snapshot = NetworkSnapshot(
        timestamp=utcnow(),
        interfaces=[NetworkInterface(name="eth0", is_up=True, addresses=["192.168.1.10"])],
    )
    container = _fake_container(discovery=_FakeDiscovery(snapshot))
    container.geo_lookup = _FakeGeoLookup(
        GeoInfo(
            ip_address="5.202.100.1",
            place=Place(country="Iran", city="Tehran", latitude=35.7, longitude=51.4),
            db_type="GeoLite2-City",
            db_age_days=9,
        )
    )
    container.asn_lookup = _FakeAsnLookup(AsnInfo(ip_address="5.202.100.1", asn=58224, organization="TIC", db_type="GeoLite2-ASN", db_age_days=9))
    app = _net_app(container, NetScopeConfig(home_ip="5.202.100.1"))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.press("n")
        await _wait_active(pilot, app, NetworkScreen)
        screen = app.screen
        await _wait_for(lambda: "Your line" in str(screen.query_one("#context_card").render()), pilot)
        text = str(screen.query_one("#context_card").render())
        assert "5.202.100.1" in text
        assert "Tehran, Iran" in text
        assert "AS58224" in text
        assert "TIC" in text
        assert "db 9d old" in text  # the EULA's aging notice travels with the fact
        assert "gateway:" in text  # the discovery context block is still there


async def test_network_screen_says_home_unknown_when_not_configured():
    """No home configured -> one honest dim line and the fix, never a
    guessed place."""
    snapshot = NetworkSnapshot(
        timestamp=utcnow(),
        interfaces=[NetworkInterface(name="eth0", is_up=True, addresses=["192.168.1.10"])],
    )
    app = _net_app(_fake_container(discovery=_FakeDiscovery(snapshot)))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.press("n")
        await _wait_active(pilot, app, NetworkScreen)
        screen = app.screen
        await _wait_for(lambda: "home unknown" in str(screen.query_one("#context_card").render()), pilot)
        text = str(screen.query_one("#context_card").render())
        assert "set home_ip" in text
        assert "Tehran" not in text  # nothing was fabricated


async def test_network_screen_degrades_honestly_without_the_databases():
    """A home_ip with no databases wired names each absence per source
    -- the geo line and the ASN line fail independently, like every
    other enrichment surface."""
    snapshot = NetworkSnapshot(
        timestamp=utcnow(),
        interfaces=[NetworkInterface(name="eth0", is_up=True, addresses=["192.168.1.10"])],
    )
    app = _net_app(_fake_container(discovery=_FakeDiscovery(snapshot)), NetScopeConfig(home_ip="5.202.100.1"))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.press("n")
        await _wait_active(pilot, app, NetworkScreen)
        screen = app.screen
        await _wait_for(lambda: "no GeoLite2-City database wired" in str(screen.query_one("#context_card").render()), pilot)
        text = str(screen.query_one("#context_card").render())
        assert "5.202.100.1" in text
        assert "no ASN source wired" in text


# ---------------------------------------------------------------------------
# v0.24: user and network text is shown verbatim, never parsed as markup,
# and a check that cannot run is reported instead of exiting the shell
# ---------------------------------------------------------------------------


async def test_services_board_shows_a_markup_like_name_verbatim(tmp_path):
    from rich.text import Text

    service_repo = close_after_test(ServiceRepository.open(tmp_path / "services.db"))
    service_repo.save(Service(name="x[/]", host="vpn.example.net", enabled_checks={ProbeType.ICMP}))
    app = NetScopeTUI(
        container=_fake_container(service_repository=service_repo),
        config=NetScopeConfig(),
        interval=3600.0,
        round_fn=_fake_round_fn([_healthy_round()]),
    )
    async with app.run_test(size=(130, 40)) as pilot:
        await pilot.press("s")
        await _wait_active(pilot, app, ServicesScreen)
        table = app.screen.query_one("#services_table")
        await _wait_for(lambda: table.row_count == 1, pilot)
        cell = table.get_row_at(0)[0]
        assert "x[/]" in Text.from_markup(str(cell)).plain


async def test_dashboard_renders_markup_like_targets_and_errors_verbatim():
    from rich.text import Text

    measurements = [
        RawMeasurement(probe_type=ProbeType.HTTP, target="weird[/]host", success=False, error="refused [/red] by [b]peer[/b]"),
    ]
    app = NetScopeTUI(
        container=_fake_container(),
        config=NetScopeConfig(),
        interval=3600.0,
        round_fn=_fake_round_fn([(measurements, _experience(10.0, ExperienceLevel.POOR), None)]),
    )
    async with app.run_test(size=(130, 40)) as pilot:
        table = app.screen.query_one("#checks_table")
        await _wait_for(lambda: table.row_count == 1, pilot)
        row = table.get_row_at(0)
        assert isinstance(row[1], Text) and row[1].plain == "weird[/]host"
        assert isinstance(row[7], Text) and "[/red]" in row[7].plain


class _ExplodingProbe:
    """A probe whose adapter itself blows up -- not a failed measurement,
    an exception (the kind a DNS-library bug or a broken socket stack
    raises)."""

    def __init__(self, probe_type: ProbeType):
        self.probe_type = probe_type

    def run(self, target: str, **options) -> RawMeasurement:
        raise RuntimeError("probe adapter exploded")


async def test_services_screen_reports_a_check_that_cannot_run_and_keeps_going():
    probes = {p: _ExplodingProbe(p) for p in (ProbeType.ICMP, ProbeType.DNS, ProbeType.HTTP, ProbeType.TCP, ProbeType.TLS, ProbeType.TRACEROUTE)}
    app = NetScopeTUI(
        container=Container(probe_registry=ProbeRegistry(probes=probes)),
        config=NetScopeConfig(),
        interval=3600.0,
        round_fn=_fake_round_fn([_healthy_round()]),
    )
    async with app.run_test(size=(130, 40)) as pilot:
        await pilot.press("s")
        await _wait_active(pilot, app, ServicesScreen)
        screen = app.screen
        target_input = screen.query_one("#service_input")
        target_input.focus()
        target_input.value = "example.com"
        await pilot.press("enter")
        log = screen.query_one("#check_log")

        def logged() -> str:
            return "\n".join(strip.text for strip in log.lines)

        await _wait_for(lambda: "could not check example.com" in logged(), pilot)
        assert "probe adapter exploded" in logged()
        assert app.is_running  # the shell survived the failed worker


async def test_services_board_folds_one_hosts_five_checks_into_one_row():
    """Each probe records its own target shape -- ICMP/DNS the host,
    TCP/TLS `host:port`, HTTP a URL. One checked host must still be ONE
    board row with all five cells, not three half-empty ones (v0.24)."""
    now = utcnow()
    rows = [
        RawMeasurement(probe_type=ProbeType.ICMP, target="example.com", timestamp=now, success=True, latency_ms=10.0),
        RawMeasurement(probe_type=ProbeType.DNS, target="example.com", timestamp=now, success=True, latency_ms=5.0),
        RawMeasurement(probe_type=ProbeType.TCP, target="example.com:443", timestamp=now, success=True, latency_ms=11.0),
        RawMeasurement(probe_type=ProbeType.TLS, target="example.com:443", timestamp=now, success=False, error="certificate verify failed"),
        RawMeasurement(probe_type=ProbeType.HTTP, target="https://example.com", timestamp=now, success=True, latency_ms=40.0),
        # a diagnose round's CDN URL is not one of example.com's checks: it keeps its own row
        RawMeasurement(probe_type=ProbeType.HTTP, target="https://www.cloudflare.com/", timestamp=now, success=True, latency_ms=30.0),
    ]
    app = NetScopeTUI(
        container=_fake_container(repository=_FakeRepo(rows)),
        config=NetScopeConfig(),
        interval=3600.0,
        round_fn=_fake_round_fn([_healthy_round()]),
    )
    async with app.run_test(size=(130, 40)) as pilot:
        await pilot.press("s")
        await _wait_active(pilot, app, ServicesScreen)
        table = app.screen.query_one("#services_table")
        await _wait_for(lambda: table.row_count == 2, pilot)
        rows_by_target = {str(table.get_row_at(i)[0]): table.get_row_at(i) for i in range(table.row_count)}
        assert set(rows_by_target) == {"example.com", "https://www.cloudflare.com/"}
        icmp, dns, tcp, tls, http = (str(cell) for cell in rows_by_target["example.com"][1:6])
        assert "✓" in icmp and "✓" in dns and "✓" in tcp and "✓" in http
        assert "✗" in tls  # the failed TLS check lands in its own column of the same row


async def test_the_dashboards_default_round_records_what_it_measured(monkeypatch):
    """v0.24: without an injected round_fn the shell runs
    run_and_record_round -- dashboard rounds land in the log that
    history/report/drift read, not only in the learned baseline."""
    import netscope.ui.tui.app as app_module

    calls: list[tuple] = []

    def spy_round(container, config, gateway):
        calls.append((container, config, gateway))
        return _healthy_round()

    monkeypatch.setattr(app_module, "run_and_record_round", spy_round)
    app = NetScopeTUI(container=_fake_container(), config=NetScopeConfig(), interval=3600.0)
    async with app.run_test(size=(130, 40)) as pilot:
        assert await _wait_for_rounds(pilot, app, 1)
    assert len(calls) >= 1


# ---------------------------------------------------------------------------
# v0.24.1: the shell builds its container once, and closes it on exit
# ---------------------------------------------------------------------------


class _ClosingContainer(Container):
    """A real Container that remembers whether close() ran."""

    closed: bool = False

    def close(self) -> None:
        self.closed = True
        super().close()


def test_the_lazy_container_is_built_once_under_concurrent_access(monkeypatch):
    """The first round's worker and the dashboard's discovery worker both
    reach for the container at startup; each used to be able to build --
    and open the database for -- a container of its own."""
    import netscope.ui.tui.app as app_module

    builds: list[Container] = []

    def slow_build(**kwargs):
        time.sleep(0.05)  # widen the window the startup workers raced through
        container = Container(probe_registry=ProbeRegistry(probes={}))
        builds.append(container)
        return container

    monkeypatch.setattr(app_module, "build_container", slow_build)
    app = NetScopeTUI(config=NetScopeConfig())
    start_together = threading.Barrier(8)
    seen: list[Container] = []

    def reach_for_the_container() -> None:
        start_together.wait()
        seen.append(app.container)

    workers = [threading.Thread(target=reach_for_the_container) for _ in range(8)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    assert len(builds) == 1
    assert len(seen) == 8 and all(container is builds[0] for container in seen)


def test_close_container_closes_the_container_the_shell_built(monkeypatch):
    import netscope.ui.tui.app as app_module

    built = _ClosingContainer(probe_registry=ProbeRegistry(probes={}))
    monkeypatch.setattr(app_module, "build_container", lambda **kwargs: built)
    app = NetScopeTUI(config=NetScopeConfig())
    assert app.container is built
    app.close_container()
    assert built.closed


def test_close_container_leaves_an_injected_container_to_its_owner():
    injected = _ClosingContainer(probe_registry=ProbeRegistry(probes={}))
    NetScopeTUI(container=injected, config=NetScopeConfig()).close_container()
    assert not injected.closed


def test_close_container_before_any_round_builds_nothing(monkeypatch):
    import netscope.ui.tui.app as app_module

    def unexpected_build(**kwargs):
        raise AssertionError("closing must not open a database")

    monkeypatch.setattr(app_module, "build_container", unexpected_build)
    NetScopeTUI(config=NetScopeConfig()).close_container()


def test_run_tui_command_closes_the_container_after_the_app_exits(monkeypatch):
    import netscope.ui.tui.app as app_module

    built = _ClosingContainer(probe_registry=ProbeRegistry(probes={}))
    monkeypatch.setattr(app_module, "build_container", lambda **kwargs: built)

    def a_session_with_one_round(self) -> None:
        assert self.container is built

    monkeypatch.setattr(NetScopeTUI, "run", a_session_with_one_round)
    assert run_tui_command(NetScopeConfig()) == 0
    assert built.closed


def test_run_tui_command_closes_the_container_when_the_app_crashes(monkeypatch):
    import netscope.ui.tui.app as app_module

    built = _ClosingContainer(probe_registry=ProbeRegistry(probes={}))
    monkeypatch.setattr(app_module, "build_container", lambda **kwargs: built)

    def a_crashing_session(self) -> None:
        assert self.container is built
        raise RuntimeError("terminal went away")

    monkeypatch.setattr(NetScopeTUI, "run", a_crashing_session)
    with pytest.raises(RuntimeError, match="terminal went away"):
        run_tui_command(NetScopeConfig())
    assert built.closed


def test_textual_run_returns_only_after_thread_workers_finish():
    """The contract close_container() relies on: run_tui_command closes the
    connections as soon as App.run() returns, which is safe only because
    Textual waits for thread workers (a round still measuring when the
    user quits) before run() returns. Verified on textual 6.0 and 8.x."""
    from textual import work
    from textual.app import App

    finished: list[bool] = []

    class _QuitsWhileAWorkerRuns(App):
        def on_mount(self) -> None:
            self.slow_round()
            self.set_timer(0.05, self.exit)

        @work(thread=True)
        def slow_round(self) -> None:
            time.sleep(0.3)
            finished.append(True)

    _QuitsWhileAWorkerRuns().run(headless=True)
    assert finished == [True]


async def test_round_requests_do_not_start_or_queue_another_round_while_busy():
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def slow_round(container, config, gateway):
        calls.append(gateway)
        entered.set()
        assert release.wait(timeout=60)
        return _healthy_round()

    app = NetScopeTUI(container=_fake_container(), config=NetScopeConfig(), interval=3600, round_fn=slow_round)
    async with app.run_test() as pilot:
        try:
            assert await asyncio.to_thread(entered.wait, 10)
            # Drive the timer callback and the real dashboard action directly:
            # waiting for Pilot's idle state here would also wait for our worker.
            for _ in range(3):
                app.request_round()
            app.screen.action_round()
        finally:
            release.set()
        await app.workers.wait_for_complete()
        await _wait_for_rounds(pilot, app, 1)
        assert len(calls) == app.round_count == 1
        app.request_round()
        assert await _wait_for_rounds(pilot, app, 2)


async def test_failed_round_can_be_retried_without_recording_a_sample():
    calls = []

    def recovering_round(container, config, gateway):
        calls.append(gateway)
        if len(calls) == 1:
            raise RuntimeError("temporarily unavailable")
        return _healthy_round()

    app = NetScopeTUI(container=_fake_container(), config=NetScopeConfig(), interval=3600, round_fn=recovering_round)
    async with app.run_test() as pilot:
        await _wait_for(lambda: "temporarily unavailable" in _log_text(app, "#log"), pilot)
        assert app.round_count == 0
        await pilot.press("r")
        assert await _wait_for_rounds(pilot, app, 1)
        assert len(calls) == 2
