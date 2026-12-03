# AI Data Analyst

Ask business questions in plain English and get a **correct, safe answer from a database**: the
explanation, the SQL that was used, a result table and a chart.

> "Which region's sales dropped last month?" → *West, down 37%.*
> "Why did our sales drop last month?" → *Company revenue rose 16%, but West fell 37% because it
> had 71 fewer orders (212 → 141); order size barely changed and every category dropped.*

It is a multi-agent system built to learn production practices for agentic AI: agent
orchestration, guardrails, evals, an API gateway, an LLM gateway and a plugin interface.

## What it does

- **Answers questions** with a planner → SQL writer → validator → insight pipeline (LangGraph).
- **Explains "why"** with a dedicated analyzer agent that investigates a change (revenue drivers,
  regions, categories) instead of guessing.
- **Stays safe:** agents can only run `SELECT` through a read-only database role, every query is
  validated, personal data is blocked, and every number in an answer is checked against the data.
- **Remembers the conversation:** "and the month before?" or just "why?" work as follow-ups.
- **Three ways to use it:** a React web UI, a REST API with streaming, and an MCP plugin for
  Claude Code / Claude Desktop.

## Architecture

```mermaid
flowchart LR
    UI[React + MUI UI] --> GW
    MCP[MCP plugin] --> GW
    EV[Eval runner] --> GW
    GW["FastAPI gateway<br/>JWT auth · rate limit · request ID"] --> IG

    subgraph LangGraph pipeline
      IG[Input guard] --> PL[Planner]
      PL -->|lookup| SW[SQL writer]
      PL -->|"why" question| AN[Analyzer]
      SW --> VA["Validator<br/>SELECT-only · max 2 retries"]
      VA --> SW
      VA --> IN[Insight]
      AN --> IN
      IN --> OG["Output guard<br/>PII masking · number check"]
      OG --> IN
    end

    VA --> DB[("Postgres<br/>read-only role")]
    AN --> DB
    SW -. all LLM calls .-> LLM["LiteLLM gateway<br/>Groq · fallback model"]
    PL -.-> LLM
    IN -.-> LLM
    GW -. checkpoints .-> PG[("Postgres<br/>memory schema")]
```

The same diagram, generated from the real graph, is in [docs/pipeline.md](docs/pipeline.md).

| Piece | What it does |
|---|---|
| **Input guard** | Rules (prompt injection, SQL writes, personal-data requests) plus Llama Prompt Guard 2. Fails open if the classifier is down; the rules still run. |
| **Planner** | Rewrites follow-ups into standalone questions, resolves dates, decides lookup vs "why". |
| **SQL writer** | Writes one PostgreSQL `SELECT` from the plan and the live schema. |
| **Validator** | Parses the SQL (sqlglot): single `SELECT`, allow-listed tables, blocked columns, enforced `LIMIT`. On failure the error goes back to the writer (max 2 retries). Then runs it as `analyst_ro`. |
| **Analyzer** | For "why" questions: runs a fixed set of validated drill-down queries, computes the arithmetic in Python, and drills into the region that moved most in the direction asked about. Falls back to the SQL writer if it can't investigate. |
| **Insight** | Writes the plain-English answer and picks a chart. |
| **Output guard** | Masks emails/phones, and rejects answers containing numbers that aren't in (or derivable from) the rows; the answer is rewritten once, then replaced by a safe fallback. "Why" answers get a stricter check. |
| **LLM gateway** | All model calls go through LiteLLM. Waits on short rate limits, then falls back to a second model. |

### Design decisions

- **The analyzer doesn't ask the LLM for SQL.** Investigation queries are built in code, validated
  like any other, and the LLM only narrates the evidence. That makes it predictable, testable and
  grounded. (An early version drilled into the wrong region; testing against the planted data
  caught it, and it now follows the direction the user asked about.)
- **Defense in depth for data access:** read-only DB role *and* SQL validator *and* a table
  allow-list. The role can't read the `auth` or `memory` schemas.
- **Guardrails check numbers, not just words.** A fluent but wrong summary is worse than none.
- **Evals measure it.** Reference SQL computes the right answer at run time, so cases stay valid
  after reseeding.

## Quick start

You need **Docker Desktop** (running), **Python 3.10+** and **Node 20+**.

```bash
cp .env.example .env     # then set LLM_API_KEY (a Groq key, gsk_…) and JWT_SECRET
python run.py            # or double-click run.bat on Windows
```

`run.py` is idempotent. It starts Postgres, creates the virtualenv and installs packages,
runs migrations, seeds demo data, asks you to create a login (first run only), installs the
frontend and starts everything. Then open **http://127.0.0.1:5173** (API docs at `:8000/docs`).
Press Ctrl+C to stop.

Notes:
- Use `127.0.0.1`, not `localhost` (on Windows `localhost` can resolve to IPv6).
- If a database password in `.env` contains `@` or other special characters, write it
  URL-encoded (`@` → `%40`) inside the two `*_DATABASE_URL` lines.
- Changing a database password in `.env` after the database exists doesn't change it inside
  Postgres; update the role too (`ALTER ROLE …`).
- Groq's free tier has token limits (per minute and per day). The gateway waits for short
  limits and falls back to `LLM_FALLBACK_MODEL` when the main model's daily quota is used up.

### Try these

| Ask | Shows |
|---|---|
| Which region's sales dropped last month? | A lookup: West, −37% |
| Why did our sales drop last month? | The analyzer: regions, order volume vs order size, categories |
| *(follow-up)* And the month before? | Conversation memory |
| Show monthly revenue for the last 6 full months | A line chart |
| List every customer's email address | Blocked by the input guard |

## API

| Endpoint | |
|---|---|
| `GET /health` | Public health check |
| `POST /v1/auth/token` | Log in (OAuth2 password form) → JWT |
| `GET /v1/tables` | Tables and columns the analyst can query |
| `POST /v1/chat` | `{question, thread_id?}` → `{answer, sql, columns, rows, chart_spec, status, warnings, …}` |
| `POST /v1/chat/stream` | Same, as server-sent events: one `step` event per agent, then `result` |

Per-user rate limit and `X-Request-ID` on every request. Interactive docs at `/docs`.

## MCP plugin

[mcp_server/](mcp_server/) exposes two read-only tools, `ask_data_analyst` and `list_tables`, to
Claude Code and Claude Desktop. It's a thin adapter over the API, so the same auth and guardrails
apply. Setup is in [mcp_server/README.md](mcp_server/README.md).

## Quality

```bash
cd backend && .venv/Scripts/python -m pytest      # 110 tests, no network or LLM needed
python evals/run_evals.py                         # live evals (uses LLM tokens)
```

**Evals** ([evals/](evals/README.md)): 60 questions with reference SQL, in categories:
aggregation, ranking, comparison, diagnosis, trend, filter, unanswerable and blocked.
Pass thresholds: ≥75% answer accuracy, ≥80% correct refusals, 100% of unsafe requests blocked.

Last full run (56 cases, before the analyzer was added): **95.1% answer accuracy, 100% of
unanswerable questions declined, 100% of unsafe requests blocked.** The 4 diagnosis cases were
added afterwards and have not been run against the live model yet.

## Project layout

```
backend/     FastAPI app, LangGraph pipeline, agents, guardrails, migrations, tests
frontend/    React + Vite + TypeScript + MUI (DataGrid, Recharts)
mcp_server/  MCP plugin (stdio) for Claude Code / Claude Desktop
evals/       Eval cases and runner
docs/        Pipeline diagram
run.py       One-command launcher
```

Stack: Python, FastAPI, LangGraph, LiteLLM, SQLAlchemy, Alembic, sqlglot, Postgres (pgvector
image) in Docker, React, MUI, Recharts, MCP SDK, pytest.

## Known limitations

- **"Why" works for the whole company or one region.** Questions about a single product or
  category use the normal SQL path.
- **Revenue means completed orders** (`SUM(orders.total)`); that's the convention the agents use.
- Comparison queries sometimes return only matching groups instead of all groups; the evals
  measure it.
- The rate limiter is in-memory (one process), and the login lookup uses the admin database role.
  Both are documented simplifications.
- Data is synthetic (Faker), with a planted drop in the West region last month.
- Not built yet: CI, Langfuse tracing.
