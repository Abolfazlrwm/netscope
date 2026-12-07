"""
tests.resources

Close what a test opened, pass or fail (v0.24.1).

    repo = close_after_test(MeasurementRepository.open(":memory:"))

registers anything with a close() -- a repository, a Container, a raw
sqlite3 connection -- and tests/conftest.py closes every registered
resource when the test that opened it ends. Registration is explicit at
each call site on purpose: a resource the product itself forgets to
close is never swept up here, so the test suite still notices it.
"""

from __future__ import annotations

from typing import Protocol, TypeVar


class Closeable(Protocol):
    def close(self) -> None: ...


ResourceT = TypeVar("ResourceT", bound=Closeable)

_registered: list[Closeable] = []


def close_after_test(resource: ResourceT) -> ResourceT:
    """Register `resource` to be closed when the current test ends, and
    return it unchanged."""
    _registered.append(resource)
    return resource


def close_registered() -> None:
    """Close every registered resource, newest first, and forget them."""
    while _registered:
        _registered.pop().close()
