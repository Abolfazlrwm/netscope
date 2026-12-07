"""
tests.conftest

Suite-wide isolation and resource hygiene (v0.24.1).

A THROWAWAY DATA DIRECTORY
--------------------------
NETSCOPE_HOME points at a fresh temporary directory for the whole
session, so no test can read the developer's config.toml or open -- let
alone migrate -- their real ~/.netscope/netscope.db. It is set here, at
import time, because pytest imports this file before any test module
imports netscope, and some defaults are resolved once, at import
(app.container.DEFAULT_DATABASE_PATH, app.config.DEFAULT_CONFIG_PATH).
Before this, every test that called the real build_container() opened
the user's own database and stamped the schema version under test on
it -- a version a released netscope then refuses to open.
tests/test_paths.py guards the isolation itself.

CLOSE WHAT A TEST OPENED
------------------------
Resources registered with tests.resources.close_after_test are closed
when the test that opened them ends.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.resources import close_registered

SESSION_DATA_DIR = Path(tempfile.mkdtemp(prefix="netscope-tests-"))
os.environ["NETSCOPE_HOME"] = str(SESSION_DATA_DIR)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    shutil.rmtree(SESSION_DATA_DIR, ignore_errors=True)


@pytest.fixture(autouse=True)
def _close_registered_resources() -> Iterator[None]:
    yield
    close_registered()
