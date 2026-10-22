"""The building blocks every tool shares.

A "tool" is just three things the model can see (name, description, input
schema) plus one thing it can't: the Python function we run when it asks.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


class ToolError(Exception):
    """An error the model should see and can recover from (bad SQL, unknown table...).

    We send these back to the model as a tool_result with is_error=True instead of
    crashing. The model reads the message and usually fixes its mistake on the
    next step - that self-correction is a big part of what makes agents useful.
    """


@dataclass(frozen=True)
class Tool:
    name: str
    description: str  # the model decides when to call a tool based on this text
    input_schema: dict[str, Any]  # JSON Schema for the arguments
    handler: Callable[..., str]  # called with the arguments as keyword args

    def to_api(self) -> dict[str, Any]:
        """The tool definition in the shape the Claude API expects."""
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
            # strict=True makes the API guarantee the arguments match input_schema.
            "strict": True,
        }


@dataclass(frozen=True)
class ToolResult:
    content: str
    is_error: bool = False


class ToolRegistry:
    """Holds the tools available to the agent and runs them by name."""

    def __init__(self, tools: list[Tool]):
        self._tools = {tool.name: tool for tool in tools}

    def __contains__(self, name: str) -> bool:
        return name in self._tools

    @property
    def names(self) -> list[str]:
        return list(self._tools)

    def definitions(self) -> list[dict[str, Any]]:
        # Keep the order stable: the tool list is part of the prompt prefix, and
        # any change to it invalidates the prompt cache.
        return [tool.to_api() for tool in self._tools.values()]

    def execute(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(
                f"Unknown tool '{name}'. Available: {', '.join(self.names)}", is_error=True
            )
        try:
            return ToolResult(tool.handler(**arguments))
        except ToolError as e:
            return ToolResult(str(e), is_error=True)
        except TypeError as e:  # wrong/missing arguments
            return ToolResult(
                f"Invalid arguments for {name}: {e}. Arguments received: {json.dumps(arguments)}",
                is_error=True,
            )


def object_schema(properties: dict[str, Any] | None = None) -> dict[str, Any]:
    """A JSON Schema object where every property is required (what strict mode wants)."""
    properties = properties or {}
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }
