"""
netscope.ui.output

Writing the files a command was asked to produce (`report --out/--html/
--csv/--prometheus`, `history --csv`) -- atomically.

WHY ATOMIC
----------
`netscope report --prometheus FILE` exists for node_exporter's textfile
collector, typically refreshed by a cron line, and the collector's own
documentation is explicit: write to a temporary file and rename it into
place, or a scrape can read a half-written file and ingest garbage. The
same reasoning covers every export -- an interrupted write must leave the
previous complete file, never a truncated one. So the content goes to a
temporary file in the target's own directory (same filesystem, so the
final rename is atomic), is flushed and fsynced, and only then replaces
the target with `os.replace`.

The finished file gets the permissions a plain `open(path, "w")` would
have produced (the process umask applied to 0666): `mkstemp` creates its
temporary file 0600, and keeping that would lock out exactly the reader a
`.prom` file is written for -- node_exporter usually runs as another user.
"""

from __future__ import annotations

import contextlib
import os
import stat
import tempfile
from pathlib import Path


def _plain_file_mode() -> int:
    """The mode a newly created file gets from `open()`: 0666 minus the
    process umask (reading the umask means setting it, so it is restored
    at once)."""
    mask = os.umask(0)
    os.umask(mask)
    return 0o666 & ~mask


def write_text_atomic(path: str | Path, content: str, *, newline: str | None = None) -> None:
    """Write `content` (UTF-8) to `path` so that readers only ever see the
    previous file or the complete new one.

    `newline` has `open()`'s meaning: None translates "\\n" to the
    platform's line ending (markdown, HTML), "" writes it untouched (CSV
    and Prometheus text, whose writers choose their own terminators).
    Raises OSError -- a missing directory, no permission -- with nothing
    left behind.
    """
    target = Path(path)
    directory = target.parent if str(target.parent) else Path(".")
    mode = stat.S_IMODE(target.stat().st_mode) if target.exists() else _plain_file_mode()
    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline=newline) as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise
