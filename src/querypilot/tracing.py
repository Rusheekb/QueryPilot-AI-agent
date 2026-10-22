"""Observability: record every step an agent run takes, plus tokens and cost.

When an agent gives a wrong answer you need to see *why*: which tools it called,
with what arguments, what came back, and what it was thinking. A trace answers
that. We save one JSON file per run in traces/ so you can inspect it later.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# USD per 1M tokens: (input, output, cache write, cache read).
# Approximate list prices - check https://www.anthropic.com/pricing before relying on them.
PRICING: dict[str, tuple[float, float, float, float]] = {
    "claude-fable-5-1": (10.00, 50.00, 12.50, 1.00),
    "claude-opus-5-5": (4.00, 20.00, 5.00, 0.20),
    "claude-opus-5": (5.00, 25.00, 6.25, 0.50),
    "claude-opus-4-8": (5.00, 25.00, 6.25, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00, 2.50, 0.20),
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),
}


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0

    @classmethod
    def from_api(cls, usage: Any) -> Usage:
        return cls(
            input_tokens=usage.input_tokens or 0,
            output_tokens=usage.output_tokens or 0,
            cache_write_tokens=usage.cache_creation_input_tokens or 0,
            cache_read_tokens=usage.cache_read_input_tokens or 0,
        )

    def __add__(self, other: Usage) -> Usage:
        return Usage(*(a + b for a, b in zip(astuple(self), astuple(other), strict=True)))


def astuple(usage: Usage) -> tuple[int, int, int, int]:
    return (
        usage.input_tokens,
        usage.output_tokens,
        usage.cache_write_tokens,
        usage.cache_read_tokens,
    )


def estimate_cost(model: str, usage: Usage) -> float:
    """Dollar cost of one API call. Unknown models are counted as $0."""
    prices = PRICING.get(model)
    if prices is None:
        return 0.0
    return sum(tokens * price for tokens, price in zip(astuple(usage), prices, strict=True)) / 1e6


@dataclass
class Step:
    kind: str  # "model" or "tool"
    name: str  # model id, or tool name
    duration_ms: int
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class RunTrace:
    question: str
    model: str
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    started_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    steps: list[Step] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    cost_usd: float = 0.0
    answer: str = ""
    stop_reason: str = ""
    duration_ms: int = 0
    _t0: float = field(default_factory=time.perf_counter, repr=False)

    @property
    def model_calls(self) -> int:
        return sum(1 for s in self.steps if s.kind == "model")

    @property
    def tool_calls(self) -> int:
        return sum(1 for s in self.steps if s.kind == "tool")

    def record_model_call(self, response: Any, duration_ms: int) -> None:
        usage = Usage.from_api(response.usage)
        # Price the call by the model that actually answered (it can differ from
        # the one we asked for if a refusal fallback kicked in).
        cost = estimate_cost(response.model, usage)
        self.usage += usage
        self.cost_usd += cost
        self.steps.append(
            Step(
                "model",
                response.model,
                duration_ms,
                {
                    "stop_reason": response.stop_reason,
                    "usage": asdict(usage),
                    "cost_usd": round(cost, 6),
                    "content": [_block_summary(b) for b in response.content],
                },
            )
        )

    def record_tool_call(
        self, name: str, arguments: dict[str, Any], output: str, is_error: bool, duration_ms: int
    ) -> None:
        self.steps.append(
            Step(
                "tool",
                name,
                duration_ms,
                {
                    "input": arguments,
                    "output": output,
                    "is_error": is_error,
                },
            )
        )

    def finish(self, answer: str, stop_reason: str) -> None:
        self.answer = answer
        self.stop_reason = stop_reason
        self.duration_ms = int((time.perf_counter() - self._t0) * 1000)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("_t0")
        data["cost_usd"] = round(self.cost_usd, 6)
        data["model_calls"] = self.model_calls
        data["tool_calls"] = self.tool_calls
        return data

    def save(self, directory: Path) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{self.started_at[:19].replace(':', '-')}_{self.run_id}.json"
        path.write_text(json.dumps(self.to_dict(), indent=2, default=str))
        return path


def _block_summary(block: Any) -> dict[str, Any]:
    """A JSON-friendly view of one response content block."""
    if block.type == "text":
        return {"type": "text", "text": block.text}
    if block.type == "thinking":
        return {"type": "thinking", "thinking": block.thinking}
    if block.type == "tool_use":
        return {"type": "tool_use", "id": block.id, "name": block.name, "input": block.input}
    return {"type": block.type}
