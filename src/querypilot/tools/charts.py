"""A tool that turns a SQL query into a PNG chart.

Tools don't have to just fetch information - they can also produce artifacts.
The model decides what to plot; our code does the plotting deterministically.
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # render to files, no display needed (works on servers and in CI)
import matplotlib.pyplot as plt  # noqa: E402

from querypilot.tools.base import Tool, ToolError, object_schema  # noqa: E402
from querypilot.tools.database import ReadOnlyDatabase  # noqa: E402


def make_chart_tool(db: ReadOnlyDatabase, output_dir: Path) -> Tool:
    def create_chart(sql: str, chart_type: str, x_column: str, y_column: str, title: str) -> str:
        result = db.run_query(sql)
        if not result.rows:
            raise ToolError("The query returned no rows, so there is nothing to plot.")
        for column in (x_column, y_column):
            if column not in result.columns:
                raise ToolError(
                    f"Column '{column}' is not in the query result. "
                    f"Columns returned: {', '.join(result.columns)}"
                )

        xs = [str(row[result.columns.index(x_column)]) for row in result.rows]
        try:
            ys = [float(row[result.columns.index(y_column)] or 0) for row in result.rows]
        except (TypeError, ValueError) as e:
            raise ToolError(f"Column '{y_column}' must be numeric to plot it.") from e

        fig, ax = plt.subplots(figsize=(10, 5.5))
        if chart_type == "line":
            ax.plot(xs, ys, marker="o", color="#2563eb")
        elif chart_type == "horizontal_bar":
            ax.barh(xs[::-1], ys[::-1], color="#2563eb")
        else:
            ax.bar(xs, ys, color="#2563eb")
        ax.set_title(title)
        if chart_type == "horizontal_bar":
            ax.set_xlabel(y_column)
        else:
            ax.set_xlabel(x_column)
            ax.set_ylabel(y_column)
            if len(xs) > 6:
                plt.setp(ax.get_xticklabels(), rotation=45, ha="right")
        ax.grid(axis="y" if chart_type != "horizontal_bar" else "x", alpha=0.3)
        fig.tight_layout()

        output_dir.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "chart"
        path = output_dir / f"{slug}-{uuid.uuid4().hex[:6]}.png"
        fig.savefig(path, dpi=120)
        plt.close(fig)
        note = " (data was truncated to the first rows)" if result.truncated else ""
        return f"Chart saved to {path} with {len(xs)} data points{note}."

    return Tool(
        name="create_chart",
        description="Plot the result of a read-only SQL query and save it as a PNG. Use it when "
        "the user asks for a chart/visualization, or when a trend is much clearer "
        "as a picture. The query should return one label column and one numeric "
        "column. Mention the saved file path in your answer.",
        input_schema=object_schema(
            {
                "sql": {
                    "type": "string",
                    "description": "SELECT query producing the data to plot.",
                },
                "chart_type": {
                    "type": "string",
                    "enum": ["bar", "horizontal_bar", "line"],
                    "description": "line for trends over time; bar for comparisons.",
                },
                "x_column": {"type": "string", "description": "Result column used for labels."},
                "y_column": {"type": "string", "description": "Result column with numeric values."},
                "title": {"type": "string", "description": "Chart title."},
            }
        ),
        handler=create_chart,
    )
