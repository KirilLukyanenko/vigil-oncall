"""Runs one variant on one recording. The model runs in Claude Code on the owner's subscription (ADR-0001)."""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from oncall import prompts
from oncall.models import Report
from oncall.server import Session, SessionLog, read_log
from oncall.telemetry import Recording

Variant = Literal["runbook", "one-shot", "tools", "tools+check"]
VARIANTS: tuple[Variant, ...] = ("runbook", "one-shot", "tools", "tools+check")
MAX_TURNS = 70
TIME_LIMIT = 12 * 60


class Usage(BaseModel):
    turns: int = 0
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    api_price_usd: float = 0
    """What the same tokens would cost on the API. The subscription pays; nothing is billed per token."""


class Outcome(BaseModel):
    log: SessionLog
    usage: Usage = Usage()
    seconds: float = 0
    failure: str | None = None

    @property
    def never_ran(self) -> bool:
        """A usage limit, a sign-in problem or a crash: not an answer, so it must not be graded."""
        return self.failure is not None and self.usage.output_tokens == 0


def investigate(variant: Variant, recording: Recording, model: str, effort: str) -> Outcome:
    with tempfile.TemporaryDirectory(prefix="oncall-", ignore_cleanup_errors=True) as folder:
        log_file = Path(folder) / "log.json"
        started = time.monotonic()
        if variant == "runbook":
            session = Session(recording, log_file, verify=False)
            session.submit(runbook(session).model_dump(mode="json"))
            return Outcome(log=session.log, seconds=time.monotonic() - started)
        prompt = prompts.alert(recording.incident)
        serve = ["serve", str(recording.dir), "--prometheus", recording.prometheus_url, "--log", str(log_file)]
        if variant == "one-shot":
            session = Session(recording, log_file, verify=False)
            prompt += "\n\nYou have no search tools. This is everything collected for you:\n\n" + overview(session)
            serve.append("--submit-only")
        if variant == "tools+check":
            serve.append("--check")
        usage, failure = run_claude(prompt, serve, model, effort, Path(folder))
        log = read_log(log_file)
        if failure is None and log.report is None:
            failure = "finished without an accepted report"
        return Outcome(log=log, usage=usage, seconds=time.monotonic() - started, failure=failure)


def run_claude(prompt: str, serve: list[str], model: str, effort: str, folder: Path) -> tuple[Usage, str | None]:
    config = {"mcpServers": {"oncall": {"command": sys.executable, "args": ["-m", "oncall.cli", *serve]}}}
    (folder / "mcp.json").write_text(json.dumps(config), "utf-8")
    (folder / "system.txt").write_text(prompts.system(), "utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    env |= {"ENABLE_TOOL_SEARCH": "false", "PYTHONUTF8": "1"}
    command = [
        "claude", "-p", "--model", model, "--effort", effort, "--system-prompt-file", str(folder / "system.txt"),
        "--restricted", "--setting-sources", "", "--tools", "", "--strict-mcp-config",
        "--mcp-config", str(folder / "mcp.json"), "--allowedTools", "mcp__oncall", "--no-session-persistence",
        "--output-format", "json", "--max-turns", str(MAX_TURNS),
    ]  # fmt: skip
    try:
        # The prompt goes through stdin: the one-shot overview is longer than a Windows command line may be.
        done = subprocess.run(
            command, input=prompt, env=env, cwd=folder, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=TIME_LIMIT,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        return Usage(), f"timeout after {TIME_LIMIT // 60} minutes"
    return read_result(done.stdout, done.stderr)


def read_result(stdout: str, stderr: str) -> tuple[Usage, str | None]:
    try:
        body: dict[str, Any] = json.loads(stdout)
    except ValueError:
        return Usage(), f"claude printed no result: {(stderr or stdout).strip()[:300]}"
    u: dict[str, Any] = body.get("usage") or {}
    cached = int(u.get("cache_read_input_tokens") or 0)
    usage = Usage(
        turns=int(body.get("num_turns") or 0),
        input_tokens=int(u.get("input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0) + cached,
        cached_tokens=cached,
        output_tokens=int(u.get("output_tokens") or 0),
        api_price_usd=float(body.get("total_cost_usd") or 0),
    )
    failed = f"claude: {body.get('subtype')}: {str(body.get('result'))[:200]}" if body.get("is_error") else None
    return usage, failed


# --- baselines ---

OVERVIEW: tuple[tuple[str, dict[str, Any]], ...] = (
    ("cluster_state", {}),
    ("cluster_events", {}),
    ("changes", {}),
    ("logs_search", {}),
    ("traces_search", {}),
    ("metrics_query", {"promql": 'sum by (http_response_status_code) (rate(http_server_request_duration_seconds_count{job="vigil/payments",http_route="/payments"}[2m]))'}),
    ("metrics_query", {"promql": "vigil:payments_post_latency_seconds:p99_5m"}),
    ("metrics_query", {"promql": "sum by (consumergroup, topic) (kafka_consumergroup_lag)"}),
    ("metrics_query", {"promql": "sum by (topic, outcome) (rate(vigil_messaging_handled_total[2m]))"}),
    ("metrics_query", {"promql": "sum by (datname, usename) (cnpg_backends_waiting_total)"}),
    ("metrics_query", {"promql": "sum by (k8s_deployment_name) (db_client_connection_npgsql_pending_requests)"}),
    ("metrics_query", {"promql": 'sum by (pod) (rate(container_cpu_usage_seconds_total{namespace=~"vigil|data|kafka",container!=""}[2m]))'}),
    ("metrics_query", {"promql": 'ALERTS{alertstate="firing"}'}),
)  # fmt: skip


def overview(session: Session) -> str:
    """The dashboard a one-shot prompt gets: fixed queries, written before any recording existed.

    They were written with the fault list in mind, so this baseline is stronger than a typical dashboard.
    """
    parts: list[str] = []
    for tool, args in OVERVIEW:
        shown = " ".join(f"{k}={v}" for k, v in args.items())
        parts.append(f"## {tool} {shown}\n{session.call(tool, **args)}")
    return "\n\n".join(parts)


def runbook(session: Session) -> Report:
    """What a short shell script would conclude: something is down, else something was released, else who logs errors."""
    state, changes = session.call("cluster_state"), session.call("changes")
    logs = session.call("logs_search", min_level="error")

    def report(component: str, fault: str, query: str, line: str, confidence: float) -> Report:
        evidence = [{"query_id": query, "quote": line.strip()[:200], "shows": "first match of the script"}]
        return Report.model_validate(
            {"verdict": "incident", "component": component, "fault": fault, "confidence": confidence,
             "summary": "Fixed rules, no model.", "evidence": evidence}
        )  # fmt: skip

    for line in state.splitlines():
        if "waiting" in line and line.startswith("kafka/"):
            return report("kafka", "broker_down", "q1", line, 0.7)
        if "waiting" in line and line.startswith("data/"):
            return report("redis" if "redis" in line else "postgres", "dependency_down", "q1", line, 0.7)
    for line in changes.splitlines():
        if " image: " in line and "vigil/" in line:
            return report(line.split("vigil/")[1].split(":")[0], "bad_release", "q2", line, 0.7)
    for line in logs.splitlines():
        words = line.split()
        if len(words) > 2 and words[0].endswith("x") and words[1] in ("payments", "ledger", "risk", "cases"):
            return report(words[1], "bad_release", "q3", line, 0.4)
    return Report(verdict="no_incident", confidence=0.4, summary="Fixed rules, no model.")
