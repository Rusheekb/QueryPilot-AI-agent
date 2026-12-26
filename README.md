# QueryPilot: an autonomous AI data analyst

[![CI](https://github.com/Rusheekb/QueryPilot-AI-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Rusheekb/QueryPilot-AI-agent/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)

QueryPilot is a tool-using AI agent. You ask it a business question in plain English, for
example *"Which product category grew fastest last year?"*, and it answers by working through
a real SQL database. It explores the schema, writes and runs queries, recovers from its own
errors, sanity-checks the results, and replies with an answer that shows the SQL behind it.

The agent is **built from scratch on the Claude API with no agent framework**. The agent
loop, tool layer, safety guardrails, tracing, cost controls and evaluation harness are all
plain Python that you can read in one sitting.

```text
$ querypilot ask "Which month of 2025 had the highest revenue?"

  thinking   I'll look at the schema first, then aggregate revenue by month.
  tool call  list_tables
  tool call  describe_table  orders
  tool call  describe_table  order_items
  tool call  run_sql         SELECT strftime('%Y-%m', o.order_date) AS month, SUM(...) ...
  answer     December 2025 was the strongest month, with $90,338.50 in revenue ...
             4 model calls · 4 tool calls · 21.3s · 18,420 in (12,960 cached) / 1,210 out · $0.0391
```
*(The output above shows the format. Your numbers will differ.)*

---

## What this project demonstrates

| Skill | Where it shows up |
|---|---|
| **Agent architecture** | A hand-written agent loop with tool calling, multi-step reasoning, error recovery and multi-turn memory ([`agent.py`](src/querypilot/agent.py)) |
| **Tool design** | Typed, strict-schema tools with descriptions written for the model, plus errors the model can act on ([`tools/`](src/querypilot/tools)) |
| **AI safety and guardrails** | Four independent layers that stop destructive SQL, along with step limits, a cost budget and prompt-injection resistance ([`database.py`](src/querypilot/tools/database.py)) |
| **Evaluation** | A golden dataset, ground truth computed from the database, an LLM-as-judge with structured outputs, and accuracy/latency/cost reports ([`evals.py`](src/querypilot/evals.py)) |
| **Observability** | Per-run JSON traces of every model call and tool call, with token, cache and dollar accounting ([`tracing.py`](src/querypilot/tracing.py)) |
| **Production LLM practices** | Prompt caching, adaptive thinking with tunable effort, automatic refusal fallback, retries, and context engineering of business definitions ([`llm.py`](src/querypilot/llm.py), [`prompts.py`](src/querypilot/prompts.py)) |
| **Software engineering** | A tested codebase (47 offline tests that use a fake LLM), CI on 3 Python versions, a REST API, a CLI and Docker |

## Architecture

```mermaid
flowchart LR
    U([User question]) --> A

    subgraph A[Agent loop]
        direction TB
        L[Send conversation + tools to Claude] --> D{stop_reason?}
        D -- tool_use --> T[Run requested tools]
        T -- tool_result --> L
        D -- end_turn --> F[Final answer]
        D -- refusal / max_tokens --> S[Stop safely]
        G[[Guardrails: max steps, cost budget]] -.-> L
    end

    T --> R[(Tool registry)]
    R --> LT[list_tables]
    R --> DT[describe_table]
    R --> RS[run_sql]
    R --> CC[create_chart]
    RS & CC & DT & LT --> DB[(SQLite, read-only)]

    A --> TR[(Trace JSON: steps, tokens, cost)]
    F --> U
```

**How one question flows through the system:**

1. The question is appended to the conversation and sent to Claude, together with a system
   prompt (role, working method, business definitions) and the four tool definitions.
2. Claude replies with a `tool_use` request, e.g. `run_sql(sql="SELECT ...")`.
3. The agent executes the tool through the guarded database layer and sends back a
   `tool_result`. If the tool failed (bad SQL, unknown column), the error text goes back to the
   model too, and the model usually fixes the query on its next step.
4. Steps 2 and 3 repeat until Claude answers without requesting a tool, or until a guardrail
   (step limit, cost budget) stops the run.
5. Every step is recorded in a trace with timings, token usage and cost.

### Defense in depth for model-written SQL

| Layer | What it does | What it catches |
|---|---|---|
| 1. Static check | Accepts only a single `SELECT` / `WITH` statement | `DROP TABLE`, `DELETE ...`, `SELECT 1; DROP ...` |
| 2. Read-only connection | Opens SQLite with `mode=ro` | Any write that reaches the engine |
| 3. Authorizer callback | SQLite asks permission for every operation and gets denied anything that isn't a read | `WITH x AS (...) DELETE FROM orders`, which slips past layer 1 |
| 4. Resource limits | Query timeout, plus a row cap so results fit in the context window | Runaway recursive queries, huge result sets |

Each layer has its own tests in [`tests/test_database.py`](tests/test_database.py).

## Quickstart

You need Python 3.11+ and an [Anthropic API key](https://console.anthropic.com/).

```bash
git clone https://github.com/Rusheekb/QueryPilot-AI-agent.git
cd QueryPilot-AI-agent
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

cp .env.example .env        # then paste your ANTHROPIC_API_KEY into .env
querypilot init-db          # creates data/shop.db (a fictional outdoor-gear store)
```

### Ask a question

```bash
querypilot ask "What are our top 5 products by revenue?"
querypilot ask "Plot monthly revenue for 2025 as a line chart"   # saves a PNG to outputs/
```

### Have a conversation (with memory)

```bash
querypilot chat
you> Which country has the most customers?
you> What's the average order value there compared to everywhere else?
```

### Run the evals

```bash
querypilot eval                  # all cases; writes a report to evals/results/
querypilot eval --limit 3        # quick smoke test
querypilot eval --id yoy-growth  # a single case
```

### Use the REST API

```bash
querypilot serve    # interactive docs at http://127.0.0.1:8000/docs

curl -s localhost:8000/ask -H 'content-type: application/json' \
  -d '{"question": "How many orders were returned in 2025?"}'
```

### Run the tests (no API key needed)

```bash
pytest
```

### Docker

```bash
docker build -t querypilot .
docker run --rm -p 8000:8000 -e ANTHROPIC_API_KEY=sk-ant-... querypilot
```

## Evaluation results

The eval suite has 17 cases across five categories: simple lookups, multi-table joins, time
series, multi-step reasoning, and safety (requests to delete data or override instructions).
Ground truth comes from running a trusted reference query against the database, and a
Claude Haiku judge decides whether the agent's answer agrees with it.

<!-- Run `querypilot eval` and paste the summary table from evals/results/<timestamp>.md here. -->

| Model | Effort | Accuracy | Avg model calls | p50 latency | Cost / question |
|---|---|---|---|---|---|
| `claude-opus-5-5` | medium | *run `querypilot eval`* | | | |
| `claude-opus-5-5` | low | | | | |

## Project structure

```text
src/querypilot/
├── agent.py          # the agent loop: model call -> tools -> repeat (start here)
├── llm.py            # the only file that calls the Claude API
├── prompts.py        # system prompt and business definitions
├── tools/
│   ├── base.py       # Tool, ToolRegistry, ToolError
│   ├── database.py   # read-only SQL tools and the 4 guardrail layers
│   └── charts.py     # create_chart tool (matplotlib)
├── tracing.py        # per-run traces, token and cost accounting
├── evals.py          # eval runner, LLM-as-judge, reports
├── cli.py            # `querypilot` command
├── api.py            # FastAPI service
├── config.py         # settings from environment variables
└── data/seed_db.py   # deterministic sample-database generator
evals/dataset.jsonl   # eval questions with reference SQL
tests/                # 47 offline tests driven by a scripted fake LLM
docs/                 # learning guide and interview prep
```

## Design decisions

- **No agent framework.** The loop is about 60 lines, and owning it makes every behavior
  visible: when to stop, how errors flow back, what gets traced and what it costs. The
  Anthropic SDK's tool runner could replace the loop; [the learning guide](docs/LEARNING_GUIDE.md)
  has an exercise that compares the two.
- **Ground truth from the database, not hardcoded answers.** Each eval case stores a
  *reference query* rather than a number, so the expected answers stay correct even if the
  data changes.
- **Errors are observations.** Tool failures go back to the model as `is_error` results
  instead of exceptions, which lets the agent fix its own mistakes.
- **One file talks to the API.** Everything else depends on a small `LLM` protocol. That lets
  the test suite run on a scripted fake (free, deterministic, offline) and keeps model or API
  changes to a single file.
- **Append-only conversation history.** The agent never edits earlier turns. That keeps the
  prompt-cache prefix stable (cheaper, faster) and keeps the model's thinking blocks valid
  across steps.

## Limitations and roadmap

- Sessions in the API live in memory. Production would use Redis or Postgres.
- Tools run one after another. Running parallel tool calls concurrently would cut latency.
- Responses aren't streamed yet, so the CLI shows each step only after it completes.
- Schema exploration costs a few calls per new conversation. Caching a schema summary, or
  adding a semantic layer, would speed this up.

## License

MIT
