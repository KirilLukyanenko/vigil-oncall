"""Starts a real Prometheus from a recording. Needs Docker; skipped where there is none."""

import lzma
import shutil
import subprocess
from pathlib import Path

import pytest

from oncall.replay import replay

ROOT = Path(__file__).parents[1]
RECORDINGS = sorted((ROOT / "recordings").glob("inc-*"))
QUERIES = (
    "sum by (consumergroup, topic) (kafka_consumergroup_lag)",
    'sum(rate(http_server_request_duration_seconds_count{job="vigil/payments"}[2m]))',
    "vigil:payments_post_latency_seconds:p99_5m",
)


def docker_works() -> bool:
    return (
        shutil.which("docker") is not None and subprocess.run(["docker", "info"], capture_output=True).returncode == 0
    )


pytestmark = pytest.mark.skipif(not RECORDINGS or not docker_works(), reason="needs Docker and a recording")


def test_two_replays_answer_the_same_queries_with_the_same_text() -> None:
    answers: list[list[str]] = []
    for _ in range(2):
        with replay(RECORDINGS[0]) as recording:
            answers.append([recording.metrics_query(q) for q in QUERIES])
    assert answers[0] == answers[1]
    assert all("series" in a for a in answers[0])


def test_replay_returns_the_recorded_samples() -> None:
    with lzma.open(RECORDINGS[0] / "metrics.om.xz", "rt", encoding="utf-8") as f:
        recorded = [line.rsplit(" ", 2) for line in f if line.startswith("kafka_consumergroup_lag_sum{")]
    ledger = [(float(t), float(v)) for labels, v, t in recorded if 'consumergroup="ledger"' in labels]
    assert ledger
    with replay(RECORDINGS[0]) as recording:
        at, value = ledger[len(ledger) // 2]
        text = recording.metrics_query('sum(kafka_consumergroup_lag_sum{consumergroup="ledger"} @ ' + f"{at})")
    assert f"={value:.4g}" in text
