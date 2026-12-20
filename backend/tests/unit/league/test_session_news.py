"""Session news is scored before the replay walk. The client is fake."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select

from app.league.cycle import load_visible_news
from app.league.impact import event_id_for
from app.league.local_url import LeagueDatabaseRefused
from app.league.models import ImpactEvent
from app.league.replay_t1 import session_ready
from app.league.session_news import NewsWindowTruncated, fetch_session_news, load_trade_edges
from app.league.arena_day import arena_database, assert_connected_database
from app.league.replay_t1 import ReplayNotReady, run_replay_t1
from app.league.sim.xnys import XNYSCalendar
from tests.unit.league.test_fills import league_session
from tests.unit.league.test_replay_t1 import _Market

_ = league_session
CALENDAR = XNYSCalendar()
SESSION = date(2026, 11, 20)
_NY = ZoneInfo("America/New_York")


def _article(article_id: str, published: datetime, *, ticker: str = "QQA") -> dict:
    return {
        "id": article_id,
        "title": f"{ticker} reported earnings",
        "description": "A desk note.",
        "article_url": f"https://example.test/{article_id}",
        "published_utc": published.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "publisher": {"name": "Reuters"},
        "tickers": [ticker],
    }


class _News:
    def __init__(self, pages: list[dict]) -> None:
        self.pages = list(pages)
        self.calls: list[tuple] = []

    def get_json(self, target, params=None, *, operation):
        self.calls.append((operation, target, params))
        body = self.pages.pop(0)
        return body, {}


def test_arena_refuses_every_database_except_dev_quantpilot() -> None:
    dev = "postgresql://quantpilot:quantpilot@127.0.0.1:5433/quantpilot"
    test = "postgresql://quantpilot:quantpilot@127.0.0.1:5433/quantpilot_test"
    other = "postgresql://quantpilot:quantpilot@127.0.0.1:5433/roadsafety"
    remote = "postgresql://quantpilot:quantpilot@example.com:5432/quantpilot"
    assert arena_database(dev, dry_run=False) == "quantpilot"
    assert arena_database(test, dry_run=True) == "quantpilot_test"
    with pytest.raises(LeagueDatabaseRefused):
        arena_database(test, dry_run=False)
    with pytest.raises(LeagueDatabaseRefused):
        arena_database(other, dry_run=True)
    with pytest.raises(LeagueDatabaseRefused):
        arena_database(remote, dry_run=False)


def test_connected_database_must_match_the_url(league_session) -> None:
    session, _seed, _engine = league_session
    assert_connected_database(session, "quantpilot_test")
    with pytest.raises(LeagueDatabaseRefused):
        assert_connected_database(session, "quantpilot")


def test_a_non_session_and_an_early_clock_make_no_requests() -> None:
    client = _Market()
    now = datetime(2026, 11, 29, 16, 0, tzinfo=timezone.utc)
    with pytest.raises(ReplayNotReady):
        run_replay_t1(
            None,
            now=now,
            calendar=CALENDAR,
            market=client,
            universe=None,
            agents=(),
            portfolio_ids=(),
            base_url="https://api.massive.com",
            on=date(2026, 11, 21),
        )
    early = datetime(2026, 11, 21, 0, 15, tzinfo=_NY)
    with pytest.raises(ReplayNotReady):
        run_replay_t1(
            None,
            now=early,
            calendar=CALENDAR,
            market=client,
            universe=None,
            agents=(),
            portfolio_ids=(),
            base_url="https://api.massive.com",
            on=SESSION,
        )
    assert client.calls == []


def test_explicit_session_waits_until_00_30_the_next_day() -> None:
    thursday = date(2026, 11, 19)
    assert session_ready(datetime(2026, 11, 20, 0, 29, tzinfo=_NY), thursday) is False
    assert session_ready(datetime(2026, 11, 20, 0, 30, tzinfo=_NY), thursday) is True
    assert session_ready(datetime(2026, 11, 21, 0, 15, tzinfo=_NY), thursday) is True


def _pages(opened, closed, inside) -> list[dict]:
    return [
        {
            "status": "OK",
            "results": [
                _article("before", opened - timedelta(minutes=1)),
                _article("inside", inside),
                _article("at-close", closed),
            ],
            "next_url": "https://api.massive.com/v2/reference/news?cursor=next",
        },
        {"status": "OK", "results": []},
    ]


def test_session_news_keeps_the_open_interval_and_is_idempotent(league_session) -> None:
    session, _seed, _engine = league_session
    opened, closed = CALENDAR.session_bounds(SESSION)
    inside = opened + timedelta(hours=5)
    client = _News(_pages(opened, closed, inside))
    now = datetime(2026, 11, 21, 5, 30, tzinfo=timezone.utc)
    first = fetch_session_news(
        session, client, opened=opened, closed=closed, universe=("QQA",), now=now
    )
    assert first.requests == 2
    assert first.stored == 1
    assert first.outside == 2
    assert first.existing == 0
    assert "inside" in first.texts
    params = client.calls[0][2]
    assert params["published_utc.gte"]
    assert params["published_utc.lte"]
    assert params["limit"] == 1000
    assert "ticker" not in params
    assert client.calls[0][0] == "news"
    assert client.calls[1][1].endswith("cursor=next")
    row = session.scalar(select(ImpactEvent).where(ImpactEvent.news_article_id == "inside"))
    assert row.id == event_id_for("inside")
    assert row.published_at == inside.astimezone(timezone.utc).replace(microsecond=0)
    hidden = load_visible_news(session, opened, {"QQA"}, news_text=first.texts)
    assert [item.news_id for item in hidden] == []
    visible = load_visible_news(session, inside, {"QQA"}, news_text=first.texts)
    assert [item.news_id for item in visible] == ["inside"]
    assert "earnings" in visible[0].text
    again = fetch_session_news(
        session,
        _News(_pages(opened, closed, inside)),
        opened=opened,
        closed=closed,
        universe=("QQA",),
        now=now,
    )
    assert again.stored == 0
    assert again.existing == 1
    count = session.scalar(
        select(func.count()).select_from(ImpactEvent).where(ImpactEvent.news_article_id == "inside")
    )
    assert count == 1
    assert load_trade_edges(session, {"QQA"}) == ()


def test_a_full_page_cap_with_a_cursor_is_not_scored(league_session) -> None:
    session, _seed, _engine = league_session
    opened, closed = CALENDAR.session_bounds(SESSION)
    pages = []
    for index in range(100):
        pages.append(
            {
                "status": "OK",
                "results": [_article("page", opened)],
                "next_url": f"https://api.massive.com/v2/reference/news?cursor={index}",
            }
        )
    client = _News(pages)
    with pytest.raises(NewsWindowTruncated):
        fetch_session_news(
            session,
            client,
            opened=opened,
            closed=closed,
            universe=("QQA",),
            now=datetime(2026, 11, 21, 5, 30, tzinfo=timezone.utc),
        )
    assert len(client.calls) == 100


def test_replay_fetches_news_before_minute_bars(league_session) -> None:
    from app.league.replay_t1 import run_replay_t1

    session, _seed, _engine = league_session
    opened, closed = CALENDAR.session_bounds(SESSION)
    inside = opened + timedelta(hours=5)
    order: list[str] = []

    class _LoggedNews(_News):
        def get_json(self, target, params=None, *, operation):
            order.append("news")
            return super().get_json(target, params, operation=operation)

    class _LoggedMarket(_Market):
        def get_json(self, target, params=None, *, operation):
            order.append("minute" if operation not in ("league.grouped_daily", "league.splits") else operation)
            return super().get_json(target, params, operation=operation)

    news = _LoggedNews(
        [
            {
                "status": "OK",
                "results": [_article("desk", inside)],
                "next_url": "https://api.massive.com/v2/reference/news?cursor=done",
            },
            {"status": "OK", "results": []},
        ]
    )
    market = _LoggedMarket()
    universe = SimpleNamespace(listings=(SimpleNamespace(ticker="QQA"),))
    report = run_replay_t1(
        session,
        now=datetime(2026, 11, 21, 5, 30, tzinfo=timezone.utc),
        calendar=CALENDAR,
        market=market,
        universe=universe,
        agents=(),
        portfolio_ids=(),
        base_url="https://api.massive.com",
        on=SESSION,
        news_client=news,
    )
    assert report.news_requests == 2
    assert report.events_stored == 1
    assert report.cycles == 0
    assert order.index("news") < order.index("minute")
    assert all(call[0] != "news" for call in market.calls)
