# Changelog

All notable changes to NetScope are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project
adheres to [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.24.2] — 2026-12-07

- Refusing a database from a newer NetScope no longer switches its journal
  mode. The compatibility check runs before SQLite can modify the file header.
  There is no schema migration in this release.
- Dashboard and evidence-screen refreshes no longer start a second round while
  one is running. Timer ticks are skipped rather than queued; a manual request
  explains that the current round is still in progress. Failed rounds can be
  retried and are not counted as successful readings.
- CI now measures the dashboard along with the rest of the package, enforces a
  90% statement-coverage floor, validates distribution metadata, and installs
  the built wheel in a clean environment outside the checkout.
- The release job now fails if all five upload attempts fail. Bandwidth tests
  use a controlled clock to verify the sampling window independently of machine load.

## [0.24.1] — 2026-12-07

A resource-hygiene patch, found while verifying 0.24.0: NetScope never
closed the database connections it opened, and the test suite opened the
developer's real database. No behavior changes beyond that; no schema
change.

### Fixed

- **Database connections are closed deterministically.** `build_container()`
  opens one SQLite connection per repository -- four per command -- and
  nothing ever closed them: every command, the TUI and any code embedding
  NetScope left them to the garbage collector (Python 3.13 reports exactly
  that as a `ResourceWarning`; the suite printed 125 of them). `Container`
  now has `close()` and is a context manager. The CLI closes it after every
  command (clean exit, error and Ctrl+C alike), including the doctor's
  storage-free fallback. `netscope tui` closes the container the shell
  built once the app has exited; Textual's `run()` returns only after its
  thread workers finish, so no round can still be using a connection, and
  a contract test pins that behavior. When wiring fails part-way, the
  connections already opened are closed before the error propagates.
  Repository `close()` now takes the repository's lock, so it waits for an
  access still running on another thread instead of closing the connection
  under it.
- **The TUI builds its container exactly once.** The first round's worker
  and the dashboard's discovery worker both reach for the lazily built
  container at startup; without a lock each could build, and open the
  database for, a container of its own.
- **The test suite no longer touches your real data directory.** Tests that
  exercised the real `build_container()` opened `~/.netscope/netscope.db`:
  they created it, and stamped the schema version under test on it, which
  an installed release then refuses to open as "written by a newer
  NetScope". `tests/conftest.py` now points `NETSCOPE_HOME` at a throwaway
  directory for the whole session (a test guards the isolation), and every
  connection a test opens is closed when the test ends. The suite runs
  with zero warnings and grew from 1,272 to 1,292 tests.

### Changed

- `CONTRIBUTING.md` states the suite's real run time (about 40 seconds,
  not 2) and the platforms CI actually covers (Linux and Windows; macOS is
  not in the matrix), and documents the test isolation above.

## [0.24.0] — 2026-12-07

The audit. Twenty-three releases built a careful product on a test suite
that never once drove the real probe adapters the way `netscope check`
does -- every pipeline test injected a fake probe that accepted any call.
v0.24 is a full engineering pass over the code that the fakes stood in
for: every finding below was reproduced first, fixed at its root, and
pinned by a regression test. The headline: **`netscope check <host>`
crashed on every real run** with the default check set. Also: one bad
service name bricked `service list` for good; a corrupt GeoLite2 file
took down every command; two concurrent NetScope processes silently
erased each other's learned baselines. The suite grew from 1,047 to
1,272 tests, a new CI job installs every declared dependency floor, and
three backward-compatible features ride along. The schema moves to v5
(one additive index).

### Security

- **The hand-written MMDB reader is hardened against corrupt and hostile
  files**: nesting is capped at 64 levels, pointer-to-pointer chains are
  rejected (illegal per the spec), every payload is bounds-checked,
  integer widths and double/float sizes are validated, the search tree
  must fit in front of the metadata, and every low-level decode failure
  becomes `MMDBFormatError`. Before, a pointer cycle escaped as
  `RecursionError` -- and because every command builds the container, one
  bad file at `~/.netscope/GeoLite2-City.mmdb` crashed all of them,
  contrary to the README's "a corrupt mmdb falls through, never to a
  crash". The official `maxminddb` cross-check still matches byte for byte.
- **Untrusted text is rendered verbatim, never as Rich/Textual markup**:
  service names, targets, paths, exception messages, DNS answers, redirect
  URLs, GeoLite2 names and reverse-DNS hostnames (whoever owns a hop's
  address block chooses its PTR record) are escaped or wrapped in `Text`
  across the CLI and all six TUI screens. Before, `netscope service add
  "x[/]" host` raised `MarkupError` after saving the row, so `service list`
  and `service remove` crashed on every run from then on; `office [vpn]`
  rendered as `office `; `[link=...]` text could emit terminal hyperlinks.
- **CSV exports neutralize formula injection**: text cells beginning with
  `=`, `+`, `-`, `@`, tab or CR are prefixed with an apostrophe (OWASP);
  numeric cells are untouched.

### Fixed

- **`netscope check` and the TCP/TLS checks work at all.** The TCP/TLS
  adapters required a `port` option the service-check pipeline never
  passes, so `check`, `service check` and the TUI's on-demand checks raised
  `TypeError` whenever tcp or tls was enabled -- which the default check set
  always is. The adapters now read the port from the target (`host:8443`,
  `[2001:db8::1]:8443`, URLs) and default to 443; ICMP/DNS get the bare
  host of a service that names a port. New tests drive the real adapters
  with only the socket layer faked.
- **TCP measures connection establishment only**: names are resolved before
  the clock starts (lookup time used to count as TCP latency); resolution
  failures are `dns_failure`, not `unknown`; IPv6-only targets and literals
  are measured (addresses tried IPv4-first, so dual-stack targets read as
  before); the answering address is recorded (`extra["address"]`).
- **No false TLS failures on Windows**: the TLS check trusts the system
  store *plus* certifi -- Python on Windows only sees roots already present
  locally, so healthy servers failed with `CERTIFICATE_VERIFY_FAILED` while
  the HTTP check (httpx/certifi) succeeded against the same host. The
  handshake clock no longer includes building the context.
- **No false DNS timeouts**: the DNS probe walks the configured nameservers
  in order instead of trying only the first; a dead virtual-adapter
  resolver (here: WSL/Hyper-V's 172.18.0.2) no longer fails every DNS check.
  Unresponsive servers are kept as evidence; NXDOMAIN is never retried
  elsewhere; a host with no resolver configuration is a failed check, not
  a crash.
- **ICMP never fabricates readings**: jitter is `None` (not `0.0`) with
  fewer than two replies, and RTT bounds are `None` with no reply -- the
  placeholders used to be learned into the jitter baseline. Unresolvable
  and invalid ping/traceroute targets are classified `dns_failure`.
- **Geo/ASN enrichment** resolves the host of `host:port` and URL targets
  (TCP/TLS/HTTP rows never got geography) and no longer crashes `check` on
  an invalid hostname (`UnicodeEncodeError`).
- **Concurrent processes no longer erase each other's baselines.** Every
  round persisted with `save()`, which deletes all baseline rows and
  re-inserts one process's in-memory copy; a monitor's learning vanished
  whenever a concurrent check saved. Rounds now `merge()` only what they
  observed -- an exact parallel-Welford combination inside a
  `BEGIN IMMEDIATE` transaction (`MetricBaseline.merge`,
  `BaselineRepository.merge`).
- **The schema stamp only moves forward**: opening a database from a newer
  release re-stamped it as v4; it is now refused, untouched, with an
  "upgrade netscope" message. Every database-open failure (unwritable
  directory, corrupt file, future schema) is one clean line (exit 2), and
  `netscope doctor` still runs and reports it as a failure row.
- **TUI dashboard rounds are recorded in the measurement log**, like the
  CLI's -- they were learned into the baseline but never logged.
- **`netscope history` no longer merges consecutive monitor rounds**: at
  the default 30-second interval two rounds sat inside the 120-second
  grouping window and were scored as one.
- **CLI robustness**: numeric options are validated by the parser
  (`--limit 0`, `--days 0`, `--seconds 0` and `--interval -1` were
  tracebacks); config values are type- and range-checked with every
  problem named at once (an unparsable config crashed every command,
  `doctor` included); exports are written atomically (temp file + rename,
  the textfile-collector contract `report --prometheus` is advertised
  for) and a write failure is one clean line; Ctrl+C exits 130.
- **The monitor survives an unwritable log**: a failed save prints one
  line and the loop continues (it used to end with a traceback). File
  databases use write-ahead logging, so a long `report` read no longer
  blocks the monitor's writes ("database is locked").
- **Reverse-DNS enrichment honours its deadline**: `timeout=0.3` used to
  return after 3.0 s with one hung lookup; it now returns at the deadline.
- **Gateway detection follows the OS's choice**: Linux honours route
  flags, mask and metric; Windows picks the lowest-metric active route,
  ignores persistent routes without relying on translated section headers,
  and decodes `route print` leniently (a localized code page could raise
  `UnicodeDecodeError`).
- **The Windows loopback interface is recognized** (psutil reports no
  flags there).
- **Scoring/diagnosis**: a value below a zero-variance baseline's mean is
  an improvement, never a failure. **Drift**: growth from a zero older
  median (LAN jitter 0.0 → 20 ms) is degrading, not stable.
- **Smaller fixes**: the TUI hint now prints `pip install netscope[tui]`
  with its brackets; explanations round readings to one decimal; TUI
  workers report failures on screen instead of exiting the app.
- **Dependencies**: the `tui` extra's floor is `textual>=6.0.0` -- textual
  1.0–5.3 break the dashboard's screen navigation (bisected; reproduced on
  the unmodified v0.23 code).

### Added

- **`netscope prune --older-than DAYS [--dry-run] [--vacuum] [--json]`** —
  explicit, opt-in data retention: deletes measurements and route
  snapshots older than the window; learned baselines and saved services
  are never touched; `--vacuum` returns the space to the disk (654,540
  rows removed and 195.6 MB → 65.5 MB in 5.4 s on a million-row log).
- **TLS certificate-expiry evidence** — `cert_not_after`,
  `cert_days_left`, `cert_issuer` from the certificate the handshake
  verified; `check` warns when a certificate is within 14 days of expiry.
- **`NETSCOPE_HOME`** — one environment variable relocates the config,
  database and lookup files (containers, CI, separate profiles); `doctor`
  names the data directory in use.
- **A minimum-dependency CI job** installs every declared floor on
  Python 3.11 (`.github/constraints-min.txt`) and runs the suite.

### Performance

- **A round's independent probes run side by side** (`app/concurrency.py`,
  the composition root's `round_concurrency` policy): `netscope diagnose`
  measured 17.8 s → 12.5 s on a network with one unreachable target.
- **Schema v5 indexes newest-first reads**: `latest(200)` (history, TUI
  history/services) 2,752 ms → 4.7 ms on a million-row log (~3 months of a
  30-second monitor); `targets()` 220 ms → 0.4 ms via a loose index scan.
  The v4 → v5 migration is one additive `CREATE INDEX` (1.3 s once on that
  log).
- **Incident evidence is bounded** to one entry per metric: a day-long
  incident retained 17,268 evidence objects and cost 18.9 ms per round;
  now 6 objects and 0.01 ms.
- The test suite is fully offline again (a resolver test performed a live
  reverse-DNS lookup).

### Changed

- `BaselineRepository` (port and SQLite implementation) gains `merge()`;
  the app layer persists learning through it. `save()` keeps its
  documented mirror semantics.
- The database uses WAL journaling (`-wal`/`-shm` companion files appear
  next to `netscope.db`).
- Exit codes: usage, configuration and unusable-database errors exit 2;
  an export write failure exits 1; Ctrl+C exits 130.
- Correction: the v0.24 schema-v5 commit message described the
  million-row benchmark log as "~8 months" of monitoring; it is ~3 months
  (87 days at 30-second rounds). The measured timings are unaffected.

## [0.23.0] — 2026-11-29

The front desk. The storefront got its doors in v0.18–v0.21 and its doctor
in v0.22; what it never had was a map for the stranger standing in the hall
wondering where to knock. v0.23 completes the community surface:
`SUPPORT.md` routes each kind of question to its right door -- with the
doctor named as the first responder, because most "NetScope is broken"
reports are the install, not the network -- and the README's new Community
section points at every standard the repo holds itself to, written down in
the repo rather than paraphrased somewhere else. Zero product code, zero
new dependencies -- the fourteenth consecutive release.

### Added

- **`SUPPORT.md`**: the front desk's own map. `netscope doctor` leads it
  (its verdict answers half the questions any bug report gets asked in
  follow-up), the docs and ADRs worth reading first are named, a table
  routes each kind of question to its door -- Discussions · Q&A for
  setup, Show and tell for what you built on top, the typed issue forms
  for bugs and features, security reports privately per `adr-018`'s
  convention -- and the scope line says what the tool does not do: it
  measures and diagnoses, it does not fix networks, and the complaint
  about the evening slowdown goes to the ISP, with the tables attached.
- **The README's Community section**: the front door now shows where the
  standards live -- help, bugs, contributing, the Code of Conduct,
  security, citation, the Sponsor button -- every one of them a file in
  the repo, one click from the README that points at it.

### Fixed

- **The tests badge drifted again**: the doctor's platform-pin tests (the
  Windows runners' catch, landed after the v0.22 tag was cut) pushed the
  real count to 1047 while the badge and the Development section still
  said 1046 -- the same honest number, caught and kept honest within the
  day.

## [0.22.0] — 2026-11-29

The doctor. Every diagnostic tool eventually gets asked the same question
by its own user -- *is it you, or is it me?* -- and until now NetScope
could only answer about the network. v0.22 turns the question around:
`netscope doctor` inspects the install itself -- the config file
(including the typo'd keys the loader silently ignores), the database's
schema era and integrity, gateway detection, the process's ICMP
privilege, one DNS resolution through the wired probe, and the optional
GeoIP files' age -- so "is it me?" has an answer that cites its rows.
The doctor probes the house, never the road (`adr-020`): its verdicts
are about the tool's install, never the network's health, and an
offline resolver is a warning because being offline is a real state a
doctor must not punish. The exit code exists for setup scripts: 0
unless the install cannot do its job, 1 only on a failure a warning
must never become -- `adr-018`'s convention, pointed at the tool itself.
Zero new dependencies -- the thirteenth consecutive release.

### Added

- **`netscope doctor [--json]`**: seven checks, one table, one honest
  word. `environment` (version, Python, platform), `config` (re-reads
  the file the loader consumed -- unknown keys named as the silently
  ignored mistakes they are; unparsable TOML fails the run),
  `database` (schema era vs. the code's own + `PRAGMA quick_check`),
  `gateway` (what diagnose would probe, config first then the OS,
  sourced in the detail), `icmp` (raw-socket privilege, without
  sending a packet; Windows answered directly), `dns` (one real
  resolution through the wired probe), `geoip` (the optional files,
  age cited, MaxMind's 30-day rhythm the warn bar). `--json` carries
  the canonical machine shape (`checks[].name/status/detail`).
- **Phase M in the roadmap (TASK-062)**: trust work -- every documented
  graceful degradation gets a surface that names it.
- **ADR-020**: the decision story -- why the doctor re-reads a file the
  process already parsed, why "optional and absent" is healthy, why
  warnings never take the exit code.
- **The completions and the man page follow the surface**: the three
  hand-written scripts learn `doctor` (the pin tests enforce it), and
  `docs/netscope.1` is regenerated from the live parser -- it cannot
  drift because it *is* the CLI.
- **`persistence` gains two public readers** (`schema_version()`,
  `integrity()`): nothing outside persistence ever touches a
  connection, the doctor included.

### Fixed

- The tests badge still said **1000** -- the number it was set to when
  v0.19 made it count passes, not skips; v0.20's thirteen alarm tests
  pushed the real count to 1013 and the badge never heard about it. The
  doctor's 33 make it **1046**, and the badge and the Development
  section now say so -- the honest number, kept honest.
- **The Windows CI runners caught the doctor's one remaining ambient
  dependency: the platform itself was read instead of injected** --
  `adr-020`'s own contract, violated by its first draft. Fixed minutes
  after the tag: `platform_name` is an argument like the clock and the
  gateway, the Windows branch of the icmp check keys on it, and the
  Windows wording has its own test that pins the platform and proves
  the socket question is never asked. The product's answers were
  already right on both platforms; the tests were not platform-neutral.

## [0.21.0] — 2026-11-29

The second door. TASK-056 put the demo on GitHub Pages and called it the
storefront's front door (`adr-017`) -- but a front door is a single point
of presentation failure: one CDN, one route, whatever edge node github.io
hands a stranger that day. v0.21 mirrors the demo onto Vercel's edge -- the
same two files, no fork of the content, no second source of truth -- and
wires the mirror to follow `main` automatically on every push that touches
`demo/**`. The whole wave is storefront again: zero product code, zero new
Python dependencies -- the twelfth consecutive release.

### Added

- **`demo/vercel.json`**: the mirror's entire configuration -- `cleanUrls`
  (so `report.html` also answers at `/report`), `trailingSlash: false`,
  and three security headers (`nosniff`, `DENY` framing,
  `strict-origin-when-cross-origin`) on everything. No build command, no
  framework preset: static files served exactly as committed.
- **`.github/workflows/deploy-demo.yml`**: the demo follows `main` -- on
  every push touching `demo/**` (or on demand via `workflow_dispatch`) it
  deploys the `demo/` directory with the vercel CLI, reading
  `VERCEL_TOKEN` / `VERCEL_ORG_ID` / `VERCEL_PROJECT_ID` from Actions
  secrets; a concurrency group collapses a push burst into the newest
  deploy instead of queueing a train. Token permissions capped at
  `contents: read`, like every other workflow here (`adr-019`).
- **ADR-019 and TASK-061**: the decision story and its roadmap row -- one
  artifact, two doors; Pages stays canonical; the mirror exists so the
  canonical door is not the only one; the secrets belong to the deployer,
  not the product.

### Fixed

- The Development section's `make test` line counted the two opt-in
  crosscheck skips too; the badge already said 1000, and now the section
  under it says the same. The honest number, everywhere.

### Dependencies

- Three dependabot bumps on the Pages pipeline, merged on sight:
  `actions/configure-pages` v6, `actions/upload-pages-artifact` v5,
  `actions/deploy-pages` v5.

## [0.20.0] — 2026-11-20

The night shift. The roadmap reserved exactly one item after the storefront
-- "a scheduled watch loop that evaluates drift verdicts on every round and
raises threshold-crossing alerts with an exit code a scheduler or CI job
can act on (the cron line exists since v0.17; the alarm is the missing
piece)" -- and v0.20 builds it: the drift watch's degrading boundary becomes
an exit code, and the monitor loop learns to re-ask the watch every N
rounds, one honest line per boundary crossing. The alarm owns no
notification stack and no thresholds of its own: the scheduler stays the
notifier (the exit code composes with every one of them), and the verdict
word is core's, read at the boundary (`adr-018`). Zero new dependencies --
the eleventh release in a row.

### Added

- **`netscope drift --fail-on-degrading`**: exit **1** when the overall
  verdict is degrading, **0** when it asks nothing of the reader -- stable,
  improving, and the honest "not enough data" (a coverage finding is not a
  failure, the convention `history` set). `--json` honors the flag too. A
  cron line, a systemd timer or a CI job can now act on the watch's one
  answer without parsing styled output.
- **`netscope monitor --drift-every N`**: the night shift in the loop --
  every Nth round the drift watch is re-asked for every target the round
  measured (a plain SQLite read behind `run_drift_analysis`, no new probes,
  no threads), and a per-target `DriftAlarmSession` (app/monitoring.py,
  beside the incident state machine it mirrors) turns the verdict stream
  into transitions: `⚠ drift alarm RAISED` with the evidence sentences on
  the first degrading verdict -- including the first evaluation against an
  already-rotting history, where silence would hide the leak -- a dim
  ongoing line while it stays, `✓ drift alarm CLEARED` when it recovers.
- **`netscope monitor --fail-on-drift`**: exit 1 when an alarm is still
  active when monitoring stops, for a supervisor that acts without parsing
  output; the parser rejects it without `--drift-every` (an alarm about a
  watch that is never asked can never be active). Without the flag the
  monitor's exit contract is unchanged: 0 after a normal run, Ctrl+C
  included.
- **ADR-018** (`docs/architecture/adr-018-the-night-shift.md`): why the
  exit code is the alarm, why there is no webhook door, why transitions and
  not state lines.

### Notes

- 1013 tests in the suite passing outright, 2 skipped in CI (the opt-in
  `maxminddb` crosscheck; 13 new across the alarm session, the drift exit
  code and the monitor loop), ruff clean, mypy clean, shell completions and
  the man page regenerated in the same commit as the flags they pin. Zero
  new dependencies -- the eleventh release in a row.

## [0.19.0] — 2026-11-20

The door opens. `adr-017` wrote the honest gap down — the only door a
package needs is PyPI, and NetScope's was a 404 — and this release
builds it: a `publish` workflow that rides GitHub's OIDC token
(trusted publishing, zero tokens in the repository), mirrored by a
one-time pending-publisher registration on pypi.org. The job is
guarded by a repo variable, so it stays skipped — never red — until
PyPI says yes; flip `HAVE_PYPI_PUBLISHER`, push the tag, and
`pip install netscope` becomes real. One product fix rides along — the
TLS floor — and still zero new dependencies: the eleventh release in a
row.

### Added

- **`publish` workflow** (`.github/workflows/publish.yml`): on a
  version tag it builds the sdist + wheel and uploads them to PyPI via
  trusted publishing — GitHub proves the workflow's identity to PyPI
  with a short-lived OIDC token minted for the `pypi` environment, and
  no long-lived secret is ever stored in the repository. Until the
  pending publisher is registered on pypi.org the job sits behind the
  `HAVE_PYPI_PUBLISHER` repo variable and skips — a door that cannot
  burn red while its other half is missing.
- **The sponsor button** (`.github/FUNDING.yml`): everything here is
  free, local and open; funding just keeps the maintainer measuring.

### Fixed

- **All seven CodeQL alerts resolved** (`012ba37`): the TLS probe pins an
  explicit TLS 1.2 minimum on its default client context instead of
  trusting the OpenSSL build default (`py/insecure-protocol`), and the
  six host assertions across the CLI and TUI tests switch from raw
  substring containment to word-boundary matching
  (`py/incomplete-url-substring-sanitization`) so a host token cannot
  match inside a larger URL.
- The drift suite's seeded samples now derive their clock from the same
  injected `now` the drift windows use — seed and window age together,
  and the suite stays date-immune (the same lesson the report tests
  taught in v0.15).
- The CI workflow's GitHub token is capped at `contents: read` like
  the other three workflows — least privilege across the board.
- The Pages deploy's checkout moves to v7, matching every other
  workflow's action pin.
- The tests badge counted the suite (1002) instead of the passes —
  running `make test` prints 1000 passed with 2 opt-in skips, and the
  badge now says the honest number.

## [0.18.0] — 2026-11-20

The storefront. The tool has been feature-complete for four releases in a
row; what this release builds is the surface a stranger meets first — the
repository itself (`adr-017`). Everything here is documentation, community
plumbing and CI: zero product code, zero new dependencies, the tenth release
in a row.

### Added

- **A live sample report on GitHub Pages** (`demo/`, `.github/workflows/pages.yml`): a
  landing page that links a real `netscope report --html` artifact generated
  on a locked-down VM — no ICMP raw sockets, proxied egress — and says so
  plainly: half the probes genuinely fail there, the failures stay in the
  report as evidence, and the score answers honestly. The demo is honest on
  purpose; a faked "healthy" report would contradict the product's own core
  rule. Product and code are one click apart.
- **`docs/images/cli-drift.svg`** — the drift watch verdict table captured
  through the real `run_drift_command` path: the committed
  `scripts/generate_screenshots.py` seeds two plausible history windows
  (a line that quietly rots) into a throwaway SQLite repository, and the
  shipped command renders the verdict — latency +66%, loss +2.5pp,
  jitter +153%, throughput −22%, overall degrading. The README's drift
  section now shows the watch actually firing, not just describing it.
- **CodeQL static security analysis** (`.github/workflows/codeql.yml`):
  every push, every PR, and a weekly schedule. The repo that judges a
  network's honesty also scans its own code.
- **`CITATION.cff`** — citation metadata the GitHub "Cite this repository"
  button reads: version-pinned, released with the project, so research and
  teaching can cite the tool properly.
- **Typed YAML issue forms** (`bug_report.yml`, `feature_request.yml`): bug
  reports now ask for the exact command, the output (`--json` is gold) and
  `netscope --version` up front; feature ideas ask for the problem before
  the design. Evidence-first, like the tool itself. The old markdown
  templates are retired.
- **Discussions** are open for questions, verdict readings and shared
  reports — linked from the issue-form chooser so questions don't become
  bugs.

### Fixed

- The README's install section pointed at `pip install netscope` — a
  package that does not exist on PyPI, a 404 as the project's first
  impression. The supported source path is documented instead until a PyPI
  door actually opens.
- The tests badge said 1000; the suite has 1002 (the badge and the
  Development section now agree with reality).

## [0.17.0] — 2026-11-18

The readings travel. The post-TASK-046 roadmap reserved exactly one item --
"export formats beyond markdown/JSON/HTML" -- and v0.17 closes it with two
plain-text exits for the same local log (`adr-016`): a CSV door for the
spreadsheet and a Prometheus text-exposition door for the scraper. Zero new
dependencies, the ninth release in a row.

### Added

- **`netscope history --csv FILE`** (`app/reports.py` `history_rounds_csv`,
  `ui/cli.py`): one row per stored measurement, the owning round's timestamp
  and score denormalized onto every row -- the log stores measurements flat,
  so the round is the grouping key a spreadsheet needs on each line, not a
  separate table. The `csv` module owns quoting (an error message with
  commas arrives in its cell intact); explicit UTF-8 and `newline=""` for
  the same Windows-console reason every other exported file obeys. An empty
  log writes a header-only file and says so.
- **`netscope report --csv FILE`** (`evidence_report_csv`): the evidence
  tables flattened to one row per SHOWN reading -- the same
  `REPORT_ROWS_PER_TARGET` slice the markdown and HTML tables render,
  chronological within each target -- with the row's own persisted geo/asn
  enrichment unfolded onto scalar columns (`city`, `country`, `distance_km`,
  `asn`, `organization`), never re-looked-up at export time. Failures ride
  along as rows; a failed reading is evidence too. The truncation the human
  formats disclose in prose is disclosed on the command's confirmation line
  -- a CSV is data and carries no prose of its own.
- **`netscope report --prometheus FILE`** (`evidence_report_prometheus`):
  the text exposition format, the dialect the node_exporter textfile
  collector reads -- `netscope report --prometheus
  /var/lib/node_exporter/netscope.prom` on a cron turns the same log the
  dashboards read into series any Prometheus can scrape, with NetScope
  never opening a port. Gauge families in one fixed order: report totals
  (`netscope_report_measurements/failures/targets/mean_score`), per-target
  aggregates (`netscope_target_measurements/failures/mean_latency_ms`),
  and the latest successful reading per check
  (`netscope_check_latency_ms/jitter_ms/packet_loss_pct` with
  `target`/`check` labels). Label values go through the spec's escaping;
  a non-finite sample omits its series instead of poisoning the file.
- **Honesty rules, machine-format edition**: an absent reading is an EMPTY
  CSV cell -- never a fabricated 0 and never the human `--` a spreadsheet
  would coerce; an absent fact omits its Prometheus SERIES (HELP and TYPE
  included) instead of emitting zeros, and an unscored window omits
  `netscope_report_mean_score` -- the report totals are the one deliberate
  exception, because `measurements 0` over an empty window is a proven
  fact, not a fabrication.
- **One primary rendering per invocation**: `--csv` and `--prometheus` are
  ignored under `--json`, exactly like `--html` before them; the file
  exports coexist with each other and with the stdout markdown (one command
  test writes all three at once). The man page (regenerated) and all three
  completion scripts carry the new flags through their existing sync tests.

### Notes

- 1,000 tests passed (2 skipped, the opt-in maxminddb crosscheck), 23 of
  them new: renderer contracts (columns, denormalization, quoting, the
  empty-log header), the latest-per-check selection, label escaping per
  the exposition spec, series omission, truncation disclosure through the
  confirmation line, argparser/completions/man-page sync.
- `ruff check`, `ruff format --check`, `mypy src` -- all clean.
- Zero new dependencies -- the ninth release in a row; the text exposition
  format is lines of text and we already speak lines of text.

## [0.16.0] — 2026-11-17

The evidence reaches the TUI. GeoLite2 facts have had a complete CLI
story since v0.12 and v0.14 -- place and distance in the check detail,
ownership on every route hop, geography sections in both evidence
reports -- but the TUI, the surface people stare at for half an hour,
never received the memo: its route table showed a bare AS number where
the CLI shows "AS13335 Cloudflare, Inc.", its dashboard had nowhere to
say where a slow target actually lives, and its network screen knew
your interfaces but not whose road you were on. Worse, the TUI's lazy
container build never received the loaded config at all -- `netscope
tui` wired enrichment from default guesses while every command read
config.toml. v0.16 closes that gap at every layer (`adr-015`).

### Added

- **The TUI shell wires its container from the loaded config**
  (`ui/cli.py`, `ui/tui/app.py`): `run_tui_command` loads config.toml
  exactly like every other command and hands it to `NetScopeTUI`; the
  shell's lazy `build_container` call passes the shell's own config
  through. The geo database path, the user's home, the ASN source --
  the TUI now reads the same config every command does.
- **The dashboard's checks table gains the Where column**
  (`ui/tui/screens/dashboard.py`): the place (the shared
  `geo_place_label` wording the evidence reports use), the distance
  from home when the geo pass computed one, the AS number when
  ownership was resolved -- all read from the measurement's canonical
  `extra` block, never re-looked-up in the UI; rows the enrichment
  never reached render an honest dash. The organization's name
  deliberately stays off the compact cell -- the reports and `--json`
  carry the name; the table keeps the number that fits a glance.
- **The route screen names the network and the country**
  (`ui/tui/screens/route.py`): the hops table's ASN column becomes
  the Network column with the SAME wording the CLI's shared route
  table renders -- the operating organization's name after the AS
  number when the source can name one, the bare number when it cannot
  -- plus the Country column. A hop no longer loses its ownership and
  its place by moving from the CLI to the TUI.
- **The network screen answers where am I and whose road am I on**
  (`ui/tui/screens/network.py`): a "Your line" block joins the
  context card -- config's `home_ip` looked up in the same wired
  GeoLite2-City and GeoLite2-ASN databases, rendered with the shared
  `geo_summary`/`asn_summary` wording, database-age disclosures
  included (two editions, two ages; the EULA's aging notice travels
  with each). Every absence degrades to one honest dim line: no home
  configured, home coordinates without a `home_ip`, no database
  wired, an address the database does not know, a database that fails
  to answer -- never a crash, never a fabricated place. The lookups
  run on a background worker of their own (mmdb reads can block) and
  `r` re-asks them together with the discovery.

### Notes

- 979 tests in the suite, 977 passing outright and 2 skipped in CI
  (the opt-in `maxminddb` crosscheck; 7 new across shell wiring,
  dashboard, route and the network screen), ruff clean, mypy clean.
  Zero new dependencies -- the eighth release in a row (decision
  record: `docs/architecture/adr-015-tui-evidence-parity.md`).

## [0.15.0] — 2026-11-16

The drift watch: NetScope finally watches the TREND. Every judgment the
tool made until now compares a single sweep against the learned
baseline -- and that design has one structural blind spot: the baseline
is a trailing average of the very measurements it judges. If the line
quietly rots -- an ISP's peering degrading week over week, an aging
router, a resolver that decays by a millisecond a day -- every
individual sweep still reads "excellent", because the baseline rots
with it. No threshold ever fires. Nothing was watching the slow leak.
v0.15 adds the complementary lens and it needs no baseline at all: the
stored measurement log is split into two adjacent same-length windows,
each vital is aggregated per window with a robust statistic, and the
windows are compared against each other (`adr-014`).

### Added

- **`netscope drift <target> [--days N]`** (`core/drift.py`,
  `app/use_cases.py`, `ui/cli.py`): the recent window (default 7 days)
  against the same-length window before it, four vitals side by side --
  latency, packet loss, jitter (the three baseline-relative pillars)
  and download throughput -- each with its own window statistic, its
  own change and a verdict: stable / degrading / improving / not
  enough data, plus the report-level verdict and the evidence
  sentences that cite their numbers.
- **Median for latency, jitter and throughput; mean for loss** -- the
  one deliberate asymmetry: a window is a population of sweeps and a
  few congested sweeps must not move it (the same robustness the speed
  command's own "median Mbps" convention chose), while loss readings
  are almost always 0.0 with spikes -- a median would read 0.0 for
  every window ever, so the mean carries "how often it actually
  dropped".
- **Thresholds borrowed, none invented twice**: a window with fewer
  than 5 usable readings has no opinion -- the exact maturity
  `MetricBaseline.deviation_sigma()` demands and scoring/diagnosis
  reuse; the throughput band is `THROUGHPUT_VERDICT_BAND_PCT` (15%),
  the same percentage at which a speed test is already called
  slower/faster than usual; latency and jitter need BOTH a relative
  and an absolute move (25% & 5ms, 30% & 1.5ms) because a purely
  relative rule cries wolf on small medians; loss is purely absolute
  (2 percentage points) because relative change from a 0.2% floor is
  meaningless.
- **Degradation outranks improvement in the overall verdict** -- a
  watch that averaged a leaking latency against a healing jitter into
  "stable" would have missed its own point.
- **`--json` payload** with the canonical shape: window boundaries
  (inclusive both ends, the repository's own semantics), per-vital
  statistics, sample counts (coverage is evidence too), signed changes,
  the machine verdict words and every evidence sentence.
- **The `until`-clock fix this release surfaced**: the three
  `run_report_command` tests seeded fixed-date rows but relied on
  wall-clock coincidence -- nine days after the release that seeded
  them, the rows aged out of the default 7-day window and the tests
  started failing. `run_report_command` now passes through
  `build_evidence_report`'s own injectable `until`, and the tests pin
  the clock the same way the use-case tests always have: seed dates
  and window end must age TOGETHER.

### Notes

- 970 tests in the suite, 968 passing outright and 2 skipped in CI (the
  opt-in `maxminddb` crosscheck; 29 new across drift/use-case/CLI),
  ruff clean, mypy clean. Zero new dependencies -- the seventh release
  in a row (decision record: `docs/architecture/adr-014-drift-watch.md`).

## [0.14.0] — 2026-11-13

The "whose road is it" release: ownership enrichment completes the
pair. TASK-022 could say the NUMBER -- "AS13335" -- but explicitly
declined the NAME: no reliable, license-clean, dependency-free source
for organization names existed in its scope, and `RouteHop.organization`
has documented itself as lookup-ready-but-empty ever since TASK-020.
v0.12's hand-written mmdb reader was built adapter-agnostic on purpose;
this release points it at GeoLite2-ASN, the edition whose records carry
both the number and the operator's name. One reader, two databases,
one story -- and **zero new dependencies** again, the sixth release in
a row (decision record: `docs/architecture/adr-013-asn-strategy.md`).

### Added

- **`AsnLookup` port and the shared record** (`core/ports.py`,
  `core/asn.py`): `lookup(ip) -> AsnInfo | None` -- number, optional
  organization, matched prefix, and the same disclosure fields
  `GeoInfo` carries (`db_type`, `db_age_days`, `stale_db`, borrowing
  `core.geo`'s 30-day policy so both GeoLite2 editions age on one
  rhythm). `asn_extra()` defines the canonical `extra["asn"]` payload,
  the exact discipline `geo_extra()` set in v0.12.
- **GeoLite2-ASN through the same reader** (`adapters/geoip.py`):
  `MaxMindAsnLookup` reads the user's own
  `~/.netscope/GeoLite2-ASN.mmdb` -- the TASK-022 text table migrates
  onto the shared record as the number-only fallback
  (`organization=None`, honestly bare -- a "prefix, whitespace, ASN"
  file cannot name anything and never pretends to).
- **The composition root prefers the richer source**
  (`app/container.py`, `config.toml` `asn_db_path`): the mmdb edition
  wins when present; a corrupt mmdb falls THROUGH to the text table
  (broken names must not cost the numbers); missing everything wires
  None and routes render without ownership -- the normal state, never
  an error.
- **`RouteHop.organization` is finally live** (`app/use_cases.py`):
  `_enrich_snapshot` fills the field TASK-020 reserved, and target
  checks carry ownership in `extra["asn"]` (reusing the geo pass's
  resolved IP -- one resolution per fact per round).
- **Visible everywhere the evidence is**: `netscope route`'s table
  gains the Network column -- "AS13335 Cloudflare, Inc." when the
  source can name the operator, the bare number when it cannot; the
  check detail's evidence column carries the same `asn_summary`
  wording; the evidence reports (markdown and `--html`) grow a
  "Geography and ownership" section; and every `--json` payload
  surfaces `extra.asn` plus the per-hop `organization` field that has
  serialized as `null` since v0.2.

### Notes

- 941 tests in the suite, 939 passing outright and 2 skipped in CI (the
  opt-in `maxminddb` crosscheck; 39 new across asn/lookups/geoip/
  container/enrichment/reports/render), ruff clean, mypy clean.
  GeoLite2-ASN is the user's own download under the same EULA discipline
  as City: attribution in `NOTICE`, no redistribution, the same aging
  notice -- setup in [`docs/usage/geoip.md`](docs/usage/geoip.md).
- The legacy `ipasn.dat` table keeps working exactly as before; it
  simply answers without names now, and says so.

## [0.13.0] — 2026-11-13

The "steady hands" release: delay variation has ridden along on every
ICMP sweep since the first one -- icmplib reports it, the CLI table has
shown the column for ages -- but nothing listened. Nothing learned it,
nothing scored it, nothing diagnosed it: a fast, lossless line that
wobbles scored exactly like a steady one. v0.13 makes jitter the third
vital sign, with zero new dependencies and a purely-additive schema
migration (decision record: `docs/architecture/adr-012-jitter-scoring.md`).

### Added

- **Jitter joins the learned baseline** (`core/baseline.py`): a
  `jitter` store on `UserBaseline` with `observe_jitter()`, the same
  Welford treatment latency and packet loss get, deliberately in its
  own store -- the throughput precedent: a jitter number must never
  pose as a latency reading. Persisted Welford-exact in a new
  `jitter_baselines` table (schema v4, additive -- every v3 database
  upgrades in place, nothing rebuilt or moved).
- **The experience score weighs it** (`core/scoring.py`): the third
  baseline-relative pillar, next to latency and loss. 22 ms of
  variation is ordinary on a wobbly line and extraordinary on a steady
  one, and the score now says so. Probe types that never report
  jitter weigh nothing (zero confidence, neutral) -- the same rule
  latency already follows when a probe has no latency reading.
- **Diagnosable** (`core/diagnosis.py` + app wiring):
  `evidence_from_jitter` mirrors the latency/loss evidence ladder,
  and every diagnosis that cites latency now cites a `_jitter` twin --
  the connectivity round (`gateway_jitter`/`dns_jitter`/
  `destination_jitter`) and the check/service flows
  (`service_*_jitter`). A wobble beyond the mature baseline's anomaly
  anchor is WARNING/CRITICAL evidence; a check type without a reading
  is tested-but-zero-confidence, never a fabricated claim.
- **Visible everywhere the evidence is**: the TUI dashboard's checks
  table gains a Jitter column; evidence-report rows carry `jitter_ms`
  in `--json`, and the markdown and HTML per-target tables gain a
  `jitter_ms` column (absent readings stay absent, never zero).

### Notes

- 890 tests passing (21 new across baseline/scoring/diagnosis/
  persistence/schema/reports/TUI), ruff clean, mypy clean. A fresh
  target needs ~5 sweeps before jitter claims anything -- the same
  maturity rule every learned metric follows.
- Scores can move for users with mature baselines: a wobbly line now
  scores below a steady one with identical latency and loss. That is
  the point of the release, not a regression.

## [0.12.0] — 2026-11-12

The "where in the world" release, and the last promise of the route
model kept: TASK-023's distance estimation lands with **zero new
dependencies** -- a hand-written MaxMind DB reader (~250 lines of
stdlib against the public file-format spec), not the `geoip2`/
`maxminddb` libraries the roadmap had provisionally anticipated. The
decision (adr-011) repeats the pyasn lesson on purpose: the reader
compiles nothing, installs everywhere, and stays fully offline-testable
against a spec-exact synthetic fixture writer -- GeoLite2 data itself
is never shipped, fetched, or committed.

### Added

- **`GeoLookup` port** (`core/ports.py`) with `Place`/`GeoInfo` domain
  types, the haversine great-circle distance (`core/geo.py`, IUGG mean
  radius), and the staleness policy: a database older than 30 days --
  the GeoLite2 EULA's monthly refresh rhythm -- stamps `stale_db` and
  surfaces a visible "refresh recommended" notice.
- **Dependency-free mmdb reader** (`adapters/geoip.py`): search tree at
  record sizes 24/28/32, all data types including extended types and
  all four pointer sizes, IPv4-in-IPv6 via the reference readers'
  96-zero-bit entry walk, and the trailing metadata map. Conformance is
  pinned two ways offline: `tests/mmdb_fixture.py` writes real-format
  synthetic databases, and -- when the official `maxminddb` reference
  library happens to be installed locally -- crosscheck tests compare
  both readers' answers on the same bytes (skipped in CI; never a
  dependency).
- **Geo enrichment in every read path**: `check`/`service check`/
  `diagnose` show place, distance and db age in the measurement detail
  and in `--json` (`extra.geo`, flat JSON scalars -- stable keys from
  v0.12); `netscope route` fills each hop's **Country** column (the
  field `RouteHop.country` reserved since TASK-020); `netscope report`
  gains a **Geography** section in both markdown and `--html`, carrying
  the newest geo-aware measurement's recorded facts, never a re-lookup.
- **Home location, never guessed**: config gains `geo_db_path`,
  `home_ip`, `home_latitude`, `home_longitude`. Distance is computed
  only when both sides of the question exist -- explicit coordinates
  win over a `home_ip` lookup in the same database; with neither, the
  target's place still renders and the distance stays absent.
- **EULA compliance by construction** (`NOTICE` now carries the actual
  attribution): the database is always the user's own download at
  `~/.netscope/GeoLite2-City.mmdb` (or `geo_db_path`); a missing or
  corrupt file degrades to no-geo, the same honest-optional posture as
  `ipasn.dat`. Setup is documented end to end in `docs/usage/geoip.md`.

### Notes

- The reader was validated during development against MaxMind's own
  published test databases (GeoLite2-City-Test, decoder DB, IPv4/IPv6
  record-size sets) -- answers match the official library byte for
  byte; those files are used nowhere in the committed suite.
- 869 tests passing (32 format/adapter + 27 wiring/UI), ruff clean,
  mypy clean.

## [0.11.0] — 2026-11-12

The "meet the machine's expectations" release: the diagnostics have been
evidence-grade since v0.5; the shell-level plumbing around them now is
too. The three things every serious CLI ships -- a `--version` flag, tab
completion, and a man page -- added without a single new dependency.

### Added

- **`netscope --version`**: reads package metadata (never a hardcoded
  copy), exits 0 before any subcommand is parsed; an uninstalled raw
  checkout honestly reports `unknown` rather than guessing a number.
- **Shell completions** (`netscope completions bash|zsh|fish`): three
  hand-written scripts printed verbatim to stdout, install paths included
  as comments. They cover every command (including the `service`
  subcommands), every per-command flag, and the five `--checks` values --
  bash completes the last segment of a comma-separated list, so
  `icmp,d<TAB>` works. The command short-circuits before any config read
  or container build, and prints with plain `print()`, never rich -- a
  single ANSI escape would corrupt a sourced script.
- **A man page that cannot drift** (`docs/netscope.1`): rendered from the
  live argparse parser by `scripts/gen_man.py` (`make man`) -- every
  command section, option, positional placeholder, the exit codes, and
  the `~/.netscope` files. Option dashes are roff-escaped (`\-\-json`)
  everywhere, prose included, and the committed page must equal a fresh
  render byte for byte.

### Notes

- The completion scripts are static on purpose: a completion that ran
  `netscope` on every TAB press would be slower than the tool it
  completes. The trade-off is drift, so the tests pin every script to
  the real parser surface -- a future command or flag without a
  completion fails the build.
- Regenerating the man page is part of touching the CLI: `make man`,
  then commit, or the sync test fails. The generated page is
  deterministic (no auto-dates), so two renders never disagree.
- 787 tests passing -- the new surface carries its own offline suite
  (version fallback, script verbatim-ness, ANSI-free output, roff
  escaping, sync).

## [0.10.0] — 2026-11-12

The "hand it to someone who doesn't read terminals" release: the evidence
NetScope collects was locked inside a terminal and a markdown blob. v0.10
gives both a presentation layer -- a sparkline where a column of numbers
used to be, and an HTML report a manager, a customer or an ISP ticket can
actually open -- without adding a single dependency, script or network
fetch. The facts never move: both renderings claim exactly what the
markdown claimed, caps and disclosures included.

### Added

- **Score trend sparkline in `netscope history`** (`ui.render.sparkline`):
  one line of Unicode blocks under the rounds table -- `▁▂▃▄▅▆▇█` -- with
  the series' low and high. Rules it lives by: `None` scores (rounds with
  nothing scorable) are skipped, not flattened to zero; fewer than two
  scorable rounds is not a trend, so nothing prints; and the series
  normalizes to its own min..max, because a sparkline answers "how did it
  move", not "how bad is it".
- **Standalone HTML report** (`evidence_report_html`,
  `netscope report --html FILE`): the full evidence document as one dark,
  self-contained page -- a donut gauge for the mean score, an SVG sparkline
  of the round scores, a per-target latency sparkline, evidence and
  failure tables, and the markdown's honesty notes verbatim. No scripts,
  no external assets, no network calls; explicit UTF-8 (the report carries
  arrows and middle dots, and Windows consoles default to legacy code
  pages). User-controlled text -- targets, error strings -- is HTML-escaped
  on the way in: a hostile hostname renders as text, never as markup.
- **`--html` and `--out` compose**: one invocation can emit both the
  markdown and the HTML artifact; `--json` still short-circuits, as
  documented.

### Notes

- One facts, two fonts: the HTML renderer shares the markdown's constants
  (`REPORT_MAX_ROUNDS`, `REPORT_ROWS_PER_TARGET`, `REPORT_MAX_FAILURES`),
  its omission disclosures ("… N older row(s) omitted"), and its absent
  metric renders as `--`, never zero -- the two documents cannot disagree.
- Self-containment is tested, not promised: the suite asserts the page
  carries no `<script>`, no `<link>`, no `<img>`, and no `src=`/`href=`
  pointing anywhere.
- The sparkline and the SVG trend are presentation-only: no new
  dependency, no charting library -- eight Unicode blocks and two SVG
  primitives do all of it.

## [0.9.0] — 2026-11-11

The "confirm before you report" release: a dropped packet is no longer a
verdict. Every ICMP sweep NetScope runs is four packets wide, and one stray
drop on a busy hop read straight into scoring, the baseline and the diagnosis
as 25% loss -- a property of the link, supposedly, measured exactly once. v0.9
treats partial loss as what it actually is, a suspicion: the sweep is re-run
twice, the rounds merge into one window, and what reaches every downstream
verdict is the confirmed reading, with the story of how it was confirmed
attached.

### Added

- **Loss-confirmation policy** (`core/loss.py`, pure domain): 
  `needs_loss_confirmation` names the exact shape worth a second opinion -- a
  successful sweep reporting loss strictly between 0% and 100%. Total failure
  is a finding, not a suspicion: dead targets never get re-swept. A merged
  window carries a `loss_rounds` marker, so the policy is idempotent -- a
  window can never be confirmed into a window of windows.
- **The window itself** (`merge_loss_rounds`): loss averaged across the sweeps
  (the per-round numbers ride along in `extra["loss_rounds"]`, so nothing
  hides behind the average), latency and jitter averaged over the rounds that
  reported them, success if *any* sweep got an answer, RTT min/max and packet
  counts re-aggregated across the window, and `loss_confirmed` -- true when
  the loss reproduced in any sweep after the first, false when every
  confirmation came back clean: a transient, worth knowing it healed.
- **Orchestration where execution lives** (`run_with_loss_confirmation`,
  app layer): both ICMP call sites -- the diagnose round's gateway and
  public-DNS sweeps, and every service check, saved or ad-hoc -- route
  through it. Confirmation costs nothing until there is something to
  confirm: clean sweeps and dead targets run exactly once, byte for byte the
  pre-0.9 path.
- **One shared verdict in the output** (`format_loss_note`, the route
  memory's one-wording pattern): the measurements table's detail column
  appends `loss confirmed across 3 sweeps` or `loss transient across 3
  sweeps`; `--json`'s `extra` block carries `loss_rounds`,
  `loss_confirmed` and `loss_window_rounds` for machines.

### Notes

- The merged window is what the baseline observes: the running loss baseline
  learns the window average from now on, never the raw first suspicion.
- No configuration knob, deliberately: two extra sweeps is the smallest
  number that separates a stray drop from a live problem, and the policy only
  spends them on lossy sweeps -- confirmation is free exactly when it should
  be.

## [0.8.0] — 2026-11-10

The "route memory" release: `netscope route` finally remembers. The
`route_snapshots`/`route_hops` tables ADR-005 drew into the very first
schema existed since day one -- and sat there dead: no writer, no reader,
every run's churn verdict computed over the single snapshot it had just
produced and then thrown away. v0.8 feeds those tables and reads them back,
so the stability verdict now spans runs: "unchanged across the last 7 runs,
same path since Thursday" is evidence; "stable (single snapshot)" was a
non-verdict.

### Added

- **Route history, persisted** (`RouteRepository`, the third of ADR-005's
  five repository ports to land, after the baseline's and the service
  list's): every `netscope route` run -- and every TUI trace -- appends its
  enriched snapshot to the store. No migration was needed: the tables date
  from schema v1, `SCHEMA_VERSION` stays 3, and a v2-era database opens
  as-is; the first run simply starts filling tables that have been waiting
  since the schema was drawn.
- **Churn across the stored window**: the use case loads the target's most
  recent 20 observations (oldest first -- the exact chronological order
  `analyze_route_churn` compares), analyzes `[*history, this run]`, and only
  then appends the new snapshot -- compare-then-observe, the same ordering
  doctrine v0.4 set for throughput baselines: a run must never contaminate
  its own comparison.
- **Hop-level diffs**: a `RouteChange` now records WHICH hops moved
  (`RouteHopChange`, positionally paired -- the same pairing the signature
  compares, so the diff can never disagree with the verdict). A hop that
  answered last run and timed out this run shows as `→ no reply`, not as a
  generic "changed"; a path that grew or shrank diffs at exactly the
  positions the hop lists disagree.
- **`netscope route` verdicts that mean something**: "first observation --
  future runs compare against this path" replaces the old single-snapshot
  "stable" (a certainty the evidence did not support); "unchanged across the
  last N runs -- same path since <date>"; and "changed vs <date> -- hop K:
  <old> → <new>", with the window's change count beneath it when more than
  one path transition is in the window. `--json`'s `stability` block gains
  `prior_runs`, `window_start`, and a `last_change` object carrying the
  FULL hop diff (the human line caps at three hops; machines get every
  moved position).
- **TUI route screen speaks the same language**: the status tail carries
  the compact verdict ("stable across 5 runs" / "changed vs 11-09 10:00 --
  hop 3: ...") from the same shared renderer the CLI uses -- one wording,
  two densities, no drift.

### Notes

- Verdict honesty is enforced by wording, not just intent: `prior_runs == 0`
  (a first observation, or no repository wired) can never print "stable" --
  `route_stability_summary` reserves that word for windows that actually
  contain more than one observation.
- Graceful degradation, v0.7 doctrine: no `RouteRepository` wired -> v0.7's
  single-snapshot behavior, byte for byte, and nothing is stored (an
  automatic observation is not a user-issued save -- there is nothing to
  refuse to lose, unlike the curated service list's explicit writes).
- Lookup enrichment stays outside the comparison: `signature()` is
  address-derived, so an ASN database or reverse-DNS refresh alone can
  never register as a route change -- the guarantee
  `tests/test_routing.py::test_churn_detection_is_unaffected_by_asn_organization_country_changes`
  has pinned since v0.2, now load-bearing for persisted history.

## [0.7.0] — 2026-11-09

The "services that stick" release: the curated service list finally has a
home. v0.6's services board could only show what the log already held;
v0.7 closes TASK-032's storage half -- a service you care about is on the
board before it has any evidence.

### Added

- **Saved services, persisted** (TASK-032's storage half): schema v3 adds
  the `services` table -- keyed by the user-supplied name, one row per
  curated service -- and `ServiceRepository` implements the port ADR-005
  has promised since the schema was first drawn (the second of the five
  expected repository ports to land, after the baseline's). The v2 -> v3
  migration is purely additive: a v2 database opens under v3 with every
  pre-existing row untouched.
- **`netscope service add/list/remove/check`**: save (or update) a
  service by name; list the saved list exactly as persisted, alphabetical
  by name; remove by exact name -- removing a typo'd name says so and
  lists what *is* saved, never a silent success; and run a saved
  service's own curated checks through the same pipeline and
  presentation as `netscope check`, persisting to the same log.
- **Saved services pinned on the TUI board** (`netscope tui`, `s`): a
  curated entry appears on the services screen *before* its first check
  -- dashes for never-measured cells, "never" for last seen -- and a
  host that is both saved and logged shows once, not twice. The board's
  input gains a second grammar: `name host` saves through the same use
  case as `netscope service add` (the host is the last word; hosts never
  contain spaces).
- **`check_service`** use case: the saved-service form of `check_target`
  (which is now a thin wrapper over it) -- an unsaved check IS a one-off
  Service per the domain model; v0.7 is what makes the distinction real.

### Notes

- Upsert, not replace: saving over an existing name uses
  `ON CONFLICT DO UPDATE`, touching exactly the two columns a Service
  actually carries -- never the delete-then-insert of `INSERT OR
  REPLACE`, which would reset anything a future migration adds.
- The check set is stored alphabetically sorted and comma-separated --
  byte-stable rows regardless of Python set iteration order; the CLI and
  the TUI keep their own documented display order.
- Writes refuse to lose data: saving or removing without a
  ServiceRepository wired raises instead of silently dropping the write,
  while listing without one returns an empty list -- reads tolerate
  absence, writes do not.
- The v0.6 TUI ran every SQLite read/write on whichever Textual worker
  thread the pool handed it, against connections created on another
  thread -- legal only because its tests used in-memory fakes. v0.7
  fixes it at the root: `create_connection` opens with
  `check_same_thread=False` (every repository access is a short,
  self-contained transaction, and SQLite ships serialized), so the
  shell's lazily-built container can be used from any worker.
- Removing a service from the board is deliberately absent: removal is
  `netscope service remove`, so the board has no destructive keys.

**Quality gates:** 661 tests passing · ruff clean · mypy clean.


## [0.6.0] — 2026-11-09

The "full picture" release: the TUI outgrows its single screen -- six
screens under one shell, completing Phase I of the roadmap
(TASK-041 -- TASK-046).

### Added

- **Six-screen TUI** (`netscope tui`, requires `pip install
  netscope[tui]`): one shell owns dependency wiring, round execution
  (the same `run_measurement_round` use case the CLI runs), incident
  state, and screen routing. Every screen is installed once and kept
  alive for the session -- switching never discards state, and the
  shell re-delivers its latest round whenever a screen becomes active,
  so no screen ever shows data older than the shell's.
- **Network screen** (`n`, TASK-042): every interface with its type,
  state and addresses, plus the resolved gateway -- the dashboard's
  best-effort card promoted to a full view. Discovery runs on a
  background worker; `r` re-discovers.
- **Route screen** (`p`, TASK-043): traceroute through the same
  `run_route_analysis` use case behind `netscope route` -- reverse-DNS
  hostnames, AS numbers, per-hop loss and RTT, and the churn verdict.
  `enter` traces any host; a failed traceroute renders as failed,
  never as an empty route.
- **Evidence screen** (`e`, TASK-044): the reasoning behind the
  dashboard's one-line summary -- every evidence row (observed /
  expected / deviation / severity), the ruled-out list, and the
  plain-language explanation generated from the same diagnosis object.
- **History screen** (`h`, TASK-045): recent rounds reconstructed from
  the local log with scores recomputed against the current baseline
  (disclosed as such); `enter` opens a round's per-measurement detail.
  Without a measurement repository it says so instead of pretending to
  poll.
- **Services screen** (`s`, TASK-046): a status board of every target
  the log holds -- each target's latest persisted result per service
  check, dashes for never-checked cells, bandwidth rows kept out of
  the check matrix (throughput evidence is not a service-check
  reading). Type a host and its five checks run through `check_target`,
  persist exactly like `netscope check`, and join the board.
- **TUI screenshot regenerated** (`docs/images/tui-dashboard.svg`, via
  `scripts/generate_screenshots.py`) showing the shell's new screen
  keys.

### Notes

- The dashboard keeps its v0.2 content and behavior -- only the
  plumbing moved up into the shell. A round can still land between the
  shell's mount and a screen's own; it is replayed on mount instead of
  dropped (the same buffering keeps early worker-failure lines).
- A curated service list still has nowhere to persist (TASK-032's
  storage half stays open on the roadmap), so the services board
  derives its rows from the measurement log itself rather than
  inventing hidden persistence.

**Quality gates:** 595 tests passing · ruff clean · mypy clean.

## [0.5.0] — 2026-11-08

The "show your work" release: the measurement log becomes a portable,
self-contained evidence document, and the project gains the user-facing
documentation the roadmap always promised next to the architecture notes.

### Added

- **`netscope report`** (TASK-039, evidence-report export): rebuilds the
  persisted measurement log into an honest markdown document -- the
  window's rounds with recomputed scores, per-target evidence tables,
  every failure with its error taxonomy, and the notes that keep the
  numbers honest. `--days N` sets the window, `--target T` scopes the
  export, `--out FILE` writes a UTF-8 file, `--json` emits the canonical
  machine-readable payload.
- **Disclosure over truncation**: per-target tables show the newest 40
  rows and state exactly how many older rows were omitted; the rounds
  and failures sections do the same. Aggregates always cover the full
  window -- an evidence document that hides evidence is not evidence.
- **`MeasurementRepository.targets()`**: every distinct target in the
  log, so the report walks the window as one range query per target
  instead of one unbounded scan.
- **User-facing usage docs** (`docs/usage/`, TASK-051): installation,
  quickstart, the command reference, configuration, and the `--json`
  payload reference -- linked from the README next to the architecture
  deep-dives.

### Notes

- Round scores in the report (and `history`) are recomputed against the
  *current* personal baseline -- the log alone cannot reconstruct the
  baseline as it stood at each round's time, and the document says so
  rather than pretending otherwise.
- Latency means only ever average *successful* latency readings; a
  bandwidth row's v0.4 verdict lives in the verdict column, never as
  latency evidence.

**Quality gates:** 586 tests passing · ruff clean · mypy clean.

## [0.4.0] — 2026-11-05

The "know your normal" release: speed tests now learn your personal
throughput baseline and judge every new run against it.

### Added

- **Throughput baseline** (`UserBaseline.throughput`): every successful
  `netscope speed` run is observed, Welford-exact, into its own
  per-target store -- never into the latency/packet-loss metrics a
  download reading must not pose as (the v0.3 doctrine, now structural).
- **Baseline-relative verdicts** (`compare_throughput`): once the
  baseline has ≥ 3 observations, each new run is compared BEFORE it is
  folded in, and classified against a ±15% band: `as_usual`,
  `slower_than_usual`, or `faster_than_usual` -- percentage-based,
  because "your download is 18% below usual" is the sentence a human
  acts on.
- **`netscope speed` shows it**: the headline panel gains a comparison
  line ("vs your usual 82.1 Mbps · +15.2% — faster than usual"), and
  `--json` gains `baseline_mean_mbps` / `baseline_samples` /
  `deviation_pct` / `verdict` -- keys absent entirely while the
  baseline is still too young to have an opinion (the v0.3 shape).
- **Schema v2**: a dedicated `throughput_baselines` table, additive by
  design -- existing databases upgrade in place on next start, with
  every v1 row untouched.


## [0.3.0] — 2026-11-05

The "how fast does it actually feel" release: NetScope can now measure
download throughput, not just latency.

### Added

- **Download-bandwidth probe** (`ProbeType.BANDWIDTH`): streams a
  configurable endpoint for a bounded window, samples Mbps at fixed
  intervals against a monotonic clock, and reports the **median**
  sample — robust against the TCP slow-start ramp — with the peak
  sample and total bytes moved kept as evidence. Error taxonomy
  matches the HTTP probe (timeout / HTTP failure / unavailable).
- **`netscope speed [--url URL] [--seconds S] [--json]`**: one
  throughput measurement as a standalone command, rendered as a
  headline panel (median Mbps, peak, MB moved, sample count). A
  speed test never runs inside `diagnose` rounds — it is slow and
  data-hungry by nature, and its result is throughput evidence, not
  a latency reading.
- **`bandwidth_url` / `bandwidth_seconds` config keys**: the download
  endpoint (default: Cloudflare's speed endpoint) and the measurement
  window are configuration, like every other target NetScope talks to.
- The probe registry, the `ProbeType` enum, the measurements table's
  detail line, and the adapter/CLI/config test suites all speak
  bandwidth now.

### Notes

- Throughput is reported as evidence only: it does not feed the 0–100
  experience score and is never observed into the personal baseline
  (a bandwidth measurement carries `latency_ms=None` by design, so it
  cannot pose as a latency reading). Baseline-relative throughput
  scoring is a planned follow-up.

## [0.2.0] — 2026-11-02

The "make it real" release: every built-but-unwired capability is now
connected, the CLI grew five commands, and the project gained its TUI
dashboard, CI, and packaging polish.

### Added

- **Live TUI dashboard** (`netscope tui`, requires `pip install
  netscope[tui]`): big experience score, sparkline of recent scores,
  per-probe results table, diagnosis panel, incident log, and network
  interfaces. Rounds run on background workers; `r` forces an
  immediate round; fully offline-testable via Textual pilot.
- **Persistent personal baseline** — the headline differentiator now
  actually persists: `BaselineRepository` (SQLite, exact Welford
  state) wired through the composition root; `netscope diagnose`
  loads, observes, and saves it every round. Your "normal" survives
  restarts.
- **Gateway auto-detection** (`--gateway auto`, now the default):
  cross-platform default-gateway detection (Linux `/proc/net/route`,
  macOS `route`, Windows `route print`) with explicit `none` to skip.
- **`netscope check <host>`** — run any subset of the five service
  checks (`--checks icmp,dns,tcp,tls,http`) against any target.
- **`netscope history`** — recent measurement rounds reconstructed
  from the local log, with per-round experience scores.
- **`netscope monitor`** — continuous rounds with evidence-based
  incident detection: opens only after a 3-round sustained diagnosis,
  closes only after sustained health; single noisy samples never flap.
- **`--json` on every read command** (`diagnose`, `check`, `route`,
  `history`) — one canonical machine-readable wire format built in
  `app/reports.py`.
- **Route enrichment**: reverse-DNS hostnames per hop (bounded,
  concurrent, `--no-resolve` to skip) and offline ASN annotation via
  `~/.netscope/ipasn.dat` (optional, license-clean, pure-Python
  longest-prefix-match) — wired through the new `run_route_analysis`
  use case.
- **`rich`-based terminal rendering** — panels, colored score levels,
  bounded detail columns; one shared renderer for CLI commands.
- **Project infrastructure**: GitHub Actions CI (3 OSes × Python
  3.11–3.13 + mypy job), ruff lint/format config, mypy config,
  `py.typed` marker, Makefile, CONTRIBUTING.md, SVG screenshots
  (regenerable via `scripts/generate_screenshots.py`).

### Changed

- `run_measurement_round` now loads the baseline from the container's
  repository when none is passed, and observes + saves successful
  readings after scoring/diagnosis (scoring/diagnosis remain read-only
  against the baseline — the round as a whole no longer is).
- The `route` command goes through `run_route_analysis` (app layer);
  route rendering gained Host/ASN/Loss columns.
- `--gateway` on `diagnose` defaults to `auto` instead of unset.
- Empty legacy packages (`diagnosis/`, `monitoring/`, `reporting/`,
  `routing/`, `infrastructure/`, `intelligence/`) removed — the real
  logic always lived in `core/`.
- Version bumped to `0.2.0`; README rewritten to describe the actual,
  current tool instead of the MVP skeleton.

### Fixed

- Stale docstring in `persistence/schema.py` claiming the `Service`
  model "does not exist yet".
- ICMP/HTTP probe library error strings no longer blow up table layout
  (bounded one-line detail).
- `RouteHop.asn` is now actually populated (as `AS<NNNN>`) when the
  optional offline ASN database is configured, and route churn remains
  immune to enrichment (signature covers hop addresses only).

## [0.1.0] — 2026-08-21

Initial MVP skeleton: six probe adapters behind a registry, baseline
scoring, evidence/hypothesis diagnosis, incident state machine, SQLite
measurement history, minimal `diagnose`/`route` CLI, and the full
architecture documentation set (ADRs 001–010).
