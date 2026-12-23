"""Grades a report against the injected fault. Pure code: enum equality, re-run evidence, no judge model."""

import math
from collections import defaultdict
from collections.abc import Iterable

from pydantic import BaseModel

from oncall.evidence import Checked, is_decisive
from oncall.models import Report, Truth

CONFIDENT = 0.8


class Score(BaseModel):
    correct: bool
    proven: bool
    confidently_wrong: bool
    false_alarm: bool
    evidence_ok: int
    evidence_total: int


def grade(report: Report | None, checked: list[Checked], truth: Truth) -> Score:
    if report is None:  # no valid answer: wrong, but not confidently
        return Score(
            correct=False, proven=False, confidently_wrong=False, false_alarm=False, evidence_ok=0, evidence_total=0
        )
    ok = sum(c.ok for c in checked)
    if truth.verdict == "no_incident":
        correct = report.verdict == "no_incident"
        proven = correct and ok == len(checked)
    else:
        correct = report.verdict == "incident" and report.fault == truth.fault and report.component in truth.components
        proven = correct and ok == len(checked) and is_decisive(checked, truth)
    return Score(
        correct=correct,
        proven=proven,
        confidently_wrong=not correct and report.verdict != "unknown" and report.confidence >= CONFIDENT,
        false_alarm=truth.verdict == "no_incident" and report.verdict == "incident",
        evidence_ok=ok,
        evidence_total=len(checked),
    )


def wilson(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% interval for a proportion; behaves at 0%, 100% and small n, where the normal formula does not."""
    if n == 0:
        return 0.0, 1.0
    p = successes / n
    centre = p + z * z / (2 * n)
    spread = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    scale = 1 + z * z / n
    return max(0.0, (centre - spread) / scale), min(1.0, (centre + spread) / scale)


def stable_share(results: Iterable[tuple[str, bool]]) -> tuple[int, int]:
    """Incidents where every repeat was right, out of all incidents."""
    by_incident: dict[str, list[bool]] = defaultdict(list)
    for incident, correct in results:
        by_incident[incident].append(correct)
    return sum(all(v) for v in by_incident.values()), len(by_incident)
