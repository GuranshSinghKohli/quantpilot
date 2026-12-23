"""Exercise missing services without touching any actual database or provider."""

import socket
import xml.etree.ElementTree as ET

import pytest
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError

from tests.unit.league import test_cycle, test_llm, test_massive_data
from tests.unit.league.ci import check_skips
from tests.unit.league.test_league_migration import DEFAULT_URL, _engine
from tests.unit.league.test_paths_neo4j import _require_neo4j


@pytest.mark.parametrize("ci,expected", [("true", pytest.fail.Exception), ("false", pytest.skip.Exception)])
def test_missing_services_fail_in_ci_only(monkeypatch, ci, expected):
    def postgres_down(self):
        raise OperationalError(None, None, ConnectionRefusedError())

    def neo4j_down(address, timeout):
        assert address == ("127.0.0.1", 7688)
        raise ConnectionRefusedError()

    monkeypatch.setenv("CI", ci)
    monkeypatch.setattr(Engine, "connect", postgres_down)
    monkeypatch.setattr(socket, "create_connection", neo4j_down)
    # Catch both outcomes so an accidental skip is an assertion failure, not a skipped test.
    outcomes = (pytest.fail.Exception, pytest.skip.Exception)
    with pytest.raises(outcomes, match="Postgres") as postgres:
        _engine(DEFAULT_URL)
    assert postgres.type is expected
    with pytest.raises(outcomes, match="Neo4j") as neo4j:
        _require_neo4j()
    assert neo4j.type is expected


_SMOKES = (
    test_cycle.test_live_smoke_one_agent_one_event_under_five_cents,
    test_cycle.test_local_ollama_smoke_one_agent_one_event,
    test_llm.test_live_smoke_one_structured_call,
    test_massive_data.test_live_smoke_one_aapl_session,
)


def _report(*skips):
    suite = ET.Element("testsuite", skipped=str(len(skips)))
    ET.SubElement(suite, "testcase", classname="league", name="passed")
    for smoke in skips:
        case = ET.SubElement(suite, "testcase", classname=smoke.__module__, name=smoke.__name__)
        ET.SubElement(case, "skipped")
    return suite


def test_only_four_distinct_live_smokes_may_skip():
    assert check_skips(_report()) == 0
    assert check_skips(_report(*_SMOKES)) == 4
    with pytest.raises(ValueError, match="Unexpected League skips"):
        check_skips(_report(_require_neo4j))
    with pytest.raises(ValueError, match="Unexpected League skips"):
        check_skips(_report(*_SMOKES, _SMOKES[0]))


def test_empty_or_inconsistent_skip_report_fails_closed():
    with pytest.raises(ValueError, match="Empty"):
        check_skips(ET.Element("testsuites"))
    report = _report()
    report.set("skipped", "5")
    with pytest.raises(ValueError, match="Inconsistent"):
        check_skips(report)
