"""Hold the league schema lock for every test in this directory.

Two QA scripts on 2026-11-28 overlapped. The second `downgrade base` dropped
league.bars while the first suite was inside the replay test. This process
holds the advisory lock until it exits, so another migration waits.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine.url import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool

from app.league.local_url import LeagueDatabaseRefused, assert_localhost_database_url
from app.league.schema_lock import ENV_HELD, SCHEMA_LOCK_KEY
from tests.unit.league.ci import in_ci

DEFAULT_URL = "postgresql://quantpilot:quantpilot@127.0.0.1:5433/quantpilot_test"
TEST_DATABASE = "quantpilot_test"
_LOCK = text("SELECT pg_advisory_lock(CAST(:key AS bigint))")
_UNLOCK = text("SELECT pg_advisory_unlock(CAST(:key AS bigint))")


@pytest.fixture(scope="session", autouse=True)
def league_schema_lock():
    raw = os.environ.get("LEAGUE_TEST_DATABASE_URL", DEFAULT_URL)
    try:
        url = assert_localhost_database_url(raw)
        if make_url(url).database != TEST_DATABASE:
            raise LeagueDatabaseRefused("League tests require quantpilot_test")
    except LeagueDatabaseRefused:
        if in_ci():
            raise
        yield
        return
    engine = create_engine(url, poolclass=NullPool)
    connection = None
    try:
        connection = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
        connection.execute(text("SELECT 1"))
    except OperationalError:
        if connection is not None:
            connection.close()
        engine.dispose()
        if in_ci():
            raise
        yield
        return
    connection.execute(_LOCK, {"key": SCHEMA_LOCK_KEY})
    os.environ[ENV_HELD] = "1"
    try:
        yield
    finally:
        try:
            connection.execute(_UNLOCK, {"key": SCHEMA_LOCK_KEY})
        finally:
            connection.close()
            engine.dispose()
            os.environ.pop(ENV_HELD, None)
