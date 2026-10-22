"""The single place in the codebase that talks to the Claude API.

Everything else depends on the small `LLM` protocol below rather than on the
Anthropic SDK directly. That gives us two things:
  * tests can swap in a fake LLM that returns scripted responses (no API key,
    no cost, fully deterministic), and
  * switching models or API features is a one-file change.
"""

from __future__ import annotations

from typing import Any, Protocol

import anthropic
from anthropic.types.beta import BetaMessage

# Models that support the server-side refusal fallback (see `create` below).
_FALLBACK_MODELS = {"claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}


class LLM(Protocol):
    model: str

    def create(
        self, *, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> BetaMessage: ...


class ClaudeLLM:
    def __init__(
        self,
        model: str = "claude-opus-5-5",
        effort: str = "medium",
        max_tokens: int = 16_000,
        client: anthropic.Anthropic | None = None,
    ):
        self.model = model
        self.effort = effort
        self.max_tokens = max_tokens
        # Reads ANTHROPIC_API_KEY from the environment. The SDK retries rate limits
        # (429) and server errors (5xx) with exponential backoff on its own.
        self.client = client or anthropic.Anthropic(max_retries=4)

    def create(
        self, *, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> BetaMessage:
        extra: dict[str, Any] = {}
        if self.model in _FALLBACK_MODELS:
            # If a safety classifier wrongly declines a request, the API re-runs it on
            # a fallback model instead of failing - a false positive doesn't become an
            # outage. "default" lets Anthropic pick the right fallback for the category.
            extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}

        return self.client.beta.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            messages=messages,
            tools=tools,
            # Adaptive thinking: the model decides how much to reason before acting.
            # "summarized" returns a readable summary of that reasoning, which we show
            # in the CLI and save in traces.
            thinking={"type": "adaptive", "display": "summarized"},
            output_config={"effort": self.effort},
            # Prompt caching: the system prompt, tool definitions and earlier turns are
            # re-sent on every step of the loop. Caching them makes repeat reads ~95%
            # cheaper and faster.
            cache_control={"type": "ephemeral"},
            **extra,
        )
