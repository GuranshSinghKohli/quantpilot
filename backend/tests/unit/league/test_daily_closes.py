"""Grouped daily closes and the splits reference fetch. No network."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from app.league.market.daily_closes import (
    MassiveResponseError,
    completed_sessions,
    fetch_grouped_close,
    fetch_splits,
    grouped_path,
)
from app.league.sim.xnys import XNYSCalendar


class FakeClient:
    def __init__(self, pages: dict[str, dict]) -> None:
        self.pages = pages
        self.calls: list[tuple[str, dict | None]] = []

    def get_json(self, target, params=None, *, operation):
        del operation
        self.calls.append((target, params))
        if target not in self.pages:
            raise AssertionError(target)
        return self.pages[target], {}


def test_grouped_path_and_adjusted_false() -> None:
    day = date(2026, 11, 19)
    client = FakeClient(
        {
            grouped_path(day): {
                "status": "OK",
                "results": [
                    {"T": "QQA", "c": 10.5, "t": 1},
                    {"T": "OTHER", "c": 4, "t": 1},
                ],
            }
        }
    )
    rows, calls = fetch_grouped_close(client, day, {"QQA"}, base_url="https://api.massive.com")
    assert calls == 1
    assert client.calls[0][1]["adjusted"] == "false"
    assert rows == (rows[0],)
    assert rows[0].ticker == "QQA"
    assert rows[0].close == Decimal("10.5")
    assert rows[0].session_date == day


def test_adjusted_page_is_refused() -> None:
    day = date(2026, 11, 19)
    client = FakeClient({grouped_path(day): {"adjusted": True, "results": []}})
    with pytest.raises(MassiveResponseError, match="adjusted"):
        fetch_grouped_close(client, day, {"QQA"}, base_url="https://api.massive.com")


def test_splits_reference_fields_and_ambiguous_ratio() -> None:
    client = FakeClient(
        {
            "/v3/reference/splits": {
                "status": "OK",
                "results": [
                    {
                        "ticker": "QQA",
                        "execution_date": "2026-11-10",
                        "split_from": 1,
                        "split_to": 3,
                    },
                    {
                        "ticker": "QQB",
                        "execution_date": "2026-11-11",
                        "split_from": 1,
                        "split_to": 2,
                    },
                    {
                        "ticker": "QQB",
                        "execution_date": "2026-11-11",
                        "split_from": 1,
                        "split_to": 4,
                    },
                    {"ticker": "QQC", "execution_date": "2026-11-12"},
                ],
            }
        }
    )
    fetched = fetch_splits(
        client,
        date(2026, 11, 1),
        date(2026, 11, 19),
        {"QQA", "QQB", "QQC"},
        base_url="https://api.massive.com",
    )
    assert client.calls[0][0] == "/v3/reference/splits"
    assert fetched.calls == 1
    stored = {(row.ticker, row.execution_date, row.split_from, row.split_to) for row in fetched.rows}
    assert stored == {("QQA", date(2026, 11, 10), Decimal("1"), Decimal("3"))}
    assert fetched.ambiguous == frozenset({"QQB", "QQC"})


def test_completed_sessions_hide_a_session_that_has_not_closed() -> None:
    as_of = datetime(2026, 11, 20, 20, 30, tzinfo=timezone.utc)
    assert completed_sessions(XNYSCalendar(), as_of, 1) == (date(2026, 11, 19),)
