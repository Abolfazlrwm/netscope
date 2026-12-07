"""
netscope.persistence.baseline_repository

SQLite-backed implementation of `core.ports.BaselineRepository` (the
port TASK-024 defined), making NetScope's headline differentiator --
personal, learned "what does normal look like for THIS network" --
actually persist across runs.

WHY THIS MATTERS
----------------
Until now every CLI run started from a fresh, empty `UserBaseline`
(`app/use_cases.py` documented this gap as "no BaselineRepository-backed
load/persist wiring exists yet"). Scoring and diagnosis still worked,
but the learned baseline never outlived a process: the tool could never
actually *learn*. This module closes that gap against the
`metric_baselines` table `persistence/schema.py` has carried since
TASK-029 -- the schema was designed for exactly this and simply had no
reader/writer.

STORED STATE (Welford-exact, not approximated)
----------------------------------------------
Each row stores `count`, `mean`, and `m2` -- Welford's online
mean/variance accumulator state (`core.baseline.MetricBaseline._m2`).
A `MetricBaseline` is reconstructed exactly from these three numbers;
`stddev` is *derived* (sqrt(m2 / (count - 1))) and never stored, so
round-tripping loses no statistical information. This mirrors
schema.py's own rationale for the table's column set.

UPSERT SEMANTICS
----------------
`save()` replaces the full baseline state in one transaction:
`INSERT OR REPLACE` per (target, metric_type) row, after deleting rows
that no longer exist in the in-memory baseline. The database is a
mirror of the passed-in `UserBaseline`, not an append log -- baseline
*observation* (Welford updates) happens in memory via
`UserBaseline.observe_*`, and `save()` persists the resulting state.
This keeps `save()` idempotent and makes load/save round-trips exact.

MERGE SEMANTICS (v0.24) -- what the app layer uses
--------------------------------------------------
`save()` is last-writer-wins, which is only safe for a single writer.
NetScope is not a single writer in practice: a `monitor` loop, the TUI
and ad-hoc `check`/`speed` runs share one database, each loads the
baseline when it starts, and each used to `save()` its whole in-memory
copy -- so every save silently discarded whatever the other processes
had learned since that process started, and deleted targets it had
never seen. `merge(delta)` instead folds ONLY the new observations
(`delta`, a UserBaseline holding just this round's samples) into
whatever is stored now, using the exact parallel-Welford combination
(`MetricBaseline.merge`), inside one `BEGIN IMMEDIATE` transaction --
the database write lock is taken before the rows are read, so two
merges can never interleave their read-modify-write. Concurrent
learners therefore lose nothing, and the stored state is exactly what
observing every sample in one process would have produced.

WHAT THIS MODULE DOES NOT DO
----------------------------
- Never observes new measurements itself -- persistence only. Turning a
  RawMeasurement into baseline observations is the app layer's job
  (app/use_cases.py), the same layering core/scoring.py and
  core/diagnosis.py already document.
- Never touches the `measurements` table -- that's
  `MeasurementRepository`'s aggregate.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from netscope.core.baseline import MetricBaseline, UserBaseline
from netscope.persistence.schema import create_connection

DEFAULT_DB_PATH = Path.home() / ".netscope" / "netscope.db"

_METRIC_TYPE_TO_STORE = {
    "latency": "latency",
    "packet_loss": "packet_loss",
}


def _row_to_metric_baseline(row: sqlite3.Row) -> MetricBaseline:
    """Reconstruct a MetricBaseline exactly from stored Welford state."""
    baseline = MetricBaseline()
    baseline.count = row["count"]
    baseline.mean = row["mean"]
    baseline._m2 = row["m2"]
    return baseline


class BaselineRepository:
    """Loads and saves the single local `UserBaseline` in SQLite,
    exposing only `core.baseline` types -- never `sqlite3.Row` or SQL
    results. Satisfies the `core.ports.BaselineRepository` Protocol
    structurally (save/load); no import or subclass needed.
    """

    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn
        self._conn.row_factory = sqlite3.Row
        # Every repository access is a short, self-contained transaction
        # (the v0.7 cross-thread doctrine); the lock makes "short" also
        # EXCLUSIVE -- see ServiceRepository's own comment for the
        # statement-cache race this closes, and schema.py for the story.
        self._lock = threading.Lock()

    @classmethod
    def open(cls, db_path: Path | str = DEFAULT_DB_PATH) -> BaselineRepository:
        """Open (creating and initializing if needed) a database file
        and return a repository backed by it -- delegates to
        `persistence.schema.create_connection`, the one canonical
        schema-initialization path (TASK-029)."""
        return cls(create_connection(db_path))

    def load(self) -> UserBaseline:
        """Load the persisted baseline. Returns a fresh, empty
        `UserBaseline` when nothing has been saved yet -- a missing
        baseline is the normal first-run state, not an error (the same
        convention the port's own docstring establishes)."""
        with self._lock:
            baseline = UserBaseline()
            cur = self._conn.execute("SELECT target, metric_type, count, mean, m2 FROM metric_baselines")
            for row in cur.fetchall():
                store_name = _METRIC_TYPE_TO_STORE[row["metric_type"]]
                getattr(baseline, store_name)[row["target"]] = _row_to_metric_baseline(row)
            cur = self._conn.execute("SELECT target, count, mean, m2 FROM throughput_baselines")
            for row in cur.fetchall():
                baseline.throughput[row["target"]] = _row_to_metric_baseline(row)
            cur = self._conn.execute("SELECT target, count, mean, m2 FROM jitter_baselines")
            for row in cur.fetchall():
                baseline.jitter[row["target"]] = _row_to_metric_baseline(row)
            return baseline

    def save(self, baseline: UserBaseline) -> None:
        """Persist the full baseline state in one transaction: replace
        every (target, metric_type) row -- and every throughput and
        jitter row -- so the database mirrors the in-memory object
        exactly."""
        rows: list[tuple[str, str, int, float, float]] = []
        for metric_type, store in (("latency", baseline.latency), ("packet_loss", baseline.packet_loss)):
            for target, metric in store.items():
                rows.append((target, metric_type, metric.count, metric.mean, metric._m2))
        throughput_rows: list[tuple[str, int, float, float]] = [
            (target, metric.count, metric.mean, metric._m2) for target, metric in baseline.throughput.items()
        ]
        jitter_rows: list[tuple[str, int, float, float]] = [
            (target, metric.count, metric.mean, metric._m2) for target, metric in baseline.jitter.items()
        ]

        with self._lock, self._conn:
            self._conn.execute("DELETE FROM metric_baselines")
            self._conn.executemany(
                "INSERT OR REPLACE INTO metric_baselines (target, metric_type, count, mean, m2) VALUES (?, ?, ?, ?, ?)",
                rows,
            )
            self._conn.execute("DELETE FROM throughput_baselines")
            self._conn.executemany(
                "INSERT OR REPLACE INTO throughput_baselines (target, count, mean, m2) VALUES (?, ?, ?, ?)",
                throughput_rows,
            )
            self._conn.execute("DELETE FROM jitter_baselines")
            self._conn.executemany(
                "INSERT OR REPLACE INTO jitter_baselines (target, count, mean, m2) VALUES (?, ?, ?, ?)",
                jitter_rows,
            )

    def merge(self, delta: UserBaseline) -> None:
        """Fold `delta`'s trackers into the stored baseline atomically --
        see the module docstring's MERGE SEMANTICS. Rows `delta` does not
        mention are never touched, so learning recorded by another
        process since this one loaded its baseline survives."""
        rows = [
            (target, metric_type, metric)
            for metric_type, store in (("latency", delta.latency), ("packet_loss", delta.packet_loss))
            for target, metric in store.items()
        ]
        throughput = list(delta.throughput.items())
        jitter = list(delta.jitter.items())
        if not (rows or throughput or jitter):
            return
        with self._lock:
            conn = self._conn
            # Take the write lock BEFORE reading: a deferred transaction
            # would let another process write between our SELECT and our
            # UPSERT and have its update silently overwritten.
            conn.execute("BEGIN IMMEDIATE")
            try:
                for target, metric_type, metric in rows:
                    row = conn.execute(
                        "SELECT count, mean, m2 FROM metric_baselines WHERE target = ? AND metric_type = ?",
                        (target, metric_type),
                    ).fetchone()
                    merged = _combined(row, metric)
                    conn.execute(
                        "INSERT INTO metric_baselines (target, metric_type, count, mean, m2) VALUES (?, ?, ?, ?, ?) "
                        "ON CONFLICT(target, metric_type) DO UPDATE SET count = excluded.count, mean = excluded.mean, m2 = excluded.m2",
                        (target, metric_type, merged.count, merged.mean, merged._m2),
                    )
                # The table name is interpolated, but only ever from this
                # fixed pair of literals -- never from data; every value
                # travels as a bound parameter.
                for table, store in (("throughput_baselines", throughput), ("jitter_baselines", jitter)):
                    for target, metric in store:
                        row = conn.execute(f"SELECT count, mean, m2 FROM {table} WHERE target = ?", (target,)).fetchone()
                        merged = _combined(row, metric)
                        conn.execute(
                            f"INSERT INTO {table} (target, count, mean, m2) VALUES (?, ?, ?, ?) "
                            "ON CONFLICT(target) DO UPDATE SET count = excluded.count, mean = excluded.mean, m2 = excluded.m2",
                            (target, merged.count, merged.mean, merged._m2),
                        )
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    def close(self) -> None:
        """Close the connection (v0.24.1: under the lock, so a close never
        pulls the connection out from under an access still running on
        another thread). Closing twice is harmless."""
        with self._lock:
            self._conn.close()


def _combined(row: sqlite3.Row | None, delta: MetricBaseline) -> MetricBaseline:
    """The stored tracker (or a fresh one when the row does not exist
    yet) with `delta` folded in."""
    stored = _row_to_metric_baseline(row) if row is not None else MetricBaseline()
    stored.merge(delta)
    return stored
