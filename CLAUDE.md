# Project: AI Data Analyst (production-style, multi-agent)

## Goal
Business users ask questions in plain English ("Which region's sales dropped last month?") and get a correct, safe answer from a database, with the SQL used, a result table and a chart. I'm a fresher with an AI/ML background, building this in 4-5 days to learn agentic AI (multi-agent, guardrails, evals, database, gateways).

## Users
Non-technical managers, sales/marketing and ops teams. Secondary: data teams, and developers using the MCP plugin.

## Architecture
React+MUI UI / MCP plugin / eval runner -> FastAPI API gateway (JWT auth, rate limit, request ID, INPUT guardrails)
-> LangGraph agents: Planner -> SQL agent -> Validator (SELECT-only, blocked columns, runs on read-only DB, max 2 retries) -> Insight agent (explanation + chart spec)
-> OUTPUT guardrails (mask PII, check answer matches data) -> response streamed via SSE.
All LLM calls go through LiteLLM gateway (routing, fallbacks, cost). Traces in Langfuse. LangGraph checkpoints in Postgres.

## Stack
Backend: Python 3.11, FastAPI, LangGraph, Pydantic, SQLAlchemy, Alembic
DB: Postgres (pgvector image) in Docker; synthetic e-commerce data via Faker (seed.py); read-only role `analyst_ro` for agents
Frontend: React + Vite + TypeScript + MUI, MUI X DataGrid, Recharts
Plugin: MCP server (mcp[cli], httpx), a thin adapter over the FastAPI API
Quality: pytest, ruff, eval suite (50+ questions with known answers, pass thresholds in CI), GitHub Actions

## Repo layout
backend/ frontend/ mcp_server/ evals/ docs/ docker-compose.yml .env.example

## API (contract first, Swagger at /docs)
GET /health, POST /v1/chat -> {answer, sql, rows, chart_spec}, GET /v1/tables

## Rules
- Agents touch data only through the read-only DB user, SELECT only
- Never commit .env or secrets
- Small commits, feature branches, tests/evals per feature

## Plan
Day 1 DB+seed+SQL agent | Day 2 planner/validator/insight in LangGraph | Day 3 gateways+auth | Day 4 guardrails+evals | Day 5 React UI + MCP plugin + README

## Current status
Day 1 done: Postgres in Docker, schema + seed (West sales drop planted last month), analyst_ro role, FastAPI /health + /v1/tables, SQL validator (sqlglot), SQL agent with retry loop (backend/ask.py CLI). LLM: Groq via LiteLLM, model groq/openai/gpt-oss-120b (set in .env). Python 3.10 venv in backend/.venv (3.11 not installed).
Day 2 done: LangGraph pipeline in backend/app/graph.py (planner -> sql_writer -> validator -> insight, retry edge, unanswerable/failed exits); agents in backend/app/agents/; diagram in docs/pipeline.md. Known gap: comparison queries sometimes return only matching groups, not all groups (evals to measure).
Day 3 done: POST /v1/chat + /v1/chat/stream (SSE), JWT auth (users in `auth` schema, create_user.py), per-user rate limit, X-Request-ID logging, LangGraph Postgres checkpoints in `memory` schema (thread_id scoped per user; planner rewrites follow-ups into standalone questions). analyst_ro cannot read `auth` or `memory`. Use 127.0.0.1 not localhost on this Windows machine.
Day 4 done: input_guard node (rules + Llama Prompt Guard 2 via Groq, fail-open) and output_guard node (PII masking, every answer number must be in/derivable from rows, one rewrite then fallback). Eval suite in evals/ (56 cases, reference SQL answer key, thresholds 0.75/0.80/1.00): last full run 95.1% answer accuracy, 100% unanswerable, 100% blocked; both failures fixed (scorer tolerance on counts; price vs cost schema note). Groq free tier = 8k tokens/min: llm.py waits on rate-limit hints; full eval run takes ~10-40 min.
Next: Day 5 React + Vite + MUI UI (SSE streaming chat, DataGrid, Recharts from chart_spec), MCP server plugin, README.

## How to help me
I'm learning. Explain each step briefly before the code, keep steps small, and tell me what to run and what I should see.