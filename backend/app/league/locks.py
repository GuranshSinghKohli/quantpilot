"""Job locks. The token is compared on release. A lock is not extended.

The Redis form is ``SET key token NX EX ttl``. Tests use ``MemoryLock`` with
an injected clock so nothing here reads the wall clock.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Protocol


class JobLock(Protocol):
    def acquire(self, name: str, token: str, ttl: timedelta, now: datetime) -> bool: ...

    def release(self, name: str, token: str) -> bool: ...


class MemoryLock:
    """Same contract as the Redis lock, with expiry judged by ``now``."""

    def __init__(self) -> None:
        self.held: dict[str, tuple[str, datetime]] = {}

    def acquire(self, name: str, token: str, ttl: timedelta, now: datetime) -> bool:
        current = self.held.get(name)
        if current is not None and current[1] > now:
            return False
        self.held[name] = (token, now + ttl)
        return True

    def release(self, name: str, token: str) -> bool:
        current = self.held.get(name)
        if current is None or current[0] != token:
            return False
        del self.held[name]
        return True


def lock_token() -> str:
    return uuid.uuid4().hex
