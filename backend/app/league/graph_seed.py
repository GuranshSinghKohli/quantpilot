"""Map universe tickers onto Company entities and seed baseline graph edges.

Postgres is written only through the domain repositories and persist_relationship.
Company nodes are projected with the existing projector functions. Theme and
IN_THEME live in Neo4j only. They are not rows in public.relationships.

A second run does not create another entity, alias, source, or relationship.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import String, cast, select
from sqlalchemy.engine.url import make_url
from sqlalchemy.orm import Session, selectinload

from app.domain.enums import AliasType, EntityType, EvidenceType, ProvenanceKind, RelationshipType, SourceType
from app.domain.models import Company, Entity, EntityAlias, EvidenceRecord, GraphProjection, Relationship, RelationshipEvidence, Source
from app.domain.schemas import CompanyIn, EvidenceIn, SourceIn
from app.graph.aliases import sync_company_aliases
from app.graph.errors import GraphUnavailable
from app.graph.normalize import normalize_cik, normalize_ticker
from app.graph.projector import upsert_entity_node, upsert_relationship_edge
from app.graph.resolve import EntityRef
from app.graph.schema import ensure_schema
from app.graph.service import RelationshipCandidate, persist_relationship
from app.graph.store import run_cypher
from app.league.local_url import LeagueDatabaseRefused, assert_localhost_database_url
from app.league.universe import Listing
from app.league.universe_meta import MetaRow
from app.repositories.entities import get_or_create_company
from app.repositories.sources import add_evidence, upsert_source

GICS_VALID_FROM = datetime(2018, 9, 28, tzinfo=timezone.utc)
GICS_CONFIDENCE = 0.4
GICS_SOURCE_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
GICS_PROVENANCE = "gics-sub-industry-baseline"
# A group of this size or smaller is a complete directed graph (degree <= 11).
# A larger group is a ring: each company points at the next RING_SPAN tickers
# in alphabetical order, and the reverse edge is stored too, so degree <= 12.
COMPLETE_MAX = 12
RING_SPAN = 6
TRADE_TYPES = (
    RelationshipType.SUPPLIES.value,
    RelationshipType.CUSTOMER_OF.value,
    RelationshipType.COMPETES_WITH.value,
    RelationshipType.PARTNERED_WITH.value,
    RelationshipType.INVESTED_IN.value,
)

THEME_IDS = (
    "ai_chips",
    "cloud_ai",
    "ev_and_batteries",
    "clean_energy",
    "cybersecurity",
    "fintech_payments",
    "biotech",
    "consumer_brands",
    "gaming_entertainment",
    "defense_aerospace",
    "energy_oil_gas",
    "semis_equipment",
    "ecommerce",
    "social_media",
    "banks",
    "healthcare_services",
    "industrials",
    "consumer_staples",
    "utilities",
    "real_estate",
    "materials",
    "financials",
    "consumer_discretionary",
    "communication_services",
    "technology",
    "broad_market",
)


def open_dev_session():
    """A session on the dev database. The URL's password is not returned."""
    from sqlalchemy.orm import sessionmaker

    from app.core.db import build_engine
    from app.core.settings import get_settings

    url = assert_dev_write_url(get_settings().DATABASE_URL)
    engine = build_engine(url)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    return factory(), engine, make_url(url).database or ""


def assert_dev_write_url(url: str) -> str:
    """Scripts that seed the graph write only to the dev database quantpilot."""
    checked = assert_localhost_database_url(url)
    name = make_url(checked).database
    if name != "quantpilot":
        raise LeagueDatabaseRefused(
            f"Graph seed scripts write only to the dev database quantpilot, not {name!r}."
        )
    return checked


def competitor_pairs(tickers: list[str]) -> list[tuple[str, str]]:
    """Directed COMPETES_WITH pairs. Both directions. No self-edge.

    Size 0 or 1 yields nothing. Size 2..COMPLETE_MAX is the complete graph.
    Larger groups use a ring of RING_SPAN so one sub-industry cannot become
    a hub of degree 30.
    """
    names = sorted(set(tickers))
    count = len(names)
    if count < 2:
        return []
    if count <= COMPLETE_MAX:
        return [(left, right) for left in names for right in names if left != right]
    pairs: list[tuple[str, str]] = []
    for index, left in enumerate(names):
        for step in range(1, RING_SPAN + 1):
            pairs.append((left, names[(index + step) % count]))
    return pairs


@dataclass
class CompanyPlan:
    created: list[str] = field(default_factory=list)
    reused: list[str] = field(default_factory=list)
    ambiguous: list[str] = field(default_factory=list)
    unmatched: list[str] = field(default_factory=list)
    entity_ids: dict[str, uuid.UUID] = field(default_factory=dict)


@dataclass(frozen=True)
class ThemeRule:
    theme_id: str
    gics_sub_industry: str
    ticker: str


def load_theme_rules(path: Path) -> tuple[ThemeRule, ...]:
    import csv

    if not path.is_file():
        raise FileNotFoundError(f"theme map not found: {path}")
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        found = tuple(reader.fieldnames or ())
        expected = ("theme_id", "gics_sub_industry", "ticker")
        if found != expected:
            actual = ", ".join(found) if found else "(none)"
            raise ValueError(f"theme columns must be {', '.join(expected)}; found {actual}")
        rules: list[ThemeRule] = []
        seen: set[tuple[str, str, str]] = set()
        sub_owner: dict[str, str] = {}
        for raw in reader:
            theme_id = (raw["theme_id"] or "").strip()
            sub = (raw["gics_sub_industry"] or "").strip()
            ticker = (raw["ticker"] or "").strip().upper()
            if theme_id not in THEME_IDS:
                raise ValueError(f"unknown theme id: {theme_id}")
            if bool(sub) == bool(ticker):
                raise ValueError(f"theme row for {theme_id} needs a sub-industry or a ticker, not both")
            identity = (theme_id, sub, ticker)
            if identity in seen:
                raise ValueError(f"duplicate theme row: {theme_id}")
            seen.add(identity)
            if sub:
                owner = sub_owner.get(sub)
                if owner is not None:
                    raise ValueError(f"duplicate sub-industry {sub}: {owner}")
                sub_owner[sub] = theme_id
            rules.append(ThemeRule(theme_id, sub, ticker))
    if not rules:
        raise ValueError(f"theme map is empty: {path}")
    return tuple(rules)


def _ids_for_ticker(db: Session, ticker: str) -> list[uuid.UUID]:
    symbol = normalize_ticker(ticker)
    found: list[uuid.UUID] = []
    found.extend(
        db.scalars(
            select(EntityAlias.entity_id).where(
                EntityAlias.alias_type == AliasType.TICKER.value,
                EntityAlias.normalized_alias == symbol,
            )
        ).all()
    )
    found.extend(db.scalars(select(Company.entity_id).where(Company.ticker == symbol)).all())
    needle = f'"{symbol}"'
    found.extend(
        db.scalars(
            select(Company.entity_id).where(cast(Company.tickers, String).contains(needle))
        ).all()
    )
    return list(dict.fromkeys(found))


def _by_cik(db: Session, cik: str) -> Company | None:
    try:
        normalized = normalize_cik(cik)
    except ValueError:
        return None
    return db.scalars(select(Company).where(Company.cik == normalized)).first()


def _by_name(db: Session, legal_name: str) -> list[Company]:
    return list(
        db.scalars(
            select(Company)
            .join(Entity, Entity.id == Company.entity_id)
            .where(
                Entity.entity_type == EntityType.COMPANY.value,
                Entity.canonical_name == legal_name,
            )
        ).all()
    )


def _company(db: Session, entity_id: uuid.UUID) -> Company | None:
    return db.scalars(select(Company).where(Company.entity_id == entity_id)).first()


def _attach(db: Session, company: Company, ticker: str, cik: str) -> None:
    symbol = normalize_ticker(ticker)
    symbols = list(company.tickers or [])
    if company.ticker and company.ticker not in symbols:
        symbols.insert(0, company.ticker)
    if symbol not in symbols:
        symbols.append(symbol)
    if symbols != list(company.tickers or []):
        company.tickers = symbols
    if not company.ticker:
        company.ticker = symbol
    if cik and not company.cik:
        try:
            company.cik = normalize_cik(cik)
        except ValueError:
            pass
    entity = company.entity or db.get(Entity, company.entity_id)
    if entity is None:
        return
    sync_company_aliases(
            db,
            entity,
            legal_name=company.legal_name,
            tickers=list(company.tickers or ([company.ticker] if company.ticker else [])),
            display_name=entity.canonical_name,
        )
    db.flush()


def plan_companies(db: Session, listings: list[Listing], metas: dict[str, MetaRow]) -> CompanyPlan:
    """Read the database and say what a write would do. Does not insert."""
    plan = CompanyPlan()
    for listing in listings:
        meta = metas.get(listing.ticker)
        cik = meta.cik if meta and meta.cik else ""
        if not listing.name.strip():
            plan.unmatched.append(listing.ticker)
            continue
        ids = set(_ids_for_ticker(db, listing.ticker))
        if cik:
            match = _by_cik(db, cik)
            if match is not None:
                ids.add(match.entity_id)
        if len(ids) > 1:
            plan.ambiguous.append(listing.ticker)
            continue
        if len(ids) == 1:
            plan.reused.append(listing.ticker)
            plan.entity_ids[listing.ticker] = next(iter(ids))
            continue
        named = _by_name(db, listing.name)
        if len(named) > 1:
            plan.ambiguous.append(listing.ticker)
            continue
        if len(named) == 1:
            company = named[0]
            if cik and company.cik and company.cik != _safe_cik(cik):
                plan.ambiguous.append(listing.ticker)
                continue
            plan.reused.append(listing.ticker)
            plan.entity_ids[listing.ticker] = company.entity_id
            continue
        plan.created.append(listing.ticker)
    return plan


def _safe_cik(cik: str) -> str:
    try:
        return normalize_cik(cik)
    except ValueError:
        return ""


def apply_companies(
    db: Session,
    listings: list[Listing],
    metas: dict[str, MetaRow],
    *,
    when: datetime,
) -> CompanyPlan:
    """Create missing companies and attach tickers. Idempotent."""
    del when  # the domain rows use the database clock; the argument keeps the call testable
    plan = plan_companies(db, listings, metas)
    for listing in listings:
        if listing.ticker in plan.ambiguous or listing.ticker in plan.unmatched:
            continue
        meta = metas.get(listing.ticker)
        cik = meta.cik if meta and meta.cik else ""
        if listing.ticker in plan.entity_ids:
            company = _company(db, plan.entity_ids[listing.ticker])
            if company is None:
                plan.unmatched.append(listing.ticker)
                plan.entity_ids.pop(listing.ticker, None)
                continue
            _attach(db, company, listing.ticker, cik)
            continue
        company, _created = get_or_create_company(
            db,
            CompanyIn(
                legal_name=listing.name,
                ticker=listing.ticker,
                cik=cik or None,
            ),
        )
        if _created and not cik:
            entity = company.entity or db.get(Entity, company.entity_id)
            if entity is not None and not entity.source_system:
                entity.source_system = "wikipedia"
                entity.source_key = f"ticker:{listing.ticker}"
        _attach(db, company, listing.ticker, cik)
        plan.entity_ids[listing.ticker] = company.entity_id
        if listing.ticker in plan.created and not _created:
            plan.created.remove(listing.ticker)
            plan.reused.append(listing.ticker)
    db.flush()
    return plan


def _gics_source(db: Session, when: datetime) -> Source:
    source, _created = upsert_source(
        db,
        SourceIn(
            source_type=SourceType.WEB,
            url=GICS_SOURCE_URL,
            retrieved_at=when,
            content_text=(
                "Wikipedia List of S&P 500 companies. "
                "GICS sub-industry co-membership is the COMPETES_WITH baseline. "
                f"provenance {GICS_PROVENANCE}. valid_from 2018-09-28."
            ),
            publisher="Wikipedia",
            title="List of S&P 500 companies",
            published_at=GICS_VALID_FROM,
        ),
    )
    return source


def _gics_evidence(db: Session, source: Source, sub_industry: str, when: datetime) -> EvidenceRecord:
    excerpt = (
        f"GICS Sub-Industry {sub_industry}. "
        "Companies in this sub-industry on the Wikipedia S&P 500 list "
        "are recorded as COMPETES_WITH. "
        f"provenance {GICS_PROVENANCE}. valid_from 2018-09-28. "
        "This is today's classification, not a point-in-time membership."
    )
    record, _created = add_evidence(
        db,
        source.id,
        EvidenceIn(
            excerpt=excerpt,
            extraction_method="structured",
            extracted_at=when,
            evidence_type=EvidenceType.STRUCTURED_FACT,
            locator={"gics_sub_industry": sub_industry, "provenance": GICS_PROVENANCE},
        ),
    )
    return record


def gics_edge_plan(
    metas: dict[str, MetaRow],
    entity_ids: dict[str, uuid.UUID],
) -> tuple[list[tuple[str, str, str]], int]:
    """Directed pairs (ticker, ticker, sub-industry) and the singleton count."""
    groups: dict[str, list[str]] = defaultdict(list)
    singletons = 0
    for ticker, meta in metas.items():
        if ticker not in entity_ids or not meta.gics_sub_industry:
            continue
        groups[meta.gics_sub_industry].append(ticker)
    pairs: list[tuple[str, str, str]] = []
    for sub, tickers in sorted(groups.items()):
        linked = competitor_pairs(tickers)
        if not linked:
            singletons += len(tickers)
            continue
        for left, right in linked:
            if entity_ids[left] == entity_ids[right]:
                continue
            pairs.append((left, right, sub))
    return pairs, singletons


def apply_gics_edges(
    db: Session,
    metas: dict[str, MetaRow],
    entity_ids: dict[str, uuid.UUID],
    *,
    when: datetime,
) -> tuple[int, int]:
    """Write COMPETES_WITH. Returns (directed edges considered, singletons)."""
    pairs, singletons = gics_edge_plan(metas, entity_ids)
    if not pairs:
        return 0, singletons
    source = _gics_source(db, when)
    evidence_for: dict[str, EvidenceRecord] = {}
    written = 0
    for left, right, sub in pairs:
        evidence = evidence_for.get(sub)
        if evidence is None:
            evidence = _gics_evidence(db, source, sub, when)
            evidence_for[sub] = evidence
        edge, _created = persist_relationship(
            db,
            RelationshipCandidate(
                from_entity=EntityRef(entity_id=entity_ids[left]),
                relationship_type=RelationshipType.COMPETES_WITH,
                to_entity=EntityRef(entity_id=entity_ids[right]),
                source_id=source.id,
                evidence_id=evidence.id,
                confidence=GICS_CONFIDENCE,
                valid_from=GICS_VALID_FROM,
                provenance_kind=ProvenanceKind.OBSERVED,
                observed_at=when,
            ),
        )
        if edge.confidence != GICS_CONFIDENCE or edge.provenance_kind != ProvenanceKind.OBSERVED.value:
            # A stronger edge already occupies this triple. Leave it.
            continue
        if edge.valid_from is None:
            edge.valid_from = GICS_VALID_FROM
        written += 1
    db.flush()
    return written, singletons


def theme_members(
    rules: tuple[ThemeRule, ...],
    metas: dict[str, MetaRow],
    listings: dict[str, Listing],
    entity_ids: dict[str, uuid.UUID],
) -> tuple[dict[str, list[str]], list[str]]:
    """theme_id -> tickers, and sub-industry names that matched nobody."""
    by_sub: dict[str, list[str]] = defaultdict(list)
    for ticker, meta in metas.items():
        if ticker in entity_ids and meta.gics_sub_industry:
            by_sub[meta.gics_sub_industry].append(ticker)
    members: dict[str, list[str]] = defaultdict(list)
    unmatched_subs: list[str] = []
    seen_sub: set[str] = set()
    for rule in rules:
        if rule.gics_sub_industry:
            if rule.gics_sub_industry not in seen_sub and rule.gics_sub_industry not in by_sub:
                unmatched_subs.append(rule.gics_sub_industry)
            seen_sub.add(rule.gics_sub_industry)
            for ticker in by_sub.get(rule.gics_sub_industry, []):
                if ticker not in members[rule.theme_id]:
                    members[rule.theme_id].append(ticker)
            continue
        if rule.ticker not in listings or rule.ticker not in entity_ids:
            continue
        if rule.ticker not in members[rule.theme_id]:
            members[rule.theme_id].append(rule.ticker)
    for theme_id in members:
        members[theme_id] = sorted(members[theme_id])
    return dict(members), unmatched_subs


def apply_themes(
    members: dict[str, list[str]],
    entity_ids: dict[str, uuid.UUID],
    *,
    cypher=run_cypher,
) -> tuple[int, int]:
    """MERGE Theme and IN_THEME. Returns (edges merged, companies missing in Neo4j)."""
    cypher(
        "CREATE CONSTRAINT theme_id IF NOT EXISTS FOR (t:Theme) REQUIRE t.id IS UNIQUE",
        {},
    )
    merged = 0
    missing = 0
    for theme_id, tickers in sorted(members.items()):
        name = theme_id.replace("_", " ")
        for ticker in tickers:
            rows = cypher(
                "MATCH (c:Entity {entity_id: $entity_id}) "
                "MERGE (t:Theme {id: $theme_id}) "
                "SET t.name = $name "
                "MERGE (c)-[r:IN_THEME]->(t) "
                "SET r.theme_id = $theme_id, r.source = $source "
                "RETURN c.entity_id AS entity_id",
                {
                    "entity_id": str(entity_ids[ticker]),
                    "theme_id": theme_id,
                    "name": name,
                    "source": "config/themes.csv",
                },
            )
            if rows:
                merged += 1
            else:
                missing += 1
    return merged, missing


def project_companies(db: Session, entity_ids: list[uuid.UUID], *, when: datetime) -> int:
    """Project these companies and nothing else. Raises GraphUnavailable."""
    ensure_schema()
    entities = list(
        db.scalars(
            select(Entity)
            .where(Entity.id.in_(entity_ids))
            .options(selectinload(Entity.company))
        ).unique()
    )
    for entity in entities:
        upsert_entity_node(entity)
        _mark_projected(db, "entity", entity.id, when)
    db.flush()
    return len(entities)


def project_edges(db: Session, relationship_ids: list[uuid.UUID], *, when: datetime) -> int:
    ensure_schema()
    edges = list(
        db.scalars(
            select(Relationship)
            .where(Relationship.id.in_(relationship_ids))
            .options(selectinload(Relationship.evidence_links).selectinload(RelationshipEvidence.evidence))
        ).unique()
    )
    for edge in edges:
        upsert_relationship_edge(edge)
        _mark_projected(db, "relationship", edge.id, when)
    db.flush()
    return len(edges)


def gics_relationship_ids(db: Session, entity_ids: list[uuid.UUID]) -> list[uuid.UUID]:
    if not entity_ids:
        return []
    rows = db.scalars(
        select(Relationship.id).where(
            Relationship.relationship_type == RelationshipType.COMPETES_WITH.value,
            Relationship.subject_entity_id.in_(entity_ids),
            Relationship.object_entity_id.in_(entity_ids),
            Relationship.valid_from == GICS_VALID_FROM,
        )
    ).all()
    return list(rows)


def _mark_projected(db: Session, kind: str, record_id: uuid.UUID, when: datetime) -> None:
    now = when
    row = db.scalars(
        select(GraphProjection).where(
            GraphProjection.record_kind == kind,
            GraphProjection.record_id == record_id,
        )
    ).first()
    if row is None:
        db.add(
            GraphProjection(
                record_kind=kind,
                record_id=record_id,
                projected_id=str(record_id),
                status="success",
                projected_at=now,
            )
        )
    else:
        row.status = "success"
        row.error = None
        row.projected_at = now
        row.projected_id = str(record_id)


def format_company_plan(plan: CompanyPlan, *, dry_run: bool) -> str:
    lines = [
        f"dry-run: {'yes' if dry_run else 'no'}",
        f"companies create: {len(plan.created)}",
        f"companies reuse: {len(plan.reused)}",
        f"companies ambiguous: {len(plan.ambiguous)}",
        f"companies unmatched: {len(plan.unmatched)}",
    ]
    if plan.ambiguous:
        lines.append("ambiguous: " + ", ".join(plan.ambiguous))
    if plan.unmatched:
        lines.append("unmatched: " + ", ".join(plan.unmatched))
    return "\n".join(lines)


__all__ = [
    "COMPLETE_MAX",
    "GICS_CONFIDENCE",
    "GICS_VALID_FROM",
    "GraphUnavailable",
    "RING_SPAN",
    "THEME_IDS",
    "apply_companies",
    "apply_gics_edges",
    "apply_themes",
    "assert_dev_write_url",
    "competitor_pairs",
    "gics_edge_plan",
    "load_theme_rules",
    "plan_companies",
    "project_companies",
    "project_edges",
    "theme_members",
]
