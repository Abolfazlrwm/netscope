"""
netscope.persistence.schema

SQLite schema foundation (TASK-029), per ADR-005 ("Introduce repository
ports in core... persistence/ owns the SQLite implementation exclusively.
Today's schema (the measurements table) becomes the first table of a
larger, still-SQLite-backed schema; no migration mechanism or exact
schema is designed in this task [ADR-005/TASK-024], per that task's
explicit instruction not to design migrations yet.") and
module-boundaries.md's Persistence section ("Own schema, indices, and
any future migration mechanism entirely.").

This module owns exactly two responsibilities:
    1. The schema DDL itself (what tables/columns/indices/foreign keys
       exist), for the five aggregates ADR-005 names:
       MeasurementRepository, RouteRepository, BaselineRepository,
       ServiceRepository, and IncidentRepository (incidents together
       with the diagnoses/evidence attached to them, per ADR-005).
    2. Schema lifecycle: initializing a fresh database, and reporting
       the current schema version -- deterministically, idempotently,
       and without ever discarding existing data.

WHAT THIS MODULE DOES *NOT* DO
---------------------------------
Per this task's explicit scope, and ADR-005's "no migration mechanism
or exact schema is designed [yet]" becoming exactly this task's job to
finally do -- this module does NOT implement repository classes, save/
query methods, or any read/write logic beyond schema creation itself.
`persistence/sqlite_store.py`'s existing `SqliteStore.save`/`.recent()`
are left exactly as they are (including the `sqlite3.Row`-leaking gap
module-boundaries.md's Persistence section already flags as "a concrete
thing the future repository implementation must fix, not preserve") --
that migration is TASK-030's job, not this one's. The only change made
to `sqlite_store.py` here is pointing its existing schema-creation call
at this module's `SCHEMA` instead of its own separate copy of the
`measurements` table DDL, so there is exactly one canonical definition
of that table rather than two silently-drifting ones.

SCHEMA VERSIONING
---------------------
Uses SQLite's own built-in `PRAGMA user_version` -- an integer stored in
the database file's header, present in every SQLite database for
exactly this purpose. No new `schema_version` table, no third-party
migration framework: "a minimal, explicit schema-version mechanism is
preferred" is satisfied by using the mechanism SQLite already ships
with, adding zero new dependencies and zero new tables. `initialize_database()`
is fully idempotent: every statement in `SCHEMA` is `CREATE TABLE/INDEX
IF NOT EXISTS`, and re-setting `PRAGMA user_version` to the same
`SCHEMA_VERSION` on an already-initialized database is a no-op with
respect to existing rows -- nothing is ever dropped or truncated.

TABLE DESIGN RATIONALE
--------------------------
Every table below maps directly to an existing `core.models`/
`core.baseline` dataclass already in the repository -- none is
speculative:

- `measurements`: RawMeasurement. The pre-existing table from today's
  `sqlite_store.py`, kept as the first table per ADR-005, with one
  genuine (non-speculative) gap fixed: `RawMeasurement.error_type`
  (added by an earlier task) had no corresponding column.
- `route_snapshots` / `route_hops`: RouteSnapshot / RouteHop. Hops are
  an ordered list on the Python side, so `route_hops` carries an
  explicit `hop_index` -- SQL rows have no inherent order.
- `metric_baselines`: UserBaseline's `latency`/`packet_loss` dicts of
  MetricBaseline. Stores `count`/`mean`/`m2` (not `stddev`, which is
  *derived* from `m2` and `count` by MetricBaseline.stddev's own
  property, per Welford's algorithm) so a MetricBaseline can be
  reconstructed exactly, not approximated.
- `throughput_baselines` (v2): UserBaseline's `throughput` dict of
  MetricBaseline -- the v0.4 download-throughput baseline. It is a
  separate table rather than a new `metric_type` value in
  `metric_baselines` on purpose: widening that CHECK constraint would
  require rebuilding the table (SQLite cannot ALTER a CHECK), and the
  separation mirrors the domain doctrine bandwidth_probe.py documents
  -- a throughput reading must never be queryable as a latency row.
  Columns are the same Welford-exact `count`/`mean`/`m2` triple.
- `jitter_baselines` (v4): UserBaseline's `jitter` dict of
  MetricBaseline -- the v0.13 delay-variation baseline. Same decision
  as `throughput_baselines`: a separate table rather than widening
  `metric_baselines`' CHECK constraint (SQLite cannot ALTER a CHECK),
  with the same Welford-exact `count`/`mean`/`m2` triple. The raw
  reading has always existed (`measurements.jitter_ms`); this table is
  what lets it finally be learned.
- `services` (v3): core.models.Service -- the curated service list
  (TASK-032's storage half). One row per user-saved Service, keyed by
  the user-supplied `name`: that is the domain's own identity, and a
  curated list is edited by re-saving under the same name, never
  duplicated. `checks` carries the enabled service checks as a
  comma-separated, alphabetically-sorted list of ProbeType values --
  '' when none are enabled yet ("each optional" per the Service model).
  Validity of the individual values is enforced by
  `Service.__post_init__` on the Python side; SQLite cannot express a
  CHECK over comma-separated contents, so pretending otherwise in DDL
  would be a constraint that never fires.
- `evidence`: Evidence. `source` (`Optional[RawMeasurement |
  RouteSnapshot]`) becomes two nullable foreign keys
  (`source_measurement_id`, `source_route_snapshot_id`) -- at most one
  populated at a time, directly reflecting the Python union type,
  without a generic polymorphic join table.
- `diagnoses` / `diagnosis_evidence`: Diagnosis. `evidence: list[Evidence]`
  is a genuine many-to-many relationship (the same Evidence object could
  in principle back more than one Diagnosis), so it gets its own join
  table rather than a denormalized column.
- `diagnosis_ruled_out`: Diagnosis.ruled_out: list[Evidence | Hypothesis].
  Each row is either an Evidence reference or a bare Hypothesis value,
  never both -- enforced with a CHECK constraint mirroring the Python
  union.
- `incidents` / `incident_evidence`: Incident. `incident_evidence` is
  deliberately a *separate* join table from `diagnosis_evidence`:
  `Incident.evidence` is documented (core/models.py's own Incident
  docstring, TASK-009) as "the union of evidence across the incident's
  lifetime, not just its start" -- a different, accumulating set from
  any single Diagnosis's own evidence list, so conflating the two join
  tables would lose that distinction.

THE `services` TABLE'S OWN HISTORY
--------------------------------------
This table was deliberately absent when the schema was first designed:
ADR-005 named `ServiceRepository` as one of the five expected ports,
but the `Service` domain model itself did not exist yet in
`core.models` -- it was TASK-032's own, separately-scoped future task
(future-roadmap.md Phase G). Designing a schema for a type that doesn't
exist yet would have been exactly the kind of speculative, guessed-at
column set that task's scope explicitly warns against, so the table was
deferred -- the same documented-deferral reasoning TASK-023 (GeoIP) got
earlier in this project's history. The prerequisite has since landed
(`core.models.Service`, no hardcoded providers), and v0.7 closes
TASK-032's storage half additively: one new table, keyed by the
user-supplied name, with nothing pre-existing moved, rewritten, or
dropped.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = 5

# v1 -> v2 migration note: version 2 adds `throughput_baselines` and
# changes nothing else. The migration is purely additive -- every v1
# statement is unchanged and still `IF NOT EXISTS`, so opening a v1
# database under v2 simply creates the new table alongside the existing
# rows and bumps `user_version`. No data is moved, rewritten, or
# dropped; there is nothing to roll back.
#
# v2 -> v3 migration note: version 3 adds `services` (the curated
# service list, TASK-032's storage half) and changes nothing else --
# the same purely-additive pattern: every v2 statement is unchanged
# and still `IF NOT EXISTS`, so opening a v2 database under v3 creates
# the new table alongside the existing rows and bumps `user_version`.
# No data is moved, rewritten, or dropped; there is nothing to roll
# back.
#
# v3 -> v4 migration note: version 4 adds `jitter_baselines` (the
# v0.13 delay-variation baseline) and changes nothing else -- the same
# purely-additive pattern: every v3 statement is unchanged and still
# `IF NOT EXISTS`, so opening a v3 database under v4 creates the new
# table alongside the existing rows and bumps `user_version`. No data
# is moved, rewritten, or dropped; there is nothing to roll back.
#
# v4 -> v5 migration note (v0.24): version 5 adds one index,
# `idx_measurements_time` on measurements(timestamp, id), and changes
# nothing else. "The newest N rounds" (`netscope history`, the TUI
# history and services screens) orders the whole log by time; without
# an index that was a full scan plus a temporary sort -- 2.75 s per
# call on a million-row log (~3 months of a 30-second monitor), measured
# -- and with it, a short backward index walk. Purely additive: building
# the index on the first v0.24 start takes a moment on a large log, and
# dropping it (`DROP INDEX idx_measurements_time`) would be the complete
# rollback.
SCHEMA = """
CREATE TABLE IF NOT EXISTS measurements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    probe_type TEXT NOT NULL,
    target TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    success INTEGER NOT NULL,
    latency_ms REAL,
    packet_loss_pct REAL,
    jitter_ms REAL,
    error TEXT,
    error_type TEXT,
    extra_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_measurements_target_time
    ON measurements(target, timestamp);
-- v5: newest-first reads across every target (`latest()`).
CREATE INDEX IF NOT EXISTS idx_measurements_time
    ON measurements(timestamp, id);

CREATE TABLE IF NOT EXISTS route_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target TEXT NOT NULL,
    timestamp TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_route_snapshots_target_time
    ON route_snapshots(target, timestamp);

CREATE TABLE IF NOT EXISTS route_hops (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    route_snapshot_id INTEGER NOT NULL REFERENCES route_snapshots(id),
    hop_index INTEGER NOT NULL,
    ttl INTEGER NOT NULL,
    address TEXT,
    hostname TEXT,
    avg_rtt_ms REAL,
    packet_loss_pct REAL NOT NULL,
    asn TEXT,
    organization TEXT,
    country TEXT,
    is_unstable INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_route_hops_snapshot
    ON route_hops(route_snapshot_id, hop_index);

CREATE TABLE IF NOT EXISTS metric_baselines (
    target TEXT NOT NULL,
    metric_type TEXT NOT NULL CHECK (metric_type IN ('latency', 'packet_loss')),
    count INTEGER NOT NULL,
    mean REAL NOT NULL,
    m2 REAL NOT NULL,
    PRIMARY KEY (target, metric_type)
);

-- v2: the download-throughput baseline (UserBaseline.throughput).
-- Deliberately NOT a `metric_type` value in metric_baselines -- see
-- the table rationale above.
CREATE TABLE IF NOT EXISTS throughput_baselines (
    target TEXT PRIMARY KEY,
    count INTEGER NOT NULL,
    mean REAL NOT NULL,
    m2 REAL NOT NULL
);

-- v4: the delay-variation baseline (UserBaseline.jitter). Deliberately
-- NOT a `metric_type` value in metric_baselines -- same reasoning as
-- throughput_baselines above.
CREATE TABLE IF NOT EXISTS jitter_baselines (
    target TEXT PRIMARY KEY,
    count INTEGER NOT NULL,
    mean REAL NOT NULL,
    m2 REAL NOT NULL
);

-- v3: the curated service list. Keyed by the user-supplied name (the
-- Service domain model's own identity -- see the table rationale
-- above); `checks` is a comma-separated, alphabetically-sorted list of
-- ProbeType values, '' when none are enabled yet.
CREATE TABLE IF NOT EXISTS services (
    name TEXT PRIMARY KEY,
    host TEXT NOT NULL,
    checks TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    metric TEXT NOT NULL,
    tested INTEGER NOT NULL DEFAULT 1,
    observed_value REAL,
    expected_value REAL,
    deviation REAL,
    severity TEXT NOT NULL,
    confidence REAL NOT NULL,
    source_measurement_id INTEGER REFERENCES measurements(id),
    source_route_snapshot_id INTEGER REFERENCES route_snapshots(id),
    CHECK (source_measurement_id IS NULL OR source_route_snapshot_id IS NULL)
);

CREATE TABLE IF NOT EXISTS diagnoses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    classification TEXT NOT NULL,
    confidence REAL NOT NULL,
    timestamp TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS diagnosis_evidence (
    diagnosis_id INTEGER NOT NULL REFERENCES diagnoses(id),
    evidence_id INTEGER NOT NULL REFERENCES evidence(id),
    PRIMARY KEY (diagnosis_id, evidence_id)
);

CREATE TABLE IF NOT EXISTS diagnosis_ruled_out (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    diagnosis_id INTEGER NOT NULL REFERENCES diagnoses(id),
    evidence_id INTEGER REFERENCES evidence(id),
    hypothesis TEXT,
    CHECK (
        (evidence_id IS NOT NULL AND hypothesis IS NULL)
        OR (evidence_id IS NULL AND hypothesis IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    severity TEXT,
    target TEXT,
    diagnosis_id INTEGER REFERENCES diagnoses(id)
);
CREATE INDEX IF NOT EXISTS idx_incidents_target_started
    ON incidents(target, started_at);

CREATE TABLE IF NOT EXISTS incident_evidence (
    incident_id INTEGER NOT NULL REFERENCES incidents(id),
    evidence_id INTEGER NOT NULL REFERENCES evidence(id),
    PRIMARY KEY (incident_id, evidence_id)
);
"""


class DatabaseOpenError(RuntimeError):
    """The database file could not be opened or initialized at all -- an
    unwritable directory, a file that is not a SQLite database, a disk
    error, or (subclass) a schema from a newer release. One failure type
    for the composition root to translate into a clean user-facing
    message, instead of a raw sqlite3 traceback out of every command."""


class IncompatibleSchemaError(DatabaseOpenError):
    """The database was written by a NEWER NetScope than this one.

    Raised instead of opening it: this release cannot know what a later
    schema changed, and the pre-v0.24 behavior -- silently re-stamping
    `user_version` down to this release's number -- corrupted the file's
    own record of its era, so the newer release would later "migrate" it
    again from the wrong starting point. The file is left exactly as it
    was found."""

    def __init__(self, found: int, supported: int) -> None:
        super().__init__(
            f"the database was written by a newer netscope (schema v{found}); this release understands up to "
            f"v{supported} -- upgrade netscope (pip install -U netscope). The file was left untouched."
        )
        self.found = found
        self.supported = supported


def initialize_database(conn: sqlite3.Connection) -> None:
    """Create every table/index in SCHEMA if it doesn't already exist,
    enable foreign-key enforcement, and record SCHEMA_VERSION.

    Safe to call on every startup and in every test: every DDL statement
    is `IF NOT EXISTS`, so calling this on an already-initialized
    database with existing rows is a no-op as far as those rows are
    concerned -- nothing is dropped, truncated, or recreated.

    The recorded version only ever moves forward (v0.24): an older
    database is migrated additively and stamped with SCHEMA_VERSION, an
    up-to-date one is left alone, and a database from a newer release
    raises IncompatibleSchemaError before anything is written to it.
    """
    conn.execute("PRAGMA foreign_keys = ON")
    current = get_schema_version(conn)
    if current > SCHEMA_VERSION:
        raise IncompatibleSchemaError(current, SCHEMA_VERSION)
    conn.executescript(SCHEMA)
    if current < SCHEMA_VERSION:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.commit()


def get_schema_version(conn: sqlite3.Connection) -> int:
    """The schema version currently recorded in this database (0 for a
    brand-new, never-initialized SQLite file -- SQLite's own default for
    `user_version`)."""
    (version,) = conn.execute("PRAGMA user_version").fetchone()
    return version


def create_connection(db_path: Path | str) -> sqlite3.Connection:
    """Open (creating the parent directory and file if needed) and
    initialize a database in one step -- the same pattern
    `SqliteStore.__init__` already used for the `measurements`-only
    schema, now delegating to this module's full schema instead of its
    own separate copy.

    The connection is opened with `check_same_thread=False` (v0.7): the
    TUI's shell builds its container lazily inside one worker thread
    and its screens then read/write the very same repositories from
    other Textual worker threads (the services board's load worker, the
    on-demand check worker, the save worker -- app/tui). Python's
    sqlite3 default (`check_same_thread=True`) forbids exactly that
    cross-thread use, raising ProgrammingError the moment a second
    worker touches a connection. Every access through one connection is
    a short, self-contained transaction (each repository method wraps
    its work in `with conn:`), SQLite itself is compiled in serialized
    threading mode (the Python module's own `sqlite3.threadsafety` is 3
    on the builds NetScope ships for), so sequential cross-thread use
    through one connection is safe -- what the default guarded against
    (concurrent unserialized access to a shared connection) is not a
    pattern this codebase has: workers run one operation at a time.

    v0.8 sharpens that story one notch: each repository also holds a
    `threading.Lock` around each of its methods, so a "short,
    self-contained transaction" is also EXCLUSIVE. SQLite's serialized
    mode serializes the C calls, but not the Python-level sequence
    execute -> fetchall: two threads issuing the SAME SQL through one
    connection hit the connection's shared statement cache, and the
    second thread's statement reuse resets the first one's scan
    mid-fetch -- columns come back as None, tuples change length
    underneath a reader. The CI windows job caught the services board
    doing exactly that (a test polling `load_all()` while the save
    worker refreshed the board); the lock closes it at the repository
    boundary, where the execute+fetch pair already lives.
    """
    path = Path(db_path)
    try:
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, check_same_thread=False)
    except (OSError, sqlite3.Error) as exc:
        raise DatabaseOpenError(f"cannot open {path}: {exc}") from exc
    try:
        # WAL persists in the database header. Only change it after the
        # schema check has accepted the file; even a rejected open must
        # leave a database from a newer release byte-for-byte unchanged.
        initialize_database(conn)
        if str(path) != ":memory:":
            _enable_wal(conn)
    except IncompatibleSchemaError:
        conn.close()  # never leak a connection to a file we refused to open
        raise
    except sqlite3.Error as exc:  # "file is not a database", a locked or unreadable file, disk I/O
        conn.close()
        raise DatabaseOpenError(f"cannot initialize {path}: {exc}") from exc
    except BaseException:
        conn.close()
        raise
    return conn


def _enable_wal(conn: sqlite3.Connection) -> str:
    """Switch a file database to write-ahead logging; return the journal
    mode SQLite reports afterwards.

    Why (v0.24): NetScope is routinely several processes over one file --
    a `monitor` writing every round, the TUI, ad-hoc `report`/`history`
    reads. In SQLite's default rollback-journal mode a long read blocks
    every writer until it finishes, so a big `report` could make the
    monitor's next save fail with "database is locked". In WAL mode
    readers never block writers, nor writers readers; only writers queue
    behind each other, and NetScope's writes are tiny. The mode is stored
    in the file, so this is a no-op after the first open. Where WAL is
    unavailable (some network filesystems) SQLite simply keeps the
    previous mode, which is what this then reports -- never an error.
    """
    (mode,) = conn.execute("PRAGMA journal_mode=WAL").fetchone()
    return str(mode)
