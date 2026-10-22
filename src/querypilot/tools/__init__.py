"""The agent's tools. `build_default_tools` wires them all together."""

from __future__ import annotations

from querypilot.config import Settings
from querypilot.tools.base import Tool, ToolError, ToolRegistry, ToolResult
from querypilot.tools.charts import make_chart_tool
from querypilot.tools.database import ReadOnlyDatabase, make_database_tools

__all__ = [
    "ReadOnlyDatabase",
    "Tool",
    "ToolError",
    "ToolRegistry",
    "ToolResult",
    "build_default_tools",
]


def build_default_tools(settings: Settings) -> ToolRegistry:
    db = ReadOnlyDatabase(settings.db_path, settings.max_rows, settings.query_timeout_s)
    return ToolRegistry([*make_database_tools(db), make_chart_tool(db, settings.output_dir)])
