"""PostgreSQL fixtures for the integration tier.

TEST_DATABASE_URL identifies the local reference database. The integration
engine lives in a different, short-lived pgvector container: even an isolated
schema cannot contain the database-wide DROP EXTENSION in migration 0011.
"""

from __future__ import annotations

import os
import subprocess
import time
from typing import Iterator

import pytest
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session

from app.core.db import build_engine
from app.core.migrations import upgrade_to_head
from app.league.local_url import assert_localhost_database_url

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "").strip()


def pytest_collection_modifyitems(config, items):
    here = os.path.dirname(__file__)
    skip = pytest.mark.skip(reason="TEST_DATABASE_URL not set")
    for item in items:
        if str(item.fspath).startswith(here):
            item.add_marker(pytest.mark.integration)
            if not TEST_DATABASE_URL:
                item.add_marker(skip)


def _docker(*args: str) -> str:
    return subprocess.check_output(["docker", *args], text=True, timeout=120).strip()


def _validate_reference(url: str) -> None:
    parsed = make_url(assert_localhost_database_url(url))
    if parsed.database != "quantpilot_test" or parsed.query:
        raise ValueError("Integration tests require a local quantpilot_test URL without options")


@pytest.fixture(scope="session")
def reference_engine() -> Iterator[Engine]:
    _validate_reference(TEST_DATABASE_URL)
    engine = build_engine(TEST_DATABASE_URL)
    try:
        with engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT current_database()").scalar_one() == "quantpilot_test"
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def pg_engine(reference_engine: Engine) -> Iterator[Engine]:
    container = _docker(
        "run", "--rm", "-d", "--tmpfs", "/var/lib/postgresql/data",
        "-p", "127.0.0.1::5432", "-e", "POSTGRES_USER=quantpilot",
        "-e", "POSTGRES_PASSWORD=quantpilot", "-e", "POSTGRES_DB=quantpilot_test",
        "--health-cmd", "pg_isready -h 127.0.0.1 -U quantpilot -d quantpilot_test",
        "--health-interval", "1s", "--health-retries", "45", "pgvector/pgvector:pg16",
    )
    try:
        deadline = time.monotonic() + 60
        while _docker("inspect", "--format", "{{.State.Health.Status}}", container) != "healthy":
            if time.monotonic() >= deadline:
                pytest.fail("Disposable integration Postgres did not become ready")
            time.sleep(0.5)
        address = _docker("port", container, "5432/tcp")
        host, port = address.split(":")
        if host != "127.0.0.1" or int(port) == (reference_engine.url.port or 5432):
            pytest.fail("Expected a separate loopback integration Postgres")
        engine = build_engine(f"postgresql://quantpilot:quantpilot@{address}/quantpilot_test")
        try:
            with engine.connect() as conn:
                database, league = conn.exec_driver_sql(
                    "SELECT current_database(), to_regnamespace('league')"
                ).one()
                if database != "quantpilot_test" or league is not None:
                    pytest.fail("Expected a fresh quantpilot_test without League objects")
            upgrade_to_head(engine)
            yield engine
        finally:
            engine.dispose()
    finally:
        _docker("stop", "--time", "5", container)


@pytest.fixture()
def db(pg_engine: Engine) -> Iterator[Session]:
    """A session whose work is rolled back after each test, including commits
    made inside nested transactions (SAVEPOINTs)."""
    conn = pg_engine.connect()
    outer = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        conn.close()
