"""HTTP outage contracts. No lifespan, sockets, migrations, or provider calls."""

from unittest.mock import Mock

import psycopg2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.orm import sessionmaker

from app.core import db
from app.main import app
from app.services import readiness

client = TestClient(app)
GUEST = {"X-Guest-Id": "outage-test", "X-Request-Id": "outage-request"}
ID = "00000000-0000-0000-0000-000000000001"
OTHER = "00000000-0000-0000-0000-000000000002"


@pytest.fixture
def postgres_down(monkeypatch):
    # Exercise SQLAlchemy's real connection-error wrapping, even on SQLite CI.
    connect = Mock(side_effect=psycopg2.OperationalError("private-host connection refused"))
    engine = create_engine("postgresql+psycopg2://", creator=connect)
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr(db, "SessionLocal", sessions)
    monkeypatch.setattr(readiness, "SessionLocal", sessions)
    monkeypatch.setattr(readiness, "engine", engine)
    yield connect
    engine.dispose()


@pytest.mark.parametrize("path", [
    "/memory/history",
    "/investigations",
    "/investigations/search?q=NVDA",
    "/investigations/memory/NVDA",
    "/investigations/memory/NVDA/related",
    "/investigations/1",
    "/dashboard",
    "/companies/NVDA/intelligence",
    f"/entities/{ID}",
    f"/entities/{ID}/relationships",
    f"/entities/{ID}/neighbors",
    f"/entities/{ID}/aliases",
    f"/entities/{ID}/provenance",
    f"/entities/{ID}/candidates",
    f"/relationships/{ID}/provenance",
    f"/entities/{ID}/technologies",
    f"/technologies/{ID}/companies",
    f"/entities/{ID}/events",
    f"/entities/{ID}/market-impact",
    f"/graph/relationship?from_entity_id={ID}&to_entity_id={OTHER}",
    f"/events/{ID}",
    f"/events/{ID}/entities",
    f"/events/{ID}/impact",
    f"/search?q=NVDA&entity_id={ID}",
    f"/research/{ID}",
    "/league/lab/experiments",
    "/league/lab/outage-test/snapshot",
    "/research/context",
    "/research",
])
def test_postgres_outage_returns_safe_503(path, postgres_down):
    if path in {"/research/context", "/research"}:
        response = client.post("/api" + path, headers=GUEST, json={"query": "NVDA", "entity_ids": [ID]})
    else:
        response = client.get("/api" + path, headers=GUEST)
    postgres_down.assert_called_once()
    assert response.status_code == 503
    body = response.json()
    assert set(body) == {"error", "message", "detail", "timestamp", "request_id"}
    assert body["error"] == "database_unavailable"
    assert body["detail"] == body["message"] == "Database temporarily unavailable"
    assert body["request_id"] == response.headers["X-Request-Id"] == "outage-request"
    assert body["timestamp"]
    assert "private-host" not in response.text


def test_outage_does_not_preempt_validation_auth_or_unscoped_results(postgres_down):
    invalid = client.get("/api/entities/not-a-uuid")
    assert invalid.status_code == 422
    assert invalid.json()["error"] == "validation_error"
    assert client.get("/api/dashboard").status_code == 400
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/investigations/search?q=NVDA").json()["mode"] == "empty"
    postgres_down.assert_not_called()


def test_unrelated_search_failure_stays_502(monkeypatch, postgres_down):
    monkeypatch.setattr(
        "app.services.investigation_search.search_investigations",
        Mock(side_effect=RuntimeError("search failed")),
    )
    response = client.get("/api/investigations/search?q=NVDA", headers=GUEST)
    assert response.status_code == 502
    assert response.json()["error"] != "database_unavailable"
    postgres_down.assert_not_called()


@pytest.mark.parametrize(("error", "status"), [
    (PoolTimeout("pool exhausted"), 503),
    (OperationalError("SELECT 1", {}, Exception(), connection_invalidated=True), 503),
    (OperationalError("SELECT 1", {}, Exception("statement timeout")), 500),
    (ProgrammingError("SELECT broken", {}, Exception()), 500),
])
def test_only_connectivity_failures_are_503(monkeypatch, error, status):
    monkeypatch.setattr("app.services.evidence_ledger_store.list_investigations", Mock(side_effect=error))
    response = TestClient(app, raise_server_exceptions=False).get("/api/investigations", headers=GUEST)
    assert response.status_code == status
    assert response.json()["error"] == ("database_unavailable" if status == 503 else "internal_error")


@pytest.fixture
def offline_probes(monkeypatch):
    monkeypatch.setattr(readiness, "is_draining", lambda: False)
    monkeypatch.setattr(readiness.redis_store, "redis_mode", lambda: "memory")
    monkeypatch.setattr(readiness.redis_store, "ping", lambda: True)
    monkeypatch.setattr("app.pipeline.ops.probes.probe_kafka", lambda: "unavailable")
    monkeypatch.setattr("app.pipeline.ops.probes.probe_lake", lambda: "unavailable")
    monkeypatch.setattr("app.graph.store.probe_neo4j", lambda: "unavailable")


def test_postgres_down_is_unready_but_alive(postgres_down, offline_probes):
    response = client.get("/ready", headers=GUEST)
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["database"] == "error"
    assert body["migrations_current"] is False
    assert body["request_id"] == "outage-request"
    postgres_down.assert_called_once()
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["database"] == "error"


@pytest.mark.parametrize("failure", ["redis", "migrations", "draining", None])
def test_readiness_requires_only_core_dependencies(monkeypatch, offline_probes, failure):
    monkeypatch.setattr(readiness, "probe_database", lambda: "ok")
    monkeypatch.setattr(readiness, "probe_migrations", lambda: ("revision", failure != "migrations"))
    if failure == "redis":
        monkeypatch.setattr(readiness.redis_store, "redis_mode", lambda: "redis")
        monkeypatch.setattr(readiness.redis_store, "ping", lambda: False)
    if failure == "draining":
        monkeypatch.setattr(readiness, "is_draining", lambda: True)
    response = client.get("/ready")
    assert response.status_code == (503 if failure else 200)
    assert response.json()["status"] == ("degraded" if failure else "ok")
