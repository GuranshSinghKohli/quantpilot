"""League path tests talk only to the disposable graph on port 7688.

The developer graph is bolt://localhost:7687. The research graph-test
container is port 17687. Neither is a league fixture.
"""

from __future__ import annotations

from urllib.parse import urlparse

_DEV_PORT = 7687
_LEAGUE_PORT = 7688
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class LeagueNeo4jRefused(RuntimeError):
    """The URI is not the league fixture graph."""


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
