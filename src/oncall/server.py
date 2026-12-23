"""The MCP server one investigation talks to: read-only tools over one recording, plus submit_report."""

import json
import time
from pathlib import Path
from typing import Any

from mcp.server import MCPServer
from pydantic import BaseModel, Field, ValidationError

from oncall import evidence
from oncall.models import Report, ToolCall
from oncall.telemetry import Recording, ToolInputError


class SessionLog(BaseModel):
    """Written after every call, so a killed run still leaves its trail."""

    calls: list[ToolCall] = Field(default_factory=list[ToolCall])
    report: Report | None = None
    submissions: int = 0
    rejected: list[str] = Field(default_factory=list[str])


class Session:
    """Numbers and logs the calls. With `verify`, a report whose evidence does not hold goes back once."""

    def __init__(self, recording: Recording, log_file: Path, *, verify: bool) -> None:
        self.recording = recording
        self.log = read_log(log_file)  # not empty when the overview for a one-shot prompt was collected first
        self._file = log_file
        self._verify = verify
        self._save()

    def _save(self) -> None:
        # Windows can briefly lock the file while the parent reads it.
        for attempt in range(5):
            try:
                self._file.write_text(self.log.model_dump_json(indent=1), "utf-8")
                return
            except PermissionError:
                time.sleep(0.05 * (attempt + 1))

    def call(self, tool: str, **args: Any) -> str:
        call_id = f"q{len(self.log.calls) + 1}"
        try:
            text, failed = self.recording.tools()[tool](**args), False
        except ToolInputError as e:
            text, failed = str(e), True
        self.log.calls.append(ToolCall(id=call_id, tool=tool, args=args, result=text, error=failed))
        self._save()
        return f"[{call_id}]{' ERROR' if failed else ''}\n{text}"

    def submit(self, raw: dict[str, Any]) -> str:
        if self.log.report is not None:
            return "A report was already accepted. Stop here."
        self.log.submissions += 1
        try:
            report = Report.model_validate(raw)
        except ValidationError as e:
            problems = "; ".join(f"{'.'.join(map(str, x['loc'])) or 'report'}: {x['msg']}" for x in e.errors())
            self.log.rejected.append(problems)
            self._save()
            return f"Not accepted, fix and submit again: {problems}"
        if self._verify and len(self.log.rejected) < 2:
            bad = [c.problem for c in evidence.check(report, self.log.calls, self.recording) if c.problem]
            if bad:
                self.log.rejected.append("; ".join(bad))
                self._save()
                return (
                    "Not accepted. I ran the cited queries again and this evidence does not hold:\n- "
                    + "\n- ".join(bad)
                    + "\nCorrect the evidence. If the conclusion depended on it, reconsider the conclusion too."
                )
        self.log.report = report
        self._save()
        return "Accepted. Stop here."


def build(session: Session, *, submit_only: bool = False) -> MCPServer[Any]:
    server: MCPServer[Any] = MCPServer("oncall", log_level="ERROR")

    @server.tool(structured_output=False)
    def submit_report(report: Report | dict[str, Any]) -> str:
        """Submit the final answer. Quotes must be copied exactly from the results of the calls they cite."""
        return session.submit(report.model_dump(mode="json") if isinstance(report, Report) else report)

    if submit_only:
        return server

    @server.tool(structured_output=False)
    def metrics_find(pattern: str) -> str:
        """Find Prometheus metric names by regex, for example 'kafka.*lag' or 'vigil_'."""
        return session.call("metrics_find", pattern=pattern)

    @server.tool(structured_output=False)
    def metrics_query(promql: str, start: str | None = None, end: str | None = None) -> str:
        """Run PromQL over a time range (default: the whole window). Shows up to 12 points per series, largest first."""
        return session.call("metrics_query", promql=promql, start=start, end=end)

    @server.tool(structured_output=False)
    def logs_search(
        service: str | None = None,
        contains: str | None = None,
        min_level: str = "warning",
        start: str | None = None,
        end: str | None = None,
    ) -> str:
        """Search service logs. Lines that differ only in ids and numbers are grouped, with one full example each."""
        return session.call(
            "logs_search", service=service, contains=contains, min_level=min_level, start=start, end=end
        )

    @server.tool(structured_output=False)
    def traces_search(service: str | None = None, min_ms: float = 0, errors_only: bool = False) -> str:
        """List sampled traces, slowest first, with the span that used the most time of its own."""
        return session.call("traces_search", service=service, min_ms=min_ms, errors_only=errors_only)

    @server.tool(structured_output=False)
    def trace_get(trace_id: str) -> str:
        """Show the spans of one trace."""
        return session.call("trace_get", trace_id=trace_id)

    @server.tool(structured_output=False)
    def cluster_state(namespace: str | None = None) -> str:
        """Kubernetes workloads now: ready and desired replicas, restarts, reasons for not being ready."""
        return session.call("cluster_state", namespace=namespace)

    @server.tool(structured_output=False)
    def cluster_events(contains: str | None = None) -> str:
        """Kubernetes events in the window, oldest first, optionally filtered by text."""
        return session.call("cluster_events", contains=contains)

    @server.tool(structured_output=False)
    def changes() -> str:
        """Changes to workloads in the window: images, settings, resources, replica counts."""
        return session.call("changes")

    return server


def read_log(path: Path) -> SessionLog:
    return SessionLog.model_validate(json.loads(path.read_text("utf-8"))) if path.exists() else SessionLog()
