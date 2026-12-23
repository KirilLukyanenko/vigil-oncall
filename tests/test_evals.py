from pathlib import Path

from oncall.evals import Row, by_incident, read, summary, table
from oncall.investigate import Usage, Variant, read_result, runbook
from oncall.scoring import Score
from oncall.server import Session
from oncall.telemetry import Recording


def row(variant: Variant, incident: str, correct: bool) -> Row:
    score = Score(
        correct=correct,
        proven=correct,
        confidently_wrong=not correct,
        false_alarm=False,
        evidence_ok=1,
        evidence_total=1,
    )
    return Row(
        variant=variant, incident=incident, trial=1, split="dev", model="m", effort="medium", prompt_version="1",
        score=score, report=None, failure=None, tool_calls=[], sent_back=[], usage=Usage(api_price_usd=0.5), seconds=60,
    )  # fmt: skip


def test_table_counts_per_variant(tmp_path: Path) -> None:
    rows = [row("tools", "a", True), row("tools", "b", False)]
    file = tmp_path / "runs.jsonl"
    file.write_text("".join(r.model_dump_json() + "\n" for r in rows), "utf-8")
    assert read(file) == rows
    assert "| tools | 2 | 1/2 | 9%-91% | 1/2 | 1 | 0 | 1/2 | 60 s | $0.50 |" in table(rows)


def test_summary_splits_the_sets_and_shows_each_incident() -> None:
    held = row("one-shot", "b", False).model_copy(update={"split": "held_out"})
    text = summary([row("tools", "a", True), row("one-shot", "a", True), held])
    assert "## Development incidents" in text and "## Held-out incidents" in text
    assert "| a | dev | 1/1 | 1/1 |" in by_incident([row("tools", "a", True), row("one-shot", "a", True)])
    assert "| b | held out | 0/1 | - |" in text


def test_claude_output() -> None:
    usage, failure = read_result(
        '{"num_turns":3,"total_cost_usd":0.2,"usage":{"input_tokens":5,"output_tokens":7}}', ""
    )
    assert (usage.turns, usage.output_tokens, failure) == (3, 7, None)
    usage, failure = read_result("", "usage limit reached")
    assert failure is not None and "usage limit" in failure and usage.output_tokens == 0


def test_runbook_blames_the_loudest_service(recording: Recording, tmp_path: Path) -> None:
    session = Session(recording, tmp_path / "log.json", verify=False)
    report = runbook(session)
    assert (report.component, report.fault) == ("ledger", "bad_release")
    assert session.submit(report.model_dump(mode="json")).startswith("Accepted")
