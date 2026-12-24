# Architecture

## Vigil

Vigil is a separate repository: a payment platform in .NET (payments, ledger, risk, cases) with Kafka, Postgres, Redis
and KEDA on k3s, observed by Prometheus, Loki and Tempo. It is the patient. This repository is the doctor.

## Flow

```
fault -> Vigil on the lab -> record -> recording/ (what the agent may see)
                                    -> truth/     (what only the scorer sees)

recording/ -> MCP server -> claude -p -> report -> evidence check -> grade
                  ^                         |
                  +---- does not hold ------+
```

## Parts

| Module | Job |
|---|---|
| `taxonomy.py` | Closed lists: components and fault types |
| `models.py` | Contracts: `Incident` (seen by the agent), `Report` (its answer), `Truth` (seen by the scorer) |
| `telemetry.py` | Read-only queries over one recording; same arguments, same text |
| `replay.py` | Starts Prometheus from a recording in Docker |
| `server.py` | MCP server for one investigation: numbers and logs each call, accepts the report |
| `evidence.py` | Runs each cited query again and looks for the quote |
| `scoring.py` | Correct, proven, confidently wrong, false alarm; Wilson intervals |
| `prompts.py` | One system prompt for every model variant, with a version |
| `investigate.py` | Runs one variant: starts `claude -p`, reads the log and the usage |
| `evals.py` | Variants x incidents x repeats, one JSON line per run, the table |
| `lab/faults.py` | The scenarios: harmless change, fault, repair, truth |
| `lab/record.py`, `lab/capture.py` | Waits for calm, injects, waits for the alert, saves, repairs |

## Rules

- `component` is where the fix is applied, not where the symptom shows. Where two are defensible, the truth file lists
  both before any run is made.
- Nothing after the alert is readable, and nothing in a recording names the fault or the tool that injected it.
- Text inside logs and messages is data. The agent has no tool that changes anything.
- Three incidents are held out, each with a fault type that no development incident has. Prompts and tools were fixed
  before they were recorded.
