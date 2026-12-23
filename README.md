# vigil-oncall

An AI on-call agent for [Vigil](docs/architecture.md#vigil), a payment platform on Kubernetes. An alert fires; the
agent reads metrics, logs, traces and cluster state, names the cause, and proves it. Code then runs every cited query
again and sends the report back if a quote is not there.

**Status: work in progress.** The answer contract, the grading and the replay tools exist. No incident is recorded yet
and no result is claimed.

## What is different here

- **Incidents are real and repeatable.** A fault is injected into the running platform once, everything it left behind
  is recorded, and every investigation reads the same recording.
- **No model grades a model.** The cause comes from a closed list and is compared with the fault that was injected.
- **Evidence is checked by code.** A right answer without the deciding signal counts as correct, but not as proven.
- **Being wrong with confidence is its own metric.** So is raising an alarm when nothing is broken.

## Run the checks

```
uv sync
uv run pytest
```

Design: [docs/architecture.md](docs/architecture.md). Decisions: [docs/adr](docs/adr).
