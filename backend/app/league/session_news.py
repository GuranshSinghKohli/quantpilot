"""News for one XNYS session, scored into ``league.impact_events``.

The fetch is the existing Massive news adapter: ``GET /v2/reference/news``.
Stocks Basic includes it, updates it hourly, and keeps two years. ``limit``
defaults to 10 and caps at 1000. ``published_utc.gte`` / ``published_utc.lte``
bound the window. ``next_url`` is the next page. The news docs page does not
publish a numeric rate. This module uses the adapter's client, which the
registry paces at ``NEWS_REQUESTS_PER_MINUTE`` (default 5).

An article is scored only when ``published_at`` is inside ``[open, close)``.
``record_impact`` writes the row. The id is the UUID5 of the news id, so a
second fetch of the same article does not insert another row.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, aliased

from app.league.impact import (
    TRADE_PATH_TYPES,
    GraphEdge,
    NewsItem,
    PublisherWeights,
    event_id_for,
    load_keywords,
    load_publisher_weights,
    record_impact,
)
from app.league.models import ImpactEvent
from app.pipeline.sources.base import IngestRequest, NormalizationError
from app.pipeline.sources.massive import MassiveNewsAdapter

_PAGE_CAP = 100


class NewsKeyMissing(RuntimeError):
    """NEWS_API_KEY is empty. The message does not contain a key."""

    def __init__(self) -> None:
        super().__init__("NEWS_API_KEY is not set")


class NewsWindowTruncated(RuntimeError):
    """The session still had a next page after the page cap."""


@dataclass
class SessionNews:
    requests: int = 0
    stored: int = 0
    existing: int = 0
    outside: int = 0
    texts: dict[str, str] = field(default_factory=dict)


def fetch_session_news(
    session: Session,
    client,
    *,
    opened: datetime,
    closed: datetime,
    universe: tuple[str, ...] | list[str],
    now: datetime,
    edges: tuple[GraphEdge, ...] | list[GraphEdge] = (),
    publish=None,
    weights: PublisherWeights | None = None,
    keywords=None,
) -> SessionNews:
    """Fetch, score, and store. ``now`` is the wall clock used as ``created_at``."""
    if opened.tzinfo is None or closed.tzinfo is None or now.tzinfo is None:
        raise ValueError("opened, closed, and now must be timezone-aware")
    if closed <= opened:
        raise ValueError("closed must be after opened")
    names = tuple(universe)
    desk_weights = weights if weights is not None else load_publisher_weights()
    desk_keywords = keywords if keywords is not None else load_keywords()
    sender = publish if publish is not None else (lambda _message: None)
    counter = _Counter(client)
    adapter = MassiveNewsAdapter(counter)
    request = IngestRequest(
        start=opened,
        end=closed,
        symbols=(),
        page_size=1000,
        max_records=100_000,
        max_pages=_PAGE_CAP,
    )
    report = SessionNews()
    seen: set[str] = set()
    for stream in adapter.streams(request):
        for page in stream.pages():
            if page.has_more and counter.calls >= _PAGE_CAP:
                raise NewsWindowTruncated(
                    f"news page cap {_PAGE_CAP} left a cursor for {opened.isoformat()}"
                )
            for item in page.items:
                _consume(
                    session,
                    item,
                    adapter,
                    opened=opened,
                    closed=closed,
                    names=names,
                    now=now,
                    edges=tuple(edges),
                    weights=desk_weights,
                    keywords=desk_keywords,
                    publish=sender,
                    report=report,
                    seen=seen,
                )
    report.requests = counter.calls
    session.commit()
    return report


def _consume(
    session,
    item,
    adapter,
    *,
    opened,
    closed,
    names,
    now,
    edges,
    weights,
    keywords,
    publish,
    report: SessionNews,
    seen: set[str],
) -> None:
    try:
        record = adapter.normalize(item, ingested_at=now)
    except NormalizationError:
        return
    published = record.published_at
    if published < opened or published >= closed:
        report.outside += 1
        return
    article_id = str(record.external_id)
    if article_id in seen:
        return
    seen.add(article_id)
    news = NewsItem(
        news_article_id=article_id,
        title=record.title,
        summary=record.summary or "",
        publisher=record.publisher or "",
        published_at=published,
        tickers=tuple(record.tickers or ()),
    )
    existed = session.scalar(
        select(ImpactEvent.id).where(ImpactEvent.news_article_id == article_id)
    )
    row = record_impact(
        session,
        news,
        tickers=names,
        edges=edges,
        weights=weights,
        keywords=keywords,
        created_at=now,
        publish=publish,
    )
    if row is None:
        return
    if row.id != event_id_for(article_id):
        raise RuntimeError("impact event id is not the news id")
    report.texts[article_id] = f"{news.title}\n{news.summary}".strip()
    if existed is None:
        report.stored += 1
    else:
        report.existing += 1


def load_trade_edges(session: Session, universe: set[str]) -> tuple[GraphEdge, ...]:
    """Supported trade-path edges whose endpoints are in the universe.

    Postgres ``relationships`` is the source. The walker uses ticker names.
    """
    from app.domain.models import Company, Relationship

    left = aliased(Company)
    right = aliased(Company)
    rows = session.execute(
        select(
            Relationship.id,
            Relationship.relationship_type,
            Relationship.status,
            Relationship.valid_from,
            left.ticker,
            left.tickers,
            right.ticker,
            right.tickers,
        )
        .join(left, left.entity_id == Relationship.subject_entity_id)
        .join(right, right.entity_id == Relationship.object_entity_id)
        .where(
            Relationship.status == "supported",
            Relationship.relationship_type.in_(tuple(TRADE_PATH_TYPES)),
            Relationship.valid_from.is_not(None),
        )
    ).all()
    edges: list[GraphEdge] = []
    for edge_id, rel_type, status, valid_from, left_ticker, left_tickers, right_ticker, right_tickers in rows:
        src = _universe_ticker(left_ticker, left_tickers, universe)
        dst = _universe_ticker(right_ticker, right_tickers, universe)
        if src is None or dst is None or src == dst or valid_from is None:
            continue
        if valid_from.tzinfo is None:
            continue
        edges.append(
            GraphEdge(
                edge_id=str(edge_id),
                src=src,
                dst=dst,
                rel_type=str(rel_type),
                status=str(status),
                valid_from=valid_from,
            )
        )
    return tuple(edges)


def _universe_ticker(primary, listed, universe: set[str]) -> str | None:
    if isinstance(primary, str) and primary in universe:
        return primary
    if isinstance(listed, list):
        for ticker in listed:
            if isinstance(ticker, str) and ticker in universe:
                return ticker
    return None


class _Counter:
    provider = "massive"

    def __init__(self, client) -> None:
        self._client = client
        self.calls = 0

    def get_json(self, target, params=None, *, operation):
        self.calls += 1
        return self._client.get_json(target, params, operation=operation)
