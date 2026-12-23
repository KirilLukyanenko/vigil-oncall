# ADR-0001: The model runs in Claude Code on a subscription

Status: accepted (2026-12-23)

## Context
The owner decided that this project uses their Claude subscription and no API key.

## Decision
- Each investigation starts the unmodified `claude -p` with no built-in tools and one MCP server: ours.
- `ANTHROPIC_API_KEY` and `ANTHROPIC_AUTH_TOKEN` are removed from its environment, so a run cannot be billed to an API
  account by accident.
- The subscription is never exposed as an API to another program.

## Consequences
- The inner loop (call a tool, read, decide) is Claude Code's. Ours are the tools, the answer contract, the evidence
  check that sends a report back, and the grading. The README must not claim more.
- Baselines that need an API key, such as HolmesGPT, are not in the comparison.
- Cost is reported as the API price of the same tokens, and labelled so.
