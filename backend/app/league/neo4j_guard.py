"""Two Neo4j ports, two callers.

League path tests talk only to the disposable graph on port 7688.
``assert_league_neo4j_uri`` refuses the developer graph on 7687 and the
research graph-test container on 17687.

The live arena runner uses that developer graph. ``assert_dev_neo4j_uri``
requires port 7687 and refuses 7688.
"""

from __future__ import annotations

from urllib.parse import urlparse

_DEV_PORT = 7687
_LEAGUE_PORT = 7688
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class LeagueNeo4jRefused(RuntimeError):
    """The URI is not the league fixture graph."""


class ArenaGraphRefused(RuntimeError):
    """The live arena is not pointed at the seeded developer graph."""


_MIN_COMPANIES = 500
_COMPANY_COUNT = "MATCH (c:Company) RETURN count(c) AS n"
_EDGE_COUNT = (
    "MATCH ()-[r:SUPPLIES|CUSTOMER_OF|COMPETES_WITH|PARTNERED_WITH|INVESTED_IN]->() "
    "WHERE r.status = 'supported' "
    "RETURN count(r) AS n"
)


def assert_league_neo4j_uri(uri: str) -> str:
    raw = (uri or "").strip()
    if not raw:
        raise LeagueNeo4jRefused("League Neo4j tests require a URI, and it must be port 7688.")
    parsed = urlparse(raw)
    if parsed.scheme not in {"bolt", "bolt+s", "neo4j", "neo4j+s"}:
        raise LeagueNeo4jRefused(f"League Neo4j tests refuse scheme {parsed.scheme or 'empty'!r}.")
    host = (parsed.hostname or "").lower()
    port = parsed.port
    if host in _LOCAL_HOSTS and port == _DEV_PORT:
        raise LeagueNeo4jRefused(
            f"refusing developer Neo4j URI {raw!r}. League tests use bolt://127.0.0.1:7688."
        )
    if host not in _LOCAL_HOSTS or port != _LEAGUE_PORT:
        raise LeagueNeo4jRefused(
            f"refusing Neo4j URI {raw!r}. League tests use only localhost port 7688."
        )
    return raw


def assert_dev_neo4j_uri(uri: str) -> str:
    """The live arena uses the seeded developer graph on port 7687.

    Port 7688 is the disposable league fixture. This check is the live runner
    only. ``assert_league_neo4j_uri`` still refuses 7687.
    """
    raw = (uri or "").strip()
    if not raw:
        raise ArenaGraphRefused(
            "The live arena requires NEO4J_URI bolt://localhost:7687, the seeded dev graph."
        )
    parsed = urlparse(raw)
    if parsed.scheme not in {"bolt", "bolt+s", "neo4j", "neo4j+s"}:
        raise ArenaGraphRefused(
            f"The live arena refuses Neo4j scheme {parsed.scheme or 'empty'!r}. Use bolt://localhost:7687."
        )
    host = (parsed.hostname or "").lower()
    port = parsed.port
    if host not in _LOCAL_HOSTS or port != _DEV_PORT:
        raise ArenaGraphRefused(
            f"The live arena refuses Neo4j URI {raw!r}. It uses the seeded dev graph on "
            "bolt://localhost:7687. Port 7688 is the disposable test graph."
        )
    return raw


def require_seeded_graph(cypher) -> tuple[int, int]:
    """Company count at least 500 and at least one supported trade-path edge.

    ``cypher`` is ``(query, params) -> list[dict]``. A short graph raises
    before the caller makes a Massive request.
    """
    companies = int(cypher(_COMPANY_COUNT, {})[0]["n"])
    edges = int(cypher(_EDGE_COUNT, {})[0]["n"])
    if companies < _MIN_COMPANIES or edges <= 0:
        raise ArenaGraphRefused(
            f"The dev graph is not seeded: Company count is {companies} (need at least 500) "
            f"and supported trade-path edges are {edges} (need more than 0). "
            "The live run stops before any Massive request."
        )
    return companies, edges


def open_seeded_dev_graph(uri: str, open_cypher):
    """Open the dev graph and require the seed. The opener returns ``(driver, cypher)``.

    A refused URI or an empty graph closes nothing the opener has not opened,
    and does not call anything after this function.
    """
    checked = assert_dev_neo4j_uri(uri)
    driver, cypher = open_cypher(checked)
    try:
        require_seeded_graph(cypher)
    except Exception:
        close = getattr(driver, "close", None)
        if close is not None:
            close()
        raise
    return driver, cypher


# Neo4j 5 classifies UnknownPropertyKey as UNRECOGNIZED. Some stored edges
# have no valid_to, and the date filter reads r.valid_to. Driver 5.28 accepts
# notifications_disabled_categories on GraphDatabase.driver (stable since 5.7).
LEAGUE_DRIVER_NOTIFICATIONS = ("UNRECOGNIZED",)


def league_driver(uri: str, auth):
    """The arena driver. UNRECOGNIZED notifications are not returned."""
    from neo4j import GraphDatabase

    return GraphDatabase.driver(
        uri,
        auth=auth,
        notifications_disabled_categories=list(LEAGUE_DRIVER_NOTIFICATIONS),
    )
