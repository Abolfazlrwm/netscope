# Command reference

All commands accept `--verbose / -v` (INFO-level logging) *after* the
subcommand: `netscope diagnose -v`. Commands that produce a result also accept
`--json` — see [JSON output](json-output.md).

**Exit codes** (v0.24): `0` success; `1` the command ran but could not do its
job (a failed route trace, an export that could not be written, a degrading
drift verdict under `--fail-on-degrading`, a failing doctor row); `2` usage
errors (an out-of-range number such as `--limit 0`), an invalid config file, or
a database that cannot be opened; `130` interrupted with Ctrl+C. Expected
failures print one clean line — never a traceback.

## `netscope diagnose`

Run one diagnostic round: gateway reachability, DNS resolution, and a public
HTTP(S) target, scored 0–100 against your personal baseline with an
evidence-based diagnosis.

| Flag | Meaning |
|---|---|
| `--gateway IP\|auto\|none` | gateway to probe: an IP, `auto` (detect from the OS — default), or `none` (skip the gateway check) |
| `--json` | machine-readable output |

A completed diagnosis always exits `0` — whether it found a problem or not is
not a CLI-level failure; read the diagnosis, don't scrape the exit code.

## `netscope check <target>`

Probe one target with any subset of the checks and report the result.

| Flag | Meaning |
|---|---|
| `--checks LIST` | comma-separated subset of `icmp,dns,tcp,tls,http` (default: all five) |
| `--json` | machine-readable output |

The target may name a port or be a URL (v0.24): `example.com`,
`example.com:8443`, `[2001:db8::1]:8443`, `https://example.com/path`. ICMP and
DNS always address the bare host; TCP and TLS use the named port, or **443**
when none is given; HTTP fetches the target as written (`https://` is assumed).
IPv6-only targets and literals are measured; for dual-stack hosts IPv4 is tried
first. What each check measures:

- **tcp** — connection establishment only: the name is resolved *before* the
  clock starts, an unresolvable name is a `dns_failure`, and the address that
  answered is recorded.
- **tls** — the handshake, verifying the certificate against the system trust
  store plus the certifi bundle (Python on Windows only sees roots already
  present locally). The certificate's expiry is evidence: the detail column
  reads `certificate valid for 52 more days`, and a certificate within **14
  days** of expiry (or past it) gets a warning line under the results.
- **dns** — one lookup through the system's configured nameservers, tried in
  order until one answers; nameservers that did not answer are listed in the
  evidence (`unresponsive_nameservers` in `--json`).

### Packet-loss confirmation

Every ICMP sweep NetScope runs — in `diagnose`, `check`, `service check` and
`monitor` — carries this rule (v0.9): a sweep that succeeds but reports partial
loss is a *suspicion*, not a finding, so it is re-swept twice and the rounds
merge into one measurement. The loss number you see is the window average, and
the detail column says which story it tells:

- `loss confirmed across 3 sweeps` — the loss reproduced in a later sweep; treat
  it as a property of the link right now.
- `loss transient across 3 sweeps` — every confirmation sweep came back clean;
  one stray packet dropped, nothing ongoing.

Clean sweeps and dead targets are never re-swept: confirmation costs nothing
until there is something to confirm.

## `netscope service`

Manage the **saved service list** — the curated set of targets you keep an
eye on, persisted locally (schema v3) and shared by the CLI and the TUI
services board. A saved service appears on the board *before* its first
check; removal is CLI-only (the TUI board has no destructive keys).

### `netscope service add <name> <host>`

Save (or update) a service. The `name` is the list's identity — re-saving
under the same name updates the entry in place, it never duplicates.

| Flag | Meaning |
|---|---|
| `--checks LIST` | comma-separated subset of `icmp,dns,tcp,tls,http` to enable (default: all five) |

### `netscope service list`

The saved list exactly as persisted, alphabetical by name — never merged
with log-derived targets (the TUI board does that join, visibly).

| Flag | Meaning |
|---|---|
| `--json` | machine-readable output (`report: "services"`) |

### `netscope service remove <name>`

Remove a saved service by exact name. Removing a name that isn't saved says
so — and lists what *is* saved — so a typo'd name is never a silent success.

### `netscope service check <name>`

Run a saved service's own curated checks now: the name, host and check set
come from the persisted entry, never re-typed. Same pipeline, score and
presentation as `netscope check`, and results persist to the same log.

| Flag | Meaning |
|---|---|
| `--json` | machine-readable output (`report: "service-check"`) |

## `netscope route <target>`

Traceroute to a target with hop RTT/loss and route-stability analysis.

Every run is stored locally (schema v1's `route_snapshots`/`route_hops`
tables, finally fed by v0.8), so the stability verdict compares against your
target's real history — not just the run that produced it:

- **first observation** — nothing stored yet; future runs compare against
  this path
- **unchanged across the last N runs — same path since <date>** — the stored
  path matches, hop for hop
- **changed vs <date> — hop K: <old> → <new>** — the path moved; which hop
  position and what it became (a hop that stopped answering reads as
  `→ no reply`)

| Flag | Meaning |
|---|---|
| `--no-resolve` | skip reverse-DNS hostname resolution for hops |
| `--json` | machine-readable output; `stability.last_change` carries the full hop diff (the human line caps at three hops) |

## `netscope history`

Show recent measurement rounds reconstructed from the local log, each scored
against the *current* baseline (the log alone cannot reconstruct the baseline
as it stood at each round's time — the report says so rather than pretending).
Under the table, a one-line **score trend sparkline** (v0.10) sketches the
series across the shown rounds — `▁▂▃▅▇` — with its low/high; it appears only
once two rounds carry a score.

| Flag | Meaning |
|---|---|
| `--limit N` | maximum rounds to show (default: 20) |
| `--csv FILE` | write the rounds' measurements as CSV to a UTF-8 file instead of the styled table (v0.17): one row per stored measurement, the owning round's timestamp and score denormalized onto every row. An absent reading is an empty cell, never a fake 0; an empty log writes a header-only file and says so. Ignored under `--json`. |
| `--json` | machine-readable output |

## `netscope drift <target>` (v0.15)

The **drift watch** — the slow leak no single check can flag. Every other
judgment NetScope makes compares one moment against the learned baseline, and
the baseline itself is a trailing average of the measurements it judges: a line
that quietly rots never trips a threshold, because every new sweep reads
"excellent" against a baseline that rots with it. The drift watch needs no
baseline at all: it splits the target's stored history into the recent window
and the same-length window before it, and compares them vital by vital —
latency (median), packet loss (mean), jitter (median), download throughput
(median) — each with a verdict: `stable`, `degrading`, `improving`, or
`insufficient_history` (fewer than five usable readings per window — the same
maturity rule the baseline itself demands).

The overall verdict answers one question: **is usual getting worse?**
Degradation outranks improvement; a vital that never saw a probe renders as
`no data` in the table and discloses its empty coverage in `--json` instead of
being hidden.

| Flag | Meaning |
|---|---|
| `target` | hostname or IP whose stored history to watch |
| `--days N` | recent window length in days; the comparison window is the same length before it (default: 7) |
| `--json` | machine-readable output: window boundaries, per-vital statistics, sample counts, signed changes, verdicts and every evidence sentence |
| `--fail-on-degrading` | exit 1 when the overall verdict is degrading — the scheduler primitive (see below); default: exit 0 whatever the verdict |

```console
$ netscope drift example.com
Drift watch: example.com  older window 2026-11-02 -> 2026-11-09 |
recent window 2026-11-09 -> 2026-11-16
┏━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━┳━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━┳━━━━━━━━━━━┓
┃ Vital               ┃ Older (7d) ┃ Recent (7d) ┃         Change ┃ Verdict   ┃
┡━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━╇━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━╇━━━━━━━━━━━┩
│ Latency (median)    │     20.0ms │      30.0ms │ +10.0ms (+50%) │ degrading │
│ Packet loss (mean)  │      0.0pp │       0.0pp │         +0.0pp │ stable    │
│ Jitter (median)     │      2.0ms │       2.0ms │  +0.0ms (+0%)  │ stable    │
│ Throughput (median) │         -- │          -- │             -- │ no data   │
└─────────────────────┴────────────┴─────────────┴────────────────┴───────────┘
Overall: degrading
  median latency 20.0ms -> 30.0ms (+50%) across the two windows -- the recent
  window is consistently worse than the one before it
```

The watch reads what the log has: run `netscope check <target>` (and
`netscope speed` for the throughput vital) regularly and both windows fill.

### The alarm (v0.20)

By default the watch answers and exits 0 whatever the verdict says — a
coverage finding is not a failure. `--fail-on-degrading` turns the degrading
boundary into the exit code: **0** when the verdict asks nothing of the
reader (stable, improving, not enough data), **1** when usual is getting
worse. The scheduler stays the notifier — NetScope never opens a port or
posts a webhook, the local-first promise costs nothing:

```console
$ netscope drift example.com --fail-on-degrading || mail -s "example.com is degrading" you@example.net
$ netscope drift api.example.com --fail-on-degrading --json > drift.json   # exit 1 here too
```

An exit code is a fact a CI job, a systemd timer or a 30-year-old cron line
speaks natively — and every one of them can notify better than NetScope
could.

## `netscope doctor` (v0.22)

Inspect the install itself: is NetScope able to do its job on this machine,
and if not, which part can't? The doctor probes the house, never the road —
its verdicts are about the tool, never the network's health (an offline
resolver is a warning, because being offline is not brokenness).

The seven checks:

| Check | What it asks | Warns when | Fails when |
|---|---|---|---|
| `environment` | netscope version, Python, platform, data directory | — | — |
| `config` | re-reads `config.toml` the loader consumed | keys the loader silently ignores (a typo'd key does nothing) | the file is not valid TOML, or a known key holds a value of the wrong type/range (v0.24) |
| `database` | schema era + `PRAGMA quick_check` | no repository wired (in-memory session) | the file cannot be opened at all — unwritable directory, not a SQLite file, written by a newer NetScope (v0.24: reported as a row even though every other command refuses to start) |
| `gateway` | what `diagnose` would probe (config first, then the OS) | no gateway found — the honest absence state | — |
| `icmp` | can this process take the privileged path? | raw sockets unavailable — the documented UDP fallback | — |
| `dns` | one real resolution through the wired probe | resolution fails (offline is a real state) | — |
| `geoip` | the optional GeoLite2/ipasn files, age cited | age past MaxMind's 30-day refresh rhythm | — |

"Optional and absent" is the healthy state for the enrichment files — named
as off, never fabricated as present. The exit code is the contract: `0`
unless the install cannot do its job, `1` on a failure a warning must never
become, so a setup script can act on real breakage:

```bash
$ netscope doctor
$ netscope doctor --json | jq '.overall'
```

Warnings are advice; each row names exactly what is off. For the network
itself, run `netscope diagnose`.

## `netscope report`

Export a self-contained **evidence report** built from the persisted
measurement log: the window's rounds, per-target evidence tables, every
failure with its taxonomy, and the honesty notes. Markdown by default — ready
to attach to a ticket.

| Flag | Meaning |
|---|---|
| `--days N` | window length in days, ending now (default: 7) |
| `--target TARGET` | restrict the report to one target (default: every target in the window) |
| `--out FILE` | write the markdown to a UTF-8 file instead of stdout |
| `--html FILE` | also write a **self-contained HTML report** to a UTF-8 file (v0.10): dark theme, inline SVG score trend and per-target latency sparklines, a mean-score gauge, zero scripts and zero external assets — open it in any browser, offline, forever. Same facts, caps and disclosures as the markdown, word for word. Ignored under `--json`. |
| `--csv FILE` | also write the evidence tables as **CSV** to a UTF-8 file (v0.17): one row per shown reading, the row's own persisted geo/asn enrichment unfolded onto scalar columns (`city`, `country`, `distance_km`, `asn`, `organization`), failures included — a failed reading is evidence too. Rows past the per-target table cap stay out of the file and the omission count rides on the command's confirmation line. Ignored under `--json`. |
| `--prometheus FILE` | also write **Prometheus text exposition metrics** to a UTF-8 file (v0.17), the dialect the node_exporter textfile collector reads: `netscope report --prometheus /var/lib/node_exporter/netscope.prom` on a cron is the whole integration — NetScope never opens a port. Report totals, per-target aggregates, and the latest successful reading per check; an absent fact omits its series instead of emitting zeros. Ignored under `--json`. |
| `--json` | machine-readable payload instead of markdown |

Large windows are rendered honestly: per-target tables show the newest 40 rows
and *disclose* how many older rows were omitted — aggregates always cover the
full window.

Every output file is written **atomically** (v0.24): the content goes to a
temporary file in the same directory and replaces the target in one rename, so
a reader — a node_exporter scrape, a spreadsheet — only ever sees the previous
complete file or the new one, and a failed write (missing directory, no
permission) leaves nothing behind and exits `1`. CSV text cells that a
spreadsheet would evaluate as a formula (leading `=`, `+`, `-`, `@`) are
prefixed with an apostrophe.

## `netscope prune --older-than DAYS` (v0.24)

Explicit, opt-in **data retention**. The measurement log only grows on its own
— a 30-second `monitor` writes about 11,500 rows a day — and nothing is ever
pruned automatically. `prune` deletes measurements and route snapshots (with
their hops) older than the window. The learned baselines and the saved service
list are **never** touched: your normal survives a prune.

| Flag | Meaning |
|---|---|
| `--older-than DAYS` | required: delete history older than this many days |
| `--dry-run` | only count what would be deleted; change nothing |
| `--vacuum` | afterwards, rebuild the database file so the freed space returns to the disk (takes a moment, and temporarily needs free space about the size of the database) |
| `--json` | machine-readable payload (`measurements`, `route_snapshots`, `cutoff`, `bytes_before`/`bytes_after`) |

```bash
$ netscope prune --older-than 90 --dry-run      # what would go?
$ netscope prune --older-than 90 --vacuum       # keep three months, shrink the file
```

Measured on a million-row log: `--older-than 30 --vacuum` removed 654,540 rows
and shrank the file from 195.6 MB to 65.5 MB in 5.4 seconds. A cron line keeps
the log bounded:

```bash
0 4 * * 0  netscope prune --older-than 180 --vacuum
```

## `netscope monitor`

Run continuous measurement rounds with incident detection: a problem must be
sustained for 3 consecutive rounds to open an incident, and a sustained-healthy
stretch to close one — single noisy samples never flap incident state.
Ctrl+C stops; a summary of open/closed incidents prints on exit.

A round's independent probes run side by side (v0.24), so a round lasts about
as long as its slowest probe. A round whose log entry cannot be written — a
full disk, a briefly locked database — is still shown, with one line saying it
was not saved, and the loop carries on.

| Flag | Meaning |
|---|---|
| `--interval S` | seconds between rounds (default: 30) |
| `--rounds N` | number of rounds before stopping (default: 0 = until Ctrl+C) |
| `--gateway IP\|auto\|none` | gateway to probe |
| `--drift-every N` | evaluate the drift watch every N rounds for every target the round measured, and raise alarms on degrading verdicts (default: off) |
| `--fail-on-drift` | exit 1 when a drift alarm is still active when monitoring stops; needs `--drift-every` |

### The night shift (v0.20)

The monitor loop already watches for *sudden* trouble (incidents, 3
sustained rounds). With `--drift-every N` it also watches for the *slow*
kind: every Nth round it re-asks the drift watch for every target the round
measured, and a per-target alarm session speaks exactly one line per
boundary crossing — `⚠ drift alarm RAISED` (with the watch's evidence
sentences) when a verdict first turns degrading, a dim ongoing line while it
stays, `✓ drift alarm CLEARED` when it recovers. An alarm that repeats
itself trains its reader to skim; the crossings are what a reader acts on.

```console
$ netscope monitor --drift-every 10                  # the watch asked every 10 rounds
$ netscope monitor --drift-every 10 --fail-on-drift  # exit 1 if an alarm is active at stop
```

A first evaluation against an already-rotting history raises the alarm
immediately — there is no previous verdict to compare against, and silence
would hide the leak the loop exists to catch. With `--fail-on-drift`, an
alarm still active at stop becomes exit code 1, so a supervisor acts without
parsing output; without it, the loop's exit contract is unchanged (0 after
a normal run, Ctrl+C included).

## `netscope speed`

Measure download throughput: a bounded-window download sampled at fixed
intervals, reported as **median** Mbps (robust against the TCP slow-start
ramp) with peak and bytes moved as evidence. Each run is compared against your
personal throughput baseline *before* it is folded in (compare-then-observe):
±15% of your usual reads as `as_usual`, beyond that
`slower_than_usual` / `faster_than_usual`. While the baseline is still young
(fewer than 3 runs) the comparison is simply absent — no invented verdict.

| Flag | Meaning |
|---|---|
| `--url URL` | download URL (default: the `bandwidth_url` config key) |
| `--seconds S` | measurement window (default: the `bandwidth_seconds` config key) |
| `--json` | machine-readable output |

A speed test never runs inside `diagnose` rounds — it is slow and data-hungry
by nature, and its result is throughput evidence, not a latency reading.

## `netscope tui`

Only one dashboard measurement round runs at a time. If the interval expires
before a round finishes, that tick is skipped. Pressing `r` on the dashboard or
evidence screen while busy shows a notice; it does not queue another round.

Launch the live six-screen dashboard (v0.6). Requires the extra:
`pip install -e ".[tui]"`.

All screens share one round pipeline, one incident session and one local
log — switching screens never discards state, and a screen is never left
showing a round older than the shell's latest.

| Key | Screen | What it shows |
|---|---|---|
| `d` | Dashboard | Live 0–100 score, trend sparkline, per-probe results with a Where column (place · distance · AS number, v0.16), diagnosis, incident transitions |
| `n` | Network | Every interface (name, type, state, addresses), the detected gateway, and a "Your line" block naming your own place and network from the same GeoLite2 sources (v0.16) |
| `p` | Route | Traceroute to any host: per-hop hostnames, network ownership (AS number and organization), country, loss, RTT, churn verdict |
| `e` | Evidence | The full evidence table (observed vs expected vs deviation), ruled-out list, plain-language explanation |
| `h` | History | Recent rounds from the local log with recomputed scores; `enter` opens a round's measurement detail |
| `s` | Services | Status board: your saved services pinned (★) plus every measured target's latest result per check; type a host to check it, 'name host' to save |

Screen-local keys: `r` means "refresh" wherever you are — run a round on
the dashboard/evidence screen, re-trace on the route screen, reload from
the log on history/services, re-discover on network (and re-ask your
line's place and network with it). `q` quits.

Notes:

- Round scores in the history screen are recomputed against the
  *current* personal baseline — the log cannot reconstruct the baseline
  as it stood at each round's time, and the screen says so rather than
  pretending otherwise (the same disclosure `history` and `report` make).
- The services board shows your saved services pinned at the top — a
  saved entry appears *before* its first check, with dashes for
  never-measured cells and "never" for last-seen — followed by every
  target the log holds. Saving from the board enables all five checks
  (the host is the last word you type); `netscope service add
  --checks` curates subsets.
- The route screen traces the configured DNS target on open; type
  another host and press enter to trace it.

## `netscope --version` (v0.11)

Print `netscope X.Y.Z` and exit. The number is read from the installed
package metadata — never a hardcoded copy — so it always matches the
build actually running. An uninstalled raw checkout (no
`pip install -e .`) reports `unknown` instead of guessing. The flag
short-circuits at the top level: it wins even when the rest of the
command line is nonsense.

## `netscope completions <shell>` (v0.11)

Print a hand-written tab-completion script — verbatim, plain text, ready
to be redirected into the shell's completion directory:

| Shell | Install |
|---|---|
| bash | `mkdir -p ~/.local/share/bash-completion/completions && netscope completions bash > ~/.local/share/bash-completion/completions/netscope` |
| zsh | `mkdir -p ~/.zfunc && netscope completions zsh > ~/.zfunc/_netscope`, then put `fpath=(~/.zfunc $fpath)` **before** `compinit` in `.zshrc` |
| fish | `mkdir -p ~/.config/fish/completions && netscope completions fish > ~/.config/fish/completions/netscope.fish` |

To try one out without installing: `source <(netscope completions bash)`.
The command short-circuits before any config file read or container
build — printing a static script needs none of that.

The scripts cover every command (including the `service` subcommands),
every per-command flag, `--version`, and the five `--checks` values
(bash completes the last segment of a comma-separated list, so
`icmp,d<TAB>` works). They are static on purpose: a completion that ran
`netscope` on every TAB press would be slower than the tool it
completes, and the trade-off — drift — is pinned shut by tests that
compare each script against the real parser surface.

## The man page (v0.11)

`docs/netscope.1` is rendered from the live argparse parser by
`scripts/gen_man.py` (`make man`): every command section, option,
positional placeholder, the exit codes, and the `~/.netscope` files.

```bash
man docs/netscope.1
# or install it system-wide:
install -m644 docs/netscope.1 /usr/local/share/man/man1/netscope.1
```

Because the page is generated, it cannot drift from the CLI: a test
re-renders it and compares byte for byte, so touching the CLI without
running `make man` fails the build. The committed page is never
hand-edited.
