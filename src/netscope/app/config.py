"""
netscope.app.config

Centralized configuration (TASK-035), per
docs/architecture/architecture-decisions.md's "Configuration strategy"
decision: a single configuration object, loaded once in app's
composition root and passed down explicitly (never a global/singleton),
backed by TOML, with built-in defaults so NetScope runs with zero
required configuration.

WHY THIS LIVES IN app, NOT core
------------------------------------
Loading a TOML file is file I/O -- an infrastructure concern `core`
must stay free of (the same rule that keeps `sqlite3` out of `core`,
architecture-overview.md SS3's dependency table). The `NetScopeConfig`
*data* is a plain, otherwise-inert dataclass that could live in `core`,
but splitting a small, single-purpose config module across two packages
(a bare dataclass in `core`, a loader in `app`) would be over-
engineering for what future-roadmap.md's TASK-035 row itself offers as
one location ("`core/config.py`/`app/config.py` (new)"); this keeps
both together in `app`, next to the composition root that actually
uses it.

PYTHON VERSION NOTE
------------------------
architecture-decisions.md's "Configuration strategy" entry flags a
then-unresolved tension: TOML parsing via the stdlib `tomllib` needs
Python 3.11+, but `pyproject.toml` declared `>=3.10` (chosen before any
task needed TOML), and explicitly says resolving this is "a decision to
make at implementation time" -- i.e. now, by this task. This task
raises the floor to `>=3.11` (see `pyproject.toml`) rather than adding
the `tomli` backport as a new dependency: the project's own primary
development environment is Windows/Python 3.13 (repository handover
notes), so the floor change costs nothing in practice, and it satisfies
"no new dependency unless explicitly required" more directly than
adding one would.

WHAT THIS MODULE DOES NOT DO
---------------------------------
Does not centralize *every* hardcoded value in the codebase -- only the
ones architecture-decisions.md's Configuration strategy names
explicitly ("target hosts, timeouts, sample counts... scattered ...
PUBLIC_DNS, PUBLIC_CDN_HTTP [in ui/cli.py]"). This task's own scope is
those named CLI-level target constants; probe-internal defaults
(timeouts, ping counts inside adapters/probes/*) are unchanged --
centralizing those is a larger, separately-scoped concern this task
does not expand into.
"""

from __future__ import annotations

import ipaddress
import math
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

from netscope.app import paths

# The config file inside the data directory -- ~/.netscope unless the
# NETSCOPE_HOME environment variable moves it (app/paths.py, v0.24).
DEFAULT_CONFIG_PATH = paths.config_path()

# The only NetScopeConfig fields load_config() will accept from a TOML
# file -- an unrecognized key is ignored (see load_config's docstring)
# rather than silently becoming an unintended dataclass field.
_KNOWN_FIELDS = frozenset(
    {
        "public_dns_target",
        "dns_lookup_domain",
        "public_cdn_url",
        "gateway",
        "bandwidth_url",
        "bandwidth_seconds",
        "geo_db_path",
        "home_ip",
        "home_latitude",
        "home_longitude",
        "asn_db_path",
    }
)


@dataclass
class NetScopeConfig:
    """NetScope's single configuration object. Every field has a
    built-in default -- NetScope runs with zero required configuration
    (architecture-decisions.md's explicit requirement). Passed down
    explicitly to whichever `app` use case needs it; never read from a
    global/singleton (same decision document).

    Fields map 1:1 onto the constants architecture-decisions.md's audit
    names as scattered: `public_dns_target`/`public_cdn_url` replace
    `ui/cli.py`'s old module-level `PUBLIC_DNS`/`PUBLIC_CDN_HTTP`;
    `dns_lookup_domain` replaces the domain name that was inline string
    literal in the same file; `gateway` gives the `--gateway` CLI flag
    a configurable default so it doesn't have to be passed on every
    invocation (the flag, when given, still overrides this).
    """

    public_dns_target: str = "1.1.1.1"
    dns_lookup_domain: str = "example.com"
    public_cdn_url: str = "https://www.cloudflare.com/"
    gateway: str | None = None
    # The endpoint the `speed` command downloads from. The byte count in
    # the query is the SERVER's cap, not a fixed download size -- the
    # probe stops at `bandwidth_seconds` regardless, so a large cap
    # never means a large download on a slow link.
    bandwidth_url: str = "https://speed.cloudflare.com/__down?bytes=104857600"
    bandwidth_seconds: float = 6.0

    # GeoIP enrichment (v0.12): the mmdb database file is the USER'S
    # own GeoLite2-City download (EULA -- NetScope never ships or
    # fetches one; None means the standard ~/.netscope location). The
    # user's own location comes either as explicit coordinates or as
    # an IP to look up in the same database -- distance is only ever
    # computed when both sides of it are known, never guessed.
    geo_db_path: str | None = None
    home_ip: str | None = None
    home_latitude: float | None = None
    home_longitude: float | None = None

    # ASN ownership enrichment (v0.14): the GeoLite2-ASN mmdb file is
    # the USER'S own download (the same EULA discipline as the City
    # edition -- NetScope never ships or fetches one; None means the
    # standard ~/.netscope location). When it exists it is the
    # preferred ownership source -- number AND organization name;
    # the legacy `ipasn.dat` text table stays the fallback.
    asn_db_path: str | None = None


class ConfigError(ValueError):
    """config.toml exists but cannot be used: unreadable, not valid TOML,
    or a recognized key holding a value of the wrong type or range.

    `problems` lists every issue found, so the user fixes the file in one
    pass instead of one error per run. Raised by `load_config`; the CLI
    prints it as one clean message (exit 2), and `netscope doctor` reports
    it as a failure row while running on built-in defaults (v0.24)."""

    def __init__(self, path: Path, problems: list[str]) -> None:
        super().__init__(f"{path}: " + "; ".join(problems))
        self.path = path
        self.problems = list(problems)


def _is_number(value: object) -> TypeGuard[int | float]:
    # bool is an int subclass in Python, and TOML `true` must never pass
    # for a number of seconds or a latitude.
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _check_text(key: str, value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return f"{key} must be a non-empty string (got {value!r})"
    return None


def _check_ip(key: str, value: object) -> str | None:
    problem = _check_text(key, value)
    if problem is not None:
        return problem
    try:
        ipaddress.ip_address(str(value).strip())
    except ValueError:
        return f"{key} must be an IP address (got {value!r})"
    return None


def _check_positive(key: str, value: object) -> str | None:
    if not _is_number(value) or float(value) <= 0:
        return f"{key} must be a positive number (got {value!r})"
    return None


def _range_check(low: float, high: float) -> Callable[[str, object], str | None]:
    def check(key: str, value: object) -> str | None:
        if not _is_number(value) or not low <= float(value) <= high:
            return f"{key} must be a number between {low:g} and {high:g} (got {value!r})"
        return None

    return check


# How each recognized key is validated. Every NetScopeConfig field is
# listed here, and the two sets are kept equal by a test, so a new field
# cannot ship unvalidated.
_VALIDATORS: dict[str, Callable[[str, object], str | None]] = {
    "public_dns_target": _check_text,
    "dns_lookup_domain": _check_text,
    "public_cdn_url": _check_text,
    "gateway": _check_text,
    "bandwidth_url": _check_text,
    "bandwidth_seconds": _check_positive,
    "geo_db_path": _check_text,
    "home_ip": _check_ip,
    "home_latitude": _range_check(-90.0, 90.0),
    "home_longitude": _range_check(-180.0, 180.0),
    "asn_db_path": _check_text,
}


def validate_config_data(data: dict) -> list[str]:
    """Every problem with the recognized keys of a parsed config.toml,
    as human-readable sentences; [] when the values are usable. Unknown
    keys are not problems here -- they are ignored by `load_config` and
    named by the doctor as the typos they usually are."""
    problems: list[str] = []
    for key, value in data.items():
        validator = _VALIDATORS.get(key)
        if validator is None:
            continue
        problem = validator(key, value)
        if problem is not None:
            problems.append(problem)
    has_latitude = "home_latitude" in data
    has_longitude = "home_longitude" in data
    if has_latitude != has_longitude:
        problems.append("home_latitude and home_longitude must be set together (a single coordinate locates nothing)")
    return problems


def read_config_data(path: Path) -> dict:
    """The parsed TOML table at `path`, or ConfigError when the file
    cannot be read or is not valid TOML."""
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(path, [f"not valid TOML: {exc}"]) from exc
    except OSError as exc:
        raise ConfigError(path, [f"cannot be read: {exc.strerror or exc}"]) from exc


def load_config(path: Path | None = None) -> NetScopeConfig:
    """Load NetScopeConfig from a TOML file at `path` (default
    `~/.netscope/config.toml`), or return built-in defaults unchanged
    if the file doesn't exist -- a missing config file is not an error,
    per NetScope's "zero required configuration" requirement.

    Keys in the TOML file that aren't a known NetScopeConfig field are
    ignored rather than raising -- a typo'd or future/unknown key doesn't
    crash NetScope (`netscope doctor` names them).

    Known keys ARE validated (v0.24): before, any TOML value was passed
    straight into the dataclass, so `bandwidth_seconds = "fast"` crashed
    `netscope speed` with a TypeError deep inside the probe, and an
    unparsable file crashed every command -- `doctor` included -- with a
    raw traceback. Now a bad file raises ConfigError naming every
    problem at once. String values are stripped of surrounding
    whitespace and coordinates arrive as floats.
    """
    path = path if path is not None else DEFAULT_CONFIG_PATH
    if not path.exists():
        return NetScopeConfig()
    data = read_config_data(path)
    problems = validate_config_data(data)
    if problems:
        raise ConfigError(path, problems)
    kwargs: dict = {}
    for key, value in data.items():
        if key not in _KNOWN_FIELDS:
            continue
        if isinstance(value, str):
            value = value.strip()
        elif key in ("home_latitude", "home_longitude", "bandwidth_seconds"):
            value = float(value)
        kwargs[key] = value
    return NetScopeConfig(**kwargs)
