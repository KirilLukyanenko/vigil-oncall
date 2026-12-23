"""Copies everything the platform knew at one moment into files. No truth, no lab names, no clients of our own."""

import contextlib
import json
import lzma
import math
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from oncall.lab.cluster import Lab

NAMESPACES = ("vigil", "data", "kafka", "keda", "cnpg-system")
METRICS = re.compile(
    r"^(vigil|http_|cnpg_|db_client|kafka_|keda_|dotnet_(gc_collections|process|thread_pool|exceptions)"
    r"|kube_(pod|deployment|statefulset|horizontal|node_status)|container_(cpu_usage|cpu_cfs|memory|network|oom|spec)"
    r"|node_(cpu|memory_Mem|load|disk|filesystem_(avail|size)|network_(rec|tra))|traces_service_graph|up$|ALERTS$)"
)
DETAIL = re.compile(
    r"^(kafka_network_requestmetrics_(?!totaltimems)|kafka_log_log_size|cnpg_pg_settings"
    r"|kafka_cluster_partition_(laststable|atminisr|replicascount)|container_oom_events"
    r"|container_memory_(failures|usage|total|swap|rss|max|kernel|cache|mapped))"
)
"""Matched by METRICS but never needed to explain an incident; together they were two thirds of the size."""
OURS = re.compile(r"^clients(-|$)")
WARN = 'severity_text=~"Warning|Error|Critical"'


@dataclass(frozen=True)
class Window:
    start: datetime
    now: datetime

    def slices(self, minutes: int) -> list[tuple[datetime, datetime]]:
        step = timedelta(minutes=minutes)
        out: list[tuple[datetime, datetime]] = []
        lo = self.start
        while lo < self.now:
            out.append((lo, min(lo + step, self.now)))
            lo += step
        return out


def scrub(text: str) -> str:
    """Build machine paths and the cloud project in the node name are nobody's business and explain nothing."""
    text = re.sub(
        r"(?:[A-Za-z]:|/)[^\s\"]*?[\\/]+src[\\/]+(Vigil[^\s\":]*)", lambda m: "src/" + re.sub(r"\\+", "/", m[1]), text
    )
    # A long message is cut, sometimes in the middle of such a path.
    text = re.sub(r"[A-Za-z]:\\+Users\\[^\s\"]*", "...", text)
    # The load generator signs each payment with its own name.
    text = re.sub(r"\bk6 (?=\d+-\d+)", "order ", text)
    return re.sub(r"\bvigil-lab\.[\w.-]+\.internal\b", "vigil-lab", text)


def iso(t: datetime) -> str:
    return t.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def nanos(t: datetime) -> str:
    return str(int(t.timestamp() * 1000) * 1_000_000)


# --- metrics: raw samples as OpenMetrics text, turned back into a Prometheus database for replay ---


def escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def metrics(lab: Lab, w: Window, target: Path) -> int:
    span = f"[{math.ceil((w.now - w.start).total_seconds())}s]"
    params = {"start": str(w.start.timestamp()), "end": str(w.now.timestamp())}
    names: list[str] = httpx.get(f"{lab.prometheus}/api/v1/label/__name__/values", params=params, timeout=60).json()[
        "data"
    ]
    names = [n for n in names if METRICS.match(n) and not DETAIL.match(n)]

    def fetch(name: str) -> list[str]:
        lines: list[str] = []
        for s in lab.prom(f'{{__name__="{name}"}}{span}', at=w.now.timestamp()):
            labels = {k: v for k, v in s["metric"].items() if k != "__name__"}
            if labels.get("namespace", "vigil") not in (*NAMESPACES, "observability", "kube-system"):
                continue
            if any(
                OURS.match(labels.get(k, ""))
                for k in ("pod", "job_name", "container", "k8s_pod_name", "client", "server")
            ):
                continue
            text = ",".join(f'{k}="{escape(v)}"' for k, v in sorted(labels.items()))
            lines += [f"{name}{{{text}}} {v} {t}" for t, v in s["values"]]
        return lines

    with ThreadPoolExecutor(6) as pool:
        blocks = list(pool.map(fetch, names))
    with lzma.open(target, "wt", encoding="utf-8", newline="\n", preset=6) as f:
        for block in blocks:
            f.writelines(scrub(line) + "\n" for line in block)
        f.write("# EOF\n")
    return sum(map(len, blocks))


# --- logs ---

Row = dict[str, Any]


def app_logs(lab: Lab, w: Window) -> list[Row]:
    services = ("payments", "ledger", "risk", "cases", "agent")
    jobs = [
        (f'{{service_name="{s}"}} | {WARN}', 60, lo, hi) if warn else (f'{{service_name="{s}"}} | severity_text="Information"', 8, lo, hi)
        for s in services
        for warn in (True, False)
        for lo, hi in w.slices(1)
    ]  # fmt: skip

    def fetch(job: tuple[str, int, datetime, datetime]) -> list[Row]:
        query, limit, lo, hi = job
        params = {"query": query, "limit": str(limit), "start": nanos(lo), "end": nanos(hi), "direction": "forward"}
        body = httpx.get(f"{lab.loki}/loki/api/v1/query_range", params=params, timeout=60).json()
        rows: list[Row] = []
        for stream in body["data"]["result"]:
            meta: dict[str, str] = stream["stream"]
            for ts, line in stream["values"]:
                rows.append(
                    {
                        "time": iso(datetime.fromtimestamp(int(ts) / 1e9, UTC)),
                        "service": meta["service_name"],
                        "level": meta.get("severity_text", "Information"),
                        "message": line + exception(meta),
                    }
                )
        return rows

    with ThreadPoolExecutor(6) as pool:
        return [r for rows in pool.map(fetch, jobs) for r in rows]


def exception(meta: dict[str, str]) -> str:
    kind = meta.get("exception_type")
    if not kind:
        return ""
    stack = [x.strip() for x in meta.get("exception_stacktrace", "").splitlines() if x.strip().startswith("at ")]
    ours = [x for x in stack if "Vigil." in x][:3] or stack[:3]
    return f" | {kind}: {meta.get('exception_message', '')[:400]} | {' '.join(ours)}"[:900]


def pod_logs(lab: Lab, w: Window, pods: list[Any]) -> list[Row]:
    """Stores and brokers log to stdout only, so their lines come from the cluster, as with `kubectl logs`."""
    chosen = [p for p in pods if p["metadata"]["namespace"] in ("data", "kafka")]

    def fetch(pod: Any) -> list[Row]:
        ns, name = pod["metadata"]["namespace"], pod["metadata"]["name"]
        base = ("logs", "-n", ns, name, f"--since-time={iso(w.start)}", "--timestamps", "--tail=6000")
        if name.startswith("vigil-pg"):
            base += ("-c", "postgres")
        text = lab.kubectl(*base, "--previous", check=False) + lab.kubectl(*base, check=False)
        service = "postgres" if name.startswith("vigil-pg") else re.sub(r"-[0-9a-f]{8,10}-[a-z0-9]{5}$", "", name)
        rows = [r for line in text.splitlines() if (r := pod_line(service, line, w))]
        kept: dict[tuple[str, str], int] = defaultdict(int)
        out: list[Row] = []
        for r in sorted(rows, key=lambda r: r["time"]):
            key = (r["time"][:16], r["level"])
            kept[key] += 1
            if kept[key] <= (60 if r["level"] != "Information" else 15):
                out.append(r)
        return out

    with ThreadPoolExecutor(6) as pool:
        return [r for rows in pool.map(fetch, chosen) for r in rows]


def pod_line(service: str, line: str, w: Window) -> Row | None:
    stamp, _, message = line.partition(" ")
    try:
        at = datetime.fromisoformat(re.sub(r"(\.\d{6})\d*Z$", r"\1+00:00", stamp))
    except ValueError:
        return None
    if not w.start <= at <= w.now or not message.strip():
        return None
    level = "Information"
    if message.startswith("{"):
        body: dict[str, Any] = {}
        with contextlib.suppress(ValueError):
            body = json.loads(message)
        record: dict[str, Any] = body.get("record") or {}
        severity = str(record.get("error_severity", body.get("level", "info"))).lower()
        message = " ".join(filter(None, (record.get("message") or body.get("msg") or message, record.get("detail"))))
        level = {"error": "Error", "fatal": "Critical", "panic": "Critical", "warning": "Warning"}.get(severity, level)
    elif re.search(r"\b(ERROR|FATAL)\b|# (Bad|Fatal|WARN)|Exception\b", message):
        level = "Error"
    elif re.search(r"\bWARN(ING)?\b", message):
        level = "Warning"
    return {"time": iso(at), "service": service, "level": level, "message": message[:900]}


# --- traces ---


def traces(lab: Lab, w: Window) -> list[Row]:
    queries = (
        '{ resource.service.name = "payments" && name = "POST /payments" }',
        "{ status = error }",
        "{ traceDuration > 2s }",
    )

    def search(job: tuple[str, tuple[datetime, datetime]]) -> list[str]:
        query, (lo, hi) = job
        params = {"q": query, "limit": "4", "start": str(int(lo.timestamp())), "end": str(int(hi.timestamp()))}
        try:
            body = httpx.get(f"{lab.tempo}/api/search", params=params, timeout=60).json()
        except (httpx.HTTPError, ValueError):
            return []
        return [t["traceID"] for t in body.get("traces", [])]

    with ThreadPoolExecutor(4) as pool:
        ids = {i for found in pool.map(search, [(q, s) for q in queries for s in w.slices(2)]) for i in found}

        def load(trace_id: str) -> Row | None:
            return trace(lab, trace_id, w)

        got = list(pool.map(load, sorted(ids)))
    return sorted((t for t in got if t), key=lambda t: (t["start"], t["trace_id"]))


def attributes(items: list[Any]) -> dict[str, str]:
    return {a["key"]: str(next(iter(a["value"].values()), "")) for a in items if a.get("value")}


def trace(lab: Lab, trace_id: str, w: Window) -> Row | None:
    response = httpx.get(f"{lab.tempo}/api/traces/{trace_id}", timeout=60)
    if response.status_code != 200:
        return None
    body = response.json()
    batches = body.get("batches") or body.get("resourceSpans") or body.get("trace", {}).get("resourceSpans", [])
    spans: list[dict[str, Any]] = []
    for batch in batches:
        service = attributes(batch["resource"]["attributes"]).get("service.name", "?")
        for scope in batch.get("scopeSpans", []):
            for s in scope["spans"]:
                extra = attributes(s.get("attributes", []))
                statement = " ".join((extra.get("db.query.text") or extra.get("db.statement") or "").split())[:160]
                status = s.get("status", {})
                failed = status.get("code") in (2, "STATUS_CODE_ERROR")
                spans.append(
                    {
                        "id": s["spanId"], "parent": s.get("parentSpanId", ""), "service": service,
                        "name": s["name"] + (f" [{statement}]" if statement else ""),
                        "from": int(s["startTimeUnixNano"]) / 1e6, "to": int(s["endTimeUnixNano"]) / 1e6,
                        "status": (status.get("message") or "error")[:200] if failed else "",
                    }
                )  # fmt: skip
    spans = [s for s in spans if s["to"] <= w.now.timestamp() * 1000]
    if not spans:
        return None
    known = {s["id"] for s in spans}
    children: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for s in spans:
        children[s["parent"] if s["parent"] in known else ""].append(s)
    start, end = min(s["from"] for s in spans), max(s["to"] for s in spans)
    out: list[Row] = []

    def walk(parent: str, depth: int) -> None:
        for s in sorted(children[parent], key=lambda s: (s["from"], s["id"])):
            below = sum(
                min(c["to"], s["to"]) - max(c["from"], s["from"]) for c in children[s["id"]] if c["from"] < s["to"]
            )
            took = s["to"] - s["from"]
            out.append(
                {
                    "service": s["service"], "name": s["name"], "depth": depth, "offset_ms": round(s["from"] - start, 1),
                    "duration_ms": round(took, 1), "self_ms": round(max(0.0, took - below), 1), "status": s["status"],
                }
            )  # fmt: skip
            walk(s["id"], depth + 1)

    walk("", 0)
    return {
        "trace_id": trace_id,
        "start": iso(datetime.fromtimestamp(start / 1000, UTC)),
        "root": f"{out[0]['service']} {out[0]['name'][:80]}",
        "duration_ms": round(end - start, 1),
        "error": any(s["status"] for s in out),
        "spans": out[:80],
    }


# --- cluster ---


def restarts(pods: list[Any]) -> dict[str, int]:
    return {
        f"{p['metadata']['namespace']}/{p['metadata']['name']}": sum(
            c["restartCount"] for c in p["status"].get("containerStatuses", [])
        )
        for p in pods
    }


def cluster(lab: Lab, w: Window, restarts_before: dict[str, int]) -> tuple[Row, list[Any]]:
    def wanted(item: Any) -> bool:
        return item["metadata"]["namespace"] in NAMESPACES and not OURS.match(item["metadata"]["name"])

    pods = [p for p in lab.kubectl_json("get", "pods", "-A")["items"] if wanted(p)]
    rows: list[Row] = []
    for d in lab.kubectl_json("get", "deploy,sts", "-A")["items"]:
        if wanted(d):
            rows.append(
                {
                    "namespace": d["metadata"]["namespace"], "kind": d["kind"], "name": d["metadata"]["name"],
                    "ready": d["status"].get("readyReplicas", 0), "desired": d["spec"]["replicas"], "restarts": 0, "detail": "",
                }
            )  # fmt: skip
    for p in pods:
        states = p["status"].get("containerStatuses", [])
        name = f"{p['metadata']['namespace']}/{p['metadata']['name']}"
        detail: list[str] = []
        for c in states:
            if waiting := c["state"].get("waiting"):
                detail.append(f"{c['name']} waiting: {waiting.get('reason', '')}")
            last = c.get("lastState", {}).get("terminated")
            if last and last.get("finishedAt", "") >= iso(w.start):
                detail.append(
                    f"{c['name']} last exit code {last['exitCode']} ({last.get('reason', '')}) at {last['finishedAt'][11:19]}"
                )
        rows.append(
            {
                "namespace": p["metadata"]["namespace"], "kind": "Pod", "name": p["metadata"]["name"],
                "ready": sum(c["ready"] for c in states), "desired": len(p["spec"]["containers"]),
                "restarts": max(0, restarts(pods)[name] - restarts_before.get(name, 0)), "detail": "; ".join(detail),
            }
        )  # fmt: skip
    events: list[Row] = []
    for e in lab.kubectl_json("get", "events", "-A")["items"]:
        about = e["involvedObject"]
        at = e.get("lastTimestamp") or e.get("eventTime") or e["metadata"]["creationTimestamp"]
        if about.get("namespace") in NAMESPACES and not OURS.match(about["name"]) and iso(w.start) <= at <= iso(w.now):
            events.append(
                {
                    "time": at, "type": e["type"], "object": f"{about['namespace']}/{about['kind']}/{about['name']}",
                    "reason": e["reason"], "message": e.get("message", "")[:300], "count": e.get("count") or 1,
                }
            )  # fmt: skip
    rows.sort(key=lambda r: (r["namespace"], r["kind"], r["name"]))
    return {"workloads": rows, "events": sorted(events, key=lambda e: (e["time"], e["object"], e["reason"]))}, pods


# --- changes ---


def specs(lab: Lab) -> dict[str, dict[str, str]]:
    """What an operator could change on each workload. Values that may hold credentials are compared, not shown."""
    out: dict[str, dict[str, str]] = {}
    for d in lab.kubectl_json("get", "deploy,sts", "-A")["items"]:
        if d["metadata"]["namespace"] not in NAMESPACES or OURS.match(d["metadata"]["name"]):
            continue
        facts = {"replicas": str(d["spec"]["replicas"])}
        for c in d["spec"]["template"]["spec"]["containers"]:
            facts["image"] = c["image"]
            facts["resources"] = json.dumps(c.get("resources", {}), sort_keys=True)
            for e in c.get("env", []):
                facts[f"env {e['name']}"] = e.get("value", "(from secret)")
        out[f"{d['metadata']['namespace']}/{d['metadata']['name']}"] = facts
    return out


def diff(before: dict[str, dict[str, str]], after: dict[str, dict[str, str]], at: datetime) -> list[Row]:
    rows: list[Row] = []
    for name in sorted(before.keys() & after.keys()):
        old, new = before[name], after[name]
        for key in sorted(old.keys() | new.keys()):
            if old.get(key) == new.get(key):
                continue
            if "ConnectionStrings" in key:
                change = f"{key} changed (value hidden)"
            else:
                change = f"{key}: {old.get(key, '(none)')} -> {new.get(key, '(none)')}"
            rows.append({"time": iso(at), "object": name, "change": change})
    return rows
