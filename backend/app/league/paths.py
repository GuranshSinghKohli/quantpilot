"""Interest subgraph, path validation, and the ungrounded shadow link.

One shared date filter is pasted into every query. allow_null_valid_from is
true for a live cycle and false for a backtest. The caller passes game_time.
Tickers are resolved to entity_id once per cycle; hops then use that id.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.league.graph_dates import graph_time_param
from app.league.graph_seed import TRADE_TYPES

EITHER_DIRECTION = frozenset({"COMPETES_WITH", "PARTNERED_WITH"})
DIRECTED = frozenset(TRADE_TYPES) - EITHER_DIRECTION
MAX_HOPS = 3
CANDIDATE_LIMIT = 15

# AND binds tighter than OR. The parentheses apply valid_to to both
# valid_from branches, so an ended edge with a null valid_from still fails.
EDGE_TIME_FILTER = (
    "((r.valid_from IS NULL AND $allow_null_valid_from) "
    "OR (r.valid_from IS NOT NULL AND r.valid_from <= $game_time)) "
    "AND (r.valid_to IS NULL OR r.valid_to > $game_time)"
)
_PATH_DIRECTION = (
    "all(i IN range(0, size(relationships(p)) - 1) WHERE "
    "type(relationships(p)[i]) IN $either_direction "
    "OR startNode(relationships(p)[i]) = nodes(p)[i])"
)
_SIMPLE_PATH = (
    "all(i IN range(0, size(nodes(p)) - 1) WHERE "
    "none(j IN range(0, i - 1) WHERE nodes(p)[j] = nodes(p)[i]))"
)
_TRADE_PATTERN = "SUPPLIES|CUSTOMER_OF|COMPETES_WITH|PARTNERED_WITH|INVESTED_IN"

RESOLVE_QUERY = """
UNWIND $tickers AS ticker
MATCH (e:Entity)
WHERE ticker IN e.tickers
RETURN ticker AS ticker, e.entity_id AS entity_id
""".strip()

INTEREST_QUERY = f"""
MATCH (t:Theme)
WHERE t.id IN $interests
MATCH (member:Entity)-[:IN_THEME]->(t)
WITH collect(DISTINCT member) AS members
UNWIND members AS member
OPTIONAL MATCH (member)-[r:{_TRADE_PATTERN}]-(neighbor:Entity)
WHERE r.status = 'supported'
  AND (type(r) IN $either_direction OR startNode(r) = member)
  AND {EDGE_TIME_FILTER}
WITH collect(DISTINCT member) AS members, collect(DISTINCT neighbor) AS neighbors
WITH members + [node IN neighbors WHERE node IS NOT NULL] AS nodes
UNWIND nodes AS node
WITH DISTINCT node
RETURN node.entity_id AS entity_id, node.tickers AS tickers
""".strip()

PATH_QUERY = f"""
UNWIND range(0, size($hops) - 1) AS i
WITH i, $hops[i] AS hop
MATCH (a:Entity {{entity_id: hop.from_id}}), (b:Entity {{entity_id: hop.to_id}})
MATCH (a)-[r]-(b)
WHERE type(r) = hop.rel
  AND r.status = 'supported'
  AND (type(r) IN $either_direction OR startNode(r) = a)
  AND {EDGE_TIME_FILTER}
RETURN i AS hop_index, r.relationship_id AS relationship_id
ORDER BY hop_index, relationship_id
""".strip()

SHADOW_QUERY = f"""
MATCH (news:Entity)
WHERE news.entity_id IN $news_ids
MATCH (traded:Entity {{entity_id: $traded_id}})
WHERE traded <> news
MATCH p = (news)-[:{_TRADE_PATTERN}*1..3]-(traded)
WHERE all(r IN relationships(p) WHERE r.status = 'supported' AND {EDGE_TIME_FILTER})
  AND {_PATH_DIRECTION}
  AND {_SIMPLE_PATH}
RETURN length(p) AS hops
ORDER BY hops
LIMIT 1
""".strip()

CANDIDATE_QUERY = f"""
MATCH (news:Entity)
WHERE news.entity_id IN $news_ids
MATCH p = (news)-[:{_TRADE_PATTERN}*1..3]-(other:Entity)
WHERE other.entity_id IN $interest_ids
  AND all(r IN relationships(p) WHERE r.status = 'supported' AND {EDGE_TIME_FILTER})
  AND {_PATH_DIRECTION}
  AND {_SIMPLE_PATH}
RETURN [n IN nodes(p) | n.tickers] AS tickers,
       [r IN relationships(p) | type(r)] AS rels,
       [r IN relationships(p) | r.relationship_id] AS relationship_ids,
       length(p) AS hops
ORDER BY hops, relationship_ids
LIMIT $limit
""".strip()


@dataclass(frozen=True)
class Hop:
    from_ticker: str
    rel: str
    to_ticker: str
    relationship_id: str | None = None


@dataclass(frozen=True)
class EntityMap:
    ids: dict[str, str]
    reason: str = ""


@dataclass(frozen=True)
class PathResult:
    ok: bool
    reason: str
    hops: tuple[Hop, ...]


@dataclass(frozen=True)
class ShadowResult:
    linked: bool
    blocks: bool
    reason: str


def _params(when: datetime, *, live: bool) -> dict[str, object]:
    return {
        "game_time": graph_time_param(when),
        "allow_null_valid_from": live,
        "either_direction": sorted(EITHER_DIRECTION),
    }


def _hop(raw: Hop | dict[str, object]) -> Hop:
    if isinstance(raw, Hop):
        return raw
    return Hop(
        from_ticker=str(raw["from"]),
        rel=str(raw["rel"]),
        to_ticker=str(raw["to"]),
        relationship_id=None if raw.get("relationship_id") is None else str(raw["relationship_id"]),
    )


def rationale_graph_path(hops: tuple[Hop, ...]) -> list[dict[str, str]]:
    """The JSON stored on the rationale. Each hop carries the matched edge id."""
    payload: list[dict[str, str]] = []
    for hop in hops:
        if not hop.relationship_id:
            raise ValueError("a validated hop has no relationship_id")
        payload.append(
            {
                "from": hop.from_ticker,
                "rel": hop.rel,
                "to": hop.to_ticker,
                "relationship_id": hop.relationship_id,
            }
        )
    return payload


def resolve_entities(tickers: list[str], cypher) -> EntityMap:
    """One query. More than one entity for a ticker fails the proposal."""
    ordered: list[str] = []
    seen: set[str] = set()
    for ticker in tickers:
        if not ticker or not str(ticker).strip():
            return EntityMap({}, "ticker is blank")
        if ticker not in seen:
            seen.add(ticker)
            ordered.append(ticker)
    if not ordered:
        return EntityMap({})
    rows = cypher(RESOLVE_QUERY, {"tickers": ordered})
    found: dict[str, set[str]] = {}
    for row in rows:
        found.setdefault(str(row["ticker"]), set()).add(str(row["entity_id"]))
    ids: dict[str, str] = {}
    for ticker in ordered:
        matches = found.get(ticker, set())
        if len(matches) > 1:
            return EntityMap({}, f"ticker maps to more than one entity: {ticker}")
        if len(matches) == 1:
            ids[ticker] = next(iter(matches))
    return EntityMap(ids)


def _shape(hops: tuple[Hop, ...], *, traded: str, news: set[str]) -> str:
    if not hops:
        return "graph path is empty"
    if len(hops) > MAX_HOPS:
        return "graph path is longer than 3 hops"
    visited: list[str] = []
    for index, hop in enumerate(hops):
        if hop.rel not in TRADE_TYPES:
            return f"hop type is not a trade path: {hop.rel}"
        if hop.from_ticker == hop.to_ticker:
            return "hop starts and ends at the same company"
        if index == 0 and hop.from_ticker not in news:
            return "path does not start at the news"
        if index > 0 and hop.from_ticker != hops[index - 1].to_ticker:
            return "path hops are not connected"
        if hop.from_ticker in visited:
            return "path visits a company twice"
        visited.append(hop.from_ticker)
    if hops[-1].to_ticker in visited:
        return "path visits a company twice"
    if hops[-1].to_ticker != traded:
        return "path does not end at the traded ticker"
    return ""


def _needs_entity(hops: tuple[Hop, ...], entities: dict[str, str]) -> str:
    names = [hop.from_ticker for hop in hops]
    names.append(hops[-1].to_ticker)
    for ticker in names:
        if ticker not in entities:
            return f"ticker has no entity: {ticker}"
    seen: list[str] = []
    for ticker in names:
        entity_id = entities[ticker]
        if entity_id in seen:
            return "path visits a company twice"
        seen.append(entity_id)
    return ""


def validate_path(
    hops: list[Hop | dict[str, object]],
    *,
    traded: str,
    news_tickers: set[str],
    entities: dict[str, str],
    when: datetime,
    live: bool,
    grounding: bool,
    cypher,
) -> PathResult:
    """Check a proposal. Shape is Python. Edges are one Cypher query."""
    parsed = tuple(_hop(hop) for hop in hops)
    if not grounding:
        return PathResult(True, "", parsed)
    # The traded ticker is the news itself: an empty path is a direct mention.
    # shadow_link treats that same case as linked and does not query.
    if not parsed:
        if traded in news_tickers:
            return PathResult(True, "", ())
        return PathResult(False, "graph path is empty", ())
    reason = _shape(parsed, traded=traded, news=news_tickers)
    if reason:
        return PathResult(False, reason, ())
    reason = _needs_entity(parsed, entities)
    if reason:
        return PathResult(False, reason, ())
    params = _params(when, live=live)
    params["hops"] = [
        {
            "from_id": entities[hop.from_ticker],
            "to_id": entities[hop.to_ticker],
            "rel": hop.rel,
        }
        for hop in parsed
    ]
    rows = cypher(PATH_QUERY, params)
    chosen: dict[int, str] = {}
    for row in rows:
        index = int(row["hop_index"])
        relationship_id = row.get("relationship_id")
        if relationship_id is None:
            continue
        text = str(relationship_id)
        current = chosen.get(index)
        if current is None or text < current:
            chosen[index] = text
    if set(chosen) != set(range(len(parsed))):
        return PathResult(False, "edge is not in the graph", ())
    stamped = tuple(
        Hop(hop.from_ticker, hop.rel, hop.to_ticker, chosen[index])
        for index, hop in enumerate(parsed)
    )
    return PathResult(True, "", stamped)


def interest_tickers(
    interests: list[str],
    *,
    universe: set[str],
    excluded: set[str],
    when: datetime,
    live: bool,
    cypher,
) -> set[str]:
    """Theme members plus one trade-path hop. Exclusions and the universe applied in Python."""
    if not interests:
        return set()
    params = _params(when, live=live)
    params["interests"] = list(interests)
    rows = cypher(INTEREST_QUERY, params)
    kept: set[str] = set()
    for row in rows:
        tickers = {str(ticker) for ticker in (row.get("tickers") or [])}
        if tickers & excluded:
            continue
        kept |= tickers & universe
    return kept


def candidate_paths(
    news_tickers: set[str],
    *,
    interest_ids: set[str],
    entities: dict[str, str],
    universe: set[str],
    when: datetime,
    live: bool,
    cypher,
    limit: int = CANDIDATE_LIMIT,
) -> list[tuple[Hop, ...]]:
    """Up to 15 paths, shortest first, each starting at a news company."""
    news_ids = [entities[ticker] for ticker in sorted(news_tickers) if ticker in entities]
    if not news_ids or not interest_ids:
        return []
    params = _params(when, live=live)
    params["news_ids"] = news_ids
    params["interest_ids"] = sorted(interest_ids)
    params["limit"] = limit
    rows = cypher(CANDIDATE_QUERY, params)
    paths: list[tuple[Hop, ...]] = []
    for row in rows:
        node_tickers = row["tickers"]
        rels = row["rels"]
        edge_ids = row["relationship_ids"]
        hops: list[Hop] = []
        for index, rel in enumerate(rels):
            left = _display_ticker(node_tickers[index], universe, news_tickers if index == 0 else set())
            right = _display_ticker(node_tickers[index + 1], universe, set())
            if left is None or right is None or edge_ids[index] is None:
                hops = []
                break
            hops.append(Hop(left, str(rel), right, str(edge_ids[index])))
        if hops:
            paths.append(tuple(hops))
    return paths


def shadow_link(
    traded: str,
    mentioned: set[str],
    *,
    entities: dict[str, str],
    when: datetime,
    live: bool,
    grounding: bool,
    cypher,
) -> ShadowResult:
    """Whether the news mentions the ticker or a company on a 1..3 hop trade path.

    Grounded agents block on a miss. Ungrounded agents only record it.
    """
    if traded in mentioned:
        return ShadowResult(True, False, "")
    news_ids = [entities[ticker] for ticker in sorted(mentioned) if ticker in entities]
    traded_id = entities.get(traded)
    if not news_ids or traded_id is None:
        linked = False
    else:
        params = _params(when, live=live)
        params["news_ids"] = news_ids
        params["traded_id"] = traded_id
        rows = cypher(SHADOW_QUERY, params)
        linked = bool(rows)
    if linked:
        return ShadowResult(True, False, "")
    blocks = grounding
    reason = "" if not blocks else "news is not linked to the traded ticker"
    return ShadowResult(False, blocks, reason)


def _display_ticker(tickers: list[object], universe: set[str], preferred: set[str]) -> str | None:
    names = [str(ticker) for ticker in tickers or []]
    for ticker in names:
        if ticker in preferred:
            return ticker
    universe_names = sorted(ticker for ticker in names if ticker in universe)
    if universe_names:
        return universe_names[0]
    return None
