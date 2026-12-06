"""
tests.test_concurrency

app/concurrency.py (v0.24): independent probe tasks run side by side
under the production policy and strictly in order under the default one;
results always come back in task order.
"""

from __future__ import annotations

import threading
import time

import pytest

from netscope.adapters.probes.registry import ProbeRegistry
from netscope.app.concurrency import run_independent
from netscope.app.config import NetScopeConfig
from netscope.app.container import PRODUCTION_ROUND_CONCURRENCY, Container
from netscope.app.use_cases import run_measurement_round
from netscope.core.baseline import UserBaseline
from netscope.core.models import ProbeType, RawMeasurement


def test_sequential_policy_runs_in_order_on_the_calling_thread():
    seen: list[tuple[int, str]] = []

    def task(i):
        return lambda: seen.append((i, threading.current_thread().name)) or i

    assert run_independent(1, [task(0), task(1), task(2)]) == [0, 1, 2]
    assert [i for i, _ in seen] == [0, 1, 2]
    assert {name for _, name in seen} == {threading.current_thread().name}


def test_concurrent_policy_takes_about_as_long_as_the_slowest_task():
    def sleeper(seconds, value):
        def run():
            time.sleep(seconds)
            return value

        return run

    started = time.perf_counter()
    results = run_independent(4, [sleeper(0.3, "a"), sleeper(0.3, "b"), sleeper(0.3, "c"), sleeper(0.05, "d")])
    elapsed = time.perf_counter() - started
    assert results == ["a", "b", "c", "d"]  # task order, not completion order
    assert elapsed < 0.8  # sequentially this is 0.95 s


def test_an_exception_in_any_task_propagates():
    def boom():
        raise RuntimeError("probe adapter exploded")

    with pytest.raises(RuntimeError, match="exploded"):
        run_independent(4, [lambda: 1, boom, lambda: 3])


def test_hand_built_containers_stay_sequential_and_production_runs_a_round_at_once():
    assert Container(probe_registry=ProbeRegistry(probes={})).round_concurrency == 1
    assert PRODUCTION_ROUND_CONCURRENCY >= 4  # every probe of a diagnose round starts at once


class _SlowProbe:
    """Answers after a fixed delay with a measurement naming its target --
    so a mix-up between concurrently running calls would be visible."""

    def __init__(self, probe_type: ProbeType, delay: float):
        self.probe_type = probe_type
        self.delay = delay

    def run(self, target: str, **options) -> RawMeasurement:
        time.sleep(self.delay)
        return RawMeasurement(probe_type=self.probe_type, target=target, success=True, latency_ms=10.0, packet_loss_pct=0.0)


def test_a_concurrent_round_maps_every_result_to_its_own_probe():
    probes = {pt: _SlowProbe(pt, 0.25) for pt in (ProbeType.ICMP, ProbeType.DNS, ProbeType.HTTP)}
    container = Container(probe_registry=ProbeRegistry(probes=probes), round_concurrency=PRODUCTION_ROUND_CONCURRENCY)
    config = NetScopeConfig()
    started = time.perf_counter()
    measurements, _experience, _diagnosis = run_measurement_round(container, config, gateway="192.168.1.1", baseline=UserBaseline())
    elapsed = time.perf_counter() - started
    assert [(m.probe_type, m.target) for m in measurements] == [
        (ProbeType.ICMP, "192.168.1.1"),
        (ProbeType.ICMP, config.public_dns_target),
        (ProbeType.DNS, config.dns_lookup_domain),
        (ProbeType.HTTP, config.public_cdn_url),
    ]
    assert elapsed < 0.75  # four 0.25 s probes one after another would take 1.0 s
