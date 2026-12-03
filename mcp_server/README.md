# MCP plugin

An [MCP](https://modelcontextprotocol.io) server that lets MCP clients (Claude Code, Claude Desktop, ...)
use the AI Data Analyst as tools. It is a thin adapter over the FastAPI API, so the same
JWT auth, rate limits, guardrails and read-only database access apply.

| Tool | What it does |
|---|---|
| `ask_data_analyst(question, thread_id?)` | Answer, result preview, SQL used, and a `thread_id` for follow-ups |
| `list_tables()` | Tables and columns the analyst can query |

Both tools are marked read-only.

## Setup

```powershell
cd mcp_server
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

The API must be running (`uvicorn app.main:app --host 127.0.0.1 --port 8000` in `backend/`), and the
plugin needs its own API user: `python create_user.py mcp_bot` in `backend/`.

| Variable | Default |
|---|---|
| `ANALYST_API_URL` | `http://127.0.0.1:8000` |
| `ANALYST_USERNAME` | required |
| `ANALYST_PASSWORD` | required |

## Check it works

```powershell
$env:ANALYST_USERNAME="mcp_bot"; $env:ANALYST_PASSWORD="<password>"
.venv\Scripts\python.exe check_client.py "Which region's sales dropped last month?"
```

It starts the server over stdio like a real client, lists the tools, asks the question and a follow-up.

## Add to Claude Code

```powershell
claude mcp add ai-data-analyst `
  --env ANALYST_USERNAME=mcp_bot --env ANALYST_PASSWORD=<password> `
  -- C:\path\to\mcp_server\.venv\Scripts\python.exe C:\path\to\mcp_server\server.py
```

## Add to Claude Desktop

In `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "ai-data-analyst": {
      "command": "C:\\path\\to\\mcp_server\\.venv\\Scripts\\python.exe",
      "args": ["C:\\path\\to\\mcp_server\\server.py"],
      "env": { "ANALYST_USERNAME": "mcp_bot", "ANALYST_PASSWORD": "<password>" }
    }
  }
}
```

The password sits in your local client config, so keep that file private.
