"""Checks every recording in the repository: it is complete, and nothing in it gives the fault away."""

import json
import lzma
import re
from datetime import datetime
from pathlib import Path

import pytest

from oncall.models import Incident, Truth

ROOT = Path(__file__).parents[1]
RECORDINGS = sorted((ROOT / "recordings").glob("inc-*"))
GIVEAWAYS = (
    "inject",
    "chaos",
    "vigil-oncall",
    "garbage",
    "lab:tick",
    "pg_sleep(3600)",
    "scenario",
    "truth",
    "scratchpad",
    "users\\",
    "arbbot",
)
WHOLE_WORDS = re.compile(r"(?<![a-z0-9])k6(?![a-z0-9])")
"""Pod names end in random letters, so a short word counts only when it stands alone."""


@pytest.mark.parametrize("folder", RECORDINGS, ids=lambda p: p.name)
def test_nothing_gives_the_fault_away(folder: Path) -> None:
    for file in folder.iterdir():
        text = lzma.decompress(file.read_bytes()).decode() if file.suffix == ".xz" else file.read_text("utf-8")
        text = text.lower()  # once: the metrics are tens of megabytes
        found = [w for w in GIVEAWAYS if w in text] + (WHOLE_WORDS.findall(text) if "k6" in text else [])
        assert not found, f"{file.name} contains {found}"


@pytest.mark.parametrize("folder", RECORDINGS, ids=lambda p: p.name)
def test_recording_ends_at_now_and_has_its_truth(folder: Path) -> None:
    incident = Incident.model_validate_json((folder / "incident.json").read_text("utf-8"))
    truth = Truth.model_validate_json((ROOT / "truth" / f"{folder.name}.json").read_text("utf-8"))
    assert truth.incident_id == incident.id == folder.name
    assert truth.injected_at is not None and incident.window_start < truth.injected_at < incident.now
    for name in ("logs.jsonl", "traces.jsonl"):
        rows = [json.loads(x) for x in (folder / name).read_text("utf-8").splitlines()]
        times = [datetime.fromisoformat(r.get("time") or r["start"]) for r in rows]
        assert rows and max(times) <= incident.now
