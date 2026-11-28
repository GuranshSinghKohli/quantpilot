"""News-derived relationship edges from Massive articles.

The cue list is the one in app.graph.candidates. Co-mention is not an edge.
There is no LLM call. valid_from is the earliest supporting article's
published_at. A GICS COMPETES_WITH edge is left at 2018-09-28 when an article
also says the companies compete. The article is still stored as evidence.

The cache is gitignored. A re-run skips articles already in it. The review
file is a sample of 30 edges for a person to label. It stores a short excerpt,
not the article body.
"""

from __future__ import annotations

import csv
import json
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import EvidenceType, ProvenanceKind, RelationshipType, SourceType
from app.domain.models import Company, EvidenceRecord, Relationship, Source
from app.domain.schemas import EvidenceIn, SourceIn
from app.graph.candidates import _CUES, evidence_explicitly_states
from app.graph.resolve import EntityRef
from app.graph.service import RelationshipCandidate, persist_relationship
from app.league.graph_seed import GICS_VALID_FROM
from app.pipeline.sources.base import SourceItem
from app.pipeline.sources.massive import NEWS_PATH, MassiveNewsAdapter
from app.repositories.sources import add_evidence, upsert_source

NEWS_CONFIDENCE = 0.7
EXCERPT_LIMIT = 240
REVIEW_SAMPLE = 30
REVIEW_SEED = 20261128
PAGE_CAP = 30
# One article that names more names than this is a wrap-up, not a relationship.
MAX_TICKERS_ON_ARTICLE = 6
CUE_ORDER = (
    RelationshipType.SUPPLIES,
    RelationshipType.CUSTOMER_OF,
    RelationshipType.PARTNERED_WITH,
    RelationshipType.INVESTED_IN,
    RelationshipType.ACQUIRED,
    RelationshipType.OWNS,
    RelationshipType.COMPETES_WITH,
    RelationshipType.DEVELOPS,
    RelationshipType.USES,
    RelationshipType.DEPENDS_ON,
)
_REVIEW_COLUMNS = (
    "from_ticker",
    "to_ticker",
    "relationship_type",
    "cue",
    "excerpt",
    "article_url",
    "label",
)


@dataclass(frozen=True)
class NewsHit:
    article_id: str
    url: str
    title: str
    summary: str
    published_at: datetime
    publisher: str
    tickers: tuple[str, ...]


@dataclass
class NewsApplyResult:
    articles: int
    edges: int
    skipped_comention: int
    skipped_wide: int


def window_ending(end: datetime, *, days: int = 183) -> tuple[datetime, datetime]:
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    return end - timedelta(days=days), end


def short_excerpt(text: str, cue: str, limit: int = EXCERPT_LIMIT) -> str:
    collapsed = " ".join((text or "").split())
    if len(collapsed) <= limit:
        return collapsed
    index = collapsed.casefold().find(cue.casefold())
    if index < 0:
        return collapsed[:limit]
    start = max(0, index - 40)
    return collapsed[start : start + limit]


def _cue_words(relationship_type: RelationshipType) -> tuple[str, ...]:
    raw = _CUES.get(relationship_type.value, ())
    # A one-word cue written without a trailing comma is a string. Iterating
    # that string would match single letters.
    if isinstance(raw, str):
        return (raw,)
    return tuple(raw)


def matching_type(excerpt: str) -> tuple[RelationshipType, str] | None:
    lowered = excerpt.casefold()
    for relationship_type in CUE_ORDER:
        cues = _cue_words(relationship_type)
        if not cues or not evidence_explicitly_states(excerpt, relationship_type, "cue"):
            continue
        found = next((cue for cue in cues if cue in lowered), None)
        if found:
            return relationship_type, found
    return None


def load_cache(path: Path) -> dict:
    if not path.is_file():
        return {"articles": {}, "tickers": {}}
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError(f"news edge cache is not an object: {path}")
    loaded.setdefault("articles", {})
    loaded.setdefault("tickers", {})
    return loaded


def save_cache(path: Path, cache: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(cache, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def article_from_record(record) -> NewsHit:
    published = record.published_at
    if published.tzinfo is None:
        published = published.replace(tzinfo=timezone.utc)
    return NewsHit(
        article_id=str(record.external_id),
        url=str(record.url),
        title=str(record.title or ""),
        summary=str(record.summary or ""),
        published_at=published,
        publisher=str(record.publisher or ""),
        tickers=tuple(record.tickers or ()),
    )


def fetch_ticker_page(
    client,
    ticker: str,
    start: datetime,
    end: datetime,
    next_url: str | None,
    *,
    ingested_at: datetime,
):
    """One Massive news page. Returns (hits, next_url)."""
    adapter = MassiveNewsAdapter(client)
    params = {
        "published_utc.gte": start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "published_utc.lte": end.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "order": "asc",
        "sort": "published_utc",
        "limit": 1000,
        "ticker": ticker,
    }
    target = next_url or NEWS_PATH
    body, _headers = client.get_json(target, None if next_url else params, operation="news")
    results = body.get("results") if isinstance(body, dict) else None
    hits: list[NewsHit] = []
    if isinstance(results, list):
        for article in results:
            if not isinstance(article, dict):
                continue
            item = SourceItem(
                original=article,
                ref=str(article.get("id") or article.get("article_url") or "?")[:120],
            )
            try:
                record = adapter.normalize(item, ingested_at=ingested_at)
            except Exception:
                continue
            hits.append(article_from_record(record))
    nxt = body.get("next_url") if isinstance(body, dict) else None
    if not isinstance(nxt, str) or not nxt:
        nxt = None
    return hits, nxt


def apply_article(
    db: Session,
    article: NewsHit,
    entity_ids: dict[str, object],
    *,
    when: datetime,
) -> str:
    """Write at most one edge per universe pair. Returns a short status."""
    names = [ticker for ticker in article.tickers if ticker in entity_ids]
    unique = list(dict.fromkeys(names))
    if len(unique) > MAX_TICKERS_ON_ARTICLE:
        return "wide"
    text = f"{article.title}. {article.summary}".strip()
    matched = matching_type(text)
    if matched is None or len(unique) < 2:
        return "comention" if len(unique) >= 2 else "single"
    relationship_type, cue = matched
    excerpt = short_excerpt(text, cue)
    if not excerpt or not article.url:
        return "skip"
    source, _created = upsert_source(
        db,
        SourceIn(
            source_type=SourceType.NEWS,
            url=article.url[:2048],
            retrieved_at=when,
            content_text=excerpt,
            publisher=(article.publisher or None),
            title=(article.title or None)[:512] if article.title else None,
            published_at=article.published_at,
        ),
    )
    evidence, _created = add_evidence(
        db,
        source.id,
        EvidenceIn(
            excerpt=excerpt,
            extraction_method="cue",
            extracted_at=when,
            evidence_type=EvidenceType.DOCUMENT_EXCERPT,
            locator={"cue": cue, "article_id": article.article_id},
        ),
    )
    wrote = 0
    for index, left in enumerate(unique):
        for right in unique[index + 1 :]:
            if entity_ids[left] == entity_ids[right]:
                continue
            _write_pair(
                db,
                left_id=entity_ids[left],
                right_id=entity_ids[right],
                relationship_type=relationship_type,
                source_id=source.id,
                evidence_id=evidence.id,
                published_at=article.published_at,
                when=when,
            )
            wrote += 1
    return f"edges {wrote}"


def _write_pair(
    db: Session,
    *,
    left_id,
    right_id,
    relationship_type: RelationshipType,
    source_id,
    evidence_id,
    published_at: datetime,
    when: datetime,
) -> None:
    existing = db.scalars(
        select(Relationship).where(
            Relationship.subject_entity_id == left_id,
            Relationship.relationship_type == relationship_type.value,
            Relationship.object_entity_id == right_id,
        )
    ).first()
    # The GICS baseline stays at 2018-09-28. News evidence may attach, and
    # the confidence of that baseline is not raised by a cue.
    if (
        existing is not None
        and relationship_type == RelationshipType.COMPETES_WITH
        and existing.valid_from == GICS_VALID_FROM
    ):
        from app.domain.schemas import RelationshipEvidenceIn
        from app.domain.enums import EvidenceStance
        from app.repositories.relationships import link_evidence

        link_evidence(
            db,
            existing.id,
            RelationshipEvidenceIn(evidence_id=evidence_id, stance=EvidenceStance.SUPPORTS),
        )
        return
    edge, _created = persist_relationship(
        db,
        RelationshipCandidate(
            from_entity=EntityRef(entity_id=left_id),
            relationship_type=relationship_type,
            to_entity=EntityRef(entity_id=right_id),
            source_id=source_id,
            evidence_id=evidence_id,
            confidence=NEWS_CONFIDENCE,
            valid_from=published_at,
            provenance_kind=ProvenanceKind.OBSERVED,
            observed_at=when,
        ),
    )
    owned = edge.confidence is not None and abs(edge.confidence - NEWS_CONFIDENCE) < 1e-6
    if owned and (edge.valid_from is None or published_at < edge.valid_from):
        edge.valid_from = published_at
        db.flush()


def review_rows(db: Session) -> list[dict[str, str]]:
    """News-derived edges. Excerpt is the stored short text."""
    from app.domain.models import RelationshipEvidence as Link

    rows: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    linked = db.execute(
        select(Relationship, EvidenceRecord, Source)
        .join(Link, Link.relationship_id == Relationship.id)
        .join(EvidenceRecord, EvidenceRecord.id == Link.evidence_id)
        .join(Source, Source.id == EvidenceRecord.source_id)
        .where(EvidenceRecord.extraction_method == "cue")
    ).all()
    for edge, evidence, source in linked:
        left = _ticker_of(db, edge.subject_entity_id)
        right = _ticker_of(db, edge.object_entity_id)
        if not left or not right:
            continue
        key = (left, right, edge.relationship_type)
        if key in seen:
            continue
        seen.add(key)
        cue = ""
        if isinstance(evidence.locator, dict):
            cue = str(evidence.locator.get("cue") or "")
        rows.append(
            {
                "from_ticker": left,
                "to_ticker": right,
                "relationship_type": edge.relationship_type,
                "cue": cue,
                "excerpt": evidence.excerpt,
                "article_url": source.url,
                "label": "",
            }
        )
    rows.sort(key=lambda row: (row["from_ticker"], row["to_ticker"], row["relationship_type"]))
    return rows


def _ticker_of(db: Session, entity_id) -> str:
    company = db.scalars(select(Company).where(Company.entity_id == entity_id)).first()
    if company is None:
        return ""
    return company.ticker or ""


def write_review_sample(path: Path, rows: list[dict[str, str]]) -> int:
    """Write up to 30 rows. An existing file is left alone so labels survive."""
    if path.is_file():
        return 0
    if not rows:
        return 0
    picker = random.Random(REVIEW_SEED)
    chosen = rows if len(rows) <= REVIEW_SAMPLE else picker.sample(rows, REVIEW_SAMPLE)
    chosen = sorted(chosen, key=lambda row: (row["from_ticker"], row["to_ticker"], row["relationship_type"]))
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(_REVIEW_COLUMNS), lineterminator="\n")
        writer.writeheader()
        for row in chosen:
            writer.writerow({column: row.get(column, "") for column in _REVIEW_COLUMNS})
    temporary.replace(path)
    return len(chosen)


def read_review_labels(path: Path) -> tuple[int, int, int] | None:
    """correct, incorrect, unlabeled. None when the file is absent."""
    if not path.is_file():
        return None
    correct = incorrect = unlabeled = 0
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for raw in csv.DictReader(handle):
            label = (raw.get("label") or "").strip().casefold()
            if label == "correct":
                correct += 1
            elif label == "incorrect":
                incorrect += 1
            else:
                unlabeled += 1
    return correct, incorrect, unlabeled


def run_backfill(
    db: Session,
    client,
    tickers: list[str],
    entity_ids: dict[str, object],
    cache_path: Path,
    start: datetime,
    end: datetime,
    *,
    when: datetime,
    review_path: Path | None = None,
) -> dict:
    """Fetch and apply. Saves the cache after every page. Safe to re-run."""
    cache = load_cache(cache_path)
    cache["window"] = {"start": start.isoformat(), "end": end.isoformat()}
    articles = edges = 0
    for ticker in tickers:
        state = cache["tickers"].get(ticker) or {"done": False, "next_url": None, "pages": 0}
        if state.get("done"):
            print(f"cached {ticker} skip", flush=True)
            continue
        pages = int(state.get("pages") or 0)
        nxt = state.get("next_url")
        while pages < PAGE_CAP:
            hits, nxt = fetch_ticker_page(client, ticker, start, end, nxt, ingested_at=when)
            pages += 1
            page_edges = 0
            for hit in hits:
                if hit.article_id in cache["articles"]:
                    continue
                status = apply_article(db, hit, entity_ids, when=when)
                cache["articles"][hit.article_id] = {"ticker": ticker, "status": status}
                articles += 1
                if status.startswith("edges"):
                    page_edges += int(status.split()[-1])
                    edges += int(status.split()[-1])
            db.commit()
            state = {"done": nxt is None, "next_url": nxt, "pages": pages}
            cache["tickers"][ticker] = state
            save_cache(cache_path, cache)
            print(
                f"news {ticker} page {pages} articles {len(hits)} new_edges {page_edges}",
                flush=True,
            )
            if nxt is None:
                break
        else:
            state["done"] = True
            state["truncated"] = True
            cache["tickers"][ticker] = state
            save_cache(cache_path, cache)
            print(f"news {ticker} truncated at {PAGE_CAP} pages", flush=True)
    sample = 0
    if review_path is not None and all(cache["tickers"].get(t, {}).get("done") for t in tickers):
        sample = write_review_sample(review_path, review_rows(db))
        if sample:
            print(f"review: {sample} edges -> {review_path}", flush=True)
        elif review_path.is_file():
            print(f"review: left in place {review_path}", flush=True)
    return {"articles": articles, "edges": edges, "review": sample}


def dry_run_lines(tickers: int, start: datetime, end: datetime) -> str:
    return "\n".join(
        [
            "dry-run: yes",
            f"tickers: {tickers}",
            f"window: {start.isoformat()} .. {end.isoformat()}",
            "requests: 0",
            "llm calls: 0",
            "The cue extractor does not call a model.",
        ]
    )
