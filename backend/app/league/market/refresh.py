"""Daily close and split refresh.

Closes cover completed sessions in ``[today - lookback, today]``. A session
that already has a row is not requested again. Splits cover
``[today - lookback, today + lookahead]`` on every call. A ticker that already
has ``split_status`` does not suppress that request: a split announced inside
the forward window has to land.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.league.config import LeagueSettings
from app.league.market.daily_closes import (
    fetch_grouped_close,
    fetch_splits,
    session_is_stored,
    store_closes,
    store_splits,
)

_NY = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class RefreshReport:
    close_calls: int
    split_calls: int
    closes_inserted: int
    close_dates: tuple[date, ...]


def split_window(today: date, settings: LeagueSettings) -> tuple[date, date]:
    start = today - timedelta(days=settings.SPLIT_LOOKBACK_DAYS)
    end = today + timedelta(days=settings.SPLIT_LOOKAHEAD_DAYS)
    return start, end


def refresh_market(
    session,
    client,
    tickers: tuple[str, ...] | list[str],
    as_of: datetime,
    calendar,
    *,
    base_url: str,
    settings: LeagueSettings | None = None,
) -> RefreshReport:
    """Fetch missing closes and always refresh splits. The caller passes ``as_of``."""
    if as_of.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    desk = settings if settings is not None else LeagueSettings()
    today = as_of.astimezone(_NY).date()
    start, end = split_window(today, desk)
    universe = set(tickers)
    close_calls = 0
    inserted = 0
    dates: list[date] = []
    cursor = today
    while cursor >= start:
        bounds = calendar.session_bounds(cursor)
        if bounds is not None and bounds[1] <= as_of and not session_is_stored(session, cursor):
            rows, used = fetch_grouped_close(client, cursor, universe, base_url=base_url)
            close_calls += used
            inserted += store_closes(session, rows)
            session.commit()
            dates.append(cursor)
        cursor -= timedelta(days=1)
    fetched = fetch_splits(client, start, end, universe, base_url=base_url)
    store_splits(session, fetched, tickers)
    session.commit()
    return RefreshReport(
        close_calls=close_calls,
        split_calls=fetched.calls,
        closes_inserted=inserted,
        close_dates=tuple(dates),
    )
