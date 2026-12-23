"""The contracts: what the agent sees (Incident), what it answers (Report), what only the scorer sees (Truth)."""

from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from oncall.taxonomy import Component, Fault

Verdict = Literal["incident", "no_incident", "unknown"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Alert(Strict):
    name: str
    severity: str
    summary: str
    labels: dict[str, str] = Field(default_factory=dict)
    fired_at: datetime


class Incident(Strict):
    """Public part of a recording. Nothing here may hint at the injected fault."""

    id: str
    alert: Alert
    window_start: datetime
    now: datetime = Field(description="The moment the agent is called; nothing later exists for it.")


class Evidence(Strict):
    query_id: str = Field(description="Id of the tool call that showed this, for example q4.")
    quote: str = Field(min_length=6, max_length=400, description="Text copied exactly from that tool result.")
    shows: str = Field(max_length=400, description="What this proves, in one sentence.")


class Hypothesis(Strict):
    component: Component
    fault: Fault
    why_not: str = Field(max_length=400, description="Why the main answer is more likely.")


class Report(Strict):
    verdict: Verdict
    component: Component | None = None
    fault: Fault | None = None
    started_at: datetime | None = None
    confidence: float = Field(ge=0, le=1, description="Probability that component and fault are both right.")
    summary: str = Field(max_length=1200)
    evidence: list[Evidence] = Field(default_factory=list[Evidence], max_length=8)
    alternatives: list[Hypothesis] = Field(default_factory=list[Hypothesis], max_length=2)
    proposed_action: str = Field(default="", max_length=600)

    @model_validator(mode="after")
    def _complete(self) -> Self:
        if self.verdict == "incident":
            if self.component is None or self.fault is None:
                raise ValueError("verdict 'incident' needs both component and fault")
            if not self.evidence:
                raise ValueError("verdict 'incident' needs at least one piece of evidence")
        elif self.component is not None or self.fault is not None:
            raise ValueError(f"verdict '{self.verdict}' must leave component and fault empty")
        return self


class Truth(Strict):
    """Kept outside the recording, in truth/, so no tool can read it."""

    incident_id: str
    verdict: Literal["incident", "no_incident"]
    fault: Fault | None = None
    components: list[Component] = Field(default_factory=list[Component], description="Any of these is accepted.")
    injected_at: datetime | None = None
    split: Literal["dev", "held_out"]
    decisive: list[str] = Field(
        default_factory=list[str],
        description="Regexes over 'tool args quote'. At least one must match verified evidence for a proven answer.",
    )
    notes: str = ""


class ToolCall(Strict):
    id: str
    tool: str
    args: dict[str, str | int | float | bool | None]
    result: str
    error: bool = False
