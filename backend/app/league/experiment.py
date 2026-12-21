"""Experiment labels shared by the read-only Lab API and replay tools."""

import re

_EXPERIMENT_ID = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")


def require_experiment_id(value: str) -> str:
    """One label such as ``local-2026-11-27`` or ``cloud-pilot``. ``legacy`` is the backfill."""
    if not isinstance(value, str) or _EXPERIMENT_ID.fullmatch(value) is None:
        raise ValueError(
            "experiment id must be 1-64 characters: lowercase letters, digits, and hyphens"
        )
    return value
