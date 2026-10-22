# Talking about QueryPilot: resume and interview prep

## Resume bullets

Fill in the bracketed numbers from **your own** eval runs (`querypilot eval`). Never put
numbers on a resume that you haven't measured.

> **QueryPilot: Autonomous AI Data Analyst** · Python, Claude API, FastAPI, SQLite · [github link]
> - Built a tool-using LLM agent from scratch (no frameworks) that answers natural-language
>   business questions by exploring a SQL schema, writing and self-correcting queries, and
>   generating charts. It reaches **[X]% accuracy** on a [17]-case eval suite.
> - Designed an evaluation harness with database-derived ground truth and an LLM-as-judge
>   (structured outputs), tracking accuracy, latency and cost per question. Used it to tune
>   reasoning effort, cutting cost per question by **[Y]%** with **[no / Z-point]** accuracy
>   loss.
> - Implemented defense-in-depth guardrails for model-generated SQL (static validation,
>   read-only connections, a SQLite authorizer and query timeouts), plus step and dollar
>   budgets, verified by 47 offline tests that use a fake LLM.
> - Added observability (per-run traces with token, cache and cost accounting) and prompt
>   caching, which served **[W]%** of input tokens from cache. Shipped as a CLI, a REST API
>   (FastAPI) and a Docker image, with CI on GitHub Actions.

Pick the 2 or 3 bullets that best fit the job description. Lead with the agent and the evals.

## The 60-second pitch

> "I built an AI data analyst agent. You ask a business question in English, and it explores
> the database schema, writes SQL, runs it, fixes its own errors and gives you an answer with
> the query it used. I wrote the agent loop myself on the Claude API instead of using a
> framework, because I wanted to understand exactly how tool calling, stopping conditions and
> error recovery work.
>
> The two parts I'm proudest of are safety and evaluation. On safety, the agent can't modify
> data no matter what the prompt says, because there are four layers enforced in code. On
> evaluation, I built a suite where the ground truth comes from trusted SQL queries and an
> LLM judge grades each answer. That let me make decisions with data. For example, I compared
> effort levels and found [your finding]."

## Likely interview questions

**What is an agent, and how is it different from a chatbot?**
An agent is an LLM in a loop that decides which actions to take based on what it has
observed so far. A chatbot maps a message to a reply. My agent might make five tool calls,
hit an SQL error, fix its query and verify the result before it answers.

**Walk me through your agent loop.**
Send the conversation and tool definitions to the model. Check `stop_reason`. On `tool_use`,
run each requested tool, append all results in one user message (matched by `tool_use_id`),
and loop. On `end_turn`, return the text. On `refusal` or `max_tokens`, stop gracefully.
Before every iteration I check the step limit and the cost budget.

**Why didn't you use LangChain or another framework?**
I wanted to understand the mechanics. The loop is short, and owning it gave me exact control
over stopping, error handling, tracing and cost. In a team I'd evaluate frameworks or the
SDK's tool runner on whether they make those things easier or harder to see.

**How do you stop the model from running destructive SQL?**
I never rely on the prompt for that. There are four layers in code: a keyword check, a
read-only connection, a SQLite authorizer that denies any non-read operation (which catches
`WITH ... DELETE`, something the keyword check misses), and a timeout plus row cap. Each
layer has its own tests.

**What about prompt injection?**
The system prompt tells the model that data isn't instructions, but the real defense is
capability limits: even a fully hijacked model only has read-only tools. Least privilege
matters more than prompt wording.

**How do you know your agent works?**
With evals. Each case has a reference SQL query whose result is the ground truth. A cheaper
model judges whether the agent's answer agrees, using structured output so the verdict is
machine-readable. I track accuracy by category along with latency and cost. I also have
offline unit tests with a scripted fake LLM for the deterministic parts.

**What are the weaknesses of LLM-as-judge?**
The judge can be wrong, lenient, or biased toward confident or long answers. I limit that
by giving it concrete ground truth instead of asking for an open-ended opinion, keeping
the rubric narrow, and spot-checking verdicts by hand. With more time I'd measure how often
the judge agrees with human labels.

**How do you control cost and latency?**
Prompt caching (a stable system prompt, a fixed tool order, append-only history), effort
tuning measured with evals, a row cap that keeps tool results small, and a per-run dollar
budget. Traces show where the tokens go.

**What happens when a tool fails?**
The error goes back to the model as a `tool_result` with `is_error: true`. It reads
something like "no such column: nme" and corrects the query on the next step. Errors are
observations, not crashes.

**How would you take this to production?**
Persist sessions in Redis or Postgres, add authentication and rate limiting, stream
responses, run evals in CI on every prompt change, send traces to a real observability
backend, connect to a read replica with a dedicated read-only database user, and add a
semantic layer so the model knows business metrics without exploring the schema every time.

**What would you improve next?**
Run parallel tool calls concurrently, cache a schema summary to cut exploration steps, add
more and harder eval cases (ambiguous questions, multi-hop joins), and add human approval
for expensive queries.

## Be honest about AI assistance

If asked, say plainly that you built it with an AI coding assistant, and then show that you
understand it. A good answer: *"I used Claude as a pair programmer. I directed the design,
read and tested every change, and then extended it myself. I added [your lab work]."* What
interviewers care about is whether you can reason about the system. Work through the
learning guide until you can explain any file without notes.
