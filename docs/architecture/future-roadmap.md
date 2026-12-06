# NetScope — Future Roadmap (TASK-005 → TASK-055)

**Status (v0.17, 2026-11):** TASK-001 → TASK-046 and the MVP phases below are **implemented and tested** (1,000 offline tests). The releases after v0.2 landed, ahead of the original plan: baseline persistence (the missing BaselineRepository wiring), default-gateway auto-detection, the `--json` output flag (TASK-038), `check`/`history`/`monitor` commands, and route ASN/hostname enrichment (v0.2); the download-bandwidth probe and `netscope speed` (v0.3); baseline-relative throughput verdicts (v0.4); evidence-report export (TASK-039) and the user-facing usage docs (TASK-051) (v0.5); and the full multi-screen TUI — Phase I complete (TASK-041–046): dashboard, network, route, evidence, history and services screens under one shared shell (v0.6); TASK-032's storage half finally closed — the curated service list persists (schema v3 `services` table + ServiceRepository), managed through `netscope service add/list/remove/check` and pinned on the TUI services board (v0.7); and route memory — the schema v1 `route_snapshots`/`route_hops` tables got their writer and reader (`RouteRepository`, the third repository port), churn verdicts now span the target's stored history with hop-level diffs, surfaced in `netscope route`, its `--json` stability block, and the TUI route screen (v0.8); and packet-loss confirmation (v0.9) — a partial-loss ICMP sweep is re-swept twice and the rounds merge into one window, so scoring, the baseline and the diagnosis see the confirmed reading (`core/loss.py` policy, `run_with_loss_confirmation` orchestration, a shared `format_loss_note` verdict in the check detail and the `--json` `extra` block); and the presentation layer (v0.10) — a Unicode score-trend sparkline under `netscope history` and a self-contained dark-theme HTML evidence report (`netscope report --html`, inline SVG gauge and sparklines, zero scripts/assets, HTML-escaped and disclosure-identical to the markdown); and the distribution polish (v0.11) — `netscope --version` read from package metadata, hand-written shell completions for bash/zsh/fish printed by `netscope completions` (each script pinned to the live parser by tests), and a man page (`docs/netscope.1`) rendered from the argparse parser itself with a byte-for-byte sync test; and GeoIP distance (v0.12) — TASK-023 done as the route model's last promise: a dependency-free MaxMind DB reader written against the public file-format spec (`adr-011`), the `GeoLookup` port, haversine distance with a never-guessed home (config coordinates or `home_ip`), place/distance in the check detail, `--json` `extra.geo`, a per-hop Country column on `route`, a Geography section in both evidence-report renderings, and the GeoLite2 EULA satisfied in kind — `NOTICE` attribution, no redistribution (the database is always the user's own download), and a >30-days stale-database notice; and jitter, the third vital sign (v0.13) — the sweep's delay-variation reading finally learned per target (`UserBaseline.jitter`, Welford-exact, the purely-additive `jitter_baselines` table of schema v4), weighed as the experience score's third baseline-relative pillar, cited as `_jitter` diagnosis evidence beside every latency citation, and shown in the TUI dashboard and both evidence-report renderings (`adr-012`); and network ownership (v0.14) — TASK-022's two-part answer completed (`adr-013`): the v0.12 reader pointed at GeoLite2-ASN, the `AsnLookup` port with a shared `AsnInfo` record both sources speak (the legacy text table migrated onto it, honestly number-only), the composition root preferring the richer file and falling through to the table on a corrupt mmdb, `RouteHop.organization` finally populated after four releases as a lookup-ready placeholder, ownership in `extra["asn"]`, the route table's Network column, and a Geography-and-ownership section in both evidence-report renderings; and the drift watch (v0.15) — the roadmap's first post-TASK-046 idea landed (`adr-014`): `core/drift.py` compares the target's two most recent same-length history windows against EACH OTHER, no baseline involved — the complementary answer to the slow leak a trailing baseline cannot flag (the baseline is a trailing average of the very measurements it judges), four vitals each with the statistic its data earns (median latency/jitter/throughput, mean loss — the one deliberate asymmetry, because loss readings are almost always 0.0 with spikes and a median would read 0.0 forever), thresholds borrowed not invented twice (the 5-sample maturity rule, the 15% throughput verdict band; latency/jitter paired relative+absolute, loss purely absolute), degradation outranking improvement in the overall verdict, `netscope drift <target>` with a verdict-colored table, human verdict words in the table and machine words in `--json`, evidence sentences citing their numbers, and the release that surfaced the aged-out `run_report_command` test seeds — the report command grew `build_evidence_report`'s injectable `until` pass-through and the tests pin the clock like every other window test; and the evidence reaches the TUI (v0.16, `adr-015`) — the presentation item this roadmap reserved after the TUI phases: the TUI's lazy container build honors the loaded config (before v0.16 `netscope tui` wired enrichment from default guesses while every command read config.toml), the dashboard's checks table gains the Where column (place · distance · AS number read from the canonical `extra` block, an honest dash where enrichment never reached), the route screen's hops table carries the SAME network wording the CLI's shared route table renders (organization after the AS number, the hop's country), and the network screen answers where am I and whose road am I on — the user's own `home_ip` looked up in the same GeoLite2 databases with the shared geo/asn summaries and their EULA aging disclosures, degrading honestly line by line when a source is absent. And the readings travel (v0.17, `adr-016`) — the roadmap's last reserved item, export formats beyond markdown/JSON/HTML, closed with two plain-text exits for the same log: `netscope history --csv` writes one row per stored measurement with the owning round denormalized onto every row (the round is a grouping key a spreadsheet needs on each line, not a separate table), `netscope report --csv` flattens the evidence tables to one row per shown reading with the row's own persisted geo/asn enrichment unfolded onto scalar columns and failures riding along as rows, and `netscope report --prometheus` speaks the text exposition format the node_exporter textfile collector reads — report totals, per-target aggregates, the latest successful reading per check, label values escaped per the spec, an absent fact omitting its series instead of emitting zeros — so a cron line turns the local log into series any Prometheus can scrape while NetScope never opens a port; absent CSV cells are empty rather than the human `--` a spreadsheet would coerce, truncation is disclosed by the confirmation line because a CSV carries no prose, and the ninth zero-new-dependencies release in a row stays true to `adr-006`. And the night shift (v0.20, `adr-018`) — the roadmap's last reserved item shipped: the drift watch's degrading boundary became an exit code (`netscope drift --fail-on-degrading`, 1 only when usual is getting worse), and the monitor loop re-asks the watch every N rounds for every target the round measured, with a per-target alarm session speaking exactly one line per boundary crossing (`monitor --drift-every N`, `--fail-on-drift` for supervisors). Remaining, in rough order: nothing is currently reserved — the next idea earns its TASK row when it has a problem worth an alarm.

**Original proposal:** Proposed (documentation only — the numbered tasks below are the plan the implementation followed; see the status note above for where things stand now)

Each task below is sized to be one focused implementation, a limited set of file
changes, focused tests, one review, and normally one commit — per the task-size rule.
"Dependencies" means *other roadmap tasks that must land first*, not third-party
packages (those are in `dependency-strategy.md`).

## Note on sequencing

The given ordering (005→055) is sound and is kept largely as-is: domain types before
anything that produces/consumes them, probes before the intelligence that reads their
output, intelligence before diagnosis, diagnosis before incidents, persistence after
there's something worth persisting, CLI before UI (UI calls the same `app` use cases
a CLI does, so proving them via CLI first de-risks the UI phase), quality/release last.

One gap is worth flagging rather than silently patching: `architecture-decisions.md`
identifies **configuration centralization** and **logging setup** as needed, but
neither appears as its own numbered task in the given list. Rather than renumbering
all 51 tasks to insert them, they're folded into the two tasks that most naturally
need them first: `TASK-005` (domain entities) gains the `app/` composition-root
skeleton as part of its scope (see below), and `TASK-035` (CLI foundation) gains
config loading and `--verbose` logging setup as part of its scope, since the CLI is
the first place either is actually observable. This is called out explicitly here so
it isn't mistaken for an oversight later.

---

## Phase A — Domain Foundations

| TASK | Title | Goal | Scope | Depends on | Expected files | Expected tests | Commit suggestion |
|---|---|---|---|---|---|---|---|
| TASK-005 | Domain entities | Establish the `core`/`adapters`/`persistence`/`app`/`ui` package skeleton and the first domain entities | New empty `app/` package (composition-root skeleton only — no wiring yet); relocate/rename existing `core/models.py` content into the new layout without behavior change | none | `src/netscope/app/__init__.py`, package `__init__.py`s for the new layout | Existing 51 tests still pass unmodified (pure relocation) | `refactor: establish core/adapters/persistence/app/ui package skeleton` |
| TASK-006 | Measurement contracts | Define the `Measurement` domain type per `architecture-overview.md` §5 (successor to today's `RawMeasurement`) | `core/models.py` additions/renames only; no adapter changes yet | TASK-005 | `src/netscope/core/models.py` | Unit tests for field defaults/invariants, extending `tests/test_models.py`'s existing pattern | `feat: define Measurement domain contract` |
| TASK-007 | Probe result model | Define `core.ports.Probe` Protocol and the adapter-facing result shape | `core/ports.py` (new) | TASK-006 | `src/netscope/core/ports.py` | Unit tests asserting the Protocol shape via a minimal fake implementation | `feat: define Probe port` |
| TASK-008 | Error model | Implement `ProbeErrorType` enum per `architecture-overview.md` §6 | `core/models.py` | TASK-006 | `src/netscope/core/models.py` | Unit tests for enum completeness/serialization | `feat: add structured ProbeErrorType` |
| TASK-009 | Evidence model | Implement the structured `Evidence` type per `architecture-overview.md` §5, and reconcile `Diagnosis`/`Incident` duplication per the audit | `core/models.py` | TASK-008 | `src/netscope/core/models.py` | Unit tests for `Evidence` construction and the unified `Diagnosis`/`Incident` shape | `feat: add structured Evidence model, resolve Diagnosis/Incident duplication` |

## Phase B — Discovery

| TASK | Title | Goal | Scope | Depends on | Expected files | Expected tests | Commit suggestion |
|---|---|---|---|---|---|---|---|
| TASK-010 | Local interface discovery | Enumerate network interfaces via `psutil`, giving it its first real use | `adapters/discovery.py` (new) | TASK-005, TASK-007 | `src/netscope/adapters/discovery.py` | Unit tests with fake `psutil`-shaped data; a small opt-in manual integration test | `feat: add network interface discovery` |
| TASK-011 | Gateway discovery | Identify the default gateway per platform | `adapters/discovery.py` | TASK-010 | same file, extended | Unit tests for platform-branch selection logic with mocked `psutil`/OS calls | `feat: add default gateway discovery` |
| TASK-012 | Network type detection | Best-effort Wi-Fi/Ethernet/cellular classification | `adapters/discovery.py` | TASK-011 | same file, extended | Unit tests for classification logic given fake interface data | `feat: add network type detection` |
| TASK-013 | Network metadata | Assemble discovery outputs into a `NetworkContext` domain object | `core/models.py` (new `NetworkContext` type), `adapters/discovery.py` (return it) | TASK-012 | both files | Unit tests for `NetworkContext` construction | `feat: introduce NetworkContext model` |

## Phase C — Probes

| TASK | Title | Goal | Scope | Depends on | Expected files | Expected tests | Commit suggestion |
|---|---|---|---|---|---|---|---|
| TASK-014 | ICMP | Migrate/re-implement today's `icmp_probe.py` as an `ICMPEchoProbe` adapter implementing `core.ports.Probe`, with structured errors | `adapters/probes/icmp.py` | TASK-007, TASK-008 | new file (relocation + error-model integration of existing logic) | Unit tests with `icmplib.ping` monkeypatched for success/timeout/permission-denied paths | `refactor: migrate ICMP probe to adapter, add structured errors` |
| TASK-015 | DNS | Same migration for DNS | `adapters/probes/dns.py` | TASK-014 (pattern reuse) | new file | Unit tests with `dns.resolver` monkeypatched, covering NXDOMAIN/timeout/success | `refactor: migrate DNS probe to adapter, add structured errors` |
| TASK-016 | TCP | New TCP connect-timing probe, stdlib `socket` only | `adapters/probes/tcp.py` (new) | TASK-007, TASK-008 | new file | Unit tests with `socket.create_connection` monkeypatched for connect success/refused/timeout | `feat: add TCP connect-timing probe` |
| TASK-017 | TLS | New TLS handshake-timing probe, stdlib `ssl`, layered on TASK-016's socket | `adapters/probes/tls.py` (new) | TASK-016 | new file | Unit tests with `ssl.wrap_socket`/`SSLContext` monkeypatched for handshake success/failure | `feat: add TLS handshake-timing probe` |
| TASK-018 | HTTP | Migrate today's `http_probe.py`, and fix the audit-flagged TTFB docstring/implementation mismatch (streaming to first byte, or corrected docstring — pick one explicitly in this task) | `adapters/probes/http.py` | TASK-014 (pattern reuse) | new file | Unit tests with `httpx.Client` monkeypatched; a test asserting the TTFB claim now matches behavior | `refactor: migrate HTTP probe to adapter, fix TTFB metric semantics` |

## Phase D — Routing

| TASK | Title | Goal | Scope | Depends on | Expected files | Expected tests | Commit suggestion |
|---|---|---|---|---|---|---|---|
| TASK-019 | Traceroute abstraction | `TracerouteProbe` adapter wrapping `icmplib.traceroute()` per ADR-003, including the `PERMISSION_DENIED` handling ADR-003 specifies | `adapters/probes/traceroute.py` (new) | TASK-007, TASK-008 | new file | Unit tests with `icmplib.traceroute` monkeypatched for success and `SocketPermissionError` | `feat: add traceroute probe via icmplib` |
| TASK-020 | Hop model | Finalize `core.models.Hop`/`RouteSnapshot` fields (asn/organization/country placeholders) per `architecture-overview.md` §5 | `core/models.py` | TASK-019 | same file | Unit tests for `Hop`/`RouteSnapshot` construction and `signature()` (already covered by TASK-003's tests — extend, don't replace) | `feat: extend Hop model with lookup-ready fields` |
| TASK-021 | Route analysis | Implement `core/routing.py`: churn detection over a `RouteSnapshot` sequence | `core/routing.py` (new) | TASK-020 | new file | Pure unit tests with hand-constructed `RouteSnapshot` sequences | `feat: add route-churn analysis` |
| TASK-022 | ASN/ISP intelligence | `adapters/lookups.py` ASN lookup adapter (`pyasn`, per `dependency-strategy.md`) | TASK-020 | new dependency `pyasn` added in this task specifically (not before) | `src/netscope/adapters/lookups.py`, `pyproject.toml` | Unit tests with a small local test ASN database fixture | `feat: add ASN lookup adapter (pyasn)` |
| TASK-023 | Distance estimation | Approximate geographic distance from GeoIP data (depends on the GeoLite2 EULA/attribution task being resolved first — see `dependency-strategy.md`) | `adapters/lookups.py`, extended | TASK-022 | same file; `pyproject.toml` (`geoip2` added); `NOTICE` updated if not already sufficient | Unit tests with a small local test GeoIP database fixture | `feat: add GeoIP-based distance estimation` |

## Phase E — Intelligence & Diagnosis

| TASK | Title | Goal | Scope | Depends on | Expected files | Expected tests | Commit suggestion |
|---|---|---|---|---|---|---|---|
| TASK-024 | Baseline | Relocate `intelligence/baseline.py` to `core/baseline.py` (no algorithm change) and add a `BaselineRepository` port for persistence | `core/baseline.py`, `core/ports.py` | TASK-005, TASK-007 | both files | TASK-003's `test_baseline.py` relocated and still passing unmodified; new tests for the repository port shape | `refactor: relocate baseline to core, add persistence port` |
| TASK-025 | Health Score | Rewrite `experience_score.py` (as `core/scoring.py`) to consult `UserBaseline` instead of static thresholds, per `architecture-overview.md` §10 | `core/scoring.py` | TASK-024 | new file (replacing `intelligence/experience_score.py`) | New characterization-then-behavior tests: TASK-003's existing static-threshold tests are explicitly retired/updated here (this is the task that's allowed to change that documented-as-provisional behavior) | `feat: rewrite experience scoring against personal baseline` |
| TASK-026 | Diagnosis | Rewrite `diagnosis/engine.py` (as `core/diagnosis.py`) as evidence/hypothesis-based, per `architecture-overview.md` §11, explicitly fixing the untested-gateway bug | `core/diagnosis.py` | TASK-009, TASK-025 | new file (replacing `diagnosis/engine.py`) | TASK-003's `test_untested_gateway_currently_behaves_as_healthy` must now fail under the *old* assertion and be rewritten to assert the *fixed* behavior — this is the task that resolves that documented bug | `feat: rewrite diagnosis engine as evidence-based, fix untested-gateway bug` |
| TASK-027 | Evidence generation | Split evidence-collection out of TASK-026's diagnosis function into its own testable unit, per `module-boundaries.md`'s "Diagnosis must not collect evidence and select a cause in the same function" rule | `core/diagnosis.py`, refactored | TASK-026 | same file, restructured | Unit tests for evidence-collection independent of cause-selection | `refactor: separate evidence collection from cause selection` |
| TASK-028 | Incident detection | Implement `core/incidents.py` per `module-boundaries.md`'s Monitoring section | `core/incidents.py` (new) | TASK-027 | new file | Unit tests with synthetic `Diagnosis` sequences (sustained vs. transient) | `feat: add incident detection state machine` |

## Phase F — Persistence

| TASK | Title | Goal | Scope | Depends on | Expected files | Expected tests | Commit suggestion |
|---|---|---|---|---|---|---|---|
| TASK-029 | SQLite schema | Design the multi-table schema (measurements, routes/hops, baselines, services, incidents, evidence) implementing ADR-005's repository ports | `persistence/schema.py` or equivalent | TASK-009, TASK-020, TASK-024, TASK-028 | new file(s) under `persistence/` | Schema-creation tests against a temp/in-memory SQLite database | `feat: define multi-table SQLite schema` |
| TASK-030 | Measurement persistence | Implement `MeasurementRepository`, migrating today's `sqlite_store.py` logic and fixing the `sqlite3.Row`-leakage issue flagged in `module-boundaries.md` | `persistence/measurement_repository.py` | TASK-029 | new file (successor to `persistence/sqlite_store.py`) | Unit tests against temp-file SQLite; verify no `sqlite3.Row` crosses the repository boundary | `refactor: implement MeasurementRepository, stop leaking sqlite3.Row` |
| TASK-031 | History queries | Implement time-range/target-filtered queries needed by CLI's `history` command | `persistence/measurement_repository.py`, extended | TASK-030 | same file | Unit tests for range/filter query correctness | `feat: add history query methods` |

## Phase G — Services

| TASK | Title | Goal | Scope | Depends on | Expected files | Expected tests | Commit suggestion |
|---|---|---|---|---|---|---|---|
| TASK-032 | Service targets | Implement the generic `Service` domain model per `architecture-overview.md` §5 / `module-boundaries.md`'s Services section | `core/models.py` | TASK-006 | same file | Unit tests for `Service` construction, no hardcoded providers | `feat: add generic Service model` |
| TASK-033 | Service monitoring | `app`-level use case running a `Service`'s enabled checks and aggregating results | `app/use_cases.py` | TASK-014–018 (all probes), TASK-032 | new/extended file | Unit tests using fake adapters implementing `core.ports.Probe` | `feat: add service monitoring use case` |
| TASK-034 | Service intelligence | Compare a `Service`'s `Diagnosis` against a simultaneous generic-target `Diagnosis` to localize service-specific vs. general issues | `app/use_cases.py`, extended | TASK-026, TASK-033 | same file | Unit tests for the comparison logic with fake `Diagnosis` inputs | `feat: add service-specific vs. general connectivity comparison` |

## Phase H — CLI

| TASK | Title | Goal | Scope | Depends on | Expected files | Expected tests | Commit suggestion |
|---|---|---|---|---|---|---|---|
| TASK-035 | CLI foundation | Rebuild `ui/cli.py` as a thin presentation layer calling `app` use cases only; **includes config loading (TOML, per `architecture-decisions.md`) and `--verbose` logging setup**, since this is the first place either becomes observable | `ui/cli.py`, `app/composition_root.py` (or similar), `core/config.py`/`app/config.py` (new) | TASK-005 through TASK-034 (needs a working `app` to call) | multiple, as listed | Unit tests for argument parsing; unit tests for `app` use cases using fake adapters/repositories (this is the audit's "untestable orchestration" gap, closed here) | `refactor: rebuild CLI as thin presentation layer, add config and logging` |
| TASK-036 | Diagnostic command | `netscope diagnose` command wired to the diagnosis use case | `ui/cli.py`, extended | TASK-035 | same file | Unit tests for command wiring with fake `app` use case | `feat: add diagnose command` |
| TASK-037 | Route command | `netscope route <target>` wired to traceroute + route analysis | `ui/cli.py`, extended | TASK-035, TASK-021 | same file | Unit tests for command wiring | `feat: add route command` |
| TASK-038 | JSON output | `--json` flag for machine-readable output across commands | `ui/cli.py`, extended | TASK-036, TASK-037 | same file | Unit tests asserting valid JSON structure for each command | `feat: add --json output mode` |
| TASK-039 | Report export | Evidence-report export (Phase 1 research Differentiator #8) | `app/use_cases.py`, `ui/cli.py` | TASK-038 | both files | Unit tests for report content/structure | `feat: add evidence report export` |

## Phase I — UI

| TASK | Title | Goal | Scope | Depends on | Expected files | Expected tests | Commit suggestion |
|---|---|---|---|---|---|---|---|
| TASK-040 | UI foundation | Textual app skeleton calling `app` use cases (installs the `ui` optional extra) | `ui/tui/app.py` (new) | TASK-035 (proves `app` use cases work via CLI first) | new files under `ui/tui/` | Minimal smoke tests (Textual app instantiates without error); most verification manual at this stage | `feat: add Textual UI foundation` |
| TASK-041 | Dashboard | Main status/overview screen | `ui/tui/screens/dashboard.py` | TASK-040 | new file | Widget-level tests if state logic exists; otherwise manual verification | `feat: add dashboard screen` |
| TASK-042 | Network information | Discovery/`NetworkContext` display screen | `ui/tui/screens/network_info.py` | TASK-040, TASK-013 | new file | Same as TASK-041 | `feat: add network information screen` |
| TASK-043 | Route visualization | Route/hop display screen | `ui/tui/screens/route.py` | TASK-040, TASK-021 | new file | Same as TASK-041 | `feat: add route visualization screen` |
| TASK-044 | Diagnostics UI | Diagnosis/evidence display screen | `ui/tui/screens/diagnostics.py` | TASK-040, TASK-026 | new file | Same as TASK-041 | `feat: add diagnostics screen` |
| TASK-045 | History UI | Historical measurements/incidents screen | `ui/tui/screens/history.py` | TASK-040, TASK-031 | new file | Same as TASK-041 | `feat: add history screen` |
| TASK-046 | Services UI | Service list/status screen | `ui/tui/screens/services.py` | TASK-040, TASK-034 | new file | Same as TASK-041 | `feat: add services screen` |

## Phase J — Quality

| TASK | Title | Goal | Scope | Depends on | Expected files | Expected tests | Commit suggestion |
|---|---|---|---|---|---|---|---|
| TASK-047 | Unit tests | Fill any coverage gaps left by the per-feature tests above (audit/roadmap review pass, not new features) | `tests/*` | TASK-005 through TASK-046 | various | New/expanded unit tests only | `test: fill unit test coverage gaps` |
| TASK-048 | Integration tests | End-to-end `app` use-case tests with fake adapters/repositories wired together (not real network) | `tests/integration/*` (new) | TASK-035 | new test files | Integration-level tests, still offline via fakes | `test: add end-to-end use-case integration tests` |
| TASK-049 | Cross-platform validation | Manual/CI validation on Windows/Linux/macOS, focused on the two platform-branching adapters (traceroute, discovery) | CI config, manual test notes | TASK-011, TASK-019 | `.github/workflows/*` (new) | Platform-specific smoke tests where CI runners allow | `ci: add cross-platform validation` |
| TASK-050 | Performance/reliability | Timeout/retry tuning, confirm probe timeouts are centrally configurable (TASK-035's config work) | Various adapter files, config | TASK-035, TASK-047 | various | Timing-focused unit tests (mocked delays, not real network latency) | `perf: tune probe timeouts and retry behavior` |

## Phase K — Release

| TASK | Title | Goal | Scope | Depends on | Expected files | Expected tests | Commit suggestion |
|---|---|---|---|---|---|---|---|
| TASK-051 | Documentation | User-facing docs (install, usage, configuration) distinct from the `docs/architecture/` engineering docs this task produces | `docs/usage/*` (new) | TASK-039 | new docs | N/A (docs-only) | `docs: add user-facing usage documentation` |
| TASK-052 | README/screenshots | Update `README.md` with current features, screenshots of the CLI/TUI | `README.md` | TASK-046, TASK-051 | `README.md`, `docs/images/*` | N/A | `docs: update README with current features and screenshots` |
| TASK-053 | Packaging | Verify `pip install`/build artifacts, confirm `pyproject.toml` is release-ready | `pyproject.toml` review, possibly `MANIFEST.in` | TASK-050 | possibly `pyproject.toml` | Build/install smoke test | `build: prepare packaging for release` |
| TASK-054 | CI | Full CI pipeline (lint, test, build) if not already covered by TASK-049 | `.github/workflows/*` | TASK-049, TASK-053 | CI config | N/A (CI itself is the check) | `ci: add full test/build pipeline` |
| TASK-055 | v0.1.0 release | Tag and publish the first release | none (process task) | all of the above | `CHANGELOG.md` entry | N/A | `chore: release v0.1.0` |

---

## Summary

51 tasks (TASK-005 through TASK-055), grouped into 11 phases (Domain Foundations,
Discovery, Probes, Routing, Intelligence & Diagnosis, Persistence, Services, CLI, UI,
Quality, Release), each sized for one focused implementation and one commit. No task
in this document is implemented as part of producing it.

---

## Phase L — Storefront & community surface (added post-release, 2026-11)

Post-release work that does not extend the product: it extends what a
stranger meets first (the repository's front door) — see `adr-017` for the
decision story. Zero product code, zero new dependencies.

| TASK | Title | Goal | Scope | Shipped in |
|---|---|---|---|---|
| TASK-056 | Live demo site | Publish a real `netscope report --html` artifact and a landing page to GitHub Pages — the honesty rule as the demo's selling point | `demo/*` (new), `.github/workflows/pages.yml` (new) | v0.18 |
| TASK-057 | Drift screenshot | Capture the drift verdict table through the real `run_drift_command` path with scripted input windows | `scripts/generate_screenshots.py`, `docs/images/cli-drift.svg` (new) | v0.18 |
| TASK-058 | Security scanning | CodeQL static analysis on push, PR and a weekly schedule, beside ruff and mypy | `.github/workflows/codeql.yml` (new) | v0.18 |
| TASK-059 | Citation & issue forms | CFF citation metadata the Cite button reads; typed YAML issue forms that ask for evidence | `CITATION.cff` (new), `.github/ISSUE_TEMPLATE/*` | v0.18 |
| TASK-060 | The PyPI door | Trusted publishing: a version tag builds the sdist + wheel and lands on PyPI — GitHub's OIDC token, zero secrets in the repo, gated by `HAVE_PYPI_PUBLISHER` until pypi.org says yes | `.github/workflows/publish.yml` (new), the `pypi` environment | v0.19 |
| TASK-061 | The second door | Mirror the demo onto Vercel's edge — the same two files, auto-deployed on every push that touches `demo/**`, three security headers via `vercel.json`, tokens only in Actions secrets, Pages stays canonical | `demo/vercel.json`, `.github/workflows/deploy-demo.yml` (new) | v0.21 |
| TASK-063 | The front desk | `SUPPORT.md` routes each kind of question to its right door — with `netscope doctor` named as the first responder — and the README's Community section points at every standard the repo holds itself to (CoC in v0.22, the rest of the map in v0.23); the tests badge restored to the honest count (1047) | `SUPPORT.md` (new), `README.md` | v0.22–v0.23 |

The door opened in v0.19: `pip install netscope` is the supported install
(`adr-017`'s honest gap, closed). In v0.21 the demo gained a second door
(`adr-019`): same bytes, mirrored onto the edge, so the storefront's first
impression never depends on a single route. In v0.23 the front desk opened
(TASK-063): the community standards complete — every one of them a file in
the repo — and a README section that shows a stranger where they all live.

---

## Phase M — Trust (added post-release, 2026-11)

Work that makes the tool trustworthy on the machine it lands on: every
documented graceful degradation gets a surface that names it, so the sum of
the honest absences is legible. One product feature, still zero new
dependencies.

| TASK | Title | Goal | Scope | Shipped in |
|---|---|---|---|---|
| TASK-062 | The doctor | `netscope doctor` inspects the install itself — config (including silently-ignored keys), database schema era + integrity, gateway detection, ICMP capability, one DNS resolution through the wired probe, GeoIP file age — probes the house, never the road, exits 1 only when the install cannot do its job | `app/doctor.py` (new), `ui/cli.py`, the three completion scripts, the regenerated man page, `persistence/` schema + integrity readers | v0.22 |

---

## Phase N — The audit (added post-release, 2026-12)

A full engineering pass over v0.23: every module read, every suspected defect
reproduced against the real code before it was fixed, every fix pinned by a
regression test (`adr-021`). The pipeline is now tested through the real probe
adapters, the declared dependency floors are installed in CI, and three
backward-compatible features ride along. Zero new runtime dependencies.

| TASK | Title | Goal | Scope | Shipped in |
|---|---|---|---|---|
| TASK-064 | The audit | Fix what the probe-level fakes hid — `check` crashing on every real run, concurrent processes erasing each other's baselines, a corrupt mmdb or a markup-shaped name taking the CLI down, false DNS/TLS failures on Windows, a downgraded schema stamp — and add `prune`, TLS certificate-expiry evidence and `NETSCOPE_HOME` | every layer; `core/targets.py`, `core/tls.py`, `app/concurrency.py`, `app/paths.py`, `ui/output.py` (new); schema v5; the minimum-dependency CI job | v0.24 |

