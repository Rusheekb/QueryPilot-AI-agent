"""The agent loop, driven by a scripted FakeLLM instead of the real API."""

from __future__ import annotations

from querypilot.agent import Agent
from tests.fakes import FakeLLM, message, text, thinking, tool_use


def test_explores_queries_and_answers(tools):
    llm = FakeLLM(
        [
            message(
                thinking("I should look at the schema."),
                text("Checking the tables."),
                tool_use("list_tables"),
            ),
            message(tool_use("run_sql", sql="SELECT COUNT(*) AS n FROM customers")),
            message(text("We have **600** customers.")),
        ]
    )
    events = []
    result = Agent(llm, tools, on_event=events.append).run("How many customers?")

    assert result.ok
    assert result.answer == "We have **600** customers."
    assert result.trace.model_calls == 3
    assert result.trace.tool_calls == 2
    assert [e.type for e in events] == [
        "thinking", "text", "tool_call", "tool_result", "tool_call", "tool_result", "answer",
    ]  # fmt: skip


def test_tool_results_are_sent_back_with_matching_ids(tools):
    call = tool_use("run_sql", sql="SELECT COUNT(*) AS n FROM customers")
    llm = FakeLLM([message(call), message(text("600"))])
    Agent(llm, tools).run("How many customers?")

    second_request = llm.requests[1]["messages"]
    assert [m["role"] for m in second_request] == ["user", "assistant", "user"]
    tool_result = second_request[2]["content"][0]
    assert tool_result["type"] == "tool_result"
    assert tool_result["tool_use_id"] == call["id"]
    assert "600" in tool_result["content"]
    assert tool_result["is_error"] is False


def test_parallel_tool_calls_return_in_one_message(tools):
    llm = FakeLLM(
        [
            message(
                tool_use("describe_table", table_name="orders"),
                tool_use("describe_table", table_name="customers"),
            ),
            message(text("done")),
        ]
    )
    Agent(llm, tools).run("Describe orders and customers")
    results_message = llm.requests[1]["messages"][-1]
    assert results_message["role"] == "user"
    assert len(results_message["content"]) == 2


def test_tool_errors_are_fed_back_so_the_model_can_recover(tools):
    llm = FakeLLM(
        [
            message(tool_use("run_sql", sql="SELECT nme FROM products")),
            message(tool_use("run_sql", sql="SELECT COUNT(name) FROM products")),
            message(text("There are 52 products.")),
        ]
    )
    result = Agent(llm, tools).run("How many products?")
    error_result = llm.requests[1]["messages"][-1]["content"][0]
    assert error_result["is_error"] is True
    assert "no such column" in error_result["content"]
    assert result.ok


def test_stops_at_max_steps(tools):
    llm = FakeLLM([message(tool_use("list_tables")) for _ in range(3)])
    result = Agent(llm, tools, max_steps=3).run("Loop forever")
    assert result.stop_reason == "max_steps"
    assert not result.ok
    assert len(llm.requests) == 3


def test_stops_when_budget_is_spent(tools):
    # 1M input tokens on Opus 5.5 costs $4, far above the $0.50 budget.
    llm = FakeLLM(
        [message(tool_use("list_tables"), input_tokens=1_000_000), message(text("never reached"))]
    )
    result = Agent(llm, tools, max_cost_usd=0.50).run("Expensive question")
    assert result.stop_reason == "budget"
    assert len(llm.requests) == 1


def test_refusal_is_reported_not_crashed(tools):
    llm = FakeLLM([message(stop_reason="refusal")])
    result = Agent(llm, tools).run("Something the model declines")
    assert result.stop_reason == "refusal"
    assert "declined" in result.answer


def test_follow_up_questions_reuse_history(tools):
    llm = FakeLLM([message(text("600 customers.")), message(text("321 are in the USA."))])
    agent = Agent(llm, tools)
    first = agent.run("How many customers?")
    agent.run("How many are in the USA?", history=first.messages)

    second_request = llm.requests[1]["messages"]
    assert [m["role"] for m in second_request] == ["user", "assistant", "user"]
    assert second_request[0]["content"] == "How many customers?"


def test_trace_tracks_tokens_and_cost(tools, settings):
    llm = FakeLLM([message(text("hi"), input_tokens=10_000, output_tokens=1_000)])
    result = Agent(llm, tools).run("hello")
    assert result.trace.usage.input_tokens == 10_000
    # 10k input * $4/M + 1k output * $20/M = $0.04 + $0.02
    assert abs(result.trace.cost_usd - 0.06) < 1e-9
    path = result.trace.save(settings.trace_dir)
    assert path.exists() and '"answer": "hi"' in path.read_text()


def test_system_prompt_and_tools_are_stable_across_steps(tools):
    llm = FakeLLM([message(tool_use("list_tables")), message(text("done"))])
    Agent(llm, tools).run("q")
    # Identical system prompt + tools on every step is what lets the prompt cache hit.
    assert llm.requests[0]["system"] == llm.requests[1]["system"]
    assert llm.requests[0]["tools"] == llm.requests[1]["tools"]
