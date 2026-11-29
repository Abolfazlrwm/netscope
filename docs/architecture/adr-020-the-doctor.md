# ADR-020: The doctor probes the house, never the road

**Status:** Accepted (v0.22, 2026-11)
**Companion:** `adr-018` (the night shift -- the exit-code convention the
doctor borrows for its own contract), `adr-002` (probe adapters -- why the
doctor inspects capability without ever measuring)

## Context

Every diagnostic tool eventually gets asked the same question by its own
user: *is it you, or is it me?* NetScope has always answered the second
half -- its evidence tables, its diagnosis, its drift watch all speak about
the network under test. What it could never answer was the first half: when
`diagnose` says the gateway is unmeasurable and `route` renders without
ownership and `check` resolves nothing, the tool reports each absence
honestly but never steps back to say *here is which part of the install
produced all of this*. The untested-evidence principle made every
individual absence honest; nothing made their sum legible.

The trigger cases were all real, documented behaviors with no surface:

1. A typo'd config key (`gatewyay = ...`) is **silently ignored** by
   `load_config` -- by design, so a stray key never crashes a command --
   which means the user's mistake is invisible forever.
2. Raw-socket permission is optional on Linux/macOS (the unprivileged UDP
   fallback is documented), so an install can spend its whole life on the
   degraded path without anyone naming it.
3. The GeoLite2 files age past MaxMind's 30-day refresh rhythm and the
   place/distance answers keep coming -- just older than the EULA's own
   honesty bar, with nothing keeping score.
4. A database file at a schema era the running code does not own would
   break every command that touches the log, and nothing catches it before
   the first command does.

## Decision

- **`netscope doctor` inspects the install: config, database, gateway
  detection, ICMP capability, one DNS resolution, the optional GeoIP
  files.** Seven checks, one table, one overall word (healthy / warnings /
  failures), `--json` for machines. It lives in `app` (`doctor.py`) because
  it composes adapters and persistence with configuration -- the ADR-002
  role -- and because every one of its ambient dependencies is an injection
  point: the clock, the OS gateway, the socket privilege, the config
  location, the home directory. The doctor is date-immune and offline-safe
  by construction, the same lessons the drift suite taught in v0.15.
- **The doctor probes the house, never the road.** It creates no network
  traffic except the single DNS resolution it names as such, and its
  verdicts are about the tool's own install, never the network's health --
  an unreachable resolver is a *warn*, because being offline is a real
  state a doctor must not punish. Whether the network is any good remains
  `diagnose`'s business.
- **"Optional and absent" is healthy.** The GeoLite2 databases are the
  user's own optional downloads; the container's wiring calls a missing
  database "the normal state, never an error", and the doctor repeats
  exactly that -- naming what is off, never fabricating presence. Only age
  past the 30-day rhythm warns.
- **The exit code means "broken", never "could be nicer".** `0` unless the
  install cannot do its job: a config file that no longer parses, a
  database at a foreign schema era, a log that will not open. Warnings are
  advice and never take the exit code -- `netscope doctor || ...` in a
  setup script acts on real breakage only (`adr-018`'s convention, pointed
  at the tool itself this time).
- **The loader's silence becomes visible.** The config check re-reads the
  file the loader already consumed: unknown keys are named as the silently
  ignored mistakes they are. This is the doctor's whole reason to re-read
  what the process already knows -- the loader stays simple by design; the
  honesty surface is a separate, optional command.

## Reason / Alternatives / Trade-offs

- *Why not make the config loader strict instead?* A raising loader would
  turn a stray key into a crash for every command at once -- the exact
  fragility the loader's simplicity was chosen to avoid. The doctor makes
  the silence visible without making it dangerous.
- *Why one DNS resolution at all?* Because "is DNS broken?" is the most
  common first suspicion, and the doctor can answer it through the very
  adapter a real check would use -- one resolution, named, judgeable. Any
  more touching and the doctor would be measuring the road.
- *Why not fail on stale GeoLite2 databases?* The wiring degrades
  gracefully (missing ownership, absent distances -- never errors), so a
  stale database costs freshness, not function. A warning names it; a
  failure would lie about the consequence.
- Zero new dependencies -- the thirteenth consecutive release keeps
  `adr-006` true.
