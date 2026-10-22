"""REST API so other programs (a web UI, Slack bot, ...) can use the agent.

Run it with `querypilot serve`, then open http://127.0.0.1:8000/docs for
interactive documentation that FastAPI generates from the models below.
"""

from __future__ import annotations

import threading
import uuid
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel, Field

from querypilot.agent import Agent
from querypilot.config import Settings
from querypilot.data.seed_db import create_database
from querypilot.llm import LLM, ClaudeLLM
from querypilot.tools import build_default_tools


class AskRequest(BaseModel):
    question: str = Field(
        min_length=1, max_length=2000, examples=["What were our top 5 products by revenue in 2025?"]
    )
    session_id: str | None = Field(
        default=None,
        description="Pass the session_id from a previous response to ask a "
        "follow-up question in the same conversation.",
    )


class ToolCallInfo(BaseModel):
    name: str
    input: dict[str, Any]
    is_error: bool


class AskResponse(BaseModel):
    answer: str
    session_id: str
    stop_reason: str
    tool_calls: list[ToolCallInfo]
    model_calls: int
    cost_usd: float
    duration_ms: int


def create_app(settings: Settings | None = None, llm: LLM | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    if not settings.db_path.exists():
        create_database(settings.db_path)
    llm = llm or ClaudeLLM(settings.model, settings.effort)
    tools = build_default_tools(settings)

    # Conversation history per session, kept in memory. A production service would
    # store this in Redis or a database so it survives restarts and scales out.
    sessions: dict[str, list[dict[str, Any]]] = {}
    lock = threading.Lock()

    api = FastAPI(
        title="QueryPilot",
        version="0.1.0",
        description="An AI data analyst that answers questions with SQL.",
    )

    @api.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "model": llm.model}

    # A plain `def` (not `async def`) endpoint: FastAPI runs it in a thread pool, so
    # a slow agent run doesn't block other requests.
    @api.post("/ask", response_model=AskResponse)
    def ask(request: AskRequest) -> AskResponse:
        session_id = request.session_id or uuid.uuid4().hex
        with lock:
            history = sessions.get(session_id, [])
        agent = Agent(llm, tools, max_steps=settings.max_steps, max_cost_usd=settings.max_cost_usd)
        result = agent.run(request.question, history=history)
        with lock:
            sessions[session_id] = result.messages
        result.trace.save(settings.trace_dir)

        return AskResponse(
            answer=result.answer,
            session_id=session_id,
            stop_reason=result.stop_reason,
            tool_calls=[
                ToolCallInfo(name=s.name, input=s.details["input"], is_error=s.details["is_error"])
                for s in result.trace.steps
                if s.kind == "tool"
            ],
            model_calls=result.trace.model_calls,
            cost_usd=round(result.trace.cost_usd, 6),
            duration_ms=result.trace.duration_ms,
        )

    return api


def __getattr__(name: str) -> Any:
    # `uvicorn querypilot.api:app` looks up `app`; build it lazily so importing this
    # module (e.g. in tests) doesn't need an API key.
    if name == "app":
        return create_app()
    raise AttributeError(name)
