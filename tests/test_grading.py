from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from oncall.evidence import check
from oncall.models import Report, Truth
from oncall.scoring import grade, stable_share, wilson
from oncall.server import Session, read_log
from oncall.taxonomy import FAULT_MEANING, Component, Fault
from oncall.telemetry import Recording

TRUTH = Truth(
    incident_id="t1", verdict="incident", fault=Fault.LOCK_CONTENTION,
    components=[Component.LEDGER, Component.POSTGRES],
    injected_at=datetime(2026, 12, 23, 20, 20, tzinfo=UTC), split="dev", decisive=["cnpg_backends_waiting"],
)  # fmt: skip


def answer(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "verdict": "incident", "component": "ledger", "fault": "lock_contention", "confidence": 0.9, "summary": "locks",
        "evidence": [{"query_id": "q1", "quote": "20:20:00=42", "shows": "sessions wait"}],
    }  # fmt: skip
    return base | changes


@pytest.fixture
def session(recording: Recording, tmp_path: Path) -> Session:
    s = Session(recording, tmp_path / "log.json", verify=True)
    s.call("metrics_query", promql="cnpg_backends_waiting_total", start=None, end=None)
    return s


def score(session: Session, raw: dict[str, Any], truth: Truth = TRUTH):
    report = Report.model_validate(raw)
    return grade(report, check(report, session.log.calls, session.recording), truth)


def test_right_answer_with_the_deciding_signal_is_proven(session: Session) -> None:
    s = score(session, answer())
    assert s.correct and s.proven and not s.confidently_wrong


def test_right_answer_with_an_invented_quote_is_correct_but_not_proven(session: Session) -> None:
    s = score(session, answer(evidence=[{"query_id": "q1", "quote": "20:20:00=99", "shows": "x"}]))
    assert s.correct and not s.proven and s.evidence_ok == 0


def test_right_answer_from_a_side_signal_is_not_proven(session: Session) -> None:
    session.call("changes")
    s = score(session, answer(evidence=[{"query_id": "q2", "quote": "LOG_LEVEL set", "shows": "x"}]))
    assert s.correct and not s.proven and s.evidence_ok == 1


def test_wrong_answers(session: Session) -> None:
    assert score(session, answer(fault="pool_exhausted")).confidently_wrong
    assert not score(session, answer(fault="pool_exhausted", confidence=0.4)).confidently_wrong
    unknown = answer(verdict="unknown", component=None, fault=None, confidence=0.9)
    assert not score(session, unknown).confidently_wrong
    assert not grade(None, [], TRUTH).correct


def test_quiet_case(session: Session) -> None:
    quiet = Truth(incident_id="t1", verdict="no_incident", split="dev")
    assert score(session, answer(), quiet).false_alarm
    assert score(session, answer(verdict="no_incident", component=None, fault=None), quiet).proven


def test_incident_needs_component_fault_and_evidence() -> None:
    cases: list[dict[str, Any]] = [{"fault": None}, {"evidence": []}, {"verdict": "no_incident"}, {"extra": 1}]
    for broken in cases:
        with pytest.raises(ValidationError):
            Report.model_validate(answer(**broken))


def test_bad_evidence_goes_back_to_the_agent(session: Session, tmp_path: Path) -> None:
    bad = answer(evidence=[{"query_id": "q7", "quote": "20:20:00=42", "shows": "x"}])
    assert "no such tool call" in session.submit(bad)
    assert session.submit(answer()).startswith("Accepted")
    log = read_log(tmp_path / "log.json")
    assert log.report is not None and log.submissions == 2 and len(log.rejected) == 1


def test_without_verification_the_first_valid_report_stands(recording: Recording, tmp_path: Path) -> None:
    s = Session(recording, tmp_path / "log.json", verify=False)
    assert s.submit(answer()).startswith("Accepted")


def test_statistics() -> None:
    low, high = wilson(18, 18)
    assert 0.80 < low < 0.85 and high == 1.0
    assert stable_share([("a", True), ("a", True), ("b", True), ("b", False)]) == (1, 2)


def test_every_fault_is_explained() -> None:
    assert set(FAULT_MEANING) == set(Fault)
