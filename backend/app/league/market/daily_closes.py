"""Unadjusted daily closes and split events.

Grouped daily is one request per session for the whole market:

``GET /v2/aggs/grouped/locale/us/market/stocks/{date}?adjusted=false&include_otc=false``

Stocks Basic includes it, end-of-day, with about two years of history and
5 stock REST requests per minute. ``results[].T`` is the ticker and
``results[].c`` is the close. ``results[].t`` is the end of the window on
this endpoint and is ignored. The stored date is the session that was asked for.

Splits come from the reference endpoint, which Stocks Basic includes
(two years of history, updated daily):

``GET /v3/reference/splits``

Fields used are ``ticker``, ``execution_date``, ``split_from``, and
``split_to``. ``GET /stocks/v1/splits`` is also on Stocks Basic, but its
``historical_adjustment_factor`` is cumulative through today, so a later
split would change an earlier game day. This module does not read that factor.

A page that comes back ``adjusted: true`` is refused. A split row missing
its ratio, or a second ratio for the same ticker and date, marks that ticker
``ambiguous`` and does not guess. Resume skips a session date that already
has a row. It still requests splits: a ticker that already has a status does
not mean a later execution date is loaded.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol, Sequence
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from app.league.config import LeagueSettings
from app.league.sim.calendar import MarketCalendar

_NY = ZoneInfo("America/New_York")
GROUPED = "/v2/aggs/grouped/locale/us/market/stocks/{day}"
SPLITS = "/v3/reference/splits"


class DailyClient(Protocol):
    def get_json(
        self,
        target: str,
        params: dict[str, Any] | None = None,
        *,
        operation: str,
    ) -> tuple[Any, Any]: ...


class MassiveResponseError(RuntimeError):
    """The provider body cannot be stored. No price was invented."""

    def __init__(
        self,
        message: str,
        *,
        provider_status: str | None = None,
        request_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.provider_status = provider_status
        self.request_id = request_id


@dataclass(frozen=True)
class CloseRow:
    ticker: str
    session_date: date
    close: Decimal


@dataclass(frozen=True)
class SplitRow:
    ticker: str
    execution_date: date
    split_from: Decimal
    split_to: Decimal


@dataclass(frozen=True)
class SplitFetch:
    rows: tuple[SplitRow, ...]
    ambiguous: frozenset[str]
    calls: int


def completed_sessions(calendar: MarketCalendar, as_of: datetime, count: int) -> tuple[date, ...]:
    """The last ``count`` sessions whose close is at or before ``as_of``."""
    if as_of.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    found: list[date] = []
    cursor = as_of.astimezone(_NY).date()
    while len(found) < count:
        bounds = calendar.session_bounds(cursor)
        if bounds is not None and bounds[1] <= as_of:
            found.append(cursor)
        cursor = date.fromordinal(cursor.toordinal() - 1)
    return tuple(reversed(found))


def eod_available(now: datetime, session_date: date, settings: LeagueSettings | None = None) -> bool:
    """True once New York time has reached 00:30 ET on the day after ``session_date``.

    Grouped closes, minute bars, and the session dates a backfill will request
    all use this function. A session that has already closed is not enough:
    Stocks Basic refuses that date until the next calendar day.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    desk = settings if settings is not None else LeagueSettings()
    ready_at = datetime(
        session_date.year,
        session_date.month,
        session_date.day,
        desk.REPLAY_START_HOUR_ET,
        desk.REPLAY_START_MINUTE_ET,
        tzinfo=_NY,
    ) + timedelta(days=1)
    return now >= ready_at


def ready_sessions(
    calendar: MarketCalendar,
    as_of: datetime,
    count: int,
    settings: LeagueSettings | None = None,
) -> tuple[date, ...]:
    """The last ``count`` sessions for which :func:`eod_available` is true."""
    if as_of.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    if count < 1:
        raise ValueError("count must be positive")
    found: list[date] = []
    cursor = as_of.astimezone(_NY).date()
    while len(found) < count:
        if calendar.session_bounds(cursor) is not None and eod_available(as_of, cursor, settings):
            found.append(cursor)
        cursor = date.fromordinal(cursor.toordinal() - 1)
    return tuple(reversed(found))


def sessions_before(
    calendar: MarketCalendar,
    before: date,
    count: int,
    now: datetime,
    settings: LeagueSettings | None = None,
) -> tuple[date, ...]:
    """The ``count`` sessions strictly before ``before``, oldest first.

    A date is kept only when :func:`eod_available` is true at ``now``, the
    same gate :func:`ready_sessions` uses.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if count < 1:
        raise ValueError("count must be positive")
    found: list[date] = []
    cursor = date.fromordinal(before.toordinal() - 1)
    while len(found) < count:
        if calendar.session_bounds(cursor) is not None and eod_available(now, cursor, settings):
            found.append(cursor)
        cursor = date.fromordinal(cursor.toordinal() - 1)
    return tuple(reversed(found))


@dataclass(frozen=True)
class BackfillPlan:
    sessions: tuple[date, ...]
    missing: tuple[date, ...]

    @property
    def planned_requests(self) -> int:
        """One grouped request per missing date, plus one splits request. Paging adds more."""
        return len(self.missing) + (1 if self.sessions else 0)


def plan_backfill(session, sessions: Sequence[date]) -> BackfillPlan:
    """Which dates still need a grouped request. This does not call the provider."""
    ordered = tuple(sessions)
    return BackfillPlan(ordered, tuple(day for day in ordered if not session_is_stored(session, day)))


def grouped_path(session_date: date) -> str:
    return GROUPED.format(day=session_date.isoformat())


def fetch_grouped_close(
    client: DailyClient,
    session_date: date,
    universe: set[str],
    *,
    base_url: str,
) -> tuple[tuple[CloseRow, ...], int]:
    """One grouped request. Follows ``next_url`` only on the same host."""
    target = grouped_path(session_date)
    params: dict[str, Any] | None = {"adjusted": "false", "include_otc": "false"}
    rows: list[CloseRow] = []
    calls = 0
    host = (urlsplit(base_url).hostname or "").lower()
    while target is not None:
        body, _headers = client.get_json(target, params, operation="league.grouped_daily")
        calls += 1
        page, nxt = _page(body)
        for raw in page:
            row = _close_from(raw, session_date, universe)
            if row is not None:
                rows.append(row)
        if nxt is not None and not _same_host(nxt, host):
            raise MassiveResponseError("next_url host does not match MARKET_BASE_URL")
        target = nxt
        params = None
    return tuple(rows), calls


def fetch_splits(
    client: DailyClient,
    start: date,
    end: date,
    universe: set[str],
    *,
    base_url: str,
) -> SplitFetch:
    """Reference splits in ``[start, end]``. Ambiguous tickers are named, not guessed."""
    target: str | None = SPLITS
    params: dict[str, Any] | None = {
        "execution_date.gte": start.isoformat(),
        "execution_date.lte": end.isoformat(),
        "limit": 1000,
        "order": "asc",
        "sort": "execution_date",
    }
    found: dict[tuple[str, date], SplitRow] = {}
    ambiguous: set[str] = set()
    calls = 0
    host = (urlsplit(base_url).hostname or "").lower()
    while target is not None:
        body, _headers = client.get_json(target, params, operation="league.splits")
        calls += 1
        page, nxt = _page(body)
        for raw in page:
            parsed = _split_from(raw, universe)
            if parsed is None:
                continue
            if parsed == "ambiguous":
                continue
            row, bad = parsed
            if bad:
                ambiguous.add(row)
                found = {key: value for key, value in found.items() if key[0] != row}
                continue
            key = (row.ticker, row.execution_date)
            previous = found.get(key)
            if previous is not None and (
                previous.split_from != row.split_from or previous.split_to != row.split_to
            ):
                ambiguous.add(row.ticker)
                del found[key]
                continue
            if row.ticker not in ambiguous:
                found[key] = row
        if nxt is not None and not _same_host(nxt, host):
            raise MassiveResponseError("next_url host does not match MARKET_BASE_URL")
        target = nxt
        params = None
    rows = tuple(row for row in found.values() if row.ticker not in ambiguous)
    return SplitFetch(rows=rows, ambiguous=frozenset(ambiguous), calls=calls)


def _split_from(raw: Any, universe: set[str]):
    if not isinstance(raw, dict):
        return None
    ticker = raw.get("ticker")
    if not isinstance(ticker, str) or ticker not in universe:
        if isinstance(ticker, str) and ticker in universe:
            return None
        return None
    if "split_from" not in raw or "split_to" not in raw or "execution_date" not in raw:
        return ticker, True
    try:
        execution = date.fromisoformat(str(raw["execution_date"]))
        split_from = Decimal(str(raw["split_from"]))
        split_to = Decimal(str(raw["split_to"]))
    except (ValueError, InvalidOperation):
        return ticker, True
    if split_from <= 0 or split_to <= 0:
        return ticker, True
    return SplitRow(ticker, execution, split_from, split_to), False


def session_is_stored(session, session_date: date) -> bool:
    from sqlalchemy import select

    from app.league.models import DailyClose

    found = session.scalar(
        select(DailyClose.session_date).where(DailyClose.session_date == session_date).limit(1)
    )
    return found is not None


def store_closes(session, rows: Sequence[CloseRow], *, feed: str = "massive") -> int:
    """Insert closes. A date already stored is the caller's skip, not a second scale."""
    from app.league.models import DailyClose

    wrote = 0
    for row in rows:
        session.add(
            DailyClose(ticker=row.ticker, session_date=row.session_date, c=row.close, feed=feed)
        )
        wrote += 1
    return wrote


def store_splits(session, fetched: SplitFetch, tickers: Sequence[str], *, refreshed_on: date | None = None) -> None:
    """Write ratios and a status for every requested ticker. Ambiguous stores no ratio."""
    from decimal import Decimal as _Decimal

    from sqlalchemy import select

    from app.league.models import Split, SplitStatus

    for row in fetched.rows:
        existing = session.scalar(
            select(Split).where(
                Split.ticker == row.ticker,
                Split.execution_date == row.execution_date,
            )
        )
        if existing is None:
            session.add(
                Split(
                    ticker=row.ticker,
                    execution_date=row.execution_date,
                    split_from=row.split_from,
                    split_to=row.split_to,
                )
            )
            continue
        if existing.split_from != row.split_from or existing.split_to != row.split_to:
            session.delete(existing)
            _mark(session, row.ticker, "ambiguous")
    for ticker in fetched.ambiguous:
        for existing in session.scalars(select(Split).where(Split.ticker == ticker)).all():
            session.delete(existing)
        _mark(session, ticker, "ambiguous")
    for ticker in tickers:
        current = session.get(SplitStatus, ticker)
        if current is not None and current.status == "ambiguous":
            continue
        if ticker in fetched.ambiguous:
            continue
        _mark(session, ticker, "complete", refreshed_on=refreshed_on)
    del _Decimal


def _mark(session, ticker: str, status: str, *, refreshed_on: date | None = None) -> None:
    from app.league.models import SplitStatus

    current = session.get(SplitStatus, ticker)
    if current is None:
        session.add(SplitStatus(ticker=ticker, status=status, refreshed_on=refreshed_on))
        return
    current.status = status
    current.refreshed_on = refreshed_on


def _close_from(raw: Any, session_date: date, universe: set[str]) -> CloseRow | None:
    if not isinstance(raw, dict):
        return None
    ticker = raw.get("T")
    if not isinstance(ticker, str) or ticker not in universe:
        return None
    try:
        close = Decimal(str(raw["c"]))
    except (KeyError, InvalidOperation):
        return None
    if close <= 0:
        return None
    return CloseRow(ticker, session_date, close)


# Grouped daily is complete for a date only when status is OK.
# https://massive.com/docs/rest/stocks/aggregates/daily-market-summary
# DELAYED means the bars were served delayed (the current day on a delayed
# plan), not a finished close. A range that ends before the current day
# returns OK.
# https://massive.com/knowledge-base/article/how-quickly-can-i-access-massives-market-date
_COMPLETE_STATUS = "OK"


def _provider_status(body: dict[str, Any]) -> str:
    raw = body.get("status")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return "missing"


def _request_id(body: dict[str, Any]) -> str | None:
    raw = body.get("request_id")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


def _page(body: Any) -> tuple[list[Any], str | None]:
    if not isinstance(body, dict):
        raise MassiveResponseError("response is not a JSON object")
    if body.get("adjusted") is True:
        raise MassiveResponseError("Massive returned adjusted prices; refusing to store them")
    status = _provider_status(body)
    request_id = _request_id(body)
    if status != _COMPLETE_STATUS:
        detail = f"provider status is {status}"
        if request_id is not None:
            detail = f"{detail} request_id={request_id}"
        raise MassiveResponseError(
            detail, provider_status=status, request_id=request_id
        )
    results = body.get("results")
    if results is None:
        results = []
    if not isinstance(results, list):
        raise MassiveResponseError("`results` is not a list")
    nxt = body.get("next_url")
    if nxt is None or nxt == "":
        return results, None
    if not isinstance(nxt, str):
        raise MassiveResponseError("next_url is not a string")
    return results, nxt


def _same_host(url: str, expected_host: str) -> bool:
    if url.startswith("/") and not url.startswith("//"):
        return True
    return (urlsplit(url).hostname or "").lower() == expected_host and bool(expected_host)
