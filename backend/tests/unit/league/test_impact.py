"""Impact score, trade-path walk, persistence, and migration 0002."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from alembic import command
from hypothesis import given
from hypothesis import strategies as st
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.league.impact import (
    UPGRADE_BLOCKERS,
    Affected,
    DayLoad,
    GraphEdge,
    KeywordList,
    NewsItem,
    PublisherWeights,
    TickerIndex,
    affected_tickers,
    combine_score,
    day_load,
    event_id_for,
    impact_message,
    keyword_hit,
    load_keywords,
    load_publisher_weights,
    nearest_rank,
    recommend_threshold,
    record_impact,
    score_news,
    select_events,
)
from app.league.models import ImpactEvent
from tests.unit.league.test_league_checks import _reject, _seed
from tests.unit.league.test_league_migration import _config, _engine, _restored_schema, _url

_UTC = timezone.utc
_WHEN = datetime(2026, 6, 2, 14, 0, tzinfo=_UTC)
_CREATED = datetime(2026, 6, 2, 14, 5, tzinfo=_UTC)
_KNOWN = datetime(2018, 9, 28, tzinfo=_UTC)
_UNIVERSE = TickerIndex(("A", "AAPL", "IT", "MSFT", "NVDA", "AMD", "INTC", "V"))


def _item(
    news_id: str,
    title: str,
    *,
    summary: str = "",
    publisher: str = "Reuters",
    published_at: datetime = _WHEN,
    tickers: tuple[str, ...] = (),
) -> NewsItem:
    return NewsItem(news_id, title, summary, publisher, published_at, tickers)


def _edge(
    edge_id: str,
    src: str,
    dst: str,
    rel_type: str = "COMPETES_WITH",
    *,
    status: str = "supported",
    valid_from: datetime | None = _KNOWN,
) -> GraphEdge:
    return GraphEdge(edge_id, src, dst, rel_type, status, valid_from)


def _weights(**named: str) -> PublisherWeights:
    return PublisherWeights({key: Decimal(value) for key, value in named.items()})


@pytest.fixture
def impact_session():
    url = _url()
    engine = _engine(url)
    command.upgrade(_config(url), "head")
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.rollback()
        session.close()
        engine.dispose()


@pytest.fixture
def league_conn():
    url = _url()
    engine = _engine(url)
    command.upgrade(_config(url), "head")
    connection = engine.connect()
    transaction = connection.begin()
    try:
        _seed(connection)
        yield connection
    finally:
        transaction.rollback()
        connection.close()
        engine.dispose()


def test_checked_in_weights_and_keywords() -> None:
    weights = load_publisher_weights()
    assert weights.weight_for("Reuters") == Decimal("1.0")
    assert weights.weight_for("The Wall Street Journal") == Decimal("1.0")
    assert weights.weight_for("Barron's") == Decimal("0.8")
    assert weights.weight_for("CNBC") == Decimal("0.8")
    assert weights.weight_for("") == Decimal("0.2")
    assert weights.weight_for("The Motley Fool") == Decimal("0.4")
    keywords = load_keywords()
    assert keywords.words == frozenset(
        {"earnings", "guidance", "acquisition", "fda", "bankruptcy", "downgrade", "upgrade"}
    )


def test_missing_ticker_and_plain_article_word_do_not_score() -> None:
    none = score_news(
        _item("n1", "The market was quiet"),
        tickers=_UNIVERSE,
        weights=load_publisher_weights(),
        keywords=load_keywords(),
        threshold=Decimal("0.7"),
    )
    assert none.reason == "no_universe_ticker"
    assert none.store is False
    agilent = score_news(
        _item("n2", "A better buy for 2027"),
        tickers=_UNIVERSE,
        weights=load_publisher_weights(),
        keywords=load_keywords(),
        threshold=Decimal("0.7"),
    )
    assert agilent.root_ticker is None
    tagged = score_news(
        _item("n3", "Agilent reported earnings", tickers=("A",)),
        tickers=_UNIVERSE,
        weights=load_publisher_weights(),
        keywords=load_keywords(),
        threshold=Decimal("0.7"),
    )
    assert tagged.root_ticker == "A"
    parenthetical = score_news(
        _item("n4", "(A) reported earnings"),
        tickers=_UNIVERSE,
        weights=load_publisher_weights(),
        keywords=load_keywords(),
        threshold=Decimal("0.7"),
    )
    assert parenthetical.root_ticker == "A"


def test_software_and_app_upgrade_are_not_analyst_upgrades() -> None:
    keywords = load_keywords()
    assert keyword_hit("AAPL software upgrade ships Friday", keywords) is False
    assert keyword_hit("AAPL app upgrade rolls out", keywords) is False
    assert keyword_hit("AAPL rating upgrade", keywords) is True
    assert keyword_hit("AAPL upgraded to buy", keywords) is False
    weights = load_publisher_weights()
    blocked = score_news(
        _item("n1", "AAPL software upgrade", publisher="The Motley Fool"),
        tickers=_UNIVERSE,
        weights=weights,
        keywords=keywords,
        threshold=Decimal("0.7"),
    )
    assert blocked.keyword_hit is False
    assert blocked.score == Decimal("0.590")
    assert blocked.store is False
    counted = score_news(
        _item("n2", "AAPL rating upgrade", publisher="The Motley Fool"),
        tickers=_UNIVERSE,
        weights=weights,
        keywords=keywords,
        threshold=Decimal("0.7"),
    )
    assert counted.keyword_hit is True
    assert counted.score == Decimal("0.790")
    assert counted.store is True


def test_root_tie_uses_ticker_list_then_alphabetical_order() -> None:
    keywords = KeywordList(frozenset())
    weights = _weights(reuters="1")
    listed = score_news(
        _item("n1", "AAPL MSFT AAPL MSFT", tickers=("MSFT", "AAPL")),
        tickers=_UNIVERSE,
        weights=weights,
        keywords=keywords,
        threshold=Decimal("0"),
    )
    assert listed.root_ticker == "MSFT"
    alpha = score_news(
        _item("n2", "MSFT AAPL"),
        tickers=_UNIVERSE,
        weights=weights,
        keywords=keywords,
        threshold=Decimal("0"),
    )
    assert alpha.root_ticker == "AAPL"
    half = score_news(
        _item("n3", "AAPL MSFT", publisher="Reuters"),
        tickers=_UNIVERSE,
        weights=load_publisher_weights(),
        keywords=keywords,
        threshold=Decimal("0"),
    )
    assert half.salience == Decimal("0.5")
    assert half.score == Decimal("0.575")


def test_duplicate_within_24_hours_scores_zero_and_a_later_one_does_not() -> None:
    keywords = load_keywords()
    weights = load_publisher_weights()
    first = _item("n1", "AAPL earnings")
    second = _item("n2", "AAPL earnings", published_at=_WHEN + timedelta(hours=24))
    later = _item("n3", "AAPL earnings", published_at=_WHEN + timedelta(hours=24, seconds=1))
    kwargs = {
        "tickers": _UNIVERSE,
        "weights": weights,
        "keywords": keywords,
        "threshold": Decimal("0.7"),
    }
    assert score_news(first, **kwargs).store is True
    duplicate = score_news(second, prior=[("AAPL", _WHEN)], **kwargs)
    assert duplicate.reason == "novelty"
    assert duplicate.score == Decimal("0.000")
    assert duplicate.store is False
    assert score_news(later, prior=[("AAPL", _WHEN)], **kwargs).store is True
    chosen = select_events((second, later, first), **kwargs)
    assert [item.news_article_id for item in chosen] == ["n1", "n3"]


def test_threshold_boundary_uses_the_quantized_score() -> None:
    keywords = KeywordList(frozenset())
    exact = score_news(
        _item("n1", "AAPL", publisher="Wire"),
        tickers=_UNIVERSE,
        weights=_weights(wire="0.714"),
        keywords=keywords,
        threshold=Decimal("0.7"),
    )
    assert exact.score == Decimal("0.700")
    assert exact.store is True
    below = score_news(
        _item("n2", "AAPL", publisher="Wire"),
        tickers=_UNIVERSE,
        weights=_weights(wire="0.7"),
        keywords=keywords,
        threshold=Decimal("0.7"),
    )
    assert below.score == Decimal("0.695")
    assert below.reason == "below_threshold"


def test_walk_keeps_shortest_supported_path_and_drops_the_rest() -> None:
    future = _WHEN + timedelta(days=1)
    edges = (
        _edge("short", "AAPL", "MSFT"),
        _edge("long1", "AAPL", "NVDA", "SUPPLIES"),
        _edge("long2", "NVDA", "MSFT", "CUSTOMER_OF"),
        _edge("hop2", "MSFT", "AMD", "PARTNERED_WITH"),
        _edge("hop3", "AMD", "INTC", "INVESTED_IN"),
        _edge("hop4", "INTC", "V"),
        _edge("retracted", "AAPL", "V", status="retracted"),
        _edge("asserted", "AAPL", "NVDA", status="asserted"),
        _edge("undated", "AAPL", "AMD", valid_from=None),
        _edge("future", "AAPL", "INTC", valid_from=future),
        _edge("develops", "AAPL", "V", "DEVELOPS"),
        _edge("theme", "AAPL", "V", "IN_THEME"),
        _edge("incoming", "MSFT", "AAPL"),
    )
    found = {item.ticker: item for item in affected_tickers("AAPL", _WHEN, edges)}
    assert found["AAPL"] == Affected("AAPL", "", 0, ())
    assert found["MSFT"] == Affected("MSFT", "short", 1, ("short",))
    assert found["NVDA"].hops == 1
    assert found["NVDA"].path_id == "long1"
    assert found["AMD"].hops == 2
    assert found["INTC"].edge_ids == ("short", "hop2", "hop3")
    assert "V" not in found
    same_hop = affected_tickers(
        "AAPL",
        _WHEN,
        (_edge("e2", "AAPL", "MSFT"), _edge("e1", "AAPL", "MSFT")),
    )
    assert same_hop[1].path_id == "e1"
    assert same_hop[1].edge_ids == ("e1",)


def test_walk_caps_at_fifty_and_ignores_a_naive_timestamp() -> None:
    edges = tuple(_edge(f"e{i:02d}", "AAPL", f"N{i:02d}") for i in range(60))
    found = affected_tickers("AAPL", _WHEN, edges)
    assert len(found) == 50
    assert found[0].ticker == "AAPL"
    assert found[-1].ticker == "N48"
    assert "N49" not in {item.ticker for item in found}
    with pytest.raises(Exception, match="timezone-aware"):
        affected_tickers("AAPL", datetime(2026, 6, 2, 14, 0), ())


def test_event_id_is_stable_and_the_wire_body_omits_edge_ids(impact_session: Session) -> None:
    assert event_id_for("article-1") == event_id_for("article-1")
    assert event_id_for("article-1") != event_id_for("article-2")
    row = record_impact(
        impact_session,
        _item("article-1", "AAPL earnings", publisher="Reuters"),
        tickers=_UNIVERSE,
        edges=(_edge("edge-1", "AAPL", "MSFT"),),
        weights=load_publisher_weights(),
        keywords=load_keywords(),
        created_at=_CREATED,
        publish=lambda _message: None,
        threshold=Decimal("0.7"),
    )
    assert row is not None
    message = impact_message(row)
    assert message.topic == "events.impact"
    assert message.key == str(row.id)
    body = json.loads(message.value)
    assert body["event_id"] == str(row.id)
    assert body["news_id"] == "article-1"
    assert body["impact_score"] == f"{row.score:.3f}"
    assert "edge_ids" not in body["affected"][1]
    assert row.affected[1]["edge_ids"] == ["edge-1"]


def test_same_article_is_one_row_and_a_lost_flag_republishes_the_same_body(
    impact_session: Session,
) -> None:
    sent: list = []

    def publish(message) -> None:
        sent.append(message)

    def fail_mark() -> None:
        raise RuntimeError("flag write failed")

    kwargs = {
        "tickers": _UNIVERSE,
        "edges": (),
        "weights": load_publisher_weights(),
        "keywords": load_keywords(),
        "created_at": _CREATED,
        "threshold": Decimal("0.7"),
    }
    item = _item("article-9", "AAPL earnings")
    with pytest.raises(RuntimeError, match="flag write failed"):
        record_impact(impact_session, item, publish=publish, mark=fail_mark, **kwargs)
    assert len(sent) == 1
    assert impact_session.scalar(select(func.count()).select_from(ImpactEvent)) == 1
    assert impact_session.scalar(select(ImpactEvent.kafka_published)) is False
    again = record_impact(impact_session, item, publish=publish, **kwargs)
    assert again is not None
    assert again.kafka_published is True
    assert len(sent) == 2
    assert sent[0].key == sent[1].key == str(again.id)
    assert sent[0].value == sent[1].value
    third = record_impact(impact_session, item, publish=publish, **kwargs)
    assert third.id == again.id
    assert len(sent) == 2


def test_below_threshold_and_novelty_write_nothing(impact_session: Session) -> None:
    sent: list = []
    kwargs = {
        "tickers": _UNIVERSE,
        "edges": (),
        "weights": load_publisher_weights(),
        "keywords": load_keywords(),
        "created_at": _CREATED,
        "publish": sent.append,
        "threshold": Decimal("0.7"),
    }
    assert record_impact(
        impact_session,
        _item("quiet", "The market was quiet"),
        **kwargs,
    ) is None
    assert record_impact(
        impact_session,
        _item("soft", "AAPL software upgrade", publisher="Benzinga"),
        **kwargs,
    ) is None
    first = record_impact(impact_session, _item("earn", "AAPL earnings"), **kwargs)
    assert first is not None
    assert record_impact(
        impact_session,
        _item("earn-2", "AAPL guidance", published_at=_WHEN + timedelta(hours=1)),
        **kwargs,
    ) is None
    assert sent and all(message.key == str(first.id) for message in sent)
    assert impact_session.scalar(select(func.count()).select_from(ImpactEvent)) == 1


def test_broker_failure_leaves_the_row_unpublished(impact_session: Session) -> None:
    def explode(_message) -> None:
        raise RuntimeError("broker down")

    with pytest.raises(RuntimeError, match="broker down"):
        record_impact(
            impact_session,
            _item("article-3", "AAPL earnings"),
            tickers=_UNIVERSE,
            edges=(),
            weights=load_publisher_weights(),
            keywords=load_keywords(),
            created_at=_CREATED,
            publish=explode,
            threshold=Decimal("0.7"),
        )
    row = impact_session.scalar(select(ImpactEvent))
    assert row is not None
    assert row.kafka_published is False


def test_database_rejects_a_bad_score_a_duplicate_and_a_bad_cost(league_conn) -> None:
    ids = league_conn.info["league_ids"]
    event_id = str(uuid.uuid4())
    _reject(
        league_conn,
        "ck_impact_events_score",
        """
        INSERT INTO league.impact_events
            (id, news_article_id, root_ticker, score, affected, published_at, created_at)
        VALUES
            (:id, 'n-high', 'AAPL', 1.001, '[]'::jsonb, now(), now())
        """,
        {"id": event_id},
    )
    _reject(
        league_conn,
        "ck_impact_events_score",
        """
        INSERT INTO league.impact_events
            (id, news_article_id, root_ticker, score, affected, published_at, created_at)
        VALUES
            (:id, 'n-low', 'AAPL', -0.001, '[]'::jsonb, now(), now())
        """,
        {"id": str(uuid.uuid4())},
    )
    league_conn.execute(
        text(
            """
            INSERT INTO league.impact_events
                (id, news_article_id, root_ticker, score, affected, published_at, created_at)
            VALUES
                (:id, 'n-ok', 'AAPL', 1, '[]'::jsonb, now(), now())
            """
        ),
        {"id": str(uuid.uuid4())},
    )
    with pytest.raises(IntegrityError) as caught:
        with league_conn.begin_nested():
            league_conn.execute(
                text(
                    """
                    INSERT INTO league.impact_events
                        (id, news_article_id, root_ticker, score, affected, published_at, created_at)
                    VALUES
                        (:id, 'n-ok', 'MSFT', 0, '[]'::jsonb, now(), now())
                    """
                ),
                {"id": str(uuid.uuid4())},
            )
    assert "uq_impact_events_news_article_id" in str(caught.value)
    _reject(
        league_conn,
        "ck_impact_events_affected_array",
        """
        INSERT INTO league.impact_events
            (id, news_article_id, root_ticker, score, affected, published_at, created_at)
        VALUES
            (:id, 'n-obj', 'AAPL', 0.5, '{}'::jsonb, now(), now())
        """,
        {"id": str(uuid.uuid4())},
    )
    _reject(
        league_conn,
        "ck_agent_cycles_cost_known",
        """
        INSERT INTO league.agent_cycles
            (id, agent_id, trigger, started_at, status, cost_usd, cost_status)
        VALUES
            (:id, :agent, 'manual', now(), 'running', 0, 'unknown')
        """,
        {"id": str(uuid.uuid4()), **ids},
    )
    _reject(
        league_conn,
        "ck_agent_cycles_cost_known",
        """
        INSERT INTO league.agent_cycles
            (id, agent_id, trigger, started_at, status, cost_status)
        VALUES
            (:id, :agent, 'manual', now(), 'running', 'reported')
        """,
        {"id": str(uuid.uuid4()), **ids},
    )
    _reject(
        league_conn,
        "ck_agent_cycles_cost_nonnegative",
        """
        INSERT INTO league.agent_cycles
            (id, agent_id, trigger, started_at, status, cost_usd, cost_status)
        VALUES
            (:id, :agent, 'manual', now(), 'running', -0.01, 'priced')
        """,
        {"id": str(uuid.uuid4()), **ids},
    )


def test_0002_turns_default_zero_into_unknown_and_downgrade_writes_zero_back() -> None:
    url = _url()
    engine = _engine(url)
    cfg = _config(url)
    ids: dict = {}
    with _restored_schema(engine, cfg):
        try:
            command.downgrade(cfg, "0001")
            with engine.begin() as conn:
                _seed(conn)
                ids = dict(conn.info["league_ids"])
                conn.execute(
                    text(
                        """
                        INSERT INTO league.agent_cycles
                            (id, agent_id, trigger, started_at, status)
                        VALUES
                            (:zero, :agent, 'scheduled', :started, 'finished')
                        """
                    ),
                    {"zero": str(uuid.uuid4()), "started": _WHEN, **ids},
                )
                conn.execute(
                    text(
                        """
                        INSERT INTO league.agent_cycles
                            (id, agent_id, trigger, started_at, status, cost_usd)
                        VALUES
                            (:priced, :agent, 'scheduled', :started, 'finished', 1.25)
                        """
                    ),
                    {"priced": str(uuid.uuid4()), "started": _WHEN, **ids},
                )
                zero_id = conn.execute(
                    text(
                        """
                        SELECT id::text FROM league.agent_cycles
                        WHERE agent_id = :agent AND cost_usd = 0
                        """
                    ),
                    ids,
                ).scalar_one()
                priced_id = conn.execute(
                    text(
                        """
                        SELECT id::text FROM league.agent_cycles
                        WHERE agent_id = :agent AND cost_usd = 1.25
                        """
                    ),
                    ids,
                ).scalar_one()
            command.upgrade(cfg, "head")
            with engine.connect() as conn:
                upgraded = {
                    row.id: row
                    for row in conn.execute(
                        text(
                            """
                            SELECT id::text AS id, cost_usd, cost_status
                            FROM league.agent_cycles
                            WHERE agent_id = :agent
                            """
                        ),
                        ids,
                    )
                }
            assert upgraded[zero_id].cost_usd is None
            assert upgraded[zero_id].cost_status == "unknown"
            assert upgraded[priced_id].cost_usd == Decimal("1.2500")
            assert upgraded[priced_id].cost_status == "priced"
            with engine.begin() as conn:
                conn.execute(
                    text(
                        """
                        INSERT INTO league.impact_events
                            (id, news_article_id, root_ticker, score, affected,
                             published_at, created_at)
                        VALUES
                            (:id, 'kept', 'AAPL', 0.800, '[]'::jsonb, :published, :created)
                        """
                    ),
                    {"id": str(uuid.uuid4()), "published": _WHEN, "created": _CREATED},
                )
            command.downgrade(cfg, "0001")
            with engine.connect() as conn:
                tables = conn.execute(
                    text(
                        """
                        SELECT c.relname
                        FROM pg_class c
                        JOIN pg_namespace n ON n.oid = c.relnamespace
                        WHERE n.nspname = 'league' AND c.relkind = 'r'
                        """
                    )
                ).scalars().all()
                assert "impact_events" not in tables
                collapsed = {
                    row.id: row.cost_usd
                    for row in conn.execute(
                        text(
                            """
                            SELECT id::text AS id, cost_usd
                            FROM league.agent_cycles
                            WHERE agent_id = :agent
                            """
                        ),
                        ids,
                    )
                }
            assert collapsed[zero_id] == Decimal("0.0000")
            assert collapsed[priced_id] == Decimal("1.2500")
        finally:
            command.upgrade(cfg, "head")
            if ids:
                with engine.begin() as conn:
                    conn.execute(
                        text("DELETE FROM league.agent_cycles WHERE agent_id = :agent"),
                        ids,
                    )
                    conn.execute(text("DELETE FROM league.impact_events"))
                    conn.execute(
                        text("DELETE FROM league.orders WHERE portfolio_id = :portfolio"),
                        ids,
                    )
                    conn.execute(
                        text("DELETE FROM league.portfolios WHERE id = :portfolio"),
                        ids,
                    )
                    conn.execute(
                        text("DELETE FROM league.agents WHERE id = :agent"),
                        ids,
                    )
                    conn.execute(
                        text("DELETE FROM league.seasons WHERE id = :season"),
                        ids,
                    )
                    conn.execute(
                        text("DELETE FROM league.leagues WHERE id = :league"),
                        ids,
                    )
                    conn.execute(
                        text("DELETE FROM league.players WHERE id = :player"),
                        ids,
                    )
                    conn.execute(
                        text("DELETE FROM public.users WHERE id = :user_id"),
                        ids,
                    )


def test_recommendation_stays_at_or_under_three_events_on_the_busiest_day() -> None:
    loads = (
        DayLoad(Decimal("0.5"), 10, 5, Decimal("2.00"), 6),
        DayLoad(Decimal("0.6"), 8, 5, Decimal("1.60"), 4),
        DayLoad(Decimal("0.7"), 4, 5, Decimal("0.80"), 3),
        DayLoad(Decimal("0.8"), 1, 5, Decimal("0.20"), 1),
    )
    chosen = recommend_threshold(loads)
    assert chosen.threshold == Decimal("0.7")
    assert chosen.fits_roster is True
    empty = recommend_threshold(
        (DayLoad(Decimal("0.7"), 0, 5, Decimal("0.00"), 0),)
    )
    assert empty.threshold == Decimal("0.7")
    assert empty.fits_roster is False
    over = recommend_threshold(
        (
            DayLoad(Decimal("0.5"), 10, 5, Decimal("2.00"), 6),
            DayLoad(Decimal("0.7"), 4, 5, Decimal("0.80"), 4),
            DayLoad(Decimal("0.8"), 0, 5, Decimal("0.00"), 0),
        )
    )
    assert over.threshold == Decimal("0.7")
    assert over.fits_roster is False
    day = datetime(2026, 6, 2, 15, 0, tzinfo=_UTC)
    items = (
        _item("a", "AAPL", published_at=day),
        _item("b", "MSFT", published_at=day + timedelta(days=1)),
    )
    load = day_load(items, items[:1], Decimal("0.7"))
    assert load.span_days == 2
    assert load.events_per_day == Decimal("0.50")
    assert load.busiest_day == 1
    assert nearest_rank((Decimal("0.1"), Decimal("0.2"), Decimal("0.3"), Decimal("0.4")), 50) == (
        Decimal("0.2")
    )


@given(
    salience=st.decimals(
        min_value=0, max_value=1, places=3, allow_nan=False, allow_infinity=False
    ),
    publisher=st.decimals(
        min_value=0, max_value=1, places=3, allow_nan=False, allow_infinity=False
    ),
    keyword=st.booleans(),
)
def test_score_stays_inside_zero_and_one(salience, publisher, keyword) -> None:
    score = combine_score(salience, publisher, keyword)
    assert Decimal("0") <= score <= Decimal("1")


@given(blocker=st.sampled_from(sorted(UPGRADE_BLOCKERS)))
def test_a_product_upgrade_does_not_count(blocker: str) -> None:
    assert keyword_hit(f"AAPL {blocker} upgrade", load_keywords()) is False
