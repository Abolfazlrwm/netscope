"""
Tests for netscope.app.container (TASK-035 additions).

Fully offline: configure_logging only touches the stdlib logging
module's in-process configuration, never real I/O. Container
construction tests never call build_container() (which would open a
real database file) -- they construct Container directly, exactly as
tests/test_probe_registry.py and tests/test_use_cases.py already do.
The v0.24.1 lifecycle tests at the end point build_container() at a
tmp_path database explicitly.
"""

from __future__ import annotations

import logging
import sqlite3
import threading

import pytest

from netscope.adapters.probes.registry import ProbeRegistry
from netscope.app.container import _NETSCOPE_PACKAGES, Container, StorageUnavailableError, build_container, configure_logging
from netscope.persistence.baseline_repository import BaselineRepository
from netscope.persistence.measurement_repository import MeasurementRepository
from netscope.persistence.route_repository import RouteRepository
from netscope.persistence.schema import DatabaseOpenError
from netscope.persistence.service_repository import ServiceRepository
from tests.resources import close_after_test

# ---------------------------------------------------------------------------
# measurement_repository defaults to None -- no side effects from bare
# construction
# ---------------------------------------------------------------------------


def test_container_measurement_repository_defaults_to_none():
    container = Container(probe_registry=ProbeRegistry(probes={}))
    assert container.measurement_repository is None


def test_container_without_measurement_repository_does_not_touch_the_filesystem(tmp_path, monkeypatch):
    """Regression guard for the exact risk this task's own container.py
    docstring names: constructing a bare Container must never create
    ~/.netscope or any other file, unlike build_container()."""
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    Container(probe_registry=ProbeRegistry(probes={}))
    assert not (tmp_path / ".netscope").exists()


def test_container_accepts_an_explicit_measurement_repository():
    repo = MeasurementRepository.open(":memory:")
    container = Container(probe_registry=ProbeRegistry(probes={}), measurement_repository=repo)
    assert container.measurement_repository is repo
    repo.close()


# ---------------------------------------------------------------------------
# service_repository (v0.7) -- same None-default / explicit-wiring pattern
# as measurement_repository above
# ---------------------------------------------------------------------------


def test_container_service_repository_defaults_to_none():
    container = Container(probe_registry=ProbeRegistry(probes={}))
    assert container.service_repository is None


def test_container_accepts_an_explicit_service_repository():
    repo = ServiceRepository.open(":memory:")
    container = Container(probe_registry=ProbeRegistry(probes={}), service_repository=repo)
    assert container.service_repository is repo
    repo.close()


# ---------------------------------------------------------------------------
# configure_logging
# ---------------------------------------------------------------------------


def test_configure_logging_defaults_to_warning():
    configure_logging(verbose=False)
    for package in _NETSCOPE_PACKAGES:
        assert logging.getLogger(package).level == logging.WARNING


def test_configure_logging_verbose_raises_to_info():
    configure_logging(verbose=True)
    for package in _NETSCOPE_PACKAGES:
        assert logging.getLogger(package).level == logging.INFO
    configure_logging(verbose=False)  # reset for any other test relying on the default


def test_configure_logging_sets_every_top_level_package_logger():
    """Per architecture-decisions.md's Logging decision: one logger per
    top-level package, not just the root logger."""
    assert set(_NETSCOPE_PACKAGES) == {"netscope.core", "netscope.adapters", "netscope.persistence", "netscope.app", "netscope.ui"}
    configure_logging(verbose=True)
    for package in _NETSCOPE_PACKAGES:
        assert logging.getLogger(package).level == logging.INFO
    configure_logging(verbose=False)


# ---------------------------------------------------------------------------
# v0.24.1: whoever builds a Container closes it -- every connection, once
# ---------------------------------------------------------------------------


def _is_closed(repository) -> bool:
    try:
        repository._conn.execute("SELECT 1")
    except sqlite3.ProgrammingError:
        return True
    return False


def _storage_container(db) -> Container:
    return Container(
        probe_registry=ProbeRegistry(probes={}),
        measurement_repository=MeasurementRepository.open(db),
        baseline_repository=BaselineRepository.open(db),
        service_repository=ServiceRepository.open(db),
        route_repository=RouteRepository.open(db),
    )


def test_close_closes_every_repository_connection(tmp_path):
    container = _storage_container(tmp_path / "netscope.db")
    repositories = [container.measurement_repository, container.baseline_repository, container.service_repository, container.route_repository]
    assert not any(_is_closed(repository) for repository in repositories)
    container.close()
    assert all(_is_closed(repository) for repository in repositories)


def test_close_twice_and_close_without_repositories_are_harmless(tmp_path):
    container = _storage_container(tmp_path / "netscope.db")
    container.close()
    container.close()
    Container(probe_registry=ProbeRegistry(probes={})).close()


def test_the_container_is_a_context_manager_that_closes_on_exit(tmp_path):
    with _storage_container(tmp_path / "netscope.db") as container:
        repository = container.measurement_repository
        assert not _is_closed(repository)
    assert _is_closed(repository)


def test_a_failing_close_still_closes_the_rest_then_reports(tmp_path):
    class _BrokenRepository:
        def close(self) -> None:
            raise RuntimeError("disk vanished")

    container = _storage_container(tmp_path / "netscope.db")
    healthy = container.service_repository
    close_after_test(container.measurement_repository)  # replaced below, still ours to close
    container.measurement_repository = _BrokenRepository()  # type: ignore[assignment]
    with pytest.raises(RuntimeError, match="disk vanished"):
        container.close()
    assert _is_closed(healthy)


def test_a_repository_without_close_is_skipped():
    """The ports do not require close() -- a port-conforming fake must not
    make closing the container fail."""

    class _FakeRepository:
        def latest(self, limit: int = 200) -> list:
            return []

    container = Container(probe_registry=ProbeRegistry(probes={}), measurement_repository=_FakeRepository())  # type: ignore[arg-type]
    container.close()


def test_repository_close_waits_for_an_access_still_running_on_another_thread():
    repository = MeasurementRepository.open(":memory:")
    repository._lock.acquire()  # an access in flight on "another thread"
    closer = threading.Thread(target=repository.close)
    closer.start()
    closer.join(timeout=0.2)
    assert closer.is_alive()  # close() is waiting, not pulling the connection away
    repository._lock.release()
    closer.join(timeout=5)
    assert not closer.is_alive()
    assert _is_closed(repository)


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (DatabaseOpenError("cannot initialize: file is not a database"), StorageUnavailableError),
        (KeyboardInterrupt(), KeyboardInterrupt),
    ],
)
def test_build_container_closes_what_it_opened_when_wiring_stops_part_way(tmp_path, monkeypatch, failure, expected):
    """The route repository is the last to open: when it fails, the three
    connections already opened must be closed, not leaked -- no Container
    exists yet to close them."""
    import netscope.app.container as container_module

    monkeypatch.setattr(container_module, "DEFAULT_DATABASE_PATH", tmp_path / "netscope.db")
    opened = []
    for repository_class in (MeasurementRepository, BaselineRepository, ServiceRepository):
        real_open = repository_class.open

        def recording_open(db_path, _real_open=real_open):
            repository = _real_open(db_path)
            opened.append(repository)
            return repository

        monkeypatch.setattr(repository_class, "open", staticmethod(recording_open))

    def failing_open(db_path):
        raise failure

    monkeypatch.setattr(RouteRepository, "open", staticmethod(failing_open))
    with pytest.raises(expected):
        build_container(with_route_enrichment=False, with_geo_enrichment=False)
    assert len(opened) == 3
    assert all(_is_closed(repository) for repository in opened)
