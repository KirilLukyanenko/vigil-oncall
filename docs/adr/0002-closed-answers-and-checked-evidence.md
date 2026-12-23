# ADR-0002: Closed answers and checked evidence instead of a judge model

Status: accepted (2026-12-23)

## Context
Free-text root causes need a person or another model to grade them. Both drift, and a judge model can share the
agent's mistakes.

## Decision
- The answer is a component and a fault type from closed lists. The lists include values that never occur, so the
  answer cannot be found by elimination.
- Each piece of evidence names a tool call and quotes its result. Code runs the call again and looks for the quote.
- "Proven" needs a correct cause, no broken quote, and at least one quote matching a deciding signal. Those patterns
  are written with the truth file, before any run.

## Consequences
- A cause outside the list cannot be expressed. New fault types extend the list in the same commit.
- A deciding pattern can be too narrow and mark a good proof as unproven. "Correct" and "proven" are reported apart,
  and a pattern changed after a run is noted in the results.
