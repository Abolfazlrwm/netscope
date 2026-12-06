"""
netscope.adapters.discovery.hostname_resolver

Reverse-DNS hostname resolution for traceroute hops -- best-effort,
bounded-time, off the hot path.

WHY THIS EXISTS
---------------
`netscope route` prints hop addresses; hostnames make routes humanly
readable ("one.hundredgige...-ix.lax1.att-gw.net" says far more than
"12.122.128.1"). The traceroute probe itself deliberately does NOT
resolve hostnames (icmplib doesn't, and resolution shouldn't slow or
complicate the measurement itself), so resolution is a separate,
optional enrichment the route-analysis use case applies when asked.

DESIGN
------
- A small pool of worker threads resolves hops concurrently: a 15-hop
  route resolves in the time of its slowest hop, not their sum.
- ONE deadline (`timeout`) bounds the whole batch. When it passes, the
  results gathered so far are returned and every lookup still in flight
  reads as None. The workers are daemon threads, so a lookup stuck in
  the OS resolver (stdlib `gethostbyaddr` has no timeout parameter) can
  neither delay the command's output nor block interpreter exit.

  v0.24: the previous ThreadPoolExecutor version could not keep that
  promise -- leaving its `with` block waits for EVERY submitted lookup,
  and the per-future timeouts ran one after another -- so on a network
  with a slow or black-holed reverse resolver, `netscope route` hung for
  as long as the slowest lookup took, whatever `timeout` said.
- Never raises: any failure per hop (NXDOMAIN, timeout, no reverse
  record, a broken resolver function) leaves that hop's hostname None.
"""

from __future__ import annotations

import queue
import socket
import threading
import time
from collections.abc import Callable


def _resolve_one(address: str) -> str | None:
    """Single reverse-DNS lookup. Returns the canonical hostname, or
    None if the address has none. Never raises."""
    try:
        hostname, _, _ = socket.gethostbyaddr(address)
        return hostname.rstrip(".") or None
    except (socket.herror, socket.gaierror, OSError, UnicodeError):
        return None


class HostnameResolver:
    """Concurrent, deadline-bounded reverse-DNS resolution for hop
    addresses. `timeout` bounds the *entire* batch, not each lookup.

    `resolve` replaces the per-address lookup (tests inject offline
    doubles); by default the module's `_resolve_one` is used, looked up
    at call time."""

    def __init__(self, timeout: float = 4.0, max_workers: int = 16, resolve: Callable[[str], str | None] | None = None):
        self._timeout = timeout
        self._max_workers = max(1, max_workers)
        self._resolve = resolve

    def _lookup(self, address: str) -> str | None:
        resolve = self._resolve if self._resolve is not None else _resolve_one
        try:
            return resolve(address)
        except Exception:  # noqa: BLE001 -- enrichment must never propagate
            return None

    def resolve_all(self, addresses: list[str | None]) -> dict[str, str | None]:
        """Resolve every non-None address in `addresses` concurrently.

        Returns a mapping address -> hostname (or None where no hostname
        exists, resolution failed, or the batch deadline passed first).
        Deterministic output: every requested address gets a key, in
        first-seen order.
        """
        unique = list(dict.fromkeys(a for a in addresses if a))
        if not unique:
            return {}

        results: dict[str, str | None] = dict.fromkeys(unique)
        lock = threading.Lock()
        pending: queue.SimpleQueue[str] = queue.SimpleQueue()
        for address in unique:
            pending.put(address)

        def worker() -> None:
            while True:
                try:
                    address = pending.get_nowait()
                except queue.Empty:
                    return
                hostname = self._lookup(address)
                with lock:
                    results[address] = hostname

        threads = [threading.Thread(target=worker, name="netscope-rdns", daemon=True) for _ in range(min(self._max_workers, len(unique)))]
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + self._timeout
        for thread in threads:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            thread.join(remaining)
        with lock:
            # A snapshot: a lookup that finishes after the deadline must
            # not mutate the mapping the caller already holds.
            return dict(results)
