"""News-derived relationship edges from Massive articles.

The cue list for a new article is the directed patterns in news_extract.
Co-mention is not an edge. There is no LLM call. valid_from is the earliest
supporting article's published_at. A GICS COMPETES_WITH edge is left at
2018-09-28 when an article also says the companies compete.

A news edge is supported only with two independent articles, or with one
article already at NEWS_PROMOTE_CONFIDENCE. One cue article stays a candidate.
The normal backfill still skips a finished ticker. --reextract reads stored
excerpts and does not call Massive.

The cache is gitignored. A newly fetched article stores title, summary,
published_at, and tickers so a later rule change does not need another fetch.
The review file stores a short excerpt, not the article body.
"""

from __future__ import annotations

import csv
import json
import random
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.domain.enums import (
    CandidateStatus,
    EvidenceStance,
    EvidenceType,
    ProvenanceKind,
    RelationshipStatus,
    RelationshipType,
    SourceType,
)
from app.domain.models import (
    Company,
    EvidenceRecord,
    Relationship,
    RelationshipCandidateRecord,
    RelationshipEvidence,
    Source,
)
from app.domain.schemas import EvidenceIn, RelationshipEvidenceIn, RelationshipIn, SourceIn
from app.graph.candidates import (
    CandidateProposal,
    RelationshipCandidateService,
    _CUES,
    evidence_explicitly_states,
)
from app.graph.errors import EvidenceInsufficient
from app.graph.resolve import EntityRef
from app.league.graph_seed import GICS_VALID_FROM
from app.league.news_extract import (
    NEWS_CUE_CONFIDENCE,
    NEWS_DEGREE_CAP,
    NEWS_PROMOTE_ARTICLES,
    NEWS_PROMOTE_CONFIDENCE,
    CompanyMention,
    DirectedCue,
    SupportGroup,
    assign_supported,
    extract_directed,
)
from app.pipeline.sources.base import SourceItem
from app.pipeline.sources.massive import NEWS_PATH, MassiveNewsAdapter
from app.repositories.relationships import link_evidence, upsert_relationship
from app.repositories.sources import add_evidence, upsert_source

EXCERPT_LIMIT = 240
REVIEW_SAMPLE = 30
REVIEW_PER_TYPE = 30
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
_PRECISION_COLUMNS = (
    "from_ticker",
    "to_ticker",
    "relationship_type",
    "cue",
    "excerpt",
    "article_url",
    "status",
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


def _mention_for(company: Company) -> CompanyMention:
    tickers: list[str] = []
    if company.ticker:
        tickers.append(company.ticker)
    for ticker in company.tickers or []:
        if ticker and ticker not in tickers:
            tickers.append(ticker)
    return CompanyMention(tickers=tuple(tickers), legal_name=company.legal_name or "")


def _companies_by_ticker(db: Session, entity_ids: dict[str, object]) -> dict[str, Company]:
    rows = db.scalars(select(Company).where(Company.entity_id.in_(list(entity_ids.values())))).all()
    by_id = {row.entity_id: row for row in rows}
    return {ticker: by_id[entity_id] for ticker, entity_id in entity_ids.items() if entity_id in by_id}


def apply_article(
    db: Session,
    article: NewsHit,
    entity_ids: dict[str, object],
    *,
    when: datetime,
) -> str:
    """Record directed cues. One article stays a candidate. Returns a short status."""
    names = [ticker for ticker in article.tickers if ticker in entity_ids]
    unique = list(dict.fromkeys(names))
    if len(unique) > MAX_TICKERS_ON_ARTICLE:
        return "wide"
    if len(unique) < 2:
        return "single"
    text = f"{article.title}. {article.summary}".strip()
    companies = _companies_by_ticker(db, entity_ids)
    matches: list[tuple[object, object, DirectedCue]] = []
    for index, left in enumerate(unique):
        for right in unique[index + 1 :]:
            if entity_ids[left] == entity_ids[right]:
                continue
            if left not in companies or right not in companies:
                continue
            found = extract_directed(
                text,
                _mention_for(companies[left]),
                _mention_for(companies[right]),
                publisher=article.publisher,
            )
            if found is None:
                continue
            subject, obj = (entity_ids[left], entity_ids[right]) if found.subject_is_left else (
                entity_ids[right],
                entity_ids[left],
            )
            matches.append((subject, obj, found))
    if not matches:
        return "comention"
    excerpt = short_excerpt(text, matches[0][2].cue)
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
            locator={"cue": matches[0][2].cue, "article_id": article.article_id, "strict": True},
        ),
    )
    for subject, obj, found in matches:
        _record_pair(
            db,
            subject_id=subject,
            object_id=obj,
            relationship_type=found.relationship_type,
            source_id=source.id,
            evidence_id=evidence.id,
            published_at=article.published_at,
            when=when,
        )
    return f"edges {len(matches)}"


def _is_gics(edge: Relationship | None) -> bool:
    return (
        edge is not None
        and edge.relationship_type == RelationshipType.COMPETES_WITH.value
        and edge.valid_from == GICS_VALID_FROM
    )


def _news_degree(db: Session) -> dict[object, int]:
    """Undirected neighbor counts for supported news edges. GICS is not included."""
    neighbors: dict[object, set[object]] = defaultdict(set)
    edges = db.scalars(
        select(Relationship).where(Relationship.status == RelationshipStatus.SUPPORTED.value)
    ).all()
    for edge in edges:
        if _is_gics(edge):
            continue
        if edge.confidence is None or edge.confidence < NEWS_PROMOTE_CONFIDENCE:
            continue
        neighbors[edge.subject_entity_id].add(edge.object_entity_id)
        neighbors[edge.object_entity_id].add(edge.subject_entity_id)
    return {entity_id: len(others) for entity_id, others in neighbors.items()}


def _support_sources(db: Session, subject_id, relationship_type: str, object_id) -> set:
    rows = db.execute(
        select(RelationshipCandidateRecord.source_id, Source.published_at)
        .join(Source, Source.id == RelationshipCandidateRecord.source_id)
        .where(
            RelationshipCandidateRecord.from_entity_id == subject_id,
            RelationshipCandidateRecord.relationship_type == relationship_type,
            RelationshipCandidateRecord.to_entity_id == object_id,
        )
    ).all()
    return {source_id for source_id, _published in rows}


def _record_pair(
    db: Session,
    *,
    subject_id,
    object_id,
    relationship_type: RelationshipType,
    source_id,
    evidence_id,
    published_at: datetime,
    when: datetime,
) -> None:
    existing = db.scalars(
        select(Relationship).where(
            Relationship.subject_entity_id == subject_id,
            Relationship.relationship_type == relationship_type.value,
            Relationship.object_entity_id == object_id,
        )
    ).first()
    # The GICS baseline stays at 2018-09-28. News evidence may attach, and
    # the confidence of that baseline is not raised by a cue.
    if _is_gics(existing):
        link_evidence(
            db,
            existing.id,
            RelationshipEvidenceIn(evidence_id=evidence_id, stance=EvidenceStance.SUPPORTS),
        )
        return
    _propose_candidate(
        db,
        subject_id=subject_id,
        object_id=object_id,
        relationship_type=relationship_type,
        source_id=source_id,
        evidence_id=evidence_id,
        when=when,
    )
    sources = _support_sources(db, subject_id, relationship_type.value, object_id)
    degree = _news_degree(db)
    if len(sources) < NEWS_PROMOTE_ARTICLES:
        return
    if degree.get(subject_id, 0) >= NEWS_DEGREE_CAP or degree.get(object_id, 0) >= NEWS_DEGREE_CAP:
        return
    stamps = db.execute(
        select(Source.published_at)
        .join(RelationshipCandidateRecord, RelationshipCandidateRecord.source_id == Source.id)
        .where(
            RelationshipCandidateRecord.from_entity_id == subject_id,
            RelationshipCandidateRecord.relationship_type == relationship_type.value,
            RelationshipCandidateRecord.to_entity_id == object_id,
        )
    ).all()
    known = [stamp for (stamp,) in stamps if stamp is not None]
    earliest = min(known) if known else published_at
    evidence_ids = db.scalars(
        select(RelationshipCandidateRecord.evidence_id).where(
            RelationshipCandidateRecord.from_entity_id == subject_id,
            RelationshipCandidateRecord.relationship_type == relationship_type.value,
            RelationshipCandidateRecord.to_entity_id == object_id,
        )
    ).all()
    _promote_edge(
        db,
        subject_id=subject_id,
        object_id=object_id,
        relationship_type=relationship_type,
        published_at=earliest,
        evidence_ids=list(evidence_ids),
        when=when,
    )


def _propose_candidate(
    db: Session,
    *,
    subject_id,
    object_id,
    relationship_type: RelationshipType,
    source_id,
    evidence_id,
    when: datetime,
) -> RelationshipCandidateRecord | None:
    service = RelationshipCandidateService()
    try:
        row, _created = service.propose(
            db,
            CandidateProposal(
                from_entity=EntityRef(entity_id=subject_id),
                relationship_type=relationship_type,
                to_entity=EntityRef(entity_id=object_id),
                source_id=source_id,
                evidence_id=evidence_id,
                confidence=NEWS_CUE_CONFIDENCE,
                provenance_kind=ProvenanceKind.OBSERVED,
            ),
        )
    except EvidenceInsufficient:
        return None
    return row


def _promote_edge(
    db: Session,
    *,
    subject_id,
    object_id,
    relationship_type: RelationshipType,
    published_at: datetime,
    evidence_ids: list,
    when: datetime,
) -> Relationship:
    """Reopen a retracted news edge only because the promotion rule passed."""
    existing = db.scalars(
        select(Relationship).where(
            Relationship.subject_entity_id == subject_id,
            Relationship.relationship_type == relationship_type.value,
            Relationship.object_entity_id == object_id,
        )
    ).first()
    if _is_gics(existing):
        return existing
    edge, _created = upsert_relationship(
        db,
        RelationshipIn(
            subject_entity_id=subject_id,
            relationship_type=relationship_type,
            object_entity_id=object_id,
            observed_at=when,
            confidence=NEWS_PROMOTE_CONFIDENCE,
            valid_from=published_at,
        ),
    )
    if edge.status == RelationshipStatus.RETRACTED.value:
        edge.status = RelationshipStatus.ASSERTED.value
        db.flush()
    for evidence_id in evidence_ids:
        link_evidence(
            db,
            edge.id,
            RelationshipEvidenceIn(evidence_id=evidence_id, stance=EvidenceStance.SUPPORTS),
        )
    edge.status = RelationshipStatus.SUPPORTED.value
    edge.confidence = NEWS_PROMOTE_CONFIDENCE
    if edge.valid_from is None or published_at < edge.valid_from:
        edge.valid_from = published_at
    edge.provenance_kind = ProvenanceKind.OBSERVED.value
    db.flush()
    rows = db.scalars(
        select(RelationshipCandidateRecord).where(
            RelationshipCandidateRecord.from_entity_id == subject_id,
            RelationshipCandidateRecord.relationship_type == relationship_type.value,
            RelationshipCandidateRecord.to_entity_id == object_id,
        )
    ).all()
    for row in rows:
        if row.status == CandidateStatus.REJECTED.value:
            continue
        row.status = CandidateStatus.ACCEPTED.value
        row.accepted_relationship_id = edge.id
        row.reviewed_at = when
    db.flush()
    return edge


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


def write_precision_sample(path: Path, rows: list[dict[str, str]]) -> int:
    """Up to 30 kept edges per type. A file that already has labels is left alone."""
    if path.is_file():
        labels = read_review_labels(path)
        if labels is not None and (labels[0] or labels[1]):
            return 0
    if not rows:
        return 0
    by_type: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        by_type[row["relationship_type"]].append(row)
    picker = random.Random(REVIEW_SEED)
    chosen: list[dict[str, str]] = []
    for relationship_type in sorted(by_type):
        group = by_type[relationship_type]
        if len(group) > REVIEW_PER_TYPE:
            group = picker.sample(group, REVIEW_PER_TYPE)
        chosen.extend(group)
    chosen.sort(key=lambda row: (row["relationship_type"], row["from_ticker"], row["to_ticker"]))
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(_PRECISION_COLUMNS), lineterminator="\n")
        writer.writeheader()
        for row in chosen:
            writer.writerow({column: row.get(column, "") for column in _PRECISION_COLUMNS})
    temporary.replace(path)
    return len(chosen)


def relationship_status_counts(db: Session) -> list[tuple[str, str, int]]:
    rows = db.execute(
        select(Relationship.relationship_type, Relationship.status, func.count())
        .group_by(Relationship.relationship_type, Relationship.status)
        .order_by(Relationship.relationship_type, Relationship.status)
    ).all()
    return [(str(kind), str(status), int(count)) for kind, status, count in rows]


def _has_strict_evidence(db: Session, relationship_id) -> bool:
    locators = db.scalars(
        select(EvidenceRecord.locator)
        .join(RelationshipEvidence, RelationshipEvidence.evidence_id == EvidenceRecord.id)
        .where(RelationshipEvidence.relationship_id == relationship_id)
    ).all()
    return any(isinstance(locator, dict) and locator.get("strict") is True for locator in locators)


def quarantine_news_backfill(db: Session, *, since: datetime) -> dict[str, int]:
    """Retract cue edges created at or after `since`.

    `retracted` is the status that stays non-supported while the old evidence
    is still attached. `asserted` would be recomputed to `supported`.
    GICS baseline edges and edges already marked strict are left alone.
    """
    rows = db.scalars(
        select(Relationship)
        .join(RelationshipEvidence, RelationshipEvidence.relationship_id == Relationship.id)
        .join(EvidenceRecord, EvidenceRecord.id == RelationshipEvidence.evidence_id)
        .where(
            EvidenceRecord.extraction_method == "cue",
            Relationship.created_at >= since,
            Relationship.status == RelationshipStatus.SUPPORTED.value,
        )
    ).all()
    retracted: dict[str, int] = defaultdict(int)
    seen: set = set()
    for edge in rows:
        if edge.id in seen or _is_gics(edge) or _has_strict_evidence(db, edge.id):
            seen.add(edge.id)
            continue
        seen.add(edge.id)
        edge.status = RelationshipStatus.RETRACTED.value
        retracted[edge.relationship_type] += 1
    db.flush()
    return dict(retracted)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def reextract_stored(db: Session, *, since: datetime, when: datetime) -> dict:
    """Apply the strict cues to stored excerpts. Does not fetch.

    An old edge is kept when an excerpt still states that same direction.
    Two independent articles, under the degree cap, become supported.
    Every other kept statement stays a pending candidate.
    """
    edges = db.scalars(
        select(Relationship)
        .join(RelationshipEvidence, RelationshipEvidence.relationship_id == Relationship.id)
        .join(EvidenceRecord, EvidenceRecord.id == RelationshipEvidence.evidence_id)
        .where(
            EvidenceRecord.extraction_method == "cue",
            Relationship.created_at >= since,
            Relationship.status == RelationshipStatus.RETRACTED.value,
        )
    ).all()
    by_id: dict = {}
    for edge in edges:
        if _is_gics(edge):
            continue
        by_id[edge.id] = edge
    if not by_id:
        return {
            "considered": 0,
            "matched": 0,
            "dropped": 0,
            "supported": 0,
            "candidates": 0,
            "supported_by_type": {},
            "candidate_by_type": {},
            "review_rows": [],
        }
    entity_ids = {edge.subject_entity_id for edge in by_id.values()} | {
        edge.object_entity_id for edge in by_id.values()
    }
    companies = {
        row.entity_id: row
        for row in db.scalars(select(Company).where(Company.entity_id.in_(entity_ids))).all()
    }
    linked = db.execute(
        select(RelationshipEvidence.relationship_id, EvidenceRecord, Source)
        .join(EvidenceRecord, EvidenceRecord.id == RelationshipEvidence.evidence_id)
        .join(Source, Source.id == EvidenceRecord.source_id)
        .where(
            RelationshipEvidence.relationship_id.in_(list(by_id)),
            EvidenceRecord.extraction_method == "cue",
        )
    ).all()
    groups: dict[tuple, dict] = {}
    matched: set = set()
    for relationship_id, evidence, source in linked:
        edge = by_id.get(relationship_id)
        if edge is None:
            continue
        left = companies.get(edge.subject_entity_id)
        right = companies.get(edge.object_entity_id)
        if left is None or right is None:
            continue
        found = extract_directed(
            evidence.excerpt,
            _mention_for(left),
            _mention_for(right),
            publisher=source.publisher or "",
        )
        if found is None:
            continue
        if not evidence_explicitly_states(evidence.excerpt, found.relationship_type, "cue"):
            continue
        if found.subject_is_left:
            subject_id, object_id = edge.subject_entity_id, edge.object_entity_id
        else:
            subject_id, object_id = edge.object_entity_id, edge.subject_entity_id
        if found.subject_is_left and found.relationship_type.value == edge.relationship_type:
            matched.add(edge.id)
        evidence.locator = {**(evidence.locator or {}), "strict": True, "cue": found.cue}
        key = (subject_id, found.relationship_type.value, object_id)
        bucket = groups.setdefault(key, {})
        bucket[source.id] = {
            "evidence_id": evidence.id,
            "published_at": _aware(source.published_at),
            "excerpt": evidence.excerpt,
            "url": source.url,
            "cue": found.cue,
        }
    db.flush()
    matched_evidence = {
        item["evidence_id"] for sources in groups.values() for item in sources.values()
    }
    scanned_evidence = {evidence.id for _relationship_id, evidence, _source in linked}
    stale_ids = scanned_evidence - matched_evidence
    if stale_ids:
        service = RelationshipCandidateService()
        stale = db.scalars(
            select(RelationshipCandidateRecord).where(
                RelationshipCandidateRecord.status == CandidateStatus.PENDING.value,
                RelationshipCandidateRecord.evidence_id.in_(stale_ids),
            )
        ).all()
        for row in stale:
            service.reject(db, row.id)
    support_groups: list[SupportGroup] = []
    for (subject_id, relationship_type, object_id), sources in groups.items():
        stamps = [item["published_at"] for item in sources.values() if item["published_at"] is not None]
        support_groups.append(
            SupportGroup(
                subject=str(subject_id),
                object=str(object_id),
                relationship_type=relationship_type,
                articles=len(sources),
                valid_from=min(stamps) if stamps else when,
                confidence=NEWS_CUE_CONFIDENCE,
            )
        )
    existing = {str(entity_id): count for entity_id, count in _news_degree(db).items()}
    kept, held = assign_supported(support_groups, existing_degree=defaultdict(int, existing))
    kept_keys = {(group.subject, group.relationship_type, group.object) for group in kept}
    for (subject_id, relationship_type, object_id), sources in groups.items():
        relationship = RelationshipType(relationship_type)
        for item in sources.values():
            _propose_candidate(
                db,
                subject_id=subject_id,
                object_id=object_id,
                relationship_type=relationship,
                source_id=_source_id_for(db, item["evidence_id"]),
                evidence_id=item["evidence_id"],
                when=when,
            )
        key = (str(subject_id), relationship_type, str(object_id))
        if key not in kept_keys:
            continue
        existing = db.scalars(
            select(Relationship).where(
                Relationship.subject_entity_id == subject_id,
                Relationship.relationship_type == relationship_type,
                Relationship.object_entity_id == object_id,
            )
        ).first()
        if _is_gics(existing):
            kept_keys.discard(key)
            continue
        stamps = [item["published_at"] for item in sources.values() if item["published_at"] is not None]
        _promote_edge(
            db,
            subject_id=subject_id,
            object_id=object_id,
            relationship_type=relationship,
            published_at=min(stamps) if stamps else when,
            evidence_ids=[item["evidence_id"] for item in sources.values()],
            when=when,
        )
    review: list[dict[str, str]] = []
    for (subject_id, relationship_type, object_id), sources in groups.items():
        item = next(iter(sources.values()))
        left = _ticker_of(db, subject_id)
        right = _ticker_of(db, object_id)
        if not left or not right:
            continue
        status = (
            "supported"
            if (str(subject_id), relationship_type, str(object_id)) in kept_keys
            else "pending"
        )
        review.append(
            {
                "from_ticker": left,
                "to_ticker": right,
                "relationship_type": relationship_type,
                "cue": item["cue"],
                "excerpt": item["excerpt"],
                "article_url": item["url"],
                "status": status,
                "label": "",
            }
        )
    supported_by: dict[str, int] = defaultdict(int)
    candidate_by: dict[str, int] = defaultdict(int)
    for group in kept:
        key = (group.subject, group.relationship_type, group.object)
        if key in kept_keys:
            supported_by[group.relationship_type] += 1
        else:
            candidate_by[group.relationship_type] += 1
    for group in held:
        candidate_by[group.relationship_type] += 1
    return {
        "considered": len(by_id),
        "matched": len(matched),
        "dropped": len(by_id) - len(matched),
        "supported": sum(supported_by.values()),
        "candidates": sum(candidate_by.values()),
        "supported_by_type": dict(supported_by),
        "candidate_by_type": dict(candidate_by),
        "review_rows": review,
    }


def _source_id_for(db: Session, evidence_id):
    evidence = db.get(EvidenceRecord, evidence_id)
    if evidence is None:
        raise ValueError("evidence disappeared during re-extract")
    return evidence.source_id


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
                cache["articles"][hit.article_id] = {
                    "ticker": ticker,
                    "status": status,
                    "title": hit.title,
                    "summary": hit.summary,
                    "published_at": hit.published_at.isoformat(),
                    "tickers": list(hit.tickers),
                }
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
