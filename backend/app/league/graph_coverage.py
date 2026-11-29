"""Coverage of the arena universe on the relationship graph.

Trade-path edges are SUPPLIES, CUSTOMER_OF, COMPETES_WITH, PARTNERED_WITH,
and INVESTED_IN. Degree is the count of distinct neighbor entities, so the
two directions of one COMPETES_WITH pair count once. IN_THEME is reported
separately when Neo4j answers. Precision is reported only after the review
file has correct/incorrect labels.
"""

from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.models import Relationship
from app.graph.errors import GraphUnavailable
from app.graph.store import run_cypher
from app.league.graph_dates import GraphDateError, as_graph_instant
from app.league.graph_seed import GICS_VALID_FROM, TRADE_TYPES
from app.league.news_edges import read_review_labels
from app.league.universe import Listing

TRADE = frozenset(TRADE_TYPES)


@dataclass(frozen=True)
class Coverage:
    universe: int
    resolved: int
    with_trade_edge: int
    with_any_edge: int
    edges_by_type: tuple[tuple[str, int], ...]
    median_degree: float
    hubs: tuple[tuple[str, int], ...]
    valid_from_present: int
    valid_from_total: int
    theme_members: int | None
    precision: tuple[int, int, int] | None
    instant_edges: int = 0
    instant_bad: int = 0

    def render(self) -> str:
        trade_pct = _pct(self.with_trade_edge, self.universe)
        any_pct = _pct(self.with_any_edge, self.universe)
        lines = [
            f"universe: {self.universe}",
            f"resolved: {self.resolved}",
            f"with a trade-path edge: {self.with_trade_edge} ({trade_pct})",
            "edges by type:",
        ]
        if self.theme_members is not None:
            lines.insert(3, f"with a trade-path or theme edge: {self.with_any_edge} ({any_pct})")
        if self.edges_by_type:
            for name, count in self.edges_by_type:
                lines.append(f"  {name}: {count}")
        else:
            lines.append("  (none)")
        lines.append(f"median degree: {self.median_degree:.1f}")
        lines.append("top hubs:")
        if self.hubs:
            for ticker, degree in self.hubs:
                lines.append(f"  {ticker}: {degree}")
        else:
            lines.append("  (none)")
        if self.valid_from_total:
            present = _pct(self.valid_from_present, self.valid_from_total)
            lines.append(
                f"valid_from set: {self.valid_from_present} of {self.valid_from_total} ({present})"
            )
        else:
            lines.append("valid_from set: 0 of 0")
        if self.theme_members is None:
            lines.append("in a theme: unavailable")
        else:
            lines.append(
                f"in a theme: {self.theme_members} ({_pct(self.theme_members, self.universe)})"
            )
        lines.append(
            f"graph instants: {self.instant_edges} edges, bad {self.instant_bad}"
        )
        if self.precision is None:
            lines.append("news-edge precision: no review file")
        else:
            correct, incorrect, unlabeled = self.precision
            labeled = correct + incorrect
            if labeled == 0:
                lines.append(f"news-edge precision: unlabeled ({unlabeled} rows)")
            else:
                lines.append(
                    f"news-edge precision: {correct} of {labeled} "
                    f"({_pct(correct, labeled)}); unlabeled {unlabeled}"
                )
        return "\n".join(lines)


def _pct(part: int, whole: int) -> str:
    if whole <= 0:
        return "0%"
    return f"{(100.0 * part / whole):.1f}%"


def theme_tickers(tickers: list[str]) -> set[str] | None:
    try:
        rows = run_cypher(
            "MATCH (c:Entity)-[:IN_THEME]->(:Theme) "
            "UNWIND c.tickers AS ticker "
            "WITH DISTINCT ticker AS ticker "
            "WHERE ticker IN $tickers "
            "RETURN ticker",
            {"tickers": tickers},
        )
    except GraphUnavailable:
        return None
    return {str(row["ticker"]) for row in rows}


def coverage_report(
    db: Session,
    listings: list[Listing],
    entity_ids: dict[str, object],
    *,
    themes: set[str] | None,
    review_path: Path | None = None,
    statuses: tuple[str, ...] | None = None,
    gics_only: bool = False,
) -> Coverage:
    ids = list(entity_ids.values())
    edges: list[Relationship] = []
    if ids:
        edges = list(
            db.scalars(
                select(Relationship).where(
                    Relationship.relationship_type.in_(tuple(TRADE)),
                    (
                        Relationship.subject_entity_id.in_(ids)
                        | Relationship.object_entity_id.in_(ids)
                    ),
                )
            ).all()
        )
    audit_instants([(edge.valid_from, edge.valid_to) for edge in edges])
    by_type: Counter[str] = Counter()
    neighbors: dict[object, set[object]] = defaultdict(set)
    present = 0
    kept_edges = 0
    for edge in edges:
        if statuses is not None and edge.status not in statuses:
            continue
        if gics_only and not (
            edge.relationship_type == "COMPETES_WITH" and edge.valid_from == GICS_VALID_FROM
        ):
            continue
        kept_edges += 1
        by_type[edge.relationship_type] += 1
        if edge.valid_from is not None:
            present += 1
        neighbors[edge.subject_entity_id].add(edge.object_entity_id)
        neighbors[edge.object_entity_id].add(edge.subject_entity_id)
    degrees: list[int] = []
    hubs: list[tuple[str, int]] = []
    with_trade = 0
    theme_hit = 0
    for listing in listings:
        entity_id = entity_ids.get(listing.ticker)
        degree = len(neighbors.get(entity_id, ())) if entity_id is not None else 0
        # A neighbor set includes the company itself only if a self-edge existed.
        if entity_id is not None:
            degree = len(neighbors.get(entity_id, set()) - {entity_id})
        degrees.append(degree)
        if degree > 0:
            with_trade += 1
        in_theme = themes is not None and listing.ticker in themes
        if in_theme:
            theme_hit += 1
        hubs.append((listing.ticker, degree))
    any_edge = 0
    for listing, degree in zip(listings, degrees):
        in_theme = themes is not None and listing.ticker in themes
        if degree > 0 or in_theme:
            any_edge += 1
    hubs.sort(key=lambda item: (-item[1], item[0]))
    median = statistics.median(degrees) if degrees else 0.0
    precision = read_review_labels(review_path) if review_path is not None else None
    return Coverage(
        universe=len(listings),
        resolved=len(entity_ids),
        with_trade_edge=with_trade,
        with_any_edge=any_edge if themes is not None else with_trade,
        edges_by_type=tuple(sorted(by_type.items())),
        median_degree=float(median),
        hubs=tuple(hubs[:10]),
        valid_from_present=present,
        valid_from_total=kept_edges,
        theme_members=None if themes is None else theme_hit,
        precision=precision,
        instant_edges=len(edges),
        instant_bad=0,
    )


def audit_instants(pairs: list[tuple[object, object]]) -> None:
    """Refuse a trade-path instant that is not null or one of the two strings.

    A failure stops the caller. The value is not compared as a string.
    """
    bad = 0
    first = ""
    for valid_from, valid_to in pairs:
        for label, value in (("valid_from", valid_from), ("valid_to", valid_to)):
            try:
                as_graph_instant(value)  # type: ignore[arg-type]
            except GraphDateError as exc:
                bad += 1
                if not first:
                    first = f"{label}: {exc}"
    if bad:
        raise GraphDateError(
            f"{bad} trade-path instants are not YYYY-MM-DD or "
            f"YYYY-MM-DDTHH:MM:SS+00:00; not comparing them as strings. First: {first}"
        )


def audit_neo4j_trade_instants(cypher=run_cypher) -> tuple[int, int]:
    """Read trade-path instants from Neo4j. Returns (edges, bad). Raises on a bad value."""
    rows = cypher(
        """
        MATCH ()-[r]->()
        WHERE type(r) IN $types
        RETURN properties(r) AS props
        """,
        {"types": list(TRADE)},
    )
    pairs = []
    for row in rows:
        props = row.get("props") or {}
        pairs.append((props.get("valid_from"), props.get("valid_to")))
    audit_instants(pairs)
    return len(pairs), 0


def entity_ids_for(db: Session, tickers: list[str]) -> dict[str, object]:
    """Reuse the seed lookup so the report and the seed agree."""
    from app.league.graph_seed import _ids_for_ticker

    found: dict[str, object] = {}
    for ticker in tickers:
        ids = _ids_for_ticker(db, ticker)
        if len(ids) == 1:
            found[ticker] = ids[0]
    return found

