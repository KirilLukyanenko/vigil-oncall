"""Starts a local Prometheus with exactly one recording in it. Needs Docker; everything else is plain files."""

import lzma
import shutil
import subprocess
import tempfile
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import httpx

from oncall.telemetry import Recording

IMAGE = "prom/prometheus:v3.17.0"
# Services push every 60 s, exporters are read every 30 s. With the default 5 minutes, vanished pods would look alive.
LOOKBACK = "2m"


def docker(*args: str, check: bool = True) -> str:
    done = subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and done.returncode != 0:
        raise RuntimeError(f"docker {args[0]}: {done.stderr.strip()[-600:]}")
    return done.stdout.strip()


def build_blocks(recording: Path, volume: str) -> None:
    """Turns the recorded samples back into a Prometheus database, once per recording."""
    if docker("volume", "ls", "-q", "--filter", f"name=^{volume}$"):
        return
    with tempfile.TemporaryDirectory() as folder:
        text = Path(folder) / "metrics.om"
        with lzma.open(recording / "metrics.om.xz", "rb") as source, text.open("wb") as target:
            shutil.copyfileobj(source, target)
        docker("volume", "create", volume)
        try:
            docker(
                "run", "--rm", "--user", "0", "-v", f"{volume}:/prometheus", "-v", f"{folder}:/in:ro",
                "--entrypoint", "/bin/promtool", IMAGE,
                "tsdb", "create-blocks-from", "openmetrics", "/in/metrics.om", "/prometheus",
            )  # fmt: skip
        except RuntimeError:
            docker("volume", "rm", volume, check=False)
            raise


@contextmanager
def replay(recording: Path, port: int = 0) -> Generator[Recording]:
    volume = f"oncall-{recording.name}-{int((recording / 'metrics.om.xz').stat().st_size)}"
    build_blocks(recording, volume)
    container = docker(
        "run", "-d", "--rm", "--user", "0", "--label", "app=vigil-oncall", "--memory", "768m",
        "-p", f"127.0.0.1:{port or ''}:9090", "-v", f"{volume}:/prometheus", IMAGE,
        "--config.file=/etc/prometheus/prometheus.yml", "--storage.tsdb.path=/prometheus",
        "--storage.tsdb.retention.time=100y", f"--query.lookback-delta={LOOKBACK}",
    )  # fmt: skip
    try:
        address = docker("port", container, "9090/tcp").splitlines()[0]
        with httpx.Client(base_url=f"http://{address}", timeout=60) as client:
            wait_ready(client)
            yield Recording(recording, client)
    finally:
        docker("rm", "-f", container, check=False)


def wait_ready(client: httpx.Client) -> None:
    for _ in range(60):
        try:
            if client.get("/-/ready").status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise RuntimeError("Prometheus did not become ready")
