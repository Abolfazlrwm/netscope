"""
netscope.adapters.discovery.gateway_detector

Default-gateway detection adapter -- best-effort, cross-platform.

WHY THIS EXISTS
---------------
`netscope diagnose --gateway` localizes problems (local Wi-Fi/router vs.
ISP vs. destination), but until now the user had to know and type their
router's IP on every run. Most users don't. This adapter answers the
"what's my default gateway?" question automatically so the CLI can ask
it by default (see `ui/cli.py`'s `--gateway auto` handling and
app/gateway.py's auto-resolution policy).

PLATFORM STRATEGIES (first success wins, then cached)
------------------------------------------------------
- Linux: parse `/proc/net/route` -- the row whose destination column is
  00000000 carries the gateway as a little-endian hex address. Pure
  file read, no subprocess, no permissions needed.
- macOS: `route -n get default` -- parse the `gateway:` line.
- Windows: `route print 0.0.0.0` -- parse the `0.0.0.0  0.0.0.0
  <gateway>  ...` active-route row. The regex tolerates the variable
  whitespace/columns Windows uses across versions/locales.

CONTRACT
--------
- Never raises: any failure (unknown platform, missing tool, parse
  mismatch, timeout) returns None -- gateway detection is an
  optimization, and the diagnose pipeline already handles "no gateway
  measured" honestly (Hypothesis.INSUFFICIENT_EVIDENCE rather than a
  fabricated healthy local result).
- No hostname resolution, no network I/O to the gateway itself -- pure
  local OS introspection. ICMP-probing the gateway remains the probe
  layer's job.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

_PROC_NET_ROUTE = Path("/proc/net/route")


# /proc/net/route flag bits (linux/route.h): the route is usable, and it
# goes through a gateway (rather than being directly attached).
_RTF_UP = 0x0001
_RTF_GATEWAY = 0x0002


def _detect_linux() -> str | None:
    """Linux: the default route from /proc/net/route the kernel would use.

    With several default routes -- Ethernet and Wi-Fi at once, a VPN on
    top -- the kernel picks the lowest metric, and so does this (v0.24;
    it used to return whichever line came first, so on a docked laptop
    diagnose could probe the Wi-Fi router while traffic left by cable).
    Routes that are down or have no gateway are skipped. Rows carrying
    fewer columns than the kernel writes are read as far as they go.
    """
    try:
        lines = _PROC_NET_ROUTE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    best: tuple[int, str] | None = None
    for line in lines[1:]:  # first line is the header
        parts = line.split()
        if len(parts) < 3:
            continue
        destination, gateway = parts[1], parts[2]
        if destination != "00000000" or gateway == "00000000":
            continue
        try:
            flags = int(parts[3], 16) if len(parts) > 3 else _RTF_UP | _RTF_GATEWAY
            metric = int(parts[6]) if len(parts) > 6 else 0
            if len(parts) > 7 and int(parts[7], 16) != 0:
                continue  # a non-zero mask is not the default route
            packed = bytes.fromhex(gateway)
        except ValueError:
            continue
        if flags & (_RTF_UP | _RTF_GATEWAY) != (_RTF_UP | _RTF_GATEWAY):
            continue
        # /proc/net/route stores the IPv4 address little-endian.
        address = ".".join(str(b) for b in reversed(packed))
        if address.count(".") != 3 or address.startswith("0.0.0.0"):
            continue
        if best is None or metric < best[0]:
            best = (metric, address)
    return best[1] if best is not None else None


def _detect_macos() -> str | None:
    """macOS: ask `route -n get default` -- the kernel's own choice, so
    multiple default routes are already resolved by the OS."""
    if shutil.which("route") is None:
        return None
    try:
        out = subprocess.run(
            ["route", "-n", "get", "default"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=5,
            check=False,
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"^\s*gateway:\s*(\d{1,3}(?:\.\d{1,3}){3})\s*$", out, re.MULTILINE)
    return match.group(1) if match else None


# An ACTIVE default route row of `route print`: destination, netmask,
# gateway, interface, metric -- five columns. Persistent-route rows have
# four (no interface column) and the IPv6 table has its own layout, so
# matching this exact shape selects active IPv4 default routes without
# reading any section header -- which Windows translates ("Active
# Routes:" is "Aktive Routen:" on a German system).
_WINDOWS_DEFAULT_ROUTE = re.compile(r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\d{1,3}(?:\.\d{1,3}){3})\s+\d{1,3}(?:\.\d{1,3}){3}\s+(\d+)\s*$")


def _detect_windows() -> str | None:
    """Windows: the lowest-metric active default route from `route print`.

    v0.24: when a VPN or a second adapter adds another default route the
    lowest metric wins -- Windows' own rule (it used to be whichever row
    came first); persistent routes, which may point at a network that is
    not even connected, are never taken for the gateway in use; and the
    output is decoded with errors="replace": `route print` speaks the
    console's OEM code page, and on a localized system the strict locale
    decoding used before could raise UnicodeDecodeError straight out of
    `netscope diagnose`.
    """
    if shutil.which("route") is None:
        return None
    try:
        out = subprocess.run(
            ["route", "print", "0.0.0.0"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=5,
            check=False,
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return _lowest_metric_active_gateway(out)


def _lowest_metric_active_gateway(route_print_output: str) -> str | None:
    """The gateway of the lowest-metric active IPv4 default route in
    `route print` output (see _WINDOWS_DEFAULT_ROUTE), or None. Ties
    keep the first row, as Windows lists them."""
    best: tuple[int, str] | None = None
    for line in route_print_output.splitlines():
        match = _WINDOWS_DEFAULT_ROUTE.match(line)
        if match is None:
            continue
        gateway, metric = match.group(1), int(match.group(2))
        if best is None or metric < best[0]:
            best = (metric, gateway)
    return best[1] if best is not None else None


class GatewayDetector:
    """Detects the local default gateway, best-effort, per platform.

    `strategy` is injectable for tests (e.g. a lambda returning a fixed
    address); production code uses `detect_default_gateway()`, which
    picks the right platform strategy automatically.
    """

    def __init__(self, strategy=None):
        self._strategy = strategy

    def detect(self) -> str | None:
        if self._strategy is not None:
            return self._strategy()
        return detect_default_gateway()


def detect_default_gateway() -> str | None:
    """Best-effort default gateway address, or None if it can't be
    determined. Never raises."""
    if sys.platform.startswith("linux"):
        return _detect_linux()
    if sys.platform == "darwin":
        return _detect_macos()
    if sys.platform == "win32":
        return _detect_windows()
    return None
