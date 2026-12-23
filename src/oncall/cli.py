"""Command line: record incidents on the lab, replay them, run and grade investigations."""

import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

app = typer.Typer(no_args_is_help=True, pretty_exceptions_enable=False, add_completion=False)
ROOT = Path(__file__).parents[2]


@app.callback()
def main() -> None:
    """vigil-oncall"""


@app.command()
def record(
    scenarios: Annotated[list[str], typer.Argument(help="Scenario ids, for example inc-001")],
    project: Annotated[str, typer.Option(envvar="ONCALL_GCP_PROJECT")],
    kubeconfig: Annotated[Path, typer.Option(envvar="ONCALL_KUBECONFIG")],
    calm: Annotated[float, typer.Option(help="Minutes of normal traffic before the fault")] = 7,
) -> None:
    """Break the lab, record what it shows, repair it. One scenario after another."""
    from oncall.lab.cluster import Lab
    from oncall.lab.faults import SCENARIOS
    from oncall.lab.record import record as run

    lab = Lab(kubeconfig, project)
    failed = 0
    for name in scenarios:

        def say(text: str, name: str = name) -> None:
            typer.echo(f"{datetime.now(UTC):%H:%M:%S} {name} {text}")

        try:
            run(lab, SCENARIOS[name], ROOT, say, calm_minutes=calm)
        except (RuntimeError, TimeoutError, OSError) as e:
            failed += 1
            say(f"FAILED: {e}")
    raise typer.Exit(1 if failed else 0)


@app.command(hidden=True)
def serve(
    recording: Path,
    prometheus: Annotated[str, typer.Option()],
    log: Annotated[Path, typer.Option()],
    check: Annotated[bool, typer.Option("--check")] = False,
    submit_only: Annotated[bool, typer.Option("--submit-only")] = False,
) -> None:
    """The MCP server of one investigation, over stdio. Started by Claude Code."""
    import httpx

    from oncall.server import Session, build
    from oncall.telemetry import Recording

    with httpx.Client(base_url=prometheus, timeout=60) as client:
        build(Session(Recording(recording, client), log, verify=check), submit_only=submit_only).run("stdio")


@app.command()
def show(recording: str, tool: str, args: Annotated[str, typer.Argument(help="JSON arguments")] = "{}") -> None:
    """Run one of the agent's tools by hand."""
    import json

    from oncall.replay import replay

    with replay(ROOT / "recordings" / recording) as r:
        typer.echo(r.tools()[tool](**json.loads(args)))


@app.command(name="eval")
def evaluate(
    variants: Annotated[str, typer.Option(help="Comma-separated")] = "runbook,one-shot,tools,tools+check",
    incidents: Annotated[str, typer.Option(help="Comma-separated; empty = all recorded")] = "",
    trials: int = 1,
    model: str = "claude-opus-5-6",
    effort: str = "medium",
    parallel: int = 2,
    run_id: Annotated[str, typer.Option(help="Reuse an id to continue a stopped run")] = "",
) -> None:
    """Investigate recordings on the subscription and grade the answers."""
    from oncall.evals import run

    chosen = [i for i in incidents.split(",") if i] or sorted(p.name for p in (ROOT / "recordings").iterdir())
    run_id = run_id or f"{datetime.now(UTC):%Y%m%d-%H%M}"
    raise typer.Exit(run(ROOT, run_id, variants.split(","), chosen, trials, model, effort, parallel, typer.echo))


if __name__ == "__main__":
    os.chdir(ROOT)
    app()
