"""Path checks that do not open Neo4j. The fixture graph is test_paths_neo4j.py."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.league.graph_coverage import audit_instants
from app.league.graph_dates import GraphDateError, as_graph_instant, require_graph_instant
from app.league.graph_seed import TRADE_TYPES
from app.league.neo4j_guard import LeagueNeo4jRefused, assert_league_neo4j_uri
from app.league.paths import (
    CANDIDATE_QUERY,
    DIRECTED,
    EDGE_TIME_FILTER,
    EITHER_DIRECTION,
    INTEREST_QUERY,
    PATH_QUERY,
    SHADOW_QUERY,
    candidate_paths,
    interest_tickers,
    rationale_graph_path,
    resolve_entities,
    shadow_link,
    validate_path,
)

WHEN = datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc)
ENTITIES = {"NEWS": "e-news", "AMD": "e-amd", "NVDA": "e-nvda", "TSM": "e-tsm"}


def _hop(left: str, rel: str, right: str) -> dict[str, str]:
    return {"from": left, "rel": rel, "to": right}


def _calls():
    recorded: list[tuple[str, dict]] = []

    def cypher(query: str, params: dict) -> list[dict]:
        recorded.append((query, params))
        return []

    return recorded, cypher


def test_the_shared_date_filter_is_in_every_query():
    for query in (INTEREST_QUERY, PATH_QUERY, SHADOW_QUERY, CANDIDATE_QUERY):
        assert EDGE_TIME_FILTER in query
    assert "shortestPath" not in SHADOW_QUERY
    assert "e.tickers" not in PATH_QUERY
    assert "entity_id: hop.from_id" in PATH_QUERY
    assert EITHER_DIRECTION == {"COMPETES_WITH", "PARTNERED_WITH"}
    assert DIRECTED == {"SUPPLIES", "CUSTOMER_OF", "INVESTED_IN"}
    assert set(TRADE_TYPES) == EITHER_DIRECTION | DIRECTED


def test_a_direct_mention_needs_no_path_and_shadow_agrees():
    recorded, cypher = _calls()
    direct = validate_path(
        [],
        traded="BE",
        news_tickers={"BE"},
        entities={},
        when=WHEN,
        live=True,
        grounding=True,
        cypher=cypher,
    )
    linked = shadow_link(
        "BE",
        {"BE"},
        entities={},
        when=WHEN,
        live=True,
        grounding=True,
        cypher=cypher,
    )
    affected = validate_path(
        [],
        traded="QQA",
        news_tickers={"BE", "QQA"},
        entities={},
        when=WHEN,
        live=True,
        grounding=True,
        cypher=cypher,
    )
    affected_shadow = shadow_link(
        "QQA",
        {"BE", "QQA"},
        entities={},
        when=WHEN,
        live=True,
        grounding=True,
        cypher=cypher,
    )
    unrelated = validate_path(
        [],
        traded="QQC",
        news_tickers={"BE"},
        entities={},
        when=WHEN,
        live=True,
        grounding=True,
        cypher=cypher,
    )
    unrelated_shadow = shadow_link(
        "QQC",
        {"BE"},
        entities={},
        when=WHEN,
        live=True,
        grounding=True,
        cypher=cypher,
    )
    assert direct.ok is True and direct.hops == ()
    assert linked.linked is True and linked.blocks is False
    assert affected.ok is True and affected_shadow.linked is True
    assert unrelated.ok is False
    assert unrelated.reason == "graph path is empty"
    assert unrelated_shadow.linked is False
    assert recorded == []


def test_league_driver_disables_unrecognized_notifications(monkeypatch) -> None:
    from app.league.neo4j_guard import league_driver

    captured: dict = {}

    def fake_driver(uri, **kwargs):
        captured["uri"] = uri
        captured.update(kwargs)
        return object()

    import neo4j

    monkeypatch.setattr(neo4j.GraphDatabase, "driver", fake_driver)
    league_driver("bolt://127.0.0.1:7687", ("neo4j", "secret"))
    assert captured["uri"] == "bolt://127.0.0.1:7687"
    assert captured["notifications_disabled_categories"] == ["UNRECOGNIZED"]
    assert captured["auth"] == ("neo4j", "secret")


def test_four_hops_a_self_hop_and_a_repeat_never_query():
    recorded, cypher = _calls()
    long = [
        _hop("NEWS", "COMPETES_WITH", "AMD"),
        _hop("AMD", "COMPETES_WITH", "NVDA"),
        _hop("NVDA", "COMPETES_WITH", "TSM"),
        _hop("TSM", "SUPPLIES", "NEWS"),
    ]
    result = validate_path(
        long,
        traded="NEWS",
        news_tickers={"NEWS"},
        entities=ENTITIES,
        when=WHEN,
        live=True,
        grounding=True,
        cypher=cypher,
    )
    assert result.ok is False
    assert result.reason == "graph path is longer than 3 hops"
    self_hop = validate_path(
        [_hop("NEWS", "COMPETES_WITH", "NEWS")],
        traded="NEWS",
        news_tickers={"NEWS"},
        entities=ENTITIES,
        when=WHEN,
        live=True,
        grounding=True,
        cypher=cypher,
    )
    assert self_hop.reason == "hop starts and ends at the same company"
    repeat = validate_path(
        [
            _hop("NEWS", "COMPETES_WITH", "AMD"),
            _hop("AMD", "COMPETES_WITH", "NVDA"),
            _hop("NVDA", "COMPETES_WITH", "AMD"),
        ],
        traded="AMD",
        news_tickers={"NEWS"},
        entities=ENTITIES,
        when=WHEN,
        live=True,
        grounding=True,
        cypher=cypher,
    )
    assert repeat.reason == "path visits a company twice"
    assert recorded == []


def test_a_path_that_does_not_start_at_the_news_fails_before_cypher():
    recorded, cypher = _calls()
    result = validate_path(
        [_hop("AMD", "COMPETES_WITH", "NVDA")],
        traded="NVDA",
        news_tickers={"NEWS"},
        entities=ENTITIES,
        when=WHEN,
        live=False,
        grounding=True,
        cypher=cypher,
    )
    assert result.reason == "path does not start at the news"
    assert recorded == []


def test_two_tickers_for_one_company_are_a_repeat_and_do_not_query():
    recorded, cypher = _calls()
    result = validate_path(
        [_hop("AAA", "COMPETES_WITH", "AAB")],
        traded="AAB",
        news_tickers={"AAA"},
        entities={"AAA": "same", "AAB": "same"},
        when=WHEN,
        live=True,
        grounding=True,
        cypher=cypher,
    )
    assert result.reason == "path visits a company twice"
    assert recorded == []


def test_allow_null_is_set_in_python_and_rows_dedupe_by_hop():
    recorded: list[tuple[str, dict]] = []

    def cypher(query: str, params: dict) -> list[dict]:
        recorded.append((query, params))
        return [
            {"hop_index": 0, "relationship_id": "r9"},
            {"hop_index": 0, "relationship_id": "r2"},
            {"hop_index": 1, "relationship_id": "r3"},
        ]

    result = validate_path(
        [_hop("NEWS", "SUPPLIES", "AMD"), _hop("AMD", "COMPETES_WITH", "NVDA")],
        traded="NVDA",
        news_tickers={"NEWS"},
        entities=ENTITIES,
        when=WHEN,
        live=False,
        grounding=True,
        cypher=cypher,
    )
    assert result.ok is True
    assert [hop.relationship_id for hop in result.hops] == ["r2", "r3"]
    assert rationale_graph_path(result.hops)[0]["relationship_id"] == "r2"
    params = recorded[0][1]
    assert params["allow_null_valid_from"] is False
    assert params["game_time"] == "2026-11-28T15:00:00+00:00"
    assert params["hops"][0]["from_id"] == "e-news"
    assert "e.tickers" not in recorded[0][0]


def test_live_sets_allow_null_and_an_ungrounded_path_is_not_checked():
    recorded: list[dict] = []

    def cypher(query: str, params: dict) -> list[dict]:
        recorded.append(params)
        return [{"hop_index": 0, "relationship_id": "r1"}]

    live = validate_path(
        [_hop("NEWS", "COMPETES_WITH", "AMD")],
        traded="AMD",
        news_tickers={"NEWS"},
        entities=ENTITIES,
        when=WHEN,
        live=True,
        grounding=True,
        cypher=cypher,
    )
    assert live.ok is True
    assert recorded[0]["allow_null_valid_from"] is True
    ungrounded = validate_path(
        [],
        traded="AMD",
        news_tickers=set(),
        entities={},
        when=WHEN,
        live=True,
        grounding=False,
        cypher=cypher,
    )
    assert ungrounded.ok is True
    assert ungrounded.hops == ()
    assert len(recorded) == 1


def test_a_ticker_on_two_entities_fails_with_a_named_reason():
    recorded: list[str] = []

    def cypher(query: str, params: dict) -> list[dict]:
        recorded.append(query)
        return [{"ticker": "AMD", "entity_id": "one"}, {"ticker": "AMD", "entity_id": "two"}]

    resolved = resolve_entities(["NEWS", "AMD"], cypher)
    assert resolved.reason == "ticker maps to more than one entity: AMD"
    assert resolved.ids == {}
    assert recorded == [recorded[0]]
    assert "UNWIND $tickers" in recorded[0]


def test_interest_drops_exclusions_and_names_outside_the_universe():
    recorded: list[str] = []

    def cypher(query: str, params: dict) -> list[dict]:
        recorded.append(query)
        assert params["allow_null_valid_from"] is True
        return [
            {"entity_id": "e1", "tickers": ["AMD"]},
            {"entity_id": "e2", "tickers": ["NVDA"]},
            {"entity_id": "e3", "tickers": ["NOTU"]},
        ]

    kept = interest_tickers(
        ["ai_chips"],
        universe={"AMD", "NVDA"},
        excluded={"NVDA"},
        when=WHEN,
        live=True,
        cypher=cypher,
    )
    assert kept == {"AMD"}
    assert EDGE_TIME_FILTER in recorded[0]
    assert interest_tickers([], universe={"AMD"}, excluded=set(), when=WHEN, live=True, cypher=cypher) == set()
    assert len(recorded) == 1


def test_shadow_mentions_need_no_query_and_a_miss_blocks_only_when_grounded():
    recorded: list[dict] = []

    def cypher(query: str, params: dict) -> list[dict]:
        recorded.append(params)
        return []

    mentioned = shadow_link(
        "AMD",
        {"AMD"},
        entities=ENTITIES,
        when=WHEN,
        live=True,
        grounding=True,
        cypher=cypher,
    )
    assert mentioned.linked is True and mentioned.blocks is False
    grounded = shadow_link(
        "NVDA",
        {"NEWS"},
        entities=ENTITIES,
        when=WHEN,
        live=False,
        grounding=True,
        cypher=cypher,
    )
    assert grounded.linked is False and grounded.blocks is True
    ungrounded = shadow_link(
        "NVDA",
        {"NEWS"},
        entities=ENTITIES,
        when=WHEN,
        live=False,
        grounding=False,
        cypher=cypher,
    )
    assert ungrounded.linked is False and ungrounded.blocks is False
    assert recorded[0]["news_ids"] == ["e-news"]
    assert recorded[0]["allow_null_valid_from"] is False
    assert len(recorded) == 2


def test_candidate_paths_start_from_the_news_entities():
    recorded: list[dict] = []

    def cypher(query: str, params: dict) -> list[dict]:
        recorded.append(params)
        return [
            {
                "tickers": [["NEWS"], ["AMD"]],
                "rels": ["SUPPLIES"],
                "relationship_ids": ["edge-1"],
                "hops": 1,
            }
        ]

    paths = candidate_paths(
        {"NEWS"},
        interest_ids={"e-amd"},
        entities=ENTITIES,
        universe={"NEWS", "AMD"},
        when=WHEN,
        live=True,
        cypher=cypher,
    )
    assert recorded[0]["news_ids"] == ["e-news"]
    assert paths[0][0].relationship_id == "edge-1"
    assert paths[0][0].from_ticker == "NEWS"


def test_a_naive_game_time_is_refused_before_a_comparison():
    recorded, cypher = _calls()
    with pytest.raises(GraphDateError, match="not comparing"):
        validate_path(
            [_hop("NEWS", "COMPETES_WITH", "AMD")],
            traded="AMD",
            news_tickers={"NEWS"},
            entities=ENTITIES,
            when=datetime(2026, 11, 28, 15, 0),
            live=True,
            grounding=True,
            cypher=cypher,
        )
    assert recorded == []


def test_graph_instants_accept_only_the_two_formats():
    assert require_graph_instant("2018-09-28") == "2018-09-28"
    assert require_graph_instant("2018-09-28T00:00:00+00:00") == "2018-09-28T00:00:00+00:00"
    assert as_graph_instant(None) is None
    assert as_graph_instant(datetime(2018, 9, 28, tzinfo=timezone.utc)) == "2018-09-28T00:00:00+00:00"
    for bad in ("2018-09-28T00:00:00Z", "2018-09-28T00:00:00+0000", "2018-09-28 00:00:00+00:00"):
        with pytest.raises(GraphDateError, match="not comparing"):
            require_graph_instant(bad)
    with pytest.raises(GraphDateError, match="not comparing"):
        as_graph_instant(datetime(2018, 9, 28, 0, 0, 0, 1, tzinfo=timezone.utc))
    with pytest.raises(GraphDateError, match="not comparing"):
        audit_instants([("2018-09-28T00:00:00Z", None)])
    audit_instants([("2018-09-28", None), (datetime(2018, 9, 28, tzinfo=timezone.utc), None)])


def test_live_arena_uses_7687_and_an_empty_graph_makes_no_request():
    from app.league.neo4j_guard import (
        ArenaGraphRefused,
        assert_dev_neo4j_uri,
        open_seeded_dev_graph,
        require_seeded_graph,
    )

    assert assert_dev_neo4j_uri("bolt://localhost:7687") == "bolt://localhost:7687"
    assert assert_dev_neo4j_uri("bolt://127.0.0.1:7687") == "bolt://127.0.0.1:7687"
    for uri in (
        "bolt://localhost:7688",
        "bolt://127.0.0.1:7688",
        "bolt://localhost:17687",
        "bolt://neo4j:7687",
        "",
    ):
        with pytest.raises(ArenaGraphRefused):
            assert_dev_neo4j_uri(uri)
    with pytest.raises(LeagueNeo4jRefused):
        assert_league_neo4j_uri("bolt://localhost:7687")

    def counts(companies: int, edges: int):
        def cypher(query, params):
            del params
            if "Company" in query:
                return [{"n": companies}]
            return [{"n": edges}]

        return cypher

    with pytest.raises(ArenaGraphRefused, match="500"):
        require_seeded_graph(counts(499, 10))
    with pytest.raises(ArenaGraphRefused, match="edges are 0"):
        require_seeded_graph(counts(521, 0))
    assert require_seeded_graph(counts(521, 4)) == (521, 4)

    requested: list[str] = []
    closed: list[bool] = []

    class _Driver:
        def close(self) -> None:
            closed.append(True)

    def open_cypher(uri: str):
        assert uri == "bolt://127.0.0.1:7687"
        return _Driver(), counts(0, 0)

    def fetch() -> None:
        requested.append("massive")

    with pytest.raises(ArenaGraphRefused, match="not seeded"):
        open_seeded_dev_graph("bolt://127.0.0.1:7687", open_cypher)
        fetch()
    assert requested == []
    assert closed == [True]


def test_league_neo4j_guard_refuses_the_dev_port():
    assert assert_league_neo4j_uri("bolt://127.0.0.1:7688") == "bolt://127.0.0.1:7688"
    assert assert_league_neo4j_uri("bolt://localhost:7688") == "bolt://localhost:7688"
    for uri in (
        "bolt://localhost:7687",
        "bolt://127.0.0.1:7687",
        "bolt://localhost:17687",
        "bolt://neo4j:7687",
        "",
    ):
        with pytest.raises(LeagueNeo4jRefused):
            assert_league_neo4j_uri(uri)
