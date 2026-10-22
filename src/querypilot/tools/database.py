"""Read-only SQL access for the agent, with layered safety guardrails.

Letting an LLM write SQL against a real database is risky, so we use
"defense in depth" - several independent layers, any one of which blocks a
destructive query on its own:

  1. A cheap up-front check: only a single SELECT / WITH statement is accepted.
  2. The connection is opened in SQLite's read-only mode (mode=ro).
  3. An authorizer callback rejects every operation that isn't a plain read,
     which catches things layer 1 misses (e.g. "WITH x AS (...) DELETE ...").
  4. A timeout aborts runaway queries, and a row cap keeps results small enough
     to fit in the model's context window.
"""

from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from querypilot.tools.base import Tool, ToolError, object_schema

# SQLite operations the authorizer allows for agent-written queries. Everything
# else (INSERT, UPDATE, DELETE, DROP, CREATE, PRAGMA, ATTACH, ...) is denied.
_ALLOWED_ACTIONS = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    sqlite3.SQLITE_RECURSIVE,  # recursive CTEs
}

_LEADING_KEYWORD = re.compile(r"^\s*(?:--[^\n]*\n\s*|/\*.*?\*/\s*)*(\w+)", re.DOTALL)


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[tuple[Any, ...]]
    truncated: bool  # True if there were more rows than we returned

    def to_text(self, max_cell_chars: int = 80) -> str:
        """Render as a compact pipe-separated table - easy for the model to read."""
        if not self.columns:
            return "Query returned no columns."
        lines = [" | ".join(self.columns)]
        for row in self.rows:
            lines.append(" | ".join(_format_cell(v, max_cell_chars) for v in row))
        summary = f"({len(self.rows)} row{'s' if len(self.rows) != 1 else ''}"
        if self.truncated:
            summary += (
                f"; truncated - only the first {len(self.rows)} rows are shown. "
                "Use aggregation, ORDER BY or LIMIT to narrow the result"
            )
        return "\n".join(lines) + "\n" + summary + ")"


def _format_cell(value: Any, max_chars: int) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, float):
        value = round(value, 4)
    text = str(value)
    return text if len(text) <= max_chars else text[: max_chars - 3] + "..."


def validate_sql(sql: str) -> str:
    """Layer 1: reject anything that isn't obviously a single read-only query."""
    sql = sql.strip().rstrip(";").strip()
    if not sql:
        raise ToolError("The SQL query is empty.")
    match = _LEADING_KEYWORD.match(sql)
    keyword = match.group(1).upper() if match else ""
    if keyword not in ("SELECT", "WITH"):
        raise ToolError(
            f"Only read-only SELECT queries are allowed (got a query starting with '{keyword}'). "
            "This database is read-only: you cannot modify, insert or delete data."
        )
    if not sqlite3.complete_statement(sql + ";") or ";" in sql:
        # A ';' inside the body usually means a second statement was smuggled in.
        # (A literal ';' in a string would also trip this - an acceptable trade-off.)
        raise ToolError("Only a single SQL statement is allowed per call.")
    return sql


def _authorizer(action: int, *_args: Any) -> int:
    """Layer 3: SQLite calls this for every operation a statement will perform."""
    return sqlite3.SQLITE_OK if action in _ALLOWED_ACTIONS else sqlite3.SQLITE_DENY


class ReadOnlyDatabase:
    def __init__(self, path: str | Path, max_rows: int = 50, timeout_s: float = 5.0):
        self.path = Path(path)
        if not self.path.exists():
            raise FileNotFoundError(
                f"Database not found at {self.path}. Run `querypilot init-db` to create it."
            )
        self.max_rows = max_rows
        self.timeout_s = timeout_s

    def _connect(self) -> sqlite3.Connection:
        # Layer 2: mode=ro means SQLite itself refuses to write to the file.
        # A fresh connection per call keeps this safe to use from many threads.
        return sqlite3.connect(f"file:{self.path.resolve()}?mode=ro", uri=True)

    def table_names(self) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        return [r[0] for r in rows]

    def describe(self, table: str) -> dict[str, Any]:
        """Columns, foreign keys and a few sample rows. Trusted code: no authorizer needed."""
        if table not in self.table_names():
            raise ToolError(f"Unknown table '{table}'. Tables: {', '.join(self.table_names())}")
        with self._connect() as conn:
            # `table` is safe to interpolate: we just checked it's a real table name.
            columns = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
            fks = conn.execute(f'PRAGMA foreign_key_list("{table}")').fetchall()
            count = conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            sample = conn.execute(f'SELECT * FROM "{table}" LIMIT 3')
            sample_cols = [d[0] for d in sample.description]
            sample_rows = sample.fetchall()
        return {
            "columns": [(c[1], c[2], bool(c[5])) for c in columns],  # (name, type, is_pk)
            "foreign_keys": [(f[3], f[2], f[4]) for f in fks],  # (column, ref_table, ref_col)
            "row_count": count,
            "sample": QueryResult(sample_cols, sample_rows, truncated=False),
        }

    def run_query(self, sql: str) -> QueryResult:
        """Run untrusted (model-written) SQL with every guardrail switched on."""
        sql = validate_sql(sql)
        deadline = time.monotonic() + self.timeout_s
        with self._connect() as conn:
            conn.set_authorizer(_authorizer)
            # Layer 4: SQLite calls this every N instructions; returning 1 aborts.
            conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10_000)
            try:
                cursor = conn.execute(sql)
                rows = cursor.fetchmany(self.max_rows + 1)
            except sqlite3.DatabaseError as e:
                message = str(e)
                if "not authorized" in message:
                    raise ToolError(
                        "Query rejected: only read-only operations are allowed on this database."
                    ) from e
                if "interrupted" in message:
                    raise ToolError(
                        f"Query timed out after {self.timeout_s}s. Simplify it or add filters."
                    ) from e
                raise ToolError(f"SQL error: {message}") from e
            columns = [d[0] for d in cursor.description or []]
        return QueryResult(columns, rows[: self.max_rows], truncated=len(rows) > self.max_rows)


def make_database_tools(db: ReadOnlyDatabase) -> list[Tool]:
    def list_tables() -> str:
        lines = []
        for name in db.table_names():
            lines.append(f"- {name} ({db.describe(name)['row_count']} rows)")
        return "Tables in the database:\n" + "\n".join(lines)

    def describe_table(table_name: str) -> str:
        info = db.describe(table_name)
        lines = [f"Table {table_name} ({info['row_count']} rows)", "Columns:"]
        for name, col_type, is_pk in info["columns"]:
            lines.append(f"  - {name} {col_type}{' PRIMARY KEY' if is_pk else ''}")
        if info["foreign_keys"]:
            lines.append("Foreign keys:")
            for col, ref_table, ref_col in info["foreign_keys"]:
                lines.append(f"  - {col} -> {ref_table}.{ref_col}")
        lines += ["Sample rows:", info["sample"].to_text()]
        return "\n".join(lines)

    def run_sql(sql: str) -> str:
        return db.run_query(sql).to_text()

    return [
        Tool(
            name="list_tables",
            description="List every table in the database with its row count. "
            "Call this first if you don't know the schema yet.",
            input_schema=object_schema(),
            handler=list_tables,
        ),
        Tool(
            name="describe_table",
            description="Show a table's columns, types, primary key, foreign keys and 3 sample "
            "rows. Use it before writing SQL against a table you haven't inspected.",
            input_schema=object_schema(
                {
                    "table_name": {"type": "string", "description": "Exact table name."},
                }
            ),
            handler=describe_table,
        ),
        Tool(
            name="run_sql",
            description=f"Run one read-only SQLite SELECT query and get the results back. "
            f"At most {db.max_rows} rows are returned, so aggregate in SQL rather "
            f"than fetching raw rows. Write/DDL statements are rejected.",
            input_schema=object_schema(
                {
                    "sql": {"type": "string", "description": "A single SQLite SELECT statement."},
                }
            ),
            handler=run_sql,
        ),
    ]
