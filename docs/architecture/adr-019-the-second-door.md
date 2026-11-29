# ADR-019: The second door -- the demo mirrors onto Vercel's edge

**Status:** Accepted (v0.21, 2026-11)
**Companion:** `adr-017` (the storefront -- why the demo exists at all),
`adr-006` (dependency strategy -- why the Python side of this decision is
empty)

## Context

TASK-056 put a real `netscope report --html` artifact and a landing page on
GitHub Pages: the honesty rule as the demo's selling point, built from the
repo on every push that touches `demo/**`, no secrets involved (`adr-017`).
But Pages is exactly one door. A stranger following the README's link gets
the demo through whatever route github.io happens to have that day, from
whatever edge node their region gets -- and when that route is slow or
unreachable, the product's first impression is a spinning tab. The
storefront principle says the front door is part of the product experience;
a single-door storefront is a single point of presentation failure. The
roadmap reserved the next item for exactly this: a mirror, not a move.

Four constraints shaped the design:

1. **One artifact, two doors.** The mirror must serve the same bytes from
   `demo/` -- no fork of the content, no second source of truth to drift.
   Pages stays canonical; the mirror exists so the canonical door is not
   the only one.
2. **Zero product code, zero new Python dependencies.** The demo is two
   static HTML files. Anything that smells like a build step, a bundler or
   a runtime would be a dependency wearing a wig (`adr-006`).
3. **It must follow `main` automatically.** A mirror that lags behind the
   repo is a lie with better latency: whatever ships to Pages must ship to
   the mirror too, from the same commits, in the same pipeline.
4. **The secrets belong to the deployer, not the product.** PyPI got the
   zero-secret story (Trusted Publishing, `adr-017`'s TASK-060); a static
   mirror can't use OIDC that way, so the Vercel token lives encrypted in
   Actions secrets, is read only by the deploy step, and grants nothing
   near the product code or the Python package.

## Decision

- **`demo/vercel.json` is the entire configuration.** `cleanUrls` +
  `trailingSlash: false` (so `report.html` also answers at `/report`) and
  three security headers -- `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy:
  strict-origin-when-cross-origin` -- on everything. No build command, no
  framework preset: static files are served as they are committed.
- **`deploy-demo.yml` follows `main`.** On every push touching `demo/**`
  (or by hand, via `workflow_dispatch`), the workflow checks out, installs
  the vercel CLI and deploys the `demo/` directory with `--prod`, reading
  `VERCEL_TOKEN` / `VERCEL_ORG_ID` / `VERCEL_PROJECT_ID` from Actions
  secrets. A `concurrency` group collapses a burst of pushes into the
  newest deploy instead of queueing a train. Token permissions are capped
  at `contents: read`, like every other workflow here.
- **The first deployment was pushed by hand** (the deployments API, files
  inlined) so the door opened before the workflow existed; CI keeps it
  warm from the first commit after this one. The project's default domain
  -- `netscope-three.vercel.app` (the `netscope` subdomain was taken
  globally) -- is the URL the README and the demo footer link to.
- **Pages stays canonical.** The README, the demo footer and the repo
  homepage still name github.io first; the Vercel door is presented as
  what it is -- the same page, mirrored, for when the first route is slow.

## Reason / Alternatives / Trade-offs

- *Why not move to Vercel entirely?* Pages is built from the repo with
  GitHub's own OIDC and zero secrets; keeping it canonical keeps the demo
  provably born from the code it demos. The mirror adds a door, not a
  dependency -- and a third-party deploy target that became load-bearing
  for the *only* copy of the storefront would be a risk disguised as an
  upgrade.
- *Why not a custom domain?* It costs money and buys nothing the two
  doors don't already cover; the honest default alias is on brand for a
  project whose first release cadence was hand-made.
- *Why the `paths` filter instead of deploying on every push?* The mirror
  only changes when the demo changes; waking a deployer on every Python
  commit is noise for the Actions minutes and latency for nothing.
- Zero new Python dependencies -- the twelfth consecutive release keeps
  `adr-006` true.
