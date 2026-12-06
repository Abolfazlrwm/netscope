# ADR-021: Fake the operating system, not the probes

**Status:** Accepted (v0.24, 2026-12)
**Companion:** `adr-002` (probe adapters -- the boundary the audit tested
through), `adr-005` (persistence -- the repository contract `merge()` extends),
`adr-006` (dependency policy -- floors are now tested, not asserted)

## Context

v0.24 was a full engineering audit of v0.23: every module read, every suspected
defect reproduced against the real code before it was fixed. The most important
finding was not a single bug but how the worst one survived twenty-three
releases. `netscope check <host>` raised `TypeError` on every real run with the
default check set: the TCP/TLS adapters (TASK-016) required a `port` option,
and the service-check pipeline built later (TASK-032+) called `probe.run(host)`
without one. Every pipeline test injected a fake *probe* that accepted any
call, so the suite exercised the pipeline's logic against an interface the real
adapters did not implement. 1,047 green tests, and the headline command crashed.

The other findings had the same shape -- each layer correct in isolation, wrong
at a seam: the baseline repository's documented "save mirrors memory" contract
was sound for one process and silently destructive for two; the TUI learned
rounds into the baseline but never logged them; the declared `textual>=1.0.0`
floor had never been installed.

## Decision

1. **Pipelines are tested through the real adapters, with only the OS edge
   faked** (`socket`, `getaddrinfo`, `ssl`, `icmplib`, dnspython's `Resolver`).
   Probe-level fakes remain the right tool for use-case logic; they are no
   longer the only thing standing between the CLI and production. See
   `tests/test_service_check_pipeline.py`.
2. **Learning is persisted by merging, never mirroring.** Rounds hand the
   repository only what they observed; `BaselineRepository.merge()` folds it into
   the stored rows with the exact parallel-Welford combination inside a
   `BEGIN IMMEDIATE` transaction. `save()` keeps its mirror semantics for
   explicit replacement. Several NetScope processes over one database is the
   normal case (monitor + TUI + ad-hoc commands), not an edge case.
3. **The schema moves forward only.** A database from a newer release is
   refused, untouched; every open failure becomes one persistence-level error
   the composition root translates for the UI. The doctor runs without storage
   so it can still report the database it could not open. File databases use
   WAL so readers never block the monitor's writes.
4. **Untrusted text is never markup.** Anything user- or network-controlled is
   escaped or wrapped in `Text` before Rich/Textual sees it. CSV text cells are
   formula-neutralized. Parsers of third-party files fail closed: the MMDB reader
   bounds depth, rejects pointer-to-pointer and bounds-checks every payload.
5. **Concurrency is an injected policy.** `Container.round_concurrency` defaults
   to 1 (deterministic, for every hand-built test container) and the production
   composition root raises it; the thread-pool mechanics live in
   `app/concurrency.py`, outside the architecture-locked `use_cases` module.
6. **Targets carry their own shape.** `core/targets.py` is the one parser of
   `host`, `host:port`, `[v6]:port` and URLs; TCP/TLS default to port 443, the
   port the HTTP check also lands on.
7. **Destructive operations are explicit.** Retention (`netscope prune`) never
   runs on its own, requires the window, never touches learned baselines or
   saved services, and has a dry run.
8. **Declared dependency floors are installed and tested in CI**
   (`.github/constraints-min.txt`), on the oldest supported Python.

## Reason / Alternatives / Trade-offs

- *Contract tests instead of OS-edge fakes* (pin that every adapter accepts
  `run(target)` alone) would have caught the TypeError too, but not the false
  DNS timeout, the trust-store gap or the DNS-time-in-TCP-latency error, which
  live below the adapter interface. OS-edge fakes cost more setup per test;
  they are reserved for the pipeline seams.
- *Delta tracking inside `UserBaseline`* (remember what was loaded, persist the
  difference on save) would have kept a single `save()` call, but couples a core
  model to persistence bookkeeping and makes "what does save do?" depend on
  hidden state. An explicit `merge(delta)` is one more port method and no magic.
- *Downgrading gracefully* (opening a newer database read-only) was rejected:
  this release cannot know what a later schema means, so refusing with a clear
  message is the only honest option.
- *Always-on concurrency* would have forced order-sensitive tests to change
  meaning; an injected policy keeps them deterministic and exercises real
  concurrency in dedicated tests.
- WAL adds two companion files next to the database and does not work on some
  network filesystems; SQLite then keeps the previous journal mode silently,
  which is the pre-v0.24 behavior, so the trade costs nothing where it cannot
  help.
