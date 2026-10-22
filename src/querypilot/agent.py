"""The agent loop - the heart of the project.

An "agent" is an LLM running in a loop with tools:

    1. Send the conversation (plus tool definitions) to the model.
    2. If the model asks to use tools, run them and append the results.
    3. Repeat until the model answers without asking for a tool.

That's it. Everything else in this file is guardrails (step and cost limits),
observability (tracing, events) and careful handling of the ways a model call
can end (the `stop_reason`).

We write the loop by hand on purpose so every step is visible. The Anthropic
SDK also ships a "tool runner" that does this loop for you - see the learning
guide for when you'd use that instead.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from querypilot.llm import LLM
from querypilot.prompts import SYSTEM_PROMPT
from querypilot.tools import ToolRegistry
from querypilot.tracing import RunTrace


@dataclass(frozen=True)
class AgentEvent:
    """Something that happened during a run. The CLI uses these to show live progress."""

    type: str  # "thinking" | "text" | "tool_call" | "tool_result" | "answer" | "warning"
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentResult:
    answer: str
    # The full conversation, including this run. Pass it back as `history` to ask a
    # follow-up question - that's how the agent "remembers" earlier turns.
    messages: list[dict[str, Any]]
    trace: RunTrace
    # How the run ended: "completed" | "max_steps" | "budget" | "refusal" | "max_tokens"
    stop_reason: str

    @property
    def ok(self) -> bool:
        return self.stop_reason == "completed"


class Agent:
    def __init__(
        self,
        llm: LLM,
        tools: ToolRegistry,
        *,
        system_prompt: str = SYSTEM_PROMPT,
        max_steps: int = 15,
        max_cost_usd: float = 1.00,
        on_event: Callable[[AgentEvent], None] | None = None,
    ):
        self.llm = llm
        self.tools = tools
        self.system_prompt = system_prompt
        self.max_steps = max_steps
        self.max_cost_usd = max_cost_usd
        self.on_event = on_event or (lambda event: None)

    def run(self, question: str, history: list[dict[str, Any]] | None = None) -> AgentResult:
        # The API is stateless: every request carries the whole conversation. We only
        # ever *append* to this list - never edit earlier turns - which keeps the prompt
        # cache valid and is required for the model's thinking blocks to stay valid.
        messages: list[dict[str, Any]] = [*(history or []), {"role": "user", "content": question}]
        trace = RunTrace(question=question, model=self.llm.model)

        for _step in range(self.max_steps):
            if trace.cost_usd >= self.max_cost_usd:
                return self._stop(
                    trace,
                    messages,
                    "budget",
                    f"Stopped: this run hit its ${self.max_cost_usd:.2f} budget.",
                )

            # --- 1. Ask the model what to do next ---
            started = time.perf_counter()
            response = self.llm.create(
                system=self.system_prompt, messages=messages, tools=self.tools.definitions()
            )
            trace.record_model_call(response, _ms_since(started))

            # Append the *entire* response content (thinking + text + tool_use blocks),
            # not just the text. The API needs the tool_use blocks to match our results,
            # and thinking blocks must be passed back unchanged.
            if response.content:
                messages.append({"role": "assistant", "content": response.content})
            self._emit_blocks(response.content, final=response.stop_reason != "tool_use")

            # --- 2. Decide what to do based on why the model stopped ---
            if response.stop_reason == "tool_use":
                tool_results = self._run_tools(response.content, trace)
                # All results go back in ONE user message, one tool_result per tool_use.
                messages.append({"role": "user", "content": tool_results})
                continue  # back to step 1 with the new information

            if response.stop_reason == "refusal":
                return self._stop(
                    trace, messages, "refusal", "The model declined to answer this request."
                )

            if response.stop_reason == "max_tokens":
                return self._stop(
                    trace, messages, "max_tokens", "Stopped: the response hit the max_tokens limit."
                )

            # "end_turn": the model answered without asking for a tool - we're done.
            answer = "\n".join(b.text for b in response.content if b.type == "text").strip()
            trace.finish(answer, "completed")
            self.on_event(AgentEvent("answer", {"text": answer}))
            return AgentResult(answer, messages, trace, "completed")

        return self._stop(
            trace,
            messages,
            "max_steps",
            f"Stopped: reached the limit of {self.max_steps} steps without a final answer.",
        )

    def _run_tools(self, content: list[Any], trace: RunTrace) -> list[dict[str, Any]]:
        results = []
        for block in content:
            if block.type != "tool_use":
                continue
            self.on_event(AgentEvent("tool_call", {"name": block.name, "input": block.input}))
            started = time.perf_counter()
            result = self.tools.execute(block.name, block.input)
            trace.record_tool_call(
                block.name, block.input, result.content, result.is_error, _ms_since(started)
            )
            self.on_event(
                AgentEvent(
                    "tool_result",
                    {
                        "name": block.name,
                        "output": result.content,
                        "is_error": result.is_error,
                    },
                )
            )
            results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": block.id,  # links this result to the model's request
                    "content": result.content,
                    "is_error": result.is_error,
                }
            )
        return results

    def _emit_blocks(self, content: list[Any], final: bool) -> None:
        for block in content:
            if block.type == "thinking" and block.thinking.strip():
                self.on_event(AgentEvent("thinking", {"text": block.thinking}))
            elif block.type == "text" and block.text.strip() and not final:
                # Text alongside a tool call is a progress note ("Checking the tables...").
                # Final-answer text is reported once, via the "answer" event.
                self.on_event(AgentEvent("text", {"text": block.text}))

    def _stop(
        self, trace: RunTrace, messages: list[dict[str, Any]], reason: str, message: str
    ) -> AgentResult:
        trace.finish(message, reason)
        self.on_event(AgentEvent("warning", {"text": message}))
        return AgentResult(message, messages, trace, reason)


def _ms_since(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)
