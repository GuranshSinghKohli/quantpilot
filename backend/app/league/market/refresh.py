"""Daily close and split refresh.

A session's grouped close is requested only when :func:`eod_available` is
true: 00:30 ET on the next calendar day. The session close is not enough.
A date that already has a row is not requested again. Splits cover
``[today - lookback, today + lookahead]`` on every call so an announced
ratio inside the forward window still lands. A ticker that already has
``split_status`` does not suppress that request.

``required`` is the set of dates a replay cannot run without (the session
itself and its style-window closes). A 403, an "end of day" refusal, or a
grouped body whose status is not the documented complete value ``OK`` on
any other date is logged, counted as ``skipped_not_available`` with that
status, and does not abort the caller. The same response on a required
date raises :class:`MarketDataUnavailable` and the message names the date
and the status. An auth failure or a transport failure still aborts.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.league.config import LeagueSettings
from app.league.market.daily_closes import (
    eod_available,
    fetch_grouped_close,
    fetch_splits,
    session_is_stored,
    store_closes,
    store_splits,
)

logger = logging.getLogger(__name__)

_NY = ZoneInfo("America/New_York")


class MarketDataUnavailable(RuntimeError):
    """A close this run needs was refused. No price was invented."""


@dataclass(frozen=True)
class RefreshReport:
    close_calls: int
    split_calls: int
    closes_inserted: int
    close_dates: tuple[date, ...]
    skipped_not_available: int = 0
    skipped: tuple[tuple[date, str], ...] = ()


def _early_data(exc: BaseException) -> bool:
    """Massive 403 ``today's data before end of day``, or the same words."""
    status = getattr(exc, "status", None)
    if status == 403:
        return True
    text = str(exc).lower()
    return "end of day" in text


def _unavailable(exc: BaseException) -> bool:
    """End-of-day refusal, or a body status the docs do not call complete."""
    if _early_data(exc):
        return True
    provider_status = getattr(exc, "provider_status", None)
    return isinstance(provider_status, str) and bool(provider_status)


def _status_label(exc: BaseException) -> str:
    provider_status = getattr(exc, "provider_status", None)
    if isinstance(provider_status, str) and provider_status:
        return provider_status
    status = getattr(exc, "status", None)
    if status is not None:
        return str(status)
    return "unavailable"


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
    required: frozenset[date] | set[date] | None = None,
) -> RefreshReport:
    """Fetch missing closes and always refresh splits. The caller passes ``as_of``."""
    if as_of.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    desk = settings if settings is not None else LeagueSettings()
    today = as_of.astimezone(_NY).date()
    start, end = split_window(today, desk)
    universe = set(tickers)
    needed = None if required is None else frozenset(required)
    close_calls = 0
    inserted = 0
    skipped = 0
    dates: list[date] = []
    cursor = today
    skipped_rows: list[tuple[date, str]] = []
    while cursor >= start:
        if (
            calendar.session_bounds(cursor) is not None
            and eod_available(as_of, cursor, desk)
            and not session_is_stored(session, cursor)
        ):
            try:
                rows, used = fetch_grouped_close(client, cursor, universe, base_url=base_url)
            except Exception as exc:
                optional = needed is not None and cursor not in needed
                label = _status_label(exc)
                if optional and _unavailable(exc):
                    skipped += 1
                    skipped_rows.append((cursor, label))
                    logger.warning(
                        "grouped close %s skipped_not_available status=%s: %s",
                        cursor.isoformat(),
                        label,
                        exc,
                    )
                elif needed is None or cursor in needed:
                    role = (
                        "the session or a style-window close"
                        if needed is not None
                        else "the refresh asked for this date"
                    )
                    raise MarketDataUnavailable(
                        f"{cursor.isoformat()} is required ({role}) and the provider status is {label}: {exc}"
                    ) from exc
                else:
                    raise
            else:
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
        skipped_not_available=skipped,
        skipped=tuple(skipped_rows),
    )
