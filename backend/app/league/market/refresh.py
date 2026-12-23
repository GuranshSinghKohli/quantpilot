"""Daily close and split refresh.

A session's grouped close is requested only when :func:`eod_available` is
true: 00:30 ET on the next calendar day. The session close is not enough.
A date that already has a row is not requested again. Scheduled refreshes
always request splits for ``[today - lookback, today + lookahead]`` so an
announced ratio inside the forward window still lands. A replay can reuse
the day's completed split refresh independently of missing closes.

``required`` is the set of dates a replay cannot run without (the session
itself and its style-window closes). When every required date is already
stored, no grouped close is requested at all. A 403, an "end of day"
refusal, a grouped body whose status is not the documented complete value
``OK``, or a transport failure that outlived the client's retries (DNS,
reset, timeout) on any other date is logged, counted as
``skipped_not_available`` with that status, and does not abort the caller.
The same failure on a required date raises :class:`MarketDataUnavailable`
and the message names the date and the status. An auth failure still aborts.
The splits request covers one window. A network failure is optional only
if that window contains no required date.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app.league.config import LeagueSettings
from app.league.market.daily_closes import (
    eod_available,
    fetch_grouped_close,
    fetch_splits,
    session_is_stored,
    store_closes,
    store_splits,
)
from app.league.models import SplitStatus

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


def _network(exc: BaseException) -> bool:
    """A transport failure that outlived the client's retries: DNS, reset, timeout."""
    from app.pipeline.errors import RetryExhausted

    if isinstance(exc, RetryExhausted):
        return True
    try:
        import httpx
    except ImportError:  # pragma: no cover - httpx is a backend dependency
        httpx = None
    if httpx is not None and isinstance(exc, httpx.TransportError):
        return True
    return isinstance(exc, OSError)


def _network_label(exc: BaseException) -> str:
    last = getattr(exc, "last_error", None)
    return f"network:{type(last if isinstance(last, BaseException) else exc).__name__}"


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


def _splits_complete(session, universe: set[str], today: date) -> bool:
    count = session.scalar(
        select(func.count()).select_from(SplitStatus).where(
            SplitStatus.ticker.in_(universe), SplitStatus.status == "complete", SplitStatus.refreshed_on == today
        )
    )
    return count == len(universe)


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
    """Fetch missing closes and refresh splits unless today's replay already has them."""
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
    if needed and all(session_is_stored(session, day) for day in needed):
        cursor = start - timedelta(days=1)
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
                network = _network(exc)
                label = _network_label(exc) if network else _status_label(exc)
                if optional and (_unavailable(exc) or network):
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
    if needed is not None and _splits_complete(session, universe, today):
        return RefreshReport(
            close_calls=close_calls, split_calls=0, closes_inserted=inserted, close_dates=tuple(dates),
            skipped_not_available=skipped, skipped=tuple(skipped_rows),
        )
    split_calls = 0
    try:
        fetched = fetch_splits(client, start, end, universe, base_url=base_url)
    except Exception as exc:
        if not _network(exc):
            raise
        label = _network_label(exc)
        required_day = today if needed is None else max(
            (day for day in needed if start <= day <= end), default=None
        )
        if required_day is not None:
            raise MarketDataUnavailable(
                f"{required_day.isoformat()} is required (splits {start} to {end}) "
                f"and the provider status is {label}: {exc}"
            ) from exc
        # One window failed, not one request per execution date.
        skipped += 1
        skipped_rows.append((today, label))
        logger.warning("splits %s to %s skipped_not_available status=%s: %s", start, end, label, exc)
    else:
        split_calls = fetched.calls
        store_splits(session, fetched, tickers, refreshed_on=today)
        session.commit()
    return RefreshReport(
        close_calls=close_calls,
        split_calls=split_calls,
        closes_inserted=inserted,
        close_dates=tuple(dates),
        skipped_not_available=skipped,
        skipped=tuple(skipped_rows),
    )
