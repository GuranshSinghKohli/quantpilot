"""CI policy for League services and pytest's JUnit report."""

import os
import sys
import xml.etree.ElementTree as ET
from typing import NoReturn

import pytest

_LIVE_SMOKES = {
    "tests.unit.league.test_cycle.test_live_smoke_one_agent_one_event_under_five_cents",
    "tests.unit.league.test_cycle.test_local_ollama_smoke_one_agent_one_event",
    "tests.unit.league.test_llm.test_live_smoke_one_structured_call",
    "tests.unit.league.test_massive_data.test_live_smoke_one_aapl_session",
}


def in_ci() -> bool:
    return os.getenv("CI", "").strip().lower() in {"1", "true"}


def missing_service(reason: str) -> NoReturn:
    if in_ci():
        pytest.fail(reason)
    pytest.skip(reason)


def check_skips(report: ET.Element) -> int:
    """Check individual cases, not just the total: a missing service is never optional."""
    cases = list(report.iter("testcase"))
    if not cases:
        raise ValueError("Empty League test report")
    skipped = [
        f"{case.attrib['classname']}.{case.attrib['name']}"
        for case in cases
        if case.find("skipped") is not None
    ]
    reported = sum(int(suite.attrib["skipped"]) for suite in report.iter("testsuite"))
    if reported != len(skipped):
        raise ValueError("Inconsistent League skip count")
    if len(skipped) > 4 or len(set(skipped)) != len(skipped) or not set(skipped) <= _LIVE_SMOKES:
        raise ValueError(f"Unexpected League skips ({len(skipped)}): {skipped}")
    return len(skipped)


if __name__ == "__main__":
    count = check_skips(ET.parse(sys.argv[1]).getroot())
    print(f"League: {count} of 4 allowed live smokes skipped")
