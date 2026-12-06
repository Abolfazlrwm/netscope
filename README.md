# NetScope

<p align="center"><img src="assets/banner.png" alt="netscope banner" width="100%"></p>

**Internet Experience Intelligence & Network Diagnostics — from raw measurements to "what's wrong, and where", with evidence.**

[![CI](https://github.com/Abolfazlrwm/netscope/actions/workflows/ci.yml/badge.svg)](https://github.com/Abolfazlrwm/netscope/actions/workflows/ci.yml)
[![CodeQL](https://github.com/Abolfazlrwm/netscope/actions/workflows/codeql.yml/badge.svg)](https://github.com/Abolfazlrwm/netscope/actions/workflows/codeql.yml)
[![Deploy demo](https://github.com/Abolfazlrwm/netscope/actions/workflows/deploy-demo.yml/badge.svg)](https://github.com/Abolfazlrwm/netscope/actions/workflows/deploy-demo.yml)
[![PyPI](https://img.shields.io/pypi/v/netscope)](https://pypi.org/project/netscope/)
[![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue)](https://github.com/Abolfazlrwm/netscope)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-261230.svg)](https://github.com/astral-sh/ruff)

<p align="center"><img src="assets/tui-demo.png" alt="netscope TUI dashboard" width="88%"></p>
[![Tests](https://img.shields.io/badge/tests-1270%20passing-brightgreen)](#development)

> **Try it without installing** — [open a live sample evidence report](https://abolfazlrwm.github.io/netscope/), a real `netscope report --html` artifact generated on a locked-down VM. Half the probes genuinely fail there, and the report keeps them as evidence and scores them honestly — the core rule ("missing" is never "healthy") doing exactly what it promises. Same page links back to the source, so the product and the code are one click apart. The same two files are mirrored on [Vercel](https://netscope-three.vercel.app/) — deployed automatically on every push that touches the demo — so the storefront has a second door when the first route is slow.

NetScope doesn't just show you a latency number — it tells you whether the problem is **your Wi-Fi/router**, **your ISP**, or **the destination service**, and shows you the evidence chain behind that claim.

```mermaid
flowchart LR
    P[Probes<br/>icmp · dns · tcp · tls · http · traceroute · bandwidth] --> S[Experience Score<br/>0–100, vs. your personal baseline]
    P --> E[Evidence<br/>tested · observed · expected · σ]
    E --> D[Diagnosis<br/>local vs. ISP vs. destination]
    D --> X[Explanation<br/>human-readable]
    D --> I[Incidents<br/>sustained-problem detection]
    S & E & D --> DB[(SQLite<br/>100% local)]
```

## Why NetScope is different

| | Classic tools (ping / Zabbix-style) | NetScope |
|---|---|---|
| Thresholds | Fixed, global ("alert if > 100 ms") | **Learned per user, per target** (Welford online statistics) |
| Verdict | A number or a boolean | **Evidence-based classification** with confidence and ruled-out list |
| "Missing data" | Silently treated as healthy | A first-class **untested** state — never a fabricated verdict |
| Incidents | One bad sample alerts | Only **sustained** deviations (3+ consecutive rounds) open an incident |
| Storage | Cloud dashboards | **Local-first SQLite** — no data leaves your machine |

The untested-evidence principle is NetScope's core honesty rule: *"missing" is never reported as "healthy"* — a gateway that wasn't probed blocks confident upstream attribution instead of silently enabling it.

## Install

```bash
pip install netscope          # the one-liner, from PyPI
pip install "netscope[tui]"   # with the live six-screen dashboard

# From source
git clone https://github.com/Abolfazlrwm/netscope
cd netscope && pip install -e .

# Dev tools + editable install (tests, lint)
make install
```

> **Windows note:** ICMP works out of the box. On **Linux/macOS**, raw-socket permission is optional — NetScope automatically falls back to unprivileged UDP ping; for the most reliable ICMP results use `sudo` or set the socket capability (`sudo setcap cap_net_raw+ep $(which python)`).

## Quickstart

```bash
netscope                # diagnose (gateway auto-detected) — the default command
netscope --version      # confirm what you're running
netscope doctor         # the tool inspects its own install: config, database, capability, DNS
netscope tui            # live terminal dashboard
netscope speed          # download throughput, judged against your usual
```

### The dashboard

![NetScope TUI dashboard](docs/images/tui-dashboard.svg)

The TUI is six screens under one shell (v0.6) — all sharing one round pipeline, one incident session, one log:

| Key | Screen | What it shows |
|---|---|---|
| `d` | Dashboard | Live score, trend, per-probe results with where each target lives and whose network it sits on (v0.16), diagnosis, incidents |
| `n` | Network | Interfaces, their types/addresses, the detected gateway — plus your own line's place and network from the same GeoLite2 sources (v0.16) |
| `p` | Route | Traceroute with hostname/ASN/organization/country enrichment and the cross-run churn verdict |
| `e` | Evidence | The full evidence table, ruled-out list, plain-language explanation |
| `h` | History | Recent rounds from the local log, with per-round detail |
| `s` | Services | Status board of every measured target + on-demand host checks |

### The CLI

![NetScope diagnose](docs/images/cli-diagnose.svg)

### Route intelligence

![NetScope route](docs/images/cli-route.svg)

### Download speed

```bash
netscope speed                    # 6-second window, endpoint from config
netscope speed --seconds 10       # longer window, steadier median
netscope speed --url <any-url>    # measure against a different endpoint
```

![NetScope speed](docs/images/cli-speed.svg)

Streams the endpoint for a bounded window, samples Mbps at fixed
intervals, and reports the **median** sample (robust against the TCP
slow-start ramp), with the peak and bytes moved as evidence. It is a
standalone command on purpose — a speed test is slow and data-hungry,
so it never runs inside `diagnose` rounds, and its result is evidence
only: it does not feed the 0–100 score.

Since v0.4, every successful run is also learned into a **personal
throughput baseline** (its own store, its own table — never the
latency/loss metrics a download must not pose as). Once the baseline
has a few runs behind it, each new test is judged against your usual:
±15% counts as *as usual*, beyond that you get *slower/faster than
usual* — in the panel and in `--json` (`baseline_mean_mbps`,
`baseline_samples`, `deviation_pct`, `verdict`). The first runs only
learn; NetScope stays silent until it has something honest to say. The
endpoint and window are configurable via the `bandwidth_url` /
`bandwidth_seconds` config keys.

### Evidence reports

```bash
netscope report                                   # last 7 days, every target
netscope report --days 30 --target api.example.com  # one target, one month
netscope report --days 7 --out week.md            # a file to attach to the ticket
```

Rebuilds the persisted measurement log into one self-contained
markdown document: the window's rounds with recomputed scores,
per-target evidence tables, every failure with its error taxonomy, and
the notes that keep the numbers honest. Disclosure over truncation:
tables show the newest 40 rows per target and state exactly how many
older rows were omitted — the aggregates always cover the full window.

## Commands

| Command | What it does |
|---|---|
| `netscope diagnose` | One measurement round (gateway / public DNS / DNS lookup / CDN), experience score, evidence-based diagnosis |
| `netscope check <host>[:port] [--checks icmp,dns,tcp,tls,http]` | Probe any target with any subset of checks and score it — TCP/TLS default to port 443, IPv6 targets work, and a TLS certificate within 14 days of expiry gets a warning (v0.24) |
| `netscope service add/list/remove/check` | Your curated service list, persisted locally: save, list, remove, and run a saved service's own checks (v0.7) |
| `netscope route <target> [--no-resolve]` | Traceroute with reverse-DNS hostnames, AS numbers (see below) and route-stability analysis **across your stored history** — "unchanged across the last N runs" / "changed vs <date>: hop K: old → new" (v0.8) |
| `netscope history [--limit N] [--csv FILE]` | Recent measurement rounds from the local log (CSV export v0.17) |
| `netscope drift <target> [--days N] [--fail-on-degrading]` | The drift watch: your recent history window vs. the one before it, vital by vital — catches the slow leak no single check can flag (v0.15); `--fail-on-degrading` turns the degrading boundary into an exit code a cron line or CI job acts on (v0.20) |
| `netscope monitor [--interval S] [--rounds N] [--drift-every N] [--fail-on-drift]` | Continuous rounds with sustained-problem incident detection; `--drift-every` re-asks the drift watch every N rounds and raises per-target alarms on degrading verdicts (v0.20) |
| `netscope doctor` | Inspect the install itself: config (including silently-ignored keys), database schema + integrity, gateway detection, ICMP capability, one DNS resolution, GeoIP file age — probes the house, never the road; exits 1 only when the install cannot do its job (v0.22) |
| `netscope speed [--url URL] [--seconds S]` | Download throughput: median Mbps, peak sample, bytes moved (v0.3) |
| `netscope report [--days N] [--target T] [--out FILE] [--html FILE] [--csv FILE] [--prometheus FILE]` | Export the log as a self-contained evidence report — markdown, a dark HTML page with inline SVG trends (v0.5; HTML v0.10), a flat CSV table (v0.17), or Prometheus text-exposition metrics for the textfile collector (v0.17) |
| `netscope prune --older-than DAYS [--dry-run] [--vacuum]` | Explicit data retention: delete raw history older than the window — learned baselines and saved services are never touched; `--vacuum` returns the space to the disk (v0.24) |
| `netscope completions bash\|zsh\|fish` | Print a ready-to-install shell completion script, verbatim (v0.11) |
| `netscope tui` | The six-screen live dashboard (requires `[tui]` extra) |

Every read command accepts `--json` for machine-readable output:

```bash
netscope diagnose --json | jq '.experience'
```

```json
{
  "tool": "netscope",
  "report": "diagnose",
  "experience": {"score": 91.0, "level": "good"},
  "diagnosis": null,
  "measurements": [
    {"probe_type": "icmp", "target": "1.1.1.1", "success": true, "latency_ms": 8.4, "...": "..."}
  ]
}
```

### Shell completions and a man page

Tab completion ships inside the package — three hand-written scripts (bash, zsh, fish), no third-party generator, no runtime TAB lag:

```bash
netscope completions bash > ~/.local/share/bash-completion/completions/netscope
netscope completions zsh  > ~/.zfunc/_netscope    # then: fpath=(~/.zfunc $fpath) before compinit
netscope completions fish > ~/.config/fish/completions/netscope.fish
```

`docs/netscope.1` is a man page rendered from the live argparse parser (`make man`) — it cannot drift from the CLI because it *is* the CLI, read back:

```bash
man docs/netscope.1
```

### Gateway localization, automatically

`netscope diagnose` probes your **default gateway** by default (`--gateway auto`) — detected from the OS (Linux `/proc/net/route`, macOS `route -n get default`, Windows `route print`) with no configuration. That's what lets the diagnosis separate "your Wi-Fi/router" from "your ISP":

```bash
netscope diagnose --gateway 192.168.1.1   # pin it explicitly
netscope diagnose --gateway none          # skip the gateway check
```

### Network ownership: ASN + organization (optional, offline, license-clean)

Two offline sources, one enrichment (`adr-013`). The rich one: download GeoLite2-ASN (same free MaxMind account, [`docs/usage/geoip.md`](docs/usage/geoip.md)) and drop `GeoLite2-ASN.mmdb` at `~/.netscope/GeoLite2-ASN.mmdb` — `netscope route`'s Network column then names the operator on every hop (`AS13335 Cloudflare, Inc.`), through the same hand-written `.mmdb` reader the City edition uses, zero new dependencies. The fallback: the v0.2 `prefix<TAB>ASN` text table at `~/.netscope/ipasn.dat` (e.g. a routeviews export) still works — pure-Python longest-prefix-match, number-only, honestly without a name. With neither file, routes simply render without ownership. A corrupt mmdb falls through to the text table, never to a crash.

### Geo location and distance (optional, offline, v0.12)

Download GeoLite2-City (free MaxMind account, your own license key — setup in [`docs/usage/geoip.md`](docs/usage/geoip.md)), drop `GeoLite2-City.mmdb` at `~/.netscope/GeoLite2-City.mmdb`, optionally set `home_ip` (or home coordinates) in `config.toml`, and every check answers *where it is* and *how far away*: `check`/`diagnose` show place, distance and database age in the detail column (and `extra.geo` in `--json`), `route` gains a per-hop Country column, and the evidence report — markdown and `--html` — gains a Geography and ownership section. The `.mmdb` reader is hand-written against the public spec (`adr-011`): zero new dependencies, zero compilation, GeoLite2 never shipped or fetched. A database older than 30 days says so, per the EULA's refresh rhythm.

### Personal baseline that actually learns

Every successful measurement feeds a per-target Welford tracker (mean + variance, exact round-trips) persisted in `~/.netscope/netscope.db`. After a few rounds NetScope knows *your* normal — 100 ms is a regression for fibre and unremarkable for a mobile hotspot — and scores/diagnoses deviations statistically (σ-based), never against a hardcoded constant. Since v0.13 the same treatment covers **jitter**: a fast, lossless line that wobbles now scores — and diagnoses — like what it is, a wobbly line, not like a steady one.

```bash
netscope history   # watch the baseline mature round over round
```

### The drift watch: is "usual" getting worse? (v0.15)

The baseline is a trailing average of the measurements it judges — so a line that quietly rots never trips a threshold: every new sweep reads "excellent" against a baseline that rots with it. The drift watch is the complementary lens and needs no baseline at all: it compares the target's **recent history window against the same-length window before it**, vital by vital (latency, loss, jitter, throughput), each with its own verdict and a report-level one that answers exactly one question — *is usual getting worse?*

```bash
netscope drift example.com          # last 7 days vs. the 7 before them
netscope drift example.com --days 3 # a shorter, more recent pair
netscope drift example.com --json   # the full windowed payload for machines
```

![NetScope drift](docs/images/cli-drift.svg)

Median latency 23 ms last week and 31 ms this week is degradation **no single check ever flagged** — the drift watch is the lens that says so, with the numbers cited in its evidence lines.

The watch answers; the alarm (v0.20) acts. `netscope drift example.com --fail-on-degrading` exits 1 when the verdict is degrading and 0 otherwise — the exit code is the alarm, and the scheduler stays the notifier:

```bash
netscope drift example.com --fail-on-degrading || mail -s "example.com is degrading" you@example.net
```

And in the long-running loop, `netscope monitor --drift-every 10` re-asks the watch every 10 rounds for every target the round measured — one line per boundary crossing (`⚠ drift alarm RAISED` … `✓ drift alarm CLEARED`), `--fail-on-drift` exiting 1 while an alarm is active at stop. No webhook, no port, no new dependency: the local-first promise costs nothing, and every scheduler NetScope composes with can notify better than NetScope could (`adr-018`).

### Monitoring with honest incident detection

```bash
netscope monitor --interval 30
```

A problem must be sustained for **3 consecutive rounds** to *open* an incident, and a sustained-healthy stretch to *close* one. Single noisy samples never flap incident state, and sustained *"not enough evidence"* rounds neither open nor close anything.

The loop can also carry the night shift (`--drift-every N`, v0.20): every Nth round the drift watch is re-asked for every target the round measured, and the alarm speaks exactly one line per boundary crossing — raised with evidence, dim ongoing, cleared on recovery. The full contract lives in [`docs/usage/commands.md`](docs/usage/commands.md).

## Configuration (optional)

`~/.netscope/config.toml` — every field has a built-in default; NetScope runs with zero configuration. Known keys are type-checked (a wrong value stops with one clear message, and `netscope doctor` names it), and the `NETSCOPE_HOME` environment variable moves the whole data directory — config, database and lookup files — for containers, CI or a second profile ([details](docs/usage/configuration.md)):

```toml
gateway = "192.168.1.1"          # default for --gateway
public_dns_target = "1.1.1.1"    # ICMP target standing in for "the internet"
dns_lookup_domain = "example.com"
public_cdn_url = "https://www.cloudflare.com/"
```

## Architecture

Hexagonal (ports & adapters), enforced by AST-based tests — `core` imports nothing but the standard library; `app` is the only layer allowed to touch both a port and a concrete adapter; `ui` only talks to `app`.

```
src/netscope/
├── core/          # domain: models, scoring, diagnosis, incidents, routing, baseline (pure, offline-testable)
├── adapters/      # probes (icmp/dns/tcp/tls/http/traceroute/bandwidth), discovery, ASN lookups
├── persistence/   # SQLite repositories (measurements, baseline) + versioned schema
├── app/           # use cases, config, composition root, reports, monitoring session
└── ui/            # rich CLI + Textual TUI
```

Deep-dive documents live in [`docs/architecture/`](docs/architecture): architecture overview, module boundaries, data flow, and 10+ ADRs — including the evidence/hypothesis diagnosis design and the untested-evidence principle. User-facing docs (install, commands, configuration, JSON output) live in [`docs/usage/`](docs/usage/index.md).

## Privacy

**100% local-first.** Measurements, baselines and history live in `~/.netscope/netscope.db`. Nothing is uploaded, ever — the only network traffic NetScope generates is the probes themselves.

## Development

```bash
make install    # editable install + dev tools
make test       # 1272 tests, fully offline (fake probes, no network needed)
make lint       # ruff check + format check
make typecheck  # mypy on the package
```

The test suite is **fully offline** — every probe is a scripted fake, including the TUI tests (driven through Textual's pilot) — and since v0.24 the service-check pipeline is also driven through the *real* probe adapters with only the socket layer faked. CI runs it on Linux and Windows across Python 3.11–3.13, plus a job that installs every declared dependency floor. New probe types plug in via `ProbeRegistry.register()` without touching core.

## Roadmap

See [`docs/architecture/future-roadmap.md`](docs/architecture/future-roadmap.md). Done recently: (v0.5) evidence-report export (`netscope report`) and user-facing usage docs; (v0.6) the full multi-screen TUI — dashboard, network, route, evidence, history and services screens under one shell; (v0.7) the saved service list — `netscope service add/list/remove/check`, persisted locally (schema v3), pinned on the TUI services board; (v0.8) route memory — churn verdicts across your stored route history with hop-level diffs; (v0.11) shell-level plumbing — `--version`, shell completions, a generated man page; (v0.12) GeoIP distance — the dependency-free GeoLite2 reader, place/distance in every read path (TASK-023, the roadmap's last route-model promise); (v0.13) jitter — the third vital sign learned per target, weighed in the 0–100 score, cited as diagnosis evidence, shown in the dashboard and the evidence tables; (v0.14) ownership — GeoLite2-ASN through the same reader, organization names on every route hop and in every report (`adr-013`); (v0.15) the drift watch — the recent history window vs. the one before it, vital by vital, catching the slow leak no single check can flag (`adr-014`); (v0.16) the evidence reaches the TUI (`adr-015`) — the shell honors config.toml for enrichment wiring, the dashboard's checks table carries a Where column, the route screen names the network and the country exactly like the CLI, and the network screen answers "where am I, whose road am I on" from the same GeoLite2 sources; (v0.17) the readings travel (`adr-016`) — `netscope report --csv` flattens the evidence tables (persisted geo/asn unfolded onto scalar columns, failures included), `netscope report --prometheus` speaks the textfile-collector dialect so a cron line hands the log to any Prometheus without NetScope ever opening a port, and `netscope history --csv` exports every stored measurement with its round denormalized on.

The storefront era runs on the same energy, at the front door: (v0.18) the live demo site — a real evidence report from a locked-down VM, published to GitHub Pages with the honesty rule as the selling point (`adr-017`); (v0.19) the PyPI door — `pip install netscope` became the supported install via trusted publishing; (v0.20) the night shift — the drift watch learned to raise alarms a scheduler can act on (`adr-018`); (v0.21) the second door — the demo mirrored onto Vercel's edge, deployed automatically with every demo push (`adr-019`); (v0.22) the doctor — the tool inspects its own install, so "is it you or is it me?" has an answer that cites its rows (`adr-020`); (v0.23) the front desk — [`SUPPORT.md`](SUPPORT.md) routes every kind of question to its right door and a [Community section](#community) shows where every standard the repo holds itself to lives in writing.

Then the audit: (v0.24) a full engineering pass over the code the test fakes stood in for — `netscope check` crashed on every real run with the default checks (fixed, and now tested through the real adapters), concurrent processes no longer erase each other's learned baselines, a corrupt GeoLite2 file or a markup-shaped service name can no longer take the CLI down, false DNS/TLS failures on Windows are gone, rounds run their probes side by side, and three features ride along: `netscope prune`, TLS certificate-expiry warnings and `NETSCOPE_HOME`. Every fix was reproduced first and is pinned by a regression test; see the [changelog](CHANGELOG.md).

## Community

One maintainer, in the open — and every standard the project holds itself to is written down in the repo rather than paraphrased somewhere else:

- **Help & questions** — [Discussions](https://github.com/Abolfazlrwm/netscope/discussions); [`SUPPORT.md`](SUPPORT.md) is the front desk's own map of where each kind of question belongs, with `netscope doctor` named as the first responder.
- **Bugs & features** — the [typed issue forms](https://github.com/Abolfazlrwm/netscope/issues/new/choose); a `netscope doctor --json` paste answers half the follow-ups in advance.
- **Contributing** — [`CONTRIBUTING.md`](CONTRIBUTING.md) covers the non-obvious rules (the hexagonal boundaries are enforced by tests, not taste).
- **Code of Conduct** — [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md), in force for every issue, discussion and PR.
- **Security** — [`SECURITY.md`](.github/SECURITY.md); reports are taken privately, never as public issues.
- **Citing NetScope** — [`CITATION.cff`](CITATION.cff), read by GitHub's *Cite this repository* button.

The Sponsor button sits quietly in the repo header ([`FUNDING.yml`](.github/FUNDING.yml)) — everything here is free, local and open, and stays that way.

## License

MIT — see [`LICENSE`](LICENSE). Third-party licenses are documented in [`NOTICE`](NOTICE) (notably the LGPL-3.0 attribution for `icmplib`, used unmodified via dynamic import).
