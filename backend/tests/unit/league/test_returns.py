"""Split-adjusted style returns. Unadjusted closes stay stored as traded."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from hypothesis import given, settings
from hypothesis import strategies as st

from app.league.returns import adjusted_closes

DAY = date(2026, 11, 2)


def _days(n: int) -> list[date]:
    return [date.fromordinal(DAY.toordinal() + offset) for offset in range(n)]


def test_three_for_one_adjusts_only_the_older_close() -> None:
    days = _days(21)
    rows = [(day, Decimal("300") if day == days[0] else Decimal("100")) for day in days]
    splits = [(days[10], Decimal("1"), Decimal("3"))]
    series = adjusted_closes(rows, splits, game_day=days[-1])
    assert series is not None
    assert series[-1] == Decimal("100")
    assert abs(series[-1] / series[0] - 1) < Decimal("1e-20")


def test_split_after_the_game_day_is_ignored() -> None:
    days = _days(21)
    rows = [(day, Decimal("300") if day == days[0] else Decimal("100")) for day in days]
    future = date(2026, 12, 1)
    series = adjusted_closes(rows, [(future, Decimal("1"), Decimal("3"))], game_day=days[-1])
    assert series is not None
    assert series[0] == Decimal("300")
    assert series[-1] / series[-21] - 1 < 0


def test_non_positive_ratio_is_unavailable() -> None:
    days = _days(4)
    rows = [(day, Decimal("10")) for day in days]
    assert adjusted_closes(rows, [(days[1], Decimal("0"), Decimal("2"))], game_day=days[-1]) is None


@settings(deadline=None, derandomize=True)
@given(
    older=st.decimals(min_value=Decimal("1"), max_value=Decimal("500"), places=2),
    newest=st.decimals(min_value=Decimal("1"), max_value=Decimal("500"), places=2),
    split_to=st.integers(min_value=2, max_value=10),
)
def test_window_factor_is_split_from_over_split_to(older: Decimal, newest: Decimal, split_to: int) -> None:
    days = _days(5)
    rows = [(days[0], older)] + [(day, newest) for day in days[1:]]
    ratio = Decimal(1) / Decimal(split_to)
    series = adjusted_closes(rows, [(days[2], Decimal("1"), Decimal(split_to))], game_day=days[-1])
    assert series is not None
    assert series[0] == older * ratio
    assert series[-1] == newest
    later = adjusted_closes(rows, [(date(2027, 1, 1), Decimal("1"), Decimal(split_to))], game_day=days[-1])
    assert later is not None
    assert later[0] == older
