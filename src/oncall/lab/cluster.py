"""Thin wrappers over kubectl, SSH and the lab's HTTP APIs. Used only to break and record, never by the agent."""

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx


@dataclass(frozen=True)
class Lab:
    kubeconfig: Path
    project: str
    zone: str = "europe-central2-a"
    vm: str = "vigil-lab"
    prometheus: str = "http://localhost:19090"
    loki: str = "http://localhost:13100"
    tempo: str = "http://localhost:13200"

    def kubectl(self, *args: str, stdin: str | None = None, check: bool = True, timeout: float = 90) -> str:
        env = os.environ | {"KUBECONFIG": str(self.kubeconfig)}
        done = subprocess.run(
            ["kubectl", *args],
            input=stdin, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
        )  # fmt: skip
        if check and done.returncode != 0:
            raise RuntimeError(f"kubectl {' '.join(args[:4])}: {done.stderr.strip()[:500]}")
        return done.stdout

    def kubectl_json(self, *args: str) -> Any:
        return json.loads(self.kubectl(*args, "-o", "json"))

    def ssh(self, command: str) -> str:
        gcloud = "gcloud.cmd" if os.name == "nt" else "gcloud"
        done = subprocess.run(
            [gcloud, "compute", "ssh", self.vm, f"--zone={self.zone}", f"--project={self.project}", "--quiet",
             f"--command={command}"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )  # fmt: skip
        if done.returncode != 0:
            raise RuntimeError(f"ssh: {done.stderr.strip()[-500:]}")
        return done.stdout

    def prom(self, query: str, at: float | None = None) -> list[dict[str, Any]]:
        params = {"query": query} | ({"time": str(at)} if at else {})
        body = httpx.get(f"{self.prometheus}/api/v1/query", params=params, timeout=60).json()
        if body["status"] != "success":
            raise RuntimeError(f"Prometheus: {body.get('error')}")
        return body["data"]["result"]
