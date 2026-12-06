"""
tests.test_output

ui/output.py's atomic writer (v0.24): readers see the old file or the
whole new one, nothing is left behind on failure, and the finished file
keeps ordinary permissions -- a node_exporter running as another user
must still be able to read a `.prom` file.
"""

from __future__ import annotations

import os
import stat
import sys

import pytest

from netscope.ui.output import write_text_atomic


def test_writes_new_content_and_replaces_existing_content(tmp_path):
    target = tmp_path / "metrics.prom"
    write_text_atomic(target, "first\n", newline="")
    write_text_atomic(target, "second\n", newline="")
    assert target.read_bytes() == b"second\n"


def test_no_temporary_file_is_left_behind(tmp_path):
    write_text_atomic(tmp_path / "report.md", "# report\n")
    assert [p.name for p in tmp_path.iterdir()] == ["report.md"]


def test_a_missing_directory_raises_and_leaves_nothing(tmp_path):
    with pytest.raises(OSError):
        write_text_atomic(tmp_path / "missing" / "report.md", "x")
    assert list(tmp_path.iterdir()) == []


def test_a_failed_write_keeps_the_previous_complete_file(tmp_path, monkeypatch):
    target = tmp_path / "week.csv"
    write_text_atomic(target, "header\nrow\n", newline="")

    def failing_replace(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", failing_replace)
    with pytest.raises(OSError, match="disk full"):
        write_text_atomic(target, "half-written", newline="")
    assert target.read_text(encoding="utf-8") == "header\nrow\n"
    assert [p.name for p in tmp_path.iterdir()] == ["week.csv"]


def test_utf8_content_survives(tmp_path):
    target = tmp_path / "report.md"
    write_text_atomic(target, "→ · … Türkiye\n")
    assert "→ · … Türkiye" in target.read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_new_files_get_plain_umask_permissions_not_0600(tmp_path):
    previous = os.umask(0o022)
    try:
        target = tmp_path / "metrics.prom"
        write_text_atomic(target, "netscope_up 1\n", newline="")
    finally:
        os.umask(previous)
    assert stat.S_IMODE(target.stat().st_mode) == 0o644  # readable by node_exporter


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_an_existing_files_mode_is_preserved(tmp_path):
    target = tmp_path / "metrics.prom"
    target.write_text("old\n")
    os.chmod(target, 0o640)
    write_text_atomic(target, "new\n", newline="")
    assert stat.S_IMODE(target.stat().st_mode) == 0o640
