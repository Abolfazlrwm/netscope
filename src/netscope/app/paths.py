"""
netscope.app.paths

Where NetScope keeps its state -- one answer, in one place (v0.24).

Everything NetScope stores or reads lives in one data directory: the
config file, the measurement database, and the optional GeoLite2/ipasn
lookup files. By default that is `~/.netscope`. Setting the environment
variable NETSCOPE_HOME moves all of it at once:

    NETSCOPE_HOME=/var/lib/netscope netscope monitor     # a service account
    NETSCOPE_HOME=~/netscope-office netscope diagnose    # a second profile
    docker run -e NETSCOPE_HOME=/data -v netscope:/data ...

Before v0.24 the location was hard-wired in five modules, so containers
(where state belongs on a volume), CI jobs, separate profiles and
testing the real CLI without touching the user's home all meant
patching code.

The app layer resolves these paths; the persistence layer never reads
the environment -- the composition root hands it an explicit path.
"""

from __future__ import annotations

import os
from pathlib import Path

#: The environment variable that relocates the data directory.
ENV_VAR = "NETSCOPE_HOME"


def data_dir() -> Path:
    """The data directory: $NETSCOPE_HOME (with `~` expanded) when set
    and non-blank, else `~/.netscope`. Never created here -- the
    database layer creates it on first write."""
    override = os.environ.get(ENV_VAR, "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".netscope"


def data_dir_source() -> str:
    """Where the data directory came from: the variable's name, or
    "default" -- what the doctor tells a user wondering why their data
    is not where they expected."""
    return ENV_VAR if os.environ.get(ENV_VAR, "").strip() else "default"


def config_path() -> Path:
    return data_dir() / "config.toml"


def database_path() -> Path:
    return data_dir() / "netscope.db"


def geo_db_path() -> Path:
    return data_dir() / "GeoLite2-City.mmdb"


def asn_mmdb_path() -> Path:
    return data_dir() / "GeoLite2-ASN.mmdb"


def ipasn_path() -> Path:
    return data_dir() / "ipasn.dat"
