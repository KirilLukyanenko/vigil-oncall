import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from oncall.telemetry import Recording

NOW = datetime(2026, 12, 23, 20, 30, tzinfo=UTC)
START = NOW - timedelta(minutes=20)


def prometheus(request: httpx.Request) -> httpx.Response:
    """Stands in for Prometheus: one series that jumps from 1 to 42."""
    params = request.url.params
    if request.url.path.endswith("/values"):
        return httpx.Response(200, json={"status": "success", "data": ["cnpg_backends_waiting_total", "up"]})
    if params["query"] == "bad(":
        return httpx.Response(400, json={"status": "error", "error": "parse error"})
    if params["query"] == "nothing":
        return httpx.Response(200, json={"status": "success", "data": {"result": []}})
    lo = float(params["start"])
    values = [[lo, "1"], [lo + 600, "42"]]
    result = [{"metric": {"db": "ledgerdb"}, "values": values}]
    return httpx.Response(200, json={"status": "success", "data": {"result": result}})


@pytest.fixture
def recording(tmp_path: Path) -> Recording:
    def write(name: str, value: Any) -> None:
        (tmp_path / name).write_text(json.dumps(value), "utf-8")

    alert = {"name": "TimeToDecisionHigh", "severity": "warning", "summary": "slow", "fired_at": NOW.isoformat()}
    write(
        "incident.json",
        {"id": "t1", "alert": alert, "window_start": START.isoformat(), "now": NOW.isoformat()},
    )
    logs = [
        {"time": (START + timedelta(seconds=i)).isoformat(), "service": "ledger", "level": "Error",
         "message": f"Message failed {i} times"}
        for i in range(3)
    ]  # fmt: skip
    logs.append({"time": NOW.isoformat(), "service": "risk", "level": "Information", "message": "all good"})
    (tmp_path / "logs.jsonl").write_text("\n".join(json.dumps(r) for r in logs), "utf-8")
    span = {"service": "ledger", "name": "SELECT", "offset_ms": 1, "duration_ms": 900, "self_ms": 900, "depth": 0,
            "status": ""}  # fmt: skip
    trace = {"trace_id": "abc", "start": START.isoformat(), "root": "POST /payments", "duration_ms": 900,
             "error": False, "spans": [span]}  # fmt: skip
    (tmp_path / "traces.jsonl").write_text(json.dumps(trace), "utf-8")
    write("cluster.json", {"workloads": [{"namespace": "vigil", "kind": "Deployment", "name": "ledger", "ready": 1,
          "desired": 2, "restarts": 0, "detail": ""}], "events": []})  # fmt: skip
    write("changes.json", [{"time": START.isoformat(), "object": "vigil/cases", "change": "env LOG_LEVEL set"}])
    client = httpx.Client(base_url="http://prom", transport=httpx.MockTransport(prometheus))
    return Recording(tmp_path, client)
