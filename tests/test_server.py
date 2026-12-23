import json
from pathlib import Path

from mcp import Client

from oncall.server import Session, build, read_log
from oncall.telemetry import Recording


async def test_tools_over_mcp_number_and_log_every_call(recording: Recording, tmp_path: Path) -> None:
    log = tmp_path / "log.json"
    async with Client(build(Session(recording, log, verify=True))) as client:
        names = {t.name for t in (await client.list_tools()).tools}
        assert names == {*recording.tools(), "submit_report"}
        first = await client.call_tool("metrics_query", {"promql": "up"})
        assert "[q1]" in str(first.content)
        failed = await client.call_tool("metrics_query", {"promql": "bad("})
        assert "[q2] ERROR" in str(failed.content)
        report = {"verdict": "no_incident", "confidence": 0.6, "summary": "calm"}
        answer = await client.call_tool("submit_report", {"report": report})
        assert "Accepted" in str(answer.content)
    saved = read_log(log)
    assert [c.error for c in saved.calls] == [False, True]
    assert saved.report is not None and saved.report.verdict == "no_incident"


async def test_a_one_shot_run_can_only_submit_and_keeps_the_collected_calls(
    recording: Recording, tmp_path: Path
) -> None:
    log = tmp_path / "log.json"
    Session(recording, log, verify=False).call("changes")
    async with Client(build(Session(recording, log, verify=False), submit_only=True)) as client:
        assert [t.name for t in (await client.list_tools()).tools] == ["submit_report"]
        evidence = [{"query_id": "q1", "quote": "LOG_LEVEL set", "shows": "x"}]
        report = {"verdict": "incident", "component": "cases", "fault": "bad_release", "confidence": 0.5,
                  "summary": "s", "evidence": evidence}  # fmt: skip
        assert "Accepted" in str((await client.call_tool("submit_report", {"report": report})).content)
    assert len(json.loads(log.read_text("utf-8"))["calls"]) == 1
