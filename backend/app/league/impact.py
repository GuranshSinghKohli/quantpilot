"""Publication-time impact events.

The score is how clearly an article names a universe ticker, how credible the
publisher is, and whether the text contains a shock word. It does not read a
price, a return, or a theme. Novelty is a gate: a second stored event for the
same root inside 24 hours is not written.

The row id is the UUID5 of ``news_article_id``. That id is the Kafka key on
``events.impact``. A retry after a lost ``kafka_published`` update sends the
same key and the same body. Consumers dedupe on ``event_id``.

Affected names walk up to three hops on supported trade-path edges whose
``valid_from`` is present and not after the article. The live graph only has
GICS ``COMPETES_WITH`` edges. The walker still accepts the other trade-path
types so a later edge is used without a scorer change.
"""

from __future__ import annotations

import csv
import json
import re
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
from pathlib import Path
from typing import Callable, Mapping, Sequence

from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.league.config import LeagueSettings
from app.league.models import ImpactEvent
from app.pipeline.kafka.producer import OutboundMessage

_REPO_ROOT = Path(__file__).resolve().parents[3]
_PUBLISHER_COLUMNS = ("publisher", "weight")
_KEYWORD_COLUMNS = ("keyword",)
_QUANTUM = Decimal("0.001")
_CENTS = Decimal("0.01")

SALIENCE_WEIGHT = Decimal("0.45")
PUBLISHER_WEIGHT_TERM = Decimal("0.35")
KEYWORD_WEIGHT = Decimal("0.20")
EMPTY_PUBLISHER_WEIGHT = Decimal("0.2")
OTHER_PUBLISHER_WEIGHT = Decimal("0.4")
NOVELTY_WINDOW = timedelta(hours=24)
IMPACT_TOPIC = "events.impact"
MAX_HOPS = 3
MAX_AFFECTED = 50
EVENT_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "quantpilot://league/impact-event")
TRADE_PATH_TYPES = frozenset(
    {"SUPPLIES", "CUSTOMER_OF", "COMPETES_WITH", "PARTNERED_WITH", "INVESTED_IN"}
)
UPGRADE_BLOCKERS = frozenset(
    {
        "software",
        "app",
        "application",
        "system",
        "firmware",
        "hardware",
        "product",
        "os",
        "platform",
        "feature",
        "service",
        "services",
    }
)
_WORD = re.compile(r"[A-Za-z0-9]+")
_THRESHOLDS = (
    Decimal("0.5"),
    Decimal("0.6"),
    Decimal("0.7"),
    Decimal("0.8"),
)
_AGENT_EVENT_CAP = 3


class ImpactInputError(Exception):
    """The article, the edge, or a weight file cannot be scored."""


@dataclass(frozen=True)
class NewsItem:
    news_article_id: str
    title: str
    summary: str
    publisher: str
    published_at: datetime
    tickers: tuple[str, ...] = ()


@dataclass(frozen=True)
class ScoreResult:
    news_article_id: str
    root_ticker: str | None
    score: Decimal
    salience: Decimal
    publisher_weight: Decimal
    keyword_hit: bool
    store: bool
    reason: str


@dataclass(frozen=True)
class GraphEdge:
    edge_id: str
    src: str
    dst: str
    rel_type: str
    status: str
    valid_from: datetime | None


@dataclass(frozen=True)
class Affected:
    ticker: str
    path_id: str
    hops: int
    edge_ids: tuple[str, ...]


@dataclass(frozen=True)
class PublisherWeights:
    named: Mapping[str, Decimal]
    empty: Decimal = EMPTY_PUBLISHER_WEIGHT
    other: Decimal = OTHER_PUBLISHER_WEIGHT

    def weight_for(self, publisher: str) -> Decimal:
        if publisher.strip() == "":
            return self.empty
        return self.named.get(normalize_publisher(publisher), self.other)


@dataclass(frozen=True)
class KeywordList:
    words: frozenset[str]


@dataclass(frozen=True)
class TickerIndex:
    tickers: tuple[str, ...]

    def counts(self, title: str, summary: str, listed: Sequence[str]) -> dict[str, int]:
        universe = set(self.tickers)
        text_body = f"{title}\n{summary}"
        counts: dict[str, int] = {}
        for ticker in self.tickers:
            found = len(_ticker_pattern(ticker).findall(text_body))
            if found:
                counts[ticker] = found
        for raw in listed:
            ticker = raw.strip().upper()
            if ticker in universe and ticker not in counts:
                counts[ticker] = 1
        return counts


@dataclass(frozen=True)
class DayLoad:
    threshold: Decimal
    events: int
    span_days: int
    events_per_day: Decimal
    busiest_day: int


@dataclass(frozen=True)
class Recommendation:
    threshold: Decimal
    fits_roster: bool
    reason: str


def event_id_for(news_article_id: str) -> uuid.UUID:
    """The same news id always maps to the same event id."""
    if news_article_id.strip() == "":
        raise ImpactInputError("news_article_id is blank")
    return uuid.uuid5(EVENT_NAMESPACE, news_article_id)


def normalize_publisher(name: str) -> str:
    folded = name.strip().casefold().replace("’", "'").replace("'", "")
    folded = " ".join(folded.split())
    if folded.startswith("the "):
        folded = folded[4:]
    return folded


def load_publisher_weights(path: str | Path | None = None) -> PublisherWeights:
    resolved = _resolve(path, "config/publisher_weights.csv")
    named: dict[str, Decimal] = {}
    with resolved.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        found = tuple(reader.fieldnames or ())
        if found != _PUBLISHER_COLUMNS:
            raise ImpactInputError(
                f"publisher columns must be {', '.join(_PUBLISHER_COLUMNS)}; found {found}"
            )
        for row in reader:
            key = normalize_publisher(row["publisher"] or "")
            if key == "":
                raise ImpactInputError("publisher weight row is blank")
            if key in named:
                raise ImpactInputError(f"duplicate publisher: {key}")
            weight = _unit_decimal(row["weight"] or "", key)
            named[key] = weight
    if not named:
        raise ImpactInputError("publisher weight file is empty")
    return PublisherWeights(named)


def load_keywords(path: str | Path | None = None) -> KeywordList:
    resolved = _resolve(path, "config/impact_keywords.csv")
    words: list[str] = []
    with resolved.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        found = tuple(reader.fieldnames or ())
        if found != _KEYWORD_COLUMNS:
            raise ImpactInputError(
                f"keyword columns must be {', '.join(_KEYWORD_COLUMNS)}; found {found}"
            )
        for row in reader:
            word = (row["keyword"] or "").strip().casefold()
            if word == "" or not _WORD.fullmatch(word):
                raise ImpactInputError(f"keyword must be one word: {word!r}")
            if word in words:
                raise ImpactInputError(f"duplicate keyword: {word}")
            words.append(word)
    if not words:
        raise ImpactInputError("keyword file is empty")
    return KeywordList(frozenset(words))


def combine_score(salience: Decimal, publisher: Decimal, keyword: bool) -> Decimal:
    """Quantize ``0.45 * salience + 0.35 * publisher + 0.20 * keyword`` to 3 places."""
    keyword_value = Decimal(1) if keyword else Decimal(0)
    raw = (
        SALIENCE_WEIGHT * salience
        + PUBLISHER_WEIGHT_TERM * publisher
        + KEYWORD_WEIGHT * keyword_value
    )
    return raw.quantize(_QUANTUM, rounding=ROUND_HALF_UP)


def keyword_hit(text_body: str, keywords: KeywordList) -> bool:
    """A whole word from the list. ``software upgrade`` is not an analyst upgrade."""
    tokens = [match.group(0).casefold() for match in _WORD.finditer(text_body)]
    for index, token in enumerate(tokens):
        if token not in keywords.words:
            continue
        if token == "upgrade" and index > 0 and tokens[index - 1] in UPGRADE_BLOCKERS:
            continue
        return True
    return False


def score_news(
    item: NewsItem,
    *,
    tickers: TickerIndex | Sequence[str],
    weights: PublisherWeights,
    keywords: KeywordList,
    threshold: Decimal,
    prior: Sequence[tuple[str, datetime]] = (),
) -> ScoreResult:
    """Score one article. ``prior`` is already stored ``(root, published_at)`` pairs."""
    _aware(item.published_at, "published_at")
    index = tickers if isinstance(tickers, TickerIndex) else TickerIndex(tuple(tickers))
    counts = index.counts(item.title, item.summary, item.tickers)
    picked = _pick_root(counts, item.tickers)
    if picked is None:
        return _empty(item, "no_universe_ticker")
    root, salience = picked
    if _novelty_blocks(root, item.published_at, prior):
        return _empty(item, "novelty", root=root, salience=salience)
    publisher_weight = weights.weight_for(item.publisher)
    hit = keyword_hit(f"{item.title}\n{item.summary}", keywords)
    score = combine_score(salience, publisher_weight, hit)
    store = score >= threshold
    return ScoreResult(
        news_article_id=item.news_article_id,
        root_ticker=root,
        score=score,
        salience=salience,
        publisher_weight=publisher_weight,
        keyword_hit=hit,
        store=store,
        reason="event" if store else "below_threshold",
    )


def affected_tickers(
    root: str,
    published_at: datetime,
    edges: Sequence[GraphEdge],
) -> tuple[Affected, ...]:
    """Shortest supported trade-path within 3 hops. Root is hop 0."""
    _aware(published_at, "published_at")
    adjacency: dict[str, list[GraphEdge]] = {}
    for edge in edges:
        if not _edge_usable(edge, published_at):
            continue
        adjacency.setdefault(edge.src, []).append(edge)
    for neighbors in adjacency.values():
        neighbors.sort(key=lambda edge: (edge.dst, edge.edge_id))

    reached: dict[str, Affected] = {root: Affected(root, "", 0, ())}
    frontier = [root]
    for hop in range(1, MAX_HOPS + 1):
        found: dict[str, tuple[str, tuple[str, ...]]] = {}
        for node in frontier:
            parent = reached[node]
            for edge in adjacency.get(node, ()):
                if edge.dst in reached:
                    continue
                path = parent.edge_ids + (edge.edge_id,)
                current = found.get(edge.dst)
                if current is None or path < current[1]:
                    found[edge.dst] = (edge.edge_id, path)
        frontier = []
        for dst in sorted(found):
            path_id, path = found[dst]
            reached[dst] = Affected(dst, path_id, hop, path)
            frontier.append(dst)
    ordered = sorted(reached.values(), key=lambda item: (item.hops, item.ticker, item.path_id))
    return tuple(ordered[:MAX_AFFECTED])


def impact_message(row: ImpactEvent) -> OutboundMessage:
    """Wire body. ``edge_ids`` stay on the Postgres row."""
    affected = [
        {"hops": item["hops"], "path_id": item["path_id"], "ticker": item["ticker"]}
        for item in row.affected
    ]
    body = {
        "affected": affected,
        "event_id": str(row.id),
        "impact_score": f"{row.score:.3f}",
        "news_id": row.news_article_id,
        "root_ticker": row.root_ticker,
    }
    payload = json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
    return OutboundMessage(topic=IMPACT_TOPIC, key=str(row.id), value=payload)


def record_impact(
    session: Session,
    item: NewsItem,
    *,
    tickers: TickerIndex | Sequence[str],
    edges: Sequence[GraphEdge],
    weights: PublisherWeights,
    keywords: KeywordList,
    created_at: datetime,
    publish: Callable[[OutboundMessage], None],
    threshold: Decimal | None = None,
    mark: Callable[[], None] | None = None,
) -> ImpactEvent | None:
    """Insert the row, then publish. A lost flag update republishes the same id."""
    _aware(created_at, "created_at")
    if item.news_article_id.strip() == "":
        raise ImpactInputError("news_article_id is blank")
    existing = session.scalar(
        select(ImpactEvent).where(ImpactEvent.news_article_id == item.news_article_id)
    )
    if existing is not None:
        if not existing.kafka_published:
            _send(session, existing, publish, mark)
        return existing

    cutoff = LeagueSettings().EVENT_IMPACT_THRESHOLD if threshold is None else threshold
    index = tickers if isinstance(tickers, TickerIndex) else TickerIndex(tuple(tickers))
    preview = score_news(
        item,
        tickers=index,
        weights=weights,
        keywords=keywords,
        threshold=cutoff,
        prior=(),
    )
    if preview.root_ticker is None:
        return None
    window_start = item.published_at - NOVELTY_WINDOW
    prior_rows = session.execute(
        select(ImpactEvent.root_ticker, ImpactEvent.published_at).where(
            ImpactEvent.root_ticker == preview.root_ticker,
            ImpactEvent.news_article_id != item.news_article_id,
            ImpactEvent.published_at <= item.published_at,
            ImpactEvent.published_at >= window_start,
        )
    ).all()
    scored = score_news(
        item,
        tickers=index,
        weights=weights,
        keywords=keywords,
        threshold=cutoff,
        prior=tuple(prior_rows),
    )
    if not scored.store or scored.root_ticker is None:
        return None
    affected = affected_tickers(scored.root_ticker, item.published_at, edges)
    row = ImpactEvent(
        id=event_id_for(item.news_article_id),
        news_article_id=item.news_article_id,
        root_ticker=scored.root_ticker,
        score=scored.score,
        affected=[
            {
                "edge_ids": list(item_affected.edge_ids),
                "hops": item_affected.hops,
                "path_id": item_affected.path_id,
                "ticker": item_affected.ticker,
            }
            for item_affected in affected
        ],
        published_at=item.published_at,
        created_at=created_at,
        kafka_published=False,
    )
    try:
        with session.begin_nested():
            session.add(row)
            session.flush()
    except IntegrityError:
        raced = session.scalar(
            select(ImpactEvent).where(ImpactEvent.news_article_id == item.news_article_id)
        )
        if raced is None:
            raise
        if not raced.kafka_published:
            _send(session, raced, publish, mark)
        return raced
    _send(session, row, publish, mark)
    return row


def nearest_rank(scores: Sequence[Decimal], percent: int) -> Decimal:
    """Ceil-rank percentile. ``percent`` is 0 through 100."""
    ordered = sorted(scores)
    if not ordered:
        raise ImpactInputError("no scores")
    if percent <= 0:
        return ordered[0]
    if percent >= 100:
        return ordered[-1]
    index = (percent * len(ordered) + 99) // 100 - 1
    return ordered[index]


def select_events(
    items: Sequence[NewsItem],
    *,
    tickers: TickerIndex | Sequence[str],
    weights: PublisherWeights,
    keywords: KeywordList,
    threshold: Decimal,
) -> tuple[NewsItem, ...]:
    """Dry-run selection. Nothing is written. Novelty uses events that pass."""
    index = tickers if isinstance(tickers, TickerIndex) else TickerIndex(tuple(tickers))
    prior: list[tuple[str, datetime]] = []
    chosen: list[NewsItem] = []
    for item in sorted(items, key=lambda row: (row.published_at, row.news_article_id)):
        scored = score_news(
            item,
            tickers=index,
            weights=weights,
            keywords=keywords,
            threshold=threshold,
            prior=prior,
        )
        if scored.store and scored.root_ticker is not None:
            chosen.append(item)
            prior.append((scored.root_ticker, item.published_at))
    return tuple(chosen)


def day_load(items: Sequence[NewsItem], stored: Sequence[NewsItem], threshold: Decimal) -> DayLoad:
    if not items:
        return DayLoad(threshold, 0, 0, Decimal("0.00"), 0)
    dates = [row.published_at.astimezone(_UTC).date() for row in items]
    span = (max(dates) - min(dates)).days + 1
    counts = Counter(row.published_at.astimezone(_UTC).date() for row in stored)
    busiest = max(counts.values(), default=0)
    per_day = (Decimal(len(stored)) / Decimal(span)).quantize(_CENTS, rounding=ROUND_HALF_UP)
    return DayLoad(threshold, len(stored), span, per_day, busiest)


def recommend_threshold(loads: Sequence[DayLoad]) -> Recommendation:
    """Prefer a busiest day at or under the per-agent cap of 3.

    Every roster row shares one interest set, so one event can wake all 12
    agents. Three events on the busiest day fill ``MAX_EVENT_CYCLES_PER_DAY``.
    """
    producing = [load for load in loads if load.events > 0]
    if not producing:
        return Recommendation(
            Decimal("0.7"),
            False,
            "no stored article clears a threshold; keep 0.7 and recalibrate",
        )
    eligible = [load for load in producing if load.busiest_day <= _AGENT_EVENT_CAP]
    if eligible:
        eligible.sort(key=lambda load: (abs(_AGENT_EVENT_CAP - load.busiest_day), load.threshold))
        chosen = eligible[0]
        return Recommendation(
            chosen.threshold,
            True,
            f"busiest day is {chosen.busiest_day}, at or under the per-agent cap of 3",
        )
    quietest = min(producing, key=lambda load: (load.busiest_day, load.threshold))
    return Recommendation(
        Decimal("0.7"),
        False,
        (
            f"busiest day at {quietest.threshold} is {quietest.busiest_day}, "
            "above the per-agent cap of 3; keep 0.7"
        ),
    )


def load_news_items(connection) -> list[NewsItem]:
    """Read stored news. Titles live on ``sources``. Summary and tickers may be absent."""
    rows = connection.execute(
        text(
            """
            SELECT s.id::text,
                   coalesce(s.title, ''),
                   coalesce(a.summary, ''),
                   coalesce(s.publisher, ''),
                   s.published_at,
                   a.tickers
            FROM sources s
            LEFT JOIN news_articles a ON a.source_id = s.id
            WHERE s.source_type = 'news' AND s.published_at IS NOT NULL
            """
        )
    ).all()
    items: list[NewsItem] = []
    for row in rows:
        items.append(
            NewsItem(
                news_article_id=row[0],
                title=row[1],
                summary=row[2],
                publisher=row[3],
                published_at=row[4],
                tickers=_ticker_list(row[5]),
            )
        )
    return items


def raw_scores(
    items: Sequence[NewsItem],
    *,
    tickers: TickerIndex,
    weights: PublisherWeights,
    keywords: KeywordList,
) -> tuple[Decimal, ...]:
    """Formula scores for articles that name a universe ticker. Novelty is not applied."""
    scores: list[Decimal] = []
    for item in items:
        scored = score_news(
            item,
            tickers=tickers,
            weights=weights,
            keywords=keywords,
            threshold=Decimal("0"),
            prior=(),
        )
        if scored.root_ticker is not None and scored.reason != "novelty":
            scores.append(scored.score)
    return tuple(scores)


def _send(
    session: Session,
    row: ImpactEvent,
    publish: Callable[[OutboundMessage], None],
    mark: Callable[[], None] | None,
) -> None:
    publish(impact_message(row))
    if mark is not None:
        mark()
    session.execute(
        update(ImpactEvent).where(ImpactEvent.id == row.id).values(kafka_published=True)
    )
    session.flush()
    session.refresh(row)


def _edge_usable(edge: GraphEdge, published_at: datetime) -> bool:
    if edge.rel_type not in TRADE_PATH_TYPES:
        return False
    if edge.status != "supported":
        return False
    if edge.valid_from is None:
        return False
    _aware(edge.valid_from, "valid_from")
    if edge.src == "" or edge.dst == "" or edge.src == edge.dst:
        return False
    return edge.valid_from <= published_at


def _pick_root(
    counts: Mapping[str, int], listed: Sequence[str]
) -> tuple[str, Decimal] | None:
    if not counts:
        return None
    best = max(counts.values())
    order = {ticker.strip().upper(): index for index, ticker in enumerate(listed)}
    tied = sorted(ticker for ticker, hits in counts.items() if hits == best)
    tied.sort(key=lambda ticker: (order.get(ticker, len(order)), ticker))
    root = tied[0]
    if len(counts) == 1:
        salience = Decimal(1)
    else:
        salience = Decimal(counts[root]) / Decimal(sum(counts.values()))
    return root, salience


def _novelty_blocks(
    root: str, published_at: datetime, prior: Sequence[tuple[str, datetime]]
) -> bool:
    for other_root, other_at in prior:
        _aware(other_at, "prior published_at")
        if other_root != root:
            continue
        delta = published_at - other_at
        if timedelta(0) <= delta <= NOVELTY_WINDOW:
            return True
    return False


def _empty(
    item: NewsItem,
    reason: str,
    *,
    root: str | None = None,
    salience: Decimal = Decimal(0),
) -> ScoreResult:
    return ScoreResult(
        news_article_id=item.news_article_id,
        root_ticker=root,
        score=Decimal("0.000"),
        salience=salience,
        publisher_weight=Decimal(0),
        keyword_hit=False,
        store=False,
        reason=reason,
    )


def _aware(value: datetime, label: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ImpactInputError(f"{label} must be timezone-aware")


def _unit_decimal(raw: str, label: str) -> Decimal:
    try:
        number = Decimal(raw)
    except Exception as exc:
        raise ImpactInputError(f"invalid weight for {label}: {raw!r}") from exc
    if not number.is_finite() or number < 0 or number > 1:
        raise ImpactInputError(f"weight for {label} must be from 0 through 1")
    return number


def _resolve(path: str | Path | None, default: str) -> Path:
    source = Path(default if path is None else path)
    resolved = source if source.is_absolute() else _REPO_ROOT / source
    if not resolved.is_file():
        raise ImpactInputError(f"file not found: {resolved}")
    return resolved


def republish_unpublished_impacts(
    session: Session,
    publish: Callable[[OutboundMessage], None],
) -> int:
    """Send impact rows whose outbox flag is still false, then set the flag."""
    rows = session.scalars(
        select(ImpactEvent)
        .where(ImpactEvent.kafka_published.is_(False))
        .order_by(ImpactEvent.created_at.asc(), ImpactEvent.id.asc())
    ).all()
    sent = 0
    for row in rows:
        _send(session, row, publish, None)
        session.commit()
        sent += 1
    return sent


def _ticker_list(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    parsed = value
    if isinstance(value, str):
        parsed = json.loads(value)
    if not isinstance(parsed, list):
        return ()
    return tuple(str(item) for item in parsed)


@lru_cache(maxsize=1024)
def _ticker_pattern(ticker: str) -> re.Pattern[str]:
    body = re.escape(ticker)
    if len(ticker) == 1:
        return re.compile(rf"(?:\$|\(){body}(?![A-Z0-9.])")
    return re.compile(rf"(?<![A-Z0-9.]){body}(?![A-Z0-9.])")


_UTC = timezone.utc
