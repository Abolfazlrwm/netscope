# Support — the front desk

NetScope is one maintainer working in the open, in spare time. There is no
paid support and no SLA — but there is a well-trodden path to an answer, and
the repo's own doctor sits at the front desk. This file is the map of where
each kind of question belongs, so a stranger's first knock lands on the
right door.

## Ask the doctor first

Most "NetScope is broken" reports are the install, not the network — and
`netscope doctor` names which part of the house produced it:

```bash
netscope doctor          # the verdict table, one honest word per row
netscope doctor --json   # the same answer, machine-readable
```

It re-reads the config file (including the typo'd keys that have been doing
nothing), checks the database's schema era and integrity, the gateway
detection, the ICMP privilege, one DNS resolution through the wired probe,
and the age of the optional GeoIP files. Its output already answers half of
the questions any bug report gets asked in follow-up. What it deliberately
does not answer is whether the *network* is healthy — that is
`netscope diagnose`'s job (`adr-020`: the doctor probes the house, never
the road).

## Read this first

- [`docs/usage/`](docs/usage/index.md) — install, quickstart, every command,
  configuration, JSON output, GeoIP setup.
- [`docs/usage/commands.md`](docs/usage/commands.md) — the full command
  reference, the doctor included.
- [`docs/architecture/adr-020-the-doctor.md`](docs/architecture/adr-020-the-doctor.md)
  — what the doctor checks and why.
- [`docs/architecture/future-roadmap.md`](docs/architecture/future-roadmap.md)
  — what shipped, what is planned, and what is deliberately absent.

## Where to ask

| You need… | Door |
|---|---|
| A setup or usage question answered | [Discussions · Q&A](https://github.com/Abolfazlrwm/netscope/discussions/categories/q-a) |
| To show what you built on top of NetScope | [Discussions · Show and tell](https://github.com/Abolfazlrwm/netscope/discussions/categories/show-and-tell) |
| A crash, a wrong verdict, a lie in the output | [Bug report form](https://github.com/Abolfazlrwm/netscope/issues/new?template=bug_report.yml) |
| A capability you miss | [Feature request form](https://github.com/Abolfazlrwm/netscope/issues/new?template=feature_request.yml) |
| To report a vulnerability | **Privately**, per [`SECURITY.md`](.github/SECURITY.md) — never a public issue |

Every issue, discussion and pull request is covered by the
[`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md).

## What makes an answer fast

- the exact command and its full output (`--json` where the command has one)
- `netscope doctor`'s table or JSON — the fastest diagnosis a question can
  carry
- the OS and Python version (the doctor's first row names both)
- the config file's verdict, if one exists (`~/.netscope/config.toml`) —
  the doctor re-reads it, so pasting its row works

## The scope line

NetScope measures and diagnoses; it does not fix networks, and it never
uploads anything. The evidence that your ISP's evening slowdown is real
comes from `netscope diagnose`, the drift watch and the history tables —
the complaint itself goes to the ISP, with the tables attached.
