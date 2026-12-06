# Configuration

NetScope is zero-required-configuration: without a config file everything uses
sensible defaults. Optional configuration lives in the **data directory**:

```text
~/.netscope/config.toml
```

## The data directory and `NETSCOPE_HOME` (v0.24)

Everything NetScope stores or reads lives in one directory — `config.toml`,
the measurement database `netscope.db`, and the optional `GeoLite2-City.mmdb`,
`GeoLite2-ASN.mmdb` and `ipasn.dat` lookup files. By default that is
`~/.netscope`. The `NETSCOPE_HOME` environment variable moves all of it at once:

```bash
NETSCOPE_HOME=/var/lib/netscope netscope monitor      # a service account
NETSCOPE_HOME=~/netscope-office netscope diagnose     # a second profile
docker run -e NETSCOPE_HOME=/data -v netscope:/data ...   # state on a volume
```

Profiles never see each other's history or baselines. `netscope doctor` names
the data directory in use (and says when `NETSCOPE_HOME` chose it).

## Validation

Unknown keys are ignored rather than rejected — a typo never crashes a probe
run, and `netscope doctor` names unknown keys as the typos they usually are.

Known keys **are** validated (v0.24): a value of the wrong type or range —
`bandwidth_seconds = "fast"`, `home_latitude = 120`, a `home_ip` that is not
an IP — stops every command with one message naming every problem at once
(exit code 2). `netscope doctor` keeps running on built-in defaults and reports
the file as a failure row, so the tool that diagnoses a broken install still
works when the config is the broken part.

## Keys

| Key | Type | Default | Meaning |
|---|---|---|---|
| `gateway` | string | *(auto-detect)* | gateway to probe in `diagnose`/`monitor`: an IP, or leave unset for OS auto-detection (the lowest-metric active default route) |
| `public_dns_target` | string | `1.1.1.1` | the DNS resolver probed for upstream resolution health |
| `dns_lookup_domain` | string | `example.com` | the name resolved in diagnostic rounds |
| `public_cdn_url` | string | `https://www.cloudflare.com/` | the public HTTP(S) target of a diagnostic round |
| `bandwidth_url` | string | Cloudflare's speed endpoint | the download endpoint `netscope speed` measures |
| `bandwidth_seconds` | positive number | `6.0` | the speed measurement window in seconds |
| `geo_db_path` | string | `<data dir>/GeoLite2-City.mmdb` | your own GeoLite2-City database file for the optional geo/distance feature ([setup guide](geoip.md)) |
| `home_ip` | IP address | *(none)* | your public IP, looked up in the same database to compute distance — or use the coordinates below |
| `home_latitude` | number, −90…90 | *(none)* | your latitude (wins over `home_ip` when both are set; set together with `home_longitude`) |
| `home_longitude` | number, −180…180 | *(none)* | your longitude |
| `asn_db_path` | string | `<data dir>/GeoLite2-ASN.mmdb` | your own GeoLite2-ASN database for ownership enrichment (AS number + organization name); the legacy `ipasn.dat` text table stays the fallback ([setup guide](geoip.md)) |

### Example

```toml
gateway = "192.168.1.1"
public_cdn_url = "https://www.gstatic.com/generate_204"
bandwidth_url = "https://speed.example/down?bytes=104857600"
bandwidth_seconds = 10.0
geo_db_path = "D:/geo/GeoLite2-City.mmdb"
home_latitude = 35.6892
home_longitude = 51.3890
```

## The local database

`netscope.db` (SQLite, in the data directory) holds everything NetScope
remembers:

| Table | Contents |
|---|---|
| `measurements` | one row per probe reading — the evidence log every command reads |
| `metric_baselines` | your personal latency/packet-loss baseline per target (Welford: count/mean/M²) |
| `throughput_baselines` | your personal throughput baseline per target (v0.4, its own store — a download reading never poses as latency) |
| `jitter_baselines` | your personal jitter baseline per target (v0.13) |
| `services` | the saved service list (v0.7) |
| `route_snapshots`, `route_hops` | every traced route, for the churn verdict (v0.8) |

Delete the file and NetScope starts learning from scratch; nothing is cached
anywhere else.

- **Schema evolution is additive and forward-only.** The version is tracked
  with `PRAGMA user_version` (currently 5 — v0.24 added one index). Opening an
  older database migrates it in place without touching a row; a database
  written by a *newer* NetScope is refused, left untouched, with a message to
  upgrade (v0.24 — earlier releases silently re-stamped it).
- **Several processes can share it.** The file uses write-ahead logging (v0.24):
  a long `report` read no longer blocks a running `monitor`, and you will see
  `netscope.db-wal` / `netscope.db-shm` companion files next to it. Learned
  baselines are persisted by *merging* each round's new observations into the
  stored state, so concurrent processes never erase each other's learning.
- **Retention is yours to choose.** The log only grows on its own — a 30-second
  `monitor` writes about 11,500 rows a day. `netscope prune --older-than DAYS`
  removes old raw history (never the learned baselines or saved services); add
  `--vacuum` to hand the space back to the disk. See the
  [command reference](commands.md#netscope-prune---older-than-days-v024).
