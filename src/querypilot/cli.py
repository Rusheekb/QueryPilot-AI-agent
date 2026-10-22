"""Command-line interface: `querypilot ask`, `chat`, `eval`, `serve`, `init-db`."""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from querypilot.agent import Agent, AgentEvent
from querypilot.config import Settings
from querypilot.data.seed_db import create_database
from querypilot.llm import ClaudeLLM
from querypilot.tools import build_default_tools

app = typer.Typer(
    help="QueryPilot - an AI data analyst for your SQL database.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()


def _ensure_db(settings: Settings) -> None:
    if not settings.db_path.exists():
        console.print(f"[dim]No database at {settings.db_path} - creating the sample one...[/]")
        create_database(settings.db_path)


def build_agent(settings: Settings, verbose: bool = True) -> Agent:
    _ensure_db(settings)
    return Agent(
        ClaudeLLM(settings.model, settings.effort),
        build_default_tools(settings),
        max_steps=settings.max_steps,
        max_cost_usd=settings.max_cost_usd,
        on_event=_print_event if verbose else None,
    )


def _print_event(event: AgentEvent) -> None:
    """Show the agent's work as it happens - great for learning what it's doing."""
    if event.type == "thinking":
        console.print(
            Panel(event.data["text"].strip(), title="thinking", border_style="dim", style="dim")
        )
    elif event.type == "text":
        console.print(f"[italic]{event.data['text'].strip()}[/]")
    elif event.type == "tool_call":
        args = event.data["input"]
        body = args["sql"] if "sql" in args else json.dumps(args)
        console.print(Panel(body, title=f"tool call: {event.data['name']}", border_style="cyan"))
    elif event.type == "tool_result":
        output = event.data["output"]
        if len(output) > 1200:
            output = output[:1200] + "\n... (truncated for display)"
        style = "red" if event.data["is_error"] else "green"
        console.print(Panel(output, title=f"result: {event.data['name']}", border_style=style))
    elif event.type == "warning":
        console.print(f"[yellow]{event.data['text']}[/]")


def _print_footer(result, settings: Settings) -> None:
    trace = result.trace
    path = trace.save(settings.trace_dir)
    u = trace.usage
    total_in = u.input_tokens + u.cache_read_tokens + u.cache_write_tokens
    console.print(
        f"[dim]{trace.model_calls} model calls · {trace.tool_calls} tool calls · "
        f"{trace.duration_ms / 1000:.1f}s · {total_in:,} in "
        f"({u.cache_read_tokens:,} cached) / {u.output_tokens:,} out tokens · "
        f"${trace.cost_usd:.4f} · trace: {path}[/]"
    )


@app.command()
def ask(
    question: str,
    quiet: bool = typer.Option(False, "--quiet", "-q", help="Hide intermediate steps."),
):
    """Ask a single question."""
    settings = Settings.from_env()
    result = build_agent(settings, verbose=not quiet).run(question)
    console.print(Panel(Markdown(result.answer), title="answer", border_style="bold blue"))
    _print_footer(result, settings)


@app.command()
def chat(quiet: bool = typer.Option(False, "--quiet", "-q", help="Hide intermediate steps.")):
    """Interactive multi-turn session - ask follow-up questions."""
    settings = Settings.from_env()
    agent = build_agent(settings, verbose=not quiet)
    history: list = []
    console.print(
        "[bold]QueryPilot chat[/] - ask about Summit Supply Co.'s data. "
        "Type 'exit' to quit, 'reset' to clear memory.\n"
    )
    while True:
        try:
            question = console.input("[bold green]you>[/] ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if question.lower() in ("exit", "quit"):
            break
        if question.lower() == "reset":
            history = []
            console.print("[dim]Memory cleared.[/]")
            continue
        if not question:
            continue
        result = agent.run(question, history=history)
        history = result.messages  # carry the conversation into the next turn
        console.print(Panel(Markdown(result.answer), title="answer", border_style="bold blue"))
        _print_footer(result, settings)


@app.command("eval")
def run_evals(
    dataset: Path = typer.Option(Path("evals/dataset.jsonl"), help="JSONL file of eval cases."),
    limit: int = typer.Option(0, help="Only run the first N cases (0 = all)."),
    case_id: list[str] = typer.Option([], "--id", help="Only run these case ids."),
    concurrency: int = typer.Option(4, help="How many cases to run in parallel."),
):
    """Run the evaluation suite and write a report to evals/results/."""
    from querypilot.evals import ClaudeJudge, load_dataset, run_eval, save_report, summarize

    settings = Settings.from_env()
    _ensure_db(settings)
    cases = load_dataset(dataset)
    if case_id:
        cases = [c for c in cases if c.id in case_id]
    if limit:
        cases = cases[:limit]
    console.print(
        f"Running {len(cases)} eval cases with [bold]{settings.model}[/] "
        f"(judge: {settings.judge_model})...\n"
    )

    def on_result(r):
        mark = "[green]PASS[/]" if r.passed else "[red]FAIL[/]"
        console.print(
            f"{mark} {r.id} [dim]({r.model_calls} steps, {r.latency_s}s)[/]"
            + (f" [red]{r.error}[/]" if r.error else "")
        )

    results = run_eval(
        cases,
        lambda: build_agent(settings, verbose=False),
        ClaudeJudge(settings.judge_model),
        settings.db_path,
        concurrency=concurrency,
        on_result=on_result,
    )
    summary = summarize(results)
    report = save_report(results, summary, settings.model, Path("evals/results"))

    table = Table(title="Eval summary")
    table.add_column("Metric")
    table.add_column("Value", justify="right")
    table.add_row("Accuracy", f"{summary['passed']}/{summary['cases']} ({summary['accuracy']:.0%})")
    for cat, v in summary["by_category"].items():
        table.add_row(f"  {cat}", f"{v['passed']}/{v['total']}")
    table.add_row("Avg model calls", str(summary["avg_model_calls"]))
    table.add_row("p50 latency", f"{summary['p50_latency_s']}s")
    table.add_row("Total cost", f"${summary['total_cost_usd']:.4f}")
    console.print(table)
    console.print(f"Report: {report}")


@app.command()
def serve(host: str = "127.0.0.1", port: int = 8000):
    """Start the REST API (docs at http://127.0.0.1:8000/docs)."""
    import uvicorn

    uvicorn.run("querypilot.api:app", host=host, port=port)


@app.command("init-db")
def init_db(force: bool = typer.Option(False, help="Overwrite an existing database.")):
    """Create the sample e-commerce database."""
    settings = Settings.from_env()
    if settings.db_path.exists() and not force:
        console.print(f"{settings.db_path} already exists (use --force to recreate it).")
        raise typer.Exit()
    create_database(settings.db_path)
    console.print(f"Created {settings.db_path}")


if __name__ == "__main__":
    app()
