"""One writer at a time for schema `league` on this machine.

Session-level advisory locks are per database. The test suite holds
SCHEMA_LOCK_KEY on quantpilot_test for the whole process. Alembic takes the
same key when it is started from a process that does not already hold it, so
a second `downgrade base` waits instead of dropping league.bars under a live
suite. Locks release when that connection closes.
"""

from __future__ import annotations

import os

from sqlalchemy import text

# Stable key. Not derived from a table name so a missing schema still locks.
SCHEMA_LOCK_KEY = 714201
ENV_HELD = "LEAGUE_SCHEMA_LOCK_HELD"

_LOCK = text("SELECT pg_advisory_lock(CAST(:key AS bigint))")
_UNLOCK = text("SELECT pg_advisory_unlock(CAST(:key AS bigint))")
_TRY = text("SELECT pg_try_advisory_lock(CAST(:key AS bigint))")


def schema_lock_held_by_this_process() -> bool:
    return os.environ.get(ENV_HELD) == "1"


def lock_for_migration(connection) -> bool:
    """Take the schema lock unless this process already holds it.

    Returns True when the caller must unlock. A suite that already holds the
    lock on another connection must not take it again: Postgres would wait on
    itself.
    """
    if schema_lock_held_by_this_process():
        return False
    connection.execute(_LOCK, {"key": SCHEMA_LOCK_KEY})
    connection.commit()
    return True


def unlock_for_migration(connection) -> None:
    connection.execute(_UNLOCK, {"key": SCHEMA_LOCK_KEY})
    connection.commit()


def try_schema_lock(connection) -> bool:
    """Non-blocking probe. Unlock immediately when it succeeds so the probe does not keep the lock."""
    got = connection.execute(_TRY, {"key": SCHEMA_LOCK_KEY}).scalar()
    if got:
        connection.execute(_UNLOCK, {"key": SCHEMA_LOCK_KEY})
        connection.commit()
    return bool(got)
