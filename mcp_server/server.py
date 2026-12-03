"""MCP server: exposes the AI Data Analyst API as tools for MCP clients
(Claude Desktop, Claude Code, ...).

A thin adapter: every question goes through the same FastAPI gateway as the web UI,
so the same auth, rate limits, guardrails and read-only database access apply.

Configuration (environment variables):
  ANALYST_API_URL   default http://127.0.0.1:8000
  ANALYST_USERNAME  an API user (create one with backend/create_user.py)
  ANALYST_PASSWORD
"""
import os

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

API_URL = os.environ.get("ANALYST_API_URL", "http://127.0.0.1:8000").rstrip("/")
USERNAME = os.environ.get("ANALYST_USERNAME", "")
PASSWORD = os.environ.get("ANALYST_PASSWORD", "")
TIMEOUT = httpx.Timeout(180.0, connect=10.0)  # a question can take a while on free-tier models
MAX_PREVIEW_ROWS = 20

server = MCPServer(
    name="ai-data-analyst",
    instructions=(
        "Answers business questions about the company's e-commerce sales database "
        "(regions, customers, products, orders, order items) using read-only SQL. "
        "Pass the returned thread_id to ask follow-up questions in the same conversation."
    ),
)
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)


class AnalystClient:
    """Logs in once, reuses the JWT, and logs in again when it expires."""

    def __init__(self) -> None:
        self._token: str | None = None

    async def _login(self, client: httpx.AsyncClient) -> str:
        if not USERNAME or not PASSWORD:
            raise RuntimeError("Set ANALYST_USERNAME and ANALYST_PASSWORD for the MCP server.")
        r = await client.post(f"{API_URL}/v1/auth/token",
                              data={"username": USERNAME, "password": PASSWORD})
        if r.status_code == 401:
            raise RuntimeError("The analyst API rejected the configured username/password.")
        r.raise_for_status()
        self._token = r.json()["access_token"]
        return self._token

    async def request(self, method: str, path: str, **kwargs) -> httpx.Response:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            token = self._token or await self._login(client)
            for attempt in range(2):
                r = await client.request(method, f"{API_URL}{path}",
                                         headers={"Authorization": f"Bearer {token}"}, **kwargs)
                if r.status_code != 401 or attempt == 1:
                    return r
                token = await self._login(client)  # token expired: log in again once
            return r


api = AnalystClient()


def _error(r: httpx.Response) -> str:
    if r.status_code == 429:
        return f"Rate limited by the analyst API. Try again in {r.headers.get('Retry-After', 'a few')} seconds."
    if r.status_code == 422:
        return "The question must be between 3 and 500 characters."
    if r.status_code == 502:
        return "The analyst's language model is unavailable right now. Try again shortly."
    return f"The analyst API returned an error ({r.status_code})."


def _cell(value) -> str:
    if isinstance(value, float):
        return f"{value:,.2f}"
    if isinstance(value, int) and not isinstance(value, bool):
        return f"{value:,}"
    return "" if value is None else str(value).replace("|", "\\|")


def _markdown_table(columns: list[str], rows: list[list]) -> str:
    lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
    lines += ["| " + " | ".join(_cell(v) for v in row) + " |" for row in rows[:MAX_PREVIEW_ROWS]]
    if len(rows) > MAX_PREVIEW_ROWS:
        lines.append(f"\n({len(rows) - MAX_PREVIEW_ROWS} more rows not shown)")
    return "\n".join(lines)


def format_answer(body: dict) -> str:
    """Render a /v1/chat response as Markdown for the calling model."""
    parts = [body["answer"]]
    if body["status"] != "ok":
        parts.append(f"\n(status: {body['status']})")
    for warning in body.get("warnings") or []:
        parts.append(f"\nWarning: {warning}")
    if body.get("rows"):
        parts.append("\n" + _markdown_table(body["columns"], body["rows"]))
    if body.get("sql"):
        parts.append(f"\nSQL used:\n```sql\n{body['sql']}\n```")
    parts.append(f"\nthread_id: {body['thread_id']} (pass it to ask a follow-up)")
    return "\n".join(parts)


@server.tool(annotations=READ_ONLY)
async def ask_data_analyst(question: str, thread_id: str | None = None) -> str:
    """Ask a business question about the sales database in plain English.

    Examples: "Which region's sales dropped last month?", "Top 5 products by revenue
    this year", "Monthly revenue for the last 6 months". Returns a plain-English answer,
    a preview of the result rows, the SQL that was run, and a thread_id. To ask a
    follow-up ("and the month before?"), pass the thread_id from the previous answer.
    The data is read-only and personal data such as customer emails is not available.
    """
    payload = {"question": question}
    if thread_id:
        payload["thread_id"] = thread_id
    r = await api.request("POST", "/v1/chat", json=payload)
    return format_answer(r.json()) if r.status_code == 200 else _error(r)


@server.tool(annotations=READ_ONLY)
async def list_tables() -> str:
    """List the tables and columns the analyst can query."""
    r = await api.request("GET", "/v1/tables")
    if r.status_code != 200:
        return _error(r)
    return "\n".join(
        f"- {t['name']}: " + ", ".join(f"{c['name']} ({c['type']})" for c in t["columns"])
        for t in r.json()
    )


if __name__ == "__main__":
    server.run()  # stdio transport
