"""
tests.test_prune

`netscope prune` (v0.24): explicit, opt-in data retention. Raw history
older than the window goes; learned baselines and saved services never
do; a dry run changes nothing; --vacuum hands the space back.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from netscope.adapters.probes.registry import ProbeRegistry
from netscope.app.container import Container
from netscope.app.use_cases import prune_history
from netscope.core.baseline import UserBaseline
from netscope.core.models import ProbeType, RawMeasurement, RouteHop, RouteSnapshot, Service
from netscope.persistence.baseline_repository import BaselineRepository
from netscope.persistence.measurement_repository import MeasurementRepository
from netscope.persistence.route_repository import RouteRepository
from netscope.persistence.service_repository import ServiceRepository
from netscope.ui.cli import build_arg_parser, run_prune_command
from tests.resources import close_after_test

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def _container(tmp_path):
    db = tmp_path / "netscope.db"
    container = Container(
        probe_registry=ProbeRegistry(probes={}),
        measurement_repository=close_after_test(MeasurementRepository.open(db)),
        baseline_repository=close_after_test(BaselineRepository.open(db)),
        service_repository=close_after_test(ServiceRepository.open(db)),
        route_repository=close_after_test(RouteRepository.open(db)),
    )
    for days_ago in (200, 120, 95, 10, 1):
        container.measurement_repository.save(
            RawMeasurement(probe_type=ProbeType.ICMP, target="1.1.1.1", timestamp=NOW - timedelta(days=days_ago), success=True, latency_ms=9.0)
        )
    for days_ago in (100, 5):
        hops = [RouteHop(ttl=1, address="192.0.2.1", hostname=None, avg_rtt_ms=1.0, packet_loss_pct=0.0)]
        container.route_repository.save(RouteSnapshot(target="1.1.1.1", timestamp=NOW - timedelta(days=days_ago), hops=hops))
    learned = UserBaseline()
    learned.observe_latency("1.1.1.1", 9.0)
    container.baseline_repository.merge(learned)
    container.service_repository.save(Service(name="dns", host="1.1.1.1", enabled_checks={ProbeType.ICMP}))
    return container


def test_prune_deletes_only_history_older_than_the_window(tmp_path):
    container = _container(tmp_path)
    result = prune_history(container, older_than_days=90, now=NOW)
    assert (result.measurements, result.route_snapshots, result.dry_run) == (3, 1, False)
    remaining = container.measurement_repository.history("1.1.1.1")
    assert sorted((NOW - m.timestamp).days for m in remaining) == [1, 10]
    assert len(container.route_repository.load_recent("1.1.1.1")) == 1
    hop_rows = container.route_repository._conn.execute("SELECT COUNT(*) FROM route_hops").fetchone()[0]
    assert hop_rows == 1  # the pruned snapshot's hops went with it


def test_prune_never_touches_baselines_or_saved_services(tmp_path):
    container = _container(tmp_path)
    prune_history(container, older_than_days=1, now=NOW)
    assert container.baseline_repository.load().latency["1.1.1.1"].count == 1
    assert [s.name for s in container.service_repository.load_all()] == ["dns"]


def test_a_dry_run_counts_and_changes_nothing(tmp_path):
    container = _container(tmp_path)
    result = prune_history(container, older_than_days=90, dry_run=True, now=NOW)
    assert (result.measurements, result.route_snapshots, result.dry_run) == (3, 1, True)
    assert len(container.measurement_repository.history("1.1.1.1")) == 5


def test_vacuum_reports_the_size_before_and_after(tmp_path):
    container = _container(tmp_path)
    for i in range(3000):  # enough rows that freeing them is visible in pages
        container.measurement_repository.save(
            RawMeasurement(
                probe_type=ProbeType.ICMP, target="bulk", timestamp=NOW - timedelta(days=300, seconds=i), success=True, extra={"pad": "x" * 200}
            )
        )
    result = prune_history(container, older_than_days=30, vacuum=True, now=NOW)
    assert result.bytes_before is not None and result.bytes_after is not None
    assert result.bytes_after < result.bytes_before


def test_a_window_under_one_day_is_refused():
    container = Container(probe_registry=ProbeRegistry(probes={}), measurement_repository=close_after_test(MeasurementRepository.open(":memory:")))
    with pytest.raises(ValueError):
        prune_history(container, older_than_days=0)


def test_without_a_log_there_is_nothing_to_prune(capsys):
    container = Container(probe_registry=ProbeRegistry(probes={}))
    assert run_prune_command(container, older_than_days=30) == 1
    assert "nothing to prune" in capsys.readouterr().out


def test_cli_reports_what_was_deleted(tmp_path, capsys):
    container = _container(tmp_path)
    assert run_prune_command(container, older_than_days=90, now=NOW) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "Deleted 3 measurement(s) and 1 route snapshot(s)" in out
    assert "baselines and saved services are never touched" in out
    assert "--vacuum" in out  # the space-reclaim hint


def test_cli_dry_run_says_so_and_json_is_machine_readable(tmp_path, capsys):
    container = _container(tmp_path)
    assert run_prune_command(container, older_than_days=90, dry_run=True, now=NOW) == 0
    assert "Would delete 3 measurement(s)" in " ".join(capsys.readouterr().out.split())
    assert run_prune_command(container, older_than_days=90, dry_run=True, json_output=True, now=NOW) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["report"] == "prune" and payload["measurements"] == 3 and payload["dry_run"] is True


def test_parser_requires_an_explicit_positive_window(capsys):
    parser = build_arg_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["prune"])  # nothing is ever pruned by default
    with pytest.raises(SystemExit):
        parser.parse_args(["prune", "--older-than", "0"])
    args = parser.parse_args(["prune", "--older-than", "90", "--dry-run", "--vacuum", "--json"])
    assert (args.older_than, args.dry_run, args.vacuum, args.json) == (90, True, True, True)
