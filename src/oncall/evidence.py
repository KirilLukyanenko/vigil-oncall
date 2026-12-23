"""Re-runs every query a report cites and checks that the quoted text is really there."""

import re
from dataclasses import dataclass

from oncall.models import Evidence, Report, ToolCall, Truth
from oncall.telemetry import Recording, ToolInputError


@dataclass(frozen=True)
class Checked:
    evidence: Evidence
    problem: str | None
    haystack: str = ""

    @property
    def ok(self) -> bool:
        return self.problem is None


def squash(text: str) -> str:
    return " ".join(text.split())


def check(report: Report, calls: list[ToolCall], recording: Recording) -> list[Checked]:
    by_id = {c.id: c for c in calls}
    return [_check_one(e, by_id, recording) for e in report.evidence]


def _check_one(e: Evidence, calls: dict[str, ToolCall], recording: Recording) -> Checked:
    call = calls.get(e.query_id)
    if call is None:
        return Checked(e, f"{e.query_id}: no such tool call")
    if call.error:
        return Checked(e, f"{e.query_id}: that call failed, it proves nothing")
    try:
        again = recording.tools()[call.tool](**call.args)
    except (ToolInputError, KeyError) as error:
        return Checked(e, f"{e.query_id}: the query does not run again: {error}")
    if squash(e.quote) not in squash(again):
        return Checked(e, f"{e.query_id}: the quoted text is not in the result; copy it exactly")
    args = " ".join(f"{k}={v}" for k, v in sorted(call.args.items()) if v is not None)
    return Checked(e, None, f"{call.tool} {args} {squash(e.quote)}")


def is_decisive(checked: list[Checked], truth: Truth) -> bool:
    return any(c.ok and re.search(p, c.haystack, re.IGNORECASE) for c in checked for p in truth.decisive)
