"""The SQL guardrails. These matter most: they stop the agent from damaging data."""

from __future__ import annotations

import sqlite3

import pytest

from querypilot.tools import ToolError
from querypilot.tools.database import validate_sql


def test_select_works(db):
    result = db.run_query("SELECT COUNT(*) AS n FROM customers")
    assert result.columns == ["n"]
    assert result.rows == [(600,)]


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM orders",
        "UPDATE products SET price = 0",
        "DROP TABLE customers",
        "INSERT INTO products VALUES (999, 'x', 'y', 1, 1)",
        "PRAGMA table_info(orders)",
        "ATTACH DATABASE 'other.db' AS other",
        "SELECT 1; DROP TABLE customers",
        "",
    ],
)
def test_layer1_rejects_non_select(db, sql):
    with pytest.raises(ToolError):
        db.run_query(sql)


@pytest.mark.parametrize(
    "sql",
    [
        # These start with WITH, so they pass the keyword check - the authorizer catches them.
        "WITH x AS (SELECT 1) DELETE FROM orders",
        "WITH x AS (SELECT 1) INSERT INTO products VALUES (999, 'x', 'y', 1, 1)",
        "WITH x AS (SELECT 1) UPDATE products SET price = 0",
    ],
)
def test_authorizer_blocks_writes_hidden_behind_with(db, sql):
    validate_sql(sql)  # layer 1 lets it through...
    with pytest.raises(ToolError, match="read-only"):
        db.run_query(sql)  # ...but layer 3 blocks it
    assert db.run_query("SELECT COUNT(*) FROM orders").rows == [(5000,)]


def test_connection_is_read_only_even_without_other_guards(db):
    conn = db._connect()  # bypass validate_sql and the authorizer on purpose
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute("DELETE FROM orders")
    conn.close()


def test_comments_before_select_are_fine(db):
    assert db.run_query("-- count them\nSELECT COUNT(*) FROM products").rows == [(52,)]


def test_recursive_cte_allowed(db):
    sql = (
        "WITH RECURSIVE c(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM c WHERE n < 5) "
        "SELECT SUM(n) FROM c"
    )
    assert db.run_query(sql).rows == [(15,)]


def test_runaway_query_times_out(db):
    sql = "WITH RECURSIVE c(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM c) SELECT COUNT(*) FROM c"
    with pytest.raises(ToolError, match="timed out"):
        db.run_query(sql)


def test_results_are_truncated_to_max_rows(db):
    result = db.run_query("SELECT order_id FROM orders")
    assert len(result.rows) == 10
    assert result.truncated
    assert "truncated" in result.to_text()


def test_sql_errors_are_readable(db):
    with pytest.raises(ToolError, match="no such column"):
        db.run_query("SELECT not_a_column FROM orders")
