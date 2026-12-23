# Working on vigil-oncall

Read `docs/architecture.md` and the ADRs first. A change to a decision updates its ADR in the same commit.

- The model runs only through `claude -p` on the subscription. Never add an API key or an SDK client.
- Never put a hint about the injected fault into a recording, a prompt or a tool description. Truth lives in `truth/`.
- Don't tune prompts or tools on held-out incidents.
- Don't change a truth file after a run without saying so in the results.
- Before a commit: `uv run ruff format . && uv run ruff check . && uv run pyright && uv run pytest`.
- No secrets, hostnames or personal paths. Once per clone: `git config core.hooksPath .githooks`.
