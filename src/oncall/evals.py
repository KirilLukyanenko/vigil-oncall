"""Runs variants over recordings, grades them, and writes one JSON line per run plus a table."""

import statistics
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock

from pydantic import BaseModel

from oncall import prompts
from oncall.evidence import check
from oncall.investigate import VARIANTS, Usage, Variant, investigate
from oncall.models import Report, Truth
from oncall.replay import replay
from oncall.scoring import Score, grade, stable_share, wilson


class Row(BaseModel):
    variant: Variant
    incident: str
    trial: int
    split: str
    model: str
    effort: str
    prompt_version: str
    score: Score
    report: Report | None
    failure: str | None
    tool_calls: list[str]
    sent_back: list[str]
    usage: Usage
    seconds: float


def run(
    root: Path, run_id: str, variants: list[str], incidents: list[str], trials: int, model: str, effort: str,
    parallel: int, say: Callable[[str], None],
) -> int:  # fmt: skip
    unknown = set(variants) - set(VARIANTS)
    if unknown:
        say(f"unknown variants: {sorted(unknown)}; there are {list(VARIANTS)}")
        return 2
    folder = root / "evals" / "runs" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / "runs.jsonl"
    done = read(file)
    seen = {(r.variant, r.incident, r.trial) for r in done}
    lock, refused = Lock(), 0

    for incident in incidents:
        truth = Truth.model_validate_json((root / "truth" / f"{incident}.json").read_text("utf-8"))
        jobs: list[tuple[Variant, int]] = [
            (v, t)
            for v in VARIANTS
            if v in variants
            for t in range(1, (1 if v == "runbook" else trials) + 1)
            if (v, incident, t) not in seen
        ]
        if not jobs:
            continue
        with replay(root / "recordings" / incident) as recording, ThreadPoolExecutor(parallel) as pool:

            def one(job: tuple[Variant, int], incident: str = incident, truth: Truth = truth) -> None:
                nonlocal refused
                variant, trial = job
                if refused >= 2:
                    return
                outcome = investigate(variant, recording, model, effort)
                if outcome.never_ran:
                    with lock:
                        refused += 1
                    say(f"{incident} {variant} t{trial} not graded: {outcome.failure}")
                    return
                report = outcome.log.report
                checked = check(report, outcome.log.calls, recording) if report else []
                row = Row(
                    variant=variant, incident=incident, trial=trial, split=truth.split,
                    model="none" if variant == "runbook" else model, effort=effort, prompt_version=prompts.VERSION,
                    score=grade(report, checked, truth), report=report, failure=outcome.failure,
                    tool_calls=[f"{c.id} {c.tool} {c.args}" for c in outcome.log.calls],
                    sent_back=outcome.log.rejected, usage=outcome.usage, seconds=round(outcome.seconds, 1),
                )  # fmt: skip
                with lock:
                    refused = 0
                    done.append(row)
                    with file.open("a", encoding="utf-8", newline="\n") as f:
                        f.write(row.model_dump_json() + "\n")
                s = row.score
                verdict = "proven" if s.proven else "correct" if s.correct else "WRONG"
                got = (
                    f"{report.verdict} {report.component or ''} {report.fault or ''} {report.confidence}"
                    if report
                    else "none"
                )
                say(f"{incident} {variant} t{trial} {verdict}: {got}; {row.usage.turns} turns, "
                    f"${row.usage.api_price_usd:.2f}, {row.seconds:.0f}s")  # fmt: skip

            list(pool.map(one, jobs))
        if refused >= 2:
            say("Claude Code refused twice in a row (usage limit?). Continue later with the same --run-id.")
            break
    text = table(done)
    (folder / "summary.md").write_text(text, "utf-8", newline="\n")
    say(text)
    return 4 if refused >= 2 else 0


def read(file: Path) -> list[Row]:
    if not file.exists():
        return []
    return [Row.model_validate_json(line) for line in file.read_text("utf-8").splitlines() if line]


def table(rows: list[Row]) -> str:
    by_variant: dict[str, list[Row]] = defaultdict(list)
    for r in rows:
        by_variant[r.variant].append(r)
    out = [
        "| Variant | Runs | Correct | 95% interval | Proven | Confidently wrong | False alarms | Right every time | Median time | API price per run |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for variant in VARIANTS:
        rs = by_variant.get(variant, [])
        if not rs:
            continue
        n = len(rs)
        correct = sum(r.score.correct for r in rs)
        low, high = wilson(correct, n)
        stable, incidents = stable_share((r.incident, r.score.correct) for r in rs)
        out.append(
            f"| {variant} | {n} | {correct}/{n} | {low:.0%}-{high:.0%} | {sum(r.score.proven for r in rs)}/{n} "
            f"| {sum(r.score.confidently_wrong for r in rs)} | {sum(r.score.false_alarm for r in rs)} | {stable}/{incidents} "
            f"| {statistics.median(r.seconds for r in rs):.0f} s | ${statistics.mean(r.usage.api_price_usd for r in rs):.2f} |"
        )
    return "\n".join(out) + "\n"
