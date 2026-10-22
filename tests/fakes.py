"""A fake LLM that replays scripted responses - tests run offline, free and deterministic."""

from __future__ import annotations

import copy
import itertools
from typing import Any

from anthropic.types.beta import BetaMessage

_ids = itertools.count(1)


def text(t: str) -> dict[str, Any]:
    return {"type": "text", "text": t}


def thinking(t: str) -> dict[str, Any]:
    return {"type": "thinking", "thinking": t, "signature": "sig"}


def tool_use(name: str, **arguments: Any) -> dict[str, Any]:
    return {"type": "tool_use", "id": f"toolu_{next(_ids)}", "name": name, "input": arguments}


def message(
    *blocks: dict[str, Any],
    stop_reason: str | None = None,
    input_tokens: int = 1000,
    output_tokens: int = 100,
    model: str = "claude-opus-5-5",
) -> BetaMessage:
    """Build a real SDK response object, exactly like the API would return."""
    if stop_reason is None:
        stop_reason = "tool_use" if any(b["type"] == "tool_use" for b in blocks) else "end_turn"
    return BetaMessage.model_validate(
        {
            "id": f"msg_{next(_ids)}",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": list(blocks),
            "stop_reason": stop_reason,
            "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
        }
    )


class FakeLLM:
    def __init__(self, responses: list[BetaMessage], model: str = "claude-opus-5-5"):
        self.model = model
        self._responses = list(responses)
        self.requests: list[dict[str, Any]] = []  # what the agent sent, for assertions

    def create(
        self, *, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> BetaMessage:
        self.requests.append(
            {"system": system, "messages": copy.deepcopy(messages), "tools": tools}
        )
        if not self._responses:
            raise AssertionError("FakeLLM ran out of scripted responses")
        return self._responses.pop(0)
