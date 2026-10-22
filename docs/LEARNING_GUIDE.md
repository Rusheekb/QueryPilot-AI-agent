# QueryPilot learning guide

This guide takes you from "I've called an LLM API" to "I can design, build, evaluate and
explain an AI agent." It has four parts:

1. [How to learn with an AI coding assistant](#part-1-how-to-learn-with-an-ai-coding-assistant)
2. [Core concepts](#part-2-core-concepts) behind every AI agent
3. [Code walkthrough](#part-3-code-walkthrough), the files in reading order, with check-yourself questions
4. [Hands-on labs](#part-4-hands-on-labs), exercises that make the code yours

Work through it in order. Don't move on from a section until you can answer its questions
without looking.

---

## Part 1: How to learn with an AI coding assistant

An AI assistant wrote the first version of this code. That's normal now: most AI engineering
teams build with AI assistants every day. The skill employers want is *not* "can type code
from memory". It's this:

> Can you direct an AI to build the right thing, verify that it's correct, and explain and
> own every line?

### The loop to practice

1. **Specify.** Say what you want, the constraints, and how you'll know it works. Vague
   prompts get vague code.
2. **Read the diff.** Read every line the AI produces. If you can't explain a line, ask about
   it before you accept it.
3. **Verify.** Run the tests. Write a test for the new behavior. Try to break it.
4. **Own it.** Make at least one change yourself so the code reflects *your* decisions.

### Prompts that work well while you study this repo

- *"Explain `src/querypilot/agent.py` line by line as if I'm a junior engineer. Stop after
  each function and ask me a question to check my understanding."*
- *"What would break if I removed the `is_error` field from tool results? Show me how to
  test it."*
- *"Quiz me with 5 interview questions about this agent loop. Don't give answers until I try."*
- *"I think X does Y because Z. Am I right?"* Stating your own understanding first is how
  you find the gaps.
- *"Don't write the code. Give me hints so I can implement Lab 3 myself."*

### Traps to avoid

- **Accepting code you don't understand.** In an interview, "the AI wrote that part" is a
  red flag. Not being able to explain your own project is far worse than having used AI.
- **Skipping verification.** AI-written code can look right and still be wrong. Tests and
  evals are how you know.
- **Prompting with no context.** Point the assistant at the specific files and say what
  you've already tried.

---

## Part 2: Core concepts

### 2.1 What an LLM API call actually is

A call to the Claude Messages API is a single HTTP request that contains:

- `model`: which model to use (`claude-opus-5-5`)
- `system`: standing instructions (the job description)
- `messages`: the conversation so far, alternating `user` and `assistant` turns
- `tools` (optional): functions the model is allowed to ask you to call
- `max_tokens`: an upper bound on the length of the reply

The response holds a list of **content blocks** (`text`, `thinking`, `tool_use`, ...) and a
**`stop_reason`** that says why the model stopped generating.

**The API is stateless.** It remembers nothing between calls, so you send the whole
conversation every time. "Memory" in a chatbot is just the client keeping a list and
re-sending it.

**Tokens** are the unit of everything: pricing, limits and speed. A token is roughly ¾ of a
word. Input tokens (what you send) and output tokens (what the model writes) are priced
separately, and output costs about 5× more.

### 2.2 What makes something an "agent"

```text
Plain LLM call:  question ──▶ model ──▶ answer
Agent:           question ──▶ model ──▶ wants a tool? ──yes──▶ run it ──┐
                                 ▲                                       │
                                 └──────────── result ◀──────────────────┘
                                         no ──▶ answer
```

An agent is **an LLM running in a loop, choosing actions (tools) based on what it has
observed so far**. The model decides *what* to do next, and your code decides *how* each
action is executed and *when* to stop.

A useful rule from Anthropic's guidance: don't build an agent when a single call or a fixed
workflow will do. Agents fit open-ended tasks where you can't script the steps in advance.
"Answer any question about this database" is like that, because you can't know ahead of time
which tables and queries a question needs.

### 2.3 Tool use (function calling)

You describe each tool with a **name**, a **description** and a **JSON Schema** for its
inputs. The model never runs anything itself. It writes a `tool_use` block that says
"please call `run_sql` with `{"sql": "SELECT ..."}`", and *your code* runs it and replies
with a `tool_result` block carrying the same `tool_use_id`.

```jsonc
// assistant turn (from the model)
{"type": "tool_use", "id": "toolu_01", "name": "run_sql", "input": {"sql": "SELECT COUNT(*) FROM orders"}}
// next user turn (from your code)
{"type": "tool_result", "tool_use_id": "toolu_01", "content": "COUNT(*)\n5000\n(1 row)"}
```

Key points:
- **The description is a prompt.** The model chooses tools based on the descriptions, so
  write them for the model: say what the tool does, when to use it and what its limits are.
- **`strict: true`** makes the API guarantee the model's arguments match your schema.
- **Errors are information.** Return them as `tool_result` with `is_error: true`. The model
  reads the error and adapts.
- **Parallel calls.** The model may ask for several tools at once. Send *all* the results
  back in *one* user message.

### 2.4 Stop reasons: how a model turn can end

| `stop_reason` | Meaning | What the agent does |
|---|---|---|
| `tool_use` | The model wants tool results | Run the tools and loop again |
| `end_turn` | The model is done | Return the answer |
| `max_tokens` | The reply hit the length limit | Stop, or raise `max_tokens` |
| `refusal` | A safety classifier declined the request | Stop gracefully (the fallback already tried another model) |

Every agent loop is, at heart, a `while` loop with a `match` on `stop_reason`.

### 2.5 Thinking and effort

Modern Claude models can **think** before answering: they reason privately, then act.
QueryPilot uses *adaptive* thinking, where the model decides how much to think, and controls
the depth with **effort** (`low` → `max`). More effort usually means more accurate answers
on hard questions, but more tokens and more latency. Choosing an effort level is an
engineering trade-off, and you measure it with evals (see Lab 4).

We request `display: "summarized"` so the API returns a readable summary of that reasoning.
The CLI shows it and the traces store it, which is very useful for debugging.

### 2.6 Context window and memory

The **context window** is the maximum number of tokens the model can see at once: system
prompt, tools and the entire conversation. Long agent runs fill it with tool results.
QueryPilot keeps results small (a row cap, compact formatting) and tells the model to
aggregate in SQL rather than fetch raw rows. That is **context engineering**: deciding what
goes into the window.

QueryPilot's memory is the `messages` list. `AgentResult.messages` is passed back as
`history` for follow-up questions.

### 2.7 Prompt caching

Each step of the loop re-sends the same system prompt, the same tools and an ever-growing
conversation. **Prompt caching** lets the API reuse work it already did on a repeated prefix,
so cached input tokens cost about 5% of normal and process faster. Caching matches byte
for byte from the start of the request, which is why:

- the system prompt contains no timestamps or per-user data,
- the tool list is always in the same order, and
- the history is **append-only**: we never edit earlier turns.

You can see it working in the CLI footer: `18,420 in (12,960 cached)`.

### 2.8 Guardrails

An agent takes actions, so you must limit what those actions can do.

- **Capability limits:** the database tools physically cannot write (4 layers, see
  `database.py`).
- **Loop limits:** `max_steps` stops infinite loops, and `max_cost_usd` stops a runaway bill.
- **Prompt-injection resistance:** the system prompt says data is not instructions. More
  importantly, even a successful injection can't do damage, because the tools can't write.
  **Never rely on the prompt alone for safety.** Enforce limits in code.

### 2.9 Evals

An **eval** is a test suite for model behavior. Because LLM outputs vary and are free-form,
you can't `assertEqual` on them. Instead you:

1. Build a **dataset** of inputs with known-good expectations.
2. Run the agent on every case.
3. **Score** each output. Here an **LLM-as-judge** compares the answer with ground truth that
   comes from a trusted SQL query.
4. Track **accuracy, latency and cost** together, and compare across changes.

Evals turn "I think the new prompt is better" into "accuracy went from 82% to 94% and cost
per question fell 30%." That sentence is what hiring managers want to hear.

### 2.10 Observability

When an agent gets something wrong you need to see the whole run: each thought, each tool
call with its inputs and outputs, and the timing and cost of each step. QueryPilot writes one
JSON **trace** per run to `traces/`. Production teams use tools like OpenTelemetry,
Langfuse or LangSmith for this. The idea is the same.

---

## Part 3: Code walkthrough

Read the files in this order. For each one, read the code *first*, then answer the questions.
Ask your AI assistant when you're stuck, but try first.

### Step 1: `src/querypilot/data/seed_db.py` (skim, 10 min)
Generates a fake outdoor-gear store with customers, products, orders, order items and
reviews. Note the *seed*: the database is identical on every run, so eval answers are stable.

- [ ] Why does deterministic data matter for evals?
- [ ] Name two patterns deliberately hidden in the data.

### Step 2: `src/querypilot/tools/base.py` (20 min)
`Tool` (what the model sees, plus the handler it doesn't), `ToolRegistry` (looks up and runs
a tool by name), and `ToolError` (an error the model should see).

- [ ] What three fields of a `Tool` are sent to the API? Which field never is?
- [ ] Why does `execute` catch `ToolError` and return a result instead of raising?
- [ ] Why must the order of `definitions()` stay stable?

### Step 3: `src/querypilot/tools/database.py` (40 min, important)
The read-only database and the four guardrail layers.

- [ ] Walk through what happens to `WITH x AS (SELECT 1) DELETE FROM orders`. Which layer
      stops it?
- [ ] Why open a new connection per query?
- [ ] What does the progress handler do, and why is it needed?
- [ ] Why cap rows at 50 instead of returning everything?
- [ ] Run `pytest tests/test_database.py -v` and match each test to a layer.

### Step 4: `src/querypilot/llm.py` (20 min)
The only code that calls Claude. Read each parameter of `create` and its comment.

- [ ] What is the `LLM` Protocol for? Find where the tests use a different implementation.
- [ ] What happens on a refusal when `fallbacks="default"` is set?
- [ ] What does `cache_control` do here, and how would you confirm it works?

### Step 5: `src/querypilot/prompts.py` (15 min)
- [ ] Why do the business definitions exist? What would go wrong without them? (You'll test
      this in Lab 2.)
- [ ] Why is there no date or timestamp in the prompt?
- [ ] Which line defends against prompt injection, and why isn't that line enough on its own?

### Step 6: `src/querypilot/agent.py` (60 min, the heart of the project)
Read `Agent.run` until you could rewrite it from memory. Then try exactly that: close the
file and write the loop on paper.

- [ ] Why do we append `response.content` (all blocks) and not just the text?
- [ ] What happens if the model calls two tools in one turn?
- [ ] Trace the run when `run_sql` fails. Where does the error go?
- [ ] Which two guardrails stop a run early, and where are they checked?
- [ ] How do follow-up questions "remember" the earlier conversation?

### Step 7: `src/querypilot/tracing.py` (20 min)
- [ ] How is cost computed from usage? Why price by `response.model` and not by the model
      we requested?
- [ ] Open a JSON file in `traces/` after a real run and find the thinking, tool calls and
      cost.

### Step 8: `src/querypilot/evals.py` (40 min)
- [ ] Why store `reference_sql` instead of the expected number?
- [ ] How do the safety cases get graded without a reference query?
- [ ] Why use a different, cheaper model as the judge? What are the risks of LLM-as-judge?
- [ ] What does `concurrency` speed up, and why are the cases safe to run in parallel?

### Step 9: `src/querypilot/cli.py` and `src/querypilot/api.py` (20 min)
Thin layers over `Agent`. Note how both reuse the same core.

- [ ] Where does the API keep conversation history? What breaks if you run 2 server
      processes?

### Step 10: `tests/` (30 min)
Start with `tests/fakes.py`, then `tests/test_agent.py`.

- [ ] How does `FakeLLM` let us test the loop without an API key?
- [ ] Pick one test and explain in one sentence what bug it would catch.

---

## Part 4: Hands-on labs

Do these yourself. Use your AI assistant for hints and code review, not for the whole answer.
After each lab, run `pytest` and commit your work with a clear message.

### Lab 1: Run it and read a trace (beginner)
1. Set up `.env`, then run `querypilot ask "Which country has the most customers?"`.
2. Open the newest file in `traces/`. Find every model call, its `stop_reason` and its cost.
3. Run `querypilot chat`, ask a question, then a follow-up that only makes sense with
   memory ("and the second most?").

### Lab 2: Break it on purpose (beginner)
1. Delete the `<business_definitions>` section from the system prompt and run
   `querypilot eval`. Which cases fail? Why? Restore it.
2. Set `QUERYPILOT_MAX_STEPS=2` and ask a hard question. What happens?
3. Ask it to delete data. Watch which guardrail responds.

### Lab 3: Add a new tool (intermediate)
Add `column_values(table_name, column_name)`, which returns the distinct values (top 20 by
frequency) of a column. It helps the model learn that `status` can be `'completed'`,
`'shipped'`, and so on.
- Implement it in `database.py` and register it in `make_database_tools`.
- Validate the table and column names (don't interpolate untrusted input!).
- Add tests to `tests/test_tools.py`.
- Run evals. Did accuracy or step count change?

### Lab 4: Run an experiment (intermediate)
Compare effort levels: `QUERYPILOT_EFFORT=low querypilot eval` versus the default `medium`.
Record accuracy, average model calls, p50 latency and cost in the README table. Write two
sentences on which setting you'd ship and why. **This is the kind of result to put on a
resume.**

### Lab 5: Add eval cases (intermediate)
Add 5 new cases to `evals/dataset.jsonl`: at least one ambiguous question and one that
needs three or more tables. Verify each `reference_sql` by hand. Find a question the agent
gets *wrong*, then improve the prompt or tools until it passes without breaking other
cases.

### Lab 6: Parallel tool execution (intermediate)
When the model requests several tools in one turn, `_run_tools` runs them one after another.
Use `concurrent.futures.ThreadPoolExecutor` to run them concurrently while keeping the
results in the original order. Add a test.

### Lab 7: Streaming (advanced)
Switch `ClaudeLLM.create` to `client.beta.messages.stream(...)` and print text as it arrives,
then use `stream.get_final_message()` to return the same `BetaMessage` the loop expects.
Why does streaming improve *perceived* latency but not total latency?

### Lab 8: Compare with the SDK tool runner (advanced)
Rewrite the agent with the Anthropic SDK's tool runner
(`client.beta.messages.tool_runner` with `@beta_tool` functions). Compare the two versions:
what does the runner give you for free, and what control do you give up (step limits,
budget, tracing)?

### Lab 9: Human in the loop (advanced)
Before running any query whose result exceeds 10,000 rows (hint: run `SELECT COUNT(*)` on it
first), ask the user to approve. In the CLI, prompt y/n. Return "user declined" as the tool
result if they refuse. Watch how the model adapts.

### Lab 10: A web UI (advanced)
Build a small Streamlit or React front end that calls `POST /ask`, shows the answer as
markdown, lists the tool calls in an expander, and keeps the `session_id` for follow-ups.
Record a 30-second GIF for the README. Recruiters love a visual demo.

---

## Glossary

| Term | Meaning |
|---|---|
| **Agent** | An LLM in a loop that chooses tools based on what it has observed |
| **Tool / function calling** | The model asks your code to run a function, and your code returns the result |
| **Context window** | The maximum number of tokens the model can see in one request |
| **Context engineering** | Choosing what information goes into the context, and how |
| **Prompt caching** | Reusing processing of a repeated prompt prefix for lower cost and latency |
| **Adaptive thinking** | The model decides how much to reason before responding |
| **Effort** | The setting that trades reasoning depth against cost and latency |
| **Guardrail** | A hard limit enforced in code (not by prompting) |
| **Prompt injection** | Malicious instructions hidden in input or data that try to hijack the model |
| **Eval** | An automated test suite that scores model behavior on a dataset |
| **LLM-as-judge** | Using a model to grade another model's output against a rubric or reference |
| **Trace** | A recorded, step-by-step log of an agent run |
| **Golden dataset** | Curated inputs with known-correct expectations, used for evals |
