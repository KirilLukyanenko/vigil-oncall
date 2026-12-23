# ADR-0005: Three fault definitions changed after the first runs

Status: accepted (2026-12-23)

## Context
In `inc-002` a Kafka broker cannot start because the node id in its `meta.properties` was edited by hand. The truth
file says `broker_down`. In four of six runs the agent with tools wrote that the file "was most likely changed outside
the application" and answered `data_tampering`. The one-shot variant did not look that far and scored better.

The agent was right about the facts. The list was wrong: `data_tampering` meant "stored data was changed outside the
application", which also describes this file.

## Decision
- `broker_down` and `dependency_down` now say "whatever stops it from starting". `data_tampering` is about business
  records in a database.
- The truth file is unchanged. The prompt version goes from 1 to 2, and every incident is run again with version 2.
- The runs with version 1 stay in `evals/runs/2026-12-23-first`, with their original grades. They are not in the
  results table.

## Why this is not tuning on the test
Only development incidents had been run. No held-out incident had been recorded or read by any variant at this point.
From here on the definitions are frozen: a change after the held-out runs would need new held-out incidents.
