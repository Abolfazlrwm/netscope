# Security Policy

## Supported versions

NetScope is currently in the 0.x beta series. Security fixes are provided
for the latest release line only; upgrade to the latest published version
before reporting an issue.

| Version | Supported |
| ------- | --------- |
| Latest 0.x release line | :white_check_mark: |
| Older releases | :x: |

## Reporting a vulnerability

NetScope is an offline diagnostic CLI: it probes the network you point it at
and stores results in its data directory (`~/.netscope/`, or `$NETSCOPE_HOME`).
It ships no network service and no telemetry, so the interesting attack
surfaces are limited — but they exist:

- probe targets are parsed from the CLI/config (`http_probe` URL handling,
  DNS name handling, `host:port` parsing in `core/targets.py`, traceroute
  packet crafting);
- the SQLite stores in the data directory (path handling, SQL — every value is
  a bound parameter);
- the hand-written MaxMind DB reader (`adapters/geoip.py`) and the ASN text
  loader (`adapters/lookups.py`) parse third-party files;
- network-controlled text reaches the terminal and exported files: error
  messages, DNS answers, redirect URLs, reverse-DNS hostnames, GeoLite2 names.

Hardening in place since v0.24: the MMDB reader bounds nesting depth, rejects
pointer-to-pointer chains and bounds-checks every payload, so a malformed file
fails closed instead of crashing; untrusted text is rendered verbatim, never
interpreted as Rich/Textual markup (no style or hyperlink injection); CSV
exports neutralize spreadsheet formulas; exports are written atomically.

Please report anything that lets a crafted target, config file, or lookup
database execute code, escape its directory, or exfiltrate data:

1. Open a **private vulnerability report** via GitHub's
   *Security → Report a vulnerability* on this repository. Do **not** open a
   public issue for security problems.
2. Include the exact command line, config, and a minimal reproduction.

You can expect an initial response within 72 hours and a fix or a mitigation
plan for confirmed issues in the next patch release.

## Scope notes

- NetScope intentionally performs active probing (ICMP, DNS, TCP, TLS, HTTP,
  traceroute). Only run it against networks and targets you are authorized to
  measure.
- Dependencies are declared as minimum versions in `pyproject.toml`; review the
  license notes in `NOTICE` (icmplib is LGPL-3.0 and dynamically imported).
