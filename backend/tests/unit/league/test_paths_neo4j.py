"""Path checks against the disposable Neo4j on port 7688.

When the port is closed, fail in CI and skip locally. Refuse bolt://localhost:7687.
The fixture graph is created here and deleted here. Nothing is written
to the developer graph.
"""

from __future__ import annotations

import socket
import time
from datetime import datetime, timezone

import pytest

from app.league.neo4j_guard import assert_league_neo4j_uri
from app.league.paths import interest_tickers, rationale_graph_path, resolve_entities, shadow_link, validate_path
from tests.unit.league.ci import missing_service
from tests.unit.league.league_neo4j import (
    LEAGUE_NEO4J_PASSWORD,
    LEAGUE_NEO4J_URI,
    LEAGUE_NEO4J_USER,
)

WHEN = datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc)
PAST = "2018-09-28T00:00:00+00:00"
FUTURE = "2026-11-29T00:00:00+00:00"
ENDED = "2026-11-28T15:00:00+00:00"
STILL_OPEN = "2026-11-28T15:00:01+00:00"


def _require_neo4j() -> None:
    try:
        with socket.create_connection(("127.0.0.1", 7688), timeout=0.5):
            return
    except OSError:
        missing_service("league Neo4j on 127.0.0.1:7688 is not up")


def _id(ticker: str) -> str:
    return f"league-path-{ticker}"


class _Graph:
    def __init__(self, cypher, version: str):
        self.cypher = cypher
        self.version = version
        self.entities = {ticker: _id(ticker) for ticker in _TICKERS}

    def __call__(self, query: str, params: dict):
        return self.cypher(query, params)


_TICKERS = (
    "LPNEWS",
    "LPTRADE",
    "LPOTHER",
    "LPSF",
    "LPST",
    "LPCA",
    "LPCB",
    "LPNA",
    "LPNB",
    "LPFA",
    "LPFB",
    "LPEA",
    "LPEB",
    "LPOA",
    "LPOB",
    "LPEQA",
    "LPEQB",
    "LPH0",
    "LPH1",
    "LPH2",
    "LPH3",
    "LPH4",
    "LPS0",
    "LPS1",
    "LPS2",
    "LPR0",
    "LPR1",
    "LPFAR",
    "LPUN",
    "LPISO",
    "LPDUP",
)


def _edge(left, right, rel, rid, *, status="supported", valid_from=PAST, valid_to=None):
    return {
        "from_id": _id(left),
        "to_id": _id(right),
        "rel": rel,
        "rid": rid,
        "status": status,
        "valid_from": valid_from,
        "valid_to": valid_to,
    }


def _edges():
    competes = [
        _edge("LPNEWS", "LPTRADE", "COMPETES_WITH", "league-path-news-trade"),
        _edge("LPOTHER", "LPTRADE", "COMPETES_WITH", "league-path-other-trade"),
        _edge("LPCA", "LPCB", "COMPETES_WITH", "league-path-compete"),
        _edge("LPNA", "LPNB", "COMPETES_WITH", "league-path-null", valid_from=None),
        _edge("LPFA", "LPFB", "COMPETES_WITH", "league-path-future", valid_from=FUTURE),
        _edge("LPEA", "LPEB", "COMPETES_WITH", "league-path-ended", valid_to=ENDED),
        _edge("LPOA", "LPOB", "COMPETES_WITH", "league-path-open", valid_to=STILL_OPEN),
        _edge("LPEQA", "LPEQB", "COMPETES_WITH", "league-path-equal", valid_from=ENDED),
        _edge("LPH0", "LPH1", "COMPETES_WITH", "league-path-h01"),
        _edge("LPH1", "LPH2", "COMPETES_WITH", "league-path-h12"),
        _edge("LPH2", "LPH3", "COMPETES_WITH", "league-path-h23"),
        _edge("LPH3", "LPH4", "COMPETES_WITH", "league-path-h34"),
        _edge("LPS0", "LPS2", "COMPETES_WITH", "league-path-short", status="retracted"),
        _edge("LPS0", "LPS1", "COMPETES_WITH", "league-path-long-a"),
        _edge("LPS1", "LPS2", "COMPETES_WITH", "league-path-long-b"),
        _edge("LPR0", "LPR1", "COMPETES_WITH", "league-path-retracted-only", status="retracted"),
        _edge("LPUN", "LPFAR", "COMPETES_WITH", "league-path-unrelated"),
    ]
    supplies = [
        _edge("LPSF", "LPST", "SUPPLIES", "league-path-supply"),
    ]
    return competes, supplies


@pytest.fixture(scope="module")
def graph():
    _require_neo4j()
    uri = assert_league_neo4j_uri(LEAGUE_NEO4J_URI)
    from neo4j import GraphDatabase

    driver = GraphDatabase.driver(uri, auth=(LEAGUE_NEO4J_USER, LEAGUE_NEO4J_PASSWORD))
    calls = {"n": 0}

    def cypher(query: str, params: dict | None = None) -> list[dict]:
        calls["n"] += 1
        with driver.session() as session:
            result = session.run(query, params or {})
            return [record.data() for record in result]

    cypher(
        "CREATE CONSTRAINT league_path_entity_id IF NOT EXISTS "
        "FOR (e:Entity) REQUIRE e.entity_id IS UNIQUE",
        {},
    )
    cypher(
        "MATCH (n:Entity) WHERE n.entity_id STARTS WITH 'league-path-' DETACH DELETE n",
        {},
    )
    cypher(
        """
        UNWIND $nodes AS node
        CREATE (:Entity {entity_id: node.id, tickers: [node.ticker]})
        """,
        {"nodes": [{"id": _id(ticker), "ticker": ticker} for ticker in _TICKERS]},
    )
    # Two entities share LPDUP. The second node keeps its own id and adds the ticker.
    cypher(
        """
        CREATE (:Entity {entity_id: 'league-path-dup-b', tickers: ['LPDUP']})
        """,
        {},
    )
    competes, supplies = _edges()
    for rel, rows in (("COMPETES_WITH", competes), ("SUPPLIES", supplies)):
        cypher(
            f"""
            UNWIND $edges AS edge
            MATCH (a:Entity {{entity_id: edge.from_id}})
            MATCH (b:Entity {{entity_id: edge.to_id}})
            CREATE (a)-[r:{rel} {{
                relationship_id: edge.rid,
                status: edge.status,
                valid_from: edge.valid_from,
                valid_to: edge.valid_to
            }}]->(b)
            """,
            {"edges": rows},
        )
    version = cypher(
        "CALL dbms.components() YIELD name, versions RETURN name, versions",
        {},
    )
    kernel = next(row["versions"][0] for row in version if row["name"] == "Neo4j Kernel")
    holder = _Graph(cypher, kernel)
    try:
        yield holder
    finally:
        cypher(
            "MATCH (n:Entity) WHERE n.entity_id STARTS WITH 'league-path-' DETACH DELETE n",
            {},
        )
        driver.close()


def _check(graph, hops, traded, news, *, live):
    return validate_path(
        hops,
        traded=traded,
        news_tickers=set(news),
        entities=graph.entities,
        when=WHEN,
        live=live,
        grounding=True,
        cypher=graph,
    )


def _shadow(graph, traded, mentioned, *, live, grounding=True):
    return shadow_link(
        traded,
        set(mentioned),
        entities=graph.entities,
        when=WHEN,
        live=live,
        grounding=grounding,
        cypher=graph,
    )


def test_neo4j_version_is_5(graph):
    assert graph.version.startswith("5.")


def test_reversed_competitor_passes_and_reversed_supply_fails(graph):
    reverse_compete = _check(
        graph,
        [{"from": "LPCB", "rel": "COMPETES_WITH", "to": "LPCA"}],
        "LPCA",
        ["LPCB"],
        live=True,
    )
    assert reverse_compete.ok is True
    assert reverse_compete.hops[0].relationship_id == "league-path-compete"
    forward_supply = _check(
        graph,
        [{"from": "LPSF", "rel": "SUPPLIES", "to": "LPST"}],
        "LPST",
        ["LPSF"],
        live=True,
    )
    assert forward_supply.ok is True
    assert rationale_graph_path(forward_supply.hops)[0]["relationship_id"] == "league-path-supply"
    reverse_supply = _check(
        graph,
        [{"from": "LPST", "rel": "SUPPLIES", "to": "LPSF"}],
        "LPSF",
        ["LPST"],
        live=True,
    )
    assert reverse_supply.ok is False
    assert reverse_supply.reason == "edge is not in the graph"
    reverse_shadow = _shadow(graph, "LPSF", ["LPST"], live=True)
    assert reverse_shadow.linked is False
    forward_shadow = _shadow(graph, "LPST", ["LPSF"], live=True)
    assert forward_shadow.linked is True


def test_null_valid_from_passes_live_and_fails_backtest(graph):
    live = _check(
        graph,
        [{"from": "LPNA", "rel": "COMPETES_WITH", "to": "LPNB"}],
        "LPNB",
        ["LPNA"],
        live=True,
    )
    backtest = _check(
        graph,
        [{"from": "LPNA", "rel": "COMPETES_WITH", "to": "LPNB"}],
        "LPNB",
        ["LPNA"],
        live=False,
    )
    assert live.ok is True
    assert backtest.ok is False
    assert _shadow(graph, "LPNB", ["LPNA"], live=True).linked is True
    assert _shadow(graph, "LPNB", ["LPNA"], live=False).linked is False


def test_future_valid_from_and_ended_valid_to_fail_in_both_modes(graph):
    for live in (True, False):
        future = _check(
            graph,
            [{"from": "LPFA", "rel": "COMPETES_WITH", "to": "LPFB"}],
            "LPFB",
            ["LPFA"],
            live=live,
        )
        ended = _check(
            graph,
            [{"from": "LPEA", "rel": "COMPETES_WITH", "to": "LPEB"}],
            "LPEB",
            ["LPEA"],
            live=live,
        )
        assert future.ok is False
        assert ended.ok is False
        assert _shadow(graph, "LPFB", ["LPFA"], live=live).linked is False
        assert _shadow(graph, "LPEB", ["LPEA"], live=live).linked is False
    still_open = _check(
        graph,
        [{"from": "LPOA", "rel": "COMPETES_WITH", "to": "LPOB"}],
        "LPOB",
        ["LPOA"],
        live=False,
    )
    equal_from = _check(
        graph,
        [{"from": "LPEQA", "rel": "COMPETES_WITH", "to": "LPEQB"}],
        "LPEQB",
        ["LPEQA"],
        live=False,
    )
    assert still_open.ok is True
    assert equal_from.ok is True


def test_four_hops_never_reach_cypher_and_three_supported_hops_link(graph):
    calls = {"n": 0}

    def counting(query, params):
        calls["n"] += 1
        return graph.cypher(query, params)

    hops = [
        {"from": "LPH0", "rel": "COMPETES_WITH", "to": "LPH1"},
        {"from": "LPH1", "rel": "COMPETES_WITH", "to": "LPH2"},
        {"from": "LPH2", "rel": "COMPETES_WITH", "to": "LPH3"},
        {"from": "LPH3", "rel": "COMPETES_WITH", "to": "LPH4"},
    ]
    result = validate_path(
        hops,
        traded="LPH4",
        news_tickers={"LPH0"},
        entities=graph.entities,
        when=WHEN,
        live=True,
        grounding=True,
        cypher=counting,
    )
    assert result.reason == "graph path is longer than 3 hops"
    assert calls["n"] == 0
    assert _shadow(graph, "LPH3", ["LPH0"], live=True).linked is True
    assert _shadow(graph, "LPH4", ["LPH0"], live=True).linked is False


def test_a_shorter_retracted_edge_does_not_hide_the_supported_path(graph):
    linked = _shadow(graph, "LPS2", ["LPS0"], live=True)
    assert linked.linked is True
    only_retracted = _shadow(graph, "LPR1", ["LPR0"], live=True)
    assert only_retracted.linked is False
    assert only_retracted.blocks is True
    recorded = _shadow(graph, "LPR1", ["LPR0"], live=True, grounding=False)
    assert recorded.linked is False and recorded.blocks is False


def test_a_path_that_does_not_start_at_the_news_fails(graph):
    calls = {"n": 0}

    def counting(query, params):
        calls["n"] += 1
        return graph.cypher(query, params)

    missed = validate_path(
        [{"from": "LPOTHER", "rel": "COMPETES_WITH", "to": "LPTRADE"}],
        traded="LPTRADE",
        news_tickers={"LPNEWS"},
        entities=graph.entities,
        when=WHEN,
        live=True,
        grounding=True,
        cypher=counting,
    )
    assert missed.reason == "path does not start at the news"
    assert calls["n"] == 0
    started = _check(
        graph,
        [{"from": "LPNEWS", "rel": "COMPETES_WITH", "to": "LPTRADE"}],
        "LPTRADE",
        ["LPNEWS"],
        live=True,
    )
    assert started.ok is True
    assert started.hops[0].relationship_id == "league-path-news-trade"
    unrelated = _shadow(graph, "LPFAR", ["LPISO"], live=True)
    assert unrelated.linked is False


def test_resolve_uses_the_real_index_and_refuses_two_entities(graph):
    found = resolve_entities(["LPNEWS", "LPSF"], graph)
    assert found.reason == ""
    assert found.ids["LPNEWS"] == "league-path-LPNEWS"
    assert found.ids["LPSF"] == "league-path-LPSF"
    ambiguous = resolve_entities(["LPDUP"], graph)
    assert ambiguous.reason == "ticker maps to more than one entity: LPDUP"
    checked = validate_path(
        [{"from": "LPNEWS", "rel": "COMPETES_WITH", "to": "LPTRADE"}],
        traded="LPTRADE",
        news_tickers={"LPNEWS"},
        entities=found.ids | {"LPTRADE": found.ids.get("LPTRADE", "league-path-LPTRADE")},
        when=WHEN,
        live=True,
        grounding=True,
        cypher=graph,
    )
    # The map from this resolve does not include LPTRADE. That is a miss, not a guess.
    missing = validate_path(
        [{"from": "LPNEWS", "rel": "COMPETES_WITH", "to": "LPTRADE"}],
        traded="LPTRADE",
        news_tickers={"LPNEWS"},
        entities=found.ids,
        when=WHEN,
        live=True,
        grounding=True,
        cypher=graph,
    )
    assert missing.reason == "ticker has no entity: LPTRADE"
    assert checked.ok is True


def test_interest_query_keeps_a_theme_member_and_drops_an_exclusion(graph):
    graph.cypher(
        """
        MERGE (t:Theme {id: 'league_path_theme'})
        WITH t
        MATCH (a:Entity {entity_id: 'league-path-LPNEWS'})
        MERGE (a)-[:IN_THEME]->(t)
        """,
        {},
    )
    try:
        kept = interest_tickers(
            ["league_path_theme"],
            universe={"LPNEWS", "LPTRADE"},
            excluded={"LPTRADE"},
            when=WHEN,
            live=True,
            cypher=graph,
        )
    finally:
        graph.cypher("MATCH (t:Theme {id: 'league_path_theme'}) DETACH DELETE t", {})
    assert kept == {"LPNEWS"}


def test_shadow_on_the_fixture_stays_under_fifty_milliseconds(graph):
    samples: list[float] = []
    for _ in range(100):
        started = time.perf_counter()
        result = _shadow(graph, "LPS2", ["LPS0"], live=True)
        samples.append(time.perf_counter() - started)
        assert result.linked is True
    samples.sort()
    p50 = samples[49]
    p95 = samples[94]
    assert p95 < 0.050, f"p50={p50:.4f}s p95={p95:.4f}s"
