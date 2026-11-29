"""Style-return windows on unadjusted daily closes.

A close on a session date is already the post-split price when a split's
execution date is that session. Older closes are multiplied by
``split_from / split_to`` for every split whose execution date is after that
close, on or before the newest close in the series, and on or before the
game-time session date. A split after the game-time session date is ignored.

``adjusted=true`` series are not used. A split between two partial fetches
would mix scales in one stored series. The ratio is applied here, per window.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Sequence

from app.league.sim.calendar import MarketCalendar


def session_closed(calendar: MarketCalendar, session_date: date, game_time: datetime) -> bool:
    """True when that session's close instant is at or before game_time."""
    bounds = calendar.session_bounds(session_date)
    if bounds is None:
        return False
    return bounds[1] <= game_time


def adjusted_closes(
    rows: Sequence[tuple[date, Decimal]],
    splits: Sequence[tuple[date, Decimal, Decimal]],
    *,
    game_day: date,
) -> list[Decimal] | None:
    """Closes on the newest session's share basis.

    ``rows`` are ``(session_date, unadjusted close)`` ascending. ``splits`` are
    ``(execution_date, split_from, split_to)``. Returns None when a split that
    falls inside the series has a ratio that is not a positive decimal.
    """
    if not rows:
        return []
    ordered = sorted(rows, key=lambda item: item[0])
    newest = ordered[-1][0]
    adjusted: list[Decimal] = []
    for session_date, close in ordered:
        if close <= 0:
            return None
        factor = Decimal("1")
        for execution_date, split_from, split_to in splits:
            if not (session_date < execution_date <= newest and execution_date <= game_day):
                continue
            if (
                not isinstance(split_from, Decimal)
                or not isinstance(split_to, Decimal)
                or split_from <= 0
                or split_to <= 0
            ):
                return None
            factor *= split_from / split_to
        adjusted.append(close * factor)
    return adjusted
