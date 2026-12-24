# ADR-0003: Investigate recordings, not a live cluster

Status: accepted (2026-12-23)

## Context
A live fault is different every time, needs a running cluster and can be looked at once. Comparing variants, or two
runs of one variant, needs the same incident again.

## Decision
- A fault is injected once into the running platform under steady traffic. A recording is taken one minute after the
  first alert: raw metric samples, logs, a sample of traces, workloads, events and changes to workloads.
- Metrics are stored as OpenMetrics text (xz) and loaded into a real Prometheus for replay, so the agent uses PromQL
  as it would in production. Everything else is JSON in the repository.
- The recording ends at the moment the agent is called. Later data does not exist in it.
- Each scenario also makes one harmless change a few minutes before the fault, so "something changed" is not the
  answer by itself. (`inc-004` has none: that setting already had the value.)
- Ids are neutral (`inc-001`). A test searches every recording for words that would give the injection away.

## Limits
- Logs are capped per service, level and minute, so a count of log lines is a lower bound. Metrics are not capped.
- Traces are sampled twice: 10% in the platform, then a few ordinary, failed and slow ones per two minutes.
- The replay looks back 2 minutes for a sample, not 5, because the stored text has no end-of-series markers.
- The load generator is outside the platform and is left out of the recording.
- The harmless change is a rollout, and a rollout has effects: in `inc-002`, `inc-006` and `inc-007` another alert was
  already pending when the fault went in. The alert that called the agent was a different one, caused by the fault.
- A first recording of `inc-009` was discarded before any run: latency had passed its limit before the fault, because
  the node was nearly full. The recorder now refuses such a start.
  A second try at 25 payments per second raised no alert; the third, with a heavier process, is the one in use.
- One node, synthetic traffic: these incidents are simpler than those of a large company.
