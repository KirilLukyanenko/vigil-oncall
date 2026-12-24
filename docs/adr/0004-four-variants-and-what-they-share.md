# ADR-0004: Four variants, and what they share

Status: accepted (2026-12-23)

## Context
"The agent finds the cause" says little without something simpler to compare it with.

## Decision
| Variant | Gets | Answers |
|---|---|---|
| `runbook` | fixed rules over workloads, changes and error logs | which question a short script already solves |
| `one-shot` | a fixed overview in the prompt, no search tools | what the tools add |
| `tools` | search tools over metrics, logs, traces and cluster state | what the evidence check adds |
| `tools+check` | the same, and a report whose quotes do not hold is sent back, at most twice | |

The three model variants share the system prompt, the model, the effort and the answer contract. The final report of
every variant is graded in the same way, so `tools` is also checked, only later and without telling the model.

## Limits
- The one-shot overview was written with the fault list in mind. Still,
  it has no node CPU, so `one-shot` could not solve `inc-009`. The overview was not changed after that run.
- `runbook` always gives the same answer, so it runs once per incident.
- Few incidents mean wide intervals. The table prints them, and repeats of one incident are not independent.
