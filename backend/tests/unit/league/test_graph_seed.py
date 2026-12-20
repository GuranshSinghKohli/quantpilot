"""Graph coverage seed. Fixtures on quantpilot_test. No network and no Neo4j."""

from __future__ import annotations

import csv
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.domain.enums import AliasType
from app.domain.models import (
    Company,
    Entity,
    EntityAlias,
    EvidenceRecord,
    Relationship,
    RelationshipEvidence,
    Source,
)
from app.domain.schemas import CompanyIn
from app.league.graph_coverage import coverage_report
from app.league.graph_seed import (
    GICS_VALID_FROM,
    THEME_IDS,
    apply_companies,
    apply_gics_edges,
    apply_themes,
    assert_dev_write_url,
    competitor_pairs,
    load_theme_rules,
    plan_companies,
)
from app.league.local_url import LeagueDatabaseRefused
from app.league.universe import load_universe
from app.league.universe_meta import load_meta
from app.league.news_edges import (
    EXCERPT_LIMIT,
    NewsHit,
    apply_article,
    load_cache,
    quarantine_news_backfill,
    read_review_labels,
    reextract_stored,
    run_backfill,
    short_excerpt,
    write_precision_sample,
    write_review_sample,
)
from app.league.universe import Listing
from app.league.universe_meta import (
    MetaRow,
    WikipediaMetaMissing,
    load_meta,
    write_universe_meta,
)
from app.repositories.entities import get_or_create_company

_HTML = Path(__file__).resolve().parents[2] / "fixtures" / "sp500_wikipedia.html"
_CONFIG = Path(__file__).resolve().parents[4] / "config"
_THEMES = _CONFIG / "themes.csv"
_UNIVERSE = _CONFIG / "universe.csv"
_META = _CONFIG / "universe_meta.csv"
WHEN = datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc)
PUBLISHED = datetime(2026, 6, 2, 14, 0, tzinfo=timezone.utc)
EARLIER = datetime(2026, 5, 1, 14, 0, tzinfo=timezone.utc)


def _url() -> str:
    return os.environ.get(
        "LEAGUE_TEST_DATABASE_URL",
        "postgresql://quantpilot:quantpilot@127.0.0.1:5433/quantpilot_test",
    )


@pytest.fixture
def db():
    engine = create_engine(_url(), poolclass=NullPool)
    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        session.execute(text("SELECT 1 FROM public.companies LIMIT 1"))
    except Exception as exc:
        session.close()
        outer.rollback()
        connection.close()
        engine.dispose()
        pytest.fail(f"quantpilot_test has no public.companies: {exc}")
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()
        engine.dispose()


def _counts(db: Session) -> tuple[int, ...]:
    models = (
        Entity,
        Company,
        EntityAlias,
        Source,
        EvidenceRecord,
        Relationship,
        RelationshipEvidence,
    )
    return tuple(db.scalar(select(func.count()).select_from(model)) or 0 for model in models)


def _listing(ticker: str, name: str, sector: str = "Information Technology") -> Listing:
    return Listing(ticker, name, sector, None)


def _meta(ticker: str, sub: str, cik: str = "") -> MetaRow:
    return MetaRow(ticker, sub, cik, "2026-11-28")


def _seed(db: Session, listings: list[Listing], metas: list[MetaRow]):
    by_meta = {row.ticker: row for row in metas}
    plan = apply_companies(db, listings, by_meta, when=WHEN)
    apply_gics_edges(db, by_meta, plan.entity_ids, when=WHEN)
    return plan


def test_dev_script_refuses_the_test_database_and_any_other_name():
    with pytest.raises(LeagueDatabaseRefused):
        assert_dev_write_url("postgresql://quantpilot:quantpilot@127.0.0.1:5433/quantpilot_test")
    with pytest.raises(LeagueDatabaseRefused):
        assert_dev_write_url("postgresql://quantpilot:quantpilot@127.0.0.1:5433/roadsafety")
    with pytest.raises(LeagueDatabaseRefused):
        assert_dev_write_url("postgresql://quantpilot:quantpilot@10.0.0.8:5432/quantpilot")


def test_large_sub_industry_degree_is_capped_and_a_small_one_is_complete():
    large = [f"Q{index:02d}" for index in range(16)]
    pairs = competitor_pairs(large)
    assert len(pairs) == 16 * 6
    neighbors: dict[str, set[str]] = {name: set() for name in large}
    for left, right in pairs:
        assert left != right
        neighbors[left].add(right)
        neighbors[right].add(left)
    assert max(len(names) for names in neighbors.values()) == 12
    small = competitor_pairs(["QZAA", "QZBB", "QZCC"])
    assert len(small) == 6
    assert competitor_pairs(["QZAA"]) == []


def test_checked_in_theme_map_covers_the_spec_ids():
    rules = load_theme_rules(_THEMES)
    assert set(THEME_IDS) == {rule.theme_id for rule in rules}
    assert len(THEME_IDS) == 26


def test_every_named_sub_industry_maps_to_one_theme_and_covers_ninety_percent():
    rules = load_theme_rules(_THEMES)
    universe = {item.ticker for item in load_universe(_UNIVERSE).listings}
    meta = load_meta(_META)
    named = {row.gics_sub_industry for row in meta if row.gics_sub_industry}
    mapped = {rule.gics_sub_industry for rule in rules if rule.gics_sub_industry}
    assert named <= mapped
    by_sub: dict[str, set[str]] = {}
    blank: set[str] = set()
    for row in meta:
        if row.gics_sub_industry:
            by_sub.setdefault(row.gics_sub_industry, set()).add(row.ticker)
        else:
            blank.add(row.ticker)
    covered: set[str] = set()
    explicit = {rule.ticker for rule in rules if rule.ticker}
    for rule in rules:
        if rule.gics_sub_industry:
            covered |= by_sub.get(rule.gics_sub_industry, set())
        elif rule.ticker in universe:
            covered.add(rule.ticker)
    assert blank <= explicit
    assert len(covered & universe) / len(universe) >= 0.90


def test_theme_map_rejects_unknown_and_duplicate_rows(tmp_path: Path):
    unknown = tmp_path / "unknown.csv"
    unknown.write_text(
        "theme_id,gics_sub_industry,ticker\nnot_a_theme,Semiconductors,\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="unknown theme id"):
        load_theme_rules(unknown)
    repeated = tmp_path / "repeated.csv"
    repeated.write_text(
        "theme_id,gics_sub_industry,ticker\n"
        "banks,Diversified Banks,\n"
        "banks,Diversified Banks,\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="duplicate theme row"):
        load_theme_rules(repeated)
    shared = tmp_path / "shared.csv"
    shared.write_text(
        "theme_id,gics_sub_industry,ticker\n"
        "banks,Diversified Banks,\n"
        "financials,Diversified Banks,\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="duplicate sub-industry"):
        load_theme_rules(shared)


def test_meta_file_keeps_the_universe_csv_and_leaves_etfs_blank(tmp_path: Path):
    universe = tmp_path / "universe.csv"
    universe.write_text(
        "ticker,name,sector,market_cap\n"
        "AAPL,Apple Inc.,Information Technology,\n"
        "SPY,SPDR,ETF,\n",
        encoding="utf-8",
    )
    before = universe.read_text(encoding="utf-8")
    output = tmp_path / "universe_meta.csv"
    result = write_universe_meta(
        source=_HTML,
        universe_path=universe,
        output=output,
        as_of=datetime(2026, 11, 28, tzinfo=timezone.utc).date(),
    )
    assert universe.read_text(encoding="utf-8") == before
    rows = {row.ticker: row for row in result.rows}
    assert rows["AAPL"].gics_sub_industry == "Technology Hardware, Storage & Peripherals"
    assert rows["AAPL"].cik == "0000320193"
    assert rows["SPY"].gics_sub_industry == ""
    assert rows["SPY"].cik == ""
    assert load_meta(output)[0].ticker == "AAPL"
    missing = tmp_path / "no_sub.html"
    missing.write_text(
        "<table><tr><th>Symbol</th><th>Security</th><th>GICS Sector</th></tr>"
        "<tr><td>AAPL</td><td>Apple Inc.</td><td>Information Technology</td></tr></table>",
        encoding="utf-8",
    )
    with pytest.raises(WikipediaMetaMissing):
        write_universe_meta(
            source=missing,
            universe_path=universe,
            output=tmp_path / "should_not.csv",
            as_of=datetime(2026, 11, 28, tzinfo=timezone.utc).date(),
        )
    assert not (tmp_path / "should_not.csv").exists()


def test_second_run_does_not_add_entities_aliases_sources_or_edges(db: Session):
    listings = [
        _listing("QZAA", "League Fixture Alpha"),
        _listing("QZBB", "League Fixture Beta"),
        _listing("QZCC", "League Fixture Gamma"),
        _listing("QZDD", "League Fixture Delta"),
        _listing("QZEE", "League Fixture ETF", "ETF"),
    ]
    metas = [
        _meta("QZAA", "Semiconductors", "9000000101"),
        _meta("QZBB", "Semiconductors", "9000000102"),
        _meta("QZCC", "Semiconductors", "9000000103"),
        _meta("QZDD", "Multi-Sector Holdings", "9000000104"),
        _meta("QZEE", ""),
    ]
    before = _counts(db)
    plan = plan_companies(db, listings, {row.ticker: row for row in metas})
    assert _counts(db) == before
    _seed(db, listings, metas)
    once = _counts(db)
    assert once[0] == before[0] + 5
    again = _seed(db, listings, metas)
    assert _counts(db) == once
    assert again.ambiguous == []
    assert again.unmatched == []
    edges = db.scalars(
        select(Relationship).where(Relationship.relationship_type == "COMPETES_WITH")
    ).all()
    ours = [
        edge
        for edge in edges
        if edge.valid_from == GICS_VALID_FROM
        and edge.subject_entity_id in set(again.entity_ids.values())
    ]
    assert len(ours) == 6
    assert all(edge.valid_from == GICS_VALID_FROM for edge in ours)
    report = coverage_report(
        db,
        listings,
        again.entity_ids,
        themes={"QZEE"},
        review_path=None,
    )
    assert report.with_trade_edge == 3
    assert report.universe == 5
    assert report.median_degree == 2
    assert report.valid_from_present == report.valid_from_total
    assert report.theme_members == 1
    text = report.render()
    assert "with a trade-path edge: 3" in text
    assert "in a theme: 1" in text


def test_ambiguous_ticker_is_not_merged_and_dual_share_is_one_company(db: Session):
    get_or_create_company(
        db, CompanyIn(legal_name="League Dup One", ticker="QZAD", exchange="XNYS", cik="9000000091")
    )
    get_or_create_company(
        db, CompanyIn(legal_name="League Dup Two", ticker="QZAD", exchange="XNAS", cik="9000000092")
    )
    before = _counts(db)
    listing = [_listing("QZAD", "League Dup Three")]
    meta = {"QZAD": _meta("QZAD", "Regional Banks", "9000000093")}
    plan = apply_companies(db, listing, meta, when=WHEN)
    assert plan.ambiguous == ["QZAD"]
    assert "QZAD" not in plan.entity_ids
    assert _counts(db)[1] == before[1]

    listings = [
        _listing("QZAG", "League Alphabet Class A"),
        _listing("QZAC", "League Alphabet Class C"),
    ]
    metas = {
        "QZAG": _meta("QZAG", "Interactive Media & Services", "9000000200"),
        "QZAC": _meta("QZAC", "Interactive Media & Services", "9000000200"),
    }
    plan = apply_companies(db, listings, metas, when=WHEN)
    assert plan.entity_ids["QZAG"] == plan.entity_ids["QZAC"]
    company = db.scalars(select(Company).where(Company.entity_id == plan.entity_ids["QZAG"])).one()
    assert set(company.tickers or []) >= {"QZAG", "QZAC"}
    aliases = db.scalars(
        select(EntityAlias).where(
            EntityAlias.entity_id == company.entity_id,
            EntityAlias.alias_type == AliasType.TICKER.value,
        )
    ).all()
    assert {row.normalized_alias for row in aliases} >= {"QZAG", "QZAC"}
    once = _counts(db)
    apply_companies(db, listings, metas, when=WHEN)
    assert _counts(db) == once


def test_ticker_list_lookup_finds_the_second_symbol(db: Session):
    company, _created = get_or_create_company(
        db, CompanyIn(legal_name="League Two Share", ticker="QZAA", cik="9000000301")
    )
    company.tickers = ["QZAA", "QZAB"]
    db.flush()
    db.query(EntityAlias).filter(
        EntityAlias.entity_id == company.entity_id,
        EntityAlias.alias_type == AliasType.TICKER.value,
        EntityAlias.normalized_alias == "QZAB",
    ).delete()
    db.flush()
    from app.league.graph_seed import _ids_for_ticker

    assert _ids_for_ticker(db, "QZAB") == [company.entity_id]


def test_news_cue_is_idempotent_and_does_not_move_the_gics_date(db: Session, tmp_path: Path):
    listings = [
        _listing("QZAA", "League News Alpha"),
        _listing("QZBB", "League News Beta"),
        _listing("QZCC", "League News Gamma"),
    ]
    metas = [
        _meta("QZAA", "Semiconductors", "9000000401"),
        _meta("QZBB", "Semiconductors", "9000000402"),
        _meta("QZCC", "Application Software", "9000000403"),
    ]
    plan = _seed(db, listings, metas)
    supplies = NewsHit(
        article_id="art-supply",
        url="https://example.test/league-supply",
        title="Alpha supplies Beta",
        summary="League News Alpha supplies wafers to League News Beta.",
        published_at=PUBLISHED,
        publisher="Example Wire",
        tickers=("QZAA", "QZBB"),
    )
    assert apply_article(db, supplies, plan.entity_ids, when=WHEN).startswith("edges")
    earlier = NewsHit(
        article_id="art-supply-earlier",
        url="https://example.test/league-supply-earlier",
        title="Alpha supplies Beta again",
        summary="Alpha supplies Beta under a longer contract for the foundry.",
        published_at=EARLIER,
        publisher="Example Wire",
        tickers=("QZAA", "QZBB"),
    )
    apply_article(db, earlier, plan.entity_ids, when=WHEN)
    edge = db.scalars(
        select(Relationship).where(
            Relationship.relationship_type == "SUPPLIES",
            Relationship.subject_entity_id == plan.entity_ids["QZAA"],
            Relationship.object_entity_id == plan.entity_ids["QZBB"],
        )
    ).one()
    assert edge.valid_from == EARLIER
    once = _counts(db)
    apply_article(db, supplies, plan.entity_ids, when=WHEN)
    apply_article(db, earlier, plan.entity_ids, when=WHEN)
    assert _counts(db) == once

    mention = NewsHit(
        article_id="art-mention",
        url="https://example.test/league-mention",
        title="Alpha and Gamma reported earnings",
        summary="Both companies reported earnings on the same morning.",
        published_at=PUBLISHED,
        publisher="Example Wire",
        tickers=("QZAA", "QZCC"),
    )
    assert apply_article(db, mention, plan.entity_ids, when=WHEN) == "comention"
    assert _counts(db)[5] == once[5]

    compete = NewsHit(
        article_id="art-compete",
        url="https://example.test/league-compete",
        title="Alpha competes with Beta",
        summary="Alpha competes with Beta for the same foundry customers.",
        published_at=PUBLISHED,
        publisher="Example Wire",
        tickers=("QZAA", "QZBB"),
    )
    apply_article(db, compete, plan.entity_ids, when=WHEN)
    gics = db.scalars(
        select(Relationship).where(
            Relationship.relationship_type == "COMPETES_WITH",
            Relationship.subject_entity_id == plan.entity_ids["QZAA"],
            Relationship.object_entity_id == plan.entity_ids["QZBB"],
        )
    ).one()
    assert gics.valid_from == GICS_VALID_FROM

    long_summary = "supplies " + ("word " * 400)
    excerpt = short_excerpt(f"Title. {long_summary}", "suppl")
    assert len(excerpt) <= EXCERPT_LIMIT
    assert "suppl" in excerpt.casefold()

    rows = [
        {
            "from_ticker": "QZAA",
            "to_ticker": "QZBB",
            "relationship_type": "SUPPLIES",
            "cue": "suppl",
            "excerpt": excerpt,
            "article_url": "https://example.test/league-supply",
            "label": "",
        }
    ]
    review = tmp_path / "review.csv"
    assert write_review_sample(review, rows) == 1
    assert write_review_sample(review, rows) == 0
    lines = review.read_text(encoding="utf-8").splitlines()
    lines[1] = lines[1].rsplit(",", 1)[0] + ",incorrect"
    review.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert read_review_labels(review) == (0, 1, 0)
    stored = list(csv.DictReader(review.open(encoding="utf-8")))
    assert len(stored[0]["excerpt"]) <= EXCERPT_LIMIT
    assert "word word word word word word" in stored[0]["excerpt"] or "suppl" in stored[0]["excerpt"]


def test_news_backfill_cache_skips_a_finished_ticker(db: Session, tmp_path: Path):
    listings = [
        _listing("QZAA", "League Cache Alpha"),
        _listing("QZBB", "League Cache Beta"),
    ]
    metas = [
        _meta("QZAA", "", "9000000501"),
        _meta("QZBB", "", "9000000502"),
    ]
    plan = apply_companies(db, listings, {row.ticker: row for row in metas}, when=WHEN)
    body = {
        "results": [
            {
                "id": "cache-1",
                "title": "Alpha supplies Beta",
                "article_url": "https://example.test/cache-1",
                "published_utc": "2026-06-02T14:00:00Z",
                "description": "Alpha supplies Beta with parts.",
                "publisher": {"name": "Example Wire"},
                "tickers": ["QZAA", "QZBB"],
            }
        ]
    }

    class FakeNews:
        def __init__(self) -> None:
            self.calls = 0

        def get_json(self, target, params, operation):
            self.calls += 1
            return body, {}

    client = FakeNews()
    cache = tmp_path / "news_edges.json"
    review = tmp_path / "review.csv"
    first = run_backfill(
        db,
        client,
        ["QZAA"],
        plan.entity_ids,
        cache,
        datetime(2026, 5, 28, tzinfo=timezone.utc),
        datetime(2026, 11, 28, tzinfo=timezone.utc),
        when=WHEN,
        review_path=review,
    )
    assert client.calls == 1
    assert first["edges"] == 1
    # One article is a candidate, so the relationship sample is not written.
    assert not review.is_file()
    stored = load_cache(cache)
    assert stored["tickers"]["QZAA"]["done"] is True
    article = stored["articles"]["cache-1"]
    assert article["title"] == "Alpha supplies Beta"
    assert article["summary"] == "Alpha supplies Beta with parts."
    assert article["published_at"].startswith("2026-06-02T14:00:00")
    assert article["tickers"] == ["QZAA", "QZBB"]
    from app.domain.enums import CandidateStatus
    from app.domain.models import RelationshipCandidateRecord

    pending = db.scalars(
        select(RelationshipCandidateRecord).where(
            RelationshipCandidateRecord.relationship_type == "SUPPLIES",
            RelationshipCandidateRecord.from_entity_id == plan.entity_ids["QZAA"],
        )
    ).all()
    assert len(pending) == 1
    assert pending[0].status == CandidateStatus.PENDING.value
    assert (
        db.scalar(
            select(func.count())
            .select_from(Relationship)
            .where(Relationship.relationship_type == "SUPPLIES")
        )
        == 0
    )
    second = run_backfill(
        db,
        client,
        ["QZAA"],
        plan.entity_ids,
        cache,
        datetime(2026, 5, 28, tzinfo=timezone.utc),
        datetime(2026, 11, 28, tzinfo=timezone.utc),
        when=WHEN,
        review_path=review,
    )
    assert client.calls == 1
    assert second["edges"] == 0
    assert (
        db.scalar(
            select(func.count())
            .select_from(Relationship)
            .where(Relationship.relationship_type == "SUPPLIES")
        )
        == 0
    )


def test_theme_merge_is_idempotent():
    members = {"ai_chips": ["QZAA", "QZBB"]}
    entity_ids = {"QZAA": "11111111-1111-1111-1111-111111111111", "QZBB": "22222222-2222-2222-2222-222222222222"}
    seen: set[tuple[str, str]] = set()

    def cypher(statement: str, params: dict):
        if "CONSTRAINT" in statement:
            return []
        seen.add((params["entity_id"], params["theme_id"]))
        return [{"entity_id": params["entity_id"]}]

    first, missing = apply_themes(members, entity_ids, cypher=cypher)
    assert first == 2 and missing == 0
    second, missing = apply_themes(members, entity_ids, cypher=cypher)
    assert second == 2 and missing == 0
    assert len(seen) == 2

    def missing_node(statement: str, params: dict):
        return []

    _merged, missing = apply_themes(members, entity_ids, cypher=missing_node)
    assert missing == 2


def _loose_cue(
    db: Session,
    subject,
    obj,
    relationship_type: str,
    excerpt: str,
    url: str,
    created_at: datetime,
    published: datetime,
):
    from app.domain.enums import EvidenceStance, EvidenceType, RelationshipType, SourceType
    from app.domain.schemas import EvidenceIn, RelationshipEvidenceIn, RelationshipIn, SourceIn
    from app.repositories.relationships import link_evidence, upsert_relationship
    from app.repositories.sources import add_evidence, upsert_source

    source, _created = upsert_source(
        db,
        SourceIn(
            source_type=SourceType.NEWS,
            url=url,
            retrieved_at=WHEN,
            content_text=excerpt,
            publisher="Investing.com",
            title="wire",
            published_at=published,
        ),
    )
    evidence, _created = add_evidence(
        db,
        source.id,
        EvidenceIn(
            excerpt=excerpt,
            extraction_method="cue",
            extracted_at=WHEN,
            evidence_type=EvidenceType.DOCUMENT_EXCERPT,
            locator={"cue": "legacy"},
        ),
    )
    edge, _created = upsert_relationship(
        db,
        RelationshipIn(
            subject_entity_id=subject,
            relationship_type=RelationshipType(relationship_type),
            object_entity_id=obj,
            observed_at=WHEN,
            confidence=0.7,
            valid_from=published,
        ),
    )
    link_evidence(
        db,
        edge.id,
        RelationshipEvidenceIn(evidence_id=evidence.id, stance=EvidenceStance.SUPPORTS),
    )
    edge.created_at = created_at
    edge.confidence = 0.7
    db.flush()
    return edge


def test_reextract_retracts_loose_cues_and_promotes_two_articles(db: Session, tmp_path: Path):
    from app.domain.enums import CandidateStatus, RelationshipStatus
    from app.domain.models import RelationshipCandidateRecord

    listings = [
        _listing("QZAA", "League News Alpha"),
        _listing("QZBB", "League News Beta"),
    ]
    metas = [
        _meta("QZAA", "Semiconductors", "9000000601"),
        _meta("QZBB", "Semiconductors", "9000000602"),
    ]
    plan = _seed(db, listings, metas)
    subject = plan.entity_ids["QZAA"]
    obj = plan.entity_ids["QZBB"]
    supplies = _loose_cue(
        db,
        subject,
        obj,
        "SUPPLIES",
        "League News Alpha supplies wafers to League News Beta.",
        "https://example.test/loose-supply-1",
        WHEN,
        PUBLISHED,
    )
    _loose_cue(
        db,
        subject,
        obj,
        "SUPPLIES",
        "Alpha supplies Beta under a longer contract.",
        "https://example.test/loose-supply-2",
        WHEN,
        EARLIER,
    )
    invested = _loose_cue(
        db,
        subject,
        obj,
        "INVESTED_IN",
        "Investing.com investors discuss League News Alpha and League News Beta.",
        "https://example.test/loose-invest",
        WHEN,
        PUBLISHED,
    )
    develops = _loose_cue(
        db,
        subject,
        obj,
        "DEVELOPS",
        "League News Alpha develops League News Beta.",
        "https://example.test/fixture-develops",
        datetime(2026, 9, 27, tzinfo=timezone.utc),
        PUBLISHED,
    )
    partner = _loose_cue(
        db,
        subject,
        obj,
        "PARTNERED_WITH",
        "League News Alpha partnered with League News Beta.",
        "https://example.test/loose-partner",
        WHEN,
        PUBLISHED,
    )
    gics = db.scalars(
        select(Relationship).where(
            Relationship.relationship_type == "COMPETES_WITH",
            Relationship.subject_entity_id == subject,
            Relationship.object_entity_id == obj,
        )
    ).one()
    assert gics.status == RelationshipStatus.SUPPORTED.value
    since = datetime(2026, 11, 28, tzinfo=timezone.utc)
    retracted = quarantine_news_backfill(db, since=since)
    assert retracted["SUPPLIES"] == 1
    assert retracted["INVESTED_IN"] == 1
    assert retracted["PARTNERED_WITH"] == 1
    assert "DEVELOPS" not in retracted
    assert "COMPETES_WITH" not in retracted
    db.refresh(supplies)
    db.refresh(invested)
    db.refresh(develops)
    db.refresh(gics)
    assert supplies.status == RelationshipStatus.RETRACTED.value
    assert invested.status == RelationshipStatus.RETRACTED.value
    assert develops.status == RelationshipStatus.SUPPORTED.value
    assert gics.status == RelationshipStatus.SUPPORTED.value
    assert gics.valid_from == GICS_VALID_FROM
    assert gics.confidence == 0.4

    result = reextract_stored(db, since=since, when=WHEN)
    db.refresh(supplies)
    db.refresh(invested)
    db.refresh(partner)
    db.refresh(gics)
    assert supplies.status == RelationshipStatus.SUPPORTED.value
    assert supplies.valid_from == EARLIER
    assert supplies.confidence == 0.85
    assert invested.status == RelationshipStatus.RETRACTED.value
    assert partner.status == RelationshipStatus.RETRACTED.value
    assert gics.confidence == 0.4
    assert gics.valid_from == GICS_VALID_FROM
    assert result["dropped"] == 1
    assert result["supported"] == 1
    pending = db.scalars(
        select(RelationshipCandidateRecord).where(
            RelationshipCandidateRecord.relationship_type == "PARTNERED_WITH"
        )
    ).all()
    assert len(pending) == 1
    assert pending[0].status == CandidateStatus.PENDING.value
    assert (
        db.scalar(
            select(func.count())
            .select_from(RelationshipCandidateRecord)
            .where(RelationshipCandidateRecord.relationship_type == "INVESTED_IN")
        )
        == 0
    )
    once = _counts(db)
    again = reextract_stored(db, since=since, when=WHEN)
    assert _counts(db) == once
    assert again["supported"] == 0
    db.refresh(supplies)
    assert supplies.status == RelationshipStatus.SUPPORTED.value
    review = tmp_path / "news_edge_review.csv"
    assert write_precision_sample(review, result["review_rows"]) >= 1
    text = review.read_text(encoding="utf-8")
    assert "label" in text.splitlines()[0]
    assert "Investing.com investors" not in text
