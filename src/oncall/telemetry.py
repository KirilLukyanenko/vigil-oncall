"""Read-only views over one recording: metrics from a real Prometheus, the rest from files.

Every method returns text the model reads and the evidence checker can reproduce: same arguments, same text.
"""

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from oncall.models import Incident

MAX_SERIES = 25
MAX_POINTS = 12
MAX_CHARS = 9000


class ToolInputError(ValueError):
    """The caller asked for something invalid; the text goes back to the model."""


def parse_time(value: str | None, default: datetime) -> datetime:
    if not value:
        return default
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as e:
        raise ToolInputError(f"bad time {value!r}: use ISO 8601 like 2026-12-23T20:15:00Z") from e
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def clock(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%H:%M:%S")


def number(value: float) -> str:
    return f"{value:.4g}"


def cut(text: str) -> str:
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS] + "\n... cut: narrow the query"


class Recording:
    def __init__(self, directory: Path, prometheus: httpx.Client) -> None:
        self.dir = directory
        self.incident = Incident.model_validate_json((directory / "incident.json").read_text("utf-8"))
        self._prom = prometheus
        self.prometheus_url = str(prometheus.base_url).rstrip("/")
        self._cache: dict[str, Any] = {}

    def _json(self, name: str) -> Any:
        if name not in self._cache:
            self._cache[name] = json.loads((self.dir / name).read_text("utf-8"))
        return self._cache[name]

    def _lines(self, name: str) -> list[dict[str, Any]]:
        if name not in self._cache:
            with (self.dir / name).open(encoding="utf-8") as f:
                self._cache[name] = [json.loads(line) for line in f if line.strip()]
        return self._cache[name]

    def _range(self, start: str | None, end: str | None) -> tuple[datetime, datetime]:
        lo = max(parse_time(start, self.incident.window_start), self.incident.window_start)
        hi = min(parse_time(end, self.incident.now), self.incident.now)
        if lo >= hi:
            raise ToolInputError(
                "empty time range; data covers "
                f"{self.incident.window_start.isoformat()} to {self.incident.now.isoformat()}"
            )
        return lo, hi

    # --- metrics ---

    def _get(self, path: str, params: dict[str, str | list[str]]) -> Any:
        response = self._prom.get(path, params=params)
        body = response.json()
        if body.get("status") != "success":
            raise ToolInputError(f"Prometheus: {body.get('error', response.status_code)}")
        return body["data"]

    def metrics_find(self, pattern: str) -> str:
        try:
            wanted = re.compile(pattern, re.IGNORECASE)
        except re.error as e:
            raise ToolInputError(f"bad regex: {e}") from e
        lo, hi = self._range(None, None)
        names: list[str] = self._get(
            "/api/v1/label/__name__/values", {"start": str(lo.timestamp()), "end": str(hi.timestamp())}
        )
        found = [n for n in names if wanted.search(n)]
        more = f"\n... {len(found) - 80} more" if len(found) > 80 else ""
        return "\n".join(found[:80]) + more if found else "no metric name matches"

    def metrics_query(self, promql: str, start: str | None = None, end: str | None = None) -> str:
        lo, hi = self._range(start, end)
        step = max(30, int((hi - lo).total_seconds() / (MAX_POINTS - 1)))
        data = self._get(
            "/api/v1/query_range",
            {"query": promql, "start": str(lo.timestamp()), "end": str(hi.timestamp()), "step": str(step)},
        )
        series: list[dict[str, Any]] = data["result"]
        if not series:
            return "no data (the expression matched nothing in this range)"

        def peak(s: dict[str, Any]) -> float:
            values = [float(v) for _, v in s["values"] if v != "NaN"]
            return max(values, default=float("-inf"))

        series.sort(key=lambda s: (-peak(s), json.dumps(s["metric"], sort_keys=True)))
        lines = [f"{len(series)} series, step {step}s, times UTC"]
        for s in series[:MAX_SERIES]:
            labels = ",".join(f'{k}="{v}"' for k, v in sorted(s["metric"].items()))
            points = " ".join(
                f"{clock(datetime.fromtimestamp(float(t), UTC))}={number(float(v))}" for t, v in s["values"]
            )
            lines.append(f"{{{labels}}}\n  {points}")
        if len(series) > MAX_SERIES:
            lines.append(f"... {len(series) - MAX_SERIES} more series: aggregate with sum by (...) or topk")
        return cut("\n".join(lines))

    # --- logs ---

    def logs_search(
        self,
        service: str | None = None,
        contains: str | None = None,
        min_level: str = "warning",
        start: str | None = None,
        end: str | None = None,
    ) -> str:
        lo, hi = self._range(start, end)
        rank = {"debug": 0, "information": 1, "info": 1, "warning": 2, "warn": 2, "error": 3, "critical": 4, "fatal": 4}
        floor = rank.get(min_level.lower())
        if floor is None:
            raise ToolInputError("min_level must be debug, info, warning or error")
        needle = contains.lower() if contains else None
        hits: list[dict[str, Any]] = [
            r
            for r in self._lines("logs.jsonl")
            if lo <= parse_time(r["time"], lo) <= hi
            and (not service or r["service"] == service)
            and rank.get(str(r["level"]).lower(), 1) >= floor
            and (needle is None or needle in r["message"].lower())
        ]
        if not hits:
            services = sorted({r["service"] for r in self._lines("logs.jsonl")})
            return f"no log lines match; services with logs: {', '.join(services)}"
        groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for r in hits:
            groups.setdefault((r["service"], str(r["level"]), log_shape(r["message"])), []).append(r)
        ordered = sorted(groups.items(), key=lambda g: (-len(g[1]), g[0]))
        lines = [f"{len(hits)} lines in {len(groups)} patterns, times UTC"]
        for (svc, level, _), rows in ordered[:20]:
            first, last = parse_time(rows[0]["time"], lo), parse_time(rows[-1]["time"], lo)
            lines.append(
                f"{len(rows)}x {svc} {level} first {clock(first)} last {clock(last)}\n  {rows[0]['message'][:600]}"
            )
        return cut("\n".join(lines))

    # --- traces ---

    def traces_search(self, service: str | None = None, min_ms: float = 0, errors_only: bool = False) -> str:
        rows = [
            t
            for t in self._lines("traces.jsonl")
            if t["duration_ms"] >= min_ms
            and (not errors_only or t["error"])
            and (not service or any(s["service"] == service for s in t["spans"]))
        ]
        rows.sort(key=lambda t: (-t["duration_ms"], t["trace_id"]))
        if not rows:
            return "no trace matches (the recording keeps a sample: slow, failed and ordinary traces)"
        lines = [f"{len(rows)} sampled traces, slowest first"]
        for t in rows[:20]:
            slowest = max(t["spans"], key=lambda s: s["self_ms"])
            lines.append(
                f"{t['trace_id']} {clock(parse_time(t['start'], self.incident.now))} {t['root']} "
                f"{t['duration_ms']:.0f}ms{' ERROR' if t['error'] else ''}; most own time: "
                f"{slowest['service']} {slowest['name']} {slowest['self_ms']:.0f}ms"
            )
        return cut("\n".join(lines))

    def trace_get(self, trace_id: str) -> str:
        for t in self._lines("traces.jsonl"):
            if t["trace_id"] == trace_id:
                return cut(
                    "\n".join(
                        f"{'  ' * s['depth']}{s['service']} {s['name']} +{s['offset_ms']:.0f}ms "
                        f"took {s['duration_ms']:.0f}ms"
                        f"{' ERROR ' + s['status'] if s['status'] else ''}"
                        for s in t["spans"]
                    )
                )
        raise ToolInputError("no such trace in the recording")

    # --- cluster ---

    def cluster_state(self, namespace: str | None = None) -> str:
        rows: list[dict[str, Any]] = self._json("cluster.json")["workloads"]
        rows = [r for r in rows if not namespace or r["namespace"] == namespace]
        if not rows:
            return "nothing in this namespace; namespaces: " + ", ".join(
                sorted({r["namespace"] for r in self._json("cluster.json")["workloads"]})
            )
        return cut(
            "\n".join(
                f"{r['namespace']}/{r['kind']}/{r['name']} ready {r['ready']}/{r['desired']} restarts {r['restarts']}"
                f"{' ' + r['detail'] if r['detail'] else ''}"
                for r in rows
            )
        )

    def cluster_events(self, contains: str | None = None) -> str:
        needle = contains.lower() if contains else None
        rows = [
            e
            for e in self._json("cluster.json")["events"]
            if needle is None or needle in f"{e['object']} {e['reason']} {e['message']}".lower()
        ]
        if not rows:
            return "no events match"
        return cut(
            "\n".join(
                f"{clock(parse_time(e['time'], self.incident.now))} {e['type']} {e['object']} {e['reason']} "
                f"x{e['count']}: {e['message']}"
                for e in rows[-60:]
            )
        )

    def changes(self) -> str:
        rows: list[dict[str, Any]] = self._json("changes.json")
        if not rows:
            return "no changes to workloads in the window"
        return cut(
            "\n".join(f"{clock(parse_time(c['time'], self.incident.now))} {c['object']}: {c['change']}" for c in rows)
        )

    def tools(self) -> dict[str, Callable[..., str]]:
        return {
            "metrics_find": self.metrics_find,
            "metrics_query": self.metrics_query,
            "logs_search": self.logs_search,
            "traces_search": self.traces_search,
            "trace_get": self.trace_get,
            "cluster_state": self.cluster_state,
            "cluster_events": self.cluster_events,
            "changes": self.changes,
        }


_VARIABLE = re.compile(r"[0-9a-f]{8}-[0-9a-f-]{27}|\b[0-9a-f]{16,}\b|\d+(?:\.\d+)?", re.IGNORECASE)


def log_shape(message: str) -> str:
    """Two lines that differ only in ids and numbers are one pattern."""
    return _VARIABLE.sub("#", message.split("\n", 1)[0])[:200]
