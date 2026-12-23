"""One recording: calm traffic, a harmless change, the fault, the first alert, a short pause, then capture."""

import json
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from oncall.lab import capture
from oncall.lab.cluster import Lab
from oncall.lab.faults import USUAL_RPS, Scenario, traffic

VIGIL_ALERTS = (
    "PaymentsNotDecided|PaymentsServerErrors|PaymentsVolumeDropped|PodsNotReady|PodRestarting|LedgerUnbalancedEntries"
    "|LedgerBalanceMismatch|DeadLettersWritten|ConsumerLagHigh|KafkaUnderReplicatedPartitions|PaymentsLatencySLOBreached"
)
FIRING = f'ALERTS{{alertstate="firing",alertname=~"{VIGIL_ALERTS}"}}'

Say = Callable[[str], None]


class ChangeFeed:
    """Watches workload specs in the background, as an audit log would."""

    def __init__(self, lab: Lab) -> None:
        self.rows: list[dict[str, Any]] = []
        self._lab = lab
        self._last = capture.specs(lab)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._watch, daemon=True)
        self._thread.start()

    def _watch(self) -> None:
        while not self._stop.wait(5):
            self.poll()

    def poll(self) -> None:
        try:
            now = capture.specs(self._lab)
        except (RuntimeError, ValueError, OSError):
            return
        self.rows += capture.diff(self._last, now, datetime.now(UTC))
        self._last = now

    def close(self) -> list[dict[str, Any]]:
        self._stop.set()
        self._thread.join(60)
        self.poll()
        return self.rows


def wait_for_calm(lab: Lab, say: Say, limit: float = 1500) -> None:
    """No Vigil alert firing or pending and no backlog, twice in a row, so the last incident does not leak in."""
    calm, deadline = 0, time.monotonic() + limit
    while calm < 2:
        noisy = [r["metric"]["alertname"] for r in lab.prom(f'ALERTS{{alertname=~"{VIGIL_ALERTS}"}}')]
        lag = lab.prom('sum(kafka_consumergroup_lag{topic!~".+[.]dlq"})')
        backlog = float(lag[0]["value"][1]) if lag else 0.0
        calm = calm + 1 if not noisy and backlog < 2000 else 0
        if time.monotonic() > deadline:
            raise TimeoutError(f"the platform did not settle: alerts {noisy}, backlog {backlog:.0f}")
        if calm < 2:
            say(f"settling: alerts {sorted(set(noisy))}, backlog {backlog:.0f}")
            time.sleep(20)


def record(
    lab: Lab, scenario: Scenario, root: Path, say: Say, calm_minutes: float = 7, limit_minutes: float = 14
) -> Path:
    if scenario.rps != USUAL_RPS:
        traffic(scenario.rps)(lab)
    try:
        wait_for_calm(lab, say)
        return record_calm(lab, scenario, root, say, calm_minutes, limit_minutes)
    finally:
        if scenario.rps != USUAL_RPS:
            traffic(USUAL_RPS)(lab)


def record_calm(lab: Lab, scenario: Scenario, root: Path, say: Say, calm_minutes: float, limit_minutes: float) -> Path:
    start = datetime.now(UTC)
    restarts_before = capture.restarts(lab.kubectl_json("get", "pods", "-A")["items"])
    feed = ChangeFeed(lab)
    say("calm traffic")
    try:
        time.sleep(calm_minutes * 60 / 2)
        if scenario.before:
            scenario.before(lab)
            say("harmless change made")
        time.sleep(calm_minutes * 60 / 2)
        active = {r["metric"]["alertname"] for r in lab.prom(f'ALERTS{{alertname=~"{VIGIL_ALERTS}"}}')}
        if early := sorted(active & set(scenario.alerts)):
            raise RuntimeError(f"already active before the fault: {early}. The alert would not be about this fault")
        injected = datetime.now(UTC)
        scenario.inject(lab)
        say("fault in")
        alert = first_alert(lab, scenario, limit_minutes, say)
        time.sleep(60)
        now = datetime.now(UTC)
        return save(lab, scenario, root, capture.Window(start, now), injected, alert, feed, restarts_before, say)
    finally:
        feed.close()
        scenario.restore(lab)
        say("fault out")


def first_alert(lab: Lab, scenario: Scenario, limit_minutes: float, say: Say) -> dict[str, Any]:
    deadline = time.monotonic() + limit_minutes * 60
    while time.monotonic() < deadline:
        firing = lab.prom(FIRING)
        if firing:
            order = {n: i for i, n in enumerate(scenario.alerts)}
            firing.sort(
                key=lambda r: (order.get(r["metric"]["alertname"], 99), json.dumps(r["metric"], sort_keys=True))
            )
            say(f"alerts: {sorted({r['metric']['alertname'] for r in firing})}")
            return {"metric": firing[0]["metric"], "at": datetime.now(UTC)}
        time.sleep(10)
    raise TimeoutError("no alert fired: the fault has no visible effect at this traffic")


def describe(lab: Lab, metric: dict[str, str]) -> tuple[str, str]:
    """The alert text as Prometheus rendered it."""
    import httpx

    for a in httpx.get(f"{lab.prometheus}/api/v1/alerts", timeout=30).json()["data"]["alerts"]:
        if a["labels"]["alertname"] == metric["alertname"] and a["state"] == "firing":
            return a["annotations"].get("summary", ""), a["labels"].get("severity", "warning")
    return metric["alertname"], metric.get("severity", "warning")


def save(
    lab: Lab, scenario: Scenario, root: Path, w: capture.Window, injected: datetime, alert: dict[str, Any],
    feed: ChangeFeed, restarts_before: dict[str, int], say: Say,
) -> Path:  # fmt: skip
    target = root / "recordings" / scenario.id
    target.mkdir(parents=True, exist_ok=True)
    changes = [c for c in feed.close() if c["time"] <= capture.iso(w.now)]
    summary, severity = describe(lab, alert["metric"])
    hidden = {"__name__", "alertname", "alertstate", "severity"}

    def write(name: str, value: Any) -> None:
        text = json.dumps(value, indent=1, ensure_ascii=False) + "\n"
        (target / name).write_text(capture.scrub(text), "utf-8", newline="\n")

    def write_lines(name: str, rows: list[dict[str, Any]]) -> None:
        text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
        (target / name).write_text(capture.scrub(text), "utf-8", newline="\n")

    state, pods = capture.cluster(lab, w, restarts_before)
    write("cluster.json", state)
    write("changes.json", changes)
    logs = capture.app_logs(lab, w) + capture.pod_logs(lab, w, pods)
    write_lines("logs.jsonl", sorted(logs, key=lambda r: (r["time"], r["service"], r["message"])))
    found = capture.traces(lab, w)
    write_lines("traces.jsonl", found)
    samples = capture.metrics(lab, w, target / "metrics.om.xz")
    write(
        "incident.json",
        {
            "id": scenario.id,
            "alert": {
                "name": alert["metric"]["alertname"], "severity": severity, "summary": summary,
                "labels": {k: v for k, v in alert["metric"].items() if k not in hidden}, "fired_at": capture.iso(alert["at"]),
            },
            "window_start": capture.iso(w.start),
            "now": capture.iso(w.now),
        },
    )  # fmt: skip
    truth = scenario.truth(capture.iso(injected)).model_dump(mode="json")
    (root / "truth").mkdir(exist_ok=True)
    (root / "truth" / f"{scenario.id}.json").write_text(json.dumps(truth, indent=1) + "\n", "utf-8", newline="\n")
    say(f"saved: {len(logs)} log lines, {len(found)} traces, {samples} samples, {len(changes)} changes")
    return target
