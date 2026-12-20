"""Trade-path instants are two exact strings, or null.

Cypher compares those strings. A value that is anything else is refused
here, before a comparison. Date-only means the start of that UTC day.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_INSTANT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00$")


class GraphDateError(ValueError):
    """The value is not a graph instant, so it is not compared as a string."""


def require_graph_instant(value: str) -> str:
    if _DATE.fullmatch(value) or _INSTANT.fullmatch(value):
        return value
    raise GraphDateError(
        "not YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS+00:00; not comparing it as a string"
    )


def as_graph_instant(value: datetime | str | None) -> str | None:
    """Normalize one stored instant. None stays None. Anything else must match."""
    if value is None:
        return None
    if isinstance(value, str):
        return require_graph_instant(value)
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise GraphDateError("naive datetime; not comparing it as a string")
        if value.microsecond:
            raise GraphDateError("microseconds; not comparing it as a string")
        text = value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
        return require_graph_instant(text)
    raise GraphDateError(
        f"unsupported {type(value).__name__}; not comparing it as a string"
    )


def graph_time_param(when: datetime) -> str:
    """The game-time parameter. Same form as a stored timestamp, never date-only."""
    if not isinstance(when, datetime):
        raise GraphDateError("game time is not a datetime; not comparing it as a string")
    text = as_graph_instant(when)
    if text is None or not _INSTANT.fullmatch(text):
        raise GraphDateError("game time is not YYYY-MM-DDTHH:MM:SS+00:00")
    return text
