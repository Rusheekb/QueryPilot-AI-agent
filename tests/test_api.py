from __future__ import annotations

from fastapi.testclient import TestClient

from querypilot.api import create_app
from tests.fakes import FakeLLM, message, text, tool_use


def test_ask_and_follow_up(settings):
    llm = FakeLLM(
        [
            message(tool_use("run_sql", sql="SELECT COUNT(*) FROM customers")),
            message(text("600 customers.")),
            message(text("Still 600.")),
        ]
    )
    client = TestClient(create_app(settings, llm=llm))

    assert client.get("/health").json()["status"] == "ok"

    first = client.post("/ask", json={"question": "How many customers?"}).json()
    assert first["answer"] == "600 customers."
    assert first["tool_calls"][0]["name"] == "run_sql"
    assert first["model_calls"] == 2

    second = client.post(
        "/ask", json={"question": "And now?", "session_id": first["session_id"]}
    ).json()
    assert second["answer"] == "Still 600."
    # The follow-up request carried the whole earlier conversation.
    assert len(llm.requests[2]["messages"]) == 5


def test_rejects_empty_question(settings):
    client = TestClient(create_app(settings, llm=FakeLLM([])))
    assert client.post("/ask", json={"question": ""}).status_code == 422
