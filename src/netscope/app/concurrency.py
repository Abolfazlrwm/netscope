"""
netscope.app.concurrency

Running a round's independent probes side by side (v0.24).

WHY
---
A diagnose round asks four independent questions (the gateway, the public
resolver's reachability, one DNS lookup, one HTTP fetch) and a service
check five. Each spends almost all of its time waiting on the network --
an unreachable target alone costs ~8 s of ping timeouts -- and before
v0.24 they ran one after another, so a round took the SUM of its probes
(`netscope diagnose` measured ~17.8 s on a network where one target was
down). Run side by side, a round takes about as long as its slowest probe.

WHY IT IS SAFE
--------------
The probes target different hosts and protocols and share no state.
icmplib gives every ping call its own identifier (a lock-protected
counter) and matches echo replies on (identifier, sequence), so parallel
sweeps never mistake one another's replies. The extra traffic is tiny --
an HTTP probe reads only its first bytes -- so concurrency does not skew
the readings it collects.

WHY IT IS A SEPARATE MODULE
---------------------------
`use_cases` is architecture-locked to orchestration-level imports; the
thread-pool mechanics live here, behind one function. The concurrency
level is the Container's `round_concurrency` policy: 1 (sequential, and
deterministic) unless the production wiring raises it.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import TypeVar

T = TypeVar("T")

#: A unit of independent probe work: called with no arguments, returns its result.
Task = Callable[[], T]


def run_independent(concurrency: int, tasks: Sequence[Callable[[], T]]) -> list[T]:
    """Run `tasks` and return their results in task order.

    Sequential (in order, on the calling thread) when `concurrency` is 1
    or less, or there is at most one task; otherwise on up to
    `concurrency` threads at once. An exception raised by any task
    propagates to the caller exactly as it would sequentially; every
    task has finished (or failed) before this returns.
    """
    if concurrency <= 1 or len(tasks) <= 1:
        return [task() for task in tasks]
    with ThreadPoolExecutor(max_workers=min(concurrency, len(tasks)), thread_name_prefix="netscope-probe") as pool:
        futures = [pool.submit(task) for task in tasks]
        return [future.result() for future in futures]
