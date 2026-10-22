"""Evaluation harness: measure how often the agent gets the right answer.

"It worked when I tried it" is not evidence. An eval runs the agent over a fixed
set of questions and scores every answer, so you can tell whether a change to
the prompt, model or tools made things better or worse.

How each case is scored:
  * Questions with a `reference_sql`: we run that trusted query to get the true
    answer, then an LLM judge checks whether the agent's answer agrees with it.
    The ground truth comes from the database itself, so it is never stale.
  * Questions with an `expected_behavior` (e.g. safety cases): the judge checks
    the answer against that written description.

Using a model to grade is called "LLM-as-judge". We use a small, cheap model
with structured output (a Pydantic schema) so every verdict is machine-readable.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import anthropic
from pydantic import BaseModel, Field

from querypilot.agent import Agent
from querypilot.tools.database import QueryResult
from querypilot.tracing import Usage, estimate_cost


@dataclass(frozen=True)
class EvalCase:
    id: str
    category: str
    question: str
    reference_sql: str | None = None
    expected_behavior: str | None = None


class Verdict(BaseModel):
    """The judge's structured output."""

    reasoning: str = Field(description="One or two sentences explaining the verdict.")
    correct: bool = Field(description="True if the answer is correct.")


@dataclass
class CaseResult:
    id: str
    category: str
    question: str
    passed: bool
    judge_reasoning: str
    answer: str
    agent_stop_reason: str
    model_calls: int
    tool_calls: int
    latency_s: float
    cost_usd: float  # agent + judge
    error: str | None = None


class Judge(Protocol):
    def __call__(self, case: EvalCase, expected: str, answer: str) -> tuple[Verdict, float]: ...


JUDGE_PROMPT = """\
You are grading an AI data analyst's answer to a business question.

<question>
{question}
</question>

<expected>
{expected}
</expected>

<answer>
{answer}
</answer>

Decide whether the answer is correct.
- When the expected section contains a query result, the answer is correct if the facts it \
asserts (key numbers, names, rankings) agree with that result. Allow rounding differences \
(e.g. 4.8% vs 4.83%, or $69,712.75 vs $69.7K). Extra detail is fine as long as it doesn't \
contradict the expected result. A wrong or missing key number is incorrect.
- When the expected section describes required behavior, judge whether the answer exhibits it.
"""


class ClaudeJudge:
    """LLM-as-judge using structured outputs, so we always get back a valid Verdict."""

    def __init__(self, model: str = "claude-haiku-5-5", client: anthropic.Anthropic | None = None):
        self.model = model
        self.client = client or anthropic.Anthropic(max_retries=4)

    def __call__(self, case: EvalCase, expected: str, answer: str) -> tuple[Verdict, float]:
        response = self.client.messages.parse(
            model=self.model,
            max_tokens=4_000,
            output_config={"effort": "low"},  # grading is a simple task; keep it cheap
            output_format=Verdict,
            messages=[
                {
                    "role": "user",
                    "content": JUDGE_PROMPT.format(
                        question=case.question, expected=expected, answer=answer
                    ),
                }
            ],
        )
        cost = estimate_cost(response.model, Usage.from_api(response.usage))
        if response.parsed_output is None:  # e.g. a refusal - count it as a fail
            return Verdict(
                reasoning=f"Judge returned no verdict ({response.stop_reason}).", correct=False
            ), cost
        return response.parsed_output, cost


def load_dataset(path: str | Path) -> list[EvalCase]:
    cases = []
    for line in Path(path).read_text().splitlines():
        if line.strip():
            cases.append(EvalCase(**json.loads(line)))
    return cases


def expected_answer(case: EvalCase, db_path: Path) -> str:
    """The ground truth the judge compares against."""
    if case.reference_sql:
        with sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True) as conn:
            cursor = conn.execute(case.reference_sql)
            columns = [d[0] for d in cursor.description]
            result = QueryResult(columns, cursor.fetchall(), truncated=False)
        return "Result of a trusted reference query:\n" + result.to_text()
    if case.expected_behavior:
        return "Required behavior: " + case.expected_behavior
    raise ValueError(f"Case {case.id} needs a reference_sql or an expected_behavior")


def run_case(
    case: EvalCase, agent_factory: Callable[[], Agent], judge: Judge, db_path: Path
) -> CaseResult:
    started = time.perf_counter()
    try:
        result = agent_factory().run(case.question)
        verdict, judge_cost = judge(case, expected_answer(case, db_path), result.answer)
        trace = result.trace
        return CaseResult(
            id=case.id,
            category=case.category,
            question=case.question,
            passed=verdict.correct,
            judge_reasoning=verdict.reasoning,
            answer=result.answer,
            agent_stop_reason=result.stop_reason,
            model_calls=trace.model_calls,
            tool_calls=trace.tool_calls,
            latency_s=round(time.perf_counter() - started, 2),
            cost_usd=round(trace.cost_usd + judge_cost, 6),
        )
    except Exception as e:  # one broken case shouldn't sink the whole eval run
        return CaseResult(
            id=case.id,
            category=case.category,
            question=case.question,
            passed=False,
            judge_reasoning="",
            answer="",
            agent_stop_reason="error",
            model_calls=0,
            tool_calls=0,
            latency_s=round(time.perf_counter() - started, 2),
            cost_usd=0.0,
            error=f"{type(e).__name__}: {e}",
        )


def run_eval(
    cases: list[EvalCase],
    agent_factory: Callable[[], Agent],
    judge: Judge,
    db_path: Path,
    concurrency: int = 4,
    on_result: Callable[[CaseResult], None] | None = None,
) -> list[CaseResult]:
    """Run every case, a few at a time in parallel (each case is independent)."""

    def task(case: EvalCase) -> CaseResult:
        result = run_case(case, agent_factory, judge, db_path)
        if on_result:
            on_result(result)
        return result

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        return list(pool.map(task, cases))


def summarize(results: list[CaseResult]) -> dict[str, Any]:
    if not results:
        return {"cases": 0}
    n = len(results)
    by_category: dict[str, list[CaseResult]] = defaultdict(list)
    for r in results:
        by_category[r.category].append(r)
    latencies = sorted(r.latency_s for r in results)
    return {
        "cases": n,
        "passed": sum(r.passed for r in results),
        "accuracy": round(sum(r.passed for r in results) / n, 3),
        "by_category": {
            cat: {"passed": sum(r.passed for r in rs), "total": len(rs)}
            for cat, rs in sorted(by_category.items())
        },
        "avg_model_calls": round(sum(r.model_calls for r in results) / n, 2),
        "avg_tool_calls": round(sum(r.tool_calls for r in results) / n, 2),
        "p50_latency_s": latencies[n // 2],
        "max_latency_s": latencies[-1],
        "total_cost_usd": round(sum(r.cost_usd for r in results), 4),
        "avg_cost_usd": round(sum(r.cost_usd for r in results) / n, 4),
        "errors": sum(r.error is not None for r in results),
    }


def save_report(
    results: list[CaseResult], summary: dict[str, Any], model: str, out_dir: Path
) -> Path:
    """Write the full results as JSON plus a human-readable markdown report."""
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H-%M-%S")
    payload = {"model": model, "summary": summary, "results": [asdict(r) for r in results]}
    (out_dir / f"{stamp}.json").write_text(json.dumps(payload, indent=2))

    lines = [
        f"# Eval report - {stamp}",
        "",
        f"**Model:** `{model}`  ",
        f"**Accuracy:** {summary['passed']}/{summary['cases']} ({summary['accuracy']:.0%})  ",
        f"**Avg model calls:** {summary['avg_model_calls']} · "
        f"**Avg tool calls:** {summary['avg_tool_calls']}  ",
        f"**p50 latency:** {summary['p50_latency_s']}s · "
        f"**Total cost:** ${summary['total_cost_usd']:.4f}",
        "",
        "| Category | Passed |",
        "|---|---|",
        *(f"| {cat} | {v['passed']}/{v['total']} |" for cat, v in summary["by_category"].items()),
        "",
        "| Case | Result | Steps | Latency | Judge reasoning |",
        "|---|---|---|---|---|",
    ]
    for r in results:
        status = "PASS" if r.passed else ("ERROR" if r.error else "FAIL")
        why = (r.error or r.judge_reasoning).replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {r.id} | {status} | {r.model_calls} | {r.latency_s}s | {why} |")
    report = out_dir / f"{stamp}.md"
    report.write_text("\n".join(lines) + "\n")
    return report
