from __future__ import annotations

from querypilot.tools.base import Tool, ToolRegistry, object_schema


def test_definitions_are_valid_strict_tools(tools):
    for definition in tools.definitions():
        assert definition["strict"] is True
        schema = definition["input_schema"]
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])
    assert tools.names == ["list_tables", "describe_table", "run_sql", "create_chart"]


def test_list_tables(tools):
    result = tools.execute("list_tables", {})
    assert not result.is_error
    for table in ("customers", "orders", "order_items", "products", "reviews"):
        assert table in result.content


def test_describe_table_shows_columns_and_foreign_keys(tools):
    result = tools.execute("describe_table", {"table_name": "orders"})
    assert "customer_id INTEGER" in result.content
    assert "customer_id -> customers.customer_id" in result.content


def test_describe_unknown_table_is_a_recoverable_error(tools):
    result = tools.execute("describe_table", {"table_name": "users"})
    assert result.is_error
    assert "Unknown table" in result.content and "customers" in result.content


def test_run_sql_errors_become_error_results_not_exceptions(tools):
    result = tools.execute("run_sql", {"sql": "DROP TABLE orders"})
    assert result.is_error
    assert "read-only" in result.content


def test_unknown_tool_and_bad_arguments(tools):
    assert tools.execute("send_email", {}).is_error
    assert tools.execute("run_sql", {"query": "SELECT 1"}).is_error


def test_create_chart_writes_png(tools, settings):
    result = tools.execute(
        "create_chart",
        {
            "sql": "SELECT category, COUNT(*) AS n FROM products GROUP BY category",
            "chart_type": "bar",
            "x_column": "category",
            "y_column": "n",
            "title": "Products",
        },
    )
    assert not result.is_error, result.content
    pngs = list(settings.output_dir.glob("*.png"))
    assert len(pngs) == 1 and pngs[0].stat().st_size > 1000


def test_create_chart_rejects_missing_column(tools):
    result = tools.execute(
        "create_chart",
        {
            "sql": "SELECT category FROM products",
            "chart_type": "bar",
            "x_column": "category",
            "y_column": "revenue",
            "title": "x",
        },
    )
    assert result.is_error and "revenue" in result.content


def test_registry_with_custom_tool():
    echo = Tool(
        "echo",
        "Echo text back.",
        object_schema({"text": {"type": "string"}}),
        handler=lambda text: text.upper(),
    )
    assert ToolRegistry([echo]).execute("echo", {"text": "hi"}).content == "HI"
