"""
tests.test_paths

NETSCOPE_HOME (v0.24): one environment variable relocates everything
NetScope stores -- config, database, lookup files. The end-to-end tests
run the real CLI in a subprocess (no network involved) and prove the
state lands in the chosen directory, not in the user's home.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from netscope.app import paths


def test_default_is_dot_netscope_in_the_home_directory(monkeypatch):
    monkeypatch.delenv(paths.ENV_VAR, raising=False)
    assert paths.data_dir() == Path.home() / ".netscope"
    assert paths.data_dir_source() == "default"


def test_the_variable_moves_every_path(monkeypatch, tmp_path):
    monkeypatch.setenv(paths.ENV_VAR, str(tmp_path))
    assert paths.data_dir() == tmp_path
    assert paths.data_dir_source() == paths.ENV_VAR
    assert paths.config_path() == tmp_path / "config.toml"
    assert paths.database_path() == tmp_path / "netscope.db"
    assert paths.geo_db_path().parent == paths.asn_mmdb_path().parent == paths.ipasn_path().parent == tmp_path


def test_a_blank_variable_means_the_default(monkeypatch):
    monkeypatch.setenv(paths.ENV_VAR, "   ")
    assert paths.data_dir() == Path.home() / ".netscope"


def test_tilde_is_expanded(monkeypatch):
    monkeypatch.setenv(paths.ENV_VAR, "~/netscope-office")
    assert paths.data_dir() == Path.home() / "netscope-office"


def _netscope(home: Path, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, paths.ENV_VAR: str(home), "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([sys.executable, "-m", "netscope.ui.cli", *args], capture_output=True, text=True, encoding="utf-8", env=env, timeout=120)


def test_the_real_cli_keeps_its_database_in_netscope_home(tmp_path):
    home = tmp_path / "profile"
    added = _netscope(home, "service", "add", "office vpn", "vpn.example.net", "--checks", "icmp")
    assert added.returncode == 0, added.stdout + added.stderr
    assert (home / "netscope.db").exists()
    listed = _netscope(home, "service", "list", "--json")
    assert [s["name"] for s in json.loads(listed.stdout)["services"]] == ["office vpn"]
    other = _netscope(tmp_path / "another-profile", "service", "list", "--json")
    assert json.loads(other.stdout)["services"] == []  # profiles do not see each other


def test_the_real_cli_reads_its_config_from_netscope_home(tmp_path):
    (tmp_path / "config.toml").write_text('bandwidth_seconds = "fast"\n', encoding="utf-8")
    result = _netscope(tmp_path, "speed")
    assert result.returncode == 2
    flat = " ".join(result.stdout.split())
    assert "bandwidth_seconds must be a positive number" in flat


def test_the_suite_runs_against_a_throwaway_data_directory():
    """tests/conftest.py points NETSCOPE_HOME at a temporary directory
    before netscope is imported, so the defaults resolved at import time
    never name the developer's real ~/.netscope -- running the suite must
    not open (or migrate) their database or read their config."""
    from netscope.app import config as config_module
    from netscope.app import container as container_module
    from tests.conftest import SESSION_DATA_DIR

    real_home_data = Path.home() / ".netscope"
    assert Path(os.environ[paths.ENV_VAR]) == SESSION_DATA_DIR
    assert real_home_data != SESSION_DATA_DIR
    assert container_module.DEFAULT_DATABASE_PATH == SESSION_DATA_DIR / "netscope.db"
    assert config_module.DEFAULT_CONFIG_PATH == SESSION_DATA_DIR / "config.toml"
