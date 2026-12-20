"""Universe builder. A saved Wikipedia page and a fake Massive client. No network."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from app.league.universe import load_universe
from app.league.universe_build import (
    ETF_TICKERS,
    UniverseAuthStopped,
    UniverseCheckStopped,
    WikipediaTableMissing,
    build_universe,
    normalize_ticker,
)
from app.pipeline.sources.http import PermanentSourceError, SourceFailure

_HTML = Path(__file__).resolve().parents[2] / "fixtures" / "sp500_wikipedia.html"
_SCRIPT = Path(__file__).resolve().parents[4] / "scripts" / "build_universe.py"


class FakeReference:
    def __init__(self, fail_status: int | None = None, fail_on: str | None = None) -> None:
        self.calls: list[str] = []
        self.fail_status = fail_status
        self.fail_on = fail_on

    def get_json(self, target, params, operation):
        ticker = target.rsplit("/", 1)[-1]
        self.calls.append(target)
        if self.fail_status is not None and (self.fail_on is None or ticker == self.fail_on):
            raise PermanentSourceError(
                SourceFailure.AUTH if self.fail_status in (401, 403) else SourceFailure.INVALID_REQUEST,
                f"HTTP {self.fail_status}",
                provider="massive",
                status=self.fail_status,
                fatal_for_run=self.fail_status in (401, 403),
            )
        return _body(ticker), {}


def _body(ticker: str) -> dict:
    if ticker == "DEAD":
        results = {"active": False, "locale": "us", "market": "stocks", "type": "CS", "name": "Inactive Co"}
    elif ticker == "ZZZZ":
        results = {"active": True, "locale": "ca", "market": "stocks", "type": "CS", "name": "Foreign Co"}
    elif ticker == "WARR":
        results = {"active": True, "locale": "us", "market": "stocks", "type": "WARRANT", "name": "Warrant Co"}
    elif ticker == "GONE":
        raise PermanentSourceError(
            SourceFailure.INVALID_REQUEST,
            "HTTP 404",
            provider="massive",
            status=404,
        )
    elif ticker == "NOAC":
        results = {"locale": "us", "market": "stocks", "type": "CS", "name": "No Active Field"}
    elif ticker == "SPY":
        results = {
            "active": True,
            "locale": "us",
            "market": "stocks",
            "type": "ETF",
            "name": "SPDR S&P 500 ETF Trust",
        }
    elif ticker in ETF_TICKERS:
        results = {"active": True, "locale": "us", "market": "stocks", "type": "ETF", "name": f"ETF {ticker}"}
    else:
        results = {"active": True, "locale": "us", "market": "stocks", "type": "CS", "name": "Ignored Massive Name"}
    return {"results": results}


def test_hyphen_class_share_is_a_dot_before_the_request(tmp_path) -> None:
    assert normalize_ticker("BRK-B") == "BRK.B"
    client = FakeReference()
    output = tmp_path / "universe.csv"
    result = build_universe(
        source=_HTML, client=client, output=output, cache_path=tmp_path / "cache.json"
    )
    assert "/v3/reference/tickers/BRK.B" in client.calls
    assert all("BRK-B" not in path for path in client.calls)
    universe = load_universe(output)
    listing = universe.get("BRK.B")
    assert listing.name == "Berkshire Hathaway"
    assert listing.sector == "Financials"
    assert listing.market_cap is None
    assert result.kept == universe.listings.__len__()


def test_inactive_non_us_other_type_missing_and_missing_active_are_dropped(tmp_path) -> None:
    client = FakeReference()
    output = tmp_path / "universe.csv"
    result = build_universe(
        source=_HTML, client=client, output=output, cache_path=tmp_path / "cache.json"
    )
    reasons = dict(result.dropped)
    assert reasons["inactive"] == 1
    assert reasons["non_us"] == 1
    assert reasons["other_type"] == 1
    assert reasons["not_found"] == 1
    assert reasons["missing_active"] == 1
    assert reasons["invalid_ticker"] == 1
    text = output.read_text(encoding="utf-8")
    for ticker in ("DEAD", "ZZZZ", "WARR", "GONE", "NOAC", "BAD!"):
        assert ticker not in text
    spy = load_universe(output).get("SPY")
    assert spy.name == "SPDR S&P 500 ETF Trust"
    assert spy.sector == "ETF"
    for listing in load_universe(output).listings:
        assert listing.market_cap is None


def test_missing_wikipedia_table_writes_nothing(tmp_path) -> None:
    html = tmp_path / "empty.html"
    html.write_text("<table><tr><th>Foo</th></tr><tr><td>1</td></tr></table>", encoding="utf-8")
    output = tmp_path / "universe.csv"
    client = FakeReference()
    with pytest.raises(WikipediaTableMissing):
        build_universe(source=html, client=client, output=output, cache_path=tmp_path / "cache.json")
    assert client.calls == []
    assert not output.exists()


def test_two_matching_tables_are_not_guessed(tmp_path) -> None:
    html = tmp_path / "two.html"
    row = "<tr><th>Symbol</th><th>Security</th><th>GICS Sector</th></tr><tr><td>AAPL</td><td>Apple</td><td>Information Technology</td></tr>"
    html.write_text(f"<table>{row}</table><table>{row}</table>", encoding="utf-8")
    output = tmp_path / "universe.csv"
    with pytest.raises(WikipediaTableMissing, match="2 matches"):
        build_universe(
            source=html, client=FakeReference(), output=output, cache_path=tmp_path / "cache.json"
        )
    assert not output.exists()


def test_auth_failure_writes_no_file_and_stops(tmp_path) -> None:
    output = tmp_path / "universe.csv"
    client = FakeReference(fail_status=401)
    with pytest.raises(UniverseAuthStopped):
        build_universe(source=_HTML, client=client, output=output, cache_path=tmp_path / "cache.json")
    assert client.calls == ["/v3/reference/tickers/BRK.B"]
    assert not output.exists()


def test_resume_does_not_repeat_calls(tmp_path) -> None:
    cache = tmp_path / "cache.json"
    output = tmp_path / "universe.csv"
    first = FakeReference()
    with pytest.raises(UniverseCheckStopped):
        build_universe(source=_HTML, client=first, output=output, cache_path=cache, stop_after=2)
    assert not output.exists()
    stored = json.loads(cache.read_text(encoding="utf-8"))
    assert set(stored) == {"BRK.B", "AAPL"}
    second = FakeReference()
    build_universe(source=_HTML, client=second, output=output, cache_path=cache)
    assert "/v3/reference/tickers/BRK.B" not in second.calls
    assert "/v3/reference/tickers/AAPL" not in second.calls
    assert output.is_file()
    assert load_universe(output).get("AAPL").name == "Apple Inc."


def test_wikipedia_url_is_fetched_then_parsed_by_read_html(monkeypatch, tmp_path) -> None:
    """No network. urlopen is replaced. pandas.read_html still parses the bytes."""
    import urllib.request

    seen: dict[str, str] = {}

    class _Body:
        def read(self) -> bytes:
            return _HTML.read_bytes()

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> bool:
            return False

    def urlopen(request, timeout=0):
        seen["agent"] = request.get_header("User-agent")
        seen["url"] = request.full_url
        return _Body()

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    output = tmp_path / "universe.csv"
    build_universe(
        source="https://en.wikipedia.org/wiki/List_of_S%26P_500_companies",
        client=FakeReference(),
        output=output,
        cache_path=tmp_path / "cache.json",
    )
    assert seen["url"].startswith("https://en.wikipedia.org/")
    assert "QuantPilotLeague" in seen["agent"]
    assert load_universe(output).get("BRK.B").ticker == "BRK.B"


def test_empty_key_makes_zero_requests(monkeypatch, capsys, tmp_path) -> None:
    spec = importlib.util.spec_from_file_location("build_universe_under_test", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    secret = "do-not-print-this-key"

    class _Key:
        def get_secret_value(self) -> str:
            return ""

    class _Settings:
        MARKET_API_KEY = _Key()
        MARKET_BASE_URL = "https://api.massive.com"
        MARKET_REQUESTS_PER_MINUTE = 5
        SOURCE_TIMEOUT_SECONDS = 5
        SOURCE_MAX_RETRY_AFTER_SECONDS = 60
        unused_secret = secret

        @staticmethod
        def retry_policy():
            raise AssertionError("request")

    def explode(*_args, **_kwargs):
        raise AssertionError("request")

    monkeypatch.setattr(module, "get_settings", lambda: _Settings())
    monkeypatch.setattr(module, "build_universe", explode)
    import pandas as pd

    monkeypatch.setattr(pd, "read_html", explode)
    code = module.main(
        ["--output", str(tmp_path / "universe.csv"), "--cache", str(tmp_path / "cache.json"), "--html", str(_HTML)]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert captured.err == "MARKET_API_KEY is not set\n"
    assert secret not in captured.out
    assert secret not in captured.err
    assert not (tmp_path / "universe.csv").exists()
