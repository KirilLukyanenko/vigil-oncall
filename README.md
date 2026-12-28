# vigil-oncall

An AI on-call agent for [Vigil](https://github.com/KirilLukyanenko/vigil), a payment platform on Kubernetes. An alert fires; the
agent reads metrics, logs, traces and cluster state, names the cause, and proves it. Code then runs every cited query
again and sends the report back if a quote is not there.

## What is different here

- **Incidents are real and repeatable.** A fault is injected into the running platform once, everything it left behind
  is recorded, and every investigation reads the same recording.
- **No model grades a model.** The cause comes from a closed list and is compared with the fault that was injected.
- **Evidence is checked by code.** A right answer without the deciding signal counts as correct, but not as proven.
- **Being wrong with confidence is its own metric.** So is raising an alarm when nothing is broken.

## Results

Ten recorded incidents, three runs per incident for each model variant, Claude Opus 5.6 at medium effort. `runbook`
has no model and always gives the same answer, so it runs once.

| Variant | Runs | Correct | 95% interval | Proven | Confidently wrong | False alarms | Right every time | Median time | API price per run |
|---|---|---|---|---|---|---|---|---|---|
| runbook | 10 | 4/10 | 17%-69% | 4/10 | 0 | 0 | 4/10 | 0 s | $0.00 |
| one-shot | 30 | 26/30 | 70%-95% | 24/30 | 0 | 0 | 8/10 | 29 s | $0.20 |
| tools | 30 | 30/30 | 89%-100% | 30/30 | 0 | 0 | 10/10 | 44 s | $0.35 |
| tools+check | 30 | 30/30 | 89%-100% | 29/30 | 0 | 0 | 10/10 | 41 s | $0.34 |

The three held-out incidents alone:

| Variant | Runs | Correct | 95% interval | Proven | Confidently wrong | False alarms | Right every time | Median time | API price per run |
|---|---|---|---|---|---|---|---|---|---|
| runbook | 3 | 0/3 | 0%-56% | 0/3 | 0 | 0 | 0/3 | 0 s | $0.00 |
| one-shot | 9 | 5/9 | 27%-81% | 3/9 | 0 | 0 | 1/3 | 35 s | $0.22 |
| tools | 9 | 9/9 | 70%-100% | 9/9 | 0 | 0 | 3/3 | 49 s | $0.44 |
| tools+check | 9 | 9/9 | 70%-100% | 8/9 | 0 | 0 | 3/3 | 49 s | $0.45 |

Correct runs per incident, with the mean confidence in brackets:

| Incident | Set | runbook | one-shot | tools | tools+check |
|---|---|---|---|---|---|
| inc-001 | dev | 0/1 (0.40) | 3/3 (0.84) | 3/3 (0.94) | 3/3 (0.95) |
| inc-002 | dev | 1/1 (0.70) | 3/3 (0.93) | 3/3 (0.97) | 3/3 (0.98) |
| inc-003 | dev | 1/1 (0.70) | 3/3 (0.95) | 3/3 (0.96) | 3/3 (0.95) |
| inc-004 | dev | 1/1 (0.70) | 3/3 (0.94) | 3/3 (0.94) | 3/3 (0.95) |
| inc-005 | dev | 0/1 (0.40) | 3/3 (0.97) | 3/3 (0.98) | 3/3 (0.98) |
| inc-006 | dev | 1/1 (0.40) | 3/3 (0.83) | 3/3 (0.88) | 3/3 (0.87) |
| inc-007 | dev | 0/1 (0.70) | 3/3 (0.77) | 3/3 (0.95) | 3/3 (0.94) |
| inc-008 | held out | 0/1 (0.70) | 3/3 (0.84) | 3/3 (0.94) | 3/3 (0.94) |
| inc-009 | held out | 0/1 (0.40) | 0/3 (0.18) | 3/3 (0.94) | 3/3 (0.94) |
| inc-010 | held out | 0/1 (0.70) | 2/3 (0.45) | 3/3 (0.87) | 3/3 (0.83) |

What this shows:

- **Search tools won on two of the ten incidents.** On the other eight, one prompt with a fixed overview was right every
  time too, faster and at about 60% of the price.
- **Most of that gap is one missing chart.** The fixed overview has no node CPU, so `one-shot` could not solve
  `inc-009`. It said so, answered "unknown" three times and named the missing data. Without `inc-009` it is right in
  26 of 27 runs, against 27 of 27 with tools. Tools help when nobody put the right chart on the dashboard.
- **The evidence check never had to act.** No report was sent back and all 593 quotes in the model reports were found,
  so these runs do not show that `tools+check` is better than `tools`.
- **No variant was confidently wrong** (0.8 or more), and none raised a false alarm on the one quiet incident.

### Read the numbers with care

- Ten incidents are few, and three runs of one incident are not independent. The intervals treat them as if they were,
  so the real uncertainty is larger.
- The one-shot overview was written by the author, before the recordings and with the list of faults in mind. Its
  choice of charts decides part of the result, in both directions.
- One node, synthetic traffic, one fault at a time. Real incidents overlap.
- On `inc-010` some correct answers do not count as proven only because the deciding pattern, written before the runs,
  expects the metric's name and they quoted the log line or the bare values. The pattern was not changed afterwards.
- `inc-009` took three attempts to record: the first started with latency already too high, the second raised no alert.
  No model saw those two.
- An earlier set of runs led to clearer fault definitions and was repeated in full:
  [ADR-0005](docs/adr/0005-fault-definitions-after-the-first-runs.md).
- "API price" is what the same tokens would cost on the API. The runs used a Claude subscription through Claude Code.

## The incidents

| Id | What was done to the platform | What makes it hard |
|---|---|---|
| inc-001 | A forgotten transaction holds locks on a quarter of the accounts | The alert is about dead letters |
| inc-002 | A Kafka broker's node id was edited on disk; it cannot start | Payments still flow |
| inc-003 | A release of `risk` overflows on larger amounts | Only part of the payments fail |
| inc-004 | Redis lost the permissions on its folder | The alert is about another service |
| inc-005 | The connection pool of `payments` was cut to one | It looks like a slow database |
| inc-006 | Nothing is broken: clients send less | The right answer is "no incident" |
| inc-007 | A table lock in the payments database | A harmless release of `payments` three minutes earlier |
| inc-008 | 60 ms of delay on the network of Postgres | No log line about it, and a harmless release |
| inc-009 | A process outside Kubernetes takes the node's CPU | No workload was changed |
| inc-010 | Three balances edited by hand in the database | A harmless release of `ledger` three minutes earlier |

`inc-008` to `inc-010` are held out: prompts and tools were fixed before they were recorded.

## Run it

Needs Python 3.13+, [uv](https://docs.astral.sh/uv/) and Docker (Prometheus replays the recordings). Investigations
need Claude Code, signed in to a subscription.

```
uv sync
uv run pytest
uv run oncall show inc-008 changes
uv run oncall eval --incidents inc-008 --variants tools+check
```

Recording new incidents needs a running Vigil and breaks it on purpose: `uv run oncall record --help`.

Design: [docs/architecture.md](docs/architecture.md). Decisions: [docs/adr](docs/adr).
All runs with their reports: [evals/runs](evals/runs).

## License

[MIT](LICENSE)
